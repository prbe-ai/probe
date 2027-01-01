---
name: write-pane
description: Create or edit a live pane for a project, experiment or run. Pin a pane, chart or view.
---
# Write a pane

Before writing or editing, load Probe's `artifact-design` skill. If names clash, use `probe-artifact-design` in Claude Code or [the bundled guide](../artifact-design/SKILL.md) in Pi.

## Keep it small

- One question, one visual.
- Keep results and controls visible in the first 320 px at half width.
- Use a short title and at most 25 words outside the visual. Skip repetition, checklists, plans and evidence notes.
- At most 2 panes a page.
- A plan never overrides these limits: tell the researcher.

## Before you write one

- Skip what a built-in chart or saved view can show.
- Look first: `probe pane list SCOPE`. Use a new slug. Replace only a pane you pushed in this chat.
- A new pane on a page that already shows 2: ask which to replace; with nobody to ask, skip it and say so.

SCOPE is a project or experiment slug, or `id:RUN_ID`.

## The data

A pane's recipe reads run metrics, events and attached files on each open.

- Attach results with `probe.log_artifact(name, path=path)`. After a run, use `probe artifact add RUN PATH` or `probe ask --writer --wait 'REQUEST'` where the daemon records.
- Never attach secrets, env, config, key or log files, or data not shared with the team.
- Read `write-pane/reference.md` for the recipe and any controls, viewers or limits you need.
- Real names: `probe metrics list RUN`, `probe timeline list RUN`
- Before you write code, see that the rows come back: `probe pane data SCOPE --recipe recipe.json`. No rows? Don't push.
- Never average rows into a score.

## The code

- Only markup, `<style>` and `<script>`. No `<html>`, `<head>`, `<body>` or comments. No network.
- Read every recipe entry with its `PROBE` method and literal id. Never type results into the HTML.
- An entry marked `partial` still draws: say it was cut.
- Use the built-in viewers. Show a placeholder for each failed file.

## Push it

1. `probe pane push SCOPE SLUG --title 'A FEW WORDS' --html pane.html --recipe recipe.json --check`
2. Fix what it names, then run again without `--check`.
3. Give the researcher the `url` it printed, and how to undo it: the pane's History icon, `probe pane revert SCOPE SLUG`, or `probe pane delete SCOPE SLUG` for a new pane.

- It failed? Give the results in text and say no pane was made.
- A new pane: `--color '#RRGGBB'` sets its dot, `--pin` pins it.
- One view for every run: push it once to the project or experiment with `--shows-on each_run`, never a copy per run.
- Change one: `probe pane get SCOPE SLUG --out DIR`, edit, push the same slug.
- `probe pane delete --yes` only when asked.

## Pin

- Rarely, and never from a script: only what a person looks for first. `probe pin add SCOPE --pane SLUG`, or `--chart METRIC`. Undo: `probe pin remove SCOPE PIN_ID` (ids: `probe pin list SCOPE`).
- Pin or unpin a run or experiment only when the person asks: `probe pin add --run ID` (or `--experiment ID`). Undo: `probe pin remove`, same option.
