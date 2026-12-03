"""Find and launch the user's installed Chrome with a dedicated profile and a debugging port.

Chrome 136+ ignores --remote-debugging-port on the DEFAULT profile, so the studio uses its own
``--user-data-dir`` under the per-user data folder. Chrome starts as a normal user window with no
automation flags, so Google sees an ordinary browser. The port is recorded in ``browser.json``.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import utc_now_iso, write_json_atomic
from antigravity_studio.paths import user_data_dir
from antigravity_studio.toolpaths import which

PROFILE_DIRNAME = "chrome-profile"
STATE_FILENAME = "browser.json"
START_TIMEOUT_SEC = 25.0
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
LINUX_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
# Flags the studio refuses to pass: they mark the browser as automated.
FORBIDDEN_FLAGS = ("--enable-automation", "--headless", "--remote-debugging-pipe", "--disable-blink-features")


def _no_chrome() -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "chrome_not_found", "Google Chrome is not installed in a standard place.",
        "Install Google Chrome, then run browser setup again.", {"kind": "human", "reason": "install_chrome"}))


def find_chrome(
    *, platform: str | None = None, env: Mapping[str, str] | None = None,
    is_file: Callable[[Path], bool] = Path.is_file, find_on_path: Callable[[str], str | None] = which,
) -> Path | None:
    """The installed Chrome executable for this OS, or None."""
    plat = platform if platform is not None else sys.platform
    environ = env if env is not None else os.environ
    if plat == "darwin":
        candidates = [Path(MAC_CHROME)]
    elif plat.startswith("win"):
        roots = [environ.get("ProgramFiles"), environ.get("ProgramFiles(x86)"), environ.get("LOCALAPPDATA")]
        candidates = [Path(r) / "Google" / "Chrome" / "Application" / "chrome.exe" for r in roots if r]
    else:
        found = (find_on_path(name) for name in LINUX_NAMES)
        candidates = [Path(f) for f in found if f]
    return next((c for c in candidates if is_file(c)), None)


def free_port() -> int:
    """A free localhost TCP port (bound and released; the window of reuse is tiny and checked by the caller)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def port_alive(port: int, timeout: float = 1.0) -> bool:
    """True when a Chrome DevTools endpoint answers on 127.0.0.1:port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as resp:
            return bool(resp.status == 200)
    except (OSError, urllib.error.URLError, ValueError):
        return False


def profile_dir() -> Path:
    return user_data_dir() / PROFILE_DIRNAME


def state_path() -> Path:
    return user_data_dir() / STATE_FILENAME


def read_state() -> dict[str, Any]:
    try:
        raw = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def download_dir() -> Path:
    """Where the studio Chrome saves downloads: the profile's own setting, else Chrome's default (~/Downloads)."""
    prefs = profile_dir() / "Default" / "Preferences"
    try:
        chosen = (json.loads(prefs.read_text(encoding="utf-8")).get("download") or {}).get("default_directory")
    except (OSError, ValueError, AttributeError):
        chosen = None
    return Path(chosen) if chosen else Path.home() / "Downloads"


def build_command(chrome: Path, profile: Path, port: int, url: str | None) -> list[str]:
    """The exact Chrome command line: dedicated profile, loopback debugging port, nothing that signals automation."""
    cmd = [str(chrome), f"--user-data-dir={profile}", f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
           "--no-first-run", "--no-default-browser-check"]
    if url:
        cmd.append(url)
    return cmd


def ensure_chrome(
    url: str | None = None, *, popen: Callable[..., Any] = subprocess.Popen,
    alive: Callable[[int], bool] = port_alive, sleep: Callable[[float], None] = time.sleep,
    chrome: Path | None = None, timeout: float = START_TIMEOUT_SEC,
) -> dict[str, Any]:
    """Reuse the running studio Chrome, or start it. Returns {port, relaunched, profile, chrome}."""
    saved = read_state()
    port = saved.get("port")
    if isinstance(port, int) and alive(port):
        return {"port": port, "relaunched": False, "profile": str(profile_dir()), "chrome": saved.get("chrome", "")}
    exe = chrome or find_chrome()
    if exe is None:
        raise _no_chrome()
    profile = profile_dir()
    profile.mkdir(parents=True, exist_ok=True)
    new_port = free_port()
    cmd = build_command(exe, profile, new_port, url)
    popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + timeout
    while not alive(new_port):
        if time.monotonic() > deadline:
            raise StudioError(StudioFailure(
                ErrorClass.RETRYABLE, "chrome_start_timeout", "Chrome did not open its debugging port in time.",
                "Close other Chrome windows that use the studio profile, then run browser setup again.",
                {"kind": "retry_later", "after_sec": 5.0}))
        sleep(0.25)
    write_json_atomic(state_path(), {"port": new_port, "chrome": str(exe), "profile": str(profile), "started_at": utc_now_iso()})
    return {"port": new_port, "relaunched": True, "profile": str(profile), "chrome": str(exe)}


def bring_to_front(*, platform: str | None = None, run: Callable[..., Any] = subprocess.run) -> bool:
    """Raise the Chrome window (macOS only; elsewhere the message to the human is enough)."""
    if (platform if platform is not None else sys.platform) != "darwin":
        return False
    try:
        run(["open", "-a", "Google Chrome"], check=False, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return True
