/**
 * `--manual`, named as this machine's Probe CLI takes it: `session_marker.rewrite_manual_flag` for pi. The extension and
 * the CLI update on their own, so a CLI that never wrote that it takes `--manual` (older, or its runtime.json
 * unreadable) gets the old spelling, which every CLI takes.
 */

import { existsSync } from "node:fs";

import { machineId, machineKeyFor } from "./hosted.js";
import { serviceRuntimeFile, type PathEnv } from "./paths.js";

/** `session_marker.MANUAL_FLAG` and `OLD_MANUAL_FLAG`. */
export const MANUAL_FLAG = "--manual";
export const OLD_MANUAL_FLAG = "--directed";
/** `session_marker.RUNTIME_MANUAL_FLAG`: runtime.json's key for it. */
export const RUNTIME_MANUAL_FLAG = "manual_flag";

export interface ManualFlagDeps {
  env: PathEnv;
  readFileSync: (path: string) => string;
  platform?: NodeJS.Platform;
}

/** One of Probe's own texts, with the flag spelled as the CLI here takes it. Reads one small file, and only for a text
 * that names the flag. */
export function rewriteManualFlag(text: string, deps: ManualFlagDeps): string {
  return !text.includes(MANUAL_FLAG) || doesCliTakeManual(deps) ? text : text.replaceAll(MANUAL_FLAG, OLD_MANUAL_FLAG);
}

function doesCliTakeManual(deps: ManualFlagDeps): boolean {
  try {
    const runtime = JSON.parse(deps.readFileSync(serviceRuntimeFile(deps.env, deps.platform))) as Record<string, unknown> | null;
    if (runtime?.[RUNTIME_MANUAL_FLAG] !== true) return false;
    // Removed: the CLI in use is another one.
    if (runtime.python !== undefined && !existsSync(String(runtime.python))) return false;
    // On a home several machines share, another one's CLI says nothing of this one's.
    return runtime.machine === undefined || runtime.machine === machineKeyFor(machineId());
  } catch {
    return false;
  }
}
