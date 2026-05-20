"""Slingshot diagnostic MCP server.

Read-only surface: scan a repo's workflow, return cache-class findings and run history.
No fork, no patch, no PR. Pure diagnosis.
"""
from mcp.server.fastmcp import FastMCP

from slingshot.tools import github as gh_tools
from slingshot.tools import lint as lint_tools


mcp = FastMCP("slingshot-diag")


@mcp.tool()
def scan_workflow(repo: str, workflow_file: str) -> dict:
    """Deep-scan a repo's workflow. Returns cache findings, on: triggers, recent run summaries."""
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
def explain_step_timings(repo: str, run_id: int) -> dict:
    """Per-step timings for one run. Useful for follow-up questions like 'what was slow?'"""
    jobs = gh_tools.get_run_step_timings_impl(repo, run_id)
    return {"jobs": [j.model_dump(mode="json") for j in jobs]}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
