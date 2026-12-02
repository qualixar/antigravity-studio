"""Shared FFmpeg helpers for v0.2 engines: bounded runs, two-pass EBU R128, and voice-presence checks."""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from antigravity_studio.media import ENCODE_TIMEOUT_SEC, measure_loudness, probe_media
from antigravity_studio.toolpaths import ffmpeg_exe

AUDIO_ENCODE_ARGS = ("-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "256k")


def require_ffmpeg() -> str:
    """Return the ffmpeg path or raise FileNotFoundError with an install hint."""
    found = ffmpeg_exe()
    if not found:
        raise FileNotFoundError("ffmpeg not found (macOS: brew install ffmpeg; Ubuntu: sudo apt install ffmpeg)")
    return found


def encode_timeout(duration_sec: float) -> int:
    """Scale the encode timeout with media length so long films never hit a fixed 180 s wall."""
    return int(max(ENCODE_TIMEOUT_SEC, duration_sec * 30.0))


def run_ffmpeg(cmd: list[str], *, timeout: int) -> tuple[bool, str]:
    """Run ffmpeg with a hard timeout; return (ok, stderr tail)."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"ffmpeg timed out after {timeout}s"
    except FileNotFoundError as exc:
        return False, str(exc)
    return res.returncode == 0, res.stderr.strip()[-800:]


def loudnorm_two_pass(
    src: Path,
    dest: Path,
    *,
    target_lufs: float,
    max_true_peak_dbtp: float = -1.0,
    timeout: int = ENCODE_TIMEOUT_SEC,
) -> dict[str, Any]:
    """Two-pass loudnorm src -> dest (video stream copied), atomically, then measure the result."""
    ffmpeg = require_ffmpeg()
    tp = round(max_true_peak_dbtp - 0.3, 1)  # AAC re-encode headroom
    base = f"loudnorm=I={target_lufs:.1f}:TP={tp:.1f}:LRA=11"
    try:
        p1 = subprocess.run(
            [ffmpeg, "-nostats", "-i", str(src), "-vn", "-af", f"{base}:print_format=json", "-f", "null", "-"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"loudnorm analysis timed out after {timeout}s"}
    m_json = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, re.DOTALL)
    af = base
    if m_json:
        stats = json.loads(m_json.group(0))
        af = (
            f"{base}:linear=true:measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
            f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
            f"offset={stats['target_offset']}"
        )

    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.stem}.", suffix=dest.suffix or ".mp4", dir=str(dest.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    replaced = False
    try:
        has_video = bool(probe_media(src).get("has_video"))
        cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src), "-af", f"{af},aresample=48000"]
        cmd += ["-c:v", "copy"] if has_video else ["-vn"]
        cmd += [*AUDIO_ENCODE_ARGS, "-movflags", "+faststart", str(tmp)]
        ok, err = run_ffmpeg(cmd, timeout=timeout)
        if not ok:
            return {"ok": False, "error": f"loudnorm pass 2 failed: {err}"}
        loud = measure_loudness(tmp)
        if not loud.get("ok"):
            return {"ok": False, "error": f"loudness verification failed: {loud.get('error')}"}
        os.replace(tmp, dest)
        replaced = True
        return {"ok": True, "loudness": loud, "two_pass": bool(m_json)}
    finally:
        if not replaced:
            with contextlib.suppress(OSError):
                tmp.unlink()


def mean_volume_db(media: Path, *, start: float = 0.0, duration: float | None = None) -> float | None:
    """Mean audio volume (dBFS) of a window via volumedetect; None when unmeasurable."""
    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        return None
    cmd = [ffmpeg, "-nostats", "-ss", f"{max(0.0, start):.3f}"]
    if duration is not None:
        cmd += ["-t", f"{max(0.05, duration):.3f}"]
    cmd += ["-i", str(media), "-vn", "-af", "volumedetect", "-f", "null", "-"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=ENCODE_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return None
    match = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?|-inf)\s*dB", res.stderr)
    if not match or match.group(1) == "-inf":
        return None
    return float(match.group(1))
