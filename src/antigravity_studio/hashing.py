"""Deterministic hashing, atomic fsync writes, project locking, and path containment."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ARTIFACT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
RESERVED_ARTIFACT_IDS = frozenset({"state", "gates", "manifest", "receipt", "studio"})
_LOCK_TLS = threading.local()


def _fsync_dir(directory: Path) -> None:
    """Best-effort fsync of parent directory after atomic os.replace on POSIX."""
    if not hasattr(os, "O_DIRECTORY"):
        return
    try:
        dir_fd = os.open(str(directory), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        with contextlib.suppress(OSError):
            os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def validate_artifact_id(artifact_id: str) -> str:
    """Enforce strict safe artifact_id grammar to prevent path traversal or collisions."""
    if not isinstance(artifact_id, str) or not ARTIFACT_ID_RE.match(artifact_id):
        raise ValueError(
            f"Invalid artifact_id '{artifact_id}': must match ^[a-z0-9][a-z0-9_-]{{1,63}}$"
        )
    if artifact_id in RESERVED_ARTIFACT_IDS:
        raise ValueError(f"Reserved artifact_id '{artifact_id}' is not allowed.")
    return artifact_id


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file in fixed chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    """Compute SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_json(path: Path) -> Any:
    """Read UTF-8 JSON from disk."""
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, payload: Any) -> None:
    """Atomically write formatted JSON using a unique tempfile + fsync + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        _fsync_dir(path.parent)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


def stage_file_copy(src: Path, dest_dir: Path, prefix: str = ".staged.") -> Path:
    """Copy src into a fsynced temp file inside dest_dir for pre-validation before atomic replace."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=str(dest_dir))
    tmp_path = Path(tmp_name)
    try:
        with src.open("rb") as fin, os.fdopen(fd, "wb") as fout:
            for chunk in iter(lambda: fin.read(65536), b""):
                fout.write(chunk)
            fout.flush()
            os.fsync(fout.fileno())
        return tmp_path
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


def commit_staged_file(staged_path: Path, dest: Path) -> None:
    """Atomically replace dest with staged_path and fsync the parent directory."""
    os.replace(staged_path, dest)
    _fsync_dir(dest.parent)


def copy_file_atomic(src: Path, dest: Path) -> None:
    """Atomically copy a file into dest via unique tempfile + fsync + replace."""
    staged = stage_file_copy(src, dest.parent, prefix=f".{dest.name}.")
    try:
        commit_staged_file(staged, dest)
    except BaseException:
        with contextlib.suppress(OSError):
            staged.unlink()
        raise


def safe_resolve_inside(root: Path, rel_path: str) -> Path:
    """Resolve a relative path strictly inside root, refusing absolute paths or traversal."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError("Relative path must be a non-empty string.")
    raw = Path(rel_path)
    if raw.is_absolute() or ".." in raw.parts:
        raise ValueError(f"Unsafe path outside project root: {rel_path}")
    root_resolved = root.resolve()
    candidate = (root_resolved / raw).resolve()
    if root_resolved != candidate and root_resolved not in candidate.parents:
        raise ValueError(f"Path escapes project root: {rel_path}")
    return candidate


def project_relative(root: Path, path: Path | str) -> str:
    """Project-relative POSIX path for an absolute ``path`` that resolves inside ``root``; ValueError otherwise.

    Symlinks are followed first, so a link inside the project that points outside it is refused.
    """
    root_resolved = Path(root).resolve()
    resolved = Path(path).expanduser().resolve()
    if resolved == root_resolved or root_resolved not in resolved.parents:
        raise ValueError(f"Path is outside the project folder: {path}")
    return resolved.relative_to(root_resolved).as_posix()


@contextlib.contextmanager
def project_lock(project_dir: Path) -> Iterator[None]:
    """Acquire a re-entrant exclusive per-project advisory lock (POSIX flock + Windows msvcrt)."""
    project_dir.mkdir(parents=True, exist_ok=True)
    lock_path = (project_dir / ".agstudio.lock").resolve()
    lock_key = str(lock_path)
    held: dict[str, int] = getattr(_LOCK_TLS, "held", None)
    if held is None:
        held = {}
        _LOCK_TLS.held = held

    if held.get(lock_key, 0) > 0:
        held[lock_key] += 1
        try:
            yield
        finally:
            held[lock_key] -= 1
        return

    with lock_path.open("a+b") as lock_file:
        if lock_file.tell() == 0:
            lock_file.write(b"0")
            lock_file.flush()
        lock_file.seek(0)
        acquired_posix = False
        acquired_win = False
        try:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            acquired_posix = True
        except ImportError:  # pragma: no cover - Windows locking
            try:
                import msvcrt

                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                acquired_win = True
            except ImportError:
                pass

        held[lock_key] = 1
        try:
            yield
        finally:
            held.pop(lock_key, None)
            if acquired_posix:
                import fcntl

                with contextlib.suppress(OSError):
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            elif acquired_win:  # pragma: no cover - Windows unlock
                import msvcrt

                lock_file.seek(0)
                with contextlib.suppress(OSError):
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
