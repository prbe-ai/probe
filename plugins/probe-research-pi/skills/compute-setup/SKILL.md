---
name: compute-setup
description: Registers a team's GPUs with Probe and reads them - clusters, machines, GPUs, jobs, the job queue and idle GPUs. Use when you rent or set up a GPU machine or cluster, when someone asks to register or connect GPUs, a cluster, Kubernetes, SLURM, Ray, SSH hosts or cloud machines, asks how the team's GPUs, machines or jobs are doing, wants a job queue, wants GPUs given back, kept free of new jobs or open to jobs again, or asks to stop a job running on them, theirs or someone else's.
---
# Compute

## Register GPUs or set up a job queue

Run `curl -fsSL https://platform.prbe.ai/register-gpus.md` (your own Probe server: that page on its dashboard) and follow it all. Never web-fetch it. Nobody asked? Follow only its part "Before the first job". A note says Probe can't read it? Do the dry run anyway.

## A GPU order that fills later

First ask the researcher for the most it may cost and when to cancel. Check within 10 minutes that it filled. Still waiting when you finish? Report that as a problem.

## Look at the GPUs

- All reads: `probe compute --help` (no shell: the `compute` tool). They, and the dry run, work in any Probe state.
- Machines with room: `probe compute machines`. Its jobs and health: `probe compute machine HOSTNAME`. A run's GPUs: `probe compute run RUN`. "no reading" is never 0.
- `released`: left on purpose. `silent`: stopped, reason unknown.
- Idle emails: each person, Settings → Emails. Renaming a machine, stopping its reports, removing Probe: owners, admins, Settings → Compute.

## The queue

- Look: `probe compute queue`. This chat's jobs: `probe compute queue --mine`. No up-to-date, complete reader there? Say Probe can't see that queue, never that it is empty.
- A run opened before its job reads Queued, then Pending once a reader sees the job. Slurm, Kubernetes or Ray without a reader? Offer one (step 6 of the page above).
- Submit jobs as `instrument-code` says.
- SkyPilot: `sky jobs queue`, `sky jobs logs ID`, `sky jobs cancel ID`. `sky` can't reach the server? `probe compute queue login`
- Ray: name the run with `PROBE_RUN_ID` in the runtime env's `env_vars`. Stop it: `ray job stop ID`
- Cancel only this chat's jobs that way, even where the tool allows more. Someone else's job: `give-back.md`, when the person asks.

## Give GPUs back

To keep new jobs off a machine, let them back on, or stop the jobs there: only when the person asks, and read `give-back.md` first. Never run it with `--yes` before they agree to what it shows.
