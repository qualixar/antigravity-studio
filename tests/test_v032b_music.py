"""0.3.2 music: the Gemini Create Music lane (browser adapter + tools) and impact-aware ducking in the movie mix.

The browser tests drive the real ``AgentBrowser.find`` / ``guard`` logic over a fake Gemini page (an
``AgentBrowser`` whose ``run`` answers from a small state machine), so nothing starts a real Chrome.
The mix tests run the real ffmpeg.
"""

from __future__ import annotations

import array
import inspect
import json
import math
import re
import subprocess
import wave
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import lanes, mcp_server, mix_impacts, tool_registry, vault
from antigravity_studio import movie_mix as mm
from antigravity_studio.browser import chrome, gemini_music, music_tools
from antigravity_studio.browser.agent_browser import AgentBrowser
from antigravity_studio.cli import build_parser
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.hashing import read_json, sha256_file, write_json_atomic
from antigravity_studio.movie_manifest import validate_movie_manifest
from antigravity_studio.originality import verify_copyright
from tests.helpers import FFMPEG, make_wav
from tests.test_v02_movie import _build_project

# =========================================================================== fake Gemini page


class FakeGemini(AgentBrowser):
    """An AgentBrowser that answers agent-browser commands from a tiny Gemini state machine."""

    def __init__(self, download_dir: Path, *, tab_url: str = "https://gemini.google.com/app", menu: bool = True,
                 drop: tuple[str, ...] = ()) -> None:
        super().__init__("/fake/agent-browser", 9333)
        self.dl, self.url, self.menu, self.drop = download_dir, tab_url, menu, drop
        self.tools_open = self.music_mode = self.menu_open = False
        self.prompt = ""
        self.tracks = 0
        self.rendering = False
        self.log: list[list[str]] = []
        self.clicked: list[str] = []
        self.write_mp4_instead = False
        self.raised = 0
        self.tabs: list[dict[str, str]] = []
        self.modes: list[str] = []
        self.text = ""
        self.new_tab_lands = ""

    def elements(self) -> list[tuple[str, str]]:
        if "gemini.google.com" not in self.url:
            return []
        # Modelled on the live page (4 Dec 2026): the tools menu is "Upload & tools", its item a menu checkbox, music
        # mode a "Deselect Music" chip, and the send button appears only once the prompt has text (Dictate before).
        els = [("button", "Upload & tools"), ("textbox", "Enter a prompt for Gemini")]
        if self.tools_open:
            els.append(("menuitemcheckbox", "Create music"))
        if self.music_mode:
            els.append(("button", "Deselect Music"))
        els.append(("button", "Send message") if self.prompt.strip() else ("button", "Dictate (⌘⇧D)"))
        els += [("button", "Play track")] * self.tracks
        if self.tracks:
            els.append(("button", "Download track"))
        if self.menu_open:
            els.append(("menuitem", "Audio (MP3)"))
        return [e for e in els if e[1] not in self.drop]

    def _run_once(self, args: list[str], timeout: float | None) -> Any:
        self.log.append(list(args))
        cmd = args[0]
        if cmd == "tab":
            return self._tab(args)
        if cmd == "open":
            self.url = args[1]
            return {}
        if cmd == "get" and args[1] == "url":
            return {"url": self.url}
        if cmd == "get" and args[1] == "text":
            return {"text": self.text or ("Creating your track 40%" if self.rendering else "Gemini")}
        if cmd == "snapshot":
            refs = {f"e{n}": {"role": r, "name": nm} for n, (r, nm) in enumerate(self.elements())}
            return {"origin": self.url, "refs": refs}
        if cmd == "click":
            return self._click(args[1])
        if cmd == "fill":
            self.prompt = args[2]
            return {}
        return {"result": True}

    def _tab(self, args: list[str]) -> Any:
        if args[1] == "list":
            return {"tabs": self.tabs}
        if args[1] == "new":
            self.url = self.new_tab_lands or args[2]
        else:
            self.url = next((t["url"] for t in self.tabs if t["tabId"] == args[1]), self.url)
        return {}

    def _click(self, ref: str) -> Any:
        _role, name = self.elements()[int(ref[2:])]
        self.clicked.append(name)
        if name == "Upload & tools":
            self.tools_open = True
        elif name == "Create music":
            self.tools_open, self.music_mode = False, True
        elif name == "Send message":
            self.rendering, self.prompt = True, ""
        elif name == "Download track":
            self.menu_open = self.menu
            if not self.menu:
                self._save()
        elif name == "Audio (MP3)":
            self.menu_open = False
            self._save()
        return {}

    def _save(self) -> None:
        self.dl.mkdir(parents=True, exist_ok=True)
        name = "gemini-track.mp4" if self.write_mp4_instead else "gemini-track.mp3"
        (self.dl / name).write_bytes(b"ID3" + b"\x00" * 2048 + str(self.tracks).encode())

    def finish(self) -> None:
        self.rendering = False
        self.tracks += 1

    def raise_window(self) -> None:
        self.raised += 1

    def with_input_mode(self, mode: str) -> FakeGemini:
        self.modes.append(mode)
        return self


@pytest.fixture
def gem(tmp_path: Path) -> FakeGemini:
    return FakeGemini(tmp_path / "chrome-dl")


