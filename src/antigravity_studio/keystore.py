"""Google AI Studio API key storage: OS keychain first, a private file when there is no keychain.

Resolution order for a key: environment variable (``GOOGLE_API_KEY`` beats ``GEMINI_API_KEY``, the
same precedence as the google-genai SDK), then the keychain, then the fallback file. Keys are never
validated by prefix, because Google's newer "auth keys" do not look like the legacy ``AIza`` keys.

Nothing here returns, logs or raises with a full key. Results carry only the masked form
(``...LAST4``). The ``KeySource.value`` field is hidden from ``repr``.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from keyring.errors import KeyringError, NoKeyringError, PasswordDeleteError

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.paths import user_data_dir

SERVICE = "antigravity-studio"
USERNAME = "google-ai-studio"
ENV_NAMES = ("GOOGLE_API_KEY", "GEMINI_API_KEY")  # precedence order
KEY_FILE_NAME = "google_api_key"
MIN_USABLE_PRIORITY = 1
FILE_FALLBACK_WARNING = "The key was stored in a private file because this system has no keychain."
KEYCHAIN_ERROR_WARNING = (
    "The system keychain refused the key, so it was stored in a private file instead."
)


@dataclass(frozen=True)
class KeySource:
    """A resolved key and where it came from. ``value`` never appears in ``repr``."""

    value: str = field(repr=False)
    source: str  # "env:GOOGLE_API_KEY" | "env:GEMINI_API_KEY" | "keychain" | "file"
    masked: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class StoreResult:
    stored_in: str  # "keychain" | "file"
    masked: str
    warnings: tuple[str, ...] = ()


def mask(key: str) -> str:
    """Return ``...LAST4``; keys too short to hide safely collapse to ``...``."""
    return "..." + key[-4:] if len(key) >= 8 else "..."


def _default_keyring() -> ModuleType:
    import keyring

    return keyring


def _fix_input(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def _clean(key: str) -> str:
    cleaned = key.strip() if isinstance(key, str) else ""
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise _fix_input(
            "bad_key_format", "That does not look like a single API key.",
            "Copy the whole key from Google AI Studio (one line, no spaces) and try again.",
        )
    return cleaned


def _keychain_usable(kr: Any) -> bool:
    try:
        priority = getattr(kr.get_keyring(), "priority", 0)
        return float(priority) >= MIN_USABLE_PRIORITY
    except (NoKeyringError, KeyringError, TypeError, ValueError):
        return False


def _key_file(data_dir: Path | None) -> Path:
    base = data_dir if data_dir is not None else user_data_dir()
    return base / "secrets" / KEY_FILE_NAME


def _write_private_file(path: Path, key: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(path.parent, 0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".key.", suffix=".tmp", dir=str(path.parent))
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(key + "\n")
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _try_keychain_set(kr: Any, key: str) -> tuple[str, ...] | None:
    """Return None on success, else the warnings explaining why the keychain was skipped."""
    try:
        kr.set_password(SERVICE, USERNAME, key)
    except NoKeyringError:
        return (FILE_FALLBACK_WARNING,)
    except KeyringError:
        return (KEYCHAIN_ERROR_WARNING,)
    return None


def store_key(
    key: str, *, keyring_module: Any = None, data_dir: Path | None = None
) -> StoreResult:
    """Store ``key`` in the keychain, or in a 0600 file when no usable keychain exists."""
    cleaned = _clean(key)
    kr = keyring_module if keyring_module is not None else _default_keyring()
    path = _key_file(data_dir)
    warnings: tuple[str, ...] = (FILE_FALLBACK_WARNING,)
    if _keychain_usable(kr):
        failed = _try_keychain_set(kr, cleaned)
        if failed is None:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)  # an older fallback copy must not outlive the keychain one
            return StoreResult("keychain", mask(cleaned))
        warnings = failed
    _write_private_file(path, cleaned)
    return StoreResult("file", mask(cleaned), warnings)


def _read_keychain(kr: Any) -> str | None:
    if not _keychain_usable(kr):
        return None
    try:
        value = kr.get_password(SERVICE, USERNAME)
    except (NoKeyringError, KeyringError):
        return None
    return value.strip() if value and value.strip() else None


def _read_file(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def _env_key(env: Mapping[str, str]) -> KeySource | None:
    found = [(name, env[name].strip()) for name in ENV_NAMES if env.get(name, "").strip()]
    if not found:
        return None
    name, value = found[0]
    warnings: tuple[str, ...] = ()
    if len(found) > 1 and found[1][1] != value:
        warnings = (
            f"{found[1][0]} is also set to a different key; {name} is used, "
            + "the same way Google's own libraries choose.",
        )
    return KeySource(value, f"env:{name}", mask(value), warnings)


def resolve_key(
    *, env: Mapping[str, str] | None = None, keyring_module: Any = None, data_dir: Path | None = None
) -> KeySource | None:
    """Return the key to use (environment, then keychain, then file) or None."""
    from_env = _env_key(env if env is not None else os.environ)
    if from_env is not None:
        return from_env
    kr = keyring_module if keyring_module is not None else _default_keyring()
    stored = _read_keychain(kr)
    if stored is not None:
        return KeySource(stored, "keychain", mask(stored))
    from_file = _read_file(_key_file(data_dir))
    if from_file is not None:
        return KeySource(from_file, "file", mask(from_file))
    return None


def require_key(
    *, env: Mapping[str, str] | None = None, keyring_module: Any = None, data_dir: Path | None = None
) -> KeySource:
    """Like resolve_key but raises an AUTH StudioError that says how to connect."""
    found = resolve_key(env=env, keyring_module=keyring_module, data_dir=data_dir)
    if found is None:
        raise StudioError(StudioFailure(
            ErrorClass.AUTH, "no_api_key", "No Google AI Studio API key is connected yet.",
            "Run the connect command and paste your key.",
            {"kind": "run", "command": "agstudio connect google"},
        ))
    return found


def delete_key(*, keyring_module: Any = None, data_dir: Path | None = None) -> tuple[str, ...]:
    """Remove the stored key from the keychain and the fallback file. Returns where it was removed."""
    kr = keyring_module if keyring_module is not None else _default_keyring()
    removed: list[str] = []
    if _keychain_usable(kr):
        try:
            kr.delete_password(SERVICE, USERNAME)
            removed.append("keychain")
        except (PasswordDeleteError, NoKeyringError, KeyringError):
            pass  # nothing stored there, or the keychain is not reachable: the file is still cleared
    path = _key_file(data_dir)
    if path.is_file():
        path.unlink()
        removed.append("file")
    return tuple(removed)

