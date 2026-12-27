/**
 * The `daemon` state's two messages to the model, for pi.
 *
 * On Claude Code and Codex these come from hooks: `version_check.py` adds
 * `DAEMON_CONTEXT` at session start, and `tracking_guard.py::_daemon_notice`
 * adds a one-off notice at the prompt where recording CHANGES hands -- the
 * daemon's lease lapsed ("recording is back with you") or came back. pi has no
 * hooks, so `before_agent_start` does both here.
 *
 * THE FILES, NOT THE CLI. `before_agent_start` fires on every turn and must stay
 * cheap, so this reads the lease (`<state>/sessions/<sid>.writer`) and the
 * shared once-per-change record (`<sid>.writer-notified`) directly instead of
 * spawning `probe`. Both formats are the Python side's; the notified record is
 * the SAME file the guard hook writes, so the two surfaces cannot announce one
 * change twice. Every string below is verbatim from the Python constants named
 * beside it, and `agent/tests/test_companion_pi_parity.py` checks that.
 */

import { readdirSync, readFileSync, readlinkSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join } from "node:path";

import { DAEMON_START_GRACE_MS, loadWorkerStamp, WorkerState } from "./daemon.js";
import { loadDeviceInstanceId } from "./deviceIdentity.js";
import { loadMachineKey } from "./machineKey.js";
import { hasMachineSlots, pickMachineCredentials } from "./machineSlot.js";
import { serviceLockFile } from "./hosted.js";
import { probeConfigPath, probeStateDir, watcherDir, type PathEnv } from "./paths.js";

/** `session_marker.DAEMON_CONTEXT`: the one statement of who writes what. */
export const DAEMON_CONTEXT =
  "The Probe daemon is recording this session: you launch and instrument runs, and the daemon " +
  "records. Yours: start runs (a run on this machine naming no project goes to this session's " +
  "project, which the daemon sets: `probe session project show` prints it; pass `project=` or " +
  "`--project` for another, and before it is set pass one, or `probe project create <slug> --kind <kind> --group <topic> --name \"...\"` if " +
  "none fits), " +
  "the run's own data (metrics, spans, trials, files the run " +
  "itself attaches), the panes you write (`write-pane`), the views you pin or unpin (`probe pin`), " +
  "hiding or muting a run and undoing it (`probe run set <run> --hidden`, `--no-hidden`, " +
  "`--no-email-alerts`, `--email-alerts`), hiding an experiment and its runs or showing them again " +
  "(`probe experiment set <experiment> --hidden`, `--no-hidden`) " +
  "and `probe run end` when a run finishes. The daemon's: everything else, " +
  "including the experiment and sweep group a run is filed in, renaming or moving projects " +
  "and runs, and its notes, artifacts, papers, tags, names, descriptions and lineage, read " +
  "from the transcript; it also ends any run you leave open. If the researcher asks for one " +
  "of the daemon's writes, add `--directed`.";

/** `tracking_guard.FLIP_NOTICE["daemon"]`: the daemon (again) holds the writes. */
export const DAEMON_LIVE_NOTICE =
  "Probe is now in the `daemon` state for this conversation. " + DAEMON_CONTEXT;

/** `session_marker.DAEMON_DEGRADED_NOTICE`. */
export const DAEMON_DEGRADED_NOTICE =
  "Probe is in the `daemon` state, but the daemon is {reason}, so recording is back with " +
  "you. Record the work as it happens, per `track-work`.";

/** Why the daemon is not recording; the lease's `reason`. `session_marker`'s vocabulary. */
export const DaemonReason = {
  NotStarted: "not-started",
  Expired: "expired",
  Gateway: "gateway",
  Budget: "budget",
  Unauthorized: "unauthorized",
  Error: "error",
  DiskFull: "disk_full",
  ServiceDown: "service_down",
  CannotStart: "cannot_start",
} as const;

/** `session_marker.LEASE_STOPPED`: a lease its worker released when it let go of the chat for good. No worker holds
 * it then: it reads as `not-started` (D1b). */
export const LEASE_STOPPED = "stopped";

/** `session_marker.DAEMON_RESTART_REASONS`, `gateway` included (its worker retries only while something runs it, R38):
 * `service_down` instead while nothing supervises the worker (D6). */
const RESTART_REASONS: readonly string[] = [
  DaemonReason.NotStarted, DaemonReason.Expired, DaemonReason.Error, DaemonReason.Gateway,
];

/** `session_marker.DAEMON_REASON_WORDS`. */
export const DAEMON_REASON_WORDS: Readonly<Record<string, string>> = {
  [DaemonReason.NotStarted]: "not running",
  [DaemonReason.Expired]: "not responding",
  [DaemonReason.Gateway]: "unable to reach its model",
  [DaemonReason.Budget]: "out of budget",
  [DaemonReason.Unauthorized]: "not authorized",
  [DaemonReason.Error]: "hitting an error",
  [DaemonReason.DiskFull]: "out of disk space",
  [DaemonReason.ServiceDown]: "not running because the Probe service isn't running",
  [DaemonReason.CannotStart]: "unable to start in this chat",
};

/** `session_marker._RESTART_FIX`: a chat `/probe on` does not bring back, or one the Probe service can't be told up for. */
export const RESTART_FIX = "send its logs with `npx -y probe-research@latest doctor --send`";
/** `session_marker.PROBE_ON_RESTART_FIX`: with the Probe service up, `/probe on` brings the chat back (B6, `canProbeOnRestart`). */
export const PROBE_ON_RESTART_FIX = "type `/probe on` to restart it";
/** `session_marker.DAEMON_WINDOWS_FIX`: the fix on Windows, for every reason: the Probe service, and so the Probe
 * daemon, never runs there (service-only D16), so neither `/probe on` nor `doctor --send` brings it back (F4). */
export const DAEMON_WINDOWS_FIX = "none on Windows, where the Probe daemon doesn't run (it runs on macOS and Linux)";
/** `session_marker._PROBE_ON_HANDBACKS[0]`: the researcher's line's way back, left off on Windows. */
const PROBE_ON_HANDBACK = "; `/probe on` hands back once the Probe daemon is fixed";
/** `session_marker._REVIVED_REASONS` and `_KEPT_DOWN_ENDS` (B6). */
const REVIVED_REASONS: readonly string[] = [DaemonReason.NotStarted, DaemonReason.Expired, DaemonReason.Error];
const KEPT_DOWN_ENDS: readonly string[] = ["refused", "dropped"];

