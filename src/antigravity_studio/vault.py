"""Asset vault (manifest schema 2.0.0): characters, products, locations and the style bible.

The vault lives in ``movie.manifest.json`` (or ``faceless.manifest.json``) under ``asset_vault``.
Every image the vault hands out as a reference must have a SHA-256 receipt that still matches the
file on disk (``artifact_valid_on_disk``); unapproved or unverified assets are left out and listed
under ``excluded`` so an agent never silently renders from an unchecked reference.

A 1.0.0 movie manifest still loads: its ``cast_vault`` is mapped into ``asset_vault.characters``
in memory (``reference_images[0]`` becomes ``views.front``) and is upgraded on the first write.
"""

from __future__ import annotations

import copy
import hashlib
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import (
    copy_file_atomic,
    project_lock,
    read_json,
    safe_resolve_inside,
    sha256_file,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.manifest import validate_against_schema
from antigravity_studio.movie_manifest import MOVIE_MANIFEST, validate_movie_manifest
from antigravity_studio.provenance import artifact_valid_on_disk, load_state, save_state
from antigravity_studio.state import record_receipt

FACELESS_MANIFEST = "faceless.manifest.json"
SCHEMA_VERSION = "2.0.0"
CHARACTER_VIEWS = ("front", "three_quarter", "profile")
PRODUCT_VIEWS = ("front", "three_quarter", "back", "detail_macro", "in_hand")
KEYFRAME_STATUSES = ("todo", "candidate", "approved")
_COLLECTIONS = {"character": "characters", "product": "products", "location": "locations"}
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


def is_valid_id(value: object) -> bool:
    """True for a vault id: lowercase letters, digits, - and _, 2 to 64 characters."""
    return isinstance(value, str) and _ID_RE.match(value) is not None


# --------------------------------------------------------------------------- manifest access


def manifest_file(project_dir: Path) -> tuple[Path, str] | None:
    """Return (path, kind) of the movie or faceless manifest in ``project_dir``, movie first."""
    for name, kind in ((MOVIE_MANIFEST, "movie"), (FACELESS_MANIFEST, "faceless")):
        path = Path(project_dir) / name
        if path.is_file():
            return path, kind
    return None


def _empty_vault() -> dict[str, Any]:
    return {
        "style_bible": {"text": "", "palette": [], "lens": "", "lighting": "", "plates": [], "approved": False},
        "characters": [], "products": [], "locations": [],
    }


def _legacy_character(member: dict[str, Any]) -> dict[str, Any]:
    refs = list(member.get("reference_images", []))
    return {
        "id": member["id"], "name": member.get("name", member["id"]),
        "identity_block": member.get("description", ""), "negative_prompt": "", "voice_id": None,
        "turnaround_sheet": None, "views": {"front": refs[0]} if refs else {},
        "outfits": [{"id": "default", "description": "; ".join(member.get("wardrobe_invariants", [])), "plate": None}],
        "approved": True, "legacy": True,
    }


def _shot_defaults(shot: dict[str, Any], *, movie: bool) -> dict[str, Any]:
    out = dict(shot)
    out.setdefault("characters", list(shot.get("cast_refs", [])) if movie else [])
    out.setdefault("products", [])
    out.setdefault("location", None)
    out.setdefault("outfits", {})
    out.setdefault("chain_from_shot", None)
    out.setdefault("keyframe", {"start": None, "end": None, "status": "todo", "candidates": []})
    out.setdefault("takes", [])
    return out


def upgrade_manifest(raw: dict[str, Any]) -> dict[str, Any]:
    """Pure: return a schema-2.0.0 copy of a 1.0.0 or 2.0.0 manifest with every vault default filled."""
    manifest = copy.deepcopy(raw)
    movie = manifest.get("kind", "movie") == "movie"
    manifest["schema_version"] = SCHEMA_VERSION
    if movie:
        manifest.setdefault("cast_vault", [])
    vault = {**_empty_vault(), **(manifest.get("asset_vault") or {})}
    vault["style_bible"] = {**_empty_vault()["style_bible"], **vault["style_bible"]}
    known = {c["id"] for c in vault["characters"]}
    vault["characters"] = [*vault["characters"],
                           *(_legacy_character(m) for m in manifest.get("cast_vault", []) if m["id"] not in known)]
    manifest["asset_vault"] = vault
    manifest.setdefault("identity", {"calibration": None})
    manifest.setdefault("stage_graph", {})
    cuts = {"rough": None, "director": None, "final": None, "versions": []}
    manifest["cuts"] = {**cuts, **(manifest.get("cuts") or {})}
    for key in ("shots", "beats"):
        if key in manifest:
            manifest[key] = [_shot_defaults(s, movie=movie) for s in manifest[key]]
    return manifest


def load_manifest(project_dir: Path) -> dict[str, Any]:
    """Load the project's manifest upgraded to 2.0.0 in memory. FileNotFoundError when there is none."""
    found = manifest_file(Path(project_dir).expanduser())
    if found is None:
        raise FileNotFoundError(f"No {MOVIE_MANIFEST} or {FACELESS_MANIFEST} in {project_dir}")
    raw = read_json(found[0])
    if not isinstance(raw, dict):
        raise ValueError(f"{found[0].name} must be a JSON object")  # noqa: TRY004 - bad file content
    return upgrade_manifest(raw)


def manifest_issues(manifest: dict[str, Any]) -> list[str]:
    if manifest.get("kind") == "faceless":
        return validate_against_schema(manifest, "faceless.manifest.schema.json")
    return list(validate_movie_manifest(manifest)["issues"])


def _blank_faceless(project_dir: Path) -> dict[str, Any]:
    slug = re.sub(r"[^a-z0-9_-]+", "-", project_dir.resolve().name.lower()).strip("-_")
    pid = slug[:64] if _ID_RE.match(slug[:64] or "x") else "project"
    return upgrade_manifest({
        "schema_version": SCHEMA_VERSION, "kind": "faceless", "project_id": pid, "title": project_dir.resolve().name[:100],
        "aspect_ratio": "16:9", "resolution": "1920x1080", "fps": 30, "beats": [],
    })


def update_manifest(
    project_dir: Path,
    change: Callable[[dict[str, Any]], dict[str, Any] | None],
    *,
    create: bool = False,
) -> dict[str, Any]:
    """Locked read-modify-write. ``change`` mutates the upgraded copy (or returns a replacement).

    Validates before writing, so a bad edit raises ValueError and the file on disk is untouched.
    With ``create=True`` a missing manifest becomes a minimal faceless manifest.
    """
    project_dir = Path(project_dir).expanduser()
    with project_lock(project_dir):
        found = manifest_file(project_dir)
        if found is None:
            if not create:
                raise FileNotFoundError(f"No {MOVIE_MANIFEST} or {FACELESS_MANIFEST} in {project_dir}")
            path, manifest = project_dir / FACELESS_MANIFEST, _blank_faceless(project_dir)
        else:
            path, manifest = found[0], load_manifest(project_dir)
        result = change(manifest)
        manifest = result if isinstance(result, dict) else manifest
        issues = manifest_issues(manifest)
        if issues:
            raise ValueError(f"manifest would be invalid: {'; '.join(issues[:3])}")
        write_json_atomic(path, manifest)
        return manifest


# --------------------------------------------------------------------------- vault reads


def load_vault(project_dir: Path) -> dict[str, Any]:
    """``manifest["asset_vault"]`` with defaults filled (legacy cast mapped in)."""
    return load_manifest(project_dir)["asset_vault"]


def _get(project_dir: Path, collection: str, ident: str) -> dict[str, Any]:
    for item in load_vault(project_dir)[collection]:
        if item["id"] == ident:
            return item
    raise KeyError(ident)


def character(project_dir: Path, cid: str) -> dict[str, Any]:
    return _get(project_dir, "characters", cid)


def product(project_dir: Path, pid: str) -> dict[str, Any]:
    return _get(project_dir, "products", pid)


def location(project_dir: Path, lid: str) -> dict[str, Any]:
    return _get(project_dir, "locations", lid)


def style_bible(project_dir: Path) -> dict[str, Any]:
    return load_vault(project_dir)["style_bible"]


def find_shot(manifest: dict[str, Any], shot_id: str) -> dict[str, Any]:
    for key in ("shots", "beats"):
        for shot in manifest.get(key, []):
            if shot["id"] == shot_id:
                return shot
    raise KeyError(shot_id)


def image_verified(project_dir: Path, state: dict[str, Any], rel: str | None) -> tuple[bool, str]:
    """(True, "") when some receipt for ``rel`` still matches the bytes on disk, else (False, reason)."""
    if not rel:
        return False, "no image registered"
    try:
        path = safe_resolve_inside(project_dir, rel)
    except ValueError:
        return False, "unsafe path"
    if not path.is_file():
        return False, "file missing"
    for aid, receipt in state.get("receipts", {}).items():
        if isinstance(receipt, dict) and receipt.get("file_path") == Path(rel).as_posix() and artifact_valid_on_disk(
            project_dir, state, aid, rel
        ):
            return True, ""
    return False, "no valid SHA-256 receipt (missing or changed since it was recorded)"


def _verified_rels(project_dir: Path, state: dict[str, Any], owner: str, rels: list[str | None],
                   excluded: list[dict[str, Any]]) -> list[str]:
    kept: list[str] = []
    for rel in rels:
        if not rel:
            continue
        ok, why = image_verified(project_dir, state, rel)
        if ok:
            kept.append(rel)
        else:
            excluded.append({"owner": owner, "path": rel, "reason": why})
    return kept


def _by_id(items: list[dict[str, Any]], ident: str) -> dict[str, Any] | None:
    return next((i for i in items if i["id"] == ident), None)


def shot_refs(project_dir: Path, shot_id: str) -> dict[str, Any]:
    """Approved, receipt-verified single-angle plates for a shot (plus ``excluded`` with reasons)."""
    project_dir = Path(project_dir).expanduser()
    manifest = load_manifest(project_dir)
    vault, shot = manifest["asset_vault"], find_shot(manifest, shot_id)
    state = load_state(project_dir)
    excluded: list[dict[str, Any]] = []
    chars: dict[str, list[str]] = {}
    views: dict[str, dict[str, str]] = {}
    for cid in shot["characters"]:
        member = _by_id(vault["characters"], cid)
        if member is None or not member.get("approved"):
            excluded.append({"owner": cid, "path": None, "reason": "unknown character" if member is None else "not approved"})
            continue
        names = [*CHARACTER_VIEWS, "outfit"]
        rels: list[str | None] = [member["views"].get(v) for v in CHARACTER_VIEWS]
        outfit_id = shot["outfits"].get(cid, "default")
        outfit = _by_id(member.get("outfits", []), outfit_id)
        rels.append(outfit.get("plate") if outfit else None)
        chars[cid] = _verified_rels(project_dir, state, cid, rels, excluded)
        kept = set(chars[cid])
        views[cid] = {n: r for n, r in zip(names, rels, strict=True) if r and r in kept}
    products: list[str] = []
    for pid in shot["products"]:
        item = _by_id(vault["products"], pid)
        if item is None or not item.get("approved"):
            excluded.append({"owner": pid, "path": None, "reason": "unknown product" if item is None else "not approved"})
            continue
        products += _verified_rels(project_dir, state, pid, [item["views"].get(v) for v in PRODUCT_VIEWS], excluded)
    locations: list[str] = []
    if shot.get("location"):
        place = _by_id(vault["locations"], shot["location"])
        if place is None or not place.get("approved"):
            excluded.append({"owner": shot["location"], "path": None,
                             "reason": "unknown location" if place is None else "not approved"})
        else:
            locations = _verified_rels(project_dir, state, place["id"], list(place.get("plates", [])), excluded)
    bible = vault["style_bible"]
    style = _verified_rels(project_dir, state, "style_bible", list(bible["plates"]), excluded) if bible["approved"] else []
    return {"characters": chars, "character_views": views, "products": products, "locations": locations,
            "style": style, "excluded": excluded}


def identity_block(project_dir: Path, shot_id: str) -> str:
    """Verbatim identity, wardrobe, product and location text to paste into every prompt for this shot."""
    manifest = load_manifest(Path(project_dir).expanduser())
    vault, shot = manifest["asset_vault"], find_shot(manifest, shot_id)
    parts: list[str] = []
    for cid in shot["characters"]:
        member = _by_id(vault["characters"], cid)
        if member is None:
            continue
        outfit = _by_id(member.get("outfits", []), shot["outfits"].get(cid, "default"))
        line = f"{member.get('name') or cid}: {member.get('identity_block', '')}".strip()
        if outfit and outfit.get("description"):
            line += f" Wardrobe: {outfit['description']}"
        if member.get("negative_prompt"):
            line += f" Never: {member['negative_prompt']}"
        parts.append(line)
    for pid in shot["products"]:
        item = _by_id(vault["products"], pid)
        if item is None:
            continue
        line = f"Product {item.get('name') or pid}."
        if item.get("logo_text_exact"):
            line += f' Logo text, exactly: "{item["logo_text_exact"]}".'
        for label, key in (("Geometry", "geometry_invariants"), ("Materials", "material_invariants"),
                           ("Brand colours", "brand_colors_hex")):
            if item.get(key):
                line += f" {label}: {'; '.join(item[key])}."
        parts.append(line)
    place = _by_id(vault["locations"], shot["location"]) if shot.get("location") else None
    if place is not None:
        line = f"Location {place.get('name') or place['id']}: {place.get('description', '')}".strip()
        if place.get("landmarks"):
            line += f" Landmarks: {'; '.join(place['landmarks'])}."
        parts.append(line)
    return "\n".join(parts)


def anchors(project_dir: Path) -> dict[str, list[str]]:
    """cid -> relative paths of approved, receipt-verified face anchor images."""
    project_dir = Path(project_dir).expanduser()
    state = load_state(project_dir)
    out: dict[str, list[str]] = {}
    for member in load_vault(project_dir)["characters"]:
        if not member.get("approved"):
            continue
        rels = _verified_rels(project_dir, state, member["id"], [member["views"].get(v) for v in CHARACTER_VIEWS], [])
        if rels:
            out[member["id"]] = rels
    return out


# --------------------------------------------------------------------------- receipts + writes


def make_artifact_id(prefix: str, *parts: str) -> str:
    raw = re.sub(r"[^a-z0-9_-]+", "_", "_".join((prefix, *parts)).lower()).strip("_-")
    if len(raw) > 64:
        raw = f"{raw[:55]}_{hashlib.sha256(raw.encode()).hexdigest()[:8]}"
    return raw


def register_image(project_dir: Path, rel: str, *, artifact_id: str, stage: str, tool: str = "vault",
                   model: str = "", notes: str = "") -> dict[str, Any]:
    """Record a SHA-256 receipt for a vault image. Raises ValueError with the reason on failure."""
    result = record_receipt(Path(project_dir).expanduser(), artifact_id=artifact_id, stage=stage, tool=tool,
                            model=model or "supplied", rel_file_path=rel, notes=notes)
    if not result.get("ok"):
        raise ValueError(str(result.get("error", "receipt failed")))
    return dict(result["receipt"])


def import_image(project_dir: Path, source: str, rel: str) -> str:
    """Copy a user-supplied image to ``rel`` inside the project (no-op when it is already there)."""
    project_dir = Path(project_dir).expanduser()
    dest = safe_resolve_inside(project_dir, rel)
    src = Path(source).expanduser()
    if not src.is_file() and not src.is_absolute():
        # A path written relative to the project ("cast/varun_front.png"), the way studio_present takes it
        # (Antigravity's 0.3.2 test, 4 Dec 2026: bible create refused it). It must stay inside the project.
        src = safe_resolve_inside(project_dir, src.as_posix())
    if not src.is_file():
        raise FileNotFoundError(f"Image not found: {source}")
    if src.resolve() != dest:
        copy_file_atomic(src, dest)
    return Path(rel).as_posix()


def _upsert(items: list[dict[str, Any]], entry: dict[str, Any]) -> list[dict[str, Any]]:
    if any(i["id"] == entry["id"] for i in items):
        return [entry if i["id"] == entry["id"] else i for i in items]
    return [*items, entry]


def upsert_entry(project_dir: Path, kind: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Create or replace a character / product / location by id. Returns the stored entry."""
    collection = _COLLECTIONS[kind]
    if not _ID_RE.match(entry.get("id", "")):
        raise ValueError(f"Invalid {kind} id '{entry.get('id')}': use lowercase letters, digits, - and _ (2-64 chars)")

    def change(manifest: dict[str, Any]) -> None:
        vault = manifest["asset_vault"]
        vault[collection] = _upsert(vault[collection], entry)

    update_manifest(project_dir, change, create=True)
    return entry


def set_style_bible(project_dir: Path, bible: dict[str, Any]) -> dict[str, Any]:
    def change(manifest: dict[str, Any]) -> None:
        manifest["asset_vault"]["style_bible"] = {**manifest["asset_vault"]["style_bible"], **bible}

    return update_manifest(project_dir, change, create=True)["asset_vault"]["style_bible"]


def set_approved(project_dir: Path, kind: str, ident: str, approved: bool = True) -> dict[str, Any]:
    collection = _COLLECTIONS[kind]

    def change(manifest: dict[str, Any]) -> None:
        items = manifest["asset_vault"][collection]
        if _by_id(items, ident) is None:
            raise KeyError(ident)
        manifest["asset_vault"][collection] = [{**i, "approved": approved} if i["id"] == ident else i for i in items]

    update_manifest(project_dir, change)
    return _get(project_dir, collection, ident)


# --------------------------------------------------------------------------- keyframes + takes


def _update_shot(project_dir: Path, shot_id: str, change: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    holder: dict[str, Any] = {}

    def apply(manifest: dict[str, Any]) -> None:
        for key in ("shots", "beats"):
            for i, shot in enumerate(manifest.get(key, [])):
                if shot["id"] == shot_id:
                    holder["shot"] = manifest[key][i] = change(shot)
                    return
        raise KeyError(shot_id)

    update_manifest(project_dir, apply)
    return holder["shot"]


def record_keyframe(project_dir: Path, shot_id: str, which: str, rel: str, status: str) -> dict[str, Any]:
    """Register a start/end keyframe image (with a receipt) and set its status. Returns the shot's keyframe block."""
    if which not in ("start", "end"):
        raise ValueError("which must be 'start' or 'end'")
    if status not in KEYFRAME_STATUSES:
        raise ValueError(f"status must be one of {KEYFRAME_STATUSES}")
    project_dir = Path(project_dir).expanduser()
    receipt = register_image(project_dir, rel, artifact_id=make_artifact_id("kf", shot_id, which), stage="keyframe")

    def change(shot: dict[str, Any]) -> dict[str, Any]:
        kf = dict(shot["keyframe"])
        kf[which] = Path(rel).as_posix()
        kf["status"] = status
        if status == "candidate":
            kf["candidates"] = [*kf.get("candidates", []),
                                {"which": which, "path": kf[which], "sha256": receipt["sha256"]}]
        return {**shot, "keyframe": kf}

    return dict(_update_shot(project_dir, shot_id, change)["keyframe"])


def record_take(project_dir: Path, shot_id: str, take: dict[str, Any]) -> dict[str, Any]:
    """Append a generated take (id, path, lane, model...). Hashes the file; ids are unique per shot."""
    project_dir = Path(project_dir).expanduser()
    if not take.get("id") or not take.get("path"):
        raise ValueError("a take needs 'id' and 'path'")
    path = safe_resolve_inside(project_dir, str(take["path"]))
    if not path.is_file():
        raise FileNotFoundError(f"Take file not found: {take['path']}")
    full = {"lane": "", "model": "", "gates": {}, "chosen": False, **take, "path": Path(str(take["path"])).as_posix(),
            "sha256": sha256_file(path), "created_at": take.get("created_at") or utc_now_iso()}

    def change(shot: dict[str, Any]) -> dict[str, Any]:
        if any(t["id"] == full["id"] for t in shot["takes"]):
            raise ValueError(f"take '{full['id']}' already exists on {shot_id}")
        return {**shot, "takes": [*shot["takes"], full]}

    _update_shot(project_dir, shot_id, change)
    return full


def reset_retry_budget(project_dir: Path, shot_id: str) -> None:
    """Picking a take is a human creative choice, so it restarts the bounded technical retry count."""
    with project_lock(project_dir):
        state = load_state(project_dir)
        save_state(project_dir, {
            **state,
            "revision_attempts": {**state.get("revision_attempts", {}), shot_id: 0},
            "failed_attempts": {**state.get("failed_attempts", {}), shot_id: 0},
        })


def choose_take(project_dir: Path, shot_id: str, take_id: str) -> dict[str, Any]:
    """Mark one take chosen, copy it to the shot's output path and re-receipt that path (movie shots)."""
    project_dir = Path(project_dir).expanduser()
    manifest = load_manifest(project_dir)
    shot = find_shot(manifest, shot_id)
    take = next((t for t in shot["takes"] if t["id"] == take_id), None)
    if take is None:
        raise KeyError(take_id)
    cut_rel = take.get("cut_path") or take["path"]  # a take with speech on a silent shot is cut from its muted copy
    src = safe_resolve_inside(project_dir, cut_rel)
    want_sha = take.get("cut_sha256") if take.get("cut_path") else take.get("sha256")
    if not src.is_file() or sha256_file(src) != want_sha:
        raise ValueError(f"take '{take_id}' is missing or changed since it was recorded")
    out_rel = shot.get("output_path")
    if out_rel:
        if Path(out_rel).as_posix() != Path(cut_rel).as_posix():
            copy_file_atomic(src, safe_resolve_inside(project_dir, out_rel))
        reset_retry_budget(project_dir, shot_id)
        register_image(project_dir, out_rel, artifact_id=shot_id, stage="shot", tool=f"vault:{take.get('lane', '')}",
                       model=str(take.get("model", "")), notes=f"chosen take {take_id}")

    def change(s: dict[str, Any]) -> dict[str, Any]:
        return {**s, "takes": [{**t, "chosen": t["id"] == take_id} for t in s["takes"]]}

    chosen = next(t for t in _update_shot(project_dir, shot_id, change)["takes"] if t["id"] == take_id)
    return dict(chosen)


__all__ = [
    "anchors", "character", "choose_take", "identity_block", "image_verified", "load_manifest", "load_vault",
    "location", "product", "record_keyframe", "record_take", "shot_refs", "style_bible", "upgrade_manifest",
]
