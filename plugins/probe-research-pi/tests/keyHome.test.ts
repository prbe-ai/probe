/** A self-hosted server's key and login never go to our MCP or API; its own MCP is the one its server named. */
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { detectAdapterHandoff } from "../src/adapterHandoff.js";
import { loadLearnedMcpUrl } from "../src/core/deployment.js";
import { isOurAddress, isSelfHostedKey, canSendKey, getServerKey } from "../src/core/machineSlot.js";
import { resolveMcpBearerToken } from "../src/core/mcpAuth.js";
import { getLoginMcpUrl, McpLogin } from "../src/core/mcpServer.js";
import { fetchNotices, readAccount } from "../src/core/serverNotices.js";
import { connectMcp, defaultMcpBridgeDeps, type McpBridgeDeps } from "../src/mcpBridge.js";
import { isLoginFor } from "../src/mcpOAuth.js";

const THEIRS = "https://probe.example.test";
const PROXY = "http://proxy.example.test";
const OUR_MCP = "https://mcp.prbe.ai/mcp";
const THEIR_MCP = "https://mcp.example.test/mcp";
const HOSTED_KEY = `probe_pat_${"a".repeat(32)}`;
const SELF_KEY = `probe_pat_${"b".repeat(32)}-selfhosted`;

let home: string;
let env: Record<string, string>;
let connected: Array<{ url: string; token: string }>;

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "probe-pi-keys-"));
  env = { HOME: home, XDG_CONFIG_HOME: join(home, "config"), XDG_STATE_HOME: join(home, "state") };
  connected = [];
});
afterEach(() => rmSync(home, { recursive: true, force: true }));

function saveContext(context: Record<string, unknown>): void {
  mkdirSync(join(home, "config", "probe"), { recursive: true });
  writeFileSync(join(home, "config", "probe", "config.json"),
    JSON.stringify({ version: 2, current_context: "default", contexts: { default: context } }));
}

function saveDeployment(server: string, mcp: unknown, operator = "self_hosted"): void {
  mkdirSync(join(home, "state", "probe"), { recursive: true });
  writeFileSync(join(home, "state", "probe", "deployments.json"),
    JSON.stringify({ v: 1, servers: { [server]: { fetched_at: 1, document: { operator, addresses: { mcp } } } } }));
}

function getDeps(): McpBridgeDeps {
  const deps = defaultMcpBridgeDeps(env, () => undefined, () => undefined);
  const refuse = () => Promise.reject(new Error("no sign-in here"));
  return {
    ...deps,
    connector: {
      connectWithBearer: async (url: URL, token: string) => {
        connected.push({ url: url.toString(), token });
        throw new Error("a test");
      },
      connectWithOAuthProvider: refuse,
      startOAuthLogin: refuse,
    } as unknown as McpBridgeDeps["connector"],
  };
}

describe("the pair", () => {
  it("refuses only a self-hosted key at one of our addresses", () => {
    expect(canSendKey(SELF_KEY, "https://api.prbe.ai")).toBe(false);
    expect(canSendKey(SELF_KEY, "http://API。useprobe。ai:80/x")).toBe(false);
    expect(canSendKey(SELF_KEY, THEIRS)).toBe(true);
    expect(canSendKey(HOSTED_KEY, "https://api.prbe.ai")).toBe(true);
    expect(canSendKey(HOSTED_KEY, "http://proxy.example.test")).toBe(true);
    const saved = { base_url: THEIRS, token: "k" };
    expect(canSendKey("k", "https://api.prbe.ai", saved, env)).toBe(true); // it may be a proxy before ours
    saveDeployment(THEIRS, null, "hosted");
    expect(canSendKey("k", "https://api.prbe.ai", saved, env)).toBe(true);
    saveDeployment(THEIRS, null);
    expect(canSendKey("k", "https://api.prbe.ai", saved, env)).toBe(false);
    expect(isOurAddress("https://notprbe.ai")).toBe(false);
    const claims = Buffer.from(JSON.stringify({ iss: THEIRS })).toString("base64url");
    expect(isSelfHostedKey(`probe_run_x.${claims}.y`)).toBe(true);
  });

  it("keeps a login on the side it was made", () => {
    expect(isLoginFor(undefined, new URL("https://mcp.prbe.ai/mcp"))).toBe(true);
    expect(isLoginFor(undefined, new URL(THEIR_MCP))).toBe(false);
    expect(isLoginFor(THEIR_MCP, new URL("https://mcp.prbe.ai/mcp"))).toBe(false);
    expect(isLoginFor(THEIR_MCP, new URL(THEIR_MCP))).toBe(true);
  });
});

