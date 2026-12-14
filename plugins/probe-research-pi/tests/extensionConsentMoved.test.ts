/**
 * A socket that took pi's opt-outs' hello is asked of the tap again (N7, T12b): the service may have
 * moved it (a lookup before its first start can name a path it never listens on). Its own file: the
 * lookup is asked once per pi process.
 */
import { rmSync } from "node:fs";
import { dirname, join } from "node:path";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import { makePiRoot, startSession } from "./consentSetup.js";
import { answer, fakeService, socketFolder } from "./fakeService.js";

const FOLDER = socketFolder();
/** What the first lookup names (nothing listens there), then where the service is. */
const OLD_SOCKET = join(FOLDER, "old.sock");
const SOCKET = join(FOLDER, "service.sock");
const tap = vi.hoisted(() => ({ asked: 0 }));

vi.mock("node:child_process", () => ({
  spawn: () => ({ pid: 4242, unref: () => {}, once: (event: string, callback: (value: unknown) => void) => {
    if (event === "exit") queueMicrotask(() => callback(0));
  } }),
  execFileSync: () => "",
  execFile: (_command: string, args: string[], _options: unknown, callback: (error: Error | null, stdout: string, stderr: string) => void) => {
    if (args.join(" ") === "-m tap service socket") {
      tap.asked += 1;
      const socket = tap.asked === 1 ? OLD_SOCKET : SOCKET;
      callback(null, JSON.stringify({ socket, consent: { PROBE_TELEMETRY: "off" } }) + "\n", "");
      return;
    }
    callback(null, JSON.stringify({ session_id: args[args.indexOf("--session") + 1], tracking: true, signal: "on", seeded: true, source: "machine" }), "");
  },
}));

const { registerExtension } = await import("./shimHarness.js");

let root: string;
let extensionDir: string;

beforeAll(() => ({ root, extensionDir } = makePiRoot()));

afterAll(() => {
  vi.useRealTimers();
  rmSync(root, { recursive: true, force: true });
  rmSync(dirname(SOCKET), { recursive: true, force: true });
});

describe("a socket that took nothing is looked up again", () => {
  it("says hello with pi's opt-outs where the service listens now", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"], shouldAdvanceTime: true });
    const service = await fakeService(SOCKET, () => ({ result: answer({ actions: [] }) }), { caps: ["hooks.proxy.v2"] });
    try {
      await startSession(registerExtension, root, extensionDir);
      await vi.waitFor(() => expect(tap.asked).toBe(1));
      const armedBy = Date.now() + 200; // the hello to the old path fails at once and arms its retry
      await new Promise((resolve) => setImmediate(resolve));
      // pi sits idle until the retry; then real time again, so the hello's waits run on the clock its answer comes on.
      await vi.advanceTimersByTimeAsync(armedBy + 30_000 - Date.now());
      vi.useRealTimers();
      await vi.waitFor(() => expect(tap.asked).toBe(2), { timeout: 3000 });
      await vi.waitFor(() => expect(service.requests.map((r) => r.method)).toEqual(["service.hello", "service.status"]), { timeout: 3000 });
      expect((service.requests[0].params as Record<string, unknown>).consent).toEqual({ PROBE_TELEMETRY: "off" });
    } finally {
      vi.useRealTimers();
      await service.close();
    }
  });
});
