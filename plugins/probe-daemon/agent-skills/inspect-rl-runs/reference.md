# inspect-rl-runs: every read, on every surface

MCP: the `episodes` tool, `view=` the read. CLI: a `probe` command, most in its episodes group (`--json` prints the
server's answer). SDK: a `Client` method. Arguments use the ladder's names everywhere: `run`, `step`, `split`,
`task`, `episode` (the key), `rollout` (a running rollout's `attempt_id`, from `live`), `branch` (its `sample_id`),
`turns` (`"a-b"`, `b` excluded). A view missing an argument it needs says which.

| Read | MCP `episodes` view (arguments) | CLI | SDK |
|---|---|---|---|
| A step's episodes (the match count: `matched_count`, set only when filtered or searched) | `list` (`run`; `step` default latest, `split`, `group_by`, `cursor`, `limit`; `filter`, `task`, `search`, `snapshot` as the page's `query` names them) | `probe episodes list RUN --step N` | `list_episodes(run_id, step=, split=, group_by=, filter_id=, task_key=, search=, evidence_snapshot=)` |
| Every step's episodes, newest first | `list` (`run`, `step="all"`; `split`, `filter`, `task`) | none: MCP or SDK | `list_all_episodes(run_id, split=, filter_id=, task_key=)` |
| A step's tasks, as the Episodes tab ranks them (the match count: `matching_episodes`) | `step_tasks` (`run`; `step`, `split`, `filter`, `search`, `task_search`, `mixed_only`, `snapshot`) | none: MCP or SDK | `list_episode_tasks(run_id, step=, split=, filter_id=, search=, name_search=, show_mixed_only=, evidence_snapshot=)` |
| A part's tasks over the whole run, worst first | `task_list` (`run`; `split` train or eval, `sort`, `filter` an outcome, `search`) | `probe episodes tasks RUN --part train` (`--sort`, `--outcome`, `--search`) | `list_episode_task_totals(run_id, part=, sort=, outcome=, search=)` |
| One task's rows per step and writing: `data_epoch`, `at` (on `time_source`'s clock), counts | `task_history` (`run`, `task` its `task_list` key, `split`) | `probe episodes task-history RUN KEY --part train` | `get_episode_task_history(run_id, task_key, part="train")` (rows only with `part`) |
| One episode (an outline: each message cut to 300 characters; `text` sets it, 0 whole; `agents`: each rollout's agent) | `episode` (`run` + `episode` and `step`, or `run` + `branch`; `text`) | `probe episodes episode RUN EPISODE --step N`, or `RUN --branch BRANCH` (`--text N`) | `get_episode(run_id, episode_key, step=, text=300)`, `get_branch_episode(run_id, branch_id, text=300)` (whole without `text`) |
| Branch rows, filtered or searched | `branches` (`run`; `step`, `result`, `reward`, `split`, `where`, `include`, `grep`) | `probe episodes branches RUN --step N --grep TEXT` | `list_branches(run_id, step=, result=, grep=)` |
| One branch whole | `branch` (`branch`) | `probe episodes branch BRANCH` | `get_branch(branch_id)` |
| Some turns of a branch | `branch` (`branch`, `turns="a-b"`) | `probe episodes branch BRANCH --turns a-b` | `get_branch_turns(branch_id, start=, end=)` (at most 50; `next_start`) |
| Why a rollout failed | `verdict` (`branch`) | `probe episodes verdict BRANCH` | `get_branch_verdict(branch_id)` |
| Why a step's rollouts failed | `failures` (`run`, `step`, `split`) | `probe episodes failures RUN --step N` | `get_step_failures(run_id, step=, split=)` |
| Test or grader output | `logs` (`branch`) | `probe episodes logs BRANCH` | `get_sample_log(branch_id)` |
| Per-token logprobs | `tokens` (`branch`, `start`, `end`) | `probe episodes tokens BRANCH --start A --end B` | `get_branch_tokens(branch_id, start=, end=)` |
| Where it ran | `hardware` (`branch`) | `probe episodes hardware BRANCH` | `get_branch_hardware(branch_id)` |
| Grouped measures | `stats` (`run`; `by` e.g. `step`, `result`, `error_reason`; `measure` e.g. `mean_reward`, `pass_rate`, `count`, `zero_variance_share`; `pass_rule`, `where`, `split`, `include`) | `probe episodes stats RUN --by step --measure mean_reward --measure pass_rate` | `get_sample_stats(run_id, by=, measure=)` |
| Did every rollout arrive | `capture` (`run`) | `probe episodes capture RUN` | `get_sample_capture(run_id)` |
| Running now, slow, hung, failing | `live` (`run`; `state`, `hung_after`) | `probe episodes live RUN` (`--failing`, `--hung`) | `list_live_rollouts(run_id)` |
| A running rollout's turns so far | `live_turns` (`run`, `rollout`, `after`) | a live watch: `probe episodes tail RUN ROLLOUT --timeout 60` streams the producer's turns until the rollout ends | `list_live_turns(run_id, rollout_id, after=)` |
| The run's tasks | `tasks` (`run`; `split`, `where`) | `probe episodes tasks RUN` | `list_sample_tasks(run_id)` |
| One task | `task` (`run`, `task`) | `probe episodes task RUN TASK` | `get_sample_task(run_id, task_id)` |
| A task's branches | `task_branches` (`run`, `task`) | `probe episodes task RUN TASK --branches` | `list_task_branches(run_id, task_id)` |
| A task's reward by step | `curve` (`run`, `task`; `measure`) | `probe episodes task RUN TASK --curve` | `get_task_curve(run_id, task_id)` |
| One task across steps or checkpoints | `compare` (`task`, `at`) | `probe episodes compare --task TASK --at RUN@step:0 --at RUN@step:40` | `compare_samples(task_id, at)` |
| Weight versions | `weights` (`run`) | `probe episodes weights RUN` | `list_weight_versions(run_id)` |
| Best checkpoint | `best_checkpoint` (`run`, `metric`; `mode`) | `probe checkpoint best RUN --metric KEY` | `get_best_checkpoint(run_id, metric)` |
| Per-rollout metrics | `points` (`run`; `metric`, `split`, `by`; or `branch`) | `probe episodes points RUN --key KEY` | `get_sample_point_series(run_id, key)`, `get_sample_points(branch_id)` |
| Per-rollout metrics arrived | `points_capture` (`run`) | `probe episodes points RUN --capture` | `get_sample_points_capture(run_id)` |
| Many branches for code | none: use the CLI or SDK | `probe episodes export RUN --out FILE --step N` writes every page; a file write, so the daemon profile runs it only when the researcher directs it; never `--register-dataset` unasked | `export_branches(run_id, step=)`: one page, follow `next_cursor` to the end |
| Run metrics (the training curves) | the `metrics` tool, `mode="series"` (`run_ids` as run UUIDs, `keys` from the page's `visible_metrics`) | `probe metrics wide RUN --key KEY` | `get_metrics_wide(run_id, key=[...])` |
| The run's metric keys (when the page names none) | the `entity` tool, `view="metrics"` (`refs` the run) | `probe run series RUN` | `run_series(run_id)` |
