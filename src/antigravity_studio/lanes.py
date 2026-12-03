"""Access lanes and the per-stage router.

A lane is a way to get a step done: F (Google Flow / Gemini in your own Chrome, paid with your
subscription credits), K (a Google AI Studio API key), V (Vertex, not available in 0.3) and H (manual
hand-off, always available). ``route`` picks the lane for a stage from the user's preferred order.

Two rules are enforced here and nowhere else:
- C2: when a shot has more references than the video model accepts, compose a keyframe first.
- The router never silently moves a step onto a lane that costs money after another lane failed:
  it returns ``requires_confirmation=True`` until the caller passes ``confirmed_paid``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from antigravity_studio import pricing
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.google_catalog import ModelInfo
from antigravity_studio.hashing import read_json, write_json_atomic
from antigravity_studio.keystore import KeySource
from antigravity_studio.model_caps import needs_keyframe_composition
from antigravity_studio.paths import user_data_dir

LANES = ("F", "K", "V", "H")
STAGES = ("plan", "judge", "tts", "image", "keyframe", "video", "extend", "music")
LANE_F_MODES = ("assisted", "auto_submit")
DEFAULT_ORDER = ("F", "K", "H")
FREE_TIER_NOTICE = (
    "On Google's free tier, Google may use your prompts and outputs to improve its products. "
    "Paid tier: Google does not."
)  # source: https://aistudio.google.com/docs/pricing

# Images and Gemini Omni video have no free tier, and neither does music, so a key without billing
# cannot run these stages.
PAID_STAGES = frozenset({"image", "keyframe", "video", "extend", "music"})
# Flow covers the creative media stages. Text and speech go to the key, then to manual hand-off.
FLOW_STAGES = frozenset({"image", "keyframe", "video", "extend", "music"})
STAGE_FAMILY = {
    "plan": "text", "judge": "text", "tts": "tts", "image": "image", "keyframe": "image",
    "video": "video", "extend": "video", "music": "music",
}
DEFAULT_IMAGE_MODEL = "gemini-nano-banana-2.1"
DEFAULT_VIDEO_MODEL = "gemini-omni-1.2-flash"
_DEFAULT_MODEL = {"image": DEFAULT_IMAGE_MODEL, "keyframe": DEFAULT_IMAGE_MODEL,
                  "video": DEFAULT_VIDEO_MODEL, "extend": DEFAULT_VIDEO_MODEL}
_FLOW_MODEL = {"image": "flow-image", "keyframe": "flow-image", "video": "flow-video",
               "extend": "flow-extend", "music": "flow-music"}
_TEXT_PREFERENCE = {"plan": "flash", "judge": "pro"}
_CONFIG_FILE = "lanes.json"


# --------------------------------------------------------------------------- config


@dataclass(frozen=True)
class LaneConfig:
    order: tuple[str, ...] = DEFAULT_ORDER
    lane_f_mode: str = "assisted"  # "assisted" (you press Generate) | "auto_submit" (opt-in)
    has_flow_subscription: bool | None = None  # None = not told yet
    free_tier_acknowledged: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"order": list(self.order), "lane_f_mode": self.lane_f_mode,
                "has_flow_subscription": self.has_flow_subscription,
                "free_tier_acknowledged": self.free_tier_acknowledged}


def _bad_config(message: str, action: str = "Choose lanes from F, K, V, H, each at most once.") -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "bad_lane_config", message, action, {"kind": "edit_input"}))


def validate_config(
    *, order: Iterable[str], lane_f_mode: str, has_flow_subscription: bool | None,
    free_tier_acknowledged: bool,
) -> LaneConfig:
    """Build a LaneConfig or raise FIX_INPUT ``bad_lane_config`` with a plain explanation."""
    lanes = tuple(order)
    if not lanes or len(set(lanes)) != len(lanes) or any(lane not in LANES for lane in lanes):
        raise _bad_config("The lane order must list F, K, V or H, each at most once.")
    if lane_f_mode not in LANE_F_MODES:
        raise _bad_config("Lane F mode must be 'assisted' or 'auto_submit'.",
                          "Use assisted, or auto_submit if you want the studio to press Generate.")
    if has_flow_subscription is not None and not isinstance(has_flow_subscription, bool):
        raise _bad_config("Say yes, no or unknown for the Flow subscription.")
    return LaneConfig(lanes, lane_f_mode, has_flow_subscription, bool(free_tier_acknowledged))


def config_path() -> Path:
    return user_data_dir() / _CONFIG_FILE


def load_config(path: Path | None = None) -> LaneConfig:
    """Read lanes.json; a missing file means the defaults, a damaged one is reported."""
    target = path or config_path()
    if not target.exists():
        return LaneConfig()
    try:
        raw = read_json(target)
        if not isinstance(raw, dict):
            raise TypeError("lanes.json is not an object")
        base = LaneConfig().to_dict()
        merged = {**base, **{k: raw[k] for k in base if k in raw}}
        return validate_config(**merged)
    except StudioError:
        raise
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise _bad_config(
            "The saved lane settings could not be read.",
            "Delete lanes.json in the studio data folder, or run agstudio lanes configure again.",
        ) from exc


def save_config(config: LaneConfig, path: Path | None = None) -> None:
    write_json_atomic(path or config_path(), config.to_dict())


# --------------------------------------------------------------------------- options


@dataclass(frozen=True)
class RouteDecision:
    stage: str
    lane: str
    model: str | None
    reason: str
    compose_keyframe_first: bool = False
    requires_confirmation: bool = False
    costs_money: bool = False
    notice: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"stage": self.stage, "lane": self.lane, "model": self.model, "reason": self.reason,
                "compose_keyframe_first": self.compose_keyframe_first,
                "requires_confirmation": self.requires_confirmation, "costs_money": self.costs_money,
                "notice": self.notice}


@dataclass(frozen=True)
class _Context:
    config: LaneConfig
    key: KeySource | None
    models: tuple[ModelInfo, ...] | None  # None = catalog not loaded
    flow_reachable: bool | None
    video_model: str | None


@dataclass(frozen=True)
class _Option:
    lane: str
    available: bool
    reason: str
    model: str | None = None
    costs_money: bool = False
    notice: str = ""
    transient: bool = False  # unavailable right now, but the user's setup would normally allow it


def _models_of(catalog: Any) -> tuple[ModelInfo, ...] | None:
    if catalog is None:
        return None
    return tuple(getattr(catalog, "models", catalog))


def _pick_model(stage: str, models: tuple[ModelInfo, ...] | None, video_model: str | None) -> str | None:
    default = video_model if stage in ("video", "extend") and video_model else _DEFAULT_MODEL.get(stage)
    if models is None:
        return default
    names = sorted(m.name for m in models if m.family == STAGE_FAMILY[stage])
    if default is not None and (default in names or (video_model and default == video_model)):
        return default
    preferred = _TEXT_PREFERENCE.get(stage)
    if preferred:
        for name in names:
            if preferred in name:
                return name
    return names[0] if names else None


def _option_flow(stage: str, ctx: _Context) -> _Option:
    if stage not in FLOW_STAGES:
        return _Option("F", False, "Google Flow does not do this step; it covers images, video and music.")
    if ctx.config.has_flow_subscription is False:
        return _Option("F", False, "You said you have no Google Flow subscription.")
    if ctx.config.has_flow_subscription is None and ctx.flow_reachable is not True:
        # Live E2E fix (3 Dec): an unknown subscription used to count as available, so every step quietly
        # became a hand-off file. Flow is used only once the user says they have it (or its Chrome answers).
        return _Option("F", False, "Flow is not set up yet: run agstudio browser setup, then "
                                   "agstudio lanes configure --has-flow-subscription yes.")
    if ctx.flow_reachable is False:
        return _Option("F", False, "Chrome is not reachable on its debugging port, so Flow cannot be driven.",
                       transient=True)
    how = "you press Generate" if ctx.config.lane_f_mode == "assisted" else "the studio presses Generate"
    return _Option("F", True, f"Uses your Google Flow subscription credits in your own Chrome ({how}).",
                   model=_FLOW_MODEL[stage])


def _option_key(stage: str, ctx: _Context) -> _Option:
    if ctx.key is None:
        return _Option("K", False, "No API key connected: run agstudio connect google.")
    family = STAGE_FAMILY[stage]
    if ctx.models is not None and not any(m.family == family for m in ctx.models):
        return _Option("K", False, f"Your key's model list has no {family} model.")
    model = _pick_model(stage, ctx.models, ctx.video_model)
    hint = "" if model else " Pick a model with agstudio models list."
    if stage in PAID_STAGES:
        reason = ("Billed per use. This stage has no free tier, so it works only if your key has "
                  "billing; the first call will tell." + hint)
        return _Option("K", True, reason, model, costs_money=True)
    notice = "" if ctx.config.free_tier_acknowledged else FREE_TIER_NOTICE
    return _Option("K", True, "Works on the free tier or a paid key." + hint, model, notice=notice)


def _option(lane: str, stage: str, ctx: _Context) -> _Option:
    if lane == "F":
        return _option_flow(stage, ctx)
    if lane == "K":
        return _option_key(stage, ctx)
    if lane == "V":
        return _Option("V", False, "The Vertex lane is not available in this version.")
    return _Option("H", True, "Manual hand-off: the studio writes the prompt and you do this step yourself.")


def _ranked(config: LaneConfig) -> tuple[str, ...]:
    return config.order if "H" in config.order else (*config.order, "H")


# --------------------------------------------------------------------------- C2 and route


def _c2(stage: str, shot_refs: Mapping[str, Any] | None, video_model: str | None) -> tuple[bool, str]:
    if stage != "video" or not shot_refs:
        return False, ""
    model = video_model or DEFAULT_VIDEO_MODEL
    characters = dict(shot_refs.get("characters") or {})
    try:
        compose = needs_keyframe_composition(
            model, characters, int(shot_refs.get("objects") or 0), int(shot_refs.get("styles") or 0))
    except ValueError:
        return False, f" The studio has no reference limits for {model}, so it cannot check them."
    if compose:
        return True, (" This shot has more references than the video model accepts, so compose a "
                      "keyframe first and then run frames-to-video.")
    return False, ""


def route(
    stage: str,
    *,
    config: LaneConfig,
    key_source: KeySource | None = None,
    catalog: Any = None,
    flow_reachable: bool | None = None,
    shot_refs: Mapping[str, Any] | None = None,
    video_model: str | None = None,
    failed_lanes: Sequence[str] = (),
    confirmed_paid: bool = False,
) -> RouteDecision:
    """Pick the lane and model for ``stage``. See the module docstring for the two hard rules."""
    if stage not in STAGES:
        raise ValueError(f"Unknown stage '{stage}' (stages: {list(STAGES)})")
    ctx = _Context(config, key_source, _models_of(catalog), flow_reachable, video_model)
    fell_over = False
    chosen: _Option | None = None
    for lane in _ranked(config):
        if lane in failed_lanes:
            fell_over = True
            continue
        option = _option(lane, stage, ctx)
        if option.available:
            chosen = option
            break
        fell_over = fell_over or option.transient
    if chosen is None:  # even a failed hand-off is the last resort: the human can always do the step
        chosen = _option("H", stage, ctx)
    compose, note = _c2(stage, shot_refs, video_model)
    return RouteDecision(
        stage, chosen.lane, chosen.model, chosen.reason + note, compose,
        requires_confirmation=fell_over and chosen.costs_money and not confirmed_paid,
        costs_money=chosen.costs_money, notice=chosen.notice,
    )


# --------------------------------------------------------------------------- status


def _lane_summary(lane: str, ctx: _Context) -> dict[str, Any]:
    cfg = ctx.config
    if lane == "F":
        probe = _option_flow("image", ctx)
        reason = probe.reason
        if probe.available and ctx.flow_reachable is None:
            reason += " Chrome was not checked."
        if cfg.has_flow_subscription is None and probe.available:
            reason += " Tell the studio whether you have a subscription with agstudio lanes configure."
        return {"available": probe.available, "reason": reason, "mode": cfg.lane_f_mode}
    if lane == "K":
        probe = _option_key("plan", ctx)
        return {"available": ctx.key is not None, "reason": probe.reason if ctx.key is None
                else "API key connected; paid stages work only if the key has billing."}
    option = _option(lane, "plan", ctx)
    return {"available": option.available, "reason": option.reason}


def _stage_estimate(stage: str, model: str | None) -> dict[str, Any] | None:
    if model is None:
        return None
    try:
        if STAGE_FAMILY[stage] == "image":
            est = pricing.estimate(model, images=1, resolution="1K")
            unit = "per image (1K)"
        elif STAGE_FAMILY[stage] == "video":
            est = pricing.estimate(model, seconds=1.0, resolution="720p")
            unit = "per second (720p)"
        else:
            return None
    except ValueError:
        return None
    return {"usd": est.usd, "unit": unit, "estimate": est.estimate, "model": model}


def _stage_entry(stage: str, ctx: _Context, decision: RouteDecision) -> dict[str, Any]:
    notes = {lane: _option(lane, stage, ctx).reason for lane in _ranked(ctx.config)}
    estimate = _stage_estimate(stage, decision.model) if decision.lane == "K" and decision.costs_money else None
    return {**decision.to_dict(), "lane_notes": notes, "estimate": estimate}


def lanes_status(
    config: LaneConfig,
    key_source: KeySource | None,
    catalog: Any,
    flow_reachable: bool | None,
) -> dict[str, Any]:
    """Which lanes work and which lane would run each stage, with reasons and cost estimates."""
    ctx = _Context(config, key_source, _models_of(catalog), flow_reachable, None)
    stages = {
        stage: _stage_entry(stage, ctx, route(
            stage, config=config, key_source=key_source, catalog=catalog, flow_reachable=flow_reachable))
        for stage in STAGES
    }
    key = ({"connected": True, "source": key_source.source, "masked": key_source.masked} if key_source
           else {"connected": False, "source": None, "masked": None})
    return {
        "ok": True,
        "order": list(config.order),
        "lane_f_mode": config.lane_f_mode,
        "has_flow_subscription": config.has_flow_subscription,
        "key": key,
        "lanes": {lane: _lane_summary(lane, ctx) for lane in LANES},
        "stages": stages,
        "free_tier_notice": FREE_TIER_NOTICE,
        "free_tier_acknowledged": config.free_tier_acknowledged,
    }


def with_changes(config: LaneConfig, **changes: Any) -> LaneConfig:
    """A validated copy of ``config`` with some fields replaced."""
    merged = replace(config, **changes)
    return validate_config(**merged.to_dict())
