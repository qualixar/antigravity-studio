"""The stdio MCP server: 23 hand-written tools here plus the registry tools, filtered by an optional profile.

stdout belongs to the JSON-RPC stream: nothing in this module (or anything it imports) may print.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from antigravity_studio import tool_profiles
from antigravity_studio.conversation import CONVERSATION_RULE
from antigravity_studio.doctor import run_doctor
from antigravity_studio.downloads import watch_downloads
from antigravity_studio.export import export_desktop
from antigravity_studio.gates import run_all_gates, run_cast_drift_gate
from antigravity_studio.hashing import read_json
from antigravity_studio.hyperframes_engine import render_brand_reveal_video, render_endcard_video
from antigravity_studio.manifest import validate_manifest, write_starter_project
from antigravity_studio.media import master_commercial
from antigravity_studio.movie import movie_status, run_movie_cast_check, write_movie_project
from antigravity_studio.movie_mix import movie_mix
from antigravity_studio.originality import verify_copyright
from antigravity_studio.recordly import control_recordly
from antigravity_studio.reel import render_short_reel
from antigravity_studio.state import (
    compute_next_step,
    ingest_downloaded_file,
    record_attempt_failure,
    record_receipt,
    record_user_review,
    set_execution_mode,
    summarize_status,
)
from antigravity_studio.tool_catalog import add_catalog_tools
from antigravity_studio.tool_registry import load_all, register_mcp

INSTRUCTIONS = (
    "Verified AI film, movie and Shorts studio for Google Antigravity, Gemini and Claude "
    "(NotebookLM, Pomelli, Stitch, Flow, Flow Music, Genie, HyperFrames, FFmpeg, 7 Reliability Gates). "
    "Brand films: studio_init then loop studio_next_step (Director Mode pauses for approval). "
    "Movies: studio_movie_init, studio_movie_status, studio_movie_cast_check, studio_movie_mix. "
    "Shorts: studio_render_short_reel. Intake: studio_watch_downloads. Always run "
    "studio_verify_copyright before studio_export_desktop. Never report success on a failed gate. "
    + CONVERSATION_RULE
)

_DIRECT_TOOLS: list[Callable[..., dict[str, Any]]] = []


def _direct(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Mark a hand-written tool; ``build_server`` adds it exactly as ``@server.tool()`` would."""
    _DIRECT_TOOLS.append(fn)
    return fn


@_direct
def studio_doctor() -> dict[str, Any]:
    """Check ffmpeg, ffprobe, HyperFrames, live Chrome CDP, Recordly.app, and MCP configs."""
    return run_doctor()


@_direct
def studio_init(
    project_dir: str,
    project_id: str = "kairo-made-to-stay",
    execution_mode: str = "director",
    force: bool = False,
) -> dict[str, Any]:
    """Scaffold a new studio project directory with a schema-validated studio.manifest.json."""
    return write_starter_project(
        Path(project_dir).expanduser(),
        project_id=project_id,
        execution_mode=execution_mode,
        force=force,
    )


@_direct
def studio_validate(project_dir: str) -> dict[str, Any]:
    """Run Gate 1: validate studio.manifest.json against Draft 2020-12 schema, unique paths, and runtime budget."""
    path = Path(project_dir).expanduser() / "studio.manifest.json"
    if not path.is_file():
        return {"ok": False, "error": f"Manifest not found: {path}"}
    try:
        return validate_manifest(read_json(path))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"Invalid manifest JSON: {exc}"}


@_direct
def studio_status(project_dir: str) -> dict[str, Any]:
    """Return SHA-256 verified artifact status, per-shot drift checks, and next deterministic step."""
    return summarize_status(Path(project_dir).expanduser())


@_direct
def studio_next_step(project_dir: str) -> dict[str, Any]:
    """Deterministically return the exact next incomplete or unverified production stage."""
    return compute_next_step(Path(project_dir).expanduser())


