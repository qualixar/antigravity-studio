"""Fixtures for the E11-E13 tests (``clock`` and ``data_dir``); other test files keep their own."""

from __future__ import annotations

from pathlib import Path

import pytest

from antigravity_studio import progress, quota
from tests.e11_helpers import Clock


@pytest.fixture(autouse=True)
def _speech_heuristic_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never start a real whisper (a model download) just because the developer's machine has one."""
    monkeypatch.setenv("AGSTUDIO_SPEECH_ENGINE", "heuristic")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(progress, "_now", fake)
    monkeypatch.setattr(quota, "_now", fake)
    return fake


@pytest.fixture
def data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "data"
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(path))
    for name in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "AGSTUDIO_QUOTA_GEMINI_NANO_BANANA_2_1",
                 "AGSTUDIO_QUOTA_GEMINI_OMNI_1_2_FLASH"):
        monkeypatch.delenv(name, raising=False)
    return path
