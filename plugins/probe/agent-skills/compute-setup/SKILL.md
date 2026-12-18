---
name: compute-setup
description: Registers a team's GPUs with Probe and reads them - clusters, machines, GPUs, jobs, the job queue and idle GPUs. Use when you rent or set up a GPU machine or cluster, when someone asks to register or connect GPUs, a cluster, Kubernetes, SLURM, SSH hosts or cloud machines, asks how the team's GPUs, machines or jobs are doing, wants a job queue, wants GPUs given back, kept free of new jobs or open to jobs again, or asks to stop a job running on them, theirs or someone else's.
---
# Compute

## Register GPUs

Read the steps raw and follow them, start to end: `curl -fsSL https://platform.prbe.ai/register-gpus.md`.
A web-fetch summary is not the page. For a job queue, follow the same page.

A machine you set up: follow the page's "A machine you set up". If a note says Probe can't read it, run the
dry run anyway.

## Unattended GPU orders

Before a GPU order that fills later while nobody watches, get a cost cap and a cancel deadline from the researcher.
Within 10 min, check the lease was allocated; one still pending when you finish is a blocker to report, not progress.

## Read the fleet

`probe compute --help` lists the reads (the `compute` tool where there is no shell). A machine's jobs show under
`probe compute node <hostname>`, a run's GPUs under `probe compute run <id>`. Reads and the connect dry run work
whatever the Probe switch says. A `released` machine left on purpose (its goodbye, or Ray's autoscaler scaling it
down); a `silent` one stopped reporting with no word why: never call a released one lost.
Idle emails, renaming a machine, stopping its reports and removing Probe are owner/admin actions in the dashboard
(Settings → Compute, the Compute page).

## Queued jobs

A run opened before its job starts reads Queued, then Pending once a queue reader sees the job waiting. For Slurm or
Kubernetes, offer a reader (register-gpus.md step 6). For Ray, the head node's probe-node reads it with
`PROBE_NODE_QUEUES=ray`; a Ray job names its run with `PROBE_RUN_ID` in its runtime env's `env_vars`, and is stopped
with `ray job stop <submission id>`. Without a current, complete reader in `probe compute queue`, say Probe can't see
that queue, never that it is empty.

## Use the queue

Submit through the team's queue as `instrument-code` says. If `sky` can't reach the server, run
`probe compute queue login`. On SkyPilot use `sky jobs queue`, `sky jobs logs <id>` and `sky jobs cancel <id>`;
`probe compute queue --mine` lists this session's jobs. SkyPilot lets anyone cancel any job. Cancel only those;
stop anyone else's job only through `probe compute disable --now`, when the person asks.

## Give GPUs back

`probe compute disable <machine>` keeps new queue jobs off a machine; `probe compute enable <machine>` lets them
back. `--now` also stops the jobs running there and puts each one its scheduler starts again back on the queue.
Use them only when the person asks. Run the command without `--yes` first, show the person its change (for `--now`,
whose jobs stop and what is lost) and wait for their yes before `--yes`: their ask is not that yes. Pass `--stop`
only for a job the person named. A stopped job starts again from the start of its code: never promise a checkpoint
restart. `enable` lifts only Probe's own hold; when it names another (a cordon, a drain), tell the person and leave
it to whoever held it: never `kubectl uncordon` or resume it yourself.
