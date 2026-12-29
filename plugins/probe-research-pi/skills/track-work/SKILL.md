---
name: track-work
description: Use it unprompted during any ML work and ALL related work while tracking is on (`/probe`), before answering. Include ideas mentioned in passing. Check Kanban first. File and move threads unprompted. Never write in read or off mode.
---

# Track work

You are the main agent, the researcher's coding agent, and you record your own
work. Check `probe session status` first. If blocked, say so once and carry on.
For code that opens no run of its own, `probe exec` opens one. Skip `run start`.

## What to record

- Training, evals, sweeps, prompts, datasets, papers, methods, results, related fixes and requests.
- Skip app code that calls models, CI, deploys and Probe development (`reference.md` 11).
- Setup failures: one note line only.
- ML parts only. No writes in `read` or `off`. Outside auto mode, never move the switch.

## Kanban

Act unprompted unless declined. `threads.md`.

- Check at project start, switch or resume. One thread per question.
- File even in passing: `problem` for reproducible weaknesses regardless of cause, `idea` for concrete proposed changes, `question` for other unexplained results. Unassigned unless asked.
- Skip routine steps and reruns, setup trouble, decisions, speculation and questions answered on the spot. Give the next step in `--description`. No invented follow-ups.
- Open for later. Investigation starts or resumes? Immediately move even new threads: `probe thread set THREAD --status in_progress --version N`.
- Link supporting runs. Use `probe thread attempt` even for failures. Deferring a follow-up never pauses active work. Stay active while people, agents or jobs continue. Explicit pause only: `probe thread comment` the next step, then return to Open.
- Resolve only with an answer. Null results count. Job completion and disputed results don't. Reopen overturned answers and explain why.
- Recheck at handoff or wrap-up. Skip repeats.

## Every write

- Plain words, priority or recency first. No hashes, uuids, timestamps, commands or settings lists.
- In names, descriptions, questions, conclusions and reasons, omit results, settings, formulas, run names, ids and dates.
- Slugs: 3 lowercase words joined by `-`, immutable.
- A name or description the researcher chose: copy it exactly, in a command of its own, with `--authored-by human`.
- Notes: only what would help the next agent or teammate (`edit-notes`). Read summaries before editing. In a summary, never touch the researcher's own part (`document`).
- Never record passwords, keys or a customer's private content.

## Projects and experiments

- Use the named project. None named? Look first: `probe project suggest`. Reuse by goal across data, models and demos. If none fits:
  `probe project create SLUG --kind training --group 'TOPIC' --name 'TITLE' --description 'ONE LINE'`
  `training` changes models, `evaluation` tests them, otherwise `general`. Reuse groups or name the field (1-3 words).
- Give every project a one-line description and a group. Fill gaps only: `probe project set P --description 'ONE LINE'`, `probe project set P --group 'TOPIC'`
- A sweep is an experiment, not a project. Several runs, one question: `probe experiment create SLUG --project P --name 'TITLE' --question 'QUESTION'`
- Extending: `probe experiment fork OLD SLUG --name 'TITLE' --question 'QUESTION'`
- No main number yet? Set it once you know it: `probe project set P --metric KEY --goal max` (`min` if lower is better). Tell the researcher.

## Runs

- First ML prompt (before runs) and project switches: `probe session project set P`. Check: `probe session project show`. Scripts omit project.
- `probe run move RUN --to P` for this session's early default runs (`home_source: context`) or runs left behind after switching.
- `probe.init()` (`instrument-code`) or `probe exec --name 'TITLE' -- CMD`. Start or move into `--experiment E` only for its question.
- Commit and push first. Flag training, evaluation or a sweep as unrecorded if it has no run, its run still waits for a running job, or it logs no metrics. Apply `instrument-code` to launchers.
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
