"""Slingshot diagnostic MCP server.

Read-only surface: scan a repo's workflow, return cache-class findings and run
history. No fork, no patch, no PR. Pure diagnosis.

Every public tool validates its inputs against the same allowlists the
internal tools use, so an MCP client cannot drive the server into cloning
attacker-controlled URLs or reading files outside the clone target.
"""
from typing import Any

from mcp.server.fastmcp import FastMCP

from slingshot.tools import github as gh_tools
from slingshot.tools import lint as lint_tools


mcp = FastMCP("slingshot-diag")


@mcp.tool()
def scan_workflow(repo: str, workflow_file: str) -> dict[str, Any]:
    """Deep-scan a repo's workflow. Returns cache findings, on: triggers, recent run summaries."""
    gh_tools.validate_repo(repo)
    gh_tools.validate_workflow_path(workflow_file)
    yaml_text = gh_tools.fetch_workflow_yaml_impl(repo, workflow_file)
    lint = lint_tools.detect_cache_missing(yaml_text, workflow_file)
    history = gh_tools.list_workflow_runs_impl(repo, workflow_file, n=10, status="success")
    return {
        "findings": [f.model_dump() for f in lint.findings],
        "actionlint_errors": lint.actionlint_errors,
        "on_triggers": lint.on_triggers,
        "has_paths_filter": lint.has_paths_filter,
        "declares_workflow_dispatch": lint.declares_workflow_dispatch,
        "recent_runs": [r.model_dump(mode="json") for r in history.runs],
    }


@mcp.tool()
def explain_step_timings(repo: str, run_id: int) -> dict[str, Any]:
    """Per-step timings for one run. Useful for follow-up questions like 'what was slow?'"""
    gh_tools.validate_repo(repo)
    if not isinstance(run_id, int) or run_id <= 0:
        raise ValueError(f"run_id must be a positive integer, got {run_id!r}")
    jobs = gh_tools.get_run_step_timings_impl(repo, run_id)
    return {"jobs": [j.model_dump(mode="json") for j in jobs]}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
