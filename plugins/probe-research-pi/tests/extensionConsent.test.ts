/**
 * pi's first hello carries its report opt-outs (N7, T12b) even when a running service's hook entry
 * names the socket at once and the tap's lookup (a Python start) is still under way: the session
 * start waits for it, bounded. While the hook entry names the bypass responder (D12), which drops a
 * hello's vote, pi still says hello with them to the machine service's own socket. Its own file: the
 * lookup is asked once per pi process.
 */
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import { makePiRoot, startSession } from "./consentSetup.js";
import { answer, fakeService, socketFolder } from "./fakeService.js";

const SOCKET = join(socketFolder(), "service.sock");
/** The hook entry's socket: the bypass responder's while tripped (D12). */
const ENTRY_SOCKET = join(dirname(SOCKET), "bypass.sock");
/** How long the stand-in tap takes to answer: past the session start's own work, inside its bound. */
const LOOKUP_MS = 300;

vi.mock("node:child_process", () => ({
  spawn: () => ({ pid: 4242, unref: () => {}, once: (event: string, callback: (value: unknown) => void) => {
    if (event === "exit") queueMicrotask(() => callback(0));
  } }),
  execFileSync: () => "",
  execFile: (_command: string, args: string[], _options: unknown, callback: (error: Error | null, stdout: string, stderr: string) => void) => {
    if (args.join(" ") === "-m tap service socket") {
      setTimeout(() => callback(null, JSON.stringify({ socket: SOCKET, consent: { PROBE_TELEMETRY: "off" } }) + "\n", ""), LOOKUP_MS);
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

describe("pi's opt-outs reach the service from its first hello", () => {
  it("waits for the tap's lookup, then says hello with them to the machine service past the bypass", async () => {
    const service = await fakeService(SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
    const bypass = await fakeService(ENTRY_SOCKET, (request) => request.method === "service.status"
      ? { error: { code: -32601, message: "the service is bypassed" } } : { result: answer({ actions: [] }) },
    { caps: ["hooks.proxy.v2"] });
    const entry = join(findServiceDir(process.env)!, HOOK_ENTRY_FILE);
    try {
      mkdirSync(findServiceDir(process.env)!, { recursive: true });
      writeFileSync(entry, JSON.stringify({ v: 1, socket: ENTRY_SOCKET, queue: "/nowhere", runner: ["python3", "-c", "pass"] }));
      await startSession(registerExtension, root, extensionDir);
      const hellos = bypass.requests.filter((r) => r.method === "service.hello").map((r) => r.params as Record<string, unknown>);
      expect(hellos.length).toBeGreaterThan(0);
      for (const hello of hellos) expect(hello.consent).toEqual({ PROBE_TELEMETRY: "off" });
      // The bypass answered those and dropped the vote: the machine service hears it on its own socket.
      await vi.waitFor(() => expect(service.requests.map((r) => r.method)).toEqual(["service.hello", "service.status"]), { timeout: 3000 });
      expect((service.requests[0].params as Record<string, unknown>).consent).toEqual({ PROBE_TELEMETRY: "off" });
    } finally {
      rmSync(entry, { force: true });
      await service.close();
      await bypass.close();
    }
  });
});
