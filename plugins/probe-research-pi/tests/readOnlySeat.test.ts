import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, beforeEach, expect, it } from "vitest";

import { daemonNotice, getDaemonOutage, realOutageDeps } from "../src/core/daemonNotice.js";
import { isReadOnlySeat } from "../src/core/readOnlySeat.js";

const SID = "11111111-2222-3333-4444-555555555555";
let tmp: string;

const env = () => ({ XDG_STATE_HOME: join(tmp, "state"), XDG_CONFIG_HOME: join(tmp, "config") });
const deps = () => ({
  env: env(),
  readFileSync: (path: string) => readFileSync(path, "utf-8"),
  writeFileSync: (path: string, content: string) => writeFileSync(path, content),
  mkdirSync: (path: string) => mkdirSync(path, { recursive: true }),
  rmSync: (path: string) => rmSync(path, { force: true }),
  now: () => 1_790_000_000_000,
});

function signIn(token: string): void {
  writeFileSync(
    join(tmp, "config", "probe", "config.json"),
    JSON.stringify({ current_context: "default", contexts: { default: { token, companion_token: "k" } } }),
  );
}

beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "probe-read-only-seat-"));
  mkdirSync(join(tmp, "config", "probe"), { recursive: true });
  signIn("ros_pat_seat_login");
});
afterEach(() => rmSync(tmp, { recursive: true, force: true }));

function mark(token: string, entry: unknown = { message: "m", base_url: "u", at: 1 }): void {
  const seats = { [createHash("sha256").update(token).digest("hex")]: entry };
  writeFileSync(join(tmp, "config", "probe", "read-only-seat.json"), JSON.stringify({ seats }));
}

it("reads the mark of this login only, and a broken file as none", () => {
  expect(isReadOnlySeat(deps())).toBe(false);
  mark("ros_pat_seat_login");
  expect(isReadOnlySeat(deps())).toBe(true);
  signIn("ros_pat_another_team");
  expect(isReadOnlySeat(deps())).toBe(false);
  signIn("ros_pat_seat_login");
  for (const entry of [true, {}, { message: "m" }, { message: "m", base_url: "u" }]) {
    mark("ros_pat_seat_login", entry);
    expect(isReadOnlySeat(deps())).toBe(false);
  }
  writeFileSync(join(tmp, "config", "probe", "read-only-seat.json"), "{");
  expect(isReadOnlySeat(deps())).toBe(false);
});

it("calls no daemon down for a read-only person", () => {
  const outage = () => getDaemonOutage(SID, { ...realOutageDeps(env()), now: deps().now });
  mkdirSync(join(tmp, "state", "probe", "sessions"), { recursive: true });
  writeFileSync(
    join(tmp, "state", "probe", "sessions", `${SID}.writer`),
    JSON.stringify({ v: 1, writer: "daemon", pid: 1, expires_at: 1_789_000_000, renewed_at: 1_789_000_000, reason: null }),
  );
  expect(outage()).not.toBeNull(); // the control: a lapsed lease
  mark("ros_pat_seat_login");
  expect(outage()).toBeNull();
  expect(daemonNotice(SID, true, deps())).toBeNull();
});
