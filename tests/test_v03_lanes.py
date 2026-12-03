"""lanes: lane model, persisted config, per-stage routing (incl. rule C2 and no silent paid switch)."""

from __future__ import annotations

import json

import pytest

from antigravity_studio import lanes
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.google_catalog import Catalog, ModelInfo
from antigravity_studio.keystore import KeySource


def _model(name, family):
    return ModelInfo(name, name, ("generateContent",), None, None, family)


FULL = Catalog(
    (_model("gemini-3.1-pro", "text"), _model("gemini-3.1-flash", "text"),
     _model("gemini-3.1-flash-tts", "tts"), _model("gemini-nano-banana-2.1", "image"),
     _model("gemini-omni-1.2-flash", "video"), _model("lyria-3", "music")),
    True, 0.0)
TEXT_ONLY = Catalog((_model("gemini-3.1-flash", "text"), _model("gemini-3.1-flash-tts", "tts")), True, 0.0)
KEY = KeySource("AIzaSyFAKEFAKEFAKEFAKEFAKEFAKE0123WXYZ", "keychain", "...WXYZ")
DEFAULT = lanes.LaneConfig()
OMNI = "gemini-omni-1.2-flash"


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


# --------------------------------------------------------------------------- config


def test_defaults():
    cfg = lanes.LaneConfig()
    assert cfg.order == ("F", "K", "H") and cfg.lane_f_mode == "assisted"
    assert cfg.has_flow_subscription is None and cfg.free_tier_acknowledged is False


def test_config_round_trips_through_disk(data_dir):
    assert lanes.load_config() == DEFAULT  # nothing saved yet
    cfg = lanes.validate_config(order=["K", "H"], lane_f_mode="auto_submit", has_flow_subscription=True,
                                free_tier_acknowledged=True)
    lanes.save_config(cfg)
    assert json.loads((data_dir / "lanes.json").read_text(encoding="utf-8"))["order"] == ["K", "H"]
    assert lanes.load_config() == cfg


@pytest.mark.parametrize("kwargs", [
    {"order": []}, {"order": ["F", "F"]}, {"order": ["X"]}, {"order": ["f"]},
    {"lane_f_mode": "yolo"}, {"has_flow_subscription": "yes"},
])
def test_invalid_config_is_rejected(kwargs):
    base = {"order": ["F", "K", "H"], "lane_f_mode": "assisted", "has_flow_subscription": None,
            "free_tier_acknowledged": False}
    with pytest.raises(StudioError) as exc:
        lanes.validate_config(**{**base, **kwargs})
    assert exc.value.failure.error_class is ErrorClass.FIX_INPUT and exc.value.failure.code == "bad_lane_config"


