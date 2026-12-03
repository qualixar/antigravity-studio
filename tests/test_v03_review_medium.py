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
from tests.test_v03_library_voices import library_env, tts  # noqa: F401  (pytest fixtures)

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


# --------------------------------------------------------------------------- 16: verify, choose_take, bridge


def test_verify_all_does_not_pass_without_a_final_cut(tmp_path: Path):
    from antigravity_studio import cuts, manifest_router
    from tests.test_v02_movie import _build_project

    _build_project(tmp_path)
    before = manifest_router.verify_all(tmp_path)
    assert before["overall_pass"] is False
    gate = next(g for g in before["gates"] if g["gate_id"] == "gate_8_final_cut")
    assert gate["passed"] is False and "no final cut yet" in gate["summary"].lower()
    assert all(g["passed"] for g in before["gates"] if g["gate_id"] != "gate_8_final_cut")
    final = cuts.studio_cut_final(project_dir=str(tmp_path))  # the pre-mix check must not need a cut that is not made
    assert final["ok"], final
    after = manifest_router.verify_all(tmp_path)
    assert after["overall_pass"] is True and any(g["gate_id"] == "gate_8_final_cut" for g in after["gates"])
    assert not any(g["gate_id"] == "gate_8_final_cut" for g in manifest_router.verify_all(
        tmp_path, require_final_cut=False)["gates"])


def test_choose_take_receipts_a_take_saved_at_the_output_path(tmp_path: Path):
    from antigravity_studio import vault
    from antigravity_studio.state import artifact_valid_on_disk, load_state
    from tests.helpers import make_rich_motion_clip
    from tests.test_v02_movie import _build_project

    _build_project(tmp_path)
    shot = vault.load_manifest(tmp_path)["shots"][0]
    out = shot["output_path"]
    make_rich_motion_clip(tmp_path / out, duration=2.2, freq=999)  # a new take written straight onto the output
    assert not artifact_valid_on_disk(tmp_path, load_state(tmp_path), shot["id"], out)
    vault.record_take(tmp_path, shot["id"], {"id": "t9", "path": out, "lane": "K"})
    vault.choose_take(tmp_path, shot["id"], "t9")
    assert artifact_valid_on_disk(tmp_path, load_state(tmp_path), shot["id"], out)


def test_bridge_records_a_state_receipt(monkeypatch, tmp_path: Path):
    from antigravity_studio import vault as real_vault
    from antigravity_studio.state import load_state
    from tests.helpers import make_rich_motion_clip

    mod = install_vault(monkeypatch)
    root = make_project(tmp_path, shots=1)
    make_rich_motion_clip(root / "shots/s01_t1.mp4", duration=2.0, width=160, height=90)
    mod.record_take(root, "s01", {"id": "t1", "path": "shots/s01_t1.mp4", "lane": "K", "chosen": True})
    done = shots.bridge(root, "s01")
    aid, rel = mod.registered[-1]["artifact_id"], mod.registered[-1]["rel"]
    assert (aid, rel, mod.registered[-1]["stage"]) == ("bridge_s01", done["path"], "frame_bridge")
    assert (root / done["receipt"]).is_file()  # the older receipt file stays for readers of it
    monkeypatch.undo()
    real = real_vault.register_image(root, done["path"], artifact_id="bridge_s01", stage="frame_bridge")
    assert real["stage"] == "frame_bridge"
    assert real_vault.image_verified(root, load_state(root), done["path"]) == (True, "")


# --------------------------------------------------------------------------- 17: create tools validate, then route


def _route(monkeypatch, lane: str, *, confirm: bool = False, model: str | None = "gemini-nano-banana-2.1"):
    from antigravity_studio import lanes, production_common

    seen: list[dict] = []

    def fake(stage, **kw):
        seen.append({"stage": stage, **kw})
        return lanes.RouteDecision(stage, lane, model, "test route", requires_confirmation=confirm and not kw.get("confirmed_paid"),
                                   costs_money=lane == "K")

    monkeypatch.setattr(production_common, "decide_route", fake)
    return seen


