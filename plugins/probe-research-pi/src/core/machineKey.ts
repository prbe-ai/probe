/**
 * This machine's one key (one-machine-key plan, PR5): how pi tells it apart in the probe CLI's config, and the
 * limit every request pi makes with it carries.
 *
 * Restates `agent/src/probe/sdk/settings/machine_key.py` (`load_machine_key`, the mark's keys) and
 * `probe.foundation.key_limit` (`X-Probe-Key-Limit`, `read`); `agent/tests/test_pi_core_parity.py` holds them
 * equal. The machine key may write, so every MCP request carries a limit: the MCP bridge sends it with `read`
 * (`probe-mcp-headers` does the same), and the tap, which uploads with it, sends its own `daemon` limit. One read
 * goes without one: the server notices (`serverNotices.ts`, `GET /v1/client/messages`) send the config's `token`
 * bare, as the Python SDK's notices reader does (`sdk/delivery/transport/notices.py`); an unlimited machine key
 * can do what the `api` key it replaced could.
 */

import { createHash } from "node:crypto";

/** The context keys a sign-in writes beside `token` once it is the machine key. */
export const TOKEN_KIND_KEY = "token_kind";
export const TOKEN_SHA256_KEY = "token_sha256";
export const MACHINE_TOKEN_KIND = "machine";
/** Hex characters of sha256(token) the mark keeps. */
export const FINGERPRINT_HEX_LEN = 16;

/** `probe.foundation.key_limit.LIMIT_HEADER`. */
export const KEY_LIMIT_HEADER = "X-Probe-Key-Limit";
/** `KeyLimit.READ`: the old mcp key's rules (read only). */
export const READ_KEY_LIMIT = "read";

/** `machine_key.get_token_fingerprint`: the first 16 hex characters of the token's sha256. */
export function getTokenFingerprint(token: string): string {
  return createHash("sha256").update(token, "utf8").digest("hex").slice(0, FINGERPRINT_HEX_LEN);
}

/**
 * `machine_key.load_machine_key`: the context's `token` when it is marked as the machine key (`token_kind`
 * "machine" and `token_sha256` its fingerprint), else null. A plain `token` (no mark) is never this: an older CLI
 * that wrote another `token` and left the mark behind does not turn its key into the machine key.
 */
export function loadMachineKey(context: Record<string, unknown>): string | null {
  const token = typeof context.token === "string" ? context.token.trim() : "";
  if (!token || context[TOKEN_KIND_KEY] !== MACHINE_TOKEN_KIND) return null;
  return context[TOKEN_SHA256_KEY] === getTokenFingerprint(token) ? token : null;
}