/** `session_marker.DAEMON_FIXES`: the fix for each reason the Probe daemon is down (daemon-resume-false-outage D4; one
 * owner, D24). Byte for byte the Python table (`agent/tests/test_companion_pi_parity.py`). */
export const DAEMON_FIXES: Readonly<Record<string, string>> = {
  [DaemonReason.NotStarted]: RESTART_FIX,
  [DaemonReason.Expired]: RESTART_FIX,
  [DaemonReason.Error]: RESTART_FIX,
  [DaemonReason.Unauthorized]: "approve a new key with `npx -y probe-research@latest install --yes --json --who-records daemon --directed`, then type `/probe on`",
  [DaemonReason.Gateway]: "none needed, it retries by itself once its model answers",
  [DaemonReason.DiskFull]: "free disk space, then it retries by itself",
  [DaemonReason.Budget]: "none needed: this chat switches to inline by itself while the team's Probe daemon allowance is spent",
  [DaemonReason.ServiceDown]: "run `npx -y probe-research@latest service start`",
  [DaemonReason.CannotStart]: "run `npx -y probe-research@latest doctor`",
};

/** `session_marker.NONE_WAITING`: how a text says no run waits yet. */
export const NONE_WAITING = "none waiting yet";

/** `session_marker.DAEMON_STOPPED_TEXT`: the researcher's line while this chat's Probe daemon is down. */
export const DAEMON_STOPPED_TEXT =
  "The Probe daemon is {reason}, so it can't file this chat's runs ({waiting}). Fix: {fix}. Or switch this chat to inline now: type `/probe inline` and your agent records and files them; `/probe on` hands back once the Probe daemon is fixed.";

/** `session_marker.describe_waiting_runs`: `2 waiting: "a", "b"`, or `NONE_WAITING`. */
export function describeWaitingRuns(names: readonly string[]): string {
  return names.length ? `${names.length} waiting: ${names.map((name) => `"${name}"`).join(", ")}` : NONE_WAITING;
}

/** `session_marker.make_daemon_down_line`: the researcher's line while the Probe daemon is down, for `reason`
 * (a `DAEMON_REASON_WORDS` key; an unknown one reads as not running, with the restart's fix). With `sessionId` and
 * `deps`, `/probe on` is the fix when that brings the chat back (`canProbeOnRestart`, B6); `DAEMON_WINDOWS_FIX` on
 * Windows. */
export function makeDaemonDownLine(
  reason: string | null, names: readonly string[], sessionId?: string, deps?: OutageDeps,
): string {
  const isWindows = (deps?.platform ?? process.platform) === "win32";
  const values: Record<string, string> = {
    reason: DAEMON_REASON_WORDS[reason ?? ""] ?? DAEMON_REASON_WORDS[DaemonReason.NotStarted],
    waiting: describeWaitingRuns(names),
    fix: isWindows ? DAEMON_WINDOWS_FIX
      : sessionId && deps && canProbeOnRestart(sessionId, reason, deps)
        ? PROBE_ON_RESTART_FIX : DAEMON_FIXES[reason ?? ""] ?? RESTART_FIX,
  };
  // `session_marker._drop_handback`: no `/probe on` way back on Windows, where none comes (F4); on the template, so a
  // run's name is never cut.
  const text = isWindows ? DAEMON_STOPPED_TEXT.replace(PROBE_ON_HANDBACK, "") : DAEMON_STOPPED_TEXT;
  return text.replace(/\{(reason|waiting|fix)\}/g, (_match, key: string) => values[key]);
}

/** `session_marker.WAITING_SUFFIX`: `<sid>.waiting` lists this chat's runs that wait on this machine for its project,
 * each with its queued create (`queue`, `op`). */
export const WAITING_SUFFIX = ".waiting";

/** `session_marker._is_op_queued`: the entry's create is still in `<queue>/ops/<op>`, so the run still waits. */
function isOpQueued(run: any, isFile: (path: string) => boolean): boolean {
  const { queue, op } = run;
  if (typeof queue !== "string" || !queue || typeof op !== "string" || basename(op) !== op) return false;
  if (op === "" || op === "." || op === "..") return false;
  try {
    return isFile(join(queue, "ops", op));
  } catch {
    return false;
  }
}

/** The names in a parsed `<sid>.waiting` (`session_marker.get_waiting_names`), oldest first: each entry whose create is
 * still queued (an entry lives exactly as long as its op); [] when malformed. */
export function getWaitingNames(data: unknown, isFile: (path: string) => boolean = isRealFile): string[] {
  const runs = (data as { runs?: unknown } | null)?.runs;
  return (Array.isArray(runs) ? runs : [])
    .filter((run: any) => run && typeof run.ref === "string" && isOpQueued(run, isFile))
    .map((run: any) => String(run.name || run.ref));
}

function isRealFile(path: string): boolean {
  return statSync(path, { throwIfNoEntry: false })?.isFile() ?? false;
}

/** This chat's waiting runs' names, read from `<sid>.waiting`; [] when none or unreadable. */
export function readWaitingNames(
  sessionId: string,
  deps: { env: PathEnv; readFileSync: (path: string) => string },
  isFile: (path: string) => boolean = isRealFile,
): string[] {
  try {
    return getWaitingNames(JSON.parse(deps.readFileSync(join(sessionsDir(deps.env), sessionId + WAITING_SUFFIX))), isFile);
  } catch {
    return [];
  }
}

/** `session_marker.DAEMON_HANDOVER`: the lease's reason when the worker let go for a new daemon process. */
export const DAEMON_HANDOVER = "handover";

/** `session_marker.LEASE_VERSION`, `LEASE_SUFFIX`, `NOTIFIED_SUFFIX`, and the lease's writer. */
const LEASE_VERSION = 1;
export const LEASE_SUFFIX = ".writer";
export const NOTIFIED_SUFFIX = ".writer-notified";
const LEASE_WRITER = "daemon";

