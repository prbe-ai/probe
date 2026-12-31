import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, utimesSync, writeFileSync, existsSync } from "node:fs";
import { hostname, tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  companionKeyHeld,
  DAEMON_LIVE_NOTICE,
  daemonNotice,
  daemonStatus,
  DaemonStatus,
  getDaemonOutage,
  getLineOutage,
  isDaemonStarting,
  needsPerson,
  canProbeOnRestart,
  DAEMON_WINDOWS_FIX,
  makeDaemonDownLine,
  realOutageDeps,
  type DaemonNoticeDeps,
} from "../src/core/daemonNotice.js";
import { machineId, machineKeyFor, serviceLockFile } from "../src/core/hosted.js";
import { serviceRuntimeFile } from "../src/core/paths.js";

const SID = "11111111-2222-3333-4444-555555555555";

let tmp: string;
let now: number;

function deps(): DaemonNoticeDeps {
  return {
    env: { HOME: tmp, XDG_STATE_HOME: tmp, XDG_CONFIG_HOME: join(tmp, "config") },
    readFileSync: (path) => readFileSync(path, "utf-8"),
    writeFileSync: (path, content) => writeFileSync(path, content),
    mkdirSync: (path) => mkdirSync(path, { recursive: true }),
    rmSync: (path) => rmSync(path, { force: true }),
    now: () => now,
  };
}

function writeKey(): void {
  mkdirSync(join(tmp, "config", "probe"), { recursive: true });
  writeFileSync(
    join(tmp, "config", "probe", "config.json"),
    JSON.stringify({ current_context: "default", contexts: { default: { companion_token: "k" } } }),
  );
}

function sessions(): string {
  return join(tmp, "probe", "sessions");
}

function writeLease(fields: Record<string, unknown>): void {
  mkdirSync(sessions(), { recursive: true });
  writeFileSync(
    join(sessions(), `${SID}.writer`),
    JSON.stringify({ v: 1, writer: "daemon", pid: 1, expires_at: now / 1000 + 60, renewed_at: now / 1000, reason: null, ...fields }),
  );
}

/** What the CLI here wrote about itself (`service_api.write_runtime`). */
function writeRuntime(fields: Record<string, unknown>): void {
  const path = serviceRuntimeFile({ HOME: tmp }, "linux");
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, JSON.stringify(fields));
}

beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "probe-daemon-notice-"));
  now = 1_790_000_000_000;
});

afterEach(() => {
  rmSync(tmp, { recursive: true, force: true });
});

describe("daemonStatus", () => {
  it("reads a fresh lease as live", () => {
    writeLease({});
    expect(daemonStatus(SID, deps())).toEqual({ status: DaemonStatus.Live, reason: null });
  });

  it("fails open: missing, malformed, unknown-version, expired and released leases are degraded", () => {
    expect(daemonStatus(SID, deps()).reason).toBe("not-started");
    mkdirSync(sessions(), { recursive: true });
    writeFileSync(join(sessions(), `${SID}.writer`), "{not json");
    expect(daemonStatus(SID, deps()).reason).toBe("not-started");
    writeLease({ v: 2 });
    expect(daemonStatus(SID, deps()).reason).toBe("not-started");
    writeLease({ expires_at: now / 1000 - 1 });
    expect(daemonStatus(SID, deps()).reason).toBe("expired");
    writeLease({ reason: "budget" });
    expect(daemonStatus(SID, deps())).toEqual({ status: DaemonStatus.Degraded, reason: "budget" });
  });
});

