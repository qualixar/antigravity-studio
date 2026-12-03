"""Read-only, tolerant view of a project's manifest (movie or faceless) for the review page and packaging.

Manifests grow fields across versions, so everything here reads with ``.get`` and never assumes a
field exists. Nothing in this module writes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import read_json, safe_resolve_inside

MANIFEST_NAMES = ("movie.manifest.json", "faceless.manifest.json")
DEFAULT_SHOT_SEC = 5.0


def fix_input(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def project_path(project_dir: str) -> Path:
    path = Path(project_dir).expanduser()
    if not path.is_dir():
        raise fix_input("no_project", "The project folder was not found.", "Check the folder path and try again.")
    return path


def load_manifest(project_dir: Path) -> tuple[str, dict[str, Any]]:
    """Return (file name, manifest) for the first manifest found. Raises FIX_INPUT when none is readable."""
    for name in MANIFEST_NAMES:
        path = project_dir / name
        if not path.is_file():
            continue
        try:
            data = read_json(path)
        except (OSError, ValueError) as exc:
            raise fix_input("bad_manifest", f"{name} could not be read.", f"Fix or restore {name}.") from exc
        if isinstance(data, dict):
            return name, data
        raise fix_input("bad_manifest", f"{name} is not a JSON object.", f"Fix or restore {name}.")
    raise fix_input("no_manifest", "No movie or faceless manifest was found in this project.",
                    "Run agstudio movie init (or faceless init) first.")


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def shots_of(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    raw = manifest.get("shots") if isinstance(manifest.get("shots"), list) else manifest.get("beats")
    shots = [s for s in raw if isinstance(s, dict)] if isinstance(raw, list) else []
    return sorted(shots, key=lambda s: _int(s.get("order"), 0))


def number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def shot_duration(shot: dict[str, Any]) -> float:
    value = number(shot.get("duration_sec"))
    return value if value is not None and value > 0 else DEFAULT_SHOT_SEC


def keyframe_of(shot: dict[str, Any]) -> dict[str, Any]:
    kf = shot.get("keyframe")
    return kf if isinstance(kf, dict) else {}


def keyframe_rel(shot: dict[str, Any]) -> str | None:
    value = keyframe_of(shot).get("start")
    return value if isinstance(value, str) and value else None


def judgements_of(holder: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalise ``judgements`` / ``gates`` given as a list or a {dimension: result} map to a list of dicts."""
    out: list[dict[str, Any]] = []
    for key in ("judgements", "gates"):
        raw = holder.get(key)
        if isinstance(raw, dict):
            for dim, value in raw.items():
                item = dict(value) if isinstance(value, dict) else {"status": str(value)}
                out.append({"dimension": str(dim), **item})
        elif isinstance(raw, list):
            out.extend(dict(v) for v in raw if isinstance(v, dict))
        if out:
            break
    return out


def candidate_score(shot: dict[str, Any], rel: str) -> float | None:
    """Best available score for a keyframe: its own ``score``, a matching candidate's, or the mean judgement."""
    kf = keyframe_of(shot)
    own = number(kf.get("score"))
    if own is not None:
        return own
    for cand in kf.get("candidates") or []:
        if isinstance(cand, dict) and cand.get("path") == rel:
            found = number(cand.get("score"))
            if found is not None:
                return found
    scores = [s for s in (number(j.get("score")) for j in judgements_of(kf)) if s is not None]
    return sum(scores) / len(scores) if scores else None


def safe_file(project_dir: Path, rel: Any) -> Path | None:
    """The file at a project-relative path, or None when it is absent, unsafe or not a file."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    try:
        path = safe_resolve_inside(project_dir, rel)
    except ValueError:
        return None
    return path if path.is_file() else None
