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


def test_plugin_upgrade_never_leaves_bak_folders_inside_plugins_dir(tmp_path: Path) -> None:
    """Backups must live OUTSIDE plugins/ so Antigravity never auto-discovers .bak-* copies as colliding MCP servers."""
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    # Seed a legacy pre-fix .bak-* folder inside plugins/ to confirm automatic cleanup on upgrade.
    legacy = plugins / "antigravity-studio.bak-20261202T201437Z"
    legacy.mkdir()
    (legacy / "plugin.json").write_text('{"name": "antigravity-studio"}\n', encoding="utf-8")

    first = install_plugin("antigravity", launcher="installed", plugins_dir=str(plugins))
    assert first["ok"], first
    second = install_plugin("antigravity", launcher="installed", plugins_dir=str(plugins))
    assert second["ok"], second

    children = [p.name for p in plugins.iterdir()]
    assert children == ["antigravity-studio"], f"Unexpected entries inside plugins/: {children}"

    backups_dir = tmp_path / "plugins-backups"
    assert backups_dir.is_dir()
    backup_path = Path(second["results"][0]["backup_of_previous"])
    assert backup_path.parent == backups_dir and backup_path.is_dir()
    assert not legacy.exists()
    assert (backups_dir / legacy.name).is_dir()


def test_doctor_and_recordly_survive_macos_sandbox_permission_errors(fake_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sandboxed hosts (e.g. Gemini.app) raising PermissionError on OS probes must get clean JSON, never crash."""
    import subprocess
    import tempfile

    from antigravity_studio import captions as captions_mod
    from antigravity_studio import recordly as recordly_mod

    orig_exists = Path.exists
    orig_is_file = Path.is_file

    def guarded_exists(self: Path) -> bool:
        if self.as_posix().startswith("/Applications/"):  # as_posix: Windows spells it \Applications\
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_exists(self)

    def guarded_is_file(self: Path) -> bool:
        if "DevToolsActivePort" in str(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_file(self)

    def fail_tempdir(*_args, **_kwargs):
        raise PermissionError(1, "Operation not permitted", "/tmp")

    monkeypatch.setattr(Path, "exists", guarded_exists)
    monkeypatch.setattr(Path, "is_file", guarded_is_file)
    monkeypatch.setattr(captions_mod, "raqm_available", lambda: False)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", fail_tempdir)

    report = run_doctor()
    assert isinstance(report, dict)
    assert report["complex_script_captions"]["mode"] == "sandbox-blocked"
    assert any("sandbox" in w.lower() for w in report["warnings"])

    monkeypatch.setattr(recordly_mod.platform, "system", lambda: "Darwin")
    res_exists = recordly_mod.control_recordly("status")
    assert res_exists["ok"] is False and "sandbox" in res_exists["error"].lower()

    monkeypatch.setattr(Path, "exists", lambda _self: True)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError(1, "Operation not permitted")))
    res_sub = recordly_mod.control_recordly("status")
    assert res_sub["ok"] is False and "sandbox" in res_sub["error"].lower()


def test_plugin_staging_never_happens_inside_plugins_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Antigravity mounts any folder in plugins/ with a plugin.json, so even a transient staging copy must live outside."""
    import shutil as _shutil

    from antigravity_studio import plugin_install

    plugins = tmp_path / "plugins"
    copies: list[Path] = []
    real_copytree = _shutil.copytree

    def spy(src, dst, *args, **kwargs):
        copies.append(Path(dst))
        return real_copytree(src, dst, *args, **kwargs)

    monkeypatch.setattr(plugin_install.shutil, "copytree", spy)
    assert install_plugin("antigravity", launcher="installed", plugins_dir=str(plugins))["ok"]
    assert copies and all(plugins not in c.parents for c in copies), copies
    assert sorted(p.name for p in plugins.iterdir()) == ["antigravity-studio"]
