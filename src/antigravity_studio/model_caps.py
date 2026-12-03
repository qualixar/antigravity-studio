"""Per-model reference-image caps and the keyframe-composition routing rule (router rule C2).

The numbers are the documented reference limits for each generator. Video models cap far fewer
references than Nano Banana image models, so when a shot needs more than the video model accepts, the
router composes a Nano Banana keyframe first and then runs frames_to_video (rule C2).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelCaps:
    """Reference caps for one model. None means no separate cap beyond max_total_refs.

    character_ref_scope is "total" when max_character_refs bounds all character refs together
    (image models) or "per_character" when it bounds each distinct person (video models).
    """

    model_id: str
    family: str  # "image" | "video"
    max_total_refs: int
    max_character_refs: int | None = None
    max_object_refs: int | None = None
    max_style_refs: int | None = None
    max_characters: int | None = None
    durations_sec: tuple[int, ...] | None = None
    notes: str = ""
    character_ref_scope: str = "total"


MODEL_CAPS: dict[str, ModelCaps] = {
    "gemini-3-pro-image": ModelCaps(
        "gemini-3-pro-image", "image", 14, 5, 6, 3, notes="Nano Banana Pro"),
    "gemini-nano-banana-2.1": ModelCaps(
        "gemini-nano-banana-2.1", "image", 14, 4, 10, 0, notes="Nano Banana 2.1; no style references"),
    "gemini-3.1-flash-image": ModelCaps(
        "gemini-3.1-flash-image", "image", 14, 4, 10, 0, notes="Flash image; no style references"),
    "gemini-omni-1.2-flash": ModelCaps(
        "gemini-omni-1.2-flash", "video", 6, 3, None, None, 2, tuple(range(3, 16)),
        notes="Max 3 refs per character, 2 distinct characters, 3 to 15 s",
        character_ref_scope="per_character"),
    "flow-extend": ModelCaps("flow-extend", "video", 3, notes="Flow extend"),
    "veo-3.1-lite": ModelCaps(
        "veo-3.1-lite", "video", 3, durations_sec=(8,), notes="Ingredients mode is 8 s only"),
}


def caps_for(model_id: str) -> ModelCaps:
    """Return the caps for model_id or raise ValueError listing the known ids."""
    try:
        return MODEL_CAPS[model_id]
    except KeyError:
        raise ValueError(f"Unknown model '{model_id}' (known: {sorted(MODEL_CAPS)})") from None


def _over(label: str, used: int, cap: int | None) -> list[str]:
    if cap is not None and used > cap:
        return [f"{used} {label} refs exceed the cap of {cap}"]
    return []


def check_refs(model_id: str, characters: dict[str, int], objects: int, styles: int) -> list[str]:
    """Return a list of human-readable cap violations (empty list means within caps)."""
    caps = caps_for(model_id)
    if objects < 0 or styles < 0 or any(n < 0 for n in characters.values()):
        return ["reference counts must be non-negative"]
    problems: list[str] = []
    char_total = sum(characters.values())
    problems += _over("total", char_total + objects + styles, caps.max_total_refs)
    if caps.character_ref_scope == "per_character":
        for name, n in sorted(characters.items()):
            if caps.max_character_refs is not None and n > caps.max_character_refs:
                problems.append(f"character '{name}' has {n} refs, cap is {caps.max_character_refs} per character")
    else:
        problems += _over("character", char_total, caps.max_character_refs)
    if caps.max_characters is not None and len(characters) > caps.max_characters:
        problems.append(f"{len(characters)} distinct characters exceed the cap of {caps.max_characters}")
    problems += _over("object", objects, caps.max_object_refs)
    problems += _over("style", styles, caps.max_style_refs)
    return problems


def needs_keyframe_composition(model_id: str, characters: dict[str, int], objects: int, styles: int) -> bool:
    """Router rule C2: True when a video model's reference caps are exceeded.

    The caller should then compose a Nano Banana keyframe holding all references and use frames_to_video.
    Image models never need this (False).
    """
    caps = caps_for(model_id)
    return caps.family == "video" and bool(check_refs(model_id, characters, objects, styles))
