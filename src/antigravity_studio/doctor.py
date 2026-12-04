"""Pre-flight environment, live Chrome CDP, and MCP readiness doctor."""

from __future__ import annotations

import json
import os
import platform
import socket
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from antigravity_studio import __version__
from antigravity_studio.plugin_install import PLUGIN_NAME, antigravity_plugins_root
from antigravity_studio.toolpaths import ffmpeg_exe, ffprobe_exe, which

_PLUGIN_FIX = "Fix: `agstudio install-plugin --target antigravity --launcher installed`, then restart Antigravity."


def _safe_is_file(path: Path, blocked: list[str] | None = None) -> bool:
    try:
        return path.is_file()
    except OSError:
        if blocked is not None:
            blocked.append(str(path))
        return False


def _safe_exists(path: Path, blocked: list[str] | None = None) -> bool:
    try:
        return path.exists()
    except OSError:
        if blocked is not None:
            blocked.append(str(path))
        return False


def chrome_user_data_dirs(
    system: str | None = None, env: Mapping[str, str] | None = None, home: Path | None = None
) -> list[Path]:
    """Candidate Chrome/Chromium user-data dirs for an OS, most likely first. Pure: no filesystem access."""
    system = system or platform.system()
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    if system == "Darwin":
        support = home / "Library" / "Application Support"
        return [support / "Google" / "Chrome", support / "Chromium", support / "Google" / "Chrome Beta"]
    if system == "Windows":
        local = Path(env["LOCALAPPDATA"]) if env.get("LOCALAPPDATA") else home / "AppData" / "Local"
        return [
            local / "Google" / "Chrome" / "User Data",
            local / "Chromium" / "User Data",
            local / "Google" / "Chrome Beta" / "User Data",
        ]
    if system == "Linux":
        config = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else home / ".config"
        return [config / "google-chrome", config / "chromium", config / "google-chrome-beta"]
    return []


def _find_devtools_port_file(blocked: list[str] | None) -> Path | None:
    """First existing DevToolsActivePort across candidate dirs; sandbox-blocked probes go to `blocked`."""
    for data_dir in chrome_user_data_dirs():
        candidate = data_dir / "DevToolsActivePort"
        if _safe_is_file(candidate, blocked):
            return candidate
    return None


def _probe_chrome_cdp(timeout: float = 1.0, *, blocked: list[str] | None = None) -> dict[str, Any]:
    """Perform a live check on Chrome DevTools Protocol (HTTP /json/version or native DevToolsActivePort WS socket)."""
    active_port_file = _find_devtools_port_file(blocked)
    port = 9222
    ws_path: str | None = None
    port_file_present = active_port_file is not None
    if active_port_file is not None:
        try:
            lines = [ln.strip() for ln in active_port_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if lines and lines[0].isdigit():
                port = int(lines[0])
            if len(lines) >= 2 and lines[1].startswith("/devtools/"):
                ws_path = lines[1]
        except OSError:
            if blocked is not None:
                blocked.append(str(active_port_file))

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
        "devtools_port_file_present": port_file_present,
        "endpoint": url,
    }


def _read_agy_mcps(blocked: list[str] | None = None) -> dict[str, bool]:
    cfg_path = Path.home() / ".gemini" / "config" / "mcp_config.json"
    if not _safe_is_file(cfg_path, blocked):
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


def _plugin_mcp_problem(plugin_dir: Path) -> tuple[str | None, str | None]:
    """Check the native plugin's own mcp_config.json. Returns (problem, command); problem None = usable."""
    cfg_path = plugin_dir / "mcp_config.json"
    if not _safe_is_file(cfg_path):
        return f"plugin has no mcp_config.json at {cfg_path}", None
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return f"plugin mcp_config.json is unreadable ({exc.__class__.__name__})", None
    servers = raw.get("mcpServers") if isinstance(raw, dict) else None
    entries = [spec for spec in (servers or {}).values() if isinstance(spec, dict)] if isinstance(servers, dict) else []
    if not entries:
        return "plugin mcp_config.json lists no MCP server", None
    enabled = [spec for spec in entries if not spec.get("disabled", False)]
    if not enabled:
        return "the plugin's MCP server is disabled", None
    command = enabled[0].get("command")
    if not isinstance(command, str) or not command.strip():
        return "the plugin's MCP server has no command", None
    is_path = os.sep in command or "/" in command  # a bare name like `uvx` is resolved on PATH by the host
    try:
        if is_path and not (os.path.isfile(command) and os.access(command, os.X_OK)):
            return f"the plugin's launcher {command} does not exist or is not executable", command
    except OSError as exc:
        return f"cannot inspect plugin launcher {command} ({exc.__class__.__name__})", command
    return None, command


