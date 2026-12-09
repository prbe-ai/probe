/**
 * Which Probe MCP the bridge connects to, per credential (plan retire-research-hosts T8): a bearer follows its
 * API's pairing (none beside a self-hosted API), a saved OAuth login keeps the host it was made on, a new login
 * goes to the new name.
 *
 * The hosted names restate `probe.sdk.settings.hosted` (`HOSTED_API_URLS`, `HOSTED_MCP_URLS`, the new name first);
 * `agent/tests/test_hosted_hosts_sync.py` holds them equal. The pairing is `hosted.get_hosted_mcp_url`'s: api.prbe.ai
 * means mcp.prbe.ai, every older API name means mcp.research, so an egress rule naming only the old hosts keeps working.
 */

import { MCP_URL_ENV, type PathEnv } from "./paths.js";
import { DEFAULT_BASE_URL } from "./reads.js";

/** Every address of the hosted API, the new name first. */
export const HOSTED_API_URLS = ["https://api.prbe.ai", "https://api.research.prbe.ai", "https://api.platform.prbe.ai"] as const;
/** Every address of the hosted MCP, the new name first. */
export const HOSTED_MCP_URLS = ["https://mcp.prbe.ai/mcp", "https://mcp.research.prbe.ai/mcp"] as const;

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
 * API when unset): `PROBE_MCP_URL` when set, else the hosted MCP paired with it (`settings.mcp_url`). Null beside
 * a self-hosted API: a key never goes to an MCP its deployment did not mint it for.
 */
export function getBearerMcpUrl(env: PathEnv, apiUrl: string | undefined): URL | null {
  const override = getOverrideUrl(env);
  if (override) return override;
  const paired = getHostedMcpUrl(apiUrl && apiUrl.trim() ? apiUrl : DEFAULT_BASE_URL);
  return paired ? new URL(paired) : null;
}

/**
 * The MCP for an OAuth login: `PROBE_MCP_URL` when set; a saved login, `savedLoginUrl` (the host it was made on),
 * else the old name (logins saved before the host was recorded were all made there); a new login, the new name.
 */
export function getLoginMcpUrl(env: PathEnv, login: McpLoginValue, savedLoginUrl?: string): URL {
  const override = getOverrideUrl(env);
  if (override) return override;
  if (login === McpLogin.New) return new URL(HOSTED_MCP_URLS[0]);
  try {
    if (savedLoginUrl) return new URL(savedLoginUrl);
  } catch {
    // not a URL: the old name, below
  }
  return new URL(HOSTED_MCP_URLS[1]);
}
