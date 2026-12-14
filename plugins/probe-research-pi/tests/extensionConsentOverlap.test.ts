/**
 * A turn that comes while pi's opt-outs' hello is under way is not lost (N7, T12b): if that hello
 * fails, the turn's try runs after it, so an idle pi does not wait for another turn. Its own file: the
 * lookup is asked once per pi process.
 */
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import { makePiRoot, startSession } from "./consentSetup.js";
import { answer, fakeService, socketFolder } from "./fakeService.js";

const SOCKET = join(socketFolder(), "service.sock");
/** The hook entry's socket: where pi's other events go. */
const ENTRY_SOCKET = join(dirname(SOCKET), "entry.sock");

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
const { HELLO_WAIT_MS } = await import("../src/serviceForward.js");
const { findServiceDir, HOOK_ENTRY_FILE } = await import("../src/forwarding.js");

let root: string;
let extensionDir: string;

beforeAll(() => ({ root, extensionDir } = makePiRoot()));

afterAll(() => {
  vi.useRealTimers();
  rmSync(root, { recursive: true, force: true });
  rmSync(dirname(SOCKET), { recursive: true, force: true });
});

const PROMPT = { prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} };

describe("a turn during the opt-outs' hello", () => {
  it("runs a try that came while a hello was under way, once that hello fails", async () => {
    // A clock that moves only when told: the wedged hello stays under way until the test lets it give up.
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    const other = await fakeService(ENTRY_SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
    // A wedged service: it takes the hello and never answers (pi gives up on a hello after 0.5 s).
    const wedged = await fakeService(SOCKET, () => ({ silent: true }), { isFrozen: true });
    const entry = join(findServiceDir(process.env)!, HOOK_ENTRY_FILE);
    let service: Awaited<ReturnType<typeof fakeService>> | null = null;
    try {
      mkdirSync(findServiceDir(process.env)!, { recursive: true });
      writeFileSync(entry, JSON.stringify({ v: 1, socket: ENTRY_SOCKET, queue: "/nowhere", runner: ["python3", "-c", "pass"] }));
      const run = await startSession(registerExtension, root, extensionDir);
      await vi.waitFor(() => expect(wedged.requests.length).toBeGreaterThan(0), { timeout: 1000 });
      await run("before_agent_start", PROMPT); // while that hello is under way
      // The service comes back on the same path (the wedged one's connection stays open meanwhile).
      service = await fakeService(SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
      // Just past the wedged hello's wait: it gives up and the waiting try runs (a clock jumped further
      // would make that try give up too before its socket is read).
      await vi.advanceTimersByTimeAsync(HELLO_WAIT_MS + 50);
      vi.useRealTimers();
      await vi.waitFor(() => expect(service!.requests.map((r) => r.method)).toEqual(["service.hello", "service.status"]), { timeout: 3000 });
      expect((service.requests[0].params as Record<string, unknown>).consent).toEqual({ PROBE_TELEMETRY: "off" });
    } finally {
      vi.useRealTimers();
      rmSync(entry, { force: true });
      await wedged.close();
      await service?.close();
      await other.close();
    }
  });
});
