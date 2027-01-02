/**
 * pi's events go to the Probe service (PR 7, D50; service-only task 16: every turn, on every
 * machine), through the real shim and implementation, against a stand-in service on a real Unix
 * socket. A service that does not take them leaves the turn unchanged: pi runs no code of its own.
 *
 * Its own file: the socket path is asked once per pi process, so every test here shares one.
 */
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer as createHttpServer, type Server as HttpServer } from "node:http";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";

import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { ForwardBudget } from "../src/forwarding.js";
import { answer, denial, fakeService, socketFolder, type Behaviour, type FakeService } from "./fakeService.js";

const SOCKET = join(socketFolder(), "service.sock");

vi.mock("node:child_process", () => ({
  spawn: () => ({
    pid: 4242,
    unref: () => {},
    once: (event: string, callback: (value: unknown) => void) => {
      if (event === "exit") queueMicrotask(() => callback(0));
    },
  }),
  execFileSync: () => "",
  execFile: (_command: string, args: string[], _options: unknown, callback: (error: Error | null, stdout: string, stderr: string) => void) => {
    if (args.join(" ") === "-m tap service socket") {
      // As the tap prints it: the socket, and pi's own switches for its hello (N7, T12b).
      callback(null, JSON.stringify({ socket: SOCKET, consent: { PROBE_TELEMETRY: "off" } }) + "\n", "");
      return;
    }
    callback(null, JSON.stringify({ session_id: args[args.indexOf("--session") + 1], tracking: true, signal: "on", seeded: true, source: "machine" }), "");
  },
}));

// Probe's MCP connect, held open by a test that wants to settle it itself; else the real one.
const mcpControl = vi.hoisted(() => ({ isHeld: false, settles: [] as Array<(result: unknown) => void> }));
vi.mock("../src/mcpBridge.js", async (importOriginal) => {
  const real = await importOriginal<typeof import("../src/mcpBridge.js")>();
  return {
    ...real,
    connectMcp: (deps: Parameters<typeof real.connectMcp>[0]) =>
      mcpControl.isHeld ? new Promise((resolve) => mcpControl.settles.push(resolve)) : real.connectMcp(deps),
  };
});

const { registerExtension } = await import("./shimHarness.js");
const { findServiceDir, HOOK_ENTRY_FILE } = await import("../src/forwarding.js");
const { extensionLogFile, probeStateDir } = await import("../src/core/paths.js");
const { CAP_HOOKS_PROXY_V2 } = await import("../src/serviceForward.js");

let root: string;
let extensionDir: string;
let service: FakeService | null = null;

beforeAll(() => {
  root = mkdtempSync(join(tmpdir(), "pi-ext-fwd-"));
  extensionDir = join(root, "plugins", "probe-research-pi");
  mkdirSync(extensionDir, { recursive: true });
  for (const folder of ["probe-research", "probe-research-daemon"]) {
    mkdirSync(join(root, "plugins", folder, "hooks"), { recursive: true });
    writeFileSync(join(root, "plugins", folder, "hooks", "dispatch.py"), "");
  }
  const bin = join(root, "bin");
  mkdirSync(bin);
  for (const name of ["probe", "python3"]) {
    writeFileSync(join(bin, name), "#!/bin/sh\nexit 0\n");
    chmodSync(join(bin, name), 0o755);
  }
  process.env.PATH = `${bin}${delimiter}${process.env.PATH ?? ""}`;
  process.env.PROBE_PI_TAP_PLUGIN_DIR = join(root, "tap-state");
});

afterAll(() => rmSync(root, { recursive: true, force: true }));

afterEach(async () => {
  await service?.close();
  service = null;
});

async function serve(behaviour: (request: Record<string, unknown>) => Behaviour, caps = [CAP_HOOKS_PROXY_V2]): Promise<FakeService> {
  service = await fakeService(SOCKET, behaviour, { caps });
  return service;
}

/** v2 events the service was asked, by pi's own name. */
function forwarded(fake: FakeService): string[] {
  return fake.requests
    .filter((r) => r.method === "hooks.run" && (r.params as Record<string, unknown>).v === 2)
    .map((r) => (r.params as Record<string, unknown>).event as string);
}

function eventOf(request: Record<string, unknown>): string | undefined {
  return (request.params as Record<string, unknown> | undefined)?.event as string | undefined;
}

