"""Single stdio MCP server exposing 14 typed, fail-closed Antigravity Studio tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from antigravity_studio.doctor import run_doctor
from antigravity_studio.gates import run_all_gates, run_cast_drift_gate
from antigravity_studio.hashing import read_json
from antigravity_studio.hyperframes_engine import render_brand_reveal_video, render_endcard_video
from antigravity_studio.manifest import validate_manifest, write_starter_project
from antigravity_studio.media import master_commercial
from antigravity_studio.recordly import control_recordly
from antigravity_studio.state import (
    compute_next_step,
    ingest_downloaded_file,
    record_receipt,
    record_user_review,
    set_execution_mode,
    summarize_status,
)

mcp = MCPServer(
    "antigravity-studio",
    instructions=(
        "Zero-drift production studio orchestrator for Google Antigravity and the Google AI Creative Ecosystem "
        "(NotebookLM, Pomelli, Stitch, Flow, Flow Music, Genie 4, HyperFrames, and 6 Reliability Gates). "
        "Supports Director Mode (default, pauses after each artifact for user approval/creative direction) "
        "and Autopilot Mode (end-to-end). Always call studio_next_step to follow the deterministic state machine."
    ),
)


@mcp.tool()
def studio_doctor() -> dict[str, Any]:
    """Check ffmpeg, ffprobe, HyperFrames, live Chrome CDP, Recordly.app, and MCP configs."""
    return run_doctor()


@mcp.tool()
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


@mcp.tool()
def studio_validate(project_dir: str) -> dict[str, Any]:
    """Run Gate 1: validate studio.manifest.json against Draft 2020-12 schema, unique paths, and runtime budget."""
    path = Path(project_dir).expanduser() / "studio.manifest.json"
    if not path.is_file():
        return {"ok": False, "error": f"Manifest not found: {path}"}
    try:
        return validate_manifest(read_json(path))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"Invalid manifest JSON: {exc}"}


@mcp.tool()
def studio_status(project_dir: str) -> dict[str, Any]:
    """Return SHA-256 verified artifact status, per-shot drift checks, and next deterministic step."""
    return summarize_status(Path(project_dir).expanduser())


@mcp.tool()
def studio_next_step(project_dir: str) -> dict[str, Any]:
    """Deterministically return the exact next incomplete or unverified production stage."""
    return compute_next_step(Path(project_dir).expanduser())


@mcp.tool()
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


@mcp.tool()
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


@mcp.tool()
def studio_check_cast_drift(project_dir: str, shot_id: str | None = None) -> dict[str, Any]:
    """Run Gate 2: verify SHA-256 cast refs, extract all 3 keyframes, check stability, and persist verdict."""
    return run_cast_drift_gate(Path(project_dir).expanduser(), shot_id=shot_id)


@mcp.tool()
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


@mcp.tool()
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


@mcp.tool()
def studio_verify_all(project_dir: str, master_rel: str = "exports/master.mp4") -> dict[str, Any]:
    """Run all 6 fail-closed reliability gates and bind exports/gates.json to live SHA-256 fingerprint."""
    return run_all_gates(Path(project_dir).expanduser(), master_rel=master_rel)


@mcp.tool()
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


@mcp.tool()
def studio_set_mode(project_dir: str, execution_mode: str) -> dict[str, Any]:
    """Switch a project seamlessly between 'director' (interactive review) and 'autopilot' (end-to-end) mode."""
    return set_execution_mode(Path(project_dir).expanduser(), execution_mode)


@mcp.tool()
def studio_record_control(action: str = "status") -> dict[str, Any]:
    """Control macOS Recordly.app cleanly (action: status | open | toggle)."""
    return control_recordly(action)


def run_mcp_server() -> None:
    """Start the Antigravity Studio MCP server over stdio."""
    mcp.run(transport="stdio")
