"""Final-cut mix safety: silent mixes, true-peak ceiling on quiet sources, missing template stems."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import audio_mix
from antigravity_studio.audio_mix import loudnorm_two_pass
from antigravity_studio.hashing import read_json, write_json_atomic
from antigravity_studio.media import measure_loudness, probe_media
from antigravity_studio.movie import movie_status, render_prompts_markdown
from antigravity_studio.movie_mix import _loudness_findings, movie_mix
from antigravity_studio.state import record_receipt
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
# Quiet noise bed (about -57 LUFS) with short loud clicks: loudnorm needs a huge gain and overshoots the ceiling.
QUIET_WITH_CLICKS = (
    "anoisesrc=d=6:a=0.01:c=white:r=48000:seed=2,volume=-30dB,aeval='val(0)*(1+30*lt(mod(t,1),0.01))':c=same"
)


@pytest.mark.parametrize("expr", [NEAR_SILENT, TRUE_SILENCE])
def test_loudnorm_two_pass_survives_silent_input(tmp_path: Path, expr: str) -> None:
    src = _lavfi_wav(tmp_path / "quiet.wav", expr)
    res = loudnorm_two_pass(src, tmp_path / "out.mp4", target_lufs=-14.0, max_true_peak_dbtp=-1.0)
    assert res["ok"] is True, res
    assert res["loudness"]["silent"] is True
    assert any("silent" in w.lower() for w in res["warnings"])
    assert (tmp_path / "out.mp4").is_file() and probe_media(tmp_path / "out.mp4")["has_audio"]


def test_quiet_source_with_clicks_meets_true_peak_ceiling(tmp_path: Path) -> None:
    src = _lavfi_wav(tmp_path / "clicks.wav", QUIET_WITH_CLICKS)
    before = measure_loudness(src)
    assert before["integrated_lufs"] < -40  # a huge gain is needed to reach -14 LUFS
    res = loudnorm_two_pass(src, tmp_path / "out.mp4", target_lufs=-14.0, max_true_peak_dbtp=-1.0)
    assert res["ok"] is True, res
    after = measure_loudness(tmp_path / "out.mp4")
    assert after["true_peak_dbtp"] <= -1.0, after
    assert abs(res["loudness"]["true_peak_dbtp"] - after["true_peak_dbtp"]) < 0.2
    # The ceiling is the requirement. Whether the limiter alone was enough, or the second, quieter attempt ran,
    # depends on the ffmpeg build (CI's build needed it: -15.3 LUFS); either way it must say so honestly.
    assert -18.0 <= res["target_lufs_used"] <= -14.0
    assert (res["target_lufs_used"] == -14.0) == (res["warnings"] == [])


def _fake_measure(values: list[float]) -> Any:
    seq = iter(values)

    def measure(_path: Path) -> dict[str, Any]:
        return {"ok": True, "integrated_lufs": -14.0, "true_peak_dbtp": next(seq), "lra_lu": 1.0}

    return measure


def test_second_attempt_lowers_target_when_first_overshoots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _lavfi_wav(tmp_path / "tone.wav", "sine=f=440:d=3,volume=-20dB")
    monkeypatch.setattr(audio_mix, "measure_loudness", _fake_measure([-0.2, -1.6]))
    res = loudnorm_two_pass(src, tmp_path / "out.mp4", target_lufs=-14.0, max_true_peak_dbtp=-1.0)
    assert res["ok"] is True, res
    assert res["target_lufs_used"] < -14.0
    assert any("lowered" in w.lower() for w in res["warnings"])


def test_both_attempts_failing_says_what_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _lavfi_wav(tmp_path / "tone.wav", "sine=f=440:d=3,volume=-20dB")
    monkeypatch.setattr(audio_mix, "measure_loudness", _fake_measure([-0.2, -0.3]))
    res = loudnorm_two_pass(src, tmp_path / "out.mp4", target_lufs=-14.0, max_true_peak_dbtp=-1.0)
    assert res["ok"] is False
    assert "-0.3 dBTP" in res["error"] and "gain_db" in res["error"] and "final cut again" in res["error"]
    assert not (tmp_path / "out.mp4").exists()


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


def test_movie_mix_quiet_native_audio_gets_a_master_instead_of_a_peak_error(tmp_path: Path) -> None:
    """Quiet native audio with clicks (the real-world failure): the cut must finish under the ceiling."""
    m = _build_project(tmp_path)
    _silent_manifest(tmp_path)
    manifest = read_json(tmp_path / "movie.manifest.json")
    for shot in manifest["shots"]:
        shot["keep_native_audio"] = True
    write_json_atomic(tmp_path / "movie.manifest.json", manifest)
    for shot in m["shots"]:
        out = tmp_path / shot["output_path"]
        res = subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2.2",
             "-f", "lavfi", "-i", QUIET_WITH_CLICKS, "-t", "2.2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-ar", "48000", "-ac", "2", str(out)],
            capture_output=True, text=True, check=False,
        )
        assert res.returncode == 0, res.stderr
        assert record_receipt(tmp_path, artifact_id=shot["id"], stage="shot", tool="google_flow", model="omni-flash",
                              rel_file_path=shot["output_path"])["ok"]
    res = movie_mix(tmp_path)
    assert res["ok"] is True, res
    assert res["metrics"]["true_peak_dbtp"] <= -1.0 + 0.5


def test_peak_bound_quiet_mix_warns_but_too_loud_still_fails() -> None:
    quiet_peaky = {"integrated_lufs": -18.0, "true_peak_dbtp": -1.1}
    issues, warnings = _loudness_findings(quiet_peaky, -14.0, -1.0)
    assert issues == [] and warnings and "native_audio_gain_db" in warnings[0]
    issues, _ = _loudness_findings({"integrated_lufs": -18.0, "true_peak_dbtp": -9.0}, -14.0, -1.0)
    assert any("outside" in i for i in issues)  # quiet but NOT peak-bound is still an error
    issues, _ = _loudness_findings({"integrated_lufs": -10.0, "true_peak_dbtp": -1.1}, -14.0, -1.0)
    assert any("outside" in i for i in issues)


STEM = "audio/rudra_theme.wav"


def test_unreceipted_missing_music_stem_is_skipped_with_a_warning(tmp_path: Path) -> None:
    """The movie template ships a music placeholder nobody has generated yet: the cut goes on without it."""
    _build_project(tmp_path, register_music=False)
    (tmp_path / STEM).unlink()
    res = movie_mix(tmp_path)
    assert res["ok"] is True, res
    assert any(STEM in w and "music" in w.lower() and "Flow Music" in w for w in res["warnings"])
    assert res["metrics"]["music_stems"] == 0 and res["metrics"]["music_ducked"] is False
    assert res["metrics"]["music_stems_skipped"] == [STEM]


def test_receipted_music_stem_that_went_missing_still_fails(tmp_path: Path) -> None:
    _build_project(tmp_path)
    assert record_receipt(tmp_path, artifact_id="music_rudra_theme", stage="score", tool="flow_music",
                          model="flow-music", rel_file_path=STEM)["ok"]
    (tmp_path / STEM).unlink()
    res = movie_mix(tmp_path)
    assert res["ok"] is False and res["missing"] == [STEM]
    assert "receipt" in res["error"].lower()  # says the file was recorded and is gone


def test_missing_dialogue_or_sfx_file_still_fails_even_without_receipts(tmp_path: Path) -> None:
    _build_project(tmp_path)
    (tmp_path / "sfx" / "valve.wav").unlink()
    res = movie_mix(tmp_path)
    assert res["ok"] is False and res["missing"] == ["sfx/valve.wav"]


def test_prompts_and_status_say_music_is_optional(tmp_path: Path) -> None:
    _build_project(tmp_path)
    (tmp_path / STEM).unlink()
    manifest = read_json(tmp_path / "movie.manifest.json")
    assert "without music" in render_prompts_markdown(manifest)
    status = movie_status(tmp_path)
    assert status["music_stems_missing"] == [STEM]
    assert "without music" in status["next_step"]