def selectors() -> dict[str, Any]:
    return gemini_music.load_selectors()


def make_adapter(gem: FakeGemini, tmp_path: Path, *, sels: dict[str, Any] | None = None, **kw: Any) -> gemini_music.GeminiMusicAdapter:
    clock = iter(range(0, 100000, 1))
    return gemini_music.GeminiMusicAdapter(
        gem, sels or selectors(), sleep=lambda s: None, clock=lambda: float(next(clock)),
        download_dir=tmp_path / "chrome-dl", **kw)


# =========================================================================== selectors file


def test_selectors_file_is_honest_about_not_being_verified_live() -> None:
    data = selectors()
    assert data["verified_live"] is False
    assert "not" in data["note"].lower() and "live" in data["note"].lower()
    for name in gemini_music.REQUIRED:
        spec = data["selectors"][name]
        assert spec["by"] in ("role", "text", "label") and spec["value"]
    assert data["gemini_url"].startswith("https://gemini.google.com")


def test_selectors_loader_rejects_malformed_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text('{"selectors": 3}')
    with pytest.raises(ValueError):
        gemini_music.load_selectors(bad)


def test_missing_required_selector_is_not_guessed(gem: FakeGemini, tmp_path: Path) -> None:
    sels = selectors()
    sels = {**sels, "selectors": {**sels["selectors"], "create_button": None}}
    with pytest.raises(StudioError) as err:
        make_adapter(gem, tmp_path, sels=sels).require_ready()
    assert err.value.failure.code == "gemini_music_selectors_missing"
    assert not gem.log


# =========================================================================== prompt composition


def test_compose_prompt_instrumental_and_length() -> None:
    text = gemini_music.compose_prompt("Warm lo-fi, 80 bpm, rainy mood", instrumental=True, length_sec=90)
    assert text.startswith("Warm lo-fi, 80 bpm, rainy mood")
    assert "instrumental" in text.lower() and "no vocals" in text.lower()
    assert "90 seconds" in text


def test_compose_prompt_with_vocals_and_no_length() -> None:
    text = gemini_music.compose_prompt("Hindi folk ballad about monsoon", instrumental=False, length_sec=None)
    assert "vocals" in text.lower() and "instrumental" not in text.lower()
    assert "seconds" not in text
    with pytest.raises(StudioError) as err:
        gemini_music.compose_prompt("   ", instrumental=True, length_sec=None)
    assert err.value.failure.code == "music_prompt_empty"


# =========================================================================== adapter


def test_open_music_starts_create_music_and_keeps_tab_live(gem: FakeGemini, tmp_path: Path) -> None:
    gem.url = "about:blank"
    make_adapter(gem, tmp_path).open_music()
    assert gem.music_mode and gem.clicked == ["Upload & tools", "Create music"]
    assert ["tab", "keep", "live"] in gem.log
    assert ["tab", "new", "https://gemini.google.com/"] in gem.log  # no Gemini tab was open, so a new one


def test_open_music_reuses_an_open_gemini_tab(gem: FakeGemini, tmp_path: Path) -> None:
    gem.url = "https://flow.google.com/project/1"
    gem.tabs = [{"tabId": "t1", "type": "page", "url": "https://flow.google.com/"},
                {"tabId": "t2", "type": "page", "url": "https://gemini.google.com/app/abc"}]
    make_adapter(gem, tmp_path).open_music()
    assert ["tab", "t2"] in gem.log and not any(c[:2] == ["tab", "new"] for c in gem.log)


def test_open_music_opens_gemini_when_the_new_tab_lands_elsewhere(gem: FakeGemini, tmp_path: Path) -> None:
    gem.url, gem.new_tab_lands = "about:blank", "https://www.google.com/"
    make_adapter(gem, tmp_path).open_music()
    assert ["open", "https://gemini.google.com/app"] in gem.log and gem.music_mode


def test_open_music_stays_in_music_mode_when_already_there(gem: FakeGemini, tmp_path: Path) -> None:
    gem.music_mode = True
    make_adapter(gem, tmp_path).open_music()
    assert gem.clicked == []


@pytest.mark.parametrize("missing", ["Create music", "Send message", "Upload & tools", "Deselect Music", "Enter a prompt for Gemini"])
def test_selector_miss_fails_with_ui_changed_and_never_guesses(gem: FakeGemini, tmp_path: Path, missing: str) -> None:
    gem.drop = (missing,)
    adapter = make_adapter(gem, tmp_path)
    with pytest.raises(StudioError) as err:
        adapter.open_music()
        adapter.fill_prompt("x")
    assert err.value.failure.error_class is ErrorClass.UI_CHANGED
    assert err.value.failure.code == "ui_changed"
    assert not gem.rendering and "Send message" not in gem.clicked  # nothing was submitted


def test_assisted_submit_leaves_create_for_the_person(gem: FakeGemini, tmp_path: Path) -> None:
    adapter = make_adapter(gem, tmp_path)
    adapter.open_music()
    adapter.fill_prompt("Warm lo-fi")
    out = adapter.submit(auto_submit=False)
    assert out["waiting_for_human"] is True and "Send message" not in gem.clicked
    assert gem.prompt == "Warm lo-fi" and gem.raised == 1  # a person has to press it, so the window comes forward
    assert any(c[0] == "eval" for c in gem.log)  # Create was focused


