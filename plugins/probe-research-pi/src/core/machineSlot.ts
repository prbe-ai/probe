/**
 * Which key in a shared Probe config is this computer's (F1 D22): a port of the reader rule in
 * `agent/src/probe/foundation/machine_slot/machine_slot.py`. A home folder can be shared by many computers (cluster
 * nodes, containers mounting `~/.config`), and the server takes a machine key only from its own computer, so each
 * keeps its key in `contexts.<ctx>.machines.<its machine id>`. `agent/tests/test_machine_slot_parity.py` runs this
 * and the Python rule on one fixture table.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { getDeviceFile } from "./deviceIdentity.js";
import { getTokenFingerprint, MACHINE_TOKEN_KIND, TOKEN_KIND_KEY, TOKEN_SHA256_KEY } from "./machineKey.js";
import type { PathEnv } from "./paths.js";

/** Context key: `{<device_instance_id>: {<SLOT_FIELDS>}}`, one key slot per computer on a shared home. */
export const MACHINES_KEY = "machines";
/** Context key: the computer the top-level `token` belongs to (absent: not yet known). */
export const TOKEN_DEVICE_KEY = "token_device";
export const TOKEN_KEY = "token";
/** What a slot holds: the key and the records tied to that one key. Everything else in a context is shared. */
export const SLOT_FIELDS = [
  TOKEN_KEY,
  "token_kind",
  "token_sha256",
  "machine_key_daemon",
  "machine_key_refused",
  "machine_key_done",
  "machine_key_restart",
  "identity",
] as const;

/** How a self-hosted server's key ends, and a run's own key starts (`machine_slot.SELF_HOSTED_TAG`). */
export const SELF_HOSTED_TAG = "-selfhosted";
const RUN_TOKEN_PREFIX = "probe_run_";
/** Every context field that holds a key a request can carry. */
export const KEY_FIELDS = [TOKEN_KEY, "mcp_token", "service_token", "ingest_token", "companion_token"] as const;
/** Our domains: a self-hosted key goes to no host of theirs. */
export const OUR_DOMAINS = ["prbe.ai", "useprobe.ai"] as const;
/** What each self-hosted server said it is, beside the machine id (`sdk/settings/deployment`, which writes it). */
export const DEPLOYMENTS_FILENAME = "deployments.json";
/** The document's `operator` for one (`contracts/probe_contracts/deployment` `Operator`). */
const SELF_HOSTED_OPERATOR = "self_hosted";
/** The API a context that names none uses. */
const HOSTED_SERVER = "https://api.prbe.ai";

/** Where this computer's key sits in one context. */
export const KeyPlace = {
  Slot: "slot",
  TopLevel: "top_level",
  None: "none",
} as const;
export type KeyPlaceValue = (typeof KeyPlace)[keyof typeof KeyPlace];

type Context = Record<string, unknown>;

const isObject = (value: unknown): value is Context =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function hasToken(context: Context): boolean {
  const token = context[TOKEN_KEY];
  return typeof token === "string" && token.trim().length > 0;
}

/** Is the context's top-level `token` marked as a machine key (its kind and its own fingerprint)? */
export function isMachineMarked(context: Context): boolean {
  if (!hasToken(context)) return false;
  const token = (context[TOKEN_KEY] as string).trim();
  return context[TOKEN_KIND_KEY] === MACHINE_TOKEN_KIND && context[TOKEN_SHA256_KEY] === getTokenFingerprint(token);
}

/** This computer's slot when it holds a key, else null. */
export function getSlot(context: Context, deviceId: string | null): Context | null {
  const machines = context[MACHINES_KEY];
  if (!deviceId || !isObject(machines) || !Object.prototype.hasOwnProperty.call(machines, deviceId)) return null;
  const slot = machines[deviceId];
  return isObject(slot) && hasToken(slot) ? { ...slot } : null;
}

/** The reader rule: this id's slot; else the top-level key when it is not machine-marked (a legacy `api` key,
 * shared), or its `token_device` is absent or this id; else none (this computer is not signed in). */
export function findKeyPlace(context: Context, deviceId: string | null): KeyPlaceValue {
  if (getSlot(context, deviceId) !== null) return KeyPlace.Slot;
  if (!hasToken(context)) return KeyPlace.None;
  const owner = context[TOKEN_DEVICE_KEY];
  if (!isMachineMarked(context) || !owner || owner === deviceId) return KeyPlace.TopLevel;
  return KeyPlace.None;
}

/** The context as this computer reads it: its own key and that key's records (`SLOT_FIELDS`), the shared rest.
 * No other computer's slot is in it. */
export function pickMachineCredentials(context: Context, deviceId: string | null): Context {
  const shared: Context = { ...context };
  delete shared[MACHINES_KEY];
  const place = findKeyPlace(context, deviceId);
  if (place === KeyPlace.TopLevel) return shared;
  for (const field of SLOT_FIELDS) delete shared[field];
  if (place === KeyPlace.Slot) {
    // Only the slot's own fields: a stray `base_url` in a slot never redirects a key.
    const slot = getSlot(context, deviceId) ?? {};
    for (const field of SLOT_FIELDS) if (field in slot) shared[field] = slot[field];
  }
  return shared;
}

