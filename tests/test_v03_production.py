"""Storyboard (chained keyframes + Gate 2A), shots (takes, reshoot, bridge) and the registry tools."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image

from antigravity_studio import (
    frames,
    google_media,
    identity,
    identity_gate,
    lanes,
    production_common,
    production_tools,
    shots,
    storyboard,
)
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.tool_registry import call_tool, registered_tools
from tests.helpers import make_rich_motion_clip
from tests.production_helpers import (
    ANCHOR_SIZE,
    FakeFaceBackend,
    FakeGoogle,
    anchor_matching_backend,
    install_face,
    install_vault,
    isolate_google,
    make_project,
    save_png,
)


def _read(root: Path) -> dict:
    return json.loads((root / "movie.manifest.json").read_text())


def _shot(root: Path, sid: str) -> dict:
    return next(s for s in _read(root)["shots"] if s["id"] == sid)


def _code(exc: pytest.ExceptionInfo[StudioError]) -> str:
    return exc.value.failure.code


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("clip") / "c.mp4"
    make_rich_motion_clip(path, duration=2.0, width=160, height=90)
    return path


@pytest.fixture
def world(monkeypatch, tmp_path, clip) -> Iterator[tuple[Path, FakeGoogle]]:
    fake = FakeGoogle(clip.read_bytes()).start()
    isolate_google(monkeypatch, tmp_path, fake)
    install_vault(monkeypatch)
    install_face(monkeypatch, anchor_matching_backend())
    yield make_project(tmp_path), fake
    fake.stop()


def _approve(root: Path, clip: Path, sid: str = "s01") -> str:
    """Give a shot an approved keyframe that looks like the fake clip's first frame."""
    from antigravity_studio import vault

    rel = f"keyframes/{sid}_start.png"
    (root / "keyframes").mkdir(exist_ok=True)
    frames.frame_at(clip, 0.05).save(root / rel)
    vault.record_keyframe(root, sid, "start", rel, "approved")
    return rel


# --------------------------------------------------------------------------- storyboard: lane K


def test_keyframes_lane_k_chains_candidates_and_records_best(world):
    root, fake = world
    result = storyboard.generate_keyframes(root, candidates=2, lane="K")
    assert result["ok"] and result["lane"] == "K" and result["model"] == lanes.DEFAULT_IMAGE_MODEL
    assert [s["shot_id"] for s in result["shots"]] == ["s01", "s02"]
    assert result["shots"][0]["chained_from"] is None
    assert result["shots"][1]["chained_from"] == "keyframes/s01_cand1.png"
    assert result["shots"][0]["usd"] == round(2 * 0.0336, 6)
    images = [r for r in fake.requests if r["kind"] == "image"]
    assert len(images) == 4
    first, chained = images[0]["body"]["input"], images[2]["body"]["input"]
    assert [p["type"] for p in first] == ["image", "image", "text"]  # cast + location; style dropped
    assert [p["type"] for p in chained] == ["image", "image", "image", "text"]  # + previous keyframe
    assert "RUDRA: tall, grey beard." in first[-1]["text"] and "Avoid:" in first[-1]["text"]
    assert "opening picture" in chained[-1]["text"] and "opening picture" not in first[-1]["text"]
    shot = _shot(root, "s01")
    assert shot["keyframe"]["start"] == "keyframes/s01_cand1.png" and shot["keyframe"]["status"] == "candidate"
    assert (root / "evidence/keyframes/s01/s01_cand1_report.json").is_file()
    assert (root / "evidence/keyframes/s01/s01_cand2_grid.png").is_file()


def test_keyframes_prompt_lint_failure_spends_nothing(world):
    root, fake = world
    data = _read(root)
    data["shots"][1]["prompt"] = "Same as before but wider."
    (root / "movie.manifest.json").write_text(json.dumps(data))
    with pytest.raises(StudioError) as exc:
        storyboard.generate_keyframes(root, lane="K")
    assert _code(exc) == "prompt_lint_failed" and exc.value.failure.error_class is ErrorClass.FIX_INPUT
    assert fake.requests == [] and not (root / "keyframes").exists()


def test_keyframes_forbidden_term_blocks_before_spend(world):
    root, fake = world
    data = _read(root)
    data["shots"][0]["prompt"] = "Real Person stands on the dam."
    (root / "movie.manifest.json").write_text(json.dumps(data))
    with pytest.raises(StudioError):
        storyboard.generate_keyframes(root, shot_ids=["s01"], lane="K")
    assert fake.requests == []


def test_keyframes_failure_stops_the_chain_and_reports_the_error(world):
    root, fake = world
    from tests.production_helpers import error_body

    fake.queue["image"].append((400, error_body("INVALID_ARGUMENT", "blockReason: SAFETY")))
    result = storyboard.generate_keyframes(root, lane="K", candidates=1)
    assert result["ok"] is False and len(result["shots"]) == 1
    assert result["shots"][0]["error_class"] == "POLICY"


