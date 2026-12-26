# Threads

A thread is one open question, problem or idea, with everything people tried on it. It stays open until there is an answer.

## When to open one

- Yes: a result nobody can explain. A problem you can show but won't fix now. An idea to test later. A question the researcher leaves for later.
- No: a step of the plan. A choice (`probe decision add`). Something you answer in this chat. Setup trouble. Work that isn't ML.
- Don't ask first. Tell the researcher in one line, with its link if Probe printed one.

## Look first, every time

`probe thread list --project P --status open`, then `probe thread list --project P --status in_progress`. Read every title. Judge by meaning, not words.

- Same question: add to that thread. Never open a second.
- Close, but another question: open yours, and add `--link thread:ID` to name the other.
- Answered before? `probe thread list --project P --status resolved --query WORD`. If you doubt the answer, reopen it: `probe thread set THREAD --status open --version N`, and say why in a comment.

## Open it

`probe thread add --project P --kind KIND --title 'THE QUESTION' --description 'WHAT TO TRY NEXT' --link run:RUN --key KEY`

- KIND: `question`, `problem` (it is wrong and you can show it) or `idea` (something to test).
- Title: under 12 words. A teammate who never saw this chat understands it.
- Description: the next thing to try, one or two sentences.
- Link what made you ask: the run, the dataset, the episode.
- KEY: 3 to 5 words of the question, joined by `-`. The same key never makes a second thread.
- `--assign me` only if the researcher said they will do it.

## Work on it

1. `probe thread get THREAD`. Read what was tried. Don't repeat it.
2. `probe thread set THREAD --status in_progress --version N`. N is the version `get` shows.
3. After each try, the failed ones too: `probe thread attempt THREAD --text 'WHAT YOU DID AND SAW' --link run:RUN`
   - One attempt is one try. For a sweep, link the experiment, not each run.
   - Only what happened. A plan for later goes in the description.
4. Anything else: `probe thread comment THREAD --text 'TEXT'`

Never change a teammate's words: add an attempt or a comment.

## Close it

`probe thread resolve THREAD --result 'THE ANSWER, ONE SENTENCE' --version N`

- Only when the question is answered. "It makes no difference" is an answer. A run that ended is not.
- The researcher isn't convinced: leave it open.
- A duplicate: `--result 'Same question as thread:ID'`.
- Opened by mistake, or holds a secret: ask the researcher, then `probe thread delete THREAD`.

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

## When Probe answers

- Someone changed it: `probe thread get THREAD`, then again with the new version.
- Queued: it is saved and will be sent. Don't repeat it.
- Threads off: don't try again. Put the question in the note of its experiment or project (`edit-notes`).
