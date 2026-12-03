"""Managed runtimes (Node.js, agent-browser, the two face models) fetched only through the allowlist.

Nothing here talks to the network itself: ``ensure_runtime`` hands the download to the allowlisted
fetcher (pinned URL, pinned SHA-256), and every other function only looks at what is already on disk.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.fetch import (
    AllowlistItem,
    FetchResult,
    current_platform,
    fetch_allowlisted,
    load_allowlist,
    select_item,
)
from antigravity_studio.paths import mark_data_dir, runtimes_dir
from antigravity_studio.toolpaths import which

RUNTIME_NAMES = ("node", "agent-browser", "sface", "yunet")
MIN_NODE_MAJOR = 18
HYPERFRAMES_MISSING_NOTE = "HyperFrames not installed: animated end cards use the built-in FFmpeg renderer."
_NODE_VERSION_RE = re.compile(r"^v?(\d+)\.")
_NODE_PROBE_TIMEOUT_SEC = 10

Fetcher = Callable[..., FetchResult]


@dataclass(frozen=True)
class RuntimeInfo:
    """A managed runtime that is ready to use."""

    name: str
    version: str
    path: Path
    root: Path
    sha256: str
    cached: bool
    extra: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- layout


def _bad_layout(detail: str) -> StudioError:
    return StudioError(
        StudioFailure(
            error_class=ErrorClass.INTERNAL,
            code="runtime_layout_unexpected",
            message="A downloaded runtime does not look the way the studio expected.",
            action="Remove the runtime folder shown in the details and install it again.",
            fix={"kind": "run", "command": "agstudio runtimes install --names node"},
            detail=detail,
        )
    )


def _unknown_runtime(name: str) -> StudioError:
    return StudioError(
        StudioFailure(
            error_class=ErrorClass.FIX_INPUT,
            code="unknown_runtime",
            message=f"'{name}' is not a runtime the studio manages.",
            action=f"Choose one of: {', '.join(RUNTIME_NAMES)}.",
            fix={"kind": "edit_input", "field": "name"},
            detail=f"name={name}",
        )
    )


def _is_windows(platform: str) -> bool:
    return platform.startswith("win")


def _node_layout(extracted: Path, platform: str) -> tuple[Path, dict[str, str]]:
    """Find node/npm/npx inside the single top-level folder of the extracted archive."""
    tops = [p for p in extracted.iterdir() if p.is_dir()] if extracted.is_dir() else []
    if len(tops) != 1:
        raise _bad_layout(f"expected one top folder in {extracted}, found {len(tops)}")
    top = tops[0]
    if _is_windows(platform):
        node, npm, npx = top / "node.exe", top / "npm.cmd", top / "npx.cmd"
    else:
        node, npm, npx = top / "bin" / "node", top / "bin" / "npm", top / "bin" / "npx"
    if not node.is_file():
        raise _bad_layout(f"{node} is missing")
    return node, {"npm": str(npm), "npx": str(npx)}


def _info(name: str, item: AllowlistItem, path: Path, *, cached: bool, platform: str) -> RuntimeInfo:
    if name == "node":
        node, extra = _node_layout(path, platform)
        return RuntimeInfo(name, item.version, node, path.parent, item.sha256, cached, extra)
    return RuntimeInfo(name, item.version, path, path.parent, item.sha256, cached, {})


# --------------------------------------------------------------------------- public API


def ensure_runtime(
    name: str,
    *,
    platform: str | None = None,
    dest_root: Path | None = None,
    fetcher: Fetcher = fetch_allowlisted,
) -> RuntimeInfo:
    """Download (or reuse) a managed runtime and return its usable path."""
    if name not in RUNTIME_NAMES:
        raise _unknown_runtime(name)
    plat = platform or current_platform()
    if dest_root is None:
        mark_data_dir(runtimes_dir().parent)  # the default data folder: recognisable by uninstall --purge-data
    result = fetcher(name, platform=plat, dest_root=dest_root)
    return _info(name, result.item, result.path, cached=result.cached, platform=plat)


def _expected_path(item: AllowlistItem, dest_root: Path) -> Path:
    base = dest_root / item.id / item.version
    return base / "extracted" if item.archive else base / item.filename


def find_runtime(
    name: str,
    *,
    platform: str | None = None,
    dest_root: Path | None = None,
    allowlist_path: Path | None = None,
) -> RuntimeInfo | None:
    """Return the runtime if it is already on disk; never downloads."""
    if name not in RUNTIME_NAMES:
        raise _unknown_runtime(name)
    plat = platform or current_platform()
    try:
        item = select_item(load_allowlist(allowlist_path), name, plat)
    except StudioError:
        return None  # this computer has no build of that runtime
    path = _expected_path(item, dest_root if dest_root is not None else runtimes_dir())
    if not path.exists():
        return None
    try:
        return _info(name, item, path, cached=True, platform=plat)
    except StudioError:
        return None  # half-extracted or damaged: treat as absent


def node_major(path: str) -> int | None:
    """The major version printed by ``<path> --version``, or None when it cannot be read."""
    try:
        done = subprocess.run(
            [path, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_NODE_PROBE_TIMEOUT_SEC, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = _NODE_VERSION_RE.match((done.stdout or "").strip()) if done.returncode == 0 else None
    return int(match.group(1)) if match else None


def resolve_node(
    *,
    which_fn: Callable[[str], str | None] = which,
    version_fn: Callable[[str], int | None] = node_major,
    platform: str | None = None,
    dest_root: Path | None = None,
) -> str | None:
    """System Node (>= 18) first, then the managed one if it is already downloaded."""
    system = which_fn("node")
    if system:
        major = version_fn(system)
        if major is not None and major >= MIN_NODE_MAJOR:
            return system
    managed = find_runtime("node", platform=platform, dest_root=dest_root)
    return str(managed.path) if managed else None


def identity_model_paths(
    *, platform: str | None = None, dest_root: Path | None = None
) -> tuple[Path, Path] | None:
    """(yunet, sface) model files when both are already downloaded, else None."""
    yunet = find_runtime("yunet", platform=platform, dest_root=dest_root)
    sface = find_runtime("sface", platform=platform, dest_root=dest_root)
    if yunet is None or sface is None:
        return None
    return yunet.path, sface.path


# --------------------------------------------------------------------------- status


def _runtime_entry(
    name: str, plat: str, dest_root: Path, which_fn: Callable[[str], str | None]
) -> dict[str, Any]:
    try:
        select_item(load_allowlist(), name, plat)
        available = True
    except StudioError:
        available = False
    found = find_runtime(name, platform=plat, dest_root=dest_root) if available else None
    return {
        "available": available,
        "present": found is not None,
        "version": found.version if found else None,
        "path": str(found.path) if found else None,
        "extra": dict(found.extra) if found else {},
        "system": which_fn(name),
    }


def _node_summary(
    entry: dict[str, Any], version_fn: Callable[[str], int | None]
) -> dict[str, Any]:
    system = entry["system"]
    major = version_fn(system) if system else None
    if system and major is not None and major >= MIN_NODE_MAJOR:
        return {"system": system, "system_major": major, "usable": system, "source": "system"}
    managed = entry["path"]
    return {"system": system, "system_major": major, "usable": managed,
            "source": "managed" if managed else None}


def runtime_status(
    *,
    platform: str | None = None,
    dest_root: Path | None = None,
    which_fn: Callable[[str], str | None] = which,
    version_fn: Callable[[str], int | None] = node_major,
) -> dict[str, Any]:
    """What is installed, what the computer already has, and what is missing. Never downloads."""
    plat = platform or current_platform()
    root = dest_root if dest_root is not None else runtimes_dir()
    entries = {name: _runtime_entry(name, plat, root, which_fn) for name in RUNTIME_NAMES}
    hyper = which_fn("hyperframes")
    return {
        "ok": True,
        "platform": plat,
        "dest_root": str(root),
        "runtimes": entries,
        "node": _node_summary(entries["node"], version_fn),
        "hyperframes": {"installed": bool(hyper), "path": hyper,
                        "note": "" if hyper else HYPERFRAMES_MISSING_NOTE},
    }
