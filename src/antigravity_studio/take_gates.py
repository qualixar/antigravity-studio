"""Gates for one generated take: start frame, endpoint, seam, watermark, face identity, evidence grid,
and the multi-frame check (frames across the whole clip, a stranger question, a contact strip).

The checks are the pure-Pillow ones in ``frame_math`` plus the local face judge. A take that cannot
be decoded is a FAIL. A face that cannot be judged makes the take NEEDS_HUMAN, never PASS.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image

from antigravity_studio import frame_math, frames, identity_gate, take_frames
from antigravity_studio.production_common import resolve_rel, shot_cast

FIRST_FRAME_SEC = 0.05
SAMPLE_FPS = 2.0
SAMPLE_MAX = 12
FACE_FRAMES = 6
EVIDENCE_DIR = "evidence/shots"
_FAIL_VERDICTS = {"FAIL", "FLAG"}


def _open(path: Path) -> Image.Image:
    with Image.open(path) as handle:
        return handle.convert("RGB")


def _spread(items: list[Image.Image], count: int) -> list[Image.Image]:
    if len(items) <= count:
        return items
    step = (len(items) - 1) / (count - 1)
    return [items[round(i * step)] for i in range(count)]


def _watermark(start: Image.Image, sampled: list[Image.Image]) -> dict[str, Any]:
    flagged = [i for i, f in enumerate(sampled) if frame_math.watermark_corner_check(start, f)["flagged"]]
    return {"verdict": "FLAG" if flagged else "PASS", "flagged_frames": flagged, "checked": len(sampled)}


def _overall(gates: dict[str, Any]) -> str:
    verdicts = [str(g.get("verdict", g.get("status"))) for g in gates.values() if isinstance(g, dict)]
    if any(v in _FAIL_VERDICTS for v in verdicts):
        return "FAIL"
    if "UNSCORABLE" in verdicts or "NEEDS_HUMAN" in verdicts:
        return "NEEDS_HUMAN"
    if any(v in ("LOOK", "WARN") for v in verdicts):
        return "WARN"
    return "PASS"


def with_gate(result: dict[str, Any], name: str, gate: dict[str, Any]) -> dict[str, Any]:
    """A copy of a take result with one more gate added and the overall verdict worked out again."""
    gates = {**result["gates"], name: gate}
    return {**result, "gates": gates, "verdict": _overall(gates)}


def _grid_refs(start: Image.Image, cast_ref: Path | None) -> dict[str, Image.Image]:
    refs: dict[str, Image.Image] = {}
    if cast_ref is not None and cast_ref.is_file():
        refs["REF_CAST"] = _open(cast_ref)
    refs["KEYFRAME_START"] = start
    return refs


def evaluate_take(
    project_dir: Path, manifest: dict[str, Any], shot: dict[str, Any], take_id: str, video: Path,
    start_image: Path, end_image: Path | None = None, prev_last: Path | None = None,
    cast_ref: Path | None = None,
) -> dict[str, Any]:
    """Run every take gate. Returns {"verdict", "gates", "evidence_grid"}; never raises on bad video."""
    shot_id = str(shot["id"])
    start = _open(start_image)
    try:
        sampled = frames.sample_frames(video, fps=SAMPLE_FPS, max_frames=SAMPLE_MAX)
        first = frames.frame_at(video, FIRST_FRAME_SEC)
    except (frames.FrameExtractionError, OSError, ValueError) as exc:
        gates = {"decode": {"verdict": "FAIL", "reason": f"the clip could not be decoded: {exc}"}}
        return {"verdict": "FAIL", "gates": gates, "evidence_grid": None, "evidence_strip": None}
    gates: dict[str, Any] = {"start_frame_adherence": frame_math.start_frame_adherence(start, first)}
    if end_image is not None:
        gates["endpoint_distance"] = frame_math.endpoint_distance(start, _open(end_image), sampled)
    if prev_last is not None:
        gates["seam_continuity"] = frame_math.seam_continuity(_open(prev_last), first)
    gates["watermark_corner_check"] = _watermark(start, sampled)
    face = identity_gate.judge_images(
        project_dir, manifest, shot_cast(shot), _spread(sampled, FACE_FRAMES))
    gates["face_identity"] = {**face.to_dict(), "verdict": face.status}
    framed = take_frames.evaluate_frames(project_dir, manifest, shot, take_id, video)
    gates.update(framed["gates"])
    grid_rel = f"{EVIDENCE_DIR}/{shot_id}/{take_id}_grid.png"
    frame_math.evidence_grid(sampled, _grid_refs(start, cast_ref), resolve_rel(project_dir, grid_rel))
    return {"verdict": _overall(gates), "gates": gates, "evidence_grid": grid_rel, "evidence_strip": framed["strip"]}
