"""Desktop launch packager: verified master + thumbnail + captions + SEO sheet + PACKAGE.json.

Fail-closed: a studio master needs a fresh, passing gates.json; any other deliverable (reel,
movie master) needs a fresh derived SHA-256 receipt and a passing Gate 7. A package is built
in a temporary folder and swapped in atomically; an existing package is never overwritten
without overwrite=True.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from antigravity_studio import __version__
from antigravity_studio.captions import sec_to_srt_ts
from antigravity_studio.derived import find_fresh_receipt_for_path
from antigravity_studio.hashing import (
    copy_file_atomic,
    read_json,
    safe_resolve_inside,
    sha256_file,
    utc_now_iso,
)
from antigravity_studio.media import extract_keyframe, probe_media
from antigravity_studio.originality import verify_copyright
from antigravity_studio.state import gates_report_is_fresh_and_valid

THUMB_CANDIDATES = ("exports/thumbnail.jpg", "exports/thumbnail.png", "exports/thumbnail.webp")


def _load(project_dir: Path, name: str) -> dict[str, Any] | None:
    path = project_dir / name
    if not path.is_file():
        return None
    try:
        raw = read_json(path)
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def _chapters(studio: dict[str, Any] | None, movie: dict[str, Any] | None) -> list[str]:
    rows: list[tuple[float, str]] = []
    if studio:
        t = 0.0
        for shot in sorted(studio.get("shots", []), key=lambda s: int(s.get("order", 0))):
            rows.append((t, str(shot.get("era_label") or shot.get("id"))))
            t += float(shot.get("duration_sec", 0))
    elif movie:
        durations: dict[str, float] = {}
        for shot in movie.get("shots", []):
            durations[shot.get("scene_id", "")] = durations.get(shot.get("scene_id", ""), 0.0) + float(
                shot.get("duration_sec", 0)
            )
        t = 0.0
        for scene in sorted(movie.get("scenes", []), key=lambda s: int(s.get("order", 0))):
            rows.append((t, str(scene.get("title") or scene.get("id"))))
            t += durations.get(scene.get("id", ""), 0.0)
    if len(rows) < 3 or rows[0][0] != 0.0:
        return []  # YouTube needs >= 3 chapters starting at 0:00
    return [f"{sec_to_srt_ts(ts)[3:8]} {label}" for ts, label in rows]


def _seo_markdown(
    title: str,
    studio: dict[str, Any] | None,
    movie: dict[str, Any] | None,
    master: dict[str, Any],
    gate7: dict[str, Any],
) -> str:
    desc = ""
    tags: list[str] = []
    languages: list[str] = []
    if studio:
        brand = studio.get("brand", {})
        desc = f"{brand.get('name', '')}: {brand.get('tagline', '')} {brand.get('category', '')}".strip(": ")
        tags = [brand.get("name", ""), "AI film", "Google Flow", "Antigravity Studio"]
    if movie:
        desc = str(movie.get("logline", "")) or desc
        tags = [*movie.get("seo_tags", []), "AI movie", "Indian sci-fi", "Google Flow", "Antigravity Studio"]
        languages = list(movie.get("languages", []))
    chapters = _chapters(studio, movie)
    lines = [
        f"# {title}",
        "",
        "## Title",
        title,
        "",
        "## Description (first 150 characters carry the search snippet)",
        desc or "TODO: one sentence that states what the viewer gets.",
        "",
        "## Tags",
        ", ".join(t for t in tags if t),
        "",
    ]
    if chapters:
        lines += ["## Chapters", *chapters, ""]
    if languages:
        lines += ["## Audio tracks", ", ".join(languages), ""]
    lines += [
        "## Upload checklist",
        "- YouTube Studio > Altered or synthetic content: answer YES when realistic people or scenes are AI-generated.",
        (f"- Format: {master.get('width')}x{master.get('height')} @ {master.get('fps')} fps, "
        f"{master.get('duration_sec')} s ({'Shorts/Reels vertical' if master.get('is_vertical') else 'long-form'})."),
        f"- Originality pre-flight (Gate 7): {'PASS' if gate7.get('passed') else 'FAIL'} - {gate7.get('summary', '')}",
        "- Gate 7 is a mechanical pre-flight scan, not legal clearance or a Content ID match.",
        "- thumbnail.* is the provided thumbnail or a frame grab placeholder; replace a frame grab with a designed one.",
        "",
    ]
    return "\n".join(lines)


def export_desktop(
    project_dir: Path,
    *,
    dest_root: str | None = None,
    master_rel: str | None = None,
    thumbnail_rel: str | None = None,
    overwrite: bool = False,
    allow_unverified: bool = False,
) -> dict[str, Any]:
    """Package a verified deliverable into <dest_root>/<project_id>-Launch-Package/."""
    project_dir = Path(project_dir).expanduser()
    studio = _load(project_dir, "studio.manifest.json")
    movie = _load(project_dir, "movie.manifest.json")
    meta = studio or movie
    if meta is None:
        return {"ok": False, "error": "No studio.manifest.json or movie.manifest.json in project."}
    project_id = str(meta.get("project_id", "project"))
    title = str(meta.get("title", project_id))
    if master_rel is None:
        master_rel = "exports/master.mp4" if studio else "exports/movie_master.mp4"
    try:
        master = safe_resolve_inside(project_dir, master_rel)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not master.is_file():
        return {"ok": False, "error": f"Deliverable not found: {master_rel}"}

    gate7 = verify_copyright(project_dir)
    verification: dict[str, Any] = {"gate7_passed": bool(gate7["passed"]), "allow_unverified": allow_unverified}
    problems: list[str] = []
    if studio and Path(master_rel).as_posix() == "exports/master.mp4":
        fresh, report, reason = gates_report_is_fresh_and_valid(project_dir, master_rel=master_rel)
        passed = bool(fresh and report and report.get("overall_pass"))
        verification.update({"gates_fresh": fresh, "gates_overall_pass": passed, "gates_reason": reason})
        if not passed:
            problems.append(f"Reliability gates are not fresh and passing ({reason}); run `agstudio verify` first.")
    else:
        rec = find_fresh_receipt_for_path(project_dir, master_rel)
        verification["derived_receipt"] = rec.get("artifact_id") if rec else None
        if rec is None:
            problems.append(f"No fresh SHA-256 receipt for {master_rel} (missing, or file changed after render).")
    if not gate7["passed"]:
        problems.append("Gate 7 copyright/originality failed: " + "; ".join(gate7["issues"][:3]))
    if problems and not allow_unverified:
        return {"ok": False, "error": " ".join(problems), "verification": verification}

    info = probe_media(master)
    if not info.get("ok"):
        return {"ok": False, "error": f"Deliverable unreadable: {info.get('error')}"}
    master_facts = {
        "file": master.name,
        "width": info["width"],
        "height": info["height"],
        "fps": info["fps"],
        "duration_sec": info["duration_sec"],
        "is_vertical": info["height"] > info["width"],
        "is_4k": max(info["width"], info["height"]) >= 3840,
    }

    root = Path(dest_root).expanduser() if dest_root else Path.home() / "Desktop"
    root.mkdir(parents=True, exist_ok=True)
    final_dir = root / f"{project_id}-Launch-Package"
    if final_dir.exists() and not overwrite:
        return {"ok": False, "error": f"{final_dir} already exists; pass overwrite=True / --overwrite to replace it."}
    staging = root / f".{final_dir.name}.staging-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        copy_file_atomic(master, staging / master.name)
        thumb_src = None
        for cand in ([thumbnail_rel] if thumbnail_rel else []) + list(THUMB_CANDIDATES):
            try:
                path = safe_resolve_inside(project_dir, cand)
            except ValueError:
                continue
            if path.is_file():
                thumb_src = path
                break
        if thumb_src is not None:
            copy_file_atomic(thumb_src, staging / f"thumbnail{thumb_src.suffix.lower()}")
        elif not extract_keyframe(master, float(info["duration_sec"]) / 3.0, staging / "thumbnail.jpg"):
            raise OSError("could not extract a thumbnail frame")
        for folder in ("captions", "exports"):
            for srt in sorted((project_dir / folder).glob("*.srt")) if (project_dir / folder).is_dir() else []:
                copy_file_atomic(srt, staging / srt.name)
        (staging / "SEO.md").write_text(_seo_markdown(title, studio, movie, master_facts, gate7), encoding="utf-8")
        files = {p.name: sha256_file(p) for p in sorted(staging.iterdir()) if p.is_file()}
        package = {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "title": title,
            "created_at": utc_now_iso(),
            "agstudio_version": __version__,
            "master": master_facts,
            "verification": verification,
            "files": files,
        }
        (staging / "PACKAGE.json").write_text(json.dumps(package, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        backup = None
        if final_dir.exists():
            backup = root / f".{final_dir.name}.replaced-{os.getpid()}"
            os.replace(final_dir, backup)
        os.replace(staging, final_dir)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
    except OSError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return {"ok": False, "error": f"Packaging failed: {exc}"}
    return {
        "ok": True,
        "package_dir": str(final_dir),
        "files": sorted(files) + ["PACKAGE.json"],
        "master": master_facts,
        "verification": verification,
        "warning": "Exported WITHOUT full verification." if problems else None,
    }
