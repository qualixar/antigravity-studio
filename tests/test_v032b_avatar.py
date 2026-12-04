"""0.3.2b: avatar speech. A word budget lint for talking-avatar clips and a stutter / cut-off gate on takes.

Live finding (4 Dec 2026): 35+ words in a 15 s Flow avatar clip makes the native voice rush, stutter, double a
word ("inside, inside") or drop the last sentence.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import faceless, prompt_lint, shots, take_gates, take_speech, vault
from antigravity_studio.manifest import validate_against_schema
from antigravity_studio.prompt_lint_rules import (
    count_words,
    scripted_lines,
    word_budget,
)
from tests.test_v03_production import _approve, clip, world  # noqa: F401  (fixtures)
from tests.test_v032_takes_review import TONE, _ffmpeg, _video

AVOID = " Avoid: on-screen text, watermarks."
LINE_10 = "Welcome back everyone, today we build something small and useful"  # 10 words


def _words(n: int) -> str:
    return " ".join(f"word{i}" for i in range(n))


def _lint(prompt: str, **kw: Any) -> prompt_lint.LintResult:
    return prompt_lint.lint_prompt(prompt, **kw)


# --------------------------------------------------------------------------- 1. word budget


def test_budget_is_14_for_8s_26_for_15s_and_1_75_per_second_in_between() -> None:
    assert word_budget(8) == 14
    assert word_budget(15) == 26
    assert word_budget(10) == 18  # round(17.5)
    assert word_budget(4) == 7
    assert word_budget(30) == 26  # capped
    assert word_budget(None) == 14 and word_budget("x") == 14  # no usable duration: the 8 s default


def test_count_words_handles_punctuation_hyphens_and_hindi() -> None:
    assert count_words('Hello, world! It\'s a well-known "thing".') == 6
    assert count_words("पानी सबका है।") == 3
    assert count_words("  ...  ") == 0


def test_35_words_in_a_15_second_clip_is_an_error_with_the_plain_message() -> None:
    prompt = f'A woman faces the camera and says "{_words(35)}".{AVOID}'
    res = _lint(prompt, avatar=True, duration_sec=15)
    assert not res.ok
    assert ("35 spoken words in a 15-second clip; Flow's voice rushes or stutters above 26. "
            "Cut to 26 words or make the shot longer (15 s fits 26).") in res.errors


def test_26_words_in_15_seconds_and_14_in_8_seconds_pass() -> None:
    assert _lint(f'She says "{_words(26)}".{AVOID}', avatar=True, duration_sec=15).ok
    assert _lint(f'She says "{_words(14)}".{AVOID}', avatar=True, duration_sec=8).ok
    res = _lint(f'She says "{_words(15)}".{AVOID}', avatar=True, duration_sec=8)
    assert not res.ok and "15 spoken words in a 8-second clip" in res.errors[0] and "above 14" in res.errors[0]


def test_every_quoted_line_counts_and_logo_text_does_not() -> None:
    text = f'She says "{_words(10)}" then "{_words(10)}". The sign reads "OPEN NOW PLEASE". Logo text: "ACME".{AVOID}'
    assert _lint(text, avatar=True, duration_sec=15).ok  # 20 words
    assert not _lint(text, avatar=True, duration_sec=8).ok  # 20 > 14
    curly = f"She says “{_words(30)}”.{AVOID}"
    assert not _lint(curly, avatar=True, duration_sec=15).ok


def test_the_avoid_line_is_not_counted() -> None:
    text = f'She says "{_words(5)}". Avoid: "{_words(40)}".'
    assert _lint(text, avatar=True, duration_sec=8).ok


def test_a_dialogue_field_is_counted_when_the_prompt_has_no_quote() -> None:
    res = _lint(f"A woman talks to the camera.{AVOID}", avatar=True, duration_sec=15,
                dialogue_lines=[_words(20), _words(10)])
    assert not res.ok and "30 spoken words in a 15-second clip" in res.errors[0]
    quoted = _lint(f'She says "{_words(5)}".{AVOID}', avatar=True, duration_sec=15, dialogue_lines=[_words(40)])
    assert quoted.ok  # the quoted line wins: the same line is not counted twice


def test_non_avatar_shots_are_not_budgeted() -> None:
    assert _lint(f'She says "{_words(60)}".{AVOID}', duration_sec=8).ok


def test_manifest_lint_detects_avatar_shots_by_speech_mode_flow_assets_and_the_avatar_flag() -> None:
    long = f'She says "{_words(35)}".{AVOID}'
    base = {"duration_sec": 15, "prompt": long, "characters": ["a"]}
    manifest = {"shots": [
        {"id": "dlg", **base, "speech_mode": "dialogue"},
        {"id": "lib", **base, "speech_mode": "none", "flow_assets": ["asset-1"]},
        {"id": "flag", **base, "speech_mode": "none", "avatar": True},
        {"id": "plain", **base, "speech_mode": "none", "avatar": False},
        {"id": "empty_assets", **base, "speech_mode": "none", "flow_assets": []},
    ]}
    issues = prompt_lint.lint_manifest_prompts(manifest)["issues"]
    flagged = {i.split(":")[0] for i in issues if "spoken words" in i}
    assert flagged == {"dlg", "lib", "flag"}


def test_manifest_lint_reads_the_dialogue_and_line_fields_and_the_shot_duration() -> None:
    manifest = {"shots": [
        {"id": "a", "duration_sec": 8, "prompt": f"She talks.{AVOID}", "characters": ["x"],
         "speech_mode": "dialogue", "dialogue": _words(15)},
        {"id": "b", "duration_sec": 8, "prompt": f"She talks.{AVOID}", "characters": ["x"],
         "speech_mode": "dialogue", "line": _words(14)},
    ]}
    issues = prompt_lint.lint_manifest_prompts(manifest)["issues"]
    assert any(i.startswith("a:") and "15 spoken words in a 8-second clip" in i for i in issues)
    assert not any(i.startswith("b:") for i in issues)


def test_scripted_lines_prefer_the_prompt_quote_then_the_fields() -> None:
    assert scripted_lines({"prompt": 'She says "Hello there friend". Avoid: "no".'}) == ["Hello there friend"]
    assert scripted_lines({"prompt": "She talks.", "line": "Hi all"}) == ["Hi all"]
    assert scripted_lines({"prompt": "She talks.", "dialogue_lines": [{"text": "One two"}, {"text": "Three"}]}) == [
        "One two", "Three"]
    assert scripted_lines({"video_prompt": 'He says "Go now".', "prompt": 'He says "Other".'}) == ["Go now"]
    assert scripted_lines({"id": "s"}) == []


def test_avatar_is_an_optional_boolean_in_the_movie_and_faceless_schemas(tmp_path: Path) -> None:
    project = tmp_path / "f"
    faceless.init_faceless(project, "T", [{"narration": "One."}], 0)
    manifest = vault.update_manifest(project, lambda m: m["beats"][0].update(avatar=True))
    assert manifest["beats"][0]["avatar"] is True
    assert validate_against_schema(manifest, "faceless.manifest.schema.json") == []
    with pytest.raises(ValueError):
        vault.update_manifest(project, lambda m: m["beats"][0].update(avatar="yes"))
    for name in ("movie.manifest.schema.json", "faceless.manifest.schema.json"):
        text = (Path(prompt_lint.__file__).parent / "contracts" / name).read_text(encoding="utf-8")
        assert '"avatar": {' in text, name


# --------------------------------------------------------------------------- 2. take gate


SCRIPT = "Welcome to the show today my friends"  # 7 words
SHOT = {"id": "s01", "speech_mode": "dialogue", "prompt": f'She says "{SCRIPT}". Avoid: text.'}


def _timed(text: str, start: float = 0.2, per: float = 0.3) -> list[dict[str, Any]]:
    out = []
    for i, w in enumerate(text.split()):
        out.append({"word": f" {w}", "start": round(start + i * per, 2), "end": round(start + i * per + per * 0.8, 2)})
    return out


def _engine(words: list[dict[str, Any]], name: str = "whisper") -> take_speech.Engine:
    seg = [{"start": words[0]["start"], "end": words[-1]["end"], "text": "".join(w["word"] for w in words),
            "no_speech_prob": 0.01, "words": words}] if words else []
    return take_speech.Engine(name, "module", lambda path: seg)


@pytest.fixture
def take(tmp_path: Path) -> Path:
    project = tmp_path / "p"
    _video(project / "shots/a.mp4", audio=TONE, duration=3.0)
    return project


def _run(project: Path, monkeypatch, words: list[dict[str, Any]], shot: dict[str, Any] | None = None) -> dict[str, Any]:
    monkeypatch.setattr(take_speech, "engines", lambda: [_engine(words)])
    out = take_speech.audit_avatar_speech(project, shot or SHOT, "shots/a.mp4")
    assert out is not None
    return out


def test_a_clean_take_passes(take: Path, monkeypatch) -> None:
    out = _run(take, monkeypatch, _timed(SCRIPT))
    assert out["verdict"] == "PASS" and out["avatar_speech"] == "pass" and out["findings"] == []
    assert out["method"] == "whisper"


def test_case_and_punctuation_are_ignored(take: Path, monkeypatch) -> None:
    words = [{**w, "word": w["word"].upper() + ","} for w in _timed(SCRIPT)]
    assert _run(take, monkeypatch, words)["verdict"] == "PASS"


def test_an_immediate_repeat_fails_and_names_the_word_and_the_time(take: Path, monkeypatch) -> None:
    out = _run(take, monkeypatch, _timed("Welcome to the show today today my friends"))
    assert out["verdict"] == "FAIL" and out["reason"] == "avatar_speech" and out["avatar_speech"] == "fail"
    assert any("today" in f and "repeated" in f and " s" in f for f in out["findings"])


def test_a_repeat_that_is_also_in_the_script_is_deliberate(take: Path, monkeypatch) -> None:
    shot = {**SHOT, "prompt": 'She says "It is very very good today". Avoid: text.'}
    assert _run(take, monkeypatch, _timed("It is very very good today"), shot)["verdict"] == "PASS"
    out = _run(take, monkeypatch, _timed("It is very very good good today"), shot)
    assert out["verdict"] == "FAIL" and any("'good'" in f for f in out["findings"])


def test_a_cut_off_ending_fails_and_says_what_was_cut(take: Path, monkeypatch) -> None:
    out = _run(take, monkeypatch, _timed("Welcome to the show today"))
    assert out["verdict"] == "FAIL"
    assert any("cut off" in f and "my friends" in f for f in out["findings"])


def test_speech_still_running_at_the_clip_end_fails(take: Path, monkeypatch) -> None:
    words = _timed(SCRIPT, start=0.2, per=0.4)  # the last word ends at 2.96 s of a 3 s clip
    words[-1]["end"] = 2.95
    out = _run(take, monkeypatch, words)
    assert out["verdict"] == "FAIL" and any("still running" in f for f in out["findings"])


def test_speech_that_ends_with_a_margin_is_fine(take: Path, monkeypatch) -> None:
    words = _timed(SCRIPT, start=0.2, per=0.3)  # ends about 2.1 s
    assert _run(take, monkeypatch, words)["verdict"] == "PASS"


def test_fewer_than_85_percent_of_the_scripted_words_fails(take: Path, monkeypatch) -> None:
    out = _run(take, monkeypatch, _timed("Welcome the show today my friends"))  # 6 of 7 = 85.7%: ok
    assert out["verdict"] == "PASS"
    out = _run(take, monkeypatch, _timed("Welcome the today my friends"))  # 5 of 7 = 71%
    assert out["verdict"] == "FAIL" and any("missing" in f and "show" in f for f in out["findings"])


def test_words_must_come_in_order(take: Path, monkeypatch) -> None:
    out = _run(take, monkeypatch, _timed("friends my today show the to Welcome"))
    assert out["verdict"] == "FAIL"


def test_a_clip_with_no_recognised_speech_fails(take: Path, monkeypatch) -> None:
    out = _run(take, monkeypatch, [])
    assert out["verdict"] == "FAIL" and any("missing" in f or "cut off" in f for f in out["findings"])


def test_no_recogniser_is_unchecked_and_needs_a_human_listen(take: Path, monkeypatch) -> None:
    monkeypatch.setattr(take_speech, "engines", list)
    out = take_speech.audit_avatar_speech(take, SHOT, "shots/a.mp4")
    assert out is not None
    assert out["avatar_speech"] == "unchecked" and out["verdict"] == "NEEDS_HUMAN"
    assert "listen" in out["action"].lower() and "stutter" in out["action"].lower()


def test_a_broken_recogniser_is_unchecked_not_a_pass(take: Path, monkeypatch) -> None:
    def boom(path: Path) -> list[dict[str, Any]]:
        raise RuntimeError("model download failed")

    monkeypatch.setattr(take_speech, "engines", lambda: [take_speech.Engine("whisper", "module", boom)])
    out = take_speech.audit_avatar_speech(take, SHOT, "shots/a.mp4")
    assert out is not None and out["avatar_speech"] == "unchecked" and out["verdict"] == "NEEDS_HUMAN"
    assert "model download failed" in out["engine_error"]


def test_a_second_recogniser_is_tried_when_the_first_breaks(take: Path, monkeypatch) -> None:
    def boom(path: Path) -> list[dict[str, Any]]:
        raise RuntimeError("nope")

    monkeypatch.setattr(take_speech, "engines", lambda: [
        take_speech.Engine("whisper", "module", boom), _engine(_timed(SCRIPT), "faster-whisper")])
    out = take_speech.audit_avatar_speech(take, SHOT, "shots/a.mp4")
    assert out is not None and out["verdict"] == "PASS" and out["method"] == "faster-whisper"


def test_segment_text_is_used_when_the_engine_gives_no_word_times(take: Path, monkeypatch) -> None:
    seg = [{"start": 0.2, "end": 2.0, "text": f" {SCRIPT}", "no_speech_prob": 0.0}]
    monkeypatch.setattr(take_speech, "engines", lambda: [take_speech.Engine("whisper", "module", lambda p: seg)])
    out = take_speech.audit_avatar_speech(take, SHOT, "shots/a.mp4")
    assert out is not None and out["verdict"] == "PASS"


def test_segments_with_a_high_no_speech_probability_are_ignored(take: Path, monkeypatch) -> None:
    seg = [{"start": 0.2, "end": 2.0, "text": SCRIPT, "no_speech_prob": 0.01, "words": _timed(SCRIPT)},
           {"start": 2.2, "end": 2.5, "text": "Thank you", "no_speech_prob": 0.99,
            "words": _timed("Thank you", start=2.2)}]
    monkeypatch.setattr(take_speech, "engines", lambda: [take_speech.Engine("whisper", "module", lambda p: seg)])
    out = take_speech.audit_avatar_speech(take, SHOT, "shots/a.mp4")
    assert out is not None and out["verdict"] == "PASS"


def test_no_script_still_catches_a_stutter_but_cannot_pass_a_clean_take(take: Path, monkeypatch) -> None:
    shot = {"id": "s01", "speech_mode": "dialogue", "prompt": "A woman talks. Avoid: text."}
    out = _run(take, monkeypatch, _timed("hello hello there"), shot)
    assert out["verdict"] == "FAIL"
    clean = _run(take, monkeypatch, _timed("hello there"), shot)
    assert clean["verdict"] == "NEEDS_HUMAN" and clean["avatar_speech"] == "unchecked"
    assert "script" in clean["action"].lower()


def test_a_clip_without_audio_fails(tmp_path: Path, monkeypatch) -> None:
    _video(tmp_path / "p/shots/a.mp4", audio=None, duration=2.0)
    monkeypatch.setattr(take_speech, "engines", lambda: [_engine(_timed(SCRIPT))])
    out = take_speech.audit_avatar_speech(tmp_path / "p", SHOT, "shots/a.mp4")
    assert out is not None and out["verdict"] == "FAIL" and any("no audio" in f for f in out["findings"])


def test_non_avatar_shots_are_not_checked(take: Path, monkeypatch) -> None:
    monkeypatch.setattr(take_speech, "engines", lambda: pytest.fail("not an avatar shot"))
    assert take_speech.audit_avatar_speech(take, {"id": "s01", "speech_mode": "none"}, "shots/a.mp4") is None
    assert take_speech.audit_avatar_speech(take, {"id": "s01"}, "shots/a.mp4") is None


def test_flow_assets_and_the_avatar_flag_make_a_shot_an_avatar_shot(take: Path, monkeypatch) -> None:
    for extra in ({"flow_assets": ["x"]}, {"avatar": True}):
        shot = {"id": "s01", "speech_mode": "none", "prompt": f'She says "{SCRIPT}". Avoid: text.', **extra}
        out = _run(take, monkeypatch, _timed("Welcome to the show today today my friends"), shot)
        assert out["verdict"] == "FAIL", extra


def test_the_existing_speech_audit_still_skips_dialogue_shots(tmp_path: Path) -> None:
    audit = take_speech.audit_take(tmp_path / "p", {"id": "s01", "speech_mode": "dialogue"}, "a.mp4")
    assert audit == {"audited": False, "speech_detected": False, "reason": "speech_mode is dialogue"}


# --------------------------------------------------------------------------- 3. wiring into the take result


def test_with_gate_turns_the_take_verdict_into_fail_or_needs_human() -> None:
    base = {"verdict": "PASS", "gates": {"a": {"verdict": "PASS"}}, "evidence_grid": None}
    failed = take_gates.with_gate(base, "avatar_speech", {"verdict": "FAIL"})
    assert failed["verdict"] == "FAIL" and failed["gates"]["avatar_speech"] == {"verdict": "FAIL"}
    held = take_gates.with_gate(base, "avatar_speech", {"verdict": "NEEDS_HUMAN"})
    assert held["verdict"] == "NEEDS_HUMAN"
    assert take_gates.with_gate(base, "avatar_speech", {"verdict": "PASS"})["verdict"] == "PASS"
    assert base["verdict"] == "PASS" and "avatar_speech" not in base["gates"]  # the input is not mutated


def _dialogue_shot(root: Path, prompt: str) -> None:
    path = root / "movie.manifest.json"  # the fixture project is not a full movie manifest: edit the file directly
    data = json.loads(path.read_text())
    data["shots"][0].update(speech_mode="dialogue", video_prompt=prompt)
    path.write_text(json.dumps(data))


def _register(world, clip, monkeypatch, words: list[dict[str, Any]]) -> dict[str, Any]:  # noqa: F811
    root, _ = world
    monkeypatch.setattr(take_speech, "engines", lambda: [_engine(words)])
    _approve(root, clip)
    _dialogue_shot(root, f'She says "{SCRIPT}". Avoid: text.')
    (root / "shots").mkdir(exist_ok=True)
    _ffmpeg("-i", str(clip), "-c:v", "copy", "-af", "volume=24dB", "-c:a", "aac", str(root / "shots/s01_t1.mp4"))
    return shots.register_take(root, "s01", "shots/s01_t1.mp4", lane="F")


def test_registering_a_stuttering_avatar_take_fails_it_and_records_the_findings(world, clip, monkeypatch) -> None:  # noqa: F811
    out = _register(world, clip, monkeypatch, _timed("Welcome to the show today today my friends", per=0.2))
    assert out["verdict"] == "FAIL" and out["chosen"] is False
    gate = out["gates"]["avatar_speech"]
    assert gate["reason"] == "avatar_speech" and any("today" in f for f in gate["findings"])
    saved = json.loads((world[0] / "movie.manifest.json").read_text())["shots"][0]["takes"][0]
    assert saved["gates"]["avatar_speech"]["verdict"] == "FAIL" and saved["gates"]["verdict"] == "FAIL"


def test_registering_without_a_recogniser_needs_a_human(world, clip, monkeypatch) -> None:  # noqa: F811
    root, _ = world
    monkeypatch.setattr(take_speech, "engines", list)
    _approve(root, clip)
    _dialogue_shot(root, f'She says "{SCRIPT}". Avoid: text.')
    (root / "shots").mkdir(exist_ok=True)
    _ffmpeg("-i", str(clip), "-c", "copy", str(root / "shots/s01_t1.mp4"))
    out = shots.register_take(root, "s01", "shots/s01_t1.mp4", lane="F")
    assert out["verdict"] == "NEEDS_HUMAN" and out["chosen"] is False
    assert out["gates"]["avatar_speech"]["avatar_speech"] == "unchecked"


def test_a_non_avatar_take_has_no_avatar_gate(world, clip, monkeypatch) -> None:  # noqa: F811
    root, _ = world
    monkeypatch.setattr(take_speech, "engines", list)
    _approve(root, clip)
    (root / "shots").mkdir(exist_ok=True)
    _ffmpeg("-i", str(clip), "-c", "copy", str(root / "shots/s01_t1.mp4"))
    out = shots.register_take(root, "s01", "shots/s01_t1.mp4", lane="F")
    assert "avatar_speech" not in out["gates"]


def test_lane_k_refuses_an_over_budget_avatar_shot_before_spending() -> None:
    from antigravity_studio import shots
    from antigravity_studio.errors import StudioError

    words = " ".join(["word"] * 30)
    shot = {"id": "s1", "speech_mode": "dialogue", "duration_sec": 8}
    prompt = f'A man at a desk says "{words}" to camera. Avoid: text.'
    with pytest.raises(StudioError) as err:
        shots._lint_video({}, shot, prompt, "unknown-model", {})
    assert "Flow's voice rushes" in str(err.value.failure.detail) or "30 spoken words" in str(err.value.failure.detail)


def test_flow_refuses_an_over_budget_avatar_prompt_before_opening_chrome(tmp_path, monkeypatch) -> None:
    """--flow-assets "Me Avatar" marks a talking clip; 30 words in 8 s must stop before the browser opens."""
    from antigravity_studio.browser import tools as btools
    from antigravity_studio.errors import StudioError

    words = " ".join(["word"] * 30)
    text = f'A man at a desk says "{words}" to camera. Avoid: text.'
    monkeypatch.setattr(btools, "_shot_prompt", lambda root, sid: (text, {"id": sid, "duration_sec": 8}))
    monkeypatch.setattr(btools.vault, "load_manifest", lambda root: {})
    with pytest.raises(StudioError) as err:
        btools._preflight(tmp_path, "s1", auto_submit=False, aspect="9:16", reference_mode="ingredients",
                          selectors={}, duration_sec=8, avatar=True)
    assert "30 spoken words" in err.value.failure.message
