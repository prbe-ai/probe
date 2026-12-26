# Give GPUs back, or stop jobs on a machine

Only when the person asks:

- Keep new jobs off: `probe compute disable MACHINE`
- Also stop the jobs there: `probe compute disable MACHINE --now`. Those its scheduler restarts go back on the queue and start from the beginning: never promise a checkpoint restart.
- Let jobs back on: `probe compute enable MACHINE`

1. Run it as written: it changes nothing. Show the person what would change, whose jobs stop and what is lost.
2. Wait for their yes. Their first ask is not that yes. Then run it with `--yes` (for `--now`, also the `--confirm ID` it printed).

- `--stop JOB` loses that job for good: only one the person named.
- `enable` names someone else's hold (a cordon, a drain)? Tell the person. Never lift it yourself, not even with `kubectl uncordon`.
