"""Fixes from Antigravity's 0.3.2 release test (4 Dec 2026): Flow settings, the lint command, take register speed."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import take_frames
from antigravity_studio.browser import flow, tools
from antigravity_studio.browser.agent_browser import AgentBrowser
from antigravity_studio.errors import ErrorClass, StudioError
from tests.test_v032_prompts import _many_characters, world  # noqa: F401 - fixture

SELECTORS = {
    "captured_on": "2026-12-04",
    "selectors": {
        "prompt_box": {"by": "role", "value": "textbox", "name": "Prompt"},
        "generate_button": {"by": "role", "value": "button", "name": "Start generation"},
        "settings_trigger": {"by": "role", "value": "button", "name": "Settings trigger"},
        "mode_option": {"by": "role", "value": "radio", "name": "{value}"},
        "model_picker": {"by": "role", "value": "button", "name": "Select model family"},
        "model_option": {"by": "role", "value": "menuitem", "name": "{value}"},
        "aspect_option": {"by": "role", "value": "radio", "name": "{value}"},
        "result_card": {"by": "role", "value": "button", "name": "clip"},
        "download_button": {"by": "role", "value": "button", "name": "Download"},
    },
}


class FakeFlow(AgentBrowser):
    """A settings popover that slides in ``lag`` snapshots after the trigger, and may drop the first click."""

    def __init__(self, *, lag: int = 0, drop_first_click: bool = False, url: str = "https://flow.test/project/p1") -> None:
        super().__init__("/fake/agent-browser", 9333)
        self.lag, self.drop_first_click, self.url = lag, drop_first_click, url
        self.open_in: int | None = None  # snapshots left until the popover shows; None = closed
        self.trigger_clicks = 0
        self.opened: list[str] = []

    @property
    def popover(self) -> bool:
        return self.open_in == 0

    def elements(self) -> list[tuple[str, str]]:
        els = [("textbox", "Prompt"), ("button", "Start generation"), ("button", "Settings trigger")]
        if self.popover:
            els += [("button", "Select model family"), ("radio", "Image"), ("radio", "Video"), ("radio", "9:16")]
        return els

    def _run_once(self, args: list[str], timeout: float | None) -> Any:
        cmd = args[0]
        if cmd == "snapshot":
            refs = {f"e{n}": {"role": r, "name": nm} for n, (r, nm) in enumerate(self.elements())}
            if self.open_in:
                self.open_in -= 1
            return {"refs": refs}
        if cmd == "get":
            return {"url": self.url}
        if cmd == "open":
            self.url = args[1]
            self.opened.append(args[1])
            return {}
        if cmd == "click":
            _role, name = self.elements()[int(args[1][2:])]
            if name == "Settings trigger":
                self.trigger_clicks += 1
                if self.drop_first_click and self.trigger_clicks == 1:
                    return {}
                self.open_in = None if self.popover else self.lag
            return {}
        return {"result": True}


def _adapter(page: FakeFlow) -> flow.FlowAdapter:
    return flow.FlowAdapter(page, json.loads(json.dumps(SELECTORS)), sleep=lambda _s: None)


# --------------------------------------------------------------------------- Flow settings popover


def test_settings_popover_that_slides_in_late_is_waited_for() -> None:
    page = FakeFlow(lag=4)
    _adapter(page).set_mode("Video")
    assert page.trigger_clicks == 1 and page.popover


def test_a_dropped_first_click_on_the_trigger_is_made_once_more() -> None:
    page = FakeFlow(drop_first_click=True)
    _adapter(page).set_mode("Video")
    assert page.trigger_clicks == 2 and page.popover


def test_an_open_popover_is_never_clicked_shut() -> None:
    page = FakeFlow()
    page.open_in = 0
    _adapter(page).set_mode("Video")
    assert page.trigger_clicks == 0


def test_ui_changed_names_the_wanted_control_and_what_the_page_shows() -> None:
    page = FakeFlow()
    page.open_in = 0
    with pytest.raises(StudioError) as err:
        _adapter(page).click_named("mode_option", value="Cinema")
    failure = err.value.failure
    assert failure.error_class is ErrorClass.UI_CHANGED and failure.fix["names"] == ["mode_option"]
    assert 'wanted radio "Cinema"' in failure.detail and 'radio "Video"' in failure.detail
    assert "url=https://flow.test/project/p1" in failure.detail


def test_a_clip_edit_page_is_left_for_the_project_before_filling_in() -> None:
    page = FakeFlow(url="https://flow.test/project/p1/edit/abc-123")
    _adapter(page).open_project()
    assert page.opened == ["https://flow.test/project/p1"]


def test_the_project_page_itself_is_not_reloaded() -> None:
    page = FakeFlow()
    _adapter(page).open_project()
    assert page.opened == []


def test_fill_in_is_retried_once_on_a_page_glitch_and_the_first_error_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(tools, "_nap", lambda _s: None)
    calls = {"n": 0}

    def step() -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise flow.ui_page_changed(["mode_option"], "url=x")
        return "filled"

    notes: dict[str, Any] = {}
    assert tools._attempt(step, notes) == ("filled", 2)
    assert notes["first_attempt_error"]["code"] == "ui_changed"


def test_a_real_page_change_still_fails_after_the_one_retry(monkeypatch) -> None:
    monkeypatch.setattr(tools, "_nap", lambda _s: None)

    def step() -> str:
        raise flow.ui_page_changed(["mode_option"], "url=x")

    with pytest.raises(StudioError) as err:
        tools._attempt(step)
    assert err.value.failure.code == "ui_changed" and "gave up after 2 attempts" in err.value.failure.detail


# --------------------------------------------------------------------------- the lint command


def _set_shot(root: Path, **fields: Any) -> None:
    data = json.loads((root / "movie.manifest.json").read_text())
    shot = data["shots"][0]
    for key, value in fields.items():
        if value is None:
            shot.pop(key, None)
        else:
            shot[key] = value
    (root / "movie.manifest.json").write_text(json.dumps(data))


def _lint(root: Path) -> list[dict[str, Any]]:
    from antigravity_studio import production_tools

    return production_tools.studio_lint_prompts(str(root))["prompts"]


def _row(rows: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    return next(r for r in rows if r["kind"] == kind)


def test_lint_command_runs_the_unreferenced_figure_rule(world) -> None:  # noqa: F811
    root, _fake, _mod = world
    _set_shot(root, prompt="Rudra walks along the dam wall, a silhouette in the background.", speech_mode="none")
    rows = _lint(root)
    assert not _row(rows, "keyframe")["ok"] and not _row(rows, "video")["ok"]


def test_lint_command_runs_the_speech_rules_on_the_video_prompt(world) -> None:  # noqa: F811
    root, _fake, _mod = world
    _set_shot(root, prompt='Rudra walks along the dam wall. He says "Ready now."', speech_mode="none")
    rows = _lint(root)
    assert _row(rows, "keyframe")["ok"]  # a still has no speech
    assert not _row(rows, "video")["ok"]
    _set_shot(root, prompt="Rudra walks along the dam wall in monsoon light.", speech_mode=None)
    video = _row(_lint(root), "video")
    assert video["ok"] and any("speech_mode" in w for w in video["warnings"])


def test_lint_command_runs_the_avatar_word_budget(world) -> None:  # noqa: F811
    root, _fake, _mod = world
    line = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
    _set_shot(root, prompt=f'Rudra speaks to camera: "{line}"', speech_mode="dialogue", avatar=True, duration_sec=8)
    video = _row(_lint(root), "video")
    assert not video["ok"] and any("20 spoken words" in e for e in video["errors"])


def test_lint_command_counts_the_reference_plan_not_every_plate(world, monkeypatch) -> None:  # noqa: F811
    root, _fake, mod = world
    _many_characters(root, mod, monkeypatch, ["ann", "bob"])
    keyframe = _row(_lint(root), "keyframe")
    assert not any("exceed the cap" in e for e in keyframe["errors"]), keyframe


# --------------------------------------------------------------------------- take register speed


def test_frames_are_judged_at_the_same_time_and_keep_their_order(tmp_path: Path, monkeypatch) -> None:
    from PIL import Image

    def slow_judge(_root, _manifest, _shot, path: Path) -> dict[str, Any]:
        time.sleep(0.3)
        return {"face": {"status": "PASS", "score": None, "reason": path.name}}

    monkeypatch.setattr(take_frames, "_judge_frame", slow_judge)
    pairs = [(t, Image.new("RGB", (8, 8))) for t in (0.5, 2.0, 4.0, 6.0, 7.9)]
    started = time.monotonic()
    rows = take_frames._per_frame(tmp_path, {}, {"id": "s01"}, "t1", pairs)
    assert time.monotonic() - started < 1.0  # five 0.3 s judges, not 1.5 s one after another
    assert [r["t_sec"] for r in rows] == [0.5, 2.0, 4.0, 6.0, 7.9]
    assert [r["findings"]["face"]["reason"] for r in rows] == [Path(r["image"]).name for r in rows]


def test_generic_errors_now_say_what_was_wrong() -> None:
    from antigravity_studio.errors import classify_exception, failure_payload

    payload = failure_payload(classify_exception(ValueError(f"bad take id in {Path.home()}/films/x")))
    assert payload["code"] == "invalid_value" and payload["detail"] == "ValueError: bad take id in ~/films/x"


def test_images_can_be_given_relative_to_the_project(tmp_path: Path, monkeypatch) -> None:
    from PIL import Image

    from antigravity_studio import vault

    project = tmp_path / "film"
    (project / "cast").mkdir(parents=True)
    Image.new("RGB", (8, 8)).save(project / "cast" / "varun_front.png")
    monkeypatch.chdir(tmp_path)  # the agent's working folder is not the project
    assert vault.import_image(project, "cast/varun_front.png", "bible/plate_1.png") == "bible/plate_1.png"
    assert (project / "bible" / "plate_1.png").is_file()
    with pytest.raises(ValueError, match="outside project"):
        vault.import_image(project, "../outside.png", "bible/plate_2.png")  # never outside the project


def test_a_control_flow_keeps_disabled_for_a_moment_is_clicked_once_it_is_enabled() -> None:
    page = FakeFlow()
    page.open_in = 0
    misses = {"n": 2}
    real = page._run_once

    def disabled_twice(args: list[str], timeout: float | None) -> Any:
        if args[0] == "click" and misses["n"]:
            misses["n"] -= 1
            raise StudioError(flow.StudioFailure(ErrorClass.INTERNAL, "browser_error", "m", "a",
                                                 detail="click: Element '@e5' is disabled, so the click would not reach it"))
        return real(args, timeout)

    page._run_once = disabled_twice  # type: ignore[method-assign]
    _adapter(page).click_named("mode_option", value="Video")
    assert misses["n"] == 0


def test_a_control_that_stays_disabled_fails_naming_it() -> None:
    page = FakeFlow()
    page.open_in = 0

    def always_disabled(args: list[str], timeout: float | None) -> Any:
        if args[0] == "click":
            raise StudioError(flow.StudioFailure(ErrorClass.INTERNAL, "browser_error", "m", "a",
                                                 detail="click: Element '@e5' is disabled"))
        return FakeFlow._run_once(page, args, timeout)

    page._run_once = always_disabled  # type: ignore[method-assign]
    with pytest.raises(StudioError) as err:
        _adapter(page).click_named("mode_option", value="Video")
    assert "control: mode_option" in err.value.failure.detail
