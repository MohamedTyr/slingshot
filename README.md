<p align="center">
  <img src=".github/assets/cover-dark.png" alt="Slingshot, an autonomous CI optimization agent" width="100%">
</p>

<h1 align="center">Slingshot</h1>

<p align="center">
  An agent that reads a repository's GitHub Actions workflow, finds the cache
  your CI forgot, and proposes a measured one-line patch on a fork branch.
</p>

<p align="center">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12+-1f6feb?style=flat-square">
  <img alt="MIT License" src="https://img.shields.io/badge/license-MIT-1A1A1A?style=flat-square">
  <img alt="Powered by PydanticAI" src="https://img.shields.io/badge/powered_by-PydanticAI-D97706?style=flat-square">
  <img alt="Model-agnostic" src="https://img.shields.io/badge/model-agnostic-2A2421?style=flat-square">
</p>

---

## The 60-second pitch

Most CI pipelines re-install the same dependencies on every run. The fix is one line of YAML, but nobody has the time to audit fifty repositories looking for it. Slingshot does that audit, applies the patch on a fork branch, runs the workflow there to confirm the change is safe, and opens a draft pull request for the maintainer.

The picture below is the entire product on a single workflow file.

<p align="center">
  <img src=".github/assets/diagram-hero.png" alt="How Slingshot patches a workflow: before, after, one line added on a fork branch" width="100%">
</p>

## What it does

- **Single optimization class.** Detects missing `actions/cache` (or ecosystem-native cache) on dependency install steps. Caching only. Other classes are out of scope on purpose.
- **Repo-specific reasoning.** Picks the slowest install step by reading recent runs, not by guessing.
- **YAML-preserving patch.** Round-trip parsing keeps comments, ordering, and anchors intact. Diff is one logical line.
- **Always on a fork.** The upstream draft PR carries only the cache change. Measurement instrumentation lives on a separate experiment branch and never reaches upstream.
- **Model-agnostic.** One environment variable swaps Anthropic, OpenAI, Groq, Gemini, Mistral, or Cohere.
- **MCP server included.** The same scan and timing tools are exposed to MCP-aware editors like Claude Code or Cursor for a read-only diagnostic workflow.

## Inside the agent

<p align="center">
  <img src=".github/assets/diagram-arch.png" alt="Slingshot architecture: CLI invokes a PydanticAI agent that drives four typed tools and writes JSON-backed memory before opening a draft PR" width="100%">
</p>

The CLI hands a `(repo, workflow_file)` pair to a PydanticAI agent. The agent calls a fixed sequence of typed tools and reasons over the returned Pydantic models, never over free-form text:

1. **Fetch workflow.** Read the YAML and the last N successful runs from the `gh` CLI.
2. **Detect cache gap.** A small heuristic flags install steps that lack a configured cache. `actionlint` validates the YAML before any mutation.
3. **Patch YAML.** `ruamel.yaml` in round-trip mode inserts the one cache line at the correct indent level. `actionlint` re-validates after the mutation.
4. **Experiment on fork.** A separate branch adds `workflow_dispatch:` and runs the workflow a small number of times. The first run is discarded as cold-cache priming; the warm runs feed a variance gate.
5. **Open draft PR.** Only when the change is safe and the variance gate clears.

When the case does not fit (already cached, restrictive `paths:` filter, noisy timings, or fork CI failure), the agent records a structured `decline_reason` and exits without opening a PR. Decline is a first-class outcome, not a silent failure.

A 25-turn tool-call budget caps every run. JSON files in `repros/` record observations, declines, and partial state for inspection.

## Quickstart

```bash
git clone <repo> && cd slingshot
uv sync
export ANTHROPIC_API_KEY=...
uv run slingshot run owner/repo --workflow .github/workflows/ci.yml
```

Switching providers:

```bash
SLINGSHOT_MODEL=openai:gpt-4o-mini OPENAI_API_KEY=... uv run slingshot run owner/repo -w ci.yml
SLINGSHOT_MODEL=groq:llama-3.3-70b-versatile GROQ_API_KEY=... uv run slingshot run owner/repo -w ci.yml
```

The CLI fails fast with an actionable error if the credential for the selected model is missing.

## MCP server

Slingshot also ships a read-only MCP server that exposes its scan and timing tools to MCP-aware clients.

```bash
uv pip install -e .
claude mcp add slingshot -- slingshot-mcp
```

Two tools are exposed: `scan_workflow` (cache findings, triggers, and recent run summaries for a repo) and `explain_step_timings` (per-step durations for a single run). No fork, no patch, no PR. Useful for "is this workflow slow, and where?" inside an editor.

## Project layout

```
.
├── slingshot/         Package source: CLI, agent, tools, MCP server, models
├── scripts/           Helper scripts (parametrized, not repo-specific)
├── tests/             Unit and integration tests
├── evals/             Eval harness and YAML fixtures
├── .github/assets/    Banner and diagrams used by this README
├── pyproject.toml
├── LICENSE
└── README.md
```

## Configuration

| Variable              | Purpose                                                                                                                     |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `SLINGSHOT_MODEL`     | PydanticAI model string, e.g. `anthropic:claude-haiku-4-5`, `openai:gpt-4o-mini`. Defaults to `anthropic:claude-haiku-4-5`. |
| `ANTHROPIC_API_KEY`   | Required for Anthropic models.                                                                                              |
| `OPENAI_API_KEY`      | Required for OpenAI models.                                                                                                 |
| `GROQ_API_KEY`        | Required for Groq models.                                                                                                   |
| `GEMINI_API_KEY`      | Required for Gemini models.                                                                                                 |
| `GH_TOKEN`            | Used by the `gh` CLI for GitHub API and fork operations.                                                                    |
| `SLINGSHOT_DRY_RUN`   | When set, skips opening the upstream PR and emits a compare URL instead. Useful for local end-to-end runs.                  |

**System requirements.** Python 3.12+, [`uv`](https://github.com/astral-sh/uv), the [`gh`](https://cli.github.com/) CLI authenticated against your GitHub account, and [`actionlint`](https://github.com/rhysd/actionlint) on `PATH` for pre- and post-patch YAML validation.

## Design notes

- **Typed tool I/O.** Every tool returns a Pydantic model. The agent never parses free text from a tool result.
- **Two-branch model.** The PR branch contains only the cache change. The experiment branch carries the cache change plus `workflow_dispatch:` injection for repeatable measurement. Upstream PRs are never contaminated with measurement-only edits.
- **Dual-layer retry.** PydanticAI's built-in retry mechanism handles transient model errors. `tenacity` handles subprocess flakiness at the `gh` CLI boundary. One concern per layer.
- **JSON-backed memory.** No SQLite, no embedded database. `repros/<owner>__<repo>.json` is a flat, inspectable record per target.
- **Decline as a feature.** Structured decline reasons are graded by the eval harness symmetrically with findings. A correct decline is as valuable as a correct patch.

## License

MIT. See [`LICENSE`](./LICENSE).
