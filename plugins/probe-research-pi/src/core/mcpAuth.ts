/**
 * The Probe MCP fast path: "is there already a read bearer token for this
 * device." Mirrors `agent/plugins/probe-research/bin/probe-mcp-headers`
 * exactly — same resolution order, same two config shapes, same env var —
 * because that script is Claude Code's proven-in-production implementation
 * of this exact question, and its own comments record what happens when the
 * order or the shapes are wrong (see the file for the full story: the fast
 * path silently returned nothing on every install the wizard has ever
 * produced, because the read only knew the config file's v1 flat shape and
 * the file has been v2 — named contexts — since the workspace surface
 * landed).
 *
 * Resolution order, from `probe-mcp-headers` (`sdk/settings/machine_key.get_mcp_key`):
 *   1. `PROBE_MCP_TOKEN` env — a shell that already exports it keeps working
 *      untouched (pi passes it through; Claude Code strips it from its helper).
 *   2. This machine's key (the config's `token`, only when the context marks
 *      it: `token_kind` "machine" and `token_sha256` its fingerprint,
 *      `machineKey.ts`).
 *   3. The legacy `mcp_token` key in the probe CLI's config.json, unless a person saved it for another server than
 *      the context names now (`dropMovedMcpToken`).
 * Both config reads take BOTH shapes: v2 (`contexts.<current_context>`,
 * current_context defaulting to "default" exactly like `probe-mcp-headers`'
 * python snippet), and v1 (flat top level).
 *
 * EVERY MCP BEARER READS ONLY. The machine key may write, so whatever token
 * this returns goes out with `X-Probe-Key-Limit: read` beside it on every MCP
 * request (`getBearerHeaders`, where the MCP bridge's `Authorization` is built),
 * exactly as `probe-mcp-headers` sends it on every answer: the hosted MCP
 * forwards the limit to the API. (The server notices read, `serverNotices.ts`,
 * builds its own `Authorization` from the config's `token` with no limit, as
 * the Python SDK's notices reader does: not an MCP request.)
 * A plain `token` that is not marked as the machine key is never read (an
 * older sign-in's key can write), nor the capture key in the same file —
 * the day a read-only MCP client reads a write-scoped credential without its
 * limit is the day it can silently do more than it should.
 *
 * CAVEAT (pi's own: Claude Code strips the variable, pi does not): if the
 * launching shell exports a *stale* `PROBE_MCP_TOKEN`, this re-emits it on
 * every re-resolve and the token can never heal on its own — `probe mcp
 * token set` writes a config the export keeps shadowing. There is nothing
 * this module can do about that; it is surfaced in status/error text instead
 * (see `mcpBridge.ts`) so a researcher who hits it has somewhere to look.
 */

import { readFileSync } from "node:fs";

import { getDeviceHeaders, loadDeviceInstanceId } from "./deviceIdentity.js";
import { getTokenFingerprint, KEY_LIMIT_HEADER, loadMachineKey, READ_KEY_LIMIT } from "./machineKey.js";
import { dropForeignKeys, hasMachineSlots, canSendKey, pickMachineCredentials } from "./machineSlot.js";
import { HOSTED_API_URLS, isSameServer } from "./mcpServer.js";
import { probeConfigPath, MCP_TOKEN_ENV, type PathEnv } from "./paths.js";

export type McpTokenSource = "env" | "probe-cli";

export interface McpBearerToken {
  token: string;
  source: McpTokenSource;
  detail: string;
  /** The probe config's `base_url`, read with the token: the API it belongs to (`getBearerMcpUrl`). */
  baseUrl?: string;
}

/**
 * The probe CLI config file's ACTIVE context as one flat dict, whatever the file
 * shape (v1 or v2), as THIS computer reads it: its own key slot, never another
 * computer's key on a shared home (F1 D22, `machineSlot.ts`); `{}` when it is
 * absent or unreadable. Shared with `workspaceLimit.ts`, `pairing.ts` and
 * `serverNotices.ts`, which read the same context.
 */
export function readActiveProbeContext(env: PathEnv): Record<string, unknown> {
  const path = probeConfigPath(env);
  let raw: string;
  try {
    raw = readFileSync(path, "utf-8");
  } catch {
    return {};
  }
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return {};
  }
  if (typeof data !== "object" || data === null || Array.isArray(data)) return {};
  let flat = data as Record<string, unknown>;
  const contexts = flat.contexts;
  if (typeof contexts === "object" && contexts !== null && !Array.isArray(contexts)) {
    // v2: named contexts. An ABSENT current_context falls back to "default";
    // a current_context naming a context that does not exist resolves to {}
    // (no token), NOT to "default" either — this never hands the MCP a
    // credential for an endpoint the user is not pointed at, in either
    // direction. Verified against the actual behavior (not just the
    // intent) of pairing.ts's readProbeConfigIngestToken, which this
    // mirrors byte-for-byte, and probe-mcp-headers' python snippet.
    const contextsMap = contexts as Record<string, unknown>;
    const current =
      typeof flat.current_context === "string" && flat.current_context ? flat.current_context : "default";
    const active = contextsMap[current];
    flat = typeof active === "object" && active !== null && !Array.isArray(active) ? (active as Record<string, unknown>) : {};
  }
  // No slots and no known key owner: read as it is (the machine id is not even read).
  const own = dropMovedMcpToken(hasMachineSlots(flat) ? pickMachineCredentials(flat, loadDeviceInstanceId(env)) : flat);
  // Nor a self-hosted server's key where the server is ours.
  return dropForeignKeys(own, env.PROBE_BASE_URL?.trim(), env);
}

