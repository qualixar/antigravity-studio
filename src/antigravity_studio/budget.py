"""Per-project spend ledger and cap: ``<project>/.studio/budget.json``.

Every paid call reserves its estimated cost here first. A reservation that would push the total past
the cap is refused with a plain QUOTA failure and records nothing. All reads and writes happen under
the project lock, so parallel steps can never jointly pass the cap.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import project_lock, read_json, utc_now_iso, write_json_atomic

DEFAULT_CAP_USD = 25.0
RECENT_ENTRIES = 5
_EPSILON = 1e-9


def _path(project_dir: Path) -> Path:
    return project_dir / ".studio" / "budget.json"


def _fix(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def _bad_file(detail: str) -> StudioError:
    failure = StudioFailure(
        ErrorClass.FIX_INPUT, "bad_budget_file", "The project's budget file could not be read.",
        "Fix or move .studio/budget.json, then run the step again.", {"kind": "edit_input"}, None, detail,
    )
    return StudioError(failure)


def _load(project_dir: Path) -> dict[str, Any]:
    path = _path(project_dir)
    if not path.exists():
        return {"cap_usd": DEFAULT_CAP_USD, "entries": []}
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        raise _bad_file(f"{type(exc).__name__}: {exc}") from exc
    cap = data.get("cap_usd") if isinstance(data, dict) else None
    entries = data.get("entries") if isinstance(data, dict) else None
    ok_cap = isinstance(cap, (int, float)) and not isinstance(cap, bool) and math.isfinite(cap) and cap >= 0
    if not ok_cap or not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise _bad_file("unexpected shape")
    return {"cap_usd": float(cap), "entries": list(entries)}


def _spent(entries: list[dict[str, Any]]) -> float:
    """Money counted against the cap: released reservations stay in the history but cost nothing."""
    return round(sum(float(e.get("usd", 0.0)) for e in entries if not e.get("released")), 6)


def _summary(data: dict[str, Any]) -> dict[str, Any]:
    spent = _spent(data["entries"])
    return {
        "ok": True,
        "cap_usd": data["cap_usd"],
        "spent_usd": spent,
        "remaining_usd": round(max(data["cap_usd"] - spent, 0.0), 6),
        "entries": len(data["entries"]),
        "recent": [dict(e) for e in data["entries"][-RECENT_ENTRIES:]],
    }


def _save(project_dir: Path, data: dict[str, Any]) -> None:
    payload = {"cap_usd": data["cap_usd"], "spent_usd": _spent(data["entries"]), "entries": data["entries"]}
    write_json_atomic(_path(project_dir), payload)


def _money(value: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise _fix("bad_amount", f"The {what} must be a number of dollars, zero or more.",
                   "Enter a plain amount such as 25 or 12.50.")
    return float(value)


def status(project_dir: Path) -> dict[str, Any]:
    """Cap, spend, what is left and the last few entries. Never creates the file."""
    return _summary(_load(project_dir))


def set_cap(project_dir: Path, usd: float) -> dict[str, Any]:
    """Set the project's spending limit, keeping the ledger."""
    cap = _money(usd, "spending limit")
    with project_lock(project_dir):
        data = _load(project_dir)
        data = {**data, "cap_usd": cap}
        _save(project_dir, data)
        return _summary(data)


def check_and_reserve(
    project_dir: Path,
    stage: str,
    model: str,
    usd: float,
    *,
    estimate: bool = True,
    lane: str = "K",
    now: str | None = None,
) -> dict[str, Any]:
    """Record ``usd`` against the project, or raise QUOTA ``spend_cap`` if it would pass the limit."""
    amount = _money(usd, "cost")
    with project_lock(project_dir):
        data = _load(project_dir)
        if _spent(data["entries"]) + amount > data["cap_usd"] + _EPSILON:
            raise StudioError(StudioFailure(
                ErrorClass.QUOTA, "spend_cap",
                f"This step would pass your project's spending limit of ${data['cap_usd']:.2f}.",
                "Raise the limit with agstudio budget set-cap, or use Google Flow credits for this step.",
                {"kind": "run", "command": "agstudio budget set-cap"},
            ))
        entry = {"ts": now or utc_now_iso(), "stage": stage, "model": model, "usd": amount,
                 "estimate": estimate, "lane": lane}
        data = {**data, "entries": [*data["entries"], entry]}
        _save(project_dir, data)
        return {**_summary(data), "reservation": dict(entry)}


def release(project_dir: Path, reservation: dict[str, Any]) -> dict[str, Any]:
    """Give back a reservation whose paid call failed before Google accepted it (never after it was accepted).

    ``reservation`` is the ``"reservation"`` value ``check_and_reserve`` returned. The entry stays in the
    history marked ``released`` and stops counting against the cap. Releasing twice, or an entry that is not
    there, changes nothing, and two identical reservations are given back one at a time.
    """
    with project_lock(project_dir):
        data = _load(project_dir)
        entries = data["entries"]
        index = next((i for i in range(len(entries) - 1, -1, -1)
                      if not entries[i].get("released") and entries[i] == dict(reservation)), None)
        if index is None:
            return _summary(data)
        entries = [*entries[:index], {**entries[index], "released": True}, *entries[index + 1:]]
        data = {**data, "entries": entries}
        _save(project_dir, data)
        return _summary(data)
