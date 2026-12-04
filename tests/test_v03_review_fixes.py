"""Pinned fixes from the independent pre-release review (3 Dec 2026)."""

from __future__ import annotations

from pathlib import Path

import pytest

from antigravity_studio import identity_gate, prompt_lint, studio_tools
from antigravity_studio.errors import StudioError
from antigravity_studio.project_view import shots_of


@pytest.mark.parametrize("box", [["0.4", "0.3", "0.2", "0.2"], ["0.1", "0.1", "1.2", "0.5"], ["a", "b", "c", "d"],
                                 ["0.5", "0.5", "0.5", "0.6"], ["0.1", "0.2", "0.3"]])
def test_watch_box_rejects_width_height_and_out_of_frame_boxes(box):
    """HIGH 7: the help used to teach 'x y width height', which crashed Gate 2A or cropped the wrong area."""
    with pytest.raises(StudioError, match="x1 y1 x2 y2|corners"):
        studio_tools._floats(box)


def test_watch_box_accepts_corners():
    assert studio_tools._floats(["0.4", "0.3", "0.6", "0.5"]) == [0.4, 0.3, 0.6, 0.5]
    assert studio_tools._floats(None) is None


def test_cast_approve_face_check_uses_the_managed_models(monkeypatch, tmp_path: Path):
    """HIGH 5: _views_agree built FaceIdentity() from env vars only, ignoring the models setup downloaded."""
    calls = []

    class Unavailable:
        available = False
        unavailable_reason = "probe"

    def fake_make():
        calls.append(1)
        return Unavailable()

    monkeypatch.setattr(identity_gate, "make_identity", fake_make)
    verdict, facts = studio_tools._views_agree(tmp_path, ["a.png", "b.png"])
    assert calls == [1] and verdict == "unavailable" and facts == {"reason": "probe"}


def test_faceless_beats_are_read_by_review_and_lint():
    """HIGH 6: review page and lint only read shots[]; faceless projects keep beats[]."""
    manifest = {"kind": "faceless", "beats": [
        {"id": "beat_02", "order": 2, "narration": "Two."},
        {"id": "beat_01", "order": 1, "narration": "One.", "hero": True, "prompt": "A calm lake at dawn."}]}
    assert [s["id"] for s in shots_of(manifest)] == ["beat_01", "beat_02"]
    gate = prompt_lint.lint_manifest_prompts(manifest)
    assert gate["metrics"]["shots_checked"] == 1  # only the hero beat is prompted for video


def test_take_gates_judge_cast_lock_on_the_last_frame(monkeypatch, tmp_path: Path):
    """HIGH 12: an outfit or logo that morphs during the clip must fail the take, as Gate 2A would.

    0.3.2: the check now covers frames across the whole clip, and the one near the end is always among them.
    """
    from antigravity_studio import keyframe_gate, stranger_check, take_frames, take_gates
    from antigravity_studio.judgements import Judgement
    from tests.helpers import make_rich_motion_clip

    seen = []

    def fake_five(project_dir, manifest, shot, frame_path):
        seen.append(float(frame_path.stem.split("_at")[1].rstrip("s")))
        late = seen[-1] > 1.0  # the jacket changes in the second half of the clip
        return [Judgement("face", "PASS", 0.9, "ok"), Judgement("wardrobe", "FAIL" if late else "PASS", 0.2, "jacket changed"),
                Judgement("product", "PASS", 0.9, "ok"), Judgement("location", "PASS", 0.9, "ok"),
                Judgement("style", "LOOK", 0.6, "a little warm")]

    monkeypatch.setattr(keyframe_gate, "judge_five", fake_five)
    monkeypatch.setattr(stranger_check, "judge_stranger", lambda *a: stranger_check.not_applicable("test"))
    clip = tmp_path / "c.mp4"
    make_rich_motion_clip(clip, duration=2.0, width=160, height=90)
    framed = take_frames.evaluate_frames(tmp_path, {}, {"id": "s01"}, "t1", clip)
    assert {"wardrobe_worst_frame", "product_worst_frame", "location_worst_frame", "style_worst_frame",
            "frame_findings", "stranger_check"} <= set(framed["gates"])
    assert max(seen) == pytest.approx(1.9)  # the frame near the clip's end was judged
    assert framed["gates"]["wardrobe_worst_frame"]["verdict"] == "FAIL"
    assert take_gates._overall(framed["gates"]) == "FAIL"