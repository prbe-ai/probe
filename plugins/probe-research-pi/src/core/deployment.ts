/**
 * What this computer's own Probe server said about itself, as the CLI saved it (`GET /v1/deployment`; the file is
 * `agent/src/probe/sdk/settings/deployment/deployment.py`'s). Read only: pi never asks for it. A hosted computer has
 * no such file.
 */

import { isOurAddress, loadServerDocument } from "./machineSlot.js";
import type { PathEnv } from "./paths.js";

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** The MCP the server at `apiUrl` named, or null: nothing learned, or an address of ours (never theirs to name). */
export function loadLearnedMcpUrl(env: PathEnv, apiUrl: string): string | null {
  const { addresses } = loadServerDocument(env, apiUrl);
  const mcp = isObject(addresses) ? addresses.mcp : null;
  // A key goes to it: never in the clear, unless the person's own server is.
  const isSafe = typeof mcp === "string" && (/^https:\/\//.test(mcp) || (/^http:\/\//i.test(apiUrl) && /^http:\/\//.test(mcp)));
  return isSafe && !isOurAddress(mcp) ? (mcp as string) : null;
}
