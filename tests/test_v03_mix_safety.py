"""Final-cut mix safety: silent mixes, true-peak ceiling on quiet sources, missing template stems."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from antigravity_studio.audio_mix import loudnorm_two_pass
from antigravity_studio.hashing import read_json, write_json_atomic
from antigravity_studio.media import probe_media
from antigravity_studio.movie_mix import movie_mix
from tests.helpers import FFMPEG
from tests.test_v02_movie import _build_project


def _lavfi_wav(path: Path, expr: str) -> Path:
    res = subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", expr, "-ar", "48000", "-ac", "2", "-c:a", "pcm_f32le", str(path)],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    return path


# Quiet tremolo tone: loudnorm reports input_i = -inf, which used to crash pass 2.
NEAR_SILENT = "sine=f=300:d=4,volume=-47dB,tremolo=f=2:d=1"
TRUE_SILENCE = "anullsrc=channel_layout=stereo:sample_rate=48000:d=3"

@pytest.mark.parametrize("expr", [NEAR_SILENT, TRUE_SILENCE])
def test_loudnorm_two_pass_survives_silent_input(tmp_path: Path, expr: str) -> None:
    src = _lavfi_wav(tmp_path / "quiet.wav", expr)
    res = loudnorm_two_pass(src, tmp_path / "out.mp4", target_lufs=-14.0, max_true_peak_dbtp=-1.0)
    assert res["ok"] is True, res
    assert res["loudness"]["silent"] is True
    assert any("silent" in w.lower() for w in res["warnings"])
    assert (tmp_path / "out.mp4").is_file() and probe_media(tmp_path / "out.mp4")["has_audio"]


def _silent_manifest(root: Path) -> None:
    m = read_json(root / "movie.manifest.json")
    m["audio"]["music_stems"] = []
    for shot in m["shots"]:
        shot["keep_native_audio"] = False
        for line in shot["dialogue_lines"]:
            line.pop("audio_path", None)
        for cue in shot["sfx_cues"]:
            cue.pop("path", None)
    write_json_atomic(root / "movie.manifest.json", m)


def test_movie_mix_silent_mix_is_a_warning_not_a_crash(tmp_path: Path) -> None:
    _build_project(tmp_path)
    _silent_manifest(tmp_path)
    res = movie_mix(tmp_path)
    assert res["ok"] is True, res
    assert any("silent" in w.lower() for w in res["warnings"])
    assert res["metrics"]["silent_mix"] is True
    assert probe_media(tmp_path / "exports" / "movie_master.mp4")["has_audio"]
