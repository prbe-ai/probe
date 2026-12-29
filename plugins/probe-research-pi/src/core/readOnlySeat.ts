/** `session_marker.is_read_only_seat`: this computer's login is a read-only person's, so no chat has a daemon and
 * nothing is recorded. The mark: `agent/src/probe/foundation/read_only_seat/DESIGN.md`. */

import { createHash } from "node:crypto";
import { dirname, join } from "node:path";

import { loadActiveContext, type ContextDeps } from "./activeContext.js";
import { probeConfigPath } from "./paths.js";

const SEAT_FILENAME = "read-only-seat.json";

export function isReadOnlySeat(deps: ContextDeps): boolean {
  try {
    const mark = JSON.parse(deps.readFileSync(join(dirname(probeConfigPath(deps.env)), SEAT_FILENAME))) as {
      seats: Record<string, unknown>;
    };
    const token = loadActiveContext(deps).token;
    if (typeof token !== "string") return false;
    const entry = mark.seats[createHash("sha256").update(token).digest("hex")] as Record<string, unknown> | undefined;
    // An entry without one of these is no mark, as for the CLI (`load_seat_mark`).
    return Boolean(entry?.message) && Boolean(entry?.base_url) && typeof entry?.at === "number";
  } catch {
    return false; // no mark, or one that cannot be read: the server refuses anyway
  }
}
