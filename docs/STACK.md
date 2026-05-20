# STACK — Slingshot

> Build plan for the Slingshot PRD. Binding philosophy: **never reinvent the wheel.** If a battle-tested tool does the job, use it. The only code we write is the thin layer of judgment between off-the-shelf parts.

---

## The cut that saves two days

**Do not parse workflow logs.** GitHub's `/repos/{owner}/{repo}/actions/jobs/{job_id}` endpoint already returns per-step `started_at` and `completed_at`. That is the measurement, structured and durable. Skip log parsing entirely.

---

## Stack

| Concern | Choice | Why |
|---|---|---|
| Language | **Python 3.12** | `ruamel.yaml` is best-in-class for YAML round-tripping; `actionlint` shells cleanly; PydanticAI is mature here. |
| Packaging | **`uv`** | Fast, modern, what fast-shipping startups use. |
| CLI surface | **`typer`** | Type-driven, zero boilerplate. |
| GitHub interactions | **`gh` CLI shell-out** | Auth, pagination, rate limits, fork, push, watch, PR — all solved. |
| YAML editing | **`ruamel.yaml`** (round-trip mode) | Preserves comments, order, anchors. `PyYAML` destroys all three. |
| GHA pre-mutation validation | **`actionlint`** (shell-out, JSON via `-format '{{json .}}'`) | The canonical GHA linter. We run it **before** any patch to catch malformed YAML/expressions, and **after** to confirm we didn't break the file. It is **not** our detector — actionlint flags syntax/correctness, not optimization opportunities. |
| Cache-missing detection | **Small Python heuristic in `tools/lint.py`** (~30 lines) | Detect `npm install` / `yarn install` / `pnpm install` / `npm ci` in `run:` steps within a job that has no preceding `actions/cache@*` or `actions/setup-*` with a `cache:` key. The cheapest custom code in the project — and the only place we couldn't find a battle-tested wheel. |
| Cache patch | **`actions/setup-node@v4` with `cache: 'npm'`** | One-line semantic edit. Lets the action own cache-key composition. |
| Agent framework | **PydanticAI** (`pydantic-ai`) | Model-agnostic, typed tool I/O via Pydantic models, native MCP, dependency injection. Smallest legitimate framework. |
| Model layer | **PydanticAI's model adapters** (Anthropic, OpenAI, Gemini, Groq, Ollama, Bedrock); **LiteLLM** as fallback if needed | Model-agnostic via one-line config swap. |
| Default models | Orchestrator: a mid-tier reasoning model (Sonnet-class or GPT-5-class). Cheap turns: routed to a small model (Haiku-class). | Picked by env var, defended in `agent.py`. |
| Retry | **PydanticAI's built-in retry on the agent loop**, `tenacity` only at the shell-out boundary | One layer per layer. Defined contract: PydanticAI owns LLM retries, `tenacity` owns subprocess retries. |
| Local state | **JSON files** in `repros/<owner>__<repo>.json` | The artifact is the memory. SQLite would be ceremony. |
| Tests | **`pytest`** | Cover the YAML patch and the actionlint result parsing. Nothing else needs unit tests. |
| Eval harness | **`pytest`-driven fixtures** in `evals/fixtures/` | 5 frozen `(repo, workflow, expected_step)` tuples graded pass/fail. |

---

## Why not LangChain / LangGraph / LlamaIndex

These are tutorial-grade for our purposes — heavy, opinionated, and using them at an AI-native startup signals "I followed a blog post" rather than "I understand agent harnesses." LangChain pulls dozens of transitive dependencies. LangGraph is overkill for a single-flow, ~7-tool agent. PydanticAI is the smallest legitimate framework that gives us model-agnostic tool use, MCP, and dependency injection without the bloat.

---

## "Use, don't build"

The hardest discipline in a four-day project is refusing to write code. This table decides what we do not build:

| Don't build | Use |
|---|---|
| HTTP client for GitHub | `gh` CLI |
| Auth, token rotation, pagination | `gh` CLI |
| Workflow log parser | GitHub job timing API |
| Pre/post-mutation YAML validation | `actionlint` (its native job — syntax/expressions) |
| Cache key composition | `actions/setup-node@v4 cache: 'npm'` |
| CI wait/poll loop | `gh run watch` |
| Fork + branch + push orchestration | `gh repo fork` + plain `git` |
| Fork Actions enablement | `gh api -X PUT /repos/{fork}/actions/permissions` |
| Draft PR creation | `gh pr create --draft` |
| YAML AST | `ruamel.yaml` |
| Tool-use loop, system prompt plumbing | PydanticAI |
| MCP server scaffolding | PydanticAI's MCP integration |
| Multi-provider model abstraction | PydanticAI / LiteLLM |
| Retry + backoff | PydanticAI agent retry + `tenacity` at subprocess boundary |
| State store | JSON files |
| Diff rendering | implicit from the branch — `gh` shows it |

