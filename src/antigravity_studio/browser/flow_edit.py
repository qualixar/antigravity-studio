"""Downloading a clip from its edit page, for Flow builds whose project grid hides the Download button.

Found live (4 Dec 2026): newer Flow builds unmount ``button[aria-label="Download"]`` on the grid until hover, or show it
only on the clip's own page, ``/edit/<uuid>``. When the card for a shot's prompt is on the grid but shows no Download
control, the studio opens that page (by the card's edit link, or by clicking the card), presses the top-bar Download,
chooses the 720p original (or the 360p draft), takes the file Chrome saves, and returns to the project.

The studio never picks a 4K or Upscaled option: those cost credits. If only upscaled options exist, it stops with
``flow_original_unavailable``. The selectors ``edit_download_button`` and ``download_quality_option`` are written from
the live description and not yet proven by a captured run.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from antigravity_studio.browser.agent_browser import AgentBrowser
from antigravity_studio.browser.flow_cards import CARD_MARK_ATTR
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure

EDIT_PATH = "/edit/"
EDIT_OPEN_SEC = 10.0  # how long to wait for the edit page after the card was clicked
EDIT_POLL_SEC = 0.5
MENU_WAIT_SEC = 10.0  # how long the quality menu may take to draw
UPSCALED = re.compile(r"4k|upscal", re.IGNORECASE)
# What a quality label has to say to be the one asked for. 720p is Flow's original size.
WANTED = {"720p": re.compile(r"720p|original", re.IGNORECASE), "360p": re.compile(r"360p", re.IGNORECASE)}
# A marker comment lets a test (or a person reading the call log) recognise the script.
_EDIT_LINK_SCRIPT = (
    "(()=>{/*agstudio-edit-link*/const c=document.querySelector('[" + CARD_MARK_ATTR + "=\"1\"]');if(!c)return '';"
    "const a=c.querySelector('a[href*=\"" + EDIT_PATH + "\"]')||c.closest('a[href*=\"" + EDIT_PATH + "\"]');"
    "return a?a.href:''})()"
)


def original_unavailable(quality: str) -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.POLICY, "flow_original_unavailable",
        f"The clip's page only offers 4K or upscaled downloads, not the {quality} original; the studio blocked them because they cost credits.",
        "Wait for the original to finish rendering, or download it by hand.", {"kind": "human", "reason": "upscale_credits"}))


def _page_changed(name: str) -> StudioError:
    from antigravity_studio.browser.flow import ui_page_changed

    return ui_page_changed([name])


class EditPageMixin:
    """The edit-page download route. Mixed into ``FlowAdapter`` (uses its browser, locators and download collector)."""

    browser: AgentBrowser
    data: dict[str, Any]
    _sleep: Callable[[float], None]
    _clock: Callable[[], float]
    _locator: Callable[..., dict[str, Any] | None]
    click_named: Callable[..., None]
    _click_css: Callable[[str], None]
    _click_and_collect: Callable[..., None]
    _wait_for_any: Callable[..., Any]

    def _download_via_edit_page(self, dest: Path, quality: str) -> None:
        """Open the card's edit page, download there, and go back to the project (also when the download fails)."""
        back = self.browser.get_url()
        self._open_card_edit_page(back)
        try:
            self._edit_page_download(dest, quality)
        except Exception:
            self._return_to(back, quietly=True)  # best effort: the download error is the one to report
            raise
        self._return_to(back, quietly=False)

    def _open_card_edit_page(self, back: str) -> None:
        """Go to the tagged card's edit page: by its link when it has one (same site only), else by clicking the card."""
        href = self._card_edit_link(back)
        if href:
            self.browser.open(href)
            self.browser.guard("edit_page")
            return
        self._click_css(f'[{CARD_MARK_ATTR}="1"]')
        deadline = self._clock() + EDIT_OPEN_SEC
        while EDIT_PATH not in self.browser.get_url():
            if self._clock() >= deadline:
                raise _page_changed("card_edit_link")
            self._sleep(EDIT_POLL_SEC)
        self.browser.guard("edit_page")

    def _card_edit_link(self, current_url: str) -> str:
        reply = self.browser.evaluate(_EDIT_LINK_SCRIPT)
        href = str(reply.get("result", "") if isinstance(reply, dict) else reply or "")
        parts, here = urlparse(href), urlparse(current_url)
        same_site = parts.scheme in ("http", "https") and parts.netloc == here.netloc
        return href if same_site and EDIT_PATH in parts.path else ""

    def _return_to(self, url: str, *, quietly: bool) -> None:
        try:
            self.browser.open(url)
            self.browser.guard("back_to_project")
            self._wait_for_any(("prompt_box",))
        except StudioError:
            if not quietly:
                raise

    def _edit_page_download(self, dest: Path, quality: str) -> None:
        if self._wait_for_any(("edit_download_button",)) is None:
            raise _page_changed("edit_download_button")
        self.click_named("edit_download_button")
        label = self._quality_label(quality)
        self._click_and_collect("download_quality_option", {"value": label}, dest)

    def _quality_label(self, quality: str) -> str:
        """The menu option to press: the one that names the wanted quality and is not 4K or upscaled."""
        spec = self.data["selectors"].get("download_quality_option")
        if not spec:
            raise _page_changed("download_quality_option")
        names = self._menu_options(str(spec["by"]), str(spec["value"]))
        wanted = WANTED[quality]
        allowed = [n for n in names if wanted.search(n) and not UPSCALED.search(n)]
        if allowed:
            return allowed[0]
        if any(UPSCALED.search(n) for n in names):
            raise original_unavailable(quality)
        raise _page_changed("download_quality_option")

    def _menu_options(self, kind: str, value: str) -> list[str]:
        """The labels of the options in the quality menu, waiting a moment for it to draw."""
        deadline = self._clock() + MENU_WAIT_SEC
        while True:
            names = [str(n["name"]) for n in self.browser.find(kind, value) if n.get("name")]
            if names or self._clock() >= deadline:
                return names
            self._sleep(EDIT_POLL_SEC)
