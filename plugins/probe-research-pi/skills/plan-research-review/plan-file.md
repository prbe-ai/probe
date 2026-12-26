# Check the plan, then write it

## Four checks

Report what each one finds, worst first, or "No issues". A finding that needs a choice becomes a question.

1. **Sources**: every part traces to the map. Nothing a repo or library provides is rewritten. No detail of the paper or code is dropped.
2. **Design**: the experiment answers the question, and a result could prove the claim wrong. Baselines get the same data, budget and eval. No leakage. Enough seeds to tell the effect from noise.
3. **Compute**: what the reused code assumes about hardware, what a run that dies part-way leaves behind (can it resume, would anyone notice), the cost in GPU-hours.
4. **Reproduce first**: building on a paper's method starts with a step that reproduces its number with its code, against a cited target and an agreed tolerance. Missing? Ask, and recommend it unless this repo or the team's Probe work already shows that code reproducing it.

## The file

- One file. When an answer changes something, edit that section. Never add a revision at the end.
- Path: the one the researcher names. In plan mode, the host's plan file. Else `research-plans/YYYY-MM-DD-<slug>.md` at the project root.
- First line: `Status: draft`. Change it to `Status: approved YYYY-MM-DD` only once the researcher approves the finished plan.
- Second line: `Project: SLUG`, the Probe project's slug and nothing after it.
- Quoting the team's Probe work in a public repo? Ask before you commit it.

## Sections

1. **Goal**: the question, and the result that answers it (target numbers and their source).
2. **Sources**: papers (ids, sections used), repos (`owner/repo@sha`, official or not, license), libraries (pinned), Probe work (ids), docs read, the related papers' lines. Then "Searched, nothing found:" and where. Then "Could not search:" and why.
3. **Provenance map**: the table from step 3.
4. **Decision ledger**: id, value, source (researcher D<N>, `repo:path:line`, paper §).
5. **Approved deviations**: the reason and its D-number.
6. **Steps**: at most 10, any reproduction first. Combine related work. Each step is a `###` heading in plain words, with its config, seeds, compute, cost, `Stage: KEY` (lowercase, never changes) and one line `Done when: ONE SHORT CHECK`. Use `##` for overall cost, checks and other side sections.
7. **Not in scope**: considered and put off, one line each.
8. **Open**: anything unanswered. Never silently pick a default.
9. **Implementation contract**: copy this word for word:

   > While implementing this plan:
   > - Use the sources in the provenance map as mapped. Do not rewrite what a
   >   mapped repo or library provides.
   > - Before writing code the map and ledger do not cover, or departing from a
   >   mapped source - editing vendored code, swapping a dependency, changing a
   >   default - stop and ask the researcher, naming the source you would depart
   >   from. Do not decide it and mention it afterwards.
   > - When reused code fails, look for the cause in our code first; changing
   >   reused code is a deviation.
   > - Record every new decision and its answer in this file's ledger.
   > - Log every run to Probe (`instrument-code`), replacing the code's W&B or
   >   other tracker.

## Save it to Probe

- Save the whole file each time you write, change or approve it, while Probe records.
- The daemon records? It saves the plan for you. If Probe says it refused the plan, fix the line it names.
- You record? `probe plan save FILE`.
- Keep the same file and the same `Stage:` keys.
- Once the plan is approved, record the work the way your Probe instructions say.
