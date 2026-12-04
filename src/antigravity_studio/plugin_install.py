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
import subprocess
import sys
from importlib import resources
from pathlib import Path
from typing import Any

from antigravity_studio import __version__, tool_profiles
from antigravity_studio.hashing import utc_now_iso
from antigravity_studio.toolpaths import which

PLUGIN_NAME = "antigravity-studio"
TARGETS = ("antigravity", "gemini-app", "claude-code", "codex", "all")
LAUNCHERS = ("auto", "installed", "uvx", "npx")
GEMINI_APP_DESCRIPTION = (
    "Verified AI video, movie and Shorts studio (Google Flow, Flow Music, Genie, Stitch, HyperFrames, "
    "FFmpeg) with 7 fail-closed reliability gates and a YouTube copyright pre-flight gate."
)
# Gemini for Mac only attaches Local MCP servers in Task mode; Chat mode is cloud-only.
GEMINI_APP_MODE = "Task"
GEMINI_APP_MODE_SHORTCUT = "\u2318."


def antigravity_plugins_root() -> Path:
    """The Antigravity global plugins folder (AGSTUDIO_ANTIGRAVITY_PLUGINS_DIR overrides, for tests and CI)."""
    return Path(os.environ.get("AGSTUDIO_ANTIGRAVITY_PLUGINS_DIR") or "~/.gemini/config/plugins").expanduser()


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
    prefix = Path(sys.prefix).resolve().as_posix().lower()  # as_posix: Windows cache paths use backslashes
    markers = ("archive-v", "/.cache/uv/", "/uv/cache/", "builds-v")
    return any(marker in prefix for marker in markers)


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


def with_profile(launcher: dict[str, Any], profile: str) -> dict[str, Any]:
    """The launcher with ``--profile`` after ``mcp`` (unchanged for ``all``, so old configs stay identical)."""
    if profile == tool_profiles.ALL:
        return launcher
    return {**launcher, "args": [*launcher["args"], "--profile", profile]}


def _command_line(launcher: dict[str, Any], *, windows: bool | None = None) -> str:
    """One pasteable command line, quoted for the shell of this OS (cmd.exe rules on Windows, POSIX elsewhere)."""
    parts = [launcher["command"], *launcher["args"]]
    if os.name == "nt" if windows is None else windows:
        return subprocess.list2cmdline(parts)
    return shlex.join(parts)


def _plugin_backups_root(plugins_root: Path) -> Path:
    """Keep upgrade backups OUTSIDE plugins/ so Antigravity never auto-discovers .bak-* copies as live MCP servers."""
    return plugins_root.parent / f"{plugins_root.name}-backups"


def _unique_backup_path(backups_root: Path, base_name: str) -> Path:
    candidate = backups_root / base_name
    suffix = 1
    while candidate.exists():
        candidate = backups_root / f"{base_name}-{suffix}"
        suffix += 1
    return candidate


def _relocate_legacy_backups(plugins_root: Path, backups_root: Path) -> list[str]:
    """Move any pre-0.2.3 `<plugin>.bak-*` directories out of plugins/ so they cannot collide with the live plugin."""
    moved: list[str] = []
    prefix = f"{PLUGIN_NAME}.bak-"
    for entry in sorted(plugins_root.iterdir()):
        if entry.is_dir() and entry.name.startswith(prefix):
            backups_root.mkdir(parents=True, exist_ok=True)
            target = _unique_backup_path(backups_root, entry.name)
            shutil.move(str(entry), str(target))
            moved.append(str(target))
    return moved


