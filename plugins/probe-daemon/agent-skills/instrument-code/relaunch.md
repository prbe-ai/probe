# Continue, restart or copy a run

Give a job you may restart a key of its own: `probe exec --name 'TITLE' --external-id KEY -- CMD`, or `probe.init(external_id="KEY")`. A slug never does this.

| You want to | Use | What happens |
|---|---|---|
| Continue a run that crashed, failed or was canceled | The same key again | The run goes on. Steps up to the one it stopped at are refused. A `completed` run is not reopened: its newest retry goes on if that one died, otherwise a new retry opens (`KEY-r2`), with a warning |
| Go back to an earlier checkpoint | `probe.init(external_id="KEY", on_conflict=probe.Rewind(step=400_000))` | Everything from that step on is hidden and written again. Works on a `completed` run too |
| Keep both curves | `probe run fork RUN --step 400000 --name 'TITLE'`, or `client.fork_run(SOURCE, step=400_000)` | A new run from that checkpoint. The old one stays as it is |
| Start over | `on_conflict="supersede"` | A new run. The old one is marked `superseded` |

## From a checkpoint, with new settings

`probe run resume RUN --checkpoint best --config lr=0.0001 -- CMD` (or `latest`, or a step). `--print` in place of `-- CMD` prints the settings for sbatch.

- A plain script saves checkpoints with their step: `probe.log_artifact("NAME", path="PATH", step_index=STEP)`
- Load `run.resume_checkpoint`: Hugging Face `resume_from_checkpoint=`, Lightning `ckpt_path=`.
- They set a new `lr` themselves (Lightning: with `ProbeCommands`, `live.md`). Apply the rest of `run.resume_overrides` after loading, then call `run.confirm_resume_overrides()`.

## The same run again, without a checkpoint

For a resubmitted Slurm job: `probe run resume RUN --checkpoint none --print > job.env`

- Run `chmod 600 job.env`: it holds the run's key. The job sources it, and its `probe.init()` joins the same run.
- It prints the last step: log from the next.
- It hides nothing, also on a `completed` run. An old Probe server says what to run instead.
- `--rewind-to STEP` hides everything logged with a step from STEP on. That can be undone.

Server too old for `Rewind`? Upgrade it or fork. Never delete the run and upload it again.

## A run that already happened

Keep its real times, with the time zone: `probe run start --name 'TITLE' --started-at 2026-12-01T09:00:00-08:00`, then `probe run end RUN --ended-at 2026-12-01T11:30:00-08:00`. In Python: `client.run(..., started_at=...)`, then `run.set_status("completed", ended_at=...)`.
