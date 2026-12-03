"""E9: a YouTube package from approved work: a 1280x720 thumbnail, chapters, tags and description placeholders.

Nothing is invented. The thumbnail is the highest-scoring approved keyframe with no text burned in, the
chapter times come from the shot durations, the tags come from the title words, and the description is a
placeholder for the creator to write.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import sha256_file, utc_now_iso, write_json_atomic
from antigravity_studio.project_view import (
    candidate_score,
    fix_input,
    keyframe_of,
    keyframe_rel,
    load_manifest,
    project_path,
    safe_file,
    shot_duration,
    shots_of,
)
from antigravity_studio.tool_registry import studio_tool

THUMB_SIZE = (1280, 720)
PACKAGE_DIR = "package"
THUMB_REL = f"{PACKAGE_DIR}/thumbnail.jpg"
JSON_REL = f"{PACKAGE_DIR}/youtube.json"
MAX_TAGS = 15
MIN_CHAPTERS = 3
MIN_CHAPTER_SEC = 10
DESCRIPTION_LANGS = {
    "en": "[Write a two or three sentence summary of the film here.]",
    "hi": "[यहाँ फ़िल्म का दो-तीन वाक्य का सार लिखें।]",
}
_STOP = frozenset(["the", "and", "for", "with", "from", "that", "this", "your", "you", "are", "was", "has", "have", "into", "about", "over", "out", "how", "why", "what"])


def _timestamp(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def chapters_for(shots: list[dict[str, Any]]) -> list[dict[str, str]]:
    """One chapter per shot, timed from the cumulative durations. The first starts at 0:00."""
    chapters, elapsed = [], 0.0
    for index, shot in enumerate(shots, start=1):
        title = str(shot.get("chapter_title") or shot.get("title") or f"Shot {index}")
        chapters.append({"time": _timestamp(elapsed), "title": title})
        elapsed += shot_duration(shot)
    return chapters


def tags_from(title: str) -> list[str]:
    words = re.findall(r"[^\W_]{3,}", title.lower())
    return list(dict.fromkeys(w for w in words if w not in _STOP))[:MAX_TAGS]


def best_keyframe(project_dir: Path, shots: list[dict[str, Any]]) -> tuple[dict[str, Any], str, Path]:
    """The approved keyframe with the highest score (earliest shot wins ties)."""
    best: tuple[float, int] | None = None
    pick: tuple[dict[str, Any], str, Path] | None = None
    for index, shot in enumerate(shots):
        rel = keyframe_rel(shot)
        path = safe_file(project_dir, rel)
        if keyframe_of(shot).get("status") != "approved" or rel is None or path is None:
            continue
        score = candidate_score(shot, rel, project_dir)
        rank = (score if score is not None else -1.0, -index)
        if best is None or rank > best:
            best, pick = rank, (shot, rel, path)
    if pick is None:
        raise fix_input("no_approved_keyframe", "No approved keyframe image was found for a thumbnail.",
                        "Approve at least one storyboard keyframe first.")
    return pick


def write_thumbnail(source: Path, dest: Path) -> None:
    """Centre-crop to 16:9, resize to 1280x720 and save as a JPEG. No text is drawn."""
    from PIL import Image, ImageOps

    with Image.open(source) as img:
        fitted = ImageOps.fit(img.convert("RGB"), THUMB_SIZE, method=Image.Resampling.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fitted.save(dest, "JPEG", quality=90, optimize=True)


@studio_tool("studio_package_youtube", ("package", "youtube"))
def studio_package_youtube(*, project_dir: str, title: str, description_lang: str = "en") -> dict[str, Any]:
    """Build package/thumbnail.jpg (1280x720) and package/youtube.json (title, chapters, tags, placeholders)."""
    root = project_path(project_dir)
    if not isinstance(title, str) or not title.strip():
        raise fix_input("missing_title", "A title is required.", "Pass --title with the video title.")
    if description_lang not in DESCRIPTION_LANGS:
        raise fix_input("bad_language", f"Language '{description_lang}' is not supported here.", "Use en or hi.")
    _, manifest = load_manifest(root)
    shots = shots_of(manifest)
    shot, rel, source = best_keyframe(root, shots)
    thumb = root / THUMB_REL
    write_thumbnail(source, thumb)
    chapters = chapters_for(shots)
    valid = len(chapters) >= MIN_CHAPTERS and all(shot_duration(s) >= MIN_CHAPTER_SEC for s in shots)
    lines = "\n".join(f"{c['time']} {c['title']}" for c in chapters)
    payload = {
        "title": title.strip(), "description_lang": description_lang,
        "description": f"{DESCRIPTION_LANGS[description_lang]}\n\n{lines}\n",
        "chapters": chapters, "chapters_valid_for_youtube": valid,
        "tags": tags_from(title), "thumbnail": THUMB_REL, "thumbnail_source": rel,
        "thumbnail_shot": shot.get("id"), "thumbnail_sha256": sha256_file(thumb),
        "generated_at": utc_now_iso(),
    }
    write_json_atomic(root / JSON_REL, payload)
    return {"ok": True, "json_path": str(root / JSON_REL), "thumbnail_path": str(thumb),
            "chapters": len(chapters), "chapters_valid_for_youtube": valid, "thumbnail_shot": shot.get("id")}
