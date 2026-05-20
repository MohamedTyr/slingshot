"""Day-0.5 manual validation of the chosen target repo.

Usage: uv run python scripts/dry_run_fork.py owner/repo .github/workflows/ci.yml job-name step-name

Performs the full fork to enable Actions to sync to patch to push to workflow_dispatch to
watch to pull timings loop, with no abstractions. If this passes, run_fork_experiment will
pass too. If this fails, the repo is rejected.
"""
import json
import subprocess
import sys
import tempfile
import time
from io import StringIO
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap


def sh(*args, cwd=None, timeout=300):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise SystemExit(f"FAILED: {' '.join(args)}\n{r.stderr}")
    return r.stdout


def main():
    if len(sys.argv) < 5:
        print(__doc__)
        raise SystemExit(2)
    repo, wf_path, job_name, step_name = sys.argv[1:5]
    user = sh("gh", "api", "/user", "--jq", ".login").strip()
    fork = f"{user}/{repo.split('/')[-1]}"
    wf_name = wf_path.split("/")[-1]
    subprocess.run(["gh", "repo", "fork", repo, "--clone=false"], check=False)
    sh("gh", "api", "-X", "PUT", f"/repos/{fork}/actions/permissions",
       "-F", "enabled=true", "-f", "allowed_actions=all")
    default = sh("gh", "api", f"/repos/{repo}", "--jq", ".default_branch").strip()
    with tempfile.TemporaryDirectory() as td:
        rd = Path(td) / "repo"
        sh("gh", "repo", "clone", fork, str(rd))
        sh("git", "remote", "add", "upstream", f"https://github.com/{repo}.git", cwd=rd)
        sh("git", "fetch", "upstream", default, cwd=rd)
        sh("git", "checkout", default, cwd=rd)
        sh("git", "reset", "--hard", f"upstream/{default}", cwd=rd)
        sh("git", "push", "origin", default, "--force", cwd=rd)
        wf_file = rd / wf_path
        y = YAML()
        y.preserve_quotes = True
        y.width = 4096
        data = y.load(wf_file.read_text())
        # YAML 1.1: bare `on:` parses as boolean True (not the string "on"). Check both keys.
        on_key = "on" if "on" in data else (True if True in data else "on")
        on = data.get(on_key)
        if on is None:
            data[on_key] = CommentedMap({"workflow_dispatch": CommentedMap()})
        elif isinstance(on, str):
            data[on_key] = CommentedMap({on: CommentedMap(), "workflow_dispatch": CommentedMap()})
        elif isinstance(on, list) and "workflow_dispatch" not in on:
            on.append("workflow_dispatch")
        elif isinstance(on, dict) and "workflow_dispatch" not in on:
            on["workflow_dispatch"] = CommentedMap()
        buf = StringIO()
        y.dump(data, buf)
        wf_file.write_text(buf.getvalue())
        sh("git", "checkout", "-b", "dryrun-test", cwd=rd)
        sh("git", "add", wf_path, cwd=rd)
        sh("git", "-c", "user.email=dryrun@x", "-c", "user.name=dryrun",
           "commit", "-m", "dryrun: add workflow_dispatch", cwd=rd)
        sh("git", "push", "-u", "origin", "dryrun-test", cwd=rd)

    sh("gh", "workflow", "run", wf_name, "--repo", fork, "--ref", "dryrun-test")
    run_id = None
    for _ in range(15):
        time.sleep(5)
        rows = json.loads(sh("gh", "run", "list", "--repo", fork, "--workflow", wf_name,
                             "--branch", "dryrun-test", "--limit", "5",
                             "--json", "databaseId,event,status,headSha"))
        dispatched = [r for r in rows if r.get("event") == "workflow_dispatch"]
        if dispatched:
            run_id = dispatched[0]["databaseId"]
            break
    if run_id is None:
        raise SystemExit("FAIL: dispatch run never appeared")
    subprocess.run(["gh", "run", "watch", str(run_id), "--repo", fork,
                    "--exit-status", "--interval", "10"], timeout=1800, check=False)
    jobs = json.loads(sh("gh", "api", f"/repos/{fork}/actions/runs/{run_id}/jobs", "--jq", ".jobs"))
    for j in jobs:
        if j["name"] != job_name:
            continue
        for s in j.get("steps", []):
            if s["name"] == step_name and s.get("started_at") and s.get("completed_at"):
                print(f"OK: step '{step_name}' ran in fork run {run_id}")
                return
    raise SystemExit(f"FAIL: step '{step_name}' not found in fork run")


if __name__ == "__main__":
    main()
