"""`agstudio install-plugin`: native Antigravity plugin + Gemini.app Local MCP + Claude Code setup.

GUI apps (Gemini.app, the Antigravity App) launch local MCP servers with a minimal PATH, so the
installer always writes an ABSOLUTE launcher. When it runs inside an ephemeral uvx environment it
writes a pinned `uvx --from antigravity-studio==<version>` launcher instead of a cache path that a
`uv cache clean` would delete.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from importlib import resources
from pathlib import Path
from typing import Any

from antigravity_studio import __version__
from antigravity_studio.hashing import utc_now_iso
from antigravity_studio.toolpaths import which

PLUGIN_NAME = "antigravity-studio"
TARGETS = ("antigravity", "gemini-app", "claude-code", "all")
LAUNCHERS = ("auto", "installed", "uvx", "npx")
GEMINI_APP_DESCRIPTION = (
    "Verified AI video, movie and Shorts studio (Google Flow, Flow Music, Genie, Stitch, HyperFrames, "
    "FFmpeg) with 7 fail-closed reliability gates and a YouTube copyright pre-flight gate."
)


def plugin_kit_dir() -> Path:
    """Locate the bundled plugin kit (wheel: antigravity_studio/plugin_kit; source tree: ./plugin)."""
    packaged = Path(str(resources.files("antigravity_studio").joinpath("plugin_kit")))
    if (packaged / "plugin.json").is_file():
        return packaged
    source = Path(__file__).resolve().parents[2] / "plugin"
    if (source / "plugin.json").is_file():
        return source
    raise FileNotFoundError("Bundled Antigravity plugin kit not found (reinstall antigravity-studio).")


def _is_ephemeral_env() -> bool:
    prefix = str(Path(sys.prefix).resolve())
    return "archive-v" in prefix or "/.cache/uv/" in prefix or "/uv/cache/" in prefix or "builds-v" in prefix


def resolve_launcher(mode: str = "auto") -> dict[str, Any]:
    """Return an absolute {command, args, kind} that starts `agstudio mcp` from any GUI app."""
    if mode not in LAUNCHERS:
        raise ValueError(f"launcher must be one of {LAUNCHERS}")
    if mode == "auto":
        mode = "uvx" if _is_ephemeral_env() and which("uvx") else "installed"
    if mode == "uvx":
        uvx = which("uvx")
        if not uvx:
            raise FileNotFoundError("uvx not found; install uv (https://docs.astral.sh/uv/) or use --launcher installed")
        return {"command": uvx, "args": ["--quiet", "--from", f"antigravity-studio=={__version__}", "agstudio", "mcp"],
                "kind": "uvx"}
    if mode == "npx":
        npx = which("npx")
        if not npx:
            raise FileNotFoundError("npx not found; install Node.js 18+ or use --launcher installed")
        return {"command": npx, "args": ["-y", f"@qualixar/antigravity-studio@{__version__}", "mcp"], "kind": "npx"}
    script = Path(sys.executable).parent / ("agstudio.exe" if os.name == "nt" else "agstudio")
    if script.is_file():
        return {"command": str(script), "args": ["mcp"], "kind": "installed"}
    return {"command": sys.executable, "args": ["-m", "antigravity_studio", "mcp"], "kind": "python"}


def _command_line(launcher: dict[str, Any]) -> str:
    return shlex.join([launcher["command"], *launcher["args"]])


def install_antigravity(launcher: dict[str, Any], *, plugins_dir: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Copy the plugin kit into the Antigravity global plugins folder with an absolute launcher."""
    root = Path(plugins_dir or os.environ.get("AGSTUDIO_ANTIGRAVITY_PLUGINS_DIR") or "~/.gemini/config/plugins")
    root = root.expanduser()
    dest = root / PLUGIN_NAME
    result: dict[str, Any] = {"target": "antigravity", "plugin_dir": str(dest), "launcher": launcher, "dry_run": dry_run}
    if dry_run:
        return {**result, "ok": True}
    kit = plugin_kit_dir()
    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".{PLUGIN_NAME}.staging-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(kit, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    mcp_cfg = {"mcpServers": {"studio": {"command": launcher["command"], "args": launcher["args"]}}}
    (staging / "mcp_config.json").write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")
    carried: list[str] = []
    if (dest / "skills").is_dir():  # keep companion skills (install-skills) across plugin upgrades
        for skill in sorted((dest / "skills").iterdir()):
            if skill.is_dir() and not (staging / "skills" / skill.name).exists():
                shutil.copytree(skill, staging / "skills" / skill.name)
                carried.append(skill.name)
    backup = None
    if dest.exists():
        backup = root / f"{PLUGIN_NAME}.bak-{utc_now_iso().replace(':', '').replace('-', '')}"
        os.replace(dest, backup)
    os.replace(staging, dest)
    return {
        **result,
        "ok": True,
        "backup_of_previous": str(backup) if backup else None,
        "companion_skills_kept": carried,
        "instructions": [
            f"Installed the Antigravity plugin at {dest}",
            "Restart Antigravity (App, IDE or `agy`) and check it with: agy plugin list",
            "Ask the agent: 'Run studio_doctor' to confirm ffmpeg and the tools are ready.",
        ],
    }


def gemini_app_setup(launcher: dict[str, Any]) -> dict[str, Any]:
    """Return the exact values for Gemini.app -> Customise -> Connectors -> + Custom -> Local MCP."""
    skill = plugin_kit_dir() / "skills" / PLUGIN_NAME / "SKILL.md"
    command = _command_line(launcher)
    return {
        "target": "gemini-app",
        "ok": True,
        "name": "Antigravity Studio",
        "description": GEMINI_APP_DESCRIPTION,
        "command": command,
        "skill_markdown_path": str(skill),
        "skill_markdown": skill.read_text(encoding="utf-8"),
        "instructions": [
            "Open Gemini.app -> Customise -> Connectors -> + Custom -> Local MCP (menu names can vary by app version).",
            "Name: Antigravity Studio",
            f"Command: {command}",
            "Tick 'Allow full file access' only if you want it to read ~/Downloads and write the ~/Desktop package.",
            f"Optional skill: Customise -> Skills -> add the contents of {skill}",
            "Then ask Gemini: 'Run studio_doctor'.",
        ],
    }


def claude_code_setup(launcher: dict[str, Any]) -> dict[str, Any]:
    """Return the one-line `claude mcp add` command (printed, never executed for you)."""
    command = f"claude mcp add --scope user {PLUGIN_NAME} -- {_command_line(launcher)}"
    return {"target": "claude-code", "ok": True, "command": command,
            "instructions": [f"Run in a terminal: {command}", "Then in Claude Code: /mcp to confirm it is connected."]}


def install_plugin(
    target: str = "antigravity",
    *,
    launcher: str = "auto",
    plugins_dir: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Install/print setup for one target or all of them."""
    if target not in TARGETS:
        return {"ok": False, "error": f"target must be one of {TARGETS}"}
    try:
        resolved = resolve_launcher(launcher)
        results: list[dict[str, Any]] = []
        if target in ("antigravity", "all"):
            results.append(install_antigravity(resolved, plugins_dir=plugins_dir, dry_run=dry_run))
        if target in ("gemini-app", "all"):
            results.append(gemini_app_setup(resolved))
        if target in ("claude-code", "all"):
            results.append(claude_code_setup(resolved))
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    instructions = [line for res in results for line in res.get("instructions", [])]
    return {
        "ok": all(r.get("ok") for r in results),
        "version": __version__,
        "launcher": resolved,
        "results": results,
        "instructions": instructions,
    }