def _fake_media(monkeypatch, calls: list):
    import sys
    import types

    from tests.helpers import make_textured_png

    def fake_generate(**kw):
        calls.append(kw)
        make_textured_png(Path(kw["out_path"]), "#808080", "#D4A359")
        return {"ok": True}

    mod = types.ModuleType("antigravity_studio.google_media")
    mod.generate_image = fake_generate
    monkeypatch.setitem(sys.modules, "antigravity_studio.google_media", mod)


def _cast(root: Path, **kw):
    from antigravity_studio import studio_tools

    return studio_tools.studio_cast_create(project_dir=str(root), cid=kw.pop("cid", "hero"), name="Hero",
                                           identity_block="tall, grey beard", **kw)


def test_create_tools_validate_ids_before_importing_or_generating(monkeypatch, tmp_path: Path):
    from antigravity_studio import studio_tools
    from tests.helpers import make_textured_png

    calls: list = []
    _fake_media(monkeypatch, calls)
    seen = _route(monkeypatch, "K")
    img = tmp_path / "img.png"
    make_textured_png(img, "#202020", "#AA5533")
    root = tmp_path / "p"
    with pytest.raises(StudioError) as err:
        _cast(root, cid="Rudra", front=str(img), generate=True)
    assert err.value.failure.code == "bad_id"
    with pytest.raises(StudioError) as err:
        studio_tools.studio_product_create(project_dir=str(root), pid="Bad Id", name="B", front=str(img))
    assert err.value.failure.code == "bad_id"
    with pytest.raises(StudioError) as err:
        studio_tools.studio_location_create(project_dir=str(root), lid="X", name="L", description="d", plates=[str(img)])
    assert err.value.failure.code == "bad_id"
    assert calls == [] and seen == []  # nothing generated, nothing routed
    assert not (root / "cast").exists() and not (root / "products").exists() and not (root / "locations").exists()


def test_cast_generate_uses_the_routers_model_and_lane(monkeypatch, tmp_path: Path):
    calls: list = []
    _fake_media(monkeypatch, calls)
    seen = _route(monkeypatch, "K", model="gemini-router-pick")
    res = _cast(tmp_path / "p", generate=True)
    assert seen[0]["stage"] == "image" and res["generated"] is True and res["lane"] == "K"
    assert len(calls) == 4 and {c["model"] for c in calls} == {"gemini-router-pick"}


def test_cast_generate_waits_for_paid_confirmation(monkeypatch, tmp_path: Path):
    calls: list = []
    _fake_media(monkeypatch, calls)
    seen = _route(monkeypatch, "K", confirm=True)
    res = _cast(tmp_path / "p", generate=True)
    assert res["ok"] is False and res["needs_confirmation"] is True and res["usd"] > 0 and calls == []
    assert not (tmp_path / "p" / "cast").exists()
    again = _cast(tmp_path / "p", generate=True, confirmed_paid=True)
    assert seen[-1]["confirmed_paid"] is True and seen[0]["confirmed_paid"] is False
    assert not again.get("needs_confirmation")


def test_cast_generate_on_a_lane_that_is_not_k_writes_prompts_and_spends_nothing(monkeypatch, tmp_path: Path):
    calls: list = []
    _fake_media(monkeypatch, calls)
    _route(monkeypatch, "F", model="flow-image")
    res = _cast(tmp_path / "p", generate=True)
    assert calls == [] and res["generated"] is False and res["lane"] == "F"
    assert (tmp_path / "p" / res["handoff_prompts"]).is_file() and "lane F" in res["next_step"]


# --------------------------------------------------------------------------- 21: commands quote for the user's shell


def test_shell_quote_follows_the_platform(monkeypatch):
    from antigravity_studio import project_view

    path = r"C:\Users\My Name\film"
    monkeypatch.setattr(project_view, "_is_windows", lambda: True)
    assert project_view.shell_quote(path) == '"C:\\Users\\My Name\\film"'
    assert project_view.shell_quote("s01") == "s01"
    monkeypatch.setattr(project_view, "_is_windows", lambda: False)
    assert project_view.shell_quote("/tmp/My Name/film") == "'/tmp/My Name/film'"