describe("daemonNotice", () => {
  it("says nothing while a live daemon keeps recording", () => {
    writeLease({});
    expect(daemonNotice(SID, true, deps())).toBeNull();
    expect(daemonNotice(SID, true, deps())).toBeNull();
  });

  it("gives the worker one prompt of grace to take its first lease, when it has a key", () => {
    writeKey();
    expect(daemonNotice(SID, true, deps())).toBeNull();
    expect(daemonNotice(SID, true, deps())).toContain("the daemon is not running");
  });

  it("reads this machine's one key as the daemon's key once the older daemon key is gone", () => {
    const write = (context: Record<string, unknown>) => {
      mkdirSync(join(tmp, "config", "probe"), { recursive: true });
      writeFileSync(join(tmp, "config", "probe", "config.json"),
        JSON.stringify({ current_context: "default", contexts: { default: context } }));
    };
    const token = "probe_pat_machine";
    // sha256("probe_pat_machine")[:16], as `sdk/settings/machine_key.py` marks it.
    const fingerprint = createHash("sha256").update(token).digest("hex").slice(0, 16);
    write({ token, token_kind: "machine", token_sha256: fingerprint });
    expect(companionKeyHeld(deps())).toBe(true);
    write({ token, token_kind: "machine", token_sha256: "0000000000000000" });  // a stale mark is no machine key
    expect(companionKeyHeld(deps())).toBe(false);
    write({ token });  // a sign-in key is not the daemon's
    expect(companionKeyHeld(deps())).toBe(false);
  });

  it("reads only this computer's key slot on a shared home (F1 D22)", () => {
    const fingerprint = (key: string) => createHash("sha256").update(key).digest("hex").slice(0, 16);
    const mark = (key: string) => ({ token: key, token_kind: "machine", token_sha256: fingerprint(key) });
    const device = join(tmp, "device.json");
    const env = { ...deps().env, PROBE_DEVICE_ID_PATH: device };
    writeFileSync(device, JSON.stringify({ device_instance_id: "d".repeat(32) }));
    mkdirSync(join(tmp, "config", "probe"), { recursive: true });
    const write = (context: Record<string, unknown>) => writeFileSync(join(tmp, "config", "probe", "config.json"),
      JSON.stringify({ current_context: "default", contexts: { default: context } }));
    const theirs = { ...mark("probe_pat_theirs"), token_device: "o".repeat(32) };
    write(theirs);  // only another computer's machine key: this one's daemon has none
    expect(companionKeyHeld({ ...deps(), env })).toBe(false);
    write({ ...theirs, machines: { ["d".repeat(32)]: mark("probe_pat_mine") } });
    expect(companionKeyHeld({ ...deps(), env })).toBe(true);
  });

  it("says at once that a daemon with no key cannot start", () => {
    expect(daemonNotice(SID, true, deps())).toContain("the daemon is not running");
    expect(companionKeyHeld(deps())).toBe(false);
  });

  it("announces a lapse once, and the recovery once", () => {
    writeLease({});
    expect(daemonNotice(SID, true, deps())).toBeNull();
    writeLease({ expires_at: now / 1000 - 1 });
    expect(daemonNotice(SID, true, deps())).toContain("the daemon is not responding, so recording is back with you");
    expect(daemonNotice(SID, true, deps())).toBeNull();
    writeLease({});
    writeRuntime({ manual_flag: true });
    expect(daemonNotice(SID, true, deps())).toBe(DAEMON_LIVE_NOTICE);
    expect(daemonNotice(SID, true, deps())).toBeNull();
  });

  it.each([
    ["a CLI that takes --manual", { manual_flag: true }, "--manual"],
    ["this machine's own CLI", { manual_flag: true, machine: machineKeyFor(machineId()) }, "--manual"],
    ["another machine's CLI on a shared home", { manual_flag: true, machine: "another" }, "--directed"],
    ["a removed CLI's record", { manual_flag: true, python: "/gone/bin/python" }, "--directed"],
    ["an older CLI", { cli_version: "0.900.0" }, "--directed"],
    ["no readable runtime.json", null, "--directed"],
  ])("names the flag as the installed CLI takes it: %s", (_name, runtime, flag) => {
    if (runtime) writeRuntime(runtime);
    writeLease({ expires_at: now / 1000 - 1 });
    daemonNotice(SID, true, deps());
    writeLease({});
    const outage = { ...realOutageDeps(deps().env), platform: "linux" as const };
    for (const text of [daemonNotice(SID, true, deps()), makeDaemonDownLine("unauthorized", [], SID, outage)]) {
      expect(text?.match(/--(?:manual|directed)\b/g)).toEqual([flag]);
    }
  });

  it("clears its record when the session leaves the daemon state", () => {
    writeLease({});
    daemonNotice(SID, true, deps());
    const record = join(sessions(), `${SID}.writer-notified`);
    expect(existsSync(record)).toBe(true);
    expect(daemonNotice(SID, false, deps())).toBeNull();
    expect(existsSync(record)).toBe(false);
  });

  it("reads the record the Python guard writes", () => {
    writeLease({ reason: "unauthorized" });
    mkdirSync(sessions(), { recursive: true });
    writeFileSync(join(sessions(), `${SID}.writer-notified`), JSON.stringify({ status: "degraded", prompts: 3 }));
    expect(daemonNotice(SID, true, deps())).toBeNull();
  });
});

