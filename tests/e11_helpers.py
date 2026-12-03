"""Shared pieces for the E11-E13 tests: constants, a hand-wound clock and the progress-file reader."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from antigravity_studio import progress

IMG = "gemini-nano-banana-2.1"
OMNI = "gemini-omni-1.2-flash"
T0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


class Clock:
    """A hand-wound clock: tests move time instead of sleeping."""

    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now = self.now + timedelta(**kwargs)


def events(project: Path) -> list[dict[str, Any]]:
    path = project / progress.PROGRESS_REL
    return [json.loads(line) for line in path.read_text().splitlines()]