export const DaemonStatus = {
  Live: "live",
  Degraded: "degraded",
} as const;
export type DaemonStatusValue = (typeof DaemonStatus)[keyof typeof DaemonStatus];

export interface DaemonNoticeDeps {
  env: PathEnv;
  readFileSync: (path: string) => string;
  writeFileSync: (path: string, content: string) => void;
  mkdirSync: (path: string) => void;
  rmSync: (path: string) => void;
  now: () => number;
}

function sessionsDir(env: PathEnv): string {
  return join(probeStateDir(env), "sessions");
}

/** `session_marker.companion_key_held`: the active context carries a key the daemon works with (the machine key,
 * else the older `companion_token`, which the machine-key upgrade lets go). On a shared home, only this computer's
 * own key slot counts, never another computer's key (F1 D22, `machineSlot.ts`). */
export function companionKeyHeld(deps: DaemonNoticeDeps): boolean {
  let data: unknown;
  try {
    data = JSON.parse(deps.readFileSync(probeConfigPath(deps.env)));
  } catch {
    return false;
  }
  if (typeof data !== "object" || data === null) return false;
  let context = data as Record<string, unknown>;
  const contexts = context.contexts;
  if (typeof contexts === "object" && contexts !== null) {
    const name = typeof context.current_context === "string" && context.current_context ? context.current_context : "default";
    const active = (contexts as Record<string, unknown>)[name];
    context = typeof active === "object" && active !== null ? (active as Record<string, unknown>) : {};
  }
  if (hasMachineSlots(context)) context = pickMachineCredentials(context, loadDeviceInstanceId(deps.env));
  if (loadMachineKey(context) !== null) return true;
  const token = context.companion_token;
  return typeof token === "string" && token.trim().length > 0;
}

/**
 * `session_marker.daemon_status` for a session already known to be in the
 * `daemon` state. A missing, malformed or unknown-version lease reads as
 * degraded: a broken file hands writing back to the agent, never locks it out.
 */
export function daemonStatus(
  sessionId: string,
  deps: DaemonNoticeDeps,
): { status: DaemonStatusValue; reason: string | null } {
  let lease: unknown;
  try {
    lease = JSON.parse(deps.readFileSync(join(sessionsDir(deps.env), `${sessionId}${LEASE_SUFFIX}`)));
  } catch {
    return { status: DaemonStatus.Degraded, reason: DaemonReason.NotStarted };
  }
  if (typeof lease !== "object" || lease === null) {
    return { status: DaemonStatus.Degraded, reason: DaemonReason.NotStarted };
  }
  const { v, writer, expires_at: expiresAt, reason } = lease as Record<string, unknown>;
  if (v !== LEASE_VERSION || writer !== LEASE_WRITER || typeof expiresAt !== "number" || reason === LEASE_STOPPED) {
    return { status: DaemonStatus.Degraded, reason: DaemonReason.NotStarted };
  }
  if (typeof reason === "string" && reason) {
    return { status: DaemonStatus.Degraded, reason };
  }
  if (expiresAt <= deps.now() / 1000) {
    return { status: DaemonStatus.Degraded, reason: DaemonReason.Expired };
  }
  return { status: DaemonStatus.Live, reason: null };
}

/**
 * The notice for a CHANGE in who records, once per change, or null.
 * `tracking_guard._daemon_notice`, line for line: a steady live daemon says
 * nothing (session start already said it records), a lapse says recording is
 * back with the agent, a recovery says the daemon has it again, and
 * `not-started` gets one prompt of grace because the worker is spawned at
 * session start and may not have taken its first lease yet.
 */
export function daemonNotice(
  sessionId: string,
  inDaemonState: boolean,
  deps: DaemonNoticeDeps,
): string | null {
  const path = join(sessionsDir(deps.env), `${sessionId}${NOTIFIED_SUFFIX}`);
  let last: { status?: unknown; prompts?: unknown } = {};
  try {
    const parsed: unknown = JSON.parse(deps.readFileSync(path));
    if (typeof parsed === "object" && parsed !== null) last = parsed as typeof last;
  } catch {
    last = {};
  }
  if (!inDaemonState) {
    if (Object.keys(last).length > 0) {
      try {
        deps.rmSync(path);
      } catch {
        // Best-effort: a stale record only costs one missed announcement.
      }
    }
    return null;
  }
  const { status, reason } = daemonStatus(sessionId, deps);
  const prompts = (typeof last.prompts === "number" ? last.prompts : 0) + 1;
  const previous = typeof last.status === "string" ? last.status : null;
  let notice: string | null = null;
  let current: string | null = previous;
  if (status === DaemonStatus.Live) {
    if (previous === DaemonStatus.Degraded) notice = DAEMON_LIVE_NOTICE;
    current = status;
  } else if (
    reason === DaemonReason.NotStarted &&
    previous === null &&
    prompts < 2 &&
    companionKeyHeld(deps)
  ) {
    // Grace only when the worker CAN start: with no key it never will.
    current = null;
  } else {
    if (previous !== DaemonStatus.Degraded) {
      notice = DAEMON_DEGRADED_NOTICE.replace(
        "{reason}",
        DAEMON_REASON_WORDS[reason ?? ""] ?? "not running",
      );
    }
    current = DaemonStatus.Degraded;
  }
  try {
    deps.mkdirSync(sessionsDir(deps.env));
    deps.writeFileSync(path, JSON.stringify({ status: current, prompts }));
  } catch {
    // Best-effort, as on the Python side.
  }
  return notice;
}

/** `session_marker.DAEMON_HANDOVER_STALE_S`: a hand-over no successor took up this long after its release (or after
 * the update hold it waited for) reads as a lapsed lease. */