let sessions = 0;
async function start(): Promise<{ on: (name: string) => (event: unknown, ctx: unknown) => Promise<any>; ctx: any; sent: unknown[][] }> {
  const handlers = new Map<string, (event: unknown, ctx: unknown) => unknown>();
  const sent: unknown[][] = [];
  const api = {
    on: (event: string, handler: (event: unknown, ctx: unknown) => unknown) => handlers.set(event, handler),
    registerCommand: () => {},
    sendMessage: (...args: unknown[]) => sent.push(args),
    getActiveTools: () => ["read", "bash", "edit", "write"],
    setActiveTools: () => {},
  };
  await registerExtension(api as never, extensionDir);
  sessions += 1;
  const sessionId = `fwd-${sessions}-${Date.now()}`;
  const notices: string[] = [];
  const ctx = {
    hasUI: true,
    notices,
    ui: { notify: (text: string) => notices.push(text), setStatus: () => {}, select: async () => undefined },
    cwd: root,
    sessionManager: { getSessionId: () => sessionId, getSessionFile: () => undefined },
  };
  await handlers.get("session_start")!({ reason: "startup" }, ctx);
  return { on: (name) => handlers.get(name) as (event: unknown, ctx: unknown) => Promise<any>, ctx, sent };
}

describe("every turn goes to the service", () => {
  it("says every hello with pi's own opt-outs, so the service counts pi as a voter (N7, T12b)", async () => {
    const fake = await serve(() => ({ result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    const hellos = fake.requests.filter((r) => r.method === "service.hello").map((r) => r.params as Record<string, unknown>);
    expect(hellos.length).toBeGreaterThan(1);
    for (const hello of hellos) expect(hello.consent).toEqual({ PROBE_TELEMETRY: "off" });
  });

  it("runs the session start there and keeps its context for every turn's prompt", async () => {
    const fake = await serve((request) => {
      if (eventOf(request) === "session_start") return { result: answer({ actions: [{ kind: "context", text: "SERVICE CONTEXT" }, { kind: "notify", text: "hello person", level: "info" }] }) };
      if (eventOf(request) === "before_agent_start") {
        return { result: answer({ actions: [{ kind: "message", text: "a daemon answer" }, { kind: "receipt", receipt: "cd".repeat(16) }] }) };
      }
      if (request.method === "hooks.ack") return { result: { acked: true } };
      return { result: answer({ actions: [] }) };
    });
    const { on, ctx } = await start();
    expect(ctx.notices).toContain("hello person");
    const turn = await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(turn.systemPrompt).toContain("BASE");
    expect(turn.systemPrompt).toContain("SERVICE CONTEXT");
    expect(turn.message).toEqual({ customType: "probe-daemon", content: "a daemon answer", display: false });
    expect(forwarded(fake)).toEqual(["session_start", "before_agent_start"]);
    await vi.waitFor(() => expect(fake.requests.some((r) => r.method === "hooks.ack")).toBe(true));
    expect(fake.requests.find((r) => r.method === "hooks.ack")!.params).toEqual({ receipt: "cd".repeat(16), shown: true });
  });

  it.each([true, false])("reads the switch back when the service's prompt route put an inline chat on again (%s)", async (goesBack) => {
    const files: { sessions: string; sid: string } = { sessions: join(probeStateDir(process.env), "sessions"), sid: "" };
    const inline = () => join(files.sessions, `${files.sid}.inline`);
    const fake = await serve((request) => {
      if (request.method === "session.initialize") {
        files.sid = (request.params as Record<string, unknown>).sid as string;
        const state = existsSync(join(files.sessions, `${files.sid}.state`)) ? readFileSync(join(files.sessions, `${files.sid}.state`), "utf8") : "full";
        return { result: { state: { session_id: files.sid, tracking: true, signal: "on", seeded: true, source: "machine", state, profile: "daemon", auto: true } } };
      }
      if (eventOf(request) === "before_agent_start" && goesBack) {
        rmSync(inline());
        writeFileSync(join(files.sessions, `${files.sid}.state`), "daemon");
        return { result: answer({ actions: [{ kind: "message", text: "Probe is now `on (daemon)`" }] }) };
      }
      return { result: answer({ actions: [] }) };
    });
    const { on, ctx } = await start();
    mkdirSync(files.sessions, { recursive: true });
    writeFileSync(join(files.sessions, `${files.sid}.state`), "full");
    writeFileSync(inline(), JSON.stringify({ from: "daemon", since: 1, reason: "daemon_down" }));
    const reads = () => fake.requests.filter((r) => r.method === "session.initialize").length;
    const before = reads();
    const turn = await on("before_agent_start")({ prompt: "now eval it", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(reads() - before).toBe(goesBack ? 1 : 0);
    if (goesBack) expect(turn.message.content).toBe("Probe is now `on (daemon)`");
  });

  it("hands an off auto chat's prompt to the service for its one line, and nothing else (probe auto mode)", async () => {
    let auto = true;
    const fake = await serve((request) => {
      if (request.method === "session.initialize") {
        const sid = (request.params as Record<string, unknown>).sid;
        return { result: { state: { session_id: sid, tracking: false, signal: "off", seeded: true, source: "machine", state: "off", auto } } };
      }
      if (eventOf(request) === "before_agent_start") {
        return { result: answer({ actions: [{ kind: "message", text: "Probe is off for this chat (auto mode)." }, { kind: "system_prompt", text: "TEAM NOTE" }] }) };
      }
      return { result: answer({ actions: [] }) };
    });
    const first = await start();
    const turn = await first.on("before_agent_start")({ prompt: "fix the CSS", systemPrompt: "BASE", systemPromptOptions: {} }, first.ctx);
    expect(turn).toEqual({ message: { customType: "probe-daemon", content: "Probe is off for this chat (auto mode).", display: false } });
    expect(forwarded(fake)).toContain("before_agent_start");
    // The researcher's own off chat (not auto): nothing of Probe rides the prompt.
    auto = false;
    const asked = forwarded(fake).length;
    const second = await start();
    expect(await second.on("before_agent_start")({ prompt: "fix the CSS", systemPrompt: "BASE", systemPromptOptions: {} }, second.ctx)).toBeUndefined();
    expect(forwarded(fake).slice(asked)).toEqual(["session_start"]);
  });

  it.each([[true, ["probe_team"]], [false, []]])("says before each prompt whether a person is there for the Probe team's messages (%s)", async (hasUI, origins) => {
    let said: unknown;
    let own: unknown; // the file may be another pi's by then: the prompt says it for this one
    let path = "";
    await serve((request) => {
      if (eventOf(request) === "before_agent_start") {
        said = JSON.parse(readFileSync(path, "utf8")).origins;
        own = JSON.parse((request.params as Record<string, unknown>).payload as string).is_attended;
      }
      return { result: answer({ actions: [] }) };
    });
    const { on, ctx } = await start();
    path = join(probeStateDir(process.env), "reads", "labels", `${ctx.sessionManager.getSessionId()}.json`);
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, { ...ctx, hasUI });
    expect(said).toEqual(origins);
    expect(own).toBe(hasUI);
  });

  it("asks the service's pre-tool routes, and only them: pi's own guard does not run", async () => {
    const fake = await serve((request) => (eventOf(request) === "tool_call"
      ? { result: answer({ actions: [{ kind: "block", text: "`bash` refused by the routes" }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(await on("tool_call")({ toolName: "bash", toolCallId: "c1", input: { command: "probe x" } }, ctx))
      .toEqual({ block: true, reason: "`bash` refused by the routes" });
    const run = fake.requests.filter((r) => eventOf(r) === "tool_call").at(-1)!.params as Record<string, unknown>;
    expect(JSON.parse(run.payload as string)).toMatchObject({ tool_name: "bash", input: { command: "probe x" }, tool_call_id: "c1" });
    // The service's answer is the whole answer (Richard 2026-11-03: hooks are plumbing).
    await service!.close();
    await serve(() => ({ result: answer({ actions: [] }) }));
    const { approvalsDir } = await import("../src/core/paths.js");
    expect(await on("tool_call")({ toolName: "write", input: { path: join(approvalsDir(process.env), "answers", "x.json"), content: "{}" } }, ctx))
      .toBeUndefined();
  });

  it("sends a big write without its body, and refuses a tool call too big to check without asking (C1)", async () => {
    const fake = await serve(() => ({ result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    const big = "x".repeat(2 << 20);
    expect(await on("tool_call")({ toolName: "write", toolCallId: "w1", input: { path: "notes.md", content: big } }, ctx)).toBeUndefined();
    const sent = JSON.parse((fake.requests.filter((r) => eventOf(r) === "tool_call").at(-1)!.params as Record<string, unknown>).payload as string);
    expect(sent.input).toEqual({ path: "notes.md" });
    const before = fake.requests.length;
    for (const size of [300 * 1024, 1200 * 1024]) {
      const refused = await on("tool_call")({ toolName: "bash", toolCallId: "b1", input: { command: "echo " + "a".repeat(size) } }, ctx);
      expect(refused.block).toBe(true);
      expect(refused.reason).toContain("too large for Probe's guard");
    }
    expect(fake.requests.length).toBe(before);
  });

  it("refuses only a forged tool call; out of time or any other refusal goes on", async () => {
    let reply: Record<string, unknown> = { refused: "the caller is not a running pi process", reason: "not_harness" };
    await serve((request) => (eventOf(request) === "tool_call" ? { result: reply } : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    const forged = await on("tool_call")({ toolName: "bash", toolCallId: "c2", input: { command: "ls" } }, ctx);
    expect(forged.block).toBe(true);
    expect(forged.reason).toContain("found no running agent");
    // A slow service never stops the agent; a broken plugin folder (the service's `no_routes`) neither.
    reply = answer({ actions: [], exit_code: null, timed_out: true });
    expect(await on("tool_call")({ toolName: "bash", toolCallId: "c3", input: { command: "ls" } }, ctx)).toBeUndefined();
    reply = { refused: "the dispatcher would not run: the plugin folder is incomplete", reason: "no_routes" };
    expect(await on("tool_call")({ toolName: "bash", toolCallId: "c4", input: { command: "ls" } }, ctx)).toBeUndefined();
  });

  it("sends the typed switch only for a line a person typed", async () => {
    const fake = await serve(() => ({ result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    const typed = await on("input")({ text: "/skill:track-work on", source: "interactive" }, ctx);
    expect(typed.action).toBe("transform");
    expect(typed.text).toContain("/skill:track-work on");
    expect(typed.text.length).toBeGreaterThan("/skill:track-work on".length); // the switch moved: pi's own notice follows
    const before = forwarded(fake).filter((e) => e === "input").length;
    await on("input")({ text: "/skill:track-work off", source: "rpc" }, ctx);
    expect(forwarded(fake).filter((e) => e === "input").length).toBe(before);
  });

  it("tells the person /probe auto's outcome, never says the switch moved, and gives that turn no auto line", async () => {
    let line = "Probe: auto mode again for this chat - the agent sets Probe by the work from your next request.";
    const fake = await serve((request) => (eventOf(request) === "input"
      ? { result: answer({ actions: [{ kind: "notify", text: line, level: "info" }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    const prompts = () => fake.requests.filter((r) => eventOf(r) === "before_agent_start")
      .map((r) => JSON.parse((r.params as Record<string, unknown>).payload as string));
    const typed = await on("input")({ text: "/probe auto", source: "interactive" }, ctx);
    expect(typed).toEqual({ action: "transform", text: `/skill:probe auto\n\n(${line})` });
    expect(ctx.notices).toContain(line);
    await on("before_agent_start")({ prompt: typed.text, systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1)).toMatchObject({ typed_switch: true });
    await on("before_agent_start")({ prompt: "fix the CSS", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1).typed_switch).toBeUndefined();
    // A computer in manual mode refuses it: the refusal is said, and no move is claimed.
    line = "Probe: this computer is in manual mode, so this chat has no auto mode to return to. `probe session control auto` turns auto mode on.";
    const refused = await on("input")({ text: "/probe auto", source: "interactive" }, ctx);
    expect(refused.text).toBe(`/skill:probe auto\n\n(${line})`);
    expect(refused.text).not.toContain("switch was just moved");
    expect(ctx.notices).toContain(line);
  });

  it.each(["/probe off", "/probe read", "/probe"])("tells the person of the runs a typed %s leaves waiting", async (text) => {
    const line = '1 run of this chat still waits on this computer for its project: "Baseline".';
    const fake = await serve((request) => (eventOf(request) === "input"
      ? { result: answer({ actions: [{ kind: "notify", text: line, level: "info" }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    const typed = await on("input")({ text, source: "interactive" }, ctx);
    expect(ctx.notices).toContain(line);
    expect(typed.text).toContain("switch was just moved");
    expect(forwarded(fake)).toContain("input");
  });

  it("marks only the /probe auto line's own turn, never an earlier prompt still queued", async () => {
    const line = "Probe: auto mode again for this chat - the agent sets Probe by the work from your next request.";
    const fake = await serve((request) => (eventOf(request) === "input"
      ? { result: answer({ actions: [{ kind: "notify", text: line, level: "info" }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    const prompts = () => fake.requests.filter((r) => eventOf(r) === "before_agent_start")
      .map((r) => JSON.parse((r.params as Record<string, unknown>).payload as string));
    const typed = await on("input")({ text: "/probe auto", source: "interactive" }, ctx);
    // The earlier prompt's turn starts first: it keeps its auto line, and the mark waits.
    await on("before_agent_start")({ prompt: "fix the CSS", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1).typed_switch).toBeUndefined();
    // pi expands the `/skill:` line (the skill's block, then its arguments) before the turn starts.
    const expanded = `<skill name="probe" location="/x/SKILL.md">\nbody\n</skill>\n\n${typed.text.slice("/skill:probe ".length)}`;
    await on("before_agent_start")({ prompt: expanded, systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1)).toMatchObject({ typed_switch: true });
    await on("before_agent_start")({ prompt: expanded, systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1).typed_switch).toBeUndefined(); // taken once
  });

  it("keeps a /probe auto line's mark through later input, and one mark per queued /probe auto line", async () => {
    const line = "Probe: auto mode again for this chat - the agent sets Probe by the work from your next request.";
    const fake = await serve((request) => (eventOf(request) === "input"
      ? { result: answer({ actions: [{ kind: "notify", text: line, level: "info" }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    const prompts = () => fake.requests.filter((r) => eventOf(r) === "before_agent_start")
      .map((r) => JSON.parse((r.params as Record<string, unknown>).payload as string));
    const typed = await on("input")({ text: "/probe auto", source: "interactive" }, ctx);
    // A line typed while the `/probe auto` turn is queued: the mark stays for the `/probe auto` turn.
    await on("input")({ text: "fix the CSS", source: "interactive" }, ctx);
    await on("before_agent_start")({ prompt: typed.text, systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1)).toMatchObject({ typed_switch: true });
    await on("before_agent_start")({ prompt: "fix the CSS", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1).typed_switch).toBeUndefined();
    // Two `/probe auto` lines queued: each turn keeps its own mark.
    const first = await on("input")({ text: "/probe auto", source: "interactive" }, ctx);
    const second = await on("input")({ text: "/probe auto", source: "interactive" }, ctx);
    await on("before_agent_start")({ prompt: first.text, systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1)).toMatchObject({ typed_switch: true });
    await on("before_agent_start")({ prompt: second.text, systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1)).toMatchObject({ typed_switch: true });
    await on("before_agent_start")({ prompt: second.text, systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1).typed_switch).toBeUndefined(); // each taken once
  });

  it("treats /probe auto as not run when an older service gives it no hand-back line", async () => {
    const fake = await serve(() => ({ result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    const prompts = () => fake.requests.filter((r) => eventOf(r) === "before_agent_start")
      .map((r) => JSON.parse((r.params as Record<string, unknown>).payload as string));
    expect(await on("input")({ text: "/probe auto", source: "interactive" }, ctx)).toEqual({ action: "continue" });
    expect(ctx.notices).toEqual([]);
    await on("before_agent_start")({ prompt: "/probe auto", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1).typed_switch).toBeUndefined();
  });

  it("keeps /probe on as it was: no service notice, no mark on its turn, and no mark a later line inherits", async () => {
    const fake = await serve((request) => (eventOf(request) === "input"
      ? { result: answer({ actions: [{ kind: "notify", text: "Probe is on here.", level: "info" }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    const prompts = () => fake.requests.filter((r) => eventOf(r) === "before_agent_start")
      .map((r) => JSON.parse((r.params as Record<string, unknown>).payload as string));
    await on("input")({ text: "/probe on", source: "interactive" }, ctx);
    expect(ctx.notices).not.toContain("Probe is on here.");
    await on("before_agent_start")({ prompt: "/skill:probe on", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1).typed_switch).toBeUndefined();
    // A `/probe auto` whose line started no turn: the next line's prompt is not marked.
    await on("input")({ text: "/probe auto", source: "interactive" }, ctx);
    await on("input")({ text: "fix the CSS", source: "interactive" }, ctx);
    await on("before_agent_start")({ prompt: "fix the CSS", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(prompts().at(-1).typed_switch).toBeUndefined();
  });

  it("continues a completed run the service's owed route sends back, and never a stopped one", async () => {
    const fake = await serve((request) => (eventOf(request) === "agent_before_settle"
      ? { result: answer({ actions: [{ kind: "continue", text: "write your summary first" }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(await on("agent_before_settle")({ outcome: "completed" }, ctx)).toEqual({
      entries: [{ type: "custom_message", customType: "probe-owed", content: "write your summary first", display: true }],
      continue: true,
    });
    expect(await on("agent_before_settle")({ outcome: "aborted" }, ctx)).toBeUndefined();
    expect(forwarded(fake).filter((e) => e === "agent_before_settle")).toHaveLength(1);
  });

  it("shows the person the lines a turn's end and a late session start give (agent-feedback-setting D20)", async () => {
    const SENT = "[Probe] sent product feedback: run list is slow";
    let isUp = false;
    await serve((request) => {
      const say = (text: string) => ({ result: answer({ actions: [{ kind: "notify", text }] }) });
      if (eventOf(request) === "agent_before_settle") return say(SENT);
      if (eventOf(request) === "session_start") return isUp ? say("from the session start") : { error: { code: -32000, message: "" } };
      return { result: answer({ actions: [] }) };
    });
    const { on, ctx } = await start();
    isUp = true;
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    expect(ctx.notices).toContain("from the session start");
    expect(await on("agent_before_settle")({ outcome: "completed" }, ctx)).toBeUndefined();
    expect(ctx.notices.filter((n: string) => n === SENT)).toHaveLength(1);
  });

  it("says the researcher's state line the service gives back after a compaction, and nothing without one", async () => {
    const LINE = "Probe is on here (set by the researcher with /probe).";
    let line: string | null = LINE;
    const fake = await serve((request) => (eventOf(request) === "session_compact" && line
      ? { result: answer({ actions: [{ kind: "message", text: line }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx, sent } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    // A compaction pi retries mid-turn: steered into the retried turn.
    await on("session_compact")({ reason: "overflow", willRetry: true }, ctx);
    expect(sent).toEqual([[{ customType: "probe-daemon", content: LINE, display: false }, { deliverAs: "steer", triggerTurn: true }]]);
    // Any other: added at the turn's end, starting no turn of its own.
    await on("session_compact")({ reason: "threshold", willRetry: false }, ctx);
    expect(sent.at(-1)).toEqual([{ customType: "probe-daemon", content: LINE, display: false }, { deliverAs: "steer", triggerTurn: false }]);
    line = null;
    await on("session_compact")({ reason: "manual", willRetry: false }, ctx);
    expect(sent).toHaveLength(2);
    expect(forwarded(fake).filter((e) => e === "session_compact")).toHaveLength(3);
  });

  it("acks a compaction answer's receipt once its line is handed to pi, so its mark stays told", async () => {
    const LINE = "Probe is on here (set by the researcher with /probe).";
    const RECEIPT = "ef".repeat(16);
    const fake = await serve((request) => {
      if (request.method === "hooks.ack") return { result: { acked: true } };
      return eventOf(request) === "session_compact"
        ? { result: answer({ actions: [{ kind: "message", text: LINE }, { kind: "receipt", receipt: RECEIPT }] }) }
        : { result: answer({ actions: [] }) };
    });
    const { on, ctx, sent } = await start();
    await on("session_compact")({ reason: "threshold", willRetry: false }, ctx);
    expect(sent.at(-1)?.[0]).toMatchObject({ content: LINE });
    await vi.waitFor(() => expect(fake.requests.some((r) => r.method === "hooks.ack")).toBe(true));
    expect(fake.requests.find((r) => r.method === "hooks.ack")!.params).toEqual({ receipt: RECEIPT, shown: true });
  });

  it("waits briefly for a compaction's answer: a late one is given back by its receipt, never lost", () => {
    expect(ForwardBudget.session_compact.waitMs).toBeLessThanOrEqual(1000);
  });

  it("never ends the session at a reload", async () => {
    const fake = await serve(() => ({ result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    await on("session_shutdown")({ reason: "reload" }, ctx);
    expect(forwarded(fake)).not.toContain("session_shutdown");
  });
});

describe("pi runs no code of its own when the service does not take the turn", () => {
  it("with no ledger mark at all: every turn goes to the service", async () => {
    const fake = await serve((request) => (eventOf(request) === "tool_call"
      ? { result: answer({ actions: [{ kind: "block", text: "`write` refused" }] }) }
      : { result: answer({ actions: [] }) }));
    const { on, ctx } = await start();
    await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx);
    const refused = await on("tool_call")({ toolName: "write", input: { path: "notes.md", content: "x" } }, ctx);
    expect(refused).toEqual({ block: true, reason: "`write` refused" });
    expect(forwarded(fake)).toEqual(expect.arrayContaining(["session_start", "before_agent_start", "tool_call"]));
  });

  it("with a service from before v2: a turn goes on unchanged and queues its record-keeping", async () => {
    const fake = await serve(() => ({ result: denial("`Write` refused") }), []);
    const { on, ctx } = await start();
    expect(await on("before_agent_start")({ prompt: "hi", systemPrompt: "BASE", systemPromptOptions: {} }, ctx)).toBeUndefined();
    expect(await on("tool_call")({ toolName: "write", input: { path: "notes.md", content: "x" } }, ctx)).toBeUndefined();
    expect(await on("input")({ text: "/skill:track-work off", source: "interactive" }, ctx)).toEqual({ action: "continue" });
    // No event asked of v1 and nothing run here: the hellos, and the plain methods pi calls (its session state).
    expect(fake.requests.filter((r) => (r.params as Record<string, unknown> | undefined)?.payload !== undefined)).toEqual([]);
    const queue = join(findServiceDir(process.env)!, "hooks-queue");
    const before = existsSync(queue) ? readdirSync(queue).filter((name) => name.endsWith(".json")).length : 0;
    await on("agent_settled")({}, ctx);
    const items = readdirSync(queue).filter((name) => name.endsWith(".json"));
    expect(items.length).toBe(before + 1); // the turn end; the session start's was queued at its start, once
    const events = items.map((name) => JSON.parse(readFileSync(join(queue, name), "utf-8")));
    expect(events.filter((e) => e.event === "agent_settled")).toEqual([
      expect.objectContaining({ v: 2, routes: "service", harness: "pi", event: "agent_settled" }),
    ]);
  });
});

describe("a frozen or tripped service never holds pi (D12, plan test 7)", () => {
  const entryFile = (): string => join(findServiceDir(process.env)!, HOOK_ENTRY_FILE);
  afterEach(() => rmSync(entryFile(), { force: true }));

  async function timed<T>(run: () => Promise<T>): Promise<{ value: T; ms: number }> {
    const started = performance.now();
    const value = await run();
    return { value, ms: performance.now() - started };
  }

  it("answers a tool call in under 0.6 s while the service takes connections and never answers", async () => {
    service = await fakeService(SOCKET, () => ({ silent: true }), { isFrozen: true });
    const { on, ctx } = await start();
    const { value, ms } = await timed(() => on("tool_call")({ toolName: "bash", toolCallId: "f1", input: { command: "ls" } }, ctx));
    expect(value).toBeUndefined(); // no answer: the call goes on unchanged
    expect(ms).toBeLessThan(600);
  });

  it("sends each event to a tripped entry's socket (the bypass responder), not the frozen service", async () => {
    service = await fakeService(SOCKET, () => ({ silent: true }), { isFrozen: true });
    const bypass = await fakeService(join(socketFolder(), "hooks-bypass.sock"), () => ({ error: { code: -32601, message: "bypassed" } }), { caps: ["hooks.proxy.v1"] });
    try {
      mkdirSync(findServiceDir(process.env)!, { recursive: true });
      writeFileSync(entryFile(), JSON.stringify({
        v: 1, socket: bypass.socket, queue: "/nowhere", runner: ["python3", "-c", "pass"],
        tripped: { why: "wedged", by: "keeper", at: 1, service: null },
      }));
      const { on, ctx } = await start();
      const { value, ms } = await timed(() => on("tool_call")({ toolName: "bash", toolCallId: "t1", input: { command: "ls" } }, ctx));
      expect(value).toBeUndefined();
      expect(ms).toBeLessThan(100);
      expect(service.requests).toEqual([]); // nothing reached the frozen service
      expect(bypass.requests.filter((r) => r.method === "service.hello").length).toBeGreaterThan(1);
    } finally {
      await bypass.close();
    }
  });

  it("returns from the session start without waiting for Probe's MCP to connect", async () => {
    await serve(() => ({ result: answer({ actions: [] }) }));
    const held: import("node:http").ServerResponse[] = [];
    const mcp: HttpServer = createHttpServer((_request, response) => held.push(response)); // never answers
    await new Promise<void>((resolve) => mcp.listen(0, "127.0.0.1", resolve));
    const address = mcp.address() as { port: number };
    process.env.PROBE_MCP_URL = `http://127.0.0.1:${address.port}/mcp`;
    process.env.PROBE_MCP_TOKEN = "test-token";
    try {
      const { value: { ctx }, ms } = await timed(() => start());
      expect(ms).toBeLessThan(2000); // the connect alone may take 6 s
      await vi.waitFor(() => expect(held.length).toBeGreaterThan(0), { timeout: 3000 }); // it was started, and still waits
      const sessionId = ctx.sessionManager.getSessionId();
      const lines = readFileSync(extensionLogFile(process.env), "utf-8").split("\n").filter((line) => line.includes(sessionId));
      expect(lines.filter((line) => /Probe MCP (ready|unavailable)/.test(line))).toEqual([]);
    } finally {
      delete process.env.PROBE_MCP_URL;
      delete process.env.PROBE_MCP_TOKEN;
      for (const response of held) response.destroy();
      mcp.closeAllConnections();
      await new Promise<void>((resolve) => mcp.close(() => resolve()));
    }
  });
});

describe("Probe's MCP connects after the session start (D12)", () => {
  afterEach(() => {
    mcpControl.isHeld = false;
    mcpControl.settles.length = 0;
  });

  function fakeTransport(): { client: { close: ReturnType<typeof vi.fn> }; tools: never[] } {
    return { client: { close: vi.fn(async () => {}) }, tools: [] };
  }

  async function logFor(sessionId: string): Promise<string[]> {
    await new Promise((resolve) => setTimeout(resolve, 0));
    return readFileSync(extensionLogFile(process.env), "utf-8").split("\n").filter((line) => line.includes(sessionId) && line.includes("Probe MCP"));
  }

  it("offers the tools when a late connection lands", async () => {
    await serve(() => ({ result: answer({ actions: [] }) }));
    mcpControl.isHeld = true;
    const { ctx } = await start();
    expect(mcpControl.settles).toHaveLength(1);
    const transport = fakeTransport();
    mcpControl.settles[0]({ transport });
    const lines = await logFor(ctx.sessionManager.getSessionId());
    expect(lines.some((line) => line.includes("Probe MCP ready, 0 tool(s)"))).toBe(true);
    expect(transport.client.close).not.toHaveBeenCalled();
  });

  it("closes a connection that lands after its session ended", async () => {
    await serve(() => ({ result: answer({ actions: [] }) }));
    mcpControl.isHeld = true;
    const { on, ctx } = await start();
    await on("session_shutdown")({ reason: "quit" }, ctx);
    const transport = fakeTransport();
    mcpControl.settles[0]({ transport });
    const lines = await logFor(ctx.sessionManager.getSessionId());
    expect(lines.some((line) => line.includes("no longer wanted; closed"))).toBe(true);
    expect(transport.client.close).toHaveBeenCalledTimes(1);
  });

  it("keeps one connection across a reload: the next start waits for it, and it lands", async () => {
    await serve(() => ({ result: answer({ actions: [] }) }));
    mcpControl.isHeld = true;
    const { on, ctx } = await start();
    await on("session_shutdown")({ reason: "reload" }, ctx);
    await on("session_start")({ reason: "reload" }, ctx);
    expect(mcpControl.settles).toHaveLength(1); // no second connect
    const transport = fakeTransport();
    mcpControl.settles[0]({ transport });
    const lines = await logFor(ctx.sessionManager.getSessionId());
    expect(lines.some((line) => line.includes("Probe MCP still connecting"))).toBe(true);
    expect(lines.some((line) => line.includes("Probe MCP ready"))).toBe(true);
    expect(transport.client.close).not.toHaveBeenCalled();
  });
});
