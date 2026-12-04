"""Gemini Create Music adapter (Lyria 3 Pro on gemini.google.com), modelled on ``flow.FlowAdapter``.

It drives one Gemini tab in the studio Chrome: open Gemini, start Create Music, fill the music prompt, and
either leave Create for the person (assisted, the default) or press it once (auto_submit). It waits for a new
track and takes the file Chrome saves, exactly as Flow downloads do. Every locator comes from
``gemini_music_selectors.json``, which is marked ``verified_live: false`` until a live capture: a control that
is not on the page fails with ``ui_changed`` before anything is clicked, and the studio never guesses.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from antigravity_studio.browser.agent_browser import AgentBrowser, count_of, ref_of
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.score import MUSIC_SUFFIXES

SELECTORS_FILE = "gemini_music_selectors.json"
GEMINI_HOST = "gemini.google.com"
REQUIRED = ("tools_button", "create_music_option", "music_active", "prompt_box", "create_button", "result_track",
            "download_button")
SEND_WAIT_SEC = 10.0  # Gemini swaps Dictate for "Send message" a moment after text is typed
PAGE_READY_SEC = 30.0
PAGE_POLL_SEC = 1.0
COVERED_TRIES = 4
COVERED_WAIT_SEC = 0.7
DOWNLOAD_WAIT_SEC = 120.0
DOWNLOAD_POLL_SEC = 1.0
DOWNLOAD_RECLICK_SEC = 15.0
DOWNLOAD_CLICK_TRIES = 3
MENU_WAIT_SEC = 8.0
RESULT_TIMEOUT_SEC = 600.0
MAX_PROMPT_CHARS = 1800
MIN_LENGTH_SEC, MAX_LENGTH_SEC = 5, 300


def _fix(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def ui_page_changed(names: list[str]) -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.UI_CHANGED, "ui_changed", f"Gemini's page changed: {', '.join(names)}.",
        "The studio stopped before pressing anything; update the selectors or report this.",
        {"kind": "report_bug", "reason": "ui_changed", "names": names}))


def load_selectors(path: Path | None = None) -> dict[str, Any]:
    """Read the selector file (the packaged one by default)."""
    text = (Path(path).read_text(encoding="utf-8") if path else
            resources.files("antigravity_studio.browser").joinpath(SELECTORS_FILE).read_text(encoding="utf-8"))
    raw = json.loads(text)
    if not isinstance(raw, dict) or not isinstance(raw.get("selectors"), dict):
        raise ValueError("gemini music selectors file is malformed")  # noqa: TRY004 - bad file content, not a bad type
    return raw


def compose_prompt(prompt: str, *, instrumental: bool = True, length_sec: int | None = None) -> str:
    """The text for Gemini's prompt bar: the person's prompt plus the vocals and length lines."""
    base = (prompt or "").strip()
    if not base:
        raise _fix("music_prompt_empty", "The music prompt is empty.",
                   "Describe the genre, mood, tempo and language (and the lyrics, if it has a voice).")
    if len(base) > MAX_PROMPT_CHARS:
        raise _fix("music_prompt_too_long", f"The music prompt is {len(base)} characters; the limit is {MAX_PROMPT_CHARS}.",
                   "Shorten the prompt.")
    parts = [base, "Instrumental only, no vocals." if instrumental else "Include sung vocals that fit the lyrics or mood."]
    if length_sec is not None:
        if not MIN_LENGTH_SEC <= int(length_sec) <= MAX_LENGTH_SEC:
            raise _fix("music_length_out_of_range", f"{length_sec} seconds is outside {MIN_LENGTH_SEC} to {MAX_LENGTH_SEC}.",
                       f"Pick a length between {MIN_LENGTH_SEC} and {MAX_LENGTH_SEC} seconds.")
        parts.append(f"Length about {int(length_sec)} seconds.")
    return " ".join(parts)


def _audio_files(folder: Path) -> dict[Path, float]:
    """Finished music files in ``folder`` with their modification times (an absent folder has none)."""
    if not folder.is_dir():
        return {}
    return {p: p.stat().st_mtime for p in folder.iterdir() if p.is_file() and p.suffix.lower() in MUSIC_SUFFIXES}


class GeminiMusicAdapter:
    """Drives one Gemini tab. ``background`` keeps the window where it is; the clock and sleep are injectable."""

    def __init__(
        self, browser: AgentBrowser, selectors: dict[str, Any], *, sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time, download_dir: Path | None = None, background: bool = False,
    ) -> None:
        self.browser, self.data = browser, selectors
        self._sleep, self._clock = sleep, clock
        self._download_dir = download_dir
        self.background = background

    # ------------------------------------------------------------------ locators

    def require_ready(self) -> None:
        missing = [n for n in REQUIRED if not self.data["selectors"].get(n)]
        if missing:
            raise StudioError(StudioFailure(
                ErrorClass.FIX_INPUT, "gemini_music_selectors_missing",
                f"Gemini Create Music controls are not in the selectors file: {', '.join(missing)}.",
                "Update the studio; it will not guess a control.", {"kind": "report_bug", "reason": "selectors_missing"}))

    def _has(self, name: str) -> bool:
        return bool(self.data["selectors"].get(name))

    def _find(self, name: str) -> Any:
        spec = self.data["selectors"].get(name)
        if not spec:
            raise ui_page_changed([name])
        return self.browser.find(str(spec["by"]), str(spec["value"]), name=spec.get("name"))

    def present(self, name: str) -> bool:
        try:
            return count_of(self._find(name)) > 0
        except StudioError as err:
            if err.failure.error_class is ErrorClass.UI_CHANGED and self._has(name):
                return False  # the helper could not see it (same as Flow); a missing locator still raises
            raise

    def resolve(self, name: str) -> str:
        ref = ref_of(self._find(name))
        if ref is None:
            raise ui_page_changed([name])
        return ref

    def click_named(self, name: str) -> None:
        """Click a named control; when a menu still covers it, look it up again and retry."""
        for attempt in range(1, COVERED_TRIES + 1):
            try:
                self.browser.click(self.resolve(name))
                return
            except StudioError as err:
                if err.failure.code != "browser_covered" or attempt == COVERED_TRIES:
                    raise
                self._sleep(COVERED_WAIT_SEC)

    def _wait_for(self, name: str, seconds: float = PAGE_READY_SEC) -> bool:
        deadline = self._clock() + seconds
        while True:
            if self.present(name):
                return True
            if self._clock() >= deadline:
                return False
            self._sleep(PAGE_POLL_SEC)

    # ------------------------------------------------------------------ steps

    def _on_gemini(self) -> bool:
        return GEMINI_HOST in self.browser.get_url()

    def open_music(self) -> None:
        """Be on a Gemini tab with Create Music started (the Create button is on the page)."""
        self.require_ready()
        self.browser.keep_live()
        if not self._on_gemini():
            self.browser.rebind(GEMINI_HOST)  # an open Gemini tab, else a new one
        if not self._on_gemini():
            self.browser.open(str(self.data.get("gemini_url", "")))
        self.browser.guard("open")
        if not self._wait_for("prompt_box"):
            raise ui_page_changed(["prompt_box"])
        # Live (4 Dec 2026): music mode shows a "Deselect Music" chip. The send button is NOT a sign of it: with an
        # empty prompt Gemini shows Dictate there, and "Send message" only appears after text is typed.
        if self.present("music_active"):
            return  # Create Music is already on in this chat
        self.click_named("tools_button")
        if not self._wait_for("create_music_option", MENU_WAIT_SEC):
            raise ui_page_changed(["create_music_option"])
        self.click_named("create_music_option")
        self.browser.guard("create_music")
        if not self._wait_for("music_active", MENU_WAIT_SEC):
            raise ui_page_changed(["music_active"])

    def fill_prompt(self, text: str) -> None:
        """Type the music prompt (already composed by ``compose_prompt``); Gemini then shows its send button."""
        self.browser.fill(self.resolve("prompt_box"), text)
        if not self._wait_for("create_button", SEND_WAIT_SEC):
            raise ui_page_changed(["create_button"])

    def focus_create(self) -> bool:
        spec = self.data["selectors"].get("create_button") or {}
        if not spec.get("name"):
            return False
        script = (
            "(()=>{const n=" + json.dumps(str(spec["name"]).lower()) + ";"
            "const b=[...document.querySelectorAll('button,[role=button]')].find(e=>"
            "((e.getAttribute('aria-label')||e.textContent||'').trim().toLowerCase()===n));"
            "if(b){b.focus();return true}return false})()"
        )
        reply = self.browser.evaluate(script)
        return bool(reply.get("result", reply) if isinstance(reply, dict) else reply)

    def submit(self, *, auto_submit: bool = False) -> dict[str, Any]:
        """Assisted (default): focus Create and hand over to the person. auto_submit: press it once, politely."""
        self.browser.guard("before_submit")
        self.browser.press("Escape")  # close any popover so it cannot cover Create
        if not auto_submit:
            focused = self.focus_create()
            if not self.background:  # a person has to press Create, so they need to see the window
                self.browser.raise_window()
            return {"waiting_for_human": True, "focused": focused,
                    "message": "The music prompt is filled in. Press Create in the Chrome window yourself."}
        human = GeminiMusicAdapter(self.browser.with_input_mode("human"), self.data, sleep=self._sleep,
                                   clock=self._clock, download_dir=self._download_dir)
        human.click_named("create_button")  # exactly one press: a second would spend a second generation
        self.browser.guard("after_submit")
        return {"waiting_for_human": False, "submitted": True}

    # ------------------------------------------------------------------ results

    def result_count(self) -> int:
        return count_of(self._find("result_track")) if self.present("result_track") else 0

    def rendering(self) -> bool:
        """True while Gemini still says it is creating the track."""
        pattern = self.data.get("in_progress_pattern")
        return bool(pattern) and re.search(str(pattern), self.browser.get_text()) is not None

    def wait_for_result(self, baseline: int = 0, *, timeout: float = RESULT_TIMEOUT_SEC, poll: float = 5.0) -> int:
        """Poll until there are more tracks than ``baseline`` and none is still being created; RETRYABLE on timeout."""
        start = self._clock()
        while True:
            self.browser.guard("waiting")
            now = self.result_count()
            if now > baseline and not self.rendering():
                return now
            if self._clock() - start >= timeout:
                raise StudioError(StudioFailure(
                    ErrorClass.RETRYABLE, "gemini_music_timeout", "No new track has appeared in Gemini yet.",
                    "Check that Create was pressed, then run the download step again.",
                    {"kind": "retry_later", "after_sec": 30.0}))
            self._sleep(poll)

    def _downloads(self) -> Path:
        if self._download_dir is None:
            from antigravity_studio.browser import chrome

            self._download_dir = chrome.download_dir()
        return self._download_dir

    def _press_download(self) -> None:
        self.click_named("download_button")
        if self._has("download_audio_option"):  # a menu offers audio or video: take the audio
            if not self._wait_for("download_audio_option", MENU_WAIT_SEC):
                raise ui_page_changed(["download_audio_option"])
            self.click_named("download_audio_option")

    def download_track(self, dest_stem: Path) -> Path:
        """Press Download and move the music file Chrome saves to ``dest_stem`` plus the file's own suffix.

        Like Flow downloads: agent-browser cannot save from an attached Chrome, so Chrome saves into its own
        download folder and the studio waits until a new music file is complete (no .crdownload, same size
        twice). Video files (the album-art download) are never taken."""
        folder = self._downloads()
        before = _audio_files(folder)
        stale = set(folder.glob("*.crdownload")) if folder.is_dir() else set()  # partial files from earlier, not ours
        self._press_download()
        presses, last_press = 1, self._clock()
        deadline = last_press + DOWNLOAD_WAIT_SEC
        sizes: dict[Path, int] = {}
        while True:
            fresh = {p: p.stat().st_size for p, mtime in _audio_files(folder).items() if before.get(p) != mtime}
            done = [p for p, size in fresh.items() if sizes.get(p) == size and size > 0]
            busy = any(p not in stale for p in folder.glob("*.crdownload"))
            if done and not busy:
                newest = max(done, key=lambda p: p.stat().st_mtime)
                target = dest_stem.with_suffix(newest.suffix.lower())
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(newest), str(target))
                return target
            now = self._clock()
            if now >= deadline:
                raise StudioError(StudioFailure(
                    ErrorClass.RETRYABLE, "gemini_music_download_timeout", "Chrome did not finish saving the track in time.",
                    f"Check the Chrome window and the folder {folder}, then run music download again.",
                    {"kind": "retry_later", "after_sec": 30.0}))
            if not fresh and not busy and presses < DOWNLOAD_CLICK_TRIES and now - last_press >= DOWNLOAD_RECLICK_SEC:
                self._press_download()
                presses += 1
                last_press = self._clock()
            sizes = fresh
            self._sleep(DOWNLOAD_POLL_SEC)
