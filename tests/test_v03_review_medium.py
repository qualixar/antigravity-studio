"""Pinned fixes from the independent pre-release review, MEDIUM and LOW findings (3 Dec 2026)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from antigravity_studio import production_tools, prompt_lint, shots, storyboard
from antigravity_studio.errors import StudioError
from antigravity_studio.movie_blank import build_blank_template
from antigravity_studio.movie_manifest import validate_movie_manifest
from antigravity_studio.tool_registry import call_tool, registered_tools
from tests.production_helpers import install_vault, make_project

AVATAR_PROMPT = "Rudra speaks to us on a Sony FX3 in a newsroom. Avoid: text."


def _call(name: str, **kwargs):
    assert production_tools.studio_lint_prompts  # importing the module registers the production tools
    spec = next(s for s in registered_tools() if s.name == name)
    return call_tool(spec, kwargs)


# --------------------------------------------------------------------------- 14: Gate 1B wiring


def test_forbidden_terms_accepts_both_spellings():
    both = {"forbidden_terms": ["A"], "forbidden_prompt_terms": ["B", "A"]}
    assert prompt_lint.manifest_forbidden_terms(both) == ("B", "A")
    assert prompt_lint.manifest_forbidden_terms({"forbidden_terms": ["A"]}) == ("A",)
    assert prompt_lint.manifest_forbidden_terms({}) == ()
    assert prompt_lint.manifest_forbidden_terms({"forbidden_prompt_terms": "oops"}) == ()


def test_shot_kind_defaults_to_generic():
    assert prompt_lint.shot_kind_of({}) == "generic"
    assert prompt_lint.shot_kind_of({"shot_kind": "avatar"}) == "avatar"
    assert prompt_lint.shot_kind_of({"shot_kind": None}) == "generic"


def test_lint_tool_flags_avatar_terms_and_new_forbidden_field(monkeypatch, tmp_path: Path):
    install_vault(monkeypatch)
    root = make_project(tmp_path, shots=1)
    path = root / "movie.manifest.json"
    data = json.loads(path.read_text())
    data.pop("forbidden_terms")
    data["forbidden_prompt_terms"] = ["Real Person"]
    data["shots"][0]["shot_kind"] = "avatar"
    data["shots"][0]["prompt"] = "Rudra stands by a tripod and Real Person waves."
    path.write_text(json.dumps(data))
    out = _call("studio_lint_prompts", project_dir=str(root))
    errors = [e for row in out["prompts"] for e in row["errors"]]
    assert out["all_ok"] is False
    assert any("tripod" in e for e in errors) and any("Real Person" in e for e in errors)


def test_storyboard_and_video_lint_apply_avatar_rules(monkeypatch, tmp_path: Path):
    install_vault(monkeypatch)
    root = make_project(tmp_path, shots=1)
    manifest = {"forbidden_prompt_terms": ["Real Person"]}
    shot = {"id": "s01", "shot_kind": "avatar", "prompt": AVATAR_PROMPT}
    with pytest.raises(StudioError) as plan:
        storyboard._plan_shot(root, manifest, shot, "none", False)
    assert "newsroom" in (plan.value.failure.detail or "")
    with pytest.raises(StudioError) as exc:
        shots._lint_video(manifest, shot, AVATAR_PROMPT, "none", {})
    assert "newsroom" in (exc.value.failure.detail or "")
    shots._lint_video(manifest, {**shot, "shot_kind": "generic"}, AVATAR_PROMPT, "none", {})  # generic stays fine


def test_movie_schema_accepts_the_new_optional_fields():
    manifest = build_blank_template("my-film", "long", shots=1)
    assert validate_movie_manifest(manifest)["ok"]
    manifest.update({"forbidden_prompt_terms": ["Real Person"], "forbidden_terms": ["Other"]})
    manifest["shots"][0].update({
        "shot_kind": "avatar", "video_model": "veo-3.1", "keyframe_prompt": "A calm lake at dawn, wide.",
        "video_prompt": "A calm lake at dawn, slow drift.", "avoid": ["text"]})
    result = validate_movie_manifest(manifest)
    assert result["ok"], result["issues"]
    manifest["shots"][0]["shot_kind"] = 7
    assert not validate_movie_manifest(manifest)["ok"]


def test_faceless_schema_accepts_the_new_optional_fields():
    from antigravity_studio.manifest import validate_against_schema

    beat = {"id": "beat_01", "order": 1, "narration": "One.", "motion": "slow_push_in", "hero": True,
            "shot_kind": "avatar", "video_model": "veo-3.1", "keyframe_prompt": "A calm lake at dawn.", "video_prompt": "A calm lake at dawn.",
            "avoid": ["text"]}
    doc = {"schema_version": "2.0.0", "kind": "faceless", "project_id": "demo", "title": "T",
           "aspect_ratio": "16:9", "resolution": "1920x1080", "fps": 30, "beats": [beat],
           "forbidden_prompt_terms": ["Real Person"], "forbidden_terms": ["Other"]}
    assert validate_against_schema(doc, "faceless.manifest.schema.json") == []
    doc["forbidden_prompt_terms"] = "not a list"
    assert validate_against_schema(doc, "faceless.manifest.schema.json") != []
    doc["forbidden_prompt_terms"] = ["x"]
    doc["beats"] = [{**beat, "shot_kind": 7}]
    assert validate_against_schema(doc, "faceless.manifest.schema.json") != []


# --------------------------------------------------------------------------- 15: Gate 2A report is shown and ranks


def _report_project(tmp_path: Path):
    from PIL import Image

    from antigravity_studio import keyframe_gate
    from antigravity_studio.hashing import sha256_file, write_json_atomic

    shots_data = []
    for n, score in ((1, 0.5), (2, 0.9)):
        rel = f"keyframes/s0{n}.png"
        (tmp_path / "keyframes").mkdir(exist_ok=True)
        Image.new("RGB", (64, 64), (n * 40, 10, 10)).save(tmp_path / rel)
        shots_data.append({"id": f"s0{n}", "order": n, "keyframe": {"start": rel, "status": "approved"}})
        report = {"gate_id": "gate_2a_keyframe", "shot_id": f"s0{n}", "keyframe": rel,
                  "sha256": sha256_file(tmp_path / rel), "status": "PASS",
                  "judgements": [{"dimension": d, "status": "PASS", "score": score, "reason": f"{d} fine"}
                                 for d in ("face", "wardrobe", "product", "location", "style")]}
        write_json_atomic(tmp_path / keyframe_gate.report_rel(f"s0{n}", rel), report)
    (tmp_path / "movie.manifest.json").write_text(json.dumps({"title": "T", "shots": shots_data}))
    return tmp_path


def test_review_page_shows_the_saved_gate_2a_judgements(tmp_path: Path):
    from antigravity_studio.review_page import studio_review_page

    root = _report_project(tmp_path)
    studio_review_page(project_dir=str(root))
    html = (root / "review/index.html").read_text(encoding="utf-8")
    assert "not judged" not in html
    assert "wardrobe fine" in html and "0.90" in html


def test_review_page_ignores_a_report_for_a_changed_keyframe(tmp_path: Path):
    from PIL import Image

    from antigravity_studio.review_page import studio_review_page

    root = _report_project(tmp_path)
    Image.new("RGB", (64, 64), (255, 255, 255)).save(root / "keyframes/s01.png")  # edited after the gate ran
    studio_review_page(project_dir=str(root))
    html = (root / "review/index.html").read_text(encoding="utf-8")
    assert "not judged" in html and "wardrobe fine" in html  # s01 stale, s02 still judged


def test_package_picks_the_keyframe_with_the_best_gate_2a_score(tmp_path: Path):
    from antigravity_studio.package import studio_package_youtube

    root = _report_project(tmp_path)
    out = studio_package_youtube(project_dir=str(root), title="Rain test film")
    assert out["thumbnail_shot"] == "s02"


def test_take_face_identity_gate_shows_as_face():
    from antigravity_studio import project_view

    gates = project_view.judgements_of({"gates": {"face_identity": {"status": "PASS", "score": 0.8}}})
    assert [g["dimension"] for g in gates] == ["face"]
