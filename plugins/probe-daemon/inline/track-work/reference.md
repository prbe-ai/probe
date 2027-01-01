# Reference

Lookup only; judgment is in the skill. Each command's flags are in `probe <command> --help`.

## INDEX

| section | holds |
|---|---|
| §1 ENTITIES | what each entity is for, where things go, project kinds |
| §2 QUESTION AND TAGS | question, conclusion and tag shapes, exact names |
| §3 RUN | starting, naming and ending a run, snapshot inputs, capture calls, delivery (the outbox) |
| §4 FILES AND NUMBERS | artifact commands, big files, names and versions, metric shape, derived metrics |
| §5 PAPERS | what goes in each paper field |
| §6 NOTES, §7 READING BACK, §8 PUBLISHING | notes, reads (RL samples too), experiment versions |
| §9 RECIPES | data processing, provisioning |
| §10 PLANS | a plan's steps as stages: save, assign, update |
| §11 WHAT COUNTS AS ML WORK | the full lists |

## 1. ENTITIES

Each has a `probe <entity>` command group.

| entity | for |
|---|---|
| project | one effort; flat, linked to others by reference; a repo attached with `code attach` |
| experiment | one question under a project; holds runs; can be forked, frozen and versioned (§8) |
| run | one execution; a relaunch is its child |
| group | a sweep's runs inside an experiment |
| workspace | a set of projects |
| Shared folder | older team files: read and delete only (`probe shared`) |
| dataset | a named, versioned team dataset: `probe dataset add` makes it or its next version, and stores the bytes in Probe only when the researcher asks. Deleted in the dashboard only, refused while runs use it |
| source | where outside data came from (Hub id, bucket path): `source add`; deletion refused while runs use it |
| edge | a lineage link |
| decision | a recorded choice |

`probe experiment set` is the only way to change a question: opening a run
with `question=` on an existing experiment never rewrites it. It also sets the
conclusion; an empty conclusion clears it. Change a conclusion when later work
changes the answer.

### Where things go

- Put each fact on the lowest entity it is true of. Tracking on means everything
  is recorded; do not curate. Drop nothing: a file with no better home goes to
  the project's artifacts.
- Notes are the exception: only what would help the next agent or teammate, as
  hidden prose (`edit-notes`). The team note is one synced file,
  `probe-team-note.md`.
- `document`, the researcher's block on a summary, is theirs - never write it;
  the rest of a summary is yours (write-summary).
- Automatically tracked: transcripts, launch context, lockfiles, lifecycle events.
- `delete` is permanent.
- Give what you create an external id you can work out again. Ids from other
  systems: `probe run outside-ids`.

### Projects and experiments

| kind | for |
|---|---|
| `training` | weights MOVE: pretraining, SFT, RL |
| `evaluation` | weights don't: evals, sweeps, ablations |
| `general` | anything else |
| `experiment` | one question (`--question`) under one of the above; holds runs; its answer is its conclusion |

- Create the project first: `run start` never makes one, and a typo in the slug
  makes a second one. No question: a project-direct run.
- Projects are flat. A phase of a bigger effort is an experiment in that project;
  it inherits the project's access. Separate work that drew on another project is
  its own project: `probe project reference add`, with a reason.
- A repo: `probe code attach`. Fix an experiment's list of runs:
  `probe experiment freeze`.
- Name the project in each command: `probe project use` changes it for the whole
  machine.
- A run joins an experiment only when it answers its question.
- Dead end: its approach was dropped, or shown not to work. Its conclusion still
  says the answer, and it still ranks. Work on it again: `--clear-dead-end`.
- No run this session: what is next and open goes in the project's notes.

## 2. QUESTION AND TAGS

| field | shape |
|---|---|
| question | one testable question, ≤30 words: the change and what it might move. Never the outcome you expect |
| conclusion | the answer in plain words: "weight decay improves dev F1"; "dead end: runs out of GPU memory". Never a plan or a guess |

