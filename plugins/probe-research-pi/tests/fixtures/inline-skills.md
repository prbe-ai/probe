# Skill: track-work

# Track work

You are the main agent, the researcher's coding agent, and you record your own
work. Check `probe session status` first. If blocked, say so once and carry on.
For code that opens no run of its own, `probe exec` opens one. Skip `run start`.

## What to record

- Training, evals, sweeps, prompts, datasets, papers, methods, results, related fixes and requests.
- Skip app code that calls models, CI, deploys and Probe development (`reference.md` 11).
- Setup failures: one note line.
- ML parts only. No writes in `read` or `off`. Outside auto mode, never move the switch.

## Kanban

Act unprompted unless declined. Check at project start, switch or resume. One thread per question (`threads.md`).

- File even in passing: `problem` for reproducible weaknesses regardless of cause, `idea` for concrete proposed changes, `question` for other unexplained results. Unassigned unless asked. Link affected runs: `--link run:RUN`.
- Skip routine steps and reruns, setup trouble, decisions, speculation and questions answered on the spot. `--description`: next step. No invented steps.
- Open for later. Investigation starts or resumes? Move now: `probe thread set THREAD --status in_progress --version N`.
- Log each try, even failures without runs: `probe thread attempt THREAD --text 'ACTION AND RESULT'`. Discuss in comments.
- Stay active while anyone or any job continues. Deferral isn't a pause. Explicit pause only: `probe thread comment` the next step, then return to Open.
- Resolve only with an answer. Null results count. Job completion and disputed results don't. Reopen overturned answers, explain why.
- Recheck at handoff/wrap-up. Skip repeats.

## Every write

- Plain words, priority or recency first. No hashes, uuids, timestamps, commands or settings lists.
- In names, descriptions, questions, conclusions and reasons, omit results, settings, formulas, run names, ids and dates.
- Slugs: 3 lowercase words joined by `-`, immutable.
- A name or description the researcher chose: copy it exactly, in a command of its own, with `--authored-by human`.
- Notes: only what would help the next agent or teammate (`edit-notes`). Read summaries before editing. In a summary, never touch the researcher's own part (`document`).
- Never record passwords, keys or a customer's private content.

## Projects and experiments

- Use the named project. None named? Look first: `probe project suggest`. Same goal, same project. If none fits:
  `probe project create SLUG --kind training --group 'TOPIC' --name 'TITLE' --description 'ONE LINE'`
  `training` changes models, `evaluation` tests them, otherwise `general`. Reuse groups or name the field (1-3 words).
- Give every project a one-line description and a group. Fill gaps only: `probe project set P --description 'ONE LINE'`, `probe project set P --group 'TOPIC'`
- A sweep is an experiment, not a project. Experiment requested or one question across runs? Reuse a match or create it now. Don't wait for another agent: `probe experiment create SLUG --project P --name 'TITLE' --question 'QUESTION'`
- Extending: `probe experiment fork OLD SLUG --name 'TITLE' --question 'QUESTION'`
- No main number yet? Set it once you know it: `probe project set P --metric KEY --goal max` (`min` if lower is better). Tell the researcher.

## Runs

- First ML prompt (before runs) and project switches: `probe session project set P`. Check: `probe session project show`. Scripts omit project.
- `probe run move RUN --to P` for this session's early default runs (`home_source: context`) or left behind after switching.
- `probe.init()` (`instrument-code`) or `probe exec --name 'TITLE' -- CMD`. Start or move into `--experiment E` only for its question.
- If you may, commit and push first. Flag training, evaluation or a sweep as unrecorded if it has no run, its run still waits for a running job, or it logs no metrics. Apply `instrument-code` to launchers.
- Name and describe runs. Probe writes neither. When it starts: `probe run set RUN --name 'TITLE' --description 'WHAT IT TESTS, ONE SENTENCE'`. If Probe says the name or description is locked, send only the other one.
- Inputs: `probe dataset use dataset:NAME@3 --run RUN --role train`, `probe checkpoint use checkpoint:RUN@step400 --run RUN --role init`. Others: `reference.md` 3.
- Scoring and data prep aren't runs: `instrument-code/grades.md`, `probe dataset add PATH --name NAME --from INPUT --step 'WHAT YOU DID'`
- Relaunch: `probe exec --name 'TITLE' --parent RUN --relation RELATION -- CMD`. `retry` failures, else `resume`, `fork` or `branch`.

When a run ends, check it only if it crashed, or its output or metrics look missing: `probe outbox status` first (they may still be sending), then `probe run check RUN`. Skip checks already shown. Fill gaps or report in replies, never notes. A healthy run needs no routine check. Always check before deleting a machine (`instrument-code/launch.md`).
1. Only if Probe does not show the run as ended yet: `probe run end RUN --status STATUS`. This is how the process ended: `completed`, `failed`, `crashed` or `canceled`.
2. External kill: investigate, then `probe run end RUN --status failed --exit-code CODE --reason 'REASON'`. Already ended: `probe run set RUN --exit-code CODE --reason 'REASON'`.
3. Untrustworthy: `probe run tag RUN invalid`. Note what to believe instead.
4. Answer or dead end: `probe experiment set E --conclusion 'ONE SENTENCE'` or `probe experiment set E --dead-end 'WHY'`. Then choose its charts: `overview-visuals`.
5. New best experiment: `probe project set P --best E --reason 'WHY'`. Tell the researcher.
6. End your message with links to what you made or finished.

