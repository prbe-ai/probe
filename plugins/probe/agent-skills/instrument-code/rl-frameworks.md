# RL frameworks and Harbor

What to paste for each trainer Probe has an adapter for. Read your framework's section, then run CHECK THE CAPTURE on a two-step run before the long one.

Each adapter records the trainer's metrics and every attempt (rollout, trajectory) as a sample: its task, reward and result, the weights that made it and the step that trained on it. Also its pass over the data, when the trainer counts passes (not Harbor; ART only with `art.utils.iterate_dataset`).

| framework | install where it trains | the door |
|---|---|---|
| Miles: upstream `radixark/miles`, and the July fork `prbe-ai/miles@bcd95a00128a` | `probe-research[cli]` | `python -m probe.connectors.miles.launch <train script> ...` plus Miles hook flags |
| ART | `probe-research` | `probe.integrations.art.track(model)` |
| SkyRL | `probe-research` | `trainer.override_entrypoint=probe.integrations.skyrl.entrypoint` |
| verl | `probe-research` | `python -m probe.integrations.verl.launch -- python3 -m verl.trainer.main_ppo ...` |
| TRL | `probe-research` | `report_to="probe"` plus `probe.integrations.trl.track(trainer)` |
| Harbor 0.20-0.25 | `probe-research[cli,harbor]` | `harbor run ... --plugin probe`, or `probe trial add RUN jobs/<job>` after the job |

## RULES FOR ALL OF THEM:

- **Passed or failed.** Probe never guesses it. Send each rollout's own check as `passed` (verl's true/false `acc` and
  Harbor's test counts already do), or set the reward a rollout passes at: `PROBE_PASS_MARK=<mark>` in the job's
  environment. Use 1.0 only when success is 1; else the task's own mark or the researcher's. With neither, rollouts have no result.
- **A rollout's own numbers belong to its sample**, never to a labeled metric point.
- **Your own reward or checker code:** log what the trainer can't know, and never block a rollout (`launch.md`, "Don't slow the job down").
- **Where did it write?** A trainer can open its own run and pass its own config (`trainers.md`, "A trainer that opens its own run").
- **The launchers set up the workers for you** (`launch.md`, "The process that logs must be set up itself"). Miles' and verl's launchers and SkyRL's entrypoint open the
  run BEFORE Ray starts and put Probe's setup hook, `PROBE_*` settings and run id in the job's runtime env. A
  `register()` in the driver alone records nothing from the actors. Let the framework start Ray: verl, where
  Ray is already up, runs without Probe and says so.
- **Project.** With a Probe daemon beside you, set none: the run goes to this chat's project. On a cluster,
  set `PROBE_PROJECT=<slug>` (ART and TRL also take `project=`), naming a project only when the researcher
  named one. Miles also reads `PROBE_EXPERIMENT`, no experiment by default. Under `probe exec` (or any
  `PROBE_RUN_ID`) they record onto that run instead.
- **Credentials in Ray.** Ray's dashboard shows a job's runtime env, so workers get a token for this run only,
  minted from yours (or `probe exec`'s run token). A project-bound token cannot mint one: set `PROBE_MILES_WORKER_TOKEN`,
  `PROBE_SKYRL_WORKER_TOKEN` or `PROBE_VERL_WORKER_TOKEN` to the credential workers should use, knowing the
  dashboard shows it. With none, workers warn, record nothing and train on.
- **Write `task_id` and `dataset_name` on every row**, both where the table puts `task_id`. `task_id` is the dataset's
  own ID column, never a row number. `dataset_name` is the row's dataset or eval set. Miles: put both in
  the prompt file's metadata, not your agent function (Probe's Harbor agent,
  `probe.connectors.miles.harbor_agent.run`, names `local:<instance_id>` itself). Harbor names both itself; if its
  dataset mixes several, set `dataset_name` under `[metadata]` in each `task.toml`.
