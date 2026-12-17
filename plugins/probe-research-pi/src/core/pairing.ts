/**
 * "Is there a token to authenticate with" — the same question
 * `hooks/session-start.sh` asks before it will spawn anything, and the same
 * precedence `tap/config.py`'s `load_token()` uses for pi on the hooks' fast
 * path (`should_ask_server=False`: no network, a kept verdict only).
 * Reimplemented here (not shelled out to Python) so the gate is a synchronous,
 * dependency-free file read: deciding whether to spawn must not itself require
 * finding a Python interpreter or the tap package first.
 *
 * Precedence (one-machine-key plan §3): `PROBE_PI_TAP_TOKEN` env (an explicit
 * override) > this machine's key from the probe CLI config, when the tap may
 * upload with it (`tap/machine_key.py` `load_usable_machine_key`: pi's capture
 * installed and not switched off here, the key's own server, and beside a
 * different paired `.token` only once the tap kept the server's "machine"
 * verdict) > plugin-local `.token` (written by `python -m tap pair`). Nothing
 * else: the probe CLI config's capture key is the one minted for Claude Code,
 * and the server refuses it on any other agent's route, so falling back to it
 * only ever produced a 403 on every upload (decision D3, 2026-09-09).
 *
 * Deliberately narrower than `tap/status.py`: this answers ONLY "is a token
 * configured". It does not contact the network — `tap watch` already
 * self-heals a missing base URL, and asks the server about a `.token` itself.
 */

import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { getTokenFingerprint, loadMachineKey } from "./machineKey.js";
import { readActiveProbeContext } from "./mcpAuth.js";
import { HOSTED_API_URLS } from "./mcpServer.js";
import { pluginDir, SOURCE_ID, tokenFile, TOKEN_ENV, type PathEnv } from "./paths.js";
import { SIGN_IN_HINT } from "./signInHint.js";

/** Where pi's capture token came from. */
export const PairingSource = {
  Env: "env",
  MachineKey: "machine-key",
  DeviceToken: "device-token",
} as const;
export type PairingSourceValue = (typeof PairingSource)[keyof typeof PairingSource];

export type PairingResult =
  | { paired: true; source: PairingSourceValue; detail: string }
  | { paired: false; reason: string };

/** `tap/config.py`: the env base URL, and the pair-time host `tap pair` pins in the plugin's `.config`. */
export const BASE_URL_ENV = "PROBE_BASE_URL";
const PLUGIN_CONFIG_FILE = ".config";
const PINNED_BASE_URL_KEY = "api_base_url";
/** `tap/config.py` `disabled_file`: pi's capture switched off here. */
const DISABLED_FILE = ".disabled";
/** `tap/machine_key.py`: the kept verdict on "may the machine key replace this `.token`?". */
export const OWNER_FILENAME = ".machine_key_owner";
const VERDICT_MACHINE = "machine";

/** A token file's text (trimmed, null when empty or absent) and whether it exists but cannot be read. */
function readToken(path: string): { token: string | null; unreadable: boolean } {
  try {
    const text = readFileSync(path, "utf-8").trim();
    return { token: text.length > 0 ? text : null, unreadable: false };
  } catch (err) {
    return { token: null, unreadable: (err as NodeJS.ErrnoException).code !== "ENOENT" };
  }
}

