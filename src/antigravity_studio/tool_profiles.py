"""MCP tool profiles (0.3.3): list a slice of the studio's tools instead of all of them, and lose nothing.

Every MCP tool schema costs the host context before any work starts. A profile names the tools one kind of job
uses most; the server lists only those. A trimmed server also lists three catalog tools (find, schema, call), so
an agent can still reach every other tool by name, with the same argument checks, approvals and gates as a
listed tool. Profiles only shape the MCP surface: every tool stays available as ``agstudio <command> --json``.

``all`` (the default) lists every tool, exactly as before 0.3.3, and adds no catalog tools. ``film`` means the
same: a film and its Shorts use nearly every tool. Any other selection is the union of the named profiles plus
``core``, which is always included; the biggest saving is ``core`` alone (21 listed, all 90 reachable).

How many tools an agent may *call* is never reduced, and how much a person approves is not set here: that is the
project's execution mode (Director by default) and the Flow mode (assisted by default).

This module imports nothing from the server, so the CLI, doctor and installers can use it cheaply.
"""

from __future__ import annotations

import os
from typing import Any

ENV_VAR = "AGSTUDIO_MCP_PROFILE"
ALL = "all"
CORE = "core"
FILM = "film"
CATALOG_TOOLS: tuple[str, ...] = ("studio_tools_find", "studio_tool_schema", "studio_tool_call")

# Find your way, keep records, run the gates, talk with the person; setup and upkeep.
_CORE = frozenset({
    "studio_doctor", "studio_init", "studio_validate", "studio_status", "studio_next_step",
    "studio_record_receipt", "studio_record_failure", "studio_verify_all",
    "studio_conversation", "studio_present", "studio_reply", "studio_agent_guide", "studio_continue",
    "studio_setup", "studio_runtimes_status", "studio_runtimes_install", "studio_upgrade", "studio_uninstall",
})
# 9:16 Shorts and Reels, including faceless videos and the local demo.
_SHORT = frozenset({
    "studio_render_short_reel", "studio_faceless_init", "studio_render_ken_burns", "studio_demo",
    "studio_voice_line", "studio_voice_map", "studio_score_register", "studio_cut_rough",
    "studio_review_page", "studio_export_preset", "studio_package_youtube", "studio_cut_final",
    "studio_verify_copyright",
})
# A multi-character movie from script to final cut.
_MOVIE = frozenset({
    "studio_movie_init", "studio_movie_status", "studio_movie_cast_check", "studio_movie_mix",
    "studio_script_import", "studio_scene_breakdown", "studio_template_apply", "studio_templates_list",
    "studio_stage_next", "studio_stage_approve", "studio_stage_mode", "studio_progress", "studio_review_page",
    "studio_storyboard_generate", "studio_storyboard_approve", "studio_storyboard_batch",
    "studio_storyboard_batch_cancel", "studio_storyboard_collect", "studio_lint_prompts",
    "studio_shot_generate", "studio_shot_reshoot", "studio_extract_last_frame",
    "studio_cut_rough", "studio_cut_director", "studio_cut_final",
    "studio_voice_line", "studio_voice_map", "studio_score_register",
    "studio_budget_set_cap", "studio_budget_status", "studio_export_preset", "studio_package_youtube",
})
# Cast Lock: canon packs, keyframes, takes and the face check.
_CAST = frozenset({
    "studio_bible_create", "studio_cast_create", "studio_cast_approve", "studio_product_create",
    "studio_location_create", "studio_asset_approve", "studio_check_keyframes", "studio_keyframe_register",
    "studio_identity_calibrate", "studio_identity_check", "studio_take_register", "studio_take_choose",
    "studio_library_list", "studio_library_save", "studio_library_use",
    "studio_check_cast_drift", "studio_movie_cast_check", "studio_extract_last_frame",
})
# Getting media in: Flow, Gemini music, Downloads intake, lanes and the studio browser.
_INTAKE = frozenset({
    "studio_watch_downloads", "studio_ingest_downloads", "studio_flow_generate", "studio_flow_download",
    "studio_flow_wave", "studio_music_generate", "studio_music_download", "studio_lanes_configure",
    "studio_lanes_status", "studio_browser_setup", "studio_browser_selftest", "studio_connect_google",
    "studio_models_list", "studio_record_control",
})
# The brand-film path: Director Mode review, end card, master, copyright pre-flight, Desktop package.
_BRAND = frozenset({
    "studio_review_step", "studio_set_mode", "studio_check_cast_drift", "studio_render_hyperframes",
    "studio_master_av", "studio_verify_copyright", "studio_export_desktop", "studio_record_control",
    "studio_ingest_downloads", "studio_watch_downloads", "studio_package_youtube",
})