def install_antigravity(launcher: dict[str, Any], *, plugins_dir: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Copy the plugin kit into the Antigravity global plugins folder with an absolute launcher."""
    root = Path(plugins_dir).expanduser() if plugins_dir else antigravity_plugins_root()
    dest = root / PLUGIN_NAME
    result: dict[str, Any] = {"target": "antigravity", "plugin_dir": str(dest), "launcher": launcher, "dry_run": dry_run}
    if dry_run:
        return {**result, "ok": True}
    kit = plugin_kit_dir()
    root.mkdir(parents=True, exist_ok=True)
    backups_root = _plugin_backups_root(root)
    relocated_legacy = _relocate_legacy_backups(root, backups_root)
    # Stage beside plugins/, never inside it: Antigravity mounts every folder there that has a plugin.json.
    backups_root.mkdir(parents=True, exist_ok=True)
    staging = backups_root / f".{PLUGIN_NAME}.staging-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(kit, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    mcp_cfg = {"mcpServers": {"studio": {"command": launcher["command"], "args": launcher["args"],
                                         "timeoutSeconds": ANTIGRAVITY_TIMEOUT_SEC}}}
    (staging / "mcp_config.json").write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")
    carried: list[str] = []
    if (dest / "skills").is_dir():  # keep companion skills (install-skills) across plugin upgrades
        for skill in sorted((dest / "skills").iterdir()):
            if skill.is_dir() and not (staging / "skills" / skill.name).exists():
                shutil.copytree(skill, staging / "skills" / skill.name)
                carried.append(skill.name)
    backup = None
    if dest.exists():
        backups_root.mkdir(parents=True, exist_ok=True)
        stamp = utc_now_iso().replace(":", "").replace("-", "")
        backup = _unique_backup_path(backups_root, f"{PLUGIN_NAME}.bak-{stamp}")
        shutil.move(str(dest), str(backup))
    os.replace(staging, dest)
    return {
        **result,
        "ok": True,
        "backup_of_previous": str(backup) if backup else None,
        "legacy_backups_relocated": relocated_legacy,
        "companion_skills_kept": carried,
        "instructions": [
            f"Installed the Antigravity plugin at {dest}",
            "Restart Antigravity (App, IDE or `agy`) and check it with: agy plugin list",
            "Ask the agent: 'Run studio_doctor' to confirm ffmpeg and the tools are ready.",
        ],
    }


def gemini_app_setup(launcher: dict[str, Any]) -> dict[str, Any]:
    """Return the exact values and steps for a Local MCP connector in Gemini for Mac.

    Gemini for Mac has two modes. Chat runs in the cloud and never starts local servers; Task runs on
    this Mac with a workspace folder and is the only mode that loads Local MCP tools.
    """
    skill = plugin_kit_dir() / "skills" / PLUGIN_NAME / "SKILL.md"
    command = _command_line(launcher)
    return {
        "target": "gemini-app",
        "ok": True,
        "name": "Antigravity Studio",
        "description": GEMINI_APP_DESCRIPTION,
        "command": command,
        "mode": GEMINI_APP_MODE,
        "mode_shortcut": GEMINI_APP_MODE_SHORTCUT,
        "skill_markdown_path": str(skill),
        "skill_markdown": skill.read_text(encoding="utf-8"),
        "instructions": [
            ("1. Open Gemini for Mac -> Customise (left sidebar) -> Connectors -> + Custom -> Local MCP "
             "(menu names can vary by app version)."),
            "2. Name: Antigravity Studio",
            f"3. Description: {GEMINI_APP_DESCRIPTION}",
            f"4. Command: {command}",
            "5. Tick 'Allow full file access' only if you want it to read ~/Downloads and write the ~/Desktop package. Save.",
            (f"6. Start a new chat and switch from Chat to {GEMINI_APP_MODE} with the Chat | Task switch under the "
             f"'Ask Gemini' box ({GEMINI_APP_MODE_SHORTCUT}, or the View menu). Chat mode is cloud-only and never "
             "loads Local MCP tools."),
            ("7. In Task mode, click the Folders chip and pick your project folder (the folder that holds or will "
             "hold your studio project), so the Task has a workspace on this Mac."),
            f"8. Optional skill: Customise -> Skills -> add the contents of {skill}",
            ("9. In that Task, ask Gemini: 'Run studio_doctor'. If the tools are missing, you are still in Chat mode "
             "or the connector is switched off."),
        ],
    }


# Antigravity stops a tool call after 180 s by default (antigravity.google/docs/mcp, timeoutSeconds); take checks,
# final cuts and batch collects can run longer. scripts/build_plugins.py writes the same value into the kit.
ANTIGRAVITY_TIMEOUT_SEC = 900
MARKETPLACE_REPO = "qualixar/antigravity-studio"
MARKETPLACE_NAME = "antigravity-studio"


def _profile_note(profile: str) -> list[str]:
    if profile == tool_profiles.ALL:
        return []
    return [(f"To list fewer tools with the plugin, set {tool_profiles.ENV_VAR}={profile} in your shell profile "
             "and restart the app (the plugin's server reads it).")]


def claude_code_setup(launcher: dict[str, Any], profile: str = tool_profiles.ALL) -> dict[str, Any]:
    """The plugin commands for Claude Code (printed, never executed for you), plus an MCP-only fallback."""
    command = (f"claude plugin marketplace add {MARKETPLACE_REPO}; "  # `;` works in PowerShell 5.1 and POSIX shells
               f"claude plugin install {PLUGIN_NAME}@{MARKETPLACE_NAME}")
    mcp_command = f"claude mcp add --scope user {PLUGIN_NAME} -- {_command_line(launcher)}"
    return {"target": "claude-code", "ok": True, "command": command, "mcp_command": mcp_command,
            "instructions": [
                f"Run in a terminal: {command}",
                ("It adds the studio's MCP server, skills, agents and commands (/antigravity-studio:studio and the "
                 "rest). Restart Claude Code, then run /mcp to confirm it is connected."),
                f"If you connected it earlier with `claude mcp add`, remove that first: claude mcp remove {PLUGIN_NAME}",
                f"MCP server only, without the plugin: {mcp_command}",
                *_profile_note(profile),
            ]}


def codex_setup(launcher: dict[str, Any], profile: str = tool_profiles.ALL) -> dict[str, Any]:
    """The plugin commands for Codex (printed, never executed for you), plus an MCP-only fallback."""
    command = (f"codex plugin marketplace add {MARKETPLACE_REPO}; "
               f"codex plugin add {PLUGIN_NAME}@{MARKETPLACE_NAME}")
    mcp_command = f"codex mcp add {PLUGIN_NAME} -- {_command_line(launcher)}"
    return {"target": "codex", "ok": True, "command": command, "mcp_command": mcp_command,
            "instructions": [
                f"Run in a terminal: {command}",
                ("It adds the studio's MCP server and skills (Codex lists them as antigravity-studio:studio-film, "
                 "antigravity-studio:studio-verify and so on). Start a new Codex session to load them."),
                f"MCP server only, without the plugin: {mcp_command}",
                *_profile_note(profile),
            ]}


def install_plugin(
    target: str = "antigravity",
    *,
    launcher: str = "auto",
    plugins_dir: str | None = None,
    dry_run: bool = False,
    profile: str = tool_profiles.ALL,
) -> dict[str, Any]:
    """Install/print setup for one target or all of them. ``profile`` is baked into the launcher (default all)."""
    if target not in TARGETS:
        return {"ok": False, "error": f"target must be one of {TARGETS}"}
    try:
        chosen = tool_profiles.canonical(profile)
    except tool_profiles.UnknownProfile as exc:
        return {"ok": False, "error": str(exc), "code": "unknown_profile"}
    try:
        resolved = with_profile(resolve_launcher(launcher), chosen)
        results: list[dict[str, Any]] = []
        if target in ("antigravity", "all"):
            results.append(install_antigravity(resolved, plugins_dir=plugins_dir, dry_run=dry_run))
        if target in ("gemini-app", "all"):
            results.append(gemini_app_setup(resolved))
        if target in ("claude-code", "all"):
            results.append(claude_code_setup(resolved, chosen))
        if target in ("codex", "all"):
            results.append(codex_setup(resolved, chosen))
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    instructions = [line for res in results for line in res.get("instructions", [])]
    return {
        "ok": all(r.get("ok") for r in results),
        "version": __version__,
        "launcher": resolved,
        "mcp_profile": chosen,
        "results": results,
        "instructions": instructions,
    }
