/**
 * pi's opt-outs stay owed until the machine service itself answers the hello that carries them (N7,
 * T12b): a hello its socket never took (a service restarting) is said again at the next turn's start.
 * Its own file: the lookup is asked once per pi process.
 */
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import { makePiRoot, startSession } from "./consentSetup.js";
import { answer, fakeService, socketFolder } from "./fakeService.js";

const SOCKET = join(socketFolder(), "service.sock");
/** The hook entry's socket: the bypass responder's while tripped (D12). */
const ENTRY_SOCKET = join(dirname(SOCKET), "bypass.sock");

vi.mock("node:child_process", () => ({
  spawn: () => ({ pid: 4242, unref: () => {}, once: (event: string, callback: (value: unknown) => void) => {
    if (event === "exit") queueMicrotask(() => callback(0));
  } }),
  execFileSync: () => "",
  execFile: (_command: string, args: string[], _options: unknown, callback: (error: Error | null, stdout: string, stderr: string) => void) => {
    if (args.join(" ") === "-m tap service socket") {
      callback(null, JSON.stringify({ socket: SOCKET, consent: { PROBE_TELEMETRY: "off" } }) + "\n", "");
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

describe("pi's opt-outs are said again until the machine service answers", () => {
  it("retries at the next turn's start after its socket took nothing", async () => {
    const bypass = await fakeService(ENTRY_SOCKET, (request) => request.method === "service.status"
      ? { error: { code: -32601, message: "the service is bypassed" } } : { result: answer({ actions: [] }) },
    { caps: ["hooks.proxy.v2"] });
    const entry = join(findServiceDir(process.env)!, HOOK_ENTRY_FILE);
    let service: Awaited<ReturnType<typeof fakeService>> | null = null;
    try {
      mkdirSync(findServiceDir(process.env)!, { recursive: true });
      writeFileSync(entry, JSON.stringify({ v: 1, socket: ENTRY_SOCKET, queue: "/nowhere", runner: ["python3", "-c", "pass"] }));
      // The machine service is restarting: nothing listens on its socket yet.
      const run = await startSession(registerExtension, root, extensionDir);
      await new Promise((resolve) => setTimeout(resolve, 200)); // the failed hello settles
      service = await fakeService(SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
      await run("before_agent_start", { prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} });
      await vi.waitFor(() => expect(service!.requests.map((r) => r.method)).toEqual(["service.hello", "service.status"]), { timeout: 3000 });
      expect((service.requests[0].params as Record<string, unknown>).consent).toEqual({ PROBE_TELEMETRY: "off" });
      // Answered: the next turn says nothing more.
      await run("before_agent_start", { prompt: "again", systemPrompt: "BASE", systemPromptOptions: {} });
      await new Promise((resolve) => setTimeout(resolve, 200));
      expect(service.requests).toHaveLength(2);
    } finally {
      rmSync(entry, { force: true });
      await service?.close();
      await bypass.close();
    }
  });
});
