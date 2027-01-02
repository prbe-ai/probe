# write-pane: the details a pane needs only sometimes

SKILL.md's rules hold too. Read the section you need.

## Built-in views

For a ratio or gap between metrics, use `probe metrics view create` (see `overview-visuals`) or
`probe ask --writer --wait 'REQUEST'` where the daemon records.

A score per group that no run has logged yet is still a built-in chart, never a pane:

1. The run logs the group's mean once per group, under its own key, with a dimension of a few
   values; never one call per task, never a task id as the dimension
   (`probe.log({"eval/score_by_length": mean}, dimensions={"length": "1-2 pages"})`). For a run that
   already ended, `probe log` the same value with that dimension, marked derived with what
   computed it, at the run's last step.
2. Chart it as a `bar` with `x: {dimension: "length"}` (`probe visuals set`; where the daemon
   records, ask its writer with `probe ask --writer`).

## Put the data on the runs

Per-task results work best as one rollout event per task, scores in `attributes`, output files
linked to it:

```python
with probe.timeline_event("rollout", name=task.id, external_key=task.id) as event:
    out = solve(task)
    event.attributes.update(score=out.score, unfinished_reason=out.reason)  # None when it finished
    probe.log_artifact(f"eval/{task.id}/after.png", path=out.image, timeline_event_id=event)
```

A run that writes Word files also saves a PDF of each, so a pane can show the exact look
(`soffice --headless --convert-to pdf --outdir out/ out/after.docx`), and logs both to the event.

A sample is `failed` only when an exception escapes the `with` block; `unfinished_reason` alone
leaves it `completed`, so count why tasks did not finish by that attribute, not by status. From a
shell, `probe timeline add` prints the event ID; `probe artifact add` can attach a file to that event.

## Recipe sources and their rows

```json
{"runs": "scope",
 "data": [
  {"id": "variants", "source": "runs", "config": ["lr", "model"]},
  {"id": "tasks", "source": "samples", "fields": ["attributes.score"], "counts": ["attributes.unfinished_reason"]},
  {"id": "after", "source": "files", "prefix": "eval/", "name": "*.png", "event_type": "rollout"},
  {"id": "results", "source": "files", "name": "*.jsonl"}]}
```

Read these entries with `PROBE.runs('variants')`, `PROBE.samples('tasks')`, `PROBE.files('after')` and `PROBE.files('results')`.

`runs` is `"scope"` or a list of run ids. `"runs": "scope"` is the runs in view: an experiment's, a project's newest 50, or the runs someone
picked to compare. A pane about one run goes on that run (`id:<run-id>`) and reads it alone.
`files` filters by `prefix`, `name` glob, `event_type` and `kind` (an artifact kind such as
`evaluation`; there is no `image` kind, so match images by `name`, `*.png`). Each source's rows:

- `runs`: `id`, `name`, `status`, `silence_reason` (set: quiet, not failed),
  `experiment_id`, `created_at`, `locked`, `config{}` (null for a locked run, or one past the size cap, named in
  `cut`), `scalars{"<key>": {last, min, max, step}}` (absent: never logged).
- `series`: `run_id`, `key`, `points` as `[step, value]` pairs. Read with `PROBE.series(id)`.
- `samples`: `id` (the event ID), `run_id`, `name`, `external_key`, `status`, `step`, `started_at`,
  `ended_at`, `fields{"attributes.score": 0.8}`. A null or missing attribute is left out of
  `fields`.
- `files`: `id`, `run_id`, `name`, `kind`, `content_type`, `size_bytes`, `timeline_event_id`, `step`,
  `created_at`; a file belongs to the sample whose `id` is its `timeline_event_id`.

`probe pane data` gives each entry's `state` (`ok`, `partial`, `too_large`), `rows_total` and first
rows, and a line's first and last points (`points_total`), long values cut. A samples entry adds
`totals`: per run, `total` and `counts{"status" or field: {values: [{value, count}], other}}` over
ALL its rollout events, exact even when rows are cut. Events without the field count under
`value: null`: drop that bucket when counting reasons. A pane shows rows, files and `totals` as they
are; it never averages `samples` rows into a per-run or per-group score.

`unmatched` names the keys no readable run has, and a samples entry's `unseen_fields` the fields
not in the rows read: a typo, or not logged yet (`state` stays `ok`). `probe timeline list` on a few
rollout events shows their `attributes` (not the RL samples command). A `partial` entry still draws
what it has; say it was cut.

