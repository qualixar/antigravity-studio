"""Deterministic FFmpeg/ffprobe analysis and two-pass EBU R128 mastering with timeouts."""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import project_lock, read_json, safe_resolve_inside
from antigravity_studio.manifest import validate_manifest
from antigravity_studio.state import artifact_valid_on_disk, load_state, record_receipt
from antigravity_studio.toolpaths import ffmpeg_exe, ffprobe_exe

PROBE_TIMEOUT_SEC = 30
ENCODE_TIMEOUT_SEC = 180


def _require_bin(name: str) -> str:
    found = ffmpeg_exe() if name == "ffmpeg" else ffprobe_exe()
    if not found:
        raise FileNotFoundError(f"Required binary not found on PATH: {name}")
    return found


def _escape_ffconcat_path(path: Path) -> str:
    """Safely escape a filesystem path for FFmpeg concat demuxer single-quoted lines."""
    resolved = str(path.resolve())
    if "\n" in resolved or "\r" in resolved:
        raise ValueError(f"Unsafe newline in media path: {resolved!r}")
    # FFmpeg concat demuxer requires escaping backslash and single quote inside single quotes.
    return resolved.replace("\\", "\\\\").replace("'", "'\\''")


def _probe_with_ffmpeg(path: Path) -> dict[str, Any]:
    """ffprobe-free probe: parse `ffmpeg -i` stream lines (used when only the bundled ffmpeg exists)."""
    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        return {"ok": False, "error": "ffmpeg not found (pip install antigravity-studio bundles one via imageio-ffmpeg)"}
    try:
        res = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             check=False, timeout=PROBE_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"ffmpeg probe timed out after {PROBE_TIMEOUT_SEC}s on {path.name}"}
    err = res.stderr
    if "Input #0" not in err:
        tail = err.strip().splitlines()[-1] if err.strip() else "unreadable media"
        return {"ok": False, "error": tail}
    dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    duration = int(dur.group(1)) * 3600 + int(dur.group(2)) * 60 + float(dur.group(3)) if dur else 0.0
    video = re.search(r"Stream #\d+:\d+[^\n]*?: Video: (\w+)([^\n]*)", err)
    audio = re.search(r"Stream #\d+:\d+[^\n]*?: Audio: (\w+)", err)
    width = height = 0
    fps = 0.0
    if video:
        size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", video.group(2))
        if size:
            width, height = int(size.group(1)), int(size.group(2))
        rate = re.search(r"([\d.]+) fps", video.group(2)) or re.search(r"([\d.]+) tbr", video.group(2))
        fps = float(rate.group(1)) if rate else 0.0
    return {
        "ok": True,
        "duration_sec": round(duration, 3),
        "size_bytes": path.stat().st_size,
        "has_video": video is not None,
        "has_audio": audio is not None,
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "video_codec": video.group(1) if video else None,
        "audio_codec": audio.group(1) if audio else None,
        "probe": "ffmpeg-fallback",
    }


def probe_media(path: Path) -> dict[str, Any]:
    """Run ffprobe with bounded timeout and return normalized stream facts."""
    if ffprobe_exe() is None:
        return _probe_with_ffmpeg(path)
    try:
        ffprobe = _require_bin("ffprobe")
        res = subprocess.run(
            [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            check=False,
            timeout=PROBE_TIMEOUT_SEC,
        )
    except FileNotFoundError as exc:
        return {"ok": False, "error": str(exc)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"ffprobe timed out after {PROBE_TIMEOUT_SEC}s on {path.name}"}

    if res.returncode != 0:
        return {"ok": False, "error": res.stderr.strip() or f"ffprobe exited {res.returncode}"}

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"ffprobe returned malformed JSON: {exc}"}

    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    fps = 0.0
    if v_stream and v_stream.get("avg_frame_rate"):
        num, _, den = str(v_stream["avg_frame_rate"]).partition("/")
        try:
            fps = float(num) / float(den) if den and float(den) != 0 else float(num)
        except ValueError:
            fps = 0.0

    return {
        "ok": True,
        "duration_sec": round(float(fmt.get("duration", 0.0)), 3),
        "size_bytes": int(fmt.get("size", path.stat().st_size)),
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
        "width": int(v_stream.get("width", 0)) if v_stream else 0,
        "height": int(v_stream.get("height", 0)) if v_stream else 0,
        "fps": round(fps, 3),
        "video_codec": v_stream.get("codec_name") if v_stream else None,
        "audio_codec": a_stream.get("codec_name") if a_stream else None,
    }