def test_assisted_background_does_not_raise_window(gem: FakeGemini, tmp_path: Path) -> None:
    adapter = make_adapter(gem, tmp_path, background=True)
    adapter.open_music()
    adapter.fill_prompt("Warm lo-fi")
    adapter.submit(auto_submit=False)
    assert gem.raised == 0


def test_auto_submit_presses_create_exactly_once(gem: FakeGemini, tmp_path: Path) -> None:
    adapter = make_adapter(gem, tmp_path)
    adapter.open_music()
    adapter.fill_prompt("Warm lo-fi")
    out = adapter.submit(auto_submit=True)
    assert out == {"waiting_for_human": False, "submitted": True}
    assert gem.clicked.count("Send message") == 1 and gem.rendering


def test_auto_submit_uses_human_input_mode(gem: FakeGemini, tmp_path: Path) -> None:
    adapter = make_adapter(gem, tmp_path)
    adapter.open_music()
    adapter.fill_prompt("Warm lo-fi")
    adapter.submit(auto_submit=True)
    assert gem.modes == ["human"]


def test_challenge_page_stops_before_anything_is_clicked(gem: FakeGemini, tmp_path: Path) -> None:
    gem.text = "Please solve this CAPTCHA to continue"
    with pytest.raises(StudioError) as err:
        make_adapter(gem, tmp_path).open_music()
    assert err.value.failure.error_class is ErrorClass.CHALLENGE
    assert gem.clicked == []


def test_wait_for_result_waits_for_a_new_finished_track(gem: FakeGemini, tmp_path: Path) -> None:
    adapter = make_adapter(gem, tmp_path)
    adapter.open_music()
    adapter.fill_prompt("Warm lo-fi")
    adapter.submit(auto_submit=True)
    naps: list[float] = []

    def nap(seconds: float) -> None:
        naps.append(seconds)
        if len(naps) == 2:
            gem.finish()

    adapter._sleep = nap
    assert adapter.wait_for_result(0, timeout=600.0, poll=5.0) == 1
    assert len(naps) == 2


def test_wait_for_result_times_out_as_retryable(gem: FakeGemini, tmp_path: Path) -> None:
    adapter = make_adapter(gem, tmp_path)
    adapter.open_music()
    with pytest.raises(StudioError) as err:
        adapter.wait_for_result(0, timeout=3.0, poll=1.0)
    assert err.value.failure.error_class is ErrorClass.RETRYABLE
    assert err.value.failure.code == "gemini_music_timeout"


def test_download_track_collects_from_chrome_download_folder(gem: FakeGemini, tmp_path: Path) -> None:
    gem.tracks = 1
    (tmp_path / "chrome-dl").mkdir()
    (tmp_path / "chrome-dl" / "old-song.mp3").write_bytes(b"old")  # already there before the click
    adapter = make_adapter(gem, tmp_path)
    got = adapter.download_track(tmp_path / "out" / "score")
    assert got == tmp_path / "out" / "score.mp3" and got.is_file() and got.read_bytes().startswith(b"ID3")
    assert (tmp_path / "chrome-dl" / "old-song.mp3").is_file()  # only the new file was taken
    assert gem.clicked == ["Download track", "Audio (MP3)"]


def test_download_without_a_menu_option_in_selectors_clicks_once(gem: FakeGemini, tmp_path: Path) -> None:
    gem.tracks, gem.menu = 1, False
    sels = selectors()
    sels = {**sels, "selectors": {**sels["selectors"], "download_audio_option": None}}
    got = make_adapter(gem, tmp_path, sels=sels).download_track(tmp_path / "score")
    assert got.is_file() and gem.clicked == ["Download track"]


def test_download_menu_option_missing_is_ui_changed(gem: FakeGemini, tmp_path: Path) -> None:
    gem.tracks = 1
    gem.drop = ("Audio (MP3)",)
    with pytest.raises(StudioError) as err:
        make_adapter(gem, tmp_path).download_track(tmp_path / "score")
    assert err.value.failure.code == "ui_changed"


def test_download_ignores_video_files_and_times_out(gem: FakeGemini, tmp_path: Path) -> None:
    gem.tracks = 1
    gem.write_mp4_instead = True  # Chrome saved a video with album art: not a music file
    adapter = make_adapter(gem, tmp_path)
    with pytest.raises(StudioError) as err:
        adapter.download_track(tmp_path / "score")
    assert err.value.failure.code == "gemini_music_download_timeout"
    assert err.value.failure.error_class is ErrorClass.RETRYABLE


def test_download_ignores_a_stale_crdownload_from_an_earlier_run(gem: FakeGemini, tmp_path: Path) -> None:
    gem.tracks, gem.menu = 1, False
    sels = selectors()
    sels = {**sels, "selectors": {**sels["selectors"], "download_audio_option": None}}
    (tmp_path / "chrome-dl").mkdir()
    (tmp_path / "chrome-dl" / "old.mp3.crdownload").write_bytes(b"partial")
    got = make_adapter(gem, tmp_path, sels=sels).download_track(tmp_path / "score")
    assert got.is_file() and (tmp_path / "chrome-dl" / "old.mp3.crdownload").exists()


