# Grades, charts and timings

## Grades

Scoring one run (its checkpoint, or its outputs later) goes on that run, at the checkpoint's step. Never a new run. It works on a finished run too.

- From a shell: `probe log RUN grade/<rubric>/<key>=<value> --derived --producer GRADER --step N`
- In Python (not `probe.init()`, which opens a new run):

```python
with probe.Client() as client:
    run = probe.Run(client, client.get_run(RUN_ID))
    run.log_derived({"grade/<rubric>/<key>": value}, step=N, producer="grade.py")
```

- `N` is the checkpoint's step. No steps: 0.
- New rollouts of a checkpoint go on its run as eval samples: `rl-frameworks.md`, Harbor.
- Only two things get their own run: a base model that no Probe run trained, and work that reads several runs (a comparison, a leaderboard). Link the second to each run it read, as `derived_from`: `probe lineage add --source run:NEW --relation derived_from --target run:READ`. A Probe daemon records this chat? Ask it: `probe ask --writer "LINK"`.

## Which kind of number

| You have | Use |
|---|---|
| A value per step | `probe.log({"train/loss": x}, step=i)` |
| Steps that repeat (load, train, save) | One metric for each |
| One final number | `probe.log({"test/acc": x})`, once |
| A value per sample | A label (`labels=`), never part of the name or a dimension: each id would become its own chart. Points with labels don't draw a curve, so log the average under its own name too |
| An RL attempt | A sample: the trainer's own support, or `run.samples.log` (`rl-frameworks.md`) |
| Work inside work (trial, turns, checker) | Spans, below |

## Charts shown first

- `key_metrics` takes at most 12 names, each `NAME` or `KIND:NAME`. A name that has a colon itself: `model:NAME`.
- It fills the project's list for that run type. A list a person saved wins.
- `rl` train reward is the trainer's average raw score per step, never a normalized or adjusted one.
- Give each a plain title, 4 words at most. Say which split when it matters: `run.set_chart("eval/loss", title="Evaluation loss")`

## Spans: timing parts of a run

Most training runs need none.

```python
with probe.span("rollout", name=task.id, external_key=task.id) as span:
    out = solve(task)
    span.attributes.update(score=out.score, unfinished_reason=out.reason)
    probe.log_artifact(f"eval/{task.id}/output.png", path=out.image, span_id=span)
```

- Use `with`: it closes the span even when the code fails. Can't? Record the span after the work, with its real times.
- `"rollout"` is one attempt at a task. Give it a real name and fill in `attributes`.
- An eval with a result per task: one rollout per task, its scores in `attributes`, its files linked to it.
- From a shell: `probe span add RUN --type rollout --name 'TASK' --status completed --attr score=0.8` prints the span's id; `probe artifact add RUN PATH --span ID` links a file to it.
- Results written to files: attach them with `probe.log_artifact`, never secrets, so a pane can show them.

## Say what a crash was working on

The crash email then names the batch. It sends nothing else.

```python
for i, batch in enumerate(loader):
    with probe.context(batch_id=i):
        train_step(batch)
```

- Names it takes: `batch_id`, `sample_id`, `task_id`, `prompt_id`, `epoch`, `split`, `phase`, `step` (a whole number).
- Never `yield` inside it.
- Never use `run.unit(labels=...)` or `coords=` for this: the curve stops drawing.

## Get an email when a number goes wrong

Only for limits you are sure of. A wrong one emails someone about a healthy run. NaN and infinity are reported anyway.

```python
probe.expect({"val/acc": (0.5, 1.0), "train/loss": (None, 20)})  # None: no limit on that side
```

- Call it after `probe.init()`, before the loop.
- The run already started: `probe run expect RUN val/acc --min 0.5`.
