---
name: write-summary
description: Keep each project's and experiment's page - what people read to catch up.
---
Each project and experiment has a short Summary in the dashboard.

1. The draft's path is printed when work first lands on one. No draft? `probe summary checkout --project P` (or `--experiment E`).
2. Edit it, then push once: `probe summary push --project P` (or `--experiment E`).

Write it when you create one. Update it when the result or direction changes, or when a project becomes part of another (name the new part).

# What to write

Up to 3 bullets, one line and at most 6 words each, in words a 10-year-old could follow. Only those with something to say:

- Where the work stands
- What comes next
- What you need from the researcher, or the open question

# Rules

- The bullets are the whole Summary: no title, paragraphs, decisions, numbers or pictures. Decisions go in Decisions, findings in Notes.
- HTML draft: one `<ul>` with `<li>` items. A `.md` draft: `- ` lines, never HTML.
- An older, longer page: replace its sections, figures, styles and chart lists with the bullets. Markdown figure markers (`kept: fN`) can go.
- Keep every `<!-- kept: hN -->` block in its place: a person wrote it.
- A project's Summary covers its parts by how much work is in each. An experiment's details stay with the experiment.
