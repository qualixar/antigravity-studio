"""Google Flow adapter for Lane F. Every locator comes from ``flow_selectors.json``; none is written in code.

Default mode is *assisted*: the studio fills everything in and focuses the Generate button, then
returns ``waiting_for_human``; clicking Generate is the human's job. *auto_submit* is opt-in: it
clicks Generate with human-like input, one submit at a time and at least 20 seconds apart.
Downloads take the 720p original (or 360p for drafts) and refuse the 4K upscaled option, which
costs credits.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from antigravity_studio.browser.agent_browser import AgentBrowser, count_of, ref_of
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import project_lock, read_json, utc_now_iso, write_json_atomic
from antigravity_studio.paths import user_data_dir

SELECTORS_FILE = "flow_selectors.json"
MIN_SUBMIT_SPACING_SEC = 20.0
LAST_SUBMIT_FILE = "flow-last-submit.json"
QUALITIES = {"720p": "download_720p", "360p": "download_360p"}
# Controls that are on screen as soon as a Flow project opens; the rest only appear after a clip exists.
ALWAYS_PRESENT = ("prompt_box", "generate_button", "ingredient_input", "model_picker", "aspect_picker", "duration_picker")
REQUIRED = ("prompt_box", "generate_button", "result_card", "download_button", "download_720p")


def selectors_not_captured() -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "flow_selectors_not_captured", "Flow's page controls have not been captured yet, so the studio will not guess.",
        "Run the live capture session with the account owner, then run browser selftest.",
        {"kind": "human", "reason": "capture_flow_selectors"}))


def ui_page_changed(names: list[str]) -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.UI_CHANGED, "ui_changed", f"Flow's page changed: {', '.join(names)}.",
        "The studio stopped before clicking anything; update the selectors or report this.",
        {"kind": "report_bug", "reason": "ui_changed", "names": names}))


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


class FlowAdapter:
    def __init__(
        self, browser: AgentBrowser, selectors: dict[str, Any], *, sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time, state_dir: Path | None = None,
    ) -> None:
        self.browser, self.data = browser, selectors
        self._sleep, self._clock = sleep, clock
        self._state_dir = state_dir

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
        """The element reference for a named locator; UI_CHANGED naming it when Flow no longer has it."""
        ref = ref_of(self._find(name, **fmt))
        if ref is None:
            raise ui_page_changed([name])
        return ref

    # ------------------------------------------------------------------ steps

    def open_project(self, url: str | None = None) -> None:
        self.browser.open(url or str(self.data.get("flow_url", "")))
        self.browser.guard("open")

    def _choose(self, picker: str, option: str, value: str) -> None:
        self.browser.click(self.resolve(picker))
        self.browser.click(self.resolve(option, value=value))

    def set_model(self, model: str) -> None:
        self._choose("model_picker", "model_option", model)

    def set_aspect(self, aspect: str) -> None:
        self._choose("aspect_picker", "aspect_option", aspect)

    def set_duration(self, seconds: int) -> None:
        self._choose("duration_picker", "duration_option", str(seconds))

    def attach_ingredients(self, paths: list[Path]) -> None:
        if paths:
            self.browser.upload(self.resolve("ingredient_input"), list(paths))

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
        remaining = MIN_SUBMIT_SPACING_SEC - (self._clock() - last)
        if remaining > 0:
            self._sleep(remaining)
        return max(0.0, remaining)

    def submit(self, *, auto_submit: bool = False) -> dict[str, Any]:
        """Assisted (default): focus Generate and hand over to the human. auto_submit: click it, politely."""
        self.browser.guard("before_submit")
        if not auto_submit:
            focused = self.focus_generate()
            self.browser.raise_window()
            return {"waiting_for_human": True, "focused": focused,
                    "message": "Everything is filled in. Press Generate in the Chrome window yourself."}
        spacing_dir = self._state_dir or user_data_dir()
        with project_lock(spacing_dir):
            waited = self._wait_for_spacing()
            self.browser.with_input_mode("human").click(self.resolve("generate_button"))
            write_json_atomic(self._spacing_file(), {"at": self._clock(), "at_iso": utc_now_iso()})
        self.browser.guard("after_submit")
        return {"waiting_for_human": False, "submitted": True, "waited_sec": round(waited, 1)}

    # ------------------------------------------------------------------ results

    def result_count(self) -> int:
        return count_of(self._find("result_card")) if self.present("result_card") else 0

    def wait_for_result(self, baseline: int = 0, *, timeout: float = 600.0, poll: float = 5.0) -> int:
        """Poll until there are more result cards than ``baseline``; RETRYABLE on timeout."""
        start = self._clock()
        while True:
            self.browser.guard("waiting")
            now = self.result_count()
            if now > baseline:
                return now
            if self._clock() - start >= timeout:
                raise StudioError(StudioFailure(
                    ErrorClass.RETRYABLE, "flow_result_timeout", "No new clip has appeared in Flow yet.",
                    "Check that Generate was pressed, then run the download step again.",
                    {"kind": "retry_later", "after_sec": 30.0}))
            self._sleep(poll)

    def download_original(self, dest: Path, quality: str = "720p") -> Path:
        """Download the 720p original (or 360p draft) to ``dest``. Refuses the 4K upscaled option."""
        if quality not in QUALITIES:
            raise StudioError(StudioFailure(
                ErrorClass.FIX_INPUT, "flow_quality_blocked",
                f"'{quality}' is not allowed: only 720p originals and 360p drafts are downloaded (4K upscaling costs credits).",
                "Use quality 720p or 360p.", {"kind": "edit_input", "field": "quality"}))
        self.browser.click(self.resolve("download_button"))
        option = QUALITIES[quality]
        if not self.present(option):
            if self.present("download_4k_upscaled"):
                raise StudioError(StudioFailure(
                    ErrorClass.POLICY, "flow_only_upscaled",
                    f"Flow only offers the 4K upscaled download here, not the {quality} original; the studio blocked it because it costs credits.",
                    "Wait for the original to finish rendering, or download it by hand.", {"kind": "human", "reason": "upscale_credits"}))
            raise ui_page_changed([option])
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.browser.download(self.resolve(option), dest)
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
        names = [n for n in ALWAYS_PRESENT if self.data["selectors"].get(n)]
        missing = [n for n in names if not self.present(n)]
        broken = [*status["missing"], *(n for n in missing if n not in status["missing"])]
        if broken:
            raise ui_page_changed(broken)
        return {"ok": True, "ready": True, "status": "ok", "checked": names}
