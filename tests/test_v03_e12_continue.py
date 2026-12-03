"""E11 progress events, E12 quota-aware continue, E13 `agstudio demo`. No network, no real Google key."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import (
    keystore,
    nightly,
    progress,
    quota,
    shots,
    stage_graph,
    storyboard,
)
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.tool_registry import call_tool, registered_tools
from tests.access_helpers import FAKE_KEY
from tests.e11_helpers import OMNI, Clock
from tests.test_v03_faceless_cuts import _faceless

# --------------------------------------------------------------------------- continue


def _write_movie(root: Path, shots_spec: list[dict[str, Any]], *, approved: bool = True,
                 video_model: str | None = None) -> Path:
    rows = []
    for n, spec in enumerate(shots_spec, start=1):
        rows.append({
            "id": f"s{n:02d}", "order": n, "duration_sec": 6.0, "characters": ["rudra"], "products": [],
            "location": None, "prompt": f"Shot {n}.", "chain_from_shot": None,
            "keyframe": {"start": spec.get("start"), "end": None, "status": spec.get("kf", "todo"), "candidates": []},
            "takes": spec.get("takes", []),
        })
    manifest: dict[str, Any] = {
        "schema_version": "2.0.0", "kind": "movie", "title": "T", "shots": rows,
        "asset_vault": {"style_bible": {"approved": approved}, "characters": [
            {"id": "rudra", "name": "R", "identity_block": "R", "approved": approved}]},
    }
    if video_model:
        manifest["video_model"] = video_model
    root.mkdir(parents=True, exist_ok=True)
    (root / "movie.manifest.json").write_text(json.dumps(manifest))
    return root


def _patch_shot(root: Path, sid: str, **changes: Any) -> None:
    data = json.loads((root / "movie.manifest.json").read_text())
    for shot in data["shots"]:
        if shot["id"] == sid:
            for key, value in changes.items():
                if key == "keyframe":
                    shot["keyframe"] = {**shot["keyframe"], **value}
                else:
                    shot[key] = value
    (root / "movie.manifest.json").write_text(json.dumps(data))


def _quota_error(code: str = "daily_quota_reached", cls: ErrorClass = ErrorClass.QUOTA) -> StudioError:
    return StudioError(StudioFailure(cls, code, "The daily limit is used up.", "Come back tomorrow."))


class Stubs:
    """Stand-ins for the paid production functions; they edit the manifest like the real ones do."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.keyframe_calls: list[list[str]] = []
        self.video_calls: list[str] = []
        self.keyframe_hook: Callable[[str], dict[str, Any] | None] = lambda sid: None
        self.video_hook: Callable[[str], dict[str, Any] | None] = lambda sid: None
        monkeypatch.setattr(storyboard, "generate_keyframes", self._keyframes)
        monkeypatch.setattr(shots, "generate_shot", self._video)

    def _keyframes(self, project_dir: Any, shot_ids: list[str], candidates: int, lane: str) -> dict[str, Any]:
        assert (candidates, lane) == (nightly.KEYFRAME_CANDIDATES, "K")
        self.keyframe_calls.append(list(shot_ids))
        out: list[dict[str, Any]] = []
        for sid in shot_ids:
            special = self.keyframe_hook(sid)
            if special is not None:
                out.append({"shot_id": sid, **special})
                if not special.get("ok"):
                    break
                continue
            _patch_shot(self.root, sid, keyframe={"start": f"keyframes/{sid}.png", "status": "candidate"})
            out.append({"ok": True, "shot_id": sid, "status": "candidate", "gate": "PASS", "usd": 0.07})
        return {"ok": all(r["ok"] for r in out), "shots": out}

    def _video(self, project_dir: Any, shot_id: str, lane: str, draft: bool) -> dict[str, Any]:
        assert (lane, draft) == ("K", True)
        self.video_calls.append(shot_id)
        special = self.video_hook(shot_id)
        if special is not None:
            return special
        take = {"id": "t1", "path": f"shots/{shot_id}_t1.mp4", "chosen": True, "gates": {"verdict": "PASS"}}
        _patch_shot(self.root, shot_id, takes=[take])
        return {"ok": True, "lane": "K", "verdict": "PASS", "usd": 0.5}


@pytest.fixture
def key_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keystore, "resolve_key", lambda: keystore.KeySource(FAKE_KEY, "env:GOOGLE_API_KEY", "AIza...WXYZ"))


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(nightly, "_sleep", slept.append)
    return slept


def _run(root: Path, **kwargs: Any) -> dict[str, Any]:
    return nightly.studio_continue(project_dir=str(root), **kwargs)


