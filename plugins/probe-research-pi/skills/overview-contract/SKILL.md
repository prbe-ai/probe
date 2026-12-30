---
name: overview-contract
description: The page's HTML, CSS and script rules; push refuses a page that breaks one. Load before editing a page.
---
## Shape

- Font `<link>` and `<style>` first, then `<article class="ov-page">...</article>`.
- Never: doctype, html, head, body, meta, base, iframe, form, input, button, audio, video, `@layer`, HTML comments (kept markers and CSS comments are fine).
- Start with one `<ul>`: up to 3 bullets, at most 6 words each.
- Then only figures, tables, and headings (`<h2>`, `<h3>`) and captions of at most 8 words. Tiles and legends: inside a `<figure>`. No paragraphs. Sections already on the page may stay.
- No title (`<h1>`, `<header>`, `<hgroup>`), "generated at" line or model name.

## A person's text: `<!-- kept: hN -->` ... `<!-- /kept -->`

- Keep every marker, in order. The server puts their words back.
- Never write inside one, touch one from a script, put one in a filled card or in a figure with code, or add `data-owner`, `data-strength` or `data-origin`.

## Script

- Put each `<script>` inside the `<figure>` it draws, with its container and library. Only attribute: `src`.
- Only libraries: `https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js`, `https://cdnjs.cloudflare.com/ajax/libs/d3/7.9.0/d3.min.js`, `https://cdnjs.cloudflare.com/ajax/libs/echarts/5.4.3/echarts.min.js`. If push names another host, use it.
- Clicks and hovers: `addEventListener`. No `on*` attributes, `javascript:` URLs or key listeners.
- Nothing a person types into. No network, `import()`, postMessage, cookies, navigation, `window.open`, `top` or `parent`.
- No secret-like variable name: ending in `Sig`, `Signature`, `Token` or `ApiKey`, or holding `password`, `pwd`, `secret` or `credential`.

## Look

- Light only, no `prefers-color-scheme`. Style your own classes under `.ov-page`; leave `html`, `body` and the article's box alone.
- Tokens: `--ov-bg`, `--ov-surface`, `--ov-surface-2`, `--ov-fg`, `--ov-muted`, `--ov-line`, `--ov-accent`, `--ov-good`, `--ov-warn`, `--ov-bad`, `--ov-info`, `--ov-font`, `--ov-mono`.
- Fonts: `<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=...&display=swap">`, never `@import`. Images: base64 `data:` URIs. Links: `href="#section"` only.

## Charts

- List every logged series the page draws in the `<script type="application/json" data-probe-series>[...]</script>` block at the top, `[]` when none. Each has `id`, `metric`, `run_ids`, `kind`, `x_axis`, `title`, and may have `metrics`, `expression`, `label`, `chart`, `x_min`, `x_max`, `y_min`, `y_max`.
- Copy keys and run ids from the `.chartable.json` the checkout names. Its `caps`: 6 entries, 8 runs and 16 lines a chart, 8 computed lines a page. A run filed elsewhere isn't in it: type its numbers.
- Draw each one: `<div id="chart-loss" class="ov-chart" style="height:280px"></div><script>PROBE.lineChart('chart-loss', 'loss', {title: 'Validation loss'})</script>` (also `yName`, `xName`, `smooth`, `log`).
- In code: `PROBE.series('loss')`, the id written out, returns `{metric, title, x_axis, runs: [{run_id, name, metric, points: [[x, y], ...], missing}]}`. A computed line has a `label`. `x` is the step, or milliseconds on `wall_clock`. Skip a run with no `points`.
- Refused: a listed series nobody draws; a page that draws nothing when the runs logged curves or 4 or more runs share a key.
- Numbers no run logged as a series: from a Probe read made now.
