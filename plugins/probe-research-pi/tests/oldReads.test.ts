/** The Probe team's messages and the extension `cli-v0.1096.0` shipped, beside a newer Probe service: they update apart.
 * `fixtures/old/reads_before_probe_team.ts` is its `src/core/reads.ts`; only its imports point here. What the service makes
 * of it is `agent/tests/test_probe_team_old_deliverers.py`. */
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";

import { ORIGIN_PROBE_TEAM, Mailbox } from "../src/core/reads.js";
import { Mailbox as OldMailbox } from "./fixtures/old/reads_before_probe_team.js";

const SID = "11111111-2222-3333-4444-555555555555";
const TEAM = "[Probe] Message from the Probe team:\n> > update it";
let tmp: string;

beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "old-reads-"));
  const messages = join(tmp, "reads", "messages", SID);
  mkdirSync(messages, { recursive: true });
  const message = { id: "s1", session: SID, kind: "message", text: TEAM, origin: ORIGIN_PROBE_TEAM, expires_at: 0 };
  writeFileSync(join(messages, "0000000000000000001-s1.json"), JSON.stringify(message));
});
afterEach(() => rmSync(tmp, { recursive: true, force: true }));

it("says nothing of what it can label, so the service never asks for one, and what it takes is not recorded as shown", () => {
  const box = new OldMailbox(join(tmp, "reads"), join(tmp, "sessions"), SID);
  box.touchAlive("pi poller");
  expect(existsSync(join(tmp, "reads", "labels"))).toBe(false);
  const [text] = box.deliver(box.newTurn(), "pi poller");
  expect(text.startsWith("[Probe] relevant info from daemon:")).toBe(true); // why it must not have one
  box.markShown(box.lastClaimed, "pi poller");
  const shown = readFileSync(join(tmp, "reads", "claimed", SID, "shown.jsonl"), "utf-8");
  expect(JSON.parse(shown)).not.toHaveProperty("origin");
});

it("is told from today's, which says so and records the label", () => {
  const box = new Mailbox(join(tmp, "reads"), join(tmp, "sessions"), SID);
  box.sayLabels(true);
  expect(JSON.parse(readFileSync(join(tmp, "reads", "labels", `${SID}.json`), "utf-8")).origins).toEqual([ORIGIN_PROBE_TEAM]);
  expect(box.deliver(box.newTurn(), "pi poller", true, false, true)).toEqual([TEAM]);
  box.markShown(box.lastClaimed, "pi poller");
  expect(JSON.parse(readFileSync(join(tmp, "reads", "claimed", SID, "shown.jsonl"), "utf-8")).origin).toBe(ORIGIN_PROBE_TEAM);
});
