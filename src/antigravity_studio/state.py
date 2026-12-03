"""Locked, content-hashed resumable state machine with fingerprint-bound gate verification."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import (
    commit_staged_file,
    project_lock,
    read_json,
    safe_resolve_inside,
    sha256_file,
    sha256_text,
    stage_file_copy,
    utc_now_iso,
    validate_artifact_id,
    write_json_atomic,
)
from antigravity_studio.manifest import validate_against_schema, validate_manifest
from antigravity_studio.provenance import (
    EXPECTED_GATE_IDS,
    STATE_FILENAME,
    VALID_RECEIPT_STAGES,
    artifact_review_digest,
    artifact_valid_on_disk,
    compute_companion_hashes,
    compute_input_fingerprint,
    derive_effective_stage,
    expected_master_upstream_hashes,
    find_manifest_shot,
    invalidate_gates_report,
    load_manifest_if_present,
    load_state,
    master_receipt_is_fresh,
    project_max_retries,
    save_state,
    shot_drift_passed,
    shot_drift_verdict_status,
    total_attempts,
)
from antigravity_studio.reviews import (
    VALID_EXECUTION_MODES,
    artifact_review_status,
    build_review_record,
    find_pending_change_requests,
    get_execution_mode,
)
from antigravity_studio.scheduler import (
    compute_next_step_locked,
    gates_report_is_fresh_and_valid_locked,
)

__all__ = [
    "EXPECTED_GATE_IDS",
    "STATE_FILENAME",
    "artifact_valid_on_disk",
    "compute_input_fingerprint",
    "compute_next_step",
    "gates_report_is_fresh_and_valid",
    "ingest_downloaded_file",
    "invalidate_gates_report",
    "load_state",
    "master_receipt_is_fresh",
    "record_attempt_failure",
    "record_receipt",
    "record_shot_gate_verdict",
    "record_user_review",
    "save_state",
    "set_execution_mode",
    "shot_drift_passed",
    "shot_drift_verdict_status",
    "summarize_status",
    "total_attempts",
]


def record_attempt_failure(project_dir: Path, artifact_id: str, reason: str) -> dict[str, Any]:
    """Increment bounded retry counter on an un-receipted/rejected generation attempt."""
    try:
        aid = validate_artifact_id(artifact_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    with project_lock(project_dir):
        try:
            state = load_state(project_dir)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": str(exc)}
        prev = int(state.get("failed_attempts", {}).get(aid, 0))
        next_failed = {**state.get("failed_attempts", {}), aid: prev + 1}
        next_state = {**state, "failed_attempts": next_failed}
        invalidate_gates_report(project_dir)
        save_state(project_dir, next_state)
        return {
            "ok": True,
            "artifact_id": aid,
            "total_attempts": total_attempts(next_state, aid),
            "reason": reason,
        }


def record_shot_gate_verdict(
    project_dir: Path,
    *,
    shot_id: str,
    shot_sha256: str,
    passed: bool,
    details: dict[str, Any],
    cast_ref_hashes: dict[str, str] | None = None,
) -> None:
    """Persist per-shot Gate 2 drift verdict bound to exact shot SHA-256 and cast_ref_hashes."""
    sid = validate_artifact_id(shot_id)
    with project_lock(project_dir):
        state = load_state(project_dir)
        verdict: dict[str, Any] = {
            "shot_sha256": shot_sha256,
            "cast_ref_hashes": dict(sorted(cast_ref_hashes.items())) if isinstance(cast_ref_hashes, dict) else {},
            "passed": bool(passed),
            "checked_at": utc_now_iso(),
            "details": details,
        }
        next_gates = {**state.get("shot_gates", {}), sid: verdict}
        save_state(project_dir, {**state, "shot_gates": next_gates})


def _record_receipt_locked(
    project_dir: Path,
    *,
    artifact_id: str,
    stage: str,
    tool: str,
    model: str,
    rel_file_path: str,
    prompt_text: str = "",
    duration_sec: float | None = None,
    notes: str = "",
    staged_path: Path | None = None,
    upstream_hashes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Core receipt writer assuming caller ALREADY holds project_lock(project_dir)."""
    try:
        aid = validate_artifact_id(artifact_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        target = safe_resolve_inside(project_dir, rel_file_path)
        raw_target = project_dir / Path(rel_file_path)
        if raw_target.is_symlink():
            return {"ok": False, "error": f"Refusing symlink artifact target: {rel_file_path}"}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    source_file = staged_path if staged_path is not None else target
    if not source_file.is_file():
        return {
            "ok": False,
            "error": f"Artifact file does not exist: {rel_file_path}",
            "next_step": f"Generate or ingest {rel_file_path} before recording its receipt.",
        }

    try:
        state = load_state(project_dir)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": str(exc)}

    if stage not in VALID_RECEIPT_STAGES:
        return {"ok": False, "error": f"Invalid stage '{stage}' for artifact receipt."}

    manifest = load_manifest_if_present(project_dir)
    effective_stage = derive_effective_stage(manifest, aid, stage)

    if effective_stage == "shot":
        max_retries = project_max_retries(project_dir, manifest=manifest)
        if total_attempts(state, aid) >= max_retries + 1:
            return {
                "ok": False,
                "error": f"{aid} reached bounded retry cap ({max_retries}). Human director review required.",
                "stage": "human_escalation",
            }

    prev_recorded = int(state.get("retries", {}).get(aid, 0))
    attempt = prev_recorded + 1
    file_sha = sha256_file(source_file)
    file_bytes = source_file.stat().st_size

    receipt: dict[str, Any] = {
        "schema_version": "1.0.0",
        "artifact_id": aid,
        "stage": effective_stage,
        "tool": tool,
        "model": model,
        "file_path": Path(rel_file_path).as_posix().lstrip("./"),
        "sha256": file_sha,
        "bytes": file_bytes,
        "duration_sec": duration_sec,
        "prompt_sha256": sha256_text(prompt_text) if prompt_text else "",
        "attempt": attempt,
        "notes": notes,
        "recorded_at": utc_now_iso(),
    }

    companions = compute_companion_hashes(project_dir, aid)
    if companions:
        receipt["companion_hashes"] = companions

    resolved_upstream = upstream_hashes
    if resolved_upstream is None and aid == "master_commercial":
        resolved_upstream = expected_master_upstream_hashes(manifest, state)
    if isinstance(resolved_upstream, dict) and resolved_upstream:
        receipt["upstream_hashes"] = dict(sorted(resolved_upstream.items()))

    prev_review = state.get("reviews", {}).get(aid)
    candidate_digest = artifact_review_digest(receipt)
    if (
        isinstance(prev_review, dict)
        and prev_review.get("status") == "changes_requested"
        and prev_review.get("sha256") == candidate_digest
    ):
        return {
            "ok": False,
            "code": "unchanged_rejected_artifact",
            "artifact_id": aid,
            "sha256": candidate_digest,
            "feedback": str(prev_review.get("feedback", "")),
            "error": (
                f"Artifact '{aid}' matches the exact SHA-256 ({candidate_digest[:12]}) rejected in Director Mode. "
                "Generate new output applying user feedback before recording a receipt."
            ),
        }

    errors = validate_against_schema(receipt, "shot.receipt.schema.json")
    if errors:
        return {"ok": False, "error": "Receipt failed schema contract", "issues": errors}

    if staged_path is not None:
        commit_staged_file(staged_path, target)

    receipts_root = project_dir / "receipts"
    history_path = safe_resolve_inside(receipts_root / "history", f"{aid}_v{attempt}.receipt.json")
    current_path = safe_resolve_inside(receipts_root, f"{aid}.receipt.json")

    write_json_atomic(history_path, receipt)
    write_json_atomic(current_path, receipt)

    rev_map = state.get("revision_attempts", {})
    prev_rev_attempts = int(rev_map[aid]) if aid in rev_map else prev_recorded
    next_shot_gates = {k: v for k, v in state.get("shot_gates", {}).items() if k != aid}
    next_state = {
        **state,
        "receipts": {**state.get("receipts", {}), aid: receipt},
        "retries": {**state.get("retries", {}), aid: attempt},
        "revision_attempts": {**rev_map, aid: prev_rev_attempts + 1},
        "failed_attempts": {**state.get("failed_attempts", {}), aid: 0},
        "shot_gates": next_shot_gates,
    }
    invalidate_gates_report(project_dir)
    save_state(project_dir, next_state)

    return {
        "ok": True,
        "receipt": receipt,
        "receipt_path": str(current_path.resolve()),
        "history_path": str(history_path.resolve()),
    }


def record_receipt(
    project_dir: Path,
    *,
    artifact_id: str,
    stage: str,
    tool: str,
    model: str,
    rel_file_path: str,
    prompt_text: str = "",
    duration_sec: float | None = None,
    notes: str = "",
    upstream_hashes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Hash an existing project artifact under project lock, archive an immutable receipt, and advance state."""
    with project_lock(project_dir):
        return _record_receipt_locked(
            project_dir,
            artifact_id=artifact_id,
            stage=stage,
            tool=tool,
            model=model,
            rel_file_path=rel_file_path,
            prompt_text=prompt_text,
            duration_sec=duration_sec,
            notes=notes,
            upstream_hashes=upstream_hashes,
        )


def ingest_downloaded_file(
    project_dir: Path,
    *,
    source_path: Path,
    artifact_id: str,
    stage: str,
    tool: str,
    model: str,
    dest_rel_path: str,
    prompt_text: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Stage, pre-validate, and atomically commit a downloaded artifact under a single project lock."""
    try:
        validate_artifact_id(artifact_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    with project_lock(project_dir):
        try:
            dest = safe_resolve_inside(project_dir, dest_rel_path)
            raw_dest = project_dir / Path(dest_rel_path)
            if raw_dest.is_symlink():
                return {"ok": False, "error": f"Refusing symlink destination: {dest_rel_path}"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        if not source_path.is_file():
            return {
                "ok": False,
                "error": f"Source download not found: {source_path}",
                "next_step": "Verify the file finished downloading in Chrome before ingesting.",
            }

        staged = stage_file_copy(source_path, dest.parent, prefix=f".{dest.name}.")
        try:
            return _record_receipt_locked(
                project_dir,
                artifact_id=artifact_id,
                stage=stage,
                tool=tool,
                model=model,
                rel_file_path=dest_rel_path,
                prompt_text=prompt_text,
                notes=notes or f"Ingested from {source_path.name}",
                staged_path=staged,
            )
        finally:
            with contextlib.suppress(OSError):
                if staged.exists():
                    staged.unlink()


def record_user_review(
    project_dir: Path,
    *,
    artifact_id: str,
    approved: bool,
    feedback: str = "",
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Record SHA-256-bound user approval or creative direction feedback for a produced artifact."""
    from antigravity_studio import manifest_router

    routed = manifest_router.route(
        "review_step", project_dir, artifact_id=artifact_id, approved=approved, feedback=feedback,
        expected_sha256=expected_sha256,
    )
    if routed is not None:
        return routed
    try:
        aid = validate_artifact_id(artifact_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    if not isinstance(approved, bool):
        return {"ok": False, "error": "approved must be a boolean."}
    if not approved and not str(feedback).strip():
        return {"ok": False, "error": "Feedback is required when requesting changes (approved=False)."}

    with project_lock(project_dir):
        try:
            state = load_state(project_dir)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": str(exc)}

        manifest = load_manifest_if_present(project_dir)
        rec = state.get("receipts", {}).get(aid)
        if not isinstance(rec, dict) or not rec.get("file_path") or not rec.get("sha256"):
            return {
                "ok": False,
                "error": f"No recorded receipt found for artifact '{aid}'. Produce and record it before reviewing.",
            }
        rel_path = str(rec["file_path"])
        if not artifact_valid_on_disk(project_dir, state, aid, rel_path):
            return {
                "ok": False,
                "error": f"Artifact '{aid}' ({rel_path}) is missing or modified on disk since its receipt.",
            }

        if aid == "master_commercial" and manifest is not None and not master_receipt_is_fresh(project_dir, state, manifest):
            return {
                "ok": False,
                "code": "stale_master_artifact",
                "artifact_id": aid,
                "error": "Master commercial is stale because upstream shots or score changed. Re-master before reviewing.",
            }

        current_sha = artifact_review_digest(rec)
        if expected_sha256 is not None and str(expected_sha256).strip() != current_sha:
            return {
                "ok": False,
                "code": "stale_review_target",
                "artifact_id": aid,
                "expected_sha256": str(expected_sha256).strip(),
                "current_sha256": current_sha,
                "error": (
                    f"Stale review target for '{aid}': expected SHA-256 {str(expected_sha256).strip()[:12]}, "
                    f"but current artifact digest is {current_sha[:12]}."
                ),
            }

        is_shot = find_manifest_shot(manifest, aid) is not None or rec.get("stage") == "shot"
        if is_shot and shot_drift_verdict_status(state, aid, manifest=manifest) != "passed":
            return {
                "ok": False,
                "code": "shot_drift_unverified",
                "artifact_id": aid,
                "error": (
                    f"Cannot review shot '{aid}' before Gate 2 cast drift verification passes "
                    "for its current SHA-256 and cast references."
                ),
            }

        now = utc_now_iso()
        prev_review = state.get("reviews", {}).get(aid)
        review_rec = build_review_record(
            prev_review,
            approved=approved,
            feedback=str(feedback),
            sha256=current_sha,
            reviewed_at=now,
        )
        next_state: dict[str, Any] = {
            **state,
            "reviews": {**state.get("reviews", {}), aid: review_rec},
        }
        if not approved:
            prev_crev = int(state.get("creative_revisions", {}).get(aid, 0))
            next_state = {
                **next_state,
                "creative_revisions": {**state.get("creative_revisions", {}), aid: prev_crev + 1},
                "revision_attempts": {**state.get("revision_attempts", {}), aid: 0},
                "failed_attempts": {**state.get("failed_attempts", {}), aid: 0},
            }
            invalidate_gates_report(project_dir)
        save_state(project_dir, next_state)
        next_step = compute_next_step_locked(project_dir, manifest=manifest, state=next_state)

    return {
        "ok": True,
        "artifact_id": aid,
        "status": review_rec["status"],
        "approved": approved,
        "feedback": review_rec["feedback"],
        "sha256": review_rec["sha256"],
        "artifact_sha256": review_rec["sha256"],
        "creative_revision": int(next_state.get("creative_revisions", {}).get(aid, 0)),
        "reviewed_at": review_rec["reviewed_at"],
        "next_step": next_step,
    }


def set_execution_mode(project_dir: Path, execution_mode: str) -> dict[str, Any]:
    """Switch a project seamlessly between 'director' and 'autopilot' execution modes."""
    if execution_mode not in VALID_EXECUTION_MODES:
        return {
            "ok": False,
            "error": f"Invalid execution_mode '{execution_mode}': expected 'director' or 'autopilot'.",
        }

    manifest_path = project_dir / "studio.manifest.json"
    with project_lock(project_dir):
        if not manifest_path.is_file():
            return {"ok": False, "error": f"Manifest not found: {manifest_path}"}
        try:
            manifest = read_json(manifest_path)
        except (OSError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": f"Invalid manifest JSON: {exc}"}
        if not isinstance(manifest, dict):
            return {"ok": False, "error": "Manifest must be a JSON object."}

        prev_mode = get_execution_mode(manifest)
        updated = {**manifest, "execution_mode": execution_mode}
        mval = validate_manifest(updated)
        if not mval["ok"]:
            return {"ok": False, "error": "Updated manifest failed validation", "issues": mval["issues"]}

        write_json_atomic(manifest_path, updated)
        if prev_mode != execution_mode:
            invalidate_gates_report(project_dir)

        try:
            state = load_state(project_dir)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": str(exc)}

        next_step = compute_next_step_locked(project_dir, manifest=updated, state=state)
        result: dict[str, Any] = {
            "ok": True,
            "project_id": updated["project_id"],
            "previous_mode": prev_mode,
            "execution_mode": execution_mode,
            "next_step": next_step,
        }
        if execution_mode == "autopilot":
            pending_changes = find_pending_change_requests(state)
            result["pending_change_requests"] = pending_changes
            if pending_changes:
                ids = ", ".join(item["artifact_id"] for item in pending_changes)
                result["warning"] = (
                    f"Switched to autopilot with {len(pending_changes)} unresolved Director change request(s): "
                    f"{ids}. Autopilot skips creative reviews unless regenerated or switched back to director."
                )
        return result


def gates_report_is_fresh_and_valid(
    project_dir: Path,
    master_rel: str = "exports/master.mp4",
) -> tuple[bool, dict[str, Any] | None, str]:
    """Verify exports/gates.json exists, matches schema, and matches live snapshot fingerprint under lock."""
    with project_lock(project_dir):
        manifest = load_manifest_if_present(project_dir)
        state = load_state(project_dir)
        return gates_report_is_fresh_and_valid_locked(
            project_dir, manifest=manifest, state=state, master_rel=master_rel
        )


def compute_next_step(project_dir: Path) -> dict[str, Any]:
    """Deterministically compute the exact next incomplete or unverified production stage under lock."""
    from antigravity_studio import manifest_router

    routed = manifest_router.route("next_step", project_dir)
    if routed is not None:
        return routed
    with project_lock(project_dir):
        return compute_next_step_locked(project_dir)


def summarize_status(project_dir: Path) -> dict[str, Any]:
    """Return structured SHA-256 verified artifact summary from one consistent locked snapshot."""
    from antigravity_studio import manifest_router

    routed = manifest_router.route("status", project_dir)
    if routed is not None:
        return routed
    with project_lock(project_dir):
        manifest_path = project_dir / "studio.manifest.json"
        if not manifest_path.is_file():
            return {"ok": False, "error": f"No studio.manifest.json in {project_dir}"}

        try:
            manifest = read_json(manifest_path)
            mval = validate_manifest(manifest)
            if not mval["ok"]:
                return {"ok": False, "error": "Manifest invalid", "issues": mval["issues"]}
            state = load_state(project_dir)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": str(exc)}

        mode = get_execution_mode(manifest)
        master_rec = state.get("receipts", {}).get("master_commercial")
        master_rel = master_rec.get("file_path", "exports/master.mp4") if isinstance(master_rec, dict) else "exports/master.mp4"

        checks = [
            ("research_brief", "research", "brand/research_brief.md"),
            ("pomelli_hero", "brand_dna", "brand/pomelli_hero.png"),
            ("stitch_site", "website", "website/index.html"),
        ]
        for member in manifest["cast"]:
            checks.append((f"cast_{member['id']}", "cast", member["reference_path"]))
        for shot in sorted(manifest["shots"], key=lambda s: int(s["order"])):
            checks.append((shot["id"], "shot", shot["output_path"]))
        checks.append(("score_master", "score", manifest["audio"]["score_path"]))
        checks.append(("master_commercial", "master", master_rel))

        items: list[dict[str, Any]] = []
        ready = 0
        for aid, stage, rel in checks:
            valid = (
                master_receipt_is_fresh(project_dir, state, manifest)
                if aid == "master_commercial"
                else artifact_valid_on_disk(project_dir, state, aid, rel)
            )
            if valid:
                ready += 1
            rec = state.get("receipts", {}).get(aid)
            rev_status, rev_obj = artifact_review_status(state, aid)
            item: dict[str, Any] = {
                "artifact_id": aid,
                "stage": stage,
                "path": rel,
                "verified": valid,
                "sha256_prefix": (rec.get("sha256", "")[:12] if isinstance(rec, dict) else None),
                "attempts": total_attempts(state, aid),
                "review_status": rev_status,
            }
            if rev_status == "changes_requested" and isinstance(rev_obj, dict):
                item["review_feedback"] = rev_obj.get("feedback", "")
            if stage == "shot":
                item["drift_gate_passed"] = shot_drift_passed(state, aid, manifest=manifest)
            items.append(item)

        next_step = compute_next_step_locked(project_dir, manifest=manifest, state=state)
        return {
            "ok": True,
            "project_id": manifest["project_id"],
            "title": manifest["title"],
            "execution_mode": mode,
            "completed_artifacts": ready,
            "total_artifacts": len(checks),
            "next_step": next_step,
            "artifacts": items,
        }