PROFILES: dict[str, frozenset[str]] = {
    CORE: _CORE,
    # A film is cast, keyframes, Flow shots, music, the cut and the Shorts cut from it: nearly every tool. As its own
    # list it would save almost nothing, so `film` means every tool listed (resolve() treats it like `all`).
    FILM: _CORE | _MOVIE | _CAST | _INTAKE | _SHORT | _BRAND,
    "short": _CORE | _SHORT | _INTAKE,
    "brand": _CORE | _BRAND,
}
DESCRIPTIONS: dict[str, str] = {
    ALL: "Every tool listed (the default; same as before 0.3.3).",
    CORE: "The smallest list: status, next step, receipts, gates, conversation, setup. Reach the rest through the catalog.",
    FILM: "Every tool listed, like all: a film (and the Shorts cut from it) uses nearly all of them.",
    "short": "Shorts, Reels and faceless videos, with Flow and Downloads intake.",
    "brand": "Brand films in Director Mode: review steps, end card, master, copyright pre-flight, Desktop package.",
}


class UnknownProfile(ValueError):
    """A profile name that is not defined; the message lists the valid names."""


def profile_names() -> tuple[str, ...]:
    return (ALL, *PROFILES)


def parse_selection(raw: str | None) -> tuple[str, ...]:
    """Split ``"film, brand"`` into known names; empty means ``all``. Raises UnknownProfile."""
    names = tuple(dict.fromkeys(part.strip().lower() for part in (raw or "").split(",") if part.strip()))
    unknown = [n for n in names if n != ALL and n not in PROFILES]
    if unknown:
        raise UnknownProfile(
            f"unknown MCP profile {', '.join(repr(n) for n in unknown)}. Valid profiles: {', '.join(profile_names())}"
        )
    return names or (ALL,)


def canonical(raw: str | None) -> str:
    """The selection written back as one string (``all`` when ``all`` is part of it)."""
    names = parse_selection(raw)
    return ALL if ALL in names else ",".join(names)


def resolve_for(raw: str | None, all_tools: frozenset[str]) -> frozenset[str] | None:
    """Like resolve(), but a selection that lists every tool anyway runs as `all` (no catalog tools)."""
    keep = resolve(raw)
    return None if keep is not None and all_tools <= keep else keep


def selected_raw(flag: str | None, environ: dict[str, str] | None = None) -> str | None:
    """The ``--profile`` flag wins over the environment variable."""
    if flag is not None and flag.strip():
        return flag
    env = os.environ if environ is None else environ
    return env.get(ENV_VAR) or None


def resolve(raw: str | None) -> frozenset[str] | None:
    """Tool names to list, or None for every tool. ``core`` is always added unless ``all`` is chosen."""
    names = parse_selection(raw)
    if ALL in names or FILM in names:
        return None
    keep = set(_CORE)
    for name in names:
        keep |= PROFILES[name]
    return frozenset(keep)


def membership(tool: str) -> list[str]:
    return [name for name, tools in PROFILES.items() if tool in tools]


def describe(all_tools: set[str] | frozenset[str], selected: str | None = None) -> dict[str, Any]:
    """Each profile's listed-tool count (catalog tools included), for doctor and ``mcp --list-profiles``."""
    total = len(all_tools)
    rows: dict[str, dict[str, Any]] = {ALL: {"listed_tools": total, "description": DESCRIPTIONS[ALL]}}
    for name in PROFILES:
        kept = resolve_for(name, frozenset(all_tools))
        listed = total if kept is None else len(kept & set(all_tools)) + len(CATALOG_TOOLS)
        rows[name] = {"listed_tools": listed, "description": DESCRIPTIONS[name]}
    return {
        "ok": True,
        "total_tools": total,
        "default": ALL,
        "selected": selected or ALL,
        "env_var": ENV_VAR,
        "profiles": rows,
        "note": ("Trimmed profiles add studio_tools_find, studio_tool_schema and studio_tool_call, so every tool stays "
                 "reachable over MCP; every tool is also `agstudio <command> --json`. Combine profiles with commas; "
                 "core is always included."),
    }
