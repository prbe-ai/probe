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

## Queued jobs

A run opened before its job starts (`probe exec -- sbatch …`, `kubectl apply`) reads Queued while Probe can't see
the queue, and Pending once a queue reader sees its job waiting. When the team queues jobs on Slurm or Kubernetes,
offer the reader as register-gpus.md's step 6 says: Kubernetes, a values file with `queue: {kubernetes: true}`
passed to `compute connect --values`, on a new install or a cluster already connected (there its dry run shows one
`helm upgrade` of the release whose pods run, its own values kept and never shown, only `queue` changed, at the chart
it runs unless its plan also moves the chart (pods restart); connect never starts a second reader or turns one off; the page's guarded manual `helm upgrade` is only the
fallback it names); chart 0.1.3 or later; without `queue.namespaces` the chart grants, cluster-wide, `list` and `watch` on pods and `get` and `list` on Jobs; with it, those in each named namespace (which must exist: the chart makes a Role in each) plus `list` on pods in `probe-system` (where the reader finds its peers). Either way it grants `list` on nodes cluster-wide. Two opt-ins, off by default, each add only `get` on one kind in those same places, so one deleted while its pods are pending reads canceled: `queue.pytorchJobs` on kubeflow.org pytorchjobs, `queue.rayClusters` on ray.io rayclusters (only owners nothing else owns: a RayJob's runs still end untracked); chart 0.1.21 or later; register-gpus.md asks which.; Slurm, `PROBE_NODE_QUEUES=slurm` on the node.sh install of one machine that
runs `squeue`. After, `probe compute queue` must show a current, complete reader for that cluster; if not, say
Probe can't see its queue.

## Use the queue

Submit through the team's queue the way `instrument-code` says, so each job records its run.
`sky api info` shows whether this computer reaches the team's queue. When a `sky` command can't connect, run
`probe compute queue login`: it reconnects or says why and what fixes it.
`probe compute queue logout` removes this computer's tunnel to the queue.
On SkyPilot, use its own commands: `sky jobs queue` lists jobs, `sky jobs logs <id>` shows one job's log and
`sky jobs cancel <id>` cancels one. `probe compute queue --mine` lists the jobs of runs this session started.
SkyPilot lets anyone cancel any job, so cancel only those. Never stop, restart or change anyone else's job.