/** THE table both copies answer (`agent/tests/fixtures/daemon_outage_cases.json`; Python's half:
 * `agent/tests/test_companion_pi_parity.py`, which builds the same files). */
const OUTAGE_CASES: { cases: OutageCase[] } = JSON.parse(
  readFileSync(new URL("../../../tests/fixtures/daemon_outage_cases.json", import.meta.url), "utf-8"),
);
/** No process has this pid: a lock or pid file naming a process that ended. */
const DEAD_PID = 1073741824;
const CASE_SID = "outage-case";

/** F6's corrupt pid files (`bad_utf8` … `empty`) read as can't tell. */
type PidLine = "alive" | "reused" | "dead" | "bad_utf8" | "not_a_number" | "huge" | "negative" | "zero" | "empty" | "bad_utf8_start" | "padded" | "bom" | "replacement";

interface OutageCase {
  name: string;
  lease?: { reason?: string; expires_in: number; renewed_ago?: number; pid?: "alive" | "dead" | "huge" };
  stamp?: { state: string; ago: number };
  update_hold_released_ago?: number;
  /** `<sid>.unrecorded`: `probe session state on` could not start recording the chat this long ago. */
  unrecorded_ago?: number;
  state_ago?: number;
  update_hold_ago?: number;
  update_hold_owner?: "alive" | "dead" | "reused" | "none" | "unreadable" | "huge";
  update_hold_name?: "workers.hold" | "update.barrier";
  update_hold_folder?: "root";
  handover_ask_ago?: number;
  service_pid?: PidLine;
  watcher_pid?: PidLine;
  service_root_unreadable?: "not_a_folder" | "denied";
  pid_namespace?: "child" | "unreadable";
  service_pidns?: "own" | "other" | "stale";
  root_lock?: "empty" | "blank";
  /** FU1: another computer's `service.lock` in `m2`, on the same home. */
  other_service_pid?: PidLine;
  /** FU1: another computer's fresh `workers.hold` in `m2`, its owner alive. */
  other_update_hold_ago?: number;
  /** FU1: that hold's owner, as `update_hold_owner`'s (`alive` by default). */
  other_update_hold_owner?: "alive" | "dead";
  /** FU1: another computer's folder at the hostname's key (this computer's second candidate lock), not `m2`. */
  other_folder?: "hostname_key";
  /** FU1: this computer's folder is not there (an id misread names a key with no folder). */
  own_folder?: "missing";
  /** FU1: a lock in a copy's own service root (`PROBE_SERVICE_ROOT`, D13), never the machine's service. */
  copy_root_service_pid?: PidLine;
  key_held?: boolean;
  /** The `ended_kind` of the chat's ended row in this computer's `recorders.json` (B6). */
  kept_down?: string;
  /** The chat is in this computer's `recorders.json`'s `sessions`: the service records it now (B6); `stale`: in
   * `m2`'s, another computer's folder, no live service there. */
  recorded?: boolean | "stale" | "root";
  probe_on_restart?: boolean;
  expect: string | null;
  needs_person?: boolean;
}