def antigravity_studio_mcp_status(blocked: list[str] | None = None) -> dict[str, Any]:
    """Is the antigravity-studio MCP server wired into Antigravity, by the native plugin or by mcp_config.json?"""
    plugin_dir = antigravity_plugins_root() / PLUGIN_NAME
    plugin_installed = _safe_is_file(plugin_dir / "plugin.json", blocked)
    problem, command = _plugin_mcp_problem(plugin_dir) if plugin_installed else (None, None)
    via_plugin = plugin_installed and problem is None
    via_config = bool(_read_agy_mcps(blocked).get(PLUGIN_NAME))
    sources = [name for name, used in (("plugin", via_plugin), ("mcp_config", via_config)) if used]
    return {
        "configured": bool(sources),
        "source": "+".join(sources) or None,
        "plugin_installed": plugin_installed,
        "plugin_dir": str(plugin_dir),
        "plugin_command": command,
        "problem": problem,
    }


def run_doctor() -> dict[str, Any]:
    """Inspect required runtime binaries, optional tools, live Chrome CDP, and Antigravity MCP config."""
    blocked_probes: list[str] = []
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

    mcps = _read_agy_mcps(blocked_probes)
    studio_mcp = antigravity_studio_mcp_status(blocked_probes)
    mcp_configured = {
        key: mcps.get(key, False)
        for key in ("notebooklm", "stitch", "chrome-devtools", "superlocalmemory")
    }
    mcp_configured[PLUGIN_NAME] = studio_mcp["configured"]

    cdp = _probe_chrome_cdp(blocked=blocked_probes)
    plugin_installed = studio_mcp["plugin_installed"]
    gemini_app_installed = platform.system() == "Darwin" and _safe_exists(Path("/Applications/Gemini.app"), blocked_probes)
    recordly_installed = platform.system() == "Darwin" and _safe_exists(Path("/Applications/Recordly.app"), blocked_probes)

    required_ok = bool(binaries["ffmpeg"])  # ffprobe optional: probe falls back to parsing `ffmpeg -i`
    warnings: list[str] = []
    install_hints: list[str] = []

    if not binaries["ffmpeg"]:
        install_hints.append("Install FFmpeg: macOS `brew install ffmpeg`, Ubuntu `sudo apt install ffmpeg`, Windows `winget install Gyan.FFmpeg`.")
    if not cdp["live"]:
        warnings.append(
            f"Chrome CDP HTTP endpoint (127.0.0.1:{cdp.get('port', 9222)}/json/version) did not respond. "
            "For the Flow lane run `agstudio browser setup` (it opens the studio's own Chrome). For the legacy "
            "DevTools path, start Chrome with --remote-debugging-port=9222."
        )
    if not binaries["hyperframes"]:
        warnings.append("HyperFrames not installed: animated end cards use the built-in FFmpeg renderer (degraded_fallback=true).")
    for name in ("notebooklm", "stitch", "chrome-devtools"):
        if not mcp_configured.get(name):
            warnings.append(f"MCP '{name}' not enabled in ~/.gemini/config/mcp_config.json (config check only; run live MCP ping after restart).")
    if not studio_mcp["configured"]:
        if studio_mcp["problem"]:
            warnings.append(f"MCP '{PLUGIN_NAME}' is not usable from the native plugin: {studio_mcp['problem']}. {_PLUGIN_FIX}")
        else:
            warnings.append(f"MCP '{PLUGIN_NAME}' is not configured for Antigravity (no native plugin, no "
                            f"~/.gemini/config/mcp_config.json entry). {_PLUGIN_FIX}")

    captions = _complex_caption_readiness(blocked_probes)
    if not captions["ready"]:
        warnings.append(captions["hint"])
    if blocked_probes:
        unique_blocked = list(dict.fromkeys(blocked_probes))
        warnings.append(
            f"Host sandbox restricted {len(unique_blocked)} probe(s) ({', '.join(unique_blocked[:3])}). "
            "In Gemini for Mac, enable 'Allow full file access' on the Local MCP connector. Only if probes are still "
            "blocked, add Gemini in System Settings -> Privacy & Security -> Files and Folders."
        )
    profiles = _mcp_profiles(warnings)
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
        "antigravity_studio_mcp": studio_mcp,
        "chrome_cdp": cdp,
        "recordly_installed": recordly_installed,
        "antigravity_plugin_installed": plugin_installed,
        "gemini_app_installed": gemini_app_installed,
        "complex_script_captions": captions,
        "warnings": warnings,
        "install_hints": install_hints,
        "studio": _studio_readiness(),
        "mcp_profiles": profiles,
    }


