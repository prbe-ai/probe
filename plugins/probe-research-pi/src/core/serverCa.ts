/**
 * A self-hosted server's own certificate authority, for pi's requests to that server and the MCP it names: the CA
 * saved beside its address (`ca_bundle`), or `PROBE_CA_BUNDLE` over it, ADDED to the CAs Node trusts. The CLI's rule:
 * `agent/src/probe/foundation/tls/server_ca.py` and its DESIGN.md; the launcher's twin: `agent/npm/lib/server-ca.js`.
 *
 * Node's fetch takes no CA of its own, so a request to such a server goes through `https.request`; every other one is
 * fetch itself, as before.
 */

import { readFileSync } from "node:fs";
import { Agent, request } from "node:https";
import { homedir } from "node:os";
import { Readable } from "node:stream";
import type { ReadableStream } from "node:stream/web";
import * as tls from "node:tls";

import { isOurAddress } from "./machineSlot.js";
import { getSignedInApiUrl } from "./mcpAuth.js";
import { probeConfigPath, type PathEnv } from "./paths.js";

export const CA_BUNDLE_ENV = "PROBE_CA_BUNDLE";
const CA_BUNDLE_KEY = "ca_bundle";
const INLINE_PREFIX = "base64:";
const CERTIFICATE = /-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----/g;
/** Statuses whose answer has no body (`new Response` refuses one). */
const EMPTY_STATUSES = [204, 205, 304];

function getHost(url: unknown): string {
  try {
    return new URL(String(url)).hostname.replace(/\.$/, "").toLowerCase();
  } catch {
    return "";
  }
}

function findCertificates(text: string): string[] {
  return text.match(CERTIFICATE) ?? [];
}

/** `PROBE_CA_BUNDLE`'s certificates: the file it names, or the ones it carries; none for one that cannot be read
 * (the connection then fails as untrusted, and `probe doctor` says why). */
function readCaValue(value: string): string[] {
  try {
    if (value.startsWith(INLINE_PREFIX)) {
      return findCertificates(Buffer.from(value.slice(INLINE_PREFIX.length), "base64").toString("latin1"));
    }
    return findCertificates(readFileSync(value.replace(/^~(?=\/|$)/, homedir()), "latin1"));
  } catch {
    return [];
  }
}

/** Every saved account that is one: its address, and the certificates saved for that very address. */
function loadSavedServers(env: PathEnv): Array<{ host: string; certificates: string[] }> {
  try {
    const data = JSON.parse(readFileSync(probeConfigPath(env), "utf-8"));
    const contexts: unknown[] = data?.contexts && typeof data.contexts === "object" ? Object.values(data.contexts) : [data];
    return contexts.flatMap((each) => {
      const context = (each ?? {}) as { base_url?: unknown; [CA_BUNDLE_KEY]?: { certificates?: unknown; base_url?: unknown } };
      const host = getHost(context.base_url);
      const saved = context[CA_BUNDLE_KEY];
      const isForIt = typeof saved?.certificates === "string" && getHost(saved.base_url) === host;
      return host ? [{ host, certificates: isForIt ? findCertificates(saved.certificates as string) : [] }] : [];
    });
  } catch {
    return [];
  }
}

/** The CA certificates to add for `url`, a request to the server this computer is signed in to or to the MCP it named
 * (`mcpUrl`); [] for none: any other host, ours always, and another saved account's server. */
export function getServerCertificates(url: string, env: PathEnv = process.env, mcpUrl?: string): string[] {
  const server = env.PROBE_BASE_URL?.trim() || getSignedInApiUrl(env);
  const [host, home] = [getHost(url), getHost(server)];
  if (!url.startsWith("https:") || !host || !home || isOurAddress(url) || isOurAddress(server)) return [];
  if (host !== home && host !== getHost(mcpUrl)) return [];
  const saved = loadSavedServers(env);
  if (host !== home && saved.some((each) => each.host === host)) return [];
  const value = env[CA_BUNDLE_ENV]?.trim();
  return value ? readCaValue(value) : saved.filter((each) => each.host === home).flatMap((each) => each.certificates);
}

/** What Node trusts by itself: `NODE_EXTRA_CA_CERTS` included where this Node can say (22.15+, 23.10+). */
function getDefaultCertificates(): string[] {
  const { getCACertificates } = tls as unknown as { getCACertificates?: (type: string) => string[] };
  if (getCACertificates) return getCACertificates("default");
  const extra = process.env.NODE_EXTRA_CA_CERTS;
  return [...tls.rootCertificates, ...(extra ? readCaValue(extra) : [])];
}

/** `fetchImpl`, but a request to the signed-in server or `mcpUrl` trusts the CA saved for it too. */
export function withServerCa(fetchImpl: typeof fetch, env: PathEnv = process.env, mcpUrl?: string): typeof fetch {
  return async (input, init) => {
    const url = typeof input === "string" || input instanceof URL ? String(input) : "";
    const certificates = url ? getServerCertificates(url, env, mcpUrl) : [];
    return certificates.length ? fetchWithCertificates(new Request(url, init), certificates) : fetchImpl(input, init);
  };
}

/** One request with `certificates` trusted too. A redirect is the answer, never followed. */
async function fetchWithCertificates(sent: Request, certificates: string[]): Promise<Response> {
  const body = sent.body ? Buffer.from(await sent.arrayBuffer()) : undefined;
  const agent = new Agent({ ca: [...getDefaultCertificates(), ...certificates], keepAlive: false });
  return new Promise((resolve, reject) => {
    const options = { method: sent.method, headers: Object.fromEntries(sent.headers), agent, signal: sent.signal };
    const going = request(sent.url, options, (answer) => {
      const status = answer.statusCode ?? 502;
      const headers = new Headers();
      for (const [name, value] of Object.entries(answer.headers)) {
        for (const each of [value ?? []].flat()) headers.append(name, each);
      }
      const isEmpty = EMPTY_STATUSES.includes(status);
      if (isEmpty) answer.resume();
      // Streamed: an MCP answer may be events that never end.
      const stream = isEmpty ? null : (Readable.toWeb(answer) as ReadableStream<Uint8Array>);
      resolve(new Response(stream as ConstructorParameters<typeof Response>[0], { status, statusText: answer.statusMessage, headers }));
    });
    going.on("error", reject);
    going.end(body);
  });
}
