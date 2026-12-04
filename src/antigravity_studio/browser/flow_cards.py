"""Finding one shot's result card on Flow's results list, and the Download button inside it.

Flow draws its results in a virtual scroller (``cdk-virtual-scroll-viewport``): only the cards on screen exist
in the page, so a card further down is simply not there until the list is scrolled. The lookup therefore runs a
small page script in steps (look, scroll to the top, then scroll down), bounded to ``MAX_CARD_STEPS``. The script
matches the Download button by its exact label, and tells a card that shows a Retry control (Flow could not make
that clip) from one that is merely missing, so a failed generation is reported at once instead of after a timeout.

Newer Flow builds draw a card's Download control only on hover, or only on the clip's edit page. A card that matches
the prompt but shows neither Download nor Retry is tagged with ``CARD_MARK_ATTR`` and reported as ``nodownload``; the
caller hovers it and looks again, then falls back to the edit page (see ``flow_edit``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from antigravity_studio.browser.agent_browser import AgentBrowser
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure

CARD_DOWNLOAD_ATTR = "data-agstudio-download"
CARD_MARK_ATTR = "data-agstudio-card"  # the card itself, when it has no Download control
MAX_CARD_STEPS = 12
CARD_SCROLL_SETTLE_SEC = 0.4  # the scroller draws newly visible cards a moment after it moves
DEFAULT_DOWNLOAD_LABEL = "Download"
DEFAULT_RETRY_LABEL = "Retry"
DEFAULT_REUSE_LABEL = "Reuse prompt"
DEFAULT_VIEWPORT = "cdk-virtual-scroll-viewport"
SCROLL_MODES = ("none", "top", "down")

# Placeholders are filled with JSON literals, so no prompt text or label can break out of the script.
_SCRIPT = """(()=>{
const want=__WANT__,mode=__MODE__,dl=__DL__,rt=__RT__,vsel=__VSEL__,attr=__ATTR__,ru=__RU__,cattr=__CATTR__;
const sq=t=>(t||'').replace(/\\s+/g,'');
const isDl=e=>(e.getAttribute('aria-label')||'').trim()===dl;
const isRt=e=>{const l=(e.getAttribute('aria-label')||e.textContent||'').trim();return l===rt||l.endsWith(' '+rt)};
const isRu=e=>(e.getAttribute('aria-label')||'').trim()===ru;
const ctl=e=>isDl(e)||isRt(e);
document.querySelectorAll('['+attr+']').forEach(e=>e.removeAttribute(attr));
document.querySelectorAll('['+cattr+']').forEach(e=>e.removeAttribute(cattr));
const hits=[],failed=[];
for(const b of [...document.querySelectorAll('button')].filter(ctl)){
let n=b;for(let d=0;d<12&&n;d++){n=n.parentElement;if(!n)break;
if([...n.querySelectorAll('button')].filter(ctl).length>1)break;
if(sq(n.textContent).includes(want)){if(!/\\d{1,3}%/.test(n.textContent))(isDl(b)?hits:failed).push(b);break}}}
if(hits.length){hits[0].setAttribute(attr,'1');hits[0].scrollIntoView({block:'center'});return 'found'}
if(failed.length)return 'failed';
const bare=[];
for(const b of [...document.querySelectorAll('button')].filter(isRu)){
let n=b;for(let d=0;d<12&&n;d++){n=n.parentElement;if(!n)break;
if([...n.querySelectorAll('button')].filter(isRu).length>1)break;
if(sq(n.textContent).includes(want)){if(!/\\d{1,3}%/.test(n.textContent)&&![...n.querySelectorAll('button')].some(ctl))bare.push(n);break}}}
if(bare.length){bare[0].setAttribute(cattr,'1');bare[0].scrollIntoView({block:'center'});return 'nodownload'}
if(mode==='none')return 'missing:more';
const vp=document.querySelector(vsel);
if(mode==='top'){if(vp)vp.scrollTop=0;window.scrollTo(0,0);return 'missing:more'}
let moved=false;
if(vp&&vp.scrollHeight>vp.clientHeight){const b=vp.scrollTop;vp.scrollTop=b+Math.max(200,vp.clientHeight*0.8);
moved=vp.scrollTop!==b}
if(!moved){const y=window.scrollY;window.scrollBy(0,Math.max(200,window.innerHeight*0.8));moved=window.scrollY!==y}
return moved?'missing:more':'missing:end';
})()"""


def card_script(want: str, mode: str, *, download: str = DEFAULT_DOWNLOAD_LABEL, retry: str = DEFAULT_RETRY_LABEL,
                viewport: str = DEFAULT_VIEWPORT, reuse: str = DEFAULT_REUSE_LABEL) -> str:
    """The page script for one lookup step. ``want`` is the shot's prompt with all whitespace removed.

    It answers ``found`` (the card's Download button now carries ``CARD_DOWNLOAD_ATTR``), ``failed`` (the card shows
    Retry and has no Download), ``nodownload`` (the card is there, finished, with neither control; it now carries
    ``CARD_MARK_ATTR``), ``missing:more`` (not on screen; the list scrolled, or has not yet) or
    ``missing:end`` (not on screen and the list cannot scroll further). Mode: ``none`` only looks, ``top`` also
    scrolls to the top, ``down`` also scrolls one step down (the list first, the window as the fallback).
    """
    if mode not in SCROLL_MODES:
        raise ValueError(f"unknown scroll mode '{mode}'")
    fills = {"WANT": want, "MODE": mode, "DL": download, "RT": retry, "VSEL": viewport, "ATTR": CARD_DOWNLOAD_ATTR,
             "RU": reuse, "CATTR": CARD_MARK_ATTR}
    # One pass, so text inside a prompt that looks like a placeholder is never filled in a second time.
    return re.sub(r"__(WANT|MODE|DL|RT|VSEL|ATTR|RU|CATTR)__", lambda m: json.dumps(fills[m.group(1)]), _SCRIPT)


def clip_not_found() -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.RETRYABLE, "flow_clip_not_found", "The finished clip for this shot is not on the open Flow page.",
        "Open the Flow project where you made it (and wait for it to finish), then run flow download again.",
        {"kind": "retry_later", "after_sec": 30.0}))


def generation_failed() -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "flow_generation_failed",
        "Flow could not make this clip: its card shows Retry instead of a finished video.",
        "Change the prompt or settings for this shot and run flow generate again. The studio does not press Retry "
        "itself, because a retry spends credits.",
        {"kind": "edit_input", "reason": "flow_generation_failed"}))


class CardsMixin:
    """Locating a result card on the page. Mixed into ``FlowAdapter`` (uses its browser, selectors and sleep)."""

    browser: AgentBrowser
    _sleep: Callable[[float], None]
    _locator: Callable[..., dict[str, Any] | None]

    def _card_labels(self) -> dict[str, str]:
        """Button labels and the scroller selector, from the selectors file (with the live values as defaults)."""
        def named(key: str, field: str, default: str) -> str:
            spec = self._locator(key)
            return str((spec or {}).get(field) or default)

        return {"download": named("download_button", "name", DEFAULT_DOWNLOAD_LABEL),
                "retry": named("retry_button", "name", DEFAULT_RETRY_LABEL),
                "viewport": named("result_viewport", "value", DEFAULT_VIEWPORT),
                "reuse": named("result_card", "name", DEFAULT_REUSE_LABEL)}

    def _card_status(self, want: str, mode: str, labels: dict[str, str]) -> str:
        reply = self.browser.evaluate(card_script(want, mode, **labels))
        return str(reply.get("result", reply) if isinstance(reply, dict) else reply)

    def _mark_card_download(self, prompt: str) -> str:
        """Find the finished card whose text contains ``prompt`` (whitespace ignored).

        Returns ``found`` (its Download button is tagged with ``CARD_DOWNLOAD_ATTR``) or ``nodownload`` (the card is
        there but, even after a hover, shows no Download control; it is tagged with ``CARD_MARK_ATTR``).

        Looks at what is on screen, then scrolls to the top of the list and down in steps (``MAX_CARD_STEPS`` looks
        in all). A card showing Retry raises ``flow_generation_failed`` straight away."""
        want, labels = re.sub(r"\s+", "", prompt), self._card_labels()
        for step in range(MAX_CARD_STEPS):
            mode = "none" if step == 0 else "top" if step == 1 else "down"
            status = self._card_status(want, mode, labels)
            if status == "found":
                return "found"
            if status == "nodownload":
                return self._after_hover(want, labels)
            if status == "failed":
                raise generation_failed()
            if mode == "down" and status == "missing:end":
                break
            self._sleep(CARD_SCROLL_SETTLE_SEC)
        raise clip_not_found()

    def _after_hover(self, want: str, labels: dict[str, str]) -> str:
        """Newer Flow builds draw a card's Download only on hover: hover the tagged card and look once more."""
        try:
            self.browser.hover(f'[{CARD_MARK_ATTR}="1"]')
        except StudioError as err:
            if err.failure.error_class is not ErrorClass.UI_CHANGED:
                raise
            return "nodownload"  # the card cannot be hovered; the edit page is the way left
        self._sleep(CARD_SCROLL_SETTLE_SEC)
        return "found" if self._card_status(want, "none", labels) == "found" else "nodownload"
