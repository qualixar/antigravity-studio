"""WS6 allowlisted download manager, served by a local threaded HTTP server (no real network)."""

from __future__ import annotations

import hashlib
import http.server
import importlib.resources
import io
import json
import os
import re
import sys
import tarfile
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import fetch
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.fetch import (
    FetchResult,
    current_platform,
    fetch_allowlisted,
    load_allowlist,
)
from antigravity_studio.retry import RetryPolicy

FAST = RetryPolicy(max_attempts=3, base_delay_sec=0.0, max_delay_sec=0.0, total_budget_sec=30.0)
PAYLOAD = bytes(range(256)) * 400  # ~100 KB, not repetitive at block level


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:  # keep test output quiet
        return

    def do_GET(self) -> None:
        state: FileServer = self.server.state  # type: ignore[attr-defined]
        state.requests.append((self.path, self.headers.get("Range")))
        body = state.routes.get(self.path)
        if body is None:
            self.send_error(404)
            return
        rng = self.headers.get("Range")
        match = re.fullmatch(r"bytes=(\d+)-", rng or "")
        if match and not state.ignore_range:
            start = int(match.group(1))
            if start >= len(body):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(body)}")
                self.end_headers()
                return
            chunk = body[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
        else:
            chunk = body
            self.send_response(200)
        self.send_header("Content-Length", str(len(chunk)))
        self.end_headers()
        if self.path in state.drop_once and not state.dropped:
            state.dropped.add(self.path)
            self.wfile.write(chunk[: len(chunk) // 2])
            self.wfile.flush()
            self.close_connection = True
            return
        self.wfile.write(chunk)


class FileServer:
    def __init__(self) -> None:
        self.routes: dict[str, bytes] = {}
        self.requests: list[tuple[str, str | None]] = []
        self.ignore_range = False
        self.drop_once: set[str] = set()
        self.dropped: set[str] = set()
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.state = self  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}{path}"


@pytest.fixture
def server() -> Iterator[FileServer]:
    srv = FileServer()
    srv.thread.start()
    try:
        yield srv
    finally:
        srv.httpd.shutdown()
        srv.httpd.server_close()
        srv.thread.join(timeout=5)


def make_item(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "tool",
        "version": "1.0.0",
        "licence_spdx": "MIT",
        "licence_url": "https://example.com/LICENSE",
        "platform": "any",
        "urls": ["https://example.com/tool.bin"],
        "sha256": sha(PAYLOAD),
        "size_bytes": len(PAYLOAD),
        "filename": "tool.bin",
        "executable": False,
        "archive": None,
        "extract_member": None,
    }
    return {**base, **overrides}


def write_allowlist(tmp_path: Path, items: list[dict[str, Any]], **extra: Any) -> Path:
    doc = {
        "schema_version": "1.0.0",
        "approved_licences": ["Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "CC0-1.0", "Node.js"],
        "items": items,
        **extra,
    }
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "allow.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def run_fetch(tmp_path: Path, items: list[dict[str, Any]], item_id: str = "tool", **kw: Any) -> FetchResult:
    allow = write_allowlist(tmp_path, items)
    return fetch_allowlisted(
        item_id, allowlist_path=allow, dest_root=tmp_path / "dest", policy=FAST, timeout_sec=10, **kw
    )


# --------------------------------------------------------------------------- allowlist loading


def test_shipped_allowlist_is_packaged_and_valid() -> None:
    resource = importlib.resources.files("antigravity_studio.data").joinpath("downloads_allowlist.json")
    doc = json.loads(resource.read_text(encoding="utf-8"))
    assert doc["schema_version"] == "1.0.0" and isinstance(doc["items"], list)
    assert "MIT" in doc["approved_licences"]
    loaded = load_allowlist()
    assert loaded.items == tuple(loaded.items)  # immutable container


def test_load_allowlist_accepts_valid_and_normalises(tmp_path: Path) -> None:
    upper = make_item(sha256=sha(PAYLOAD).upper())
    allow = load_allowlist(write_allowlist(tmp_path, [upper, make_item(platform="linux-x64")]))
    assert len(allow.items) == 2
    assert allow.items[0].sha256 == sha(PAYLOAD)
    assert isinstance(allow.items[0].urls, tuple)


def _expect_invalid(tmp_path: Path, doc: Any, needle: str) -> None:
    path = tmp_path / "bad.json"
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
    with pytest.raises(StudioError) as info:
        load_allowlist(path)
    assert info.value.failure.error_class is ErrorClass.FIX_INPUT
    assert needle in (info.value.failure.detail + info.value.failure.message), info.value.failure


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (lambda d: {**d, "surprise": 1}, "unknown key"),
        (lambda d: {**d, "schema_version": "9.9.9"}, "schema_version"),
        (lambda d: {**d, "approved_licences": ["MIT", "GPL-3.0-only"]}, "GPL-3.0-only"),
        (lambda d: {**d, "items": [make_item(licence_spdx="GPL-3.0-only")]}, "licence"),
        (lambda d: {**d, "items": [make_item(licence_spdx="BSD-3-Clause")]}, "licence"),
        (lambda d: {**d, "items": [make_item(sha256="abc")]}, "sha256"),
        (lambda d: {**d, "items": [make_item(sha256="g" * 64)]}, "sha256"),
        (lambda d: {**d, "items": [make_item(extra=1)]}, "unknown key"),
        (lambda d: {**d, "items": [{k: v for k, v in make_item().items() if k != "urls"}]}, "urls"),
        (lambda d: {**d, "items": [make_item(), make_item()]}, "duplicate"),
        (lambda d: {**d, "items": [make_item(platform="beos-x64")]}, "platform"),
        (lambda d: {**d, "items": [make_item(urls=[])]}, "urls"),
        (lambda d: {**d, "items": [make_item(urls=["http://example.com/x"])]}, "https"),
        (lambda d: {**d, "items": [make_item(urls=["ftp://example.com/x"])]}, "https"),
        (lambda d: {**d, "items": [make_item(filename="a/b.bin")]}, "filename"),
        (lambda d: {**d, "items": [make_item(id="../x")]}, "id"),
        (lambda d: {**d, "items": [make_item(version="a/b")]}, "version"),
        (lambda d: {**d, "items": [make_item(size_bytes=-1)]}, "size_bytes"),
        (lambda d: {**d, "items": [make_item(executable="yes")]}, "executable"),
        (lambda d: {**d, "items": [make_item(archive="rar")]}, "archive"),
        (lambda d: {**d, "items": [make_item(extract_member="../x")]}, "extract_member"),
        (lambda d: {**d, "items": [make_item(extract_member="x")]}, "extract_member"),
        (lambda d: {**d, "items": ["nope"]}, "object"),
        (lambda d: {**d, "items": "nope"}, "items"),
    ],
)
def test_load_allowlist_rejects(tmp_path: Path, mutate: Any, needle: str) -> None:
    base = {"schema_version": "1.0.0", "approved_licences": ["MIT", "Apache-2.0"], "items": []}
    _expect_invalid(tmp_path, mutate(base), needle)


def test_load_allowlist_rejects_bad_json_and_non_object(tmp_path: Path) -> None:
    _expect_invalid(tmp_path, "{nope", "JSON")
    _expect_invalid(tmp_path, "[]", "object")
    with pytest.raises(StudioError):
        load_allowlist(tmp_path / "missing.json")


def test_loopback_http_is_allowed_in_allowlist(tmp_path: Path) -> None:
    item = make_item(urls=["http://127.0.0.1:9/x", "http://localhost:9/y", "https://example.com/z"])
    assert load_allowlist(write_allowlist(tmp_path, [item])).items[0].urls[0].startswith("http://127")


# --------------------------------------------------------------------------- platform


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("Darwin", "arm64", "darwin-arm64"),
        ("Darwin", "x86_64", "darwin-x64"),
        ("Linux", "x86_64", "linux-x64"),
        ("Linux", "aarch64", "linux-arm64"),
        ("Windows", "AMD64", "win32-x64"),
        ("Windows", "ARM64", "win32-arm64"),
        ("FreeBSD", "amd64", "freebsd-x64"),
        ("Linux", "riscv64", "linux-riscv64"),
    ],
)
def test_current_platform(system: str, machine: str, expected: str) -> None:
    assert current_platform(system=system, machine=machine) == expected


