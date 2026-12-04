# ruff: noqa: F811  (fixtures imported from the earlier Flow test files are used by name)
"""0.3.2b Flow lane fixes, found live on 4 Dec 2026: the clip length is read back and checked before Generate,
clearing an already empty prompt never fails a download, and a grid that hides Download falls back to the clip's
edit page (720p original only, never the 4K upscale).

Reuses the fake agent-browser and fake Flow pages from test_v03_browser and the helpers from test_v032_flow.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import vault
from antigravity_studio.browser import agent_browser as ab
from antigravity_studio.browser import flow, flow_cards, tools
from antigravity_studio.browser.agent_browser import AgentBrowser
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from tests.test_v03_browser import PAGES, SELECTORS, SHIPPED, Env, adapter, env, tool_env  # noqa: F401 - fixtures
from tests.test_v032_flow import (  # noqa: F401 - fixtures and helpers
    _HARNESS,
    _rows,
    auto_mode,
    clicked,
    upload_env,
    wave_env,
)

FLOW_URL = "https://flow.test/"
EDIT_URL = "https://flow.test/project/1/edit/abc123"
EDIT_720 = ('<main><button aria-label="Download">dl</button>'
            "<menu><span>720p Original</span><span>4K Upscaled</span></menu></main>")
EDIT_4K = '<main><button aria-label="Download">dl</button><menu><span>4K Upscaled</span></menu></main>'
EDIT_360 = '<main><button aria-label="Download">dl</button><menu><span>360p</span><span>4K Upscaled</span></menu></main>'
WITH_CLEAR = PAGES["normal"].replace('<button aria-label="Start generation">',
                                     '<button aria-label="Clear prompt">x</button><button aria-label="Start generation">')
DIRECT = {**SELECTORS, "selectors": {**SELECTORS["selectors"], "download_720p": None, "download_360p": None}}
PROMPT = "A cinematic shot of chai."

# --------------------------------------------------------------------------- helpers


def add_page(e: Env, url: str, html: str) -> None:
    name = re.sub(r"\W+", "_", url) + ".html"
    (e.dir / name).write_text(html)
    pages = json.loads((e.dir / "pages.json").read_text())
    pages["files"][url] = name
    (e.dir / "pages.json").write_text(json.dumps(pages))


def scripted_many(e: Env, rules: dict[str, list[Any]]) -> None:
    (e.dir / "evals.json").write_text(json.dumps([{"contains": k, "replies": v} for k, v in rules.items()]))


def opens(e: Env) -> list[str]:
    return [c["cmd"][1] for c in e.calls() if c["cmd"][0] == "open"]


def hovers(e: Env) -> list[str]:
    return [c["cmd"][1] for c in e.calls() if c["cmd"][0] == "hover"]


def ticker() -> tuple[Any, Any]:
    """A sleep that moves a clock, so a wait that never succeeds ends at once instead of taking real time."""
    now = {"t": 0.0}

    def sleep(seconds: float) -> None:
        now["t"] += max(seconds, 0.5)

    return sleep, lambda: now["t"]


def fa_for(e: Env, selectors: dict[str, Any] | None = None, **kw: Any) -> flow.FlowAdapter:
    sleep, clock = ticker()
    return flow.FlowAdapter(e.browser(), selectors or json.loads(e.selectors.read_text()), sleep=sleep, clock=clock,
                            state_dir=e.data, **kw)


def go_edit(e: Env, page: str = EDIT_720, *, link: str = EDIT_URL, cards: list[str] | None = None) -> None:
    add_page(e, EDIT_URL, page)
    scripted_many(e, {"data-agstudio-download": cards or ["nodownload", "nodownload"],
                      "/*agstudio-edit-link*/": [link]})


def download(e: Env, tmp_path: Path, quality: str = "720p", selectors: dict[str, Any] | None = None) -> tuple[Path, flow.FlowAdapter]:
    fa = fa_for(e, selectors or DIRECT)
    fa.open_project()
    return fa.download_original(tmp_path / "out" / "clip.mp4", quality, prompt=PROMPT), fa


# --------------------------------------------------------------------------- 1: the length is read back before Generate


def test_the_length_is_read_back_and_a_matching_value_passes(env: Env) -> None:
    fa = fa_for(env)
    fa.open_project()
    fa.set_duration(8)
    reads = [c["cmd"][1] for c in env.calls() if c["cmd"][0] == "eval" and "agstudio-length-readback" in c["cmd"][1]]
    assert len(reads) == 1 and "Length" in reads[0]


def test_a_slider_that_did_not_take_the_value_fails_closed(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_AB_SLIDER_STUCK", "1")
    fa = fa_for(env)
    fa.open_project()
    with pytest.raises(StudioError) as err:
        fa.set_duration(8)
    failure = err.value.failure
    assert failure.code == "flow_duration_not_set" and failure.error_class is ErrorClass.RETRYABLE
    assert failure.message == "Flow still shows 3s, not the 8s this shot needs; nothing was submitted."


def test_the_settings_summary_is_checked_too_when_it_shows_seconds(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_AB_SUMMARY", "Video 5s 720p x1")
    fa = fa_for(env)
    fa.open_project()
    with pytest.raises(StudioError) as err:
        fa.set_duration(8)
    assert err.value.failure.message == "Flow still shows 5s, not the 8s this shot needs; nothing was submitted."


def test_a_summary_without_seconds_is_not_a_mismatch(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_AB_SUMMARY", "Omni 1.2 Flash 720p x1")
    fa = fa_for(env)
    fa.open_project()
    fa.set_duration(8)  # the slider says 8 s and the summary has no length to contradict it


def test_an_unreadable_slider_fails_closed(env: Env) -> None:
    scripted_many(env, {"agstudio-length-readback": [None]})
    fa = fa_for(env)
    fa.open_project()
    with pytest.raises(StudioError) as err:
        fa.set_duration(8)
    assert err.value.failure.code == "flow_duration_not_set"
    assert "could not be read back" in err.value.failure.message and "nothing was submitted" in err.value.failure.message


def test_assisted_mode_refuses_to_hand_over_when_the_length_changed_after_set(env: Env) -> None:
    fa = fa_for(env)
    fa.open_project()
    fa.configure_video(model="Omni 1.2 Flash", aspect="16:9", seconds=8)
    env.set_state(slider=0)  # something moved the slider back to 3 s before the person would press Generate
    with pytest.raises(StudioError) as err:
        fa.submit()
    assert err.value.failure.code == "flow_duration_not_set" and "3s, not the 8s" in err.value.failure.message
    assert env.raised == [] and not [c for c in env.calls() if c["cmd"][0] == "eval" and ".focus()" in c["cmd"][1]]


def test_auto_submit_never_clicks_generate_when_the_length_changed(env: Env) -> None:
    fa = fa_for(env)
    fa.open_project()
    fa.set_duration(12)
    env.set_state(slider=0)
    with pytest.raises(StudioError) as err:
        fa.submit(auto_submit=True)
    assert err.value.failure.code == "flow_duration_not_set"
    assert "Start generation" not in clicked(env) and not (env.data / flow.LAST_SUBMIT_FILE).exists()


def test_a_matching_length_still_submits(env: Env) -> None:
    fa = fa_for(env)
    fa.open_project()
    fa.set_duration(12)
    assert fa.submit(auto_submit=True)["submitted"] is True
    fb = fa_for(env)
    fb.set_duration(8)
    assert fb.submit()["waiting_for_human"] is True


def test_a_set_that_never_asked_for_a_length_is_not_blocked(env: Env) -> None:
    fa = fa_for(env)
    fa.open_project()
    assert fa.submit()["waiting_for_human"] is True  # nothing was configured, so there is nothing to compare


def set_manifest_shot(project: Path, **fields: Any) -> None:
    vault.update_manifest(project, lambda m: m["shots"][0].update(fields))


@pytest.mark.parametrize(("shot", "seconds", "source"), [
    ({"duration_sec": 7.6}, 8, "the shot's duration_sec (7.6 s)"),
    ({"duration": 6.0}, 6, "the shot's duration (6 s)"),  # a beat or older manifest that names its length differently
    ({"duration_sec": 0, "duration": 9}, 9, "the shot's duration (9 s)"),
    ({}, 8, "the default 8 s (this shot has no duration_sec)"),
    ({"duration_sec": "x"}, 8, "the default 8 s (this shot has no duration_sec)"),
])
def test_the_length_rules_for_shots_in_any_shape(shot: dict[str, Any], seconds: int, source: str) -> None:
    assert tools._flow_length({"id": "s1", **shot}, None, SELECTORS) == (seconds, source)
    assert tools._flow_length({"id": "s1", **shot}, 10, SELECTORS) == (10, "the duration_sec you passed")
    with pytest.raises(StudioError):
        tools._flow_length({"id": "s1", "duration_sec": 15.6}, None, SELECTORS)  # rounds to 16 s, beyond Flow's 15 s


@pytest.mark.parametrize(("fields", "seconds", "source"), [
    ({"duration_sec": 12.0}, 12, "the shot's duration_sec (12 s)"),
    ({"duration_sec": 2.0}, 3, "the shot's duration_sec (2 s), raised to Flow's 3 s minimum"),
])
def test_the_length_comes_from_the_shot_and_the_result_says_so(tool_env: Env, fields: dict[str, Any], seconds: int,
                                                               source: str) -> None:
    set_manifest_shot(tool_env.project, **fields)
    res = tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06")
    assert res["settings"]["duration_sec"] == seconds and res["settings"]["duration_source"] == source
    setters = [c["cmd"][1] for c in tool_env.calls() if c["cmd"][0] == "eval" and "type=range" in c["cmd"][1]]
    assert f"'{seconds - 3}'" in setters[0]


def test_a_passed_length_wins_over_the_shot(tool_env: Env) -> None:
    set_manifest_shot(tool_env.project, duration_sec=12.0)
    res = tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06", duration_sec=10)
    assert res["settings"]["duration_sec"] == 10 and res["settings"]["duration_source"] == "the duration_sec you passed"


def test_a_shot_longer_than_flow_can_make_is_refused_before_the_browser_opens(tool_env: Env) -> None:
    set_manifest_shot(tool_env.project, duration_sec=20.0)
    with pytest.raises(StudioError) as err:
        tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06")
    assert err.value.failure.code == "flow_duration_out_of_range" and err.value.failure.error_class is ErrorClass.FIX_INPUT
    assert "20" in err.value.failure.message and not tool_env.calls()


def test_flow_generate_stops_before_generate_when_the_length_never_sticks(upload_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_AB_SLIDER_STUCK", "1")
    set_manifest_shot(upload_env.project, duration_sec=8.0)
    for auto in (False, True):
        if auto:
            auto_mode(monkeypatch)
        with pytest.raises(StudioError) as err:
            tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_06", auto_submit=auto)
        assert err.value.failure.code == "flow_duration_not_set"
    assert "Start generation" not in clicked(upload_env)


def test_the_wave_lists_a_shot_whose_length_will_not_stick_and_goes_on(wave_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_AB_SLIDER_STUCK", "1")  # the stuck slider stays at 3 s, so give the shots a longer length
    vault.update_manifest(wave_env.project, lambda m: [s.update(duration_sec=8.0) for s in m["shots"]])
    res = tools.studio_flow_wave(project_dir=str(wave_env.project), shot_ids=["shot_07", "shot_08"], wave_size=2)
    rows = _rows(res)
    assert {r["status"] for r in rows.values()} == {"failed"} and rows["shot_07"]["code"] == "flow_duration_not_set"
    assert "Start generation" not in clicked(wave_env)  # never pressed Generate with the wrong length


# --------------------------------------------------------------------------- 2: clearing an empty prompt


def test_an_empty_prompt_is_left_alone_and_a_filled_one_is_cleared(env: Env) -> None:
    add_page(env, FLOW_URL, WITH_CLEAR)
    scripted_many(env, {"agstudio-prompt-state": ["clear", "filled"]})
    fa = fa_for(env)
    fa.open_project()
    fa.clear_prompt()
    assert "Clear prompt" not in clicked(env)
    fa.clear_prompt()
    assert clicked(env).count("Clear prompt") == 1


def test_an_unknown_prompt_state_still_clears_as_before(env: Env) -> None:
    add_page(env, FLOW_URL, WITH_CLEAR)
    fa = fa_for(env)
    fa.open_project()
    fa.clear_prompt()  # the fake answers the state check with a bare True, which is not "clear"
    assert clicked(env).count("Clear prompt") == 1


@pytest.mark.parametrize("message", ["Element @e5 is not visible", "element not found: @e5",
                                     "Element @e5 is not clickable at its centre point"])
def test_a_clear_click_that_finds_nothing_to_click_means_already_clear(env: Env, monkeypatch: pytest.MonkeyPatch,
                                                                      message: str) -> None:
    add_page(env, FLOW_URL, WITH_CLEAR)
    monkeypatch.setenv("FAKE_AB_FAIL_NAME", "Clear prompt")
    monkeypatch.setenv("FAKE_AB_FAIL_MSG", message)
    fa = fa_for(env)
    fa.open_project()
    fa.clear_prompt()  # must not raise


def test_an_unrelated_error_from_the_clear_click_is_still_raised(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    add_page(env, FLOW_URL, WITH_CLEAR)
    monkeypatch.setenv("FAKE_AB_FAIL_NAME", "Clear prompt")
    monkeypatch.setenv("FAKE_AB_FAIL_MSG", "the renderer crashed")
    fa = fa_for(env)
    fa.open_project()
    with pytest.raises(StudioError) as err:
        fa.clear_prompt()
    assert err.value.failure.code == "browser_error"


def test_download_never_fails_because_of_clearing(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    add_page(env, FLOW_URL, WITH_CLEAR)
    monkeypatch.setenv("FAKE_AB_FAIL_NAME", "Clear prompt")
    monkeypatch.setenv("FAKE_AB_FAIL_MSG", "Element @e5 is not visible")
    got, fa = download(env, tmp_path)
    assert got.is_file() and got.stat().st_size > 0 and fa.last_download_route == "grid"


# --------------------------------------------------------------------------- 3: Download only on the edit page


def test_a_normal_grid_download_says_grid_and_never_hovers_or_leaves(env: Env, tmp_path: Path) -> None:
    got, fa = download(env, tmp_path)
    assert got.is_file() and fa.last_download_route == "grid" and hovers(env) == [] and opens(env) == [FLOW_URL]


def test_a_download_that_shows_after_a_hover_is_still_the_grid_route(env: Env, tmp_path: Path) -> None:
    scripted_many(env, {"data-agstudio-download": ["nodownload", "found"]})
    got, fa = download(env, tmp_path)
    assert got.is_file() and fa.last_download_route == "grid"
    assert hovers(env) == [f'[{flow_cards.CARD_MARK_ATTR}="1"]'] and opens(env) == [FLOW_URL]
    assert f'[{flow_cards.CARD_DOWNLOAD_ATTR}="1"]' in clicked(env)


def test_a_grid_without_download_uses_the_edit_page_and_comes_back(env: Env, tmp_path: Path) -> None:
    go_edit(env)
    got, fa = download(env, tmp_path)
    assert got.is_file() and got.stat().st_size > 0 and fa.last_download_route == "edit_page"
    assert hovers(env) == [f'[{flow_cards.CARD_MARK_ATTR}="1"]']  # tried the hover first
    assert opens(env) == [FLOW_URL, EDIT_URL, FLOW_URL]  # the project, the clip's edit page, back to the project
    names = clicked(env)
    assert names.index("Download") < names.index("720p Original") and "4K Upscaled" not in names
    assert not list((env.dir.parent / "chrome-downloads").glob("*.mp4"))  # moved to dest, not copied


def test_the_edit_page_only_offering_4k_fails_clearly_and_returns_to_the_project(env: Env, tmp_path: Path) -> None:
    go_edit(env, EDIT_4K)
    with pytest.raises(StudioError) as err:
        download(env, tmp_path)
    failure = err.value.failure
    assert failure.code == "flow_original_unavailable" and failure.error_class is ErrorClass.POLICY
    assert "4K" in failure.message and "credits" in failure.message
    assert "4K Upscaled" not in clicked(env) and opens(env)[-1] == FLOW_URL
    assert not list((tmp_path / "out").glob("*.mp4"))


def test_the_edit_page_quality_menu_is_chosen_by_label_not_position(env: Env, tmp_path: Path) -> None:
    go_edit(env, '<main><button aria-label="Download">dl</button><menu><span>4K Upscaled</span>'
                 "<span>Upscaled 1080p</span><span>720p Original</span></menu></main>")
    got, fa = download(env, tmp_path)
    assert got.is_file() and fa.last_download_route == "edit_page"
    assert "4K Upscaled" not in clicked(env) and "Upscaled 1080p" not in clicked(env)


def test_an_upscaled_option_that_also_says_original_is_still_refused(env: Env, tmp_path: Path) -> None:
    go_edit(env, '<main><button aria-label="Download">dl</button><menu><span>Original 4K Upscaled</span></menu></main>')
    with pytest.raises(StudioError) as err:
        download(env, tmp_path)
    assert err.value.failure.code == "flow_original_unavailable" and "Original 4K Upscaled" not in clicked(env)


def test_the_360p_draft_also_works_on_the_edit_page(env: Env, tmp_path: Path) -> None:
    go_edit(env, EDIT_360)
    got, fa = download(env, tmp_path, "360p", selectors=json.loads(env.selectors.read_text()))
    assert got.is_file() and fa.last_download_route == "edit_page" and "360p" in clicked(env)


def test_an_edit_page_with_no_quality_menu_is_a_changed_page(env: Env, tmp_path: Path) -> None:
    go_edit(env, '<main><button aria-label="Download">dl</button></main>')
    with pytest.raises(StudioError) as err:
        download(env, tmp_path)
    assert err.value.failure.error_class is ErrorClass.UI_CHANGED and "download_quality_option" in err.value.failure.message
    assert opens(env)[-1] == FLOW_URL


def test_with_no_edit_link_the_card_is_clicked_to_open_it(env: Env, tmp_path: Path) -> None:
    go_edit(env, link="")
    fa = fa_for(env, DIRECT)
    fa.open_project()
    real = fa.browser.click

    def click(selector: str) -> None:
        real(selector)
        if selector == f'[{flow_cards.CARD_MARK_ATTR}="1"]':
            fa.browser.open(EDIT_URL)  # Flow routes to the clip's edit page when its card is clicked

    fa.browser.click = click  # type: ignore[method-assign]
    got = fa.download_original(tmp_path / "out" / "c.mp4", prompt=PROMPT)
    assert got.is_file() and fa.last_download_route == "edit_page" and opens(env) == [FLOW_URL, EDIT_URL, FLOW_URL]


def test_a_card_that_opens_nothing_is_a_changed_page_and_the_project_stays_open(env: Env, tmp_path: Path) -> None:
    go_edit(env, link="")
    with pytest.raises(StudioError) as err:
        download(env, tmp_path)
    assert err.value.failure.error_class is ErrorClass.UI_CHANGED and "card_edit_link" in err.value.failure.message
    assert opens(env) == [FLOW_URL]


def test_a_link_to_another_site_is_never_followed(env: Env, tmp_path: Path) -> None:
    go_edit(env, link="https://evil.test/project/1/edit/abc123")
    with pytest.raises(StudioError):
        download(env, tmp_path)
    assert not [u for u in opens(env) if "evil" in u]


def test_a_hover_the_page_cannot_do_is_not_fatal(env: Env, tmp_path: Path) -> None:
    go_edit(env)
    fa = fa_for(env, DIRECT)
    fa.open_project()

    def no_hover(_selector: str) -> None:
        raise StudioError(ab.ui_changed("agent-browser hover: element not found"))

    fa.browser.hover = no_hover  # type: ignore[method-assign]
    assert fa.download_original(tmp_path / "out" / "h.mp4", prompt=PROMPT).is_file() and fa.last_download_route == "edit_page"


def test_the_download_tool_and_the_wave_report_the_route(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    go_edit(tool_env)
    tool_env.set_state(url=FLOW_URL, cards=1)
    monkeypatch.setattr(tools.shots, "register_take", lambda *a, **k: {"ok": True, "take_id": "t1", "verdict": "PASS"})
    done = tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    assert done["status"] == "downloaded" and done["route"] == "edit_page"


def test_a_wave_row_says_which_route_and_which_length(wave_env: Env) -> None:
    go_edit(wave_env, cards=["nodownload", "nodownload", "found"])
    res = tools.studio_flow_wave(project_dir=str(wave_env.project), shot_ids=["shot_07", "shot_08"], wave_size=2)
    rows = _rows(res)
    assert rows["shot_07"]["status"] == "downloaded" and rows["shot_07"]["route"] == "edit_page"
    assert rows["shot_08"]["status"] == "downloaded" and rows["shot_08"]["route"] == "grid"
    assert rows["shot_07"]["duration_sec"] == 3 and "duration_source" in rows["shot_07"]


def test_agent_browser_can_hover() -> None:
    seen: list[list[str]] = []

    def runner(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, '{"success": true, "data": {}}', "")

    AgentBrowser("ab", 1, runner=runner).hover('[data-x="1"]')
    assert seen[0][-2:] == ["hover", '[data-x="1"]']


def test_the_new_selectors_are_shipped_and_flagged_unproven() -> None:
    sel = SHIPPED["selectors"]
    assert sel["edit_download_button"]["name"] == "Download"
    assert sel["download_quality_option"]["value"] and sel["download_quality_option"]["name"] == "{value}"
    note = SHIPPED["note"]
    assert "edit_download_button" in note and "download_quality_option" in note and "not yet proven" in note
    assert flow.selectors_status(SHIPPED) == {"captured": True, "missing": []}


# --------------------------------------------------------------------------- the page script: a card with no Download


def _node_run(cards: list[dict[str, Any]], want: str, tmp_path: Path) -> list[Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed; the page script is covered by the fake browser tests only")
    harness = tmp_path / "harness.js"
    harness.write_text(_HARNESS.replace("tagged[0].parentElement.own", "tagged[0].own"))  # report the tagged card itself
    payload = {"cards": cards, "vsel": "cdk-virtual-scroll-viewport", "attr": flow_cards.CARD_MARK_ATTR,
               "scripts": [flow_cards.card_script(want, mode) for mode in ("none", "top", *["down"] * 10)]}
    done = subprocess.run([node, str(harness), json.dumps(payload)], capture_output=True, text=True, check=False, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _grid(extra: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    out = []
    for i in range(30):
        buttons = extra.get(i, [{"attrs": {"aria-label": "Download"}}, {"attrs": {"aria-label": "Reuse prompt"}}])
        out.append({"text": f"prompt number {i:04d} avoid text" + (" 42%" if i == 9 else ""), "buttons": buttons})
    return out


REUSE = [{"attrs": {"aria-label": "Reuse prompt"}}]


def test_the_page_script_tags_a_card_that_has_no_download_control(tmp_path: Path) -> None:
    out = _node_run(_grid({7: REUSE}), "promptnumber0007avoidtext", tmp_path)
    assert out[-2:] == ["nodownload", "prompt number 0007 avoid text"]


def test_the_page_script_still_prefers_a_download_and_a_failure_over_a_bare_card(tmp_path: Path) -> None:
    cards = _grid({7: REUSE})
    cards[8] = {"text": cards[7]["text"], "buttons": [{"attrs": {"aria-label": "Download"}}]}
    assert _node_run(cards, "promptnumber0007avoidtext", tmp_path)[-2] == "found"
    cards = _grid({7: REUSE})
    cards[8] = {"text": cards[7]["text"], "buttons": [{"attrs": {"aria-label": "Retry"}}]}
    assert _node_run(cards, "promptnumber0007avoidtext", tmp_path)[-2] == "failed"


def test_the_page_script_does_not_tag_a_card_still_rendering_or_another_prompt(tmp_path: Path) -> None:
    busy = _node_run(_grid({9: REUSE}), "promptnumber0009avoidtext", tmp_path)
    assert busy[-1] == "missing:end" and "nodownload" not in busy
    assert _node_run(_grid({7: REUSE}), "nosuchprompt", tmp_path)[-1] == "missing:end"


def test_a_failure_class_is_never_a_surprise_for_the_new_errors() -> None:
    failure = flow.duration_not_set(3, 8).failure
    assert isinstance(failure, StudioFailure) and failure.fix["kind"] == "retry_later"