def test_review_page_commands_use_windows_quoting_on_windows(monkeypatch, tmp_path: Path):
    from antigravity_studio import project_view
    from antigravity_studio.review_page import studio_review_page

    (tmp_path / "My Film").mkdir()
    root = _report_project(tmp_path / "My Film")
    monkeypatch.setattr(project_view, "_is_windows", lambda: True)
    studio_review_page(project_dir=str(root))
    html = (root / "review/index.html").read_text(encoding="utf-8")
    assert "--project-dir &#x27;" not in html and f'--project-dir "{root}"' in html.replace("&quot;", '"')


# --------------------------------------------------------------------------- 19: library use gives a runnable command


def test_library_use_returns_a_complete_cast_create_command(library_env):  # noqa: F811
    import shlex

    from antigravity_studio.character_library import studio_library_save, studio_library_use
    from antigravity_studio.cli import main

    project, entries, tmp = library_env
    entries["rudra"]["identity_block"] = "RUDRA: tall, grey beard."
    studio_library_save(project_dir=str(project), cid="rudra")
    other = tmp / "other project"
    other.mkdir()
    command = studio_library_use(project_dir=str(other), cid="rudra")["register"]["command"]
    argv = shlex.split(command)
    assert argv[:3] == ["agstudio", "cast", "create"]
    for flag in ("--name", "--identity-block", "--front"):
        assert flag in argv
    assert argv[argv.index("--identity-block") + 1] == "RUDRA: tall, grey beard."
    assert main(argv[1:]) == 0  # copy-paste runs
    assert (other / "faceless.manifest.json").is_file()


# --------------------------------------------------------------------------- 23: voices match google_media


def test_voice_line_sends_the_api_revision_and_honours_the_base_url_env(tts, monkeypatch):  # noqa: F811
    from antigravity_studio import google_media, voices

    project, start = tts
    fake = start()
    monkeypatch.setattr(voices, "BASE_URL", "http://127.0.0.1:9/v1beta")  # nothing listens here
    monkeypatch.setenv(google_media.ENV_BASE_URL, fake.url)
    voices.studio_voice_line(project_dir=str(project), character="maya", text="Hi")
    assert fake.requests[0]["revision"] == google_media.API_REVISION
    monkeypatch.setenv(google_media.ENV_BASE_URL, "http://example.com/v1beta")
    with pytest.raises(StudioError) as err:
        voices.studio_voice_line(project_dir=str(project), character="maya", text="Hi again")
    assert err.value.failure.code == "insecure_base_url"


def test_voice_line_records_a_dialogue_receipt(tts):  # noqa: F811
    from antigravity_studio import voices
    from antigravity_studio.hashing import read_json
    from antigravity_studio.state import artifact_valid_on_disk, load_state

    project, start = tts
    start()
    out = voices.studio_voice_line(project_dir=str(project), character="maya", text="Hi")
    receipts = read_json(project / "state.json")["receipts"]
    (aid, receipt), = receipts.items()
    assert receipt["stage"] == "dialogue" and receipt["sha256"] == out["sha256"] and aid.startswith("voice_maya_en_")
    assert receipt["file_path"] == Path(out["path"]).relative_to(project).as_posix()
    assert out["receipt"] == aid
    assert artifact_valid_on_disk(project, load_state(project), aid, receipt["file_path"])


def test_voice_line_writes_the_wav_atomically(tts, monkeypatch):  # noqa: F811
    import os

    from antigravity_studio import voices

    project, start = tts
    start()

    def boom(src, dst):
        raise OSError("disk went away")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="disk went away"):
        voices.studio_voice_line(project_dir=str(project), character="maya", text="Hi")
    voice_dir = project / "audio" / "voice"
    assert not list(voice_dir.glob("*")) if voice_dir.exists() else True  # no half-written WAV, no temp file left
