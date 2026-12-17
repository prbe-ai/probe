---
name: write-pane
description: Write a pane - a live visual on a project, experiment or run page - only when a person asks for one (a custom view, a grid of images, a table the built-in charts and tables can't show); never unasked, and never for what the built-in views show. Also how to pin a chart or view to the top of a page.
---
# Write a pane

## Keep it small
- One question, one visual: a chart, an image grid, a list of players or a table of at most 10
  rows (sort, show the top 10).
- A short title and at most 25 words outside the visual. No text the visual already shows.
- The result only: no check lists, plan steps or evidence notes.
- At most 2 panes a page; half width unless the visual needs the room.
- A plan that lists a pane's contents never overrides this: tell the researcher.
- Put the result at the top: a tall pane shows folded.

A pane is your HTML and JS plus a recipe: the data it reads, resolved each time it opens, for the
runs in view. Never write results into the HTML: the recipe reads them.

## When to write one

- Only when a person asks; never unasked. If a built-in view can't show new results, say in one
  line that a pane could. A project's canvas preview (`about`) is not yours.
- A built-in view first: curves over steps are the metric charts; a score per run, config or
  group is an experiment chart (`overview-visuals`), even one no run has logged yet (reference.md).
- Run `probe pane list` first. Replace only a slug you pushed in this chat; every other pane stays
  (when unsure, it isn't yours). A new slug must not be in the list: a push to a taken slug
  replaces that pane.
- A new pane on a page that already shows 2: ask which to replace; with nobody to ask, skip it
  and say so.
- Push only when `probe pane data` shows the rows the pane reads; then give the `url` the push
  printed. If the attach or push fails, report the results in text and say no pane was made.

## Data and recipe

A pane reads only what its runs hold: metrics, spans and attached files
(`probe.log_artifact("eval/results.jsonl", path=...)`; for an ended run, `probe ask --writer --wait`
where the daemon records, else `probe artifact add`). Attach each result file the run wrote by
name. Never attach env, config, key or log files, secrets, or data the researcher hasn't shared
with the team.

```json
{"runs": "scope",
 "data": [
  {"id": "variants", "source": "runs", "config": ["lr", "model"]},
  {"id": "tasks", "source": "samples", "fields": ["attributes.score"]},
  {"id": "after", "source": "files", "prefix": "eval/", "name": "*.png"}]}
```

Before writing code, run `probe pane data <scope> --recipe recipe.json`: each entry's state, first
rows and keys no run has. Take real names from `probe run series` and `probe span list`. Never
average rows into a score.

## Code

- An HTML fragment: markup, `<style>` and `<script>`; no `<html>`, `<head>`, `<body>` or comments.
- Read data with `PROBE.runs('variants')`, `PROBE.samples('tasks')`, `PROBE.files('after')`: each
  id literal, every recipe entry read. A `partial` entry still draws what it has; say it was cut.
- `PROBE.image`, `.text`, `.json` and `.bytes` can reject: catch every rejection and draw a
  placeholder, or the whole pane fails.
- No network (`fetch`, XHR, WebSocket, `import()`).
- Create each `<img>` in script and set its `src` from `PROBE.image(row)`.
- Never draw a chart, and never load a chart library. Metrics go to the built-in charts; other rows
  (a value per frame, prompt or sample) go to `PROBE.chart(el, spec)`.
- Play clips with `PROBE.audio(el, row)`, never an `<audio>` or waveform of your own.

## Look

Start with the content: the page prints the title. The frame draws plain markup like the dashboard.
Colours only from its tokens: `--ov-fg` text, `--ov-muted` secondary text, `--ov-line` dividers,
`--ov-accent` links, `--ov-c1`...`--ov-c8` for marks. No shadows, borders, cards or boxes, and no
inner scrollbar.

## Push

```
probe pane push <scope> <slug> --title "<a few words>" --html pane.html --recipe recipe.json --check
probe pane push <scope> <slug> --title "<a few words>" --html pane.html --recipe recipe.json
```

The scope is a project or experiment slug, or `id:<run-id>`. Fix what `--check` names, then push. Say how to undo it: its History icon,
`probe pane revert` for an edit, `probe pane rm` for a new pane. Run `probe pane rm --yes` yourself
only when asked. To change a pane: `probe pane get <scope> <slug> --out DIR`, edit, push the same
slug.

- `half` width by default; `--width full` only for a wide image grid or a long timeline.
- One view for every run: push it once to the project or experiment with `--shows-on each_run`,
  never a copy per run.
- Pin rarely (`probe pin add`, `--pin`): only what a person looks for first. Never from a script.

## More

Read `write-pane/reference.md` (beside this file) for: row fields, the per-task span recipe, eval
rows, steps, media, all look tokens, controls, libraries, run colours, live data, click-through,
`PROBE.chart`, `PROBE.audio`, PDF/Word/diff recipes, the SDK and the Limits table.
