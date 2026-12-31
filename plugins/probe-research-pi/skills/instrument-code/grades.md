# Samples, grades, charts and timings

## Eval samples: what went in, what came out

```python
run.samples.log([{
    "key": f"{clip.id}@{step}", "task_key": clip.id, "scheduled_step": step, "split": "eval",
    "name": f"Meeting {clip.meeting}, at {clip.time}", "label": clip.text,
    "files": {"clip": clip.path},
    "content": {"inputs": [{"kind": "file", "role": "clip"}],
                "references": [{"kind": "text", "text": clip.text}],
                "outputs": [{"kind": "text", "text": transcript}]},
    "metrics": {"wer": wer},
}])
```

- Always send `content`: `inputs` is what the model got, `outputs` what it made.
- `name`: plain words, no id or score. It needs a `label` or `prompt`.
- Keep `task_key` the same every step.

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
- New outputs of a checkpoint go on its run as eval samples.
- Only two things get their own run: a base model that no Probe run trained, and work that reads several runs (a comparison, a leaderboard). Link the second to each run it read, as `derived_from`: `probe lineage add --source run:NEW --relation derived_from --target run:READ`. A Probe daemon records this chat? Ask it: `probe ask --writer "LINK"`.

## Which kind of number

| You have | Use |
|---|---|
| A value per step | `probe.log({"train/loss": x}, step=i)` |
| Steps that repeat (load, train, save) | One metric for each |
| One final number | `probe.log({"test/acc": x})`, once |
| A value per sample | A label (`labels=`), never part of the name or a dimension. Log the average under its own name too: labels draw no curve |
| An eval output (text, audio, image) | A sample, above |
| An RL attempt | A sample: `rl-frameworks.md` |
| Work inside work (trial, turns, checker) | Spans, below |

## Charts shown first

- `key_metrics` takes at most 12 names, each `NAME` or `KIND:NAME`. A name that has a colon itself: `model:NAME`.
- A person's saved list wins.
- `rl` train reward is the trainer's average raw score per step, never a normalized or adjusted one.
- Give each a plain title, 4 words at most: `run.set_chart("eval/loss", title="Evaluation loss")`

## Spans: timing parts of a run

Most training runs need none.

```python
with probe.timeline_event("rollout", name=task.id, external_key=task.id) as event:
    out = solve(task)
    event.attributes.update(score=out.score, unfinished_reason=out.reason)
```

- Use `with`. Can't? Record the event after the work, with its real times.
- `"rollout"` is one attempt at a task. Give it a real name and fill in `attributes`.
- From a shell: `probe timeline add RUN --type rollout --name 'TASK' --status completed --attr score=0.8` prints the event's id; `probe artifact add RUN PATH --timeline-event-id ID` links a file to it.

## Say what a crash was working on

The crash email then names the batch.

```python
for i, batch in enumerate(loader):
    with probe.context(batch_id=i):
        train_step(batch)
```

- Names it takes: `batch_id`, `sample_id`, `task_id`, `prompt_id`, `epoch`, `split`, `phase`, `step` (a whole number).
- Never `yield` inside it.
- Never use `run.unit(labels=...)` or `coords=` for this: the curve stops drawing.

## Get an email when a number goes wrong

Only for limits you are sure of. NaN and infinity are reported anyway.

```python
probe.expect({"val/acc": (0.5, 1.0), "train/loss": (None, 20)})  # None: no limit on that side
```

- Call it after `probe.init()`, before the loop.
- The run already started: `probe run expect RUN val/acc --min 0.5`.