describe("getDaemonOutage", () => {
  let root: string;
  beforeEach(() => {
    root = mkdtempSync(join(tmpdir(), "probe-outage-"));
  });
  afterEach(() => {
    rmSync(root, { recursive: true, force: true });
  });

  // A process's start time is read from /proc, which macOS has not: its `alive` and `reused` cases are Linux's.
  const hasProc = existsSync("/proc/self/stat");
  const needsProc = (c: OutageCase) => [c.service_pid, c.watcher_pid, c.other_service_pid, c.copy_root_service_pid]
    .some((pid) => pid === "alive" || pid === "reused");
  it.each(OUTAGE_CASES.cases.map((c) => [c.name, c] as const))("decides %s as session_marker does", (_name, c) => {
    if (needsProc(c) && !hasProc) return;
    if (c.pid_namespace === "unreadable" && process.platform !== "linux") return; // Linux's case: elsewhere no /proc
    const at = Date.now() / 1000;
    const state = join(root, ".local", "state", "probe");
    const sessions = join(state, "sessions");
    const env = {
      HOME: root,
      XDG_STATE_HOME: join(root, ".local", "state"),
      PROBE_CONFIG_PATH: join(root, "config.json"),
      PROBE_TAP_WATCHER_DIR: join(root, "watch"),
    };
    // This computer's own machine folder, as the machine's first key names it (FU1); `m2` (or the hostname's key) is
    // another computer's.
    const ownKey = basename(dirname(serviceLockFile(env)));
    const service = join(state, "service", ownKey);
    const otherKey = c.other_folder === "hostname_key" ? machineKeyFor(hostname() || "localhost") : "m2";
    if (otherKey === ownKey) return; // no machine id here: the hostname's key is this computer's own
    const other = join(state, "service", otherKey);
    for (const folder of [sessions, other, join(state, "daemon"), join(root, "watch")]) mkdirSync(folder, { recursive: true });
    if (c.own_folder !== "missing") mkdirSync(service, { recursive: true });
    const write = (path: string, text: string | Buffer, ago?: number) => {
      writeFileSync(path, text);
      if (ago !== undefined) utimesSync(path, at - ago, at - ago);
    };
    const startOf = () => {
      const stat = readFileSync(`/proc/${process.pid}/stat`, "utf-8");
      return stat.slice(stat.lastIndexOf(")") + 2).split(/\s+/)[19];
    };
    const lines = {
      alive: `${process.pid} ${hasProc ? startOf() : "1"}`, // no /proc (macOS): a live pid's start reads as unknown
      reused: `${process.pid} 1`,
      dead: `${DEAD_PID} 0`,
      // F6: as tests/test_companion_pi_parity.py's CORRUPT_PID_LINES.
      not_a_number: "abc 1",
      huge: "99999999999999999999 1",
      negative: "-5 1",
      zero: "0 1",
      empty: "",
      padded: "00000000001 1",
      bom: `\ufeff${DEAD_PID} 0`,
      replacement: `${DEAD_PID} 0\uFFFD`,
    };
    const pidFile = (kind: PidLine) =>
      kind === "bad_utf8" ? Buffer.from([0xff, 0xfe, 0x20, 0x31, 0x0a])
        : kind === "bad_utf8_start" ? Buffer.concat([Buffer.from(`${DEAD_PID} `), Buffer.from([0xff, 0x0a])])
          : `${lines[kind]}\n`;
    write(join(sessions, `${CASE_SID}.state`), "daemon", c.state_ago ?? 0);
    if (c.lease) {
      write(join(sessions, `${CASE_SID}.writer`), JSON.stringify({
        v: 1, writer: "daemon", pid: c.lease.pid ? { alive: process.pid, dead: DEAD_PID, huge: 2 ** 31 }[c.lease.pid] : 1,
        expires_at: at + c.lease.expires_in,
        renewed_at: at - (c.lease.renewed_ago ?? 0), reason: c.lease.reason ?? null,
      }));
    }
    if (c.stamp) write(join(sessions, `${CASE_SID}.worker`), JSON.stringify({ state: c.stamp.state, at: at - c.stamp.ago }));
    if (c.unrecorded_ago !== undefined) {
      write(join(sessions, `${CASE_SID}.unrecorded`), JSON.stringify({ reason: "no agent process", at: at - c.unrecorded_ago }));
    }
    if (c.update_hold_ago !== undefined) {
      // As the service writes it (`barrier._write`): its owner's `<pid> <start>`.
      const owner = c.update_hold_owner ?? "alive";
      const hold: Record<string, unknown> = { token: "t", created_at: at - c.update_hold_ago };
      if (owner !== "none") {
        const [pid, start] = lines[owner === "unreadable" ? "alive" : owner].split(" ");
        Object.assign(hold, { pid: Number(pid), start_time: start });
      }
      // `root`: the service root, never read (F1 N1).
      const holdFolder = c.update_hold_folder === "root" ? join(state, "service") : service;
      write(join(holdFolder, c.update_hold_name ?? "workers.hold"), JSON.stringify(hold), c.update_hold_ago);
    }
    if (c.other_update_hold_ago !== undefined) {
      const [pid, start] = lines[c.other_update_hold_owner ?? "alive"].split(" ");
      const hold = { token: "t", created_at: at - c.other_update_hold_ago, pid: Number(pid), start_time: start };
      write(join(other, "workers.hold"), JSON.stringify(hold), c.other_update_hold_ago);
    }
    if (c.other_service_pid) write(join(other, "service.lock"), pidFile(c.other_service_pid));
    if (c.copy_root_service_pid) {
      const copyRoot = join(state, "service", "copies", "x");
      mkdirSync(join(copyRoot, ownKey), { recursive: true });
      write(join(copyRoot, ownKey, "service.lock"), pidFile(c.copy_root_service_pid));
      Object.assign(env, { PROBE_SERVICE_ROOT: copyRoot });
    }
    if (c.update_hold_released_ago !== undefined) write(join(service, "workers.released"), "", c.update_hold_released_ago);
    if (c.handover_ask_ago !== undefined) write(join(state, "daemon", `${CASE_SID}.handover`), "", c.handover_ask_ago);
    // A leftover lock in the service root: never read (F1 N1).
    if (c.root_lock) write(join(state, "service", "service.lock"), { empty: "", blank: "  \n" }[c.root_lock]);
    if (c.service_pid) write(join(service, "service.lock"), pidFile(c.service_pid));
    // `/proc/self/ns/pid` reads the case's namespace (a sandbox's own /proc: `pid_namespace`), whatever runs the test.
    const namespace = c.pid_namespace === "child" ? "pid:[4026532999]" : "pid:[4026531836]";
    if (c.service_pidns && c.service_pid) {
      const named = c.service_pidns === "stale" ? `${process.pid} 1` : lines[c.service_pid as Exclude<PidLine, "bad_utf8" | "bad_utf8_start">];
      write(join(service, "service.pidns"), `${named} ${c.service_pidns === "other" ? "pid:[4026533111]" : namespace}\n`);
    }
    if (c.kept_down !== undefined || c.recorded) {
      const dormant = c.kept_down !== undefined ? [{ sid: CASE_SID, ended_kind: c.kept_down }] : [];
      const folder = c.recorded === "stale" ? other : c.recorded === "root" ? join(state, "service") : service;
      mkdirSync(folder, { recursive: true });
      write(join(folder, "recorders.json"), JSON.stringify({ v: 1, dormant, sessions: c.recorded ? [{ sid: CASE_SID }] : [] }));
    }
    if (c.watcher_pid) write(join(root, "watch", `probe-research-tap-watcher-${CASE_SID}.pid`), pidFile(c.watcher_pid));
    write(join(root, "config.json"), JSON.stringify(c.key_held ? { companion_token: "key" } : {}));
    if (c.service_root_unreadable === "not_a_folder") {
      // A file where the folder goes: it won't list as one for root either (a chmod 0 folder does for root).
      rmSync(join(state, "service"), { recursive: true, force: true });
      writeFileSync(join(state, "service"), "");
    }
    const real = realOutageDeps(env);
    const fail = (code: string) => Object.assign(new Error(code), { code });
    const readLink = (path: string) => {
      if (path !== "/proc/self/ns/pid") return real.readLink(path);
      if (c.pid_namespace === "unreadable") throw fail("ENOENT"); // an unshared namespace without its own /proc
      return namespace;
    };
    // A chmod 0 folder fails with EACCES for anyone but root: faked, so it holds as root too.
    const listDir = (path: string) => {
      if (c.service_root_unreadable === "denied" && path === join(state, "service")) throw fail("EACCES");
      return real.listDir(path);
    };
    // A hold that won't read (EACCES, `update_hold_owner: unreadable`), or anything in a service folder that won't
    // list (`denied`, as a chmod 0 folder): faked, so it holds as root too.
    const hold = join(service, c.update_hold_name ?? "workers.hold");
    const readHold = (path: string) => {
      if (c.update_hold_owner === "unreadable" && path === hold) throw fail("EACCES");
      if (c.service_root_unreadable === "denied" && path.startsWith(join(state, "service") + "/")) throw fail("EACCES");
      return real.readFileSync(path);
    };
    const deps = { ...real, readLink, listDir, readFileSync: readHold, now: () => at * 1000 };
    expect(getDaemonOutage(CASE_SID, deps)).toBe(c.expect);
    // The footer's rule is the notices' (`isDaemonStarting`, `is_daemon_starting`): no worker holds the lease (none,
    // or one released `stopped`: D1b).
    const isUnheld = c.lease === undefined || c.lease.reason === "stopped";
    expect(isDaemonStarting(CASE_SID, deps)).toBe(isUnheld && c.expect === null && Boolean(c.key_held));
    // The footer's note and its cause (`getLineOutage`, `get_line_outage`): the outage, or a keyless chat with no
    // worker at once.
    const lineOutage = c.expect ?? (isUnheld && !c.key_held ? "unauthorized" : null);
    expect(getLineOutage(CASE_SID, deps)).toBe(lineOutage);
    // D7: whether an auto chat switches for this outage.
    if (c.needs_person !== undefined) expect(needsPerson(CASE_SID, c.expect, deps)).toBe(c.needs_person);
    // B6: whether `/probe on` is the fix.
    if (c.probe_on_restart !== undefined) expect(canProbeOnRestart(CASE_SID, c.expect, deps)).toBe(c.probe_on_restart);
  });
});

