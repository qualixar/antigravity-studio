"""Shared helpers for the storyboard and shot stages: manifest reads, run state, routing, hand-offs.

The asset vault (``vault.py``) owns every write to the manifest's characters, keyframes and takes.
This module only reads the manifest, and keeps its own small run state (attempt counters, hand-off
status) in ``.studio/production.json`` so it never touches the manifest schema.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path
from typing import Any

from antigravity_studio import google_catalog, keystore, lanes
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import (
    project_lock,
    read_json,
    safe_resolve_inside,
    utc_now_iso,
    write_json_atomic,
)

MANIFEST_NAMES = ("movie.manifest.json", "faceless.manifest.json")
STATE_REL = ".studio/production.json"
HANDOFF_DIR = "handoff"
DEFAULT_AVOID = (
    "on-screen text, captions, logos or watermarks not in the references, extra or missing fingers, "
    "distorted faces, a different outfit or product than the references"
)
LANE_NAMES = ("F", "K", "H")


def fix_input(code: str, message: str, action: str, detail: str = "") -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}, None, detail))


# --------------------------------------------------------------------------- manifest


def manifest_path(project_dir: Path) -> Path:
    for name in MANIFEST_NAMES:
        candidate = project_dir / name
        if candidate.is_file():
            return candidate
    raise fix_input("no_manifest", "This folder has no movie or faceless project file.",
                    "Run the command inside a project folder, or pass its path with project_dir.")


def load_manifest(project_dir: Path) -> dict[str, Any]:
    try:
        data = read_json(manifest_path(project_dir))
    except (OSError, ValueError) as exc:
        raise fix_input("bad_manifest", "The project file could not be read.",
                        "Fix the project file, then run the step again.", str(exc)) from exc
    if isinstance(data, dict) and not isinstance(data.get("shots"), list) and isinstance(data.get("beats"), list):
        # Faceless projects keep beats; the keyframe, storyboard and take tools treat each beat as a shot.
        # Read-only view: every write goes through vault.py, which finds shots and beats alike.
        data = {**data, "shots": data["beats"]}
    if not isinstance(data, dict) or not isinstance(data.get("shots"), list):
        raise fix_input("bad_manifest", "The project file has no shots or beats list.",
                        "Add shots (movie) or beats (faceless) to the project file, then run the step again.")
    return data


def shot_list(manifest: dict[str, Any], shot_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """Shots in manifest order; ``shot_ids`` selects some (unknown id: FIX_INPUT)."""
    shots = [s for s in manifest["shots"] if isinstance(s, dict)]
    if shot_ids is None:
        return shots
    known = {str(s.get("id")) for s in shots}
    unknown = [sid for sid in shot_ids if sid not in known]
    if unknown:
        raise fix_input("unknown_shot", f"No shot named {', '.join(unknown)} in this project.",
                        f"Choose from: {', '.join(sorted(known))}.")
    wanted = set(shot_ids)
    return [s for s in shots if str(s.get("id")) in wanted]


def project_aspect(manifest: dict[str, Any]) -> str:
    """The film's frame shape ("16:9" or "9:16" for shorts); anything unknown falls back to 16:9."""
    value = str(manifest.get("aspect_ratio") or "16:9")
    return value if value in ("16:9", "9:16", "1:1", "4:3", "3:4", "5:4", "4:5", "21:9") else "16:9"


def get_shot(manifest: dict[str, Any], shot_id: str) -> dict[str, Any]:
    return shot_list(manifest, [shot_id])[0]


def shot_cast(shot: dict[str, Any]) -> list[str]:
    return [str(c) for c in (shot.get("characters") or shot.get("cast_refs") or [])]


def keyframe_of(shot: dict[str, Any]) -> dict[str, Any]:
    kf = shot.get("keyframe")
    return kf if isinstance(kf, dict) else {"start": None, "end": None, "status": "todo", "candidates": []}


def chosen_take(shot: dict[str, Any]) -> dict[str, Any] | None:
    return next((t for t in shot.get("takes") or [] if isinstance(t, dict) and t.get("chosen")), None)


