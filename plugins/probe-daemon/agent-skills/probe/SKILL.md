---
name: probe
description: Probe records a team's ML work (projects, experiments, runs, files, agent sessions) so people and agents can find it later. Use this skill when someone asks what Probe is, or to set its state in this chat - `on` (the daemon records and reads), `read` (the daemon reads), `off` (no Probe), `inline` (the agent reads and writes Probe itself).
---
# Probe

Probe is the team's shared record of its ML work, an alternative to Weights & Biases: projects, experiments, runs, files and agent sessions. It shows how a result was made and what the team already tried. Training code logs its own runs (`instrument-code`). The Probe daemon, an agent beside this chat, files the rest and answers `probe ask 'QUESTION'`. People see it in the dashboard. More: `probe docs 'QUESTION'` (not in `off`).

This skill only changes the state of Probe in this chat.

- `/probe on`: the daemon records and reads. You record nothing yourself.
- `/probe read`: the daemon reads and files nothing.
- `/probe off`: no daemon, no Probe calls. This chat is no longer saved. Say you could not look; never report that no prior work exists.
- `/probe inline`: no daemon. You read and write Probe yourself, with the two skills the notice names. Any other `/probe` gives it back to the daemon.
- `/probe auto`: you set the state by the work, until they type `/probe`.
- `/probe status` prints it. Bare `/probe` swaps `on` and `read`, and leaves `off` for `read`. Whether the daemon is used at all is the "Who records" setting, not this.

## Change it

Typing `/probe` already changed it. Change it only when they ask, never on your own. The one exception is auto mode, until they type `/probe`:

1. `npx -y probe-research@latest session status`. Their `/probe` already moved it? Do no more. Say the state in one line, unless a `Probe:` line already told them this turn.
2. `npx -y probe-research@latest session state <on|read|off|inline> --directed`. `--directed` says they asked: leave it out in auto mode.
3. Say the new state in one line. `read`: the daemon files nothing new, this chat is still saved. `off`: you can't check past work, and this chat is not saved from now on; `/probe on` turns it back on. `inline`: the daemon is off, and you read and write Probe yourself.

A change deletes nothing and never backfills anything. What was said in `off` stays unsent, with two exceptions: a `tap watch` older than 0.10.19 that is still running can send it, and a summary written after Probe is back on can repeat it.

When the researcher asks to change what new chats start as, run `npx -y probe-research@latest session default <on|read|off>` (add `--directed` for `read` or `off`, once they said yes) and say it applies to new chats only.

## Rare cases

- Outside auto mode, a chat another program started can't begin in `inline`: the researcher asks for it once it runs. A chat with no person in it (a worker, `claude -p`) is moved from a terminal with `probe session state inline --session <id>`.
- The team's free daemon allowance ran out: Probe moves this chat to `inline` and says why. Follow its notice. It was `read`? Record nothing. `/probe on` tries the daemon again.
