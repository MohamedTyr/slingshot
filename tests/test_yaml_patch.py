"""Unit tests for ruamel.yaml patching."""
from unittest.mock import patch
from ruamel.yaml import YAML

from slingshot.models import CacheFinding
from slingshot.tools.yaml_patch import propose_cache_patch
from slingshot.tools.lint import detect_cache_missing


def _no_actionlint(yaml_text):
    return []


def _load(s):
    return YAML().load(s)


NODE_NPM = """\
name: CI
on:
  push:
    branches: [main]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Install
        run: npm ci
      - name: Test
        run: npm test
"""


def test_setup_node_inserted_after_checkout():
    finding = CacheFinding(
        workflow_file="ci.yml", job_name="build", install_step_index=1,
        install_command="npm ci", detected_ecosystem="npm",
        reason="test",
    )
    proposal = propose_cache_patch(NODE_NPM, finding)
    data = _load(proposal.patched_yaml)
    steps = data["jobs"]["build"]["steps"]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[1]["uses"] == "actions/setup-node@v4"
    assert steps[1]["with"]["cache"] == "npm"
    assert steps[2]["run"] == "npm ci"


def test_pnpm_selects_pnpm_cache():
    yaml_text = NODE_NPM.replace("npm ci", "pnpm install")
    finding = CacheFinding(
        workflow_file="ci.yml", job_name="build", install_step_index=1,
        install_command="pnpm install", detected_ecosystem="pnpm",
        reason="test",
    )
    proposal = propose_cache_patch(yaml_text, finding)
    data = _load(proposal.patched_yaml)
    assert data["jobs"]["build"]["steps"][1]["with"]["cache"] == "pnpm"


def test_experiment_yaml_has_workflow_dispatch_but_pr_does_not():
    finding = CacheFinding(
        workflow_file="ci.yml", job_name="build", install_step_index=1,
        install_command="npm ci", detected_ecosystem="npm",
        reason="test",
    )
    proposal = propose_cache_patch(NODE_NPM, finding)
    exp = _load(proposal.experiment_yaml)
    pr = _load(proposal.patched_yaml)
    # YAML 1.1 quirk: `on:` may parse as True
    exp_on = exp.get("on") if exp.get("on") is not None else exp.get(True)
    pr_on = pr.get("on") if pr.get("on") is not None else pr.get(True)
    assert "workflow_dispatch" in exp_on
    # PR YAML's on: should be unchanged — no workflow_dispatch added
    assert "workflow_dispatch" not in (pr_on or {})


def test_diff_is_nonempty():
    finding = CacheFinding(
        workflow_file="ci.yml", job_name="build", install_step_index=1,
        install_command="npm ci", detected_ecosystem="npm",
        reason="test",
    )
    proposal = propose_cache_patch(NODE_NPM, finding)
    assert "setup-node" in proposal.diff
    assert proposal.diff.count("+") >= 3  # at least the new step lines


def test_adds_cache_to_existing_setup_node_with_block():
    """When setup-node already exists in the job without cache, add cache: to its with: block.
    Matches the sindresorhus/cli-spinners shape."""
    yaml_text = """\
name: CI
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        node-version: [20, 18]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: ${{ matrix.node-version }}
      - run: npm install
"""
    finding = CacheFinding(
        workflow_file="ci.yml", job_name="test", install_step_index=2,
        install_command="npm install", detected_ecosystem="npm", reason="test",
    )
    proposal = propose_cache_patch(yaml_text, finding)
    data = _load(proposal.patched_yaml)
    steps = data["jobs"]["test"]["steps"]
    assert len(steps) == 3  # no new step inserted
    assert steps[1]["with"]["cache"] == "npm"
    assert "${{ matrix.node-version }}" in str(steps[1]["with"]["node-version"])
    # The returned inserted_step has plain-dict 'with' so the commit message builder works.
    assert proposal.inserted_step.get("with", {}).get("cache") == "npm"


def test_end_to_end_detect_then_patch():
    """Lint finds the issue; patch applies cleanly."""
    with patch("slingshot.tools.lint.actionlint_validate", _no_actionlint):
        report = detect_cache_missing(NODE_NPM, "ci.yml")
    assert len(report.findings) == 1
    proposal = propose_cache_patch(NODE_NPM, report.findings[0])
    data = _load(proposal.patched_yaml)
    assert any(
        isinstance(s, dict) and s.get("uses", "").startswith("actions/setup-node@")
        and s.get("with", {}).get("cache") == "npm"
        for s in data["jobs"]["build"]["steps"]
    )
