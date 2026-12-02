"""9:16 Short/Reel engine: geometry, 60 fps, UI-safe captions, -13 LUFS, VO never stretched or muted."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from antigravity_studio.captions import format_srt, parse_srt
from antigravity_studio.derived import derived_receipt_is_fresh, load_derived_receipt
from antigravity_studio.media import measure_loudness, probe_media
from antigravity_studio.reel import render_short_reel
from antigravity_studio.state import load_state
from antigravity_studio.toolpaths import ffmpeg_exe
from tests.helpers import make_rich_motion_clip, make_wav

FFMPEG = ffmpeg_exe() or "ffmpeg"  # bundled FFmpeg, so tests pass on a clean machine


def _silent_clip(out: Path, duration: float) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=30:duration={duration}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr


def test_srt_round_trip_and_rejects_inverted_cue() -> None:
    cues = parse_srt("1\n00:00:00,000 --> 00:00:01,500\nNamaste Mumbai\n\n2\n00:00:01,600 --> 00:00:02,900\nRudra is here\n")
    assert [c["text"] for c in cues] == ["Namaste Mumbai", "Rudra is here"]
    assert parse_srt(format_srt(cues)) == cues
    with pytest.raises(ValueError):
        parse_srt("1\n00:00:02,000 --> 00:00:01,000\nbackwards\n")


def test_render_reel_split_screen_spec(tmp_path: Path) -> None:
    make_rich_motion_clip(tmp_path / "avatar" / "avatar.mp4", duration=3.0, freq=330)
    make_rich_motion_clip(tmp_path / "motion" / "top.mp4", duration=2.0, freq=880)
    make_wav(tmp_path / "audio" / "music.wav", duration=8.0, gain_db=-10.0, freq=110)
    (tmp_path / "captions").mkdir()
    (tmp_path / "captions" / "reel.srt").write_text(
        "1\n00:00:00,200 --> 00:00:01,400\nThis film is 100% original\n\n"
        "2\n00:00:01,500 --> 00:00:02,800\nयह फिल्म पूरी तरह मौलिक है\n",
        encoding="utf-8",
    )

    res = render_short_reel(
        tmp_path,
        avatar_rel="avatar/avatar.mp4",
        top_rel="motion/top.mp4",
        captions_rel="captions/reel.srt",
        music_rel="audio/music.wav",
        tail_sec=1.5,
    )
    assert res["ok"] is True, res
    out = tmp_path / "exports" / "reel_9x16.mp4"
    probe = probe_media(out)
    assert (probe["width"], probe["height"]) == (1080, 1920)
    assert abs(probe["fps"] - 60.0) < 0.5
    # VO is never time-stretched: output = avatar duration + visual tail.
    assert abs(probe["duration_sec"] - (3.0 + 1.5)) < 0.15, probe
    assert res["metrics"]["time_stretch_applied"] is False
    assert res["metrics"]["avatar_audio_preserved"] is True
    loud = measure_loudness(out)
    assert abs(loud["integrated_lufs"] - (-13.0)) <= 1.0, loud
    assert loud["true_peak_dbtp"] <= -0.5
    assert len(res["metrics"]["caption_boxes"]) == 2
    assert all(box["inside_safe_zone"] for box in res["metrics"]["caption_boxes"])
    # Hindi needs real shaping (matra reordering, conjuncts); never ship BASIC-layout Devanagari.
    assert res["metrics"]["caption_layout"] == "raqm"
    # Derived receipts never touch state.json (which feeds the gates fingerprint).
    assert load_derived_receipt(tmp_path, "reel_9x16")["sha256"] == res["receipt"]["sha256"]
    assert derived_receipt_is_fresh(tmp_path, "reel_9x16")
    assert "reel_9x16" not in load_state(tmp_path)["receipts"]


def test_render_reel_refuses_avatar_without_native_audio(tmp_path: Path) -> None:
    _silent_clip(tmp_path / "avatar.mp4", 2.0)
    res = render_short_reel(tmp_path, avatar_rel="avatar.mp4")
    assert res["ok"] is False
    assert "audio" in res["error"].lower()


def test_render_reel_rejects_path_escape_and_missing_files(tmp_path: Path) -> None:
    assert render_short_reel(tmp_path, avatar_rel="../outside.mp4")["ok"] is False
    assert render_short_reel(tmp_path, avatar_rel="missing.mp4")["ok"] is False


def test_render_reel_full_frame_without_top_or_music(tmp_path: Path) -> None:
    make_rich_motion_clip(tmp_path / "avatar.mp4", duration=2.0)
    res = render_short_reel(tmp_path, avatar_rel="avatar.mp4", tail_sec=0.5, output_rel="exports/solo.mp4")
    assert res["ok"] is True, res
    assert res["metrics"]["layout"] == "full"
    assert probe_media(tmp_path / "exports" / "solo.mp4")["height"] == 1920


def test_complex_script_batch_never_falls_back_to_basic(tmp_path: Path) -> None:
    from antigravity_studio.captions import needs_complex_layout, render_caption_batch

    assert needs_complex_layout("मौलिक") and not needs_complex_layout("original")
    res = render_caption_batch([{"text": "मौलिक फिल्म", "out": str(tmp_path / "c.png"), "max_width": 860}])
    if res["ok"]:
        assert res["layout"] == "raqm"
        assert (tmp_path / "c.png").is_file()
    else:  # environment without FriBiDi: must refuse with an install hint, not render broken glyphs
        assert "fribidi" in res["error"].lower()
