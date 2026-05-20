# PRD — Slingshot

> A four-day study of StarSling's self-driving CI pattern, scoped to one repo, one workflow, one optimization in the **Caching** class, with measured numbers.

This PRD is the artifact. The PR it opens is the proof.

---

## One-line pitch

**Slingshot deep-scans one public GitHub repo, finds a missing or misconfigured cache, and ships a draft optimization PR with real before/after wall-clock numbers — measured, not estimated.**

---

## Target

The PRD names the target before any code is written. If the target is wrong, the PRD is wrong, and the project resets.

- **Target repo:** `<OWNER/REPO>` — chosen because (a) workflow is public, (b) install step is not cached, (c) recent runs complete cleanly on a fork without org-scoped secrets, (d) the install step's mean wall-clock across the last 10 runs is large enough that a delta will be unambiguous.
- **Workflow file:** `.github/workflows/<name>.yml`
- **Bottleneck step (named, with current measured average):** `<step name>`, currently averaging `<m:ss>` across `<N>` recent runs (run IDs listed in the README).
- **Optimization to ship:** insertion of `actions/setup-node@v4` with `cache: 'npm'` (or the equivalent for `pnpm`/`yarn`) at the appropriate point in the install job. One-line semantic change. No other edits.

If a reviewer reads this section and the corresponding lines have not been filled in with a real repo and a real number, the project is not ready to ship.

**Day-0 pre-validation (the call that protects the whole timeline):** before any code is written, the candidate manually forks the chosen repo, enables Actions on the fork, pushes a one-character whitespace change to the workflow file, watches a run to completion, and pulls step timings via `gh api`. If any of those five steps requires a workaround, the repo is rejected and a new candidate is picked. This is non-negotiable.

---

## Where this sits in StarSling's taxonomy

StarSling's agents ship optimization PRs in five named classes: **Caching, Dependency installation, Build steps, Tests, Workflow structure**. Slingshot v1 ships in the **Caching** class — "detect missing or misconfigured caches," using StarSling's own language. This is the highest-hit-rate, lowest-risk, clearest-measurement class. Future classes are roadmap, not v1.

---

## Why this exists

Every repo I have worked in has a workflow file nobody has touched in a year. The cache keys are stale, the matrices are serial, the install step does the same thing on every run. Maintainers know — they just don't measure it.

StarSling has proven the wedge: self-driving CI that continuously analyzes workflow runs and ships optimization PRs that the maintainer reviews and merges. Slingshot is the same loop, scoped to one repo, one optimization class, and one PR — small enough to build alone in a long weekend, faithful enough to the real product that the artifact doubles as the application.

---

## Why this project for this application

The job listing names three project areas — **Agent Harness**, **Headless Product Experience**, and **Event-driven Dashboard**. Slingshot is the first two stacked:

- It is an agent harness with a closed loop: deep-scan run history, locate the bottleneck, write a diff, fork-and-rerun, measure, report. Tool use, memory, retry, context updates, feedback — every primitive the job listing names has a concrete home.
- It is a headless product: no UI, no dashboard, no login. A CLI invocation and a draft GitHub pull request. The output is markdown grounded in real run data, with an MCP server on Day 4 that lets the same agent run as a tool inside Claude Code or Cursor.

---

## What Slingshot does (user experience)

A developer points it at a public repo URL. A few minutes later they get a link to a draft PR on a fork. The PR body reads like something a careful engineer would have written by hand:

- The slowest job and step, named, with the run IDs the baseline was computed from.
- A **per-step delta table** in StarSling's public proof format: `step | baseline | after | Nx faster | run IDs`. Recognizable in two seconds.
- A two-to-three sentence explanation referencing the specific step that changed — not generic CI advice.
- A "Limitations" block naming the cases where the measurement is unreliable, and a "Decline log" pointer for repos where the agent chose not to act.

A maintainer reads it in under sixty seconds, looks at two timestamps, and merges it — or comments, which is just as useful for this application.

---

## Measurement methodology (non-negotiable)

The product is a measurement claim. Weak methodology makes the artifact worthless. The PR body and the README both state this in plain language. This is StarSling's results pattern applied with conservative statistics.

- **Baseline:** mean wall-clock duration of the bottleneck step across the **last 10 successful runs** of that workflow on the default branch. Run IDs listed.
- **After:** **median** wall-clock duration of the same step across **at least 2 (target: 3) re-runs** on the fork after the patch. Run IDs listed.
- **Cache state on the "after" measurement:** the first post-change run is **discarded as cold-cache priming**. The median is taken over the warm runs. The PR body says so explicitly.
- **Runner class:** baseline and after both on GitHub-hosted `ubuntu-latest`. No cross-class comparisons.
- **Decline-to-act:** if the variance of the baseline step exceeds 25% of its mean, Slingshot exits without opening a PR. The README documents the threshold.

