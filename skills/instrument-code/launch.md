# Jobs on another machine, and the team's job tool

## What the job needs

Nothing reaches the job by itself. Give it three things:

- **The package:** `probe-research>=0.990.0`, where the job runs.
- **The run:** `PROBE_RUN_ID` and `PROBE_RUN_EPOCH`. Send both: without the epoch, an old process can write into a newer attempt.
- **The run's key:** `PROBE_TOKEN`. It writes to that run only. There is no `PROBE_API_KEY`. Not on Probe's own server? Add `PROBE_BASE_URL` to every list below, and `PROBE_CA_BUNDLE` when `probe exec` or `probe.job_env()` sets it (your company's certificates, not a path).

`probe exec --name 'TITLE' --job-token -- CMD` opens the run and sets all three for CMD, on this machine only. Pass them on:

| Job runs on | The run and its key | The package |
|---|---|---|
| Modal | `secrets=[modal.Secret.from_local_environ(["PROBE_RUN_ID", "PROBE_RUN_EPOCH", "PROBE_TOKEN"])]`. Never write the values in the script: it gets uploaded | `modal.Image.debian_slim().pip_install("probe-research>=0.990.0")` |
| Ray | `probe exec --name 'TITLE' -- ray job submit ... -- python train.py` passes them, beside your own `--runtime-env-json` or `--runtime-env`. For `submit_job` in Python: `runtime_env=probe.ray.job_runtime_env({...})`, started with `probe exec --name 'TITLE' --detached-launcher -- python launch.py` | `runtime_env={"pip": ["probe-research>=0.990.0"]}` |
| Slurm | `probe exec --name 'TITLE' -- sbatch job.sh` passes them. Your job sets `--export`? Make it `--export=ALL,PROBE_TOKEN,PROBE_RUN_ID,PROBE_RUN_EPOCH` | The environment the job activates |
| SkyPilot | `probe exec --name 'TITLE' -- sky jobs launch ...` (or `sky launch`, `sky exec`) passes them | `setup: pip install 'probe-research>=0.990.0'` |
| Kubernetes | In your Python launcher: `env=[{"name": k, "value": v} for k, v in probe.job_env().items()]` | The image |
| Docker | `-e PROBE_TOKEN -e PROBE_RUN_ID -e PROBE_RUN_EPOCH` | The image |
| SSH, host added with `probe compute connect --accept-env` | `probe exec --name 'TITLE' --job-token -- ssh HOST CMD` passes them | The host's environment |
| SSH, any other host | Send the three on the remote command's stdin. Never on its command line: others can see it | The host's environment |

Only ever put a run's own key in a Ray job: Ray's dashboard shows it.

## Where the run goes

- **A Probe daemon runs beside you:** in this chat's project. The daemon sets it; `probe session project show` prints it. Name none yourself.
- **No project set yet:** the run opens and waits on this machine. Training goes on.
- **`probe exec` that hands the job to a queue** (`sbatch`, `ray job submit`): it waits up to 90 s for the project, then refuses. Nothing started. Run it again once the project is set.
- **On another machine:** start the job with `probe exec` here, or set `PROBE_PROJECT` to what `probe session project show` prints.
- **The chat is `inline`:** the script still names no project, and you set no `PROBE_PROJECT`. Follow `track-work` to set the project before launch.
- **The researcher named a project:** `project="SLUG"`. A new slug (lowercase words joined by `-`) creates it.
- **The researcher named an experiment:** `probe.init(experiment="SLUG", question="WHAT IT TESTS")`.
- **The job refuses a run with no project** and names `probe.FROM_ENV`: its Probe is old. Upgrade it there.

## What `probe.init()` does in the job

- `probe.init(config=args)` joins the run the launcher opened.
- Several processes can join the same run.
- A restarted job rejoins its run by `PROBE_RUN_ID`. After a Python error, only on Kubernetes or Slurm. Elsewhere, add `--external-id`.
- Another `project` or `experiment` than the run's own is an error (`probe.FROM_ENV` is fine). Another `slug` or `question` is ignored, with a warning.
- A job that starts late still gets its run, even if the queue already ended that run as `completed`.
- `name` counts on the first attempt only. A name from `probe exec --name` stays: use it and `--description` for RL trainer runs.

## The process that logs must be set up itself

A program does not pass its settings to the programs it starts. With Ray, the launcher starts a driver, and the driver starts workers that do the logging.

1. Set Probe up inside the process that logs: a worker's `__init__`, or Ray's `worker_process_setup_hook`.
2. Pass settings through what does reach it: `runtime_env["env_vars"]`. Ray workers don't get your shell's variables.
3. Check the setting where it is read, not where you set it. A flag on `args` can arrive while the code it turns on does not.
4. That process needs `probe-research` installed too.

In a Ray driver, call `ray.init()` before `probe.init()`. The launchers in `rl-frameworks.md` do 1 and 2 for you.

## SkyPilot

- Without `probe exec`: `sky jobs launch --env PROBE_PROJECT=SLUG ...` gets a run from the team's Probe policy. The project or experiment must exist: with a name Probe can't find, the job runs and records nothing. `PROBE_RUN_ID` from `probe exec` wins over it.
- `sky exec` skips `setup`. Use it only where `sky launch` already installed the package.
- Each task of a pipeline gets its own run. The nodes of one task share a run.
- Check: the job log's first line says `probe: this job records to Probe run ID`, or why not. Read it with `sky jobs logs ID`, or `sky logs CLUSTER` after `sky launch`.

## Kubernetes, Slurm by API, or your own launcher

- Call `probe.job_env()` in the launcher before it submits. The launcher needs `probe-research>=0.985.0`. Older? Upgrade its own environment, not the job's. It hands out no SDK key or sign-in.
- Start the launcher with `probe exec --name 'TITLE' --detached-launcher -- python launch.py`. The job gets the run and its key, and all its pods join that run.
- The job brings its own `PROBE_TOKEN` from a Secret? Call `probe.job_env(has_own_token=True)`. It is the only way when you are not under `probe exec`, or signed in with an SDK key. Outside `probe exec` it gives the project only, and each pod opens its own run.
- `TypeError` on `has_own_token`: the launcher's Probe is older. Upgrade it, or call plain `probe.job_env()`: the same thing there.
- With no project or key it fails before submitting. Fix that (`PROBE_PROJECT` sets the project); never catch the error. An older Probe submits without a key and may not say so: check that the job's settings have `PROBE_TOKEN`.

## The team's own job tool

When jobs start through a team tool (a submit command, a queue, a shared start script or image), put Probe in that tool and, if you may, commit it. Then every job records.

- Around each submit: `probe exec --name 'TITLE' --project SLUG --detached-launcher -- SUBMIT`. Always give both: a new run needs a name, and a teammate's shell has no project.
- Put that submit's `PROBE_TOKEN`, `PROBE_RUN_ID` and `PROBE_RUN_EPOCH` in that one job's settings. Never in a shared secret, file or profile: the next job would write into the old run.
- Runs that share a question: add `--experiment SLUG`, taken from that submit, never fixed in the tool. It must exist already. Naming it only in the script does nothing.
- One run per job. Processes of one job share it. An array, or several seeds, need one run each.
- First run `probe whoami`. If it fails, submit the plain way with `PROBE_MODE=disabled` and say so in one line.
- If `probe exec` fails, show the error. Never submit again: the job may already be queued.
- A config file names the job's data or model? Record them too: `files.md`.
- Test it with one short CPU job before any GPU job. Its run must show up.

## Keys

- Use the run's own key, from `probe exec --job-token` (a command that submits and returns, like `sbatch`, gets one without asking). It works until 30 days after the run's last sign of life, at most 365 days. A job that comes back later gets a new one: `probe run resume RUN --checkpoint none --print`.
- That key stops working once the run is finished and everything is sent. Send files and numbers before `probe.finish()`, never from a timer or a script started later. An upload started before `finish()` may complete.
- Never copy your Probe sign-in (`config.json`) to another machine or a secret. Every job would record as the researcher.
- Only a job that opens runs of its own (a sweep controller, an array, a queue nobody is signed in to) needs an SDK key. The researcher runs this in their own terminal: `probe token create --name JOB --project SLUG --ttl 30d` (the job's length plus room).
  - Keep the key in the platform's secret store, with every other line it prints.
  - The job calls `probe.init()` with no project.
  - The key writes to that project only and reads what the researcher can. It lasts 90 days by default, at most 365. It can't create experiments.
  - `probe exec` under an SDK key gives the job that same key.
- SDK key ran out mid-job? `probe token extend ID --ttl 30d` brings it back and queued numbers go out. If the job already ended, you or the researcher run `probe outbox retry --all --run RUN` on its machine. The Probe daemon can't.
- Recording from the launcher after the job ends loses its curves, its logs and what it read. Say so before you offer it.

## Starting a job here in tmux, nohup or a remote controller

A process started outside `probe exec` can lose which chat it belongs to. A run that names no project is then refused.

- First run `eval "$(probe session env)"` in your shell. If it prints a reason instead, read it.
- In tmux, start your own server: `tmux -L NEW_NAME new-session ...`. One that is already up sends its runs to the chat it was started from.

## Which commit the job runs

A copy without git (an image, an upload, an rsync) doesn't know its commit. After the push, name it with `git rev-parse HEAD`:

| Where | How |
|---|---|
| At launch | `probe exec --name 'TITLE' --repo URL --commit SHA -- CMD`. Repository on that machine: `--git FOLDER` |
| In the job's settings | `PROBE_GIT_REPO=URL PROBE_GIT_COMMIT=SHA`. The copy is one folder of it: `PROBE_GIT_PATH=FOLDER` |
| In the script | `probe.init(repo=URL, commit=SHA, path=FOLDER)` |
| After it started | `probe code save RUN --repo URL --commit SHA`, several runs at once |

- Probe compares the files with that commit and names any that differ. A login in the address is not stored.
- It can't read the repository? A commit you name for the run is taken, marked "not checked". One from the job's settings keeps its warning.
- A folder with its own git keeps its own commit, whatever you name.

## Where unsent data waits

`probe.log()` saves to disk (`~/.local/state/probe/outbox`, or `PROBE_OUTBOX_DIR`) and a separate process sends it every 5 s (`PROBE_SEND_INTERVAL_SEC`). The run's page is that far behind.

- Never keep `PROBE_OUTBOX_DIR`, or a queue of your own, in a Ray job's folder: Ray deletes it. Use a disk that outlives the job, and empty the queue at the end.
- Never put `PROBE_OUTBOX_DIR` on a shared disk (NFS, EFS, CephFS, any `ReadWriteMany` volume): every `log()` waits on the network. Do keep your own lasting results there.
- When another process holds the queue, `log()` waits at most `PROBE_OUTBOX_LOCK_TIMEOUT_SEC` (10 s unless you set it) and still keeps the point. A shared disk that stopped answering loses it, with a warning.
- Before deleting a pod's outbox, wait until `probe outbox status` exits 0 and its `waiting` is 0. A run still waiting for its project also exits 0. Don't wait for `after_finish`.
- `PROBE_MODE=offline` sends nothing, and `probe outbox status` and `probe outbox drain` don't count it. Keep its outbox after the pod, and run `probe sync` with the same `PROBE_OUTBOX_DIR` before you delete it. Exit 0 means all of it arrived.

### On Kubernetes

- Leave `PROBE_OUTBOX_DIR` unset, or point it at an `emptyDir` volume: every cluster has one, and it survives a container restart.
- `finish()` waits up to 30 minutes for everything to be sent. A deleted pod has 20 s in all. Need more? Raise `PROBE_SIGTERM_FLUSH_SECONDS`, and `terminationGracePeriodSeconds` above it.
- Start the script with `exec python ...` when the container's command is a shell. Otherwise the shell keeps the stop signal to itself.
- What is still unsent then goes up as one file, up to about 5 GiB, if Probe can be reached in time. Not for a team on the Enterprise plan, after `finish(wait=False)`, when your own SIGTERM handler raises (`sys.exit()`) while `finish()` waits, or, in an older Probe, when the pod is deleted during that wait.
- Then, or when the pod is killed at once, runs out of memory or loses its node, unsent data is lost. Can't have that? Put `PROBE_OUTBOX_DIR` on a `ReadWriteOnce` block volume (EBS, PD), one for each pod.
- To send what is left on that volume: in a pod that mounts it, with the job's `PROBE_OUTBOX_DIR` and `PROBE_TOKEN`, run `probe outbox drain --all --run RUN`. Without `--all` it skips the queues of a torchrun or Slurm job's processes, and can still exit 0. Exit 2 means something is left, and says why.

## When the machine stops the job

- On SIGTERM (`docker stop`, a deleted pod, a machine taken back) Probe sends what it can for 20 s (`PROBE_SIGTERM_FLUSH_SECONDS`), then ends the run as `failed`, reason `terminated`, and says who sent it (`sender`). If `finish()` was already waiting, the run keeps your status. It can stay open in an older Probe, after `finish(wait=False)`, or when your own SIGTERM handler raises during that wait.
- The run says `preempted` only when the cloud said so. A `kill` from your own process ends it as `canceled`, reason `stopped`.
- Started with `systemd-run`? Add `--property=Wants=network-online.target --property=After=network-online.target`: a shutdown can cut the network first.
- Killed all at once, a job saves nothing more: write to a bucket or mounted disk as you go.
- Your own SIGTERM handler, set before `probe.init()`, runs first.

## Don't slow the job down

- Log only what the trainer's own Probe support can't know: your reward, your checker, your data changes. Don't log its loss or timings a second time.
- Never make a blocking web request inside a coroutine: every sample waits for it. Use `asyncio.to_thread` or a queue, or `probe.log()`, which already queues.
- `probe.log()` uses the time of the call. Pass `wall_clock=` only for something that happened earlier.
- Keep one handle per process. Never keep a failed one: that process would record nothing from then on.

## Check it recorded

Before deleting the machine, run `probe run check RUN`. Keep it until missing or pending uploads are resolved. Then check in Python:

```python
import probe

with probe.Client() as client:
    run = client.get_run(RUN_ID)
    assert run["counts"]["metrics"] > 0
    assert len(client.run_series(RUN_ID)) < 50  # more: an id became a metric name or a dimension
    # a file:// address is lost with the machine
    assert all(not (a.get("uri") or "").startswith("file://") for a in client.list_run_artifacts(RUN_ID))
```

- About as many series as points: fix it before you spend more GPU time.
- Print what happened: everything sent, saved but not sent, or nothing saved.
- `probe run get RUN --fields losses` counts what the run lost. A run kept on disk goes out with `probe sync`, after you sign in.
- Only these stop `probe.init()`, before training starts: no key or a refused one, no access to the project, no project or one that doesn't exist, a Probe that is too old, or nowhere to save the run.
