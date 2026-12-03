"""E16: re-frame a finished video for YouTube (16:9), Shorts (9:16) or Instagram (4:5) with FFmpeg.

The picture is scaled to fit and padded. When the source shape differs from the preset by more than 10 percent
a blurred copy of the picture fills the bars (the default; ``--no-blur-pad`` keeps plain black bars). The audio
is never re-normalised: if the input already has AAC at 48 kHz it is copied bit for bit, otherwise it is
encoded to AAC at 48 kHz without any loudness change. A receipt with the input and output SHA-256 is
written beside the output.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import (
    safe_resolve_inside,
    sha256_file,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.media import probe_media
from antigravity_studio.project_view import fix_input, project_path
from antigravity_studio.tool_registry import studio_tool
from antigravity_studio.toolpaths import ffmpeg_exe

PRESETS: dict[str, tuple[int, int]] = {
    "youtube_16x9": (1920, 1080),
    "shorts_9x16": (1080, 1920),
    "instagram_4x5": (1080, 1350),
}
ASPECT_BLUR_THRESHOLD = 0.10  # blur-pad when the source aspect differs from the preset's by more than this
ENCODE_TIMEOUT_SEC = 1800
PROBE_TIMEOUT_SEC = 30
AUDIO_RATE = 48000
_AAC_48K = re.compile(r"Audio:\s*aac\b[^\n]*?\b48000 Hz")


def video_filter(width: int, height: int, blur_pad: bool) -> tuple[str, str]:
    """Return (flag, filter) for the scale-and-pad step."""
    if blur_pad:
        graph = (
            f"split[a][b];[a]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},boxblur=24:6[bg];"
            f"[b]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p"
        )
        return "-filter_complex", graph
    graph = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
             f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p")
    return "-vf", graph


def needs_blur_pad(source_size: tuple[int, int] | None, preset_size: tuple[int, int]) -> bool:
    """True when the source shape differs from the preset by more than 10 percent (bars would be thick)."""
    if not source_size or min(source_size) <= 0:
        return True  # unknown shape: assume bars and fill them
    source_ratio = source_size[0] / source_size[1]
    preset_ratio = preset_size[0] / preset_size[1]
    return abs(source_ratio - preset_ratio) / preset_ratio > ASPECT_BLUR_THRESHOLD


def _run(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              check=False, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise StudioError(StudioFailure(
            ErrorClass.RETRYABLE, "ffmpeg_timeout", "The video conversion took too long and was stopped.",
            "Try again, or use a shorter input.", {"kind": "retry_later", "after_sec": 10.0},
            None, f"timeout after {timeout}s")) from exc


def _probe(ffmpeg: str, source: Path) -> tuple[bool, bool]:
    """(has_video, audio_is_aac_48k) read from ffmpeg's own stream listing."""
    info = _run([ffmpeg, "-hide_banner", "-i", str(source)], PROBE_TIMEOUT_SEC).stderr
    return "Video:" in info, bool(_AAC_48K.search(info))


def _resolve_input(root: Path, value: str) -> Path:
    candidate = Path(value).expanduser()
    if candidate.is_absolute():
        return candidate
    try:
        return safe_resolve_inside(root, value)
    except ValueError as exc:
        raise fix_input("unsafe_path", "The input path must stay inside the project.",
                        "Use a path inside the project folder, or an absolute path.") from exc


def _audio_args(copy_audio: bool) -> list[str]:
    if copy_audio:
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", "192k", "-ar", str(AUDIO_RATE)]


def _encode_failure(stderr: str) -> StudioError:
    tail = stderr.strip().splitlines()[-1] if stderr.strip() else "ffmpeg failed"
    return StudioError(StudioFailure(
        ErrorClass.INTERNAL, "ffmpeg_failed", "The video could not be converted.",
        "Check that the input is a playable video, then try again.", {"kind": "report_bug"}, None, tail))


@studio_tool("studio_export_preset", ("export", "preset"))
def studio_export_preset(
    *, project_dir: str, input: str, preset: str, out: str | None = None, blur_pad: bool = True,
) -> dict[str, Any]:
    """Re-frame a video to youtube_16x9, shorts_9x16 or instagram_4x5 (H.264 High, AAC 48 kHz, no loudness change).

    A blurred copy of the picture fills the bars when the source shape differs from the preset by more than 10
    percent; pass blur_pad false for plain black bars."""
    root = project_path(project_dir)
    if preset not in PRESETS:
        raise fix_input("unknown_preset", f"There is no export preset '{preset}'.",
                        f"Choose one of: {', '.join(PRESETS)}.")
    source = _resolve_input(root, input)
    if not source.is_file():
        raise fix_input("no_input_video", "The input video was not found.", "Check the path and try again.")
    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        raise fix_input("no_ffmpeg", "FFmpeg was not found.", "Run agstudio setup to install the media tools.")
    has_video, copy_audio = _probe(ffmpeg, source)
    if not has_video:
        raise fix_input("no_video_stream", "That file has no video picture.", "Choose a video file.")
    width, height = PRESETS[preset]
    dest = safe_resolve_inside(root, out or f"exports/{source.stem}_{preset}.mp4")
    dest.parent.mkdir(parents=True, exist_ok=True)
    info = probe_media(source)
    size = (int(info["width"]), int(info["height"])) if info.get("ok") and info.get("width") and info.get("height") else None
    blur_pad = bool(blur_pad) and needs_blur_pad(size, (width, height))
    flag, graph = video_filter(width, height, blur_pad)
    args = [ffmpeg, "-y", "-hide_banner", "-i", str(source), flag, graph,
            "-c:v", "libx264", "-profile:v", "high", "-crf", "18", "-preset", "medium",
            "-movflags", "+faststart", *_audio_args(copy_audio), str(dest)]
    result = _run(args, ENCODE_TIMEOUT_SEC)
    if result.returncode != 0 or not dest.is_file():
        raise _encode_failure(result.stderr)
    receipt = {"preset": preset, "width": width, "height": height, "blur_pad": blur_pad,
               "audio": "copied" if copy_audio else "encoded_aac_48k", "loudness_changed": False,
               "input_sha256": sha256_file(source), "output_sha256": sha256_file(dest),
               "created_at": utc_now_iso()}
    receipt_path = dest.with_suffix(".receipt.json")
    write_json_atomic(receipt_path, receipt)
    return {"ok": True, "path": str(dest), "receipt_path": str(receipt_path), "sha256": receipt["output_sha256"],
            "preset": preset, "width": width, "height": height, "audio": receipt["audio"], "blur_pad": blur_pad}
