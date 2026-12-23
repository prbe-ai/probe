# Switch a script from W&B to Probe

Read this when a script logs to W&B (`import wandb`) and the person wants it to log to Probe. The W&B import
brings over past runs; this page moves the CODE.

## THE ORDER

1. **Keep both for one run.** Add the Probe calls beside the W&B ones, `probe.init` AFTER `wandb.init`: Probe then
   records the active `wandb.run`'s id on its run, so an import later fills that same run instead of making a second
   one. Run it once.
2. **Check parity.** Review that W&B project's import with `probe import review`, then, once the person says yes
   to its consent lines, `probe status --past-work-choice wandb` (counts their yes), then
   `probe import start <id> --directed`. When `probe import status` says it is done, read its
   parity line: `identical`, or `only expected differences` naming why. A run that
   `differs` is named, its series listed in `imports/wandb-parity-<date>.md` on the project: fix the code first.
3. **Remove W&B.** Delete every `wandb` call and the import, run once more, then verify at the destination
   (`probe run get <id>`, `probe metrics plot <id>`): the same keys as W&B's, at the same steps.

Show the person the diff before each run. Never touch a W&B key, the `.netrc` or `WANDB_*` variables.

## THE CALL MAP

| W&B | Probe |
|---|---|
| `wandb.init(project=, name=, config=, tags=, notes=, group=)` | `probe.init(name=, config=, tags=, notes=)`: drop W&B's `project=`, never carry it over as a Probe project (Probe files the run; name one only when the researcher named it); a group is a tag (`group:<g>`) |
| `wandb.config.update(d)`, `wandb.config.x = v` | `probe.update_config(d)` |
| `wandb.log(d, step=i)` | `probe.log(d, step=i)`: the same keys, the same step. A key Probe gets without a step makes no curve |
| `wandb.log(d, commit=False)` then a later commit | one `probe.log` per call, each with that step: no commit to wait for |
| `wandb.define_metric("val/*", step_metric="epoch")` | log `val/*` at the global step and `epoch` as its own key; charts pick their x axis |
| `wandb.summary["best"] = x`, `run.summary.update(d)` | `probe.finish(summary_metrics={"best": x})` |
| `wandb.save("*.pt")`, files written in the run's folder | nothing: the run's folder is captured when it ends (`SKILL.md`, FILES AND LOGS) |
| `wandb.log_artifact(art)`, `art.add_file(p)` | `probe.log_artifact("<name>/<file>", path=p)`, one per file; a `.pt`/`.ckpt`/`.safetensors` is filed `checkpoint` |
| `run.use_artifact("ds:v3")` | nothing when the script opens the file (`SKILL.md`, WHAT THE RUN READ); else `run.use_dataset("dataset:NAME@V")` |
| `wandb.Image(x)`, `wandb.Video`, `wandb.Audio` in `wandb.log` | save the file, then `probe.log_artifact(f"media/<key>/{step}.png", path=p, step_index=step)` |
| `wandb.Table(...)` | write it as CSV or parquet, then `probe.log_artifact(f"tables/<key>/{step}.csv", path=p, step_index=step)` |
| `wandb.alert(title=, text=)` | no twin for a message on demand; `probe.expect({"val/acc": (0.5, 1.0)})` emails when a metric leaves its range |
| `wandb.watch(model)` | **no twin**: Probe keeps no gradient or parameter histograms. Log what you read from them as metrics (`probe.log({"grad/norm": n}, step=i)`) |
| `wandb.sweep` / `wandb.agent` | **no sweep controller**: keep your own driver (a loop, Optuna, Ray Tune) and open every trial with `probe.init(config=trial)`; name an experiment only when the researcher named one (a Probe daemon groups the trials) |
| `wandb.init(id=, resume=, resume_from=, fork_from=)` | none of these: `probe.init` refuses them when it would open a new run instead of the one named. Join a live job's run: `PROBE_RUN_ID=<run>` in the job's environment. Add a metric to a finished run: `probe log <run> <key>=<value> --derived --producer <name> --step N`, or `probe.Client().attach_run("<run>", heartbeat=False).log_derived_series(...)`. A relaunch: the same `external_id=<key>` each time (`SKILL.md`, RELAUNCHING A RUN) |
| `wandb.finish()` | `probe.finish()` |
| `mode="offline"` | nothing: Probe queues and sends when it can |

## FRAMEWORKS

- **HF `Trainer`**: `report_to="wandb"` becomes `report_to="none"` plus a `TrainerCallback` whose `on_log(args,
  state, control, logs)` calls `probe.log(..., step=state.global_step)`. W&B's callback renamed every key: `eval_<k>`
  to `eval/<k>`, `test_<k>` to `test/<k>`, anything else to `train/<k>` (`epoch` too): rename the same way, or the
  curves come back under other names (`train/global_step` was W&B's own x axis: Probe's step is that already).
  `probe.init(config=args.to_dict())` before `trainer.train()`, `probe.finish()` after.
- **Lightning**: `WandbLogger` becomes a `lightning.pytorch.loggers.Logger` subclass (`name`, `version`,
  `log_hyperparams(params)` calling `probe.update_config(...)`, `log_metrics(metrics, step)` calling
  `probe.log(metrics, step=step)`); the `self.log` names stay. `trainer/global_step` was W&B's own x axis: Probe's
  step is that already. `probe.init` before `trainer.fit`, `probe.finish()` after.
- Anything else with a W&B callback: find where it calls `wandb.log` and call `probe.log` there instead.

Keep the metric NAMES W&B had: dashboards, parity and the person's memory all use them.