- **Task and scenario.** The scenario is the outside values a task is posed under (`{"set": "P2", "as_of":
  "2024-06-30"}`). The same prompt under two scenarios is two tasks, and samples
  reads filter on it. With no `task_id`, the task key is a hash of the prompt.

  | framework | task key | task name and description | scenario |
  |---|---|---|---|
  | Miles | `sample.metadata["task_id"]` | `sample.metadata["task_name"]`, `["task_description"]` | `sample.metadata["scenario"]`, a dict |
  | ART | `trajectory.metadata["task_id"]` or `["scenario_id"]` | `trajectory.metadata["task_name"]`, `["task_description"]` (else the group's) | metadata keys named by `track(model, scenario=["set", "as_of"])`, or a callable `(trajectory, group) -> dict` |
  | SkyRL | dataset column `task_id` | dataset columns `task_name`, `task_description` | a dict column `scenario`, plus the columns named in `PROBE_SKYRL_SCENARIO=set,as_of` |
  | verl | `extra_info["task_id"]` | `extra_info["task_name"]`, `["task_description"]` | `extra_info["scenario"]`, a dict; `reward_model.ground_truth` is the label |
  | TRL | dataset column `task_id` | dataset columns `task_name`, `task_description` | a `scenario` column, or columns named by `track(trainer, scenario=["set", "as_of"])`; `label` / `answer` / `solution` / `ground_truth` is the label |
  | Harbor | Harbor's task id (`local:` / `git:` / `package:`) | Harbor's task name (the task folder or package): name folders in plain words | dataset, its version and hash, the task digest: all automatic |

- **Name every task when you set its `task_id`**, with `task_name` and
  `task_description` (markdown, what the task tests). A name is 3-8 plain words on the question
  the task asks, never only its dataset, never the key's numbers; siblings never share one. In a dataset grouped by
  template, name the template plus the instance number, and describe the template once:

  ```python
  row["task_id"] = row["id"]                                            # the dataset's own ID column
  row["dataset_name"] = "GSM8K templates"
  row["task_name"] = f"{TEMPLATE_NAMES[template]} #{instance}"          # Gnomes mining ore with two pickaxes #92
  row["task_description"] = TEMPLATE_DESCRIPTIONS[template]             # Multiplies rates over a shift, then subtracts breaks.
  ```

  A name is cut at 256 characters, a description at 4,000.

- **Resume.** A relaunch from a checkpoint saved at step k reopens the SAME run with `Rewind(step=k+1)`:
  metric points from k+1 on are deleted and written again, and the earlier attempt's samples past k leave
  every read (`probe samples list` can still include them). Keep the run's identity
  across relaunches (each section says which) and pass no `on_conflict` yourself.
- **No W&B.** Each adapter drops W&B or refuses to start beside it; nothing needs a W&B key.
- **Fail open.** A Probe error never stops training: a hook warns once and the capture answers no.
  `PROBE_MODE=disabled` turns every adapter off.
- **Per-token arrays** (token ids, logprobs, entropy, the loss mask) are on by default;
  `PROBE_SAMPLES_PER_TOKEN=off` or `sample:0.1` for long agentic runs (error samples are always kept).

## MILES:

```bash
pip install "probe-research[cli]>=0.1096.0"         # in the image every Miles node runs
# on a cluster: export PROBE_PROJECT=<slug>; with a Probe daemon beside you, set none
python -m probe.connectors.miles.launch train_async.py <your Miles args> --save /ckpt/grpo-1 \
  --custom-rollout-log-function-path probe.connectors.miles.log_samples \
  --custom-eval-rollout-log-function-path probe.connectors.miles.log_eval_samples
# sync mode only (Miles refuses it with --fully-async): dropped groups as samples too
#   --rollout-all-samples-process-path probe.connectors.miles.log_dropped_samples
```

- **Upstream args are frozen** (pydantic, no extra fields): there is no `--use-probe` flag, and never
  `setattr(args, ...)` in your script or a hook. The backend runs in every process the launcher registered
  it in; `PROBE_MILES=off` keeps it off. The hooks' own settings are Miles flags:
  `--probe-sample-metrics '{"agent/turns": "metadata.turns"}'` (extra per-sample numbers).
- **Each hook slot takes one function.** A job already using one calls Probe's from its own, with the same
  arguments (`probe.connectors.miles.log_samples(rollout_id, args, samples, rollout_extra_metrics,
  rollout_time)` returns False, so Miles still logs).
- **The July fork** turns a backend on with an args flag. Write this wrapper and launch it in the script's
  place (`python -m probe.connectors.miles.launch train_probe.py <your Miles args>`):

  ```python
  # train_probe.py, beside train_async.py
  import asyncio
  import train_async as miles_train     # or train
  from miles.utils.arguments import parse_args
  from miles.utils.tracking_utils.tracking import finish_tracking
  from probe.connectors.miles import register

  args = parse_args()
  register(args)                        # sets args.use_probe; the fork's actors read the run from args
  try:
      asyncio.run(miles_train.train(args))
  finally:
      finish_tracking()
  ```

- **Compute timeline** (upstream): `--use-miles-dashboard --dump-details /work/dump` also records phases per
  rank as events, SGLang engine series (queue, running requests, KV cache) with an `engine` dimension, and
  the GPU map in the run's config.
- **Harbor inside Miles** (Miles' `examples/swe-agent-harbor-docker`). Miles' agent function returns no trial, so
  each sample and its Harbor trial land as two unrelated records. Pass Probe's in its place:
  `--custom-agent-function-path probe.connectors.miles.harbor_agent.run` (same request, client, timeout and
  abort; keep the example folder on PYTHONPATH). Until Harbor ships it, patch the agent server so `RunResponse`
  carries the trial:

  ```diff
  # agent_server/models.py, class RunResponse
  +    trial_dir: str = ""
  +    trial_id: str = ""
  # agent_server/trial_runner.py, the dict _run_trial returns (it already has "trial_dir")
  +            "trial_id": str(result.id),
  ```

  Probe then shows one sample with Miles' tokens and reward and Harbor's trajectory and files (its metadata:
  `external_key` = the `TrialResult.id`, `task_id`, `trial_dir`). Each trial is staged under `PROBE_CAPTURES_DIR` (default `probe-captures` beside the
  trials folder, so Miles must see that path): run `probe trial watch <captures>` beside the job. Never fails a
  rollout: an unpatched server warns once and returns Miles' plain fields; a failed staging goes to
  `<captures>/restage.jsonl`, and after the job `python -m probe.connectors.miles.harbor_agent restage
  <captures>/restage.jsonl`, then `probe trial drain <captures>`.
- **Run identity and resume.** The run is `MILES_RUN_ID`, else one named from the `--save` folder; `PROBE_RUN_NAME` names it. Relaunch
  with the same `--save` and `--load` its `iter_N`: the run reopens rewound to N+1.
- **Worker credential**: `PROBE_MILES_WORKER_TOKEN`.

## ART:

```python
import art
import probe.samples
from probe.integrations.art import track

# WANDB_API_KEY must be unset: ART opens a W&B run whenever it is, so track() refuses
model = art.TrainableModel(name="gsm-rl", project="gsm", base_model="Qwen/Qwen2.5-0.5B-Instruct",
                           report_metrics=[])
tracker = track(model, name="Punish long answers", description="Length penalty 0.2", scenario=["set", "as_of"])   # + trainer=pipeline_trainer
await model.register(backend)              # LocalBackend
# ... your loop: model.log(groups, split="train" | "val"), backend.train(model, groups)
tracker.finish()                           # or let the process exit
```

- Records ART's metrics under ART's names, every `Trajectory` as a sample (a group's exception as an error
  sample, `val` / `test` as eval samples), each `backend.train` as that step's consumption, weight version
  and checkpoint (a LoRA up to 256 MiB uploaded, a bigger one recorded where it is), and a `PipelineTrainer`'s
  stale and zero-variance drops and queue depth.
- **RFT-SFT lineage.** An SFT example another run's weights wrote carries
  `metadata["probe_generated_by"] = probe.samples.generated_by(run=RL_RUN_ID, step=N)` before
  `model.train_sft(...)`: this run then derives from that one. Without it the writer is the base model.
- **ServerlessBackend** is W&B's own training service and needs `WANDB_API_KEY`, which `track()` refuses: use
  `LocalBackend`.
- **Run identity and resume**: `art:<model.project>/<model.name>` (not `name=`), so sibling runs need different
  `model.name`s; a model resumed at checkpoint k reopens it rewound to k+1.

## SKYRL:

```bash
export PROBE_SKYRL_SCENARIO=set,as_of     # + PROBE_PROJECT=<slug> on a cluster, never in a daemon chat
uv run --isolated --extra fsdp --with 'probe-research>=0.1096.0' -m skyrl.train.entrypoints.main_base \
  trainer.override_entrypoint=probe.integrations.skyrl.entrypoint trainer.logger=console \
  trainer.project_name=gsm 'trainer.run_name="Punish long answers"' <your overrides...>   # its own per job
# fully async: the same entrypoint plus trainer.fully_async.enabled=true
```

- **Only `skyrl.train.entrypoints.main_base` reads `trainer.override_entrypoint`.** SkyRL's other mains
  (`examples/train/fully_async/main_fully_async.py`, the Harbor ones under `examples/train_integrations/harbor/`)
  do not, and run without Probe. SkyRL's example scripts (`run_gsm8k.sh`) end in `$@` (make it `"$@"`, or a name with a space
  splits; keep the inner quotes too, or Hydra reads a comma as a sweep), so they take the override as one more argument, but their `uv run --isolated` line needs `--with 'probe-research>=0.1096.0'` too.
- SkyRL's default W&B logger becomes `console`, with a warning; every scalar row also goes to the run.
- **Harbor inside SkyRL.** When the generator is SkyRL's `HarborGenerator`, each Harbor trial merges into its
  SkyRL sample (needs `probe-research[cli]` beside SkyRL). SkyRL's Harbor mains are not that entrypoint (above),
  so this needs a custom experiment; it is unit-tested only.
- **Run identity and resume**: `skyrl:<trainer.project_name>/<trainer.run_name>`: a resume keeps the name; a new job
  needs one of its own (a used one files it as a retry of that run). SkyRL's default `test_run` (or an
  empty `run_name`) gets a key of its own (`...@<8 hex>`). Each save writes `probe_run.json` into `global_step_k/`; `trainer.resume_mode`
  `latest` or `from_path` reopens the attempt it names, rewound to k+1. A checkpoint without it (an older CLI's,
  a `from_path` bucket path) resumes a name you chose by name; on `test_run` or an empty name it opens a new run. `latest` on a
  bucket `ckpt_path` opens a new attempt (Probe cannot read the bucket's pointer).
- **Worker credential**: `PROBE_SKYRL_WORKER_TOKEN`.

## VERL:

```bash
pip install "probe-research>=0.1096.0"     # in the verl image
# on a cluster: export PROBE_PROJECT=<slug>; with a Probe daemon beside you, set none
python -m probe.integrations.verl.launch -- python3 -m verl.trainer.main_ppo \
  trainer.project_name=gsm 'trainer.experiment_name="Punish long answers"' <your overrides...>   # its own per job
# also -m verl.experimental.fully_async_policy.fully_async_main, -m verl.experimental.one_step_off_policy.main_ppo
```

- The launcher puts `probe` in `trainer.logger` (`['console','probe']`) and takes W&B out, with a warning.
  Each training batch is read in memory before the actor update: no `trainer.rollout_data_dir` needed.
- Not recorded yet: prompt groups a filter drops before the update.
- **Run identity and resume**: `verl:<trainer.project_name>/<trainer.experiment_name>`: a resume keeps the name; a
  new job needs one of its own (a used one files it as a retry of that run). verl's default `gsm8k` (or an
  empty `experiment_name`) gets a key of its own (`...@<8 hex>`). Each save (PPO and SFT) writes `probe_run.json` into `global_step_k/`;
  `trainer.resume_mode=auto` (or `resume_path`) reopens the attempt it names, rewound to k+1. A checkpoint
  without it (an older CLI's, a bucket path) resumes a name you chose by name; on `gsm8k` or an empty name it opens a new run.
- **Worker credential**: `PROBE_VERL_WORKER_TOKEN`.

## TRL:

```python
import probe.integrations.huggingface      # registers report_to="probe": the metrics
from probe.integrations.trl import track

args = GRPOConfig(output_dir="out/grpo", report_to="probe", ...)
trainer = GRPOTrainer(model=model, reward_funcs=rewards, args=args, train_dataset=ds)  # + task_id, scenario columns
track(trainer, name="Punish long answers", description="Length penalty 0.2")   # samples, same run
trainer.train()
```

- Covers `GRPOTrainer`, `RLOOTrainer`, the experimental `AsyncGRPOTrainer`, distillation
  (`DistillationTrainer`, `ServerDistillationTrainer`, `GKDTrainer`, the experimental `GOLDTrainer`,
  `AsyncDistillationTrainer`); `SFTTrainer` with `track(trainer, record_sft=True)` records each example once.
- **Distillation.** Name a teacher that is a Probe checkpoint: `track(trainer,
  teacher="checkpoint:<run>@step<N>")`, and the student run derives from it. GKD records teacher-written
  sequences only with `seq_kd=True`.
- **Call `track()` on every process.** The main process records the samples; each process sends its own
  per-sample training metrics (GRPO loss terms and diagnostics; SFT with `record_sft=True`) as
  `trl-train-<rank>`. A process without `track()` sends none: its updates read partial. Trainers alternated in a loop: `track()` each one again before every `train()`.
  W&B in `report_to` is taken out, with a warning.
- **Run identity and resume**: a key minted per job and kept in `output_dir/.probe/run-key`, so each job
  needs its own `output_dir`;
  `trainer.train(resume_from_checkpoint=...)` at step k reopens it rewound to k+1.

## HARBOR:

```bash
pip install "probe-research[cli,harbor]>=0.1096.0"  # beside harbor 0.20-0.25
harbor run <your usual flags> --plugin probe --pk run=$RUN --pk step=$N --pk model_ref=checkpoint:$RUN@step$N
#   --pk name="Base model eval"                       instead of run/step/model_ref: a base model's own run (a resumed job continues it)
#   --pk files=false                                  samples only, no trial files
probe trial add $RUN jobs/<job> --step $N            # a job already run: no model_ref; --whole-run only on a run of this job alone
```

- **N** is the save's step (`probe checkpoint list --run $RUN`); `model_ref` records which weights made each
  sample. The job's mean score lands at step N as `harbor/<agent>__<model>__<dataset>/mean`, or one key per
  reward name when the verifier returns several (`probe metrics list $RUN` has the exact keys): serve every save
  under one model name and `probe checkpoint best $RUN --metric <key>` ranks them (not `--from-evals`, which reads
  only separate eval runs). A rerun at one step keeps the first totals.
- One sample per attempt, retries kept (the earlier one reads `superseded`); a multi-step trial is one
  sample per step. A reward Harbor marks invalid is no reward (`dropped(invalid_reward)`). A verifier that
  never ran reads `error`. Files upload after Harbor's own secret scrub.
- **Why it failed.** When the task's checker can tell, have it write one line to `verifier/reason.txt` beside
  `reward.txt`: a short category (`tests failed`, `no patch`, `wrong output format`), not the error message. A
  Harbor job's sample carries it as its failure reason, a Miles run's Harbor trials too (SkyRL's not yet).
- Only the plugin sees every retry: Harbor deletes a retried attempt's folder, so a local job folder holds
  final attempts only (`harbor jobs download --include-retries` keeps them).
- **Library mode** (your code owns the `Trial`): `probe.connectors.harbor.instrument_trial(trial, run=run,
  step=N)` before `trial.run()`, or `await run_trial(task_dir, trials_dir=..., run=run, step=N)`. It seals nothing:
  call `run.samples.seal(N)` once the step's trials are done, or the capture answers no.

### Harbor trial folders

Harbor writes each trial to a folder (`result.json`, `agent/trajectory.json`, the checker's logs). Your agent needs no code.

- A whole job: `--plugin probe` while it runs, or `probe trial add` on the job folder after (above).
- One trial folder: `probe trial add $RUN jobs/<job>/<trial> --step $N` records a `rollout` event, its
  reward, its files and a list of them (the manifest). A trajectory Probe knows (ATIF v1.x) is split into turn and tool-call events. Any other is
  kept as is; `probe trial expand RUN MANIFEST_ID` splits it later, `probe trial expand RUN --all` every trial of the run.
- With Miles, the trainer writes one export file per trial, and nothing uploads until one of these reads it. Each trial is
  known by its attempt's `TrialResult.id` (MILES); a retry updates the same rollout.
  - `probe trial stage FOLDER --to DISK --expect result.json` copies one trial to a disk that lasts. It sends nothing. Add an `--expect` for every file the trial must hold: an unfinished one is refused.
  - `probe trial export FILE` sends one export file. `probe trial drain CAPTURES` sends every unfinished one in their folder; add `--run "$PROBE_RUN_ID"` for trials written before the run existed.
  - `probe trial watch CAPTURES` keeps sending as trials land. Run it somewhere that outlives the job.
  - `probe trial reconcile RUN FOLDER` resends a staged trial's missing files and updates its list of what arrived.

## YOUR OWN LOOP:

No adapter: write the samples with `run.samples`; the run is then marked `rl`. A
part sending a field its role does not own (a generator part with `consumed_step`) is dropped with a warning. A
generator part's `prompt`, `label`, `name`, `description` and optional `family` (its group of tasks) become its
task's, sent once per task: set `name` and `description` where you set `task_key`. When
the grader can say why an attempt failed, add `"failure_reason"`: one short category, not the message. Add
`"sampling": {"temperature": ..., "top_p": ..., "max_new_tokens": ..., "max_model_len": ...}` (the
engine's own names). Tasks from a verifiers environment: `env = register_environment(env_id, run=run)`
(`probe.connectors.verifiers`), then log `{**part, **env.sample_labels(part)}`. Add `"data_epoch"`: the 0-based pass over the data its task was drawn in (eval: the pass that trained
the weights it evaluates); leave it out when unknown, never guess. Add `"timestamp"` (timezone-aware,
`datetime.now(timezone.utc)`; a naive time is dropped) only to plot by your own clock (e.g. the GPU host's). One clock
per project: then on every rollout of every run, else on none.

```python
run = probe.init(config=cfg, total_steps=steps - 1)
run.samples.plan(expected_steps=steps)
for step in range(steps):
    rollouts = generate(policy, step)                           # made by the weights of version `step`
    run.samples.log([{"key": f"train:{step}:{i}", "task_key": r.task_id, "dataset_name": r.dataset,
                      "scenario": r.scenario, "prompt": r.prompt, "label": r.answer, "name": r.name, "description": r.description,
                      "group_key": f"train:{step}:{r.group}", "split": "train", "scheduled_step": step,
                      "generated_by": [{"model": {"kind": "policy", "version": step}}],
                      "response": r.text, "reward": r.reward, "passed": r.solved} for i, r in enumerate(rollouts)])
    run.samples.log([{"key": f"train:{step}:{i}", "consumed_step": step, "consumed_version": step}
                     for i in range(len(rollouts))], role="trainer")
    loss = update(policy, rollouts)
    run.log({"train/loss": loss}, step=step)
    run.samples.commit(step)                                    # its consumed samples read `trained`
    run.samples.seal(step)                                      # every sample of this step is sent
run.samples.plan(final_step=steps - 1, is_closed=True)
```

## CHECK THE CAPTURE:

On a two-step run before the long one, and again on the long one:

- `probe samples capture`: yes, or no with the reasons.
- `probe samples stats` by step: its mean reward must equal the trainer's own mean raw score per step (TRL logs a
  window's mean at its last step; SkyRL step-wise counts each trajectory once, by its last step). By result: every
  graded rollout reads passed or failed; `-` means no check and no pass mark.
- `probe samples list` of error and failed samples: what broke (`probe samples logs` for one sample's log,
  `probe samples show` for its `failure_reason`); `probe samples stats` of errors by host, engine, worker or
  error reason: where they come from.
- `probe checkpoint best`: the checkpoints landed, with their lineage.

- Capture answers yes or no, never unknown, with reason codes: `in_progress`, `unsealed_step` (a step no
  producer closed), `missing_samples` (fewer arrived than a seal declared), `not_committed`,
  `producer_open` / `producer_silent` / `producer_gone`, `bundle_missing` (a log or token bundle),
  `batch_refused`, `completion_unproven`, `files_not_stored` (a rollout file whose upload failed: only a
  reference to it was kept).
- The stats mean must equal the framework's own logged mean (Miles `rollout/raw_reward`, ART `reward`) over
  the same steps: a gap means samples went missing or were counted twice. `error` samples are left out of
  means and counted beside them.
- A checker that writes reasons: each failed sample has a `failure_reason`. None means
  `verifier/reason.txt` was not written (or is empty), or the loop sent no `failure_reason`; fix that before the
  long run, or the Failures tab says "No reason recorded".
- `probe samples tasks $RUN` lists one task per prompt and scenario. A task per attempt means the prompt
  the hash keys changes every time (a seed, a timestamp): set `task_id`. A task listed with only its key
  (NAME `-`) means setup is not done: add `task_name` and `task_description` beside `task_id` and relaunch.

## LIVE: WHILE IT RUNS:

Every adapter also writes each rollout as a LIVE sample, from start to end:

- `probe episodes live`: what runs now (elapsed, host, phase, what the agent is doing); filtered to hung (no
  progress for 10 min, or a silent producer), slow, failing (errors by reason, host and task), or ended (how
  each ended: abandoned is a crash or a resume, superseded is retried).
- `probe episodes tail`: one rollout's turns as they happen (where watch works).
- `probe episodes cancel` or `probe episodes retry`, where its framework allows (table): prints the answer.
- `probe episodes commands`: who asked what, and what happened.
- `probe watch` until a `samples.live` event with state hung: sleeps until one hangs. Give it a `--timeout`: it
  has none of its own.

- Judged on the server's clock; a crash or a resume reads `abandoned`, never hung.
- The agent that launched the run hears of hung samples through the Probe daemon (`samples_hung`). With no daemon
  (inline, or a plain script), wait for them with `probe watch`.
- An ended sample shows its outcome and why: `dropped (group_has_aborted)` is a Miles sibling dropped with a canceled
  sample's group.
- An ask a framework cannot do safely is refused at once, with why; one no running producer took reads `expired`.
  The live list can show an end a few seconds late, so an ask on a try that just ended is refused (`the sample
  already ended`): pick a newer one.
- A sample that ends `ungraded` ended cleanly.

| framework | live samples | watch | cancel | retry |
|---|---|---|---|---|
| Miles | every try, before its first request (`PROBE_MILES_LIVE=0` off; not the legacy v1 rollout); its `engine` is Miles' router, not the SGLang worker that served it | agent rollouts | generate rollouts, by an SGLang abort; **Miles then drops the sample's whole group** from training (the answer names it) | generate rollouts, in the same slot: the group still trains |
| Harbor | every trial, with its phases | refused | refused: it makes `harbor run` exit 1; after the job, `harbor job resume -p <job>` re-runs cancelled trials | refused |
| ART | only rollouts you decorate (below) | refused | refused: it raises in your gather, and ART's default `max_exceptions=0` stops the step | refused |
| SkyRL | every trajectory; Harbor inside SkyRL, every try | refused | refused: SkyRL retries a failed trial and masks its prompt group | refused |
| verl | every agent loop; train and validation samples both name theirs | refused | refused | refused |
| TRL | every row of a GRPO, RLOO or distillation batch; every AsyncGRPO rollout (from its rollout process); every GKD or GOLD row a model writes (not GOLD's VLM path) | refused | refused | refused |

ART awaits your own rollout coroutines, so decorate the rollout:

```python
tracker = track(model)

@tracker.record_rollout(task_key=lambda model, scenario: scenario.id)   # the key its trajectory's task_id holds
async def rollout(model, scenario) -> art.Trajectory:
    ...
    tracker.send_progress(phase="tool", turns=turn, activity="tool bash: pytest -x")   # each model or tool call
    return trajectory
```

Each call is one live sample until it returns, and its trajectory names it. A rollout that sends no progress for
10 min reads hung. It ends passed or failed by its reward against the pass mark, else `ungraded`; a raise ends it `error` and still reaches
your gather.

## LIVE IN YOUR OWN HARNESS: THE PROXY:

No adapter, or an agent loop the adapter cannot see: give each rollout's agent its own model URL. Probe's proxy, in
your process, forwards every call to the real server byte for byte and records the rollout's progress and, while
`probe episodes tail` watches it, its turns.

```python
run.samples.attempt_start(key, task_key=task.id, scheduled_step=step, host=socket.gethostname())
url = run.samples.live_url(key, upstream="http://router:30000/v1")   # any OpenAI or Anthropic API root
result = run_agent(task, base_url=url)                               # the agent's client calls url, not upstream
run.samples.attempt_end(key, task.outcome(result))                   # "passed", "failed" or "ungraded"
```

- It never breaks training: it never waits on Probe's server; `live_url` returns `upstream` itself when the proxy is
  off (`PROBE_LIVE_PROXY=0`) or unhealthy; a proxy that dies fails only its own rollouts (`error`, `probe_proxy`).
- Cancel is off: `live_url(..., can_cancel=True)` lets `probe episodes cancel` stop that rollout (its calls then answer
  `403 probe_canceled`, which the OpenAI and Anthropic SDKs never retry). Only where your loop ends a rollout cleanly
  on that error.
- Another language, or a launcher that cannot host it: run `probe samples proxy` beside the harness; its help
  gives the two control calls that start and end a rollout.