def extract_keyframe(video_path: Path, timestamp_sec: float, out_image: Path) -> bool:
    """Extract a single JPEG frame at timestamp_sec via ffmpeg with timeout."""
    try:
        ffmpeg = _require_bin("ffmpeg")
        out_image.parent.mkdir(parents=True, exist_ok=True)
        res = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-ss",
                f"{max(0.0, timestamp_sec):.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(out_image),
            ],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            check=False,
            timeout=PROBE_TIMEOUT_SEC,
        )
        return res.returncode == 0 and out_image.is_file() and out_image.stat().st_size > 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def measure_loudness(media_path: Path) -> dict[str, Any]:
    """Measure integrated LUFS and true peak (dBTP) using ffmpeg ebur128."""
    try:
        ffmpeg = _require_bin("ffmpeg")
        res = subprocess.run(
            [
                ffmpeg,
                "-nostats",
                "-i",
                str(media_path),
                "-filter_complex",
                "ebur128=peak=true",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            check=False,
            timeout=ENCODE_TIMEOUT_SEC,
        )
    except FileNotFoundError as exc:
        return {"ok": False, "error": str(exc), "integrated_lufs": None, "true_peak_dbtp": None}
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"ebur128 loudness check timed out after {ENCODE_TIMEOUT_SEC}s",
            "integrated_lufs": None,
            "true_peak_dbtp": None,
        }

    if res.returncode != 0:
        return {
            "ok": False,
            "error": res.stderr.strip()[-300:] or f"ffmpeg exited {res.returncode}",
            "integrated_lufs": None,
            "true_peak_dbtp": None,
        }

    stderr = res.stderr
    i_matches = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", stderr)
    peak_matches = re.findall(r"Peak:\s+(-?\d+(?:\.\d+)?)\s+dBFS", stderr)
    lra_matches = re.findall(r"LRA:\s+(\d+(?:\.\d+)?)\s+LU", stderr)

    if not i_matches or not peak_matches:
        return {
            "ok": False,
            "error": "No valid EBU R128 loudness & true-peak summary found in audio stream",
            "integrated_lufs": float(i_matches[-1]) if i_matches else None,
            "true_peak_dbtp": float(peak_matches[-1]) if peak_matches else None,
        }

    return {
        "ok": True,
        "integrated_lufs": float(i_matches[-1]),
        "true_peak_dbtp": float(peak_matches[-1]),
        "lra_lu": float(lra_matches[-1]) if lra_matches else None,
    }


def detect_black_and_freeze(video_path: Path) -> dict[str, Any]:
    """Detect black intervals (>0.25s) and frozen segments (>1.5s) with exact timestamps."""
    try:
        ffmpeg = _require_bin("ffmpeg")
        res = subprocess.run(
            [
                ffmpeg,
                "-nostats",
                "-i",
                str(video_path),
                "-vf",
                "blackdetect=d=0.25:pix_th=0.03:pic_th=0.98,freezedetect=n=-60dB:d=1.5",
                "-an",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            check=False,
            timeout=ENCODE_TIMEOUT_SEC,
        )
    except FileNotFoundError as exc:
        return {"ok": False, "error": str(exc), "black_segments": [], "freeze_segments": []}
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"black/freeze detector timed out after {ENCODE_TIMEOUT_SEC}s",
            "black_segments": [],
            "freeze_segments": [],
        }

    if res.returncode != 0:
        return {
            "ok": False,
            "error": res.stderr.strip()[-300:] or f"ffmpeg exited {res.returncode}",
            "black_segments": [],
            "freeze_segments": [],
        }

    stderr = res.stderr
    blacks = [
        {"start": float(m.group(1)), "end": float(m.group(2)), "duration": float(m.group(3))}
        for m in re.finditer(
            r"black_start:(\d+(?:\.\d+)?)\s+black_end:(\d+(?:\.\d+)?)\s+black_duration:(\d+(?:\.\d+)?)",
            stderr,
        )
    ]

    freeze_starts = [float(m.group(1)) for m in re.finditer(r"freeze_start:\s*(\d+(?:\.\d+)?)", stderr)]
    freeze_ends = [float(m.group(1)) for m in re.finditer(r"freeze_end:\s*(\d+(?:\.\d+)?)", stderr)]
    freeze_durs = [float(m.group(1)) for m in re.finditer(r"freeze_duration:\s*(\d+(?:\.\d+)?)", stderr)]
    freezes: list[dict[str, float]] = []
    for idx, dur in enumerate(freeze_durs):
        start_t = freeze_starts[idx] if idx < len(freeze_starts) else 0.0
        end_t = freeze_ends[idx] if idx < len(freeze_ends) else start_t + dur
        freezes.append({"start": start_t, "end": end_t, "duration": dur})

    return {"ok": True, "black_segments": blacks, "freeze_segments": freezes}


