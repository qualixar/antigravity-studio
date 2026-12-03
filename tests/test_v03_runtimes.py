"""Managed runtimes: node, agent-browser and the two face models, fetched only through the allowlist."""

from __future__ import annotations

from pathlib import Path

import pytest

from antigravity_studio import runtimes
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.fetch import FetchResult, load_allowlist, select_item
from antigravity_studio.runtimes import (
    RuntimeInfo,
    ensure_runtime,
    find_runtime,
    identity_model_paths,
    resolve_node,
    runtime_status,
)

POSIX = "linux-x64"
WIN = "win32-x64"


def _item(name: str, platform: str):
    return select_item(load_allowlist(), name, platform)


def _lay_out(name: str, platform: str, dest_root: Path, *, top: str | None = None) -> Path:
    """Create on disk what fetch_allowlisted would have left behind; return the path it reports."""
    item = _item(name, platform)
    dest_dir = dest_root / item.id / item.version
    dest_dir.mkdir(parents=True, exist_ok=True)
    if name != "node":
        path = dest_dir / item.filename
        path.write_bytes(b"x")
        return path
    extracted = dest_dir / "extracted"
    top_dir = extracted / (top or f"node-v{item.version}-{platform}")
    if platform.startswith("win"):
        top_dir.mkdir(parents=True)
        for exe in ("node.exe", "npm.cmd", "npx.cmd"):
            (top_dir / exe).write_bytes(b"x")
    else:
        (top_dir / "bin").mkdir(parents=True)
        for exe in ("node", "npm", "npx"):
            (top_dir / "bin" / exe).write_bytes(b"x")
    return extracted


def _fetcher(calls: list[str] | None = None, *, cached: bool = False):
    def fetch(item_id, *, platform=None, dest_root=None, **_kw):
        if calls is not None:
            calls.append(item_id)
        path = _lay_out(item_id, platform, dest_root)
        item = _item(item_id, platform)
        return FetchResult(path=path, sha256=item.sha256, cached=cached, item=item)

    return fetch


def test_ensure_node_posix_paths_and_extra(tmp_path: Path):
    info = ensure_runtime("node", platform=POSIX, dest_root=tmp_path, fetcher=_fetcher())
    assert isinstance(info, RuntimeInfo)
    assert info.name == "node"
    assert info.version == _item("node", POSIX).version
    assert info.path.name == "node" and info.path.parent.name == "bin"
    assert info.path.is_file()
    assert Path(info.extra["npm"]).name == "npm"
    assert Path(info.extra["npx"]).name == "npx"
    assert info.sha256 == _item("node", POSIX).sha256
    assert info.cached is False
    assert info.root == tmp_path / "node" / info.version


def test_ensure_node_windows_names(tmp_path: Path):
    info = ensure_runtime("node", platform=WIN, dest_root=tmp_path, fetcher=_fetcher())
    assert info.path.name == "node.exe"
    assert Path(info.extra["npm"]).name == "npm.cmd"
    assert Path(info.extra["npx"]).name == "npx.cmd"


def test_top_dir_is_discovered_not_hard_coded(tmp_path: Path):
    def fetch(item_id, *, platform=None, dest_root=None, **_kw):
        path = _lay_out(item_id, platform, dest_root, top="node-vSOMETHING-else")
        return FetchResult(path=path, sha256="0" * 64, cached=True, item=_item(item_id, platform))

    info = ensure_runtime("node", platform=POSIX, dest_root=tmp_path, fetcher=fetch)
    assert "node-vSOMETHING-else" in info.path.parts
    assert info.cached is True


def test_node_with_two_top_dirs_is_a_clear_failure(tmp_path: Path):
    def fetch(item_id, *, platform=None, dest_root=None, **_kw):
        path = _lay_out(item_id, platform, dest_root)
        (path / "second-dir").mkdir()
        return FetchResult(path=path, sha256="0" * 64, cached=False, item=_item(item_id, platform))

    with pytest.raises(StudioError) as exc:
        ensure_runtime("node", platform=POSIX, dest_root=tmp_path, fetcher=fetch)
    assert exc.value.failure.code == "runtime_layout_unexpected"


def test_node_missing_executable_is_a_clear_failure(tmp_path: Path):
    def fetch(item_id, *, platform=None, dest_root=None, **_kw):
        path = _lay_out(item_id, platform, dest_root)
        next(path.iterdir()).joinpath("bin", "node").unlink()
        return FetchResult(path=path, sha256="0" * 64, cached=False, item=_item(item_id, platform))

    with pytest.raises(StudioError) as exc:
        ensure_runtime("node", platform=POSIX, dest_root=tmp_path, fetcher=fetch)
    assert exc.value.failure.code == "runtime_layout_unexpected"


def test_ensure_agent_browser_and_models_return_the_file(tmp_path: Path):
    browser = ensure_runtime("agent-browser", platform=POSIX, dest_root=tmp_path, fetcher=_fetcher())
    assert browser.path.name == "agent-browser-linux-x64"
    assert browser.extra == {}
    for name in ("sface", "yunet"):
        info = ensure_runtime(name, platform=POSIX, dest_root=tmp_path, fetcher=_fetcher())
        assert info.path.suffix == ".onnx"
        assert info.root == info.path.parent


def test_unknown_runtime_is_fix_input_and_never_fetches(tmp_path: Path):
    calls: list[str] = []
    with pytest.raises(StudioError) as exc:
        ensure_runtime("curl", platform=POSIX, dest_root=tmp_path, fetcher=_fetcher(calls))
    assert exc.value.failure.error_class is ErrorClass.FIX_INPUT
    assert calls == []