def test_dry_run_lists_the_plan_and_changes_nothing(tmp_path: Path, data_dir: Path, key_present: None,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}, {}, {"start": "k.png", "kf": "approved"}, {"start": "k.png", "kf": "candidate"}])
    stubs = Stubs(root, monkeypatch)
    out = _run(root, max_steps=2, dry_run=True)
    assert out["status"] == "dry_run" and out["ok"]
    assert out["would_run"] == [{"step": "keyframe", "shot_id": "s01"}, {"step": "keyframe", "shot_id": "s02"}]
    assert out["needs_human"] == [{"shot_id": "s04", "why": "its keyframe needs Gate 2A and your approval (storyboard approve)"}]
    assert out["quota_remaining"] == {"gemini-nano-banana-2.1": 250, "gemini-omni-1.2-flash": 40}
    assert stubs.keyframe_calls == [] and stubs.video_calls == []


def test_keyframes_are_made_for_every_shot_then_a_person_must_approve(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}, {}, {}])
    stubs = Stubs(root, monkeypatch)
    out = _run(root)
    assert stubs.keyframe_calls == [["s01", "s02", "s03"]] and stubs.video_calls == []
    assert [d["shot_id"] for d in out["done"]] == ["s01", "s02", "s03"] and out["done"][0]["step"] == "keyframe"
    assert out["status"] == "needs_human" and len(out["needs_human"]) == 3
    assert "storyboard approve" in out["needs_human"][0]["why"] and "next" in out


def test_approved_shots_are_animated_one_at_a_time_until_complete(
        tmp_path: Path, data_dir: Path, key_present: None, no_sleep: list[float],
        monkeypatch: pytest.MonkeyPatch) -> None:
    approved = {"start": "k.png", "kf": "approved"}
    root = _write_movie(tmp_path / "p", [approved, approved, {"start": "k.png", "kf": "approved", "takes": [
        {"id": "t1", "chosen": True}]}])
    stubs = Stubs(root, monkeypatch)
    out = _run(root)
    assert stubs.video_calls == ["s01", "s02"] and stubs.keyframe_calls == []
    assert out["status"] == "complete" and [d["step"] for d in out["done"]] == ["video", "video"]
    assert _run(root)["status"] == "complete" and _run(root)["done"] == []  # nothing left on a second run


def test_max_steps_caps_the_work_and_says_how_much_is_left(
        tmp_path: Path, data_dir: Path, key_present: None, no_sleep: list[float],
        monkeypatch: pytest.MonkeyPatch) -> None:
    approved = {"start": "k.png", "kf": "approved"}
    root = _write_movie(tmp_path / "p", [approved, approved, approved])
    Stubs(root, monkeypatch)
    out = _run(root, max_steps=2)
    assert out["status"] == "max_steps" and out["remaining"] == 1 and len(out["done"]) == 2
    assert _run(root, max_steps=2)["status"] == "complete"


def test_max_steps_limits_the_keyframe_batch_and_leaves_videos_for_later(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}, {}, {}, {"start": "k.png", "kf": "approved"}])
    stubs = Stubs(root, monkeypatch)
    out = _run(root, max_steps=2)
    assert stubs.keyframe_calls == [["s01", "s02"]] and stubs.video_calls == []
    assert out["status"] == "max_steps" and out["remaining"] == 2


def test_daily_quota_in_the_keyframes_stops_cleanly_with_a_resume_time(
        tmp_path: Path, data_dir: Path, key_present: None, clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}, {}, {}])
    stubs = Stubs(root, monkeypatch)
    stubs.keyframe_hook = lambda sid: (
        {"ok": False, "error_class": "QUOTA", "code": "daily_quota_reached", "message": "Limit used up.",
         "action": "Come back after the reset."} if sid == "s02" else None)
    out = _run(root)
    assert out["ok"] and out["status"] == "quota_wait"
    assert [d["shot_id"] for d in out["done"]] == ["s01"]
    assert out["resume_after"] == quota.resume_after() == "2026-12-04T08:00:00Z"
    assert "agstudio continue --project-dir" in out["schedule_hint"] and str(root) in out["schedule_hint"]
    assert stubs.video_calls == []  # it stopped; nothing else was started


def test_daily_quota_in_a_video_stops_cleanly_and_google_style_code_counts_too(
        tmp_path: Path, data_dir: Path, key_present: None, clock: Clock, no_sleep: list[float],
        monkeypatch: pytest.MonkeyPatch) -> None:
    approved = {"start": "k.png", "kf": "approved"}
    root = _write_movie(tmp_path / "p", [approved, approved, approved])
    stubs = Stubs(root, monkeypatch)
    errors = iter([None, _quota_error("quota_daily")])

    def hook(sid: str) -> dict[str, Any] | None:
        err = next(errors)
        if err is not None:
            raise err
        return None

    stubs.video_hook = hook
    out = _run(root)
    assert out["status"] == "quota_wait" and [d["shot_id"] for d in out["done"]] == ["s01"]
    assert stubs.video_calls == ["s01", "s02"]  # s03 never started


