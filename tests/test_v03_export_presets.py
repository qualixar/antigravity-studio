"""E16 export presets, run against real (tiny) FFmpeg output."""

from __future__ import annotations

import json
import subprocess

import pytest

from antigravity_studio import export_presets
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.export_presets import PRESETS, studio_export_preset
from antigravity_studio.hashing import sha256_file
from antigravity_studio.media import probe_media
from antigravity_studio.toolpaths import ffmpeg_exe

pytestmark = pytest.mark.skipif(ffmpeg_exe() is None, reason="ffmpeg not available")


def _make(path, audio=("aac", "48000"), size="320x180"):
    args = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc=size={size}:rate=10:duration=1"]
    if audio:
        codec, rate = audio
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}:duration=1", "-c:a", codec, "-shortest"]
    subprocess.run([*args, "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _fail(**kw):
    with pytest.raises(StudioError) as exc:
        studio_export_preset(**kw)
    return exc.value.failure


@pytest.mark.parametrize("preset", list(PRESETS))
def test_each_preset_produces_exact_size_h264_and_a_receipt(tmp_path, preset):
    src = _make(tmp_path / "in.mp4")
    out = studio_export_preset(project_dir=str(tmp_path), input="in.mp4", preset=preset)
    info = probe_media(tmp_path / f"exports/in_{preset}.mp4")
    assert (info["width"], info["height"]) == PRESETS[preset] and info["video_codec"] == "h264"
    assert info["audio_codec"] == "aac" and out["audio"] == "copied"
    receipt = json.loads((tmp_path / f"exports/in_{preset}.receipt.json").read_text(encoding="utf-8"))
    assert receipt["input_sha256"] == sha256_file(src) and receipt["output_sha256"] == out["sha256"]
    assert receipt["loudness_changed"] is False and out["sha256"] == sha256_file(tmp_path / f"exports/in_{preset}.mp4")


def test_blur_pad_custom_out_and_audio_reencode_to_aac_48k(tmp_path):
    _make(tmp_path / "in.mkv", audio=("libmp3lame", "44100"))
    out = studio_export_preset(project_dir=str(tmp_path), input="in.mkv", preset="shorts_9x16",
                               out="exports/short.mp4", blur_pad=True)
    info = probe_media(tmp_path / "exports/short.mp4")
    assert (info["width"], info["height"]) == (1080, 1920) and out["audio"] == "encoded_aac_48k"
    assert info["audio_codec"] == "aac"


def test_silent_video_and_absolute_input_are_fine(tmp_path):
    src = _make(tmp_path / "quiet.mp4", audio=None)
    out = studio_export_preset(project_dir=str(tmp_path), input=str(src), preset="instagram_4x5")
    assert out["ok"] and out["audio"] == "encoded_aac_48k"


def test_input_and_preset_errors(tmp_path):
    p = str(tmp_path)
    assert _fail(project_dir=p, input="in.mp4", preset="tiktok").code == "unknown_preset"
    assert _fail(project_dir=p, input="missing.mp4", preset="youtube_16x9").code == "no_input_video"
    assert _fail(project_dir=p, input="../x.mp4", preset="youtube_16x9").code == "unsafe_path"
    wav = tmp_path / "a.wav"
    subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(wav)], check=True)
    assert _fail(project_dir=p, input="a.wav", preset="youtube_16x9").code == "no_video_stream"


def test_no_ffmpeg_failed_encode_and_timeout(tmp_path, monkeypatch):
    _make(tmp_path / "in.mp4")
    p = str(tmp_path)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    assert _fail(project_dir=p, input="broken.mp4", preset="youtube_16x9").code == "no_video_stream"

    real = subprocess.run
    calls = {"n": 0}

    def fail_encode(args, **kw):
        calls["n"] += 1
        if "-c:v" in args:
            return subprocess.CompletedProcess(args, 1, "", "Error while encoding\n")
        return real(args, **kw)

    monkeypatch.setattr(export_presets.subprocess, "run", fail_encode)
    f = _fail(project_dir=p, input="in.mp4", preset="youtube_16x9")
    assert f.code == "ffmpeg_failed" and "Error while encoding" in f.detail

    def times_out(args, **kw):
        raise subprocess.TimeoutExpired(args, 1)

    monkeypatch.setattr(export_presets.subprocess, "run", times_out)
    f = _fail(project_dir=p, input="in.mp4", preset="youtube_16x9")
    assert f.code == "ffmpeg_timeout" and f.error_class is ErrorClass.RETRYABLE

    monkeypatch.setattr(export_presets, "ffmpeg_exe", lambda: None)
    assert _fail(project_dir=p, input="in.mp4", preset="youtube_16x9").code == "no_ffmpeg"
