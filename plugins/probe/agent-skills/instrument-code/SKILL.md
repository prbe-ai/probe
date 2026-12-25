---
name: instrument-code
description: "Wires the Probe SDK (`probe.init`, `probe.log`) into a script that trains, evaluates, sweeps or serves, so that it records run-level metrics, and an RL trainer (Miles, ART, SkyRL, verl, TRL) or a Harbor job, so that it records every rollout as a sample. Use when writing or changing any such script, launching a training script on another machine, when a trainer already has its own integration (Miles, ART, SkyRL, verl, TRL, Harbor, Ray), when an agent or training or eval code in any other language (TypeScript, Rust, Go, ...) should record its runs or agent calls, and when a run finished green but recorded nothing, less than expected, or onto the wrong run. HARD TRIGGER - READ BEFORE RENTING GPUS OR ANY PAID GPU HOURS. Also when a job goes through the team's own job tool (a submit command, a queue, a cluster): wire Probe into that tool once so every job records, whoever starts it."
---
# Instrument code

Put the SDK in scripts you write. Use `probe exec` only for code you can't edit,
or a launcher that only submits the job. Both open the run. Each command's
options are in `probe <command> --help`.

No Probe SDK for this language (Python has one): read `other-languages.md`, build a small client, run `probe client check`.

Before the first `import probe`, add `probe-research` to the Python that will run the script, the way the project adds packages
(`uv add 'probe-research>=0.886.0'`, `pip install 'probe-research>=0.886.0'`, its requirements file or image; no project
environment: `uv venv` with Python 3.10 or newer, then `uv pip install 'probe-research>=0.886.0'`). If the install is
refused, its error names the package that clashes: fix or report that, never drop the
`>=0.886.0` (an old Probe then installs with no warning). Check it with that same Python, from
the script's folder (`uv run python` where uv runs the script, `.venv/bin/python` after `uv venv`):
`python -c "from probe import init; import importlib.metadata as m; print(m.version('probe-research'))"` prints
0.886.0 or newer. Run the script with that Python too. Probe's installer gives the `probe` command its own
environment, so it never makes `import probe` work; `probe` and `probe-agent` on PyPI are other packages.

```python
import probe
probe.init(name="Lower sampling temperature", slug="lower-sampling-temp",
           description="DockQ sweep over sampling temperature", tags=["dockq"], config=args,
           intent="does a lower sampling temperature improve DockQ?", run_type="sft")
# slug: a few words saying what this run changes, written where the run is created (`probe exec --slug`
# when exec launches the script). A taken one becomes lower-sampling-temp-2, with a warning; `probe exec`
# refuses it before launching: run it again yourself with a slug that says what differs (or the -N it
# names), even if the person asked for the taken one, and tell them the slug it got.
# Probe files the run: with a Probe daemon beside you, in this chat's project; on a cluster, in
# PROBE_PROJECT. Name a project only when the researcher named one (project="<slug or id>"; a new
# slug, lowercase words joined by "-", creates it). When a Probe daemon runs beside you it sets this
# chat's project (`probe session home show` prints it); before it is set, the run opens at once and
# waits in this machine's outbox, training going on, until it is set. A `probe exec` that hands the job
# off (sbatch, `ray job submit`) can't wait there: it waits up to 90 s for the project, then refuses
# before launching (nothing started); launch it again once it is set. Another machine: launch with
# `probe exec` here (the run opens here), or start the script with PROBE_PROJECT from
# `probe session home show`. An older probe-research there refuses a run naming no project (its
# error names probe.FROM_ENV): upgrade it.
# Inline (this chat's Probe is `on (inline)`, no Probe daemon), you file the runs: the script still
# names no project and you set no PROBE_PROJECT; before its first run, `probe session home set
# <project>`: the researcher's project, or one that fits (`probe project list`); create one only
# when none fits.
# Name an experiment only when the researcher named one; a Probe daemon groups runs into experiments:
# probe.init(experiment="dockq-sweep", question="does a lower sampling temperature improve DockQ?")
# Work for a plan step: add stage="<key>" (probe plan show lists them).
probe.log({"loss": 0.42}, step=42)   # ambient: no handle to thread through call frames
probe.finish()
```

Always pass `run_type`: `sft` for supervised fine-tuning, `rl` for RL training or an agent eval, `general` for anything else. A run without it reads as Other: Probe never guesses.

## RENT GPUS LAST:

Rented GPUs bill every minute, busy or idle.

- Rent them only when the job can start at once.
- Set up and test on the cheapest compatible machine. Keep what it makes where the GPUs can reuse it.
- Keep them busy: download in parallel, start each job once its inputs land, and never make a job wait on one it doesn't need.
- Check the auto-stop works and is running before the job starts.
- Copy results off and check them, then release them.

Before an unattended order on a GPU marketplace (one that fills later, while nobody watches), get the most it
may cost and a cancel deadline from the researcher. Within 10 min, check the lease was allocated. A lease still
pending when you finish is a blocker: say so in your final message, never report it as progress.

## NAME THE RUN FOR A PERSON:

Pass `name`: 4 plain words at most saying what the run does ("Calibration run", "Base model, before training"), with
no numbers, model names or dates: the page shows those. Siblings differ in words ("Higher learning
rate"). It is kept as given. An RL trainer takes it where its `rl-frameworks.md` section says.
Pass `description` too: one line on what the run tests. Probe writes neither. Same for a project or experiment you create.

A sweep script that builds names keeps the same limit: only what differs between its runs, in words, never what
they share. "Decoder, high LR, half-hour", not "Fine-tune on narrator, lr 3e-4, 30 min, decoder only, seed 1".
No two runs share a name (SkyRL and verl file a reused one as a retry): runs that differ only by seed say so
("High LR, second seed").

Pass the run's whole config object as is (`args`, a Hydra `DictConfig` never resolved, a dataclass, a dict), not
picked keys, and no credentials. A trainer integration that records config needs none.

## KEEP CHECK RUNS OUT OF THE WAY:

A run that only checks the code works gets `hidden=True, email_alerts=False` in `probe.init` (or on
`probe exec`). It stays in Probe and you still get its alerts; it leaves the dashboard's run lists and emails
no one. When unsure, pass neither.
Change it later with `probe run set <run> --hidden` / `--no-hidden` / `--no-email-alerts` / `--email-alerts`;
mute only runs you started. `probe experiment set <experiment> --hidden` hides an experiment and its runs
from the lists; `--no-hidden` shows them again, except runs hidden on their own.

## PIN THE RUN'S KEY METRICS:

Pinned metrics are the charts a run's page shows first, one list per project per run type. Pass the names your
script logs for these, in this order, with `run_type` (`[kind:]key` each, at most 12; a key holding a colon is
`model:<key>`):

- `sft`: loss, grad norm, learning rate, eval loss
- `rl`: train reward, eval reward, entropy, error rate
- `general`: loss, eval loss, reward, kl

An RL run's train reward is the trainer's mean raw score per step, never a normalized, advantage or
KL-adjusted reward.

```python
run = probe.init(run_type="sft",
                 key_metrics=["train/loss", "train/grad_norm", "train/learning_rate", "eval/loss"])