def test_a_spend_cap_is_a_human_decision_not_a_wait(
        tmp_path: Path, data_dir: Path, key_present: None, no_sleep: list[float],
        monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{"start": "k.png", "kf": "approved"}])
    stubs = Stubs(root, monkeypatch)

    def hook(_sid: str) -> dict[str, Any] | None:
        raise StudioError(StudioFailure(ErrorClass.QUOTA, "spend_cap", "Over the limit.", "Raise the limit."))

    stubs.video_hook = hook
    out = _run(root)
    assert out["status"] == "needs_human" and out["needs_human"][0]["action"] == "Raise the limit."
    assert "resume_after" not in out


@pytest.mark.parametrize(("result", "fragment"), [
    ({"ok": False, "needs_confirmation": True, "reason": "Falling back costs money."}, "costs money"),
    ({"ok": False}, "confirm"),
    ({"ok": True, "status": "waiting_for_intake"}, "by hand"),
])
def test_a_video_step_that_needs_a_person_stops_the_run(
        result: dict[str, Any], fragment: str, tmp_path: Path, data_dir: Path, key_present: None,
        no_sleep: list[float], monkeypatch: pytest.MonkeyPatch) -> None:
    approved = {"start": "k.png", "kf": "approved"}
    root = _write_movie(tmp_path / "p", [approved, approved])
    stubs = Stubs(root, monkeypatch)
    stubs.video_hook = lambda sid: result
    out = _run(root)
    assert out["status"] == "needs_human" and fragment in out["message"]
    assert stubs.video_calls == ["s01"]


def test_a_keyframe_step_that_needs_a_person_stops_the_run(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}, {}])
    stubs = Stubs(root, monkeypatch)
    stubs.keyframe_hook = lambda sid: {"ok": True, "status": "waiting_for_intake"}
    out = _run(root)
    assert out["status"] == "needs_human" and "by hand" in out["message"]


def test_a_blocked_prompt_is_reported_in_plain_words(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}])
    Stubs(root, monkeypatch).keyframe_hook = lambda sid: {
        "ok": False, "error_class": "POLICY", "code": "policy_blocked", "message": "Blocked by safety.",
        "action": "Rewrite the prompt."}
    out = _run(root)
    assert out["status"] == "needs_human" and out["message"] == "Blocked by safety."
    assert out["needs_human"][0] == {"shot_id": "s01", "why": "Blocked by safety.", "action": "Rewrite the prompt."}


def test_an_error_raised_before_any_spend_is_reported_not_thrown(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}, {}])

    def lint_failure(*_a: Any, **_k: Any) -> None:
        raise StudioError(StudioFailure(ErrorClass.FIX_INPUT, "prompt_lint_failed", "Prompt failed checks.", "Fix it."))

    monkeypatch.setattr(storyboard, "generate_keyframes", lint_failure)
    out = _run(root)
    assert out["status"] == "needs_human" and out["needs_human"][0]["shot_id"] == "s01"


def test_the_cast_and_style_bible_must_be_approved_first(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}, {}], approved=False)
    stubs = Stubs(root, monkeypatch)
    out = _run(root)
    assert out["status"] == "needs_human" and stubs.keyframe_calls == []
    assert out["needs_human"][0]["why"] == "the cast and the style bible are not approved yet"


def test_a_project_with_no_characters_waits_for_the_cast(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}])
    data = json.loads((root / "movie.manifest.json").read_text())
    data["asset_vault"]["characters"] = []
    (root / "movie.manifest.json").write_text(json.dumps(data))
    assert _run(root, dry_run=True)["would_run"] == []


def test_the_stage_graph_opens_the_storyboard_gate(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}], approved=False)
    stubs = Stubs(root, monkeypatch)

    def set_graph(**states: str) -> None:
        data = json.loads((root / "movie.manifest.json").read_text())
        data["stage_graph"] = {n: {"state": s, "updated_at": "2026-12-03T00:00:00Z"} for n, s in states.items()}
        (root / "movie.manifest.json").write_text(json.dumps(data))

    set_graph(cast="approved")
    assert _run(root)["status"] == "needs_human" and stubs.keyframe_calls == []  # graph in use, bible not approved
    set_graph(cast="approved", bible="approved")
    assert stage_graph.load_graph(root)["nodes"]["bible"]["state"] == "approved"
    out = _run(root)
    assert stubs.keyframe_calls == [["s01"]] and out["done"][0]["shot_id"] == "s01"


def test_no_google_key_means_a_plain_instruction_and_no_attempt(
        tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}])
    stubs = Stubs(root, monkeypatch)
    monkeypatch.setattr(keystore, "resolve_key", lambda: None)
    out = _run(root)
    assert out["status"] == "needs_human" and out["needs_human"][0]["action"] == "Run: agstudio connect google"
    assert stubs.keyframe_calls == []


