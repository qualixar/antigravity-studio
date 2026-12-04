"""FFmpeg frame sampling: evenly spread frames, single-frame seek, and the lossless last frame (M6)."""

from __future__ import annotations

import functools
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image

from antigravity_studio.hashing import sha256_file
from antigravity_studio.media import probe_media
from antigravity_studio.toolpaths import ffmpeg_exe

FRAME_TIMEOUT_SEC = 120
# Heuristic default, recalibrate in pilot: the last decodable frame sits just before the container end.
LAST_FRAME_OFFSET_SEC = 0.08
DEFAULT_FPS = 2.0
DEFAULT_MAX_FRAMES = 12
STRIP_TILE_WIDTH = 320
STRIP_JPEG_QUALITY = "3"  # ffmpeg -q:v scale: 2 (best) to 31


class FrameExtractionError(RuntimeError):
    """FFmpeg could not produce the requested frame(s)."""


def _run_ffmpeg(args: list[str]) -> subprocess.CompletedProcess[str]:
    exe = ffmpeg_exe()
    if not exe:
        raise FrameExtractionError("ffmpeg not found (the bundled imageio-ffmpeg binary is missing)")
    try:
        return subprocess.run(
            [exe, "-y", "-v", "error", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False, timeout=FRAME_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired as exc:
        raise FrameExtractionError(f"ffmpeg timed out after {FRAME_TIMEOUT_SEC}s") from exc


def _duration(video: Path) -> float:
    info = probe_media(video)
    if not info.get("ok") or not info.get("has_video"):
        raise FrameExtractionError(f"cannot read video {video.name}: {info.get('error', 'no video stream')}")
    return float(info.get("duration_sec") or 0.0)


def clip_duration(video: Path | str) -> float:
    """The clip's length in seconds. Raises FrameExtractionError when it cannot be read as video."""
    return _duration(Path(video))


def _load(path: Path) -> Image.Image:
    with Image.open(path) as handle:
        return handle.convert("RGB")


def sample_frames(
    video: Path | str,
    fps: float = DEFAULT_FPS,
    max_frames: int = DEFAULT_MAX_FRAMES,
    size: tuple[int, int] | None = None,
) -> list[Image.Image]:
    """Sample up to max_frames RGB frames, in playback order, spread across the whole clip.

    When fps would yield more than max_frames, the rate is lowered so the frames still cover the clip.
    """
    path = Path(video)
    if fps <= 0 or max_frames <= 0:
        raise ValueError("fps and max_frames must be positive")
    if size is not None and (size[0] <= 0 or size[1] <= 0):
        raise ValueError("size must be positive (width, height)")
    duration = _duration(path)
    rate = min(fps, max_frames / duration) if duration > 0 else fps
    vf = f"fps={rate:.6f}" + (f",scale={size[0]}:{size[1]}" if size else "")
    with tempfile.TemporaryDirectory(prefix="agstudio_frames_") as tmp:
        pattern = str(Path(tmp) / "f_%05d.png")
        res = _run_ffmpeg(["-i", str(path), "-vf", vf, "-frames:v", str(max_frames), pattern])
        files = sorted(Path(tmp).glob("f_*.png"))
        if res.returncode != 0 or not files:
            raise FrameExtractionError(f"no frames extracted from {path.name}: {res.stderr.strip()[-200:]}")
        return [_load(f) for f in files]


def _grab(video: Path, t_sec: float, out: Path, *, from_end: bool = False) -> bool:
    seek = ["-sseof", f"-{LAST_FRAME_OFFSET_SEC * 2:.3f}"] if from_end else ["-ss", f"{max(0.0, t_sec):.3f}"]
    res = _run_ffmpeg([*seek, "-i", str(video), "-frames:v", "1", str(out)])
    return res.returncode == 0 and out.is_file() and out.stat().st_size > 0


def frame_at(video: Path | str, t_sec: float) -> Image.Image:
    """Decode the frame at t_sec (clamped to >= 0)."""
    path = Path(video)
    with tempfile.TemporaryDirectory(prefix="agstudio_frame_") as tmp:
        out = Path(tmp) / "frame.png"
        if not _grab(path, t_sec, out):
            raise FrameExtractionError(f"no frame at {t_sec:.3f}s in {path.name}")
        return _load(out)


def extract_last_frame(video: Path | str, out_png: Path | str) -> dict[str, Any]:
    """M6: lossless PNG of the clip's last frame, at max(0, duration - 0.08). Returns path, sha256, t_sec."""
    path, out = Path(video), Path(out_png)
    t_sec = round(max(0.0, _duration(path) - LAST_FRAME_OFFSET_SEC), 3)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not _grab(path, t_sec, out) and not _grab(path, t_sec, out, from_end=True):
        raise FrameExtractionError(f"could not extract last frame of {path.name}")
    return {"path": str(out), "sha256": sha256_file(out), "t_sec": t_sec}


def frames_at(video: Path | str, times: list[float]) -> list[tuple[float, Image.Image]]:
    """Decode one frame at each time. A time that yields nothing is skipped; none at all raises.

    The last time falls back to a seek from the end, because a seek a hair past the final frame returns nothing.
    """
    path = Path(video)
    found: list[tuple[float, Image.Image]] = []
    with tempfile.TemporaryDirectory(prefix="agstudio_frames_at_") as tmp:
        for index, t_sec in enumerate(times):
            out = Path(tmp) / f"f_{index:03d}.png"
            ok = _grab(path, t_sec, out) or (index == len(times) - 1 and _grab(path, t_sec, out, from_end=True))
            if ok:
                found.append((t_sec, _load(out)))
    if not found:
        raise FrameExtractionError(f"no frames could be taken from {path.name} at {times}")
    return found


@functools.lru_cache(maxsize=1)
def _filter_names() -> frozenset[str]:
    exe = ffmpeg_exe()
    if not exe:
        return frozenset()
    try:
        res = subprocess.run([exe, "-hide_banner", "-filters"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", check=False, timeout=FRAME_TIMEOUT_SEC)
    except (subprocess.TimeoutExpired, OSError):
        return frozenset()
    return frozenset(parts[1] for line in res.stdout.splitlines() if len(parts := line.split()) > 2)


def _has_filter(name: str) -> bool:
    return name in _filter_names()


def _strip_graph(count: int, tile: tuple[int, int], labels: list[str] | None) -> str:
    """One scaled (and optionally labelled) tile per input, then a single horizontal row."""
    width, height = tile
    parts = []
    for i in range(count):
        chain = (f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
                 f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")
        if labels:
            chain += (f",drawtext=text='{labels[i]}':x=6:y=6:fontsize=14:fontcolor=white:"
                      "box=1:boxcolor=black@0.6:boxborderw=3")
        parts.append(f"{chain}[t{i}]")
    row = "".join(f"[t{i}]" for i in range(count))
    return ";".join(parts) + (f";{row}hstack=inputs={count}[strip]" if count > 1 else ";[t0]null[strip]")


def contact_strip(pairs: list[tuple[float, Image.Image]], out_path: Path | str, tile_w: int = STRIP_TILE_WIDTH,
                  ) -> dict[str, Any]:
    """One JPEG row of N tiles, in time order. Timestamps are burned in when ffmpeg has ``drawtext``."""
    if not pairs:
        raise ValueError("a contact strip needs at least one frame")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    first = pairs[0][1]
    tile = (tile_w, max(2, round(tile_w * first.height / first.width / 2) * 2))
    labels = [f"{t:.2f} s" for t, _ in pairs]
    attempts = ([labels] if _has_filter("drawtext") else []) + [None]
    with tempfile.TemporaryDirectory(prefix="agstudio_strip_") as tmp:
        inputs: list[str] = []
        for index, (_, image) in enumerate(pairs):
            src = Path(tmp) / f"s_{index:03d}.png"
            image.save(src)
            inputs += ["-i", str(src)]
        error = ""
        for used in attempts:
            graph = _strip_graph(len(pairs), tile, used)
            res = _run_ffmpeg([*inputs, "-filter_complex", graph, "-map", "[strip]", "-frames:v", "1",
                               "-q:v", STRIP_JPEG_QUALITY, str(out)])
            if res.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                return {"path": str(out), "labelled": used is not None, "tiles": len(pairs)}
            error = res.stderr.strip()[-200:]
    raise FrameExtractionError(f"could not write the contact strip: {error}")