/** Does the context hold a key this computer does not read (another computer's slot or top-level key)? */
export function hasOtherMachineKey(context: Context, deviceId: string | null): boolean {
  const machines = context[MACHINES_KEY];
  if (isObject(machines)
    && Object.entries(machines).some(([name, slot]) => name !== deviceId && isObject(slot) && hasToken(slot))) {
    return true;
  }
  return hasToken(context) && findKeyPlace(context, deviceId) !== KeyPlace.TopLevel;
}

/** Does the context say which computer a key belongs to (slots, or a known top-level owner)? Without either, every
 * computer reads the context as it is and no machine id need be read. */
export function hasMachineSlots(context: Context): boolean {
  return MACHINES_KEY in context || TOKEN_DEVICE_KEY in context;
}

/** Is `url` on one of our own hosts, whatever its scheme, port, path or spelling? Only ever refuses a key. */
export function isOurAddress(url: unknown): boolean {
  if (typeof url !== "string" || !url.trim()) return false;
  const text = url.trim();
  try {
    const host = new URL(text.includes("://") ? text : `http://${text}`).hostname.toLowerCase().replace(/\.+$/, "");
    return OUR_DOMAINS.some((domain) => host === domain || host.endsWith(`.${domain}`));
  } catch {
    return false;
  }
}

/** The server a run's own key says it is from (its `iss`), "" when it says none. */
function getRunTokenIssuer(token: string): string {
  const parts = token.slice(RUN_TOKEN_PREFIX.length).split(".");
  if (parts.length !== 3) return "";
  try {
    const claims: unknown = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
    return isObject(claims) && typeof claims.iss === "string" ? claims.iss : "";
  } catch {
    return "";
  }
}

/** Did a self-hosted server mint `key`: by its tag, or for a run's own key by the server it names? */
export function isSelfHostedKey(key: unknown): boolean {
  if (typeof key !== "string") return false;
  const text = key.trim();
  if (!text.startsWith(RUN_TOKEN_PREFIX)) return text.endsWith(SELF_HOSTED_TAG);
  const issuer = getRunTokenIssuer(text);
  return issuer.includes("://") && !isOurAddress(issuer);
}

/** One spelling per server: `machine_slot.normalize_server` (scheme and host lower case, no trailing slash). */
export function getServerKey(url: string): string {
  const parts = /^([A-Za-z][A-Za-z0-9+.-]*:\/\/[^/?#]*)(.*)$/.exec(url.trim().replace(/\/+$/, ""));
  if (!parts) return url.trim();
  const root = parts[1].toLowerCase();
  return (root.startsWith("https:") ? root.replace(/:443$/, "") : root) + parts[2];
}

/** What the server at `url` last said of itself, as the CLI saved it (`GET /v1/deployment`); `{}` when never asked. */
export function loadServerDocument(env: PathEnv, url: string): Context {
  try {
    const data: unknown = JSON.parse(readFileSync(join(dirname(getDeviceFile(env)), DEPLOYMENTS_FILENAME), "utf-8"));
    const servers = isObject(data) && isObject(data.servers) ? data.servers : {};
    const entry = servers[getServerKey(url)];
    return isObject(entry) && isObject(entry.document) ? entry.document : {};
  } catch {
    return {};
  }
}

/** Did `server` say it is self-hosted when a command last asked it? No request. False for ours, for a proxy before
 * ours, and for one never asked. */
export function isKnownSelfHosted(server: unknown, env: PathEnv): boolean {
  if (typeof server !== "string" || !server.trim() || isOurAddress(server)) return false;
  return loadServerDocument(env, server).operator === SELF_HOSTED_OPERATOR;
}

/** May `key` go to `server`? Not a self-hosted key to one of our addresses: one that says so itself, or one saved in
 * `context` for a server that said it is self-hosted. Nor a hosted key saved in `context` to a server that said so. A
 * hosted key goes to any other address the person typed, and one saved beside a proxy's address still goes to ours. */
export function canSendKey(key: unknown, server: unknown, context: Context | null = null,
  env: PathEnv = process.env): boolean {
  if (typeof key !== "string" || !key.trim()) return true;
  const isOurs = isOurAddress(server);
  if (isSelfHostedKey(key)) return !isOurs;
  const isSaved = KEY_FIELDS.some((field) => {
    const saved = context?.[field];
    return typeof saved === "string" && saved.trim() === key.trim();
  });
  if (!isSaved) return true;
  const isHomeSelfHosted = isKnownSelfHosted(context?.base_url, env);
  return isOurs ? !isHomeSelfHosted : isHomeSelfHosted || !isKnownSelfHosted(server, env);
}

/** The context without the keys that may not go to `server` (default: its own address, ours when it names none). */
export function dropForeignKeys(context: Context, server?: string, env: PathEnv = process.env): Context {
  const home = context.base_url;
  const target = server || (typeof home === "string" && home.trim() ? home : HOSTED_SERVER);
  const kept = { ...context };
  for (const field of KEY_FIELDS) if (field in kept && !canSendKey(kept[field], target, context, env)) delete kept[field];
  return kept;
}
