"""movie init --template blank: start your own film (live E2E finding, 3 Dec 2026)."""

from __future__ import annotations

import json
from pathlib import Path

from antigravity_studio.movie import write_movie_project
from antigravity_studio.movie_blank import PLACEHOLDER, build_blank_template
from antigravity_studio.movie_manifest import validate_movie_manifest
from antigravity_studio.prompt_lint import lint_prompt


def test_blank_template_is_valid_and_invents_nothing() -> None:
    for fmt in ("long", "short"):
        manifest = build_blank_template("my-film", fmt, shots=3)
        assert validate_movie_manifest(manifest)["ok"]
        assert manifest["cast_vault"] == [] and manifest["audio"]["music_stems"] == []
        assert [s["id"] for s in manifest["shots"]] == ["shot_01", "shot_02", "shot_03"]
    assert build_blank_template(shots=0)["shots"][0]["id"] == "shot_01"  # never an empty film


def test_placeholder_prompt_never_passes_lint() -> None:
    assert not lint_prompt(PLACEHOLDER).ok  # nothing is ever generated from the placeholder


def test_movie_init_blank_writes_a_project(tmp_path: Path) -> None:
    out = write_movie_project(tmp_path / "film", template="blank")
    assert out["ok"] and "Write the title" in out["next_step"]
    data = json.loads((tmp_path / "film" / "movie.manifest.json").read_text())
    assert data["template"] == "blank" and len(data["shots"]) == 1
    bad = write_movie_project(tmp_path / "x", template="nope")
    assert not bad["ok"] and "blank" in bad["error"]
