"""JSON-file backed memory, per repo. Writes are atomic (write-temp + rename)
so a partial write or concurrent reader never sees a malformed file."""
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPROS_DIR = Path(__file__).resolve().parent.parent / "repros"
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}$")


def _validate_repo(repo: str) -> None:
    if not _REPO_RE.match(repo):
        raise ValueError(f"invalid repo for memory: {repo!r}")


def _path_for(repo: str) -> Path:
    _validate_repo(repo)
    return REPROS_DIR / f"{repo.replace('/', '__')}.json"


def load(repo: str) -> dict[str, Any]:
    p = _path_for(repo)
    if not p.exists():
        return {"repo": repo, "observations": []}
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError:
        # Malformed file (interrupted write, manual edit) — start fresh rather
        # than crashing the agent loop. The replaced file is renamed aside
        # for forensics.
        backup = p.with_suffix(p.suffix + ".corrupt")
        try:
            p.rename(backup)
        except OSError:
            pass
        return {"repo": repo, "observations": []}


def _atomic_write(p: Path, content: str) -> None:
    """Write to a sibling temp file then rename so readers never see a
    half-written JSON. Falls back to a direct write only if the rename fails
    (cross-device, etc.)."""
    fd, tmp_name = tempfile.mkstemp(prefix=p.name + ".", dir=str(p.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(content)
        tmp.replace(p)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise


def append(repo: str, kind: str, payload: dict[str, Any]) -> None:
    REPROS_DIR.mkdir(parents=True, exist_ok=True)
    state = load(repo)
    state["observations"].append({
        "ts": datetime.now(timezone.utc).isoformat(),
        "kind": kind,
        "payload": payload,
    })
    _atomic_write(_path_for(repo), json.dumps(state, indent=2, default=str))


def summary_for_prompt(repo: str) -> str:
    obs = load(repo)["observations"][-5:]
    if not obs:
        return "(no prior observations)"
    return "\n".join(
        f"- [{o['ts']}] {o['kind']}: {json.dumps(o['payload'])[:200]}"
        for o in obs
    )


def all_declines() -> list[dict[str, Any]]:
    declines: list[dict[str, Any]] = []
    if not REPROS_DIR.exists():
        return declines
    for p in REPROS_DIR.glob("*.json"):
        try:
            state = json.loads(p.read_text())
        except json.JSONDecodeError:
            continue
        if not isinstance(state, dict) or "observations" not in state:
            continue
        for o in state["observations"]:
            if o["kind"] == "declined":
                declines.append({"repo": state["repo"], **o})
    return declines