@_direct
def studio_record_receipt(
    project_dir: str,
    artifact_id: str,
    stage: str,
    tool: str,
    model: str,
    rel_file_path: str,
    prompt_text: str = "",
    duration_sec: float | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """SHA-256 hash a generated artifact, archive an immutable receipt, and advance resumable state."""
    return record_receipt(
        Path(project_dir).expanduser(),
        artifact_id=artifact_id,
        stage=stage,
        tool=tool,
        model=model,
        rel_file_path=rel_file_path,
        prompt_text=prompt_text,
        duration_sec=duration_sec,
        notes=notes,
    )


@_direct
def studio_record_failure(project_dir: str, artifact_id: str, reason: str) -> dict[str, Any]:
    """Record a rejected generation attempt against the bounded retry cap for an artifact."""
    return record_attempt_failure(Path(project_dir).expanduser(), artifact_id, reason)


@_direct
def studio_ingest_downloads(
    project_dir: str,
    source_path: str,
    artifact_id: str,
    stage: str,
    tool: str,
    model: str,
    dest_rel_path: str,
    prompt_text: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Atomically ingest a file downloaded from Flow, Pomelli, Flow Music, or Genie into its canonical slot."""
    return ingest_downloaded_file(
        Path(project_dir).expanduser(),
        source_path=Path(source_path).expanduser(),
        artifact_id=artifact_id,
        stage=stage,
        tool=tool,
        model=model,
        dest_rel_path=dest_rel_path,
        prompt_text=prompt_text,
        notes=notes,
    )


@_direct
def studio_check_cast_drift(project_dir: str, shot_id: str | None = None) -> dict[str, Any]:
    """Run Gate 2: verify SHA-256 cast refs, extract all 3 keyframes, check stability, and persist verdict."""
    return run_cast_drift_gate(Path(project_dir).expanduser(), shot_id=shot_id)


@_direct
def studio_render_hyperframes(
    project_dir: str,
    mode: str = "endcard",
    output_rel: str | None = None,
    prefer_hyperframes: bool = True,
) -> dict[str, Any]:
    """Render deterministic commercial shots (mode: 'endcard' for shot_08 or 'brand_reveal' for shot_07)."""
    pdir = Path(project_dir).expanduser()
    if mode == "brand_reveal":
        return render_brand_reveal_video(pdir, output_rel=output_rel)
    if mode == "endcard":
        return render_endcard_video(pdir, output_rel=output_rel, prefer_hyperframes=prefer_hyperframes)
    return {"ok": False, "error": f"Unknown mode '{mode}' (expected 'endcard' or 'brand_reveal')."}


@_direct
def studio_master_av(
    project_dir: str,
    output_rel: str = "exports/master.mp4",
    allow_no_score: bool = False,
) -> dict[str, Any]:
    """Deterministically normalize all shots, mix verified score, and master to -14.0 LUFS."""
    return master_commercial(
        Path(project_dir).expanduser(),
        output_rel=output_rel,
        allow_no_score=allow_no_score,
    )


@_direct
def studio_verify_all(project_dir: str, master_rel: str = "exports/master.mp4") -> dict[str, Any]:
    """Run all 6 fail-closed reliability gates and bind exports/gates.json to live SHA-256 fingerprint."""
    return run_all_gates(Path(project_dir).expanduser(), master_rel=master_rel)


@_direct
def studio_review_step(
    project_dir: str,
    artifact_id: str,
    approved: bool,
    feedback: str = "",
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Record SHA-256-bound user approval or creative direction feedback for a produced artifact."""
    return record_user_review(
        Path(project_dir).expanduser(),
        artifact_id=artifact_id,
        approved=approved,
        feedback=feedback,
        expected_sha256=expected_sha256,
    )


@_direct
def studio_set_mode(project_dir: str, execution_mode: str) -> dict[str, Any]:
    """Switch a project seamlessly between 'director' (interactive review) and 'autopilot' (end-to-end) mode."""
    return set_execution_mode(Path(project_dir).expanduser(), execution_mode)


@_direct
def studio_record_control(action: str = "status") -> dict[str, Any]:
    """Control macOS Recordly.app cleanly (action: status | open | toggle)."""
    return control_recordly(action)


@_direct
def studio_verify_copyright(project_dir: str) -> dict[str, Any]:
    """Gate 7: fail-closed scan of manifests, prompts, titles, dialogue and audio receipts for franchise IP
    (Batman, Marvel, Spider-Man, Disney, Star Wars, ...) and unlicensed music. Not legal clearance."""
    return verify_copyright(Path(project_dir).expanduser())


@_direct
def studio_watch_downloads(
    project_dir: str,
    downloads_dir: str | None = None,
    since_hours: float = 24.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy new Flow .mp4, Flow Music audio, Genie clips and Stitch exports from ~/Downloads into assets/,
    ffprobe-verified with SHA-256 receipts. Never moves or deletes the user's files. Idempotent."""
    return watch_downloads(
        Path(project_dir).expanduser(), downloads_dir=downloads_dir, since_hours=since_hours, dry_run=dry_run
    )


@_direct
def studio_export_desktop(
    project_dir: str,
    master_rel: str | None = None,
    thumbnail_rel: str | None = None,
    dest_root: str | None = None,
    overwrite: bool = False,
    allow_unverified: bool = False,
) -> dict[str, Any]:
    """Package a VERIFIED master (gates.json or fresh receipt + Gate 7) with thumbnail, .srt captions,
    SEO.md and PACKAGE.json into ~/Desktop/<project_id>-Launch-Package/. Refuses unverified masters."""
    return export_desktop(
        Path(project_dir).expanduser(),
        dest_root=dest_root,
        master_rel=master_rel,
        thumbnail_rel=thumbnail_rel,
        overwrite=overwrite,
        allow_unverified=allow_unverified,
    )


@_direct
def studio_render_short_reel(
    project_dir: str,
    avatar_rel: str,
    top_rel: str | None = None,
    captions_rel: str | None = None,
    music_rel: str | None = None,
    output_rel: str = "exports/reel_9x16.mp4",
    tail_sec: float = 3.5,
    target_lufs: float = -13.0,
) -> dict[str, Any]:
    """Render a 1080x1920 60 fps Short/Reel: avatar bottom (native voice kept, never stretched), motion
    graphics top, UI-safe burned-in captions (Hindi shaped), ducked music, two-pass -13 LUFS."""
    return render_short_reel(
        Path(project_dir).expanduser(),
        avatar_rel=avatar_rel,
        top_rel=top_rel,
        captions_rel=captions_rel,
        music_rel=music_rel,
        output_rel=output_rel,
        tail_sec=tail_sec,
        target_lufs=target_lufs,
    )


@_direct
def studio_movie_init(
    project_dir: str,
    project_id: str | None = None,
    template: str = "rudra-monsoon-vigilante",
    format: str = "long",
    force: bool = False,
) -> dict[str, Any]:
    """Scaffold a movie project. template="blank" starts your own film (one empty shot, no cast); the default
    is the original RUDRA sample (4 characters, 8 shots, en-IN + Hindi), plus a copy-paste PROMPTS.md."""
    return write_movie_project(
        Path(project_dir).expanduser(), project_id=project_id, template=template, fmt=format, force=force
    )


@_direct
def studio_movie_status(project_dir: str) -> dict[str, Any]:
    """Report Cast Vault refs, SHA-256-verified shots, missing music stems, and the next concrete action."""
    return movie_status(Path(project_dir).expanduser())


@_direct
def studio_movie_cast_check(project_dir: str) -> dict[str, Any]:
    """Gate 2 for movies: per-character drift contact strips and palette coherence across every shot."""
    return run_movie_cast_check(Path(project_dir).expanduser())


@_direct
def studio_movie_mix(
    project_dir: str,
    format: str | None = None,
    output_rel: str = "exports/movie_master.mp4",
    duck_impacts: bool = True,
) -> dict[str, Any]:
    """Stitch verified shots + character dialogue + SFX + sidechain-ducked Flow Music stems + visual tail;
    master to -14 LUFS (long) / -13 LUFS (short); writes per-language .srt captions. duck_impacts also ducks
    and high-passes the music under impacts (manifest audio.impacts and detected transients)."""
    return movie_mix(Path(project_dir).expanduser(), fmt=format, output_rel=output_rel, duck_impacts=duck_impacts)


def all_tool_names() -> frozenset[str]:
    """Every MCP tool name (hand-written and registry), without building a server."""
    return frozenset([fn.__name__ for fn in _DIRECT_TOOLS] + [spec.name for spec in load_all()])


def build_server(keep: frozenset[str] | None = None, *, profile: str = tool_profiles.ALL) -> MCPServer:
    """A server listing ``keep`` (None = every tool). A trimmed server also gets the catalog tools."""
    instructions = INSTRUCTIONS
    if keep is not None:
        listed = len(keep & all_tool_names())
        instructions += (
            f" This server runs the '{profile}' tool profile: {listed} of {len(all_tool_names())} studio tools are "
            "listed. To use any other tool, find it with studio_tools_find, read its arguments with "
            "studio_tool_schema and run it with studio_tool_call; the same approvals and gates apply."
        )
    server = MCPServer("antigravity-studio", instructions=instructions)
    for fn in _DIRECT_TOOLS:
        if keep is None or fn.__name__ in keep:
            server.add_tool(fn)
    register_mcp(server, keep)  # v0.3+ registry tools: identical to their `agstudio ... --json` CLI commands
    if keep is not None:
        add_catalog_tools(server, full=lambda: mcp, listed=keep)
    return server


mcp = build_server()  # every tool: the default server and the one the catalog calls through


def run_mcp_server(profile: str | None = None) -> None:
    """Start the MCP server over stdio. ``profile`` (or AGSTUDIO_MCP_PROFILE) trims the tool list."""
    raw = tool_profiles.selected_raw(profile)
    keep = tool_profiles.resolve_for(raw, all_tool_names())  # UnknownProfile is raised before stdout is used
    os.environ[tool_profiles.ENV_VAR] = tool_profiles.canonical(raw)  # studio_doctor reports what is running
    server = mcp if keep is None else build_server(keep, profile=tool_profiles.canonical(raw))
    server.run(transport="stdio")
