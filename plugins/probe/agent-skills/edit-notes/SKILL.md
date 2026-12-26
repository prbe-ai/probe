---
name: edit-notes
description: How to write notes on a project, experiment or run, and the team note.
---

# Notes

Notes sit on a project, experiment or run, or are the one team note. Write only what the next person on this work needs, not what happened.

## Before you write

- Under `/probe read` or `off`, write no entity notes. Under `read`, ask before editing the team note.
- Read the whole note first. Never write from memory or from your last push.
- Never write a play-by-play, a changelog, secrets, a customer's private content, or text pasted from a paper, README or web page.
- An open question is a thread: `track-work/threads.md`. Threads off: write it here.
- A name or description a person chose is not a note. Copy it exactly: `probe run set RUN --name 'THEIR WORDS' --authored-by human` (or `project set`, `experiment set`). Never for words you wrote.

## Where it goes

The widest place where it is still true, no wider: run, experiment, project, parent project, workspace, team note. A big separate topic, like a handoff, gets its own sub-note.

## How it reads

- One line on what this is, then the most recent or most important thing. A person can read it all in two minutes.
- Usual sections: **What this is**, **Where it stands**, **Decisions**, **Don't repeat**, **Open**. Change them when they stop fitting.
- Each write updates it in place: replace Where it stands, fix or remove what changed, merge repeats, move old history down or drop it. Never add a section per event.
- State facts plainly. Unsure? Put it under Open, once. Add a warning only if it changes what someone should do.

## Commands

Add `--project P`, `--experiment E` or `--run R` to each. With none, it is the active project.

- Whole note: `probe notes checkout` prints the file's path. Edit it, then `probe notes push`. Exit 2 means a conflict: fix the marked lines and push again.
- One change: `probe notes edit --old 'EXACT TEXT' --new 'TEXT'`
- Add at the end: `probe notes append --text 'TEXT'`
- New sub-note: `probe notes create --title 'TITLE' --text 'TEXT'`
- Work on a sub-note: add `--note 'TITLE'`. Two share a title? `probe notes list`, then `--note id:UUID`.
- `probe notes rename --note 'TITLE' --to 'NEW TITLE'`, `probe notes delete --note 'TITLE'`

## Team note

`probe notes sync` before and after you edit `~/.local/state/probe/team-note/probe-team-note.md` (under `$XDG_STATE_HOME` if set).

- It is a CLAUDE.md for the whole team: how you work, where things are, decisions, what not to repeat. Write in it the moment you learn something.
- Every agent on this computer shares the file. Never `sed -i` it, and never edit its copy in `CLAUDE.md` or `AGENTS.md`. It has no sub-notes.
- Over its limit it reaches nobody.

## Fixing what's there

- A note is wrong? Correct it and tell the researcher what changed. Their word is final.
- Delete `> **SUPERSEDED**` regions, expired instructions, and anything newer work made stale. Keep a decision that was reversed, with why.
- The audit says deletion is disabled (`PROBE_NOTES_AUDIT_HORIZON_DAYS=0`)? Correct, but delete nothing.

## When it's full

- Told a note is full? Cut it to the size it names, in one rewrite; lose no result, number or decision. Merge repeats, replace copies with pointers, or move a part up to its project or experiment: add it there first, then cut it here. Fullest notes: `probe notes status`
- No sub-notes left (`limit_count` in `probe notes list`)? Lose no research, and never delete or merge a sub-note to make room:
  1. Add it to the closest one, with the same `--project`, `--experiment` or `--run` as before: `probe notes find WORDS --all` (follow its `more: --cursor` to the end). That fills it? Keep results, numbers, decisions and open questions; drop repeats, step-by-step stories and anything recorded elsewhere.
  2. None is close? Use the sub-notes of the experiment it is about. About a run: its experiment's, or its project's if it has no experiment. A new question you will test gets its own experiment: `probe experiment create SLUG --name 'TITLE' --question 'QUESTION'`