## Eval rows, steps, media and ranked runs

- **Eval rows.** `{"id": "ev", "source": "eval_samples", "steps": {"last": 1}, "order": "-wer"}`
  reads the runs' eval samples (`split="eval"`): one row per test item per checkpoint, `id`,
  `run_id`, `key`, `task_key`, `step`, `metrics{}`, `extras{}` and `files{"<role>": file row}`
  (files by role, e.g. `samples.log(..., files={"audio": path})`).
  Within a run, match steps by `task_key`. Each sample has its own `key`.
  `order` sorts by metric. Prefix `-` for descending (`-wer` ranks worst first). Missing values come last.
  `cut` lists extras truncated to JSON prefixes.
- **Steps.** `files` and `eval_samples` take one of `{"at": [1000, 2000]}`, `{"last": 3}` or
  `{"every": 5}` (every 5th logged step, the last one kept). They keep only steps the run logged,
  per run; a file with no step is left out once a filter is set.
- **Media meta.** A file row carries `meta` (`media`, `caption`, `sample_rate`, `duration_s`,
  `words`, when logged) and `axis_step`: the training step an imported file was logged at.
- **Ranked runs.** `"runs": {"order": "-metric.eval/wer", "experiment": "<id>"}` reads the first 50
  runs in the run list's order (`name`, `-created_at`, `metric.<key>`, `config.<path>`, ...), only
  that experiment's when named.

## Reading files

- `PROBE.image(row)` resolves to a `data:` URL, `PROBE.text(row)` to text (CSV and JSONL too),
  `PROBE.json(row)` to parsed JSON. They read only rows of the pane's own `files` entries. Each can
  reject (`budget`, `not_in_files`, `too_large`, `unavailable`). Text and JSON stop at 1 MiB: read
  a bigger result file with `PROBE.bytes(row)` and `new TextDecoder().decode(bytes)`.
- `PROBE.bytes(row)` resolves to an `ArrayBuffer` of the file's original bytes (a PDF, a Word
  file, any binary up to 25 MiB; bigger rejects `too_large`) for a library to draw.
- A `<script>` is not a module, so wrap `await` in a function:

  ```js
  (async function () {
    var img = document.createElement('img');
    img.alt = row.name;
    document.getElementById('grid').appendChild(img);
    try { img.src = await PROBE.image(row); } catch (e) { img.alt = row.name + ': ' + e.message; }
  })();
  ```

## Frame and controls

- Show at most 10 rows per table.
- The frame also blocks `eval`, `new Function`, `postMessage` and cookies. Load a library as one
  exact-version cdnjs build (if push names another host, use it),
  `<script src="https://cdnjs.cloudflare.com/ajax/libs/jszip/3.10.1/jszip.min.js"></script>`. A
  module-only library loads by src, `<script type="module" src=".../pdf.min.mjs"></script>`;
  its global exists from `DOMContentLoaded` on.
