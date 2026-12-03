"""WS4: five independent judgements and their combination."""

from __future__ import annotations

import dataclasses

import pytest

from antigravity_studio.judgements import (
    DIMENSIONS,
    Judgement,
    combine,
    judgement_from_face_result,
    judgement_from_vlm,
)


def j(dim: str, status: str, reason: str = "r", score: float | None = None) -> Judgement:
    return Judgement(dim, status, score, reason)


def test_frozen_and_validated() -> None:
    item = j("face", "PASS")
    with pytest.raises(dataclasses.FrozenInstanceError):
        item.status = "FAIL"  # type: ignore[misc]
    with pytest.raises(ValueError):
        Judgement("hair", "PASS", None, "x")
    with pytest.raises(ValueError):
        Judgement("face", "MAYBE", None, "x")
    assert item.to_dict()["dimension"] == "face"


def test_all_pass() -> None:
    res = combine([j(d, "PASS") for d in DIMENSIONS])
    assert res["status"] == "PASS" and res["missing_dimensions"] == [] and res["failed"] == []


def test_pass_never_offsets_fail() -> None:
    mix = [j("face", "PASS", score=0.99), j("wardrobe", "PASS"), j("product", "FAIL", "wrong bag"),
           j("location", "PASS"), j("style", "PASS")]
    res = combine(mix)
    assert res["status"] == "FAIL" and res["failed"] == ["product"] and "wrong bag" in res["reason"]
    # even four PASS against a single FAIL, in any order
    assert combine(list(reversed(mix)))["status"] == "FAIL"
    assert combine([j("face", "FAIL")] + [j("style", "PASS")] * 10)["status"] == "FAIL"


def test_fail_beats_unscorable_and_look() -> None:
    res = combine([j("face", "UNSCORABLE"), j("style", "LOOK"), j("product", "FAIL")])
    assert res["status"] == "FAIL"


def test_unscorable_means_needs_human() -> None:
    res = combine([j("face", "UNSCORABLE", "uncalibrated"), j("style", "PASS"), j("product", "LOOK")])
    assert res["status"] == "NEEDS_HUMAN" and res["unscorable"] == ["face"] and "uncalibrated" in res["reason"]


def test_look_means_warn_and_empty_is_needs_human() -> None:
    assert combine([j("style", "LOOK"), j("face", "PASS")])["status"] == "WARN"
    res = combine([])
    assert res["status"] == "NEEDS_HUMAN" and res["missing_dimensions"] == list(DIMENSIONS)
    assert combine([j("face", "PASS")])["missing_dimensions"] == ["wardrobe", "product", "location", "style"]


def test_vlm_valid_reply() -> None:
    res = judgement_from_vlm("wardrobe", {"status": " pass ", "reason": "same coat", "timestamp": 3.5, "score": 0.9})
    assert (res.status, res.score, res.evidence["timestamp"]) == ("PASS", 0.9, 3.5)
    assert judgement_from_vlm("style", {"status": "LOOK", "reason": "slightly warmer"}).status == "LOOK"


@pytest.mark.parametrize(
    "raw",
    [None, "PASS", [], {}, {"status": "PASS"}, {"status": "PASS", "reason": "  "}, {"status": "GREAT", "reason": "x"},
     {"status": 1, "reason": "x"}, {"status": "PASS", "reason": 5}],
)
def test_vlm_malformed_is_unscorable(raw: object) -> None:
    res = judgement_from_vlm("location", raw)
    assert res.status == "UNSCORABLE" and res.score is None and "malformed" in res.reason


def test_vlm_odd_optional_fields_dropped() -> None:
    res = judgement_from_vlm("product", {"status": "FAIL", "reason": "bag differs", "timestamp": [1], "score": True})
    assert res.status == "FAIL" and "timestamp" not in res.evidence and res.score is None


def test_vlm_unknown_dimension_raises() -> None:
    with pytest.raises(ValueError):
        judgement_from_vlm("hair", {"status": "PASS", "reason": "x"})


def test_face_result_wrapper() -> None:
    result = {"status": "PASS", "reason": "ok", "characters": {"a": {"score": 0.8}, "b": {"score": 0.7}, "c": {}}}
    res = judgement_from_face_result(result)
    assert (res.dimension, res.status, res.score) == ("face", "PASS", 0.7) and res.evidence is result
    assert judgement_from_face_result({"status": "UNSCORABLE", "reason": "x", "characters": {}}).score is None
    assert judgement_from_face_result({"status": "??"}).status == "UNSCORABLE"