def test_ensure_defaults_platform_to_current(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(runtimes, "current_platform", lambda: POSIX)
    seen: list[str | None] = []

    def fetch(item_id, *, platform=None, dest_root=None, **_kw):
        seen.append(platform)
        return _fetcher()(item_id, platform=platform, dest_root=dest_root)

    ensure_runtime("sface", dest_root=tmp_path, fetcher=fetch)
    assert seen == [POSIX]


def test_find_runtime_present_and_absent(tmp_path: Path):
    assert find_runtime("sface", platform=POSIX, dest_root=tmp_path) is None
    _lay_out("sface", POSIX, tmp_path)
    found = find_runtime("sface", platform=POSIX, dest_root=tmp_path)
    assert found is not None and found.path.is_file() and found.cached is True


def test_find_runtime_node_needs_a_complete_layout(tmp_path: Path):
    assert find_runtime("node", platform=POSIX, dest_root=tmp_path) is None
    extracted = _lay_out("node", POSIX, tmp_path)
    found = find_runtime("node", platform=POSIX, dest_root=tmp_path)
    assert found is not None and found.path.parent.parent.parent == extracted
    next(extracted.iterdir()).joinpath("bin", "node").unlink()
    assert find_runtime("node", platform=POSIX, dest_root=tmp_path) is None


def test_find_runtime_unavailable_platform_is_none(tmp_path: Path):
    assert find_runtime("agent-browser", platform="win32-arm64", dest_root=tmp_path) is None


def test_identity_model_paths(tmp_path: Path):
    assert identity_model_paths(platform=POSIX, dest_root=tmp_path) is None
    _lay_out("yunet", POSIX, tmp_path)
    assert identity_model_paths(platform=POSIX, dest_root=tmp_path) is None  # needs both
    _lay_out("sface", POSIX, tmp_path)
    yunet, sface = identity_model_paths(platform=POSIX, dest_root=tmp_path)
    assert "yunet" in yunet.name and "sface" in sface.name


def test_runtime_status_reports_without_downloading(tmp_path: Path):
    _lay_out("sface", POSIX, tmp_path)
    status = runtime_status(
        platform=POSIX, dest_root=tmp_path,
        which_fn=lambda n: "/usr/bin/node" if n == "node" else None,
        version_fn=lambda p: 22,
    )
    assert status["ok"] is True
    assert status["runtimes"]["sface"]["present"] is True
    assert status["runtimes"]["sface"]["path"].endswith(".onnx")
    assert status["runtimes"]["yunet"]["present"] is False
    assert status["runtimes"]["node"]["present"] is False
    assert status["runtimes"]["node"]["system"] == "/usr/bin/node"
    assert status["node"] == {"system": "/usr/bin/node", "system_major": 22,
                              "usable": "/usr/bin/node", "source": "system"}
    assert not list(tmp_path.glob("node/**/*.tar.gz"))  # nothing was fetched


def test_runtime_status_marks_unavailable_platform(tmp_path: Path):
    status = runtime_status(platform="win32-arm64", dest_root=tmp_path,
                            which_fn=lambda n: None, version_fn=lambda p: None)
    entry = status["runtimes"]["agent-browser"]
    assert entry["available"] is False and entry["present"] is False
    assert status["node"]["usable"] is None and status["node"]["source"] is None


def test_runtime_status_hyperframes_message(tmp_path: Path):
    absent = runtime_status(platform=POSIX, dest_root=tmp_path, which_fn=lambda n: None, version_fn=lambda p: None)
    assert absent["hyperframes"]["installed"] is False
    assert absent["hyperframes"]["note"] == (
        "HyperFrames not installed: animated end cards use the built-in FFmpeg renderer."
    )
    present = runtime_status(platform=POSIX, dest_root=tmp_path,
                             which_fn=lambda n: "/x/hyperframes" if n == "hyperframes" else None,
                             version_fn=lambda p: None)
    assert present["hyperframes"] == {"installed": True, "path": "/x/hyperframes", "note": ""}


def test_resolve_node_prefers_system_when_new_enough(tmp_path: Path):
    _lay_out("node", POSIX, tmp_path)
    chosen = resolve_node(which_fn=lambda n: "/usr/bin/node", version_fn=lambda p: 18,
                          platform=POSIX, dest_root=tmp_path)
    assert chosen == "/usr/bin/node"


def test_resolve_node_falls_back_to_managed_when_system_old_or_missing(tmp_path: Path):
    assert resolve_node(which_fn=lambda n: None, version_fn=lambda p: None,
                        platform=POSIX, dest_root=tmp_path) is None
    _lay_out("node", POSIX, tmp_path)
    old = resolve_node(which_fn=lambda n: "/usr/bin/node", version_fn=lambda p: 16,
                       platform=POSIX, dest_root=tmp_path)
    assert old is not None and old != "/usr/bin/node" and old.endswith("node")
    missing = resolve_node(which_fn=lambda n: None, version_fn=lambda p: None,
                           platform=POSIX, dest_root=tmp_path)
    assert missing == old


def test_resolve_node_system_old_and_no_managed_is_none(tmp_path: Path):
    assert resolve_node(which_fn=lambda n: "/usr/bin/node", version_fn=lambda p: 12,
                        platform=POSIX, dest_root=tmp_path) is None


def test_node_major_parses_real_output(monkeypatch):
    class Done:
        returncode = 0
        stdout = "v22.3.1\n"

    monkeypatch.setattr(runtimes.subprocess, "run", lambda *a, **k: Done())
    assert runtimes.node_major("node") == 22

    Done.stdout = "garbage"
    assert runtimes.node_major("node") is None
    Done.returncode = 1
    Done.stdout = "v22.0.0"
    assert runtimes.node_major("node") is None

    def boom(*a, **k):
        raise OSError("nope")

    monkeypatch.setattr(runtimes.subprocess, "run", boom)
    assert runtimes.node_major("node") is None
