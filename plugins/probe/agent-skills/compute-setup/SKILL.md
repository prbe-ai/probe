---
name: compute-setup
description: Registers a team's GPUs with Probe and reads them - clusters, machines, GPUs, jobs, the job queue and idle GPUs. Use when you rent or set up a GPU machine or cluster, when someone asks to register or connect GPUs, a cluster, Kubernetes, SLURM, SSH hosts or cloud machines, asks how the team's GPUs, machines or jobs are doing, or wants a job queue.
---
# Compute

## Register GPUs

Read the steps raw and follow them, start to end: `curl -fsSL https://platform.prbe.ai/register-gpus.md`.
A web-fetch summary is not the page. For a job queue, follow the same page.

A machine you set up: follow the page's "A machine you set up". If a note says Probe can't read it, run the
dry run anyway.

## Unattended GPU orders

Before an unattended order on a GPU marketplace (one that fills later, while nobody watches), get the most it
may cost and a cancel deadline from the researcher. Within 10 min, check the lease was allocated. A lease still
pending when you finish is a blocker: say so in your final message, never report it as progress.

## Read the fleet

`probe compute --help` (or the `compute` tool where there is no shell) lists the reads: `nodes`, `node`, `clusters`,
`queue`, `idle`, `usage`, `history` and `run`. There is no `jobs` read: a machine's jobs show under `compute node <hostname>`
(each GPU's processes and their runs), a run's machines and GPUs under `compute run <id>`. They and the connect dry run
work whatever the Probe switch says.
Without a current, complete reader, say Probe can't see the queue; never call it empty.

## Use the queue

Submit through the team's queue the way `instrument-code` says, so each job records its run. Cancel only jobs
you started. Never stop, restart or change anyone else's job.
`sky api info` shows whether this computer reaches the team's queue; if not, ask the person for its address.
