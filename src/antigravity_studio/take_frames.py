"""Multi-frame take check: judge frames spread across the whole clip, not only its start and end.

A stranger can walk in at 4 s and armour can vanish at 2 s while the first and last frame look right
(0.3.1 field failure). Frames are taken at 0.5, 2, 4 and 6 s, plus one near the end, and on every one the
face check (YuNet + SFace), the wardrobe, prop, location and style judges and the stranger question run.
The worst frame decides each dimension and the take; every timestamp is listed in the result, and a
4-tile contact strip is written for a person to look at.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from antigravity_studio import frames, keyframe_gate, stranger_check
from antigravity_studio.production_common import resolve_rel, shot_cast

SAMPLE_TIMES_SEC = (0.5, 2.0, 4.0, 6.0)
END_MARGIN_SEC = 0.1  # the near-end frame sits this far before the container end
MIN_GAP_SEC = 0.5  # a fixed time this close to the near-end frame is dropped as a duplicate
EVIDENCE_DIR = "evidence/shots"
JUDGE_WORKERS = 5  # frames judged at once; each frame still asks its questions in turn
DIMENSIONS = ("face", "wardrobe", "product", "location", "style")
_RANK = {"FAIL": 3, "UNSCORABLE": 2, "LOOK": 1, "PASS": 0}


def sample_times(duration_sec: float) -> list[float]:
    """The fixed times that fall inside the clip, then one frame near the end. Never empty."""
    last = round(max(0.0, duration_sec - END_MARGIN_SEC), 2)
    inside = [t for t in SAMPLE_TIMES_SEC if t < last - MIN_GAP_SEC]
    return [*inside, last]


def _frame_rel(shot_id: str, take_id: str, t_sec: float) -> str:
    return f"{EVIDENCE_DIR}/{shot_id}/{take_id}_at{t_sec:05.2f}s.jpg"


def _finding(raw: dict[str, Any]) -> dict[str, Any]:
    reason = str(raw.get("reason", ""))
    evidence = raw.get("evidence") or {}
    skipped = raw.get("status") == "UNSCORABLE" and (
        bool(evidence.get("skipped")) or reason.startswith(("judge unavailable", "judge failed")))
    return {"status": raw["status"], "score": raw.get("score"), "reason": reason, **({"skipped": True} if skipped else {})}


def _judge_frame(project_dir: Path, manifest: dict[str, Any], shot: dict[str, Any], path: Path) -> dict[str, Any]:
    findings = {j.dimension: _finding(j.to_dict()) for j in keyframe_gate.judge_five(project_dir, manifest, shot, path)}
    if shot_cast(shot):
        findings["stranger"] = _finding(stranger_check.judge_stranger(project_dir, shot, path))
    else:
        findings["stranger"] = _finding(stranger_check.not_applicable("the shot has no characters"))
    return findings


def _worst(findings: dict[str, dict[str, Any]]) -> str:
    return max((f["status"] for f in findings.values()), key=lambda s: _RANK.get(s, 2), default="PASS")


def _per_frame(project_dir: Path, manifest: dict[str, Any], shot: dict[str, Any], take_id: str,
               pairs: list[tuple[float, Any]]) -> list[dict[str, Any]]:
    """Save every sampled frame, then judge the frames at the same time (Antigravity's 0.3.2 test, 4 Dec 2026:
    one frame after another took about 4 minutes and outlived the 3-minute MCP call). Order is kept."""
    saved: list[tuple[float, str, Path]] = []
    for t_sec, image in pairs:
        rel = _frame_rel(str(shot["id"]), take_id, t_sec)
        path = resolve_rel(project_dir, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        image.convert("RGB").save(path, quality=90)
        saved.append((t_sec, rel, path))
    with ThreadPoolExecutor(max_workers=max(1, min(JUDGE_WORKERS, len(saved)))) as pool:
        judged = list(pool.map(lambda item: _judge_frame(project_dir, manifest, shot, item[2]), saved))
    return [{"t_sec": round(t_sec, 2), "verdict": _worst(findings), "image": rel, "findings": findings}
            for (t_sec, rel, _path), findings in zip(saved, judged, strict=True)]


def _worst_gates(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    gates: dict[str, dict[str, Any]] = {}
    for dim in (*DIMENSIONS, "stranger"):
        worst = max(rows, key=lambda r: _RANK.get(r["findings"][dim]["status"], 2))
        found = worst["findings"][dim]
        name = "stranger_check" if dim == "stranger" else f"{dim}_worst_frame"
        gates[name] = {"verdict": found["status"], "score": found["score"], "reason": found["reason"],
                       "t_sec": worst["t_sec"]}
    return gates


def _judge_note(rows: list[dict[str, Any]]) -> tuple[str, str]:
    skipped = [f["reason"] for r in rows for f in r["findings"].values() if f.get("skipped")]
    if not skipped:
        return "ran", ""
    return "skipped", ("The visual judge was skipped, so wardrobe, props, location, style and the stranger check "
                       f"were not run; the face checks did run. Reason: {skipped[0]}")


def _write_strip(project_dir: Path, shot_id: str, take_id: str, pairs: list[tuple[float, Any]]) -> tuple[str | None, str]:
    rel = f"{EVIDENCE_DIR}/{shot_id}/{take_id}_strip.jpg"
    try:
        frames.contact_strip(pairs, resolve_rel(project_dir, rel))
    except (frames.FrameExtractionError, OSError, ValueError) as exc:
        return None, f"The contact strip could not be written: {exc}"
    return rel, ""


def evaluate_frames(
    project_dir: Path, manifest: dict[str, Any], shot: dict[str, Any], take_id: str, video: Path,
) -> dict[str, Any]:
    """Run every per-frame check. Returns {"gates": {...}, "strip": rel | None}; never raises on bad video."""
    shot_id = str(shot["id"])
    try:
        pairs = frames.frames_at(video, sample_times(frames.clip_duration(video)))
    except (frames.FrameExtractionError, OSError, ValueError) as exc:
        gate = {"verdict": "UNSCORABLE", "reason": f"the clip's frames could not be sampled: {exc}", "frames": []}
        return {"gates": {"frame_findings": gate}, "strip": None}
    rows = _per_frame(project_dir, manifest, shot, take_id, pairs)
    worst = max(rows, key=lambda r: _RANK.get(r["verdict"], 2))
    judge, note = _judge_note(rows)
    strip, strip_error = _write_strip(project_dir, shot_id, take_id, pairs)
    summary = {"verdict": worst["verdict"], "worst_t_sec": worst["t_sec"], "visual_judge": judge, "note": note,
               "frames": rows, "strip": strip, **({"strip_error": strip_error} if strip_error else {})}
    return {"gates": {"frame_findings": summary, **_worst_gates(rows)}, "strip": strip}
