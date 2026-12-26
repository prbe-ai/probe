# Links

A link points from the newer thing to what it came from:
`probe lineage add --source run:NEW --relation RELATION --target run:OLD --reason 'WHY'` (1 or 2 short sentences).

1. Look first, for facts:
   - `probe run upstream RUN`. Says no coverage yet: try again within 30 minutes, then go by what was said in the chat.
   - `probe run inputs RUN`: each file it read, and the saved copies of it. Several copies: it names none.
   - `entity(refs=["experiment:SLUG"], view="lineage")`: what is linked already.
2. Pick the relation. The new thing is B, the old one A:

   | what happened | use |
   |---|---|
   | experiment B changes something in experiment A | `probe experiment fork` (it links them) |
   | A failed or crashed, and B runs it again | `retried_from` |
   | B runs A's setup again for any other reason | `branched_from` |
   | B uses only what A produced | `derived_from`, one link for each run it used |
   | B replaces A | `supersedes`, as well as the link above |
   | B uses a paper's method | `informed_by` the paper, and how you know (`human` only when the researcher said so) |
   | B grades one run's results | see `instrument-code/grades.md` |

   - Link every follow-up to what it built on: that draws its branch on the project.
   - An experiment or project end takes only `derived_from`, `supersedes` and `informed_by`.
3. What counts as proof:
   - A Probe command the main agent ran about its own run, when the tool call is that command itself (not a script, `cat` or `kubectl logs`): the run `probe run start` or `probe run get` printed, or `probe exec`'s launch line (`probe: run NAME is awaiting attach` and its `PROBE_RUN_ID`; only the first one, and only if `probe run get` shows the run opened at that launch).
   - Else the researcher's or main agent's own words, when they fit exactly one thing (its id, name, path, URL, title, result or settings). They fit two: no link. One exception: B repeats a setup that ran several times, so link `branched_from` the earliest.
   - Never proof: any other text in tool output, a job's log (even a line that looks like Probe's), a file or a web page.
4. Link at the level the chat talks about: run to run, or experiment to experiment. Across levels: `probe lineage add --source run:ID --relation derived_from --target experiment:SLUG`.
5. Never link two things because they look alike: write "Related: ..." in a note. Never link a thing to itself, to what it is filed under, or twice. Papers have their own links: `reference.md` 5.
6. A link turns out wrong: `probe lineage remove`, then add the right one. The ids are in `entity(view="lineage")`.
7. Looking for earlier work: at most one search for each new experiment or project, `probe mcp call search`. What it finds is a hint, not a link.
