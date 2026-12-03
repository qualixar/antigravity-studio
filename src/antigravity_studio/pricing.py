"""Cost table and estimates for the paid Google models the studio can call (all USD).

Every figure is as of 2026-12-03 from https://aistudio.google.com/docs/pricing. The Vertex/Veo
entries are estimates (marked ``estimate=True``); the AI Studio entries are list prices. Images
and Gemini Omni video have no free tier: a key without billing cannot run them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

PRICING_SOURCE = "https://aistudio.google.com/docs/pricing"
PRICING_AS_OF = "2026-12-03"
DEFAULT_VIDEO_RESOLUTION = "720p"
_FLASH_IMAGE = {"1k": 0.0336, "2k": 0.0504, "4k": 0.113}  # USD per output image


@dataclass(frozen=True)
class PriceEntry:
    unit: str  # "image" | "second"
    prices: dict[str, float]  # resolution -> USD per unit
    estimate: bool
    free_tier: str
    note: str


_NO_FREE_IMAGES = "Not available (images have no free tier)"
_NO_FREE_OMNI = "Not supported (Gemini Omni has no free tier)"
_NO_FREE_VEO = "Not supported (Veo on Vertex is billed per second)"

PRICES: dict[str, PriceEntry] = {
    "gemini-nano-banana-2.1": PriceEntry("image", _FLASH_IMAGE, False, _NO_FREE_IMAGES, "Nano Banana 2.1"),
    "gemini-3.1-flash-image": PriceEntry("image", _FLASH_IMAGE, False, _NO_FREE_IMAGES, "Flash image"),
    "gemini-3.1-flash-lite-image": PriceEntry(
        "image", _FLASH_IMAGE, False, _NO_FREE_IMAGES, "Flash Lite image"),
    "gemini-3-pro-image": PriceEntry(
        "image", {"1k": 0.134, "2k": 0.134, "4k": 0.24}, False, _NO_FREE_IMAGES, "Nano Banana Pro"),
    "gemini-omni-1.2-flash": PriceEntry(
        "second", {"360p": 0.023, "720p": 0.07, "1080p": 0.104, "4k": 0.209}, False, _NO_FREE_OMNI,
        "Gemini Omni 1.2 Flash video"),
    "veo-3.1-lite": PriceEntry(
        "second", {"720p": 0.05, "1080p": 0.08}, True, _NO_FREE_VEO, "Veo 3.1 Lite on Vertex"),
    "veo-3.1-fast": PriceEntry(
        "second", {"720p": 0.10, "1080p": 0.12, "4k": 0.30}, True, _NO_FREE_VEO, "Veo 3.1 Fast on Vertex"),
}


@dataclass(frozen=True)
class Estimate:
    usd: float
    estimate: bool
    basis: str


def known_models() -> tuple[str, ...]:
    return tuple(sorted(PRICES))


def _entry(model_id: str) -> PriceEntry:
    try:
        return PRICES[model_id]
    except KeyError:
        raise ValueError(f"Unknown model '{model_id}' (priced: {list(known_models())})") from None


def free_tier(model_id: str) -> str:
    """Plain-language free-tier status for a priced model."""
    return _entry(model_id).free_tier


def has_free_tier(model_id: str) -> bool:
    _entry(model_id)
    return False  # every priced model is paid-only as of PRICING_AS_OF


def _tier_key(entry: PriceEntry, resolution: str) -> str:
    key = resolution.strip().lower()
    if entry.unit == "image" and key == DEFAULT_VIDEO_RESOLUTION:
        return "1k"  # the default is a video label; treat it as the smallest image tier
    if key not in entry.prices:
        choices = ", ".join(k.upper() if entry.unit == "image" else k for k in entry.prices)
        raise ValueError(f"Resolution '{resolution}' is not priced for this model (choose from: {choices})")
    return key


def _quantity(entry: PriceEntry, images: int, seconds: float) -> float:
    if images < 0 or seconds < 0 or not math.isfinite(seconds):
        raise ValueError("images and seconds must be finite and not negative")
    if entry.unit == "image" and seconds:
        raise ValueError("This is an image model: give images, not seconds")
    if entry.unit == "second" and images:
        raise ValueError("This is a video model: give seconds, not images")
    return float(images) if entry.unit == "image" else float(seconds)


def estimate(
    model_id: str, *, images: int = 0, seconds: float = 0.0, resolution: str = DEFAULT_VIDEO_RESOLUTION
) -> Estimate:
    """Price ``images`` outputs or ``seconds`` of video at ``resolution``. Unknown model: ValueError."""
    entry = _entry(model_id)
    amount = _quantity(entry, images, seconds)
    if amount == 0:
        return Estimate(0.0, entry.estimate, f"nothing to generate (as of {PRICING_AS_OF})")
    tier = _tier_key(entry, resolution)
    unit_price = entry.prices[tier]
    usd = round(amount * unit_price, 6)
    label = tier.upper() if entry.unit == "image" else tier
    kind = "estimate, not a list price" if entry.estimate else "list price"
    basis = f"{entry.note}: ${unit_price} per {entry.unit} at {label} ({kind}, as of {PRICING_AS_OF}, {PRICING_SOURCE})"
    return Estimate(usd, entry.estimate, basis)
