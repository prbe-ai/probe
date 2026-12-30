import { describe, expect, it } from "vitest";

import { getBearerMcpUrl, getHostedMcpUrl, getLoginMcpUrl, HOSTED_MCP_URLS, McpLogin } from "../src/core/mcpServer.js";

const [NEW_MCP, OLD_MCP] = HOSTED_MCP_URLS;

describe("getHostedMcpUrl (hosted.get_hosted_mcp_url)", () => {
  it.each([
    ["https://api.prbe.ai", NEW_MCP],
    ["https://API.prbe.ai:443/", NEW_MCP],
    ["https://api.research.prbe.ai", OLD_MCP],
    ["https://api.platform.prbe.ai/", OLD_MCP],
    ["http://api.prbe.ai", null],
    ["https://api.prbe.ai.", null],
    ["https://api.prbe.ai/v1", null],
    ["https://u:p@api.prbe.ai", null],
    ["https://api.prbe.ai:8443", null],
    ["https://probe.example.com", null],
    ["not a url", null],
  ])("%s pairs with %s", (apiUrl, wanted) => {
    expect(getHostedMcpUrl(apiUrl)).toBe(wanted);
  });
});

describe("getBearerMcpUrl (settings.mcp_url)", () => {
  it("follows the token's API, the default API when unset, and has none beside a self-hosted one", () => {
    expect(getBearerMcpUrl({}, "https://api.prbe.ai")?.toString()).toBe(NEW_MCP);
    expect(getBearerMcpUrl({}, "https://api.research.prbe.ai")?.toString()).toBe(OLD_MCP);
    expect(getBearerMcpUrl({}, undefined)?.toString()).toBe(NEW_MCP);
    expect(getBearerMcpUrl({}, "https://probe.example.com")).toBeNull();
  });

  it("lets PROBE_MCP_URL win, and ignores a blank one", () => {
    expect(getBearerMcpUrl({ PROBE_MCP_URL: " https://mcp.example.test/mcp " }, "https://probe.example.com")?.toString())
      .toBe("https://mcp.example.test/mcp");
    expect(getBearerMcpUrl({ PROBE_MCP_URL: "   " }, "https://probe.example.com")).toBeNull();
  });
});

describe("getLoginMcpUrl", () => {
  it("gives a new login the new name", () => {
    expect(getLoginMcpUrl({}, McpLogin.New)?.toString()).toBe(NEW_MCP);
  });

  it("keeps a saved login on its recorded MCP, else the old name", () => {
    expect(getLoginMcpUrl({}, McpLogin.Saved, NEW_MCP)?.toString()).toBe(NEW_MCP);
    expect(getLoginMcpUrl({}, McpLogin.Saved)?.toString()).toBe(OLD_MCP);
    expect(getLoginMcpUrl({}, McpLogin.Saved, "not a url")?.toString()).toBe(OLD_MCP);
  });

  it("lets PROBE_MCP_URL win for every login, and ignores a blank one", () => {
    const env = { PROBE_MCP_URL: " https://mcp.example.test/mcp " };
    for (const login of Object.values(McpLogin)) {
      expect(getLoginMcpUrl(env, login, NEW_MCP)?.toString()).toBe("https://mcp.example.test/mcp");
    }
    expect(getLoginMcpUrl({ PROBE_MCP_URL: "   " }, McpLogin.New)?.toString()).toBe(NEW_MCP);
  });
});
