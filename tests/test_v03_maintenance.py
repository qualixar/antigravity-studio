"""upgrade / uninstall / runtimes: safe by construction, and never a stack trace."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from antigravity_studio import maintenance, tool_registry
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.fetch import FetchResult, load_allowlist, select_item
from antigravity_studio.paths import DATA_DIR_MARKER

UV = "/fake/bin/uv"


class Runner:
    def __init__(self, returncode: int = 0, stdout: str = "done", stderr: str = "", raises=None) -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.returncode, self.stdout, self.stderr, self.raises = returncode, stdout, stderr, raises

    def __call__(self, cmd, **kwargs):
        self.calls.append((list(cmd), kwargs))
        if self.raises:
            raise self.raises
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, self.stderr)


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv("AGSTUDIO_ANTIGRAVITY_PLUGINS_DIR", raising=False)
    return h


@pytest.fixture()
def data(tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "appdata" / "antigravity-studio"  # the studio only purges a folder that is provably its own
    (d / "runtimes" / "node").mkdir(parents=True)
    (d / "runtimes" / "node" / "blob").write_bytes(b"x")
    (d / "lanes.json").write_text("{}", encoding="utf-8")
    (d / DATA_DIR_MARKER).write_text("", encoding="utf-8")  # setup writes this into a custom data folder
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(d))
    return d


# --------------------------------------------------------------------------- upgrade


def test_upgrade_without_uv_returns_fix_input_with_exact_command():
    out = maintenance.upgrade(which_fn=lambda n: None, runner=Runner())
    assert out["ok"] is False
    assert out["error_class"] == ErrorClass.FIX_INPUT.value
    assert out["code"] == "uv_missing"
    assert out["fix"] == {"kind": "run", "command": "uv tool upgrade antigravity-studio"}
    assert "Traceback" not in str(out)


def test_upgrade_dry_run_does_not_run_anything():
    runner = Runner()
    out = maintenance.upgrade(dry_run=True, which_fn=lambda n: UV, runner=runner)
    assert out["ok"] is True and out["dry_run"] is True
    assert out["command"].endswith("tool upgrade antigravity-studio")
    assert runner.calls == []


def test_upgrade_runs_uv_with_an_argument_list():
    runner = Runner(stdout="Updated antigravity-studio")
    out = maintenance.upgrade(which_fn=lambda n: UV, runner=runner)
    cmd, kwargs = runner.calls[0]
    assert cmd == [UV, "tool", "upgrade", "antigravity-studio"]
    assert not kwargs.get("shell") and kwargs["encoding"] == "utf-8" and kwargs["errors"] == "replace"
    assert out["ok"] is True and "Updated antigravity-studio" in out["output"]
    assert "untouched" in out["kept"] and "not re-downloaded" in out["kept"]


def test_upgrade_failure_is_plain_with_the_command_to_retry():
    out = maintenance.upgrade(which_fn=lambda n: UV, runner=Runner(returncode=2, stderr="no network"))
    assert out["ok"] is False and out["code"] == "upgrade_failed"
    assert out["fix"]["command"].endswith("tool upgrade antigravity-studio")
    assert "no network" not in out["message"]  # raw output stays out of the user message


def test_upgrade_runner_oserror_and_timeout_are_plain_failures():
    for exc in (OSError("exec format"), subprocess.TimeoutExpired("uv", 1)):
        out = maintenance.upgrade(which_fn=lambda n: UV, runner=Runner(raises=exc))
        assert out["ok"] is False and out["code"] == "upgrade_failed"


# --------------------------------------------------------------------------- uninstall


def test_uninstall_without_confirm_returns_the_plan_only(data: Path):
    runner = Runner()
    out = maintenance.uninstall(purge_data=True, which_fn=lambda n: UV, runner=runner)
    assert out["ok"] is True and out["executed"] is False
    assert str(data) in out["will_delete"]
    assert any("--confirm" in line for line in out["plan"])
    assert runner.calls == []
    assert (data / "lanes.json").exists()


def test_uninstall_plan_without_purge_deletes_nothing_listed(data: Path):
    out = maintenance.uninstall(which_fn=lambda n: UV, runner=Runner())
    assert out["will_delete"] == []
    assert any("kept" in line.lower() for line in out["plan"])


def test_uninstall_confirm_without_purge_keeps_data(data: Path):
    runner = Runner()
    out = maintenance.uninstall(confirm=True, which_fn=lambda n: UV, runner=runner)
    assert out["ok"] is True and out["executed"] is True
    assert runner.calls[0][0] == [UV, "tool", "uninstall", "antigravity-studio"]
    assert (data / "lanes.json").exists()
    assert [s["step"] for s in out["steps"]] == ["uv-uninstall"]


def test_purge_deletes_only_inside_the_data_dir(tmp_path: Path, data: Path):
    projects = tmp_path / "projects" / "film1"
    projects.mkdir(parents=True)
    (projects / "manifest.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    try:
        os.symlink(outside, data / "runtimes" / "escape", target_is_directory=True)
        linked = True
    except (OSError, NotImplementedError):  # Windows without symlink rights
        linked = False
    out = maintenance.uninstall(confirm=True, purge_data=True, which_fn=lambda n: UV, runner=Runner())
    assert out["ok"] is True
    assert not data.exists()
    assert (projects / "manifest.json").exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"  # the link was removed, not followed
    assert [s["step"] for s in out["steps"]] == ["purge-data", "uv-uninstall"]
    assert linked in (True, False)


def test_purge_missing_data_dir_is_fine(tmp_path: Path, home: Path, monkeypatch):
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "never-created"))
    out = maintenance.uninstall(confirm=True, purge_data=True, which_fn=lambda n: UV, runner=Runner())
    assert out["ok"] is True
    assert "nothing to delete" in out["steps"][0]["detail"].lower()


@pytest.mark.parametrize("which_dir", ["home", "parent_of_home", "root"])
def test_purge_refuses_dangerous_data_dirs(tmp_path: Path, home: Path, which_dir: str):
    target = {"home": home, "parent_of_home": home.parent, "root": Path(home.anchor)}[which_dir]
    runner = Runner()
    (home / "precious.txt").write_text("mine", encoding="utf-8")
    out = maintenance.uninstall(confirm=True, purge_data=True, which_fn=lambda n: UV, runner=runner,
                                data_dir=target, home=home)
    assert out["ok"] is False and out["code"] == "data_dir_unsafe"
    assert out["error_class"] == ErrorClass.FIX_INPUT.value
    assert runner.calls == []  # nothing ran, not even the uv uninstall
    assert (home / "precious.txt").exists()


def test_purge_refuses_when_env_points_at_home(home: Path, monkeypatch):
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(home))
    (home / "precious.txt").write_text("mine", encoding="utf-8")
    spec = next(s for s in tool_registry.load_all() if s.name == "studio_uninstall")
    out = tool_registry.call_tool(spec, {"confirm": True, "purge_data": True})
    assert out["ok"] is False and out["code"] == "data_dir_unsafe"
    assert (home / "precious.txt").exists()


def test_purge_refuses_a_symlinked_data_dir_that_resolves_to_home(tmp_path: Path, home: Path):
    link = tmp_path / "looks-innocent"
    try:
        os.symlink(home, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    out = maintenance.uninstall(confirm=True, purge_data=True, which_fn=lambda n: UV, runner=Runner(),
                                data_dir=link, home=home)
    assert out["ok"] is False and out["code"] == "data_dir_unsafe"


def test_plugin_folders_are_listed_never_deleted(home: Path, data: Path):
    plugin = home / ".gemini" / "config" / "plugins" / "antigravity-studio"
    plugin.mkdir(parents=True)
    (plugin / "plugin.json").write_text("{}", encoding="utf-8")
    out = maintenance.uninstall(confirm=True, purge_data=True, which_fn=lambda n: UV, runner=Runner())
    assert plugin.exists()
    assert any(str(plugin) in line for line in out["manual_steps"])
    assert any("claude mcp remove antigravity-studio" in line for line in out["manual_steps"])
    assert out["ok"] is True and not (data.exists())  # the data folder went, the plugin folder stayed


def test_uninstall_without_uv_reports_the_manual_command(data: Path):
    out = maintenance.uninstall(confirm=True, which_fn=lambda n: None, runner=Runner())
    assert out["ok"] is False
    step = out["steps"][-1]
    assert step["step"] == "uv-uninstall" and step["ok"] is False
    assert step["fix"] == {"kind": "run", "command": "uv tool uninstall antigravity-studio"}


def test_uninstall_uv_failure_is_a_failed_step(data: Path):
    out = maintenance.uninstall(confirm=True, which_fn=lambda n: UV, runner=Runner(returncode=1, stderr="busy"))
    assert out["ok"] is False and out["steps"][-1]["ok"] is False
    out = maintenance.uninstall(confirm=True, which_fn=lambda n: UV, runner=Runner(raises=OSError("x")))
    assert out["ok"] is False


def test_purge_failure_stops_before_uv_uninstall(tmp_path: Path, data: Path, monkeypatch):
    def boom(path):
        raise PermissionError("locked")

    monkeypatch.setattr(maintenance, "_remove_entry", boom)
    runner = Runner()
    out = maintenance.uninstall(confirm=True, purge_data=True, which_fn=lambda n: UV, runner=runner)
    assert out["ok"] is False
    assert out["steps"][0]["step"] == "purge-data" and out["steps"][0]["ok"] is False
    assert runner.calls == []


# --------------------------------------------------------------------------- runtimes tools


def test_runtimes_status_tool_never_downloads(data: Path):
    spec = next(s for s in tool_registry.load_all() if s.name == "studio_runtimes_status")
    assert spec.cli == ("runtimes", "status")
    out = tool_registry.call_tool(spec, {})
    assert out["ok"] is True and set(out["runtimes"]) == {"node", "agent-browser", "sface", "yunet"}
    assert "HyperFrames not installed" in out["hyperframes"]["note"] or out["hyperframes"]["installed"]


def _fake_fetch(calls):
    def fetch(item_id, *, platform=None, dest_root=None, **_kw):
        calls.append(item_id)
        item = select_item(load_allowlist(), item_id, platform)
        base = dest_root / item.id / item.version
        base.mkdir(parents=True, exist_ok=True)
        path = base / item.filename
        path.write_bytes(b"x")
        return FetchResult(path=path, sha256=item.sha256, cached=False, item=item)

    return fetch


def test_install_runtimes_collects_successes_and_failures(tmp_path: Path):
    calls: list[str] = []
    base_fetch = _fake_fetch(calls)

    def fetch(item_id, **kw):
        if item_id == "yunet":
            raise StudioError(StudioFailure(ErrorClass.RETRYABLE, "network_error", "The connection dropped.",
                                            "Try again.", {"kind": "retry_later"}))
        return base_fetch(item_id, **kw)

    out = maintenance.install_runtimes(["sface", "yunet", "curl"], fetcher=fetch, platform="linux-x64",
                                       dest_root=tmp_path)
    assert out["ok"] is False
    assert [r["name"] for r in out["installed"]] == ["sface"]
    assert [f["name"] for f in out["failed"]] == ["yunet", "curl"]
    assert out["failed"][1]["code"] == "unknown_runtime"
    assert calls == ["sface"]  # unknown names never reach the fetcher


def test_install_runtimes_all_good_and_empty(tmp_path: Path):
    out = maintenance.install_runtimes(["sface"], fetcher=_fake_fetch([]), platform="linux-x64",
                                       dest_root=tmp_path)
    assert out["ok"] is True and out["installed"][0]["path"].endswith(".onnx")
    empty = maintenance.install_runtimes([], fetcher=_fake_fetch([]))
    assert empty["ok"] is False and empty["code"] == "invalid_runtime_names"


def test_runtimes_install_tool_is_registered():
    spec = next(s for s in tool_registry.load_all() if s.name == "studio_runtimes_install")
    assert spec.cli == ("runtimes", "install")
    out = tool_registry.call_tool(spec, {"names": ["not-a-runtime"]})
    assert out["ok"] is False and out["failed"][0]["code"] == "unknown_runtime"


def test_upgrade_and_uninstall_tools_are_registered():
    names = {s.name: s.cli for s in tool_registry.load_all()}
    assert names["studio_upgrade"] == ("upgrade",)
    assert names["studio_uninstall"] == ("uninstall",)


# --- lead safety addition (3 Dec): an overridden data dir must be provably the studio's ---------
def test_purge_refuses_a_foreign_folder_even_outside_home(tmp_path):
    from antigravity_studio.maintenance import uninstall
    home = tmp_path / "home"
    documents = home / "Documents"
    documents.mkdir(parents=True)
    (documents / "precious.txt").write_text("keep me", encoding="utf-8")
    out = uninstall(confirm=True, purge_data=True, data_dir=documents, home=home,
                    which_fn=lambda _n: None, plugins_root=tmp_path / "plugins")
    assert out["ok"] is False and out["code"] == "data_dir_unsafe"
    assert (documents / "precious.txt").exists()


def test_purge_allows_marked_custom_folder(tmp_path):
    from antigravity_studio.maintenance import uninstall
    home = tmp_path / "home"
    home.mkdir()
    custom = tmp_path / "studio-data-elsewhere"
    custom.mkdir()
    (custom / DATA_DIR_MARKER).write_text("", encoding="utf-8")
    (custom / "runtimes").mkdir()
    out = uninstall(confirm=True, purge_data=True, data_dir=custom, home=home,
                    which_fn=lambda _n: None, plugins_root=tmp_path / "plugins")
    assert not custom.exists()
    assert out["steps"][0]["ok"] is True



# --- pre-release review CRITICAL 3 ---------------------------------------------------------------
def _try_purge(tmp_path: Path, target: Path) -> dict:
    from antigravity_studio.maintenance import uninstall
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return uninstall(confirm=True, purge_data=True, data_dir=target, home=home,
                     which_fn=lambda _n: None, plugins_root=tmp_path / "plugins")


def test_purge_refuses_a_clone_merely_named_like_the_studio(tmp_path):
    clone = tmp_path / "code" / "antigravity-studio"
    (clone / ".git").mkdir(parents=True)
    (clone / "src.py").write_text("keep", encoding="utf-8")
    out = _try_purge(tmp_path, clone)
    assert out["ok"] is False and out["code"] == "data_dir_unsafe" and (clone / "src.py").exists()
    (clone / DATA_DIR_MARKER).write_text("", encoding="utf-8")  # even a marker never makes a git repo purgeable
    assert _try_purge(tmp_path, clone)["code"] == "data_dir_unsafe" and (clone / "src.py").exists()


def test_purge_refuses_an_unmarked_folder_named_like_the_studio(tmp_path):
    named = tmp_path / "elsewhere" / "antigravity-studio"
    named.mkdir(parents=True)
    (named / "x").write_text("keep", encoding="utf-8")
    assert _try_purge(tmp_path, named)["code"] == "data_dir_unsafe" and (named / "x").exists()


def test_purge_refuses_a_symlinked_data_folder(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / DATA_DIR_MARKER).write_text("", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert _try_purge(tmp_path, link)["code"] == "data_dir_unsafe" and real.exists()


def test_default_data_folder_is_purgeable_without_a_marker(tmp_path, monkeypatch):
    from antigravity_studio import maintenance
    home = tmp_path / "home"
    default = tmp_path / "default" / "antigravity-studio"
    (default / "runtimes").mkdir(parents=True)
    monkeypatch.delenv("AGSTUDIO_DATA_DIR", raising=False)
    monkeypatch.setattr(maintenance, "user_data_dir", lambda: default)
    monkeypatch.setattr(maintenance, "default_data_dir", lambda home=None: default)
    home.mkdir()
    out = maintenance.uninstall(confirm=False, purge_data=True, home=home, which_fn=lambda _n: None,
                                plugins_root=tmp_path / "plugins")
    assert out["ok"] and out["will_delete"] == [str(default.resolve())]


def test_mark_data_dir_writes_the_marker_once(tmp_path):
    from antigravity_studio.paths import mark_data_dir
    target = tmp_path / "d"
    mark_data_dir(target)
    mark_data_dir(target)
    assert (target / DATA_DIR_MARKER).is_file()
