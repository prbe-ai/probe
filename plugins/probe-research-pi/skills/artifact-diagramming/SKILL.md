---
name: artifact-diagramming
description: Draw inline SVG diagrams that show a mechanism (what flows where, what differs between options) as the engineer who has to live with the decision. Load before drawing any diagram.
source: Claude Code built-in skill, captured 2026-09-07; condensed
---
# Draw a diagram

Draw one only when it shows how something works faster than a sentence would.

## What to draw

- How it works, not what it is called: where data flows, which parts talk, what states a thing moves through.
- Only the parts the point depends on. A simple question is three boxes.
- Comparing options? Draw them side by side and make the difference plain: the arrow one adds or removes.
- Label every arrow with what it does: `writes`, `polls every 30s`.
- Add a legend only when a dash, color or double line repeats.

## How to draw it

- Write the `<svg>` by hand with `rect`, `circle`, `line`, `polyline`, `path` and `<text>`. No library, no outside image, and no `<script>`, `<style>` or `<foreignObject>` inside. Ids it uses are in the same drawing.
- Size: `viewBox="0 0 W H"`, with CSS `max-width: 100%; height: auto`. Flows go left to right, layers top to bottom.
- Color: `currentColor` for lines, text and arrowheads. One other color, for the one thing that matters, easy to read on a light page.
- Arrowheads: a `<marker>` in `<defs>` with `marker-end="url(#arrow)"`, or a small `<polygon>`.
- Text: 11-13px, set with `text-anchor`, one to three words. Explain in the caption.
- Line things up on a grid with even gaps.
- One drawing, one claim: wrap it in `<figure>` with a `<figcaption>` that says the claim. Give the `<svg>` `role="img"` and an `aria-label` that says the same.
