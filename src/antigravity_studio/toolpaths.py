"""Binary discovery that survives GUI launchers (Gemini.app, Antigravity App, Claude Desktop).

macOS GUI apps spawn local MCP servers with a minimal PATH (/usr/bin:/bin:/usr/sbin:/sbin),
so Homebrew's ffmpeg or a user-level uv is invisible to a plain shutil.which(). We search
PATH first, then the well-known install prefixes, and never mutate the caller's PATH.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

_EXTRA_DIRS = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "/opt/local/bin",
    "/home/linuxbrew/.linuxbrew/bin",
    "~/.local/bin",
    "~/.cargo/bin",
    "~/.npm-global/bin",
)


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def extra_search_dirs() -> list[str]:
    """Return existing well-known binary directories (expanded), in priority order.

    AGSTUDIO_STRICT_PATH=1 disables the fallback (used to simulate a clean machine in CI).
    """
    if os.environ.get("AGSTUDIO_STRICT_PATH") == "1":
        return []
    dirs: list[str] = []
    for raw in _EXTRA_DIRS:
        try:
            expanded = str(Path(raw).expanduser())
        except OSError:
            continue
        if _safe_is_dir(Path(expanded)) and expanded not in dirs:
            dirs.append(expanded)
    return dirs


def which(name: str) -> str | None:
    """Locate an executable on PATH, falling back to well-known prefixes GUI apps omit."""
    try:
        found = shutil.which(name)
    except OSError:
        found = None
    if found:
        return found
    current = os.environ.get("PATH", "").split(os.pathsep)
    fallback = [d for d in extra_search_dirs() if d not in current]
    if not fallback:
        return None
    try:
        return shutil.which(name, path=os.pathsep.join(fallback))
    except OSError:
        return None


def ffmpeg_exe() -> str | None:
    """ffmpeg for media work: AGSTUDIO_FFMPEG, then PATH/well-known dirs, then the bundled imageio-ffmpeg
    wheel binary (so a plain `pip install` / `uvx` works with no Homebrew and no system changes)."""
    override = os.environ.get("AGSTUDIO_FFMPEG")
    if override and _safe_is_file(Path(override)):
        return override
    found = which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        return None
    return bundled if bundled and _safe_is_file(Path(bundled)) else None


def ffprobe_exe() -> str | None:
    """ffprobe when available (AGSTUDIO_FFPROBE or PATH); None means media.probe_media parses `ffmpeg -i`."""
    override = os.environ.get("AGSTUDIO_FFPROBE")
    if override and _safe_is_file(Path(override)):
        return override
    return which("ffprobe")
