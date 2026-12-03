"""Opt-in picture and sound polish for the movie mix: cross-shot luma match and J/L-cut audio overlaps.

Both are off by default. Neither ever mutes or time-stretches native dialogue: the luma match only
adds a brightness offset to a shot's picture, and a J or L cut moves where a shot's OWN audio starts
or ends by reading real handle audio from the source file (picture and sound stay in sync).
"""

from __future__ import annotations

import tempfile
from itertools import pairwise
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

from antigravity_studio.audio_mix import encode_timeout, run_ffmpeg
from antigravity_studio.hashing import safe_resolve_inside
from antigravity_studio.media import extract_keyframe, probe_media

LUMA_TOLERANCE = 0.08  # max |delta luma| (0-1 scale) between adjacent shots of one location
MAX_BRIGHTNESS_OFFSET = 0.25
DEFAULT_OVERLAP_SEC = 0.25


def shot_location(manifest: dict[str, Any], shot: dict[str, Any]) -> str | None:
    """The shot's own location, else its scene's."""
    if shot.get("location"):
        return str(shot["location"])
    scene = next((s for s in manifest["scenes"] if s["id"] == shot["scene_id"]), {})
    return scene.get("location") or None


def edge_luma(video: Path, which: str) -> float | None:
    """Mean luma (0-1) of the first or last frame of ``video``; None if no frame could be read."""
    info = probe_media(video)
    if not info.get("ok"):
        return None
    ts = 0.04 if which == "first" else max(0.0, float(info["duration_sec"]) - 0.12)
    with tempfile.TemporaryDirectory() as tmp:
        frame = Path(tmp) / "f.png"
        if not extract_keyframe(video, ts, frame):
            return None
        with Image.open(frame) as img:
            return float(ImageStat.Stat(img.convert("L")).mean[0]) / 255.0


def brightness_offset(previous_last: float, current_first: float) -> float | None:
    """Offset that cancels the luma jump, or None when the jump is already within tolerance."""
    delta = current_first - previous_last
    if abs(delta) <= LUMA_TOLERANCE:
        return None
    return round(max(-MAX_BRIGHTNESS_OFFSET, min(MAX_BRIGHTNESS_OFFSET, -delta)), 4)


# --------------------------------------------------------------------------- J/L cuts


def _piece_audio(ffmpeg: str, src: Path, out: Path, *, start: float, length: float, gain_db: float, silent: bool) -> str:
    cmd = [ffmpeg, "-y", "-v", "error"]
    if silent:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate=48000:d={length:.3f}"]
    else:
        cmd += ["-ss", f"{max(0.0, start):.3f}", "-t", f"{length:.3f}", "-i", str(src), "-vn", "-af",
                f"volume={gain_db:.2f}dB,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"]
    cmd += ["-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2", str(out)]
    ok, err = run_ffmpeg(cmd, timeout=encode_timeout(length * 4))
    return "" if ok else err


def plan_joins(pieces: list[dict[str, Any]], overlap: float) -> list[str]:
    """For each join between shot k and k+1: 'J' (next audio starts early), 'L' (this audio runs on), or ''."""
    joins = []
    for prev, nxt in pairwise(pieces):
        if not (prev["native"] and nxt["native"]):
            joins.append("")
        elif nxt["trim_in"] >= overlap:
            joins.append("J")
        elif prev["src_dur"] - (prev["trim_in"] + prev["dur"]) >= overlap:
            joins.append("L")
        else:
            joins.append("")
    return joins


def build_jl_audio(
    project_dir: Path, manifest: dict[str, Any], timeline: list[tuple[dict[str, Any], float]], work: Path,
    ffmpeg: str, *, overlap: float,
) -> tuple[Path | None, dict[str, Any]]:
    """Build one native-audio track with J/L overlaps; (None, report) when nothing could be overlapped."""
    gain = float(manifest["audio"].get("native_audio_gain_db", 0.0))
    pieces: list[dict[str, Any]] = []
    for shot, _start in timeline:
        src = safe_resolve_inside(project_dir, shot["output_path"])
        info = probe_media(src)
        pieces.append({
            "id": shot["id"], "src": src, "dur": float(shot["duration_sec"]), "trim_in": float(shot.get("trim_in_sec", 0.0)),
            "src_dur": float(info.get("duration_sec", 0.0)),
            "native": bool(shot.get("keep_native_audio", True)) and bool(info.get("has_audio")),
        })
    joins = plan_joins(pieces, overlap)
    report = {"overlap_sec": overlap,
              "joins": [{"between": [a["id"], b["id"]], "type": j or "none"}
                        for a, b, j in zip(pieces, pieces[1:], joins, strict=False)]}
    if not any(joins):
        return None, report
    files: list[Path] = []
    for k, piece in enumerate(pieces):
        pre = overlap if k > 0 and joins[k - 1] == "J" else 0.0
        post = overlap if k < len(joins) and joins[k] == "L" else 0.0
        out = work / f"jl_{k:02d}.wav"
        err = _piece_audio(ffmpeg, piece["src"], out, start=piece["trim_in"] - pre, length=piece["dur"] + pre + post,
                           gain_db=gain, silent=not piece["native"])
        if err:
            return None, {**report, "error": f"J/L piece {piece['id']} failed: {err}"}
        files.append(out)
    graph, cur = [], "0:a"
    for k in range(1, len(files)):
        label = f"c{k}"
        if joins[k - 1]:
            graph.append(f"[{cur}][{k}:a]acrossfade=d={overlap:.3f}:c1=tri:c2=tri[{label}]")
        else:
            graph.append(f"[{cur}][{k}:a]concat=n=2:v=0:a=1[{label}]")
        cur = label
    out_path = work / "jl_native.wav"
    cmd = [ffmpeg, "-y", "-v", "error"]
    for f in files:
        cmd += ["-i", str(f)]
    cmd += ["-filter_complex", ";".join(graph), "-map", f"[{cur}]", "-c:a", "pcm_f32le", "-ar", "48000", str(out_path)]
    ok, err_text = run_ffmpeg(cmd, timeout=encode_timeout(sum(p["dur"] for p in pieces) * 4))
    if not ok:
        return None, {**report, "error": f"J/L overlap mix failed: {err_text}"}
    return out_path, report
