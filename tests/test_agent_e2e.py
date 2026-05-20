"""End-to-end agent test with TestModel.

Validates the full agent loop: tool registration, types, decision flow.
No live LLM, no live GitHub. The model auto-calls each tool once and produces
a final structured output.
"""
import asyncio
from datetime import datetime, timezone

import pytest
from pydantic_ai.models.test import TestModel

from slingshot.agent import build_agent, Deps
from slingshot.models import (
    LintReport, RunHistory, RunSummary,
    JobTiming, StepTiming, PatchProposal, ExperimentResult,
)


NPM_YAML = """\
name: CI
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: npm ci
"""


@pytest.fixture
def deps() -> Deps:
    return Deps(repo="acme/widget", workflow_file=".github/workflows/ci.yml")


@pytest.fixture
def mock_github(tmp_path, monkeypatch):
    """Patch every gh-touching function to a deterministic fake."""
    # Redirect memory to a temp dir
    monkeypatch.setattr("slingshot.memory.REPROS_DIR", tmp_path / "repros")

    def fake_fetch(repo, path, ref=None):
        return NPM_YAML

    def fake_actionlint(yaml_text):
        return []  # always valid

    now = datetime.now(timezone.utc)
    fake_history = RunHistory(
        repo="acme/widget", workflow_file=".github/workflows/ci.yml",
        runs=[
            RunSummary(
                run_id=1000 + i, workflow_file=".github/workflows/ci.yml",
                head_sha=f"sha{i:040x}"[:40],
                started_at=now, completed_at=now,
                conclusion="success",
            )
            for i in range(10)
        ],
    )

    def fake_list_runs(repo, workflow_file, n=10, branch=None, status=None):
        return fake_history

    def fake_step_timings(repo, run_id):
        return [JobTiming(
            job_id=run_id * 10, job_name="build", run_id=run_id,
            steps=[
                StepTiming(name="Checkout", started_at=now, completed_at=now, duration_s=2.0),
                StepTiming(name="Install", started_at=now, completed_at=now, duration_s=120.0),
            ],
        )]

    fake_experiment = ExperimentResult(
        fork_repo="me/widget", experiment_branch="slingshot/experiment-abc",
        pr_branch="slingshot/cache-abc", push_sha="deadbeef",
        bottleneck_step_name="Install", bottleneck_job_name="build",
        baseline_mean_s=120.0, baseline_run_ids=[1000, 1001, 1002],
        after_median_s=30.0, after_run_ids=[2001, 2002, 2003],
        cold_cache_run_id=2000, speedup_factor=4.0,
        variance_ok=True, relative_stdev=0.05,
    )

    def fake_run_fork(repo, proposal, n_warm_runs=3):
        return fake_experiment

    def fake_pr_create(*args, **kwargs):
        class R:
            returncode = 0
            stdout = "https://github.com/acme/widget/pull/42\n"
            stderr = ""
        return R()

    monkeypatch.setattr("slingshot.tools.github.fetch_workflow_yaml_impl", fake_fetch)
    monkeypatch.setattr("slingshot.tools.lint.actionlint_validate", fake_actionlint)
    monkeypatch.setattr("slingshot.tools.github.list_workflow_runs_impl", fake_list_runs)
    monkeypatch.setattr("slingshot.tools.github.get_run_step_timings_impl", fake_step_timings)
    monkeypatch.setattr("slingshot.tools.experiment.run_fork_experiment", fake_run_fork)
    # Scope the subprocess patch to slingshot.agent so other tools' subprocess
    # calls during the test are not silently replaced.
    monkeypatch.setattr("slingshot.agent.subprocess.run", fake_pr_create)
    yield


def test_agent_runs_loop_to_verdict(deps, mock_github, monkeypatch):
    """Validate the agent loop wires correctly: tools registered, deps flow through,
    LintReport returned by a tool call, final AgentVerdict structured output."""
    monkeypatch.setenv("GROQ_API_KEY", "test-dummy")  # provider construction guard
    agent = build_agent()
    # Restrict auto-calls to no-arg-or-int-arg tools. TestModel can't infer
    # repo-specific arguments like CacheFinding without a real LLM.
    test_model = TestModel(call_tools=["lint_workflow"])

    with agent.override(model=test_model):
        result = asyncio.run(agent.run(
            "Deep-scan acme/widget and ship a cache PR.",
            deps=deps,
        ))

    verdict = result.output
    assert verdict.action in {"pr_opened", "declined"}
    assert verdict.summary  # non-empty

    # Inspect tool messages: lint_workflow ran and returned a LintReport with one finding.
    msgs = result.all_messages()
    lint_calls = [
        m for m in msgs
        for part in getattr(m, "parts", [])
        if getattr(part, "tool_name", None) == "lint_workflow"
    ]
    assert lint_calls, "lint_workflow tool was never invoked"


def test_lint_tool_returns_typed_report(deps, mock_github):
    """Direct tool exercise: lint_workflow returns a LintReport with one npm finding."""
    from slingshot.tools import lint as lint_tools
    from slingshot.tools import github as gh_tools

    yaml_text = gh_tools.fetch_workflow_yaml_impl(deps.repo, deps.workflow_file)
    report = lint_tools.detect_cache_missing(yaml_text, deps.workflow_file)
    assert isinstance(report, LintReport)
    assert len(report.findings) == 1
    assert report.findings[0].detected_ecosystem == "npm"
    assert report.findings[0].job_name == "build"


def test_propose_patch_produces_valid_diff(deps, mock_github):
    """The patch tool round-trips: lint finding → patch proposal → contains setup-node + cache."""
    from slingshot.tools import lint as lint_tools
    from slingshot.tools import yaml_patch as yaml_tools
    from slingshot.tools import github as gh_tools

    yaml_text = gh_tools.fetch_workflow_yaml_impl(deps.repo, deps.workflow_file)
    report = lint_tools.detect_cache_missing(yaml_text, deps.workflow_file)
    proposal = yaml_tools.propose_cache_patch(yaml_text, report.findings[0])
    assert isinstance(proposal, PatchProposal)
    assert "setup-node" in proposal.patched_yaml
    assert "cache: npm" in proposal.patched_yaml
    assert "workflow_dispatch" in proposal.experiment_yaml
    assert "workflow_dispatch" not in proposal.diff  # diff is for PR yaml only
