"""One front door for status, next step, review and verify across studio, movie and faceless projects (M7).

``state.py`` and ``gates.py`` ask ``route`` first. A brand-film project (``studio.manifest.json``)
returns None and keeps its original behaviour; movie and faceless projects are handled here, so
they no longer bypass the same receipt, review and gate rules.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from antigravity_studio import stage_graph, vault
from antigravity_studio.derived import derived_receipt_is_fresh
from antigravity_studio.hashing import (
    project_lock,
    read_json,
    safe_resolve_inside,
    utc_now_iso,
    validate_artifact_id,
)
from antigravity_studio.originality import verify_copyright
from antigravity_studio.provenance import (
    artifact_review_digest,
    artifact_valid_on_disk,
    load_state,
    save_state,
)
from antigravity_studio.reviews import build_review_record

STUDIO_MANIFEST = "studio.manifest.json"
CAST_REPORT = "verification/cast_vault/report.json"


def detect(project_dir: Path) -> str:
    """'studio' | 'movie' | 'faceless' | 'none'. A brand-film manifest wins when several are present."""
    root = Path(project_dir).expanduser()
    if (root / STUDIO_MANIFEST).is_file():
        return "studio"
    found = vault.manifest_file(root)
    return found[1] if found else "none"


def route(operation: str, project_dir: Path, **kwargs: Any) -> dict[str, Any] | None:
    """Run ``operation`` for a movie/faceless project, or return None so the caller keeps its studio path."""
    kind = detect(project_dir)
    if kind not in ("movie", "faceless"):
        return None
    handler = {"next_step": next_step, "status": status, "review_step": review_step, "verify_all": verify_all}[operation]
    return handler(Path(project_dir).expanduser(), **kwargs)


# --------------------------------------------------------------------------- status + next step


def status(project_dir: Path, **_: Any) -> dict[str, Any]:
    from antigravity_studio.faceless import faceless_status
    from antigravity_studio.movie import movie_status

    kind = detect(project_dir)
    result = faceless_status(project_dir) if kind == "faceless" else movie_status(project_dir)
    return {**result, "kind": kind, "stage_graph": stage_graph.load_graph(project_dir)["nodes"]}


def _is_done(project_dir: Path, kind: str) -> bool:
    if kind == "movie":
        return derived_receipt_is_fresh(project_dir, "movie_master")
    cuts = vault.load_manifest(project_dir)["cuts"]
    versions = [v for v in cuts["versions"] if v.get("kind") == "final"]
    if not cuts.get("final") or not versions:
        return False
    return derived_receipt_is_fresh(project_dir, f"cut_final_v{versions[-1]['version']}")


def next_step(project_dir: Path, **_: Any) -> dict[str, Any]:
    kind = detect(project_dir)
    current = status(project_dir)
    if not current.get("ok", True) and "next_step" not in current:
        return {"ok": False, "kind": kind, "done": False, "error": current.get("error", "project is not valid"),
                "issues": current.get("issues", [])}
    done = bool(current.get("ok")) and _is_done(project_dir, kind)
    plan = stage_graph.next_actions(project_dir)
    text = "Everything is verified; run `agstudio export-desktop`." if done and kind == "movie" else current["next_step"]
    return {"ok": True, "kind": kind, "done": done, "action": "done" if done else "do_next_step", "next_step": text,
            "instruction": text, "stage_plan": plan["next"]}


# --------------------------------------------------------------------------- review


def _movie_shot_verified(project_dir: Path, shot_id: str) -> bool:
    report = project_dir / CAST_REPORT
    if not report.is_file():
        return False
    try:
        data = read_json(report)
    except (OSError, json.JSONDecodeError):
        return False
    return bool(data.get("passed")) and shot_id in data.get("metrics", {}).get("shots_verified", [])


def review_step(project_dir: Path, *, artifact_id: str, approved: bool, feedback: str = "",
                expected_sha256: str | None = None, **_: Any) -> dict[str, Any]:
    """SHA-256-bound approval for movie/faceless artifacts, with the same stale-target and receipt checks."""
    try:
        aid = validate_artifact_id(artifact_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not isinstance(approved, bool):
        return {"ok": False, "error": "approved must be a boolean."}
    if not approved and not str(feedback).strip():
        return {"ok": False, "error": "Feedback is required when requesting changes (approved=False)."}
    with project_lock(project_dir):
        state = load_state(project_dir)
        rec = state.get("receipts", {}).get(aid)
        if not isinstance(rec, dict) or not rec.get("file_path"):
            return {"ok": False, "error": f"No recorded receipt found for artifact '{aid}'. Produce and record it first."}
        if not artifact_valid_on_disk(project_dir, state, aid, str(rec["file_path"])):
            return {"ok": False, "error": f"Artifact '{aid}' is missing or modified on disk since its receipt."}
        digest = artifact_review_digest(rec)
        if expected_sha256 is not None and str(expected_sha256).strip() != digest:
            return {"ok": False, "code": "stale_review_target", "artifact_id": aid, "current_sha256": digest,
                    "error": f"Stale review target for '{aid}': the artifact changed since you looked at it."}
        if detect(project_dir) == "movie" and rec.get("stage") == "shot" and not _movie_shot_verified(project_dir, aid):
            return {"ok": False, "code": "shot_drift_unverified", "artifact_id": aid,
                    "error": f"Cannot review shot '{aid}' before the movie cast check passes for it (run movie cast-check)."}
        review = build_review_record(state.get("reviews", {}).get(aid), approved=approved, feedback=str(feedback),
                                     sha256=digest, reviewed_at=utc_now_iso())
        next_state = {**state, "reviews": {**state.get("reviews", {}), aid: review}}
        if not approved:
            revs = state.get("creative_revisions", {})
            next_state["creative_revisions"] = {**revs, aid: int(revs.get(aid, 0)) + 1}
        save_state(project_dir, next_state)
    return {"ok": True, "artifact_id": aid, "status": review["status"], "approved": approved, "feedback": review["feedback"],
            "sha256": digest, "artifact_sha256": digest, "reviewed_at": review["reviewed_at"],
            "next_step": next_step(project_dir)["next_step"]}


# --------------------------------------------------------------------------- verify


def _gate(gate_id: str, name: str, passed: bool, summary: str, issues: list[str]) -> dict[str, Any]:
    return {"gate_id": gate_id, "name": name, "passed": passed, "summary": summary, "issues": issues, "metrics": {}}


def _clips_gate(project_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    state = load_state(project_dir)
    items = manifest.get("beats") if manifest.get("kind") == "faceless" else manifest.get("shots", [])
    bad = []
    for item in items or []:
        rel = item.get("output_path", "")
        try:
            ok = bool(rel) and safe_resolve_inside(project_dir, rel).is_file() and artifact_valid_on_disk(
                project_dir, state, item["id"], rel)
        except ValueError:
            ok = False
        if not ok:
            bad.append(f"{item['id']}: {rel or 'no output path'} has no valid SHA-256 receipt")
    return _gate("gate_5_clips_receipted", "Every clip has a fresh SHA-256 receipt", not bad,
                 f"{len(items or []) - len(bad)}/{len(items or [])} clips verified.", bad)


def _final_cut_gate(project_dir: Path, kind: str) -> dict[str, Any]:
    try:
        done = _is_done(project_dir, kind)
    except (FileNotFoundError, ValueError, json.JSONDecodeError):
        done = False
    if done:
        return _gate("gate_8_final_cut", "A final cut exists and is unchanged", True, "The final cut is verified.", [])
    return _gate("gate_8_final_cut", "A final cut exists and is unchanged", False,
                 "No final cut yet, so there is nothing to release.",
                 ["no final cut yet (or it changed since it was made): run agstudio cut final"])


def _score_gate(project_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Gate 9: music needs a source, a licence and a SHA-256 that still matches; no music at all is fine."""
    from antigravity_studio import score

    found = score.score_findings(project_dir, manifest)
    summary = {"none": "score: none (this film has no music)",
               "ok": f"score: ok ({len(found['entries'])} music file(s) with source, licence and SHA-256)",
               "fail": "The score lacks provenance (source, licence and SHA-256) or is a placeholder."}[found["status"]]
    gate = _gate("gate_9_score_provenance", "Music has provenance", found["status"] != "fail", summary, found["issues"])
    return {**gate, "metrics": {"score": found["status"], "entries": found["entries"]}}


