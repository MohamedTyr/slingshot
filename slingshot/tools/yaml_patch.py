"""ruamel.yaml round-trip patch insertion. Preserves comments, order, anchors."""
import difflib
from io import StringIO
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

from slingshot.models import CacheFinding, PatchProposal


ECO_TO_SETUP = {
    "npm":  ("actions/setup-node@v4", {"node-version": "20", "cache": "npm"}),
    "pnpm": ("actions/setup-node@v4", {"node-version": "20", "cache": "pnpm"}),
    "yarn": ("actions/setup-node@v4", {"node-version": "20", "cache": "yarn"}),
}


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    # Match common GitHub Actions style: list items indented under their parent.
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def _insert_cache_step(data: Any, finding: CacheFinding) -> dict:
    jobs = data.get("jobs") or {}
    if finding.job_name not in jobs:
        raise KeyError(
            f"job '{finding.job_name}' not in workflow jobs {list(jobs.keys())}"
        )
    job = jobs[finding.job_name]
    steps = job.get("steps") or []
    setup_action, setup_with = ECO_TO_SETUP[finding.detected_ecosystem]

    # If an existing actions/setup-node step lacks `cache:`, prefer to add the
    # cache key to its `with:` block. Preserves matrix expressions like
    # `node-version: ${{ matrix.node-version }}`.
    for step in steps:
        if not isinstance(step, dict):
            continue
        uses = step.get("uses")
        if not (isinstance(uses, str) and uses.startswith("actions/setup-node@")):
            continue
        with_block = step.get("with")
        if with_block is None:
            step["with"] = CommentedMap({"cache": finding.detected_ecosystem})
        elif isinstance(with_block, dict) and not with_block.get("cache"):
            with_block["cache"] = finding.detected_ecosystem
        else:
            continue  # already has cache, look at next step
        # Unwrap CommentedMap to plain dict at every level so downstream consumers
        # (e.g. the commit message builder) can do .get('with', {}).get('cache').
        return {
            "name": step.get("name"),
            "uses": step.get("uses"),
            "with": dict(step.get("with") or {}),
        }

    # Otherwise insert a new setup step before the install.
    new_step = CommentedMap()
    new_step["name"] = f"Setup Node with {finding.detected_ecosystem} cache"
    new_step["uses"] = setup_action
    new_step["with"] = CommentedMap(setup_with)
    insert_idx = finding.install_step_index
    if insert_idx > 0 and isinstance(steps[0], dict) \
       and isinstance(steps[0].get("uses"), str) \
       and steps[0]["uses"].startswith("actions/checkout@"):
        insert_idx = max(1, insert_idx)
    steps.insert(insert_idx, new_step)
    return dict(new_step)


def _ensure_workflow_dispatch(data: Any) -> None:
    """Mutate `on:` block to include workflow_dispatch (idempotent)."""
    # YAML 1.1 quirk: `on:` parses as True. Handle both keys.
    key = "on" if "on" in data else (True if True in data else "on")
    on = data.get(key)
    if on is None:
        data[key] = CommentedMap({"workflow_dispatch": CommentedMap()})
    elif isinstance(on, str):
        data[key] = CommentedMap({on: CommentedMap(), "workflow_dispatch": CommentedMap()})
    elif isinstance(on, list):
        if "workflow_dispatch" not in on:
            on.append("workflow_dispatch")
    elif isinstance(on, dict):
        if "workflow_dispatch" not in on:
            on["workflow_dispatch"] = CommentedMap()


def propose_cache_patch(original_yaml: str, finding: CacheFinding) -> PatchProposal:
    # PR YAML : cache change only
    y1 = _yaml()
    data_pr = y1.load(original_yaml)
    inserted = _insert_cache_step(data_pr, finding)
    buf_pr = StringIO()
    y1.dump(data_pr, buf_pr)
    pr_yaml = buf_pr.getvalue()

    # Experiment YAML : cache + workflow_dispatch
    y2 = _yaml()
    data_exp = y2.load(original_yaml)
    _insert_cache_step(data_exp, finding)
    _ensure_workflow_dispatch(data_exp)
    buf_exp = StringIO()
    y2.dump(data_exp, buf_exp)
    exp_yaml = buf_exp.getvalue()

    diff = "\n".join(difflib.unified_diff(
        original_yaml.splitlines(),
        pr_yaml.splitlines(),
        fromfile=finding.workflow_file,
        tofile=finding.workflow_file, lineterm="",
    ))
    return PatchProposal(
        workflow_file=finding.workflow_file,
        job_name=finding.job_name,
        patched_yaml=pr_yaml,
        experiment_yaml=exp_yaml,
        diff=diff,
        inserted_step=inserted,
    )
