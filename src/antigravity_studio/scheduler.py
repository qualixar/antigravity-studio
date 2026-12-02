"""Deterministic production stage scheduler and snapshot-consistent gate report validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import read_json, sha256_file
from antigravity_studio.manifest import validate_against_schema, validate_manifest
from antigravity_studio.provenance import (
    EXPECTED_GATE_IDS,
    artifact_valid_on_disk,
    compute_input_fingerprint_from_snapshot,
    load_state,
    master_receipt_is_fresh,
    shot_drift_verdict_status,
    total_attempts,
)
from antigravity_studio.reviews import build_director_review_step, get_execution_mode


def gates_report_is_fresh_and_valid_locked(
    project_dir: Path,
    *,
    manifest: dict[str, Any] | None,
    state: dict[str, Any],
    master_rel: str = "exports/master.mp4",
) -> tuple[bool, dict[str, Any] | None, str]:
    """Verify exports/gates.json against one consistent (manifest, state) snapshot."""
    gates_path = project_dir / "exports" / "gates.json"
    if not gates_path.is_file():
        return False, None, "gates.json missing"
    try:
        report = read_json(gates_path)
    except (OSError, json.JSONDecodeError) as exc:
        return False, None, f"gates.json unreadable: {exc}"

    schema_errs = validate_against_schema(report, "gates.report.schema.json")
    if schema_errs:
        return False, report, f"gates.json schema invalid: {schema_errs[0]}"

    gate_ids = {g["gate_id"] for g in report["gates"]}
    if gate_ids != EXPECTED_GATE_IDS:
        return False, report, "gates.json does not contain all 6 required distinct gate IDs"

    computed_overall = all(bool(g["passed"]) for g in report["gates"])
    if bool(report["overall_pass"]) != computed_overall:
        return False, report, "gates.json overall_pass disagrees with individual gate verdicts"

    expected_fp = compute_input_fingerprint_from_snapshot(
        project_dir, manifest=manifest, state=state, master_rel=master_rel
    )
    if report.get("input_fingerprint") != expected_fp:
        return False, report, "gates.json is stale (inputs, reviews, or master changed since verification)"

    g6 = next((g for g in report["gates"] if g["gate_id"] == "gate_6_contact_sheet"), None)
    recorded_sheet_sha = g6.get("metrics", {}).get("sheet_sha256") if isinstance(g6, dict) else None
    if recorded_sheet_sha:
        sheet_path = project_dir / "exports" / "gates-sheet.jpg"
        if not sheet_path.is_file() or sha256_file(sheet_path) != recorded_sheet_sha:
            return False, report, "exports/gates-sheet.jpg missing or modified since verification"

    return True, report, "fresh"


def _shot_driver_route(shot: dict[str, Any]) -> tuple[str, str | None]:
    tool = shot["tool"]
    if tool == "hyperframes_endcard":
        return "hyperframes_endcard_local", None
    if tool == "pomelli_stitch_hyperframes":
        return "hyperframes_brand_reveal_local", None
    if tool == "gemini_api_video":
        return "gemini_api_cli", None
    if tool == "project_genie":
        return "chrome_devtools_mcp", "https://labs.google/projectgenie"
    return "chrome_devtools_mcp", "https://flow.google.com/"


def _score_driver_route(audio_cfg: dict[str, Any]) -> tuple[str, str | None, str]:
    stool = audio_cfg["score_tool"]
    if stool == "gemini_api_lyria":
        return "gemini_api_cli", None, "Generate score via `env -u GEMINI_API_KEY gemini-api music` (requires explicit cost approval) and record receipt."
    if stool == "local_wav":
        return "local_file", None, f"Place your approved local score WAV at {audio_cfg['score_path']} and record its SHA-256 receipt."
    return "chrome_devtools_mcp", "https://www.flowmusic.app/", f"Compose the 60s score in Google Flow Music, export WAV to {audio_cfg['score_path']}, and record receipt."


def _stage_artifact_step(
    project_dir: Path,
    state: dict[str, Any],
    manifest: dict[str, Any],
    *,
    artifact_id: str,
    stage: str,
    rel_path: str,
    generate_step: dict[str, Any],
) -> dict[str, Any] | None:
    if not artifact_valid_on_disk(project_dir, state, artifact_id, rel_path):
        return generate_step
    return build_director_review_step(
        project_dir,
        state,
        manifest,
        artifact_id=artifact_id,
        stage=stage,
        rel_path=rel_path,
        generate_step=generate_step,
    )


def _evaluate_shot_step(
    project_dir: Path,
    state: dict[str, Any],
    manifest: dict[str, Any],
    shot: dict[str, Any],
    *,
    mode: str,
    max_retries: int,
) -> dict[str, Any] | None:
    sid = shot["id"]
    rel = shot["output_path"]
    attempts = total_attempts(state, sid)
    driver, url = _shot_driver_route(shot)
    shot_step = {
        "ok": True, "done": False, "execution_mode": mode,
        "stage": "shot", "artifact_id": sid, "driver": driver,
        "tool": shot["tool"], "model": shot["model"], "url": url,
        "output_path": rel, "duration_sec": shot["duration_sec"],
        "era_label": shot["era_label"], "camera": shot["camera"],
        "cast_refs": shot["cast_refs"], "prompt": shot["prompt"],
        "instruction": f"Produce {sid} ({shot['era_label']}, {shot['duration_sec']}s) via {shot['tool']} ({shot['model']}), save to {rel}, and record receipt.",
    }
    if not artifact_valid_on_disk(project_dir, state, sid, rel):
        if attempts >= max_retries + 1:
            return {
                "ok": False, "done": False, "execution_mode": mode,
                "stage": "human_escalation", "artifact_id": sid,
                "error": f"{sid} reached bounded retry cap ({max_retries}). Human director review required.",
            }
        return shot_step

    strip_rel = f"verification/cast_drift/{sid}_strip.jpg"
    extra = {"drift_strip_path": strip_rel} if (project_dir / strip_rel).is_file() else None
    chg = build_director_review_step(
        project_dir, state, manifest,
        artifact_id=sid, stage="shot", rel_path=rel,
        generate_step=shot_step, extra=extra, only_if_changes_requested=True,
    )
    if chg:
        if attempts >= max_retries + 1:
            return {
                "ok": False, "done": False, "execution_mode": mode,
                "stage": "human_escalation", "artifact_id": sid,
                "error": f"{sid} reached bounded retry cap ({max_retries}) within current revision. Human director review required.",
            }
        return chg

    drift_status = shot_drift_verdict_status(state, sid, manifest=manifest)
    if drift_status == "unchecked":
        return {
            "ok": True, "done": False, "execution_mode": mode,
            "stage": "shot_drift_check", "artifact_id": sid,
            "driver": "local_reliability_gates",
            "output_path": strip_rel,
            "instruction": f"Run `agstudio drift <dir> --shot {sid}` (or `studio_check_cast_drift`) to mechanically verify {sid} before advancing.",
        }
    if drift_status == "failed":
        if attempts >= max_retries + 1:
            return {
                "ok": False, "done": False, "execution_mode": mode,
                "stage": "human_escalation", "artifact_id": sid,
                "error": f"{sid} failed Gate 2 drift verification and reached bounded retry cap ({max_retries}). Human director review required.",
            }
        return {
            **shot_step,
            "action": "regenerate_after_drift_failure",
            "drift_failed": True,
            "drift_strip_path": strip_rel if (project_dir / strip_rel).is_file() else None,
            "attempts": attempts,
            "max_attempts": max_retries + 1,
            "instruction": (
                f"{sid} failed Gate 2 cast/prop drift verification. "
                f"Regenerate {rel} (attempt {attempts + 1}/{max_retries + 1}) and record a fresh receipt."
            ),
        }

    return build_director_review_step(
        project_dir, state, manifest,
        artifact_id=sid, stage="shot", rel_path=rel, generate_step=shot_step, extra=extra,
    )


def compute_next_step_locked(
    project_dir: Path,
    *,
    manifest: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute next production step from a single consistent locked snapshot."""
    if manifest is None:
        manifest_path = project_dir / "studio.manifest.json"
        if not manifest_path.is_file():
            return {
                "ok": False, "stage": "init",
                "error": "studio.manifest.json not found",
                "action": "Run `agstudio init <project_dir>` or call `studio_init`.",
            }
        try:
            manifest = read_json(manifest_path)
        except (OSError, json.JSONDecodeError) as exc:
            return {"ok": False, "stage": "validate", "error": f"Invalid manifest JSON: {exc}"}

    mval = validate_manifest(manifest)
    if not mval["ok"]:
        return {"ok": False, "stage": "validate", "error": "Manifest failed validation", "issues": mval["issues"]}

    if state is None:
        try:
            state = load_state(project_dir)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return {"ok": False, "stage": "state_error", "error": str(exc)}

    max_retries = int(manifest.get("max_retries_per_shot", 2))
    mode = get_execution_mode(manifest)

    pre_stages = [
        (
            "research_brief", "research", "brand/research_brief.md",
            {
                "ok": True, "done": False, "execution_mode": mode,
                "stage": "research", "artifact_id": "research_brief",
                "driver": "notebooklm_mcp", "output_path": "brand/research_brief.md",
                "instruction": f"Use notebooklm MCP to research '{manifest['brand'].get('notebooklm_topic', manifest['title'])}' and write grounded brief to brand/research_brief.md, then call studio_record_receipt.",
            },
        ),
        (
            "pomelli_hero", "brand_dna", "brand/pomelli_hero.png",
            {
                "ok": True, "done": False, "execution_mode": mode,
                "stage": "brand_dna", "artifact_id": "pomelli_hero",
                "driver": "chrome_devtools_mcp", "url": "https://labs.google.com/u/0/pomelli/",
                "output_path": "brand/pomelli_hero.png", "prompt": manifest["brand"]["pomelli_brief"],
                "instruction": "Open Pomelli in signed-in Chrome, build Business DNA & Photoshoot hero shot, download, and ingest via studio_ingest_downloads.",
            },
        ),
        (
            "stitch_site", "website", "website/index.html",
            {
                "ok": True, "done": False, "execution_mode": mode,
                "stage": "website", "artifact_id": "stitch_site",
                "driver": "stitch_mcp", "output_path": "website/index.html",
                "prompt": manifest["brand"]["stitch_prompt"],
                "instruction": "Call stitch MCP (create_project -> generate_screen_from_text -> download_file) to save website HTML/screenshot into website/index.html and website/hero.png, then record receipt.",
            },
        ),
    ]
    for aid, stg, rel, step in pre_stages:
        if (pending := _stage_artifact_step(project_dir, state, manifest, artifact_id=aid, stage=stg, rel_path=rel, generate_step=step)):
            return pending

    for member in manifest["cast"]:
        cid = member["id"]
        cast_aid = f"cast_{cid}"
        rel = member["reference_path"]
        cast_step = {
            "ok": True, "done": False, "execution_mode": mode,
            "stage": "cast", "artifact_id": cast_aid,
            "driver": "chrome_devtools_mcp", "url": "https://flow.google.com/",
            "output_path": rel, "prompt": member["master_prompt"],
            "instruction": f"Generate locked Character/Prop Poster for '{member['name']}' in Google Flow, save to {rel}, and record SHA-256 receipt.",
        }
        if (pending := _stage_artifact_step(project_dir, state, manifest, artifact_id=cast_aid, stage="cast", rel_path=rel, generate_step=cast_step)):
            return pending

    for shot in sorted(manifest["shots"], key=lambda s: int(s["order"])):
        if (pending := _evaluate_shot_step(project_dir, state, manifest, shot, mode=mode, max_retries=max_retries)):
            return pending

    score_rel = manifest["audio"]["score_path"]
    driver, url, instr = _score_driver_route(manifest["audio"])
    score_step = {
        "ok": True, "done": False, "execution_mode": mode,
        "stage": "score", "artifact_id": "score_master",
        "driver": driver, "url": url, "output_path": score_rel,
        "prompt": manifest["audio"]["score_prompt"], "instruction": instr,
    }
    if (pending := _stage_artifact_step(project_dir, state, manifest, artifact_id="score_master", stage="score", rel_path=score_rel, generate_step=score_step)):
        return pending

    master_rec = state.get("receipts", {}).get("master_commercial")
    master_rel = master_rec.get("file_path", "exports/master.mp4") if isinstance(master_rec, dict) else "exports/master.mp4"
    master_step = {
        "ok": True, "done": False, "execution_mode": mode,
        "stage": "master", "artifact_id": "master_commercial",
        "driver": "local_ffmpeg_hyperframes", "output_path": "exports/master.mp4",
        "instruction": "Run `agstudio master` (or `studio_master_av`) to stitch shots, mix score, and normalize audio to -14.0 LUFS.",
    }
    if not master_receipt_is_fresh(project_dir, state, manifest):
        return master_step
    if (
        rev := build_director_review_step(
            project_dir, state, manifest,
            artifact_id="master_commercial", stage="master", rel_path=master_rel, generate_step=master_step,
        )
    ):
        return rev

    fresh, report, reason = gates_report_is_fresh_and_valid_locked(
        project_dir, manifest=manifest, state=state, master_rel=master_rel
    )
    if not fresh:
        return {
            "ok": True, "done": False, "execution_mode": mode,
            "stage": "verify", "artifact_id": "gates_report",
            "driver": "local_reliability_gates", "output_path": "exports/gates.json",
            "reason": reason,
            "instruction": "Run `agstudio verify` (or `studio_verify_all`) to execute all 6 mechanical reliability gates and bind exports/gates.json to current SHA-256 inputs.",
        }

    passed = bool(report and report.get("overall_pass"))
    if passed:
        return {
            "ok": True, "done": True, "execution_mode": mode,
            "stage": "complete", "overall_pass": True,
            "gates_path": str((project_dir / "exports" / "gates.json").resolve()),
        }
    failed_gates = [g["gate_id"] for g in (report or {}).get("gates", []) if not g.get("passed")]
    failed_issues = [
        issue for g in (report or {}).get("gates", []) if not g.get("passed") for issue in g.get("issues", [])
    ]
    return {
        "ok": False, "done": False, "execution_mode": mode,
        "stage": "gate_failed", "overall_pass": False,
        "failed_gates": failed_gates, "issues": failed_issues,
        "instruction": f"Resolve failing gate(s) ({', '.join(failed_gates)}) and re-run `agstudio master` / `agstudio verify`.",
        "gates_path": str((project_dir / "exports" / "gates.json").resolve()),
    }