# =========================================================================== tools


@pytest.fixture
def music_env(tmp_path: Path, gem: FakeGemini, monkeypatch: pytest.MonkeyPatch) -> Any:
    root = tmp_path / "proj"
    _build_project(root)
    monkeypatch.setattr(music_tools, "_attach_music", lambda project_dir: gem)
    monkeypatch.setattr(music_tools, "_nap", lambda s: None)
    monkeypatch.setattr(chrome, "download_dir", lambda: tmp_path / "chrome-dl")
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    return type("E", (), {"root": root, "gem": gem, "tmp": tmp_path})


def test_tools_are_registered_on_cli_and_mcp() -> None:
    names = {s.name: s.cli for s in tool_registry.load_all()}
    assert names["studio_music_generate"] == ("music", "generate")
    assert names["studio_music_download"] == ("music", "download")
    assert "antigravity_studio.browser.music_tools" in tool_registry.TOOL_MODULES
    args = build_parser().parse_args(["music", "generate", "--project-dir", "p", "--prompt", "lofi", "--no-instrumental"])
    assert args.instrumental is False and args.auto_submit is False and args.length_sec is None


def test_generate_assisted_fills_prompt_and_hands_over(music_env: Any) -> None:
    res = music_tools.studio_music_generate(project_dir=str(music_env.root), prompt="Warm lo-fi", length_sec=60)
    assert res["ok"] and res["status"] == "waiting_for_human"
    assert res["selectors_verified_live"] is False
    assert "Send message" not in music_env.gem.clicked
    assert "Warm lo-fi" in music_env.gem.prompt and "60 seconds" in music_env.gem.prompt
    assert "no vocals" in music_env.gem.prompt.lower()  # instrumental is the default
    assert "music download" in res["next_step"]


