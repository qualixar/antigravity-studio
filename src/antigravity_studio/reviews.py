"""Pure Director Mode vs Autopilot Mode creative review logic (SHA-256 bound, immutable)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio.hashing import safe_resolve_inside
from antigravity_studio.provenance import artifact_review_digest

VALID_EXECUTION_MODES = frozenset({"director", "autopilot"})

REVIEW_HINTS: dict[str, str] = {
    "research": "brand tone, story arc, cultural grounding, and key themes",
    "brand_dna": "product silhouette, bag design, material finish, lighting, and hero framing",
    "website": "layout hierarchy, typography, palette balance, and product showcase",
    "cast": "facial likeness, wardrobe, bag design/proportion, and studio lighting",
    "shot": "framing, camera move, lighting mood, pacing, and character/prop consistency",
    "score": "music mood, instrumentation, tempo arc, and emotional build",
    "master": "overall pacing, shot transitions, audio mix balance, and final visual breathing tail",
}


def get_execution_mode(manifest: dict[str, Any]) -> str:
    """Return active execution mode ('director' default for backwards compatibility with older manifests)."""
    mode = manifest.get("execution_mode", "director")
    return mode if mode in VALID_EXECUTION_MODES else "director"


def artifact_review_status(state: dict[str, Any], artifact_id: str) -> tuple[str, dict[str, Any] | None]:
    """Return ('missing' | 'pending' | 'approved' | 'changes_requested', review_record) bound to canonical digest."""
    rec = state.get("receipts", {}).get(artifact_id)
    if not isinstance(rec, dict) or not rec.get("sha256"):
        return "missing", None

    expected_digest = artifact_review_digest(rec)
    rev = state.get("reviews", {}).get(artifact_id)
    if not isinstance(rev, dict):
        return "pending", None

    if rev.get("sha256") != expected_digest:
        return "pending", rev

    status = str(rev.get("status", "pending"))
    if status not in ("approved", "changes_requested"):
        return "pending", rev
    return status, rev


def find_pending_change_requests(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Return all artifacts whose current receipt digest is marked changes_requested."""
    pending: list[dict[str, Any]] = []
    for aid in sorted(state.get("receipts", {}).keys()):
        status, rev = artifact_review_status(state, aid)
        if status == "changes_requested" and isinstance(rev, dict):
            pending.append(
                {
                    "artifact_id": aid,
                    "sha256": str(rev.get("sha256", "")),
                    "feedback": str(rev.get("feedback", "")),
                    "reviewed_at": str(rev.get("reviewed_at", "")),
                }
            )
    return pending


def build_review_record(
    prev_review: Any,
    *,
    approved: bool,
    feedback: str,
    sha256: str,
    reviewed_at: str,
) -> dict[str, Any]:
    """Build a new immutable review record preserving prior feedback history."""
    prev_history: list[dict[str, Any]] = []
    if isinstance(prev_review, dict) and isinstance(prev_review.get("feedback_history"), list):
        prev_history = [dict(item) for item in prev_review["feedback_history"] if isinstance(item, dict)]

    clean_feedback = feedback.strip()
    status = "approved" if approved else "changes_requested"
    entry = {
        "status": status,
        "feedback": clean_feedback,
        "sha256": sha256,
        "reviewed_at": reviewed_at,
    }
    return {
        **entry,
        "feedback_history": [*prev_history, entry],
    }


def build_director_review_step(
    project_dir: Path,
    state: dict[str, Any],
    manifest: dict[str, Any],
    *,
    artifact_id: str,
    stage: str,
    rel_path: str,
    generate_step: dict[str, Any],
    extra: dict[str, Any] | None = None,
    only_if_changes_requested: bool = False,
) -> dict[str, Any] | None:
    """Return an await_user_review or regenerate_with_feedback step in Director Mode, or None to advance."""
    if get_execution_mode(manifest) != "director":
        return None

    rev_status, rev_obj = artifact_review_status(state, artifact_id)
    if rev_status == "approved":
        return None
    if only_if_changes_requested and rev_status != "changes_requested":
        return None

    abs_path = str(safe_resolve_inside(project_dir, rel_path))
    rec = state.get("receipts", {}).get(artifact_id)
    current_sha = artifact_review_digest(rec) if isinstance(rec, dict) else ""
    feedback_history = (
        [dict(item) for item in rev_obj["feedback_history"] if isinstance(item, dict)]
        if isinstance(rev_obj, dict) and isinstance(rev_obj.get("feedback_history"), list)
        else []
    )

    if rev_status == "changes_requested":
        feedback_text = str(rev_obj.get("feedback", "")) if isinstance(rev_obj, dict) else ""
        regen_payload: dict[str, Any] = {
            **generate_step,
            "ok": True,
            "done": False,
            "execution_mode": "director",
            "action": "regenerate_with_feedback",
            "review_status": "changes_requested",
            "artifact_id": artifact_id,
            "stage": stage,
            "rel_path": rel_path,
            "abs_path": abs_path,
            "sha256": current_sha,
            "artifact_sha256": current_sha,
            "creative_revision": int(state.get("creative_revisions", {}).get(artifact_id, 0)),
            "feedback": feedback_text,
            "feedback_history": feedback_history,
            "instruction": (
                f"User requested creative changes on '{artifact_id}' ({rel_path}): "
                f'"{feedback_text}". Apply this direction, regenerate {rel_path}, and record a fresh receipt.'
            ),
        }
        if extra:
            regen_payload = {**regen_payload, **extra}
        return regen_payload

    hint = REVIEW_HINTS.get(stage, "creative quality, brand alignment, and visual polish")
    payload: dict[str, Any] = {
        "ok": True,
        "done": False,
        "execution_mode": "director",
        "action": "await_user_review",
        "review_status": "pending",
        "stage": stage,
        "artifact_id": artifact_id,
        "rel_path": rel_path,
        "abs_path": abs_path,
        "output_path": rel_path,
        "sha256": current_sha,
        "artifact_sha256": current_sha,
        "creative_revision": int(state.get("creative_revisions", {}).get(artifact_id, 0)),
        "feedback_history": feedback_history,
        "review_prompt": (
            f"Show {rel_path} ({abs_path}, sha256={current_sha}) to the user for creative review. "
            f"Ask whether to approve '{artifact_id}' or request changes ({hint}). "
            f"Record their decision via studio_review_step(project_dir, artifact_id='{artifact_id}', "
            f"approved=True, expected_sha256='{current_sha}') or approved=False with creative feedback."
        ),
        "instruction": (
            f"Director Mode pause: present '{artifact_id}' ({rel_path}) to the user for approval or creative direction "
            f"({hint}), then call studio_review_step / `agstudio review --expected-sha256 {current_sha}`."
        ),
    }
    if extra:
        payload = {**payload, **extra}
    return payload
