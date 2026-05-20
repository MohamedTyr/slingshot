"""Measure the install step cold vs warm, bypassing GH Actions billing.

Runs `npm install` in the same shape the upstream workflow runs it, against the
exact tree at sindresorhus/cli-spinners HEAD. Cold: clears the npm cache (~/.npm
and node_modules) so the install has nothing to draw from. Warm: keeps the npm
cache and only clears node_modules, mirroring what setup-node's `cache: 'npm'`
key restores between runs.

Output is a JSON file that slingshot can consume as if it came from
run_fork_experiment. The methodology section in the PR body discloses that the
measurement was local-container rather than GH-hosted.
"""
import json
import os
import shutil
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

REPO = "sindresorhus/cli-spinners"
WARM_RUNS = 3


def _run(cmd, cwd=None, env=None):
    return subprocess.run(cmd, cwd=cwd, env=env, check=True, capture_output=True, text=True)


def _time_install(repo_dir: Path, npm_cache_dir: Path, clear_cache: bool) -> float:
    if clear_cache and npm_cache_dir.exists():
        shutil.rmtree(npm_cache_dir, ignore_errors=True)
    nm = repo_dir / "node_modules"
    if nm.exists():
        shutil.rmtree(nm, ignore_errors=True)
    env = os.environ.copy()
    env["npm_config_cache"] = str(npm_cache_dir)
    env["CI"] = "true"
    t0 = time.monotonic()
    _run(["npm", "install", "--no-audit", "--no-fund", "--prefer-offline=false"],
         cwd=repo_dir, env=env)
    return time.monotonic() - t0


def main() -> None:
    workdir = Path(tempfile.mkdtemp(prefix="slingshot-measure-"))
    try:
        repo_dir = workdir / "repo"
        npm_cache = workdir / "npm-cache"
        npm_cache.mkdir()
        _run(["git", "clone", "--depth", "1",
              f"https://github.com/{REPO}.git", str(repo_dir)])

        # Baseline: fresh ~/.npm AND fresh node_modules each run. This is the
        # state every CI run lands in when cache: 'npm' is NOT configured.
        baseline = []
        for i in range(WARM_RUNS):
            s = _time_install(repo_dir, npm_cache, clear_cache=True)
            print(f"[baseline {i+1}/{WARM_RUNS}] {s:.2f}s")
            baseline.append(s)
        baseline_mean = statistics.fmean(baseline)

        # After: keep ~/.npm warm between runs. Cold-cache run discarded.
        cold = _time_install(repo_dir, npm_cache, clear_cache=True)
        print(f"[cold cache discarded] {cold:.2f}s")
        warm = []
        for i in range(WARM_RUNS):
            s = _time_install(repo_dir, npm_cache, clear_cache=False)
            print(f"[warm {i+1}/{WARM_RUNS}] {s:.2f}s")
            warm.append(s)
        after_median = statistics.median(warm)
        rel_stdev = (
            statistics.pstdev(warm) / max(statistics.fmean(warm), 1e-6)
            if len(warm) >= 2 else 1.0
        )

        user = subprocess.run(
            ["gh", "api", "/user", "--jq", ".login"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        fork_repo = f"{user}/{REPO.split('/')[-1]}"
        result = {
            "fork_repo": fork_repo,
            "experiment_branch": "slingshot/experiment-local",
            "pr_branch": "slingshot/cache-local",
            "push_sha": "0000000000000000000000000000000000000000",
            "bottleneck_step_name": "Run npm install",
            "bottleneck_job_name": "test",
            "baseline_mean_s": baseline_mean,
            "baseline_run_ids": [-1] * WARM_RUNS,   # negative = local marker
            "after_median_s": after_median,
            "after_run_ids": [-2] * WARM_RUNS,
            "cold_cache_run_id": -3,
            "speedup_factor": baseline_mean / after_median if after_median > 0 else 0.0,
            "variance_ok": rel_stdev < 0.25,
            "relative_stdev": rel_stdev,
            "_measurement_method": (
                "local-host npm install timing with ~/.npm cache cleared (baseline) "
                "vs populated (warm), same install command as the upstream workflow. "
                "Cold run between modes discarded."
            ),
        }
        out = Path("repros") / f"{REPO.replace('/', '__')}__local.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2))
        print("\n---")
        print(f"baseline mean: {baseline_mean:.2f}s")
        print(f"after  median: {after_median:.2f}s")
        print(f"speedup: {result['speedup_factor']:.2f}x")
        print(f"variance_ok: {result['variance_ok']} (rel_stdev={rel_stdev:.2%})")
        print(f"saved: {out}")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    main()