export const DAEMON_HANDOVER_STALE_S = 120;
/** `session_marker.HANDOVER_ASK_FRESH_S`: a worker waits for the chat's worker lock while its ask is this fresh. */
export const HANDOVER_ASK_FRESH_S = 10;
/** `session_marker.UPDATE_HOLD_NAME` and the rest: an update's hold on new daemon workers, in a service folder. */
export const UPDATE_HOLD_NAME = "workers.hold";
export const UPDATE_HOLD_RELEASED_NAME = "workers.released";
export const UPDATE_BARRIER_NAME = "update.barrier";
export const UPDATE_HOLD_MAX_AGE_S = 45 * 60;
export const UPDATE_BARRIER_MAX_AGE_S = 15 * 60;
/** `session_marker.SERVICE_LOCK_NAME`: the Probe service's life-long lock, `<pid> <start>` inside. */
export const SERVICE_LOCK_NAME = "service.lock";
/** `session_marker.SERVICE_PIDNS_NAME`: beside the lock, `<pid> <start> <pid namespace>`, the service's own. */
export const SERVICE_PIDNS_NAME = "service.pidns";

/** What `getDaemonOutage` reads: the files, a pid check and the clock. */
export interface OutageDeps {
  env: PathEnv;
  sessionsDir: string;
  readFileSync: (path: string) => string;
  /** Throws when the path is missing. */
  statMtimeMs: (path: string) => number;
  /** Throws when the folder is missing. */
  listDir: (path: string) => string[];
  isDirectory: (path: string) => boolean;
  /** True when the pid names a process (another user's too), false when none, null when it can't tell. */
  isPidAlive: (pid: number) => boolean | null;
  /** A symbolic link's target (`/proc/self/ns/pid`); throws when it won't read. */
  readLink: (path: string) => string;
  platform: NodeJS.Platform;
  /** Milliseconds. */
  now: () => number;
  /** This computer's service lock (`hosted.serviceLockFile`: the first, authoritative key): its key names the one
   * folder the readers read (FU1). Throws when the machine's keys won't compute: then every machine folder is read,
   * as before (FU1-D2). */
  serviceLockFile: () => string;
}

/** The real files, this process's clock, `kill(pid, 0)`. ``sessionsDir``: the Mailbox's, when it has its own. */
export function realOutageDeps(env: PathEnv = process.env, sessionsDir?: string): OutageDeps {
  return {
    env,
    sessionsDir: sessionsDir ?? join(probeStateDir(env), "sessions"),
    readFileSync: (path) => readFileSync(path, "utf-8"),
    statMtimeMs: (path) => statSync(path).mtimeMs,
    listDir: (path) => readdirSync(path),
    isDirectory: (path) => statSync(path, { throwIfNoEntry: false })?.isDirectory() ?? false,
    isPidAlive: (pid) => {
      try {
        process.kill(pid, 0);
        return true;
      } catch (err) {
        const code = (err as NodeJS.ErrnoException)?.code;
        return code === "EPERM" ? true : code === "ESRCH" ? false : null; // EPERM: another user's process
      }
    },
    readLink: (path) => readlinkSync(path),
    platform: process.platform,
    now: () => Date.now(),
    serviceLockFile: () => serviceLockFile(env, process.platform),
  };
}

/** `session_marker.service_root`: `~/.local/state/probe/service`, never moved by XDG_STATE_HOME; on Windows
 * `%LOCALAPPDATA%\\probe\\service`. */
function serviceRoot(deps: OutageDeps): string {
  if (deps.platform === "win32") {
    const local = deps.env.LOCALAPPDATA;
    return local ? join(local, "probe", "service") : join(deps.env.HOME || homedir(), "AppData", "Local", "probe", "service");
  }
  return join(deps.env.HOME || homedir(), ".local", "state", "probe", "service");
}

function mtimeS(deps: OutageDeps, path: string): number | null {
  try {
    return deps.statMtimeMs(path) / 1000;
  } catch {
    return null;
  }
}

/** `session_marker._list_service_folders`: this computer's own machine folder (`get_own_service_folder`: the
 * machine root's folder named by `serviceLockFile`'s key, never another candidate's: a hostname key may be another
 * computer's), whose files each reader reads as it is, so another computer's service on a shared home never answers
 * for this one's (FU1; never the root: no service lives there, F1 N1). When the keys won't compute or name no folder
 * that is there (an id misread, a service that never ran here): every one of the service root's, [] when none exists,
 * null when the root won't read (FU1-D2: no outage on a guess). */
function serviceFolders(deps: OutageDeps): string[] | null {
  try {
    const own = join(serviceRoot(deps), basename(dirname(deps.serviceLockFile())));
    if (deps.isDirectory(own)) return [own];
  } catch {
    // the machine's keys can't say: every folder, as before (FU1-D2)
  }
  let root: string;
  let names: string[];
  try {
    root = serviceRoot(deps); // `homedir()` throws with no HOME and no passwd entry
    names = deps.listDir(root);
  } catch (err) {
    return (err as NodeJS.ErrnoException)?.code === "ENOENT" ? [] : null;
  }
  return names.map((name) => join(root, name)).filter((path) => deps.isDirectory(path));
}

/** `session_marker._update_hold`: is an update holding new daemon workers (fresh, its owner not known gone), and
 * when did the last hold end (s). */
function updateHold(deps: OutageDeps, at: number): { up: boolean; ended: number } {
  let up = false;
  let ended = 0;
  for (const folder of serviceFolders(deps) ?? []) {
    for (const [name, maxAge] of [[UPDATE_HOLD_NAME, UPDATE_HOLD_MAX_AGE_S], [UPDATE_BARRIER_NAME, UPDATE_BARRIER_MAX_AGE_S]] as const) {
      const path = join(folder, name);
      const mtime = mtimeS(deps, path);
      if (mtime !== null && at - mtime < maxAge && isHoldOwnerAlive(deps, path) !== false) up = true;
    }
    ended = Math.max(ended, mtimeS(deps, join(folder, UPDATE_HOLD_RELEASED_NAME)) ?? 0);
  }
  return { up, ended };
}

/** `session_marker._is_hold_owner_alive`: does the process that wrote this hold or barrier (`{pid, start_time}`)
 * still run? A record gone or unparseable, or naming no pid or start, holds nothing (false); one that won't read for
 * another reason (EACCES, EIO) can't tell (null); unknown (null) counts as alive. A crashed update's leftover hold
 * must not hide `service_down`. Null on Windows, as Python's. */
