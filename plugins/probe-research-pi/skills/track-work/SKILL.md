---
name: track-work
description: How to record ML work in Probe - training, evals, sweeps, prompts, datasets, papers, method design and ALL related work. Use it unprompted during any ML work while tracking is on (`/probe`). Not for product code that only calls a model, its CI or deploys, or work on Probe's own code.
---

# Track work

You are the main agent, the researcher's coding agent, and you record your own
work. Check `probe session status` first: if it is `read` or `off`, write
nothing, say so once and carry on. Never move the switch (`probe session
track`); only the researcher does, with `/probe <state>`. When you run code that opens no runs of its
own, `probe exec` opens its run itself, in the project or experiment it names: no `run start` first.

When a run ends, first `probe run check RUN`, once for each run, unless this chat already shows its result. Add what is missing, or say why you can't in your last message, not in the notes. Before you call something missing, `probe outbox status`: it may still be sending.

Fill in the CAPITALS. See one thing: `probe run get RUN`, `probe experiment get E`, `probe project get P`. More options: `probe COMMAND --help`. More detail: `track-work/links.md`, `track-work/reference.md`.

## What to record

- Yes: training, evals, sweeps, prompt changes you test, datasets, papers, method design, reading results, fixing bugs in any of these, and anything the researcher asks for.
- No: product code that only calls a model, its CI and deploys, work on Probe itself. Full list: `reference.md` 11.
- Setup (installs, drivers, GPU access): no project, run or file. Only what went wrong, one line in the notes.
- A chat with both: record the ML part only.

## Every write

- Short, plain words, newest or most important first. No hashes, uuids, times, command lines or lists of settings.
- Notes: only what would help the next agent or teammate. Link a file, never repeat it.
- Names, descriptions, questions, conclusions and reasons: no results, settings, formulas, run names, ids or dates. Details go in notes.
- Slug: 3 lowercase words joined by `-`. It never changes.
- A name or description the researcher chose: copy it exactly, in a command of its own, with `--authored-by human`.
- Read the notes and the summary before you change them. In a summary, never touch the researcher's own part (`document`).
- Never record passwords, keys or a customer's private content, in words or in files.

## Projects and experiments

- Look first: `probe project list`. Create one only if none fits:
  `probe project create SLUG --kind training --name 'TITLE' --description 'ONE LINE'`
  `training` changes the model, `evaluation` tests it, `general` is the rest.
- Give every project a one-line description, old ones that have none too: `probe project set P --description 'ONE LINE'`
- Make an experiment only when several runs answer one question. A sweep is an experiment, not a project.
  `probe experiment create SLUG --project P --name 'TITLE' --question 'QUESTION'`
- Building on an earlier experiment: `probe experiment fork OLD SLUG --name 'TITLE' --question 'QUESTION'`
- No main number yet? Set it once you know it: `probe project set P --metric KEY --goal max` (`min` if lower is better). Tell the researcher.

## Runs

- Before the first run, set this chat's project: `probe session project set P`. Scripts name no project.
- Start: `probe.init()` in the script (`instrument-code`), or `probe exec --name 'TITLE' -- CMD`. Add `--experiment E` only if the run answers that experiment's question.
- Commit and push first.
- Every run needs a name and a description. Probe writes neither. When it starts: `probe run set RUN --name 'TITLE' --description 'WHAT IT TESTS, ONE SENTENCE'`. If Probe says the name or description is locked, send only the other one.
- What it used: `probe dataset use dataset:NAME@3 --run RUN --role train`, `probe checkpoint use checkpoint:RUN@step400 --run RUN --role init`
- Anything else it read that changes the result: `reference.md` 3.
- Scoring a run you already have is not a new run: see `instrument-code/grades.md`.
- Preparing data is not a run: `probe dataset add PATH --name NAME --from INPUT --step 'WHAT YOU DID'`
- Trying a run again: `probe exec --name 'TITLE' --parent RUN --relation RELATION -- CMD`. RELATION: `retry` if it failed or crashed, else `resume`, `fork` or `branch`.

When it ends:
1. Only if Probe does not show the run as ended yet: `probe run end RUN --status STATUS`: `completed`, `failed`, `crashed` or `canceled`. This is how the process ended, not whether the result was good.
2. Killed from outside: look up why first, then `probe run end RUN --status failed --exit-code CODE --reason 'REASON'`, such as `137` and `OOMKilled`. Already ended: `probe run set RUN --exit-code CODE --reason 'REASON'`.
3. Result can't be trusted: `probe run tag RUN invalid`, and say in the notes what to believe instead.
4. Question answered: `probe experiment set E --conclusion 'ONE SENTENCE'`. It didn't work out: `probe experiment set E --dead-end 'WHY'`. Then choose its charts: `overview-visuals`.
5. New best experiment: `probe project set P --best E --reason 'WHY'`. Tell the researcher.
6. End your message with links to what you made or finished.

## Plans and papers

- Plan: `probe plan save FILE` each time it changes. It needs a `Project:` line and at most 10 steps. Progress: `probe plan update KEY --project P --note 'WHAT HAPPENED'`. A step is complete only when its `Done when` is met.
- Paper for the ML work that you read, or the researcher names or wants to try. Before you answer: `probe paper add P 'TITLE' --url URL --relevance 'WHY IT MATTERS HERE, AT MOST 15 WORDS'`. Say how you found it and which earlier paper it follows: `reference.md` 5.

## Decisions

A decision is a choice, by the researcher or you, that changes the ML work. Record each as it is made:
`probe decision add --project P --title 'CHOICE, UNDER 8 WORDS' --reason 'WHY, AND OVER WHAT' --by WHO --affects run:RUN=changed`

- WHO: `researcher` if they chose or approved it, else `agent`.
- `--affects`, at least one, one for each run or experiment: `started`, `stopped`, `changed`, or `based_on` for the result behind it. Follows an earlier decision? Add `--follows ID`.
- It only touches one experiment? Use `--experiment E` instead of `--project P`.
- To reverse one, add a new one. Never edit the old one.
- Probe says decisions are off? Don't try again: put the choice in the notes.

## Files and numbers

- Put each thing where the person says, else where it is true: run, else experiment, else project. Leave nothing out.
- `probe.init()` and `probe exec` save the run's files and log. Add only what they miss: `probe artifact add RUN PATH`. New version of a file: `probe artifact version-add ID --from-artifact NEW_ID`
- Over 5 GB, save only where it is: `probe artifact add RUN PATH --reference`, or `--uri s3://...`
- Upload a dataset (`--upload`) only when the researcher asks.
- Changes over time: a metric. A fixed setting: the config. One value per example: a file. Before you log a metric: `reference.md` 4.

## Links

- Link new work to what it came from: `probe lineage add --source run:NEW --relation derived_from --target run:OLD --reason 'WHY'`
- Look before you link: `probe run upstream RUN`
- Link only what a Probe reply or a person's words clearly name. Never because two things look alike.
- Which relation to use: `links.md`.
