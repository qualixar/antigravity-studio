"""Pre-flight environment, live Chrome CDP, and MCP readiness doctor."""

from __future__ import annotations

import json
import platform
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from antigravity_studio import __version__
from antigravity_studio.toolpaths import ffmpeg_exe, ffprobe_exe, which


def _probe_chrome_cdp(timeout: float = 1.0) -> dict[str, Any]:
    """Perform a live check on Chrome DevTools Protocol (HTTP /json/version or native DevToolsActivePort WS socket)."""
    active_port_file = Path.home() / "Library" / "Application Support" / "Google" / "Chrome" / "DevToolsActivePort"
    port = 9222
    ws_path: str | None = None
    if active_port_file.is_file():
        try:
            lines = [ln.strip() for ln in active_port_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if lines and lines[0].isdigit():
                port = int(lines[0])
            if len(lines) >= 2 and lines[1].startswith("/devtools/"):
                ws_path = lines[1]
        except OSError:
            pass

    url = f"http://127.0.0.1:{port}/json/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status == 200:
                info = json.loads(resp.read().decode("utf-8", errors="ignore"))
                return {
                    "live": True,
                    "mode": "http_json_version",
                    "port": port,
                    "browser": info.get("Browser", "Chrome"),
                    "endpoint": url,
                }
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        pass

    # Modern Chrome `chrome://inspect/#remote-debugging` (`--autoConnect`) exposes CDP WS without HTTP /json/version.
    if ws_path:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout):
                return {
                    "live": True,
                    "mode": "devtools_active_port_ws",
                    "port": port,
                    "endpoint": f"ws://127.0.0.1:{port}{ws_path}",
                }
        except OSError:
            pass

    return {
        "live": False,
        "mode": "unreachable",
        "port": port,
        "devtools_port_file_present": active_port_file.is_file(),
        "endpoint": url,
    }


def _read_agy_mcps() -> dict[str, bool]:
    cfg_path = Path.home() / ".gemini" / "config" / "mcp_config.json"
    if not cfg_path.is_file():
        return {}
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        servers = raw.get("mcpServers", raw)
        if not isinstance(servers, dict):
            return {}
        return {
            name: not bool(spec.get("disabled", False))
            for name, spec in servers.items()
            if isinstance(spec, dict)
        }
    except (OSError, json.JSONDecodeError):
        return {}


def run_doctor() -> dict[str, Any]:
    """Inspect required runtime binaries, optional tools, live Chrome CDP, and Antigravity MCP config."""
    binaries = {
        "ffmpeg": ffmpeg_exe(),
        "ffprobe": ffprobe_exe(),
        "uv": which("uv"),
        "uvx": which("uvx"),
        "node": which("node"),
        "npx": which("npx"),
        "agy": which("agy"),
        "nlm": which("nlm"),
        "notebooklm_mcp": which("notebooklm-mcp"),
        "hyperframes": which("hyperframes"),
    }

    mcps = _read_agy_mcps()
    mcp_configured = {
        key: mcps.get(key, False)
        for key in ("notebooklm", "stitch", "chrome-devtools", "superlocalmemory", "antigravity-studio")
    }

    cdp = _probe_chrome_cdp()
    plugin_dir = Path.home() / ".gemini" / "config" / "plugins" / "antigravity-studio"
    plugin_installed = (plugin_dir / "plugin.json").is_file()
    gemini_app_installed = platform.system() == "Darwin" and Path("/Applications/Gemini.app").exists()
    recordly_installed = platform.system() == "Darwin" and Path("/Applications/Recordly.app").exists()

    required_ok = bool(binaries["ffmpeg"])  # ffprobe optional: probe falls back to parsing `ffmpeg -i`
    warnings: list[str] = []
    install_hints: list[str] = []

    if not binaries["ffmpeg"]:
        install_hints.append("Install FFmpeg: macOS `brew install ffmpeg`, Ubuntu `sudo apt install ffmpeg`, Windows `winget install Gyan.FFmpeg`.")
    if not cdp["live"]:
        warnings.append(
            "Chrome CDP HTTP endpoint (127.0.0.1:9222/json/version) did not respond. Enable chrome://inspect/#remote-debugging or launch Chrome with --remote-debugging-port=9222."
        )
    if not binaries["hyperframes"]:
        warnings.append("HyperFrames CLI not found on PATH (animated FFmpeg renderer available with degraded_fallback=true).")
    for name in ("notebooklm", "stitch", "chrome-devtools", "antigravity-studio"):
        if name == "antigravity-studio" and plugin_installed:
            continue
        if not mcp_configured.get(name):
            warnings.append(f"MCP '{name}' not enabled in ~/.gemini/config/mcp_config.json (config check only; run live MCP ping after restart).")

    captions = _complex_caption_readiness()
    if not captions["ready"]:
        warnings.append(captions["hint"])
    if not plugin_installed:
        install_hints.append("Optional: `agstudio install-plugin --target antigravity` adds the native Antigravity plugin.")

    return {
        "ok": required_ok,
        "version": __version__,
        "platform": platform.system(),
        "required_runtime_ready": required_ok,
        "binaries": {k: bool(v) for k, v in binaries.items()},
        "media_probe": "ffprobe" if binaries["ffprobe"] else "ffmpeg-fallback",
        "binary_paths": binaries,
        "antigravity_mcps_configured": mcp_configured,
        "chrome_cdp": cdp,
        "recordly_installed": recordly_installed,
        "antigravity_plugin_installed": plugin_installed,
        "gemini_app_installed": gemini_app_installed,
        "complex_script_captions": captions,
        "warnings": warnings,
        "install_hints": install_hints,
    }


def _complex_caption_readiness() -> dict[str, Any]:
    """Can Hindi/Indic captions be shaped correctly (Pillow raqm, possibly via the helper process)?"""
    from antigravity_studio.captions import raqm_available, render_caption_batch

    if raqm_available():
        return {"ready": True, "mode": "in-process", "hint": ""}
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        res = render_caption_batch([{"text": "\u0939\u093f\u0902\u0926\u0940", "out": f"{tmp}/probe.png",
                                     "max_width": 400}])
    if res.get("ok"):
        return {"ready": True, "mode": "helper-process", "hint": ""}
    return {"ready": False, "mode": "unavailable",
            "hint": "Hindi/Indic captions need FriBiDi: macOS `brew install fribidi`, Ubuntu `sudo apt install libfribidi0`."}