def test_keyframes_argument_checks(world):
    root, _ = world
    for bad in (0, 9):
        with pytest.raises(StudioError) as exc:
            storyboard.generate_keyframes(root, candidates=bad)
        assert _code(exc) == "bad_candidates"
    with pytest.raises(StudioError) as exc:
        storyboard.generate_keyframes(root, shot_ids=["nope"])
    assert _code(exc) == "unknown_shot"
    with pytest.raises(StudioError) as exc:
        storyboard.generate_keyframes(root, lane="Z")
    assert _code(exc) == "bad_lane"


def test_keyframes_best_candidate_wins_by_gate_score(world, monkeypatch):
    root, _ = world
    real = google_media.judge_dimension
    calls = {"n": 0}

    def judge(**kwargs):
        calls["n"] += 1
        status = "FAIL" if calls["n"] <= 3 else "PASS"  # candidate 1 fails, candidate 2 passes
        return {"dimension": kwargs["dimension"], "status": status, "score": None, "reason": "x",
                "evidence": {}}

    monkeypatch.setattr(google_media, "judge_dimension", judge)
    storyboard.generate_keyframes(root, shot_ids=["s01"], candidates=2, lane="K")
    assert _shot(root, "s01")["keyframe"]["start"] == "keyframes/s01_cand2.png"
    assert real is not judge


# --------------------------------------------------------------------------- storyboard: hand-off


def test_keyframes_handoff_lane_writes_entry_and_register_brings_it_back(world):
    root, fake = world
    result = storyboard.generate_keyframes(root, lane="H")
    assert result["lane"] == "H" and fake.requests == []
    assert [s["status"] for s in result["shots"]] == ["waiting_for_intake"] * 2
    text = (root / "handoff/keyframes.md").read_text()
    assert text.count("<!-- entry:s01 -->") == 1 and text.count("<!-- entry:s02 -->") == 1
    assert "keyframes/s01_cand1.png" in text and "Avoid:" in text
    assert production_common.shot_state(root, "s01")["keyframe_status"] == "waiting_for_intake"
    storyboard.generate_keyframes(root, shot_ids=["s01"], lane="F")  # re-run replaces, never duplicates
    again = (root / "handoff/keyframes.md").read_text()
    assert again.count("<!-- entry:s01 -->") == 1 and "<!-- entry:s02 -->" in again
    assert "Google Flow" in again
    save_png(root / "keyframes/s01_cand1.png", (1, 2, 3), (160, 90))
    done = storyboard.register_keyframe(root, "s01", "keyframes/s01_cand1.png")
    assert done["ok"] and _shot(root, "s01")["keyframe"]["status"] == "candidate"


def test_register_keyframe_rejects_missing_and_non_images(world):
    root, _ = world
    with pytest.raises(StudioError) as exc:
        storyboard.register_keyframe(root, "s01", "keyframes/none.png")
    assert _code(exc) == "keyframe_missing"
    (root / "keyframes").mkdir()
    (root / "keyframes/bad.png").write_bytes(b"nope")
    with pytest.raises(StudioError) as exc:
        storyboard.register_keyframe(root, "s01", "keyframes/bad.png")
    assert _code(exc) == "keyframe_unreadable"
    with pytest.raises(StudioError) as exc:
        storyboard.register_keyframe(root, "s01", "../escape.png")
    assert _code(exc) == "unsafe_path"


# --------------------------------------------------------------------------- Gate 2A


def _register(root: Path, color=(10, 120, 200), sid: str = "s01") -> None:
    save_png(root / f"keyframes/{sid}_cand1.png", color, (160, 90))
    storyboard.register_keyframe(root, sid, f"keyframes/{sid}_cand1.png")


def test_gate_2a_pass_writes_evidence_and_all_five_dimensions(world):
    root, fake = world
    _register(root)
    report = storyboard.check_keyframe(root, "s01")
    assert report["status"] == "PASS" and report["passed"]
    assert [j["dimension"] for j in report["judgements"]] == ["face", "wardrobe", "product", "location", "style"]
    by = {j["dimension"]: j for j in report["judgements"]}
    assert by["product"]["evidence"].get("not_applicable") is True
    assert fake.count("text") == 3  # wardrobe, location, style
    assert (root / report["evidence_grid"]).is_file() and (root / report["report"]).is_file()


def test_gate_2a_face_mismatch_fails(world, monkeypatch):
    root, _ = world
    install_face(monkeypatch, anchor_matching_backend(frames_match=False))
    _register(root)
    report = storyboard.check_keyframe(root, "s01")
    assert report["status"] == "FAIL" and "face" in report["combined"]["failed"]


def test_gate_2a_never_passes_on_unscorable(world, monkeypatch):
    root, fake = world
    fake.text_reply = "cannot tell"
    _register(root)
    report = storyboard.check_keyframe(root, "s01")
    assert report["status"] == "NEEDS_HUMAN" and report["passed"] is False
    assert set(report["combined"]["unscorable"]) == {"wardrobe", "location", "style"}