def test_generate_auto_submit_needs_lane_f_auto(music_env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(StudioError) as err:
        music_tools.studio_music_generate(project_dir=str(music_env.root), prompt="x", auto_submit=True)
    assert err.value.failure.code == "auto_submit_off" and not music_env.gem.log
    monkeypatch.setattr(lanes, "load_config", lambda: type("C", (), {"lane_f_mode": "auto_submit"})())
    res = music_tools.studio_music_generate(project_dir=str(music_env.root), prompt="x", auto_submit=True)
    assert res["status"] == "submitted" and music_env.gem.clicked.count("Send message") == 1


@pytest.mark.parametrize(("kwargs", "code"), [
    ({"prompt": "   "}, "music_prompt_empty"),
    ({"prompt": "x", "length_sec": 2}, "music_length_out_of_range"),
    ({"prompt": "x", "length_sec": 9999}, "music_length_out_of_range"),
    ({"prompt": "x" * 5000}, "music_prompt_too_long"),
])
def test_generate_validates_input_before_touching_the_browser(music_env: Any, kwargs: dict[str, Any], code: str) -> None:
    with pytest.raises(StudioError) as err:
        music_tools.studio_music_generate(project_dir=str(music_env.root), **kwargs)
    assert err.value.failure.code == code and not music_env.gem.log


def test_generate_rejects_a_missing_project(music_env: Any) -> None:
    with pytest.raises(StudioError) as err:
        music_tools.studio_music_generate(project_dir=str(music_env.tmp / "nope"), prompt="x")
    assert err.value.failure.code == "no_project_dir"


def test_generate_then_download_registers_the_track(music_env: Any) -> None:
    root, gem = music_env.root, music_env.gem
    music_tools.studio_music_generate(project_dir=str(root), prompt="Warm lo-fi")
    gem.finish()  # the person pressed Create and Gemini finished
    res = music_tools.studio_music_download(project_dir=str(root), score_id="gemini_theme")
    assert res["ok"] and res["status"] == "downloaded"
    assert res["source"] == "gemini_lyria"
    assert res["license"] == music_tools.LYRIA_LICENSE
    assert res["license"] == ("Generated with Google Gemini (Lyria) on the person's account; "
                              "check Google's terms for your use")
    track = root / res["path"]
    assert track.is_file() and res["path"].startswith("audio/music/gemini_theme")
    assert res["sha256"] == sha256_file(track)
    manifest = vault.load_manifest(root)
    stem = next(s for s in manifest["audio"]["music_stems"] if s["id"] == "gemini_theme")
    assert stem["source"] == "gemini_lyria" and stem["license"] == music_tools.LYRIA_LICENSE
    assert not (root / music_tools.PENDING_REL).exists()  # the pending marker is cleaned up
    gate7 = verify_copyright(root)  # gemini_lyria is a licensed origin for Gate 7, in the stem and in the receipt
    assert not [i for i in gate7["issues"] if "audio" in i], gate7["issues"]


def test_download_uses_the_baseline_so_an_old_track_is_not_taken(music_env: Any) -> None:
    root, gem = music_env.root, music_env.gem
    gem.tracks = 1  # a track from an earlier run is already in the chat
    music_tools.studio_music_generate(project_dir=str(root), prompt="Second song")
    assert read_json(root / music_tools.PENDING_REL)["baseline"] == 1
    music_env.tmp  # noqa: B018
    with pytest.raises(StudioError) as err:  # nothing new has appeared
        music_tools.studio_music_download(project_dir=str(root), wait_sec=3.0)
    assert err.value.failure.code == "gemini_music_timeout"


def test_download_registration_failure_keeps_the_file_and_says_so(music_env: Any) -> None:
    root, gem = music_env.root, music_env.gem
    music_tools.studio_music_generate(project_dir=str(root), prompt="x")
    gem.finish()
    with pytest.raises(StudioError) as err:
        music_tools.studio_music_download(project_dir=str(root), score_id="Bad Id!")
    assert err.value.failure.code == "bad_score_id" and not gem.clicked.count("Download track")


# =========================================================================== mix: pure pieces


LEVELS_TEXT = "\n".join(
    f"frame:{i} pts:{i * 800} pts_time:{i * 0.05:.2f}\nlavfi.astats.Overall.RMS_level={lvl}"
    for i, lvl in enumerate(["-inf", "-60.5", "-30.0", "-nan", "-12.25"]))


def test_parse_astats_levels_handles_inf_and_nan() -> None:
    levels = mix_impacts.parse_astats_levels(LEVELS_TEXT)
    assert [round(t, 2) for t, _ in levels] == [0.0, 0.05, 0.1, 0.15, 0.2]
    assert levels[0][1] == mix_impacts.SILENCE_DB and levels[3][1] == mix_impacts.SILENCE_DB
    assert levels[4][1] == -12.25


def flat(db: float, n: int, start: int = 0) -> list[tuple[float, float]]:
    return [(round((start + i) * 0.05, 3), db) for i in range(n)]


def test_onsets_need_a_9_db_jump_over_the_previous_200_ms() -> None:
    quiet = flat(-40.0, 8)
    assert mix_impacts.detect_onsets(quiet + flat(-31.5, 4, 8)) == []  # 8.5 dB: not enough
    hits = mix_impacts.detect_onsets(quiet + flat(-30.0, 4, 8))  # exactly 10 dB over the 200 ms before
    assert len(hits) == 1 and hits[0]["t"] == pytest.approx(0.4) and hits[0]["jump_db"] == pytest.approx(10.0)
    assert hits[0]["strength"] == "hit"
    boom = mix_impacts.detect_onsets(quiet + flat(-20.0, 4, 8))
    assert boom[0]["strength"] == "boom"  # a jump of 15 dB or more


def test_onsets_ignore_a_quiet_floor_and_slow_swells() -> None:
    assert mix_impacts.detect_onsets(flat(-80.0, 6) + flat(-60.0, 4, 6)) == []  # a 20 dB jump, but below the floor
    swell = [(i * 0.05, -50.0 + 2.5 * i) for i in range(20)]  # 2.5 dB per 50 ms never beats 9 dB over 200 ms
    assert mix_impacts.detect_onsets(swell) == []


def test_onsets_have_a_refractory_gap() -> None:
    levels = flat(-45.0, 6) + flat(-25.0, 2, 6) + flat(-45.0, 2, 8) + flat(-25.0, 2, 10) + flat(-45.0, 8, 12)
    hits = mix_impacts.detect_onsets(levels)
    assert len(hits) == 1  # the second jump is inside the 300 ms refractory gap


def test_windows_merge_and_strongest_wins() -> None:
    win = mix_impacts.build_windows(
        manual=[{"t": 2.0, "strength": "boom"}, {"t": 5.0}],
        detected=[{"t": 2.1, "strength": "hit", "jump_db": 12.0}, {"t": 9.0, "strength": "hit", "jump_db": 10.0}],
        total=20.0)
    assert [w["start_sec"] for w in win] == [2.0, 5.0, 9.0]
    first = win[0]
    assert first["strength"] == "boom" and first["duck_db"] == 7.5 and first["sources"] == ["manifest", "detected"]
    assert first["end_sec"] == pytest.approx(2.0 + mix_impacts.HOLD_SEC["boom"])
    assert win[1]["strength"] == "hit" and win[1]["duck_db"] == 5.5 and win[1]["sources"] == ["manifest"]
    assert win[2]["sources"] == ["detected"]


def test_windows_clamp_to_the_film_and_drop_out_of_range_times() -> None:
    win = mix_impacts.build_windows(manual=[{"t": 19.9, "strength": "boom"}, {"t": 25.0}], detected=[], total=20.0)
    assert len(win) == 1 and win[0]["end_sec"] == 20.0


def test_duck_filter_is_none_without_windows() -> None:
    assert mix_impacts.duck_filter([]) is None


def test_duck_filter_text_uses_the_stated_numbers() -> None:
    win = mix_impacts.build_windows(manual=[{"t": 1.0}, {"t": 4.0, "strength": "boom"}], detected=[], total=10.0)
    chain = mix_impacts.duck_filter(win)
    assert chain is not None
    assert "highpass=f=95" in chain and "enable='" in chain and "eval=frame" in chain
    assert "5.5" in chain and "7.5" in chain and "0.025" in chain and "0.18" in chain
    assert "\n" not in chain and "[" not in chain  # one linear chain, safe to drop between two pad labels


# =========================================================================== mix: real ffmpeg on the filter


def _render(tmp_path: Path, expr: str, chain: str, seconds: float = 3.0) -> Path:
    out = tmp_path / "ducked.wav"
    res = subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"{expr}:duration={seconds}:sample_rate=48000",
         "-af", f"aformat=sample_fmts=fltp:channel_layouts=mono,{chain},aformat=sample_fmts=s16", str(out)],
        capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    return out


