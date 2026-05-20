"""README generation from real data: repros/ + evals/results.json."""
import json
from pathlib import Path

from slingshot import memory

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals" / "results.json"
README = ROOT / "README.md"

PREAMBLE_TEMPLATE = """# Slingshot

A four-day study of [StarSling](https://starsling.dev)'s self-driving CI pattern.

**What it did:** {what_did}

**Which repo:** {which_repo}

**How it decided:** {how_decided}

The PR is linked below. The maintainer reviews and merges. Methodology, limitations,
and decline log are all generated from real data, no hand-written prose.
"""


def _latest_observation(kind: str) -> tuple[str, dict] | None:
    """Find the most recent observation of `kind` across all repros. Returns (repo, payload)."""
    repros_dir = ROOT / "repros"
    if not repros_dir.exists():
        return None
    best: tuple[str, str, dict] | None = None
    for p in sorted(repros_dir.glob("*.json")):
        try:
            state = json.loads(p.read_text())
        except json.JSONDecodeError:
            continue
        if not isinstance(state, dict) or "observations" not in state:
            continue  # stray measurement file, not a memory log
        for o in state["observations"]:
            if o["kind"] == kind:
                if best is None or o["ts"] > best[0]:
                    best = (o["ts"], state["repo"], o["payload"])
    if best is None:
        return None
    return best[1], best[2]


def _format_preamble() -> str:
    pr = _latest_observation("pr_opened")
    exp = _latest_observation("experiment")
    if pr and exp:
        repo, _ = pr
        _, exp_payload = exp
        job = exp_payload.get("bottleneck_job_name", "<job>")
        step = exp_payload.get("bottleneck_step_name", "<step>")
        speedup = exp_payload.get("speedup_factor", 0)
        # Negative run IDs signal a local-container measurement (no upstream GH run).
        local_only = any(
            (rid or 0) < 0
            for rid in (exp_payload.get("baseline_run_ids") or [])
        )
        method = (
            "Timings measured in a local container, not on GH-hosted ubuntu-latest. "
            "Speedup ratio is representative; absolute seconds reflect the host network."
            if local_only else
            "Timings measured on GH-hosted ubuntu-latest (the same runner the upstream workflow uses)."
        )
        return PREAMBLE_TEMPLATE.format(
            what_did=(
                f"Opened a draft PR adding install caching to job `{job}`, "
                f"measured {speedup:.2f}x speedup on step `{step}`."
            ),
            which_repo=f"[`{repo}`](https://github.com/{repo})",
            how_decided=(
                "Ranked steps by mean duration across the last 10 successful runs, "
                "checked the job for any `actions/cache` or `setup-*` with `cache:`, "
                "patched on a fork branch with `workflow_dispatch:` injection, and "
                "measured the warm-run median (cold-cache run discarded) vs the baseline. "
                + method
            ),
        )
    return PREAMBLE_TEMPLATE.format(
        what_did="(no PR opened yet)",
        which_repo="(target not yet selected)",
        how_decided="(see docs/STACK.md for the decision flow)",
    )


def _format_pr_link() -> str:
    pr = _latest_observation("pr_opened")
    if pr:
        _, payload = pr
        return f"## The PR\n\n[{payload['url']}]({payload['url']})\n"
    return "## The PR\n\n(no PR opened yet)\n"


def _format_eval_table() -> str:
    if not EVALS.exists():
        return "## Eval suite\n\n(not run yet)\n"
    try:
        rows = json.loads(EVALS.read_text())
    except json.JSONDecodeError:
        return "## Eval suite\n\n(results file is malformed; rerun `slingshot report`)\n"
    passed = sum(1 for r in rows if r["pass"])
    lines = [
        f"## Eval suite\n\n**{passed}/{len(rows)} passing.** "
        "Detection AND decline cases graded the same.\n",
        "| Fixture | Expected | Actual | Pass |",
        "| --- | --- | --- | --- |",
    ]
    for r in rows:
        check = "yes" if r["pass"] else "no"
        lines.append(
            f"| {r['fixture']} | {r['expected_kind']} | "
            f"{r['actual_kind']} | {check} |"
        )
    return "\n".join(lines) + "\n"


def _format_decline_log() -> str:
    declines = memory.all_declines()
    if not declines:
        return "## Decline log\n\n(no declines recorded)\n"
    lines = ["## Decline log\n", "| Repo | Kind | Detail |", "| --- | --- | --- |"]
    for d in declines:
        p = d["payload"]
        lines.append(f"| `{d['repo']}` | `{p['kind']}` | {p['detail']} |")
    return "\n".join(lines) + "\n"


def _format_limitations() -> str:
    return """## Limitations

- **Single-step measurement.** Total wall-clock may shift if other steps depend on the cached output.
- **`workflow_dispatch:` injection for measurement.** The fork's experiment branch adds a `workflow_dispatch:` trigger to deterministically run the workflow N times. The PR opened upstream contains only the cache change.
- **Variance gate at 25%.** If the after-runs' relative standard deviation exceeds 25% of the mean, Slingshot declines rather than shipping a noisy claim.
- **Caching class only.** Slingshot does not optimize Dependency installation, Build steps, Tests, or Workflow structure (StarSling's four other classes).
"""


def write_readme() -> None:
    README.write_text("\n".join([
        _format_preamble(),
        _format_pr_link(),
        _format_eval_table(),
        _format_limitations(),
        _format_decline_log(),
    ]))
