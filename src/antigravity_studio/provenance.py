"""State shape validation, provenance hashing, drift/master freshness, and snapshot fingerprints."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from antigravity_studio import VERIFIER_VERSION
from antigravity_studio.hashing import (
    read_json,
    safe_resolve_inside,
    sha256_file,
    sha256_text,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.manifest import validate_manifest

STATE_FILENAME = "state.json"
EXPECTED_GATE_IDS = frozenset(
    {
        "gate_1_schema_contract",
        "gate_2_cast_drift",
        "gate_3_seam_flicker",
        "gate_4_audio_lufs",
        "gate_5_duration_tail",
        "gate_6_contact_sheet",
        "gate_7_copyright_originality",
    }
)
VALID_RECEIPT_STAGES = frozenset(
    {
        "research", "brand_dna", "style_bible", "website", "cast", "product", "plate", "keyframe",
        "frame_bridge", "shot", "score", "dialogue", "sfx", "hyperframes", "master",
    }
)
STATE_SUBMAPS = (
    "receipts",
    "retries",
    "revision_attempts",
    "creative_revisions",
    "failed_attempts",
    "shot_gates",
    "reviews",
)


def default_state(project_id: str) -> dict[str, Any]:
    """Create a clean default state dictionary."""
    return {
        "schema_version": "1.0.0",
        "project_id": project_id,
        "updated_at": utc_now_iso(),
        "receipts": {},
        "retries": {},
        "revision_attempts": {},
        "creative_revisions": {},
        "failed_attempts": {},
        "shot_gates": {},
        "reviews": {},
    }


def validate_state_shape(raw: Any) -> dict[str, Any]:
    """Validate and backfill state.json submaps without mutating invalid types silently."""
    if not isinstance(raw, dict):
        raise TypeError("Corrupted state.json: top-level value must be a JSON object.")
    for key in STATE_SUBMAPS:
        if key in raw and not isinstance(raw[key], dict):
            raise TypeError(f"Corrupted state.json: '{key}' must be a JSON object.")
    validated = dict(raw)
    validated.setdefault("schema_version", "1.0.0")
    validated.setdefault("project_id", "unknown")
    for key in STATE_SUBMAPS:
        validated.setdefault(key, {})
    return validated


def load_state(project_dir: Path) -> dict[str, Any]:
    """Load and validate state.json inside a project directory."""
    state_path = project_dir / STATE_FILENAME
    if state_path.is_file():
        return validate_state_shape(read_json(state_path))
    manifest_path = project_dir / "studio.manifest.json"
    project_id = "unknown"
    if manifest_path.is_file():
        raw_m = read_json(manifest_path)
        if isinstance(raw_m, dict):
            project_id = str(raw_m.get("project_id", "unknown"))
    return default_state(project_id)


def save_state(project_dir: Path, state: dict[str, Any]) -> None:
    """Persist state.json atomically."""
    next_state = {**state, "updated_at": utc_now_iso()}
    write_json_atomic(project_dir / STATE_FILENAME, next_state)


def invalidate_gates_report(project_dir: Path) -> None:
    """Remove any stale exports/gates.json whenever project inputs, reviews, or master change."""
    gates_path = project_dir / "exports" / "gates.json"
    with contextlib.suppress(OSError):
        if gates_path.is_file():
            gates_path.unlink()


def load_manifest_if_present(project_dir: Path) -> dict[str, Any] | None:
    """Load studio.manifest.json if present and valid JSON object, else return None."""
    manifest_path = project_dir / "studio.manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        raw = read_json(manifest_path)
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def find_manifest_shot(manifest: dict[str, Any] | None, artifact_id: str) -> dict[str, Any] | None:
    """Return the manifest shot object matching artifact_id, or None."""
    if not isinstance(manifest, dict):
        return None
    shots = manifest.get("shots")
    if not isinstance(shots, list):
        return None
    return next((s for s in shots if isinstance(s, dict) and s.get("id") == artifact_id), None)


def derive_effective_stage(
    manifest: dict[str, Any] | None,
    artifact_id: str,
    caller_stage: str,
) -> str:
    """Derive canonical shot stage from manifest so callers cannot bypass shot retry caps."""
    if find_manifest_shot(manifest, artifact_id) is not None:
        return "shot"
    return caller_stage


def total_attempts(state: dict[str, Any], artifact_id: str) -> int:
    """Technical attempt counter scoped to the current user-authorized creative revision."""
    rev_map = state.get("revision_attempts", {})
    if artifact_id in rev_map:
        recorded = int(rev_map[artifact_id])
    else:
        recorded = int(state.get("retries", {}).get(artifact_id, 0))
    failed = int(state.get("failed_attempts", {}).get(artifact_id, 0))
    return recorded + failed


def project_max_retries(project_dir: Path, manifest: dict[str, Any] | None = None) -> int:
    """Return bounded retry cap from manifest (default 2)."""
    src = manifest if isinstance(manifest, dict) else load_manifest_if_present(project_dir)
    if isinstance(src, dict):
        try:
            return int(src.get("max_retries_per_shot", 2))
        except (ValueError, TypeError):
            pass
    return 2


def compute_companion_hashes(project_dir: Path, artifact_id: str) -> dict[str, str]:
    """Bind companion files (e.g., website/hero.png for stitch_site) to SHA-256 digests."""
    if artifact_id != "stitch_site":
        return {}
    try:
        hero_path = safe_resolve_inside(project_dir, "website/hero.png")
    except ValueError:
        return {"website/hero.png": "missing"}
    raw_hero = project_dir / "website" / "hero.png"
    if raw_hero.is_symlink() or not hero_path.is_file():
        return {"website/hero.png": "missing"}
    return {"website/hero.png": sha256_file(hero_path)}


def artifact_review_digest(receipt: dict[str, Any]) -> str:
    """Compute canonical review digest incorporating companion and upstream provenance hashes."""
    base_sha = str(receipt.get("sha256", ""))
    companions = receipt.get("companion_hashes")
    upstream = receipt.get("upstream_hashes")
    has_companions = isinstance(companions, dict) and len(companions) > 0
    has_upstream = isinstance(upstream, dict) and len(upstream) > 0
    if not has_companions and not has_upstream:
        return base_sha
    payload: dict[str, Any] = {"sha256": base_sha}
    if has_companions:
        payload["companion_hashes"] = dict(sorted(companions.items()))
    if has_upstream:
        payload["upstream_hashes"] = dict(sorted(upstream.items()))
    return sha256_text(json.dumps(payload, sort_keys=True))


def artifact_valid_on_disk(
    project_dir: Path,
    state: dict[str, Any],
    artifact_id: str,
    rel_path: str,
) -> bool:
    """Return True only when primary file AND any recorded companion files match SHA-256 receipts."""
    receipt = state.get("receipts", {}).get(artifact_id)
    if not isinstance(receipt, dict):
        return False
    try:
        path = safe_resolve_inside(project_dir, rel_path)
    except ValueError:
        return False
    raw_path = project_dir / Path(rel_path)
    if raw_path.is_symlink() or not path.is_file():
        return False
    if sha256_file(path) != receipt.get("sha256"):
        return False

    companions = receipt.get("companion_hashes")
    if isinstance(companions, dict):
        for comp_rel, expected_sha in companions.items():
            try:
                cpath = safe_resolve_inside(project_dir, comp_rel)
            except ValueError:
                return False
            raw_cpath = project_dir / Path(comp_rel)
            actual_sha = (
                "missing"
                if (raw_cpath.is_symlink() or not cpath.is_file())
                else sha256_file(cpath)
            )
            if actual_sha != expected_sha:
                return False
    return True


def expected_cast_ref_hashes(state: dict[str, Any], shot: dict[str, Any]) -> dict[str, str] | None:
    """Return sorted {cast_id: sha256} for all cast_refs of shot, or None if any ref is missing."""
    receipts = state.get("receipts", {})
    hashes: dict[str, str] = {}
    for cref in shot.get("cast_refs", []):
        crec = receipts.get(f"cast_{cref}")
        if not isinstance(crec, dict) or not crec.get("sha256"):
            return None
        hashes[str(cref)] = str(crec["sha256"])
    return dict(sorted(hashes.items()))


def shot_drift_verdict_status(
    state: dict[str, Any],
    shot_id: str,
    manifest: dict[str, Any] | None = None,
) -> str:
    """Return 'passed' | 'failed' | 'unchecked' bound to shot SHA-256 AND cast_ref_hashes."""
    rec = state.get("receipts", {}).get(shot_id)
    sg = state.get("shot_gates", {}).get(shot_id)
    if not isinstance(rec, dict) or not isinstance(sg, dict):
        return "unchecked"
    if sg.get("shot_sha256") != rec.get("sha256"):
        return "unchecked"

    recorded_refs = sg.get("cast_ref_hashes")
    shot_obj = find_manifest_shot(manifest, shot_id)
    if shot_obj is not None:
        current_refs = expected_cast_ref_hashes(state, shot_obj)
        if current_refs is None or recorded_refs != current_refs:
            return "unchecked"
    elif isinstance(recorded_refs, dict) and recorded_refs:
        receipts = state.get("receipts", {})
        for cref, expected_sha in recorded_refs.items():
            crec = receipts.get(f"cast_{cref}")
            if not isinstance(crec, dict) or crec.get("sha256") != expected_sha:
                return "unchecked"

    return "passed" if bool(sg.get("passed")) else "failed"


def shot_drift_passed(
    state: dict[str, Any],
    shot_id: str,
    manifest: dict[str, Any] | None = None,
) -> bool:
    """Return True only when Gate 2 passed for current shot SHA-256 and cast references."""
    return shot_drift_verdict_status(state, shot_id, manifest=manifest) == "passed"


def expected_master_upstream_hashes(
    manifest: dict[str, Any] | None,
    state: dict[str, Any],
    *,
    include_score: bool = True,
) -> dict[str, str] | None:
    """Return deterministic ordered shot + score SHA-256 bindings for master_commercial."""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("shots"), list):
        return None
    receipts = state.get("receipts", {})
    bindings: dict[str, str] = {}
    for shot in sorted(manifest["shots"], key=lambda s: int(s["order"])):
        sid = str(shot["id"])
        order = int(shot["order"])
        srec = receipts.get(sid)
        if not isinstance(srec, dict) or not srec.get("sha256"):
            return None
        bindings[f"shot:{order:02d}:{sid}"] = str(srec["sha256"])

    score_rec = receipts.get("score_master")
    if include_score and isinstance(score_rec, dict) and score_rec.get("sha256"):
        bindings["score_master"] = str(score_rec["sha256"])
    else:
        bindings["score_master"] = "none"
    return bindings


def master_receipt_is_fresh(
    project_dir: Path,
    state: dict[str, Any],
    manifest: dict[str, Any] | None,
) -> bool:
    """Verify master_commercial matches disk bytes AND current ordered shot + score hashes."""
    rec = state.get("receipts", {}).get("master_commercial")
    if not isinstance(rec, dict):
        return False
    master_rel = str(rec.get("file_path", "exports/master.mp4"))
    if not artifact_valid_on_disk(project_dir, state, "master_commercial", master_rel):
        return False
    expected = expected_master_upstream_hashes(manifest, state)
    if expected is None:
        return False
    recorded = rec.get("upstream_hashes")
    return isinstance(recorded, dict) and recorded == expected


def compute_input_fingerprint_from_snapshot(
    project_dir: Path,
    *,
    manifest: dict[str, Any] | None,
    state: dict[str, Any],
    master_rel: str = "exports/master.mp4",
) -> str:
    """Compute a deterministic SHA-256 fingerprint from one consistent (manifest, state) snapshot."""
    manifest_path = project_dir / "studio.manifest.json"
    manifest_hash = sha256_file(manifest_path) if manifest_path.is_file() else "missing"
    exec_mode = str(manifest.get("execution_mode", "director")) if isinstance(manifest, dict) else "director"

    receipt_map: dict[str, Any] = {}
    for key, val in sorted(state.get("receipts", {}).items()):
        if isinstance(val, dict):
            entry: dict[str, Any] = {"sha256": val.get("sha256", "")}
            if isinstance(val.get("companion_hashes"), dict) and val["companion_hashes"]:
                entry["companion_hashes"] = dict(sorted(val["companion_hashes"].items()))
            if isinstance(val.get("upstream_hashes"), dict) and val["upstream_hashes"]:
                entry["upstream_hashes"] = dict(sorted(val["upstream_hashes"].items()))
            receipt_map[key] = entry

    review_map: dict[str, Any] = {}
    for key, rev in sorted(state.get("reviews", {}).items()):
        if isinstance(rev, dict):
            review_map[key] = {
                "status": rev.get("status", "pending"),
                "sha256": rev.get("sha256", ""),
            }

    master_path = safe_resolve_inside(project_dir, master_rel)
    master_hash = sha256_file(master_path) if master_path.is_file() else "missing"
    payload = json.dumps(
        {
            "verifier_version": VERIFIER_VERSION,
            "manifest_sha256": manifest_hash,
            "execution_mode": exec_mode,
            "receipts": receipt_map,
            "reviews": review_map,
            "master_rel": master_rel,
            "master_sha256": master_hash,
        },
        sort_keys=True,
    )
    return sha256_text(payload)


def compute_input_fingerprint(project_dir: Path, master_rel: str = "exports/master.mp4") -> str:
    """Compute deterministic SHA-256 fingerprint binding gates.json to live project inputs."""
    manifest = load_manifest_if_present(project_dir)
    if manifest is not None and not validate_manifest(manifest)["ok"]:
        manifest = None
    state = load_state(project_dir)
    return compute_input_fingerprint_from_snapshot(
        project_dir, manifest=manifest, state=state, master_rel=master_rel
    )