def _rms_db(path: Path, start: float, end: float) -> float:
    with wave.open(str(path)) as w:
        rate = w.getframerate()
        w.setpos(int(start * rate))
        raw = w.readframes(int((end - start) * rate))
    samples = array.array("h", raw)
    mean = sum(s * s for s in samples) / max(1, len(samples))
    return 10 * math.log10(max(mean, 1e-9) / 32768 ** 2)


def test_filter_ducks_by_the_stated_depth_with_attack_and_release(tmp_path: Path) -> None:
    win = mix_impacts.build_windows(manual=[{"t": 1.0, "strength": "hit"}], detected=[], total=3.0)
    end = win[0]["end_sec"]
    out = _render(tmp_path, "sine=f=1000", mix_impacts.duck_filter(win))
    outside = _rms_db(out, 0.2, 0.8)
    inside = _rms_db(out, 1.06, end - 0.02)
    assert outside - inside == pytest.approx(5.5, abs=0.6)
    assert _rms_db(out, end + 0.5, end + 1.0) == pytest.approx(outside, abs=0.3)  # fully released
    assert _rms_db(out, 0.2, 0.9) == pytest.approx(outside, abs=0.1)  # nothing before the window
    mid_release = _rms_db(out, end + 0.09, end + 0.11)  # about half way through the 180 ms release
    assert inside < mid_release < outside


def test_boom_ducks_deeper_than_hit(tmp_path: Path) -> None:
    win = mix_impacts.build_windows(manual=[{"t": 1.0, "strength": "boom"}], detected=[], total=3.0)
    out = _render(tmp_path, "sine=f=1000", mix_impacts.duck_filter(win))
    assert _rms_db(out, 0.2, 0.8) - _rms_db(out, 1.06, 1.7) == pytest.approx(7.5, abs=0.6)


def test_music_is_high_passed_at_95_hz_only_inside_the_window(tmp_path: Path) -> None:
    win = mix_impacts.build_windows(manual=[{"t": 1.0, "strength": "hit"}], detected=[], total=3.0)
    out = _render(tmp_path, "sine=f=50", mix_impacts.duck_filter(win))
    outside, inside = _rms_db(out, 0.2, 0.8), _rms_db(out, 1.06, win[0]["end_sec"] - 0.02)
    assert outside - inside > 5.5 + 6.0  # the duck plus the high-pass taking the sub away
    assert _rms_db(out, 2.0, 2.8) == pytest.approx(outside, abs=0.3)


def test_many_windows_stay_one_deterministic_filter(tmp_path: Path) -> None:
    manual = [{"t": 0.5 + 0.9 * i} for i in range(40)]
    win = mix_impacts.build_windows(manual=manual, detected=[], total=40.0)
    chain = mix_impacts.duck_filter(win)
    assert chain == mix_impacts.duck_filter(win) and len(win) == 40
    _render(tmp_path, "sine=f=1000", chain, seconds=2.0)  # ffmpeg accepts a long expression


# =========================================================================== detection on a real bed


def _bed(path: Path, burst_at: float) -> Path:
    """Quiet pink-ish bed with one loud short burst: the shape of a slam over ambience."""
    expr = (f"anoisesrc=d=3:a=0.3:c=pink:r=48000:seed=3,volume=-26dB,"
            f"aeval='val(0)*(1+40*between(t,{burst_at},{burst_at + 0.12}))':c=same")
    res = subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", expr, "-ar", "48000", "-ac", "2",
                          "-c:a", "pcm_f32le", str(path)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    return path


def test_detect_finds_a_transient_in_the_foley_bed(tmp_path: Path) -> None:
    bed = _bed(tmp_path / "bed.wav", 1.5)
    found = mix_impacts.detect_transients(FFMPEG, bed, [], total=3.0, speech_spans=[])
    assert found["ok"] and len(found["onsets"]) == 1
    assert found["onsets"][0]["t"] == pytest.approx(1.5, abs=0.12)


def test_detect_skips_onsets_inside_spoken_lines(tmp_path: Path) -> None:
    bed = _bed(tmp_path / "bed.wav", 1.5)
    found = mix_impacts.detect_transients(FFMPEG, bed, [], total=3.0, speech_spans=[(1.2, 2.4)])
    assert found["ok"] and found["onsets"] == [] and found["skipped_in_speech"] == 1


def test_detect_reports_an_ffmpeg_failure_instead_of_hiding_it(tmp_path: Path) -> None:
    found = mix_impacts.detect_transients(FFMPEG, tmp_path / "missing.wav", [], total=3.0, speech_spans=[])
    assert found["ok"] is False and found["error"]


def test_detect_includes_sfx_cues_placed_on_the_timeline(tmp_path: Path) -> None:
    quiet = tmp_path / "quiet.wav"
    make_wav(quiet, duration=3.0, gain_db=-50.0, freq=200)
    cue = tmp_path / "slam.wav"
    make_wav(cue, duration=0.3, gain_db=-6.0, freq=80)
    found = mix_impacts.detect_transients(FFMPEG, quiet, [(cue, -6.0, 1200)], total=3.0, speech_spans=[])
    assert found["ok"] and [round(o["t"], 1) for o in found["onsets"]] == [1.2]


