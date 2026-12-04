"""Google Flow adapter for Lane F. Every locator comes from ``flow_selectors.json``; none is written in code.

Default mode is *assisted*: the studio fills everything in and focuses the Generate button, then
returns ``waiting_for_human``; clicking Generate is the human's job. *auto_submit* is opt-in: it
clicks Generate with human-like input, one submit at a time and at least 20 seconds apart.
Downloads take the 720p original (or 360p for drafts) and refuse the 4K upscaled option, which
costs credits. The clip length is read back from the page and checked before Generate is pressed or handed over.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from antigravity_studio.browser.agent_browser import AgentBrowser, count_of, ref_of
from antigravity_studio.browser.flow_cards import CARD_DOWNLOAD_ATTR, CardsMixin
from antigravity_studio.browser.flow_edit import EditPageMixin
from antigravity_studio.browser.flow_frames import FramesMixin, stage_by_content
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure, with_detail
from antigravity_studio.hashing import (
    project_lock,
    read_json,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.paths import user_data_dir

SELECTORS_FILE = "flow_selectors.json"
MIN_SUBMIT_SPACING_SEC = 20.0
PAGE_READY_SEC = 30.0  # Flow is a single-page app: controls appear a few seconds after a navigation
PAGE_POLL_SEC = 1.0
NEW_PROJECT_TRIES = 3
PAGE_SETTLE_SEC = 2.0
COVERED_TRIES = 4
DOWNLOAD_WAIT_SEC = 180.0
DOWNLOAD_POLL_SEC = 1.0
DOWNLOAD_RECLICK_SEC = 15.0
DOWNLOAD_CLICK_TRIES = 3
UPLOAD_READY_SEC = 30.0
UPLOAD_POLL_SEC = 1.0
CAPTURED_FILE_ATTR = "data-agstudio-captured-file"
VIDEO_SUFFIXES = (".mp4", ".mov", ".webm")
COVERED_WAIT_SEC = 0.7
NEW_PROJECT_WAIT_SEC = 12.0
# A control that is about to appear (a popover sliding in): looked up this many times, this far apart, before the
# studio says the page changed. Counted tries, not a clock, so a stubbed sleep in tests never spins.
CONTROL_WAIT_TRIES = 6
CONTROL_POLL_SEC = 0.5
SETTINGS_OPEN_TRIES = 8  # 4 s for the settings popover after one click, then one more click (a dropped first click)
_PAGE_ROLES = ("radio", "menuitem", "button", "slider", "tab")
_PROJECT_ROOT_RE = re.compile(r"^(https?://[^/]+/project/[^/?#]+)[/?#].+$")
LAST_SUBMIT_FILE = "flow-last-submit.json"
# An error from clicking a control that is not there to click: Flow and agent-browser word it several ways.
_NOT_CLICKABLE_RE = re.compile(
    r"not (?:visible|clickable|interactable|attached|enabled)|detached|disabled|hidden|zero (?:size|area)|no longer",
    re.IGNORECASE)
_DISABLED_RE = re.compile(r"\bdisabled\b", re.IGNORECASE)
_SUMMARY_SECONDS_RE = re.compile(r"(?<![\d.])(\d{1,2})\s?s(?:ec)?\b", re.IGNORECASE)
QUALITIES = {"720p": "download_720p", "360p": "download_360p"}
# Controls that are on screen as soon as a Flow project opens; the rest only appear after a clip exists.
ALWAYS_PRESENT = ("prompt_box", "generate_button", "ingredient_button", "settings_trigger")
REQUIRED = ("prompt_box", "generate_button", "settings_trigger", "model_option", "aspect_option", "result_card",
            "download_button")


def selectors_not_captured() -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "flow_selectors_not_captured", "Flow's page controls have not been captured yet, so the studio will not guess.",
        "Run the live capture session with the account owner, then run browser selftest.",
        {"kind": "human", "reason": "capture_flow_selectors"}))


def ui_page_changed(names: list[str], detail: str = "") -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.UI_CHANGED, "ui_changed", f"Flow's page changed: {', '.join(names)}.",
        "The studio stopped before clicking anything; update the selectors or report this.",
        {"kind": "report_bug", "reason": "ui_changed", "names": names}, detail=detail))


def page_controls(browser: AgentBrowser, limit: int = 40) -> str:
    """The page address and the controls on it (role "name"), for a ui_changed detail. Never raises: a failure
    to describe the page must not hide the failure being described."""
    try:
        url = browser.get_url()
        snap = browser.snapshot()
        refs = snap.get("refs", {}) if isinstance(snap, dict) else {}
        seen = [f'{n.get("role")} "{str(n.get("name", ""))[:40]}"' for n in refs.values()
                if isinstance(n, dict) and n.get("role") in _PAGE_ROLES]
        return f"url={url}; controls: " + ", ".join(dict.fromkeys(seen[:limit]))
    except Exception as exc:  # noqa: BLE001 - only describing the page; the caller's error is the real one
        return f"page could not be read ({type(exc).__name__})"


def duration_not_set(shown: int | None, wanted: int) -> StudioError:
    """The clip length on Flow's page is not the one this shot needs. Nothing has been submitted."""
    message = (f"Flow still shows {shown}s, not the {wanted}s this shot needs; nothing was submitted." if shown is not None
               else f"Flow's Length control could not be read back, so the studio cannot confirm the {wanted}s this shot "
                    "needs; nothing was submitted.")
    return StudioError(StudioFailure(
        ErrorClass.RETRYABLE, "flow_duration_not_set", message,
        "The studio sets the length again on a retry; if it keeps failing, set Length by hand in Flow's settings.",
        {"kind": "retry_later", "after_sec": 5.0}))