```

It fills the project's list for that type unless a person saved one (theirs wins). Other languages:
`PUT /v1/runs/{run_ref}/key-metrics` (`other-languages.md`).

Give pinned charts plain titles of **four words or fewer**. Include the split or statistic when it matters.

```python
run.set_chart("eval/loss", title="Evaluation loss")
```

## FILES AND LOGS ARE CAPTURED FOR YOU:

When a run ends (`finish()`, a crash, exit, or a hard death: segfault, OOM killer, SIGTERM) the SDK saves, on any
machine:

- every file the run CREATED OR CHANGED in its working folder, as `outputs/<path>`; `.git`, `.venv`,
  `node_modules`, caches, credential-shaped names (`.env`, `*.pem`) and, in a home folder, every dot-entry are skipped
- everything it PRINTED from `import probe` to exit, C-level output too, as the run's Logs (first 2 MB + last
  8 MB). Under `probe exec` the child's output is teed the same way, and `probe exec torchrun` interleaves its
  local ranks in one log; other ranks keep their own. A notebook's output is not kept.

Read what a run printed with `probe run logs`; read it again for newer output.

A close uploads files up to 64 MB and spends at most 120 s inspecting them (`PROBE_CAPTURE_BUDGET_SEC`). With
big-file capture on for the team, files up to 5 GB go up in parts after the run ends; only their first 16 MB is
checked for credentials, so keep secrets out of the files a run writes. Any other file past a
limit becomes a pointer (path and size, no bytes), which lasts only on lasting storage (a network drive, a
Modal Volume, your machine). On a throwaway disk (container, pod, CI) it is lost, so write checkpoints there
to a bucket or mounted volume.

Probe hides text that looks like a key (a password field, a vendor's token) and tells the job which field and
rule, once. When it was not a key, launch again with `PROBE_KEEP_SECRETS="<why>"` in the job's environment, or
`probe.init(keep_secrets="<why>")`: that run's text is then stored exactly as sent, readable by the whole team, and
your reason is recorded. On a `probe` command it is `--keep-secrets "<why>"`. Never put the hidden text in the reason.
The switch never reaches a Harbor task's `env`, Miles' environment variables or ART's API key: those are always hidden.

Still call `probe.log_artifact` for:

| case | why |
|---|---|
| a file OUTSIDE the run's folder | capture only sees that folder |
| a name or kind you choose | captured files are named by path and never filed `checkpoint`; `log_artifact` files `.ckpt`/`.safetensors`/`.pt`/`.pth` as `checkpoint` |
| a checkpoint written straight to a bucket | `log_artifact(name, uri="s3://...")` records where it is |
| a row with no file (a name and meta) | `log_artifact(name, has_bytes=False, meta=...)`; a bare `log_artifact("latest.pt")` uploads the file of that name |

Runs that SHARE a folder at the same time (sweep workers, seeds) cannot tell whose files are whose: capture
skips them and warns. Give each its own: `probe.init(..., outputs=f"results/{seed}")` (`probe exec` too).

Opt out with `probe.init(capture_outputs=False)` or `PROBE_CAPTURE_OUTPUTS=0` (`probe exec` too). To keep some
paths out (datasets, checkpoints), list them in a `.probeignore` at the git toplevel (gitignore syntax) or
`PROBE_IGNORE`: it covers code, output and read capture. `PROBE_CAPTURE_LOG=0` drops the log and, with it,
capture after a hard death. Nothing survives a death that takes the whole container or job step (the program
as PID 1): write to lasting storage there.

On SIGTERM (preemption, `docker stop`, a deleted pod) the SDK spends up to `PROBE_SIGTERM_FLUSH_SECONDS` (20 s)
sending what is queued and closes the run `failed` (reason `terminated`, with `sender` naming who sent it, e.g. its
launcher `torchrun`; CLIs up to 0.838 wrote `preempted`). A SIGTERM alone never shows the cloud took the machine:
the run's interruption says `preempted` only with the cloud's notice on record. A `kill` from your own process on the
machine closes it `canceled` (reason `stopped`). A SIGTERM handler installed before `probe.init()` runs first.
`log()` queues to local disk; rows go out every `PROBE_SEND_INTERVAL_SEC` (5 s), so the page trails by that much.

## SEND A RUN'S DATA BEFORE `finish()`:
A job with a run token sends everything (metrics, images, samples, files) from its own run before `probe.finish()`,
never from a timer or script started later: once the run has finished and its outbox is sent, the token ends and
later sends are refused. An uploader started before `finish()` keeps the token open until it is done.

## COMMIT AND PUSH THE CODE BEFORE A RUN:

A run's code is recorded as the last pushed commit plus one diff of what differs from it. No file is copied: a folder
with no git stores no code, and the run says "code not tracked" until you fix it. The run is never stopped.

Where the job runs in a copy of the code with no git (a container image, an upload, an rsync), name the commit it was
copied from:

| where | how |
|---|---|
| the job's environment | `PROBE_GIT_REPO=URL PROBE_GIT_COMMIT=SHA` (`PROBE_GIT_PATH=FOLDER`: the copy is one folder of it) |
| the script | `probe.init(repo=URL, commit=SHA, path=FOLDER)` |
| the launch | `probe exec --name "<title>" --repo URL --commit SHA -- CMD`; `--git REPO` when the repository is on that machine |
| after it started | `probe snapshot RUN --repo URL --commit SHA`, several runs at once |

Have the launcher fill SHA with `git rev-parse HEAD`, after the push. Probe compares the files with that commit and
names any that differ. An address with a login in it is stored without it. Details from the environment that Probe
could not check keep the mark; a commit you name for that run is taken, marked "not checked", when its repository
cannot be read. A folder with a git of its own keeps its own commit, whatever is named.

A new or binary file over 1 MB, a text change over 1 MB and a file git ignores are named, not stored. To keep more out of the diff (data, earlier
outputs), list it in a `.probeignore` there (gitignore syntax; `!` re-includes).

A code or output file whose contents, name or path look like a key is held back whole and the rest uploads; the
run's warning and `probe run check RUN` name the file and its lines, never the value. Not a key:
`probe run allow-file RUN PATH --why "<why>"` uploads it and, once a code file is committed, pins its bytes in
`.probeallow` so later runs upload it too; `PROBE_KEEP_SECRETS="<why>"` on the job uploads every held file of the
run, except code in a key folder (`secrets/`, `.ssh/`): only `allow-file` sends that. Tell the person. A real key: move it to an environment variable or a gitignored file, and tell the person to rotate it;
`probe run allow-file RUN PATH --skip` leaves the held file out for good (also when its bytes are gone).
Never rename, reword or `.probeignore` code to get past the check.

## THE ONE RULE:

**A process that emits telemetry must itself be configured to emit it.** A parent's config never reaches a
child, and neither does `probe.init()`'s ambient binding.

```
launcher process          config lives here
  └── trainer subprocess         ...but not here
        └── Ray driver                 ...nor here
              └── Ray actor  <-- logs the metrics, knows nothing
