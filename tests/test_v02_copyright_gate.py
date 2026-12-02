"""Gate 7: YPP copyright & originality safety gate (deterministic, fail-closed)."""

from __future__ import annotations

import json
from pathlib import Path

from antigravity_studio.hashing import write_json_atomic
from antigravity_studio.originality import scan_text_for_franchise_ip, verify_copyright


def _write_manifest(project: Path, title: str, prompt: str = "An original monsoon city chase.") -> None:
    project.mkdir(parents=True, exist_ok=True)
    write_json_atomic(
        project / "movie.manifest.json",
        {
            "kind": "movie",
            "project_id": "probe",
            "title": title,
            "shots": [{"id": "shot_01", "prompt": prompt, "dialogue_lines": []}],
            "audio": {"music_stems": []},
        },
    )


def test_scanner_detects_spec_franchises_with_word_boundaries_and_variants() -> None:
    for text in (
        "Batman returns",
        "a SUPERMAN cape",
        "The Joker laughs",
        "marvel cinematic",
        "Avengers assemble",
        "spider man swings",
        "Spiderman",
        "Spider-Man",
        "Disney castle",
        "star wars opening crawl",
        "Star\u200bWars",  # zero-width evasion
    ):
        assert scan_text_for_franchise_ip(text), text
    # Word boundaries: substrings of ordinary words must not trip the gate.
    for clean in ("a marvelous sunrise", "batmanless? no: the bat flew", "jokers wild? no", "an original hero"):
        hits = scan_text_for_franchise_ip(clean)
        assert not [h for h in hits if h["term"] in {"marvel", "batman"}], (clean, hits)


def test_verify_copyright_fails_closed_on_trademarked_title(tmp_path: Path) -> None:
    _write_manifest(tmp_path, "Rudra vs Batman")
    res = verify_copyright(tmp_path)
    assert res["passed"] is False
    assert res["gate_id"] == "gate_7_copyright_originality"
    assert any("batman" in issue.lower() for issue in res["issues"])


def test_verify_copyright_flags_prompt_and_dialogue(tmp_path: Path) -> None:
    _write_manifest(tmp_path, "Rudra: Monsoon Vigilante", prompt="hero poses like Iron Man on a rooftop")
    res = verify_copyright(tmp_path)
    assert res["passed"] is False
    assert any("shots[0].prompt" in issue for issue in res["issues"])


def test_verify_copyright_passes_original_project(tmp_path: Path) -> None:
    _write_manifest(tmp_path, "Rudra: Monsoon Vigilante")
    res = verify_copyright(tmp_path)
    assert res["passed"] is True, res
    assert res["metrics"]["strings_scanned"] > 0


def test_unlicensed_audio_sources_fail_closed(tmp_path: Path) -> None:
    _write_manifest(tmp_path, "Rudra: Monsoon Vigilante")
    manifest = json.loads((tmp_path / "movie.manifest.json").read_text())
    manifest["audio"]["music_stems"] = [
        {"id": "theme", "path": "audio/theme.wav", "source": "flow_music", "license": "Google Flow Music output"},
        {"id": "hit", "path": "audio/hit.mp3", "source": "spotify_rip", "license": "unknown"},
    ]
    write_json_atomic(tmp_path / "movie.manifest.json", manifest)
    res = verify_copyright(tmp_path)
    assert res["passed"] is False
    assert any("hit" in issue and "licensed" in issue for issue in res["issues"])


def test_audio_receipt_with_rip_markers_fails(tmp_path: Path) -> None:
    _write_manifest(tmp_path, "Rudra: Monsoon Vigilante")
    write_json_atomic(
        tmp_path / "state.json",
        {
            "schema_version": "1.0.0",
            "project_id": "probe",
            "receipts": {
                "score_master": {
                    "artifact_id": "score_master",
                    "stage": "score",
                    "tool": "flow_music",
                    "file_path": "audio/Famous Song (Official Audio) [yt-dlp].mp3",
                    "notes": "",
                }
            },
        },
    )
    res = verify_copyright(tmp_path)
    assert res["passed"] is False
    assert any("score_master" in issue for issue in res["issues"])


def test_waiver_file_requires_reason_and_is_reported(tmp_path: Path) -> None:
    _write_manifest(tmp_path, "The Joker Card Game Night")
    write_json_atomic(tmp_path / "originality.waivers.json", {"waivers": [{"term": "joker", "reason": "short"}]})
    assert verify_copyright(tmp_path)["passed"] is False

    write_json_atomic(
        tmp_path / "originality.waivers.json",
        {"waivers": [{"term": "joker", "reason": "Refers to the playing card in a poker scene, not the DC character."}]},
    )
    res = verify_copyright(tmp_path)
    assert res["passed"] is True, res
    assert res["metrics"]["waived_hits"] == 1


def test_missing_manifests_fail_closed(tmp_path: Path) -> None:
    res = verify_copyright(tmp_path)
    assert res["passed"] is False


def test_manifest_path_normaliser_keeps_dot_prefixed_paths_distinct() -> None:
    """Regression: str.lstrip('./') collapsed '.cast/x.png' into 'cast/x.png' (false duplicate) and
    '../x' into 'x' (traversal masked; only the schema pattern caught it)."""
    from antigravity_studio.manifest import (
        _normalize_rel_path,
        build_kairo_manifest,
        validate_manifest,
    )

    assert _normalize_rel_path("./shots/a.mp4") == "shots/a.mp4"
    assert _normalize_rel_path("../x.mp4") == "../x.mp4"
    m = build_kairo_manifest()
    m["cast"][0]["reference_path"] = ".cast/x.png"
    m["cast"][1]["reference_path"] = "cast/x.png"
    assert validate_manifest(m)["ok"] is True
