/**
 * Which Probe MCP the bridge connects to, per credential (plan retire-research-hosts T8): a bearer follows its
 * API's pairing (none beside a self-hosted API), a saved OAuth login keeps the host it was made on, a new login
 * goes to the new name.
 *
 * The hosted names restate `probe.sdk.settings.hosted` (`HOSTED_API_URLS`, `HOSTED_MCP_URLS`, the new name first);
 * `agent/tests/test_hosted_hosts_sync.py` holds them equal. The pairing is `hosted.get_hosted_mcp_url`'s: api.prbe.ai
 * means mcp.prbe.ai, every older API name means mcp.research, so an egress rule naming only the old hosts keeps working.
 */

import { isKnownSelfHosted } from "./machineSlot.js";
import { MCP_URL_ENV, type PathEnv } from "./paths.js";
import { loadLearnedMcpUrl } from "./deployment.js";
import { DEFAULT_BASE_URL } from "./reads.js";

/** Every address of the hosted API, the new name first. */
export const HOSTED_API_URLS = ["https://api.prbe.ai", "https://api.research.prbe.ai", "https://api.platform.prbe.ai"] as const;
/** Every address of the hosted MCP, the new name first. */
export const HOSTED_MCP_URLS = ["https://mcp.prbe.ai/mcp", "https://mcp.research.prbe.ai/mcp"] as const;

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

/** Which OAuth login a connection uses, which decides its MCP (`getLoginMcpUrl`). */
export const McpLogin = {
  /** OAuth tokens already in `oauth.json`: the SDK keys them to the host they were made on. */
  Saved: "saved",
  /** `/probe-mcp-login` with no saved tokens. */
  New: "new",
} as const;
export type McpLoginValue = (typeof McpLogin)[keyof typeof McpLogin];

/**
 * `url`'s host when it is exactly an https root (one trailing slash at most, no port, user, path, query or
 * fragment), else "": `hosted._get_https_host`, so a key is sent only where the CLI would send it.
 */
function getHttpsHost(url: string): string {
  let parsed: URL;
  try {
    parsed = new URL(url.trim().replace(/\/+$/, ""));
  } catch {
    return "";
  }
  if (parsed.protocol !== "https:" || parsed.username || parsed.password || parsed.port) return "";
  if ((parsed.pathname !== "/" && parsed.pathname !== "") || parsed.search || parsed.hash) return "";
  return parsed.hostname;
}

/** The hosted MCP beside a hosted API name, null beside any other (`hosted.get_hosted_mcp_url`). */
export function getHostedMcpUrl(apiUrl: string): string | null {
  const host = getHttpsHost(apiUrl);
  if (!host || !HOSTED_API_URLS.some((url) => getHttpsHost(url) === host)) return null;
  return host === getHttpsHost(HOSTED_API_URLS[0]) ? HOSTED_MCP_URLS[0] : HOSTED_MCP_URLS[1];
}

/** `PROBE_MCP_URL` when set (not blank), else null. */
function getOverrideUrl(env: PathEnv): URL | null {
  const override = env[MCP_URL_ENV];
  return override && override.trim() ? new URL(override.trim()) : null;
}

/**
 * The MCP for a read token whose API is `apiUrl` (the probe config's `base_url`, read with the token; the default
 * API when unset): `PROBE_MCP_URL` when set, else the hosted MCP paired with it, else the one its own server named
 * (`settings.mcp_url`). Null when it named none: a key never goes to an MCP its deployment did not mint it for.
 */
export function getBearerMcpUrl(env: PathEnv, apiUrl: string | undefined): URL | null {
  const override = getOverrideUrl(env);
  if (override) return override;
  const api = apiUrl && apiUrl.trim() ? apiUrl : DEFAULT_BASE_URL;
  const paired = getHostedMcpUrl(api) ?? loadLearnedMcpUrl(env, api);
  return paired ? new URL(paired) : null;
}

/**
 * The MCP for an OAuth login: `PROBE_MCP_URL` when set; a saved login, `savedLoginUrl` (the host it was made on),
 * else the old name (logins saved before the host was recorded were all made there); a new login, the new name.
 * On a computer that uses a server which said it is self-hosted (`apiUrl`), that server's own MCP or null: never a
 * sign-in at ours. Another address may be a proxy before ours, whose people sign in at ours.
 */
export function getLoginMcpUrl(env: PathEnv, login: McpLoginValue, savedLoginUrl?: string, apiUrl?: string): URL | null {
  const override = getOverrideUrl(env);
  if (override) return override;
  if (isKnownSelfHosted(apiUrl, env)) return getBearerMcpUrl(env, apiUrl);
  if (login === McpLogin.New) return new URL(HOSTED_MCP_URLS[0]);
  try {
    if (savedLoginUrl) return new URL(savedLoginUrl);
  } catch {
    // not a URL: the old name, below
  }
  return new URL(HOSTED_MCP_URLS[1]);
}
