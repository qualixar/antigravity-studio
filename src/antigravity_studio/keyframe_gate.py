"""Gate 2A: five independent judgements on one storyboard keyframe.

Face runs on the local identity models. Wardrobe, location, style and product go to the free Flash
judge in ``google_media``; a product with a watch box also gets the pure-Pillow tier-1 check. Each
dimension is judged on its own and the overall verdict is the worst one. UNSCORABLE never passes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image

from antigravity_studio import frame_math, google_media, identity_gate
from antigravity_studio.hashing import sha256_file, utc_now_iso, write_json_atomic
from antigravity_studio.judgements import Judgement, combine
from antigravity_studio.production_common import fix_input, resolve_rel, shot_cast

EVIDENCE_DIR = "evidence/keyframes"
GATE_ID = "gate_2a_keyframe"
_RUBRICS = {
    "wardrobe": "The clothing, colours and accessories of every character must match the references.",
    "product": "The product must match the references: shape, colours and any printed logo text.",
    "location": "The place must match the reference location: layout, landmarks, materials and light.",
    "style": "The look must match the style references: palette, lens feel, lighting and texture.",
}
_STATUS_RANK = {"FAIL": 3, "UNSCORABLE": 2, "LOOK": 1, "PASS": 0}


def evidence_stem(rel: str) -> str:
    return Path(rel).stem


def report_rel(shot_id: str, rel: str) -> str:
    return f"{EVIDENCE_DIR}/{shot_id}/{evidence_stem(rel)}_report.json"


def grid_rel(shot_id: str, rel: str) -> str:
    return f"{EVIDENCE_DIR}/{shot_id}/{evidence_stem(rel)}_grid.png"


def _na(dimension: str, why: str) -> Judgement:
    return Judgement(dimension, "PASS", None, f"not applicable: {why}", {"not_applicable": True})


def _paths(project_dir: Path, rels: list[str]) -> list[Path]:
    found = []
    for rel in rels:
        path = resolve_rel(project_dir, rel)
        if path.is_file():
            found.append(path)
    return found


def _judge(dimension: str, frame: Path, refs: list[Path], rubric: str) -> Judgement:
    raw = google_media.judge_dimension(dimension=dimension, frame=frame, refs=refs, rubric=rubric)
    return Judgement(dimension, str(raw["status"]), raw.get("score"), str(raw["reason"]),
                     dict(raw.get("evidence") or {}))


def _worse(a: Judgement, b: Judgement) -> Judgement:
    return a if _STATUS_RANK[a.status] >= _STATUS_RANK[b.status] else b


def _watch_box(project_dir: Path, pid: str, frame: Image.Image) -> Judgement | None:
    """Compare the product's own front view (review HIGH 12: refs[0] was the first product's photo)."""
    from antigravity_studio import vault

    item = vault.product(project_dir, pid)
    box = item.get("watch_box")
    if not box:
        return None
    front = (item.get("views") or {}).get("front")
    ok, _why = vault.image_verified(project_dir, vault.load_state(project_dir), front) if front else (False, "")
    if not ok:
        return Judgement("product", "UNSCORABLE", None, f"{pid}: watch box set but no verified front view")
    with Image.open(_paths(project_dir, [front])[0]) as handle:
        ref = handle.convert("RGB")
    result = frame_math.watch_box_tier1(frame, ref, tuple(box))
    status = {"PASS": "PASS", "FAIL": "FAIL"}.get(str(result["verdict"]), "UNSCORABLE")
    return Judgement("product", status, result.get("h_sim"), f"{pid} watch box: {result['verdict']}",
                     {"watch_box": result})


def _product(project_dir: Path, shot: dict[str, Any], refs: dict[str, Any], frame_path: Path,
             frame: Image.Image, rubric_head: str) -> Judgement:
    products = [str(p) for p in shot.get("products") or []]
    if not products:
        return _na("product", "the shot shows no product")
    ref_paths = _paths(project_dir, list(refs.get("products") or []))
    vlm = _judge("product", frame_path, ref_paths, f"{rubric_head}\n{_RUBRICS['product']}")
    for pid in products:
        boxed = _watch_box(project_dir, pid, frame)
        if boxed is not None:
            vlm = _worse(vlm, boxed)
    return vlm


def _simple_dimension(dimension: str, applicable: bool, why: str, project_dir: Path,
                      frame_path: Path, rels: list[str], rubric_head: str) -> Judgement:
    if not applicable:
        return _na(dimension, why)
    return _judge(dimension, frame_path, _paths(project_dir, rels), f"{rubric_head}\n{_RUBRICS[dimension]}")


def _cast_refs(refs: dict[str, Any]) -> list[str]:
    return [rel for rels in (refs.get("characters") or {}).values() for rel in rels]


def judge_five(
    project_dir: Path, manifest: dict[str, Any], shot: dict[str, Any], frame_path: Path,
) -> list[Judgement]:
    """The five dimension judgements for one frame image."""
    from antigravity_studio import vault

    shot_id, cast = str(shot["id"]), shot_cast(shot)
    refs = vault.shot_refs(project_dir, shot_id)
    head = vault.identity_block(project_dir, shot_id)
    with Image.open(frame_path) as handle:
        frame = handle.convert("RGB")
    style = vault.style_bible(project_dir)
    has_style = bool(style.get("text") or style.get("plates"))
    return [
        identity_gate.judge_images(project_dir, manifest, cast, [frame]),
        _simple_dimension("wardrobe", bool(cast), "the shot has no characters", project_dir, frame_path,
                          _cast_refs(refs), head),
        _product(project_dir, shot, refs, frame_path, frame, head),
        _simple_dimension("location", bool(shot.get("location")), "the shot names no location",
                          project_dir, frame_path, list(refs.get("locations") or []), head),
        _simple_dimension("style", has_style, "the project has no style bible", project_dir, frame_path,
                          list(refs.get("style") or []), head),
    ]


def _grid_refs(project_dir: Path, shot: dict[str, Any], frame: Image.Image) -> dict[str, Image.Image]:
    from antigravity_studio import vault

    refs = vault.shot_refs(project_dir, str(shot["id"]))
    out: dict[str, Image.Image] = {}
    for label, rels in (("REF_CAST", _cast_refs(refs)), ("REF_PRODUCT", list(refs.get("products") or []))):
        existing = _paths(project_dir, rels)
        if existing:
            with Image.open(existing[0]) as handle:
                out[label] = handle.convert("RGB")
    out["KEYFRAME_START"] = frame
    return out


def evaluate_keyframe(
    project_dir: Path, manifest: dict[str, Any], shot: dict[str, Any], rel: str,
) -> dict[str, Any]:
    """Run Gate 2A on the keyframe at ``rel`` and write the evidence grid and JSON report."""
    shot_id = str(shot["id"])
    path = resolve_rel(project_dir, rel)
    if not path.is_file():
        raise fix_input("keyframe_missing", f"The keyframe {rel} does not exist.",
                        "Generate or register a keyframe for this shot first.")
    try:
        with Image.open(path) as handle:
            frame = handle.convert("RGB")
    except (OSError, ValueError) as exc:
        raise fix_input("keyframe_unreadable", f"The keyframe {rel} is not a readable image.",
                        "Replace it with a valid image.", str(exc)) from exc
    judgements = judge_five(project_dir, manifest, shot, path)
    combined = combine(judgements)
    frame_math.evidence_grid([frame], _grid_refs(project_dir, shot, frame),
                             resolve_rel(project_dir, grid_rel(shot_id, rel)))
    report = {
        "gate_id": GATE_ID, "shot_id": shot_id, "keyframe": rel, "sha256": sha256_file(path),
        "status": combined["status"], "passed": combined["status"] == "PASS", "combined": combined,
        "judgements": [j.to_dict() for j in judgements], "evidence_grid": grid_rel(shot_id, rel),
        "created_at": utc_now_iso(),
    }
    write_json_atomic(resolve_rel(project_dir, report_rel(shot_id, rel)), report)
    return {"ok": True, **report, "report": report_rel(shot_id, rel)}
