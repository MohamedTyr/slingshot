"""gh CLI shell-out wrappers. No HTTP client code."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from tenacity import retry, stop_after_attempt, wait_exponential

from slingshot.models import RunHistory, RunSummary, JobTiming, StepTiming


# Strict allowlists. Repo and workflow path values may reach us from CLI args,
# LLM tool calls, or MCP clients — all untrusted boundaries.
REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}$")
REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
WORKFLOW_PATH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_EPOCH = datetime.fromtimestamp(0, tz=timezone.utc)
_SECRET_FLAGS = {"-F", "-f", "--field", "--raw-field"}


def validate_repo(repo: str) -> str:
    if not REPO_RE.match(repo):
        raise ValueError(f"invalid repo format: {repo!r}")
    return repo


def validate_ref(ref: str) -> str:
    if not REF_RE.match(ref):
        raise ValueError(f"invalid git ref: {ref!r}")
    return ref


def validate_workflow_path(path: str) -> str:
    if path.startswith("/") or ".." in Path(path).parts:
        raise ValueError(f"path traversal rejected: {path!r}")
    if not WORKFLOW_PATH_RE.match(path):
        raise ValueError(f"invalid workflow path: {path!r}")
    return path


def _redact(args: tuple[str, ...]) -> str:
    """Sanitize argv for inclusion in error messages: drop values that follow
    flag-with-value patterns commonly used for credentials."""
    redacted: list[str] = []
    skip_next = False
    for a in args:
        if skip_next:
            redacted.append("<redacted>")
            skip_next = False
            continue
        redacted.append(a)
        if a in _SECRET_FLAGS:
            skip_next = True
    return " ".join(redacted)


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=8))
def _gh(*args: str, timeout: int = 60) -> str:
    proc = subprocess.run(
        ["gh", *args], capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh failed: {_redact(args)} :: {proc.stderr.strip()}")
    return proc.stdout


def _iso(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def list_workflow_runs_impl(
    repo: str, workflow_file: str, n: int = 10,
    branch: str | None = None, status: str | None = None,
) -> RunHistory:
    validate_repo(repo)
    validate_workflow_path(workflow_file)
    wf_name = workflow_file.split("/")[-1]
    qs = f"?per_page={n}"
    if branch:
        qs += f"&branch={branch}"
    if status:
        qs += f"&status={status}"
    out = _gh("api", f"/repos/{repo}/actions/workflows/{wf_name}/runs{qs}",
              "--jq", ".workflow_runs")
    raw = json.loads(out)
    runs: list[RunSummary] = []
    for r in raw[:n]:
        started = _iso(r.get("run_started_at") or r.get("created_at"))
        completed = _iso(r.get("updated_at"))
        if started is None or completed is None:
            # Skip rows missing timestamps rather than substituting epoch and
            # corrupting downstream ranking.
            continue
        runs.append(RunSummary(
            run_id=r["id"],
            workflow_file=workflow_file,
            head_sha=r["head_sha"],
            started_at=started,
            completed_at=completed,
            conclusion=r.get("conclusion") or r.get("status"),
        ))
    return RunHistory(repo=repo, workflow_file=workflow_file, runs=runs)


def get_run_step_timings_impl(repo: str, run_id: int) -> list[JobTiming]:
    validate_repo(repo)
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
    """Shallow-clone the repo into a tempdir and read the file. Uses git clone
    over HTTPS; gh auth setup-git handles credentials. Validates inputs to
    block path traversal and ref injection. Cleans up its own tempdir."""
    validate_repo(repo)
    validate_workflow_path(path)
    if ref is not None:
        validate_ref(ref)

    base = os.environ.get("SLINGSHOT_CLONE_BASE")
    if base:
        parent = Path(base)
        parent.mkdir(parents=True, exist_ok=True)
        owns_parent = False
    else:
        parent = Path(tempfile.mkdtemp(prefix="slingshot-fetch-"))
        owns_parent = True

    target = parent / repo.split("/")[-1]
    try:
        if target.exists():
            shutil.rmtree(target)
        args = ["clone", "--depth", "1"]
        if ref:
            args.extend(["--branch", ref])
        args.extend([f"https://github.com/{repo}.git", str(target)])
        proc = subprocess.run(["git", *args], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise RuntimeError(f"git clone failed: {proc.stderr.strip()}")
        # Containment check: resolve and confirm the file stays under target.
        full = (target / path).resolve()
        if not str(full).startswith(str(target.resolve()) + os.sep) and full != target.resolve():
            raise ValueError(f"path traversal rejected: {path!r}")
        return full.read_text()
    finally:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        if owns_parent and parent.exists():
            shutil.rmtree(parent, ignore_errors=True)


def fork_repo_impl(repo: str) -> str:
    """Fork (idempotent). Returns 'user/repo'."""
    validate_repo(repo)
    try:
        _gh("repo", "fork", repo, "--clone=false")
    except RuntimeError as e:
        if "already exists" not in str(e).lower():
            raise
    user = _gh("api", "/user", "--jq", ".login").strip()
    name = repo.split("/")[-1]
    fork = f"{user}/{name}"
    validate_repo(fork)
    return fork


def enable_actions_on_fork_impl(fork_repo: str) -> None:
    validate_repo(fork_repo)
    _gh("api", "-X", "PUT",
        f"/repos/{fork_repo}/actions/permissions",
        "-F", "enabled=true",
        "-f", "allowed_actions=all")


def get_default_branch_impl(repo: str) -> str:
    validate_repo(repo)
    return _gh("api", f"/repos/{repo}", "--jq", ".default_branch").strip()


def authenticated_user() -> str:
    return _gh("api", "/user", "--jq", ".login").strip()