```

A flag set on `args` in the Ray driver ARRIVES in the actors (`args` pickles) while the registry entry does
not: every check passes, nothing initialises.

### FIXES, IN ORDER:
1. Configure inside the emitting process: the actor's `__init__`, or Ray's `worker_process_setup_hook`
2. Pass config through what crosses the boundary: `runtime_env["env_vars"]`; Ray workers do NOT inherit the submitter's environment
3. Assert it landed where it is READ, not where you set it
4. `import probe` needs `probe-research` in THAT process's environment too (WHAT MUST REACH THE JOB, below)

The RL launchers (below) do 1 and 2 for you. 3 stays yours: check the capture on a short run.

## SWITCHING OFF W&B:

A script that logs to W&B (`import wandb`) moving to Probe: follow `instrument-code/from-wandb.md` (beside this
file): the order (both for one run, check parity, then remove W&B) and the call map.

## RL TRAINERS AND HARBOR:

Each records the trainer's metrics and every attempt (rollout, trajectory) as a SAMPLE: task, scenario, reward, the
weights that made it, the step that trained on it, the data pass (epoch) it was drawn in when the trainer tracks one
(not Harbor; ART: only via `art.utils.iterate_dataset`), and its result. Pass/fail is never guessed: send each
rollout's own check as `passed` (verl's boolean `acc` and Harbor's test counts already do), or set the run's pass
mark, the reward a rollout passes at, with `PROBE_PASS_MARK=<mark>` in the job's environment: 1.0 only when the
grader's success is 1, else the task's own threshold or the researcher's. With neither, rollouts have no pass/fail.
Before launching, read your framework's section of `instrument-code/rl-frameworks.md` (beside this file).

| framework | the door |
|---|---|
| Miles (upstream and the July fork) | `python -m probe.connectors.miles.launch train_async.py ...` + `--custom-rollout-log-function-path probe.connectors.miles.log_samples` |
| ART | `probe.integrations.art.track(model)`, `WANDB_API_KEY` unset |
| SkyRL | `trainer.override_entrypoint=probe.integrations.skyrl.entrypoint` on `skyrl.train.entrypoints.main_base` |
| verl | `python -m probe.integrations.verl.launch -- python3 -m verl.trainer.main_ppo ...` |
| TRL | `report_to="probe"` + `probe.integrations.trl.track(trainer)` |
| Harbor | `harbor run ... --plugin probe --pk run=RUN --pk step=N` (`probe-research[cli,harbor]`) |

A per-sample number of an RL attempt belongs to its sample, never a labeled metric point. A custom loop that
records rollouts with `run.samples` is marked `rl` on its own. Prove the capture on a two-step run:
`probe samples capture` says yes, or no with reasons, and failed samples carry why (`rl-frameworks.md`, CHECK
THE CAPTURE). While it trains, `probe episodes live` shows running, slow, hung or failing rollouts; cancel or
retry one where its framework allows (`rl-frameworks.md`, LIVE; no adapter: LIVE IN YOUR OWN HARNESS).

## WHAT MUST REACH THE JOB:

Three things, none of which travel on their own: the PACKAGE, the run id + epoch, and a TOKEN. `probe exec
--job-token` exports `PROBE_RUN_ID`, `PROBE_RUN_EPOCH` and a `PROBE_TOKEN` that records that one run only into its
child (a hand-off always gets one), but that export dies at the machine boundary:

| Launcher | id + epoch + token | the package |
|---|---|---|
| Modal | `secrets=[modal.Secret.from_local_environ(["PROBE_RUN_ID", "PROBE_RUN_EPOCH", "PROBE_TOKEN"])]` (never a literal: the snapshot uploads this script) | `modal.Image.debian_slim().pip_install("probe-research>=0.886.0")` |
| Ray | `probe exec --name "<title>" -- ray job submit ... -- python train.py` writes all three into the job's `runtime_env` (merged into `--runtime-env-json` / `--runtime-env`; only ever a run's own token: Ray's dashboard shows it). `submit_job` from Python: `runtime_env=probe.ray.job_runtime_env({...})` under `probe exec --detached-launcher`. In the driver, `ray.init()` before `probe.init()` (Ray's SIGTERM handler replaces Probe's otherwise) | `runtime_env={"pip": ["probe-research>=0.886.0"]}` |
| Slurm | `sbatch --export=ALL,PROBE_TOKEN,PROBE_RUN_ID=...,PROBE_RUN_EPOCH=...` | the venv the job activates |
| SkyPilot | `probe exec --name "<title>"` around `sky jobs launch ...` (or `sky launch`, `sky exec`) adds all three; a plain `sky jobs launch --env PROBE_PROJECT=<slug>` gets them from the team's Probe policy | `setup: pip install 'probe-research>=0.886.0'` |
| Docker / k8s | k8s, from the Python launcher: `env=[{"name": k, "value": v} for k, v in probe.job_env().items()]` on the container (KUBERNETES, below); Docker: `-e PROBE_TOKEN -e PROBE_RUN_ID -e PROBE_RUN_EPOCH` | the image |
| SSH host | connected by `probe compute connect --accept-env`: `probe exec --name "<title>" --job-token -- ssh <host> <cmd>` (ssh carries all three, the token as `PROBE_RUN_TOKEN`); otherwise pass the three on the remote command's stdin, never its command line (`ps` shows it) | the host's venv |

SKYPILOT: `PROBE_PROJECT` names a project or experiment that already exists in this team, by slug or id; a name
it can't find still launches the job, unrecorded. A `PROBE_RUN_ID` from `probe exec` wins over it. Each task of a
pipeline gets its own run. `sky exec` skips `setup`: run it on a cluster whose `sky launch` already installed the
package. A multi-node task's nodes share one run, each writing as its node rank. Check the link: the job log's
first line says `probe: this job records to Probe run <id>`, or why not (`sky jobs logs <id>`; `sky logs
<cluster>` after `sky launch`).

KUBERNETES, SLURM BY API, YOUR OWN LAUNCHER: call `probe.job_env()` in the launcher before it submits (the Python that
runs the launcher needs `probe-research>=0.985.0`, first to have it; the job's image, `>=0.886.0`). Start the launcher with
`probe exec --name "<title>" --detached-launcher -- python launch.py`: it returns the run and its token, and every pod of the job joins
that run. When the job's spec brings its own `PROBE_TOKEN` from a Secret (the only way outside `probe exec`, or when you
are signed in with an SDK key), call `probe.job_env(has_own_token=True)`: outside `probe exec` it returns the project, and each
pod opens its own run. A `TypeError` on `has_own_token` means the launcher's SDK is older than it: update `probe-research`
there, or call plain `probe.job_env()`, which on that SDK returns the same. It never returns an SDK key. With no project it
raises before anything is submitted, and so it does with no token (an older SDK submits anyway, outside `probe exec` without a
word: check that the job's spec sets `PROBE_TOKEN`): fix that (`PROBE_PROJECT` sets the project), never catch it.

A process you start on this machine outside `probe exec` (tmux, nohup, a remote controller) and that opens runs can
lose which chat it belongs to, and then a run naming no project is refused. Run `eval "$(probe session env)"` in your
shell first: it exports `PROBE_AGENT_SESSION`. With no session it exports nothing and still returns 0: read the reason
it prints. In tmux, start a server of your own, `tmux -L <new name> new-session ...`: one already up keeps the chat it
was started from, and its runs go there.

With them set, `probe.init(config=args)` joins the launcher's run. The token alone joins a run nobody attached
yet; a retry of a run that already ran (a requeue after a crash) reopens it only with `PROBE_RUN_ID` beside the
token, and its line says `probe: reopened run <slug> (crashed ... ago) as a new attempt`. A `project` /
`experiment` naming that run's own home (or `probe.FROM_ENV`) is accepted; a different one raises; a different
`slug` and `question` are ignored with a warning; `name` applies on the run's first attempt only, unless the run's
name is kept (`probe exec --name`, when it opens the run, keeps it: the only door for an RL adapter's run). If the launcher only submitted the job, `probe exec` opened the run
AWAITING ATTACH and this call takes ownership.

THE TEAM'S OWN LAUNCHER: when jobs start through a team tool (a submit command, a queue, a shared entrypoint or
image), wire Probe into that shared code and commit it to the team's repo; your own job's files record only
your jobs. The launcher wraps each submit in `probe exec` as a detached launcher, naming the run (`--name`, required for a new one) and the project (a
teammate's shell has no session project), and forwards all three (`PROBE_TOKEN`, `PROBE_RUN_ID`,
`PROBE_RUN_EPOCH`) from that submit's `probe exec --job-token` into that one job's spec. Never keep a run's token in
a shared secret, an env file or a profile: the next job would write into that old run. A job whose runs share one question also names its experiment,
taken from that submit (never fixed in the launcher) and already existing (`probe exec` never creates one); an experiment named only in the script never
applies. One run per job: ranks of one job share it; an array or several seeds need one each. The launcher
first runs `probe whoami`; where that fails it submits the plain way with `PROBE_MODE=disabled` and says so in
one line. If `probe exec` itself fails, show the error and never resubmit: the job may be queued. Prove the launcher
with one short CPU job before any GPU job: its run must appear.

The credential is `PROBE_TOKEN` (plus `PROBE_BASE_URL` off the default server); there is NO `PROBE_API_KEY`.
Give the job the run's own token from `probe exec --job-token`. It lives while the run is alive (30 days after its
last beat, at most 365 days); a job back after that gets a fresh one from `probe run resume <run> --checkpoint none --print`. Never copy your Probe login (`config.json`) to another machine or a secret: every job would write as
the researcher. Only a job that opens runs of its own (a sweep controller, an array, a queue nobody is signed in
to) needs an SDK key: `probe token create --name <job> --project <slug> --ttl <job length + margin>`, which the
researcher runs in their own terminal and keeps in the platform's secret store with the `PROBE_PROJECT` and
`PROBE_BASE_URL` lines it prints; the job's run starts with `probe.init()` naming no project, so it reads
`PROBE_PROJECT`. It writes to that project only, reads what its maker reads, and lives 90d
unless told (at most 365d). The experiment must already exist: an SDK key cannot create one. Under an SDK key `probe exec` hands the
job that key. Expired mid-job? `probe token extend <id> --ttl 30d` revives the same key, and the metrics queued
under it send (if the job already ended, you or the researcher run `probe outbox retry --all --run <its run>` on its machine; the Probe daemon can't). Recording from the launcher after the job ends loses its curves, logs and data reads: say so
before offering it.

KUBERNETES OUTBOX: writes not sent yet wait in the outbox, on the pod's own disk. Leave `PROBE_OUTBOX_DIR` unset (with
the home on NFS, Probe picks the pod's own disk by itself), or point it at an `emptyDir` volume: every cluster has one, and
it survives a container restart. `finish()` waits up to 30 min for delivery there; SIGTERM (the pod is deleted) leaves 20 s
in all: for more, raise `PROBE_SIGTERM_FLUSH_SECONDS`, and `terminationGracePeriodSeconds` above it. A shell as the
container's command keeps SIGTERM to itself: start the script with `exec python ...`. What is still unsent then goes up as one
file (at most about 5 GB) that Probe delivers after the pod is gone, if Probe can be reached in time. It never goes for a team on
the Enterprise plan, after `finish(wait=False)`, or when SIGTERM comes while `finish()` already waits. Then, and on a SIGKILL, an
out-of-memory kill or a lost node, what is unsent is lost with the pod. When that may not happen, put `PROBE_OUTBOX_DIR` on a
ReadWriteOnce block volume (EBS, PD), one for each pod. Send what is left on it from a pod that mounts it, with the job's
`PROBE_OUTBOX_DIR` and `PROBE_TOKEN`: `probe outbox drain --all --run <its run>` (without `--all` it skips the queue each rank
of a torchrun or Slurm job has there, and still exits 0); exit 2 means something is left, and says why.
Before deleting a pod's outbox, wait until `probe outbox status` exits 0 and its `waiting` is 0 (a run waiting for its
chat's project also exits 0); `after_finish` there is only what printed after the run finished, never a reason to wait.
`PROBE_MODE=offline` sends nothing at the end: its outbox must outlive the pod too. `probe outbox drain` and `status` do not count
it: send it with `probe sync` under the same `PROBE_OUTBOX_DIR` (exit 0: all of it arrived) before you delete the outbox.
Never put `PROBE_OUTBOX_DIR` on a shared filesystem (NFS, EFS, CephFS, any ReadWriteMany volume): every `log()` takes a
file lock there, a network round trip that can wait on other pods; a training process warns once. `log()` waits at most
`PROBE_OUTBOX_LOCK_TIMEOUT_SEC` (default 10). A busy lock keeps the write; a file server that stopped answering drops
it, with a warning. Keep your own durable results on the shared disk.

Without the EPOCH a stale process holding an old run id attaches to a row a newer attempt reopened. Several
ranks on one id is fine: the first reopens, the rest join.

## WHICH RUN ARE YOU WRITING TO:

PyTorch Lightning: `Trainer(logger=ProbeLogger(experiment=..., name=...))` from `probe.integrations.lightning`
(`probe-research[lightning]`). Hugging Face: `import probe.integrations.huggingface`, then
`TrainingArguments(report_to="probe")`, or `callbacks=[ProbeCallback(experiment=..., name=...)]` to choose the
run (`probe-research[huggingface]`; one or the other). Both adopt a run `probe.init()` opened, log from rank 0
only, open one run per Trainer, and never finish it mid-script (exit or `probe.finish()` does).

Both record each checkpoint's LOCATION; one on a throwaway disk warns. To store the files pass
`checkpoints="upload"` (`ProbeCallback` / `ProbeLogger`) or set `PROBE_CHECKPOINTS=upload` with
`report_to="probe"` (rank 0's view: shards on other nodes' disks are not gathered). Get one back with
`probe artifact download` (a run's best or latest checkpoint) or `client.checkpoint(run_id, "best")`,
`client.download_checkpoint(row, dir)`.

Ray Tune: one run per trial, opened inside the trainable. A function trainable's run closes itself `completed`.
A `tune.Trainable` class must call `probe.finish()` in `cleanup()`: Tune SIGKILLs 200 ms after its SIGTERM,
too soon for the exit hook, and the run stays `running` or reads `failed`.

A trainer integration (Miles, ART, SkyRL, verl, TRL, Harbor, Ray) may open its OWN run and ignore the id you
supply. Steer it with the knobs it reads (`PROBE_PROJECT`, experiment, run name, external id), then check where
it wrote:

- each RL adapter keys its run so a relaunch finds it (`rl-frameworks.md` names each key); every Ray worker's
  runtime env carries the `PROBE_RUN_ID` it joined
- a default project name in a run spec quietly collects runs (Miles: `miles`)
- an empty run proves where you looked, not what happened

## METRIC OR SPAN:

| Your work | Use |
|---|---|
| a flat loop repeating phases | metrics, one series per phase |
| nested work of varying structure (trial -> agent turns -> verifier) | spans |
| one value per step | `probe.log({...}, step=i)` |
| one final number (test accuracy) | `probe.log({"test/acc": acc})` once: a single number, not a chart |
| a value per sample | LABELS, never dimensions (per-sample ids shatter a series into one-point tiles). Labeled points NEVER plot, so the curve needs a second, unlabeled key |
| an RL attempt and its numbers | a SAMPLE: the trainer's adapter, or `run.samples.log` (RL TRAINERS AND HARBOR) |

## GRADES:

An eval of ONE run (its checkpoint scored, its outputs graded later) goes on THAT run at the checkpoint's step,
never a new run: new rollouts as eval samples (Harbor: `rl-frameworks.md`, HARBOR), a grade as a derived
metric. Only a base model (no Probe run trained it) or a comparison across runs (below) gets its own run.
Derived keeps the grader on record and works on a finished run. The grading script logs on the graded run's id
(not `probe.init()`, which opens a new run):

    with probe.Client() as client:
        run = probe.Run(client, client.get_run(RUN_ID))
        run.log_derived({"grade/<rubric>/<key>": value}, step=N, producer="grade.py")

From a shell: `probe log RUN grade/<rubric>/<key>=<value> --derived --producer <grader> --step N`.

`N` is the graded checkpoint's step (0 for a job with no steps). Work that reads several runs' results (a
comparison, a leaderboard) is its own run, linked to each by a `derived_from` edge (`probe edge add`).

## SPANS:

`spans: 0` on a training run is usually correct.

Spans have no heartbeat. In the two-call form (`run.span(...)`, then a second call with `id=`), one opened
before the work leaks on every raise: record it AFTER, with real timestamps. `with probe.span(...)` closes on
every path (`failed` when an exception escapes).

`span_type="rollout"` marks one attempt: the run's RL tabs count it. Pass a real `name=` and rich `attributes`.

Per-task eval results are one rollout span per task, its scores in `attributes`, its output files linked to it.
From a shell, `probe span add` prints the span id; attach each output to it with `probe artifact add`.

```python
with probe.span("rollout", name=task.id, external_key=task.id) as span:
    out = solve(task)
    span.attributes.update(score=out.score, unfinished_reason=out.reason)
    probe.log_artifact(f"eval/{task.id}/output.png", path=out.image, span_id=span)
