"""Face identity for projects: anchors from the vault, calibration from the manifest, folder calibration.

Everything fails closed. Missing OpenCV or model files, no calibration, no anchors or no usable face
all give UNSCORABLE, never PASS. The face backend is created in ``make_identity`` so tests can swap it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image

from antigravity_studio import identity, runtimes
from antigravity_studio.hashing import (
    project_lock,
    read_json,
    safe_resolve_inside,
    write_json_atomic,
)
from antigravity_studio.judgements import Judgement, judgement_from_face_result
from antigravity_studio.production_common import fix_input, manifest_path

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".m4v", ".webm"})
_RANK = {"FAIL": 3, "UNSCORABLE": 2, "LOOK": 1, "PASS": 0}


def make_identity() -> identity.FaceIdentity:
    """A FaceIdentity using the studio's downloaded models (or the env paths when none)."""
    paths = runtimes.identity_model_paths()
    return identity.FaceIdentity(*paths) if paths else identity.FaceIdentity()


def load_calibration(manifest: dict[str, Any]) -> identity.Calibration | None:
    raw = (manifest.get("identity") or {}).get("calibration")
    if not isinstance(raw, dict):
        return None
    try:
        return identity.Calibration.from_dict(raw)
    except ValueError:
        return None


def _best_face(faces: list[identity.FaceEmbedding]) -> identity.FaceEmbedding | None:
    usable = [f for f in faces if min(f.box[2], f.box[3]) >= identity.MIN_FACE_PX
              and f.score >= identity.MIN_DETECTOR_SCORE]
    return max(usable, key=lambda f: f.box[2] * f.box[3], default=None)


def open_rgb(path: Path) -> Image.Image:
    with Image.open(path) as handle:
        return handle.convert("RGB")


def anchor_vectors(
    face: identity.FaceIdentity, project_dir: Path, anchors: dict[str, list[str]]
) -> tuple[dict[str, list[list[float]]], list[str]]:
    """Embed every anchor image. Returns (vectors by character, notes about images skipped)."""
    vectors: dict[str, list[list[float]]] = {}
    notes: list[str] = []
    for cid, rels in anchors.items():
        found: list[list[float]] = []
        for rel in rels:
            try:
                best = _best_face(face.embed_faces(open_rgb(safe_resolve_inside(project_dir, rel))))
            except identity.IdentityUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad anchor must not hide the rest
                notes.append(f"{cid}: {rel} unreadable ({type(exc).__name__})")
                continue
            if best is None:
                notes.append(f"{cid}: {rel} has no usable face")
            else:
                found.append(list(best.vector))
        vectors[cid] = found
    return vectors, notes


def _worst(results: list[dict[str, Any]]) -> dict[str, Any]:
    return max(results, key=lambda r: _RANK.get(str(r.get("status")), 2))


def judge_images(
    project_dir: Path, manifest: dict[str, Any], expected: list[str], images: list[Image.Image],
) -> Judgement:
    """Face judgement over one or more frames; the worst frame wins."""
    from antigravity_studio import vault

    face = make_identity()
    if not expected:
        return Judgement("face", "PASS", None, "no characters expected in this shot",
                         {"not_applicable": True})
    if not images:
        return Judgement("face", "UNSCORABLE", None, "no frames to judge")
    if not face.available:
        return judgement_from_face_result(identity.unscorable_result(
            face.unavailable_reason or "face models unavailable", face.models))
    try:
        vectors, notes = anchor_vectors(face, project_dir, vault.anchors(project_dir))
    except identity.IdentityUnavailable as exc:
        return judgement_from_face_result(identity.unscorable_result(str(exc), face.models))
    calibration = load_calibration(manifest)
    results = [face.judge_face(img, expected, vectors, calibration) for img in images]
    worst = _worst(results)
    judged = judgement_from_face_result({**worst, "frames_judged": len(results), "anchor_notes": notes})
    return judged


# --------------------------------------------------------------------------- calibration from folders


def _folder_images(root: Path) -> dict[str, list[Path]]:
    if not root.is_dir():
        raise fix_input("calibration_folder_missing", f"The folder {root.name} does not exist.",
                        "Use positives/<character>/*.png and negatives/<claimed character>/*.png.")
    out: dict[str, list[Path]] = {}
    for sub in sorted(p for p in root.iterdir() if p.is_dir()):
        files = sorted(f for f in sub.iterdir() if f.suffix.lower() in IMAGE_SUFFIXES)
        if files:
            out[sub.name] = files
    return out


def _samples(
    face: identity.FaceIdentity, groups: dict[str, list[Path]], anchors: dict[str, list[list[float]]],
) -> tuple[list[tuple[str, list[float], dict[str, list[list[float]]]]], int]:
    samples: list[tuple[str, list[float], dict[str, list[list[float]]]]] = []
    skipped = 0
    for cid, files in groups.items():
        for path in files:
            try:
                best = _best_face(face.embed_faces(open_rgb(path)))
            except identity.IdentityUnavailable:
                raise
            except Exception:  # noqa: BLE001 - an unreadable photo is skipped and counted
                best = None
            if best is None:
                skipped += 1
            else:
                samples.append((cid, list(best.vector), anchors))
    return samples, skipped


def calibrate_project(project_dir: Path, positives_dir: Path, negatives_dir: Path) -> dict[str, Any]:
    """Calibrate (tau, delta) from labelled folders and save it to the manifest's identity.calibration."""
    from antigravity_studio import vault

    face = make_identity()
    if not face.available:
        raise fix_input("identity_unavailable", "Face checking is not set up on this machine.",
                        "Run agstudio setup to download the face models, then try again.",
                        face.unavailable_reason or "")
    pos_groups, neg_groups = _folder_images(positives_dir), _folder_images(negatives_dir)
    try:
        vectors, notes = anchor_vectors(face, project_dir, vault.anchors(project_dir))
        unknown = sorted({*pos_groups, *neg_groups} - {c for c, v in vectors.items() if v})
        if unknown:
            raise fix_input("no_anchors", f"No usable anchor faces for: {', '.join(unknown)}.",
                            "Approve face anchor images for those characters first.", "; ".join(notes))
        positives, pos_skipped = _samples(face, pos_groups, vectors)
        negatives, neg_skipped = _samples(face, neg_groups, vectors)
    except identity.IdentityUnavailable as exc:
        raise fix_input("identity_unavailable", "Face checking is not available.",
                        "Run agstudio setup, then try again.", str(exc)) from exc
    try:
        cal = identity.calibrate(positives, negatives)
    except ValueError as exc:
        raise fix_input("calibration_too_small", str(exc),
                        "Add more labelled photos to the folders and run calibration again.") from exc
    _save_calibration(project_dir, cal)
    return {"ok": True, "calibrated_ok": cal.calibrated_ok, "tau": cal.tau, "delta": cal.delta,
            "recall": cal.recall, "far": cal.far, "n_pos": cal.n_pos, "n_neg": cal.n_neg,
            "skipped": {"positives": pos_skipped, "negatives": neg_skipped}, "notes": notes,
            "warning": None if cal.calibrated_ok else identity.WEAK_CALIBRATION_REASON}


def _save_calibration(project_dir: Path, cal: identity.Calibration) -> None:
    path = manifest_path(project_dir)
    with project_lock(project_dir):
        manifest = read_json(path)
        merged = {**(manifest.get("identity") or {}), "calibration": cal.to_dict()}
        write_json_atomic(path, {**manifest, "identity": merged})