def test_hand_off_and_failed_take_shots_wait_for_a_person(
        tmp_path: Path, data_dir: Path, key_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from antigravity_studio.production_common import update_shot_state

    approved = {"start": "k.png", "kf": "approved"}
    root = _write_movie(tmp_path / "p", [{}, approved, approved, {"start": "k.png", "kf": "approved", "takes": [
        {"id": "t1", "chosen": False, "gates": {"verdict": "FAIL"}}]}])
    update_shot_state(root, "s01", keyframe_status="waiting_for_intake")
    update_shot_state(root, "s03", video_status="needs_human")
    stubs = Stubs(root, monkeypatch)
    out = _run(root, dry_run=True)
    reasons = {h["shot_id"]: h["why"] for h in out["needs_human"]}
    assert "hand-off" in reasons["s01"] and "hand-off or a person" in reasons["s03"] and "choose one" in reasons["s04"]
    assert out["would_run"] == [{"step": "video", "shot_id": "s02"}]
    assert stubs.video_calls == []


def test_video_calls_keep_to_the_models_per_minute_limit(
        tmp_path: Path, data_dir: Path, key_present: None, no_sleep: list[float],
        monkeypatch: pytest.MonkeyPatch) -> None:
    approved = {"start": "k.png", "kf": "approved"}
    root = _write_movie(tmp_path / "p", [approved, approved, approved], video_model=OMNI)
    Stubs(root, monkeypatch)
    ticks = iter([100.0, 101.0, 101.0, 120.0, 120.0])  # start 1, pace 2, start 2, pace 3, start 3
    monkeypatch.setattr(nightly, "_clock", lambda: next(ticks))
    _run(root)
    # 8 requests a minute = 7.5 s apart: the second waits the 6.5 s still owed, the third is already late enough
    assert no_sleep == [pytest.approx(6.5)]


def test_models_without_a_per_minute_limit_are_not_paced(
        tmp_path: Path, data_dir: Path, key_present: None, no_sleep: list[float],
        monkeypatch: pytest.MonkeyPatch) -> None:
    approved = {"start": "k.png", "kf": "approved"}
    root = _write_movie(tmp_path / "p", [approved, approved], video_model="some-other-video-model")
    Stubs(root, monkeypatch)
    _run(root)
    assert no_sleep == []
    nightly._pace(OMNI, None)  # the first call of a run never waits
    assert no_sleep == []


def test_faceless_and_missing_projects_and_bad_arguments(tmp_path: Path, data_dir: Path, key_present: None) -> None:
    faceless_project = _faceless(tmp_path, n=2)
    out = _run(faceless_project)
    assert out["status"] == "needs_human" and "beat by beat" in out["message"]
    with pytest.raises(StudioError) as exc:
        _run(tmp_path / "empty")
    assert exc.value.failure.code == "no_manifest"
    for bad in (0, nightly.MAX_STEPS_LIMIT + 1):
        with pytest.raises(StudioError) as exc:
            _run(faceless_project, max_steps=bad)
        assert exc.value.failure.code == "bad_max_steps"


def test_continue_reports_its_own_progress(tmp_path: Path, data_dir: Path, key_present: None,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_movie(tmp_path / "p", [{}])
    Stubs(root, monkeypatch)
    _run(root)
    last = progress.latest(root)["continue"]
    assert last["done"] is True and last["message"] == "1 step(s) done"


@pytest.mark.parametrize(("platform", "needle"), [
    ("darwin", "launchd job"), ("win32", "schtasks /Create /SC DAILY"), ("linux", "cron line")])
def test_schedule_hint_is_one_line_for_each_system(platform: str, needle: str, tmp_path: Path) -> None:
    hint = nightly.schedule_hint(tmp_path / "my film", "2026-12-04T08:00:00Z", platform)
    local = (datetime(2026, 12, 4, 8, 5, tzinfo=UTC)).astimezone()
    assert "\n" not in hint and needle in hint and "'" in hint  # the path with a space is quoted
    assert f"{local.hour:02d}:{local.minute:02d}" in hint or f"Hour={local.hour}" in hint or f"{local.minute} {local.hour} " in hint
    assert "agstudio continue --project-dir" in hint


def test_schedule_hint_defaults_to_this_machine(tmp_path: Path) -> None:
    assert "agstudio continue" in nightly.schedule_hint(tmp_path, "2026-12-04T08:00:00Z")


def test_continue_is_a_registered_tool_that_never_raises(tmp_path: Path, data_dir: Path) -> None:
    spec = next(s for s in registered_tools() if s.name == "studio_continue")
    assert spec.cli == ("continue",)
    out = call_tool(spec, {"project_dir": str(tmp_path / "nothing"), "max_steps": 3, "dry_run": True})
    assert out["ok"] is False and out["code"] == "no_manifest"


