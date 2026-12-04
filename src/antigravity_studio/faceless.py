"""Faceless video projects (M2): narrated beats over approved keyframes with cheap Ken Burns motion.

A beat is one piece of narration with one still. Most beats move with an FFmpeg Ken Burns preset;
a small, budgeted number of "hero" beats are routed to image-to-video shots instead (the budget
is ``hero_i2v_budget``, default 3, because image-to-video is the expensive step).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from antigravity_studio import vault
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import project_lock
from antigravity_studio.manifest import validate_against_schema
from antigravity_studio.provenance import load_state
from antigravity_studio.tool_registry import studio_tool

MOTION_PRESETS = ("slow_push_in", "slow_pull_out", "pan_left", "pan_right", "static_drift")
DEFAULT_BEAT_SEC = 4.0
SCAFFOLD_DIRS = ("keyframes", "clips", "audio", "cuts", "exports", "receipts", "verification")
MAX_BEATS = 200


def _fix(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def _load_beats_file(path: str) -> list[dict[str, Any]]:
    target = Path(path).expanduser()
    if not target.is_file():
        raise _fix("beats_file_missing", f"Beats file not found: {path}", "Pass a JSON file holding a list of beats.")
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise _fix("beats_file_invalid", f"Beats file is not valid JSON: {exc}", "Fix the JSON and run again.") from exc
    if not isinstance(raw, list) or not raw:
        raise _fix("beats_file_invalid", "Beats file must hold a non-empty list.", "Provide a list of beat objects.")
    return [b if isinstance(b, dict) else {"narration": str(b)} for b in raw]


def build_beats(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill ids, order, motion, duration and output paths; the motion presets rotate for variety."""
    beats: list[dict[str, Any]] = []
    for i, item in enumerate(raw, start=1):
        bid = str(item.get("id") or f"beat_{i:02d}")
        motion = str(item.get("motion") or MOTION_PRESETS[(i - 1) % len(MOTION_PRESETS)])
        if motion not in MOTION_PRESETS:
            raise _fix("bad_motion", f"{bid}: motion '{motion}' is not one of {', '.join(MOTION_PRESETS)}.",
                       "Use one of the listed motion presets.")
        beats.append({
            "id": bid, "order": i, "narration": str(item.get("narration", "")), "motion": motion,
            "hero": bool(item.get("hero", False)),
            "duration_sec": float(item.get("duration_sec", DEFAULT_BEAT_SEC)),
            "output_path": str(item.get("output_path") or f"clips/{bid}.mp4"),
        })
    return beats


def init_faceless(project_dir: Path, title: str, raw_beats: list[dict[str, Any]], hero_i2v_budget: int) -> dict[str, Any]:
    project_dir = Path(project_dir).expanduser()
    beats = build_beats(raw_beats)
    heroes = [b["id"] for b in beats if b["hero"]]
    if len(heroes) > hero_i2v_budget:
        raise _fix("hero_budget_exceeded", f"{len(heroes)} hero beats but the image-to-video budget is {hero_i2v_budget}.",
                   "Mark fewer beats as hero or raise hero_i2v_budget.")

    def build(manifest: dict[str, Any]) -> dict[str, Any]:
        if manifest.get("kind") != "faceless":
            raise _fix("not_faceless", "This folder holds a movie project, not a faceless one.", "Use a separate folder.")
        if manifest.get("beats"):
            raise _fix("faceless_exists", "This project already has faceless beats.",
                       "Edit faceless.manifest.json, or start a new project folder.")
        return vault.upgrade_manifest({**manifest, "title": title[:100], "hero_i2v_budget": hero_i2v_budget,
                                       "beats": beats})

    manifest = vault.update_manifest(project_dir, build, create=True)
    for sub in SCAFFOLD_DIRS:
        (project_dir / sub).mkdir(parents=True, exist_ok=True)
    from antigravity_studio.project_guide import write_guide

    write_guide(project_dir)
    return manifest


def faceless_status(project_dir: Path) -> dict[str, Any]:
    """What exists for each beat and the single next action."""
    project_dir = Path(project_dir).expanduser()
    try:
        manifest = vault.load_manifest(project_dir)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"Faceless manifest unreadable: {exc}"}
    issues = validate_against_schema(manifest, "faceless.manifest.schema.json") if manifest.get("kind") == "faceless" else []
    state = load_state(project_dir)
    beats = sorted(manifest.get("beats", []), key=lambda b: int(b["order"]))
    rows = []
    for beat in beats:
        kf = beat["keyframe"]
        key_ok = vault.image_verified(project_dir, state, kf.get("start"))[0]
        clip_ok = vault.image_verified(project_dir, state, beat.get("output_path"))[0]
        rows.append({"id": beat["id"], "hero": beat["hero"], "keyframe_approved": key_ok and kf["status"] == "approved",
                     "clip_verified": clip_ok})
    heroes = sum(1 for b in beats if b["hero"])
    budget = int(manifest.get("hero_i2v_budget", 3))
    if heroes > budget:
        issues.append(f"{heroes} hero beats exceed the image-to-video budget of {budget}")
    todo_key = [r["id"] for r in rows if not r["keyframe_approved"]]
    todo_clip = [r["id"] for r in rows if r["keyframe_approved"] and not r["clip_verified"] and not r["hero"]]
    if issues:
        nxt = f"Fix the manifest: {issues[0]}"
    elif not beats:
        nxt = "Add beats with `agstudio faceless init`."
    elif todo_key:
        nxt = f"Generate and approve keyframes for: {', '.join(todo_key[:5])}."
    elif todo_clip:
        nxt = "Render Ken Burns motion with `agstudio ken-burns`."
    else:
        nxt = "Assemble the cuts: `agstudio cut rough`."
    return {"ok": not issues, "kind": "faceless", "title": manifest.get("title"), "beats": rows, "issues": issues,
            "hero_count": heroes, "hero_i2v_budget": budget, "next_step": nxt}


@studio_tool("studio_faceless_init", ("faceless", "init"))
def studio_faceless_init(*, project_dir: str, title: str, beats_json: str | None = None, n_beats: int = 0,
                         hero_i2v_budget: int = 3) -> dict[str, Any]:
    """Start a faceless video: write faceless.manifest.json with narrated beats, motion presets and hero flags."""
    if beats_json:
        raw = _load_beats_file(beats_json)
    elif 1 <= n_beats <= MAX_BEATS:
        raw = [{} for _ in range(n_beats)]
    else:
        raise _fix("beats_missing", "Give beats_json (a JSON list of beats) or n_beats between 1 and 200.",
                   "Pass one of them and run again.")
    if hero_i2v_budget < 0:
        raise _fix("bad_budget", "hero_i2v_budget cannot be negative.", "Use 0 or more.")
    with project_lock(Path(project_dir).expanduser()):
        manifest = init_faceless(Path(project_dir), title, raw, hero_i2v_budget)
    return {"ok": True, "beats": len(manifest["beats"]), "hero": [b["id"] for b in manifest["beats"] if b["hero"]],
            "manifest_path": str(Path(project_dir).expanduser().resolve() / vault.FACELESS_MANIFEST),
            "next_step": "Create the cast and style bible, then generate and approve a keyframe for each beat."}


__all__ = ["MOTION_PRESETS", "faceless_status", "init_faceless"]
