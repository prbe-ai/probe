---
name: visualize-progress
description: Renders progress of the current project/work tracked in Probe - meant to be used to help the user visualize what is going on.
---
# Show research progress

Draw where the work stands. Read every fact from Probe now, never from memory.

## Where to read

- The team's work: ask the daemon once, with a long shell timeout, for every fact below, each with its id or number: `probe ask --full 'QUESTION'`. No `'` inside the question. Name the project only if a read gave it to you, else ask about this chat's work.
- Is Probe on: `probe session status`
- A fact it doesn't give is `?`. Call nothing done unless the answer shows it or the run is closed (`probe run end`).
- No facts in the reply (`not asked`, `asked`, `still looking`, `failed`)? Do what it says, or say you could not look and draw nothing.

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
 NEXT  probe.log_artifact("ckpt", path="ckpt-4000.pt") in the training loop
```

- `✓` done · `▶` now · `○` not started · `?` Probe can't tell · `!` late or at risk: say why in the `▶` line. No snapshot on a run already training is `!`.
- Each stage: one mark and twelve connectors, `━` behind, `─` ahead. Under it a label in real words, then one fact, up to 12 characters each. No facts at all? Drop that row.
- Too long (about 8 stages)? End the line with `━━━→` and go on in a new block, repeating nothing. Never narrow or drop a stage.

## Status lines

At most four, usually two. Only what could change what happens next.

- `missing`: what should exist and doesn't, like a question, a summary, or a live run's snapshot.
- `attention`: the sharpest open warning in the project's notes, one line. None? Leave it out, never make one up.
- `tracking`: only when Probe is `read only (daemon)` or a run is live. Read only? Say so and draw the rest.
- `tracked`: the counts, only the first time you draw a project.
- `code`: only a suggested repo to confirm, or no code at all. Never guess a repo.

## When a stage is done

- project: it is found
- question, conclusion: filled in
- reuse check: the name is found at the shared level
- snapshot: `env_ref` is set, and the run's code and environment are saved
- inputs captured: always `?` here
- run open: status `running`. close: `completed`, `failed`, `crashed` or `canceled`
- logging: `series` is not empty
- in-run phase: its `span_types` or `series` prefix has entries
- outputs: `artifact_total` above 0
- eval: an `eval/*` series or an eval span
- publish: the experiment has a version

Draw the stages of the researcher's own plan too, but only the ones above get a `✓`. One turns out wrong? Say so and draw again.

## End with one next step

- `NEXT` is the one step that moves `▶` on. A decision comes next? Say so in one line and stop.
- Draw again when a stage changes, before a launch and at handoff. Don't retell it in words. A small fix gets no drawing.
- Show it in the chat only, never save it as a report.
- Not a write: the daemon records what is missing and what must last. `NEXT` is the daemon's to write? Say so, and don't run it. Yours is your run's own data (`probe exec`, `probe log`, `probe run end`, the SDK).
