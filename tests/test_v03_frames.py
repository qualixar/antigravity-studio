"""WS4: FFmpeg frame sampling against tiny synthetic clips from the bundled ffmpeg."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PIL import Image

from antigravity_studio import frames
from antigravity_studio.hashing import sha256_file
from tests.helpers import FFMPEG, make_rich_motion_clip


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("clips") / "c.mp4"
    make_rich_motion_clip(path, duration=3.0, width=160, height=90)
    return path


def test_sample_frames_count_order_and_size(clip: Path) -> None:
    out = frames.sample_frames(clip, fps=2.0, max_frames=12)
    assert 5 <= len(out) <= 7  # 3 s at 2 fps
    assert all(isinstance(f, Image.Image) and f.mode == "RGB" and f.size == (160, 90) for f in out)
    assert out[0].tobytes() != out[-1].tobytes()  # testsrc2 moves, order is playback order
    assert [f.tobytes() for f in out] == [f.tobytes() for f in frames.sample_frames(clip, 2.0, 12)]  # deterministic


def test_sample_frames_caps_and_spreads(clip: Path) -> None:
    out = frames.sample_frames(clip, fps=30.0, max_frames=4)
    assert len(out) == 4
    assert out[0].tobytes() != out[-1].tobytes()  # spread, not just the first 4 frames


def test_sample_frames_resize_and_validation(clip: Path, tmp_path: Path) -> None:
    out = frames.sample_frames(clip, max_frames=2, size=(64, 36))
    assert all(f.size == (64, 36) for f in out)
    with pytest.raises(ValueError):
        frames.sample_frames(clip, fps=0)
    with pytest.raises(ValueError):
        frames.sample_frames(clip, size=(0, 10))
    with pytest.raises(frames.FrameExtractionError):
        frames.sample_frames(tmp_path / "missing.mp4")


def test_frame_at(clip: Path) -> None:
    a = frames.frame_at(clip, 0.0)
    b = frames.frame_at(clip, 2.0)
    assert a.size == (160, 90) and a.tobytes() != b.tobytes()
    assert frames.frame_at(clip, -5.0).tobytes() == a.tobytes()  # clamped to 0
    with pytest.raises(frames.FrameExtractionError):
        frames.frame_at(clip, 99.0)


def test_extract_last_frame_lossless_png(clip: Path, tmp_path: Path) -> None:
    res = frames.extract_last_frame(clip, tmp_path / "deep" / "last.png")
    out = Path(res["path"])
    assert out.is_file() and res["sha256"] == sha256_file(out)
    assert 2.7 <= res["t_sec"] <= 3.0
    with Image.open(out) as img:
        assert img.format == "PNG" and img.size == (160, 90)
    assert res["t_sec"] == pytest.approx(3.0 - frames.LAST_FRAME_OFFSET_SEC, abs=0.05)


def test_extract_last_frame_tiny_clip_clamps_to_zero(tmp_path: Path) -> None:
    tiny = tmp_path / "tiny.mp4"
    res = subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=30:duration=0.05",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(tiny)],
        capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    out = frames.extract_last_frame(tiny, tmp_path / "t.png")
    assert out["t_sec"] >= 0.0 and Path(out["path"]).is_file()


def test_unreadable_video_raises(tmp_path: Path) -> None:
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")
    with pytest.raises(frames.FrameExtractionError):
        frames.extract_last_frame(junk, tmp_path / "x.png")


def test_ffmpeg_missing_and_timeout(monkeypatch: pytest.MonkeyPatch, clip: Path) -> None:
    monkeypatch.setattr(frames, "ffmpeg_exe", lambda: None)
    with pytest.raises(frames.FrameExtractionError, match="not found"):
        frames.frame_at(clip, 0.0)

    monkeypatch.setattr(frames, "ffmpeg_exe", lambda: FFMPEG)

    def boom(*a: object, **k: object) -> None:
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1)

    monkeypatch.setattr(frames.subprocess, "run", boom)
    with pytest.raises(frames.FrameExtractionError, match="timed out"):
        frames.frame_at(clip, 0.0)