describe("the MCP", () => {
  it("is the one the server named", async () => {
    saveContext({ base_url: `${THEIRS}/`, mcp_token: SELF_KEY });
    saveDeployment(THEIRS, THEIR_MCP);
    await connectMcp(getDeps());
    expect(connected).toEqual([{ url: THEIR_MCP, token: SELF_KEY }]);
    expect(getLoginMcpUrl(env, McpLogin.New, undefined, THEIRS)?.toString()).toBe(THEIR_MCP);
  });

  it.each([["nothing", null], ["one of ours", "https://mcp.prbe.ai/mcp"], ["no address", 7]])(
    "is none when the server named %s", async (_name, mcp) => {
      saveContext({ base_url: THEIRS, mcp_token: SELF_KEY });
      saveDeployment(THEIRS, mcp);
      expect(loadLearnedMcpUrl(env, THEIRS)).toBeNull();
      expect(await connectMcp(getDeps())).toHaveProperty("skipped");
      expect(getLoginMcpUrl(env, McpLogin.New, undefined, THEIRS)).toBeNull();
      expect(connected).toEqual([]);
    });

  it("never gets a self-hosted key when it is ours", async () => {
    saveContext({ mcp_token: SELF_KEY });
    expect(resolveMcpBearerToken(env)).toBeNull();
    env.PROBE_MCP_TOKEN = SELF_KEY;
    expect(await connectMcp(getDeps())).toHaveProperty("skipped");
    expect(connected).toEqual([]);
  });

  it.each([["never asked", undefined], ["that said it is hosted", "hosted"]])(
    "signs a person behind a proxy %s in at ours, as ever", (_name, operator) => {
      saveContext({ base_url: PROXY, mcp_token: HOSTED_KEY });
      if (operator) saveDeployment(PROXY, null, operator);
      expect(getLoginMcpUrl(env, McpLogin.New, undefined, PROXY)?.toString()).toBe(OUR_MCP);
      expect(getLoginMcpUrl(env, McpLogin.Saved, OUR_MCP, PROXY)?.toString()).toBe(OUR_MCP);
    });

  it("gets the key of a person behind a proxy when they name ours, never one of a self-hosted server", async () => {
    env.PROBE_MCP_URL = OUR_MCP;
    saveContext({ base_url: PROXY, mcp_token: HOSTED_KEY });
    await connectMcp(getDeps());
    expect(connected).toEqual([{ url: OUR_MCP, token: HOSTED_KEY }]);
    saveDeployment(PROXY, null);
    expect(await connectMcp(getDeps())).toHaveProperty("skipped");
    expect(connected).toHaveLength(1);
  });

  it("stays ours for a hosted sign-in, behind a proxy too", async () => {
    saveContext({ base_url: "https://api.prbe.ai", mcp_token: HOSTED_KEY });
    env.PROBE_BASE_URL = "http://proxy.example.test";
    await connectMcp(getDeps());
    expect(connected).toEqual([{ url: "https://mcp.prbe.ai/mcp", token: HOSTED_KEY }]);
  });
});

describe("the notices", () => {
  it("are not asked of us with a self-hosted key", async () => {
    saveContext({ base_url: THEIRS, token: SELF_KEY });
    env.PROBE_BASE_URL = "https://api.prbe.ai";
    expect(readAccount(env)).toBeNull();
    env.PROBE_TOKEN = SELF_KEY;
    const asked: unknown[] = [];
    const fetchImpl = (async (url: unknown) => { asked.push(url); throw new Error("a test"); }) as unknown as typeof fetch;
    expect(await fetchNotices({ env, fetchImpl, cliVersion: async () => "probe 0.900.0" })).toEqual([]);
    expect(asked).toEqual([]);
  });
});

it("spells one server one way, as the CLI saves it", () => {
  expect(getServerKey("HTTPS://Probe.Example.test:443/")).toBe(THEIRS);
  expect(getServerKey("http://host:8080/Base/")).toBe("http://host:8080/Base");
});

describe("beside pi-mcp-adapter, which serves the MCP we ship", () => {
  it("keeps our own bridge up on a self-hosted user's computer only", () => {
    const agent = join(home, "pi");
    mkdirSync(agent, { recursive: true });
    writeFileSync(join(agent, "settings.json"),
      JSON.stringify({ packages: ["npm:pi-mcp-adapter", "git:github.com/prbe-ai/probe"] }));
    const isStandingDown = () => detectAdapterHandoff(
      { env: { ...env, PI_CODING_AGENT_DIR: agent }, cwd: home, packageRoot: home }).standDown;
    saveContext({ token: HOSTED_KEY });
    expect(isStandingDown()).toBe(true);
    saveContext({ base_url: THEIRS, token: SELF_KEY });
    saveDeployment(THEIRS, THEIR_MCP);
    expect(isStandingDown()).toBe(false);
  });
});
