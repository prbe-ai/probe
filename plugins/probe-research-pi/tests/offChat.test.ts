import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { getOffFooter } from "../src/core/offChat.js";
import { sessionsDir, type PathEnv } from "../src/core/paths.js";

interface OffCase {
  name: string;
  files?: Record<string, { text: string; ago: number } | { folder: true }>;
  moved_by?: { by: string; state: string; auto: boolean; ago: number };
  env?: Record<string, string>;
  config: Record<string, unknown>;
  expect: string | null;
}

/** THE table both copies answer (`agent/tests/fixtures/off_chat_cases.json`; Python's half:
 * `agent/tests/test_companion_pi_parity.py`, which builds the same files). */
const OFF_CASES: { cases: OffCase[] } = JSON.parse(
  readFileSync(new URL("../../../tests/fixtures/off_chat_cases.json", import.meta.url), "utf-8"),
);
const SID = "5d0f6c1e-2c4b-4f7a-9a51-0b8e3f1d2a6c";

let home: string;
let env: PathEnv;

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "probe-pi-off-"));
  env = { XDG_STATE_HOME: join(home, "state"), PROBE_CONFIG_PATH: join(home, "config.json") };
  mkdirSync(sessionsDir(env), { recursive: true });
});

afterEach(() => rmSync(home, { recursive: true, force: true }));

function writeChatFile(suffix: string, text: string, atS: number): void {
  const path = join(sessionsDir(env), `${SID}.${suffix}`);
  writeFileSync(path, text);
  utimesSync(path, atS, atS);
}

function writeConfig(config: unknown): void {
  writeFileSync(env.PROBE_CONFIG_PATH!, JSON.stringify(config));
}

describe("getOffFooter", () => {
  it.each(OFF_CASES.cases)("answers the shared table: $name", (offCase) => {
    const nowS = Date.now() / 1000;
    writeConfig({ token: "probe_pat_x", ...offCase.config });
    for (const [suffix, file] of Object.entries(offCase.files ?? {})) {
      if ("folder" in file) mkdirSync(join(sessionsDir(env), `${SID}.${suffix}`));
      else writeChatFile(suffix, file.text, nowS - file.ago);
    }
    if (offCase.moved_by) {
      const { ago, ...move } = offCase.moved_by;
      writeChatFile("moved-by", JSON.stringify({ ...move, at: nowS - ago }), nowS - ago);
    }
    expect(getOffFooter(SID, { ...env, ...offCase.env })).toBe(offCase.expect && `○ ${offCase.expect}`);
  });

  it("says nothing with no key for this computer: signed out comes before off", () => {
    writeConfig({});
    expect(getOffFooter(SID, env)).toBeNull();
    expect(getOffFooter(SID, { ...env, PROBE_TOKEN: "probe_pat_x" })).toBe("○ off");
  });

  it.each(["{not json", "[]", "null"])("never guesses from a config it cannot read: %s", (text) => {
    writeFileSync(env.PROBE_CONFIG_PATH!, text);
    expect(getOffFooter(SID, { ...env, PROBE_TOKEN: "probe_pat_x" })).toBeNull();
  });

  it("never waits on a config path that is no file", () => {
    execFileSync("mkfifo", [env.PROBE_CONFIG_PATH!]); // a read of it blocks until somebody writes
    const root = fileURLToPath(new URL("..", import.meta.url));
    const bundle = join(home, "offChat.mjs");
    execFileSync(join(root, "node_modules", ".bin", "esbuild"),
      ["src/core/offChat.ts", "--bundle", "--platform=node", "--format=esm", `--outfile=${bundle}`, "--log-level=error"], { cwd: root });
    const code = `import(${JSON.stringify(bundle)}).then((m) => console.log(m.getOffFooter("${SID}")))`;
    const out = execFileSync(process.execPath, ["-e", code], {
      env: { ...process.env, ...env, PROBE_TOKEN: "probe_pat_x" }, encoding: "utf8", timeout: 15_000,
    });
    expect(out.trim()).toBe("null");
  }, 30_000);

  it("never reads a file outside the sessions folder", () => {
    writeConfig({ token: "probe_pat_x", defaults: { session_state: "daemon" } });
    writeFileSync(join(home, "outside.state"), "off\n");
    expect(getOffFooter("../../../outside", env)).toBeNull();
  });
});