def verify_all(project_dir: Path, master_rel: str = "exports/master.mp4", *, require_final_cut: bool = True,
               **_: Any) -> dict[str, Any]:
    """Gates for movie/faceless projects: manifest, receipts, (movie) cast drift, copyright, final cut. Fail-closed.

    ``require_final_cut=False`` is for the check that runs just before the final cut is made.
    """
    from antigravity_studio.movie import run_movie_cast_check

    del master_rel  # movie and faceless masters are tracked by derived receipts, not exports/master.mp4
    kind = detect(project_dir)
    try:
        manifest = vault.load_manifest(project_dir)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        return {"ok": False, "overall_pass": False, "kind": kind, "error": str(exc), "gates": []}
    problems = vault.manifest_issues(manifest)
    gates = [_gate("gate_1_schema_contract", "Manifest contract", not problems,
                   "Manifest is valid." if not problems else "Manifest has problems.", problems)]
    gates.append(_clips_gate(project_dir, manifest))
    if kind == "movie":
        cast = run_movie_cast_check(project_dir)
        gates.append({k: cast.get(k) for k in ("gate_id", "name", "passed", "summary", "issues", "metrics")})
    law = verify_copyright(project_dir)
    gates.append(_gate("gate_7_copyright_originality", "Copyright and originality", bool(law["passed"]),
                       str(law["summary"]), list(law["issues"])))
    gates.append(_score_gate(project_dir, manifest))
    if require_final_cut:
        gates.append(_final_cut_gate(project_dir, kind))
    return {"ok": True, "overall_pass": all(g["passed"] for g in gates), "kind": kind, "gates": gates,
            "checked_at": utc_now_iso()}
