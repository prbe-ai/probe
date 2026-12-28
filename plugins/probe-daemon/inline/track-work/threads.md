# Kanban threads

Keep one thread per research question in its project. Act without being asked, unless the researcher opts out.

## Find it

- At start, resume or project switch: `probe thread list --project P`. Follow "more" for Open and In progress.
- Match by meaning. Read likely matches: `probe thread get THREAD`. Check earlier attempts, people and links.
- Check past answers: `probe thread list --project P --status resolved --query WORD`.
- Reuse the same thread across sessions. Before creating, refresh the list if another agent could have filed it. If lookup fails, don't guess.
- Related but distinct: add `--link thread:ID`. Never merge or delete. Ask the researcher to remove mistakes or secrets.

## File it

File unexplained results, reproducible weaknesses and concrete ideas worth pursuing as soon as they surface, even in passing.
Skip routine plan steps, decisions, setup trouble, passing speculation, non-ML work and questions answered on the spot.

`probe thread add --project P --kind KIND --title 'TITLE' --description 'NEXT STEP' --link run:RUN --key KEY`

- KIND: `question`, `problem` (shown to be wrong) or `idea` (something to try).
- Under 12 words a teammate can understand. Give the next step in one or two sentences.
- Omit `--link` without evidence. KEY: project slug and specific question. Reuse only for the identical write.
- Leave unassigned unless asked. Use `--assign me` only for an explicit commitment.
- If speaking to the researcher, mention a new thread once with its link when available.

## Follow the work

- Open for later. When investigation starts, even on a new card: `probe thread set THREAD --status in_progress --version N`.
- Each distinct try, failures too: `probe thread attempt THREAD --text 'WHAT HAPPENED' --link run:RUN`. Link a sweep once by experiment.
- If another person, agent or job is still working, keep it active. A failed try, silence or a chat ending alone changes nothing.
- When work is explicitly paused with nobody continuing, leave the next step and return it to Open.
- New evidence overturns an answer: reopen the same thread and explain why. Move it to In progress if investigating.
- To explain: `probe thread comment THREAD --text 'TEXT'`. To reopen or pause: `probe thread set THREAD --status open --version N`.
- Resolve only with an answer: `probe thread resolve THREAD --result 'THE ANSWER' --version N`. No effect can settle it. A finished job or disputed result cannot.
- At handoff or wrap-up, check touched threads against the latest work. Skip unchanged states and recorded tries.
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
