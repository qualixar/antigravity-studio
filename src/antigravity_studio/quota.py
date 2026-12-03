"""Daily request quota per model (E12): count paid calls so a long film can stop cleanly and resume.

Google resets daily quotas at midnight US Pacific, so usage is keyed by the Pacific calendar date
and stored once per user in ``<data dir>/quota.json``. The limits are a small table; any model can be
overridden with ``AGSTUDIO_QUOTA_<MODEL>`` (the model id upper-cased, other characters as ``_``).

``check`` runs before a paid call (it costs nothing and raises a QUOTA failure that says when to come
back); ``record`` runs only after a call succeeded, so a failed call never uses up a request.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from antigravity_studio import model_caps
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import project_lock, read_json, write_json_atomic
from antigravity_studio.paths import user_data_dir

QUOTA_FILE = "quota.json"
ENV_PREFIX = "AGSTUDIO_QUOTA_"
PACIFIC_ZONE = "America/Los_Angeles"
IMAGE_DEFAULT_RPD = 250
SCHEMA_VERSION = 1
SEC_PER_MIN = 60


@dataclass(frozen=True)
class Limit:
    """Requests per day, and per minute where Google publishes one."""

    rpd: int
    rpm: int | None = None


LIMITS: dict[str, Limit] = {"gemini-omni-1.2-flash": Limit(rpd=40, rpm=8)}

# Seam: tests replace this with a fake clock.
_now: Callable[[], datetime] = lambda: datetime.now(UTC)


# --------------------------------------------------------------------------- Pacific time


def _zone() -> ZoneInfo | None:
    """The Pacific zone, or None where the system has no tz database (Windows without tzdata)."""
    try:
        return ZoneInfo(PACIFIC_ZONE)
    except ZoneInfoNotFoundError:
        return None


def _nth_sunday(year: int, month: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))


def _is_dst_utc(utc: datetime) -> bool:
    """US daylight time: 2nd Sunday of March 10:00 UTC up to 1st Sunday of November 09:00 UTC."""
    start = _nth_sunday(utc.year, 3, 2)
    end = _nth_sunday(utc.year, 11, 1)
    naive = utc.replace(tzinfo=None)
    return datetime(start.year, start.month, start.day, 10) <= naive < datetime(end.year, end.month, end.day, 9)


def _fallback_offset_hours(utc: datetime) -> int:
    return 7 if _is_dst_utc(utc) else 8


def pacific_date(moment: datetime | None = None) -> str:
    """The Pacific calendar date (YYYY-MM-DD) that Google's daily quota runs on."""
    when = (moment or _now()).astimezone(UTC)
    zone = _zone()
    if zone is not None:
        return when.astimezone(zone).date().isoformat()
    return (when - timedelta(hours=_fallback_offset_hours(when))).date().isoformat()


def resume_after(moment: datetime | None = None) -> str:
    """The next Pacific midnight as a UTC ISO time: when today's quota is fresh again."""
    when = (moment or _now()).astimezone(UTC)
    next_day = date.fromisoformat(pacific_date(when)) + timedelta(days=1)
    midnight = datetime.combine(next_day, time.min)
    zone = _zone()
    if zone is not None:
        instant = midnight.replace(tzinfo=zone).astimezone(UTC)
    else:
        probe = (midnight + timedelta(hours=8)).replace(tzinfo=UTC)  # the offset in force just after midnight
        instant = (midnight + timedelta(hours=_fallback_offset_hours(probe))).replace(tzinfo=UTC)
    return instant.isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------------------- limits


def _env_name(model: str) -> str:
    return ENV_PREFIX + re.sub(r"[^A-Z0-9]", "_", model.upper())


def _bad_override(model: str, name: str, value: str) -> StudioError:
    # The variable name goes in ``fix`` only: written out it looks like a key to the secret masker.
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "bad_quota_override",
        f"The daily-limit setting for {model} must be a whole number, not '{value}'.",
        f"Set the {ENV_PREFIX}<MODEL> environment variable for it to a number such as 40, or remove it.",
        {"kind": "edit_input", "field": name}))


def _is_image_model(model: str) -> bool:
    known = model_caps.MODEL_CAPS.get(model)
    return known.family == "image" if known else "nano-banana" in model or "image" in model


def limit_for(model: str, env: dict[str, str] | None = None) -> Limit | None:
    """The limit for ``model``: environment override, then the table, then the image default, else none."""
    source = os.environ if env is None else env
    name = _env_name(model)
    raw = source.get(name)
    if raw is not None and raw.strip():
        try:
            rpd = int(raw.strip())
        except ValueError as exc:
            raise _bad_override(model, name, raw) from exc
        if rpd < 0:
            raise _bad_override(model, name, raw)
        return Limit(rpd=rpd, rpm=LIMITS[model].rpm if model in LIMITS else None)
    if model in LIMITS:
        return LIMITS[model]
    return Limit(rpd=IMAGE_DEFAULT_RPD) if _is_image_model(model) else None


# --------------------------------------------------------------------------- usage file


def _file() -> Path:
    return user_data_dir() / QUOTA_FILE


def _load_today(today: str) -> dict[str, int]:
    """Today's counts per model; a missing, damaged or older file simply means nothing used yet."""
    path = _file()
    if not path.is_file():
        return {}
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return {}
    days = data.get("days") if isinstance(data, dict) else None
    counts = days.get(today) if isinstance(days, dict) else None
    if not isinstance(counts, dict):
        return {}
    return {str(k): int(v) for k, v in counts.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}


def used(model: str) -> int:
    """Requests recorded today (Pacific) for ``model``."""
    return _load_today(pacific_date()).get(model, 0)


def remaining(model: str) -> int | None:
    """Requests left today, or None when the studio knows no limit for ``model``."""
    limit = limit_for(model)
    return None if limit is None else max(0, limit.rpd - used(model))


def check(model: str) -> None:
    """Raise a QUOTA failure (code ``daily_quota_reached``) when today's requests for ``model`` are used up."""
    limit = limit_for(model)
    if limit is None or used(model) < limit.rpd:
        return
    when = resume_after()
    seconds = max(0.0, (datetime.fromisoformat(when) - _now()).total_seconds())
    raise StudioError(StudioFailure(
        ErrorClass.QUOTA, "daily_quota_reached",
        f"Today's limit of {limit.rpd} requests for {model} is used up.",
        "Google resets daily limits at midnight US Pacific. Run `agstudio continue` again after the reset.",
        {"kind": "retry_later", "resume_after": when, "after_sec": round(seconds)},
        round(seconds), f"resume_after={when}; used={used(model)}; limit={limit.rpd}",
    ))


def record(model: str) -> int:
    """Count one successful paid request for ``model``; returns today's total for it."""
    today = pacific_date()
    with project_lock(user_data_dir()):
        counts = _load_today(today)
        total = counts.get(model, 0) + 1
        write_json_atomic(_file(), {"version": SCHEMA_VERSION, "days": {today: {**counts, model: total}}})
    return total
