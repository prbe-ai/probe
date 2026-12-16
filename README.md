# Probe

Probe is an agent-native Weights & Biases alternative that helps AI researchers move faster. It
works with the coding agents that run your experiments: Claude Code, Codex, Cursor, pi and Kimi
Code. Keep working the way you do. From now on:

- You'll always know how any result was made.
- Your agent won't repeat what your team already tried.
- You can pick up any experiment where it left off, or hand it off.

Set it up from your coding agent. Paste this:

> Install Probe on this machine and its coding agents. Read https://platform.prbe.ai/install.md and follow it.

Or run `npx -y probe-research@latest` yourself. For a training script, `pip install probe-research` gives
you the Python SDK. To add only the skill that wires the SDK into training code:
`npx skills add prbe-ai/probe --skill instrument-code`.

[Website](https://www.useprobe.ai) · [Docs](https://docs.prbe.ai) ·
[PyPI](https://pypi.org/project/probe-research/) · [npm](https://www.npmjs.com/package/probe-research)

## Guides

- [Experiment tracking for Claude Code, Codex and Cursor](https://www.useprobe.ai/experiment-tracking-for-coding-agents)
- [Running ML experiments with coding agents](https://www.useprobe.ai/running-ml-experiments-with-coding-agents)
- [Experiment tracking for RL and post-training](https://www.useprobe.ai/rl-experiment-tracking)
- [An MCP server for ML experiment tracking](https://www.useprobe.ai/mcp-server-experiment-tracking)
- [Run and track a swarm of research agents](https://www.useprobe.ai/research-agent-swarms)
- [Experiment tracking for forecasting and pricing models](https://www.useprobe.ai/experiment-tracking-for-forecasting-and-pricing-models)

How Probe compares with [Weights & Biases](https://www.useprobe.ai/wandb-alternative),
[MLflow](https://www.useprobe.ai/compare/mlflow), [Comet](https://www.useprobe.ai/comet-alternative),
[ClearML](https://www.useprobe.ai/clearml-alternative), [Trackio](https://www.useprobe.ai/compare/trackio)
and [building your own](https://www.useprobe.ai/compare/build-your-own).

## MCP server

Your coding agent can read your team's runs, metrics and notes through Probe's hosted MCP
server. It only reads.

```
https://mcp.prbe.ai/mcp
```

In Claude Code:

```bash
claude mcp add --transport http probe https://mcp.prbe.ai/mcp
```

Then run `/mcp` in Claude Code and sign in. The `probe@probe` plugin wires it in for you.
The tools are listed at [docs.prbe.ai/agents/mcp](https://docs.prbe.ai/agents/mcp).

## This repository

This repository is a **CI-generated distribution mirror**. Nobody commits
here: every commit is pushed by the release pipeline of Probe's private
monorepo, and the entire tree is derivable from that repo at any commit.
Pull requests and hand-pushed commits are not accepted — the next sync would
overwrite them.

What it serves:

- **Claude Code / Codex plugin marketplace** — `probe@probe`
  (experiment-tracking skills + read-only MCP wiring),
  `probe-daemon@probe` (the daemon profile: the Probe daemon
  records and reads, installed by `probe wizard` in place of `probe@probe`) and
  `probe-tap@probe` (client-sanitized transcript capture).
  Installed plugins update from this repo's `main`. pi installs the
  `plugins/probe-research-pi` package from this repo's root `package.json`, and
  Kimi Code installs these plugins from a checkout of it.
- **`skills/instrument-code`** — the skill that wires the Probe SDK into training
  code, on its own, for `npx skills add` (rendered from the `probe@probe` plugin).
- **`client-version.json`** — the version/staleness advisory manifest the
  Probe backend reads over GitHub raw.
- **`CHANGELOG.md`** and the [Releases](../../releases) page — the public
  release record for the `probe-research` CLI/SDK
  ([PyPI](https://pypi.org/project/probe-research/),
  `npx -y probe-research@latest` on npm).

Issues and contributions: the source of truth is private; report problems via
your Probe contact or the support channels on the site above. Licensed under
Apache-2.0 (see LICENSE).
