"""Scene breakdown (0.3.2): each scene's action and camera coverage, written with the person before keyframes.

A real 18-shot film made with 0.3.1 went wrong where two fighters shared one wide shot and every shot got
the same flat angle. The fix is a planning step that comes first: for each scene, say what happens
(``action_beats``) and which camera angles cover it (``coverage``: shot id, angle, optional lens, purpose).

Manifest block (movie scenes already exist; faceless projects get a top-level ``scenes`` list)::

    scenes: [{id, summary, action_beats: [str], coverage: [{shot_id, angle, lens?, purpose}]}]

The stage is done when every shot belongs to some scene's coverage and every scene with two or more
characters in action has at least three distinct angles. A project without any coverage is "not started":
old projects keep working, they only get a warning.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio.tool_registry import studio_tool

ANGLES: tuple[str, ...] = (
    "wide", "worms_eye", "ankle_tracking", "over_the_shoulder", "close_up_50mm", "behind_reveal", "insert",
    "pov", "medium",
)
MIN_ANGLES = 3
MIN_ACTION_CHARACTERS = 2
PLACEHOLDER = "TODO"
DEFAULT_SCENE = "scene_01"
SKELETON_ANGLE = "medium"
SKELETON_PURPOSE = f"{PLACEHOLDER}: say why this shot exists"
SKELETON_SUMMARY = f"{PLACEHOLDER}: what happens in this scene"
NEXT_NOT_STARTED = (
    "No scene breakdown yet. Before any keyframes, write each scene's action and camera coverage with the "
    "person. Run scene breakdown with write_template=true (CLI: --write-template) to get a skeleton from the "
    "existing shots, then fill it in together."
)
NEXT_INCOMPLETE = "Finish the scene breakdown with the person, then run this again: "
NEXT_COMPLETE = "The scene breakdown is complete. Ask the person to approve the 'scene_breakdown' stage."


def _items(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    raw = manifest.get("shots") if isinstance(manifest.get("shots"), list) else manifest.get("beats")
    return [x for x in raw or [] if isinstance(x, dict) and x.get("id")]


def _scenes(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in manifest.get("scenes") or [] if isinstance(s, dict) and s.get("id")]


def _coverage(scene: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in scene.get("coverage") or [] if isinstance(c, dict)]


def _characters(shot: dict[str, Any]) -> list[str]:
    for key in ("characters", "cast_refs"):
        if isinstance(shot.get(key), list) and shot[key]:
            return [str(c) for c in shot[key]]
    return []


def _is_placeholder(value: Any) -> bool:
    return isinstance(value, str) and value.strip().upper().startswith(PLACEHOLDER)


def has_started(manifest: dict[str, Any]) -> bool:
    return any(_coverage(s) for s in _scenes(manifest))


def is_legacy(manifest: dict[str, Any]) -> bool:
    """A project that already has keyframes but no breakdown: made before this stage existed."""
    started = any((x.get("keyframe") or {}).get("start") for x in _items(manifest))
    return started and not has_started(manifest)


def _scene_report(scene: dict[str, Any], shots: dict[str, dict[str, Any]]) -> dict[str, Any]:
    sid = str(scene["id"])
    problems: list[str] = []
    warnings: list[str] = []
    covered: list[str] = []
    angles: set[str] = set()
    for entry in _coverage(scene):
        shot_id, angle = str(entry.get("shot_id")), entry.get("angle")
        if shot_id not in shots:
            problems.append(f"scene '{sid}' covers '{shot_id}', which is not a shot in this project")
            continue
        covered.append(shot_id)
        if angle not in ANGLES:
            problems.append(f"scene '{sid}', shot '{shot_id}': angle '{angle}' is not one of {list(ANGLES)}")
        else:
            angles.add(angle)
        if _is_placeholder(entry.get("purpose")):
            problems.append(f"scene '{sid}', shot '{shot_id}': the purpose is still the template; say why the shot exists")
    cast = sorted({c for s in covered for c in _characters(shots[s])})
    if _coverage(scene) and _is_placeholder(scene.get("summary")):
        problems.append(f"scene '{sid}': the summary is still the template; write what happens")
    if len(cast) >= MIN_ACTION_CHARACTERS and len(angles) < MIN_ANGLES:
        problems.append(
            f"scene '{sid}' has {len(cast)} characters in action and needs at least {MIN_ANGLES} different "
            f"camera angles (it has {len(angles)})")
    warnings += _wide_warnings(scene, shots)
    return {"id": sid, "summary": scene.get("summary", ""), "shots": covered, "angles": sorted(angles),
            "characters": cast, "action_beats": len(scene.get("action_beats") or []),
            "problems": problems, "warnings": warnings}


def _wide_warnings(scene: dict[str, Any], shots: dict[str, dict[str, Any]]) -> list[str]:
    if not scene.get("action_beats"):
        return []
    out: list[str] = []
    for entry in _coverage(scene):
        shot = shots.get(str(entry.get("shot_id")))
        cast = _characters(shot) if shot else []
        if entry.get("angle") == "wide" and len(cast) >= MIN_ACTION_CHARACTERS:
            out.append(
                f"scene '{scene['id']}': shot '{entry['shot_id']}' puts {len(cast)} characters ({', '.join(cast)}) "
                "in one wide shot while the scene has action beats; cover the action with separate angles "
                "(worm's-eye, ankle tracking, over-the-shoulder, close-up)")
    return out


def analyze(manifest: dict[str, Any]) -> dict[str, Any]:
    """Per-scene coverage, the problems that block completion, and warnings that do not."""
    shots = {str(x["id"]): x for x in _items(manifest)}
    scenes = [_scene_report(s, shots) for s in _scenes(manifest)]
    in_scenes = {sid for scene in scenes for sid in scene["shots"]}
    uncovered = [sid for sid in shots if sid not in in_scenes]
    started = has_started(manifest)
    problems = [p for scene in scenes for p in scene["problems"]]
    if started and uncovered:
        problems.append(f"shots not covered by any scene: {', '.join(uncovered)}")
    if not started:
        status = "not_started"
    else:
        status = "incomplete" if problems else "complete"
    return {"status": status, "complete": status == "complete", "scenes": scenes,
            "uncovered_shots": uncovered, "problems": problems,
            "warnings": [w for scene in scenes for w in scene["warnings"]]}


def is_complete(manifest: dict[str, Any]) -> bool:
    return bool(analyze(manifest)["complete"])


# --------------------------------------------------------------------------- skeleton


def _skeleton_coverage(shot_ids: list[str]) -> list[dict[str, str]]:
    return [{"shot_id": sid, "angle": SKELETON_ANGLE, "purpose": SKELETON_PURPOSE} for sid in shot_ids]


def write_template(project_dir: Path) -> dict[str, Any]:
    """Write a skeleton ``scenes`` block from the existing shots. Scenes that already have coverage are kept."""
    from antigravity_studio import vault

    result: dict[str, list[str]] = {"written": [], "kept": []}

    def change(manifest: dict[str, Any]) -> None:
        groups: dict[str, list[str]] = {}
        for item in _items(manifest):
            groups.setdefault(str(item.get("scene_id") or DEFAULT_SCENE), []).append(str(item["id"]))
        scenes = list(manifest.get("scenes") or [])
        by_id = {str(s.get("id")): i for i, s in enumerate(scenes) if isinstance(s, dict)}
        for sid, shot_ids in groups.items():
            at = by_id.get(sid)
            if at is not None and _coverage(scenes[at]):
                result["kept"].append(sid)
                continue
            if at is None and manifest.get("kind") != "faceless":
                continue  # a movie scene needs its title and order first; never invent one here
            base = scenes[at] if at is not None else {"id": sid}
            filled = {**base, "summary": base.get("summary") or SKELETON_SUMMARY,
                      "action_beats": list(base.get("action_beats") or []), "coverage": _skeleton_coverage(shot_ids)}
            if at is None:
                scenes.append(filled)
            else:
                scenes[at] = filled
            result["written"].append(sid)
        manifest["scenes"] = scenes

    vault.update_manifest(Path(project_dir).expanduser(), change)
    return result


# --------------------------------------------------------------------------- tool

_write_template = write_template  # the tool's ``write_template`` flag shadows the function name


def _next_step(report: dict[str, Any]) -> str:
    if report["status"] == "not_started":
        return NEXT_NOT_STARTED
    if report["status"] == "complete":
        return NEXT_COMPLETE
    return NEXT_INCOMPLETE + "; ".join(report["problems"][:3]) + "."


@studio_tool("studio_scene_breakdown", ("scene", "breakdown"))
def studio_scene_breakdown(*, project_dir: str, write_template: bool = False) -> dict[str, Any]:
    """Report each scene's camera coverage and what is missing; with write_template, write a skeleton first.

    The skeleton is built from the existing shots and never overwrites a scene that already has coverage.
    Do this with the person before making any keyframes.
    """
    from antigravity_studio import vault

    root = Path(project_dir).expanduser()
    template = _write_template(root) if write_template else None
    report = analyze(vault.load_manifest(root))
    out: dict[str, Any] = {"ok": True, **report, "next": _next_step(report)}
    if template is not None:
        out["template"] = template
    return out
