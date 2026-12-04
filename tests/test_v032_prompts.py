"""0.3.2: keyframe reference cap counts characters, cast composite, new prompt lint rules, scene breakdown."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from antigravity_studio import (
    faceless,
    keyframe_refs,
    production_common,
    prompt_lint,
    scene_breakdown,
    stage_graph,
    storyboard,
    vault,
)
from antigravity_studio.errors import StudioError
from antigravity_studio.manifest import validate_against_schema
from antigravity_studio.tool_registry import call_tool, load_all, registered_tools
from tests.production_helpers import (
    FakeGoogle,
    anchor_matching_backend,
    install_face,
    install_vault,
    isolate_google,
    make_project,
    save_png,
)

NANO = "gemini-nano-banana-2.1"
PRO = "gemini-3-pro-image"
GOOD = "A calm rooftop at dusk, wind in the washing lines. Avoid: on-screen text, watermarks."


# --------------------------------------------------------------------------- 1. reference cap counts characters


def _refs(char_views: dict[str, dict[str, str]], location: str | None = "loc/dam.png") -> dict[str, Any]:
    order = ("front", "three_quarter", "profile", "outfit")
    return {
        "characters": {c: [v[k] for k in order if k in v] for c, v in char_views.items()},
        "character_views": char_views,
        "products": [], "locations": [location] if location else [], "style": [], "excluded": [],
    }


def _three_views(cid: str) -> dict[str, str]:
    return {"front": f"cast/{cid}_front.png", "three_quarter": f"cast/{cid}_tq.png",
            "profile": f"cast/{cid}_profile.png"}


def test_two_characters_with_three_views_send_two_each_and_lint_agrees() -> None:
    plan = keyframe_refs.plan_keyframe_refs("s01", _refs({"a": _three_views("a"), "b": _three_views("b")}), NANO, False)
    assert plan.characters == {"a": ("cast/a_front.png", "cast/a_tq.png"), "b": ("cast/b_front.png", "cast/b_tq.png")}
    assert plan.composite_rel is None
    counts = plan.counts(chained=False)
    assert counts["characters"] == {"a": 2, "b": 2}
    lint = prompt_lint.lint_prompt(GOOD, model_id=NANO, ref_counts=counts)
    assert lint.ok, lint.errors
    # the old behaviour (all 6 plates) is exactly the error a real 18-shot film hit
    old = {"characters": {"a": 3, "b": 3}, "objects": 1, "styles": 0}
    assert any("6 character refs exceed the cap of 4" in e
               for e in prompt_lint.lint_prompt(GOOD, model_id=NANO, ref_counts=old).errors)
    assert plan.flat() == ["cast/a_front.png", "cast/a_tq.png", "cast/b_front.png", "cast/b_tq.png", "loc/dam.png"]


def test_single_character_keeps_every_plate() -> None:
    views = {**_three_views("a"), "outfit": "cast/a_outfit.png"}
    plan = keyframe_refs.plan_keyframe_refs("s01", _refs({"a": views}), NANO, False)
    assert len(plan.characters["a"]) == 4 and plan.composite_rel is None


def test_view_choice_falls_back_to_what_exists() -> None:
    refs = _refs({"a": {"front": "a_f.png", "profile": "a_p.png"}, "b": {"profile": "b_p.png"}})
    plan = keyframe_refs.plan_keyframe_refs("s01", refs, NANO, False)
    assert plan.characters == {"a": ("a_f.png", "a_p.png"), "b": ("b_p.png",)}


def test_positional_fallback_when_the_vault_gives_no_view_names() -> None:
    refs = {"characters": {"a": ["a1.png", "a2.png", "a3.png"], "b": ["b1.png", "b2.png", "b3.png"]},
            "products": [], "locations": [], "style": []}
    plan = keyframe_refs.plan_keyframe_refs("s01", refs, NANO, False)
    assert plan.characters == {"a": ("a1.png", "a2.png"), "b": ("b1.png", "b2.png")}


def test_style_plates_follow_the_model_and_chain_counts_as_an_object() -> None:
    refs = {**_refs({"a": _three_views("a")}), "style": ["style/look.png"]}
    assert keyframe_refs.plan_keyframe_refs("s", refs, NANO, True).counts(chained=True) == {
        "characters": {"a": 3}, "objects": 2, "styles": 0}
    assert keyframe_refs.plan_keyframe_refs("s", refs, PRO, False).counts(chained=False)["styles"] == 1
    assert "style/look.png" in keyframe_refs.plan_keyframe_refs("s", refs, PRO, False).flat()
    assert "style/look.png" not in keyframe_refs.plan_keyframe_refs("s", refs, NANO, False).flat()


def test_unknown_model_has_no_caps_but_still_limits_each_character_to_two() -> None:
    refs = _refs({c: _three_views(c) for c in "abc"})
    plan = keyframe_refs.plan_keyframe_refs("s", refs, "mystery-model", False)
    assert plan.composite_rel is None and all(len(v) == 2 for v in plan.characters.values())


def test_three_characters_need_a_cast_composite() -> None:
    refs = _refs({c: _three_views(c) for c in ("hero", "villain", "friend")})
    plan = keyframe_refs.plan_keyframe_refs("s07", refs, NANO, False)
    assert plan.foreground == "hero"
    assert plan.characters == {"hero": ("cast/hero_front.png", "cast/hero_tq.png")}
    assert plan.composite_members == ("villain", "friend")
    assert plan.composite_sources == ("cast/villain_front.png", "cast/friend_front.png")
    assert plan.composite_rel == "refs/composites/s07_cast.png"
    assert plan.counts(chained=True)["characters"] == {"hero": 2, "cast_composite": 1}
    assert plan.flat() == ["cast/hero_front.png", "cast/hero_tq.png", "refs/composites/s07_cast.png", "loc/dam.png"]
    assert prompt_lint.lint_prompt(GOOD, model_id=NANO, ref_counts=plan.counts(chained=True)).ok


def test_the_bigger_cap_of_the_pro_model_is_respected() -> None:
    two = _refs({c: _three_views(c) for c in "ab"})
    assert keyframe_refs.plan_keyframe_refs("s", two, PRO, False).composite_rel is None
    three = _refs({c: _three_views(c) for c in "abc"})  # 3 x 2 = 6 > 5
    assert keyframe_refs.plan_keyframe_refs("s", three, PRO, False).composite_rel is not None
    one_view_each = _refs({c: {"front": f"{c}.png"} for c in "abc"})  # 3 <= 4: no composite needed
    assert keyframe_refs.plan_keyframe_refs("s", one_view_each, NANO, False).composite_rel is None


def test_foreground_is_the_first_character_that_has_plates() -> None:
    refs = _refs({c: _three_views(c) for c in ("b", "c", "d")})
    refs["characters"] = {"ghost": [], **refs["characters"]}
    plan = keyframe_refs.plan_keyframe_refs("s", refs, NANO, False)
    assert plan.foreground == "b" and plan.composite_members == ("c", "d")


def test_build_cast_composite_is_deterministic_and_records_the_hash(tmp_path: Path) -> None:
    save_png(tmp_path / "cast/b_front.png", (200, 10, 10), (40, 80))
    save_png(tmp_path / "cast/c_front.png", (10, 200, 10), (60, 60))
    save_png(tmp_path / "cast/a_front.png", (10, 10, 200), (40, 40))
    save_png(tmp_path / "cast/a_tq.png", (10, 10, 100), (40, 40))
    refs = {"characters": {"a": ["cast/a_front.png", "cast/a_tq.png"], "b": ["cast/b_front.png"],
                           "c": ["cast/c_front.png"], "d": ["cast/d_front.png"]},
            "character_views": {"a": {"front": "cast/a_front.png", "three_quarter": "cast/a_tq.png"},
                                "b": {"front": "cast/b_front.png"}, "c": {"front": "cast/c_front.png"},
                                "d": {"front": "cast/d_front.png"}},
            "products": [], "locations": [], "style": []}
    save_png(tmp_path / "cast/d_front.png", (90, 90, 90), (20, 100))
    plan = keyframe_refs.plan_keyframe_refs("s09", refs, "mystery", False)
    assert plan.composite_rel is None  # unknown model has no cap: nothing to compose
    plan = keyframe_refs.plan_keyframe_refs("s09", {**refs, "character_views": {
        **refs["character_views"], "a": _three_views("a")}}, NANO, False)
    assert plan.composite_rel == "refs/composites/s09_cast.png"
    first = keyframe_refs.build_cast_composite(tmp_path, plan)
    out = tmp_path / first["path"]
    assert out.is_file() and first["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    with Image.open(out) as img:
        assert img.height == 60  # shortest plate wins; same height for all
        assert img.width == 30 + 60 + 12  # b 40x80 -> 30x60, c 60x60 -> 60x60, d 20x100 -> 12x60
    again = keyframe_refs.build_cast_composite(tmp_path, plan)
    assert again["sha256"] == first["sha256"] and again["characters"] == ["b", "c", "d"]


def test_composite_with_a_missing_plate_is_a_plain_error(tmp_path: Path) -> None:
    plan = keyframe_refs.plan_keyframe_refs(
        "s1", _refs({c: _three_views(c) for c in "abc"}), NANO, False)
    with pytest.raises(StudioError) as exc:
        keyframe_refs.build_cast_composite(tmp_path, plan)
    assert exc.value.failure.code == "composite_plate_missing"


# --- storyboard end to end (fake Google, fake vault)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[tuple[Path, FakeGoogle, Any]]:
    fake = FakeGoogle(b"").start()
    isolate_google(monkeypatch, tmp_path, fake)
    mod = install_vault(monkeypatch)
    install_face(monkeypatch, anchor_matching_backend())
    root = make_project(tmp_path, shots=1)
    yield root, fake, mod
    fake.stop()


def _many_characters(root: Path, mod: Any, monkeypatch: pytest.MonkeyPatch, names: list[str]) -> None:
    data = json.loads((root / "movie.manifest.json").read_text())
    data["shots"][0]["characters"] = names
    for n in names:
        for v in ("front", "tq", "profile"):
            save_png(root / "cast" / f"{n}_{v}.png", (len(n) * 20, 90, 30), (64, 64))
    (root / "movie.manifest.json").write_text(json.dumps(data))

    def shot_refs(_project: Path, _shot: str) -> dict[str, Any]:
        views = {n: {"front": f"cast/{n}_front.png", "three_quarter": f"cast/{n}_tq.png",
                     "profile": f"cast/{n}_profile.png"} for n in names}
        return {"characters": {n: list(v.values()) for n, v in views.items()}, "character_views": views,
                "products": [], "locations": ["locations/dam.png"], "style": ["style/look.png"]}

    monkeypatch.setattr(mod, "shot_refs", shot_refs)
    monkeypatch.setattr(mod, "identity_block", lambda *_a: "\n".join(f"{n.upper()}: a person." for n in names))
    monkeypatch.setattr(mod, "character", lambda _p, cid: {"id": cid, "name": cid.upper()})


def test_two_characters_three_views_no_longer_fail_the_keyframe_lint(world, monkeypatch) -> None:
    root, fake, mod = world
    _many_characters(root, mod, monkeypatch, ["ann", "bob"])
    result = storyboard.generate_keyframes(root, candidates=1, lane="K")
    assert result["ok"], result
    sent = next(r for r in fake.requests if r["kind"] == "image")["body"]["input"]
    assert [p["type"] for p in sent] == ["image"] * 5 + ["text"]  # 2 + 2 characters and the location


def test_cast_composite_is_built_sent_and_recorded(world, monkeypatch) -> None:
    root, fake, mod = world
    _many_characters(root, mod, monkeypatch, ["ann", "bob", "cat", "dan"])
    result = storyboard.generate_keyframes(root, candidates=1, lane="K")
    assert result["ok"], result
    sent = next(r for r in fake.requests if r["kind"] == "image")["body"]["input"]
    assert [p["type"] for p in sent] == ["image"] * 4 + ["text"]  # ann x2, composite, location
    assert "BOB" in sent[-1]["text"] and "side by side" in sent[-1]["text"]
    composite = root / "refs/composites/s01_cast.png"
    assert composite.is_file()
    state = json.loads((root / production_common.STATE_REL).read_text())["shots"]["s01"]["cast_composite"]
    assert state["sha256"] == hashlib.sha256(composite.read_bytes()).hexdigest()
    assert state["path"] == "refs/composites/s01_cast.png" and state["characters"] == ["bob", "cat", "dan"]


def test_hand_off_lists_the_composite(world, monkeypatch) -> None:
    root, _fake, mod = world
    _many_characters(root, mod, monkeypatch, ["ann", "bob", "cat"])
    result = storyboard.generate_keyframes(root, lane="H")
    assert result["ok"]
    text = (root / "handoff" / "keyframes.md").read_text()
    assert "refs/composites/s01_cast.png" in text


# --------------------------------------------------------------------------- 3. lint rules


def _lint(text: str, **kw: Any) -> prompt_lint.LintResult:
    return prompt_lint.lint_prompt(text, **kw)


def _has(items: tuple[str, ...], word: str) -> bool:
    return any(word in i for i in items)


def test_unreferenced_figure_is_an_error_for_a_single_character_shot() -> None:
    for phrase in ("a silhouette at the window", "a figure in the background", "a crowd cheers", "onlookers stare",
                   "another man waits", "another woman waits", "a stranger passes"):
        res = _lint(f"Rudra walks the dam, {phrase}. Avoid: text.", characters=["rudra"])
        assert not res.ok and _has(res.errors, "unreferenced_figure"), phrase
        assert _has(res.errors, "name a cast member or remove it")


def test_unreferenced_figure_is_a_warning_with_no_or_several_characters() -> None:
    text = "A crowd cheers on the dam. Avoid: text."
    for chars in ([], ["a", "b"]):
        res = _lint(text, characters=chars)
        assert res.ok and _has(res.warnings, "unreferenced_figure"), chars
    assert not _has(_lint(text).warnings, "unreferenced_figure")  # character list unknown: no verdict


def test_unreferenced_figure_ignores_negations_and_the_avoid_line() -> None:
    assert _lint("Rudra walks alone, no crowd. Avoid: text.", characters=["rudra"]).ok
    assert _lint("Rudra walks alone. Avoid: crowds, a silhouette, strangers.", characters=["rudra"]).ok
    assert _lint("Rudra walks alone, without any onlookers. Avoid: text.", characters=["rudra"]).ok


def test_decorative_particles_warn_unless_the_bible_allows_them() -> None:
    for word in ("flowers", "petals", "marigold", "confetti", "glitter", "sparkles", "rose petals"):
        res = _lint(f"Rudra stands in {word} drifting down. Avoid: text.")
        assert res.ok and _has(res.warnings, "decorative_particles"), word
        assert _has(res.warnings, "dust") and _has(res.warnings, "clods of earth")
    allowed = _lint("Marigold petals drift. Avoid: text.", allowed_elements=("marigold", "Petals"))
    assert not _has(allowed.warnings, "decorative_particles")
    partial = _lint("Marigold and confetti. Avoid: text.", allowed_elements=("marigold",))
    assert _has(partial.warnings, "confetti") and not _has(partial.warnings, "marigold")
    assert not _has(_lint("Dust and rain. Avoid: confetti, glitter.").warnings, "decorative_particles")


def test_ip_names_are_errors_even_in_the_avoid_line() -> None:
    for name in ("Marvel", "Thor", "Hulk", "Disney", "Batman", "Spider-Man", "Star Wars", "Pixar", "Avengers"):
        res = _lint(f"A tall man stands. Avoid: anything like {name}.")
        assert not res.ok and _has(res.errors, "ip_name_anywhere"), name
        assert _has(res.errors, "describe the look")
    body = _lint("A Hulk of a man stands. Avoid: text.")
    assert not body.ok and _has(body.errors, "ip_name_anywhere")
    assert _lint("A thorough man stands. Avoid: text.").ok  # word boundaries


def test_speech_mode_rules() -> None:
    spoken = 'He says "Run now". No dialogue. Avoid: text.'
    res = _lint(spoken, speech_mode="none", check_speech=True)
    assert not res.ok and _has(res.errors, "speech_mode")
    assert _lint(spoken, speech_mode="dialogue", check_speech=True).ok
    curly = _lint("He says “Run now”. Avoid: text.", speech_mode="none", check_speech=True)
    assert not curly.ok
    missing = _lint(GOOD, check_speech=True)
    assert missing.ok and _has(missing.warnings, "speech_mode") and _has(missing.warnings, "Set speech_mode")
    quiet = _lint(GOOD, speech_mode="none", check_speech=True)
    assert quiet.ok and _has(quiet.warnings, "No dialogue, no voices, no speech.")
    for phrase in ("No dialogue.", "no speech", "A silent shot.", "no voices"):
        assert not _lint(f"{GOOD} {phrase}", speech_mode="none", check_speech=True).warnings, phrase
    assert not _lint(GOOD, speech_mode="dialogue", check_speech=True).warnings
    assert not _lint(GOOD).warnings  # keyframes are stills: speech is not checked
    bad = _lint(GOOD, speech_mode="whisper", check_speech=True)
    assert not bad.ok and _has(bad.errors, "speech_mode")


def test_quoted_logo_text_is_not_a_spoken_line() -> None:
    text = 'A bottle. Logo text, exactly: "ACME". The sign reads "OPEN". No dialogue. Avoid: text.'
    assert _lint(text, speech_mode="none", check_speech=True).ok


def test_manifest_lint_uses_shot_characters_bible_and_speech_mode() -> None:
    manifest = {
        "asset_vault": {"style_bible": {"allowed_elements": ["petals"]}},
        "shots": [
            {"id": "s1", "prompt": "Rudra alone, a crowd behind him. Avoid: text.", "characters": ["rudra"],
             "speech_mode": "none"},
            {"id": "s2", "prompt": "Petals fall on Rudra. No dialogue. Avoid: text.", "cast_refs": ["rudra"],
             "speech_mode": "none"},
            {"id": "s3", "prompt": "Rudra waits. Avoid: text.", "characters": ["rudra"]},
        ],
    }
    res = prompt_lint.lint_manifest_prompts(manifest)
    assert not res["passed"] and any(i.startswith("s1:") and "unreferenced_figure" in i for i in res["issues"])
    warns = res["metrics"]["warnings"]
    assert not any(w.startswith("s2:") for w in warns)
    assert any(w.startswith("s3:") and "speech_mode" in w for w in warns)
    assert any(w.startswith("s1:") and "No dialogue, no voices, no speech." in w for w in warns)


def test_speech_mode_and_allowed_elements_are_valid_optional_schema_fields(tmp_path: Path) -> None:
    project = tmp_path / "f"
    faceless.init_faceless(project, "T", [{"narration": "One."}], 0)

    def change(m: dict[str, Any]) -> None:
        m["beats"][0]["speech_mode"] = "none"
        m["asset_vault"]["style_bible"]["allowed_elements"] = ["marigold"]

    manifest = vault.update_manifest(project, change)
    assert manifest["beats"][0]["speech_mode"] == "none"
    with pytest.raises(ValueError):
        vault.update_manifest(project, lambda m: m["beats"][0].update(speech_mode="shout"))
    assert validate_against_schema(manifest, "faceless.manifest.schema.json") == []


# --------------------------------------------------------------------------- 4. scene breakdown


def _movie(coverage: dict[str, list[tuple[str, str]]] | None, shot_chars: dict[str, list[str]]) -> dict[str, Any]:
    shots = [{"id": sid, "scene_id": "sc1", "characters": chars, "prompt": "x" * 12}
             for sid, chars in shot_chars.items()]
    scene: dict[str, Any] = {"id": "sc1", "order": 1, "title": "Fight", "summary": "The fight at the dam."}
    if coverage is not None:
        scene["action_beats"] = ["Rudra swings", "Kavya ducks"]
        scene["coverage"] = [{"shot_id": s, "angle": a, "purpose": p} for s, a, p in
                             [(sid, ang, why) for sid, entries in coverage.items() for ang, why in entries]]
    return {"kind": "movie", "scenes": [scene], "shots": shots, "asset_vault": {"characters": []}}


FIGHT = {"s1": ["rudra", "kavya"], "s2": ["rudra"], "s3": ["kavya"], "s4": ["rudra", "kavya"]}
FULL = {"s1": [("wide", "geography")], "s2": [("worms_eye", "power")], "s3": [("close_up_50mm", "reaction")],
        "s4": [("over_the_shoulder", "stakes")]}


def test_analyze_not_started_when_no_scene_has_coverage() -> None:
    report = scene_breakdown.analyze(_movie(None, FIGHT))
    assert report["status"] == "not_started" and report["complete"] is False
    assert report["uncovered_shots"] == ["s1", "s2", "s3", "s4"]
    assert scene_breakdown.analyze({"shots": [{"id": "a"}]})["status"] == "not_started"
    assert scene_breakdown.analyze({})["status"] == "not_started"


def test_analyze_complete_when_every_shot_is_covered_with_enough_angles() -> None:
    report = scene_breakdown.analyze(_movie(FULL, FIGHT))
    assert report["status"] == "complete" and report["complete"] and report["problems"] == []
    scene = report["scenes"][0]
    assert scene["angles"] == ["close_up_50mm", "over_the_shoulder", "wide", "worms_eye"]
    assert scene["characters"] == ["kavya", "rudra"] and scene["shots"] == ["s1", "s2", "s3", "s4"]


def test_analyze_reports_uncovered_shots_and_too_few_angles() -> None:
    partial = {"s1": [("wide", "geography")], "s2": [("wide", "again")], "s3": [("wide", "again")]}
    report = scene_breakdown.analyze(_movie(partial, FIGHT))
    assert report["status"] == "incomplete" and not report["complete"]
    text = " ".join(report["problems"])
    assert "s4" in text and "not covered" in text
    assert "3 different camera angles" in text and "has 1" in text


def test_a_scene_with_one_character_needs_no_three_angles() -> None:
    manifest = _movie({"s2": [("wide", "alone")]}, {"s2": ["rudra"]})
    assert scene_breakdown.analyze(manifest)["complete"] is True


def test_two_fighters_in_one_wide_shot_is_flagged_when_the_scene_has_action() -> None:
    report = scene_breakdown.analyze(_movie(FULL, FIGHT))
    assert report["warnings"] and "s1" in report["warnings"][0] and "wide" in report["warnings"][0]
    quiet = _movie(FULL, FIGHT)
    quiet["scenes"][0]["action_beats"] = []
    assert scene_breakdown.analyze(quiet)["warnings"] == []


def test_unknown_shots_and_unknown_angles_are_problems() -> None:
    manifest = _movie(FULL, FIGHT)
    manifest["scenes"][0]["coverage"].append({"shot_id": "ghost", "angle": "wide"})
    manifest["scenes"][0]["coverage"].append({"shot_id": "s1", "angle": "drone"})
    text = " ".join(scene_breakdown.analyze(manifest)["problems"])
    assert "ghost" in text and "drone" in text


def test_template_placeholders_do_not_count_as_done() -> None:
    manifest = _movie(FULL, FIGHT)
    manifest["scenes"][0]["coverage"][0]["purpose"] = "TODO: say why this shot exists"
    report = scene_breakdown.analyze(manifest)
    assert not report["complete"] and any("template" in p for p in report["problems"])


def test_legacy_detection_needs_existing_keyframes() -> None:
    old = _movie(None, FIGHT)
    assert scene_breakdown.is_legacy(old) is False
    old["shots"][0]["keyframe"] = {"start": "keyframes/s1.png", "status": "approved"}
    assert scene_breakdown.is_legacy(old) is True
    started = _movie(FULL, FIGHT)
    started["shots"][0]["keyframe"] = {"start": "keyframes/s1.png", "status": "approved"}
    assert scene_breakdown.is_legacy(started) is False


def _faceless(tmp_path: Path, n: int = 4) -> Path:
    project = tmp_path / "fl"
    faceless.init_faceless(project, "Fight", [{"narration": f"line {i}"} for i in range(n)], 0)
    return project


def test_write_template_builds_a_skeleton_and_never_overwrites(tmp_path: Path) -> None:
    project = _faceless(tmp_path)
    out = scene_breakdown.write_template(project)
    assert out["written"] == ["scene_01"] and out["kept"] == []
    manifest = vault.load_manifest(project)
    scene = manifest["scenes"][0]
    assert scene["id"] == "scene_01" and [c["shot_id"] for c in scene["coverage"]] == [
        "beat_01", "beat_02", "beat_03", "beat_04"]
    assert all(c["purpose"].startswith("TODO") for c in scene["coverage"])
    assert scene_breakdown.analyze(manifest)["complete"] is False
    vault.update_manifest(project, lambda m: m["scenes"][0].update(summary="My real summary", action_beats=["x"]))
    again = scene_breakdown.write_template(project)
    assert again["written"] == [] and again["kept"] == ["scene_01"]
    assert vault.load_manifest(project)["scenes"][0]["summary"] == "My real summary"


def test_write_template_fills_movie_scenes_that_have_no_coverage(tmp_path: Path) -> None:
    from tests.test_v02_movie import _build_project

    _build_project(tmp_path)
    out = scene_breakdown.write_template(tmp_path)
    assert out["written"] == ["tank_heist"]
    scene = vault.load_manifest(tmp_path)["scenes"][0]
    assert scene["title"] == "The Tank Heist" and {c["shot_id"] for c in scene["coverage"]} == {"shot_06", "shot_07"}


def test_scene_breakdown_tool_is_registered_with_cli_path(tmp_path: Path) -> None:
    load_all()
    spec = next(s for s in registered_tools() if s.name == "studio_scene_breakdown")
    assert spec.cli == ("scene", "breakdown")
    project = _faceless(tmp_path)
    res = call_tool(spec, {"project_dir": str(project)})
    assert res["ok"] and res["status"] == "not_started" and "write_template" in res["next"]
    wrote = call_tool(spec, {"project_dir": str(project), "write_template": True})
    assert wrote["ok"] and wrote["template"]["written"] == ["scene_01"] and wrote["status"] == "incomplete"
    missing = call_tool(spec, {"project_dir": str(tmp_path / "nothing")})
    assert missing["ok"] is False


def _complete_breakdown(project: Path, angles: list[str]) -> None:
    def change(m: dict[str, Any]) -> None:
        m["scenes"] = [{"id": "scene_01", "summary": "The fight", "action_beats": ["a swing"],
                        "coverage": [{"shot_id": b["id"], "angle": angles[i % len(angles)], "purpose": "story"}
                                     for i, b in enumerate(m["beats"])]}]

    vault.update_manifest(project, change)


def test_stage_graph_has_scene_breakdown_before_keyframes() -> None:
    nodes = stage_graph.NODES
    assert nodes.index("scene_breakdown") < nodes.index("keyframes")
    assert "scene_breakdown" in stage_graph.DEPENDS_ON["keyframes"]
    assert stage_graph.requires_approval("director", "scene_breakdown")
    assert stage_graph.requires_approval("producer", "scene_breakdown")
    assert not stage_graph.requires_approval("auto", "scene_breakdown")


def test_stage_next_reports_scene_breakdown_with_a_plain_message(tmp_path: Path) -> None:
    project = _faceless(tmp_path)
    for node in ("story", "beat_sheet", "cast", "bible"):
        stage_graph.set_state(project, node, "approved")
    out = stage_graph.studio_stage_next(project_dir=str(project))
    assert out["actions"][0]["node"] == "scene_breakdown"
    assert "camera coverage" in out["next"] and "before any keyframes" in out["next"] and "person" in out["next"]
    assert all(a["node"] != "keyframes" for a in out["actions"])  # blocked behind the breakdown


def test_stage_scene_breakdown_waits_for_a_person_when_the_work_exists(tmp_path: Path) -> None:
    project = _faceless(tmp_path)
    for node in ("story", "beat_sheet", "cast", "bible"):
        stage_graph.set_state(project, node, "approved")
    _complete_breakdown(project, ["wide", "close_up_50mm", "insert", "pov"])
    assert stage_graph.observe(project)["scene_breakdown"]["state"] == "needs_approval"
    assert "approve 'scene_breakdown'" in stage_graph.next_actions(project)["next"]
    assert stage_graph.approve(project, "scene_breakdown")["state"] == "approved"
    stage_graph.set_mode(project, "auto")
    assert stage_graph.observe(project)["scene_breakdown"]["state"] == "approved"


def test_stage_cannot_be_approved_before_the_breakdown_is_written(tmp_path: Path) -> None:
    project = _faceless(tmp_path)
    for node in ("story", "beat_sheet"):
        stage_graph.set_state(project, node, "approved")
    stage_graph.set_state(project, "scene_breakdown", "needs_approval")
    with pytest.raises(ValueError, match="scene breakdown"):
        stage_graph.approve(project, "scene_breakdown")


def test_old_projects_with_keyframes_are_not_blocked_by_the_new_stage(tmp_path: Path) -> None:
    project = _faceless(tmp_path, n=2)
    for beat in vault.load_manifest(project)["beats"]:
        rel = f"keyframes/{beat['id']}.png"
        save_png(project / rel, (10, 20, 30))
        vault.record_keyframe(project, beat["id"], "start", rel, "approved")
    for node in ("story", "beat_sheet", "cast", "bible"):
        stage_graph.set_state(project, node, "approved")
    nodes = stage_graph.observe(project)
    assert nodes["scene_breakdown"]["state"] == "approved"
    assert nodes["keyframes"]["state"] == "needs_approval"  # the old flow continues as before


def test_storyboard_warns_but_does_not_block_without_a_breakdown(world) -> None:
    root, _fake, _mod = world
    result = storyboard.generate_keyframes(root, candidates=1, lane="K")
    assert result["ok"] is True and result["scene_breakdown_missing"] is True
    assert "scene breakdown" in result["scene_breakdown_warning"].lower()


def test_storyboard_has_no_warning_once_the_breakdown_is_complete(world) -> None:
    root, _fake, _mod = world
    data = json.loads((root / "movie.manifest.json").read_text())
    data["shots"][0]["characters"] = ["rudra"]
    data["scenes"] = [{"id": "sc1", "summary": "Walk", "action_beats": [],
                       "coverage": [{"shot_id": "s01", "angle": "wide", "purpose": "geography"}]}]
    data["shots"] = data["shots"][:1]
    (root / "movie.manifest.json").write_text(json.dumps(data))
    result = storyboard.generate_keyframes(root, candidates=1, lane="K")
    assert result["ok"] and "scene_breakdown_missing" not in result


def test_module_is_importable_without_the_stage_graph() -> None:
    assert "antigravity_studio.scene_breakdown" in sys.modules
    assert scene_breakdown.ANGLES[0] == "wide" and len(scene_breakdown.ANGLES) == 9
