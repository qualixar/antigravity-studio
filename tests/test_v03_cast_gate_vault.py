"""Gate 2 (cast drift) must check characters created in the v0.3 asset vault, not only legacy cast_vault."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio import studio_tools, vault
from antigravity_studio.hashing import read_json, write_json_atomic
from antigravity_studio.manifest_router import verify_all
from antigravity_studio.movie import movie_status, run_movie_cast_check
from tests.helpers import make_textured_png
from tests.test_v02_movie import _build_project

SLOTS = ("front", "three_quarter", "profile")


def _vault_only_project(root: Path) -> None:
    """A movie whose characters live only in asset_vault (cast_vault empty), shots point at 'hero'."""
    _build_project(root)
    manifest = read_json(root / "movie.manifest.json")
    manifest["cast_vault"] = []
    for shot in manifest["shots"]:
        shot["cast_refs"] = []
        shot["dialogue_lines"] = []
    write_json_atomic(root / "movie.manifest.json", manifest)
    plates: dict[str, str] = {}
    for i, slot in enumerate(SLOTS):
        src = root.parent / f"{root.name}_incoming" / f"hero_{slot}.png"
        make_textured_png(src, "#1C1A1E", ["#D4A359", "#8C5A3C", "#3366AA"][i])
        plates[slot] = str(src)
    studio_tools.studio_cast_create(project_dir=str(root), cid="hero", name="Hero",
                                    identity_block="Tall, scar over left brow, grey eyes.", **plates)
    studio_tools.studio_cast_approve(project_dir=str(root), cid="hero", human_confirmed=True)
    vault.update_manifest(root, lambda m: [s.update(characters=["hero"]) for s in m["shots"]])


def _gate(root: Path) -> dict[str, Any]:
    return run_movie_cast_check(root)


def test_cast_check_reads_vault_created_characters(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    _vault_only_project(root)
    res = _gate(root)
    assert res["passed"] is True, res["issues"]
    assert res["summary"].startswith("1/1 character strips"), res["summary"]
    hero = res["metrics"]["characters"]["hero"]
    assert hero["appearances"] == ["shot_06", "shot_07"]
    assert set(hero["reference_sha256"]) == {f"cast/hero_{s}.png" for s in SLOTS}
    assert (root / hero["strip_path"]).is_file()
    assert verify_all(root)["gates"][2]["summary"].startswith("1/1 character strips")


def test_cast_check_fails_closed_on_tampered_or_unapproved_vault_views(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    _vault_only_project(root)
    vault.set_approved(root, "character", "hero", False)
    res = _gate(root)
    assert res["passed"] is False and any("hero" in i and "not approved" in i for i in res["issues"])
    vault.set_approved(root, "character", "hero", True)
    assert _gate(root)["passed"] is True
    with (root / "cast" / "hero_profile.png").open("ab") as fh:
        fh.write(b"tampered")
    res = _gate(root)
    assert res["passed"] is False and any("hero" in i and "cast/hero_profile.png" in i for i in res["issues"])
    assert movie_status(root)["cast_refs_missing"] == ["cast/hero_profile.png"]


def test_legacy_and_vault_characters_are_checked_together(tmp_path: Path) -> None:
    _build_project(tmp_path)  # rudra + kavya in legacy cast_vault
    for i, slot in enumerate(SLOTS):
        src = tmp_path.parent / f"{tmp_path.name}_in" / f"extra_{slot}.png"
        make_textured_png(src, "#1C1A1E", ["#D4A359", "#8C5A3C", "#3366AA"][i])
        studio_tools.studio_cast_create(project_dir=str(tmp_path), cid="extra", name="Extra",
                                        identity_block="Short, round glasses.", **{slot: str(src)})
    studio_tools.studio_cast_approve(project_dir=str(tmp_path), cid="extra", human_confirmed=True)
    vault.update_manifest(tmp_path, lambda m: m["shots"][0].update(characters=[*m["shots"][0]["characters"], "extra"]))
    res = _gate(tmp_path)
    assert res["passed"] is True, res["issues"]
    assert set(res["metrics"]["characters"]) == {"rudra", "kavya", "extra"}
    assert res["metrics"]["characters"]["extra"]["appearances"] == ["shot_06"]
    assert res["summary"].startswith("3/3 character strips")