function readJsonObject(path: string): Record<string, unknown> {
  try {
    const data: unknown = JSON.parse(readFileSync(path, "utf-8"));
    return typeof data === "object" && data !== null && !Array.isArray(data) ? (data as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/** `tap/config.py` `normalize_server`: no trailing slash, scheme and host lower case, https's `:443` dropped. */
export function normalizeServer(url: string | null | undefined): string {
  const text = (url ?? "").trim().replace(/\/+$/, "");
  const parts = /^([A-Za-z][A-Za-z0-9+.-]*):\/\/([^/?#]*)([^?#]*)(?:\?([^#]*))?(?:#(.*))?$/.exec(text);
  if (!parts || !parts[2]) return text;
  const scheme = parts[1].toLowerCase();
  const at = parts[2].lastIndexOf("@");
  const userinfo = at >= 0 ? parts[2].slice(0, at + 1) : "";
  let hostport = parts[2].slice(at + 1).toLowerCase();
  if (scheme === "https" && hostport.endsWith(":443")) hostport = hostport.slice(0, -":443".length);
  const query = parts[4] ? `?${parts[4]}` : "";
  const fragment = parts[5] ? `#${parts[5]}` : "";
  return `${scheme}://${userinfo}${hostport}${parts[3].replace(/\/+$/, "")}${query}${fragment}`;
}

/** `tap/config.py` `is_same_server`: equal as normalized, or both the hosted API under any of its names. */
export function isSameServer(first: string | null | undefined, second: string | null | undefined): boolean {
  const a = normalizeServer(first);
  const b = normalizeServer(second);
  const hosted = HOSTED_API_URLS as readonly string[];
  return a === b || (hosted.includes(a) && hosted.includes(b));
}

/** `tap/config.py` `api_base_url`: env > the pair-time host (beside the plugin's own `.token` only) > CLI config. */
function tapBaseUrl(env: PathEnv, context: Record<string, unknown>, own: string | null): string | null {
  const fromEnv = (env[BASE_URL_ENV] ?? "").trim();
  if (fromEnv) return fromEnv.replace(/\/+$/, "");
  const pinned = readJsonObject(join(pluginDir(env), PLUGIN_CONFIG_FILE))[PINNED_BASE_URL_KEY];
  if (typeof pinned === "string" && pinned.trim() && own !== null) return pinned.trim().replace(/\/+$/, "");
  const persisted = context.base_url;
  return typeof persisted === "string" && persisted.trim() ? persisted.trim().replace(/\/+$/, "") : null;
}

/** `tap/machine_key.py` `is_switched_on`: pi's capture installed here (its state folder) and not switched off. */
function isSwitchedOn(env: PathEnv): boolean {
  try {
    return statSync(pluginDir(env)).isDirectory() && !existsSync(join(pluginDir(env), DISABLED_FILE));
  } catch {
    return false;
  }
}

/** `tap/machine_key.py` `get_verdict(should_ask_server=False)`: did the tap keep "machine" for this key pair? */
function hasMachineVerdict(env: PathEnv, machine: string, paired: string): boolean {
  const record = readJsonObject(join(pluginDir(env), OWNER_FILENAME));
  return (
    record.machine_key === getTokenFingerprint(machine) &&
    record.paired_key === getTokenFingerprint(paired) &&
    record.source === SOURCE_ID &&
    record.verdict === VERDICT_MACHINE
  );
}

/**
 * `tap/machine_key.py` `load_usable_machine_key(own, should_ask_server=False)`: the machine key when the tap
 * uploads with it, else null (the `.token`, if any, keeps shipping).
 */
function loadUsableMachineKey(env: PathEnv, own: string | null, ownUnreadable: boolean): string | null {
  const context = readActiveProbeContext(env);
  const machine = loadMachineKey(context);
  if (machine === null) return null;
  // D26: only to its own server. No API at all (`api_base_url` raises `APIBaseURLUnset`) is no server to match,
  // even when the key's own `base_url` is just as empty.
  const home = context.base_url;
  const server = tapBaseUrl(env, context, own);
  if (server === null || typeof home !== "string" || !isSameServer(server, home)) return null;
  if (!isSwitchedOn(env)) return null;
  // A `.token` this process cannot read is no proof there is none (D17): keep the legacy path.
  if (own === null && ownUnreadable) return null;
  if (own === null || own === machine) return machine;
  return hasMachineVerdict(env, machine, own) ? machine : null;
}

export function checkPairing(env: PathEnv = process.env): PairingResult {
  const envToken = env[TOKEN_ENV];
  if (envToken && envToken.trim()) {
    return { paired: true, source: PairingSource.Env, detail: TOKEN_ENV };
  }

  const devicePath = tokenFile(env);
  const device = readToken(devicePath);
  if (loadUsableMachineKey(env, device.token, device.unreadable) !== null) {
    return { paired: true, source: PairingSource.MachineKey, detail: "this computer's Probe sign-in" };
  }

  if (device.token) {
    return { paired: true, source: PairingSource.DeviceToken, detail: devicePath };
  }

  return {
    paired: false,
    reason:
      `probe-research-pi: not paired — no device token at ${devicePath}, ` +
      `${TOKEN_ENV} is unset, and this computer's Probe sign-in has no key for pi. ` +
      `Pair this device (see the probe-research-pi README) or ${SIGN_IN_HINT}; skipping capture for this session.`,
  };
}
