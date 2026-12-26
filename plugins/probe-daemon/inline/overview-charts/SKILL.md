---
name: overview-charts
description: Which charts a page draws and how to frame each on the point it makes. Load when an entity has metrics.
---
Each chart makes one point. Its heading says the point, its caption gives the number.

- A curve over steps: list its series and draw it (`overview-contract`). Never type its points.
- Results across runs: your own chart, from the numbers the runs report (`probe run get RUN`), 3 significant figures. Bars for one score across settings, a heatmap for two settings, points with their spread for seeds. Label each mark.
- One to three numbers: tiles or a small table.
- How parts fit together: a diagram (`artifact-diagramming`).
- A flat, broken or one-point series: leave it out.
- Looks: `artifact-design`. Tick labels must be exact: Chart.js prints 0.25 as 0.3.

## Show the part that matters

A listed curve shows whole runs unless its entry says otherwise:

- One moment (a spike, a crash, the end): `x_min` and `x_max`. Whole steps, or on `wall_clock` ISO times between the run's `first_time` and `last_time`, with `kind` set.
- Metrics read together (train and val loss): one chart, the others in `metrics`.
- An early spike flattens the rest: `y_min` and `y_max`, or `{log: true}` in `PROBE.lineChart`.
- Evals at a few shared steps: `"chart": "bar"`.
- A gap, ratio or running total nobody logged: `label`, and an `expression` as JSON text, each `kind` and `key` copied from the `.chartable.json` file:
  `{"op":"binary","fn":"sub","left":{"op":"series","kind":"eval","key":"loss"},"right":{"op":"series","kind":"train","key":"loss"}}`
  `binary`: `sub`, `add`, `mul`, `div`. Also `const` (`value`), `unary` (`log`, `abs`, ...), `smooth` (`ema` with `factor` 0-1, `sma` with `window`), `scan` (`cumsum`, `delta`), `window` (`mean`, `max`, ...).

At most 16 lines a chart (runs times metrics, plus computed lines) and 8 computed lines a page. More than 6 curves? Keep the ones that make the point.
