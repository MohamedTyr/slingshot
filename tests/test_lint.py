"""Unit tests for cache-missing heuristic. No actionlint binary required."""
from unittest.mock import patch
from slingshot.tools.lint import detect_cache_missing, _parse_on_triggers


def _no_actionlint(yaml_text):
    return []  # bypass actionlint binary in tests


def test_detects_npm_ci_without_cache():
    yaml_text = """\
name: CI
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: npm ci
"""
    with patch("slingshot.tools.lint.actionlint_validate", _no_actionlint):
        report = detect_cache_missing(yaml_text, "ci.yml")
    assert len(report.findings) == 1
    f = report.findings[0]
    assert f.job_name == "build"
    assert f.detected_ecosystem == "npm"
    assert f.install_step_index == 1


def test_skips_when_setup_node_has_cache():
    yaml_text = """\
name: CI
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: 20
          cache: npm
      - run: npm ci
"""
    with patch("slingshot.tools.lint.actionlint_validate", _no_actionlint):
        report = detect_cache_missing(yaml_text, "ci.yml")
    assert report.findings == []


def test_skips_when_actions_cache_present():
    yaml_text = """\
name: CI
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/cache@v4
        with:
          path: ~/.npm
          key: npm-${{ hashFiles('package-lock.json') }}
      - run: npm ci
"""
    with patch("slingshot.tools.lint.actionlint_validate", _no_actionlint):
        report = detect_cache_missing(yaml_text, "ci.yml")
    assert report.findings == []


def test_handles_job_with_no_steps():
    yaml_text = """\
name: CI
on: [push]
jobs:
  noop:
    runs-on: ubuntu-latest
"""
    with patch("slingshot.tools.lint.actionlint_validate", _no_actionlint):
        report = detect_cache_missing(yaml_text, "ci.yml")
    assert report.findings == []


def test_multiple_jobs_each_flagged():
    yaml_text = """\
name: CI
on: [push]
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: npm ci
  b:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: pnpm install
"""
    with patch("slingshot.tools.lint.actionlint_validate", _no_actionlint):
        report = detect_cache_missing(yaml_text, "ci.yml")
    assert {f.job_name for f in report.findings} == {"a", "b"}
    eco_by_job = {f.job_name: f.detected_ecosystem for f in report.findings}
    assert eco_by_job == {"a": "npm", "b": "pnpm"}


def test_parse_on_paths_filter():
    # dict with paths filter
    events, has_paths, wd = _parse_on_triggers({"push": {"paths": ["src/**"]}})
    assert events == ["push"]
    assert has_paths is True
    assert wd is False


def test_parse_on_workflow_dispatch_declared():
    events, has_paths, wd = _parse_on_triggers({"push": None, "workflow_dispatch": {}})
    assert "workflow_dispatch" in events
    assert wd is True


def test_parse_on_list_form():
    events, has_paths, wd = _parse_on_triggers(["push", "pull_request"])
    assert events == ["push", "pull_request"]
    assert has_paths is False
    assert wd is False


def test_parse_on_string_form():
    events, has_paths, wd = _parse_on_triggers("workflow_dispatch")
    assert events == ["workflow_dispatch"]
    assert wd is True


def test_parse_on_none():
    assert _parse_on_triggers(None) == ([], False, False)
