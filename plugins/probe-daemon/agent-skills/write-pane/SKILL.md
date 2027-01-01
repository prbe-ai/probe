---
name: write-pane
description: Create a live pane to clarify an experiment, project, or run. Pin a pane, chart, or view.
---
# Write a pane

A pane is HTML and JS with a data recipe resolved on every open.

## Keep it small

- One question, one visual: a chart, an image grid, a list of players, or a table of at most 10 rows.
- Use a short title and at most 25 words outside the visual. Skip repetition, checklists, plans and evidence notes.
- At most 2 panes a page.
- A plan never overrides these limits: tell the researcher.
- Keep results and controls like Play in the first 320 px at half width, above long lists.

## Before you write one

- Skip what the built-in charts already show.
- A ratio or gap of two metrics is a saved view: `probe metrics view create` (see `overview-visuals`), or `probe ask --writer --wait 'REQUEST'` where the daemon records.
- Look first: `probe pane list SCOPE`. Use a new slug. Replace only a pane you pushed in this chat.
- A new pane on a page that already shows 2: ask which to replace; with nobody to ask, skip it and say so.

SCOPE is a project or experiment slug, or `id:RUN_ID`.

## The data

A pane reads only what its runs hold: metrics, events and attached files. Attach each result file by name: `probe.log_artifact("eval/results.jsonl", path=...)`. Run already ended? `probe artifact add RUN PATH`, or `probe ask --writer --wait 'REQUEST'` where the daemon records. Never secrets, env, config, key or log files, or data not shared with the team.

```json
{"runs": "scope",
 "data": [
  {"id": "variants", "source": "runs", "config": ["lr", "model"]},
  {"id": "tasks", "source": "samples", "fields": ["attributes.score"]},
  {"id": "after", "source": "files", "prefix": "eval/", "name": "*.png"}]}
```

- Real names: `probe metrics list RUN`, `probe timeline list RUN`
- Before you write code, see that the rows come back: `probe pane data SCOPE --recipe recipe.json`. No rows? Don't push.
- Never average rows into a score.

## The code

- Only markup, `<style>` and `<script>`. No `<html>`, `<head>`, `<body>` or comments. No network.
- Read data with `PROBE.runs('variants')`, `PROBE.samples('tasks')`, `PROBE.files('after')`. Write each id out, read every entry, and never type results into the HTML.
- An entry marked `partial` still draws: say it was cut.
- Images: make each `<img>` in script, with `src` from `PROBE.image(row)`.
- `PROBE.image`, `.text`, `.json` and `.bytes` can fail: catch each one and draw a placeholder.
- Charts: metrics go in the built-in charts, other rows in `PROBE.chart(el, spec)`. Sound: `PROBE.audio(el, row)`. Never your own, or a chart library.
- Use plain `<table>` rows. For selection put `<button class="row-action" aria-pressed="false">` in the first `<td>`. Toggle `aria-pressed`. Colors: only `--ov-fg` text, `--ov-muted` quiet text, `--ov-line` dividers, `--ov-accent` links, `--ov-c1` to `--ov-c8` marks. No shadows, borders, cards or inner scrollbars. Don't repeat the title.

## Push it

1. `probe pane push SCOPE SLUG --title 'A FEW WORDS' --html pane.html --recipe recipe.json --check`
2. Fix what it names, then run again without `--check`.
3. Give the researcher the `url` it printed, and how to undo it: the pane's History icon, `probe pane revert SCOPE SLUG`, or `probe pane delete SCOPE SLUG` for a new pane.

- It failed? Give the results in text and say no pane was made.
- A new pane: `--color '#RRGGBB'` sets its dot, `--pin` pins it.
- `--width full` only for a wide image grid or a long timeline.
- One view for every run: push it once to the project or experiment with `--shows-on each_run`, never a copy per run.
- Change one: `probe pane get SCOPE SLUG --out DIR`, edit, push the same slug.
- `probe pane delete --yes` only when asked.

## Pin

- Rarely, and never from a script: only what a person looks for first. `probe pin add SCOPE --pane SLUG`, or `--chart METRIC`. Undo: `probe pin remove SCOPE PIN_ID` (ids: `probe pin list SCOPE`).
- Pin or unpin a run or experiment only when the person asks: `probe pin add --run ID` (or `--experiment ID`). Undo: `probe pin remove`, same option.

## More

Read `write-pane/reference.md` (beside this file) for row fields, eval rows, steps, media, controls, run colors, live data, click-through, PDF and Word files, and every limit.
