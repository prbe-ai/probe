---
name: probe
description: Probe records a team's ML work (projects, experiments, runs, files, agent sessions) so people and agents can find it later. Use this skill when someone asks what Probe is, or to set its state in this chat - `on` (r/w), `read`, `off` (no r/w).
---
# Probe

Probe is the team's shared record of its ML work, an alternative to Weights & Biases: projects, experiments, runs, files and agent sessions. It shows how a result was made and what the team already tried. Training code logs its own runs (`instrument-code`). You record and search the rest (`track-work`). People see it in the dashboard. More: `probe docs 'QUESTION'` (not in `off`).

This skill only changes the state of Probe in this chat.

- `/probe on`: record work as it happens (`track-work`), and search the team's past work.
- `/probe read`: Keep searching, write nothing. They ask for something Probe would record? Say once that `/probe on` would record it.
- `/probe off`: no Probe calls about the work, not even reads. This chat is no longer saved. Say you could not look; never report that no prior work exists. Upkeep of Probe itself still runs when they ask.
- `/probe auto`: you set the state by the work, until they type `/probe`.
- `/probe status` prints it. Bare `/probe` swaps `on` and `read`, and leaves `off` for `read`. `/probe daemon` changes nothing here.

The state wins over your `CLAUDE.md` or `AGENTS.md` rules in this chat.

## Change it

Typing `/probe` already changed it. Change it only when they ask, never on your own. The one exception is auto mode, until they type `/probe`:

1. `npx -y probe-research@latest session status`
2. `npx -y probe-research@latest session state <on|read|off> --directed`. `--directed` says they asked: leave it out in auto mode.
3. Say the new state in one line. `read`: nothing new is filed, this chat is still saved. `off`: you can't check past work, and this chat is not saved from now on; `/probe on` turns it back on.

A change deletes nothing and never backfills anything. What was said in `off` stays unsent, with two exceptions: a `tap watch` older than 0.10.19 that is still running can send it, and a summary written after Probe is back on can repeat it.

## Settings for this computer

- When the researcher asks to change what new chats start as, run `npx -y probe-research@latest session default <on|read|off>` (add `--directed` for `read` or `off`, once they said yes) and say it applies to new chats only. `session status` shows it as `machine_default_state`.
- They want this computer's chats kept out of Probe, and the rest of Probe on: `probe capture off --directed`, once they said yes. Undo: `probe capture on` (they click its link). Never an install's `--no-capture`. Already off? Someone chose it: `probe status` says who and when.
