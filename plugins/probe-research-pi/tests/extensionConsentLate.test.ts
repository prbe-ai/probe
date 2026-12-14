/**
 * A tap lookup slower than the session start's wait (N7, T12b): the hellos sent meanwhile carry no
 * consent, so the lookup that learns it says hello once more. Its own file: one lookup per pi process.
 */
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import { makePiRoot, startSession } from "./consentSetup.js";
import { answer, fakeService, socketFolder } from "./fakeService.js";

const SOCKET = join(socketFolder(), "service.sock");
/** The hook entry's socket: the bypass responder's while tripped (D12), not the machine service's. */
const ENTRY_SOCKET = join(dirname(SOCKET), "bypass.sock");
/** The stand-in tap's answer, held until the test releases it: past the session start's bound (1.5 s). */
const tap = vi.hoisted(() => ({ release: null as (() => void) | null }));

vi.mock("node:child_process", () => ({
  spawn: () => ({ pid: 4242, unref: () => {}, once: (event: string, callback: (value: unknown) => void) => {
    if (event === "exit") queueMicrotask(() => callback(0));
  } }),
  execFileSync: () => "",
  execFile: (_command: string, args: string[], _options: unknown, callback: (error: Error | null, stdout: string, stderr: string) => void) => {
    if (args.join(" ") === "-m tap service socket") {
      tap.release = () => callback(null, JSON.stringify({ socket: SOCKET, consent: { PROBE_TELEMETRY: "off" } }) + "\n", "");
      return;
    }
    callback(null, JSON.stringify({ session_id: args[args.indexOf("--session") + 1], tracking: true, signal: "on", seeded: true, source: "machine" }), "");
  },
}));

const { registerExtension } = await import("./shimHarness.js");
const { findServiceDir, HOOK_ENTRY_FILE } = await import("../src/forwarding.js");

let root: string;
let extensionDir: string;

beforeAll(() => ({ root, extensionDir } = makePiRoot()));

afterAll(() => {
  rmSync(root, { recursive: true, force: true });
  rmSync(dirname(SOCKET), { recursive: true, force: true });
});

describe("pi's opt-outs reach the service once a slow lookup lands", () => {
  it("says hello again with them to the machine service, without waiting for pi's next event", async () => {
    const service = await fakeService(SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
    const bypass = await fakeService(ENTRY_SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
    const entry = join(findServiceDir(process.env)!, HOOK_ENTRY_FILE);
    try {
      mkdirSync(findServiceDir(process.env)!, { recursive: true });
      writeFileSync(entry, JSON.stringify({ v: 1, socket: ENTRY_SOCKET, queue: "/nowhere", runner: ["python3", "-c", "pass"] }));
      await startSession(registerExtension, root, extensionDir);
      const hellos = (to: typeof service) => to.requests.filter((r) => r.method === "service.hello").map((r) => r.params as Record<string, unknown>);
      await vi.waitFor(() => expect(hellos(bypass).length).toBeGreaterThan(0), { timeout: 3000 });
      expect(hellos(bypass).every((hello) => hello.consent === undefined)).toBe(true); // sent before the lookup landed
      tap.release!();
      await vi.waitFor(() => {
        expect(hellos(service).at(-1)?.consent).toEqual({ PROBE_TELEMETRY: "off" });
        expect(service.requests.at(-1)?.method).toBe("service.status"); // sent once the hello is answered
      }, { timeout: 3000 });
    } finally {
      rmSync(entry, { force: true });
      await service.close();
      await bypass.close();
    }
  });
});
