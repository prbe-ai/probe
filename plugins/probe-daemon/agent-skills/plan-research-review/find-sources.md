# Find what already exists

Do all six before you think about how to build anything.

1. **The papers' code.** Look at the link in the paper (abstract, footnotes, appendix), its arXiv, OpenReview or journal page, its Hugging Face paper page, the authors' GitHub and lab pages, `gh search repos "METHOD"`, and a web search. Say if it is official or third-party. A partial repo is still the starting point.
2. **Libraries.** For each standard operation (alignment, metric, sampler, file format, architecture), use the field's trusted package. Name the package, version and function.
3. **This repo.** Code, configs, data loaders, eval scripts, and its docs: README, `CLAUDE.md`, `AGENTS.md`, lit reviews, design and setup notes.
4. **The team's work in Probe.** Projects, runs, files and notes on the same method, dataset or metric: `probe ask 'QUESTION'` where the daemon records, with `--wait` when you can't plan without the answer; else the MCP's `search`. Probe is off? Say you could not check, never that none exists.
5. **What changed since the paper.** Follow-ups, errata, and the repo's issues ("can't reproduce", "results differ", "bug in").
6. **Related papers nobody named.** `find_papers` (where the daemon records: `probe paper find 'WHAT THE PAPER SHOULD SAY'`). Search once, then look for papers similar to each named one and the papers that cite them. About five calls: they use the team's weekly web-call allowance.

One line per related paper: its claim, the map row it would change (none: drop it), its code, and whether results still compare to the target number. Using one is a question for the researcher: proposed, never built, after the reproduction.

## Clone and read the code

```bash
gh api repos/OWNER/REPO --jq .size     # KB; over 1,000,000 (1 GB), ask first
D=~/.cache/probe/research-refs/OWNER__REPO
[ -d "$D/.git" ] || git clone --quiet --no-checkout https://github.com/OWNER/REPO "$D"
git -C "$D" fetch --quiet --tags origin
git -C "$D" tag --sort=-creatordate | head
git -C "$D" log --oneline -3 --until=PAPER_DATE origin/HEAD
```

Pin the commit that produced the paper's numbers: a release or a tag named after the paper, else the last commit before the paper's date. Read that commit in a folder of its own:

```bash
W="$D@SHA"; [ -d "$W" ] || git -C "$D" worktree add --quiet --detach "$W" SHA
```

- Read the training and eval scripts and configs that made the paper's tables, not only the model file.
- Today's default branch changes a default the pinned commit sets? That is a Conflict.
- A submodule is a source too: `git -C "$D" ls-tree SHA PATH` gives its commit, `.gitmodules` its URL. Pin it the same way. Never `--recurse-submodules`: it can run code.
- Keep clones outside the project. Can't write files (plan mode)? `gh api repos/OWNER/REPO/contents/PATH?ref=SHA`.
- Write down each license.