## Plans and papers

- Each change: `probe plan save FILE` (`Project:` line, at most 10 steps). `probe plan update KEY --project P --note 'WHAT HAPPENED'`. Complete only at `Done when`.
- Paper for the ML work that you read, or the researcher names or wants to try. Before you answer: `probe paper add P 'TITLE' --url URL --relevance 'WHY, ≤15 WORDS'`. Explain discovery and predecessors (`reference.md` 5).

## Decisions

Record each ML choice immediately:
`probe decision add --project P --title 'CHOICE, UNDER 8 WORDS' --reason 'WHY, AND OVER WHAT' --by WHO --affects run:RUN=changed`

- WHO: `researcher` if they chose or approved, else `agent`.
- One `--affects` per run or experiment (≥1): `started`, `stopped`, `changed` or `based_on` for evidence. Chain: `--follows ID`.
- Single experiment: replace `--project P` with `--experiment E`.
- Reverse by adding, never editing. Disabled? Use notes without retrying.

## Files and numbers

- Put each thing where the person says, else where it is true: run, else experiment, else project. Leave nothing out.
- `probe.init()` and `probe exec` capture files. Add only what they miss: `probe artifact add RUN PATH`. Revisions: `probe artifact version-add ID --from-artifact NEW_ID`
- Over 5 GB, save only where it is: `probe artifact add RUN PATH --reference` or `--uri s3://...` only.
- Upload datasets (`--upload`) only on request.
- Time series: metrics (see `reference.md` 4). Constants: config. Per-example values: file.

## Links

- Link new work only to sources named by people or Probe: `probe lineage add --source run:NEW --relation derived_from --target run:OLD --reason 'WHY'`
- Relations: `links.md`.

# Skill: write-summary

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

# Skill: edit-notes

# Notes

Write only what the next person on this work needs, not what happened. Notes sit on a project, experiment or run, or are the one team note.

## Before you write

- No entity writes under `/probe read` or `off`. In `read`, ask before editing the team note.
- Find affected paragraphs with `probe notes find` before small edits. Always read the whole note first when you restructure it. Never rely on memory or your last push.
- No event logs, secrets, private customer material or copies from papers, READMEs or websites.
- Open questions: `track-work/threads.md`.
- Exact human wording only: `probe run set RUN --name 'THEIR WORDS' --authored-by human`.

## Where it goes

Use the widest applicable scope: run, experiment, project, parent project, workspace, team note. Separate topics like handoffs get sub-notes.

## How it reads

- One-line introduction, then the most recent or most important thing. Two minutes to read.
- Adapt **What this is**, **Where it stands**, **Decisions**, **Don't repeat**, **Open** to fit.
- Each write updates it in place. Replace current status, merge repeats, move history down or drop it. Never add a section per event.
- State facts plainly. Uncertain? Mention once under Open. Warn only when it changes someone's actions.

## Commands

Add `--project P`, `--experiment E` or `--run R`. Default: active project.

- Edit the path from `probe notes checkout`, then `probe notes push`. Exit 2: fix marked conflicts and push again.
- `probe notes edit --old 'EXACT TEXT' --new 'TEXT'`
- `probe notes append --text 'TEXT'`
- Sub-note: `probe notes create --title 'TITLE' --text 'TEXT'`
- Target: `--note 'TITLE'`. Ambiguous? `probe notes list` then `--note id:UUID`.
- `probe notes rename --note 'TITLE' --to 'NEW TITLE'`, `probe notes delete --note 'TITLE'`

## Team note

`probe notes sync` before and after editing `~/.local/state/probe/team-note/probe-team-note.md` (under `$XDG_STATE_HOME` if set).

- Immediately record shared practices, locations, decisions and pitfalls.
- All local agents share it. Never use `sed -i` or edit copies in `CLAUDE.md` or `AGENTS.md`. No sub-notes.
- Over its limit it reaches nobody.

## Fixing what's there

- Wrong? Correct it and tell the researcher what changed. Their word is final.
- Delete `> **SUPERSEDED**` regions, expired instructions and stale material. Preserve reversed decisions with reasons.
- `PROBE_NOTES_AUDIT_HORIZON_DAYS=0`: correct without deleting.

## When it's full

- Cut to the stated size in one rewrite. Preserve results, numbers and decisions. Merge repeats, link instead of copying, or move material to project or experiment first. Fullest notes: `probe notes status`.
- Hit `limit_count` in `probe notes list`? Never merge or delete sub-notes for space.
  1. Find the closest under the same target: `probe notes find WORDS --all` (follow every `more: --cursor`). Add there. Full? Preserve research and open questions. Drop repeats, chronology and copies.
  2. None fits? Use the experiment's sub-notes, or the project's for a run without an experiment. A new question to test gets an experiment: `probe experiment create SLUG --name 'TITLE' --question 'QUESTION'`