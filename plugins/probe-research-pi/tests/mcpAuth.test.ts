import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { getBearerHeaders, resolveMcpBearerToken } from "../src/core/mcpAuth.js";

/** A context's machine-key mark for `token`, as a sign-in writes it (`machine_key.make_machine_key_marker`). */
function machineMark(token: string): Record<string, string> {
  return { token, token_kind: "machine", token_sha256: createHash("sha256").update(token).digest("hex").slice(0, 16) };
}

describe("resolveMcpBearerToken", () => {
  let dir: string;

  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "probe-pi-mcp-auth-"));
  });

  afterEach(() => {
    rmSync(dir, { recursive: true, force: true });
  });

  it("returns null when nothing is configured anywhere", () => {
    const env = { PROBE_CONFIG_PATH: join(dir, "no-such-config.json") };

    expect(resolveMcpBearerToken(env)).toBeNull();
  });

  it("prefers PROBE_MCP_TOKEN over the config file (env-var precedence)", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(configPath, JSON.stringify({ mcp_token: "config-token-should-lose" }));
    const env = { PROBE_CONFIG_PATH: configPath, PROBE_MCP_TOKEN: "env-token-wins" };

    const result = resolveMcpBearerToken(env);

    expect(result).not.toBeNull();
    expect(result?.token).toBe("env-token-wins");
    expect(result?.source).toBe("env");
    expect(result?.detail).toBe("PROBE_MCP_TOKEN");
  });

  it("treats a whitespace-only PROBE_MCP_TOKEN as unset and falls through to the config file", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(configPath, JSON.stringify({ mcp_token: "config-token-xyz" }));
    const env = { PROBE_CONFIG_PATH: configPath, PROBE_MCP_TOKEN: "   " };

    const result = resolveMcpBearerToken(env);

    expect(result?.token).toBe("config-token-xyz");
    expect(result?.source).toBe("probe-cli");
  });

  it("reads mcp_token from the v1 flat config shape", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(configPath, JSON.stringify({ mcp_token: "v1-mcp-token", ingest_token: "should-not-be-read" }));
    const env = { PROBE_CONFIG_PATH: configPath };

    const result = resolveMcpBearerToken(env);

    expect(result).not.toBeNull();
    expect(result?.token).toBe("v1-mcp-token");
    expect(result?.source).toBe("probe-cli");
    expect(result?.detail).toBe(configPath);
  });

  it("reads mcp_token from the v2 named-contexts config shape, honouring current_context", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(
      configPath,
      JSON.stringify({
        current_context: "work",
        contexts: {
          default: { mcp_token: "wrong-context-token" },
          work: { mcp_token: "v2-mcp-token" },
        },
      }),
    );
    const env = { PROBE_CONFIG_PATH: configPath };

    const result = resolveMcpBearerToken(env);

    expect(result?.token).toBe("v2-mcp-token");
  });

  it("falls back to the v2 'default' context when current_context is unset", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(
      configPath,
      JSON.stringify({
        contexts: { default: { mcp_token: "default-context-token" } },
      }),
    );
    const env = { PROBE_CONFIG_PATH: configPath };

    expect(resolveMcpBearerToken(env)?.token).toBe("default-context-token");
  });

  it("is null (not a fallback to 'default') when current_context names a context that does not exist", () => {
    // Matches pairing.ts's readProbeConfigIngestToken exactly, which this
    // module mirrors byte-for-byte: the "falls back to default" behavior is
    // for an ABSENT current_context, not one naming an unknown context — a
    // named-but-missing context resolves to {}, not another context's data.
    const configPath = join(dir, "config.json");
    writeFileSync(
      configPath,
      JSON.stringify({
        current_context: "no-such-context",
        contexts: { default: { mcp_token: "default-context-token" } },
      }),
    );
    const env = { PROBE_CONFIG_PATH: configPath };

    expect(resolveMcpBearerToken(env)).toBeNull();
  });

  it("never reads the write-scoped ingest_token as if it were mcp_token", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(configPath, JSON.stringify({ ingest_token: "write-token-must-not-leak" }));
    const env = { PROBE_CONFIG_PATH: configPath };

    expect(resolveMcpBearerToken(env)).toBeNull();
  });

  it("is null when config.json is malformed JSON", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(configPath, "{not json");
    const env = { PROBE_CONFIG_PATH: configPath };

    expect(resolveMcpBearerToken(env)).toBeNull();
  });

  it("is null when mcp_token is present but whitespace-only", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(configPath, JSON.stringify({ mcp_token: "   " }));
    const env = { PROBE_CONFIG_PATH: configPath };

    expect(resolveMcpBearerToken(env)).toBeNull();
  });

  it("respects XDG_CONFIG_HOME when PROBE_CONFIG_PATH is unset", () => {
    const xdgDir = join(dir, "xdg");
    mkdirSync(join(xdgDir, "probe"), { recursive: true });
    writeFileSync(join(xdgDir, "probe", "config.json"), JSON.stringify({ mcp_token: "xdg-token" }));
    const env = { XDG_CONFIG_HOME: xdgDir };

    expect(resolveMcpBearerToken(env)?.token).toBe("xdg-token");
  });

  it("reads the machine key before the legacy mcp_token, as probe-mcp-headers does", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(
      configPath,
      JSON.stringify({ current_context: "default", contexts: { default: { ...machineMark("probe_pat_machine"), mcp_token: "legacy-mcp" } } }),
    );

    const result = resolveMcpBearerToken({ PROBE_CONFIG_PATH: configPath });

    expect(result?.token).toBe("probe_pat_machine");
    expect(result?.source).toBe("probe-cli");
    // The env token still wins over both.
    expect(resolveMcpBearerToken({ PROBE_CONFIG_PATH: configPath, PROBE_MCP_TOKEN: "env-token" })?.token).toBe("env-token");
  });

  it("never reads a plain token that is not marked as the machine key (it can write)", () => {
    const configPath = join(dir, "config.json");
    const stale = { ...machineMark("probe_pat_old"), token: "probe_pat_new" };
    writeFileSync(configPath, JSON.stringify({ token: "probe_pat_plain", mcp_token: "legacy-mcp" }));
    expect(resolveMcpBearerToken({ PROBE_CONFIG_PATH: configPath })?.token).toBe("legacy-mcp");

    // A mark left behind by another key (its fingerprint does not match) marks nothing.
    writeFileSync(configPath, JSON.stringify(stale));
    expect(resolveMcpBearerToken({ PROBE_CONFIG_PATH: configPath })).toBeNull();

    writeFileSync(configPath, JSON.stringify({ token: "probe_pat_plain", token_kind: "api" }));
    expect(resolveMcpBearerToken({ PROBE_CONFIG_PATH: configPath })).toBeNull();
  });
});

