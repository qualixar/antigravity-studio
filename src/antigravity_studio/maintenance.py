"""Upgrade, uninstall and runtime management as registry tools (CLI command + MCP tool from one function).

Deletion is deliberately narrow: only the contents of the studio's own data folder, one explicit path at a
time, never through a glob, never when that folder is (or contains) the user's home, and never your
projects or the host's plugin folders (those are listed for you to remove yourself).
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from antigravity_studio.errors import (
    ErrorClass,
    StudioError,
    StudioFailure,
    classify_exception,
    failure_payload,
    redact,
)
from antigravity_studio.fetch import fetch_allowlisted
from antigravity_studio.paths import DATA_DIR_MARKER, default_data_dir, user_data_dir
from antigravity_studio.plugin_install import (
    PLUGIN_NAME,
    _plugin_backups_root,
    antigravity_plugins_root,
)
from antigravity_studio.runtimes import ensure_runtime, runtime_status
from antigravity_studio.tool_registry import studio_tool
from antigravity_studio.toolpaths import which

PACKAGE = "antigravity-studio"
UPGRADE_TIMEOUT_SEC = 300
OUTPUT_TAIL_CHARS = 2000
Runner = Callable[..., Any]


def _display(cmd: list[str]) -> str:
    return subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)


def _run(cmd: list[str], runner: Runner) -> subprocess.CompletedProcess[str]:
    return runner(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                  timeout=UPGRADE_TIMEOUT_SEC, check=False)


def _failure(cls: ErrorClass, code: str, message: str, action: str, fix: dict[str, Any],
             detail: str = "") -> dict[str, Any]:
    return failure_payload(StudioFailure(cls, code, message, action, fix, None, detail))


def _tail(text: str) -> str:
    return redact(text.strip()[-OUTPUT_TAIL_CHARS:])


# --------------------------------------------------------------------------- upgrade


def upgrade(dry_run: bool = False, *, which_fn: Callable[[str], str | None] = which,
            runner: Runner = subprocess.run) -> dict[str, Any]:
    """Upgrade the studio with ``uv tool upgrade``; keys, projects and lane settings are not touched."""
    manual = f"uv tool upgrade {PACKAGE}"
    uv = which_fn("uv")
    if not uv:
        return _failure(
            ErrorClass.FIX_INPUT, "uv_missing", "The studio upgrades itself with uv, and uv was not found.",
            f"Install uv from https://docs.astral.sh/uv/, then run: {manual}",
            {"kind": "run", "command": manual},
        )
    cmd = [uv, "tool", "upgrade", PACKAGE]
    kept = ("Your keys, projects and lane settings are untouched, and downloaded runtimes are not re-downloaded.")
    if dry_run:
        return {"ok": True, "dry_run": True, "command": _display(cmd), "kept": kept}
    try:
        done = _run(cmd, runner)
    except (OSError, subprocess.SubprocessError) as exc:
        return _upgrade_failed(manual, f"{type(exc).__name__}: {exc}")
    if done.returncode != 0:
        return _upgrade_failed(manual, _tail(f"{done.stdout or ''}\n{done.stderr or ''}"))
    return {"ok": True, "dry_run": False, "command": _display(cmd), "output": _tail(done.stdout or ""),
            "kept": kept, "next": "Restart your host app (Antigravity, Claude Code) to load the new version."}


def _upgrade_failed(manual: str, detail: str) -> dict[str, Any]:
    return _failure(
        ErrorClass.INTERNAL, "upgrade_failed", "The upgrade did not finish.",
        f"Run it yourself in a terminal to see the full message: {manual}",
        {"kind": "run", "command": manual}, detail,
    )


@studio_tool("studio_upgrade", cli=("upgrade",))
def studio_upgrade(dry_run: bool = False) -> dict[str, Any]:
    """Upgrade Antigravity Studio to the newest release (keeps keys, projects and settings)."""
    return upgrade(dry_run=dry_run)


# --------------------------------------------------------------------------- uninstall


def _unsafe(detail: str) -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "data_dir_unsafe",
        "The studio's data folder points at a place it will not delete.",
        "Unset AGSTUDIO_DATA_DIR (or point it at a folder used only by the studio), then run uninstall again.",
        {"kind": "edit_input", "field": "AGSTUDIO_DATA_DIR"}, detail,
    ))




def _checked_data_dir(data_dir: Path, home: Path, default: Path | None = None) -> Path:
    """Resolve ``data_dir`` and refuse anything that is not provably the studio's own data folder.

    Allowed: the OS default data folder, or a custom AGSTUDIO_DATA_DIR that carries the marker file the
    studio writes there. Refused: home or anything containing it, a drive root, a symlink, a folder
    holding a git repository, and any other folder (pre-release review CRITICAL 3: a folder merely
    named ``antigravity-studio``, such as a clone of this repo, used to pass).
    """
    if data_dir.is_symlink():
        raise _unsafe(f"refused {data_dir}: it is a symbolic link")
    resolved = data_dir.resolve()
    home_resolved = home.resolve()
    if resolved == home_resolved or resolved in home_resolved.parents or resolved == Path(resolved.anchor):
        raise _unsafe(f"refused {resolved}: it is or contains the home folder")
    if resolved.exists():
        if (resolved / ".git").exists():
            raise _unsafe(f"refused {resolved}: it holds a git repository")
        is_default = default is not None and resolved == default.resolve()
        if not is_default and not (resolved / DATA_DIR_MARKER).is_file():
            raise _unsafe(f"refused {resolved}: not the default data folder and has no {DATA_DIR_MARKER} marker")
    return resolved


def _is_junction(path: Path) -> bool:
    check = getattr(os.path, "isjunction", None)
    return bool(check and check(path))


def _remove_entry(path: Path) -> None:
    """Remove one entry: links are unlinked (never followed), real folders are removed with rmtree."""
    if path.is_symlink():
        path.unlink()
    elif _is_junction(path):
        os.rmdir(path)
    elif path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def _purge(resolved: Path) -> int:
    """Delete everything inside ``resolved`` one explicit child at a time, then the folder itself."""
    removed = 0
    for child in sorted(resolved.iterdir()):
        if child.parent.resolve() != resolved:  # defensive: never act outside the data folder
            raise _unsafe(f"{child} is not directly inside {resolved}")
        _remove_entry(child)
        removed += 1
    resolved.rmdir()
    return removed


def _step(name: str, ok: bool, detail: str, fix: dict[str, Any] | None = None) -> dict[str, Any]:
    step: dict[str, Any] = {"step": name, "ok": ok, "detail": detail}
    if fix:
        step["fix"] = dict(fix)
    return step


def _purge_step(resolved: Path) -> dict[str, Any]:
    if not resolved.exists():
        return _step("purge-data", True, "The data folder does not exist, so there was nothing to delete.")
    try:
        count = _purge(resolved)
    except Exception as exc:  # noqa: BLE001 - report, then stop before the final uninstall
        failure = classify_exception(exc)
        return _step("purge-data", False, f"{failure.message} {failure.action}", failure.fix)
    return _step("purge-data", True, f"Deleted the data folder ({count} item(s) inside it).")


def _uv_uninstall_step(which_fn: Callable[[str], str | None], runner: Runner) -> dict[str, Any]:
    manual = f"uv tool uninstall {PACKAGE}"
    fix = {"kind": "run", "command": manual}
    uv = which_fn("uv")
    if not uv:
        return _step("uv-uninstall", False,
                     f"uv was not found. Run this yourself (or, if you used pip: python -m pip uninstall {PACKAGE}).",
                     fix)
    try:
        done = _run([uv, "tool", "uninstall", PACKAGE], runner)
    except (OSError, subprocess.SubprocessError) as exc:
        failure = classify_exception(exc)
        return _step("uv-uninstall", False, f"{failure.message} Run it yourself: {manual}", fix)
    if done.returncode != 0:
        return _step("uv-uninstall", False, f"uv could not remove the studio. Run it yourself: {manual}", fix)
    return _step("uv-uninstall", True, "Removed the agstudio command with uv.")


def _manual_steps(plugins_root: Path) -> list[str]:
    steps: list[str] = []
    for folder in (plugins_root / PLUGIN_NAME, _plugin_backups_root(plugins_root)):
        if folder.exists():
            steps.append(f"Delete this folder yourself when you are ready (the studio never touches it): {folder}")
    steps.append(f"Claude Code: run  claude plugin uninstall {PACKAGE}@{PACKAGE}  (or, if you connected it with "
                 f"`claude mcp add`:  claude mcp remove {PACKAGE})")
    steps.append(f"Codex: run  codex plugin remove {PACKAGE}@{PACKAGE}  (or  codex mcp remove {PACKAGE})")
    steps.append("Gemini for Mac: remove the Antigravity Studio connector under Customise -> Connectors.")
    return steps


def _plan(data: Path, purge_data: bool) -> list[str]:
    lines = [
        (f"Delete your data folder {data} (downloaded runtimes, caches, lane settings and saved keys)."
         if purge_data else
         f"Your data folder {data} is kept, so keys, lane settings and downloaded runtimes survive; "
         "add --purge-data to delete it."),
        "Your film projects are never touched.",
        f"Then run: uv tool uninstall {PACKAGE}",
        "Run the same command again with --confirm to do this.",
    ]
    return lines


def uninstall(
    confirm: bool = False,
    purge_data: bool = False,
    *,
    which_fn: Callable[[str], str | None] = which,
    runner: Runner = subprocess.run,
    data_dir: Path | None = None,
    home: Path | None = None,
    plugins_root: Path | None = None,
) -> dict[str, Any]:
    """Show the plan, or (with ``confirm``) remove the studio: optional data purge, then ``uv tool uninstall``."""
    home_dir = home if home is not None else Path.home()
    data = data_dir if data_dir is not None else user_data_dir()
    manual = _manual_steps(plugins_root if plugins_root is not None else antigravity_plugins_root())
    try:
        default = default_data_dir(home=home_dir) if data_dir is None else None
        resolved = _checked_data_dir(data, home_dir, default) if purge_data else data
    except StudioError as err:
        return failure_payload(err.failure)
    if not confirm:
        return {"ok": True, "executed": False, "plan": _plan(data, purge_data),
                "will_delete": [str(resolved)] if purge_data else [], "manual_steps": manual}
    steps: list[dict[str, Any]] = []
    if purge_data:
        steps.append(_purge_step(resolved))
    if all(s["ok"] for s in steps):
        steps.append(_uv_uninstall_step(which_fn, runner))
    ok = all(s["ok"] for s in steps)
    summary = ("The studio was removed. " if ok else "Uninstall did not finish; see the failed step. ")
    return {"ok": ok, "executed": True, "steps": steps, "manual_steps": manual,
            "summary": summary + "A few host-app items are left for you to remove, listed under manual_steps."}


@studio_tool("studio_uninstall", cli=("uninstall",))
def studio_uninstall(confirm: bool = False, purge_data: bool = False) -> dict[str, Any]:
    """Uninstall the studio. Without confirm it only shows the plan; purge_data also deletes the data folder."""
    return uninstall(confirm=confirm, purge_data=purge_data)


# --------------------------------------------------------------------------- runtimes


def install_runtimes(
    names: list[str],
    *,
    fetcher: Callable[..., Any] = fetch_allowlisted,
    platform: str | None = None,
    dest_root: Path | None = None,
) -> dict[str, Any]:
    """Install each named runtime; one failure never blocks the others."""
    if not names:
        return _failure(
            ErrorClass.FIX_INPUT, "invalid_runtime_names", "No runtime names were given.",
            "Pass one or more of: node, agent-browser, sface, yunet.", {"kind": "edit_input", "field": "names"},
        )
    installed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for name in names:
        try:
            info = ensure_runtime(name, platform=platform, dest_root=dest_root, fetcher=fetcher)
        except Exception as exc:  # noqa: BLE001
            failure = classify_exception(exc)
            failed.append({"name": name, "code": failure.code, "message": failure.message,
                           "action": failure.action, "fix": dict(failure.fix)})
            continue
        installed.append({"name": name, "version": info.version, "path": str(info.path),
                          "cached": info.cached, "extra": dict(info.extra)})
    return {"ok": not failed, "installed": installed, "failed": failed}


@studio_tool("studio_runtimes_status", cli=("runtimes", "status"))
def studio_runtimes_status() -> dict[str, Any]:
    """Show which managed runtimes (Node, browser helper, face models) are installed. Never downloads."""
    return runtime_status()


@studio_tool("studio_runtimes_install", cli=("runtimes", "install"))
def studio_runtimes_install(names: list[str]) -> dict[str, Any]:
    """Download and verify managed runtimes from the approved list: node, agent-browser, sface, yunet."""
    return install_runtimes(names)
