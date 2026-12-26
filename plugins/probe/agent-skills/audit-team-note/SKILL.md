---
name: audit-team-note
description: Periodic team note audit - should be used in conjunction with edit-notes skill
---
# Check the team note

Every chat on every computer reads the team note, and a note over its size limit reaches nobody. Edit it the way `edit-notes` says.

Run this in a subagent or in the background, never in the way of the user's work. The notice in the note tells you to do it yourself first? Then do. Only from a chat a person can answer.

## What to do

- Told it is over its limit: remove what is false or old, and shorten it.
- Told it is overdue (not checked for a week, or its date is missing or wrong): remove what is false or old. Leave the length alone.
- Someone just asked you: the same as overdue. Shorten it too only if `health.json` says it is at 80% of its limit or more.
- Told that deleting is turned off: correct claims where they stand and delete nothing.

## Steps

1. `probe notes sync`. Its `document` is the file to edit, the one copy on this computer. Never edit the copy inside `CLAUDE.md` or `AGENTS.md`.
2. Read the first line: `<!-- audited 2026-09-03 -->`. Today's date? Another chat is on it: stop. Otherwise set it to today (`date -I`; add the line if missing) and save.
3. Check each claim against evidence and edit.
4. Shortening? Aim for 10% under `available_bytes` in `health.json`, beside the file (it differs per agent app). Judge by its `block_bytes`, not by the file's length. Delete a whole SUPERSEDED region: its struck lines are already left out.
5. `probe notes sync` again, then read the file: your edits and the date must still be there.
6. Report what you deleted and the evidence, what you shortened, what you checked and kept, what you left alone, and the size before and after. "Nothing was old" is a fine result.

The weekly check is `PROBE_NOTES_AUDIT_INTERVAL_DAYS` (7; 0 turns it off).
