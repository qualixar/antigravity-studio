"""Shared FFmpeg helpers for v0.2 engines: bounded runs, two-pass EBU R128, and voice-presence checks."""

from __future__ import annotations

import contextlib
import json
import math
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


SILENT_LUFS_FLOOR = -70.0  # below the EBU R128 absolute gate there is nothing to normalise
LIMITER_MARGIN_DB = 0.5  # safety limiter sits this far under the true-peak ceiling
LOUDNORM_AAC_HEADROOM_DB = 0.3  # loudnorm aims this far under the ceiling to leave AAC re-encode room
TRUE_PEAK_TOLERANCE_DB = 0.05  # ebur128 reports one decimal; do not fail on rounding
SECOND_ATTEMPT_DROP_DB = 1.0  # extra target reduction on the retry, on top of the measured overshoot
SILENT_WARNING = "The mix is silent (no audible sound), so loudness was not normalised. Add dialogue, music or native shot audio if that is not intended."


def _analyse(ffmpeg: str, src: Path, base: str, timeout: int) -> dict[str, Any]:
    """Loudnorm pass 1. Returns {"stats": dict | None} or {"error": str}."""
    try:
        p1 = subprocess.run(
            [ffmpeg, "-nostats", "-i", str(src), "-vn", "-af", f"{base}:print_format=json", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"error": f"loudnorm analysis timed out after {timeout}s"}
    m_json = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, re.DOTALL)
    return {"stats": json.loads(m_json.group(0)) if m_json else None}


def _is_silent(stats: dict[str, Any] | None) -> bool:
    """True when pass 1 measured nothing above the -70 LUFS gate (loudnorm reports -inf)."""
    if stats is None:
        return False
    try:
        measured = float(stats["input_i"])
    except (KeyError, TypeError, ValueError):
        return True
    return not math.isfinite(measured) or measured < SILENT_LUFS_FLOOR


def _limiter(ceiling_db: float) -> str:
    """Sample-peak safety limiter at ``ceiling_db`` dBFS, without auto-levelling the output back up."""
    limit = min(1.0, max(0.0625, 10 ** (ceiling_db / 20.0)))
    return f"alimiter=limit={limit:.4f}:level=disabled"


def _encode_to_tmp(ffmpeg: str, src: Path, dest: Path, af: str, timeout: int) -> tuple[Path | None, str]:
    """Run the audio filter chain into a temp file beside ``dest``; returns (tmp or None, error)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.stem}.", suffix=dest.suffix or ".mp4", dir=str(dest.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    has_video = bool(probe_media(src).get("has_video"))
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src), "-af", af]
    cmd += ["-c:v", "copy"] if has_video else ["-vn"]
    cmd += [*AUDIO_ENCODE_ARGS, "-movflags", "+faststart", str(tmp)]
    ok, err = run_ffmpeg(cmd, timeout=timeout)
    if not ok:
        with contextlib.suppress(OSError):
            tmp.unlink()
        return None, err
    return tmp, ""


def _write_unnormalised(ffmpeg: str, src: Path, dest: Path, timeout: int) -> dict[str, Any]:
    """Silent input: keep the audio as it is (no gain to apply) and say so."""
    tmp, err = _encode_to_tmp(ffmpeg, src, dest, "aresample=48000", timeout)
    if tmp is None:
        return {"ok": False, "error": f"Writing the silent mix failed: {err}"}
    os.replace(tmp, dest)
    loudness = {"ok": True, "integrated_lufs": None, "true_peak_dbtp": None, "lra_lu": None, "silent": True}
    return {"ok": True, "loudness": loudness, "two_pass": False, "silent": True, "warnings": [SILENT_WARNING]}


def _normalise_once(
    ffmpeg: str, src: Path, dest: Path, *, target: float, ceiling: float, limiter_db: float, timeout: int,
) -> dict[str, Any]:
    """One loudnorm (two-pass) + safety limiter attempt; publishes ``dest`` only if the peak is under ceiling."""
    tp = round(ceiling - LOUDNORM_AAC_HEADROOM_DB, 1)
    base = f"loudnorm=I={target:.1f}:TP={tp:.1f}:LRA=11"
    analysis = _analyse(ffmpeg, src, base, timeout)
    if "error" in analysis:
        return {"ok": False, "error": analysis["error"]}
    stats = analysis["stats"]
    if _is_silent(stats):
        return _write_unnormalised(ffmpeg, src, dest, timeout)
    af = base
    if stats:
        af = (
            f"{base}:linear=true:measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
            f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
            f"offset={stats['target_offset']}"
        )
    tmp, err = _encode_to_tmp(ffmpeg, src, dest, f"{af},aresample=48000,{_limiter(limiter_db)}", timeout)
    if tmp is None:
        return {"ok": False, "error": f"loudnorm pass 2 failed: {err}"}
    try:
        loud = measure_loudness(tmp)
        if not loud.get("ok"):
            return {"ok": False, "error": f"loudness verification failed: {loud.get('error')}"}
        peak = float(loud["true_peak_dbtp"])
        if peak > ceiling + TRUE_PEAK_TOLERANCE_DB:
            return {"ok": False, "overshoot_dbtp": peak, "error": "true peak above ceiling"}
        os.replace(tmp, dest)
        return {"ok": True, "loudness": loud, "two_pass": bool(stats), "target_lufs_used": target, "warnings": []}
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def _peak_failure(peak: float, ceiling: float) -> str:
    return (
        f"The loudest moment is still {peak:.1f} dBTP, above the {ceiling:.1f} dBTP ceiling, even after the safety "
        "limiter and a lower loudness target. Lower the gain_db of the loudest music, sfx or dialogue entry (or "
        "native_audio_gain_db) in the manifest, then run the final cut again."
    )


def loudnorm_two_pass(
    src: Path,
    dest: Path,
    *,
    target_lufs: float,
    max_true_peak_dbtp: float = -1.0,
    timeout: int = ENCODE_TIMEOUT_SEC,
) -> dict[str, Any]:
    """Two-pass loudnorm src -> dest (video stream copied), atomically, then measure the result.

    A silent input skips normalisation (warning, ``silent: True``). The master always meets the true-peak
    ceiling: loudnorm is followed by a safety limiter, and if the re-measured peak is still over, a second
    attempt lowers the integrated target (``target_lufs_used``, with a warning) before the call fails.
    """
    ffmpeg = require_ffmpeg()
    ceiling = max_true_peak_dbtp
    first = _normalise_once(ffmpeg, src, dest, target=target_lufs, ceiling=ceiling,
                            limiter_db=ceiling - LIMITER_MARGIN_DB, timeout=timeout)
    if first.get("ok") or "overshoot_dbtp" not in first:
        return first
    over = float(first["overshoot_dbtp"]) - ceiling
    lowered = round(target_lufs - over - SECOND_ATTEMPT_DROP_DB, 1)
    second = _normalise_once(ffmpeg, src, dest, target=lowered, ceiling=ceiling,
                             limiter_db=ceiling - LIMITER_MARGIN_DB - over - SECOND_ATTEMPT_DROP_DB, timeout=timeout)
    if second.get("ok"):
        note = f"Loudness target lowered from {target_lufs:.1f} to {lowered:.1f} LUFS to keep the true peak under {ceiling:.1f} dBTP."
        return {**second, "warnings": [*second.get("warnings", []), note]}
    if "overshoot_dbtp" in second:
        return {"ok": False, "error": _peak_failure(float(second["overshoot_dbtp"]), ceiling)}
    return second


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
