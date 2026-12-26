---
name: artifact-design
description: Design a self-contained HTML page as the design lead at a small studio would - palette, type, layout and copy pitched to the subject, never templated. Load before writing any page.
source: Claude Code built-in skill, captured 2026-09-05; condensed
---
# Design a page

A Probe page is the content of the Summary pane: a polished memo, never over-designed. Light colors only, no dark mode, no title (the dashboard prints the name), no giant opening section.

Follow the person's own words first, then Probe's `--ov-*` tokens (`overview-contract`), then your own choices.

## Plan first

Write the plan into the page, not your reply, at the top of its `<style>`, scoped under `.ov-page`:

- Color: 4-6 named tokens.
- Type: a display face used sparingly, a body face, and one for captions or data if needed.
- Layout: one comment line saying the idea.

Take every color and font from that plan.

## Make it about the subject

- Name the subject, who reads it and the page's one job.
- Use at least one real detail only this subject has: its units, scales or terms. No filler text.
- Write what people recognize, not how the system is built. Active voice. Specific beats clever.
- Labels and dividers must mean something. Number things only when the order matters.

## Type and color

- Fonts: `<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=...&display=swap">`, with a fallback. Any other font must be an inline `data:` URI.
- Lines of about 65 characters. A fixed set of sizes. Headings get `text-wrap: balance`. Uppercase labels get slight letter-spacing.
- Give greys a slight tint of the accent color.

## Layout

- Space groups with flex or grid and `gap`, not margins on each item.
- Repeated items share edges, baselines and padding. Pick a column count they fill.
- Wide tables, code and diagrams scroll in their own box (`overflow-x: auto`), never the page. Text is never cut off.
- Columns of digits: `font-variant-numeric: tabular-nums`.
- A border, fill or shadow only on the one thing that must stand out. Big number tiles only when those numbers are the point.
- Everything shows as soon as the page loads. Nothing starts at `opacity: 0` or waits for a scroll. No `100vh` opener.

## Charts

- One scale for marks, ticks and labels. Every label is a value the chart reaches.
- Keep marks, labels and edges apart, with room in the `viewBox` for the outer labels. Chart text uses the page's tokens. Every SVG shape gets a `fill`.
- Need a library? Load a pinned build `overview-contract` lists, before the script that uses it. Never paste its code. Most visuals need none.
- Decorative graphics: Canvas or WebGL, not long SVG paths.

## Avoid the AI look

Unless the person asks for it: cream with a serif and terracotta, near-black with one neon color, newspaper hairlines, purple-to-blue gradients, Inter or Space Grotesk, emoji as markers, everything centered, `rounded-lg` everywhere, a colored bar on rounded cards.

## Before you finish

- Nothing overlaps, and no class undoes another's spacing.
- Tags closed, attributes in double quotes, keyboard focus visible, `prefers-reduced-motion` respected.
