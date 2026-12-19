# inspect-rl-runs: every read, on every surface

MCP: the `samples` tool, or the `episodes` tool for what only RL training has (episodes, live rollouts, weights);
`view=` the read. CLI: a `probe` command, most in its `samples` or `episodes` group (`--json` prints the
server's answer). SDK: a `Client` method. Arguments use the ladder's names everywhere: `run`, `step`, `split`,
`task`, `episode` (the key), `rollout` (a running rollout's `attempt_id`, from `live`), `sample` (its `sample_id`),
`turns` (`"a-b"`, `b` excluded). A view missing an argument it needs says which. Every read whose row below names
`split` takes eval samples too (`split` `eval`); without it `episodes` views `list` and `step_tasks` read every
split, most others train. `task`'s totals are train only.

| Read | MCP view (arguments): the `samples` tool unless it says `episodes` | CLI | SDK |
|---|---|---|---|
| A step's episodes (the match count: `matched_count`, set only when filtered or searched) | `episodes` view `list` (`run`; `step` default latest, `split`, `group_by`, `cursor`, `limit`; `filter`, `task`, `search`, `snapshot` as the page's `query` names them) | `probe episodes list RUN --step N` | `list_episodes(run_id, step=, split=, group_by=, filter_id=, task_key=, search=, evidence_snapshot=)` |
| Every step's episodes, newest first | `episodes` view `list` (`run`, `step="all"`; `split`, `filter`, `task`) | none: MCP or SDK | `list_all_episodes(run_id, split=, filter_id=, task_key=)` |
| A step's tasks, as the Episodes tab ranks them (the match count: `matching_episodes`) | `episodes` view `step_tasks` (`run`; `step`, `split`, `filter`, `search`, `task_search`, `mixed_only`, `snapshot`) | none: MCP or SDK | `list_episode_tasks(run_id, step=, split=, filter_id=, search=, name_search=, show_mixed_only=, evidence_snapshot=)` |
| A part's tasks over the whole run, worst first | `task_list` (`run`; `split` train or eval, `sort`, `filter` an outcome, `search`) | `probe samples tasks RUN --part train` (`--sort`, `--outcome`, `--search`) | `list_episode_task_totals(run_id, part=, sort=, outcome=, search=)` |
| One task's rows per step and writing: `data_epoch`, `at` (on `time_source`'s clock), counts | `task_history` (`run`, `task` its `task_list` key, `split`) | `probe samples task-history RUN KEY --part train` | `get_episode_task_history(run_id, task_key, part="train")` (rows only with `part`) |
| One episode (an outline: each message cut to 300 characters; `text` sets it, 0 whole; `agents`: each rollout's agent) | `episodes` view `show` (`run` + `episode` and `step`, or `run` + `sample`; `text`) | `probe episodes show RUN EPISODE --step N`, or `RUN --sample SAMPLE` (`--text N`) | `get_episode(run_id, episode_key, step=, text=300)`, `get_sample_episode(run_id, sample_id, text=300)` (whole without `text`) |
| Sample rows, filtered or searched | `list` (`run`; `step`, `result`, `reward`, `split`, `where`, `include`, `grep`) | `probe samples list RUN --step N --grep TEXT` | `list_samples(run_id, step=, result=, grep=)` |
| One sample whole | `show` (`sample`) | `probe samples show SAMPLE` | `get_sample(sample_id)` |
| Some turns of a sample | `show` (`sample`, `turns="a-b"`) | `probe samples show SAMPLE --turns a-b` | `get_sample_turns(sample_id, start=, end=)` (at most 50; `next_start`) |
| Why a rollout failed | `verdict` (`sample`) | `probe samples verdict SAMPLE` | `get_sample_verdict(sample_id)` |
| Why a step's rollouts failed | `failures` (`run`, `step`, `split`) | `probe samples failures RUN --step N` | `get_step_failures(run_id, step=, split=)` |
| Test or grader output | `logs` (`sample`) | `probe samples logs SAMPLE` | `get_sample_log(sample_id)` |
| Per-token logprobs | `tokens` (`sample`, `start`, `end`) | `probe samples tokens SAMPLE --start A --end B` | `get_sample_tokens(sample_id, start=, end=)` |
| Where it ran | `hardware` (`sample`) | `probe samples hardware SAMPLE` | `get_sample_hardware(sample_id)` |
| Grouped measures | `stats` (`run`; `by` e.g. `step`, `result`, `error_reason`; `measure` e.g. `mean_reward`, `pass_rate`, `count`, `zero_variance_share`; `pass_rule`, `where`, `split`, `include`) | `probe samples stats RUN --by step --measure mean_reward --measure pass_rate` | `get_sample_stats(run_id, by=, measure=)` |
| Did every rollout arrive | `capture` (`run`) | `probe samples capture RUN` | `get_sample_capture(run_id)` |
| Running now, slow, hung, failing | `episodes` view `live` (`run`; `state`, `hung_after`) | `probe episodes live RUN` (`--failing`, `--hung`) | `list_live_rollouts(run_id)` |
| A running rollout's turns so far | `episodes` view `live_turns` (`run`, `rollout`, `after`) | a live watch: `probe episodes tail RUN ROLLOUT --timeout 60` streams the producer's turns until the rollout ends | `list_live_turns(run_id, rollout_id, after=)` |
| The run's tasks | `tasks` (`run`; `split`, `where`, `task` one) | `probe samples tasks RUN --split eval` | `list_sample_tasks(run_id, split=, task=)` |
| One task (its totals: train; eval: `tasks` with `split` `eval` and `task`) | `task` (`run`, `task`) | `probe samples task RUN TASK` | `get_sample_task(run_id, task_id)` |
| A task's samples | `task_samples` (`run`, `task`; `split`) | `probe samples task RUN TASK --samples --split eval` | `list_task_samples(run_id, task_id, split=)` |
| A task's reward by step | `curve` (`run`, `task`; `measure`, `split`) | `probe samples task RUN TASK --curve --split eval` | `get_task_curve(run_id, task_id, split=)` |
| One task across steps or checkpoints | `compare` (`task`, `at`; `split`) | `probe samples compare --task TASK --at RUN@step:0 --at RUN@step:40` (`--split`) | `compare_samples(task_id, at, split=)` |
| Weight versions | `episodes` view `weights` (`run`) | `probe episodes weights RUN` | `list_weight_versions(run_id)` |
| Best checkpoint | `best_checkpoint` (`run`, `metric`; `mode`) | `probe checkpoint best RUN --metric KEY` | `get_best_checkpoint(run_id, metric)` |
| Per-rollout metrics | `points` (`run`; `metric`, `split`, `by`; or `sample`) | `probe samples points RUN --key KEY` | `get_sample_point_series(run_id, key)`, `get_sample_points(sample_id)` |
| Per-rollout metrics arrived | `points_capture` (`run`) | `probe samples points RUN --capture` | `get_sample_points_capture(run_id)` |
| Many samples for code | none: use the CLI or SDK | `probe samples export RUN --out FILE --step N` writes every page; a file write, so the daemon profile runs it only when the researcher directs it; never `--register-dataset` unasked | `export_samples(run_id, step=)`: one page, follow `next_cursor` to the end |
| Run metrics (the training curves) | the `metrics` tool, `mode="series"` (`run_ids` as run UUIDs, `keys` from the page's `visible_metrics`) | `probe metrics wide RUN --key KEY` | `get_metrics_wide(run_id, key=[...])` |
| The run's metric keys (when the page names none) | the `entity` tool, `view="metrics"` (`refs` the run) | `probe run series RUN` | `run_series(run_id)` |
