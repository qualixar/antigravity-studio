"""WS4: per-model reference caps and keyframe-composition routing rule (C2)."""

from __future__ import annotations

import dataclasses

import pytest

from antigravity_studio.model_caps import (
    MODEL_CAPS,
    ModelCaps,
    caps_for,
    check_refs,
    needs_keyframe_composition,
)


def test_known_models_and_frozen() -> None:
    pro = caps_for("gemini-3-pro-image")
    assert (pro.max_total_refs, pro.max_character_refs, pro.max_object_refs, pro.max_style_refs) == (14, 5, 6, 3)
    assert pro.family == "image"
    with pytest.raises(dataclasses.FrozenInstanceError):
        pro.max_total_refs = 1  # type: ignore[misc]
    for mid in ("gemini-nano-banana-2.1", "gemini-3.1-flash-image"):
        c = caps_for(mid)
        assert (c.max_total_refs, c.max_character_refs, c.max_object_refs, c.max_style_refs) == (14, 4, 10, 0)
    omni = caps_for("gemini-omni-1.2-flash")
    assert omni.family == "video" and omni.max_total_refs == 6 and omni.max_character_refs == 3
    assert omni.max_characters == 2 and omni.durations_sec == tuple(range(3, 16))
    assert caps_for("flow-extend").max_total_refs == 3
    assert caps_for("veo-3.1-lite").durations_sec == (8,)
    assert all(isinstance(c, ModelCaps) and c.model_id == k for k, c in MODEL_CAPS.items())


def test_unknown_model_raises() -> None:
    with pytest.raises(ValueError, match="Unknown model"):
        caps_for("nope")
    with pytest.raises(ValueError):
        check_refs("nope", {}, 0, 0)


def test_check_refs_ok_and_problems() -> None:
    assert check_refs("gemini-3-pro-image", {"a": 3, "b": 2}, 4, 3) == []
    p = check_refs("gemini-3-pro-image", {"a": 3, "b": 3}, 7, 4)
    joined = " | ".join(p)
    assert "total" in joined and "character" in joined and "object" in joined and "style" in joined
    assert any("style" in x for x in check_refs("gemini-3.1-flash-image", {}, 0, 1))


def test_check_refs_video_per_character_and_distinct() -> None:
    assert check_refs("gemini-omni-1.2-flash", {"a": 3, "b": 3}, 0, 0) == []
    p = check_refs("gemini-omni-1.2-flash", {"a": 4}, 0, 0)
    assert any("'a'" in x for x in p)
    p = check_refs("gemini-omni-1.2-flash", {"a": 1, "b": 1, "c": 1}, 0, 0)
    assert any("distinct" in x for x in p)
    assert check_refs("flow-extend", {"a": 1}, 2, 0) == []
    assert check_refs("flow-extend", {"a": 2}, 2, 0)  # total 4 > 3


def test_check_refs_rejects_negative() -> None:
    assert check_refs("gemini-3-pro-image", {"a": -1}, 0, 0)
    assert check_refs("gemini-3-pro-image", {}, -1, 0)


def test_needs_keyframe_composition() -> None:
    assert needs_keyframe_composition("gemini-omni-1.2-flash", {"a": 3, "b": 3}, 1, 0) is True
    assert needs_keyframe_composition("gemini-omni-1.2-flash", {"a": 2}, 1, 0) is False
    assert needs_keyframe_composition("veo-3.1-lite", {"a": 1}, 3, 0) is True
    assert needs_keyframe_composition("gemini-3-pro-image", {"a": 9}, 9, 9) is False  # image family
    with pytest.raises(ValueError):
        needs_keyframe_composition("nope", {}, 0, 0)
