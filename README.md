# Slingshot

An agent that scans a GitHub repository's Actions workflows, locates a missing dependency cache, and proposes a patch on a fork branch.

![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)
![Powered by PydanticAI](https://img.shields.io/badge/powered%20by-PydanticAI-orange.svg)

## What it does

- Focuses on a single optimization class: missing `actions/cache` (or ecosystem-native cache) on dependency install steps.
- Detects the candidate job, drafts a YAML patch that preserves comments and ordering, and runs it on a fork branch before proposing anything upstream.
- Opens a draft pull request against the source repository so a maintainer can review the change.
- Is model-agnostic. PydanticAI mediates the model layer, so switching providers is one environment variable.
- Ships with an MCP server that exposes the scan and timing tools to editors like Claude Code or Cursor.

## How it works

```mermaid
flowchart LR
    CLI[slingshot run] --> Agent[PydanticAI Agent]
    Agent --> Lint[lint_workflow]
    Agent --> Runs[list_recent_workflow_runs]
    Agent --> Timings[get_run_step_timings]
    Agent --> Patch[propose_patch]
    Agent --> Exp[run_fork_experiment]
    Agent --> PR[open_draft_pr]
    Patch --> Fork[(Fork branch)]
    Exp --> Fork
    PR --> Upstream[(Upstream draft PR)]
```

The CLI hands a repo and workflow file to the agent. The agent calls a fixed sequence of typed tools: lint the workflow YAML for missing caches, pull recent run history and per-step timings to rank candidates, build a patched YAML via `ruamel.yaml` round-trip mode, push the patch to a fork branch, and open a draft PR back to the source repository. Every tool returns a Pydantic model, so the agent reasons over typed fields rather than free text.

Validation runs at both ends of the patch. `actionlint` checks the upstream YAML before the patch and the patched YAML after, and a variance gate compares warm timings on the fork before any PR is proposed. When the case does not fit (already cached, restrictive `paths:` filter, noisy timings, or fork CI failure), the agent records a structured decline reason and exits without opening a PR.

## Quickstart

```bash
git clone <repo> && cd slingshot
uv sync
export ANTHROPIC_API_KEY=...
uv run slingshot run owner/repo --workflow .github/workflows/ci.yml
```

Other providers: set `SLINGSHOT_MODEL=openai:gpt-4o-mini` (or any PydanticAI-supported `provider:model` string) along with the matching API key. The CLI fails fast with an actionable error if the credential for the selected model is missing.

## MCP server

Slingshot ships a read-only MCP server that exposes its scan and timing tools to MCP-aware clients.

```bash
uv pip install -e .
claude mcp add slingshot -- slingshot-mcp
```

The server exposes two tools: `scan_workflow` (cache findings, triggers, and recent run summaries for a repo) and `explain_step_timings` (per-step durations for a single run). No fork, no patch, no PR.

## Project layout

```
.
├── slingshot/         # Package source: CLI, agent, tools, MCP server, models
├── scripts/           # Helper scripts (parametrized, not repo-specific)
├── tests/             # Unit and integration tests
├── evals/             # Eval harness and YAML fixtures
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
| `SLINGSHOT_DRY_RUN`   | When set, skips opening the upstream PR and emits a compare URL instead.                                                    |

System requirements: Python 3.12+, [`uv`](https://github.com/astral-sh/uv), the [`gh`](https://cli.github.com/) CLI authenticated against your GitHub account, and [`actionlint`](https://github.com/rhysd/actionlint) on `PATH` for pre- and post-patch YAML validation.

## License

MIT. See [`LICENSE`](./LICENSE).