def test_gate_2a_uncalibrated_face_is_unscorable_and_models_missing_too(world, monkeypatch):
    root, _ = world
    data = _read(root)
    data["identity"] = {"calibration": None}
    (root / "movie.manifest.json").write_text(json.dumps(data))
    _register(root)
    assert storyboard.check_keyframe(root, "s01")["combined"]["unscorable"].count("face") == 1
    monkeypatch.setattr(identity_gate, "make_identity",
                        lambda: identity.FaceIdentity(yunet_path=None, sface_path=None))
    face = next(j for j in storyboard.check_keyframe(root, "s01")["judgements"] if j["dimension"] == "face")
    assert face["status"] == "UNSCORABLE"


def test_gate_2a_product_watch_box_tier1(monkeypatch, tmp_path, clip):
    fake = FakeGoogle(clip.read_bytes()).start()
    isolate_google(monkeypatch, tmp_path, fake)
    install_vault(monkeypatch)
    install_face(monkeypatch, anchor_matching_backend())
    root = make_project(tmp_path, with_product=True)
    try:
        _register(root, (20, 200, 200))  # same colour as the product plate
        good = storyboard.check_keyframe(root, "s01")
        prod = next(j for j in good["judgements"] if j["dimension"] == "product")
        assert prod["status"] == "PASS" and prod["evidence"]["source"] == "vlm"
        _register(root, (200, 20, 20))  # wrong colour inside the watch box
        bad = storyboard.check_keyframe(root, "s01")
        prod = next(j for j in bad["judgements"] if j["dimension"] == "product")
        assert prod["status"] == "FAIL" and "watch_box" in prod["evidence"] and bad["status"] == "FAIL"
    finally:
        fake.stop()


def test_gate_2a_input_errors(world):
    root, _ = world
    with pytest.raises(StudioError) as exc:
        storyboard.check_keyframe(root, "s01")
    assert _code(exc) == "no_keyframe"
    from antigravity_studio import keyframe_gate, vault

    vault.record_keyframe(root, "s01", "start", "keyframes/ghost.png", "candidate")
    with pytest.raises(StudioError) as exc:
        storyboard.check_keyframe(root, "s01")
    assert _code(exc) == "keyframe_missing"
    (root / "keyframes").mkdir()
    (root / "keyframes/ghost.png").write_bytes(b"junk")
    with pytest.raises(StudioError) as exc:
        keyframe_gate.evaluate_keyframe(root, _read(root), _shot(root, "s01"), "keyframes/ghost.png")
    assert _code(exc) == "keyframe_unreadable"


# --------------------------------------------------------------------------- approval


def _refused(root, shot_ids=None) -> str:
    """Live E2E fix: approving nothing because shots were refused is an error that names each reason."""
    with pytest.raises(StudioError) as exc:
        storyboard.approve_storyboard(root, shot_ids)
    assert _code(exc) == "nothing_approved"
    return exc.value.failure.message


def test_approve_requires_a_fresh_gate_pass(world):
    root, _ = world
    _register(root)
    _register(root, sid="s02")
    why = _refused(root)
    assert "s01: Gate 2A has not been run" in why and "s02: Gate 2A has not been run" in why
    storyboard.check_keyframe(root, "s01")
    out = storyboard.approve_storyboard(root, ["s01"], note="ok")
    assert out["approved"] == ["s01"] and _shot(root, "s01")["keyframe"]["status"] == "approved"
    assert production_common.shot_state(root, "s01")["keyframe_status"] == "approved"
    assert "s02" in _refused(root) and "s01" not in _refused(root)  # approved shots are left alone


def test_approve_refuses_stale_failed_and_missing(world, monkeypatch):
    root, _ = world
    _register(root)
    storyboard.check_keyframe(root, "s01")
    save_png(root / "keyframes/s01_cand1.png", (9, 9, 9), (160, 90))  # changed after the gate ran
    assert "changed after Gate 2A" in _refused(root, ["s01"])
    install_face(monkeypatch, anchor_matching_backend(frames_match=False))
    storyboard.check_keyframe(root, "s01")
    assert "Gate 2A says FAIL" in _refused(root, ["s01"])
    (root / "keyframes/s01_cand1.png").unlink()
    assert "keyframe file is missing" in _refused(root, ["s01"])
    assert storyboard.approve_storyboard(root, ["s02"])["needs_attention"] == []  # no keyframe: just skipped


def test_approve_human_override_needs_note_and_shot_ids(world):
    root, _ = world
    _register(root)
    for kwargs, code in (({"shot_ids": ["s01"], "note": " "}, "override_needs_note"),
                         ({"shot_ids": None, "note": "looks right"}, "override_needs_shots")):
        with pytest.raises(StudioError) as exc:
            storyboard.approve_storyboard(root, override_human=True, **kwargs)
        assert _code(exc) == code
    out = storyboard.approve_storyboard(root, ["s01"], note="I checked the face myself", override_human=True)
    assert out["approved"] == ["s01"]
    assert production_common.shot_state(root, "s01")["human_override"]["note"] == "I checked the face myself"


def test_corrupt_saved_report_is_treated_as_not_run(world):
    root, _ = world
    _register(root)
    storyboard.check_keyframe(root, "s01")
    report = root / "evidence/keyframes/s01/s01_cand1_report.json"
    report.write_text("{not json")
    assert "Gate 2A has not been run" in _refused(root, ["s01"])
    report.write_text("[1]")
    assert _refused(root, ["s01"])


