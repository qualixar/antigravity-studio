"""0.2.2: doctor sees the MCP server inside the native plugin; Gemini app setup says Task mode + Folders."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from antigravity_studio.doctor import antigravity_studio_mcp_status, run_doctor
from antigravity_studio.plugin_install import GEMINI_APP_DESCRIPTION, install_plugin


@pytest.fixture()
def fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway HOME so no test ever reads the real ~/.gemini."""
    home = tmp_path / "home"
    (home / ".gemini" / "config").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Path.home() reads USERPROFILE on Windows
    monkeypatch.delenv("AGSTUDIO_ANTIGRAVITY_PLUGINS_DIR", raising=False)
    assert Path.home() == home
    return home


def _launcher(home: Path) -> Path:
    exe = home / "bin" / "agstudio"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


def _write_plugin(home: Path, servers: dict) -> Path:
    plugin = home / ".gemini" / "config" / "plugins" / "antigravity-studio"
    plugin.mkdir(parents=True)
    (plugin / "plugin.json").write_text('{"name": "antigravity-studio"}\n', encoding="utf-8")
    (plugin / "mcp_config.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    return plugin


def test_plugin_only_layout_counts_as_configured(fake_home: Path) -> None:
    exe = _launcher(fake_home)
    _write_plugin(fake_home, {"studio": {"command": str(exe), "args": ["mcp"]}})
    status = antigravity_studio_mcp_status()
    assert status["configured"] is True
    assert status["source"] == "plugin"
    assert status["problem"] is None

    report = run_doctor()
    assert report["antigravity_plugin_installed"] is True
    assert report["antigravity_mcps_configured"]["antigravity-studio"] is True
    assert report["antigravity_studio_mcp"]["source"] == "plugin"
    assert not [w for w in report["warnings"] if "'antigravity-studio'" in w]


def test_neither_plugin_nor_mcp_config_is_not_configured(fake_home: Path) -> None:
    status = antigravity_studio_mcp_status()
    assert status["configured"] is False and status["source"] is None
    report = run_doctor()
    assert report["antigravity_mcps_configured"]["antigravity-studio"] is False
    warning = next(w for w in report["warnings"] if "'antigravity-studio'" in w)
    assert "install-plugin --target antigravity" in warning


def test_legacy_mcp_config_entry_still_counts(fake_home: Path) -> None:
    cfg = {"mcpServers": {"antigravity-studio": {"command": "uvx", "args": ["antigravity-studio", "mcp"]}}}
    (fake_home / ".gemini" / "config" / "mcp_config.json").write_text(json.dumps(cfg), encoding="utf-8")
    status = antigravity_studio_mcp_status()
    assert status["configured"] is True and status["source"] == "mcp_config"


def test_both_sources_are_reported(fake_home: Path) -> None:
    exe = _launcher(fake_home)
    _write_plugin(fake_home, {"studio": {"command": str(exe), "args": ["mcp"]}})
    cfg = {"mcpServers": {"antigravity-studio": {"command": "uvx", "args": ["antigravity-studio", "mcp"]}}}
    (fake_home / ".gemini" / "config" / "mcp_config.json").write_text(json.dumps(cfg), encoding="utf-8")
    assert antigravity_studio_mcp_status()["source"] == "plugin+mcp_config"


@pytest.mark.parametrize(
    ("servers", "problem_word"),
    [
        ({}, "no MCP server"),
        ({"studio": {"args": ["mcp"]}}, "no command"),
        ({"studio": {"command": str(Path(__file__).parent / "no-such-dir" / "agstudio"), "args": ["mcp"]}},
         "does not exist"),
        ({"studio": {"command": "/bin/sh", "args": ["mcp"], "disabled": True}}, "disabled"),
    ],
)
def test_broken_plugin_is_not_configured_and_says_why(fake_home: Path, servers: dict, problem_word: str) -> None:
    _write_plugin(fake_home, servers)
    status = antigravity_studio_mcp_status()
    assert status["configured"] is False
    assert problem_word in status["problem"]
    report = run_doctor()
    assert report["antigravity_plugin_installed"] is True
    assert report["antigravity_mcps_configured"]["antigravity-studio"] is False
    warning = next(w for w in report["warnings"] if "'antigravity-studio'" in w)
    assert problem_word in warning and "--launcher installed" in warning


def test_unreadable_plugin_config_is_not_configured(fake_home: Path) -> None:
    plugin = _write_plugin(fake_home, {})
    (plugin / "mcp_config.json").write_text("{not json", encoding="utf-8")
    status = antigravity_studio_mcp_status()
    assert status["configured"] is False and "unreadable" in status["problem"]


def test_doctor_honours_the_plugins_dir_override(fake_home: Path, tmp_path: Path, monkeypatch) -> None:
    exe = _launcher(fake_home)
    custom = tmp_path / "custom-plugins"
    res = install_plugin("antigravity", launcher="installed", plugins_dir=str(custom))
    assert res["ok"], res
    cfg_path = custom / "antigravity-studio" / "mcp_config.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["mcpServers"]["studio"]["command"] = str(exe)
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("AGSTUDIO_ANTIGRAVITY_PLUGINS_DIR", str(custom))
    status = antigravity_studio_mcp_status()
    assert status["configured"] is True and status["plugin_dir"] == str(custom / "antigravity-studio")


def test_fresh_install_plugin_is_seen_by_doctor(fake_home: Path) -> None:
    """End to end: what install-plugin writes is exactly what doctor accepts."""
    res = install_plugin("antigravity", launcher="installed")
    assert res["ok"], res
    status = antigravity_studio_mcp_status()
    assert status["configured"] is True, status
    assert Path(status["plugin_command"]).is_absolute() and os.access(status["plugin_command"], os.X_OK)


def test_gemini_app_setup_has_description_task_mode_and_folders(tmp_path: Path) -> None:
    res = install_plugin("gemini-app", launcher="installed")
    gem = res["results"][0]
    assert gem["description"] == GEMINI_APP_DESCRIPTION
    assert gem["mode"] == "Task" and gem["mode_shortcut"] == "⌘."
    text = "\n".join(gem["instructions"])
    assert f"Description: {GEMINI_APP_DESCRIPTION}" in text
    assert "Task" in text and "⌘." in text and "Chat" in text
    assert "Folders" in text
    # order matters for a non-technical user: add the connector, switch to Task, attach the folder, then ask
    idx = {k: next(i for i, line in enumerate(gem["instructions"]) if k in line)
           for k in ("Local MCP", "Description:", "⌘.", "Folders", "studio_doctor")}
    assert idx["Local MCP"] < idx["Description:"] < idx["⌘."] < idx["Folders"] < idx["studio_doctor"]


def test_gemini_app_human_output_prints_the_new_steps(capsys) -> None:
    from antigravity_studio.cli import main as cli_main

    code = cli_main(["install-plugin", "--target", "gemini-app", "--launcher", "installed"])
    out = capsys.readouterr().out
    assert code == 0
    assert "Description:" in out and "⌘." in out and "Folders" in out


def test_printed_commands_are_quoted_for_the_users_shell() -> None:
    """Windows users paste into cmd.exe-style configs: double quotes, never POSIX single quotes."""
    from antigravity_studio.plugin_install import _command_line

    launcher = {"command": r"C:\Users\A B\.local\bin\agstudio.exe", "args": ["mcp"]}
    assert _command_line(launcher, windows=True) == '"C:\\Users\\A B\\.local\\bin\\agstudio.exe" mcp'
    assert "'" not in _command_line(launcher, windows=True)
    posix = {"command": "/Users/a b/.local/bin/agstudio", "args": ["mcp"]}
    assert _command_line(posix, windows=False) == "'/Users/a b/.local/bin/agstudio' mcp"
