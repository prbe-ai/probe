---
name: visualize-progress
description: Renders progress of the current project/work tracked in Probe - meant to be used to help the user visualize what is going on.
---

# Show research progress

Check `probe session status`. In off, say you cannot look.
Use fresh Probe data. Mark unverified facts `?`. Call nothing done until writes arrive or the run closes.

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
 ▶ GRPO · tunneling-sambar-254 · step 4,120 · reward + kl_div · 312 rollout events
 NEXT  probe.log_artifact("ckpt", path="ckpt-4000.pt") in the training loop
```

- `✓` done · `▶` now · `○` not started · `?` Probe can't tell · `!` late or at risk: say why in the `▶` line. No snapshot on a run already training is `!`.
- Each stage: one mark and twelve connectors, `━` behind, `─` ahead. Under it a label in real words, then one fact, up to 12 characters each. No facts at all? Drop that row.
- Too long (about 8 stages)? End the line with `━━━→` and go on in a new block, repeating nothing. Never narrow or drop a stage.

## Status lines

At most four, usually two. Include only what could change the next step.

- `missing`: what should exist and doesn't, like a question, a summary, a live run's snapshot, or unsent writes.
- `attention`: the sharpest open warning in the project's notes, one line. None? Leave it out, never make one up.
- `tracking`: only in read-only mode or for a live run.
- `tracked`: the counts, only the first time you draw a project.
- `code`: only a suggested repo to confirm, or no code at all. Never guess a repo.

## When a stage is done

- project: it is found
- question, conclusion: filled in
- reuse check: the name is found at the shared level
- snapshot: `env_ref` is set, and `missing` does not name `execution_record`
- inputs captured: `0 unavailable`
- run open: status `running`. close: `completed`, `failed`, `crashed` or `canceled`
- logging: `series` is not empty
- in-run phase: its `event_types` or `series` prefix has entries
- outputs: `artifact_total` above 0
- eval: an `eval/*` series or an evaluation event
- publish: the experiment has a version

Draw the stages of the researcher's own plan too, but only the ones above get a `✓`. One turns out wrong? Say so and draw again.

## End with one next step

- `NEXT` is the one step that moves `▶` on. A decision comes next? Say so in one line and stop.
- Draw again when a stage changes, before a launch and at handoff. Don't retell it in words. A small fix gets no drawing.
- Not a write. Draw in chat only. Never execute `NEXT`.

## Where to read
- With a daemon, use a long shell timeout. Ask once for all facts with ids or numbers: `probe ask --full 'QUESTION'`. No `'` inside the question. Name the project only if a read gave it to you, else ask about this chat's work.
- No facts in the reply (`not asked`, `asked`, `still looking`, `failed`)? Follow it or say you could not look and draw nothing.
- In inline mode, read with the tools in the notice. If `NEXT` needs a write, name who handles it.