- Controls: buttons, `<select>`, and checkboxes and sliders written as markup
  (`<input type="checkbox">`, `<input type="range">`, `<span class="chip">`), unstyled: they
  already match the dashboard. Never `createElement('input')`, text fields, `contenteditable` or
  key listeners. A `<script>` takes only `src` (plus `type="module"` beside a library's `src`);
  attach handlers with `addEventListener`, never `on*` attributes.
- Run colours: each run's `color` in `PROBE_DATA.runs` (match by `id`) matches the explorer. The
  dashboard adds it (`probe pane data` does not show it) and it can be null: fall back to
  `'var(--ov-c' + (i % 8 + 1) + ')'`.
- Tokens: `--ov-fg` text, `--ov-muted` secondary text, `--ov-faint` metadata, `--ov-surface-2` a
  quiet fill, `--ov-hover` a highlighted row, `--ov-line` a divider, `--ov-accent` links and ticks,
  `--ov-good`/`--ov-warn`/`--ov-bad`/`--ov-info` status, and the chart hues `--ov-c1`...`--ov-c8`
  for fills and marks, never text. Tint with `color-mix(in srgb, var(--ov-bad) 12%, transparent)`.
  A colour of your own (`#hex`, `rgb()`, `white`, a Tailwind class, also in script) or a `<canvas>`
  drawing stays a light card in dark mode.
- The frame sets `--ov-font`. Use `--ov-mono` for numbers, ids and code.

## Live runs

While a run in view is going, the dashboard reads the pane's data again every 30 s. Pass your draw
function to `PROBE.onData`; the reads answer the new data, and your own controls keep their state.
Without it the pane keeps its first picture until someone refreshes.

```js
function draw() { renderTable(PROBE.samples('tasks').rows, currentFilter); }
draw();
PROBE.onData(draw);
```

## Click-through

`PROBE.open(ref, {newTab})` opens a run (`{run: id}`: a `runs` row's `id`, any other row's
`run_id`), a run at a step (`{run: row.run_id, step: row.step}`: every step chart pinned there), a
sample's page (`{sample: {run: row.run_id, id: row.id}}`) or a file's page (`{file: row.id}`). It
opens only right after a click in the pane, once per click, and only what the pane's data holds;
otherwise it rejects (`no_gesture`, `not_in_data`). Catch it: `PROBE.open(ref).catch(function () {})`.

## Follow the chart (the step cursor)

A page has one step cursor: hovering a chart sets it, a click holds it, and every chart and pane on
the page follows. Mark what belongs to a step with `data-probe-step="500"` (plus
`data-probe-run="<run id>"`, and `data-probe-axis="metric:<key>"` when the chart's x axis is that
logged metric): the frame tints the marked elements nearest the cursor, and hovering or clicking one
moves the charts there, with no code. For more, `PROBE.onStep(fn)` gets
`{step, axis, runId, isHeld}`, or null when there is none. Highlight the nearest step the pane
already holds; never read a file or play audio from it. A click on anything with no step mark lets
go of the page's held step, so a pane that shows one step's rows marks its body (or each row) with
that step: pressing play then keeps those rows.

```js
PROBE.onStep(function (cursor) { drawGrid(cursor ? nearestStep(cursor.step) : lastStep); });
```

## PROBE.chart

A metric (a value per step or per run) is logged with `probe.log` and the built-in charts draw it.
Rows that are not metrics (a value per frame, sentence, prompt or sample) go to
`PROBE.chart(el, spec)`. Never draw a custom chart or load a chart library.
`kind` is `line`, `bar` or `scatter`; each series is `{name, run, points: [[x, y], ...]}` (`run`, a
run id from the pane's data, colours it as that run; a string `x` is a category; `y` null is a gap;
a line or bar takes one `y` per `x`); `x` and `y` take `{name, log}`; `height` is in pixels
(default 240). It resolves to `{update(spec), remove()}`; calling it again on the same element
redraws it, so a `PROBE.onData` redraw just calls it again. It rejects (`bad_spec`, `too_large`,
`unavailable`): catch it.

```js
PROBE.chart(document.getElementById('pitch'), {
  kind: 'line', x: {name: 'Frame'}, y: {name: 'Pitch (Hz)'},
  series: rows.map(function (r) { return {name: r.name, run: r.run_id, points: r.pitch}; })
}).catch(function (e) { document.getElementById('pitch').textContent = e.message; });
```

## PROBE.audio

Use `PROBE.audio(el, row)` for audio. Pass `{view}` as the third argument to change the layout.
`row` is a `files` row, an `eval_samples` row (its `files.audio`) or `[rowA, rowB]` for A/B on one
playhead (`labels: ['step 0', 'step 5k']`). `view: 'full'` (default) has play, time and a
Spectrogram toggle; `view: 'strip'` is one row's 24-40 px wave (`--pav-strip-height`) that plays
where it is pressed. Words in the file's `meta.words` (`probe.Audio(..., words=[{word, start, end,
wrong}])`) print under the moment they are said, misheard ones red; `subtitles: false` when your
row prints the words itself. It returns `{play(seconds), stop(), getPosition(), destroy()}` (`play`
resolves `false` when the browser refused it: no click yet) and takes `onPlayingChange(isPlaying)`
and `onEnded()`: enough for "Play in order" and an A/B flip across rows. Mounting into the same
element again replaces its view. Clips up to 25 MiB (wav, mp3, flac, ogg, m4a, opus); nothing plays
until a click; a clip it cannot read says why in place (on a shared page with downloads off, none
plays). A press on the player never reaches your row: open the run from the run name only.

```js
PROBE.eval_samples('ev').rows.forEach(function (row) {
  var strip = document.createElement('div');
  document.getElementById('rows').appendChild(strip);
  PROBE.audio(strip, row, { view: 'strip' });
});
```

## Documents

- **PDF.** pdf.js from its module build; draw only the pages on screen (this draws page 1):

  ```html
  <canvas id="page"></canvas>
  <script type="module" src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/6.4.299/pdf.min.mjs"></script>
  <script type="module" src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/6.4.299/pdf.worker.min.mjs"></script>
  <script>
  document.addEventListener('DOMContentLoaded', async function () {
    try {
      var bytes = await PROBE.bytes(PROBE.files('docs').rows[0]);
      var doc = await window.pdfjsLib.getDocument({ data: bytes }).promise;
      var page = await doc.getPage(1), viewport = page.getViewport({ scale: 1.2 });
      var canvas = document.getElementById('page');
      canvas.width = viewport.width; canvas.height = viewport.height;
      await page.render({ canvasContext: canvas.getContext('2d'), viewport: viewport, canvas: canvas }).promise;
    } catch (e) { document.getElementById('page').replaceWith(e.message); }
  });
  </script>
  ```
- **Word.** `mammoth.convertToHtml({arrayBuffer: bytes})` (cdnjs `mammoth/1.13.0/mammoth.browser.min.js`)
  keeps text, bold, italics and tables; fonts, colours and alignment are lost.
  For the exact look, draw the PDF the run saved beside it.
- **Before/after diff.** For a document edit, unzip both files with JSZip
  (cdnjs `jszip/3.10.1/jszip.min.js`), read `word/document.xml`, and compare with jsdiff
  (cdnjs `jsdiff/8.0.2/diff.min.js`, global `Diff`): `Diff.diffArrays` over paragraph texts finds
  the changed paragraphs, `Diff.diffWordsWithSpace` the changed words, and comparing each run's
  `<w:b/>` and `<w:i/>` and each paragraph's `<w:jc>` shows formatting changes. Show it git-style:
  removed lines red, added green, unchanged paragraphs folded. The raw XML diff (`Diff.diffArrays`
  over lines) is what the model wrote.

## Width and run pages

Reserve `--width full` for wide image grids or long timelines.
Two `half` panes sit side by side; one with no partner fills its row. A re-push keeps a pane's
width unless you name one; a pane saved before widths existed is `full`, so pick again when you
edit it. An `each_run` pane, pushed to a project or experiment, uses recipe `"runs": "scope"` and
is read on each run's page over that run alone. A pane that compares runs stays on its own page
(`page`, the default); a run's own pane (`id:<run-id>`) is always `page`.

## From a script or notebook

`probe pane push` takes `--html-text '…'` / `--recipe-json '…'` with no files.

```python
client = probe.Client()
client.save_pane("vision-evals", "before-after", html, recipe, title="Before / after")
client.read_pane_data("vision-evals", recipe)  # what `probe pane data` prints
```

## Limits

Past one of these a push is refused, a data read comes back `partial` or `too_large`, or a `PROBE`
file read rejects `too_large`:

| Limit | Value |
|---|---|
| Panes a page shows (a run's: its own and its `each_run` ones) | 2 |
| Visuals in one pane | 1 |
| Words outside the visual (text in the markup, not the data) | 25 |
| Words in a pane's title | 8 |
| A pane's HTML | 300,000 characters |
| A pane's title | 200 characters |
| Entries in one recipe | 16 |
| Runs a recipe reads (a scope's newest) | 50 |
| Keys in one `runs` or `series` entry | 32 |
| Fields in one `samples` entry | 32 |
| `counts` fields in one `samples` entry, beside status | 3 |
| Sample rows in one entry | 5,000 |
| File rows in one entry | 2,000 |
| Points in one series line | 300 |
| One pane's resolved data | 2 MiB |
| Time to resolve one pane's data | 5 s |
| One image `PROBE.image` reads | 10 MiB |
| One file `PROBE.text` or `PROBE.json` reads | 1 MiB |
| One file `PROBE.bytes` reads | 25 MiB |
| One clip `PROBE.audio` reads | 25 MiB |
| Eval rows in one entry | 1,000 |
| Steps a step filter names (`at`) or keeps (`last`) | 200 |
| Files one page holds at once / reads in a minute | 256 MiB / 512 MiB |
| Series in one `PROBE.chart` | 50 |
| Points in one `PROBE.chart` | 20,000 |
| Slug | `^[a-z0-9][a-z0-9-]{0,62}$`: lowercase words joined by hyphens |
| Recipe entry `id` | `^[A-Za-z][A-Za-z0-9_-]{0,63}$` |