---

## Where the agent earns its keep

The heuristic is hardcoded by actionlint. So why is there an LLM at all? Four reasons, each worth a tool call:

1. **Workflow selection.** A repo can have 5+ workflow files. Picking the one whose CI dominates real wait time is a judgment call from run history.
2. **Patch placement.** Our heuristic says "this job has `npm install` and no cache." Choosing whether to insert `setup-node` with `cache: 'npm'` vs `cache: 'pnpm'`, and at which step index (before the install but after the checkout), is contextual.
3. **PR body composition.** Repo-specific English citing real run IDs and the actual slow step. The per-step delta table is templated; the explanation is not.
4. **Decline decisions.** Variance too high, unfamiliar shape, fork run failing for unrelated reasons (missing secrets, branch protection, disabled Actions). The agent reasons over the failure and either retries with a different approach or declines cleanly with a reason that surfaces in the README.

The heuristic narrows the search space. The agent makes the judgment calls and writes the narration.

---

## Agent tool surface (7 tools, not 10)

All tools return Pydantic models, never raw dicts — the agent reasons over typed fields.

1. `list_recent_workflow_runs(repo, workflow_file, n=10) -> RunHistory` — wraps `gh api`.
2. `get_run_step_timings(repo, run_id) -> StepTimings` — wraps `gh api`.
3. `lint_workflow(repo, path) -> LintReport` — shells out to `actionlint`, filters to cache-class findings.
4. `propose_patch(yaml_text, finding) -> PatchProposal` — `ruamel.yaml` inserts `setup-node` with `cache:` at the right index.
5. `run_fork_experiment(repo, patch, n_warm_runs=3) -> ExperimentResult` — macro tool: fork, enable Actions, apply patch, push, trigger N runs, wait, pull timings, discard first run as cold cache, return median. This is the heavy one; merging three previous tools removes a sequencing risk for the model.
6. `open_draft_pr(fork, base_repo, body) -> PRLink` — `gh pr create --draft`.
7. `record_observation(repo, kind, payload) -> None` — append-only JSON file write. Read at the top of every run.

---

## Mapping to the JD's "Agent Harness" primitives

The job listing explicitly names: **MCP, tool use, memory, retry logic, context updates, feedback mechanisms.** Each one has a concrete home in this build, none of them performatively:

| Primitive | Where it lives |
|---|---|
| **Tool use** | Seven typed Pydantic-modeled tools registered with PydanticAI. |
| **MCP** | On Day 4, the same tools are re-exposed as an MCP server in `slingshot/mcp_server.py`. Crucially, the MCP variant ships **without the PR loop** — it is the diagnostic surface a maintainer installs in Claude Code or Cursor to ask "is my CI slow and why" and get the run-history + decline-reason narration inline. This is the headless-product thesis made literal. |
| **Memory** | Per-repo JSON file at `repros/<owner>__<repo>.json`. Loaded into the agent's context as a system-prompt section on every run. Retrieval policy: read by repo key; stale entries (>30 days) are flagged but not pruned. |
| **Retry logic** | PydanticAI owns retries on LLM calls and tool-output validation. `tenacity` owns retries on subprocess calls to `gh` and `actionlint`. Each call is bounded, logged, and surfaces back to the agent as a tool result so it can reason over repeated failure. |
| **Context updates** | When `run_fork_experiment` completes, the `ExperimentResult` is appended to the conversation history exactly once before the PR-body composition turn. The agent sees the "after" data and reasons over it in that turn only. |
| **Feedback mechanisms** | The agent emits structured `decline_reason` outputs (a Pydantic union type) when it refuses to act. These are stored in JSON memory and surface in the README's "Decline log" automatically. The eval harness grades on both correct detections and correct declines. |

The last row is what separates "GPT wrapper" from "I understand your product."

---

## File layout

```
slingshot/
├── pyproject.toml          # uv-managed
├── README.md               # PR link above the fold, per-step delta table inline
├── slingshot/
│   ├── __init__.py
│   ├── cli.py              # typer entrypoint
│   ├── agent.py            # PydanticAI agent, model config, system prompt
│   ├── models.py           # Pydantic models for every tool input/output
│   ├── tools/
│   │   ├── github.py       # gh shell-out wrappers
│   │   ├── yaml_patch.py   # ruamel.yaml insertion
│   │   ├── lint.py         # actionlint shell-out + parse
│   │   └── memory.py       # JSON file read/append
│   └── mcp_server.py       # Day 4 — diagnostic MCP variant (no PR loop)
├── tests/
│   ├── test_yaml_patch.py
│   └── test_lint.py
├── evals/
│   ├── fixtures/           # 5 frozen (repo, workflow, expected_step) JSONs
│   └── run_evals.py        # pytest-driven; reports pass/fail in README
├── repros/
│   └── <owner>__<repo>.json   # the artifact: run IDs, timings, PR link
└── docs/
    ├── PRD.md
    └── STACK.md
```