# =========================================================================== manifest and mix


def _manifest(root: Path) -> dict[str, Any]:
    return read_json(root / "movie.manifest.json")


def _with_impacts(root: Path, impacts: list[dict[str, Any]]) -> None:
    write_json_atomic(root / "movie.manifest.json",
                      {**_manifest(root), "audio": {**_manifest(root)["audio"], "impacts": impacts}})


def test_schema_accepts_impacts_and_rejects_bad_ones(tmp_path: Path) -> None:
    base = _build_project(tmp_path)
    ok = {**base, "audio": {**base["audio"], "impacts": [{"t": 1.0}, {"t": 2.5, "strength": "boom"}]}}
    assert validate_movie_manifest(ok)["ok"], validate_movie_manifest(ok)["issues"]
    assert validate_movie_manifest(base)["ok"]  # optional: absent is fine
    for bad in ([{"t": -1}], [{"t": 1, "strength": "thud"}], [{"strength": "hit"}], [{"t": 1, "extra": 1}], [{"t": 999.0}]):
        res = validate_movie_manifest({**base, "audio": {**base["audio"], "impacts": bad}})
        assert not res["ok"], bad


class Recorder:
    """Wraps movie_mix.run_ffmpeg and remembers every filter graph."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.graphs: list[str] = []
        real = mm.run_ffmpeg

        def run(cmd: list[str], *, timeout: int) -> tuple[bool, str]:
            if "-filter_complex" in cmd:
                self.graphs.append(cmd[cmd.index("-filter_complex") + 1])
            return real(cmd, timeout=timeout)

        monkeypatch.setattr(mm, "run_ffmpeg", run)

    def premix(self) -> str:
        return next(g for g in self.graphs if "sidechaincompress" in g)


def test_movie_mix_ducks_manifest_impacts_and_reports_the_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _build_project(tmp_path)
    _with_impacts(tmp_path, [{"t": 1.0, "strength": "boom"}, {"t": 2.6}])
    rec = Recorder(monkeypatch)
    res = mm.movie_mix(tmp_path)
    assert res["ok"], res
    metrics = res["metrics"]
    assert metrics["impacts_ducked"] is True
    starts = [w["start_sec"] for w in metrics["impact_windows"]]
    assert 1.0 in starts and 2.6 in starts
    boom = next(w for w in metrics["impact_windows"] if w["start_sec"] == 1.0)
    assert boom["duck_db"] == 7.5 and boom["strength"] == "boom" and "manifest" in boom["sources"]
    graph = rec.premix()
    assert re.search(r"\[mus\][^;\[\]]*highpass=f=95[^;\[\]]*\[musd\]", graph)  # only the music bus is touched
    assert "[musd][dlgsc]sidechaincompress" in graph  # dialogue ducking still keys on the dialogue bus
    assert graph.count("eval=frame") == 1  # nothing else (dialogue, native audio, sfx) is gain-shaped
    assert abs(float(metrics["true_peak_dbtp"])) < 100 and metrics["target_lufs"] == -14.0
    assert abs(float(metrics["integrated_lufs"]) - (-14.0)) <= 1.0 and float(metrics["true_peak_dbtp"]) <= -0.5


# The premix filter graph the movie mix built before this feature, captured from the 0.3.2 code on the mini project.
LEGACY_GRAPH = (
    "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[nat];"
    "[0:v]tpad=stop_mode=clone:stop_duration=2.000,trim=duration=6.000,format=yuv420p[vout];"
    "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.00dB,adelay=600|600[dlg1];"
    "[2:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=-6.00dB,adelay=2500|2500[sfx2];"
    "[3:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=-6.00dB[mus3];"
    "[nat][dlg1]amix=inputs=2:duration=longest:normalize=0,apad=whole_dur=6.000,atrim=duration=6.000[dlg];"
    "[mus3]apad=whole_dur=6.000,atrim=duration=6.000[musraw];[musraw]afade=t=out:st=3.000:d=3[mus];"
    "[dlg]asplit=2[dlgo][dlgsc];[mus][dlgsc]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450[duck];"
    "[sfx2]apad=whole_dur=6.000,atrim=duration=6.000[sfx];"
    "[dlgo][duck][sfx]amix=inputs=3:duration=longest:normalize=0,apad=whole_dur=6.000,atrim=duration=6.000[aout]")


def test_duck_impacts_false_keeps_the_old_mix_exactly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The old mix, exactly: the same filter graph as before the feature, and the feature code is never reached.

    (The master file's bytes are not compared: ffmpeg's encode of the old code is itself not always byte-stable.)"""
    _build_project(tmp_path)
    _with_impacts(tmp_path, [{"t": 1.0, "strength": "boom"}])
    monkeypatch.setattr(mix_impacts, "plan_impacts", lambda *a, **k: pytest.fail("detection must not run"))
    rec = Recorder(monkeypatch)
    off = mm.movie_mix(tmp_path, output_rel="exports/off.mp4", duck_impacts=False)
    assert off["ok"], off
    assert rec.premix() == LEGACY_GRAPH
    assert off["metrics"]["impacts_ducked"] is False and off["metrics"]["impact_windows"] == []
    monkeypatch.undo()
    on_rec = Recorder(monkeypatch)
    on = mm.movie_mix(tmp_path, output_rel="exports/on.mp4")
    assert on["ok"] and on_rec.premix() != LEGACY_GRAPH  # and the default really is on