# --------------------------------------------------------------------------- shots


def test_no_video_without_an_approved_keyframe_on_any_lane(world):
    root, fake = world
    _register(root)  # a candidate, not approved
    for lane in ("K", "H", None):
        with pytest.raises(StudioError) as exc:
            shots.generate_shot(root, "s01", lane=lane)
        assert _code(exc) == "keyframe_not_approved"
    assert fake.count("video") == 0


def test_generate_shot_lane_k_draft_records_and_chooses_a_passing_take(world, clip):
    root, fake = world
    _approve(root, clip)
    result = shots.generate_shot(root, "s01", lane="K")
    assert result["ok"] and result["resolution"] == "360p" and result["usd"] == round(6 * 0.023, 6)
    assert result["verdict"] == "PASS" and result["chosen"] is True
    body = next(r for r in fake.requests if r["kind"] == "video")["body"]
    assert body["response_format"]["resolution"] == "360p" and body["response_format"]["duration"] == "6s"
    assert [p["type"] for p in body["input"]] == ["image", "image", "image", "text"]  # start + cast + place
    take = _shot(root, "s01")["takes"][0]
    assert take["id"] == "t1" and take["path"] == "shots/s01_t1.mp4" and take["chosen"] is True
    assert len(take["sha256"]) == 64 and take["lane"] == "K"
    assert {"start_frame_adherence", "watermark_corner_check", "face_identity"} <= set(take["gates"])
    assert (root / take["gates"]["evidence_grid"]).is_file()
    final = shots.generate_shot(root, "s01", lane="K", draft=False)
    assert final["resolution"] == "720p" and final["take_id"] == "t2" and final["chosen"] is False


def test_generate_shot_end_frame_runs_the_endpoint_gate(world, clip):
    root, fake = world
    _approve(root, clip)
    from antigravity_studio import vault

    frames.frame_at(clip, 1.5).save(root / "keyframes/s01_end.png")
    vault.record_keyframe(root, "s01", "end", "keyframes/s01_end.png", "approved")
    data = _read(root)
    data["shots"][0]["duration_sec"] = 14.0
    (root / "movie.manifest.json").write_text(json.dumps(data))
    result = shots.generate_shot(root, "s01", lane="K")
    assert "endpoint_distance" in result["gates"]
    assert next(r for r in fake.requests if r["kind"] == "video")["body"]["response_format"]["duration"] == "10s"


def test_generate_shot_needs_confirmation_returns_without_spending(world, clip, monkeypatch):
    root, fake = world
    _approve(root, clip)
    decision = lanes.RouteDecision("video", "K", lanes.DEFAULT_VIDEO_MODEL, "fell over", False, True, True)
    monkeypatch.setattr(shots, "decide_route", lambda *a, **k: decision)
    out = shots.generate_shot(root, "s01")
    assert out == {"ok": False, "needs_confirmation": True, "lane": "K", "usd": round(6 * 0.023, 6),
                   "reason": "fell over"}
    assert fake.requests == []


def test_generate_shot_c2_composed_keyframe_sends_no_extra_refs(world, clip, monkeypatch):
    root, fake = world
    _approve(root, clip)
    decision = lanes.RouteDecision("video", "K", lanes.DEFAULT_VIDEO_MODEL, "c2", True, False, True)
    monkeypatch.setattr(shots, "decide_route", lambda *a, **k: decision)
    out = shots.generate_shot(root, "s01")
    assert out["composed_keyframe_first"] is True
    body = next(r for r in fake.requests if r["kind"] == "video")["body"]
    assert [p["type"] for p in body["input"]] == ["image", "text"]


def test_generate_shot_hand_off_then_register_take(world, clip):
    root, fake = world
    _approve(root, clip)
    out = shots.generate_shot(root, "s01", lane="H")
    assert out["status"] == "waiting_for_intake" and out["target"] == "shots/s01_t1.mp4"
    text = (root / "handoff/shots.md").read_text()
    assert "keyframes/s01_start.png" in text and "Avoid:" in text and "<!-- entry:s01 -->" in text
    assert fake.requests == []
    shots.generate_shot(root, "s01", lane="F")
    assert "Google Flow" in (root / "handoff/shots.md").read_text()
    with pytest.raises(StudioError) as exc:
        shots.register_take(root, "s01", "shots/s01_t1.mp4")
    assert _code(exc) == "take_missing"
    (root / "shots").mkdir(exist_ok=True)
    (root / "shots/s01_t1.mp4").write_bytes(clip.read_bytes())
    done = shots.register_take(root, "s01", "shots/s01_t1.mp4", lane="F")
    assert done["ok"] and done["verdict"] == "PASS" and _shot(root, "s01")["takes"][0]["model"] == "manual"


