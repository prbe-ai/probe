/**
 * What the consent tests share (`extensionConsent*.test.ts`): a throwaway plugin root, and pi's
 * session start through the real shim. Each test file mocks the tap's lookup itself (once per process).
 */
import { chmodSync, mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";

/** A plugin root pi's extension loads from, with a `probe` and `python3` that do nothing. */
export function makePiRoot(): { root: string; extensionDir: string } {
  const root = mkdtempSync(join(tmpdir(), "pi-ext-consent-"));
  const extensionDir = join(root, "plugins", "probe-research-pi");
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
  return { root, extensionDir };
}

/** pi starts a session: the extension registers, then its `session_start` runs to the end. Returns
 *  a way to run its other events, with the same context. */
export async function startSession(
  registerExtension: (api: never, dir: string) => Promise<unknown>, root: string, extensionDir: string,
): Promise<(name: string, event: unknown) => Promise<unknown>> {
  const handlers = new Map<string, (event: unknown, ctx: unknown) => unknown>();
  const api = {
    on: (event: string, handler: (event: unknown, ctx: unknown) => unknown) => handlers.set(event, handler),
    registerCommand: () => {}, sendMessage: () => {}, getActiveTools: () => ["read"], setActiveTools: () => {},
  };
  await registerExtension(api as never, extensionDir);
  const ctx = {
    hasUI: true, cwd: root,
    ui: { notify: () => {}, setStatus: () => {}, select: async () => undefined },
    sessionManager: { getSessionId: () => `consent-${Date.now()}`, getSessionFile: () => undefined },
  };
  await handlers.get("session_start")!({ reason: "startup" }, ctx);
  return async (name, event) => handlers.get(name)!(event, ctx);
}
