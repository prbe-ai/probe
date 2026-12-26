import { createHash } from "node:crypto";
import { chmodSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { isSameServer } from "../src/core/mcpServer.js";
import { checkPairing, OWNER_FILENAME, PairingSource } from "../src/core/pairing.js";

/** A context's machine-key mark for `token`, as a sign-in writes it (`machine_key.make_machine_key_marker`). */
function fingerprint(token: string): string {
  return createHash("sha256").update(token).digest("hex").slice(0, 16);
}

function machineContext(token: string, baseUrl = "https://api.prbe.ai"): Record<string, string> {
  return { token, token_kind: "machine", token_sha256: fingerprint(token), base_url: baseUrl };
}

describe("checkPairing", () => {
  let dir: string;

  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "probe-pi-pairing-"));
  });

  afterEach(() => {
    rmSync(dir, { recursive: true, force: true });
  });

  it("is unpaired when no token source exists anywhere, with a clear reason", () => {
    const env = {
      PROBE_PI_TAP_PLUGIN_DIR: join(dir, "state"),
      PROBE_CONFIG_PATH: join(dir, "no-such-config.json"),
    };

    const result = checkPairing(env);

    expect(result.paired).toBe(false);
    if (!result.paired) {
      expect(result.reason).toContain("not paired");
      expect(result.reason.length).toBeGreaterThan(0);
    }
  });

  it("is paired via the plugin-local device token file", () => {
    const stateDir = join(dir, "state");
    mkdirSync(stateDir, { recursive: true });
    writeFileSync(join(stateDir, ".token"), "device-token-abc\n");

    const result = checkPairing({ PROBE_PI_TAP_PLUGIN_DIR: stateDir, PROBE_CONFIG_PATH: join(dir, "no-such-config.json") });

    expect(result.paired).toBe(true);
    if (result.paired) {
      expect(result.source).toBe(PairingSource.DeviceToken);
    }
  });

  it("prefers PROBE_PI_TAP_TOKEN over the device token file (the tap's env override)", () => {
    const stateDir = join(dir, "state");
    mkdirSync(stateDir, { recursive: true });
    writeFileSync(join(stateDir, ".token"), "device-token-abc\n");

    const result = checkPairing({
      PROBE_PI_TAP_PLUGIN_DIR: stateDir,
      PROBE_PI_TAP_TOKEN: "env-token-wins",
      PROBE_CONFIG_PATH: join(dir, "no-such-config.json"),
    });

    expect(result.paired).toBe(true);
    if (result.paired) {
      expect(result.source).toBe(PairingSource.Env);
    }
  });

  it("treats a whitespace-only device token file as unset and falls through to env", () => {
    const stateDir = join(dir, "state");
    mkdirSync(stateDir, { recursive: true });
    writeFileSync(join(stateDir, ".token"), "   \n");

    const env = {
      PROBE_PI_TAP_PLUGIN_DIR: stateDir,
      PROBE_PI_TAP_TOKEN: "env-token-xyz",
      PROBE_CONFIG_PATH: join(dir, "no-such-config.json"),
    };

    const result = checkPairing(env);

    expect(result.paired).toBe(true);
    if (result.paired) {
      expect(result.source).toBe("env");
    }
  });

  it("is paired via PROBE_PI_TAP_TOKEN when no device token file exists", () => {
    const env = {
      PROBE_PI_TAP_PLUGIN_DIR: join(dir, "state"),
      PROBE_PI_TAP_TOKEN: "env-token-xyz",
      PROBE_CONFIG_PATH: join(dir, "no-such-config.json"),
    };

    const result = checkPairing(env);

    expect(result.paired).toBe(true);
    if (result.paired) {
      expect(result.source).toBe("env");
    }
  });

  // D3 (2026-09-09): the probe CLI config's `ingest_token` is Claude Code's
  // capture token; the server 403s it on /sessions/pi, so it must never count
  // as pi being paired, in either config shape.
  it("is NOT paired by the probe CLI's v1 flat config.json ingest_token", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(configPath, JSON.stringify({ ingest_token: "cli-token-v1", base_url: "https://api.example" }));

    const result = checkPairing({ PROBE_PI_TAP_PLUGIN_DIR: join(dir, "state"), PROBE_CONFIG_PATH: configPath });

    expect(result.paired).toBe(false);
  });

  it("is NOT paired by the probe CLI's v2 named-contexts config.json ingest_token", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(
      configPath,
      JSON.stringify({ current_context: "work", contexts: { work: { ingest_token: "cli-token-v2" } } }),
    );

    const result = checkPairing({ PROBE_PI_TAP_PLUGIN_DIR: join(dir, "state"), PROBE_CONFIG_PATH: configPath });

    expect(result.paired).toBe(false);
  });

  it("is unpaired when config.json is malformed JSON", () => {
    const configPath = join(dir, "config.json");
    writeFileSync(configPath, "{not json");

    const env = {
      PROBE_PI_TAP_PLUGIN_DIR: join(dir, "state"),
      PROBE_CONFIG_PATH: configPath,
    };

    const result = checkPairing(env);

    expect(result.paired).toBe(false);
  });

  describe("the machine key (tap/machine_key.py load_usable_machine_key, without asking the server)", () => {
    let stateDir: string;
    let configPath: string;

    beforeEach(() => {
      stateDir = join(dir, "state");
      mkdirSync(stateDir, { recursive: true });
      configPath = join(dir, "config.json");
      writeFileSync(configPath, JSON.stringify({ contexts: { default: machineContext("probe_pat_machine") } }));
    });

    const envFor = (extra: Record<string, string> = {}) => ({
      PROBE_PI_TAP_PLUGIN_DIR: stateDir,
      PROBE_CONFIG_PATH: configPath,
      ...extra,
    });

    it("pairs pi with no .token at all, once pi's capture is installed here", () => {
      const result = checkPairing(envFor());
      expect(result.paired && result.source).toBe(PairingSource.MachineKey);
    });

    it("loses to the env override", () => {
      const result = checkPairing(envFor({ PROBE_PI_TAP_TOKEN: "env-token" }));
      expect(result.paired && result.source).toBe(PairingSource.Env);
    });

    it("never counts for pi's capture never installed here or switched off", () => {
      expect(checkPairing({ ...envFor(), PROBE_PI_TAP_PLUGIN_DIR: join(dir, "never-installed") }).paired).toBe(false);
      writeFileSync(join(stateDir, ".disabled"), "");
      expect(checkPairing(envFor()).paired).toBe(false);
    });

    it("never counts unmarked, or for another server", () => {
      writeFileSync(configPath, JSON.stringify({ token: "probe_pat_plain", base_url: "https://api.prbe.ai" }));
      expect(checkPairing(envFor()).paired).toBe(false);
      writeFileSync(configPath, JSON.stringify(machineContext("probe_pat_machine")));
      expect(checkPairing(envFor({ PROBE_BASE_URL: "https://self-hosted.example" })).paired).toBe(false);
      // The hosted API under another of its names is the same server.
      expect(checkPairing(envFor({ PROBE_BASE_URL: "https://api.research.prbe.ai/" })).paired).toBe(true);
    });

    it("never counts with no API at all, even when the key's own base_url is just as empty", () => {
      // The tap's `api_base_url` raises `APIBaseURLUnset` here and finds no token: "" is no server to match.
      for (const empty of ["", "   "]) {
        writeFileSync(configPath, JSON.stringify(machineContext("probe_pat_machine", empty)));
        expect(checkPairing(envFor()).paired).toBe(false);
      }
    });

    it("beside a different .token, only once the tap kept the server's machine verdict", () => {
      writeFileSync(join(stateDir, ".token"), "ros_ing_paired\n");
      expect(checkPairing(envFor()).paired && (checkPairing(envFor()) as { source: string }).source).toBe(PairingSource.DeviceToken);

      const record = { machine_key: fingerprint("probe_pat_machine"), paired_key: fingerprint("ros_ing_paired"), source: "pi" };
      writeFileSync(join(stateDir, OWNER_FILENAME), JSON.stringify({ ...record, verdict: "token", at: Date.now() / 1000 }));
      expect((checkPairing(envFor()) as { source: string }).source).toBe(PairingSource.DeviceToken);
      writeFileSync(join(stateDir, OWNER_FILENAME), JSON.stringify({ ...record, verdict: "machine", at: 0 }));
      expect((checkPairing(envFor()) as { source: string }).source).toBe(PairingSource.MachineKey);
      // Another agent's verdict is not pi's.
      writeFileSync(join(stateDir, OWNER_FILENAME), JSON.stringify({ ...record, source: "codex", verdict: "machine" }));
      expect((checkPairing(envFor()) as { source: string }).source).toBe(PairingSource.DeviceToken);
    });

    it("beside the same key as its .token, is the machine key", () => {
      writeFileSync(join(stateDir, ".token"), "probe_pat_machine\n");
      expect((checkPairing(envFor()) as { source: string }).source).toBe(PairingSource.MachineKey);
    });

    it("never beside a .token it cannot read (no proof there is none)", () => {
      mkdirSync(join(stateDir, ".token"));
      expect(checkPairing(envFor()).paired).toBe(false);
    });

    it.skipIf(process.getuid?.() === 0)("never beside a .token without read permission", () => {
      writeFileSync(join(stateDir, ".token"), "ros_ing_paired\n");
      chmodSync(join(stateDir, ".token"), 0o000);
      expect(checkPairing(envFor()).paired).toBe(false);
    });
  });
});

describe("isSameServer (tap/config.py is_same_server)", () => {
  it("normalizes like the tap and joins the hosted API's names", () => {
    expect(isSameServer("HTTPS://API.Example.com:443/", "https://api.example.com")).toBe(true);
    expect(isSameServer("https://api.prbe.ai", "https://api.platform.prbe.ai/")).toBe(true);
    expect(isSameServer("http://api.example.com", "https://api.example.com")).toBe(false);
    expect(isSameServer("https://api.prbe.ai", "https://self-hosted.example")).toBe(false);
  });
});
