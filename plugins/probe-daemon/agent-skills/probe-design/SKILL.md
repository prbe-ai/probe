---
name: probe-design
description: Use Probe's dashboard styles when creating or editing visual artifacts, HTML reports or panes.
---
# Probe Design

- Lead with the result. Use real labels, values and units.
- Align labels and numbers. Group with space. Avoid nested cards, shadows and extra dividers.
- Keep controls visible, hover targets padded and keyboard focus clear.
- Check text and chart labels in both themes. Respect reduced motion.

## In Probe

- Skip headings in panes. Inherit dashboard fonts and use `--ov-*` colors.
- Keep shared table and control styles unchanged, including padding. Fit everything at 320px without horizontal scrolling.
- Use `<table>` with `class="num"` on numbers.
- Use shared selection fills. For selectable rows, toggle `aria-pressed` on `button.row-action` in the first cell.
- A pill holds one label and an optional dot. Keep actions outside.

## Standalone HTML

- Use system fonts and local styles for offline use.
