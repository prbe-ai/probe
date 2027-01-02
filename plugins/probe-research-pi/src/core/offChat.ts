/**
 * Is Probe off for this chat, from this computer's files alone: what pi's footer says while the Probe service gives no
 * reading (an off chat says off whatever the service does). A port of `session_marker.render_off_chat` and the rules
 * it reads; both answer `agent/tests/fixtures/off_chat_cases.json`.
 */

import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { loadActiveContext } from "./activeContext.js";
import { MCP_TOKEN_ENV, probeConfigPath, sessionsDir, type PathEnv } from "./paths.js";
import { ProbeState, renderOffFooter, type ProbeStateValue } from "./trackingState.js";
import { STATE_SUFFIX } from "./turnSignal.js";

type Json = Record<string, unknown>;

/** `session_marker.valid_session_id`: safe to use as a file name. */
const SESSION_ID = /^[A-Za-z0-9._:-]{8,200}$/;
/** `session_marker.TRACKING_*_VALUES`: the spellings a person types. */
const ON_WORDS: ReadonlySet<string> = new Set(["on", "1", "true", "yes", "enabled"]);
const OFF_WORDS: ReadonlySet<string> = new Set(["off", "0", "false", "no", "disabled"]);
const READ_WORDS: ReadonlySet<string> = new Set(["read", "read-only", "readonly", "read_only", "ro"]);
const STATES: ReadonlySet<string> = new Set(Object.values(ProbeState));
/** `session_marker._SOURCE_SLACK_S`: a `.state` this much newer than its stamp was moved after it. */
const SOURCE_SLACK_MS = 2_000;

/** The footer of a chat Probe is off for; null for any other, and where it cannot be told (a state word this copy does
 * not know, a file that does not read, no key on this computer). Never throws. */
export function getOffFooter(sessionId: string, env: PathEnv = process.env): string | null {
  try {
    const config = loadConfig(env);
    if (config === null || !isSignedIn(env) || isStoredStateUnknown(sessionId, env)) return null;
    const state = loadSessionState(sessionId, env) ?? resolveStateDefault(config, env);
    return state === ProbeState.Off ? renderOffFooter({ isManual: !isAutoChat(sessionId, config, env) }) : null;
  } catch {
    return null;
  }
}

/** A Probe key for this computer: pi's own environment's, or the saved sign-in's. */
function isSignedIn(env: PathEnv): boolean {
  if (env.PROBE_TOKEN || env[MCP_TOKEN_ENV]) return true;
  const context = loadActiveContext({ env, readFileSync: (path) => readFileSync(path, "utf8") });
  return Boolean(context.token || context.mcp_token);
}

/** The config file, {} without one, null when it exists and cannot be read (or is no file: a read of a pipe waits). */
function loadConfig(env: PathEnv): Json | null {
  const path = probeConfigPath(env);
  if (!existsSync(path)) return {};
  try {
    if (!statSync(path).isFile()) return null;
    const data: unknown = JSON.parse(readFileSync(path, "utf8"));
    return isJsonObject(data) ? data : null;
  } catch {
    return null;
  }
}

function isJsonObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function getDefaults(config: Json): Json {
  return isJsonObject(config.defaults) ? config.defaults : {};
}

/** One of the chat's files, trimmed, or null when it is not there. Throws when it is there and does not read: the
 * chat may be recorded, so it is never taken for undecided (`getOffFooter` then says nothing). */
function loadChatFile(sessionId: string, suffix: string, env: PathEnv): string | null {
  try {
    return readFileSync(join(sessionsDir(env), sessionId + suffix), "utf8").trim();
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw err;
  }
}

/** When one of the chat's files was last written, or null. */
function loadChatFileTime(sessionId: string, suffix: string, env: PathEnv): number | null {
  try {
    return statSync(join(sessionsDir(env), sessionId + suffix)).mtimeMs;
  } catch {
    return null;
  }
}

/** `session_marker.normalize_state`. */
function normalizeState(raw: unknown): ProbeStateValue | null {
  if (typeof raw !== "string") return null;
  const word = raw.trim().toLowerCase();
  if (STATES.has(word)) return word as ProbeStateValue;
  if (READ_WORDS.has(word)) return ProbeState.ReadOnly;
  if (OFF_WORDS.has(word)) return ProbeState.Off;
  return ON_WORDS.has(word) ? ProbeState.Full : null;
}

