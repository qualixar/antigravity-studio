"""pricing: the cost table and estimates (USD, as of 2026-12-03)."""

from __future__ import annotations

import pytest

from antigravity_studio import pricing


@pytest.mark.parametrize("model", [
    "gemini-nano-banana-2.1", "gemini-3.1-flash-image", "gemini-3.1-flash-lite-image"])
@pytest.mark.parametrize("res,usd", [("1K", 0.0336), ("2K", 0.0504), ("4K", 0.113)])
def test_flash_image_prices(model, res, usd):
    est = pricing.estimate(model, images=1, resolution=res)
    assert est.usd == pytest.approx(usd) and est.estimate is False and "2026-12-03" in est.basis


def test_pro_image_prices_and_count():
    assert pricing.estimate("gemini-3-pro-image", images=3, resolution="1K").usd == pytest.approx(0.402)
    assert pricing.estimate("gemini-3-pro-image", images=1, resolution="2K").usd == pytest.approx(0.134)
    assert pricing.estimate("gemini-3-pro-image", images=2, resolution="4k").usd == pytest.approx(0.48)


def test_image_default_resolution_is_1k_not_a_video_label():
    assert pricing.estimate("gemini-3.1-flash-image", images=1).usd == pytest.approx(0.0336)


def test_image_model_rejects_a_video_resolution():
    with pytest.raises(ValueError, match="1K"):
        pricing.estimate("gemini-3.1-flash-image", images=1, resolution="1080p")


@pytest.mark.parametrize("res,usd", [("360p", 0.023), ("720p", 0.07), ("1080p", 0.104), ("4k", 0.209)])
def test_omni_video_per_second(res, usd):
    est = pricing.estimate("gemini-omni-1.2-flash", seconds=10, resolution=res)
    assert est.usd == pytest.approx(usd * 10) and est.estimate is False


def test_default_video_resolution_is_720p():
    assert pricing.estimate("gemini-omni-1.2-flash", seconds=1).usd == pytest.approx(0.07)


@pytest.mark.parametrize("model,res,usd", [
    ("veo-3.1-lite", "720p", 0.05), ("veo-3.1-lite", "1080p", 0.08),
    ("veo-3.1-fast", "720p", 0.10), ("veo-3.1-fast", "1080p", 0.12), ("veo-3.1-fast", "4k", 0.30)])
def test_vertex_veo_entries_are_marked_estimates(model, res, usd):
    est = pricing.estimate(model, seconds=8, resolution=res)
    assert est.usd == pytest.approx(usd * 8) and est.estimate is True and "estimate" in est.basis.lower()


def test_unknown_model_raises():
    with pytest.raises(ValueError, match="Unknown model"):
        pricing.estimate("gemini-nope", images=1)


def test_unsupported_resolution_lists_the_choices():
    with pytest.raises(ValueError, match="360p"):
        pricing.estimate("gemini-omni-1.2-flash", seconds=1, resolution="8k")


@pytest.mark.parametrize("kwargs", [
    {"images": -1}, {"seconds": -1.0}, {"seconds": float("nan")}, {"seconds": float("inf")}])
def test_bad_quantities_raise(kwargs):
    with pytest.raises(ValueError):
        pricing.estimate("gemini-omni-1.2-flash", **kwargs)


def test_wrong_unit_for_model_raises():
    with pytest.raises(ValueError, match="seconds"):
        pricing.estimate("gemini-3.1-flash-image", seconds=5)
    with pytest.raises(ValueError, match="images"):
        pricing.estimate("gemini-omni-1.2-flash", images=2)


def test_no_free_tier_for_images_and_omni():
    assert pricing.free_tier("gemini-nano-banana-2.1").startswith("Not available")
    assert pricing.free_tier("gemini-omni-1.2-flash").startswith("Not supported")
    assert pricing.has_free_tier("gemini-omni-1.2-flash") is False
    assert pricing.has_free_tier("veo-3.1-fast") is False


def test_known_models_and_source():
    assert "gemini-3-pro-image" in pricing.known_models()
    assert pricing.PRICING_SOURCE == "https://aistudio.google.com/docs/pricing"
    assert pricing.PRICING_AS_OF == "2026-12-03"


def test_zero_quantity_is_free():
    assert pricing.estimate("gemini-3.1-flash-image").usd == 0.0