def test_current_platform_defaults_to_this_machine() -> None:
    assert re.fullmatch(r"[a-z0-9]+-[a-z0-9_]+", current_platform())


# --------------------------------------------------------------------------- download


def test_happy_path_download(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    result = run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    assert isinstance(result, FetchResult)
    assert result.cached is False
    assert result.path == tmp_path / "dest" / "tool" / "1.0.0" / "tool.bin"
    assert result.path.read_bytes() == PAYLOAD and result.sha256 == sha(PAYLOAD)
    assert result.item.id == "tool"
    assert not list(result.path.parent.glob("*.part"))


def test_cache_hit_makes_no_request_and_corruption_redownloads(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    items = [make_item(urls=[server.url("/tool.bin")])]
    first = run_fetch(tmp_path, items)
    assert len(server.requests) == 1
    second = run_fetch(tmp_path, items)
    assert second.cached is True and len(server.requests) == 1 and second.path == first.path
    first.path.write_bytes(b"corrupted")
    third = run_fetch(tmp_path, items)
    assert third.cached is False and third.path.read_bytes() == PAYLOAD


def test_default_dest_uses_runtimes_dir(
    server: FileServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    allow = write_allowlist(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    result = fetch_allowlisted("tool", allowlist_path=allow, policy=FAST)
    assert result.path == tmp_path / "data" / "runtimes" / "tool" / "1.0.0" / "tool.bin"


def test_sha_mismatch_rejected_then_mirror_succeeds(server: FileServer, tmp_path: Path) -> None:
    server.routes["/bad.bin"] = b"\x07" * len(PAYLOAD)
    server.routes["/good.bin"] = PAYLOAD
    item = make_item(urls=[server.url("/bad.bin"), server.url("/good.bin")], size_bytes=len(PAYLOAD))
    result = run_fetch(tmp_path, [item])
    assert result.path.read_bytes() == PAYLOAD
    assert [p for p, _ in server.requests] == ["/bad.bin", "/good.bin"]
    assert not list(result.path.parent.glob("*.part"))


def test_same_size_wrong_content_is_rejected(server: FileServer, tmp_path: Path) -> None:
    server.routes["/bad.bin"] = bytes(len(PAYLOAD))
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path, [make_item(urls=[server.url("/bad.bin")])])
    assert info.value.failure.code == "checksum_mismatch"
    dest = tmp_path / "dest" / "tool" / "1.0.0"
    assert not (dest / "tool.bin").exists() and not list(dest.glob("*.part"))


def test_404_primary_falls_back_to_mirror(server: FileServer, tmp_path: Path) -> None:
    server.routes["/mirror.bin"] = PAYLOAD
    item = make_item(urls=[server.url("/missing.bin"), server.url("/mirror.bin")])
    assert run_fetch(tmp_path, [item]).path.read_bytes() == PAYLOAD


def test_all_sources_failing_raises_with_class(server: FileServer, tmp_path: Path) -> None:
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path, [make_item(urls=[server.url("/a"), server.url("/b")])])
    assert info.value.failure.code == "download_failed"
    assert info.value.failure.error_class is ErrorClass.INTERNAL
    assert "/a" in info.value.failure.detail and "/b" in info.value.failure.detail


def test_unreachable_server_is_retryable(tmp_path: Path) -> None:
    item = make_item(urls=["http://127.0.0.1:9/never"])
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path, [item])
    assert info.value.failure.error_class is ErrorClass.RETRYABLE


def test_resume_from_partial_part_file(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    dest = tmp_path / "dest" / "tool" / "1.0.0"
    dest.mkdir(parents=True)
    (dest / "tool.bin.part").write_bytes(PAYLOAD[:40000])
    result = run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    assert result.path.read_bytes() == PAYLOAD
    assert server.requests == [("/tool.bin", "bytes=40000-")]


def test_server_ignoring_range_restarts_cleanly(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    server.ignore_range = True
    dest = tmp_path / "dest" / "tool" / "1.0.0"
    dest.mkdir(parents=True)
    (dest / "tool.bin.part").write_bytes(PAYLOAD[:1000])
    result = run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    assert result.path.read_bytes() == PAYLOAD


def test_complete_part_file_skips_download(server: FileServer, tmp_path: Path) -> None:
    dest = tmp_path / "dest" / "tool" / "1.0.0"
    dest.mkdir(parents=True)
    (dest / "tool.bin.part").write_bytes(PAYLOAD)
    result = run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    assert result.path.read_bytes() == PAYLOAD and server.requests == []


def test_oversized_part_file_is_discarded(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    dest = tmp_path / "dest" / "tool" / "1.0.0"
    dest.mkdir(parents=True)
    (dest / "tool.bin.part").write_bytes(PAYLOAD + b"extra")
    result = run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    assert result.path.read_bytes() == PAYLOAD


def test_dropped_connection_resumes_via_retry(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    server.drop_once.add("/tool.bin")
    result = run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    assert result.path.read_bytes() == PAYLOAD
    assert len(server.requests) == 2
    assert server.requests[0][1] is None and server.requests[1][1].startswith("bytes=")  # type: ignore[union-attr]


def test_content_range_check() -> None:
    assert fetch._range_start_ok("bytes 100-199/200", 100) is True
    assert fetch._range_start_ok("bytes 0-199/200", 100) is False
    assert fetch._range_start_ok(None, 100) is False
    assert fetch._range_start_ok("garbage", 100) is False


def test_rejected_resume_discards_part_and_restarts(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD[:10]  # shorter than the pinned size: server answers 416
    dest = tmp_path / "dest" / "tool" / "1.0.0"
    dest.mkdir(parents=True)
    (dest / "tool.bin.part").write_bytes(PAYLOAD[:20])
    with pytest.raises(StudioError):
        run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    assert server.requests[0][1] == "bytes=20-"
    assert server.requests[1][1] is None  # restarted from scratch after the 416


def test_oversized_response_is_rejected(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD + b"more"
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")])])
    assert info.value.failure.code == "download_failed"
    assert "download_too_large" in info.value.failure.detail
    assert not list((tmp_path / "dest").rglob("*.part"))


# --------------------------------------------------------------------------- refusals


def test_unknown_id_and_platform_are_refused(server: FileServer, tmp_path: Path) -> None:
    allow = write_allowlist(tmp_path, [make_item(platform="linux-x64", urls=[server.url("/t")])])
    with pytest.raises(StudioError) as info:
        fetch_allowlisted("nope", allowlist_path=allow, dest_root=tmp_path / "d", platform="linux-x64")
    assert info.value.failure.error_class is ErrorClass.FIX_INPUT
    assert info.value.failure.code == "unknown_item"
    with pytest.raises(StudioError) as plat:
        fetch_allowlisted("tool", allowlist_path=allow, dest_root=tmp_path / "d", platform="win32-x64")
    assert plat.value.failure.code == "platform_unsupported"
    assert server.requests == []


def test_exact_platform_preferred_over_any(server: FileServer, tmp_path: Path) -> None:
    server.routes["/mac.bin"] = PAYLOAD
    items = [
        make_item(urls=[server.url("/any.bin")]),
        make_item(platform="darwin-arm64", urls=[server.url("/mac.bin")]),
    ]
    result = run_fetch(tmp_path, items, platform="darwin-arm64")
    assert result.item.platform == "darwin-arm64"
    server.routes["/any.bin"] = PAYLOAD
    other = run_fetch(tmp_path, items, platform="linux-x64")
    assert other.item.platform == "any"


def test_plugin_dir_destination_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    allow = write_allowlist(tmp_path, [make_item()])
    bad_root = home / ".gemini" / "config" / "plugins" / "x"
    with pytest.raises(StudioError) as info:
        fetch_allowlisted("tool", allowlist_path=allow, dest_root=bad_root, policy=FAST)
    assert info.value.failure.error_class is ErrorClass.FIX_INPUT


# --------------------------------------------------------------------------- executables


@pytest.mark.skipif(os.name == "nt", reason="POSIX exec bit")
def test_executable_bit_set_on_posix(server: FileServer, tmp_path: Path) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    result = run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")], executable=True)])
    assert result.path.stat().st_mode & 0o777 == 0o755
    plain = run_fetch(tmp_path / "p", [make_item(urls=[server.url("/tool.bin")], executable=False)])
    assert plain.path.stat().st_mode & 0o111 == 0


def test_executable_chmod_skipped_on_windows(
    server: FileServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.routes["/tool.bin"] = PAYLOAD
    monkeypatch.setattr(fetch, "_is_windows", lambda: True)
    result = run_fetch(tmp_path, [make_item(urls=[server.url("/tool.bin")], executable=True)])
    assert result.path.stat().st_mode & 0o111 == 0


# --------------------------------------------------------------------------- archives


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(zipfile.ZipInfo(name), data)
    return buf.getvalue()


def tar_bytes(entries: list[tuple[str, bytes, bytes | None]], mode: str = "w:gz") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:  # type: ignore[call-overload]
        for name, data, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == b"symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)
            elif kind == b"dir":
                info.type = tarfile.DIRTYPE
                tf.addfile(info)
            else:
                info.size = len(data)
                info.mode = 0o644
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def archive_item(server: FileServer, blob: bytes, archive: str, **kw: Any) -> dict[str, Any]:
    server.routes["/a"] = blob
    return make_item(
        urls=[server.url("/a")], sha256=sha(blob), size_bytes=len(blob),
        filename=f"pkg.{archive.replace('.', '_')}", archive=archive, **kw,
    )


def test_zip_full_extract(server: FileServer, tmp_path: Path) -> None:
    blob = zip_bytes({"bin/run": b"RUN", "readme.txt": b"hi"})
    result = run_fetch(tmp_path, [archive_item(server, blob, "zip")])
    assert result.path.is_dir()
    assert (result.path / "bin" / "run").read_bytes() == b"RUN"
    assert (result.path / "readme.txt").read_bytes() == b"hi"
    again = run_fetch(tmp_path, [archive_item(server, blob, "zip")])
    assert again.cached is True and again.path == result.path


def test_zip_extract_member_only_and_executable(server: FileServer, tmp_path: Path) -> None:
    blob = zip_bytes({"bin/run": b"RUN", "other": b"x"})
    item = archive_item(server, blob, "zip", extract_member="bin/run", executable=True)
    result = run_fetch(tmp_path, [item])
    assert result.path.read_bytes() == b"RUN"
    assert not (result.path.parent.parent / "other").exists()
    if os.name != "nt":
        assert result.path.stat().st_mode & 0o777 == 0o755
    assert run_fetch(tmp_path, [item]).cached is True


def test_tar_gz_and_tar_xz_member_extract(server: FileServer, tmp_path: Path) -> None:
    entries = [("pkg", b"", b"dir"), ("pkg/node", b"NODE", None), ("pkg/lib.txt", b"LIB", None)]
    gz = archive_item(server, tar_bytes(entries), "tar.gz", extract_member="pkg/node")
    assert run_fetch(tmp_path / "gz", [gz]).path.read_bytes() == b"NODE"
    xz = archive_item(server, tar_bytes(entries, "w:xz"), "tar.xz")
    full = run_fetch(tmp_path / "xz", [xz])
    assert (full.path / "pkg" / "lib.txt").read_bytes() == b"LIB"


def test_missing_member_is_rejected(server: FileServer, tmp_path: Path) -> None:
    blob = zip_bytes({"a": b"1"})
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path, [archive_item(server, blob, "zip", extract_member="nope")])
    assert info.value.failure.code == "archive_member_missing"
    blob_t = tar_bytes([("a", b"1", None)])
    with pytest.raises(StudioError):
        run_fetch(tmp_path / "t", [archive_item(server, blob_t, "tar.gz", extract_member="nope")])


@pytest.mark.parametrize("evil", ["../evil.txt", "/abs/evil.txt", "ok/../../evil.txt", "C:/evil.txt", "a\\..\\..\\evil"])
def test_zip_slip_rejected(server: FileServer, tmp_path: Path, evil: str) -> None:
    blob = zip_bytes({"fine.txt": b"ok", evil: b"pwn"})
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path, [archive_item(server, blob, "zip")])
    assert info.value.failure.code == "unsafe_archive"
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "dest" / "evil.txt").exists()
    dest = tmp_path / "dest" / "tool" / "1.0.0"
    assert not (dest / "extracted").exists()
    assert not list(dest.glob("pkg.*"))  # a malicious archive is not left cached


def test_tar_traversal_and_links_rejected(server: FileServer, tmp_path: Path) -> None:
    trav = tar_bytes([("../evil", b"pwn", None)])
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path / "a", [archive_item(server, trav, "tar.gz")])
    assert info.value.failure.code == "unsafe_archive"
    link = tar_bytes([("ok", b"1", None), ("lnk", b"", b"symlink")])
    with pytest.raises(StudioError) as info2:
        run_fetch(tmp_path / "b", [archive_item(server, link, "tar.gz")])
    assert info2.value.failure.code == "unsafe_archive"
    with pytest.raises(StudioError):  # extract_member path is validated against the member too
        run_fetch(tmp_path / "c", [archive_item(server, trav, "tar.gz", extract_member="a")])


def test_corrupt_archive_is_reported(server: FileServer, tmp_path: Path) -> None:
    blob = b"this is not a zip" * 20
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path, [archive_item(server, blob, "zip")])
    assert info.value.failure.code == "archive_unreadable"
    with pytest.raises(StudioError):
        run_fetch(tmp_path / "t", [archive_item(server, blob, "tar.gz")])


def test_oversized_archive_expansion_rejected(
    server: FileServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fetch, "MAX_EXTRACT_BYTES", 10)
    blob = zip_bytes({"big": b"x" * 100})
    with pytest.raises(StudioError) as info:
        run_fetch(tmp_path, [archive_item(server, blob, "zip")])
    assert info.value.failure.code == "unsafe_archive"
    tblob = tar_bytes([("big", b"x" * 100, None)])
    with pytest.raises(StudioError):
        run_fetch(tmp_path / "t", [archive_item(server, tblob, "tar.gz")])


# --- lead additions (3 Dec): Node-style tarballs need in-tree symlinks and executable bits ---

def _make_tar(path, members):
    import io
    import tarfile
    with tarfile.open(path, "w:gz") as tf:
        for name, kind, payload in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size = len(payload)
                info.mode = 0o755 if name.endswith("/node") else 0o644
                tf.addfile(info, io.BytesIO(payload))
            elif kind == "sym":
                info.type = tarfile.SYMTYPE
                info.linkname = payload
                tf.addfile(info)
            elif kind == "hard":
                info.type = tarfile.LNKTYPE
                info.linkname = payload
                tf.addfile(info)


def _extract_all_from(tmp_path, members):
    from antigravity_studio import fetch
    archive = tmp_path / "a.tar.gz"
    _make_tar(archive, members)
    out = tmp_path / "out"
    with fetch._open_archive("tar.gz", archive) as entries:
        fetch._extract_all(entries, out)
    return out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks and modes")
def test_tar_in_tree_symlink_and_exec_bit_kept(tmp_path):
    out = _extract_all_from(tmp_path, [
        ("node-v1/bin/node", "file", b"#!bin"),
        ("node-v1/lib/npm/cli.js", "file", b"js"),
        ("node-v1/bin/npm", "sym", "../lib/npm/cli.js"),
    ])
    node = out / "node-v1/bin/node"
    assert os.access(node, os.X_OK)
    npm = out / "node-v1/bin/npm"
    assert npm.is_symlink() and npm.read_bytes() == b"js"
    assert not os.access(out / "node-v1/lib/npm/cli.js", os.X_OK)


@pytest.mark.parametrize("target", ["../../../etc/passwd", "/etc/passwd", "../../../outside"])
def test_tar_escaping_or_absolute_symlink_rejected(tmp_path, target):
    from antigravity_studio.errors import StudioError
    with pytest.raises(StudioError) as err:
        _extract_all_from(tmp_path, [("pkg/bin/x", "sym", target)])
    assert err.value.failure.code == "unsafe_archive"


def test_tar_hard_link_rejected(tmp_path):
    from antigravity_studio.errors import StudioError
    with pytest.raises(StudioError):
        _extract_all_from(tmp_path, [("pkg/a", "file", b"x"), ("pkg/b", "hard", "pkg/a")])


def test_shipped_allowlist_covers_runtimes_and_models():
    items = fetch.load_allowlist().items
    by_id: dict[str, set[str]] = {}
    for item in items:
        by_id.setdefault(item.id, set()).add(item.platform)
        assert all(u.startswith("https://") for u in item.urls)
    platforms = {"darwin-arm64", "darwin-x64", "linux-x64", "linux-arm64", "win32-x64"}
    assert by_id["sface"] == {"any"} and by_id["yunet"] == {"any"}
    assert by_id["agent-browser"] == platforms and by_id["node"] == platforms


# --- pre-release review HIGH 8 --------------------------------------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks")
def test_a_chain_of_links_that_escapes_is_refused(tmp_path):
    from antigravity_studio.errors import StudioError
    with pytest.raises(StudioError) as err:
        _extract_all_from(tmp_path, [
            ("a/f", "file", b"x"),
            ("a/l1", "sym", ".."),       # a/l1 -> out/      (each link alone looks safe)
            ("a/l2", "sym", "l1/.."),    # a/l2 -> out/..    (together they leave the folder)
        ])
    assert err.value.failure.code == "unsafe_archive"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks")
def test_duplicate_link_entries_are_a_clean_refusal(tmp_path):
    from antigravity_studio.errors import StudioError
    with pytest.raises(StudioError):
        _extract_all_from(tmp_path, [("a/f", "file", b"x"), ("a/l", "sym", "f"), ("a/l", "sym", "f")])


def test_a_fresh_download_always_unpacks_again(server: FileServer, tmp_path: Path) -> None:
    blob = zip_bytes({"bin/run": b"RUN"})
    first = run_fetch(tmp_path, [archive_item(server, blob, "zip")])
    (first.path / "bin" / "run").write_bytes(b"TAMPERED")  # the unpacked copy was changed
    archive = next(p for p in first.path.parent.iterdir() if p.name.startswith("pkg."))
    archive.unlink()  # so the next fetch downloads and verifies the archive again
    again = run_fetch(tmp_path, [archive_item(server, blob, "zip")])
    assert again.cached is False and (again.path / "bin" / "run").read_bytes() == b"RUN"