def master_commercial(
    project_dir: Path,
    *,
    output_rel: str = "exports/master.mp4",
    allow_no_score: bool = False,
) -> dict[str, Any]:
    """Deterministically normalize and stitch all manifest shots + verified score under project lock."""
    with project_lock(project_dir):
        return _master_commercial_locked(
            project_dir,
            output_rel=output_rel,
            allow_no_score=allow_no_score,
        )


def _master_commercial_locked(
    project_dir: Path,
    *,
    output_rel: str = "exports/master.mp4",
    allow_no_score: bool = False,
) -> dict[str, Any]:
    manifest_path = project_dir / "studio.manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "error": "studio.manifest.json not found"}

    manifest = read_json(manifest_path)
    mval = validate_manifest(manifest)
    if not mval["ok"]:
        return {"ok": False, "error": "Manifest invalid", "issues": mval["issues"]}

    state = load_state(project_dir)

    try:
        ffmpeg = _require_bin("ffmpeg")
        out_master = safe_resolve_inside(project_dir, output_rel)
        score_rel = manifest["audio"]["score_path"]
        score_path = safe_resolve_inside(project_dir, score_rel)
    except (FileNotFoundError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    score_valid = artifact_valid_on_disk(project_dir, state, "score_master", score_rel)
    if not score_valid and not allow_no_score:
        return {
            "ok": False,
            "error": f"Verified score_master receipt missing for '{score_rel}'.",
            "next_step": "Generate/ingest the soundtrack and record its receipt, or pass --allow-no-score explicitly.",
        }

    width_s, _, height_s = manifest.get("resolution", "1920x1080").partition("x")
    width, height = int(width_s), int(height_s)
    fps = int(manifest.get("fps", 30))
    target_lufs = float(manifest["audio"]["target_lufs"])
    max_tp = float(manifest["audio"]["max_true_peak_dbtp"])

    shots = sorted(manifest["shots"], key=lambda s: int(s["order"]))
    norm_dir = project_dir / "exports" / "_normalized"
    norm_dir.mkdir(parents=True, exist_ok=True)
    concat_lines: list[str] = []
    upstream_hashes: dict[str, str] = {}

    try:
        for shot in shots:
            src = safe_resolve_inside(project_dir, shot["output_path"])
            if not artifact_valid_on_disk(project_dir, state, shot["id"], shot["output_path"]):
                return {
                    "ok": False,
                    "error": f"Missing or unverified SHA-256 receipt for shot '{shot['id']}' ({shot['output_path']}).",
                    "next_step": f"Generate/ingest {shot['id']} and record its SHA-256 receipt before mastering.",
                }
            srec = state["receipts"][shot["id"]]
            upstream_hashes[f"shot:{int(shot['order']):02d}:{shot['id']}"] = str(srec["sha256"])
            info = probe_media(src)
            if not info.get("ok") or not info.get("has_video"):
                return {"ok": False, "error": f"Unreadable video stream in {shot['id']}: {info.get('error')}"}

            norm_out = norm_dir / f"{shot['id']}.mp4"
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
                f"fps={fps},format=yuv420p"
            )
            if info.get("has_audio"):
                cmd = [
                    ffmpeg, "-y", "-v", "error", "-i", str(src),
                    "-t", f"{float(shot['duration_sec']):.3f}",
                    "-vf", vf,
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                    str(norm_out),
                ]
            else:
                cmd = [
                    ffmpeg, "-y", "-v", "error",
                    "-i", str(src),
                    "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                    "-t", f"{float(shot['duration_sec']):.3f}",
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-vf", vf,
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                    "-shortest",
                    str(norm_out),
                ]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=ENCODE_TIMEOUT_SEC)
            if res.returncode != 0:
                return {"ok": False, "error": f"Failed normalizing {shot['id']}: {res.stderr.strip()}"}
            concat_lines.append(f"file '{_escape_ffconcat_path(norm_out)}'")

        concat_list = norm_dir / "concat.txt"
        fd_cat, tmp_cat_name = tempfile.mkstemp(prefix=".concat.", suffix=".txt", dir=str(norm_dir))
        tmp_cat = Path(tmp_cat_name)
        try:
            with os.fdopen(fd_cat, "w", encoding="utf-8") as fh_cat:
                fh_cat.write("\n".join(concat_lines) + "\n")
                fh_cat.flush()
                os.fsync(fh_cat.fileno())
            os.replace(tmp_cat, concat_list)
        finally:
            with contextlib.suppress(OSError):
                if tmp_cat.exists():
                    tmp_cat.unlink()

        stitched = norm_dir / "stitched.mp4"
        res_cat = subprocess.run(
            [
                ffmpeg, "-y", "-v", "error",
                "-f", "concat", "-safe", "0", "-i", str(concat_list),
                "-c", "copy",
                str(stitched),
            ],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            check=False,
            timeout=ENCODE_TIMEOUT_SEC,
        )
        if res_cat.returncode != 0:
            return {"ok": False, "error": f"Concat failed: {res_cat.stderr.strip()}"}

        premix = norm_dir / "premix.mp4"
        if score_valid and score_path.is_file():
            cmd_pre = [
                ffmpeg, "-y", "-v", "error",
                "-i", str(stitched),
                "-i", str(score_path),
                "-filter_complex",
                "[0:a]volume=0.55[a0];[1:a]volume=0.85[a1];[a0][a1]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "256k",
                str(premix),
            ]
        else:
            cmd_pre = [
                ffmpeg, "-y", "-v", "error",
                "-i", str(stitched),
                "-c:v", "copy",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "256k",
                str(premix),
            ]
        res_pre = subprocess.run(cmd_pre, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=ENCODE_TIMEOUT_SEC)
        if res_pre.returncode != 0:
            return {"ok": False, "error": f"Audio premix failed: {res_pre.stderr.strip()}"}

        # True Two-Pass EBU R128 loudnorm with 0.3 dBTP AAC re-encode headroom
        loudnorm_tp = round(max_tp - 0.3, 1)
        p1 = subprocess.run(
            [
                ffmpeg, "-nostats", "-i", str(premix),
                "-af", f"loudnorm=I={target_lufs:.1f}:TP={loudnorm_tp:.1f}:LRA=7:print_format=json",
                "-f", "null", "-",
            ],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            check=False,
            timeout=ENCODE_TIMEOUT_SEC,
        )
        m_json = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, re.DOTALL)
        if m_json:
            stats = json.loads(m_json.group(0))
            loudnorm_pass2 = (
                f"loudnorm=I={target_lufs:.1f}:TP={loudnorm_tp:.1f}:LRA=7:linear=true:"
                f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
                f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
                f"offset={stats['target_offset']}"
            )
        else:
            loudnorm_pass2 = f"loudnorm=I={target_lufs:.1f}:TP={loudnorm_tp:.1f}:LRA=7"

        out_master.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{out_master.name}.", suffix=".mp4", dir=str(out_master.parent))
        os.close(fd)
        tmp_master = Path(tmp_name)
        replaced = False
        try:
            res_mix = subprocess.run(
                [
                    ffmpeg, "-y", "-v", "error",
                    "-i", str(premix),
                    "-af", loudnorm_pass2,
                    "-c:v", "copy",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "256k",
                    "-movflags", "+faststart",
                    str(tmp_master),
                ],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                check=False,
                timeout=ENCODE_TIMEOUT_SEC,
            )
            if res_mix.returncode != 0:
                return {"ok": False, "error": f"Audio mastering failed: {res_mix.stderr.strip()}"}

            info = probe_media(tmp_master)
            if not info.get("ok"):
                return {"ok": False, "error": f"Master probe failed: {info.get('error')}"}
            loud = measure_loudness(tmp_master)
            if not loud.get("ok"):
                return {"ok": False, "error": f"Master loudness verification failed: {loud.get('error')}"}

            os.replace(tmp_master, out_master)
            replaced = True
        finally:
            if not replaced:
                with contextlib.suppress(OSError):
                    if tmp_master.exists():
                        tmp_master.unlink()
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Mastering timed out after {ENCODE_TIMEOUT_SEC}s."}

    score_rec = state.get("receipts", {}).get("score_master")
    upstream_hashes["score_master"] = (
        str(score_rec["sha256"]) if (score_valid and isinstance(score_rec, dict) and score_rec.get("sha256")) else "none"
    )
    rec = record_receipt(
        project_dir,
        artifact_id="master_commercial",
        stage="master",
        tool="antigravity-studio-ffmpeg",
        model="ffmpeg-two-pass-ebur128",
        rel_file_path=output_rel,
        duration_sec=info.get("duration_sec"),
        notes=f"Mastered {len(shots)} shots, score_mixed={score_valid}, LUFS={loud.get('integrated_lufs')}",
        upstream_hashes=upstream_hashes,
    )
    if not rec.get("ok"):
        return {"ok": False, "error": f"Failed recording master receipt: {rec.get('error')}"}

    return {
        "ok": True,
        "master_path": str(out_master.resolve()),
        "score_mixed": score_valid,
        "probe": info,
        "loudness": loud,
        "receipt": rec["receipt"],
    }