def test_failed_take_is_kept_not_chosen_and_needs_a_human_override(world, clip, monkeypatch):
    root, _ = world
    _approve(root, clip)
    install_face(monkeypatch, anchor_matching_backend(frames_match=False))
    out = shots.generate_shot(root, "s01", lane="K")
    assert out["verdict"] == "FAIL" and out["chosen"] is False
    take = _shot(root, "s01")["takes"][0]
    assert take["chosen"] is False and take["gates"]["verdict"] == "FAIL"
    with pytest.raises(StudioError) as exc:
        shots.choose_take(root, "s01", "t1")
    assert _code(exc) == "take_failed_gates"
    chosen = shots.choose_take(root, "s01", "t1", override_human=True, note="face is fine in motion")
    assert chosen["ok"] and _shot(root, "s01")["takes"][0]["chosen"] is True
    with pytest.raises(StudioError) as exc:
        shots.choose_take(root, "s01", "t9")
    assert _code(exc) == "unknown_take"


def test_unscorable_face_makes_take_needs_human_not_pass(world, clip):
    root, _ = world
    data = _read(root)
    data["identity"] = {"calibration": None}
    (root / "movie.manifest.json").write_text(json.dumps(data))
    _approve(root, clip)
    out = shots.generate_shot(root, "s01", lane="K")
    assert out["verdict"] == "NEEDS_HUMAN" and out["chosen"] is False


def test_undecodable_clip_is_a_failed_take(world, clip):
    root, fake = world
    _approve(root, clip)
    fake.video_bytes = b"this is not a video"
    out = shots.generate_shot(root, "s01", lane="K")
    assert out["verdict"] == "FAIL" and "decode" in out["gates"] and out["evidence_grid"] is None


def test_reshoot_gives_two_automatic_retries_then_needs_human(world, clip, monkeypatch):
    root, fake = world
    _approve(root, clip)
    install_face(monkeypatch, anchor_matching_backend(frames_match=False))
    shots.generate_shot(root, "s01", lane="K")
    with pytest.raises(StudioError) as exc:
        shots.reshoot(root, "s01", "  ")
    assert _code(exc) == "reshoot_needs_reason"
    first = shots.reshoot(root, "s01", "wrong jacket", lane="K")
    second = shots.reshoot(root, "s01", "still wrong", lane="K")
    assert first["reshoots_used"] == 1 and second["reshoots_used"] == 2
    prompts = [r["body"]["input"][-1]["text"] for r in fake.requests if r["kind"] == "video"]
    assert "Fix from the last attempt: wrong jacket" in prompts[1]
    before = fake.count("video")
    third = shots.reshoot(root, "s01", "again", lane="K")
    assert third["ok"] is False and third["status"] == "needs_human" and fake.count("video") == before
    assert production_common.shot_state(root, "s01")["video_status"] == "needs_human"


def test_reshoot_that_passes_resets_the_counter(world, clip, monkeypatch):
    root, _ = world
    _approve(root, clip)
    install_face(monkeypatch, anchor_matching_backend(frames_match=False))
    shots.generate_shot(root, "s01", lane="K")
    install_face(monkeypatch, anchor_matching_backend())
    out = shots.reshoot(root, "s01", "fixed the face", lane="K")
    assert out["chosen"] is True and out["reshoots_used"] == 0


def test_chained_shot_starts_from_the_bridged_last_frame(world, clip):
    root, _ = world
    data = _read(root)
    data["shots"][1]["chain_from_shot"] = "s01"
    (root / "movie.manifest.json").write_text(json.dumps(data))
    _approve(root, clip, "s01")
    _approve(root, clip, "s02")
    with pytest.raises(StudioError) as exc:
        shots.generate_shot(root, "s02", lane="K")  # s01 has no chosen take yet
    assert _code(exc) == "no_chosen_take"
    shots.generate_shot(root, "s01", lane="K")
    out = shots.generate_shot(root, "s02", lane="K")
    assert out["ok"] and "seam_continuity" in out["gates"]
    receipt = json.loads((root / "receipts/frame_bridge/s01_last.json").read_text())
    assert receipt["frame"] == "keyframes/s01_last.png" and len(receipt["frame_sha256"]) == 64
    assert (root / "keyframes/s01_last.png").is_file()


def test_bridge_errors_and_output(world, clip):
    root, _ = world
    with pytest.raises(StudioError) as exc:
        shots.bridge(root, "s01")
    assert _code(exc) == "no_chosen_take"
    _approve(root, clip)
    shots.generate_shot(root, "s01", lane="K")
    done = shots.bridge(root, "s01")
    assert done["ok"] and done["path"] == "keyframes/s01_last.png" and done["t_sec"] > 0
    with Image.open(root / done["path"]) as img:
        assert img.size == (160, 90)
    (root / "shots/s01_t1.mp4").write_bytes(b"corrupt")
    with pytest.raises(StudioError) as exc:
        shots.bridge(root, "s01")
    assert _code(exc) == "bridge_failed"
    (root / "shots/s01_t1.mp4").unlink()
    with pytest.raises(StudioError) as exc:
        shots.bridge(root, "s01")
    assert _code(exc) == "take_missing"


def test_next_take_skips_existing_files(world, clip):
    root, _ = world
    _approve(root, clip)
    (root / "shots").mkdir(exist_ok=True)
    (root / "shots/s01_t1.mp4").write_bytes(b"x")
    assert shots._next_take(root, _shot(root, "s01")) == ("t2", "shots/s01_t2.mp4")


