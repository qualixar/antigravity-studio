"""~/Downloads intake for Google Flow, Flow Music, Genie, Stitch and Pomelli exports.

Kinds: Flow/Genie video, Flow Music audio, Stitch exports (zip, html, svg, or an image with
"stitch" in its name), and stills. Any other .png/.jpg/.jpeg/.webp is image intake:
"pomelli_image" when "pomelli" is in the name, else "flow_image" (Nano Banana keyframes,
turnaround sheets, product packshots). Images land in assets/images.

Safety model: files are COPIED (never moved or deleted), partial downloads and files still
being written are skipped, every media file is ffprobe-verified, images are decoded with Pillow
(PNG/JPEG/WEBP only, at least 64x64), Stitch zips are checked for path traversal, and each
accepted file gets a SHA-256 receipt plus a ledger entry so a re-scan is idempotent.
"""

from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image

from antigravity_studio.hashing import (
    copy_file_atomic,
    project_lock,
    read_json,
    safe_resolve_inside,
    sha256_file,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.media import probe_media

LEDGER_REL = "assets/.downloads-ledger.json"
RECEIPTS_REL = "receipts/downloads"
VIDEO_EXT = frozenset({".mp4", ".mov", ".m4v", ".webm"})
AUDIO_EXT = frozenset({".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"})
STITCH_EXT = frozenset({".zip", ".html", ".htm", ".png", ".jpg", ".jpeg", ".webp", ".svg"})
IMAGE_EXT = frozenset({".png", ".jpg", ".jpeg", ".webp"})
IMAGE_FORMATS = frozenset({"PNG", "JPEG", "WEBP"})
MIN_IMAGE_SIDE = 64
PARTIAL_SUFFIXES = (".crdownload", ".part", ".download", ".tmp", ".partial")
MAX_FILE_BYTES = 8 * 1024**3
DEST_DIRS = {
    "flow_video": "assets/flow",
    "genie_clip": "assets/genie",
    "flow_music": "assets/music",
    "stitch_export": "assets/stitch",
    "flow_image": "assets/images",
    "pomelli_image": "assets/images",
}


def classify_download(path: Path) -> str | None:
    """Map a downloaded filename to an intake kind, or None to ignore it."""
    name = path.name.lower()
    ext = path.suffix.lower()
    if name.endswith(PARTIAL_SUFFIXES) or name.startswith("."):
        return None
    if "stitch" in name and ext in STITCH_EXT:
        return "stitch_export"
    if ext in VIDEO_EXT:
        return "genie_clip" if "genie" in name else "flow_video"
    if ext in AUDIO_EXT:
        return "flow_music"
    if ext in IMAGE_EXT:
        return "pomelli_image" if "pomelli" in name else "flow_image"
    return None


def _verify_image(path: Path) -> tuple[bool, str, dict[str, Any]]:
    try:
        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img:  # verify() leaves the handle unusable, so reopen
            width, height = img.size
            fmt = img.format or "unknown"
    except (OSError, SyntaxError, ValueError, EOFError, Image.DecompressionBombError) as exc:
        return False, f"unreadable image: {exc}", {}
    if fmt not in IMAGE_FORMATS:
        return False, f"unsupported image format {fmt} (need PNG, JPEG or WEBP)", {}
    if width < MIN_IMAGE_SIDE or height < MIN_IMAGE_SIDE:
        return False, f"image too small ({width}x{height}); need at least {MIN_IMAGE_SIDE}x{MIN_IMAGE_SIDE}", {}
    return True, "", {"width": width, "height": height, "format": fmt}


def _verify(kind: str, path: Path) -> tuple[bool, str, dict[str, Any]]:
    if kind in ("flow_video", "genie_clip"):
        info = probe_media(path)
        if not info.get("ok") or not info.get("has_video") or float(info.get("duration_sec", 0)) <= 0:
            return False, f"ffprobe found no playable video ({info.get('error', 'no video stream')})", {}
        return True, "", {k: info.get(k) for k in ("duration_sec", "width", "height", "fps", "has_audio")}
    if kind == "flow_music":
        info = probe_media(path)
        if not info.get("ok") or not info.get("has_audio") or float(info.get("duration_sec", 0)) <= 0:
            return False, f"ffprobe found no playable audio ({info.get('error', 'no audio stream')})", {}
        return True, "", {k: info.get(k) for k in ("duration_sec", "audio_codec")}
    ext = path.suffix.lower()
    if ext == ".zip":
        try:
            with zipfile.ZipFile(path) as zf:
                names = zf.namelist()
        except zipfile.BadZipFile as exc:
            return False, f"invalid zip: {exc}", {}
        unsafe = [n for n in names if n.startswith(("/", "\\")) or ".." in Path(n).parts or ":" in n]
        if unsafe:
            return False, f"unsafe zip entry paths (zip-slip): {unsafe[:3]}", {}
        return True, "", {"entries": len(names)}
    if ext in IMAGE_EXT:
        return _verify_image(path)
    return True, "", {}


def _load_ledger(project_dir: Path) -> dict[str, Any]:
    path = project_dir / LEDGER_REL
    if path.is_file():
        try:
            raw = read_json(path)
            if isinstance(raw, dict) and isinstance(raw.get("files"), dict):
                return raw
        except (OSError, json.JSONDecodeError):
            pass
    return {"schema_version": "1.0.0", "watermark_mtime": 0.0, "files": {}}


def _unique_dest(project_dir: Path, rel_dir: str, name: str, sha: str) -> str:
    rel = f"{rel_dir}/{name}"
    dest = safe_resolve_inside(project_dir, rel)
    if dest.exists() and sha256_file(dest) != sha:
        rel = f"{rel_dir}/{Path(name).stem}-{sha[:8]}{Path(name).suffix}"
    return rel


def watch_downloads(
    project_dir: Path,
    *,
    downloads_dir: str | None = None,
    since_hours: float = 24.0,
    settle_sec: float = 3.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Scan a downloads folder once and ingest new, verified creative exports into assets/."""
    project_dir = Path(project_dir).expanduser()
    source_dir = Path(downloads_dir).expanduser() if downloads_dir else Path.home() / "Downloads"
    if not source_dir.is_dir():
        return {"ok": False, "error": f"Downloads folder not found: {source_dir}"}
    now = time.time()

    with project_lock(project_dir):
        ledger = _load_ledger(project_dir)
        floor = max(float(ledger.get("watermark_mtime", 0.0)) - 1.0, now - since_hours * 3600.0)
        known = ledger["files"]
        ingested: list[dict[str, Any]] = []
        rejected: list[dict[str, str]] = []
        metrics = {"scanned": 0, "ignored": 0, "too_old": 0, "still_settling": 0, "already_ingested": 0}
        newest = float(ledger.get("watermark_mtime", 0.0))

        for src in sorted(source_dir.iterdir()):
            if not src.is_file() or src.is_symlink():
                continue
            metrics["scanned"] += 1
            kind = classify_download(src)
            if kind is None:
                metrics["ignored"] += 1
                continue
            stat = src.stat()
            if stat.st_mtime < floor:
                metrics["too_old"] += 1
                continue
            if now - stat.st_mtime < settle_sec:
                metrics["still_settling"] += 1
                continue
            if stat.st_size == 0 or stat.st_size > MAX_FILE_BYTES:
                rejected.append({"source": str(src), "kind": kind, "reason": f"size {stat.st_size} bytes out of range"})
                continue
            sha = sha256_file(src)
            if sha in known:
                metrics["already_ingested"] += 1
                newest = max(newest, stat.st_mtime)
                continue
            ok, reason, facts = _verify(kind, src)
            if not ok:
                rejected.append({"source": str(src), "kind": kind, "reason": reason})
                continue
            dest_rel = _unique_dest(project_dir, DEST_DIRS[kind], src.name, sha)
            receipt_rel = f"{RECEIPTS_REL}/{sha[:16]}.receipt.json"
            entry = {
                "kind": kind,
                "source": str(src),
                "dest": dest_rel,
                "sha256": sha,
                "bytes": stat.st_size,
                "facts": facts,
                "receipt": receipt_rel,
                "ingested_at": utc_now_iso(),
            }
            if not dry_run:
                copy_file_atomic(src, safe_resolve_inside(project_dir, dest_rel))
                if sha256_file(safe_resolve_inside(project_dir, dest_rel)) != sha:
                    rejected.append({"source": str(src), "kind": kind, "reason": "copy hash mismatch"})
                    continue
                write_json_atomic(safe_resolve_inside(project_dir, receipt_rel), {"schema_version": "1.0.0", **entry})
                known[sha] = entry
            ingested.append(entry)
            newest = max(newest, stat.st_mtime)

        if not dry_run:
            write_json_atomic(
                project_dir / LEDGER_REL,
                {**ledger, "files": known, "watermark_mtime": newest, "updated_at": utc_now_iso()},
            )

    next_hint = (
        "Bind an intake file to a manifest slot with `agstudio ingest <project> --source <assets/...> --id <shot_id> ...`."
        if ingested
        else "Nothing new. Download the clip from Flow/Genie/Flow Music/Stitch, then run this again."
    )
    return {
        "ok": True,
        "downloads_dir": str(source_dir),
        "dry_run": dry_run,
        "ingested": ingested,
        "rejected": rejected,
        "metrics": metrics,
        "next_step": next_hint,
    }
