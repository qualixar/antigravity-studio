"""WS4 Gate 1B: deterministic prompt linter."""

from __future__ import annotations

import dataclasses

from antigravity_studio.movie_template import _shots
from antigravity_studio.prompt_lint import LintResult, lint_manifest_prompts, lint_prompt

GOOD = "A calm rooftop at dusk, he speaks: \"Hello.\" Audio: wind. Avoid: on-screen text, watermarks."


def test_clean_prompt_passes() -> None:
    res = lint_prompt(GOOD)
    assert res.ok and res.errors == () and isinstance(res, LintResult)
    assert dataclasses.is_dataclass(res)


def test_missing_avoid_is_error_case_insensitive() -> None:
    assert not lint_prompt("A calm rooftop at dusk.").ok
    assert lint_prompt("A rooftop. AVOID : text").ok
    assert any("Avoid" in e for e in lint_prompt("nothing here").errors)


def test_forbidden_terms_word_match_case_insensitive() -> None:
    res = lint_prompt(GOOD + " Looks like Tom Hanks.", forbidden_terms=("tom hanks",))
    assert not res.ok and any("tom hanks" in e.lower() for e in res.errors)
    # word boundary: 'Ann' must not match inside 'Anna' or 'plan'
    assert lint_prompt(GOOD + " Anna plans.", forbidden_terms=("Ann",)).ok
    assert lint_prompt(GOOD, forbidden_terms=("", "  ")).ok


def test_avatar_rules_only_on_avatar() -> None:
    text = GOOD + " Shot on a Sony FX3 with a tripod in a newsroom, breaking news, 50mm lens, DSLR, gimbal camera."
    avatar = lint_prompt(text, shot_kind="avatar")
    for word in ("newsroom", "breaking news", "camera", "tripod", "sony fx3", "50mm lens", "dslr", "gimbal"):
        assert any(word in e.lower() for e in avatar.errors), word
    assert lint_prompt(text, shot_kind="generic").ok


def test_self_contained_phrases() -> None:
    for phrase in ("same as before", "Same As Before", "as before", "like the previous shot"):
        res = lint_prompt(GOOD + f" Keep it {phrase}.")
        assert not res.ok, phrase
    assert lint_prompt(GOOD + " A beforehand note.").ok


def test_ref_overflow_via_model_caps() -> None:
    refs = {"characters": {"a": 4}, "objects": 0, "styles": 0}
    res = lint_prompt(GOOD, model_id="gemini-omni-1.2-flash", ref_counts=refs)
    assert not res.ok and any("character 'a'" in e for e in res.errors)
    ok = lint_prompt(GOOD, model_id="gemini-omni-1.2-flash", ref_counts={"characters": {"a": 2}})
    assert ok.ok
    # unknown model is an error, not a crash
    bad = lint_prompt(GOOD, model_id="mystery", ref_counts={"characters": {"a": 1}})
    assert not bad.ok and any("Unknown model" in e for e in bad.errors)
    # ref_counts without model is a warning only
    warn = lint_prompt(GOOD, ref_counts={"characters": {"a": 1}})
    assert warn.ok and warn.warnings


def test_unknown_shot_kind_is_error() -> None:
    assert not lint_prompt(GOOD, shot_kind="weird").ok


def test_manifest_walk_shape_matches_gate_dicts() -> None:
    manifest = {
        "forbidden_terms": ["Brad Pitt"],
        "shots": [
            {"id": "s1", "prompt": GOOD},
            {"id": "s2", "shot_prompt": "Brad Pitt walks. as before", "shot_kind": "avatar"},
            {"id": "s3"},
        ],
    }
    res = lint_manifest_prompts(manifest)
    assert res["gate_id"] == "gate_1b_prompt_lint" and res["passed"] is False
    assert {"name", "summary", "metrics", "issues"} <= set(res)
    assert res["metrics"]["shots_checked"] == 2 and res["metrics"]["shots_failed"] == 2
    assert any(i.startswith("s2:") for i in res["issues"])
    assert any(i.startswith("s3:") and "no prompt" in i for i in res["issues"])


def test_manifest_clean_and_malformed() -> None:
    ok = lint_manifest_prompts({"shots": [{"id": "s1", "prompt": GOOD}]})
    assert ok["passed"] is True and ok["issues"] == []
    assert lint_manifest_prompts({})["passed"] is False
    assert lint_manifest_prompts({"shots": "x"})["passed"] is False
    assert lint_manifest_prompts({"shots": ["x"]})["passed"] is False


def test_manifest_ref_check_uses_cast_refs_when_model_known() -> None:
    shots = [{"id": "s1", "prompt": GOOD, "model": "gemini-omni-1.2-flash", "cast_refs": ["a", "b", "c"]}]
    res = lint_manifest_prompts({"shots": shots})
    assert res["passed"] is False and any("distinct" in i for i in res["issues"])


def test_builtin_movie_template_prompts_pass() -> None:
    res = lint_manifest_prompts({"shots": _shots()})
    assert res["passed"] is True, res["issues"]
