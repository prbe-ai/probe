---
name: visualize-progress
description: Renders progress of the current project/work tracked in Probe - meant to be used to help the user visualize what is going on.
---
# Show research progress

Draw where the work stands. Read every fact from Probe now, never from memory.

## Where to read

- The team's work: the MCP's `browse`, and `entity(refs=[...], view=...)` for one item. Never guess a name.
- Is Probe on: `probe session status`
- Still being sent: `probe outbox status`. Call nothing done until it is empty or the run is closed (`probe run end`).

## Draw it

One fenced block. First what needs attention, then one line of stages in the order they happened.

```
STATUS  ·  bird-sql-agentic-rl — RL fine-tuning for SQL agents
  missing    no eval/* series yet on the live run

RESEARCH ARC  ·  bird-sql-agentic-rl / grpo-kl-sweep                     4 of 8 done
────────────────────────────────────────────────────────────────────────────────────
 ✓━━━━━━━━━━━━✓━━━━━━━━━━━━✓━━━━━━━━━━━━✓━━━━━━━━━━━━▶────────────○────────────?────────────○
 curate data  SFT baseline question   snapshot     RL — GRPO    close run    eval         publish
 12,481 rows  exec-acc 65  kl .02 v .04 verified     step 4,120                no eval/*
────────────────────────────────────────────────────────────────────────────────────
 ▶ GRPO · tunneling-sambar-254 · step 4,120 · reward + kl_div · 312 rollout spans
 NEXT  probe artifact add tunneling-sambar-254 ckpt-4000.pt --name ckpt
```

- `✓` done · `▶` now · `○` not started · `?` Probe can't tell · `!` late or at risk: say why in the `▶` line. No snapshot on a run already training is `!`.
- Each stage: one mark and twelve connectors, `━` behind, `─` ahead. Under it a label in real words, then one fact, up to 12 characters each. No facts at all? Drop that row.
- Too long (about 8 stages)? End the line with `━━━→` and go on in a new block, repeating nothing. Never narrow or drop a stage.

## Status lines

At most four, usually two. Only what could change what happens next.

- `missing`: what should exist and doesn't, like a question, a summary, a live run's snapshot, or unsent writes.
- `attention`: the sharpest open warning in the project's notes, one line. None? Leave it out, never make one up.
- `tracking`: only when Probe is off or a run is live. Off? Say so and draw the rest.
- `tracked`: the counts, only the first time you draw a project.
- `code`: only a suggested repo to confirm, or no code at all. Never guess a repo.

## When a stage is done

- project: it is found (`browse`)
- question, conclusion: filled in (experiment card, or a run's `reproduce`)
- reuse check: `entity(refs=["artifact:NAME"], view="versions")` finds it at the shared level
- snapshot: `env_ref` is set, and `missing` does not name `execution_record` (`reproduce`)
- inputs captured: `0 unavailable` (`probe snapshot-restore RUN --verify-only`)
- run open: status `running`. close: `completed`, `failed`, `crashed` or `canceled` (run card)
- logging: `series` is not empty (`handoff`, as for the next three)
- in-run phase: its `span_types` or `series` prefix has entries
- outputs: `artifact_total` above 0
- eval: an `eval/*` series or an eval span
- publish: the experiment has a version (experiment `versions`)

Draw the stages of the researcher's own plan too, but only the ones above get a `✓`. One turns out wrong? Say so and draw again.

## End with one next step

- `NEXT` is the one step that moves `▶` on. A decision comes next? Say so in one line and stop.
- Draw again when a stage changes, before a launch and at handoff. Don't retell it in words. A small fix gets no drawing.
- Show it in the chat only, never save it as a report.
- Not a write: `track-work` records what is missing. What must last goes in the notes.
