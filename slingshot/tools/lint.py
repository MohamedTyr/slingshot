"""Cache-missing heuristic + actionlint validation.

The only custom detection code in the project. actionlint validates YAML correctness;
this heuristic detects the optimization opportunity.
"""
import json
import re
import subprocess
from typing import Any

from ruamel.yaml import YAML

from slingshot.models import LintReport, CacheFinding


INSTALL_PATTERNS = {
    "npm":  [r"\bnpm ci\b", r"\bnpm install\b", r"\bnpm i\b(?!\w)"],
    "pnpm": [r"\bpnpm install\b", r"\bpnpm i\b(?!\w)"],
    "yarn": [r"\byarn install\b", r"\byarn --frozen-lockfile\b", r"^\s*yarn\s*$"],
}


def actionlint_validate(yaml_text: str) -> list[str]:
    """Returns list of error strings; empty list means valid."""
    try:
        proc = subprocess.run(
            ["actionlint", "-format", "{{json .}}", "-"],
            input=yaml_text, capture_output=True, text=True, timeout=30,
        )
    except FileNotFoundError:
        return ["actionlint binary not found on PATH"]
    if proc.returncode != 0 and not proc.stdout.strip():
        return [f"actionlint crashed: {proc.stderr.strip()[:200]}"]
    if not proc.stdout.strip():
        return []
    try:
        errors = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return [f"actionlint emitted unparseable output: {proc.stdout[:200]}"]
    return [f"line {e.get('line')}: {e.get('message')}" for e in errors]


def _parse_on_triggers(on_block: Any) -> tuple[list[str], bool, bool]:
    """Returns (event_names, has_paths_filter, declares_workflow_dispatch)."""
    if on_block is None:
        return [], False, False
    if isinstance(on_block, str):
        return [on_block], False, on_block == "workflow_dispatch"
    if isinstance(on_block, list):
        return list(on_block), False, "workflow_dispatch" in on_block
    if isinstance(on_block, dict):
        events = list(on_block.keys())
        has_paths = any(
            isinstance(v, dict) and ("paths" in v or "paths-ignore" in v)
            for v in on_block.values()
        )
        return events, has_paths, "workflow_dispatch" in on_block
    return [], False, False


def detect_cache_missing(yaml_text: str, workflow_file: str) -> LintReport:
    yaml = YAML()
    data = yaml.load(yaml_text)
    actionlint_errors = actionlint_validate(yaml_text)
    # YAML 1.1 quirk: bare `on:` is parsed as boolean True. Handle both keys.
    on_block = data.get("on") if data.get("on") is not None else data.get(True)
    on_events, has_paths_filter, declares_wd = _parse_on_triggers(on_block)

    findings: list[CacheFinding] = []
    jobs = data.get("jobs", {}) or {}
    for job_name, job in jobs.items():
        if not isinstance(job, dict):
            continue
        steps = job.get("steps", []) or []
        has_cache_action = any(
            isinstance(s, dict) and isinstance(s.get("uses"), str)
            and s["uses"].startswith("actions/cache@")
            for s in steps
        )
        has_setup_cache_kw = any(
            isinstance(s, dict) and isinstance(s.get("uses"), str)
            and s["uses"].startswith(("actions/setup-node@", "actions/setup-python@"))
            and isinstance(s.get("with"), dict) and s["with"].get("cache")
            for s in steps
        )
        if has_cache_action or has_setup_cache_kw:
            continue
        for idx, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            run_cmd = step.get("run") or ""
            matched = False
            for eco, patterns in INSTALL_PATTERNS.items():
                if any(re.search(p, run_cmd) for p in patterns):
                    first_line = (run_cmd.strip().splitlines() or [""])[0][:120]
                    findings.append(CacheFinding(
                        workflow_file=workflow_file,
                        job_name=job_name,
                        install_step_index=idx,
                        install_command=first_line,
                        detected_ecosystem=eco,  # type: ignore
                        reason=f"Job '{job_name}' runs '{eco}' install without a cache action or setup-*/cache key.",
                    ))
                    matched = True
                    break
            if matched:
                break  # one finding per job
    return LintReport(
        workflow_file=workflow_file,
        findings=findings,
        actionlint_errors=actionlint_errors,
        on_triggers=on_events,
        has_paths_filter=has_paths_filter,
        declares_workflow_dispatch=declares_wd,
    )
