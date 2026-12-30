# Kanban commands

## Find it

- List: `probe thread list --project P`. Follow "more" for Open and In progress.
- Match by meaning. Read likely matches: `probe thread get THREAD`. Check comments, people and links.
- Check past answers: `probe thread list --project P --status resolved --query WORD`.
- Before creating, refresh the list if another agent may have filed it. If lookup fails, don't guess.
- Related but distinct: add `--link thread:ID`. Never merge or delete. Ask the researcher to remove mistakes or secrets.

## File it

`probe thread add --project P --title 'TITLE' --text 'NEXT STEP' --link run:RUN --key KEY`

- Under 12 words a teammate can understand. Next step: 1-2 sentences.
- Omit `--link` without evidence. KEY: project slug and specific question. Reuse only for the same write.
- Working on it now: `--status in_progress`. It assigns your researcher. Others only if asked.
- If speaking to the researcher, mention a new thread once with its link.

## Follow the work

- Tries and discussion: `probe thread comment THREAD --text 'TEXT' --link run:RUN`. Link sweeps once by experiment.
- `[Probe] Message from ... in thread`: already there. Don't repeat it.
- To reopen or pause: `probe thread set THREAD --status open --version N`.
- Resolve: `probe thread resolve THREAD --text 'THE ANSWER' --version N`.
- Latest N: `probe thread get THREAD`. On conflict reread and reconsider. Keep others' work, assignments and order.
- Queued: don't repeat. No thread support: use project or experiment notes. Never claim unsaved changes.

## Links

As Probe prints it.

| To link | Write | Find it |
|---|---|---|
| Run, experiment | `run:RUN`, `experiment:E` | `probe run list`, `probe experiment list` |
| Queued job | `job:RUN/slurm/8123` | `probe compute queue` |
| Dataset | `dataset:NAME@3` | `probe dataset list` |
| Checkpoint | `checkpoint:RUN@step400` | `probe checkpoint list` |
| Episode | `episode:RUN/KEY@STEP` | `probe episodes list RUN` |
| Metric chart | `metric:RUN/model/train/loss` | `probe metrics latest RUN` |
| Paper, note, session, thread | `paper:ID`, `sub_note:ID`, `session:ID`, `thread:ID` | their lists |
| File, picture | `artifact:ID` | `probe artifact add FILE --project P` |
| Any of these, open in Probe | its address | |

Link only its subject or evidence.