```

A run that writes its results to files attaches them too (`probe.log_artifact`, never secrets), so a pane
(`write-pane`) can show what built-in charts and tables can't.

## NAME WHAT A CRASH WAS PROCESSING:

Wrap each batch or sample so a crash email names what it died on. It sends nothing and changes no metric:

```python
for epoch in range(epochs):
    for i, batch in enumerate(loader):
        with probe.context(batch_id=i, epoch=epoch):   # or sample_id= / task_id=
            train_step(batch)
```

Keys: `batch_id`, `sample_id`, `task_id`, `prompt_id`, `epoch`, `split`, `phase` (ints or strings) and `step`
(non-negative int); others are dropped. Never `yield` inside the block. Never `run.unit(labels=/coords=)` for
this: it stamps every `log()` inside and the curve stops plotting.

## DECLARE WHERE A METRIC MUST STAY (OPTIONAL):

Only for a range you are SURE of, declared after `probe.init()` and before the loop; the run's creator is emailed
the first time a value leaves it. A wrong range emails someone about a healthy run; NaN and inf are reported
anyway.

```python
probe.expect({"val/acc": (0.5, 1.0), "train/loss": (None, 20)})  # None = open end
```

For a run already going: `probe run expect`.

## HARBOR TRIALS - THE FILE DOOR:

Harbor writes each trial to a directory (`result.json`, `agent/trajectory.json`, verifier logs). Probe captures
it into the run, keyed to the training step; no code in the agent. A whole Harbor job is samples, one per
attempt: `harbor run ... --plugin probe` as it runs, or `probe trial add` on the job folder after
(`rl-frameworks.md`, HARBOR). `probe trial add` on one trial folder records a rollout span, reward metric, files
and manifest at the step you give; a recognised trajectory (ATIF v1.x) expands into turn and tool_call spans,
an unknown one is stored raw and `probe trial expand` expands it later.

With Miles, the trainer writes one export descriptor per trial and nothing uploads until something consumes it
(key it by the attempt's `TrialResult.id`: `rl-frameworks.md`, MILES). `probe trial stage` copies and checksums
a trial to a durable volume (no network; name the files it must hold with `--expect`, so an unfinished trial is
refused); `probe trial export` consumes one descriptor; `probe trial drain`
retries every unfinished one under a root (`--run "$PROBE_RUN_ID"` binds descriptors written before the run existed); `probe trial watch` keeps exporting as trials land (run it somewhere
that outlives the job); `probe trial reconcile` republishes the completeness manifest. A retry updates the same
rollout.

## DO NOT DUPLICATE, DO NOT BLOCK:

Capture what the trainer's integration CANNOT know: your reward function, scoring sandbox, dataset transform.
Re-emitting its timings, throughput, loss or config adds latency and two sources of truth.

- Never call HTTP synchronously inside a coroutine: it serialises every sample and timeouts overshoot. Use
  `asyncio.to_thread` or a queue
- `probe.log` dates each point at call time; pass `wall_clock=` only for an earlier event
- Prefer the SDK's on-disk queue to per-event network calls
- Cache handles per process, but cache only SUCCESS: a cached miss disables capture for the worker's life

## WHERE THE QUEUE LIVES:

Every recording process queues in its machine's outbox (`~/.local/state/probe/outbox`, or `PROBE_OUTBOX_DIR`),
never in `cwd`: Ray DELETES a job's `cwd`. A detached worker sends it, so a killed actor's rows still go. A queue
of your own follows the same rules: not under `cwd`, on a disk that outlives the job, drained at the end.

## VERIFY AT THE DESTINATION:

The exit code says the process ended, not what was stored.

A `probe:` warning never stops the job: it names what Probe did not record (or the argument it ignored) and goes on.
Fix what it names (sign in, then `probe sync` for a run kept on disk); `probe run get <run> --fields losses` counts
what the run lost. Only these stop `probe.init()`, before training starts: no key or a refused key, a key with no
access to where the run goes, no project named or one that does not exist, a too-old client, or nowhere to save the
run (Probe refused or unreachable, and the disk cannot be written).

```python
run = client.get_run(run_id)
assert run["counts"]["metrics"] > 0
assert len(client.run_series(run_id)) < 50   # else: a wall of one-point tiles
# on a box you are about to destroy, a file:// pointer resolves nowhere afterwards:
assert all(not a["uri"].startswith("file://") for a in client.list_run_artifacts(run_id))
```

Series count near point count means something high-cardinality became a dimension: fix it before spending more
compute. Print which outcome occurred: drained, written but unpublished, nothing written. An RL run: `probe samples capture` says yes, and `probe samples stats` per step matches the trainer's own
mean reward (`rl-frameworks.md`, CHECK THE CAPTURE). A file recorded by reference on a box you will destroy
resolves nowhere; code is always uploaded.

## WHAT THE RUN READ:

`probe.init()` (and `probe exec` for a Python child) records every file the run opens for reading (path +
sha256); the server links each to the run that WROTE those bytes. Its edges:

- It sees `open`, `pathlib`, numpy, pandas, `torch.load`, PIL, pickle, `pyarrow.parquet`, `pyarrow.memory_map`,
  `h5py`, `safetensors`; NOT other C readers (`pyarrow.dataset`, feather, sqlite). For those:
  `run.use_dataset("dataset:NAME@V")` or `run.use_checkpoint("checkpoint:RUN@best")`; for an artifact, a
  `consumes` edge from the run (`probe edge add`)
- `Client.run(...)` handles record only with `capture_reads=True`
- Opt out: `probe.init(capture_reads=False)` or `PROBE_CAPTURE_READS=0`. Written files are recorded too; off
  alone with `capture_outputs=False` or `PROBE_CAPTURE_WRITES=0`
- A read is evidence, not a link. A wrong link: `probe edge remove`, then `run.use_dataset` / `run.use_checkpoint`
- Where the Probe daemon records, `probe edge`, `dataset use` and `checkpoint use` are refused: send the link or
  fix to its writer: `probe ask --writer`

A config that names the run's inputs (dataset, model, checkpoint or eval refs, bucket paths): name those lines
ONCE as `config_inputs`, path to role (`{"inputs.datasets.*": "train", "inputs.model": "init"}`; `*` is any key
at one level; roles train, validation, test, eval, init, tokenizer, other), and pass the file as `config_file`.
Both go in the team's launcher when it has one (`probe exec` takes them, `--help`; or set `PROBE_CONFIG_FILE` and
`PROBE_CONFIG_INPUTS`, a JSON map, and forward them to the job like `PROBE_RUN_ID`, for its `probe.init`), else
in `probe.init`. Never an output (result, summary, archive paths). On the first run, `probe run config RUN` lists
each linked input; a line that did not link is under `unresolved_inputs`, with why (`no_match`: the path named
nothing), and `probe run check` flags it.

## RELAUNCHING A RUN:

Reusing an `external_id` conflicts with the incumbent; `on_conflict` says what the relaunch MEANS:

| Intent | Use | What it does |
|---|---|---|
| continue past a crash | `"auto"` (default) | resumes a dead incumbent in place; steps at or below the resume point refused. A `completed` one is never appended to: the relaunch resumes its newest retry (`<key>-rN`) if that one died, else opens the next as a retry, with a warning |
| restart from an EARLIER checkpoint, tail discarded | `on_conflict=probe.Rewind(step=400_000)` (`probe run start` can rewind too) | hides the record from that step on, so the relaunch REWRITES it; the only policy that reopens a `completed` run (except a run the queue ended `completed` before the job attached: its late attach reopens it; and `probe run resume --checkpoint none`, below) |
| keep BOTH curves | `client.fork_run(source, step=400_000)` or `probe run fork <run> --step 400000 --name "<title>"` | a NEW run from that checkpoint; the source is untouched |
| repeat from scratch | `"supersede"` | a fresh `external_id-rN` row; the incumbent is tagged `superseded` |

To restart from a checkpoint with new settings in one step: `probe run resume` (or print its exports for
sbatch). The script loads `run.resume_checkpoint` (HF `resume_from_checkpoint=`, Lightning `ckpt_path=`); the HF
and Lightning integrations apply the new values after the load, a plain script applies `run.resume_overrides`
itself and calls `run.confirm_resume_overrides()`.

A job you may relaunch gets a key: `probe exec --name "<title>" --external-id <key>` (the same key again resumes a failed,
canceled or crashed incumbent in place, and after a `completed` one opens `<key>-r2`). A `--slug` never does
this: no slug is reusable while its old run exists, in any state.

To continue one run by id with no checkpoint (a resubmitted Slurm job): `probe run resume <run> --checkpoint none
--print > job.env` (chmod 600: it holds the run's token), then source it in the
job. Its `probe.init()` joins the same run; stderr names the last step, so log from the next one. Nothing is
hidden, on a `completed` run too (an older Probe server refuses that one and prints the `--rewind-to` command to run
instead). `--rewind-to STEP` hides every step-indexed record from STEP on, an undoable edit. For exact state, resume from a checkpoint
(`--checkpoint latest|best|STEP`).

`Rewind` needs a server that declares it; the SDK refuses loudly on an older one. Never work around that by
deleting and re-uploading the run: upgrade, or fork.

Logging a run that already happened keeps its real times (ISO 8601 with an offset): `probe run start` and
`probe run end` take them, or `client.run(..., started_at=...)` then `run.set_status("completed", ended_at=...)`.

## TAKE COMMANDS WHILE IT RUNS:

Register what the script can be asked; `probe run send` asks it, and the handler runs at the next `run.log()`:

```python
from enum import StrEnum
from probe import CommandKind

run.on(CommandKind.CHECKPOINT, lambda: save_checkpoint())        # return the artifact id
run.on(CommandKind.CONFIG, lambda values: set_lr(values["lr"]))  # then recorded on run.config
run.on(CommandKind.STOP, lambda: trainer.request_stop())         # graceful; a forced stop signals the process
run.on(CommandKind.PAUSE)  # no handler: run.log() holds while paused, until resume or stop (log once per step)

class TrainerCommand(StrEnum):
    EVAL_NOW = "eval_now"

run.on(TrainerCommand.EVAL_NOW, lambda payload: evaluate(**payload))  # payload: the JSON args sent with it
```

A kind is an enum member, never a string. An unregistered ask is refused at once; `probe run commands` lists what
it accepts and what was asked. The HF Trainer callback handles checkpoint, config (`lr`), stop and pause (verl,
SkyRL, ART and Harbor pause too); with Lightning add `ProbeCommands()` (`probe.integrations.lightning_commands`)
beside `ProbeLogger`. A plain script on several processes calls `probe.commands.sync()` on every rank at the
same point (every N steps), or its asks are refused.
