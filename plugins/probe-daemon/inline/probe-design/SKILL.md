---
name: probe-design
description: Use Probe's dashboard styles when creating or editing visual artifacts, HTML reports or panes.
---
# Probe Design

- Lead with real results, labels and units. Align numbers.
- Group with space. Avoid nested cards, shadows and extra dividers.
- Pad hover targets. Show keyboard focus. Respect reduced motion.
- Keep text and charts legible in both themes.

## In Probe

- Start at 320px square. At every width, fit the main result and controls in the top 320px. Cap heights, shrink widths, wrap text. Never scroll sideways.
- Skip pane headings. Inherit fonts and use `--ov-*` colors.
- Keep shared tables, controls, padding and selection fills unchanged.
- Use `<table>` and `class="num"` for numbers. Select rows with `aria-pressed` on `button.row-action` in the first cell.
- Pills hold one label and an optional dot. Keep actions outside.

## Standalone HTML

- Use system fonts and local styles offline.
