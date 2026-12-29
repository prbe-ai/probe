/** The probe CLI's saved sign-in as this computer reads it (`session_marker.get_active_context`). */

import { loadDeviceInstanceId } from "./deviceIdentity.js";
import { hasMachineSlots, pickMachineCredentials } from "./machineSlot.js";
import { probeConfigPath, type PathEnv } from "./paths.js";

export interface ContextDeps {
  env: PathEnv;
  readFileSync: (path: string) => string;
}

/** The current context of the config (named contexts, or the older flat file), {} without one. On a shared home, only
 * this computer's own key slot counts, never another computer's key (F1 D22, `machineSlot.ts`). */
export function loadActiveContext(deps: ContextDeps): Record<string, unknown> {
  let data: unknown;
  try {
    data = JSON.parse(deps.readFileSync(probeConfigPath(deps.env)));
  } catch {
    return {};
  }
  if (typeof data !== "object" || data === null) return {};
  let context = data as Record<string, unknown>;
  const contexts = context.contexts;
  if (typeof contexts === "object" && contexts !== null) {
    const name = typeof context.current_context === "string" && context.current_context ? context.current_context : "default";
    const active = (contexts as Record<string, unknown>)[name];
    context = typeof active === "object" && active !== null ? (active as Record<string, unknown>) : {};
  }
  return hasMachineSlots(context) ? pickMachineCredentials(context, loadDeviceInstanceId(deps.env)) : context;
}
