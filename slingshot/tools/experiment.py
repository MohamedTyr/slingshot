"""Fork experiment macro tool. Uses workflow_dispatch injection on a fork-only branch."""
import datetime as _dt
import json
import logging
import os
import shutil
import statistics
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from slingshot.models import ExperimentResult, PatchProposal
from slingshot.tools.github import (
    _gh, authenticated_user, validate_repo, validate_ref,
    fork_repo_impl, enable_actions_on_fork_impl,
    get_run_step_timings_impl, list_workflow_runs_impl,
    get_default_branch_impl,
)


log = logging.getLogger(__name__)


def _git(cwd: Path, *args: str, timeout: int = 120) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"git failed: git {' '.join(args)} :: {proc.stderr.strip()}")
    return proc.stdout


def _normalize_job_name(name: str) -> str:
    """Strip the matrix suffix from a runtime job name: 'test (20)' -> 'test'.

    Note: this also strips trailing ' (foo)' from any job name that legitimately
    uses parentheses (e.g. 'build (release)'). We accept that trade-off because
    matrix expansion is the overwhelmingly common case and the YAML key is what
    we need to match the lint finding against.
    """
    if "(" in name:
        return name.split(" (")[0].strip()
    return name


def _rank_bottleneck(
    repo: str, workflow_file: str, n_runs: int = 10,
) -> tuple[str, str, list[int], float]:
    """Returns (normalized_job_name, step_name, baseline_run_ids, mean_duration_s).
    Aggregates matrix-expanded jobs under their YAML key (e.g. 'test (20)' and 'test (18)'
    both contribute to the 'test' bucket)."""
    history = list_workflow_runs_impl(repo, workflow_file, n=n_runs, status="success")
    by_key: dict[tuple[str, str], list[float]] = {}
    used: list[int] = []
    for r in history.runs[:n_runs]:
        used.append(r.run_id)
        for job in get_run_step_timings_impl(repo, r.run_id):
            norm = _normalize_job_name(job.job_name)
            for st in job.steps:
                by_key.setdefault((norm, st.name), []).append(st.duration_s)
    if not by_key:
        raise RuntimeError("no step timings retrieved")
    (job_name, step_name), durations = max(by_key.items(), key=lambda kv: statistics.fmean(kv[1]))
    return job_name, step_name, used, statistics.fmean(durations)


def _watch_run_to_completion(fork: str, run_id: int) -> str:
    """Block until terminal state. Returns conclusion string. Never raises;
    any failure to read the conclusion surfaces as 'unknown', which the
    caller treats as a non-success terminal state."""
    try:
        subprocess.run(
            ["gh", "run", "watch", str(run_id), "--repo", fork,
             "--exit-status", "--interval", "10"],
            timeout=60 * 30, check=False,
        )
    except subprocess.TimeoutExpired:
        log.warning("gh run watch timed out for run %s; checking conclusion directly", run_id)
    try:
        out = subprocess.run(
            ["gh", "run", "view", str(run_id), "--repo", fork, "--json", "conclusion"],
            capture_output=True, text=True, timeout=30, check=False,
        ).stdout
    except subprocess.TimeoutExpired:
        return "unknown"
    try:
        return json.loads(out).get("conclusion") or "unknown"
    except (json.JSONDecodeError, AttributeError):
        return "unknown"


def _trigger_workflow_dispatch(fork: str, workflow_file: str, branch: str) -> int:
    """Trigger via workflow_dispatch and return the new run_id."""
    wf_name = workflow_file.split("/")[-1]
    # Record trigger timestamp BEFORE firing so we never pick up a stale prior run.
    trigger_ts = _dt.datetime.now(_dt.timezone.utc).isoformat()
    _gh("workflow", "run", wf_name, "--repo", fork, "--ref", branch, timeout=120)
    time.sleep(3)  # initial guard before polling
    for _ in range(20):
        time.sleep(5)
        out = _gh("run", "list", "--repo", fork, "--workflow", wf_name,
                  "--branch", branch, "--limit", "10",
                  "--json", "databaseId,event,status,createdAt", timeout=120)
        rows = json.loads(out)
        dispatched = [
            r for r in rows
            if r.get("event") == "workflow_dispatch"
            and r.get("createdAt", "") >= trigger_ts
        ]
        if dispatched:
            dispatched.sort(key=lambda r: r["createdAt"], reverse=True)
            return int(dispatched[0]["databaseId"])
    raise RuntimeError("workflow_dispatch run never appeared in run list")


