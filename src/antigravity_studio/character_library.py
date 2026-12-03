"""E6: a per-user library of approved characters, reusable across projects.

A character saved here is copied (with every view, turnaround and outfit plate it names) to
``<user data>/library/characters/<cid>/files/`` with a SHA-256 manifest, and every file is verified again
before it is copied into another project. The movie manifest belongs to the vault module: ``library use``
copies files only and returns the entry plus the exact command that registers it.
"""

from __future__ import annotations

import copy
import importlib
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import (
    ARTIFACT_ID_RE,
    copy_file_atomic,
    read_json,
    sha256_file,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.paths import user_data_dir
from antigravity_studio.project_view import fix_input, project_path, safe_file, shell_quote
from antigravity_studio.tool_registry import studio_tool

LIBRARY_MANIFEST = "library.json"
PROJECT_CAST_DIR = "cast"


def _vault() -> Any:
    return importlib.import_module("antigravity_studio.vault")


def library_root() -> Path:
    return user_data_dir() / "library" / "characters"


def _check_cid(cid: str) -> str:
    if not isinstance(cid, str) or not ARTIFACT_ID_RE.match(cid):
        raise fix_input("bad_character_id", f"'{cid}' is not a valid character id.",
                        "Use lowercase letters, numbers, - and _ (for example: rudra).")
    return cid


def _image_paths(entry: dict[str, Any]) -> list[str]:
    """Every project-relative file the character entry names, in a stable order, without repeats."""
    found: list[str] = []
    sheet = entry.get("turnaround_sheet")
    if isinstance(sheet, str) and sheet:
        found.append(sheet)
    views = entry.get("views")
    if isinstance(views, dict):
        found.extend(v for v in views.values() if isinstance(v, str) and v)
    for outfit in entry.get("outfits") or []:
        plate = outfit.get("plate") if isinstance(outfit, dict) else None
        if isinstance(plate, str) and plate:
            found.append(plate)
    return list(dict.fromkeys(found))


def _stored_names(rels: list[str]) -> dict[str, str]:
    """Map each project path to a flat, unique file name inside the library entry."""
    names: dict[str, str] = {}
    used: set[str] = set()
    for rel in rels:
        base = Path(rel).name
        candidate, n = base, 1
        while candidate in used:
            n += 1
            candidate = f"{Path(base).stem}_{n}{Path(base).suffix}"
        used.add(candidate)
        names[rel] = candidate
    return names


def _rewrite(entry: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    """A copy of the entry whose file paths point at cast/<flat name>."""
    new = copy.deepcopy(entry)

    def fix(rel: Any) -> Any:
        return f"{PROJECT_CAST_DIR}/{names[rel]}" if isinstance(rel, str) and rel in names else rel

    if "turnaround_sheet" in new:
        new["turnaround_sheet"] = fix(new["turnaround_sheet"])
    if isinstance(new.get("views"), dict):
        new["views"] = {k: fix(v) for k, v in new["views"].items()}
    new["outfits"] = [{**o, "plate": fix(o.get("plate"))} if isinstance(o, dict) else o
                      for o in new.get("outfits") or []]
    return new


@studio_tool("studio_library_save", ("library", "save"))
def studio_library_save(*, project_dir: str, cid: str) -> dict[str, Any]:
    """Save an approved character (entry plus all view files, with SHA-256) to your user library."""
    root = project_path(project_dir)
    _check_cid(cid)
    try:
        entry = _vault().character(root, cid)
    except KeyError as exc:
        raise fix_input("unknown_character", f"No character '{cid}' in this project.",
                        "Check the id with the cast list, then try again.") from exc
    if entry.get("approved") is not True:
        raise fix_input("character_not_approved", f"Character '{cid}' is not approved yet.",
                        "Approve the character first (agstudio cast approve), then save it.")
    rels = _image_paths(entry)
    names = _stored_names(rels)
    target = library_root() / cid
    files = []
    for rel in rels:
        source = safe_file(root, rel)
        if source is None:
            raise fix_input("missing_character_file", f"The file {rel} for '{cid}' is missing.",
                            "Restore the file or regenerate that view, then save again.")
        dest = target / "files" / names[rel]
        dest.parent.mkdir(parents=True, exist_ok=True)
        copy_file_atomic(source, dest)
        files.append({"name": names[rel], "sha256": sha256_file(dest), "bytes": dest.stat().st_size})
    manifest = {"cid": cid, "name": entry.get("name", cid), "saved_at": utc_now_iso(),
                "entry": _rewrite(entry, names), "files": files}
    write_json_atomic(target / LIBRARY_MANIFEST, manifest)
    return {"ok": True, "cid": cid, "path": str(target), "files": len(files)}


def _read_entry(cid: str) -> tuple[Path, dict[str, Any]]:
    target = library_root() / _check_cid(cid)
    try:
        manifest = read_json(target / LIBRARY_MANIFEST)
        if not isinstance(manifest, dict):
            raise TypeError("not an object")
    except (OSError, ValueError, TypeError) as exc:
        raise fix_input("not_in_library", f"No character '{cid}' in your library.",
                        "List what is saved with: agstudio library list") from exc
    return target, manifest


@studio_tool("studio_library_list", ("library", "list"))
def studio_library_list() -> dict[str, Any]:
    """List the characters saved in your user library."""
    items = []
    root = library_root()
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        try:
            data = read_json(folder / LIBRARY_MANIFEST)
        except (OSError, ValueError):
            continue  # a half-written or foreign folder is not a library entry
        if isinstance(data, dict):
            items.append({"cid": data.get("cid", folder.name), "name": data.get("name", ""),
                          "saved_at": data.get("saved_at", ""), "files": len(data.get("files", []))})
    return {"ok": True, "characters": items}


_VIEW_FLAGS = {"front": "--front", "three_quarter": "--three-quarter", "profile": "--profile"}


def _register_command(root: Path, cid: str, manifest: dict[str, Any]) -> str:
    """The complete ``agstudio cast create`` line that registers the copied character (name, identity, views)."""
    entry = manifest.get("entry") if isinstance(manifest.get("entry"), dict) else {}
    name = str(entry.get("name") or manifest.get("name") or cid)
    parts = ["agstudio cast create", "--project-dir", shell_quote(str(root)), "--cid", shell_quote(cid),
             "--name", shell_quote(name), "--identity-block", shell_quote(str(entry.get("identity_block") or name))]
    views = entry.get("views") if isinstance(entry.get("views"), dict) else {}
    for slot, flag in _VIEW_FLAGS.items():
        rel = views.get(slot)
        if isinstance(rel, str) and rel:
            parts += [flag, shell_quote(str(root / rel))]
    return " ".join(parts)


@studio_tool("studio_library_use", ("library", "use"))
def studio_library_use(*, project_dir: str, cid: str) -> dict[str, Any]:
    """Copy a library character's files into the project's cast/ folder and return how to register it."""
    root = project_path(project_dir)
    target, manifest = _read_entry(cid)
    copied = []
    for item in manifest.get("files", []):
        name = str(item.get("name", ""))
        source = target / "files" / Path(name).name
        if Path(name).name != name or not source.is_file() or sha256_file(source) != item.get("sha256"):
            raise fix_input("library_file_changed", f"A file of library character '{cid}' is missing or changed.",
                            "Save the character to the library again from a project that still has it.")
        dest = root / PROJECT_CAST_DIR / name
        if dest.exists() and sha256_file(dest) != item["sha256"]:
            raise fix_input("cast_file_exists", f"{PROJECT_CAST_DIR}/{name} already exists with different content.",
                            "Rename or remove that file, then run library use again.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            copy_file_atomic(source, dest)
        copied.append(f"{PROJECT_CAST_DIR}/{name}")
    command = _register_command(root, cid, manifest)
    return {"ok": True, "cid": cid, "files": copied, "entry": manifest.get("entry", {}),
            "register": {"command": command, "note": "Run this command to register the character; this tool "
                         "copies files only and does not edit the manifest."}}
