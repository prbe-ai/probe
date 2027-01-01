---
name: artifact-design
description: Use Probe's dashboard styles when creating or editing visual artifacts, HTML reports or panes.
---
# Artifacts and panes

- Lead with the result. Use real labels, values and units.
- Align labels and numbers. Separate groups with space. Avoid nested cards, shadows and extra dividers.
- Keep controls visible, with room around hover targets and clear keyboard focus.
- Check narrow widths, supported themes and reduced motion. Keep text and chart labels readable.

## In Probe

- Let the dashboard show the title. Inherit its fonts and use `--ov-*` colors.
- Use shared `<table>` styles and `class="num"` for numeric cells.
- In panes, use shared controls and selection fill. For selectable rows, toggle `aria-pressed` on `button.row-action` in the first cell.
- A pill holds one label and an optional dot. Keep actions outside.

## Standalone HTML

- Use system fonts and local styles so the file works offline.