/** `session_marker._legacy_state_from_tracking`: the two-valued setting's `off` always meant "stop recording", read. */
function parseOldTracking(raw: unknown): ProbeStateValue | null {
  const word = typeof raw === "string" ? raw.trim().toLowerCase() : raw;
  if (word === true || (typeof word === "string" && ON_WORDS.has(word))) return ProbeState.Full;
  return word === false || (typeof word === "string" && OFF_WORDS.has(word)) ? ProbeState.ReadOnly : null;
}

/** `session_marker.is_stored_state_unknown`. */
function isStoredStateUnknown(sessionId: string, env: PathEnv): boolean {
  if (!SESSION_ID.test(sessionId)) return false;
  const raw = loadChatFile(sessionId, STATE_SUFFIX, env);
  return Boolean(raw) && normalizeState(raw) === null;
}

/** `session_marker.session_state`: the chat's own decision, the older files' included; null when nobody made one. */
function loadSessionState(sessionId: string, env: PathEnv): ProbeStateValue | null {
  if (!SESSION_ID.test(sessionId)) return null;
  const stored = loadChatFile(sessionId, STATE_SUFFIX, env)?.toLowerCase();
  if (stored !== undefined && STATES.has(stored)) return stored as ProbeStateValue;
  const tracking = loadChatFile(sessionId, ".tracking", env)?.toLowerCase();
  if (tracking === "on") return ProbeState.Full;
  if (tracking === "off") return ProbeState.ReadOnly;
  return loadChatFile(sessionId, ".off", env) === null ? null : ProbeState.ReadOnly;
}

/** `session_marker.resolve_state_default`: what a chat nobody decided for starts in. */
function resolveStateDefault(config: Json, env: PathEnv): ProbeStateValue {
  const defaults = getDefaults(config);
  return normalizeState(env.PROBE_SESSION_STATE) ?? parseOldTracking(env.PROBE_SESSION_TRACKING)
    ?? normalizeState(defaults.session_state) ?? parseOldTracking(defaults.session_tracking)
    ?? (isAutoMachine(config) ? ProbeState.Off : ProbeState.Full);
}

/** `session_marker.is_auto_machine`: a control word this copy does not know is manual. */
function isAutoMachine(config: Json): boolean {
  const control = getDefaults(config).session_control ?? null;
  return control === null || (typeof control === "string" && control.trim().toLowerCase() === "auto");
}

/** `session_marker.is_auto_chat`: the main agent sets this chat's switch, and the person has not. */
function isAutoChat(sessionId: string, config: Json, env: PathEnv): boolean {
  if (!SESSION_ID.test(sessionId) || !isAutoMachine(config)) return false;
  if (loadSessionState(sessionId, env) === null) return true;
  const movedMs = loadChatFileTime(sessionId, STATE_SUFFIX, env);
  return isSeededDefault(sessionId, movedMs, env) || (movedMs !== null && hasAgentTurnedOff(sessionId, movedMs, env));
}

/** `session_marker.state_source` is `default`: a source that does not read is the person's. */
function isSeededDefault(sessionId: string, movedMs: number | null, env: PathEnv): boolean {
  const claimedMs = loadChatFileTime(sessionId, ".state-source", env);
  try {
    return claimedMs !== null && loadChatFile(sessionId, ".state-source", env) === "default"
      && (movedMs === null || movedMs <= claimedMs + SOURCE_SLACK_MS);
  } catch {
    return false;
  }
}

/** `session_marker.load_agent_move`, for a move to off made in auto that still stands. */
function hasAgentTurnedOff(sessionId: string, movedMs: number, env: PathEnv): boolean {
  let stamp: unknown;
  try {
    stamp = JSON.parse(loadChatFile(sessionId, ".moved-by", env) ?? "null");
  } catch {
    return false;
  }
  return isJsonObject(stamp) && stamp.by === "agent" && stamp.state === ProbeState.Off && stamp.auto === true
    && typeof stamp.at === "number" && movedMs <= stamp.at * 1000 + SOURCE_SLACK_MS;
}
