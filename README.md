# cMRI

**Codebase MRI: look inside your codebase, not just at it.** · [한국어](README.ko.md)

When you build with AI, builds get slower, the same mistakes come back, and code nobody uses piles up. cMRI is a Claude Code plugin that reads your **session history** and your **entire codebase** together, finds the causes, and ranks what to fix first by impact and risk.

The skill instructions are written in Korean. Reports are written in the language you use.

## What it finds

|Scan|Questions it answers|
|---|---|
|**Resources** `resources`|Why did I run out of memory? What is holding my machine up?|
|**Latency** `latency`|What was Claude waiting for? What could be 10x faster?|
|**Recurring failures** `failure-evals`|Why does the same mistake keep happening? Do my instructions actually help?|
|**Slop** `slop`|Where are the tests that cannot fail, the empty wrappers, the triplicated logic?|
|**Cost** `cost`|Which code costs money or makes users wait?|

## Results from real projects

These numbers come from auditing our own production projects in December 2026. cMRI packages the method used in that audit. Project names are left out.

### Cost and performance

|What changed|Before|After|Change|How it was measured|
|---|--:|--:|--:|---|
|API calls from a hidden browser tab, per hour|144|0|-100%|Real timer code on a simulated clock|
|Detail reads during 100 progress events|101|1|-99%|Counted calls|
|External place searches in one map session|96|6|-94%|Counted calls, simulated response times|
|Tokens read by one background usage check|54,386|3,636|-93%|Real CLI, one run each|
|HTML for an 11,000-row list page, uncompressed|53.3 MB|4.9 MB|-91%|Same data, local production build|
|Same page, gzip|1,309 KB|423 KB|-68%|Same data, local production build|
|Time to open that page|9.6 s|0.7 s|-93%|Local headless browser, one run each|
|External API calls for one region-wide query|235|47|-80%|Counted for a fixed data set|
|Billed minutes for a scheduled job, per month|about 330|about 120|-64%|Calculated from 30 days of run times|
|Cache commands per 15-second poll|14|7|-50%|Counted commands|
|Rows read for a leaderboard with 2,000 players|4,050|2,100|-48%|Calculated from the query plan|
|SQL statements per poll on a live screen|45|24|-47%|Counted in an in-memory database|

Fixes can cost something too. One region-wide query silently returned 40 of 47 regions because it hit a rate limit. It now returns all 47, but the first uncached load went from 0.2 s to 11.7 s in the same simulated test.

### Developer waiting time

|What changed|Before|After|
|---|--:|--:|
|Search across a large multi-project folder|70-88 s|4-6 s|
|Tests run after each edit (related tests instead of all)|40 s|7 s|
|Time lost to a test that never exits (shorter timeout)|301 s|31 s|

### Recurring failures

Fourteen failures from past sessions were turned into evals, and each was run twice against real Claude (Sonnet).

||Before|After improving instructions and tools|
|---|--:|--:|
|Passed runs|19 of 28|26 of 28|

With two runs per case, a difference of a few points can be chance. One failure still happens.

### What survived the second opinion

About 1,500 source and test files were read in full. A separate agent then tried to prove each finding wrong.

|Type|Reported|Confirmed|
|---|--:|--:|
|Slop|885|694 (about 9,500 lines)|
|Bugs|618|567|
|Cost ideas|211|113|

Almost half of the cost ideas did not pass. That is why nothing is implemented before this step. "Confirmed" means a second agent checked the code, not that every bug was reproduced.

## How it is different

- **It starts from evidence.** It measures the moments that were actually slow or failed in your session history instead of guessing from code.
- **It catches skipped files.** `slop` assigns every source and test file, and refuses to add up results if any file is recorded as unread or partly read.
- **It argues with itself.** One agent reports a problem and another tries to prove that the code is needed or the idea is wrong.
- **It never counts a line twice.** Overlapping findings share one removable-line count.
- **It separates one-time setup from per-project work.** You see what helps every project and what each project needs.

## Install

In a terminal:

```bash
claude plugin marketplace add NJ1099/cMRI
claude plugin install cmri@nj1099-tools
```

Inside Claude Code, run `/plugin marketplace add NJ1099/cMRI`, then `/plugin install cmri@nj1099-tools`. You need Python 3.9 or later and Git.

To update: `claude plugin marketplace update nj1099-tools`, then `claude plugin update cmri@nj1099-tools`.

## Commands

Open Claude Code in the project you want to check.

|Command|What it does|What it changes|
|---|---|---|
|`/cmri:full`|Runs all five scans and writes one report|Nothing|
|`/cmri:resources`|Finds CPU, RAM, and disk bottlenecks|Nothing|
|`/cmri:latency`|Shows what you waited for and what could be 10x faster|Nothing|
|`/cmri:failure-evals`|Turns recurring failures into evals and improves your instructions|Adds `evals/`; edits instructions only after you approve|
|`/cmri:slop`|Reads every file for slop and real bugs|Nothing|
|`/cmri:cost`|Fixes cost and performance issues, one PR each|Branches and PRs|

New here? Start with `latency`. It is the lightest. Results are saved in `.cmri/` in your project and are not committed.

## Good to know

- **Usage**: `full`, `slop`, and `cost` use many subagents. In our own sessions, a general-purpose subagent read about 126,000 tokens (median, mostly cached) before doing any work. `failure-evals` runs Claude several times per case.
- **API billing**: if `ANTHROPIC_API_KEY` is set, evals may be billed to the API instead of your subscription. Add `--no-api-key` to the eval script to prevent that.
- **Merging**: `cost` only opens PRs by default. With `--auto-merge`, it merges low-risk PRs that pass CI. Payments, authentication, migrations, and data deletion are always left for your approval. For a hard guarantee, turn on branch protection.
- **Safety checks**: hooks, gates, and permissions are only reported on, never turned off.
- **Privacy**: the scripts only read session history in `~/.claude/projects` and send nothing anywhere. What Claude reads is handled like any other conversation. Secret masking is not perfect, so check a report before you share it.
- **Waiting time**: session history can include time spent waiting for your approval. It has no CPU or RAM data, so those are measured separately.
- **Eval cases**: `setup` and `command` in `case.json` run on your computer. Only run cases you trust.

## Development

```bash
python -m unittest discover -s tests
claude plugin validate .
```

MIT License
