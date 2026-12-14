/**
 * pi's consent is asked again at a turn's start while unknown (N7, T12b): a version pi switched to
 * mid-chat, or a session start whose lookup failed, has no session start of its own to ask it. Its own
 * file: the lookup is asked once per pi process.
 */
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import { makePiRoot, startSession } from "./consentSetup.js";
import { answer, fakeService, socketFolder } from "./fakeService.js";

const SOCKET = join(socketFolder(), "service.sock");
/** The tap's lookups: the first fails (an unreadable answer), the rest answer. */
const tap = vi.hoisted(() => ({ asked: 0 }));

vi.mock("node:child_process", () => ({
  spawn: () => ({ pid: 4242, unref: () => {}, once: (event: string, callback: (value: unknown) => void) => {
    if (event === "exit") queueMicrotask(() => callback(0));
  } }),
  execFileSync: () => "",
  execFile: (_command: string, args: string[], _options: unknown, callback: (error: Error | null, stdout: string, stderr: string) => void) => {
    if (args.join(" ") === "-m tap service socket") {
      tap.asked += 1;
      if (tap.asked === 1) callback(new Error("the tap did not start"), "", "");
      else callback(null, JSON.stringify({ socket: SOCKET, consent: { PROBE_TELEMETRY: "off" } }) + "\n", "");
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

describe("a turn asks for pi's consent while it is unknown", () => {
  it("learns it at the next turn's start and says hello with it", async () => {
    const service = await fakeService(SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
    const entry = join(findServiceDir(process.env)!, HOOK_ENTRY_FILE);
    try {
      mkdirSync(findServiceDir(process.env)!, { recursive: true });
      writeFileSync(entry, JSON.stringify({ v: 1, socket: SOCKET, queue: "/nowhere", runner: ["python3", "-c", "pass"] }));
      const run = await startSession(registerExtension, root, extensionDir);
      const hellos = () => service.requests.filter((r) => r.method === "service.hello").map((r) => r.params as Record<string, unknown>);
      expect(hellos().every((hello) => hello.consent === undefined)).toBe(true); // its lookups failed
      vi.useFakeTimers({ toFake: ["Date"], now: Date.now() + 60_000 }); // past the lookup's retry wait
      await run("before_agent_start", { prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} });
      await vi.waitFor(() => expect(hellos().at(-1)?.consent).toEqual({ PROBE_TELEMETRY: "off" }), { timeout: 3000 });
    } finally {
      vi.useRealTimers();
      rmSync(entry, { force: true });
      await service.close();
    }
  });
});