/**
 * The context without an `mcp_token` a person saved (`probe mcp token set`) for another server than the one the
 * context names now: every reader sends the token to the context's server. A port of
 * `foundation/machine_slot/machine_slot.py` `drop_moved_mcp_token`, held to it by `test_machine_slot_parity.py`.
 */
function dropMovedMcpToken(context: Record<string, unknown>): Record<string, unknown> {
  const { mcp_token: token, mcp_token_person: mark, base_url: home } = context;
  if (typeof token !== "string" || !token.trim() || typeof mark !== "object" || mark === null) return context;
  const { fingerprint, base_url: server } = mark as Record<string, unknown>;
  if (fingerprint !== getTokenFingerprint(token.trim()) || typeof server !== "string" || !server.trim()) return context;
  if (isSameServer(server, typeof home === "string" && home ? home : HOSTED_API_URLS[0])) return context;
  const { mcp_token: _moved, ...rest } = context;
  return rest;
}

/**
 * Resolve a Probe MCP bearer token for this device, or `null` if none is
 * configured. Synchronous and dependency-free — same reasons as
 * `pairing.ts`'s `checkPairing`: deciding whether to attempt a connection
 * must not itself require a CLI, a Python interpreter, or a network call.
 *
 * Call this AGAIN on every connect attempt and again after a 401/403 rather
 * than caching its result — see `mcpBridge.ts` — so a token rotated via
 * the wizard (or a device re-paired) is picked up without
 * restarting the session, matching Claude Code's behaviour.
 */
export function resolveMcpBearerToken(env: PathEnv = process.env): McpBearerToken | null {
  // One read for the token and its API, so a context switch between two reads never pairs them across deployments.
  const flat = readActiveProbeContext(env);
  const baseUrl = typeof flat.base_url === "string" && flat.base_url.trim() ? flat.base_url.trim() : undefined;
  const envToken = env[MCP_TOKEN_ENV];
  if (envToken && envToken.trim()) {
    return { token: envToken.trim(), source: "env", detail: MCP_TOKEN_ENV, baseUrl };
  }

  const machineKey = loadMachineKey(flat);
  if (machineKey) {
    return { token: machineKey, source: "probe-cli", detail: probeConfigPath(env), baseUrl };
  }

  const cliToken = typeof flat.mcp_token === "string" && flat.mcp_token.trim() ? flat.mcp_token.trim() : null;
  if (cliToken) {
    return { token: cliToken, source: "probe-cli", detail: probeConfigPath(env), baseUrl };
  }

  return null;
}

/** The API this computer is signed in to: the active context's, else (signed in nowhere) `PROBE_BASE_URL`; undefined
 * for the hosted one. A hosted sign-in stays one behind a proxy's `PROBE_BASE_URL`. */
export function getSignedInApiUrl(env: PathEnv): string | undefined {
  const { base_url: saved, token } = readActiveProbeContext(env);
  if (typeof saved === "string" && saved.trim()) return saved.trim();
  return token ? undefined : env.PROBE_BASE_URL?.trim() || undefined;
}

/** May `bearer` go to the MCP at `url`: not a self-hosted server's key to ours (`machineSlot.canSendKey`)? */
export function mayUseBearerAt(bearer: McpBearerToken, url: URL, env: PathEnv = process.env): boolean {
  const saved = bearer.source === "env" ? null : { base_url: bearer.baseUrl, token: bearer.token };
  return canSendKey(bearer.token, url.toString(), saved, env);
}

/**
 * What goes on every request made with a resolved bearer: `Authorization` and `X-Probe-Key-Limit: read`, never one
 * without the other (`probe-mcp-headers`' `emit`), and this computer's `X-Probe-Device` (F1 D21: the server takes
 * a machine key only from its own computer). The limit narrows the machine key to reading and leaves a legacy
 * read-only key what it already is.
 */
export function getBearerHeaders(token: string, env: PathEnv = process.env): Record<string, string> {
  return { Authorization: `Bearer ${token}`, [KEY_LIMIT_HEADER]: READ_KEY_LIMIT, ...getDeviceHeaders(env) };
}
