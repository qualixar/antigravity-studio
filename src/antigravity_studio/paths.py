"""Per-user data locations (cross-platform) and the plugin-directory guard.

Every function takes optional ``platform`` / ``env`` / ``home`` so tests and callers can
resolve paths for any operating system without touching the real environment.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure

APP_DIR_NAME = "antigravity-studio"
DATA_DIR_ENV = "AGSTUDIO_DATA_DIR"
# Written into the data folder by setup and runtime installs; uninstall --purge-data only deletes a custom
# AGSTUDIO_DATA_DIR that carries it (pre-release review CRITICAL 3).
DATA_DIR_MARKER = ".antigravity-studio-data"
_PLUGINS_PARTS = (".gemini", "config", "plugins")


def _plugins_dir(home: Path) -> Path:
    return home.joinpath(*_PLUGINS_PARTS)


def assert_not_plugin_dir(path: Path, *, home: Path | None = None) -> Path:
    """Return ``path`` unchanged, or raise when it sits inside ``~/.gemini/config/plugins``.

    The plugin directory is managed by the host application; runtime data written there would
    be wiped on every plugin update.
    """
    base_home = home if home is not None else Path.home()
    plugins = _plugins_dir(base_home).resolve()
    candidate = path.resolve()
    if candidate == plugins or plugins in candidate.parents:
        raise StudioError(
            StudioFailure(
                error_class=ErrorClass.FIX_INPUT,
                code="data_dir_in_plugins",
                message="The studio will not store its files inside the Antigravity plugins folder.",
                action="Choose a different folder, or unset AGSTUDIO_DATA_DIR to use the default.",
                fix={"kind": "edit_input", "field": DATA_DIR_ENV},
                detail=f"refused path: {candidate}",
            )
        )
    return path


def _platform_base(platform: str, env: Mapping[str, str], home: Path) -> Path:
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_DIR_NAME
    if platform.startswith("win"):
        local = env.get("LOCALAPPDATA")
        root = Path(local) if local else home / "AppData" / "Local"
        return root / APP_DIR_NAME
    xdg = env.get("XDG_DATA_HOME")
    root = Path(xdg) if xdg else home / ".local" / "share"
    return root / APP_DIR_NAME


def user_data_dir(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Return the per-user data directory (``AGSTUDIO_DATA_DIR`` overrides the OS default)."""
    resolved_env = env if env is not None else os.environ
    resolved_home = home if home is not None else Path.home()
    override = resolved_env.get(DATA_DIR_ENV)
    if override:
        result = Path(override).expanduser()
    else:
        result = _platform_base(platform if platform is not None else sys.platform, resolved_env, resolved_home)
    return assert_not_plugin_dir(result, home=resolved_home)


def runtimes_dir(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Return the directory that holds downloaded runtimes."""
    return user_data_dir(platform=platform, env=env, home=home) / "runtimes"


def default_data_dir(*, platform: str | None = None, env: Mapping[str, str] | None = None,
                     home: Path | None = None) -> Path:
    """The OS default data folder, ignoring any AGSTUDIO_DATA_DIR override."""
    base_env = {k: v for k, v in (env if env is not None else os.environ).items() if k != DATA_DIR_ENV}
    return _platform_base(platform if platform is not None else sys.platform, base_env,
                          home if home is not None else Path.home())


def mark_data_dir(path: Path) -> None:
    """Create ``path`` and its studio marker (best effort: a read-only disk must not break setup)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        marker = path / DATA_DIR_MARKER
        if not marker.exists():
            marker.write_text("This folder holds Antigravity Studio data and may be deleted by its uninstaller.\n",
                              encoding="utf-8")
    except OSError:
        pass