function isHoldOwnerAlive(deps: OutageDeps, path: string): boolean | null {
  if (deps.platform === "win32") return null;
  let text: string;
  try {
    text = deps.readFileSync(path);
  } catch (err) {
    return (err as NodeJS.ErrnoException)?.code === "ENOENT" ? false : null;
  }
  const data = parseJsonObject(text);
  const pid = data === null ? null : toPid(data.pid);
  const start = data?.start_time ? String(data.start_time) : "";
  if (pid === null || pid === 1 || !start) return false;
  const alive = isProcessAlive(deps, pid, start);
  // The service writes the hold itself: its pid namespace, beside its lock, says whether this one's view is the truth.
  return alive === false ? isGoneHere(deps, join(dirname(path), SERVICE_LOCK_NAME), [String(pid), start]) : alive;
}

function readJsonObject(deps: OutageDeps, path: string): Record<string, unknown> | null {
  try {
    return parseJsonObject(deps.readFileSync(path));
  } catch {
    return null;
  }
}

function parseJsonObject(text: string): Record<string, unknown> | null {
  try {
    const data: unknown = JSON.parse(text);
    return typeof data === "object" && data !== null && !Array.isArray(data) ? (data as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** `session_marker._to_pid`: a pid file's word or a record's `pid` as a process id (1-10 ASCII digits, or a whole
 * number under 2 ** 31, past which no kernel hands out one), or null. */
function toPid(value: unknown): number | null {
  const pid = typeof value === "string" ? (/^[0-9]{1,10}$/.test(value) ? Number(value) : NaN) : typeof value === "number" ? value : NaN;
  return Number.isInteger(pid) && pid > 0 && pid < 2 ** 31 ? pid : null;
}

/** Python's `str.split()`: its whitespace, not JavaScript's `\s` (which takes U+FEFF and leaves U+001C-U+001F and
 * U+0085), so both read a pid file's words alike. */
const PYTHON_WHITESPACE = /[\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+/;

function splitWords(text: string): string[] {
  return text.split(PYTHON_WHITESPACE).filter((word) => word !== "");
}

function toFinite(value: unknown): number | null {
  const number = typeof value === "number" ? value : typeof value === "string" && value.trim() ? Number(value) : NaN;
  return Number.isFinite(number) ? number : null;
}

/** `session_marker.read_lease`: the lease when well-formed, else null. */
function readLease(sessionId: string, deps: OutageDeps): Record<string, unknown> | null {
  const lease = readJsonObject(deps, join(deps.sessionsDir, `${sessionId}${LEASE_SUFFIX}`));
  if (!lease || lease.v !== LEASE_VERSION || lease.writer !== LEASE_WRITER) return null;
  return toFinite(lease.expires_at) === null ? null : lease;
}

/** `session_marker.daemon_status`'s reason for a chat in the `daemon` state: null while live. No worker holds a lease
 * released `stopped` (D1b), nor a hand-over whose successor the service then gave up on (D3): `not-started`. */
function getLeaseReason(
  sessionId: string, lease: Record<string, unknown> | null, deps: OutageDeps, at: number,
): string | null {
  if (lease === null || lease.reason === LEASE_STOPPED) return DaemonReason.NotStarted;
  if (lease.reason === DAEMON_HANDOVER) {
    const released = toFinite(lease.renewed_at || lease.expires_at) ?? 0;
    const stamp = loadWorkerStamp(sessionId, { env: deps.env, readFileSync: deps.readFileSync }, deps.sessionsDir);
    const isGivenUp = stamp !== null && (stamp.state === WorkerState.GaveUp || stamp.state === WorkerState.CrashLoop);
    if (isGivenUp && stamp.atMs / 1000 >= released) return DaemonReason.NotStarted;
    if (at - released > DAEMON_HANDOVER_STALE_S) {
      const { up, ended } = updateHold(deps, at);
      if (!up && at - Math.max(released, ended) > DAEMON_HANDOVER_STALE_S) return DaemonReason.Expired;
    }
  }
  if (lease.reason) return String(lease.reason);
  return (toFinite(lease.expires_at) as number) <= at ? DaemonReason.Expired : null;
}

/** `session_marker.is_worker_starting`: true within the grace of the service asking for the worker, false after
 * it or once it gave up, null with no stamp. */
function isWorkerStarting(sessionId: string, deps: OutageDeps, at: number): boolean | null {
  const stamp = loadWorkerStamp(sessionId, { env: deps.env, readFileSync: deps.readFileSync }, deps.sessionsDir);
  if (stamp === null) return null;
  if (stamp.state !== WorkerState.Starting) return false;
  const age = at * 1000 - stamp.atMs;
  return age >= 0 && age <= DAEMON_START_GRACE_MS;
}

/** `session_marker._is_chat_starting`: within the grace of the chat's switch moving to `daemon`; unreadable reads
 * as starting (no outage claimed on a guess). */
function isChatStarting(sessionId: string, deps: OutageDeps, at: number): boolean {
  const started = mtimeS(deps, join(deps.sessionsDir, `${sessionId}.state`));
  return started === null || at - started <= DAEMON_START_GRACE_MS / 1000;
}

/** `session_marker._is_worker_held`: an update holds new workers, or a worker waits for the chat's worker lock (its
 * hand-over ask is fresh). */
function isWorkerHeld(sessionId: string, deps: OutageDeps, at: number): boolean {
  if (updateHold(deps, at).up) return true;
  const stem = [...sessionId].filter((c) => /[A-Za-z0-9_-]/.test(c)).join("") || "session";
  const asked = mtimeS(deps, join(deps.sessionsDir, "..", "daemon", `${stem}.handover`));
  return asked !== null && at - asked >= 0 && at - asked <= HANDOVER_ASK_FRESH_S;
}

/** `session_marker._is_pid_file_alive`: false when gone (a reused pid included: its start differs), null when it
 * can't be told (a corrupt file, a zero-byte one, a process this one's pid namespace may hide: `isGoneHere`). */
function isPidFileAlive(deps: OutageDeps, path: string): boolean | null {
  let text: string;
  try {
    text = deps.readFileSync(path);
  } catch (err) {
    return (err as NodeJS.ErrnoException)?.code === "ENOENT" ? false : null;
  }
  if (text === "") return null; // a lock never written to
  if (text.includes("\uFFFD")) return null; // bad UTF-8 (Node's stand-in for it), or the character itself, as Python
  const parts = splitWords(text);
  const pid = toPid(parts[0]);
  if (pid === null) return null; // no pid in it (blank, corrupt): neither alive nor gone on a guess
  if (pid === 1) return false;
  const alive = isProcessAlive(deps, pid, parts.length >= 2 && parts[1] ? parts[1] : null);
  // Not this process (none, a zombie, a reused pid) is gone only where this one's pids are the truth (`isGoneHere`).
  return alive === false ? isGoneHere(deps, path, parts) : alive;
}

/** `session_marker._is_process_alive`: true for that exact process (with no `start`, any with that pid), false when
 * none this one can see has the pid, it is a zombie or its start differs, null when it can't be told (no /proc). */
function isProcessAlive(deps: OutageDeps, pid: number, start: string | null): boolean | null {
  const alive = deps.isPidAlive(pid);
  if (alive !== true) return alive;
  if (start === null) return true; // a bare pid (an older tap's watcher file)
  let stat: string;
  try {
    stat = deps.readFileSync(`/proc/${pid}/stat`);
  } catch {
    return null; // no /proc (macOS)
  }
  const fields = stat.slice(stat.lastIndexOf(")") + 2).split(/\s+/);
  if (fields.length < 20) return null;
  return fields[0] !== "Z" && fields[19] === start;
}

/** The machine's own pid namespace: the kernel gives it this fixed inode (PROC_PID_INIT_INO). */
const ROOT_PID_NAMESPACE = "pid:[4026531836]";

/** `session_marker._is_gone_here`: a pid file whose pid names no process this one can see (or another one: a zombie, a
 * reused pid) is gone (false) when this
 * process sees the machine's pids (the root pid namespace; macOS, which has none), or when the service named its pid
 * namespace beside this lock and it is this process's own (a service that died in this container). Else null: a
 * sandbox or container whose pids hide it, a lock with no namespace beside it, or on Linux a namespace that won't
 * read (unshared without its own /proc). */
function isGoneHere(deps: OutageDeps, path: string, parts: string[]): boolean | null {
  let own: string;
  try {
    own = deps.readLink("/proc/self/ns/pid");
  } catch {
    return deps.platform === "linux" ? null : false;
  }
  if (own === ROOT_PID_NAMESPACE) return false;
  return readServicePidns(deps, path, parts) === own ? false : null;
}

/** `session_marker._read_service_pidns`: the namespace the service that wrote this lock named beside it, or null
 * (another pid file, no sidecar, or an earlier service's: its `<pid> <start>` is not the lock's). */
function readServicePidns(deps: OutageDeps, path: string, parts: string[]): string | null {
  if (basename(path) !== SERVICE_LOCK_NAME || parts.length < 2) return null;
  let words: string[];
  try {
    words = splitWords(deps.readFileSync(join(dirname(path), SERVICE_PIDNS_NAME)));
  } catch {
    return null;
  }
  return words.length === 3 && words[0] === parts[0] && words[1] === parts[1] ? words[2] : null;
}

/** `session_marker._is_service_running`: true when the Probe service or an older tap's watcher of this chat runs,
 * false only when each is known gone, null when it can't tell (a watcher on Windows, an unreadable folder, a start it
 * can't read). On Windows the Probe service is known not to run: it never runs there (service-only D16). */
function isServiceRunning(sessionId: string, deps: OutageDeps): boolean | null {
  const isWindows = deps.platform === "win32";
  const folders = isWindows ? [] : serviceFolders(deps);
  if (folders === null) return null;
  const files = folders.map((folder) => join(folder, SERVICE_LOCK_NAME));
  const watchers = watcherDir(deps.platform, deps.env);
  const answers: (boolean | null)[] = [];
  try {
    files.push(...deps.listDir(watchers).filter((name) => name.endsWith(`-watcher-${sessionId}.pid`)).map((name) => join(watchers, name)));
  } catch (err) {
    // No watcher folder: no watcher. One it can't list may hold a running watcher: can't tell.
    if ((err as NodeJS.ErrnoException)?.code !== "ENOENT") answers.push(null);
  }
  // No pid check on Windows (Python's `os.kill(pid, 0)` would end the process): a watcher there can't be told.
  answers.push(...files.map((path) => (isWindows ? null : isPidFileAlive(deps, path))));
  return answers.includes(true) ? true : answers.includes(null) ? null : false;
}

/** `session_marker.WORKER_CRASH_BACKOFF_S` and `WORKER_LIBS_RETRY_S`: an `exited` worker's restart waits. */
const WORKER_CRASH_BACKOFF_S = 30;
const WORKER_LIBS_RETRY_S = 300;

/** `session_marker._is_lease_worker_gone` (R38): the lease's worker (its `pid`) is known gone where this one's pids
 * are the truth (`isGoneHere`), and no next one comes (never over `gave_up`/`crash_loop`): none held (`isWorkerHeld`),
 * none in an update's hand-over grace after its hold, none the service restarts (`exited` after the lease, within the
 * grace and its longest wait). A missing or odd pid, Windows or a process it can't see reads as still there. */
function isLeaseWorkerGone(sessionId: string, lease: Record<string, unknown> | null, deps: OutageDeps, at: number): boolean {
  const stamp = loadWorkerStamp(sessionId, { env: deps.env, readFileSync: deps.readFileSync }, deps.sessionsDir);
  const isGivenUp = stamp !== null && (stamp.state === WorkerState.GaveUp || stamp.state === WorkerState.CrashLoop);
  const written = typeof lease?.renewed_at === "number" ? lease.renewed_at : 0;
  const stampAt = stamp === null ? 0 : stamp.atMs / 1000;
  const wait = DAEMON_START_GRACE_MS / 1000 + Math.max(2 * WORKER_CRASH_BACKOFF_S, WORKER_LIBS_RETRY_S);
  const restarts = stamp?.state === WorkerState.Exited && stampAt >= written && at - stampAt >= 0 && at - stampAt <= wait;
  const sinceHold = at - updateHold(deps, at).ended;
  const isComing = isWorkerHeld(sessionId, deps, at) || (sinceHold >= 0 && sinceHold <= DAEMON_HANDOVER_STALE_S) || restarts;
  if (!isGivenUp && isComing) return false; // its next worker comes
  return isLeasePidGone(sessionId, lease, deps);
}

/** `session_marker._is_lease_pid_gone`: the process that wrote the lease (`pid`) is known gone (`isGoneHere`). A
 * missing or odd pid, Windows or a process it can't see reads as still there. */
function isLeasePidGone(sessionId: string, lease: Record<string, unknown> | null, deps: OutageDeps): boolean {
  const pid = lease?.pid;
  if (deps.platform === "win32" || typeof pid !== "number" || !Number.isInteger(pid) || pid <= 1 || pid >= 2 ** 31) {
    return false;
  }
  const path = join(deps.sessionsDir, `${sessionId}${LEASE_SUFFIX}`);
  return isProcessAlive(deps, pid, null) === false && isGoneHere(deps, path, [String(pid)]) === false;
}

/** `session_marker._is_successor_starting`: the lease is a previous worker's and the service asked for a new one
 * after it, within the grace. */
function isSuccessorStarting(sessionId: string, lease: Record<string, unknown> | null, deps: OutageDeps, at: number): boolean {
  const stamp = loadWorkerStamp(sessionId, { env: deps.env, readFileSync: deps.readFileSync }, deps.sessionsDir);
  if (stamp === null || lease === null || isWorkerStarting(sessionId, deps, at) !== true) return false;
  const written = toFinite(lease.renewed_at || lease.expires_at || 0);
  return written !== null && written <= stamp.atMs / 1000;
}

/** `session_marker.UNRECORDED_SUFFIX`: `probe session state` could not start recording this chat (`{reason, at}`). */
export const UNRECORDED_SUFFIX = ".unrecorded";

/** `session_marker.is_start_blocked`: that fact is newer than the chat's lease and worker stamp, and the Probe service
 * does not record the chat now. A tie is a start: it always wins. */
function isStartBlocked(sessionId: string, lease: Record<string, unknown> | null, deps: OutageDeps): boolean {
  const at = readJsonObject(deps, join(deps.sessionsDir, `${sessionId}${UNRECORDED_SUFFIX}`))?.at;
  if (typeof at !== "number" || !Number.isFinite(at)) return false;
  const stamp = loadWorkerStamp(sessionId, { env: deps.env, readFileSync: deps.readFileSync }, deps.sessionsDir);
  if (stamp !== null && stamp.atMs >= at * 1000) return false;
  const written = lease === null ? 0 : toFinite(lease.renewed_at || lease.expires_at) ?? toFinite(lease.expires_at) ?? 0;
  return written < at && !isRecordedNow(sessionId, deps);
}

/**
 * `session_marker.get_daemon_outage`, line for line, for a chat already known to be in the `daemon` state: why its
 * Probe daemon is down (a `DAEMON_REASON_WORDS` key), or null while it runs, hands over, or is still starting.
 * pi's one rule for "down": the researcher's line (`extension.ts`) and the mailbox's (`reads.ts`) both read it, and
 * `agent/tests/test_companion_pi_parity.py` pins its decisions to Python's on one table of cases.
 */
export function getDaemonOutage(sessionId: string, deps: OutageDeps): string | null {
  const at = deps.now() / 1000;
  const lease = readLease(sessionId, deps);
  const leaseReason = getLeaseReason(sessionId, lease, deps, at);
  if (leaseReason === null || leaseReason === DAEMON_HANDOVER) return null;
  const keyDeps = { env: deps.env, readFileSync: deps.readFileSync } as DaemonNoticeDeps;
  if (isStartBlocked(sessionId, lease, deps)) {
    if (isServiceRunning(sessionId, deps) === false) return DaemonReason.ServiceDown;
    return companionKeyHeld(keyDeps) ? DaemonReason.CannotStart : DaemonReason.Unauthorized;
  }
  let reason = leaseReason || DaemonReason.Expired;
  if (reason === DaemonReason.NotStarted) {
    if (isWorkerOnItsWay(sessionId, deps, at)) return null;
  } else if (isSuccessorStarting(sessionId, lease, deps, at)) {
    return null;
  } else if (reason === DaemonReason.Gateway && isLeaseWorkerGone(sessionId, lease, deps, at)) {
    reason = DaemonReason.NotStarted; // R38: no worker is left to retry its model
  }
  if (RESTART_REASONS.includes(reason) && isServiceRunning(sessionId, deps) === false) return DaemonReason.ServiceDown;
  if (reason === DaemonReason.NotStarted && !companionKeyHeld(keyDeps)) return DaemonReason.Unauthorized;
  return reason;
}

/** `session_marker.needs_person`: can this chat's Probe daemon come back from outage `reason` only through a person
 * (D7)? A refused key, a full disk, the service down, a recording that could not start, a worker the service gave up
 * on and `budget`: yes; a crash loop (the service keeps retrying, R30), a worker asked for after the lease within the grace, and `gateway` (its worker
 * runs, R38): no;
 * `not-started`, `expired`, `error` and an unknown reason: yes. */
export function needsPerson(sessionId: string, reason: string | null, deps: OutageDeps): boolean {
  const always: readonly string[] = [
    DaemonReason.ServiceDown, DaemonReason.CannotStart, DaemonReason.Unauthorized, DaemonReason.DiskFull,
    DaemonReason.Budget,
  ];
  if (reason !== null && always.includes(reason)) return true;
  const stamp = loadWorkerStamp(sessionId, { env: deps.env, readFileSync: deps.readFileSync }, deps.sessionsDir);
  if (stamp?.state === WorkerState.GaveUp) return true;
  if (stamp?.state === WorkerState.CrashLoop) return false;
  // Asked for after the lease: a retry began since the read, not the launch of the worker that just let go.
  const at = deps.now() / 1000;
  const lease = readLease(sessionId, deps);
  if (isWorkerStarting(sessionId, deps, at) === true && (lease === null || isSuccessorStarting(sessionId, lease, deps, at))) {
    return false;
  }
  if (canComeBack(sessionId, reason, deps)) return false; // a revive records it again, its worker with it (B6)
  return reason !== DaemonReason.Gateway;
}

/** `session_marker.can_come_back`: does outage `reason` end by itself (B6)? When `/probe on` would end it
 * (`canProbeOnRestart`) and a revive can happen: the running Probe service does not record the chat now. */
export function canComeBack(sessionId: string, reason: string | null, deps: OutageDeps): boolean {
  return canProbeOnRestart(sessionId, reason, deps) && !isRecordedNow(sessionId, deps);
}

/** `session_marker.can_probe_on_restart`: does `/probe on` end outage `reason` (B3, B6)? `not-started`, `expired` or
 * `error` while the Probe service is known to run and its ended row did not end REFUSED or dropped; not a chat it
 * records whose worker may still run, stuck: its lease lapsed while its writer may run (hung), or launched past the
 * start grace with none written (a daemon-host run stuck mid-call never hands over). */
export function canProbeOnRestart(sessionId: string, reason: string | null, deps: OutageDeps): boolean {
  if (reason === null || !REVIVED_REASONS.includes(reason) || isServiceRunning(sessionId, deps) !== true
    || isKeptDown(sessionId, deps)) {
    return false;
  }
  if (reason === DaemonReason.Expired) {
    return !isRecordedNow(sessionId, deps) || isLeasePidGone(sessionId, readLease(sessionId, deps), deps);
  }
  const stamp = loadWorkerStamp(sessionId, { env: deps.env, readFileSync: deps.readFileSync }, deps.sessionsDir);
  const isStuckStarting = stamp !== null && stamp.state === WorkerState.Starting // one read: a crash meanwhile is not stuck
    && deps.now() - stamp.atMs > DAEMON_START_GRACE_MS;
  return reason !== DaemonReason.NotStarted || !isStuckStarting || !isRecordedNow(sessionId, deps);
}

/** `session_marker._read_recorders`: a service folder's `recorders.json`, {} when it won't read. */
function readRecorders(deps: OutageDeps, folder: string): { dormant?: unknown; sessions?: unknown } {
  try {
    const saved = JSON.parse(deps.readFileSync(join(folder, "recorders.json"))) as unknown;
    return saved !== null && typeof saved === "object" && !Array.isArray(saved) ? saved as { dormant?: unknown; sessions?: unknown } : {};
  } catch {
    return {};
  }
}

/** `session_marker._is_kept_down`: the chat's ended row in any machine folder ended REFUSED or dropped; a root that
 * won't list says yes. */
function isKeptDown(sessionId: string, deps: OutageDeps): boolean {
  const folders = serviceFolders(deps);
  if (folders === null) return true;
  return folders.some((folder) => {
    const rows = readRecorders(deps, folder).dormant;
    return Array.isArray(rows) && rows.some((row) => {
      const entry = row as { sid?: unknown; ended_kind?: unknown } | null;
      return entry?.sid === sessionId && typeof entry.ended_kind === "string" && KEPT_DOWN_ENDS.includes(entry.ended_kind);
    });
  });
}

/** `session_marker._is_recorded_now`: the running service's own folder (its `service.lock` alive) lists the chat in
 * `sessions`; a stale file a killed service left elsewhere counts for nothing. */
function isRecordedNow(sessionId: string, deps: OutageDeps): boolean {
  return (serviceFolders(deps) ?? []).some((folder) => {
    if (isPidFileAlive(deps, join(folder, SERVICE_LOCK_NAME)) !== true) return false;
    const rows = readRecorders(deps, folder).sessions;
    return Array.isArray(rows) && rows.some((row) => (row as { sid?: unknown } | null)?.sid === sessionId);
  });
}

/** `session_marker._is_worker_on_its_way`: the service asked for the worker within the grace, or (no stamp) the chat
 * started within it, or, with no stamp or one `starting` or `exited`, an update or the chat's worker lock holds it. */
function isWorkerOnItsWay(sessionId: string, deps: OutageDeps, at: number): boolean {
  const starting = isWorkerStarting(sessionId, deps, at);
  if (starting === true || (starting === null && isChatStarting(sessionId, deps, at))) return true;
  // A service that gave up on the worker is never overridden by a hold; an `exited` one is (the update's own stop).
  const stamp = loadWorkerStamp(sessionId, { env: deps.env, readFileSync: deps.readFileSync }, deps.sessionsDir);
  if (stamp !== null && (stamp.state === WorkerState.GaveUp || stamp.state === WorkerState.CrashLoop)) return false;
  return isWorkerHeld(sessionId, deps, at);
}

/** `session_marker.get_line_outage`: why pi's footer notes the Probe daemon (`daemon not recording`), or null for no
 * note: `getDaemonOutage`'s answer (a hand-over or a successor starting is no note), except that a chat with no worker
 * and no daemon key is `unauthorized` at once. For a chat already known to be in the `daemon` state. */
export function getLineOutage(sessionId: string, deps: OutageDeps): string | null {
  const at = deps.now() / 1000;
  const leaseReason = getLeaseReason(sessionId, readLease(sessionId, deps), deps, at);
  if (leaseReason === null) return null;
  const outage = getDaemonOutage(sessionId, deps);
  const keyDeps = { env: deps.env, readFileSync: deps.readFileSync } as DaemonNoticeDeps;
  if (outage === null && leaseReason === DaemonReason.NotStarted && !companionKeyHeld(keyDeps)) {
    return DaemonReason.Unauthorized;
  }
  return outage;
}

/** `session_marker.is_daemon_starting`: a chat with no worker yet is STARTING (no note) when `getDaemonOutage` reads
 * no outage for it, with the daemon's key held. pi's footer reads it. */
export function isDaemonStarting(sessionId: string, deps: OutageDeps): boolean {
  const at = deps.now() / 1000;
  const lease = readLease(sessionId, deps);
  if (getLeaseReason(sessionId, lease, deps, at) !== DaemonReason.NotStarted) return false;
  if (isStartBlocked(sessionId, lease, deps)) return false;
  const keyDeps = { env: deps.env, readFileSync: deps.readFileSync } as DaemonNoticeDeps;
  return companionKeyHeld(keyDeps) && isWorkerOnItsWay(sessionId, deps, at);
}
