/** pi trusts a self-hosted server's own CA, for that server and its MCP alone (`src/core/serverCa.ts`). */
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:https";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, beforeAll, expect, it } from "vitest";

import { getServerCertificates, withServerCa } from "../src/core/serverCa.js";

const HOSTED = "https://api.prbe.ai";
let folder: string;
let ca: string;
let server: Server;
let base: string;
let env: Record<string, string>;

beforeAll(async () => {
  folder = mkdtempSync(join(tmpdir(), "probe-server-ca-"));
  const run = (...args: string[]) => execFileSync("openssl", args, { cwd: folder, stdio: "pipe" });
  const key = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"];
  run("req", "-x509", ...key, "-keyout", "ca.key", "-out", "ca.pem", "-days", "1", "-subj", "/CN=test company CA");
  run("req", ...key, "-keyout", "leaf.key", "-out", "leaf.csr", "-subj", "/CN=probe");
  writeFileSync(join(folder, "leaf.ext"), "subjectAltName=IP:127.0.0.1,DNS:localhost\n");
  run("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", "leaf.pem",
    "-days", "1", "-extfile", "leaf.ext");
  ca = readFileSync(join(folder, "ca.pem"), "utf-8");
  server = createServer({ key: readFileSync(join(folder, "leaf.key")), cert: readFileSync(join(folder, "leaf.pem")) },
    (request, response) => {
      response.write(`${request.method} ${request.headers["x-probe"] ?? ""} `);
      request.pipe(response);
    });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  base = `https://127.0.0.1:${(server.address() as AddressInfo).port}`;
  env = { PROBE_CONFIG_PATH: join(folder, "config.json") };
});
afterAll(() => {
  server.close();
  rmSync(folder, { recursive: true, force: true });
});

function saveContexts(...contexts: object[]): void {
  const named = Object.fromEntries(contexts.map((each, index) => [`c${index}`, each]));
  writeFileSync(env.PROBE_CONFIG_PATH, JSON.stringify({ version: 2, current_context: "c0", contexts: named }));
}
const withCa = (address: string) => ({ base_url: address, token: "probe_pat_x", ca_bundle: { certificates: ca, base_url: address } });

it("reaches a server only its company's CA vouches for, and the MCP that server names", async () => {
  saveContexts({ base_url: base, token: "probe_pat_x" });
  await expect(withServerCa(fetch, env)(`${base}/x`)).rejects.toThrow();
  saveContexts(withCa(base));
  const answer = await withServerCa(fetch, env)(`${base}/x`, { method: "POST", headers: { "X-Probe": "1" }, body: "sent" });
  expect(await answer.text()).toBe("POST 1 sent");
  const mcpUrl = `${base.replace("127.0.0.1", "localhost")}/mcp`;
  expect((await withServerCa(fetch, env, mcpUrl)(mcpUrl)).status).toBe(200);
});

it("trusts it for no other host, never ours", () => {
  saveContexts(withCa(base), { base_url: "https://other.example" });
  expect(getServerCertificates(`${base}/x`, env)).toHaveLength(1);
  expect(getServerCertificates("https://pypi.org/x", env)).toEqual([]);
  expect(getServerCertificates(`${HOSTED}/x`, env, `${HOSTED}/x`)).toEqual([]);
  expect(getServerCertificates("https://other.example/mcp", env, "https://other.example/mcp")).toEqual([]);
  saveContexts(withCa(HOSTED));
  expect(getServerCertificates(`${HOSTED}/x`, env)).toEqual([]);
});

it("takes PROBE_CA_BUNDLE over the saved one, as a file or whole", () => {
  saveContexts({ base_url: base, token: "probe_pat_x" });
  const inline = `base64:${Buffer.from(ca).toString("base64")}`;
  for (const value of [join(folder, "ca.pem"), inline]) {
    expect(getServerCertificates(base, { ...env, PROBE_CA_BUNDLE: value })).toHaveLength(1);
  }
  expect(getServerCertificates(base, { ...env, PROBE_CA_BUNDLE: "/nowhere.pem" })).toEqual([]);
});

it("is fetch itself for a hosted account", async () => {
  saveContexts({ base_url: HOSTED, token: "probe_pat_x" });
  const seen: unknown[] = [];
  const fake = (async (...args: unknown[]) => { seen.push(args); return new Response("{}"); }) as unknown as typeof fetch;
  const init = { headers: { a: "b" } };
  await withServerCa(fake, env)(`${HOSTED}/x`, init);
  expect(seen).toEqual([[`${HOSTED}/x`, init]]);
});
