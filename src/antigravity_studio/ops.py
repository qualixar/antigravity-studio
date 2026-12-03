"""Idempotent operation ledger: one record per remote operation, stored in ``.studio/ops.json``.

States run ``started -> remote_attached -> completed | failed``. A key always maps to the same
request, so a crashed or repeated run finds its earlier operation instead of paying for a second one.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from antigravity_studio.errors import (
    ErrorClass,
    StudioError,
    StudioFailure,
    failure_payload,
)
from antigravity_studio.hashing import project_lock, read_json, utc_now_iso, write_json_atomic

SCHEMA_VERSION = "1.0.0"
STATE_STARTED = "started"
STATE_ATTACHED = "remote_attached"
STATE_COMPLETED = "completed"
STATE_FAILED = "failed"
_PENDING_STATES = (STATE_STARTED, STATE_ATTACHED)


def _reject(code: str, message: str, action: str, detail: str = "") -> StudioError:
    return StudioError(
        StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}, None, detail)
    )


def _request_hash(request: dict[str, Any]) -> str:
    try:
        canonical = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise _reject(
            "ops_request_not_json", "The request for this operation cannot be saved as JSON.",
            "Pass only plain JSON values in the request.", str(exc),
        ) from exc
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_text(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise _reject(
            "ops_bad_argument", f"The operation {label} must be a non-empty text value.",
            f"Provide a {label} and try again.",
        )


class OperationLedger:
    """Read and update the per-project operation ledger. Safe across processes via project_lock."""

    def __init__(self, project_dir: Path) -> None:
        self._project_dir = project_dir
        self._path = project_dir / ".studio" / "ops.json"

    # -- storage ---------------------------------------------------------------

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self._path.is_file():
            return {}
        try:
            doc = read_json(self._path)
            operations = doc["operations"]
            if not isinstance(operations, dict):
                raise TypeError("operations must be an object")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise StudioError(
                StudioFailure(
                    ErrorClass.INTERNAL, "ops_corrupt",
                    "The studio's record of in-flight operations could not be read.",
                    "Move .studio/ops.json aside and run again; remote work may be repeated.",
                    {"kind": "report_bug"}, None, f"{self._path}: {type(exc).__name__}: {exc}",
                )
            ) from exc
        return operations

    def _save(self, operations: dict[str, dict[str, Any]]) -> None:
        write_json_atomic(self._path, {"schema_version": SCHEMA_VERSION, "operations": operations})

    def _update(self, key: str, change: dict[str, Any]) -> dict[str, Any]:
        operations = self._load()
        updated = {**operations[key], **change, "updated": utc_now_iso()}
        self._save({**operations, key: updated})
        return copy.deepcopy(updated)

    def _existing(self, key: str) -> dict[str, Any]:
        record = self._load().get(key)
        if record is None:
            raise _reject(
                "ops_unknown_key", "The studio has no record of that operation.",
                "Start the operation first.", f"key={key}",
            )
        return record

    # -- public API ------------------------------------------------------------

    def get(self, key: str) -> dict[str, Any] | None:
        """Return a copy of the record for ``key``, or None."""
        with project_lock(self._project_dir):
            record = self._load().get(key)
        return copy.deepcopy(record) if record is not None else None

    def pending(self) -> list[dict[str, Any]]:
        """Return copies of every operation that has not completed or failed."""
        with project_lock(self._project_dir):
            records = self._load().values()
            return [copy.deepcopy(r) for r in records if r["state"] in _PENDING_STATES]

    def begin(self, key: str, kind: str, request: dict[str, Any]) -> dict[str, Any]:
        """Register an operation, or return the existing record when ``key`` was seen before."""
        _require_text(key, "key")
        _require_text(kind, "kind")
        digest = _request_hash(request)
        with project_lock(self._project_dir):
            operations = self._load()
            existing = operations.get(key)
            if existing is not None:
                if existing["request_sha256"] != digest:
                    raise _reject(
                        "ops_key_conflict",
                        "That operation key was already used for a different request.",
                        "Use a new key for a changed request.", f"key={key}",
                    )
                return copy.deepcopy(existing)
            now = utc_now_iso()
            record = {
                "key": key, "kind": kind, "request_sha256": digest, "state": STATE_STARTED,
                "remote_id": None, "result": None, "failure": None, "created": now, "updated": now,
            }
            self._save({**operations, key: record})
            return copy.deepcopy(record)

    def attach_remote(self, key: str, remote_id: str) -> dict[str, Any]:
        """Record the id the remote service gave this operation (idempotent for the same id)."""
        _require_text(remote_id, "remote id")
        with project_lock(self._project_dir):
            record = self._existing(key)
            if record["state"] == STATE_ATTACHED and record["remote_id"] == remote_id:
                return copy.deepcopy(record)
            if record["state"] != STATE_STARTED:
                raise _reject(
                    "ops_bad_transition",
                    "That operation is already past the point where a remote id can be attached.",
                    "Start a new operation instead.", f"key={key} state={record['state']}",
                )
            return self._update(key, {"state": STATE_ATTACHED, "remote_id": remote_id})

    def complete(self, key: str, result: dict[str, Any]) -> dict[str, Any]:
        """Mark an operation completed. A completed operation stays as it is."""
        with project_lock(self._project_dir):
            record = self._existing(key)
            if record["state"] == STATE_COMPLETED:
                return copy.deepcopy(record)
            if record["state"] not in _PENDING_STATES:
                raise _reject(
                    "ops_bad_transition", "That operation already failed, so it cannot complete.",
                    "Start a new operation instead.", f"key={key} state={record['state']}",
                )
            return self._update(key, {"state": STATE_COMPLETED, "result": result})

    def fail(self, key: str, failure: StudioFailure) -> dict[str, Any]:
        """Mark an operation failed, storing only the public failure payload (never detail)."""
        with project_lock(self._project_dir):
            record = self._existing(key)
            if record["state"] == STATE_FAILED:
                return copy.deepcopy(record)
            if record["state"] == STATE_COMPLETED:
                raise _reject(
                    "ops_bad_transition", "That operation already completed, so it cannot fail.",
                    "Leave the finished result as it is.", f"key={key}",
                )
            return self._update(key, {"state": STATE_FAILED, "failure": failure_payload(failure)})