describe("getBearerHeaders", () => {
  it("sends the read limit beside every bearer, never one without the other", () => {
    expect(getBearerHeaders("probe_pat_machine")).toEqual({
      Authorization: "Bearer probe_pat_machine",
      "X-Probe-Key-Limit": "read",
    });
  });

  it("sends this computer's id beside the key when one is saved, never minting one (F1 D21)", () => {
    const dir = mkdtempSync(join(tmpdir(), "probe-pi-device-"));
    try {
      const env = { PROBE_DEVICE_ID_PATH: join(dir, "device.json") };
      expect(getBearerHeaders("probe_pat_machine", env)["X-Probe-Device"]).toBeUndefined();
      expect(existsSync(env.PROBE_DEVICE_ID_PATH)).toBe(false);
      writeFileSync(env.PROBE_DEVICE_ID_PATH, JSON.stringify({ device_instance_id: "d".repeat(32) }));
      expect(getBearerHeaders("probe_pat_machine", env)).toEqual({
        Authorization: "Bearer probe_pat_machine",
        "X-Probe-Key-Limit": "read",
        "X-Probe-Device": "d".repeat(32),
      });
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe("a shared home (F1 D22)", () => {
  it("bridges MCP with this computer's slot, and with no key when only another computer's is saved", () => {
    const dir = mkdtempSync(join(tmpdir(), "probe-pi-slot-"));
    try {
      const env = { PROBE_CONFIG_PATH: join(dir, "config.json"), PROBE_DEVICE_ID_PATH: join(dir, "device.json") };
      writeFileSync(env.PROBE_DEVICE_ID_PATH, JSON.stringify({ device_instance_id: "d".repeat(32) }));
      const theirs = { ...machineMark("probe_pat_theirs"), token_device: "o".repeat(32) };
      writeFileSync(env.PROBE_CONFIG_PATH, JSON.stringify({ contexts: { default: {
        ...theirs, machines: { ["d".repeat(32)]: machineMark("probe_pat_mine") },
      } } }));
      expect(resolveMcpBearerToken(env)?.token).toBe("probe_pat_mine");
      writeFileSync(env.PROBE_CONFIG_PATH, JSON.stringify({ contexts: { default: theirs } }));
      expect(resolveMcpBearerToken(env)).toBeNull();
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