# --------------------------------------------------------------------------- production_common


def test_common_manifest_and_prompt_errors(tmp_path):
    with pytest.raises(StudioError) as exc:
        production_common.load_manifest(tmp_path)
    assert _code(exc) == "no_manifest"
    (tmp_path / "faceless.manifest.json").write_text("{bad")
    with pytest.raises(StudioError) as exc:
        production_common.load_manifest(tmp_path)
    assert _code(exc) == "bad_manifest"
    (tmp_path / "faceless.manifest.json").write_text('{"shots": "x"}')
    with pytest.raises(StudioError) as exc:
        production_common.load_manifest(tmp_path)
    assert _code(exc) == "bad_manifest"
    with pytest.raises(StudioError) as exc:
        production_common.shot_prompt({"id": "s1"}, "video")
    assert _code(exc) == "no_shot_prompt"
    assert production_common.shot_prompt({"keyframe_prompt": " K ", "prompt": "P"}, "keyframe") == "K"
    assert production_common.avoid_line({"avoid": ["fog"]}).startswith("Avoid: fog, ")
    assert production_common.avoid_line({"avoid": "rain"}).startswith("Avoid: rain, ")
    assert production_common.shot_cast({"cast_refs": ["a"]}) == ["a"]


def test_common_state_survives_damage_and_handoff_keeps_other_entries(tmp_path):
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio/production.json").write_text("{broken")
    assert production_common.load_state(tmp_path) == {"shots": {}}
    production_common.update_shot_state(tmp_path, "s1", a=1)
    production_common.update_shot_state(tmp_path, "s1", b=2)
    assert production_common.shot_state(tmp_path, "s1")["a"] == 1 and production_common.shot_state(
        tmp_path, "s1")["b"] == 2
    production_common.write_handoff_entry(tmp_path, "x.md", "T", "s1", "one")
    production_common.write_handoff_entry(tmp_path, "x.md", "T", "s10", "ten")
    production_common.write_handoff_entry(tmp_path, "x.md", "T", "s1", "uno")
    text = (tmp_path / "handoff/x.md").read_text()
    assert "uno" in text and "one" not in text and "ten" in text and text.startswith("# T")


# --------------------------------------------------------------------------- identity gate + tools


def _call(name: str, **kwargs):
    spec = next(s for s in registered_tools() if s.name == name)
    return call_tool(spec, kwargs)


def test_tools_are_registered_with_the_exact_names_and_cli_paths():
    production_tools.studio_lint_prompts  # noqa: B018 - import side effect registers the tools
    names = {s.name: s.cli for s in registered_tools()}
    expected = {
        "studio_storyboard_generate": ("storyboard", "generate"), "studio_check_keyframes": ("keyframes",),
        "studio_storyboard_approve": ("storyboard", "approve"), "studio_shot_generate": ("shot", "generate"),
        "studio_shot_reshoot": ("shot", "reshoot"), "studio_take_choose": ("take", "choose"),
        "studio_extract_last_frame": ("bridge",), "studio_identity_check": ("identity", "check"),
        "studio_identity_calibrate": ("identity", "calibrate"), "studio_lint_prompts": ("lint",),
    }
    assert {k: names[k] for k in expected} == expected


def test_tool_flow_end_to_end(world, clip):
    root, _ = world
    pd = str(root)
    gen = _call("studio_storyboard_generate", project_dir=pd, lane="K", candidates=1)
    assert gen["ok"] and len(gen["shots"]) == 2
    checked = _call("studio_check_keyframes", project_dir=pd)
    assert checked["ok"] and checked["checked"] == 2 and checked["all_pass"]
    approved = _call("studio_storyboard_approve", project_dir=pd)
    assert approved["approved"] == ["s01", "s02"]
    # the generated keyframes are blue stills; make s01's look like the clip so the adherence gate passes
    frames.frame_at(clip, 0.05).save(root / "keyframes/s01_cand1.png")
    shot = _call("studio_shot_generate", project_dir=pd, shot_id="s01", lane="K")
    assert shot["ok"] and shot["take_id"] == "t1"
    bad = _call("studio_shot_reshoot", project_dir=pd, shot_id="s01", reason="  ")
    assert bad["ok"] is False and bad["code"] == "reshoot_needs_reason"
    assert _call("studio_take_choose", project_dir=pd, shot_id="s01", take_id="t1")["ok"]
    assert _call("studio_extract_last_frame", project_dir=pd, shot_id="s01")["path"] == "keyframes/s01_last.png"
    reg = _call("studio_keyframe_register", project_dir=pd, shot_id="s02", path="keyframes/s02_cand1.png")
    assert reg["ok"]
    (root / "shots/s02_manual.mp4").write_bytes(clip.read_bytes())
    blocked = _call("studio_take_register", project_dir=pd, shot_id="s02", path="shots/s02_manual.mp4")
    assert blocked["code"] == "keyframe_not_approved"  # a re-registered keyframe must be approved again
    assert _call("studio_storyboard_approve", project_dir=pd, shot_ids=["s02"], note="checked by eye",
                 override_human=True)["approved"] == ["s02"]
    take = _call("studio_take_register", project_dir=pd, shot_id="s02", path="shots/s02_manual.mp4")
    assert take["ok"] and take["take_id"] == "t1"
    lint = _call("studio_lint_prompts", project_dir=pd)
    assert lint["ok"] and lint["checked"] == 4 and lint["all_ok"]


def test_lint_tool_reports_problems(world):
    root, _ = world
    data = _read(root)
    data["shots"][0]["prompt"] = "Real Person as before"
    (root / "movie.manifest.json").write_text(json.dumps(data))
    out = _call("studio_lint_prompts", project_dir=str(root))
    assert out["all_ok"] is False
    assert any("forbidden term" in e for row in out["prompts"] for e in row["errors"])


def test_identity_check_image_video_and_errors(world, clip, tmp_path):
    root, _ = world
    img = save_png(tmp_path / "face.png", (5, 5, 5), (200, 200))
    ok = _call("studio_identity_check", project_dir=str(root), path=str(img), expected=["rudra"])
    assert ok["ok"] and ok["status"] == "PASS" and ok["frames"] == 1
    vid = _call("studio_identity_check", project_dir=str(root), path=str(clip), expected=["rudra"])
    assert vid["status"] == "PASS" and vid["frames"] >= 2
    rel = _call("studio_identity_check", project_dir=str(root), path="cast/rudra_front.png", expected=["rudra"])
    assert rel["status"] == "PASS"
    none = _call("studio_identity_check", project_dir=str(root), path=str(img), expected=[])
    assert none["status"] == "PASS" and none["detail"]["not_applicable"]
    assert _call("studio_identity_check", project_dir=str(root), path=str(tmp_path / "x.png"),
                 expected=["rudra"])["code"] == "file_not_found"
    txt = tmp_path / "a.txt"
    txt.write_text("hi")
    assert _call("studio_identity_check", project_dir=str(root), path=str(txt),
                 expected=["rudra"])["code"] == "unsupported_file"


def test_identity_gate_fail_closed_paths(world, monkeypatch):
    root, _ = world
    manifest = _read(root)
    img = Image.new("RGB", (100, 100))
    assert identity_gate.judge_images(root, manifest, ["rudra"], []).status == "UNSCORABLE"

    class Boom(FakeFaceBackend):
        def embed(self, image):
            raise RuntimeError("detector crashed")

    install_face(monkeypatch, Boom(lambda i: (1.0, 0, 0, 0)))
    assert identity_gate.judge_images(root, manifest, ["rudra"], [img]).status == "UNSCORABLE"

    class Gone(FakeFaceBackend):
        def embed(self, image):
            raise identity.IdentityUnavailable("models vanished")

    install_face(monkeypatch, Gone(lambda i: (1.0, 0, 0, 0)))
    judged = identity_gate.judge_images(root, manifest, ["rudra"], [img])
    assert judged.status == "UNSCORABLE" and "vanished" in judged.reason
    assert identity_gate.load_calibration({"identity": {"calibration": {"tau": "x"}}}) is None
    assert identity_gate.load_calibration({}) is None


def _pixel_backend() -> FakeFaceBackend:
    return FakeFaceBackend(lambda img: (*img.convert("RGB").getpixel((0, 0)), 1.0))


def _calibration_folders(tmp_path: Path, n: int = 20) -> tuple[Path, Path]:
    pos, neg = tmp_path / "positives", tmp_path / "negatives"
    for i in range(n):
        save_png(pos / "rudra" / f"p{i}.png", (255, i % 3, 0), (100, 100))
        save_png(neg / "rudra" / f"n{i}.png", (0, 255, i % 3), (100, 100))
    return pos, neg


def test_identity_calibrate_writes_the_manifest(world, tmp_path, monkeypatch):
    root, _ = world
    install_face(monkeypatch, _pixel_backend())
    pos, neg = _calibration_folders(tmp_path)
    out = _call("studio_identity_calibrate", project_dir=str(root), positives_dir=str(pos),
                negatives_dir=str(neg))
    assert out["ok"] and out["calibrated_ok"] is True and out["recall"] == 1.0
    assert out["tau"] >= identity.TAU_FLOOR and out["warning"] is None and out["n_pos"] == 20
    saved = _read(root)["identity"]["calibration"]
    assert saved["tau"] == out["tau"] and saved["calibrated_ok"] is True
    assert _read(root)["shots"] and _read(root)["asset_vault"]  # the rest of the manifest is untouched


def test_identity_calibrate_refuses_bad_inputs(world, tmp_path, monkeypatch):
    root, _ = world
    install_face(monkeypatch, _pixel_backend())
    pos, neg = _calibration_folders(tmp_path, n=3)
    out = _call("studio_identity_calibrate", project_dir=str(root), positives_dir=str(pos),
                negatives_dir=str(neg))
    assert out["code"] == "calibration_too_small"
    missing = _call("studio_identity_calibrate", project_dir=str(root), positives_dir=str(tmp_path / "x"),
                    negatives_dir=str(neg))
    assert missing["code"] == "calibration_folder_missing"
    save_png(pos / "stranger" / "a.png", (255, 0, 0), (100, 100))
    unknown = _call("studio_identity_calibrate", project_dir=str(root), positives_dir=str(pos),
                    negatives_dir=str(neg))
    assert unknown["code"] == "no_anchors"
    monkeypatch.setattr(identity_gate, "make_identity",
                        lambda: identity.FaceIdentity(yunet_path=None, sface_path=None))
    off = _call("studio_identity_calibrate", project_dir=str(root), positives_dir=str(pos),
                negatives_dir=str(neg))
    assert off["code"] == "identity_unavailable"


def test_identity_calibrate_counts_photos_without_a_face(world, tmp_path, monkeypatch):
    root, _ = world

    class Picky(FakeFaceBackend):
        def embed(self, img):
            return [] if img.getpixel((0, 0))[2] == 2 else super().embed(img)

    install_face(monkeypatch, Picky(lambda img: (*img.convert("RGB").getpixel((0, 0)), 1.0)))
    pos, neg = _calibration_folders(tmp_path, n=40)
    (pos / "rudra" / "broken.png").write_bytes(b"junk")
    out = _call("studio_identity_calibrate", project_dir=str(root), positives_dir=str(pos),
                negatives_dir=str(neg))
    assert out["ok"] and out["skipped"]["positives"] >= 1 and out["skipped"]["negatives"] >= 1


def test_anchor_notes_report_missing_faces(world, monkeypatch):
    root, _ = world

    class NoFace(FakeFaceBackend):
        def embed(self, img):
            return []

    install_face(monkeypatch, NoFace(lambda i: ANCHOR_SIZE))
    face = identity.FaceIdentity(backend=NoFace(lambda i: ANCHOR_SIZE))
    vectors, notes = identity_gate.anchor_vectors(face, root, {"rudra": ["cast/rudra_front.png", "cast/missing.png"]})
    assert vectors == {"rudra": []} and len(notes) == 2


# --------------------------------------------------------------------------- absolute paths inside the project


def test_take_register_accepts_an_absolute_path_inside_the_project(world, clip):
    root, _ = world
    _approve(root, clip)
    (root / "shots").mkdir(exist_ok=True)
    (root / "shots/s01_t1.mp4").write_bytes(clip.read_bytes())
    done = production_tools.studio_take_register(
        project_dir=str(root), shot_id="s01", path=str((root / "shots/s01_t1.mp4").resolve()))
    assert done["ok"] and done["verdict"] == "PASS"
    stored = json.dumps(_shot(root, "s01")["takes"])
    assert "shots/s01_t1.mp4" in stored and str(root) not in stored  # stored project-relative


def test_keyframe_register_accepts_an_absolute_path_inside_the_project(world):
    root, _ = world
    img = save_png(root / "keyframes/s01_cand1.png", (1, 2, 3), (160, 90))
    done = production_tools.studio_keyframe_register(project_dir=str(root), shot_id="s01", path=str(img.resolve()))
    assert done["ok"] and done["keyframe"] == "keyframes/s01_cand1.png"
    assert _shot(root, "s01")["keyframe"]["status"] == "candidate"


def test_absolute_paths_outside_the_project_are_still_rejected(world, clip, tmp_path_factory):
    root, _ = world
    _approve(root, clip)
    outside = tmp_path_factory.mktemp("elsewhere") / "c.mp4"
    outside.write_bytes(clip.read_bytes())
    with pytest.raises(StudioError) as exc:
        production_tools.studio_take_register(project_dir=str(root), shot_id="s01", path=str(outside))
    failure = exc.value.failure
    assert failure.code == "unsafe_path" and "outside the project" in failure.message
    assert "Copy" in failure.action or "copy" in failure.action
    (root / "shots").mkdir(exist_ok=True)
    (root / "shots/link.mp4").symlink_to(outside)  # inside by name, outside by target
    with pytest.raises(StudioError) as exc:
        production_tools.studio_take_register(project_dir=str(root), shot_id="s01", path=str(root / "shots/link.mp4"))
    assert _code(exc) == "unsafe_path"
    with pytest.raises(StudioError) as exc:
        production_tools.studio_keyframe_register(project_dir=str(root), shot_id="s01", path=str(outside))
    assert _code(exc) == "unsafe_path"
    with pytest.raises(StudioError) as exc:
        production_tools.studio_take_register(project_dir=str(root), shot_id="s01", path="../c.mp4")
    assert _code(exc) == "unsafe_path"


def test_a_vertical_film_makes_vertical_clips_and_says_so_in_hand_offs(world, clip):
    """0.3.1: shots always went out as 16:9, even for a 9:16 short."""
    root, fake = world
    data = _read(root)
    data["aspect_ratio"] = "9:16"
    (root / "movie.manifest.json").write_text(json.dumps(data))
    _approve(root, clip)
    shots.generate_shot(root, "s01", lane="K")
    body = next(r for r in fake.requests if r["kind"] == "video")["body"]
    assert body["response_format"]["aspect_ratio"] == "9:16"
    shots.generate_shot(root, "s01", lane="H")
    assert "frame shape 9:16" in (root / "handoff/shots.md").read_text()
