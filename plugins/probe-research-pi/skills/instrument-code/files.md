# Files, code and text Probe saves or holds back

## What is saved when a run ends

It ends when it finishes, crashes, or is killed.

- **Files it made or changed** in its folder, as `outputs/PATH`. Left out: `.git`, `.venv`, `node_modules`, caches, files named like keys (`.env`, `*.pem`), and in a home folder everything that starts with a dot.
- **What it printed**, from `import probe` on: the first 2 MB and the last 8 MB. Read it with `probe run logs RUN`, again for more. A notebook's output is not kept. Under `probe exec` with `torchrun`, the processes on that machine share one log; other machines keep their own.
- **Nothing**, when the whole container or job step dies at once. There, write to a bucket or mounted disk as you go.

## Big files

- Up to 64 MB goes up when the run ends. Probe spends at most 120 s looking at files (`PROBE_CAPTURE_BUDGET_SEC`).
- 64 MB to 5 GB goes up after the run closes and counts as team storage. Before deleting the machine, `probe outbox status` must exit 0 with `waiting` 0. Only the first 16 MB is checked for secrets, so keep them out.
- In a container or cluster job those files never go up: Probe keeps only the path and size, like anything over a limit. Write checkpoints to a bucket or mounted disk.

## Add a file yourself

| File | Command |
|---|---|
| Outside the run's folder, or with a name you choose | `probe.log_artifact("NAME", path="PATH")` |
| A checkpoint | Also `step_index=STEP`, needed to resume. Only `.ckpt`, `.safetensors`, `.pt`, `.pth` count |
| Already in a bucket | `probe.log_artifact("NAME", uri="s3://...")` |
| No file, only facts | `probe.log_artifact("NAME", has_bytes=False, meta={...})`. With the name alone, Probe sends the file of that name, if any |

Runs sharing a folder at the same time: Probe can't tell whose files are whose, saves none and warns. Give each its own: `outputs="results/SEED"`, also on `probe exec`.

## Leave files out

- Some paths (data, checkpoints): list them in `.probeignore` at the repository's top, written like `.gitignore`, or in `PROBE_IGNORE`. It covers code, outputs and files read. `!` puts one back.
- All outputs: `probe.init(capture_outputs=False)` or `PROBE_CAPTURE_OUTPUTS=0`.
- The log: `PROBE_CAPTURE_LOG=0`. A run that is killed then saves nothing.
- Files read: `probe.init(capture_reads=False)` or `PROBE_CAPTURE_READS=0`.
- The list of files written: `PROBE_CAPTURE_WRITES=0`.

## Your code

- Saved as your last pushed commit plus one diff. No git: no code, and the run says "code not tracked".
- Not stored, only named: new or binary files over 1 MB, text changes over 1 MB, and files git ignores.

## Text was hidden

Probe hides text that looks like a key, and says once which field and why.

- Not a key? Start the job again with `PROBE_KEEP_SECRETS="WHY"`, or `probe.init(keep_secrets="WHY")`. On a `probe` command: `--keep-secrets "WHY"`.
- That run's text is then stored as is, for the whole team to read, with your reason. Never put the hidden text there.
- Always hidden: a Harbor task's `env`, Miles' environment variables and ART's API key.

## A file was held back

A code or output file is held back when its contents, name or path look like a key. The rest goes up. The run's warning and `probe run check RUN` name the file and its lines, never the key.

- **Not a key:** `probe run allow-file RUN PATH --why "WHY"` sends it. For a committed code file it can add a line to `.probeallow`, and says so: commit that, and later runs send the file too, until its contents change. Every held file of a run: `PROBE_KEEP_SECRETS="WHY"` on the job. Code in a key folder (`secrets/`, `.ssh/`) only goes with `allow-file`. Tell the researcher.
- **A real key:** move it to an environment variable or a file git ignores. Tell the researcher to replace the key.
- **Leave it out for good:** `probe run allow-file RUN PATH --skip`, also when the file is gone.
- Never rename it, reword it or put it in `.probeignore` to get past the check.

## What the run read

Probe records each file the run opens and links it to the run that made it.

- It sees `open`, `pathlib`, numpy, pandas, `torch.load`, PIL, pickle, `h5py`, `safetensors`, `pyarrow.parquet` and `pyarrow.memory_map`.
- It doesn't see `pyarrow.dataset`, feather or sqlite. Add those: `run.use_dataset("dataset:NAME@V")` or `run.use_checkpoint("checkpoint:RUN@best")`. For another file, `probe lineage add --source run:RUN --relation consumes --target artifact:ID`.
- `Client.run(...)` records reads only with `capture_reads=True`.
- A wrong link: `probe lineage remove`, then add the right one.
- A Probe daemon records this chat? It owns these links: `probe ask --writer "LINK OR FIX"`.

## A config file names the data or the model

Name those lines once, each with its role, and pass the file. Probe links them on every run.

```python
probe.init(
    config_file="run.yaml",
    config_inputs={"inputs.datasets.*": "train", "inputs.model": "init"},
)
```

- `*` is any key at that level.
- Roles: `train`, `validation`, `test`, `eval`, `init`, `tokenizer`, `other`.
- Put it in the team's job tool, if any: `probe exec` takes both (`probe exec --help`). Or set `PROBE_CONFIG_FILE` and `PROBE_CONFIG_INPUTS` (JSON) and pass them to the job as you pass `PROBE_RUN_ID`.
- Never name an output: a result, a summary, an archive path.
- After the first run, `probe run config RUN` lists what was linked, and `unresolved_inputs` what wasn't and why.

## Hide or show a run later

- At launch: `probe exec --name 'TITLE' --hidden --no-email-alerts -- CMD`. You still get its alerts; no one gets an email.
- `probe run set RUN --hidden` or `--no-hidden`. It leaves the lists; nothing is deleted.
- `probe run set RUN --no-email-alerts` or `--email-alerts`. Only for runs you started.
- `probe experiment set EXPERIMENT --hidden` hides an experiment and its runs. `--no-hidden` shows them again, except runs hidden on their own.
