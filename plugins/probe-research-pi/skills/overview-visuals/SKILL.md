---
name: overview-visuals
description: Pick an experiment's tables and charts, or a project's tables; you name fields and runs, the server reads the numbers. Read before `probe visuals set`.
---
Never type a number. You name what to show, and the server reads the values. An experiment's results tables and charts go here, in its Metrics center.

1. `probe visuals options --experiment E` (or `--project P`) writes the current list to a file (its `path`).
2. Edit that file:

   ```json
   [{"id": "acc", "kind": "bar", "title": "Accuracy by learning rate",
     "x": {"config": "lr"}, "group_reduce": "mean",
     "measures": [{"source": "metric", "key": "eval/accuracy"}]}]
   ```
3. `probe visuals set --experiment E` (or `--project P`): the same one as in step 1.

- Copy keys, paths and run ids exactly as `options` prints them.
- A measure is a `metric` (`key`, `reduce`: last, min, max, mean, sum, count), a `summary` or `config` (`path`), or a `run` (`field`: name, status).
- `runs`: `"all"` or a list of run ids. `sort` and `limit` keep the top N.
- Save only comparisons that help. `[]` clears the list and leaves the metric charts.

## Kinds

- `table`: a row per run, with configs and scores (`columns`). The run's name is always there: don't add it.
- `bar`, `stacked_bar`: one score across runs, a config or a dimension (`x`, `measures`).
- `scatter`: one value against another, a point per run (`x`, `y`).
- `heatmap`: two configs and a score (`x`, `y`, `value`).
- `box`: spread across seeds (`measure`, `group`).
- `histogram`: how a score spreads (`measure`, `over`).
- `parallel`: many configs and scores, a line per run (`axes`).
- `metric_grid`: one run's scores named `{row}/{column}` (`rows`, `columns` with `label`, `value`). Use it instead of a one-row table. It takes the newest run unless `runs` names one; `group_reduce` joins several.
- No `line`: every metric over steps already has a chart. One number is the page's job.
- A ratio or gap of two metrics over steps, on one run, is a saved view. It follows the run as it logs:
  `probe metrics view create RUN 'TITLE' --spec '{"op":"binary","fn":"div","left":{"op":"series","kind":"KIND","key":"reward/train"},"right":{"op":"series","kind":"KIND","key":"reward/eval"}}'`
  Copy each `kind` and `key` from `probe metrics list RUN`. A gap is `"fn":"sub"`.
- None fits? `write-pane`, only when a pane makes the results clearer.

Every `table` and `metric_grid` needs a clear `title` and a `description` of 1-2 short sentences (at most 600 characters): what the rows compare, what the scores mean, and which checkpoint or eval. No results in it. Add one to old tables that lack it.

## A project's tables

Only `table` and `metric_grid`: runs side by side across experiments, metrics by `last`, `min` or `max`. At most 12 columns, 8 tables and 200 runs per table (`limit`; 50 if unset).