The numbers are conservative on purpose. The point is to claim less than I can prove, not more.

---

## Cost & latency budget (Slingshot's own agent)

If I am building an agent that ships CI optimizations, my own agent's cost and latency should be instrumented from day one. The PR body for each run also reports:

- **Tokens consumed per run** (input + output, broken down by model if multi-model routed).
- **Wall-clock per run**, separated into agent time and CI-wait time.
- **Cache hit rate** on prompt caching when the provider supports it.
- **Tool-call budget:** capped at 25 turns. The agent exits with a `decline_reason` if exceeded.

Kill switch: if a run exceeds 2× the budget, the agent aborts, logs the cause, and writes the partial state to `repros/<repo>.json` for inspection.

---

## What it does well — non-negotiables

1. **Measured, not estimated.** Real `m:ss` timings, both pulled from real run IDs the reviewer can click. No PR is opened if a measurement cannot be produced.
2. **Repo-specific reasoning.** The PR body references the actual slow step in this workflow, citing the run IDs that informed the baseline. Generic "consider adding caching" output is a failure, not a feature.
3. **One optimization class, deep.** Caching only in v1. Doing one thing surgically is more impressive than five things badly, and it leaves a clean roadmap aligned to StarSling's taxonomy.
4. **Honest about failure.** The README has a "Limitations" section before its feature list. Three named failure modes with examples. A separate "Decline log" lists every repo Slingshot scanned and refused to act on, with the reason.
5. **Closed-loop, end-to-end, on a real repo.** Not complete until a draft PR exists on a non-trivial public repo with the per-step delta table in its body.
6. **Model-agnostic.** The agent runs on Anthropic, OpenAI, or Gemini — one config line swap. No vendor lock-in surfaces in the product.

---

## Eval harness

Five frozen `(repo, expected_workflow_file, expected_bottleneck_step)` fixtures live in `evals/fixtures/`. The detection turn is graded pass/fail on each. The README reports the score honestly — including failures and why. An agent shipped without offline evaluation reads as a toy; this is the table-stakes signal at an agentic-CI startup.

---

## What it explicitly is NOT (v1 scope, with v2 roadmap inline)

This list protects the four-day budget. Each "not" defers to a v2 destination that aligns with StarSling's actual product, rather than disavowing it.

- **Not a SaaS.** No hosted service, no dashboard, no login. → v2: a webhook-driven service that watches repos continuously, matching StarSling's "self-driving" loop.
- **Not a GitHub App.** A CLI that uses the user's `gh` token to keep scope tight in v1. → v2: GitHub App distribution, matching StarSling's actual install flow.
- **Not multi-ecosystem.** Node + `npm`/`pnpm`/`yarn` only in v1. → v2: Python, Ruby, Go, monorepos.
- **Not multi-class.** v1 ships only the **Caching** class. → v2: Dependency installation, then Workflow structure, then Tests, then Build steps.
- **Not opening upstream PRs in v1.** Draft PR on the fork. → Stretch goal: open one upstream on a recognizable repo to mirror StarSling's social-proof surface.
- **Not continuously autonomous in v1.** Single-shot agent run, human reviews and merges (StarSling's same review-and-merge model). → v2: continuous mode that re-evaluates a repo on a schedule.
- **Not configurable.** No `.slingshot.yml`, no plugins, no flags beyond the repo URL and a token path.

---

## Success criteria

Slingshot ships if and only if all five are true:

1. **One draft PR exists** on a non-trivial public OSS repo (named above), linked above the fold in the README.
2. **The PR body contains the per-step delta table** with real, clickable run IDs for both baseline and after.
3. **The README's first 30 seconds** answer: what it did, what repo it did it to, how it decided. No marketing voice.
4. **A "Limitations" section and a "Decline log"** both exist in the README. Limitations names three failure modes with concrete examples.
5. **The eval suite has been run** and its results — pass and fail — are reported honestly in the README.

If four of these are true, the project does not ship. The README acknowledges the gap and the work continues.

---

## Out of scope (parking lot)

Listed to show what good looks like beyond v1, not as commitments:

1. **Dependency installation class** — frozen lockfiles, parallel installs (StarSling's second public class).
2. **Continuous mode** — webhook-driven, watches a repo on a schedule.
3. **A public eval suite of 10–20 known-slow OSS repos**, scored automatically per release.
4. **Self-verification** — the agent re-reads its own merged PR's first post-merge upstream run to confirm the savings held.
5. **Decline-as-feature diagnostic mode** — an MCP-only variant where a maintainer asks "is my CI slow and why" inside Claude Code or Cursor and gets the analysis without the PR loop. This is the headless-product thesis made literal.
