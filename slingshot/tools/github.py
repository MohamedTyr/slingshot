"""gh CLI shell-out wrappers. No HTTP client code."""
import json
import os
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from tenacity import retry, stop_after_attempt, wait_exponential

from slingshot.models import RunHistory, RunSummary, JobTiming, StepTiming


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=8))
def _gh(*args: str, timeout: int = 60) -> str:
    proc = subprocess.run(
        ["gh", *args], capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh failed: {' '.join(args)} :: {proc.stderr.strip()}")
    return proc.stdout


def _iso(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def list_workflow_runs_impl(
    repo: str, workflow_file: str, n: int = 10,
    branch: str | None = None, status: str | None = None,
) -> RunHistory:
    wf_name = workflow_file.split("/")[-1]
    qs = f"?per_page={n}"
    if branch:
        qs += f"&branch={branch}"
    if status:
        qs += f"&status={status}"
    out = _gh("api", f"/repos/{repo}/actions/workflows/{wf_name}/runs{qs}",
              "--jq", ".workflow_runs")
    raw = json.loads(out)
    runs = [
        RunSummary(
            run_id=r["id"],
            workflow_file=workflow_file,
            head_sha=r["head_sha"],
            started_at=_iso(r.get("run_started_at") or r["created_at"]) or datetime.fromtimestamp(0),
            completed_at=_iso(r.get("updated_at")) or datetime.fromtimestamp(0),
            conclusion=r.get("conclusion") or r.get("status"),
        )
        for r in raw[:n]
    ]
    return RunHistory(repo=repo, workflow_file=workflow_file, runs=runs)


def get_run_step_timings_impl(repo: str, run_id: int) -> list[JobTiming]:
    out = _gh("api", f"/repos/{repo}/actions/runs/{run_id}/jobs", "--jq", ".jobs")
    jobs = json.loads(out)
    results: list[JobTiming] = []
    for j in jobs:
        steps: list[StepTiming] = []
        for s in j.get("steps", []) or []:
            start = _iso(s.get("started_at"))
            end = _iso(s.get("completed_at"))
            if not start or not end:
                continue
            steps.append(StepTiming(
                name=s["name"], started_at=start, completed_at=end,
                duration_s=(end - start).total_seconds(),
            ))
        results.append(JobTiming(
            job_id=j["id"], job_name=j["name"], run_id=run_id, steps=steps,
        ))
    return results


def fetch_workflow_yaml_impl(repo: str, path: str, ref: str | None = None) -> str:
    """Shallow-clone the repo and read the file. More robust than the contents API
    (no 1MB limit). Uses git clone over HTTPS; gh auth setup-git handles credentials."""
    base = os.environ.get("SLINGSHOT_CLONE_BASE")
    parent = Path(base) if base else Path(tempfile.mkdtemp(prefix="slingshot-"))
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / repo.split("/")[-1]
    if target.exists():
        import shutil
        shutil.rmtree(target)
    args = ["clone", "--depth", "1"]
    if ref:
        args.extend(["--branch", ref])
    args.extend([f"https://github.com/{repo}.git", str(target)])
    proc = subprocess.run(["git", *args], capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError(f"git clone failed: {proc.stderr.strip()}")
    return (target / path).read_text()


def fork_repo_impl(repo: str) -> str:
    """Fork (idempotent). Returns 'user/repo'."""
    try:
        _gh("repo", "fork", repo, "--clone=false")
    except RuntimeError as e:
        if "already exists" not in str(e).lower():
            raise
    user = _gh("api", "/user", "--jq", ".login").strip()
    name = repo.split("/")[-1]
    return f"{user}/{name}"


def enable_actions_on_fork_impl(fork_repo: str) -> None:
    _gh("api", "-X", "PUT",
        f"/repos/{fork_repo}/actions/permissions",
        "-F", "enabled=true",
        "-f", "allowed_actions=all")


def get_default_branch_impl(repo: str) -> str:
    return _gh("api", f"/repos/{repo}", "--jq", ".default_branch").strip()
