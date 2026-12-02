"""SHA-256 receipts for derived deliverables (reels, movie masters, launch packages, intake).

Derived receipts live in receipts/derived/ and are deliberately kept OUT of state.json:
state receipts feed the gates.json input fingerprint, so recording a reel there would
silently invalidate an already-verified studio master.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from antigravity_studio import __version__
from antigravity_studio.hashing import (
    project_lock,
    read_json,
    safe_resolve_inside,
    sha256_file,
    utc_now_iso,
    validate_artifact_id,
    write_json_atomic,
)

DERIVED_DIR = "receipts/derived"


def artifact_id_from_path(rel_path: str, fallback: str) -> str:
    """Derive a grammar-safe artifact id from an output filename."""
    stem = re.sub(r"[^a-z0-9_-]+", "_", Path(rel_path).stem.lower()).strip("_-")
    candidate = stem[:64] if len(stem) >= 2 else fallback
    try:
        return validate_artifact_id(candidate)
    except ValueError:
        return fallback


def record_derived_receipt(
    project_dir: Path,
    *,
    artifact_id: str,
    rel_file_path: str,
    kind: str,
    tool: str,
    upstream_hashes: dict[str, str] | None = None,
    metrics: dict[str, Any] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Hash a derived deliverable and write receipts/derived/<id>.receipt.json atomically."""
    aid = validate_artifact_id(artifact_id)
    with project_lock(project_dir):
        target = safe_resolve_inside(project_dir, rel_file_path)
        if not target.is_file():
            raise FileNotFoundError(f"Derived artifact missing: {rel_file_path}")
        receipt = {
            "schema_version": "1.0.0",
            "artifact_id": aid,
            "kind": kind,
            "tool": tool,
            "agstudio_version": __version__,
            "file_path": Path(rel_file_path).as_posix(),
            "sha256": sha256_file(target),
            "bytes": target.stat().st_size,
            "upstream_hashes": dict(sorted((upstream_hashes or {}).items())),
            "metrics": metrics or {},
            "notes": notes,
            "recorded_at": utc_now_iso(),
        }
        write_json_atomic(safe_resolve_inside(project_dir, f"{DERIVED_DIR}/{aid}.receipt.json"), receipt)
        return receipt


def load_derived_receipt(project_dir: Path, artifact_id: str) -> dict[str, Any] | None:
    """Load a derived receipt, or None when absent/corrupt."""
    try:
        aid = validate_artifact_id(artifact_id)
        path = safe_resolve_inside(project_dir, f"{DERIVED_DIR}/{aid}.receipt.json")
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        raw = read_json(path)
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def derived_receipt_is_fresh(project_dir: Path, artifact_id: str) -> bool:
    """True when the derived receipt exists and the file on disk still matches its SHA-256."""
    rec = load_derived_receipt(project_dir, artifact_id)
    if not rec:
        return False
    try:
        target = safe_resolve_inside(project_dir, str(rec.get("file_path", "")))
    except ValueError:
        return False
    return target.is_file() and sha256_file(target) == rec.get("sha256")


def find_fresh_receipt_for_path(project_dir: Path, rel_path: str) -> dict[str, Any] | None:
    """Return a fresh derived receipt whose file_path equals rel_path, if any."""
    folder = project_dir / DERIVED_DIR
    if not folder.is_dir():
        return None
    norm = Path(rel_path).as_posix()
    for fp in sorted(folder.glob("*.receipt.json")):
        try:
            rec = read_json(fp)
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(rec, dict) and rec.get("file_path") == norm and derived_receipt_is_fresh(
            project_dir, str(rec.get("artifact_id", ""))
        ):
            return rec
    return None
