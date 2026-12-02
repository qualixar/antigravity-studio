"""`agstudio install-skills`: companion Qualixar skills (brief2mp4, brief2motion) for the creative hub.

Each skill is fetched from a PINNED release tag on GitHub, only its skill folder is extracted
(traversal-safe), the repository's LICENSE/NOTICE travel with it, and it is installed next to
the Antigravity Studio plugin, into Claude Code's skills folder, or zipped for the Gemini app's
Skills upload. Existing installs are backed up, never silently replaced.
"""

from __future__ import annotations

import os
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from antigravity_studio.hashing import utc_now_iso

COMPANIONS: dict[str, dict[str, str]] = {
    "brief2mp4": {
        "repo": "qualixar/brief2mp4",
        "tag": "v0.8.0",
        "path": "plugin/skills/brief2mp4",
        "summary": "Brief in, verified MP4 motion graphic out (HyperFrames, Three.js, Blender, ffmpeg).",
    },
    "brief2motion": {
        "repo": "qualixar/brief2motion",
        "tag": "v1.1.0",
        "path": "skills/brief2motion",
        "summary": "Brief in, measured motion website out (GSAP, Three.js, Lottie, Rive), hands off to brief2mp4.",
    },
}
SKILL_TARGETS = ("antigravity", "claude-code", "gemini-app")
LEGAL_FILES = ("LICENSE", "NOTICE")
MAX_ARCHIVE_BYTES = 400 * 1024**2


def _download(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "antigravity-studio-installer"})
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as fh:
        total = 0
        for chunk in iter(lambda: resp.read(1 << 20), b""):
            total += len(chunk)
            if total > MAX_ARCHIVE_BYTES:
                raise OSError("release archive exceeds size limit")
            fh.write(chunk)


def _safe_members(tar: tarfile.TarFile, prefix: str) -> list[tarfile.TarInfo]:
    members = []
    for member in tar.getmembers():
        parts = PurePosixPath(member.name).parts
        if not parts or member.name.startswith("/") or ".." in parts:
            raise OSError(f"unsafe archive entry: {member.name}")
        if member.issym() or member.islnk() or member.isdev():
            continue  # skills never need links or devices
        inner = PurePosixPath(*parts[1:]).as_posix()  # drop GitHub's <repo>-<tag>/ root
        if inner == prefix or inner.startswith(prefix + "/") or inner in LEGAL_FILES:
            members.append(member)
    return members


def fetch_skill(name: str, work: Path, *, archive: Path | None = None) -> Path:
    """Download (or use a local archive) and return the extracted skill folder, LICENSE included."""
    spec = COMPANIONS[name]
    if archive is None:
        archive = work / f"{name}.tar.gz"
        _download(f"https://codeload.github.com/{spec['repo']}/tar.gz/refs/tags/{spec['tag']}", archive)
    extract = work / f"{name}-src"
    with tarfile.open(archive, "r:gz") as tar:
        members = _safe_members(tar, spec["path"])
        if not any("SKILL.md" in m.name for m in members):
            raise OSError(f"{name}: SKILL.md not found under {spec['path']} in the release archive")
        if hasattr(tarfile, "data_filter"):  # Python >= 3.11.4 / 3.12: belt-and-braces with our own checks
            tar.extractall(extract, members=members, filter="data")
        else:  # pragma: no cover - early 3.11 patch releases; members were validated above
            tar.extractall(extract, members=members)
    root = next(p for p in extract.iterdir() if p.is_dir())
    skill_dir = root / spec["path"]
    for legal in LEGAL_FILES:
        if (root / legal).is_file() and not (skill_dir / legal).exists():
            shutil.copy2(root / legal, skill_dir / legal)
    return skill_dir


def _place(skill_dir: Path, dest: Path) -> str | None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if dest.exists():
        backup = dest.with_name(f"{dest.name}.bak-{utc_now_iso().replace(':', '').replace('-', '')}")
        os.replace(dest, backup)
    shutil.copytree(skill_dir, dest)
    return str(backup) if backup else None


def install_skills(
    names: list[str],
    *,
    target: str = "antigravity",
    dest_dir: str | None = None,
    archives: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Install companion skills for one target; `archives` maps name -> local .tar.gz (offline/tests)."""
    unknown = [n for n in names if n not in COMPANIONS]
    if unknown or not names:
        return {"ok": False, "error": f"Unknown or empty skill list {unknown}; available: {sorted(COMPANIONS)}"}
    if target not in SKILL_TARGETS:
        return {"ok": False, "error": f"target must be one of {SKILL_TARGETS}"}
    defaults = {
        "antigravity": "~/.gemini/config/plugins/antigravity-studio/skills",
        "claude-code": "~/.claude/skills",
        "gemini-app": "~/Desktop",
    }
    root = Path(dest_dir or defaults[target]).expanduser()
    installed: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="agstudio-skills-") as tmp:
        for name in names:
            try:
                local = Path(archives[name]) if archives and name in archives else None
                skill_dir = fetch_skill(name, Path(tmp), archive=local)
            except (OSError, tarfile.TarError, StopIteration) as exc:
                return {"ok": False, "error": f"{name}: {exc}", "installed": installed}
            spec = COMPANIONS[name]
            if target == "gemini-app":
                root.mkdir(parents=True, exist_ok=True)
                zip_path = root / f"{name}-{spec['tag']}-skill.zip"
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as zf:
                    for fp in sorted(skill_dir.rglob("*")):
                        if fp.is_file():
                            zf.write(fp, Path(name) / fp.relative_to(skill_dir))
                installed.append({"skill": name, "tag": spec["tag"], "zip": str(zip_path)})
            else:
                backup = _place(skill_dir, root / name)
                installed.append({"skill": name, "tag": spec["tag"], "path": str(root / name), "backup": backup})
    hint = {
        "antigravity": "Restart Antigravity; the skills load as part of the Antigravity Studio plugin.",
        "claude-code": "Restart Claude Code; the skills appear in the skill list.",
        "gemini-app": "Gemini app -> Customise -> Skills -> upload each .zip.",
    }[target]
    return {"ok": True, "target": target, "installed": installed,
            "instructions": [f"{i['skill']} {i['tag']} -> {i.get('path') or i.get('zip')}" for i in installed] + [hint]}