def _mcp_profiles(warnings: list[str]) -> dict[str, Any]:
    """How many tools each MCP profile lists, and whether the environment selects a valid one."""
    from antigravity_studio import tool_profiles
    from antigravity_studio.mcp_server import (
        all_tool_names,  # lazy: the server module imports this one
    )

    raw = tool_profiles.selected_raw(None)
    try:
        selected = tool_profiles.canonical(raw)
    except tool_profiles.UnknownProfile as exc:
        warnings.append(f"{tool_profiles.ENV_VAR}: {exc}")
        selected = f"invalid ({raw})"
    report = tool_profiles.describe(all_tool_names(), selected)
    return {"selected": report["selected"], "total_tools": report["total_tools"], "env_var": report["env_var"],
            "listed_tools": {name: row["listed_tools"] for name, row in report["profiles"].items()}}


def _studio_readiness() -> dict[str, Any]:
    """v0.3: the API key (masked), lane order and managed runtimes, so setup can be checked in one place.

    Review LOW 24 (WS1.7). Every probe is best effort: doctor must never fail because one of them did.
    """
    out: dict[str, Any] = {}
    try:
        from antigravity_studio import keystore

        found = keystore.resolve_key()
        out["google_key"] = {"connected": found is not None,
                             "masked": keystore.mask(found.value) if found else None,
                             "source": found.source if found else None}
    except Exception as exc:  # noqa: BLE001 - a broken keychain is reported, not raised
        out["google_key"] = {"connected": False, "error": type(exc).__name__}
    try:
        from antigravity_studio import lanes

        cfg = lanes.load_config()
        out["lanes"] = {"order": list(cfg.order), "lane_f_mode": cfg.lane_f_mode,
                        "has_flow_subscription": cfg.has_flow_subscription}
    except Exception as exc:  # noqa: BLE001
        out["lanes"] = {"error": type(exc).__name__}
    try:
        from antigravity_studio import runtimes

        status = runtimes.runtime_status()
        out["runtimes"] = {name: bool((info or {}).get("present")) for name, info in
                           (status.get("runtimes") or {}).items()}
    except Exception as exc:  # noqa: BLE001
        out["runtimes"] = {"error": type(exc).__name__}
    return out


def _complex_caption_readiness(blocked: list[str] | None = None) -> dict[str, Any]:
    """Can Hindi/Indic captions be shaped correctly (Pillow raqm, possibly via the helper process)?"""
    from antigravity_studio.captions import FRIBIDI_HINT, raqm_available, render_caption_batch

    if raqm_available():
        return {"ready": True, "mode": "in-process", "hint": ""}
    import tempfile

    try:
        with tempfile.TemporaryDirectory() as tmp:
            res = render_caption_batch([{"text": "\u0939\u093f\u0902\u0926\u0940", "out": f"{tmp}/probe.png",
                                         "max_width": 400}])
    except OSError as exc:
        if blocked is not None:
            blocked.append(f"caption-tempdir:{exc.__class__.__name__}")
        return {
            "ready": False,
            "mode": "sandbox-blocked",
            "hint": f"Host sandbox blocked the Hindi caption shaping probe ({exc}). Grant 'Allow full file access' to verify shaping.",
        }
    if res.get("ok"):
        return {"ready": True, "mode": "helper-process", "hint": ""}
    return {"ready": False, "mode": "unavailable",
            "hint": FRIBIDI_HINT}
