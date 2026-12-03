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