def test_corrupt_config_file_is_reported(data_dir):
    data_dir.mkdir(parents=True)
    (data_dir / "lanes.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(StudioError) as exc:
        lanes.load_config()
    assert exc.value.failure.code == "bad_lane_config"


def test_unknown_keys_in_file_are_ignored_for_forward_compat(data_dir):
    data_dir.mkdir(parents=True)
    (data_dir / "lanes.json").write_text(json.dumps({"order": ["H"], "future_field": 1}), encoding="utf-8")
    assert lanes.load_config().order == ("H",)


# --------------------------------------------------------------------------- routing table


def test_default_stage_routing_with_flow_and_key():
    cfg = lanes.LaneConfig(has_flow_subscription=True)
    lanes_by_stage = {s: lanes.route(s, config=cfg, key_source=KEY, catalog=FULL).lane for s in lanes.STAGES}
    assert lanes_by_stage == {
        "plan": "K", "judge": "K", "tts": "K",  # Flow does not do text or speech
        "image": "F", "keyframe": "F", "video": "F", "extend": "F", "music": "F"}


def test_no_flow_subscription_skips_lane_f():
    cfg = lanes.LaneConfig(has_flow_subscription=False)
    decision = lanes.route("image", config=cfg, key_source=KEY, catalog=FULL)
    assert decision.lane == "K" and decision.model == "gemini-nano-banana-2.1" and decision.costs_money
    assert decision.requires_confirmation is False  # the user's own setting, not a failure


def test_no_key_and_no_flow_goes_to_manual_handoff():
    cfg = lanes.LaneConfig(has_flow_subscription=False)
    decision = lanes.route("video", config=cfg)
    assert decision.lane == "H" and decision.costs_money is False and "yourself" in decision.reason


def test_key_catalog_without_image_family_is_not_available_for_image():
    cfg = lanes.LaneConfig(order=("K", "H"))
    decision = lanes.route("image", config=cfg, key_source=KEY, catalog=TEXT_ONLY)
    assert decision.lane == "H"
    status = lanes.lanes_status(cfg, KEY, TEXT_ONLY, None)
    assert status["stages"]["image"]["lane"] == "H"
    assert "no image model" in status["stages"]["image"]["lane_notes"]["K"]


def test_unknown_catalog_marks_paid_stages_as_available_if_billing():
    cfg = lanes.LaneConfig(order=("K", "H"))
    decision = lanes.route("image", config=cfg, key_source=KEY, catalog=None)
    assert decision.lane == "K" and "billing" in decision.reason and decision.costs_money
    assert decision.model == "gemini-nano-banana-2.1"
    video = lanes.route("video", config=cfg, key_source=KEY, catalog=None)
    assert video.model == OMNI


def test_free_stages_on_a_key_carry_the_free_tier_notice_until_acknowledged():
    cfg = lanes.LaneConfig(order=("K", "H"))
    plan = lanes.route("plan", config=cfg, key_source=KEY, catalog=FULL)
    assert plan.lane == "K" and plan.costs_money is False and plan.notice == lanes.FREE_TIER_NOTICE
    assert plan.model == "gemini-3.1-flash"
    judge = lanes.route("judge", config=cfg, key_source=KEY, catalog=FULL)
    assert judge.model == "gemini-3.1-pro"
    acked = lanes.route("plan", config=lanes.LaneConfig(order=("K", "H"), free_tier_acknowledged=True),
                        key_source=KEY, catalog=FULL)
    assert acked.notice == ""
    paid = lanes.route("image", config=cfg, key_source=KEY, catalog=FULL)
    assert paid.notice == ""  # paid stages never run on the free tier


def test_free_tier_notice_text():
    assert lanes.FREE_TIER_NOTICE == (
        "On Google's free tier, Google may use your prompts and outputs to improve its products. "
        "Paid tier: Google does not.")


def test_no_catalog_and_text_stage_has_no_model_yet():
    decision = lanes.route("plan", config=lanes.LaneConfig(order=("K", "H")), key_source=KEY)
    assert decision.lane == "K" and decision.model is None and "models list" in decision.reason


def test_music_stage_uses_catalog_model_or_flow():
    cfg = lanes.LaneConfig(order=("K", "H"))
    assert lanes.route("music", config=cfg, key_source=KEY, catalog=FULL).model == "lyria-3"


# --------------------------------------------------------------------------- C2


def test_c2_compose_keyframe_when_refs_exceed_the_video_model_caps():
    cfg = lanes.LaneConfig(has_flow_subscription=True)
    refs = {"characters": {"asha": 2, "ravi": 2, "mira": 1}, "objects": 1, "styles": 0}  # 3 chars > 2
    decision = lanes.route("video", config=cfg, key_source=KEY, catalog=FULL, shot_refs=refs, video_model=OMNI)
    assert decision.compose_keyframe_first is True and "keyframe" in decision.reason.lower()


def test_c2_not_triggered_within_caps_or_without_refs():
    cfg = lanes.LaneConfig(has_flow_subscription=True)
    ok = {"characters": {"asha": 3}, "objects": 1, "styles": 0}
    assert lanes.route("video", config=cfg, shot_refs=ok, video_model=OMNI).compose_keyframe_first is False
    assert lanes.route("video", config=cfg).compose_keyframe_first is False
    assert lanes.route("image", config=cfg, shot_refs={"characters": {"a": 9}}).compose_keyframe_first is False


def test_c2_uses_the_default_video_model_when_none_given():
    refs = {"characters": {"a": 1, "b": 1, "c": 1}}
    decision = lanes.route("video", config=lanes.LaneConfig(order=("K", "H")), key_source=KEY,
                           catalog=FULL, shot_refs=refs)
    assert decision.compose_keyframe_first is True


def test_c2_unknown_video_model_does_not_guess_and_says_so():
    refs = {"characters": {"a": 99}}
    decision = lanes.route("video", config=lanes.LaneConfig(order=("H",)), shot_refs=refs,
                           video_model="mystery-video")
    assert decision.compose_keyframe_first is False and "no reference limits" in decision.reason


# --------------------------------------------------------------------------- never a silent paid switch


def test_failed_flow_lane_falls_to_paid_key_only_with_confirmation():
    cfg = lanes.LaneConfig(has_flow_subscription=True)
    decision = lanes.route("image", config=cfg, key_source=KEY, catalog=FULL, failed_lanes=("F",))
    assert decision.lane == "K" and decision.costs_money and decision.requires_confirmation is True
    confirmed = lanes.route("image", config=cfg, key_source=KEY, catalog=FULL, failed_lanes=("F",),
                            confirmed_paid=True)
    assert confirmed.lane == "K" and confirmed.requires_confirmation is False


def test_unreachable_browser_counts_as_a_failure_for_the_confirmation_rule():
    cfg = lanes.LaneConfig(has_flow_subscription=True)
    decision = lanes.route("video", config=cfg, key_source=KEY, catalog=FULL, flow_reachable=False)
    assert decision.lane == "K" and decision.requires_confirmation is True


def test_falling_over_to_a_free_or_manual_lane_needs_no_confirmation():
    cfg = lanes.LaneConfig(has_flow_subscription=True, order=("F", "K", "H"))
    manual = lanes.route("image", config=cfg, failed_lanes=("F",))
    assert manual.lane == "H" and manual.requires_confirmation is False
    free = lanes.route("plan", config=lanes.LaneConfig(order=("F", "K", "H")), key_source=KEY,
                       catalog=FULL, failed_lanes=("F",))
    assert free.lane == "K" and free.costs_money is False and free.requires_confirmation is False


def test_all_listed_lanes_failed_still_ends_in_manual_handoff():
    decision = lanes.route("image", config=lanes.LaneConfig(order=("F", "K")), key_source=KEY,
                           catalog=FULL, failed_lanes=("F", "K"))
    assert decision.lane == "H"


def test_vertex_lane_is_never_chosen_in_v03():
    cfg = lanes.LaneConfig(order=("V", "H"))
    assert lanes.route("video", config=cfg).lane == "H"
    assert lanes.lanes_status(cfg, None, None, None)["lanes"]["V"]["available"] is False


def test_unknown_stage_is_rejected():
    with pytest.raises(ValueError, match="Unknown stage"):
        lanes.route("dance", config=DEFAULT)


# --------------------------------------------------------------------------- status


def test_status_reports_each_lane_and_stage():
    cfg = lanes.LaneConfig(has_flow_subscription=True)
    status = lanes.lanes_status(cfg, KEY, FULL, True)
    assert status["ok"] is True and status["order"] == ["F", "K", "H"]
    assert status["lanes"]["F"]["available"] is True and "credits" in status["lanes"]["F"]["reason"]
    assert status["lanes"]["K"]["available"] is True
    assert status["lanes"]["H"]["available"] is True
    assert status["key"] == {"connected": True, "source": "keychain", "masked": "...WXYZ"}
    assert set(status["stages"]) == set(lanes.STAGES)
    assert status["free_tier_notice"] == lanes.FREE_TIER_NOTICE
    assert "AIzaSy" not in json.dumps(status)


def test_status_without_key_or_flow_info():
    status = lanes.lanes_status(DEFAULT, None, None, None)
    assert status["key"]["connected"] is False
    assert status["lanes"]["K"]["available"] is False and "connect" in status["lanes"]["K"]["reason"]
    # Live E2E fix: an unknown subscription is not "available" (it silently turned every step into a hand-off)
    assert status["lanes"]["F"]["available"] is False and "browser setup" in status["lanes"]["F"]["reason"]
    told = lanes.lanes_status(lanes.LaneConfig(has_flow_subscription=True), None, None, None)
    assert told["lanes"]["F"]["available"] is True and "not checked" in told["lanes"]["F"]["reason"]
    reachable = lanes.lanes_status(DEFAULT, None, None, True)
    assert reachable["lanes"]["F"]["available"] is True


def test_status_flow_unreachable_and_declined():
    down = lanes.lanes_status(lanes.LaneConfig(has_flow_subscription=True), KEY, FULL, False)
    assert down["lanes"]["F"]["available"] is False and "Chrome" in down["lanes"]["F"]["reason"]
    declined = lanes.lanes_status(lanes.LaneConfig(has_flow_subscription=False), KEY, FULL, None)
    assert declined["lanes"]["F"]["available"] is False and "subscription" in declined["lanes"]["F"]["reason"]


def test_status_paid_stage_on_key_carries_a_cost_estimate_and_billing_hint():
    cfg = lanes.LaneConfig(order=("K", "H"))
    stages = lanes.lanes_status(cfg, KEY, FULL, None)["stages"]
    assert stages["image"]["estimate"]["usd"] == pytest.approx(0.0336)
    assert stages["image"]["estimate"]["unit"] == "per image (1K)"
    assert stages["video"]["estimate"]["usd"] == pytest.approx(0.07)
    assert stages["video"]["estimate"]["unit"] == "per second (720p)"
    assert "billing" in stages["video"]["reason"]
    assert stages["plan"]["estimate"] is None


def test_status_accepts_a_plain_list_of_models():
    status = lanes.lanes_status(lanes.LaneConfig(order=("K", "H")), KEY, list(FULL.models), None)
    assert status["stages"]["image"]["lane"] == "K"


def test_manual_handoff_is_the_last_resort_even_if_reported_failed():
    decision = lanes.route("image", config=lanes.LaneConfig(order=("H",)), failed_lanes=("H",))
    assert decision.lane == "H"


def test_non_object_config_file_is_reported(data_dir):
    data_dir.mkdir(parents=True)
    (data_dir / "lanes.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(StudioError):
        lanes.load_config()


def test_with_changes_validates():
    cfg = lanes.with_changes(DEFAULT, lane_f_mode="auto_submit")
    assert cfg.lane_f_mode == "auto_submit"
    with pytest.raises(StudioError):
        lanes.with_changes(DEFAULT, order=("Z",))


def test_config_file_with_invalid_values_is_reported(data_dir):
    data_dir.mkdir(parents=True)
    (data_dir / "lanes.json").write_text(json.dumps({"order": ["Z"]}), encoding="utf-8")
    with pytest.raises(StudioError) as exc:
        lanes.load_config()
    assert exc.value.failure.code == "bad_lane_config"


def test_status_estimates_are_empty_when_unpriced_or_unknown():
    cfg = lanes.LaneConfig(order=("K", "H"))
    unpriced = Catalog((_model("brand-new-image-model", "image"), _model("lyria-3", "music")), True, 0.0)
    stages = lanes.lanes_status(cfg, KEY, unpriced, None)["stages"]
    assert stages["image"]["estimate"] is None  # a model the price table does not know
    assert stages["music"]["estimate"] is None
    no_catalog = lanes.lanes_status(cfg, KEY, None, None)["stages"]
    assert no_catalog["music"]["model"] is None and no_catalog["music"]["estimate"] is None
