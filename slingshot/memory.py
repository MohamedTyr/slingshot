"""JSON-file backed memory, per repo."""
import json
from pathlib import Path
from datetime import datetime, timezone

REPROS_DIR = Path(__file__).resolve().parent.parent / "repros"


def _path_for(repo: str) -> Path:
    return REPROS_DIR / f"{repo.replace('/', '__')}.json"


def load(repo: str) -> dict:
    p = _path_for(repo)
    if not p.exists():
        return {"repo": repo, "observations": []}
    return json.loads(p.read_text())


def append(repo: str, kind: str, payload: dict) -> None:
    REPROS_DIR.mkdir(parents=True, exist_ok=True)
    state = load(repo)
    state["observations"].append({
        "ts": datetime.now(timezone.utc).isoformat(),
        "kind": kind,
        "payload": payload,
    })
    _path_for(repo).write_text(json.dumps(state, indent=2, default=str))


def summary_for_prompt(repo: str) -> str:
    obs = load(repo)["observations"][-5:]
    if not obs:
        return "(no prior observations)"
    return "\n".join(
        f"- [{o['ts']}] {o['kind']}: {json.dumps(o['payload'])[:200]}"
        for o in obs
    )


def all_declines() -> list[dict]:
    declines: list[dict] = []
    if not REPROS_DIR.exists():
        return declines
    for p in REPROS_DIR.glob("*.json"):
        state = json.loads(p.read_text())
        for o in state["observations"]:
            if o["kind"] == "declined":
                declines.append({"repo": state["repo"], **o})
    return declines