def resolve_rel(project_dir: Path, rel: str) -> Path:
    try:
        return safe_resolve_inside(project_dir, rel)
    except ValueError as exc:
        raise fix_input("unsafe_path", "A path in the project points outside the project folder.",
                        "Use project-relative paths only.", str(exc)) from exc


def shot_prompt(shot: dict[str, Any], kind: str) -> str:
    """The shot's own prompt text: ``keyframe_prompt`` / ``video_prompt``, else ``prompt``."""
    names = (f"{kind}_prompt", "prompt", "shot_prompt")
    for name in names:
        value = shot.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise fix_input("no_shot_prompt", f"Shot {shot.get('id')} has no prompt text.",
                    "Add a prompt to the shot in the project file.")


def avoid_line(shot: dict[str, Any]) -> str:
    raw = shot.get("avoid")
    items = [str(x) for x in raw] if isinstance(raw, list) else ([str(raw)] if raw else [])
    return "Avoid: " + ", ".join([*items, DEFAULT_AVOID]) + "."


# --------------------------------------------------------------------------- run state


def _state_file(project_dir: Path) -> Path:
    return project_dir / STATE_REL


def load_state(project_dir: Path) -> dict[str, Any]:
    path = _state_file(project_dir)
    if not path.is_file():
        return {"shots": {}}
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return {"shots": {}}
    return data if isinstance(data, dict) and isinstance(data.get("shots"), dict) else {"shots": {}}


def shot_state(project_dir: Path, shot_id: str) -> dict[str, Any]:
    return dict(load_state(project_dir)["shots"].get(shot_id, {}))


def update_shot_state(project_dir: Path, shot_id: str, **changes: Any) -> dict[str, Any]:
    """Merge ``changes`` into one shot's run state under the project lock; returns the new state."""
    with project_lock(project_dir):
        state = load_state(project_dir)
        merged = {**state["shots"].get(shot_id, {}), **changes, "updated_at": utc_now_iso()}
        write_json_atomic(_state_file(project_dir), {**state, "shots": {**state["shots"], shot_id: merged}})
        return dict(merged)


# --------------------------------------------------------------------------- routing


def decide_route(
    stage: str, *, lane: str | None = None, shot_refs: dict[str, Any] | None = None,
    video_model: str | None = None, confirmed_paid: bool = False,
) -> lanes.RouteDecision:
    """Route a stage through the user's lane settings; ``lane`` forces that lane first."""
    if lane is not None and lane not in LANE_NAMES:
        raise fix_input("bad_lane", f"'{lane}' is not a lane the studio can run here.",
                        "Use F (Flow), K (API key) or H (manual hand-off).")
    config = lanes.load_config()
    if lane is not None:
        config = lanes.with_changes(config, order=(lane,))
        if lane == "F" and config.has_flow_subscription is None:
            config = lanes.with_changes(config, has_flow_subscription=True)  # asking for Flow says you have it
    source = keystore.resolve_key()
    catalog = google_catalog.cached_catalog(source.value) if source else None
    return lanes.route(
        stage, config=config, key_source=source, catalog=catalog, shot_refs=shot_refs,
        video_model=video_model, confirmed_paid=confirmed_paid,
    )


# --------------------------------------------------------------------------- hand-off


def _entry_marker(shot_id: str) -> str:
    return f"<!-- entry:{shot_id} -->"


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".handoff.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_handoff_entry(project_dir: Path, filename: str, title: str, shot_id: str, body: str) -> str:
    """Add or replace one shot's entry in ``handoff/<filename>``; returns the project-relative path."""
    rel = f"{HANDOFF_DIR}/{filename}"
    path = project_dir / rel
    marker = _entry_marker(shot_id)
    entry = f"{marker}\n## {shot_id}\n\n{body.strip()}\n"
    with project_lock(project_dir):
        existing = path.read_text(encoding="utf-8") if path.is_file() else f"# {title}\n"
        head, *chunks = existing.split("<!-- entry:")
        kept = [c for c in chunks if not c.startswith(f"{shot_id} -->")]
        pieces = [head.rstrip("\n") + "\n"] + [f"<!-- entry:{c}".rstrip("\n") + "\n" for c in kept] + [entry]
        _write_text_atomic(path, "\n".join(pieces))
    return rel