Explain acronyms. Use product or milestone names only when given - never
invent or expand a codename. Checkpoints, paths and commands go in
config or notes.

**Tags** at creation, 1-3 lowercase-kebab from a short vocabulary: `baseline`,
`ablation`, `sweep`, `debug`, `smoke-test`, `prod-candidate`, `infra`. Retag
when the meaning changes.

**Names**: a plain title, always set, never the slug with capitals. A run's: `SKILL.md`, Runs.

**Exact, never reworded**: ids from other systems, `probe run outside-ids` keys, configs,
specs, an artifact's name (its relative path), a paper's real title. Digits that
are part of a name stay (CIFAR-10, Llama 3 8B). Everything else a person reads
has no hashes, uuids, timestamps, ticket numbers, command lines, lists of
settings (but a run's description), bare counters or private short forms.

## 3. RUN

### Start and name

- A job on another machine: `instrument-code`. Code you can't edit: `probe exec --name 'TITLE' -- CMD`.
- Opened with `probe run start`: do its work under `probe exec RUN -- CMD`, or
  nothing it reads or writes is recorded.
- A launcher that only submits (`sbatch`, `ray job submit`, `modal deploy`): the
  run waits for its job. `probe exec` doesn't know the launcher: add
  `--detached-launcher`.
- W&B: the project attached in the dashboard, or `probe import review` on the
  W&B project or folder, then `probe import start`.
- `--slug`: a few words saying what this run changes. Taken: nothing was created
  or started. Run it again with a slug that says what is different (or the
  `<slug>-N` it names), even when the person asked for the taken one, and tell
  them the slug it got and why.
- Many runs start together: name and describe each one. Leave out a field
  `probe run get RUN` shows locked (`name_customized`, `description_customized`
  true): the server refuses the whole call and writes nothing from it.
- Trying a run again while it is still `running`: link it later, or add the edge
  after (`track-work/links.md`).

### What it read

- Everything that changes the result: dataset, checkpoint, tokenizer, a config
  from outside. Name the exact version or save (`dataset:N@3`,
  `checkpoint:RUN@step400`), never `@latest` or `@best`.
- In a script: `run.use_dataset(REF)`. Several datasets mixed:
  `run.use_mixture({REF: share, ...})`, shares adding up to 1.
- A checkpoint it tests, not starts from: `probe checkpoint use`, `--role eval`.
- Then write `inputs-decision.json`, below.

### End

- `probe run check RUN` exits 2 when something is missing. `probe run reproduce
  RUN` lists what, under `completeness.missing`.
- `--status`: `completed`, `failed`, `crashed`, `canceled` or `untracked`.
- Killed from outside (out of memory, a time limit): the run can't say why
  itself. Record what you saw (`kubectl describe pod`, `sacct`) with
  `--exit-code` and `--reason` on `probe run end`, or on `probe run set` once it
  ended.
- An experiment's tables and charts: `probe visuals options`, then `probe visuals
  set` (`overview-visuals`).
- The links in your last message: `[name](url)`, the URL as printed.

### Snapshot inputs - the decision record

`probe code save` saves a run's code and the inputs you include (paths or globs):
small files, never a dataset or a checkpoint. `probe code show` lists them;
`probe code restore --verify-only` (writes nothing) says whether the run can
be rebuilt: want "0 unavailable".

- A glob that matches nothing and a path outside the snapshot root are refused.
- Code is saved as the last pushed commit plus one diff: if you may, commit and push
  before a run, so anyone can rebuild it.
- Named, not saved: a new or binary file over 1 MiB, a text file whose change is
  over 1 MiB, one git ignores (`--include` saves it, up to 1 MiB), one that looks
  like a key. Data over 1 MiB is only named, no warning.
- No git, or an unpushed commit: the run says "code not tracked" until you run
  the command it names, during or after the run:

| the code | do this |
|---|---|
| is not in git, or has ten or more new code files, more than git has | if you may commit and push here: `git add`, commit, push, then `probe code save RUN` in its folder. If you may not, tell the researcher |
| is a frozen copy, its repository on this machine | `probe code save RUN --cwd COPY --git REPO` |
| is a frozen copy, its repository elsewhere | `probe code save RUN --repo URL --commit SHA [--path FOLDER]` |

  Several runs, one folder: `probe code save RUN1 RUN2 ...`.
  Probe compares a frozen copy's files with that commit. All the same:
  the mark clears. Some differ: they are named and the mark stays, so name the
  commit that ran, or push the code that ran if you may. A repository this machine
  can't read is saved as "set by hand, not checked" and the mark clears: check the
  address, and name only a commit you are sure of. Any other "its commit is not
  checked" keeps the mark: run the command its message gives, where git can
  read it. A run that recorded its own
  commit keeps it, unless what you name holds the same files. Probe never makes a
  repository or pushes: you do, if you may.

The decision record is an artifact on the run, `inputs-decision.json` of kind
`inputs_decision`:

```json
{
  "included": [
    {"path": "data/train.jsonl", "why": "training set, recorded as dataset:train@3"},
    {"path": "checkpoints/base.pt", "why": "base weights, 4.2 GB on gpu-node-7, recorded as checkpoint:base@step400"}
  ],
  "excluded": [
    {"path": "data/cache/", "why": "regenerated from train.jsonl on first epoch"},
    {"path": ".env", "why": "credentials; run needs HF_TOKEN, value not recorded"}
  ],
  "env_vars_that_matter": ["HF_TOKEN", "CUDA_VISIBLE_DEVICES"]
}
```

### Capture calls

Use the surface the run was opened with.

| | in the script (SDK) | from a shell (CLI) |
|---|---|---|
| metrics | `run.log({"loss": l}, step=i)` | `probe log` |
| per-device / per-actor | `run.log_hw({"gpu_temp": 88}, device=3)` | `probe log`, with the dimension |
| nested structure | `with run.timeline_event("trial", ...) as s:`, `run.step(i)` | `probe timeline add` |
| outputs | `run.log_artifact("ckpt", path=...)` | `probe artifact add` |
| external ids | `run.link(wandb_run_id="abc")` | `probe run outside-ids` |
| a run FROM a run | `run.child(relation="retry")` | `probe exec` with the parent and relation |
| computed metrics | `run.log_derived_series("eval/auc", pts, producer="…")` | `probe log`, marked derived, with its producer |
| expression views | `run.create_view("loss_ratio", spec)` | `probe metrics view create` |

**Only the SDK runs inside the training loop**, so `step=` is a real curve
there and scattered points anywhere else. Omitting `step=` auto-increments per
metric kind; `step=None` puts the point on the wall-clock axis. `run.log()`
takes any type: numbers plot; strings, dicts, lists and None are stored on the
step and read back under `view="trajectory"`.

Use `with run.timeline_event(...)`: both timestamps off one clock, it nests
what opens inside it, and it closes `failed` if the body raises.
Metric or event, and timing parts of a run: `instrument-code/grades.md`.

### Delivery - what queues

`probe log`, `probe timeline add` and a run's `probe artifact add` queue into a
durable local outbox and return at once; a project or experiment upload blocks
unless it is over 64 MiB or you ask for async.

- `probe outbox status` exits 0 when everything is delivered, or when the rest
  only waits for its chat's project (in `waiting`, as `waiting_for_project`:
  those writes are still only on this machine); MCP reads lag the same way.
  `after_finish` is what a run printed after it finished: a later drain sends
  it, and it never holds a job or a cleanup.
- **`probe run end` is the barrier**: it waits for the queued data, or queues
  the close behind it.
- **Failures surface** as a stderr `outbox:` banner and in `probe outbox
  status` / `probe doctor`. `probe outbox status --failed` says what each
  dead-lettered write needs and who acts. The main agent or the researcher
  runs `probe outbox retry` (requeues them); only the researcher runs
  `discard`; the Probe daemon runs neither.

Relaunch, rewind and fork: `instrument-code/relaunch.md`.

## 4. FILES AND NUMBERS

### What to save, and never

- Every file that affects the work, as soon as it exists. An upload fails: try
  once more, then say so. A note links to a file, never repeats it.
- `probe.init()` and `probe exec` save the run's own outputs and log: add only
  what they miss.
- NEVER UPLOAD SECRETS (`.env`, `*.pem`, `*.key`, `id_rsa*`, `credentials*`,
  tokens) or a customer's private content, as a file, a pointer or text. Nor what
  a build makes again (`.venv`, `node_modules`, `__pycache__`).
- A file saved above the run that wrote it: a `produces` edge from the run to the
  artifact (`probe lineage add`).
- Workspace and Shared files take no new uploads: team data is a dataset. Without
  `--upload` Probe keeps its hash and location; with it, the bytes count against
  the team's storage.
- Numbers: changes over steps -> metric (`step=`); fixed setting -> the run's
  config; one headline number -> one-point metric plus the run summary; per-item
  detail -> artifact, never a metric without labels and its own key (below); a
  timed part -> Timeline event (`run.timeline_event`, `probe timeline add`).

### Artifact commands

An artifact is a name with immutable versions, each pinned from an upload.

| what | command |
|---|---|
| upload an output, to a run, experiment or project | `probe artifact add` |
| list a run's outputs | `probe artifact list` |
| browse one folder at a time | `probe artifact tree` |
| download a pinned version | `probe artifact download` |
| read the version chain | `probe artifact versions` |
| pin a new version | `probe artifact version-add` |
| who depends on this | `probe artifact pin-impact` |
| which run wrote it, which runs read it | `entity(refs=["artifact:ID"], view="lineage")`; the SDK records both for the runs it watches |

### Big files

Up to 5 GiB, upload the file. Over 5 GiB, record a pointer instead:

- bytes on this box or a shared volume: a reference, a `file://` uri plus path
  and host. Say where it lives in the run's notes. Fingerprinting it reads it
  whole (minutes on tens of GB); a path this host cannot see needs an explicit
  allow.
- bytes already in a bucket: the object uri, resolvable by anyone with the
  bucket. Use a bucket for a box that will be destroyed.

Kind, step, event and meta apply to a run's artifacts only. Code is always
stored, never pointed at (kind `code`, or the snapshot's diff).
Uploads are content-addressed: bytes already held are never re-sent. From the
SDK, `run.log_artifact(name, path=…, reference=True)` records where the bytes
are without moving them.

### Artifact names and versions

**An artifact's name is the file's relative path; its extension is kept** (name
`ckpt` on `ckpt-4000.pt` stores `ckpt.pt`) so the dashboard can preview it. Never put a
description in a name. Files carry no notes: say what a file is, and where it
lives, in its run's notes (a project's file: the project's).

**Before creating an artifact, check `entity(refs=["artifact:<name>"],
view="versions")`:**

| resolved to | do |
|---|---|
| exactly what you need | download it and record that you used it; never save it again under a new name |
| the same thing, now different | make it, upload it, then `version-add` to the SAME artifact |
| nothing that fits | `artifact add`: a new artifact. Say why in the experiment's notes |

A dataset's version meta says what made it: the input versions, the script's
version, its settings, the schema and the output's hash.

### Metric shape - decide before you log

Each key, with each different set of dimensions, is its own series. A series with
one point is a number tile, not a chart.

| shape | how to log it | drawn as |
|---|---|---|
| over time (loss, lr, reward) | one series, many points, each with its `step=` | a line chart |
| one final number (accuracy) | one series, one point, at most 2 dimensions | a number tile |
| by category | one series per category, under about 20 of them | a tile each |

- **Dimensions** are the few things you group by (split, seed, rank, category),
  never an id. Over about 50 series is a wall of tiles.
- **A point with labels is never drawn.** Labels find one example's point later. So
  log the curve and the per-example record under two keys:

```python
for i, trial in enumerate(trials):
    run.log({"reward": trial.reward}, step=i)                    # THE CURVE: no labels
    run.log({"reward_sample": trial.reward}, step=i,             # the per-sample record
            labels={"instance_id": trial.id, "repo": trial.repo})
```

One key logged both ways draws only part of itself. Keep the final number ONE
series (`accuracy`, with `accuracy_per_example` under its own `kind=`) and pass
`agg="mean"`.

**After the FIRST run of any new logging code, check the shape**, on 2 examples and
not after 300: every call succeeds, so a bad shape says nothing.

```python
series = client.run_series(run.id)      # one row per (key, kind, dimensions)
assert len(series) < 50, f"{len(series)} series — a wall of tiles, not graphs"
plottable = [s for s in series if s["point_count"] > 1 and not s["has_labeled_points"]]
assert plottable, "every point is labeled or single — nothing will draw"
```

Run BOTH: moving an id from `dimensions` to `labels` fixes the first and breaks the
second. By category: `metrics(mode="grouped")` with a large `step_bucket` returns
rows with `n > 1`.

### Derived metrics and expression views

Two doors for a metric you thought of after the run finished:

- **Derived metrics** - computed in Python, pushed as points:
    `run.log_derived_series(key, points, producer=…)` for a curve,
    `run.log_derived({...}, step=…, producer=…)` for one step. `producer` and
    `step` are required; a backfill lands on existing steps. A script reaches a
    finished run with `run = probe.Client().attach_run("<run>", heartbeat=False)`,
    never `probe.init(run_id=…)` or `resume=…`: init opens a new run, so it
    refuses them. From a shell: `probe log <run> <key>=<value> --derived
    --producer <name> --step N`.
- **Expression views** - a formula over existing series, evaluated at read
    time so it stays right as a live run advances. `probe.expr` or a spec file
    (`probe metrics view create`). Preview before you create: a spec naming an
    unlogged series returns `missing_inputs` instead of an empty panel.

## 5. PAPERS

Record each paper the researcher names, links, wants to try or cites for the ML
work, and each one you read for it, before you answer. `probe paper add` on the
project it serves (it serves two: on each, with that project's line; there are no research projects); then
`details`, `list`, `update`, `tag`, `remove`, `edges`. What goes in each field:

- source (required): a url or local path.
- relevance: why it matters to THIS project, one line of at most 15 words.
- authors: free text, "Vaswani et al."; repo: the repository read alongside
  the paper.
- summary: the main idea in YOUR words. discrepancies: what the repo does that
  the paper does not say (censored code, a missing ablation, a contradicted
  hyperparameter). Both can be read from a file.
- tags: one concept each, never an author - the axis a forty-paper review gets grouped on.
- via: the paper you followed to this one, or none; leave it out only if you
  truly can't say. With a paper: one sentence on why it led here, and how you
  know: a tool call handed it to you (`find_papers` similar, references or
  citers), you took it off a reference list, someone told you, or you worked
  it out afterwards.
- relates to: an earlier paper in this project, picked by what the papers say,
  never the one added last; none for the first. With a paper: a
  reason (required), and whether it is your judgment (the default) or the
  researcher said so.

Amend, never re-add:

- `paper update` leaves omitted fields alone; an empty value clears any field
  but title and source.
- `paper tag` adds, removes or replaces concepts.
- `paper add` refuses a source this project already records and names that
  paper; `--again` records a second reading.
- `paper list` reads newest first as `{items, next_cursor}`; `--source` finds
  one source, `--all` reads every page, and filtering by several tags requires
  ALL of them. `paper relations` reads the via chain and the relates-to links.
- Adding counts as project activity; editing and removing do not.

## 6. NOTES

Projects, experiments and runs, plus ONE team note; files and sweep groups
have none. `probe notes checkout` -> edit the file -> `probe notes push`. The
`edit-notes` skill is the manual: caps, merging, sub-notes, compaction. The
CLI is the only writer; a script shells out to it.

## 7. READING BACK

Probe's read tools (`entity`, `search`, `metrics`, `browse`, `query_sql`,
`find_papers`) run as `probe mcp call <tool> '<json args>'`; `probe mcp tools`
lists them.

**`metrics` (`probe mcp call metrics`) has three modes**; each refuses the others' arguments, so a
refusal means re-issue in the right mode.

| mode | reads |
|---|---|
| `grouped` | reduces a key |
| `coordinates` | enumerates the axes a run logged on — call it first when guessing at `by` |
| `points` | raw points, a page at a time |

`entity`'s own description (`probe mcp tools`) lists every view and `card` returns
`available_views` - ask the tool, never a memorised table. Take the narrowest
view that answers the question; `view_options` narrows server-side. A
`partial` read is not the whole record: name what you did not see next to the
finding it qualifies.

To trace a path, URI, artifact id or content hash: `search` with it
as the query (exact match), then `entity(view="lineage")` on the run that owns
the hit. No hit means unknown provenance, not none - say so.

### RL samples

An RL run's attempts (rollouts, trajectories) are SAMPLES, recorded by the
trainer's adapter (`instrument-code`). Each has a task and its scenario (the
outside values it was posed under: `scenario.set`, `scenario.as_of`), a reward
and its parts, the weights that made it, the step that trained on it, and a
result: `passed`, `failed`, `error` (never graded: an engine abort, a sandbox,
a verifier, a timeout) or none (no check and no pass mark).
Means leave `error` samples out and count them beside. By default a read counts
what the model trained on, at the step that trained on it; it can add dropped
groups, read eval passes, or group by the step that generated them.

| question | command |
|---|---|
| did every sample arrive (yes or no, with reasons) | `probe samples capture RUN` |
| mean reward per step | `probe samples stats RUN --by step --measure mean_reward,count` (also `min`, `max`, `pass_rate`) |
| the misses at a step on one scenario | `probe samples list RUN --step N --result failed --where scenario.set=P2` |
| one task at step 0 beside the best checkpoint | `probe samples compare --task T --at RUN@step:0 --at "RUN@checkpoint:best(eval/val)"` |
| pass rate per template over steps; groups with no reward variance | `probe samples stats RUN --by step,scenario.template --measure pass_rate`; `--measure zero_variance_share` |
| did async staleness hurt | `probe samples stats RUN --by staleness_max --measure mean_reward,count` |
| the best checkpoint, with its base model, data, config, commit and parent | `probe checkpoint best RUN --metric eval/val` (highest wins: `--mode min` for a loss; `--from-evals` when the score is on the eval runs) |
| a run's tasks; one task, its samples, its reward at every step | `probe samples tasks RUN`; `probe samples task RUN TASK` |
| the result mix per step; where errors come from | `probe samples stats RUN --by step,result`; `--by host --where result=error` |
| what broke; one sample whole, its log, its tokens | `probe samples list RUN --result error`; `probe samples show`, `logs`, `tokens` |
| text in responses, turns or logs | `probe samples list RUN --grep "Traceback"` |
| attempts still running but gone quiet | `probe samples list RUN --outcome in_flight --stale-after 10m` |
| weight versions and their checkpoints | `probe episodes weights RUN` |
| runs side by side | `probe samples stats RUN --run B --run C --by step` |

`probe samples export` writes samples whole, turns included, as JSONL or as
ATIF trajectories (Harbor's shape), and can record the output as a dataset's
next version made by the run (an RFT-SFT set: only the passed training
samples, `--result passed --split train`; check the count before recording it). Text output is cut at 4 KiB
except `show`.

## 8. PUBLISHING

Only when the researcher explicitly asks to mark, publish or approve. What
gets published is an immutable **experiment version** (a manifest of its runs)
plus results pinned as artifact versions. There is no run-level "official"
flag; never invent one.

1. `entity(view="reproduce")` on each candidate run: check question and config, that `env_ref` resolves (`missing: ["execution_record"]` = no snapshot, not reproducible), and that `run.code_state.is_warning` is false (when true, its `text` and `fix` say what is wrong) with no `pending_code_diff` or `pending_code_bytes` in `completeness.missing`.
2. `entity(view="versions")` on the experiment: if a version already covers this set, do not mint a second.
3. Present the exact experiment + asset versions and get explicit approval for that set. Metrics and exit status are not approval.
4. `probe artifact version-add` per approved asset, then mint it with `probe experiment freeze` and a label, and report the version.

Never decide on a `partial` view - §7.

## 9. RECIPES

### Data processing steps

Data prep (building tasks, filtering, dedup, relabeling, splitting) is a step on the project, never a run. One
`probe dataset add OUT --name N --from IN --step "dedup v2"` per output, after
it is written: `--from` names each exact input version (repeat it for several),
`--step` names what the step does and its version. It files under the project
that made the inputs; `--project P` when they come from a source or from
different projects. Thresholds chosen and rows dropped go in `--note`:
deletions are provenance, not housekeeping. The same data again records
nothing. Runs are for training and evals.

### Provisioning

The machine a training run got goes on THAT run, as `probe run outside-ids` keys
(`gcp_zone`, `gcp_machine_type`) in its `foreign_keys`.

**`foreign_keys` is ONLY for what the lineage vocabulary cannot say**
(`consumes` `produces` `evaluates_on` `forked_from` `resumed_from`
`retried_from` `branched_from` `promoted_to` `derived_from` `supersedes`
`informed_by`) - a relaunch after a crash is a retry child of the run, not a key.

## 10. PLANS

A plan file's line 1 is `Status: draft` or `Status: approved <YYYY-MM-DD>`, line 2 `Project: <slug>`;
under `## Steps` use at most 10 `###` steps with `Stage: <key>`, `Type: <type>`, `Done when:`. Side sections use `##`.
Match `Done when:` to `setup`, `data`, `training`, `evaluation`, `analysis`, `report` or `other`.
Work for a step starts: pass its stage. A step is done only when its `Done when` is met: say how, and name the
run or checkpoint that shows it.

```bash
probe plan save research-plans/2026-11-27-rl.md        # again after each edit or approval
probe plan list                                         # every project's plan: file, state, stages by status
probe plan show --project folding                       # keys, status, done-when
probe exec --project folding --stage training --name "Longer training" -- python train.py   # or: probe run set <run> --stage training
probe plan update training --project folding --status complete \
  --note "reward 0.81 > 0.8 at 20k steps" --evidence run:<run id>
```

```python
probe.init(project="folding", experiment="ppo-sweep", question="does PPO reach 0.8?", stage="training")
```

## 11. WHAT COUNTS AS ML WORK

ML work is work on a model: training it, evaluating it, the data it learns from,
or the research behind it. That includes fine-tuning, RL, benchmarks, ablations,
their scripts, configs and launches, labeling and splitting data, checking it for
leaks, plots, notebooks and comparing runs. A session can hold both kinds: record
the ML part only.

Setup - note it, never log it:
- installs, drivers, CUDA, containers, renting machines, cluster or GPU access,
  and, in a repo that trains or evaluates models, its CI fixes and dependency
  bumps
- no project, run or artifact for it. What tripped you up (a pinned version, a
  driver fix, a zone with no GPUs) gets one short line (`edit-notes`): in the
  notes of the project it serves once that exists, or in the team note when it
  holds across projects
- fetching a dataset or a base checkpoint is not setup: the run records it as an
  input when it reads it

Not ML work - record nothing:
- product code that only calls a model (UI, API routes, CSS)
- CI, deploys, releases, dependency bumps of product code
- typos, dotfiles, product docs, tests unrelated to a model
- work on Probe's own code (its CLI, SDK, server or plugins) - using Probe in ML work is not this