def test_no_music_means_no_ducking_even_with_impacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _build_project(tmp_path)
    m = _manifest(tmp_path)
    write_json_atomic(tmp_path / "movie.manifest.json",
                      {**m, "audio": {**m["audio"], "music_stems": [], "impacts": [{"t": 1.0}]}})
    rec = Recorder(monkeypatch)
    res = mm.movie_mix(tmp_path)
    assert res["ok"], res
    assert "highpass" not in "".join(rec.graphs)
    assert res["metrics"]["impacts_ducked"] is False and res["metrics"]["impact_windows"] == []


def test_dialogue_is_never_ducked_or_stretched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _build_project(tmp_path)
    _with_impacts(tmp_path, [{"t": 0.7, "strength": "boom"}])  # right on the dialogue line
    rec = Recorder(monkeypatch)
    res = mm.movie_mix(tmp_path)
    assert res["ok"], res
    graph = rec.premix()
    dlg_part = [p for p in graph.split(";") if "dlg" in p and "[musd]" not in p and "musraw" not in p]
    assert dlg_part and not any(tok in p for p in dlg_part for tok in ("eval=frame", "atempo", "highpass", "asetrate"))
    assert res["metrics"]["dialogue_files"] == 1


def test_detected_transients_become_windows_in_the_real_mix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _build_project(tmp_path)
    monkeypatch.setattr(mix_impacts, "detect_transients", lambda *a, **k: {
        "ok": True, "onsets": [{"t": 0.4, "strength": "hit", "jump_db": 11.0}], "skipped_in_speech": 0})
    res = mm.movie_mix(tmp_path)
    assert res["ok"], res
    win = res["metrics"]["impact_windows"]
    assert [w["sources"] for w in win] == [["detected"]] and win[0]["start_sec"] == 0.4


def test_detection_failure_is_a_warning_not_a_dead_mix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _build_project(tmp_path)
    _with_impacts(tmp_path, [{"t": 1.0}])
    monkeypatch.setattr(mix_impacts, "detect_transients", lambda *a, **k: {"ok": False, "error": "boom"})
    res = mm.movie_mix(tmp_path)
    assert res["ok"], res
    assert any("impact detection" in w.lower() for w in res["warnings"])
    assert [w["sources"] for w in res["metrics"]["impact_windows"]] == [["manifest"]]


def test_cli_and_mcp_expose_duck_impacts(tmp_path: Path) -> None:
    args = build_parser().parse_args(["movie", "mix", str(tmp_path), "--no-duck-impacts"])
    assert args.duck_impacts is False
    assert build_parser().parse_args(["movie", "mix", str(tmp_path)]).duck_impacts is True
    assert inspect.signature(mcp_server.studio_movie_mix).parameters["duck_impacts"].default is True


# =========================================================================== tab rebinding follows the page the adapter drives


def _tab_gone_runner(calls: list[list[str]]) -> Any:
    replies = iter([
        (1, '{"success": false, "code": "tab_gone", "error": "tab_gone"}'),
        (0, json.dumps({"success": True, "data": {"tabs": [
            {"tabId": "t9", "type": "page", "url": "https://gemini.google.com/app"},
            {"tabId": "t1", "type": "page", "url": "https://flow.google.com/"}]}})),
        (0, '{"success": true, "data": {}}'),
        (0, '{"success": true, "data": {"url": "https://gemini.google.com/app"}}'),
    ])

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd[5:])
        code, out = next(replies)
        return subprocess.CompletedProcess(cmd, code, out, "")

    return run


def test_a_closed_tab_is_rebound_to_the_preferred_host() -> None:
    calls: list[list[str]] = []
    br = AgentBrowser("/bin/ab", 9222, runner=_tab_gone_runner(calls), prefer_host="gemini.google.com")
    assert br.get_url() == "https://gemini.google.com/app"
    assert ["tab", "t9"] in calls and ["tab", "t1"] not in calls
    assert br.with_input_mode("human").prefer_host == "gemini.google.com"
    assert AgentBrowser("/bin/ab", 1).prefer_host == "flow.google.com"  # Flow keeps its own default


def test_empty_prompt_shows_dictate_not_send_so_music_mode_is_read_from_the_chip(gem: FakeGemini, tmp_path: Path) -> None:
    """Antigravity's 0.3.2 test (4 Dec 2026): with an empty prompt Gemini shows Dictate, not a send button, so
    opening Create Music must not wait for the send button; it appears only once the prompt is typed."""
    adapter = make_adapter(gem, tmp_path)
    adapter.open_music()
    assert gem.music_mode and not adapter.present("create_button")
    adapter.fill_prompt("Warm lo-fi")
    assert adapter.present("create_button")


def test_music_already_on_is_not_toggled_off(gem: FakeGemini, tmp_path: Path) -> None:
    gem.music_mode = True
    make_adapter(gem, tmp_path).open_music()
    assert gem.clicked == [] and gem.music_mode
