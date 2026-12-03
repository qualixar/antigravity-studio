"""Progress events (E11): long steps write one line each to ``<project>/.studio/progress.jsonl``.

The point is to answer "is it stuck?" without reading logs. Every long loop (storyboard, Ken
Burns, the final mix, Google's generation wait) calls ``emit``; ``studio_progress`` reads the file
back as a plain sentence. Writers take the project lock; readers never do, so asking for progress
is never blocked by the very step you are asking about.

Progress is advice, not a result: a disk error while writing an event is swallowed on purpose,
because a full disk must not abort a paid generation that is otherwise succeeding.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import project_lock
from antigravity_studio.tool_registry import studio_tool

PROGRESS_REL = ".studio/progress.jsonl"
MAX_LINES = 500
SEC_PER_MIN = 60
SEC_PER_HOUR = 3600

# Seam: tests replace this with a fake clock.
_now: Callable[[], datetime] = lambda: datetime.now(UTC)


def _path(project_dir: Path) -> Path:
    return Path(project_dir) / PROGRESS_REL


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp)
    except (ValueError, AttributeError):
        return None


def _read_events(path: Path) -> list[dict[str, Any]]:
    """Every readable event, oldest first. A torn or foreign line is skipped, never fatal."""
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and isinstance(item.get("stage"), str):
            events.append(item)
    return events


def _run_start(events: list[dict[str, Any]], stage: str, now: datetime) -> datetime:
    """When the current run of ``stage`` began: its first event after the last finished one."""
    start = now
    for event in reversed(events):
        if event.get("stage") != stage:
            continue
        if event.get("done"):
            break
        start = _parse(str(event.get("ts", ""))) or start
    return start


def _eta(pct: float, start: datetime, now: datetime) -> float | None:
    elapsed = (now - start).total_seconds()
    if pct <= 0 or elapsed <= 0:
        return None
    return round(elapsed * (100.0 - pct) / pct, 1)


def _rewrite(path: Path, lines: list[str]) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".progress.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _append(path: Path, event: dict[str, Any]) -> None:
    line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    if len(existing) + 1 > MAX_LINES:
        _rewrite(path, [*existing, line][-MAX_LINES:])
        return
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def emit(project_dir: Path | None, stage: str, pct: float, message: str = "", *, done: bool = False) -> None:
    """Record that ``stage`` is ``pct`` percent through. No project, no event."""
    if project_dir is None:
        return
    root = Path(project_dir)
    clamped = round(max(0.0, min(100.0, float(pct))), 1)
    try:
        with project_lock(root):
            now = _now()
            start = _run_start(_read_events(_path(root)), stage, now)
            _append(_path(root), {
                "ts": _stamp(now), "stage": stage, "pct": clamped, "message": message, "done": bool(done),
                "eta_sec": 0.0 if done else _eta(clamped, start, now),
            })
    except OSError:
        return  # advisory only: never let bookkeeping stop real work


def latest(project_dir: Path) -> dict[str, dict[str, Any]]:
    """The newest event of each stage, in the order the stages first appeared."""
    newest: dict[str, dict[str, Any]] = {}
    for event in _read_events(_path(Path(project_dir))):
        newest[event["stage"]] = event
    return newest


# --------------------------------------------------------------------------- reading it back


def _human(seconds: float) -> str:
    whole = max(0, round(seconds))
    if whole < SEC_PER_MIN:
        return f"{whole} s"
    if whole < SEC_PER_HOUR:
        return f"{whole // SEC_PER_MIN} min"
    return f"{whole // SEC_PER_HOUR} h {whole % SEC_PER_HOUR // SEC_PER_MIN} min"


def _age(event: dict[str, Any], now: datetime) -> float | None:
    moment = _parse(str(event.get("ts", "")))
    return None if moment is None else max(0.0, (now - moment).total_seconds())


def _sentence(stage: str, event: dict[str, Any], age: float | None) -> str:
    text = f"{stage} is {event['pct']:g}% done"
    if event.get("message"):
        text += f" ({event['message']})"
    if event.get("eta_sec") is not None:
        text += f", about {_human(float(event['eta_sec']))} left"
    if age is not None:
        text += f", last update {_human(age)} ago"
    return text


def summarise(project_dir: Path, stage: str | None = None) -> dict[str, Any]:
    """The ``studio_progress`` payload, built from the file as of now."""
    now = _now()
    events = latest(project_dir)
    if stage is not None:
        events = {k: v for k, v in events.items() if k == stage}
    stages = {name: {**ev, "age_sec": _age(ev, now)} for name, ev in events.items()}
    running = [name for name, ev in stages.items() if not ev.get("done")]
    if running:
        message = "; ".join(_sentence(n, stages[n], stages[n]["age_sec"]) for n in running) + "."
    elif stages:
        message = "Nothing is running now. " + "; ".join(f"{n} finished" for n in stages) + "."
    else:
        message = "No progress has been recorded for this project yet."
    return {"ok": True, "stages": stages, "running": running, "message": message}


@studio_tool("studio_progress", ("progress",))
def studio_progress(*, project_dir: str, stage: str | None = None) -> dict[str, Any]:
    """Say what is running right now, how far along it is and when it last reported (no more 'is it stuck?')."""
    return summarise(Path(project_dir).expanduser(), stage)
