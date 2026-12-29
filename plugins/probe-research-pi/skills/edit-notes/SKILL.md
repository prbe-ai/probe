---
name: edit-notes
description: How to write notes on a project, experiment or run, and the team note.
---

# Notes

Write only what the next person on this work needs, not what happened. Notes sit on a project, experiment or run, or are the one team note.

## Before you write

- No entity writes under `/probe read` or `off`. In `read`, ask before editing the team note.
- Find affected paragraphs with `probe notes find` before small edits. Always read the whole note first when you restructure it. Never rely on memory or your last push.
- No event logs, secrets, private customer material or copies from papers, READMEs or websites.
- Open questions: `track-work/threads.md`.
- Exact human wording only: `probe run set RUN --name 'THEIR WORDS' --authored-by human`.

## Where it goes

Use the widest applicable scope: run, experiment, project, parent project, workspace, team note. Separate topics like handoffs get sub-notes.

## How it reads

- One-line introduction, then the most recent or most important thing. Two minutes to read.
- Adapt **What this is**, **Where it stands**, **Decisions**, **Don't repeat**, **Open** to fit.
- Each write updates it in place. Replace current status, merge repeats, move history down or drop it. Never add a section per event.
- State facts plainly. Uncertain? Mention once under Open. Warn only when it changes someone's actions.

## Commands

Add `--project P`, `--experiment E` or `--run R`. Default: active project.

- Edit the path from `probe notes checkout`, then `probe notes push`. Exit 2: fix marked conflicts and push again.
- `probe notes edit --old 'EXACT TEXT' --new 'TEXT'`
- `probe notes append --text 'TEXT'`
- Sub-note: `probe notes create --title 'TITLE' --text 'TEXT'`
- Target: `--note 'TITLE'`. Ambiguous? `probe notes list` then `--note id:UUID`.
- `probe notes rename --note 'TITLE' --to 'NEW TITLE'`, `probe notes delete --note 'TITLE'`

## Team note

`probe notes sync` before and after editing `~/.local/state/probe/team-note/probe-team-note.md` (under `$XDG_STATE_HOME` if set).

- Immediately record shared practices, locations, decisions and pitfalls.
- All local agents share it. Never use `sed -i` or edit copies in `CLAUDE.md` or `AGENTS.md`. No sub-notes.
- Over its limit it reaches nobody.

## Fixing what's there

- Wrong? Correct it and tell the researcher what changed. Their word is final.
- Delete `> **SUPERSEDED**` regions, expired instructions and stale material. Preserve reversed decisions with reasons.
- `PROBE_NOTES_AUDIT_HORIZON_DAYS=0`: correct without deleting.

## When it's full

- Cut to the stated size in one rewrite. Preserve results, numbers and decisions. Merge repeats, link instead of copying, or move material to project or experiment first. Fullest notes: `probe notes status`.
- Hit `limit_count` in `probe notes list`? Never merge or delete sub-notes for space.
  1. Find the closest under the same target: `probe notes find WORDS --all` (follow every `more: --cursor`). Add there. Full? Preserve research and open questions. Drop repeats, chronology and copies.
  2. None fits? Use the experiment's sub-notes, or the project's for a run without an experiment. A new question to test gets an experiment: `probe experiment create SLUG --name 'TITLE' --question 'QUESTION'`