def run_fork_experiment(
    repo: str, proposal: PatchProposal, n_warm_runs: int = 3,
) -> ExperimentResult:
    validate_repo(repo)
    fork = fork_repo_impl(repo)
    # Force-push guard: the fork must belong to the authenticated user. If
    # fork_repo_impl ever returned the wrong path (compromised API, race), we
    # refuse to push rather than overwriting unrelated work.
    me = authenticated_user()
    if not fork.startswith(f"{me}/"):
        raise RuntimeError(f"fork ownership guard tripped: {fork!r} does not belong to {me!r}")
    enable_actions_on_fork_impl(fork)
    default_branch = get_default_branch_impl(repo)
    validate_ref(default_branch)

    job_name, step_name, baseline_run_ids, baseline_mean = _rank_bottleneck(
        repo, proposal.workflow_file, n_runs=10,
    )

    suffix = uuid.uuid4().hex[:8]
    pr_branch = f"slingshot/cache-{suffix}"
    exp_branch = f"slingshot/experiment-{suffix}"
    # Initialize before the try so a finally-only path can never NameError.
    push_sha = ""

    base = os.environ.get("SLINGSHOT_CLONE_BASE")
    parent = Path(base) if base else Path(tempfile.mkdtemp(prefix="slingshot-exp-"))
    parent.mkdir(parents=True, exist_ok=True)
    repo_dir = parent / f"{fork.replace('/', '__')}-{uuid.uuid4().hex[:6]}"
    if repo_dir.exists():
        shutil.rmtree(repo_dir)
    try:
        clone = subprocess.run(
            ["git", "clone", f"https://github.com/{fork}.git", str(repo_dir)],
            capture_output=True, text=True, timeout=180,
        )
        if clone.returncode != 0:
            raise RuntimeError(f"git clone failed: {clone.stderr.strip()}")
        _git(repo_dir, "remote", "add", "upstream", f"https://github.com/{repo}.git")
        _git(repo_dir, "fetch", "upstream", default_branch)
        _git(repo_dir, "checkout", default_branch)
        _git(repo_dir, "reset", "--hard", f"upstream/{default_branch}")
        _git(repo_dir, "push", "origin", default_branch, "--force")

        # PR branch : cache change only
        _git(repo_dir, "checkout", "-b", pr_branch)
        (repo_dir / proposal.workflow_file).write_text(proposal.patched_yaml)
        _git(repo_dir, "add", proposal.workflow_file)
        _git(repo_dir, "-c", "user.email=slingshot@example.com",
             "-c", "user.name=slingshot",
             "commit", "-m",
             f"slingshot: add {proposal.inserted_step.get('with', {}).get('cache')} cache")
        push_sha = _git(repo_dir, "rev-parse", "HEAD").strip()
        _git(repo_dir, "push", "-u", "origin", pr_branch)

        # Experiment branch : cache + workflow_dispatch
        _git(repo_dir, "checkout", default_branch)
        _git(repo_dir, "checkout", "-b", exp_branch)
        (repo_dir / proposal.workflow_file).write_text(proposal.experiment_yaml)
        _git(repo_dir, "add", proposal.workflow_file)
        _git(repo_dir, "-c", "user.email=slingshot@example.com",
             "-c", "user.name=slingshot",
             "commit", "-m", "slingshot: experiment branch (cache + dispatch)")
        _git(repo_dir, "push", "-u", "origin", exp_branch)
    finally:
        if repo_dir.exists():
            shutil.rmtree(repo_dir, ignore_errors=True)

    # Trigger sequentially: cold then warm.
    cold_run_id = _trigger_workflow_dispatch(fork, proposal.workflow_file, exp_branch)
    cold_conclusion = _watch_run_to_completion(fork, cold_run_id)
    if cold_conclusion != "success":
        raise RuntimeError(
            f"fork_ci_failed: cold run {cold_run_id} ended with conclusion={cold_conclusion}"
        )

    after_run_ids: list[int] = []
    for _ in range(n_warm_runs):
        rid = _trigger_workflow_dispatch(fork, proposal.workflow_file, exp_branch)
        conc = _watch_run_to_completion(fork, rid)
        if conc != "success":
            raise RuntimeError(
                f"fork_ci_failed: warm run {rid} ended with conclusion={conc}"
            )
        after_run_ids.append(rid)

    # After-measurement: aggregate across the matrix using normalized job names.
    after_durations: list[float] = []
    for rid in after_run_ids:
        for job in get_run_step_timings_impl(fork, rid):
            if _normalize_job_name(job.job_name) != job_name:
                continue
            for st in job.steps:
                if st.name == step_name:
                    after_durations.append(st.duration_s)

    if not after_durations:
        raise RuntimeError(f"step '{step_name}' not found in fork warm runs")

    after_median = statistics.median(after_durations)
    # Single-sample case: a single observation has zero spread by definition,
    # so the variance gate must not fire defensively when only one matrix
    # entry produced a timing.
    if len(after_durations) == 1:
        rel_stdev = 0.0
    else:
        rel_stdev = statistics.pstdev(after_durations) / max(
            statistics.fmean(after_durations), 1e-6
        )
    variance_ok = rel_stdev < 0.25

    return ExperimentResult(
        fork_repo=fork,
        experiment_branch=exp_branch,
        pr_branch=pr_branch,
        push_sha=push_sha,
        bottleneck_step_name=step_name,
        bottleneck_job_name=job_name,
        baseline_mean_s=baseline_mean,
        baseline_run_ids=baseline_run_ids,
        after_median_s=after_median,
        after_run_ids=after_run_ids,
        cold_cache_run_id=cold_run_id,
        speedup_factor=(baseline_mean / after_median) if after_median > 0 else 0.0,
        variance_ok=variance_ok,
        relative_stdev=rel_stdev,
    )
