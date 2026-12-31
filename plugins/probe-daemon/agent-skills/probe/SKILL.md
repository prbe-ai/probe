---
name: probe
description: Probe records a team's ML work (projects, experiments, runs, files, agent sessions) so people and agents can find it later. Use this skill when someone asks what Probe is, or to set its state in this chat - `on`, `read`, `off` or `inline` where available.
---

# Probe

Probe is the team's shared record of its ML work: projects, experiments, runs, files and agent sessions. Training code logs its own runs (`instrument-code`). People see the work in the dashboard. More: `probe docs 'QUESTION'` (not in `off`).

- `/probe on`: record and search.
- `/probe read`: Keep searching, write nothing. They ask for something Probe would record? Say once that `/probe on` would record it.
- `/probe off`: no Probe calls about the work, not even reads. This chat is no longer saved. Say you could not look; never report that no prior work exists. Upkeep of Probe itself still runs when they ask.
- `/probe auto`: you set the state by the work, until they type `/probe`.
- `/probe status` prints it. Bare `/probe` swaps `on` and `read`, and leaves `off` for `read`.

To hear of a thread, run, project or machine here: `probe subscription add --run RUN` (or `--thread 'PROJECT#12'`, `--project`, `--machine`).

The state overrides local Probe rules. Typing `/probe` already changed it. Change it only when they ask, never on your own. The one exception is auto mode, until they type `/probe`:

1. `npx -y probe-research@latest session status`. Already changed? Stop. Say the state once unless Probe already did.
2. `npx -y probe-research@latest session state <on|read|off> --directed`. `--directed` says they asked: leave it out in auto mode.
3. Say the new state in one line. `read` still saves this chat. `/probe on` resumes recording.

A change deletes nothing and never backfills anything. What was said in `off` stays unsent, but a later summary can repeat it.

## Settings for this computer
- When the researcher asks to change what new chats start as, run `npx -y probe-research@latest session default <on|read|off>` (add `--directed` for `read` or `off`, once they said yes) and say it applies to new chats only. `session status` shows it as `machine_default_state`.
- They want this computer's chats kept out of Probe, and the rest of Probe on: `probe capture off --directed`, once they said yes. Undo: `probe capture on` (they click its link). Never an install's `--no-capture`. Already off? Someone chose it: `probe status` says who and when.

## Who records on this computer
- `/probe on`: the daemon records and reads. Ask it with `probe ask 'QUESTION'`.
- `/probe read`: the daemon reads and files nothing.
- `/probe inline`: you read and write with the skills the notice names. Use `inline` in the state command. Other switches restore the daemon.
- Outside auto mode, a program must start its chat before switching to inline. A worker is moved from a terminal with `probe session state inline --session <id>`.
- Allowance spent? Follow the switch to inline. Keep `read` read-only. `/probe on` tries the daemon again.