The `repros/` directory is the proof and the memory at the same time. One JSON per target repo containing baseline run IDs, after run IDs, measured timings, the PR URL, the decline reason (if any), and the agent's token/wall-clock budget for that run. Anyone can re-run the workflow and reproduce the number.

---

## Cost & latency budget (instrument the agent itself)

If we are building an agent that ships CI optimizations, our own agent's cost and latency are instrumented from day one. PydanticAI's `RunUsage` exposes token counts per turn natively.

- **Target per run:** under 200K input tokens (with prompt caching where the provider supports it), under 10K output tokens, under 90 seconds of agent wall-clock (excluding CI wait time).
- **Cache target:** ≥60% cache hit rate on the system prompt + tool schemas when the provider supports prompt caching.
- **Hard cap:** 25 tool calls per run. Exceeding the cap exits with a `decline_reason`.
- **Kill switch:** if a run exceeds 2× the wall-clock or token budget, the agent aborts, logs the cause, and writes partial state to `repros/<repo>.json`.

Every PR opened by Slingshot reports its own agent cost in a footer. This is the move that separates "I built an agent" from "I think about agents."

---

## Four-day budget

| Day | Outcome |
|---|---|
| **Day 0 (the evening before Day 1)** | **Pre-validation on the chosen target repo.** Manually fork, enable Actions, push a one-character whitespace change, watch the run, pull step timings via `gh api`. If any step requires a workaround, reject the repo and pick another. **Non-negotiable.** |
| **Day 1** | Stack scaffolded. `gh` shell-out wrappers, `actionlint` parser, `ruamel.yaml` patch composer — all standalone, tested, returning Pydantic models. Five eval fixtures committed. |
| **Day 2** | PydanticAI agent wired up with the seven-tool surface. End-to-end dry run on a synthetic repo: agent fetches runs, lints, picks the slow step, produces a diff. No fork yet. Token/wall-clock budget instrumented. |
| **Day 3** | `run_fork_experiment` closes on the chosen real repo. First draft PR opened on the fork with real before/after timings and the per-step delta table. Eval suite green on at least 4 of 5 fixtures. |
| **Day 4** | README polish (PR link above the fold, Limitations, Decline log, eval results table). MCP server diagnostic variant shipped — installable into Claude Code with one line. Demo Loom recorded. Optionally: second PR on a second repo to show repeatability, or one upstream PR as stretch. |

If Day 3 slips (the most likely failure mode is fork CI failing for unrelated reasons), Day 4 absorbs it, and the MCP variant is the first thing cut. The MCP variant is a strong signal but the measured PR is the entire product.

---

## Day-3 implosion fallback (the honest scope-down)

If the fork rerun loop genuinely cannot be made to work on any candidate repo, the fallback is **not** to fake numbers. The fallback: find a repo where the maintainer **already merged** a `setup-node cache: 'npm'` change in the last six months. Measure the real before/after from upstream history using the same timing-API methodology, and ship Slingshot as a tool that *would have proposed that exact patch* — with the diff it would have produced, validated against what actually merged. All five PRD success criteria still hold honestly: a draft PR exists (on a fork of the pre-cache state), timings are real (from real run IDs on the actual upstream repo), reasoning is repo-specific, Limitations and Decline log are honest, eval suite ran. The "after" runs are upstream's real warm runs post-merge — more credible than fork reruns, not less.

This fallback ships. It is not a fudge; it is the scope-down that the binding philosophy demands.

---

## Open questions for review

These are the choices still worth pressure-testing:

1. **Default orchestrator model** — Sonnet-class vs GPT-5-class vs Gemini-class. The framework is model-agnostic; the *default* in the shipped config is a taste signal. Probably matches whichever provider the candidate has the deepest prompt-engineering intuition for.
2. **MCP diagnostic variant on Day 4 vs second-repo PR for repeatability** — both signal differently. MCP signals "I get the headless thesis." Second repo signals "this isn't a one-off." If Day 3 lands clean, ship both. If not, the second repo wins.
3. **Upstream PR as stretch goal** — opening one on a recognizable repo mirrors StarSling's social-proof surface. High signal if it lands, hostage to maintainer response time. Decide on Day 4 morning based on Day 3 outcome.