describe("on Windows (F4)", () => {
  it("knows the Probe service down, can't check a watcher, and never promises `/probe on` or `doctor --send`", () => {
    // The Probe service never runs on Windows (service-only D16): its lock proves nothing there.
    const root = mkdtempSync(join(tmpdir(), "probe-windows-"));
    try {
      const state = join(root, ".local", "state");
      const env = { HOME: root, XDG_STATE_HOME: state, PROBE_TAP_WATCHER_DIR: join(root, "watch") };
      const sessionsDir = join(state, "probe", "sessions");
      const service = dirname(serviceLockFile(env)); // this computer's own (FU1)
      for (const folder of [sessionsDir, service, join(root, "watch")]) mkdirSync(folder, { recursive: true });
      const at = Date.now() / 1000;
      writeFileSync(join(sessionsDir, `${SID}.state`), "daemon");
      writeFileSync(join(sessionsDir, `${SID}.writer`), JSON.stringify({
        v: 1, writer: "daemon", pid: 2 ** 22 + 12345, expires_at: at - 10, renewed_at: at - 70, reason: null,
      }));
      writeFileSync(join(service, "service.lock"), `${process.pid} 1\n`);
      const windows = { ...realOutageDeps(env), platform: "win32" as NodeJS.Platform };
      expect(getDaemonOutage(SID, windows)).toBe("service_down");
      expect(needsPerson(SID, "service_down", windows)).toBe(true);
      const line = makeDaemonDownLine("expired", [], SID, windows);
      expect(line).toContain(`Fix: ${DAEMON_WINDOWS_FIX}.`);
      expect(line).not.toContain("doctor --send");
      expect(line).not.toContain("/probe on");
      expect(line.endsWith("your agent records and files them.")).toBe(true);
      writeFileSync(join(root, "watch", `probe-research-tap-watcher-${SID}.pid`), `${process.pid}\n`);
      expect(getDaemonOutage(SID, windows)).toBe("expired"); // a watcher there can't be checked: never down on a guess
    } finally {
      rmSync(root, { recursive: true, force: true });
    }
  });
});