def _nothing_to_click(err: StudioError) -> bool:
    """True when a click failed because the control was not there or not clickable (not for any other failure)."""
    failure = err.failure
    if failure.error_class is ErrorClass.UI_CHANGED:
        return True
    return failure.code == "browser_error" and _NOT_CLICKABLE_RE.search(failure.detail or "") is not None


def load_selectors(path: Path | None = None) -> dict[str, Any]:
    """Read the selector file (packaged one by default)."""
    text = (Path(path).read_text(encoding="utf-8") if path else
            resources.files("antigravity_studio.browser").joinpath(SELECTORS_FILE).read_text(encoding="utf-8"))
    raw = json.loads(text)
    if not isinstance(raw, dict) or not isinstance(raw.get("selectors"), dict):
        raise ValueError("flow selectors file is malformed")  # noqa: TRY004 - bad file content, not a bad type
    return raw


def selectors_status(data: dict[str, Any]) -> dict[str, Any]:
    """{'captured': bool, 'missing': [names with no locator]}."""
    chosen = data["selectors"]
    return {"captured": data.get("captured_on") is not None, "missing": [n for n in REQUIRED if not chosen.get(n)]}


class FlowAdapter(CardsMixin, FramesMixin, EditPageMixin):
    """Drives one Flow tab. ``background`` keeps the window where it is (auto-submit runs); ``spacing_sec`` is the
    least time between two submits (never below ``MIN_SUBMIT_SPACING_SEC``)."""

    def __init__(
        self, browser: AgentBrowser, selectors: dict[str, Any], *, sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time, state_dir: Path | None = None, download_dir: Path | None = None,
        background: bool = False, spacing_sec: float = MIN_SUBMIT_SPACING_SEC,
    ) -> None:
        self.browser, self.data = browser, selectors
        self._sleep, self._clock = sleep, clock
        self._state_dir = state_dir
        self._download_dir = download_dir
        self.background = background
        self.spacing_sec = max(MIN_SUBMIT_SPACING_SEC, float(spacing_sec))
        self._expected_seconds: int | None = None  # the length set_duration last asked for; checked again before Generate
        self.last_download_route: str | None = None  # "grid" or "edit_page": how the last download got its file

    # ------------------------------------------------------------------ locators

    def require_captured(self) -> None:
        status = selectors_status(self.data)
        if not status["captured"] or status["missing"]:
            raise selectors_not_captured()

    def _locator(self, name: str, **fmt: str) -> dict[str, Any] | None:
        spec = self.data["selectors"].get(name)
        if not spec:
            return None
        return {k: (v.format(**fmt) if isinstance(v, str) else v) for k, v in spec.items()}

    def _find(self, name: str, **fmt: str) -> Any:
        spec = self._locator(name, **fmt)
        if spec is None:
            raise selectors_not_captured()
        return self.browser.find(str(spec["by"]), str(spec["value"]), name=spec.get("name"))

    def present(self, name: str, **fmt: str) -> bool:
        try:
            return count_of(self._find(name, **fmt)) > 0
        except StudioError as err:
            if err.failure.error_class is ErrorClass.UI_CHANGED:
                return False
            raise

    def resolve(self, name: str, **fmt: str) -> str:
        """The element reference for a named locator; UI_CHANGED naming it (and what the page shows instead) when
        Flow no longer has it."""
        ref = ref_of(self._find(name, **fmt))
        if ref is None:
            wanted = self._locator(name, **fmt) or {}
            raise ui_page_changed([name], f'wanted {wanted.get("value")} "{wanted.get("name") or ""}"; '
                                          + page_controls(self.browser))
        return ref

    def _await(self, name: str, tries: int = CONTROL_WAIT_TRIES, **fmt: str) -> bool:
        """True once ``name`` is on the page, looking up to ``tries`` times ``CONTROL_POLL_SEC`` apart."""
        for attempt in range(tries):
            if self.present(name, **fmt):
                return True
            if attempt < tries - 1:
                self._sleep(CONTROL_POLL_SEC)
        return False

    # ------------------------------------------------------------------ steps

    def open_project(self, url: str | None = None) -> None:
        """Stay on the Flow project that is already open; otherwise open Flow and start a new project.

        Pre-release review HIGH 10: opening flow_url every time left the user's project for Flow's home
        page, which has no prompt box.
        """
        self.browser.keep_live()
        here = self.browser.get_url()
        inner = _PROJECT_ROOT_RE.match(here) if url is None else None
        if inner:  # a clip's /edit/<id> page (or any page inside the project) has no settings: go to the project
            self.browser.open(inner.group(1))
            here = inner.group(1)
        if url is None and "/project/" in here:
            self.browser.guard("open")
            self._wait_for_any(("prompt_box",))
            return
        self.browser.open(url or str(self.data.get("flow_url", "")))
        self.browser.guard("open")
        found = self._wait_for_any(("prompt_box", "new_project") if self._has("new_project") else ("prompt_box",))
        if found == "new_project":
            self._sleep(PAGE_SETTLE_SEC)  # let Flow wire its buttons, so the first click is not dropped
            self._start_new_project()

    def _start_new_project(self) -> None:
        """Click New project until Flow opens one. Found live (3 Dec 2026): a click in the first second after the
        home page draws is dropped (Flow has not wired its buttons yet), so re-click only when nothing opened."""
        for _attempt in range(NEW_PROJECT_TRIES):
            self.browser.click(self.resolve("new_project"))
            self.browser.guard("new_project")
            if self._wait_for_any(("prompt_box",), NEW_PROJECT_WAIT_SEC, project_url=True):
                self._wait_for_any(("prompt_box",))
                return

    def _wait_for_any(self, names: tuple[str, ...], seconds: float = PAGE_READY_SEC,
                      *, project_url: bool = False) -> str | None:
        """The first of ``names`` on the page, waiting up to ``seconds`` (found live, 3 Dec 2026: Flow draws its
        controls seconds after a navigation). With ``project_url`` a project address also counts ("project_url").
        None when nothing appears; the caller's checks then name what is missing."""
        deadline = self._clock() + seconds
        while True:
            for name in names:
                if self.present(name):
                    return name
            if project_url and "/project/" in self.browser.get_url():
                return "project_url"
            if self._clock() >= deadline:
                return None
            self._sleep(PAGE_POLL_SEC)

    def _has(self, name: str) -> bool:
        return bool(self.data["selectors"].get(name))

    def close_menus(self) -> None:
        """Close any menu or popover left open (found live, 3 Dec 2026: a model menu left open by an earlier run
        covered the settings, and every click landed on it). Escape twice: the menu, then the popover."""
        for _ in range(2):
            self.browser.press("Escape")

    def _settings_open(self) -> bool:
        if self._has("model_picker") and self.present("model_picker"):
            return True
        return self._has("mode_option") and self.present("mode_option", value="Video")

    def _ensure_settings(self) -> None:
        """Flow keeps mode, aspect, model, resolution, length and count in one popover behind a trigger.

        Antigravity's 0.3.2 test (4 Dec 2026) saw the next step miss the popover's Video choice. Open counts when
        either the model picker or the Video choice is showing (so an open popover is never clicked shut), the
        popover gets time to slide in, and a click Flow dropped is made once more. If it still is not there, the
        next lookup names what is missing and what the page shows."""
        if not self._has("settings_trigger") or self._settings_open():
            return
        for _click in range(2):
            self.click_named("settings_trigger")
            for _look in range(SETTINGS_OPEN_TRIES):
                self._sleep(CONTROL_POLL_SEC)
                if self._settings_open():
                    return

    def _choose(self, picker: str, option: str, value: str) -> None:
        self._ensure_settings()
        if self._has(picker):
            self.click_named(picker)
        self.click_named(option, value=value)

    def click_named(self, name: str, **fmt: str) -> None:
        """Click a named control; when an opening menu still covers it, look it up again and retry.

        Found live (3 Dec 2026): Flow's menus slide in, and a click in that moment lands on the overlay."""
        self._await(name, **fmt)  # a control in a menu that is still sliding in: give it a moment
        for attempt in range(1, COVERED_TRIES + 1):
            try:
                self.browser.click(self.resolve(name, **fmt))
                return
            except StudioError as err:
                # Live retest (4 Dec 2026): right after a project opens Flow keeps its controls disabled for a moment.
                waiting = err.failure.code == "browser_covered" or _DISABLED_RE.search(err.failure.detail or "")
                if not waiting or attempt == COVERED_TRIES:
                    raise StudioError(with_detail(err.failure, f"control: {name}")) from err
                self._sleep(COVERED_WAIT_SEC)

    def set_mode(self, mode: str = "Video") -> None:
        """Image or Video generation."""
        self._choose("mode_picker", "mode_option", mode)

    def set_reference_mode(self, mode: str = "Ingredients") -> None:
        """Ingredients (reference images) or Frames (start/end frames)."""
        self._choose("reference_mode_picker", "reference_mode_option", mode)

    def set_model(self, model: str) -> None:
        self._choose("model_picker", "model_option", model)

    def set_aspect(self, aspect: str) -> None:
        self._choose("aspect_picker", "aspect_option", aspect)

    def set_resolution(self, resolution: str = "720p") -> None:
        self._choose("resolution_picker", "resolution_option", resolution)

    def set_count(self, count: int = 1) -> None:
        self._choose("count_picker", "count_option", f"x{int(count)}")

    def set_duration(self, seconds: int) -> None:
        """Flow's length control is a range slider (verified 3 Dec: 0..12 = 3..15 s); older pages used options."""
        spec = self._locator("duration_slider")
        if spec is None:
            self._expected_seconds = None  # an options page has no slider to read back
            self._choose("duration_picker", "duration_option", str(seconds))
            return
        low, high = int(spec.get("min_seconds", 3)), int(spec.get("max_seconds", 15))
        if not low <= int(seconds) <= high:
            raise StudioError(StudioFailure(
                ErrorClass.FIX_INPUT, "flow_duration_out_of_range", f"Flow clips are {low} to {high} seconds; {seconds} was asked for.",
                f"Pick a length between {low} and {high} seconds.", {"kind": "edit_input", "field": "duration_sec"}))
        self._ensure_settings()
        label = json.dumps(str(spec["name"]))
        script = (
            "(()=>{const s=document.querySelector('input[type=range][aria-label='+JSON.stringify(" + label + ")+']');"
            "if(!s)return false;const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;"
            f"set.call(s,'{int(seconds) - low}');s.dispatchEvent(new Event('input',{{bubbles:true}}));"
            "s.dispatchEvent(new Event('change',{bubbles:true}));return true})()"
        )
        reply = self.browser.evaluate(script)
        if not bool(reply.get("result", reply) if isinstance(reply, dict) else reply):
            raise ui_page_changed(["duration_slider"])
        self._expected_seconds = int(seconds)
        self.verify_duration()

    def verify_duration(self) -> None:
        """Read the Length slider (and the settings summary, when it shows seconds) back from the page and fail closed
        with ``flow_duration_not_set`` unless it equals what ``set_duration`` asked for. Nothing is submitted then.

        Run right after setting it, and again just before Generate is pressed or handed over (live, 4 Dec 2026: a clip
        was made at the wrong length). Does nothing when no length was set or the page has no slider."""
        wanted, spec = self._expected_seconds, self._locator("duration_slider")
        if wanted is None or spec is None:
            return
        self._ensure_settings()
        low = int(spec.get("min_seconds", 3))
        slider, summary = self._read_length(str(spec["name"]), low)
        if slider is None or slider != wanted:
            raise duration_not_set(slider, wanted)
        if summary is not None and summary != wanted:
            raise duration_not_set(summary, wanted)

    def _read_length(self, label: str, low: int) -> tuple[int | None, int | None]:
        """(seconds on the slider, seconds the settings summary shows); None for whatever cannot be read."""
        trigger = self._locator("settings_trigger") or {}
        script = (
            "(()=>{/*agstudio-length-readback*/const s=document.querySelector('input[type=range][aria-label='+JSON.stringify("
            + json.dumps(label) + ")+']');if(!s)return null;const t=document.querySelector('[aria-label='+JSON.stringify("
            + json.dumps(str(trigger.get("name") or "")) + ")+']');const v=Number(s.value);"
            "return {value:Number.isFinite(v)?v:null,summary:t?(t.textContent||''):''}})()"
        )
        reply = self.browser.evaluate(script)
        read = reply.get("result", reply) if isinstance(reply, dict) else reply
        if not isinstance(read, dict) or not isinstance(read.get("value"), int | float):
            return None, None
        shown = {int(m) for m in _SUMMARY_SECONDS_RE.findall(str(read.get("summary") or ""))}
        return int(read["value"]) + low, (shown.pop() if len(shown) == 1 else None)

    def configure_video(self, *, model: str, aspect: str, seconds: int, resolution: str = "720p",
                        reference_mode: str = "Ingredients") -> None:
        """Every generation setting Flow needs for one clip, using only captured locators."""
        self.close_menus()
        self.set_mode("Video")
        if self._has("reference_mode_option"):
            self.set_reference_mode(reference_mode)
        self.set_aspect(aspect)
        self.set_model(model)
        if self._has("resolution_option"):
            self.set_resolution(resolution)
        self.set_duration(seconds)
        if self._has("count_option"):
            self.set_count(1)  # one take per submit: never spend credits on extra variants silently

    def add_library_ingredients(self, names: list[str]) -> None:
        """Pin assets already in the Flow library (for example a saved avatar) to the prompt."""
        for asset in names:
            self.browser.click(self.resolve("ingredient_button"))
            if self._has("ingredient_search"):
                self.browser.fill(self.resolve("ingredient_search"), asset)
            self.browser.click(self.resolve("ingredient_option", value=asset))
            if self._has("ingredient_confirm") and self.present("ingredient_confirm"):
                self.browser.click(self.resolve("ingredient_confirm"))

    def clear_prompt(self) -> None:
        """Collapse and clear the floating prompt bar so leftover ingredients never stack and it never covers Download."""
        if not (self._has("clear_prompt") and self.present("clear_prompt")):
            return
        if self._prompt_state() == "clear":
            return  # live (4 Dec 2026): clicking Clear on an empty prompt failed the whole download
        try:
            self.click_named("clear_prompt")
        except StudioError as err:
            if not _nothing_to_click(err):
                raise
            return  # Flow has nothing to clear: the prompt is already clear
        self._sleep(0.3)

    def _prompt_state(self) -> str:
        """``clear`` when the prompt box is empty and no ingredient thumbnail sits in the prompt bar; ``filled`` when
        either is not; ``unknown`` when the page cannot say (the caller then clears as before). The thumbnail test
        (img, video, canvas inside the bar that holds both the box and Generate) is not yet proven on a live page."""
        box, go = self._locator("prompt_box") or {}, self._locator("generate_button") or {}
        script = (
            "(()=>{/*agstudio-prompt-state*/const want=" + json.dumps(str(box.get("name") or "")) + ",go="
            + json.dumps(str(go.get("name") or "")) + ";const lab=e=>(e.getAttribute('aria-label')||'').trim();"
            "const b=[...document.querySelectorAll('textarea,input,[role=textbox]')].find(e=>lab(e)===want);"
            "if(!b)return 'unknown';if(((b.value!==undefined?b.value:b.textContent)||'').trim())return 'filled';"
            "let bar=b.parentElement;while(bar&&![...bar.querySelectorAll('button')].some(e=>lab(e)===go))bar=bar.parentElement;"
            "if(!bar)return 'unknown';return bar.querySelector('img,video,canvas')?'filled':'clear'})()"
        )
        reply = self.browser.evaluate(script)
        return str(reply.get("result", reply) if isinstance(reply, dict) else reply)

    def attach_ingredients(self, paths: list[Path]) -> list[Path]:
        """Upload reference files and pin them to the prompt; returns any files left for the human to drop in.

        Each file is uploaded under a name made from its SHA-256 (``agstudio-<hash>.png``), so a match in the
        Flow library always means the same picture: a different "front.png" uploaded for another project can
        never be pinned by mistake (Claude's audit of Antigravity's 0.3.1 fix, 3 Dec 2026)."""
        if not paths:
            return []
        if self._has("ingredient_input"):
            self.browser.upload(self.resolve("ingredient_input"), list(paths))
            return []
        if not self._has("ingredient_upload_button"):
            return list(paths)
        stage = Path(tempfile.mkdtemp(prefix="agstudio-flow-refs-"))
        try:
            staged = stage_by_content(paths, stage)
            self.clear_prompt()
            self._open_ingredients()
            missing = [s for s in staged if not self.present("ingredient_option", value=s.name)]
            if missing:
                self._upload_through_picker(missing)
            left = [staged[s] for s in staged if not self._pin(s.name)]
            if self.present("ingredient_upload_button"):
                self.close_menus()
            return left
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def _open_ingredients(self, opener: str = "ingredient_button") -> None:
        if not self.present("ingredient_upload_button"):
            self.click_named(opener)
            self._wait_for_any(("ingredient_upload_button",), 10.0)

    def _upload_through_picker(self, files: list[Path]) -> None:
        """Flow's Upload media opens the system file dialog. The page's file input is caught before the dialog
        opens and given the files directly (what a browser driver's set-files does); the hook is always undone."""
        hook = (
            f"(()=>{{document.querySelectorAll('input[{CAPTURED_FILE_ATTR}]').forEach(e=>e.remove());"
            "window.__agOrigInputClick=HTMLInputElement.prototype.click;"
            "HTMLInputElement.prototype.click=function(){"
            f"if(this.type==='file'){{this.setAttribute('{CAPTURED_FILE_ATTR}','1');"
            "if(!this.isConnected)document.body.appendChild(this);return;}"
            "return window.__agOrigInputClick.apply(this,arguments);};return true})()"
        )
        restore = (
            f"(()=>{{if(window.__agOrigInputClick){{HTMLInputElement.prototype.click=window.__agOrigInputClick;"
            f"delete window.__agOrigInputClick;}}document.querySelectorAll('input[{CAPTURED_FILE_ATTR}]')"
            ".forEach(e=>e.removeAttribute('" + CAPTURED_FILE_ATTR + "'));return true})()"
        )
        self.browser.evaluate(hook)
        try:
            self.click_named("ingredient_upload_button")
            self._sleep(0.4)
            self.browser.upload(f'input[{CAPTURED_FILE_ATTR}="1"]', files)
        finally:
            self.browser.evaluate(restore)

    def _pin(self, name: str, opener: str = "ingredient_button") -> bool:
        """Wait for an uploaded file to show in the library and add it to the prompt; False when it never shows.

        ``opener`` is the control that opens the picker again if it closed (a frame slot in Frames mode)."""
        self._open_ingredients(opener)
        deadline = self._clock() + UPLOAD_READY_SEC
        while not self.present("ingredient_option", value=name):
            if self._clock() >= deadline:
                return False
            self._sleep(UPLOAD_POLL_SEC)
        self.click_named("ingredient_option", value=name)
        self._sleep(0.5)
        if self._has("ingredient_confirm") and self.present("ingredient_confirm"):
            for _ in range(5):
                self.click_named("ingredient_confirm")
                self._sleep(1.0)
                if not self.present("ingredient_upload_button"):
                    break
                self._sleep(0.5)
        return True

    def fill_prompt(self, text: str) -> None:
        """Type the prompt. The caller passes the prompt that already passed the Gate 1B lint."""
        self.browser.fill(self.resolve("prompt_box"), text)

    # ------------------------------------------------------------------ submit

    def focus_generate(self) -> bool:
        spec = self._locator("generate_button")
        if spec is None or not spec.get("name"):
            return False
        script = (
            "(()=>{const n=" + json.dumps(str(spec["name"]).lower()) + ";"
            "const b=[...document.querySelectorAll('button,[role=button]')].find(e=>"
            "((e.getAttribute('aria-label')||e.textContent||'').trim().toLowerCase()===n));"
            "if(b){b.focus();return true}return false})()"
        )
        reply = self.browser.evaluate(script)
        return bool(reply.get("result", reply) if isinstance(reply, dict) else reply)

    def _spacing_file(self) -> Path:
        return (self._state_dir or user_data_dir()) / LAST_SUBMIT_FILE

    def _wait_for_spacing(self) -> float:
        try:
            last = float(read_json(self._spacing_file()).get("at", 0.0))
        except (OSError, ValueError, json.JSONDecodeError, AttributeError):
            last = 0.0
        remaining = self.spacing_sec - (self._clock() - last)
        if remaining > 0:
            self._sleep(remaining)
        return max(0.0, remaining)

    def submit(self, *, auto_submit: bool = False) -> dict[str, Any]:
        """Assisted (default): focus Generate and hand over to the human. auto_submit: click it, politely."""
        self.browser.guard("before_submit")
        self.verify_duration()  # the length on the page must still be the one this shot needs; fails closed otherwise
        self.browser.press("Escape")  # close the settings popover so it cannot cover Generate
        if not auto_submit:
            focused = self.focus_generate()
            if not self.background:  # a person has to press Generate, so they need to see the window
                self.browser.raise_window()
            return {"waiting_for_human": True, "focused": focused,
                    "message": "Everything is filled in. Press Generate in the Chrome window yourself."}
        spacing_dir = self._state_dir or user_data_dir()
        with project_lock(spacing_dir):
            waited = self._wait_for_spacing()
            human = FlowAdapter(self.browser.with_input_mode("human"), self.data, sleep=self._sleep, clock=self._clock)
            human.click_named("generate_button")
            write_json_atomic(self._spacing_file(), {"at": self._clock(), "at_iso": utc_now_iso()})
        self.browser.guard("after_submit")
        return {"waiting_for_human": False, "submitted": True, "waited_sec": round(waited, 1)}

    # ------------------------------------------------------------------ results

    def result_count(self) -> int:
        return count_of(self._find("result_card")) if self.present("result_card") else 0

    def rendering(self) -> bool:
        """True while Flow still shows a progress percentage on a card (cards get buttons before they finish)."""
        pattern = self.data.get("in_progress_pattern")
        return bool(pattern) and re.search(str(pattern), self.browser.get_text()) is not None

    def wait_for_result(self, baseline: int = 0, *, timeout: float = 600.0, poll: float = 5.0) -> int:
        """Poll until there are more result cards than ``baseline``; RETRYABLE on timeout."""
        start = self._clock()
        while True:
            self.browser.guard("waiting")
            now = self.result_count()
            if now > baseline and not self.rendering():
                return now
            if self._clock() - start >= timeout:
                raise StudioError(StudioFailure(
                    ErrorClass.RETRYABLE, "flow_result_timeout", "No new clip has appeared in Flow yet.",
                    "Check that Generate was pressed, then run the download step again.",
                    {"kind": "retry_later", "after_sec": 30.0}))
            self._sleep(poll)

    def download_original(self, dest: Path, quality: str = "720p", *, prompt: str | None = None) -> Path:
        """Download the 720p original (or 360p draft) to ``dest``. Refuses the 4K upscaled option.

        With ``prompt`` the clip is the card that shows this shot's prompt (found live, 3 Dec 2026: uploaded
        reference images carry Download buttons too, and card order differs between Flow views, so "the first
        Download button" could be a cast photo or another shot's clip)."""
        if quality not in QUALITIES:
            raise StudioError(StudioFailure(
                ErrorClass.FIX_INPUT, "flow_quality_blocked",
                f"'{quality}' is not allowed: only 720p originals and 360p drafts are downloaded (4K upscaling costs credits).",
                "Use quality 720p or 360p.", {"kind": "edit_input", "field": "quality"}))
        option = QUALITIES[quality]
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.last_download_route = None
        if not self._has(option):
            # Live Flow (3 Dec 2026): Download saves the generated original directly, with no quality menu.
            if quality != "720p":
                raise StudioError(StudioFailure(
                    ErrorClass.FIX_INPUT, "flow_quality_unavailable", f"This Flow page offers no {quality} download, only the original.",
                    "Use quality 720p (the original).", {"kind": "edit_input", "field": "quality"}))
            self.close_menus()
            self.clear_prompt()
            return self._download_direct(dest, prompt)
        return self._download_with_menu(dest, quality, option, prompt)

    def _download_direct(self, dest: Path, prompt: str | None) -> Path:
        """Download saves the original at once. With a prompt: the card's own button, or the clip's edit page when
        the grid shows the card without one."""
        if prompt:
            if self._mark_card_download(prompt) == "nodownload":
                return self._download_from_edit_page(dest, "720p")
            self._click_and_collect("download_button", {}, dest, css=f'[{CARD_DOWNLOAD_ATTR}="1"]')
        else:
            self.browser.evaluate(
                '(()=>{const b=document.querySelector(\'button[aria-label="Download"]\');'
                "if(b)b.scrollIntoView({block:'start'});return true})()"
            )
            self._click_and_collect("download_button", {}, dest)
        self.last_download_route = "grid"
        return self._check_download(dest)

    def _download_with_menu(self, dest: Path, quality: str, option: str, prompt: str | None) -> Path:
        """Older Flow pages open a quality menu from the Download button; the studio picks the original from it."""
        if prompt:
            if self._mark_card_download(prompt) == "nodownload":
                return self._download_from_edit_page(dest, quality)
            self._click_css(f'[{CARD_DOWNLOAD_ATTR}="1"]')
        else:
            self.click_named("download_button")
        if not self.present(option):
            if self.present("download_4k_upscaled"):
                raise StudioError(StudioFailure(
                    ErrorClass.POLICY, "flow_only_upscaled",
                    f"Flow only offers the 4K upscaled download here, not the {quality} original; the studio blocked it because it costs credits.",
                    "Wait for the original to finish rendering, or download it by hand.", {"kind": "human", "reason": "upscale_credits"}))
            raise ui_page_changed([option])
        self._click_and_collect(option, {}, dest)
        self.last_download_route = "grid"
        return self._check_download(dest)

    def _download_from_edit_page(self, dest: Path, quality: str) -> Path:
        self._download_via_edit_page(dest, quality)
        self.last_download_route = "edit_page"
        return self._check_download(dest)

    def _downloads(self) -> Path:
        if self._download_dir is None:
            from antigravity_studio.browser import chrome

            self._download_dir = chrome.download_dir()
        return self._download_dir

    def _click_css(self, css: str) -> None:
        for attempt in range(1, COVERED_TRIES + 1):
            try:
                self.browser.click(css)
                return
            except StudioError as err:
                if err.failure.code != "browser_covered" or attempt == COVERED_TRIES:
                    raise
                self._sleep(COVERED_WAIT_SEC)

    def _click_and_collect(self, name: str, fmt: dict[str, str], dest: Path, *, css: str | None = None) -> None:
        """Click a download control the way a person does and take the file Chrome saves.

        Found live (3 Dec 2026): agent-browser cannot save downloads from a Chrome it attached to, so the studio
        lets Chrome save into its own download folder, waits until the new video is complete (no .crdownload,
        same size twice), and moves it to ``dest``."""
        folder = self._downloads()
        before = _videos(folder)
        (self._click_css(css) if css else self.click_named(name, **fmt))
        clicks = 1
        last_click = self._clock()
        deadline = last_click + DOWNLOAD_WAIT_SEC
        sizes: dict[Path, int] = {}
        while True:
            fresh = {p: p.stat().st_size for p, mtime in _videos(folder).items() if before.get(p) != mtime}
            busy = any(folder.glob("*.crdownload"))
            done = [p for p, size in fresh.items() if sizes.get(p) == size]  # an empty file is judged after the move
            if done and not busy:
                newest = max(done, key=lambda p: p.stat().st_mtime)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(newest), str(dest))
                return
            now = self._clock()
            if now >= deadline:
                raise StudioError(StudioFailure(
                    ErrorClass.RETRYABLE, "flow_download_timeout", "Chrome did not finish saving the clip in time.",
                    f"Check the Chrome window and the folder {folder}, then run flow download again.",
                    {"kind": "retry_later", "after_sec": 30.0}))
            if not fresh and not busy and clicks < DOWNLOAD_CLICK_TRIES and (now - last_click) >= DOWNLOAD_RECLICK_SEC:
                (self._click_css(css) if css else self.click_named(name, **fmt))
                clicks += 1
                last_click = self._clock()
            sizes = fresh
            self._sleep(DOWNLOAD_POLL_SEC)

    def _check_download(self, dest: Path) -> Path:
        if not dest.is_file() or dest.stat().st_size == 0:
            raise StudioError(StudioFailure(
                ErrorClass.RETRYABLE, "flow_download_empty", "The download did not produce a file.",
                "The studio will try the download again.", {"kind": "retry_later", "after_sec": 10.0}))
        return dest

    # ------------------------------------------------------------------ selftest

    def selftest(self) -> dict[str, Any]:
        status = selectors_status(self.data)
        if not status["captured"]:
            return {"ok": True, "ready": False, "status": "not_captured",
                    "message": "Flow selectors are not captured yet; nothing was checked."}
        # Found live (3 Dec 2026): right after sign-in the tab sits on Flow's home page, which has no prompt
        # box. Enter a project first, exactly as generate does, so the check is about Flow and not the tab.
        if status["missing"]:
            raise ui_page_changed(list(status["missing"]))
        was_in_project = "/project/" in self.browser.get_url()
        self.open_project()
        names = [n for n in ALWAYS_PRESENT if self.data["selectors"].get(n)]
        missing = [n for n in names if not self.present(n)]
        broken = [*status["missing"], *(n for n in missing if n not in status["missing"])]
        if broken:
            raise ui_page_changed(broken)
        return {"ok": True, "ready": True, "status": "ok", "checked": names, "opened_new_project": not was_in_project}


def _videos(folder: Path) -> dict[Path, float]:
    """Finished video files in ``folder`` with their modification times (an absent folder has none)."""
    if not folder.is_dir():
        return {}
    return {p: p.stat().st_mtime for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES}
