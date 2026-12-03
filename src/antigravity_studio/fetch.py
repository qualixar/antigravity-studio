"""Allowlisted download manager: pinned URLs, pinned SHA-256, resumable, mirror-aware, safe unpack.

Nothing is fetched unless it is listed in ``data/downloads_allowlist.json`` with an approved
licence and a pinned checksum. A file only becomes visible at its final path after its SHA-256
matches, so a half-finished or tampered download can never be mistaken for a good one.
"""

from __future__ import annotations

import contextlib
import gzip
import importlib.resources
import json
import lzma
import os
import platform as _platform
import re
import shutil
import stat
import tarfile
import urllib.error
import urllib.request
import zipfile
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Any
from urllib.parse import urlsplit

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import commit_staged_file, project_lock, sha256_file
from antigravity_studio.paths import assert_not_plugin_dir, runtimes_dir
from antigravity_studio.retry import DEFAULT_POLICY, RetryPolicy, run_with_retry

ALLOWLIST_SCHEMA_VERSION = "1.0.0"
APPROVED_LICENCES = frozenset(
    {"Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "CC0-1.0", "Node.js"}
)
PLATFORMS = frozenset(
    {"any", "darwin-arm64", "darwin-x64", "linux-x64", "linux-arm64", "win32-x64", "win32-arm64"}
)
ARCHIVE_KINDS = frozenset({"zip", "tar.gz", "tar.xz"})
MAX_EXTRACT_BYTES = 4 * 1024**3
CHUNK_BYTES = 64 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_TOP_KEYS = frozenset({"schema_version", "approved_licences", "items"})
_REQUIRED_ITEM_KEYS = frozenset(
    {"id", "version", "licence_spdx", "licence_url", "platform", "urls", "sha256", "size_bytes", "filename"}
)
_OPTIONAL_ITEM_KEYS = frozenset({"executable", "archive", "extract_member"})
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_RANGE_RE = re.compile(r"^bytes (\d+)-\d+/(?:\d+|\*)$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


# --------------------------------------------------------------------------- types


@dataclass(frozen=True)
class AllowlistItem:
    """One pinned download."""

    id: str
    version: str
    licence_spdx: str
    licence_url: str
    platform: str
    urls: tuple[str, ...]
    sha256: str
    size_bytes: int
    filename: str
    executable: bool = False
    archive: str | None = None
    extract_member: str | None = None


@dataclass(frozen=True)
class Allowlist:
    """The validated allowlist document."""

    approved_licences: tuple[str, ...]
    items: tuple[AllowlistItem, ...]


@dataclass(frozen=True)
class FetchResult:
    """Where a fetched item lives and whether the network was needed."""

    path: Path
    sha256: str
    cached: bool
    item: AllowlistItem


def _failure(cls: ErrorClass, code: str, message: str, action: str, fix: dict[str, Any],
             detail: str = "") -> StudioError:
    return StudioError(StudioFailure(cls, code, message, action, fix, None, detail))


def _invalid(detail: str) -> StudioError:
    return _failure(
        ErrorClass.FIX_INPUT, "allowlist_invalid", "The studio's download list is not valid.",
        "Reinstall the studio, or fix the download list file.", {"kind": "edit_input"}, detail,
    )


# --------------------------------------------------------------------------- allowlist validation


def _check_url(url: Any, where: str) -> str:
    if not isinstance(url, str):
        raise _invalid(f"{where}: url must be a string")
    parts = urlsplit(url)
    secure = parts.scheme == "https" and bool(parts.hostname)
    loopback = parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS
    if not (secure or loopback):
        raise _invalid(f"{where}: url must use https (http only for loopback): {url}")
    return url


def _check_member(member: Any, where: str) -> str:
    text = member.replace("\\", "/") if isinstance(member, str) else ""
    parts = PurePosixPath(text).parts
    if not text or text.startswith("/") or ".." in parts or _DRIVE_RE.match(text):
        raise _invalid(f"{where}: extract_member is not a safe relative path")
    return text


def _check_text(value: Any, pattern: re.Pattern[str], label: str, where: str) -> str:
    if not isinstance(value, str) or not pattern.match(value):
        raise _invalid(f"{where}: invalid {label}")
    return value


def _check_item(raw: Any, approved: frozenset[str]) -> AllowlistItem:
    if not isinstance(raw, dict):
        raise _invalid("each item must be an object")
    where = f"item '{raw.get('id', '?')}'"
    unknown = set(raw) - _REQUIRED_ITEM_KEYS - _OPTIONAL_ITEM_KEYS
    if unknown:
        raise _invalid(f"{where}: unknown key(s) {sorted(unknown)}")
    missing = _REQUIRED_ITEM_KEYS - set(raw)
    if missing:
        raise _invalid(f"{where}: missing key(s) {sorted(missing)}")
    item_id = _check_text(raw["id"], _ID_RE, "id", where)
    version = _check_text(raw["version"], _VERSION_RE, "version", where)
    filename = _check_text(raw["filename"], _FILENAME_RE, "filename", where)
    sha = _check_text(raw["sha256"], _SHA_RE, "sha256 (need 64 hex characters)", where).lower()
    if raw["licence_spdx"] not in approved:
        raise _invalid(f"{where}: licence {raw['licence_spdx']!r} is not in the approved list")
    _check_url(raw["licence_url"], where)
    if raw["platform"] not in PLATFORMS:
        raise _invalid(f"{where}: unknown platform {raw['platform']!r}")
    urls = raw["urls"]
    if not isinstance(urls, list) or not urls:
        raise _invalid(f"{where}: urls must be a non-empty list")
    size = raw["size_bytes"]
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise _invalid(f"{where}: size_bytes must be a positive integer")
    return _build_item(raw, where, (item_id, version, filename, sha, size, tuple(
        _check_url(u, where) for u in urls)))


def _build_item(raw: dict[str, Any], where: str, checked: tuple[Any, ...]) -> AllowlistItem:
    item_id, version, filename, sha, size, urls = checked
    executable = raw.get("executable", False)
    if not isinstance(executable, bool):
        raise _invalid(f"{where}: executable must be a boolean")
    archive = raw.get("archive")
    if archive is not None and archive not in ARCHIVE_KINDS:
        raise _invalid(f"{where}: archive must be null or one of {sorted(ARCHIVE_KINDS)}")
    member = raw.get("extract_member")
    if member is not None:
        if archive is None:
            raise _invalid(f"{where}: extract_member requires an archive")
        member = _check_member(member, where)
    return AllowlistItem(
        id=item_id, version=version, licence_spdx=raw["licence_spdx"],
        licence_url=raw["licence_url"], platform=raw["platform"], urls=urls, sha256=sha,
        size_bytes=size, filename=filename, executable=executable, archive=archive,
        extract_member=member,
    )


def _parse_allowlist(doc: Any) -> Allowlist:
    if not isinstance(doc, dict):
        raise _invalid("the allowlist must be a JSON object")
    unknown = set(doc) - _TOP_KEYS
    if unknown:
        raise _invalid(f"unknown key(s) at top level: {sorted(unknown)}")
    if doc.get("schema_version") != ALLOWLIST_SCHEMA_VERSION:
        raise _invalid(f"schema_version must be {ALLOWLIST_SCHEMA_VERSION}")
    licences = doc.get("approved_licences")
    if not isinstance(licences, list) or not set(licences) <= APPROVED_LICENCES:
        extra = sorted(set(licences or []) - APPROVED_LICENCES) if isinstance(licences, list) else []
        raise _invalid(f"approved_licences contains licences the studio does not approve: {extra}")
    raw_items = doc.get("items")
    if not isinstance(raw_items, list):
        raise _invalid("items must be a list")
    items = tuple(_check_item(raw, frozenset(licences)) for raw in raw_items)
    seen: set[tuple[str, str]] = set()
    for item in items:
        if (item.id, item.platform) in seen:
            raise _invalid(f"duplicate entry for ({item.id}, {item.platform})")
        seen.add((item.id, item.platform))
    return Allowlist(tuple(licences), items)


def load_allowlist(path: Path | None = None) -> Allowlist:
    """Load and validate the allowlist (the packaged one when ``path`` is None)."""
    try:
        if path is None:
            resource = importlib.resources.files("antigravity_studio.data")
            text = resource.joinpath("downloads_allowlist.json").read_text(encoding="utf-8")
        else:
            text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _failure(
            ErrorClass.FIX_INPUT, "allowlist_missing", "The studio's download list could not be read.",
            "Reinstall the studio, or check the allowlist path.", {"kind": "edit_input"}, str(exc),
        ) from exc
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise _invalid(f"the allowlist is not valid JSON: {exc}") from exc
    return _parse_allowlist(doc)


# --------------------------------------------------------------------------- platform and selection


def current_platform(*, system: str | None = None, machine: str | None = None) -> str:
    """Return this machine as ``<os>-<arch>`` (darwin-arm64, linux-x64, win32-x64, ...)."""
    os_name = (system if system is not None else _platform.system()).lower()
    arch = (machine if machine is not None else _platform.machine()).lower()
    os_token = {"windows": "win32"}.get(os_name, os_name)
    arch_token = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(arch, arch)
    return f"{os_token}-{arch_token}"


def select_item(allowlist: Allowlist, item_id: str, platform: str) -> AllowlistItem:
    """Pick the entry for ``item_id`` on ``platform`` (exact match first, then ``any``)."""
    matches = [i for i in allowlist.items if i.id == item_id]
    if not matches:
        raise _failure(
            ErrorClass.FIX_INPUT, "unknown_item", "That download is not on the studio's approved list.",
            "Ask for it to be added to the approved list; the studio will not fetch other files.",
            {"kind": "edit_input", "field": "item_id"}, f"id={item_id}",
        )
    for wanted in (platform, "any"):
        for item in matches:
            if item.platform == wanted:
                return item
    raise _failure(
        ErrorClass.FIX_INPUT, "platform_unsupported", "That download is not available for this computer.",
        "Use a supported computer, or ask for this platform to be added.",
        {"kind": "human", "reason": "platform_unsupported"},
        f"id={item_id} platform={platform} available={sorted(i.platform for i in matches)}",
    )


# --------------------------------------------------------------------------- download


def _is_windows() -> bool:
    return os.name == "nt"


def _range_start_ok(content_range: str | None, have: int) -> bool:
    match = _RANGE_RE.match(content_range or "")
    return bool(match) and int(match.group(1)) == have  # type: ignore[union-attr]


def _stream_to_part(resp: Any, part: Path, have: int, item: AllowlistItem) -> None:
    resumed = (
        have > 0
        and getattr(resp, "status", 200) == 206
        and _range_start_ok(resp.headers.get("Content-Range"), have)
    )
    written = have if resumed else 0
    with part.open("ab" if resumed else "wb") as handle:
        while True:
            chunk = resp.read(CHUNK_BYTES)
            if not chunk:
                break
            written += len(chunk)
            if written > item.size_bytes:
                handle.close()
                part.unlink(missing_ok=True)
                raise _failure(
                    ErrorClass.INTERNAL, "download_too_large", "The server sent more data than expected.",
                    "The studio will try another source.", {"kind": "report_bug"}, f"id={item.id}",
                )
            handle.write(chunk)
    if written < item.size_bytes:
        raise _failure(
            ErrorClass.RETRYABLE, "incomplete_download", "The download stopped early.",
            "The studio will resume it automatically.", {"kind": "retry_later", "after_sec": 1.0},
            f"got {written} of {item.size_bytes} bytes",
        )


def _attempt(url: str, part: Path, item: AllowlistItem, opener: Callable[..., Any],
             timeout_sec: float) -> None:
    have = part.stat().st_size if part.exists() else 0
    if have > item.size_bytes:
        part.unlink()
        have = 0
    if have == item.size_bytes:
        return
    headers = {"User-Agent": "antigravity-studio"}
    if have:
        headers["Range"] = f"bytes={have}-"
    try:
        with opener(urllib.request.Request(url, headers=headers), timeout=timeout_sec) as resp:
            _stream_to_part(resp, part, have, item)
    except urllib.error.HTTPError as err:
        if err.code == 416 and have:
            part.unlink(missing_ok=True)
            raise _failure(
                ErrorClass.RETRYABLE, "resume_rejected", "The server could not resume the download.",
                "The studio will start the download again.", {"kind": "retry_later", "after_sec": 1.0},
                f"HTTP 416 at offset {have}",
            ) from err
        raise


def _verify_and_commit(part: Path, final: Path, item: AllowlistItem) -> None:
    actual = sha256_file(part)
    if part.stat().st_size != item.size_bytes or actual != item.sha256:
        part.unlink(missing_ok=True)
        raise _failure(
            ErrorClass.INTERNAL, "checksum_mismatch", "A downloaded file did not match its expected checksum.",
            "The studio discarded it and will try another source.", {"kind": "report_bug"},
            f"id={item.id} expected={item.sha256[:12]} got={actual[:12]}",
        )
    commit_staged_file(part, final)


def _download_failed(item: AllowlistItem, failures: list[tuple[str, StudioFailure]]) -> StudioError:
    detail = "; ".join(f"{url} -> {f.code}: {f.detail[:120]}" for url, f in failures)
    retryable = any(f.error_class is ErrorClass.RETRYABLE for _, f in failures)
    all_checksum = all(f.code == "checksum_mismatch" for _, f in failures)
    return StudioError(
        StudioFailure(
            ErrorClass.RETRYABLE if retryable else ErrorClass.INTERNAL,
            "checksum_mismatch" if all_checksum else "download_failed",
            f"The studio could not download {item.id} from any of its sources.",
            "Check your internet connection and run the step again." if retryable
            else "Report this so the download list can be fixed.",
            {"kind": "retry_later", "after_sec": 60.0} if retryable else {"kind": "report_bug"},
            None, detail,
        )
    )


def _download(item: AllowlistItem, final: Path, opener: Callable[..., Any], timeout_sec: float,
              policy: RetryPolicy) -> None:
    part = final.with_name(final.name + ".part")
    failures: list[tuple[str, StudioFailure]] = []
    for index, url in enumerate(item.urls):
        if index:
            part.unlink(missing_ok=True)  # bytes from a failed source must not seed the next one
        try:
            run_with_retry(lambda u=url: _attempt(u, part, item, opener, timeout_sec), policy=policy)
            _verify_and_commit(part, final, item)
            return
        except StudioError as err:
            failures.append((url, err.failure))
    raise _download_failed(item, failures)


def _is_cached(path: Path, item: AllowlistItem) -> bool:
    return (
        path.is_file()
        and path.stat().st_size == item.size_bytes
        and sha256_file(path) == item.sha256
    )


# --------------------------------------------------------------------------- safe extraction


@dataclass(frozen=True)
class _Entry:
    name: str
    kind: str  # "file" | "dir" | "symlink" | "other"
    size: int
    open: Callable[[], IO[bytes]]
    mode: int = 0o644
    link_target: str | None = None


def _unsafe(detail: str) -> StudioError:
    return _failure(
        ErrorClass.INTERNAL, "unsafe_archive", "A downloaded archive tried to write outside its folder.",
        "The studio refused to unpack it and discarded it.", {"kind": "report_bug"}, detail,
    )


def _unreadable(detail: str) -> StudioError:
    return _failure(
        ErrorClass.INTERNAL, "archive_unreadable", "A downloaded archive could not be opened.",
        "The studio discarded it; run the step again.", {"kind": "retry_later", "after_sec": 5.0}, detail,
    )


def _safe_rel(name: str) -> PurePosixPath:
    text = name.replace("\\", "/")
    parts = PurePosixPath(text).parts
    if not parts or text.startswith("/") or ".." in parts or _DRIVE_RE.match(text):
        raise _unsafe(f"unsafe member name {name!r}")
    return PurePosixPath(*parts)


def _zip_entries(zf: zipfile.ZipFile) -> list[_Entry]:
    entries = []
    for info in zf.infolist():
        link = stat.S_ISLNK(info.external_attr >> 16)
        kind = "other" if link else ("dir" if info.is_dir() else "file")
        mode = (info.external_attr >> 16) & 0o777 or 0o644
        entries.append(_Entry(info.filename, kind, info.file_size, lambda i=info: zf.open(i), mode))
    return entries


def _tar_entries(tf: tarfile.TarFile) -> list[_Entry]:
    entries = []
    for member in tf.getmembers():
        kind = "file" if member.isreg() else ("dir" if member.isdir() else "other")
        if member.issym():
            kind = "symlink"  # validated in _extract_all: must stay inside the extraction root

        def opener(m: tarfile.TarInfo = member) -> IO[bytes]:
            handle = tf.extractfile(m)
            if handle is None:
                raise _unreadable(f"no data for {m.name!r}")
            return handle

        target = member.linkname if member.issym() else None
        entries.append(_Entry(member.name, kind, member.size, opener, member.mode & 0o777, target))
    return entries


@contextlib.contextmanager
def _open_archive(kind: str, path: Path) -> Iterator[list[_Entry]]:
    errors = (zipfile.BadZipFile, tarfile.TarError, EOFError, lzma.LZMAError, zlib.error, gzip.BadGzipFile)
    try:
        if kind == "zip":
            with zipfile.ZipFile(path) as zf:
                yield _zip_entries(zf)
        else:
            with tarfile.open(path, "r:gz" if kind == "tar.gz" else "r:xz") as tf:
                yield _tar_entries(tf)
    except errors as exc:
        raise _unreadable(f"{type(exc).__name__}: {exc}") from exc


def _copy_limited(src: IO[bytes], target: Path, budget: int) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with src, target.open("wb") as out:
        for chunk in iter(lambda: src.read(CHUNK_BYTES), b""):
            written += len(chunk)
            if written > budget:
                raise _unsafe("archive expands beyond the size limit")
            out.write(chunk)
    return written


def _inside(root: Path, target: Path) -> Path:
    base = root.resolve()
    resolved = target.resolve()
    if resolved != base and base not in resolved.parents:
        raise _unsafe(f"member escapes the extraction folder: {target.name}")
    return target


def _safe_link(rel: PurePosixPath, link_target: str | None) -> PurePosixPath:
    """A symlink is allowed only when it is relative and its target stays inside the archive root."""
    text = (link_target or "").replace("\\", "/")
    if not text or text.startswith("/") or _DRIVE_RE.match(text):
        raise _unsafe(f"absolute or empty symlink target: {rel}")
    depth = len(rel.parts) - 1
    for part in PurePosixPath(text).parts:
        depth = depth - 1 if part == ".." else depth + (part != ".")
        if depth < 0:
            raise _unsafe(f"symlink escapes the extraction folder: {rel} -> {text}")
    return PurePosixPath(text)


def _extract_all(entries: list[_Entry], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    remaining = MAX_EXTRACT_BYTES
    links: list[tuple[Path, PurePosixPath]] = []
    for entry in entries:
        rel = _safe_rel(entry.name)
        if entry.kind == "other":
            raise _unsafe(f"hard links and special files are not allowed: {entry.name!r}")
        target = _inside(out_dir, out_dir.joinpath(*rel.parts))
        if entry.kind == "symlink":
            links.append((target, _safe_link(rel, entry.link_target)))
        elif entry.kind == "dir":
            target.mkdir(parents=True, exist_ok=True)
        else:
            remaining -= _copy_limited(entry.open(), target, remaining)
            if entry.mode & 0o111 and not _is_windows():
                target.chmod(0o755)
    root = out_dir.resolve()
    for link_path, link_target in links:  # after files, so targets already exist
        link_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(str(link_target), link_path)
        except FileExistsError as exc:
            raise _unsafe(f"two archive entries share one path: {link_path.name}") from exc
    for link_path, _target in links:  # review HIGH 8: a chain of links can escape even if each one looks fine
        resolved = link_path.resolve()
        if resolved != root and root not in resolved.parents:
            raise _unsafe(f"symlink resolves outside the extraction folder: {link_path.name}")


def _extract_member(entries: list[_Entry], member: str, out_dir: Path) -> None:
    wanted = _safe_rel(member)
    for entry in entries:
        if entry.kind != "file" or PurePosixPath(*PurePosixPath(entry.name.replace("\\", "/")).parts) != wanted:
            continue
        rel = _safe_rel(entry.name)
        target = _inside(out_dir, out_dir.joinpath(*rel.parts))
        staged = target.with_name(f".{target.name}.part")
        _copy_limited(entry.open(), staged, MAX_EXTRACT_BYTES)
        commit_staged_file(staged, target)
        return
    raise _failure(
        ErrorClass.INTERNAL, "archive_member_missing", "The expected file was not inside the download.",
        "Report this so the download list can be fixed.", {"kind": "report_bug"}, f"member={member}",
    )


def _extract(item: AllowlistItem, archive: Path, dest_dir: Path, *, force: bool = False) -> Path:
    """Unpack into ``dest_dir/extracted`` (or just ``extract_member``); returns the usable path.

    ``force`` (a fresh download) always unpacks again: review HIGH 8, an old ``extracted`` folder must
    never stand in for the archive that was just verified.
    """
    out_dir = dest_dir / "extracted"
    member = item.extract_member
    done = out_dir.joinpath(*PurePosixPath(member).parts) if member else out_dir
    if done.exists() and not force:
        return done
    if force and member:
        shutil.rmtree(out_dir, ignore_errors=True)
    tmp_dir = dest_dir / "extracted.tmp"
    shutil.rmtree(tmp_dir, ignore_errors=True)
    try:
        with _open_archive(item.archive or "", archive) as entries:
            if member:
                _extract_member(entries, member, out_dir)
                return done
            _extract_all(entries, tmp_dir)
        shutil.rmtree(out_dir, ignore_errors=True)
        os.replace(tmp_dir, out_dir)
    except StudioError as err:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        if err.failure.code in {"unsafe_archive", "archive_unreadable"}:
            archive.unlink(missing_ok=True)  # never leave a rejected archive looking cached
        raise
    return done


# --------------------------------------------------------------------------- public entry point


def fetch_allowlisted(
    item_id: str,
    *,
    platform: str | None = None,
    allowlist_path: Path | None = None,
    dest_root: Path | None = None,
    policy: RetryPolicy = DEFAULT_POLICY,
    timeout_sec: float = 60,
    opener: Callable[..., Any] | None = None,
) -> FetchResult:
    """Download (or reuse) an allowlisted item and return where it lives.

    Raises StudioError(FIX_INPUT) for ids or platforms that are not on the allowlist.
    """
    item = select_item(load_allowlist(allowlist_path), item_id, platform or current_platform())
    root = dest_root if dest_root is not None else runtimes_dir()
    dest_dir = assert_not_plugin_dir(root / item.id / item.version)
    open_url = opener if opener is not None else urllib.request.urlopen
    with project_lock(dest_dir):
        archive_path = dest_dir / item.filename
        cached = _is_cached(archive_path, item)
        if not cached:
            _download(item, archive_path, open_url, timeout_sec, policy)
        path = _extract(item, archive_path, dest_dir, force=not cached) if item.archive else archive_path
        if item.executable and path.is_file() and not _is_windows():
            os.chmod(path, 0o755)
    return FetchResult(path=path, sha256=item.sha256, cached=cached, item=item)
