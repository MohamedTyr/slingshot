"""Eval harness with symmetric grading: findings and correct declines both count."""
import json
from pathlib import Path
from slingshot.tools import lint as lint_tools

ROOT = Path(__file__).parent
FIX = ROOT / "fixtures"


def main() -> None:
    manifest = json.loads((FIX / "manifest.json").read_text())
    results = []
    for entry in manifest:
        yaml_text = (FIX / entry["file"]).read_text()
        report = lint_tools.detect_cache_missing(yaml_text, entry["file"])
        if entry["expected_kind"] == "finding":
            ok = any(
                f.job_name == entry["job_name"] and f.detected_ecosystem == entry["ecosystem"]
                for f in report.findings
            )
            actual = "finding" if report.findings else "decline"
        else:
            ok = len(report.findings) == 0
            actual = "decline" if not report.findings else "finding"
        results.append({
            "fixture": entry["file"],
            "expected_kind": entry["expected_kind"],
            "actual_kind": actual,
            "pass": ok,
            "findings": [f.model_dump() for f in report.findings],
        })
    (ROOT / "results.json").write_text(json.dumps(results, indent=2))
    passed = sum(1 for r in results if r["pass"])
    print(f"Eval: {passed}/{len(results)} passing")


if __name__ == "__main__":
    main()
