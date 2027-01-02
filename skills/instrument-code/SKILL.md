---
name: instrument-code
description: "Puts Probe in the code of a script that trains, evaluates, sweeps or serves a model. Use when you write or change one, or launch one on another machine. HARD TRIGGER - READ BEFORE RENTING GPUS OR ANY PAID GPU HOURS. Covers Python (`probe.init`, `probe.log`), RL trainers (Miles, ART, SkyRL, verl, TRL), Harbor, Ray, agents and other code in any language (TypeScript, Rust, Go, ...), jobs on other machines, and the team's own job tool (a submit command, a queue, a cluster), so every job records, whoever starts it. Also when a run finished but recorded nothing, too little, or in the wrong place."
---
# Instrument code

Put Probe in the scripts you write. Asked only to run a script with no Probe in it? Don't edit it: `probe exec --name 'TITLE' -- CMD`. Otherwise use that only for code you can't edit, or a command that only submits a job. Your own submit script: add `--detached-launcher`. Options: `probe COMMAND --help`.

## 1. Install it

Use the Python that runs the script: the `probe` command has its own. The package is `probe-research`; `probe` and `probe-agent` on PyPI are something else.

- `uv add 'probe-research>=0.1096.0'` or `pip install 'probe-research>=0.1096.0'`, or add it to the project's requirements file or image.
- No environment yet: `uv venv` (Python 3.10 or newer), then `uv pip install 'probe-research>=0.1096.0'`.
- Check, from the script's folder: `python -c "from probe import init; import importlib.metadata as m; print(m.version('probe-research'))"` prints 0.1096.0 or newer.
- If the install fails, fix the package it names, or tell the researcher. Never drop `>=0.1096.0`.

## 2. Add it to the script

```python
import probe

# Before loading data or the model
run = probe.init(
    name="Lower sampling temperature",
    slug="lower-sampling-temp",
    description="Tests sampling temperature 0.2, down from 0.8",
    intent="Does a lower temperature improve DockQ?",
    run_type="sft",
    total_steps=args.steps - 1,
    config=args,
    key_metrics=["train/loss", "eval/loss"],
)
probe.log({"train/loss": 0.42}, step=42)
probe.finish()
```

- `name`: 3-4 plain words a newcomer understands ("Punish long answers"), up to 6 in a sweep. Say what each word is about, never "Medium fast clean". No numbers, model names or dates.
- `description`: what it tests, with every setting that sets it apart and its value. No two runs share either. Probe writes neither; a sweep script builds both from its config. A project you create takes both too; an experiment takes a name and a `question`.
- `run_type`: `sft`, `rl` (also for agent evals) or `general`. Always pass it.
- `total_steps`: your last `probe.log` step. Known later: `run.set_total_steps(N)`. Leave it out if unknown, 0, or sent by Probe's Hugging Face, TRL, Miles, SkyRL or verl RL adapter.
- `config`: everything the script was given, as it is (Hydra: don't resolve it). No passwords or keys.
- `key_metrics`: the charts to show first, named as your script logs them.
  - `sft`: loss, grad norm, learning rate, eval loss
  - `rl`: train reward, eval reward, entropy, error rate
  - `general`: loss, eval loss, reward, kl
- One final score: log it without `step`.
- Never put an id in a metric's name.
- Scoring a run you already have? Log it on that run, not a new one: `grades.md`.
- Send its data before `probe.finish()`.
- Your script runs another program (tests, eval)? End with `probe.finish(exit_code=CODE)`, then exit with it: else failures show as `completed`.
- Only testing the code? Add `hidden=True, email_alerts=False`. Unsure? Leave both out.
- Name a project or experiment only if the researcher named one: `project="SLUG"`, `experiment="SLUG"`.
- Working on a plan step: add `stage="KEY"`. `probe plan show --project P` lists the keys.
- Slug already taken? The script goes on as the first free `SLUG-N`: don't start it again. Tell the researcher which slug it got.

If `probe session status` says `on (inline)`, follow `track-work` first: `probe session project set PROJECT`. The script still names no project, and you set no `PROBE_PROJECT`.

## 3. Commit and push first, if you may

Probe saves your last pushed commit and what changed since. No git: no code saved. A job from a copy without git:
`probe exec --name 'TITLE' --repo URL --commit SHA -- CMD`

## 4. Running on another machine

Read `launch.md` first. Also:

- The job needs Probe installed, the run's id and epoch, and the run's key. `probe exec --name 'TITLE' --job-token -- CMD` makes the last three.
- Call `probe.init()` in the process that logs. Its settings don't pass between processes.
- Never copy your Probe sign-in to another machine, and never keep a run's key where other jobs can read it.
- The team has its own job tool? Put Probe in that tool once, not in your job only.

## 5. Rent GPUs last

- Register the GPU machine before its first job: `compute-setup`. Don't ask.
- Rent only when the job can start at once. Set up and test on the cheapest machine that works, and keep what it makes where the GPUs can use it.
- Download in parallel. Start each job once its files are ready.
- Before the job starts, check that auto-stop is on and works.
- Copy the results off and check them. Then release the GPUs.
- An order that fills later: never place it before the researcher has given you the most it may cost and when to cancel. Check within 10 minutes that it filled. Still waiting when you finish? Say so.

## 6. Check it recorded

- `probe run check RUN` says what is missing.
- Fix whatever a `probe:` warning names. It never stops the job. A run kept on this machine goes out with `probe sync`, once signed in.
- RL: test two steps first, then `probe samples capture RUN`.

## What Probe saves

Files the run made or changed in its folder, what it printed, and which files it read. Add the rest:

- A file outside the folder: `probe.log_artifact("NAME", path="PATH")`
- A checkpoint in a bucket: `probe.log_artifact("NAME", uri="s3://...")`
- Machine or container will be deleted? Write checkpoints to a bucket as you go.
- Several runs in one folder: give each its own with `outputs="results/SEED"`.
- Never put a secret in a file the run writes. If Probe holds a file back, never rename or reword it to get past the check: `files.md`.

## Read the page you need

| When | Page |
|---|---|
| Miles, ART, SkyRL, verl, TRL or Harbor, or your own RL loop | `rl-frameworks.md` |
| Lightning, Hugging Face or Ray Tune | `trainers.md` |
| Another machine, a container, Ray workers, the team's own job tool, or tmux and nohup here | `launch.md` |
| Moving from W&B | `from-wandb.md` |
| Not Python | `other-languages.md` |
| Saving eval outputs (text, audio, images), grading, charts, timings | `grades.md` |
| Continuing, restarting or copying a run | `relaunch.md` |
| A file or text was held back or left out, or you want to hide a run | `files.md` |
| A config file names the run's data, model or checkpoint | `files.md` |
| Asking a running job to stop, pause or save | `live.md` |
