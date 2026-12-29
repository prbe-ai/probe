# Kanban commands

## Find it

- List: `probe thread list --project P`. Follow "more" for Open and In progress.
- Match by meaning. Read likely matches: `probe thread get THREAD`. Check earlier attempts, people and links.
- Check past answers: `probe thread list --project P --status resolved --query WORD`.
- Before creating, refresh the list if another agent could have filed it. If lookup fails, don't guess.
- Related but distinct: add `--link thread:ID`. Never merge or delete. Ask the researcher to remove mistakes or secrets.

## File it

`probe thread add --project P --kind KIND --title 'TITLE' --description 'NEXT STEP' --link run:RUN --key KEY`

- Under 12 words a teammate can understand. Give the next step in one or two sentences.
- Omit `--link` without evidence. KEY: project slug and specific question. Reuse only for the identical write.
- Use `--assign me` only for an explicit commitment.
- If speaking to the researcher, mention a new thread once with its link when available.

## Follow the work

- Log a try: `probe thread attempt THREAD --text 'WHAT HAPPENED' --link run:RUN`. Link a sweep once by experiment.
- To explain: `probe thread comment THREAD --text 'TEXT'`. To reopen or pause: `probe thread set THREAD --status open --version N`.
- Resolve: `probe thread resolve THREAD --result 'THE ANSWER' --version N`.
- Read the latest version N with `probe thread get THREAD`. On conflict reread and reconsider. Preserve others' work, words, assignments and order.
- Queued: don't repeat. No thread support: use project or experiment notes. Never claim an unsaved change.

## Links

Use the form Probe prints.

| To link | Write | Find it |
|---|---|---|
| Run, experiment | `run:RUN`, `experiment:E` | `probe run list`, `probe experiment list` |
| Queued job | `job:RUN/slurm/8123` | `probe compute queue` |
| Dataset version | `dataset:NAME@3` | `probe dataset list` |
| Checkpoint | `checkpoint:RUN@step400` | `probe checkpoint list` |
| Episode | `episode:RUN/KEY@STEP` | `probe episodes list RUN` |
| Chart of a metric | `metric:RUN/model/train/loss` | `probe metrics latest RUN` |
| Paper, note, session, other thread | `paper:ID`, `sub_note:ID`, `session:ID`, `thread:ID` | their lists |
| Any of these, open in Probe | its address | |

Link only what the question is about or what shows it.
