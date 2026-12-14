/**
 * A failed lookup is tried once more about 30 s later (N7, T12b), so an idle pi's opt-outs still reach
 * the machine service; a turn inside the lookup's retry wait asks nothing (not even the tap runtime, whose
 * uncached interpreter check blocks pi). Its own file: the lookup is asked once per pi process.
 */
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import { makePiRoot, startSession } from "./consentSetup.js";
import { answer, fakeService, socketFolder } from "./fakeService.js";

const SOCKET = join(socketFolder(), "service.sock");
/** The tap's lookups (the first fails) and the tap runtime's resolutions. */
const tap = vi.hoisted(() => ({ asked: 0, resolved: 0 }));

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

vi.mock("../src/core/tapRuntime.js", async (importOriginal) => {
  const real = await importOriginal<typeof import("../src/core/tapRuntime.js")>();
  return {
    ...real,
    resolveTapRuntime: (...args: Parameters<typeof real.resolveTapRuntime>) => {
      tap.resolved += 1;
      return real.resolveTapRuntime(...args);
    },
  };
});

const { registerExtension } = await import("./shimHarness.js");
const { findServiceDir, HOOK_ENTRY_FILE } = await import("../src/forwarding.js");

let root: string;
let extensionDir: string;

beforeAll(() => ({ root, extensionDir } = makePiRoot()));

afterAll(() => {
  vi.useRealTimers();
  rmSync(root, { recursive: true, force: true });
  rmSync(dirname(SOCKET), { recursive: true, force: true });
});

describe("a failed lookup is tried again without a next turn", () => {
  it("asks nothing at a turn inside the retry wait, then once more about 30 s later", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"], shouldAdvanceTime: true });
    const service = await fakeService(SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
    const entry = join(findServiceDir(process.env)!, HOOK_ENTRY_FILE);
    try {
      mkdirSync(findServiceDir(process.env)!, { recursive: true });
      writeFileSync(entry, JSON.stringify({ v: 1, socket: SOCKET, queue: "/nowhere", runner: ["python3", "-c", "pass"] }));
      const run = await startSession(registerExtension, root, extensionDir);
      const armedBy = Date.now(); // the failed lookup armed its retry before this
      expect(tap.asked).toBe(1); // failed
      const resolvedBefore = tap.resolved;
      await run("before_agent_start", { prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} });
      expect(tap.resolved).toBe(resolvedBefore); // inside the retry wait: no runtime check on the turn's path
      expect(tap.asked).toBe(1);
      // pi sits idle until the retry is due; then real time again, so the hello's own waits run on the clock
      // that delivers its answer (a fake one jumped past would give up before the socket is read).
      await vi.advanceTimersByTimeAsync(armedBy + 30_000 - Date.now());
      vi.useRealTimers();
      await vi.waitFor(() => expect(tap.asked).toBe(2), { timeout: 3000 });
      await vi.waitFor(() => expect(service.requests.at(-1)?.method).toBe("service.status"), { timeout: 3000 });
      const hello = service.requests.at(-2)!;
      expect(hello.method).toBe("service.hello");
      expect((hello.params as Record<string, unknown>).consent).toEqual({ PROBE_TELEMETRY: "off" });
    } finally {
      vi.useRealTimers();
      rmSync(entry, { force: true });
      await service.close();
    }
  });
});
