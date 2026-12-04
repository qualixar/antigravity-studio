"""0.3.2: multi-frame take checks, speech audit, music provenance gate and the useful-from-the-start review page."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from antigravity_studio import (
    frames,
    manifest_router,
    shots,
    stage_graph,
    stranger_check,
    take_frames,
    take_speech,
)
from antigravity_studio.hashing import sha256_file
from antigravity_studio.judgements import Judgement
from antigravity_studio.media import probe_media
from antigravity_studio.tool_registry import call_tool, load_all
from tests.helpers import FFMPEG
from tests.test_v03_production import _approve, clip, world  # noqa: F401  (fixtures)


def _shot(root: Path, sid: str = "s01") -> dict[str, Any]:
    data = json.loads((root / "movie.manifest.json").read_text())
    return next(s for s in data["shots"] if s["id"] == sid)


def _ffmpeg(*args: str) -> None:
    res = subprocess.run([FFMPEG, "-y", "-v", "error", *args], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def _video(path: Path, *, audio: str | None, duration: float = 3.0) -> Path:
    """A small moving clip; ``audio`` is a lavfi source expression or None for no audio stream."""
    path.parent.mkdir(parents=True, exist_ok=True)
    args = ["-f", "lavfi", "-i", f"testsrc2=size=160x90:rate=30:duration={duration}"]
    if audio:
        args += ["-f", "lavfi", "-i", audio, "-c:a", "aac", "-shortest"]
    _ffmpeg(*args, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path))
    return path


TONE = "sine=frequency=440:sample_rate=48000:duration=3,volume=-12dB"
HUSH = "anullsrc=channel_layout=stereo:sample_rate=48000:duration=3"


# --------------------------------------------------------------------------- 1. multi-frame take check


def test_sample_times_follow_the_spec_and_always_reach_the_end() -> None:
    assert take_frames.sample_times(8.0) == [0.5, 2.0, 4.0, 6.0, 7.9]
    assert take_frames.sample_times(6.1) == [0.5, 2.0, 4.0, 6.0]  # 6.0 is near the end already
    assert take_frames.sample_times(3.0) == [0.5, 2.0, 2.9]  # 4 s and 6 s are past the end: skipped
    assert take_frames.sample_times(0.4) == [0.3]
    assert take_frames.sample_times(0.0) == [0.0]


def test_frames_at_returns_each_time_and_the_strip_is_one_row(tmp_path: Path, clip) -> None:  # noqa: F811
    pairs = frames.frames_at(clip, [0.5, 1.9])
    assert [round(t, 1) for t, _ in pairs] == [0.5, 1.9]
    out = tmp_path / "s" / "strip.jpg"
    info = frames.contact_strip(pairs, out)
    assert info["path"] == str(out) and isinstance(info["labelled"], bool)
    with Image.open(out) as img:
        assert img.size[0] > img.size[1] * 2 and img.format == "JPEG"  # two tiles side by side


def test_strip_is_still_written_without_drawtext(tmp_path: Path, clip, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(frames, "_has_filter", lambda name: False)
    info = frames.contact_strip(frames.frames_at(clip, [0.5, 1.5]), tmp_path / "strip.jpg")
    assert info["labelled"] is False and (tmp_path / "strip.jpg").is_file()


def _fake_five(statuses: dict[float, dict[str, str]], seen: list[float]):
    def judge_five(project_dir, manifest, shot, frame_path):
        t = float(Path(frame_path).stem.split("_at")[1].rstrip("s"))
        seen.append(t)
        mine = statuses.get(round(t, 1), {})
        return [Judgement(d, mine.get(d, "PASS"), 0.9, f"{d} at {t}") for d in
                ("face", "wardrobe", "product", "location", "style")]
    return judge_five


def test_a_stranger_mid_clip_fails_the_take_and_lists_every_timestamp(world, clip, monkeypatch) -> None:  # noqa: F811
    root, _ = world
    _approve(root, clip)
    seen: list[float] = []
    monkeypatch.setattr("antigravity_studio.keyframe_gate.judge_five", _fake_five({}, seen))
    calls: list[float] = []

    def stranger(project_dir, shot, frame_path):
        t = round(float(Path(frame_path).stem.split("_at")[1].rstrip("s")), 1)
        calls.append(t)
        status = "FAIL" if t > 1.0 else "PASS"
        return {"dimension": "stranger", "status": status, "score": None,
                "reason": "a man in a red coat appears" if status == "FAIL" else "only the expected cast",
                "evidence": {"source": "vlm"}}

    monkeypatch.setattr(stranger_check, "judge_stranger", stranger)
    out = shots.generate_shot(root, "s01", lane="K")
    assert out["verdict"] == "FAIL" and out["chosen"] is False
    findings = out["gates"]["frame_findings"]
    assert [round(f["t_sec"], 1) for f in findings["frames"]] == [0.5, 1.9] == sorted(set(seen)) == sorted(calls)
    assert findings["worst_t_sec"] == pytest.approx(1.9) and findings["verdict"] == "FAIL"
    assert findings["frames"][0]["verdict"] == "PASS" and findings["frames"][1]["findings"]["stranger"]["status"] == "FAIL"
    assert out["gates"]["stranger_check"]["verdict"] == "FAIL" and "red coat" in out["gates"]["stranger_check"]["reason"]
    strip = root / out["evidence_strip"]
    assert out["evidence_strip"] == "evidence/shots/s01/t1_strip.jpg" and strip.is_file()
    assert _shot(root)["takes"][0]["evidence_strip"] == out["evidence_strip"]


def test_worst_frame_decides_each_dimension(world, clip, monkeypatch) -> None:  # noqa: F811
    root, _ = world
    _approve(root, clip)
    monkeypatch.setattr("antigravity_studio.keyframe_gate.judge_five",
                        _fake_five({0.5: {"wardrobe": "FAIL"}, 1.9: {"style": "LOOK"}}, []))
    monkeypatch.setattr(stranger_check, "judge_stranger", lambda *a: {
        "dimension": "stranger", "status": "PASS", "score": None, "reason": "ok", "evidence": {}})
    out = shots.register_take(root, "s01", _put(root, clip), lane="F")
    assert out["verdict"] == "FAIL"
    assert out["gates"]["wardrobe_worst_frame"]["verdict"] == "FAIL" and out["gates"]["wardrobe_worst_frame"]["t_sec"] == 0.5
    assert out["gates"]["style_worst_frame"]["verdict"] == "LOOK"


def _put(root: Path, source: Path) -> str:
    (root / "shots").mkdir(exist_ok=True)
    (root / "shots/s01_t1.mp4").write_bytes(source.read_bytes())
    return "shots/s01_t1.mp4"


def test_without_a_judge_faces_still_run_and_the_result_says_the_judge_was_skipped(
        world, clip, monkeypatch) -> None:  # noqa: F811
    root, _ = world
    _approve(root, clip)
    for name in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    out = shots.register_take(root, "s01", _put(root, clip), lane="F")
    findings = out["gates"]["frame_findings"]
    assert findings["visual_judge"] == "skipped" and "skipped" in findings["note"].lower()
    assert out["verdict"] == "NEEDS_HUMAN"  # never a silent pass
    assert all(f["findings"]["face"]["status"] == "PASS" for f in findings["frames"])  # face checks ran
    assert all(f["findings"]["stranger"]["status"] == "UNSCORABLE" for f in findings["frames"])


def test_judge_call_count_is_one_stranger_call_per_frame(world, clip) -> None:  # noqa: F811
    root, fake = world
    _approve(root, clip)
    out = shots.register_take(root, "s01", _put(root, clip), lane="F")
    n = len(out["gates"]["frame_findings"]["frames"])
    # wardrobe + location + style (no product in this shot) + the stranger question, per sampled frame
    assert fake.count("text") == n * 4 and out["verdict"] == "PASS"


def test_no_cast_means_no_stranger_question(world, clip, monkeypatch) -> None:  # noqa: F811
    root, _ = world
    _approve(root, clip)
    data = json.loads((root / "movie.manifest.json").read_text())
    data["shots"][0]["characters"] = []
    (root / "movie.manifest.json").write_text(json.dumps(data))
    monkeypatch.setattr(stranger_check, "judge_stranger", lambda *a: pytest.fail("no cast, no question"))
    out = shots.register_take(root, "s01", _put(root, clip), lane="F")
    assert out["gates"]["stranger_check"]["verdict"] == "PASS"


# --------------------------------------------------------------------------- 2. speech audit


def test_speech_is_detected_by_the_heuristic_and_a_muted_copy_is_written(tmp_path: Path) -> None:
    src = _video(tmp_path / "p/shots/s01_t1.mp4", audio=TONE)
    before = sha256_file(src)
    audit = take_speech.audit_take(tmp_path / "p", {"id": "s01", "speech_mode": "none"}, "shots/s01_t1.mp4")
    assert audit["speech_detected"] is True and audit["method"] == "heuristic"
    assert audit["segments"] and {"start", "end"} <= set(audit["segments"][0])
    # A heuristic hit may be foley: the muted copy is offered, the cut keeps the native audio until a person listens.
    assert "cut_path" not in audit and audit["needs_listen"] is True and "Listen" in audit["action"]
    assert audit["muted_copy"] == "shots/s01_t1_nospeech.mp4"
    muted = tmp_path / "p" / audit["muted_copy"]
    assert probe_media(muted)["has_audio"] is False and probe_media(muted)["has_video"] is True
    assert audit["muted_sha256"] == sha256_file(muted)
    assert sha256_file(src) == before and probe_media(src)["has_audio"] is True  # original untouched


def test_native_foley_is_kept_when_there_is_no_speech(tmp_path: Path) -> None:
    _video(tmp_path / "p/a.mp4", audio=HUSH)
    audit = take_speech.audit_take(tmp_path / "p", {"id": "s01"}, "a.mp4")  # speech_mode unknown: audited
    assert audit["speech_detected"] is False and "cut_path" not in audit and audit["method"] == "heuristic"
    assert not (tmp_path / "p/a_nospeech.mp4").exists()
    _video(tmp_path / "p/b.mp4", audio=None)
    assert take_speech.audit_take(tmp_path / "p", {"id": "s01"}, "b.mp4")["speech_detected"] is False


def test_dialogue_shots_are_not_audited(tmp_path: Path) -> None:
    _video(tmp_path / "p/a.mp4", audio=TONE)
    audit = take_speech.audit_take(tmp_path / "p", {"id": "s01", "speech_mode": "dialogue"}, "a.mp4")
    assert audit == {"audited": False, "speech_detected": False, "reason": "speech_mode is dialogue"}


def test_engine_order_whisper_then_faster_whisper_then_mlx(monkeypatch) -> None:
    monkeypatch.delenv("AGSTUDIO_SPEECH_ENGINE", raising=False)
    have = {"whisper": True, "faster_whisper": True, "mlx_whisper": True}
    monkeypatch.setattr(take_speech, "_module_present", lambda name: have.get(name, False))
    monkeypatch.setattr(take_speech.shutil, "which", lambda name: None)
    assert [e.name for e in take_speech.engines()] == ["whisper", "faster-whisper", "mlx_whisper"]
    have.update(whisper=False)
    assert next(e.name for e in take_speech.engines()) == "faster-whisper"
    have.update(faster_whisper=False, mlx_whisper=False)
    monkeypatch.setattr(take_speech.shutil, "which", lambda name: "/bin/x" if name == "whisper" else None)
    assert [(e.name, e.kind) for e in take_speech.engines()] == [("whisper", "cli")]
    monkeypatch.setenv("AGSTUDIO_SPEECH_ENGINE", "heuristic")
    assert take_speech.engines() == []


def test_a_transcriber_reports_text_and_drops_no_speech_segments(tmp_path: Path, monkeypatch) -> None:
    _video(tmp_path / "p/a.mp4", audio=HUSH)
    engine = take_speech.Engine("whisper", "module", lambda path: [
        {"start": 0.4, "end": 1.2, "text": " Hello there", "no_speech_prob": 0.02},
        {"start": 2.0, "end": 2.5, "text": "Thank you.", "no_speech_prob": 0.97}])
    monkeypatch.setattr(take_speech, "engines", lambda: [engine])
    audit = take_speech.audit_take(tmp_path / "p", {"id": "s01", "speech_mode": "none"}, "a.mp4")
    assert audit["method"] == "whisper" and audit["speech_detected"] is True
    assert audit["segments"] == [{"start": 0.4, "end": 1.2, "text": "Hello there"}]
    assert (tmp_path / "p/a_nospeech.mp4").is_file()
    assert audit["cut_path"] == "a_nospeech.mp4" and "needs_listen" not in audit  # a recogniser decides alone


def test_a_broken_transcriber_falls_back_to_the_heuristic_and_says_so(tmp_path: Path, monkeypatch) -> None:
    _video(tmp_path / "p/a.mp4", audio=TONE)

    def boom(path: Path) -> list[dict[str, Any]]:
        raise RuntimeError("model download failed")

    monkeypatch.setattr(take_speech, "engines", lambda: [take_speech.Engine("whisper", "module", boom)])
    audit = take_speech.audit_take(tmp_path / "p", {"id": "s01"}, "a.mp4")
    assert audit["method"] == "heuristic" and "model download failed" in audit["engine_error"]


def test_registering_a_take_with_speech_records_the_muted_version_for_the_cut(world, clip, monkeypatch) -> None:  # noqa: F811
    root, _ = world
    monkeypatch.setattr(take_speech, "engines", lambda: [take_speech.Engine(
        "whisper", "module", lambda path: [{"start": 0.1, "end": 0.9, "text": "hey", "no_speech_prob": 0.01}])])
    _approve(root, clip)
    (root / "shots").mkdir(exist_ok=True)  # the fixture clip's tone is quiet (-36 dBFS): make it loud
    _ffmpeg("-i", str(clip), "-c:v", "copy", "-af", "volume=24dB", "-c:a", "aac", str(root / "shots/s01_t1.mp4"))
    out = shots.register_take(root, "s01", "shots/s01_t1.mp4", lane="F")
    assert out["speech_detected"] is True and out["speech"]["method"] == "whisper"
    take = _shot(root)["takes"][0]
    assert take["speech_detected"] is True and take["cut_path"] == "shots/s01_t1_nospeech.mp4"
    assert take["path"] == "shots/s01_t1.mp4" and take["cut_sha256"] == sha256_file(root / take["cut_path"])


def test_choose_take_sends_the_muted_copy_to_the_cut(tmp_path: Path, monkeypatch) -> None:
    from antigravity_studio import vault

    monkeypatch.setattr(take_speech, "engines", lambda: [take_speech.Engine(
        "whisper", "module", lambda path: [{"start": 0.1, "end": 0.9, "text": "hey", "no_speech_prob": 0.01}])])
    from tests.test_v02_movie import _build_project

    _build_project(tmp_path)
    shot = vault.load_manifest(tmp_path)["shots"][0]
    _video(tmp_path / "shots/raw_t1.mp4", audio=TONE, duration=2.2)
    audit = take_speech.audit_take(tmp_path, {"id": shot["id"], "speech_mode": "none"}, "shots/raw_t1.mp4")
    vault.record_take(tmp_path, shot["id"], {"id": "t1", "path": "shots/raw_t1.mp4", "lane": "F",
                                             "cut_path": audit["cut_path"], "cut_sha256": audit["cut_sha256"]})
    vault.choose_take(tmp_path, shot["id"], "t1")
    assert probe_media(tmp_path / shot["output_path"])["has_audio"] is False  # what the cut uses is the muted copy
    assert probe_media(tmp_path / "shots/raw_t1.mp4")["has_audio"] is True


# --------------------------------------------------------------------------- 3. music gate


def _movie(tmp_path: Path) -> Path:
    from tests.test_v02_movie import _build_project

    _build_project(tmp_path)
    return tmp_path


def _add_unregistered_stem(root: Path) -> None:
    """A music file the manifest names (with a source and licence) but nobody registered: no SHA-256 receipt."""
    from antigravity_studio import vault
    from tests.helpers import make_wav

    make_wav(root / "audio" / "extra_bed.wav", duration=2.0, freq=330)
    vault.update_manifest(root, lambda m: m["audio"]["music_stems"].append(
        {"id": "extra_bed", "path": "audio/extra_bed.wav", "source": "flow_music", "license": "mine"}))


def _gate(root: Path) -> dict[str, Any]:
    return next(g for g in manifest_router.verify_all(root, require_final_cut=False)["gates"]
                if g["gate_id"] == "gate_9_score_provenance")


def test_score_register_is_a_tool_with_the_right_cli_path() -> None:
    spec = next(s for s in load_all() if s.name == "studio_score_register")
    assert spec.cli == ("score", "register")


def test_register_records_source_license_and_sha256(tmp_path: Path) -> None:
    from antigravity_studio import score

    root = _movie(tmp_path)
    outside = tmp_path.parent / f"{tmp_path.name}_bed.wav"
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=3", str(outside))
    spec = next(s for s in load_all() if s.name == "studio_score_register")
    res = call_tool(spec, {"project_dir": str(root), "path": str(outside), "source": "licensed_stems",
                           "license": "https://example.com/license/42", "score_id": "main_theme"})
    assert res["ok"] is True and res["sha256"] == sha256_file(outside)
    assert res["path"] == "audio/music/main_theme.wav" and (root / res["path"]).is_file()
    stem = next(s for s in json.loads((root / "movie.manifest.json").read_text())["audio"]["music_stems"]
                if s["id"] == "main_theme")
    assert stem["source"] == "licensed_stems" and stem["license"] == "https://example.com/license/42"
    found = score.score_findings(root)
    assert found["status"] == "ok" and {e["id"] for e in found["entries"]} == {"rudra_theme", "main_theme"}


def test_register_refuses_empty_source_or_license(tmp_path: Path) -> None:
    from antigravity_studio import score
    from antigravity_studio.errors import StudioError

    root = _movie(tmp_path)
    with pytest.raises(StudioError):
        score.register_score(root, "audio/rudra_theme.wav", "", "x license")
    with pytest.raises(StudioError):
        score.register_score(root, "audio/rudra_theme.wav", "original", "  ")
    with pytest.raises(StudioError):
        score.register_score(root, "audio/missing.wav", "original", "mine")


def test_final_gate_fails_when_a_music_file_has_no_provenance(tmp_path: Path) -> None:
    from antigravity_studio import cuts, movie_mix

    root = _movie(tmp_path)
    _add_unregistered_stem(root)
    gate = _gate(root)
    assert gate["passed"] is False
    assert "provenance" in gate["summary"].lower() and "agstudio score register" in " ".join(gate["issues"])
    mixed = movie_mix.movie_mix(root)
    assert mixed["ok"] is False and "provenance" in mixed["error"].lower()
    final = cuts.make_final(root)
    assert final["ok"] is False and any(g["gate_id"] == "gate_9_score_provenance" and not g["passed"]
                                        for g in final["gates"])


def test_registered_music_passes_the_final_gate_and_a_changed_file_does_not(tmp_path: Path) -> None:
    from antigravity_studio import cuts, score

    root = _movie(tmp_path)
    done = score.register_score(root, "audio/rudra_theme.wav", "flow_music", "Original, made in Flow Music", "rudra_theme")
    assert _gate(root)["passed"] is True and "score: ok" in _gate(root)["summary"]
    final = cuts.make_final(root)
    assert final["ok"] is True and final["score"] == "ok", final
    (root / "audio/rudra_theme.wav").write_bytes((root / "audio/rudra_theme.wav").read_bytes() + b"\0" * 64)
    assert _gate(root)["passed"] is False and done["sha256"] != sha256_file(root / "audio/rudra_theme.wav")


def test_placeholder_beds_fail_the_final_gate(tmp_path: Path) -> None:
    from antigravity_studio import score

    root = _movie(tmp_path)
    bed = score.make_placeholder_bed(root, seconds=3.0, score_id="rudra_theme")
    assert bed["source"] == "placeholder" and (root / bed["path"]).is_file()
    gate = _gate(root)
    assert gate["passed"] is False and "placeholder" in " ".join(gate["issues"]).lower()
    # also when someone registers a real-looking file under a placeholder label
    score.register_score(root, "audio/rudra_theme.wav", "sine", "none", "rudra_theme")
    assert _gate(root)["passed"] is False


def test_a_film_with_no_music_passes_and_reports_score_none(tmp_path: Path) -> None:
    from antigravity_studio import cuts, vault

    root = _movie(tmp_path)
    vault.update_manifest(root, lambda m: m["audio"].update(music_stems=[]))
    gate = _gate(root)
    assert gate["passed"] is True and "score: none" in gate["summary"]
    final = cuts.make_final(root)
    assert final["ok"] is True and final["score"] == "none"


def test_faceless_projects_are_gated_by_score_receipts(tmp_path: Path) -> None:
    from antigravity_studio import faceless, score

    faceless.init_faceless(tmp_path, "T", [{"narration": "One"}], 3)
    assert score.score_findings(tmp_path)["status"] == "none"
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=330:duration=2", str(tmp_path / "audio" / "bed.wav"))
    score.register_score(tmp_path, "audio/bed.wav", "original", "mine", "bed")
    found = score.score_findings(tmp_path)
    assert found["status"] == "ok" and found["entries"][0]["source"] == "original"
    score.register_score(tmp_path, "audio/bed.wav", "placeholder", "none", "bed")
    assert score.score_findings(tmp_path)["status"] == "fail"


# --------------------------------------------------------------------------- 4. review page


def _page(root: Path) -> str:
    out = call_tool(next(s for s in load_all() if s.name == "studio_review_page"),
                    {"project_dir": str(root)})
    assert out["ok"], out
    return (root / "review/index.html").read_text(encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    from tests.production_helpers import make_project

    return make_project(tmp_path)


def test_page_starts_with_a_six_step_progress_bar_from_the_real_stage_state(project: Path) -> None:
    html = _page(project)
    steps = ["Cast &amp; world", "Scene breakdown", "Storyboard", "Shots", "Cut", "Export"]
    positions = [html.index(label) for label in steps]
    assert positions == sorted(positions) and html.count('class="step ') == 6
    ids = [html.index(f'id="{name}"') for name in ("pipeline", "assets", "shots", "conversation")]
    assert ids == sorted(ids)  # progress first, then assets, then shots, the conversation last
    assert html.count('class="step current"') == 1 and 'class="step pending"' in html
    data = json.loads((project / "movie.manifest.json").read_text())
    data["stage_graph"] = {n: {"state": "approved", "updated_at": "2026-12-04T10:00:00Z",
                               "depends_on": list(stage_graph.DEPENDS_ON[n])}
                           for n in ("story", "beat_sheet", "cast", "bible")}
    (project / "movie.manifest.json").write_text(json.dumps(data))
    html = _page(project)
    assert 'class="step done"><span class="n">1</span> Cast &amp; world' in html
    assert 'class="step done"><span class="n">2</span> Scene breakdown' in html
    assert 'class="step current"><span class="n">3</span> Storyboard' in html


def test_page_shows_cast_products_locations_and_style_plates_with_badges(project: Path) -> None:
    from tests.production_helpers import save_png

    data = json.loads((project / "movie.manifest.json").read_text())
    data["asset_vault"]["characters"][0].update(approved=True, views={
        "front": "cast/rudra_front.png", "profile": "cast/rudra_profile.png"})
    save_png(project / "cast/rudra_profile.png", (10, 200, 10))
    data["asset_vault"]["locations"][0]["approved"] = False
    data["asset_vault"]["style_bible"]["approved"] = True
    (project / "movie.manifest.json").write_text(json.dumps(data))
    html = _page(project)
    section = html[html.index("Cast, products, locations and style"):]
    assert "RUDRA" in section and "front" in section and "profile" in section
    assert section.count("data:image/jpeg;base64,") >= 4  # two cast plates, a location plate, a style plate
    assert 'class="badge approved"' in section and 'class="badge pending"' in section
    assert "http://" not in html and "https://" not in html and "<script" not in html and "<link" not in html


def test_page_shows_the_contact_strip_and_speech_note_for_a_take(project: Path) -> None:
    from tests.production_helpers import save_png

    save_png(project / "evidence/shots/s01/t1_strip.jpg", (90, 90, 90), (640, 90))
    data = json.loads((project / "movie.manifest.json").read_text())
    frames_ = [{"t_sec": 0.5, "verdict": "PASS", "findings": {}}, {"t_sec": 1.9, "verdict": "FAIL", "findings": {}}]
    data["shots"][0]["takes"] = [{
        "id": "t1", "path": "shots/s01_t1.mp4", "lane": "F", "model": "manual", "chosen": False,
        "evidence_strip": "evidence/shots/s01/t1_strip.jpg", "speech_detected": True,
        "speech": {"method": "heuristic", "segments": [{"start": 0.0, "end": 2.0}]},
        "gates": {"verdict": "FAIL", "frame_findings": {"verdict": "FAIL", "visual_judge": "ran",
                                                        "worst_t_sec": 1.9, "frames": frames_}}}]
    (project / "movie.manifest.json").write_text(json.dumps(data))
    html = _page(project)
    shot_part = html[html.index('id="shot-s01"'):]
    assert 'alt="Contact strip for s01 t1"' in shot_part and "speech" in shot_part.lower()
    assert "1.9 s" in shot_part  # the worst moment is named


def test_conversation_is_rendered_newest_last_with_images_and_everything_escaped(project: Path) -> None:
    from tests.production_helpers import save_png

    save_png(project / "keyframes/a.png", (0, 0, 255))
    lines = [
        {"ts": "2026-12-04T10:00:00Z", "role": "studio", "stage": "cast", "text": "Here is <b>Rudra</b>",
         "files": ["keyframes/a.png", "../outside.png", "notes/missing.png"]},
        "this is not json",
        {"ts": "2026-12-04T10:05:00Z", "role": "person", "stage": "cast", "text": "<script>alert(1)</script> approved"},
        {"ts": "2026-12-04T10:06:00Z", "role": "robot", "stage": "x", "text": "odd role"},
    ]
    (project / "review").mkdir(exist_ok=True)
    (project / "review/conversation.jsonl").write_text(
        "\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    html = _page(project)
    convo = html[html.index("Conversation"):]
    assert convo.index("Here is") < convo.index("approved") < convo.index("odd role")
    assert "&lt;b&gt;Rudra&lt;/b&gt;" in convo and "&lt;script&gt;" in convo and "<script>" not in html
    assert convo.count("data:image/jpeg;base64,") == 1 and "outside.png" in convo  # unsafe path named, not loaded
    assert 'class="msg studio"' in convo and 'class="msg person"' in convo and "1 line" in convo


def test_page_without_a_conversation_file_says_so(project: Path) -> None:
    assert "No conversation yet" in _page(project)
