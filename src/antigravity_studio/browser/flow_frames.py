"""Frames mode: Flow's Start and End frame slots, filled from a shot's approved keyframes.

In Frames mode Flow animates from a picture you give it, instead of mixing reference ingredients. The slots are
the controls labelled "Start" and "End" on the live page. A keyframe goes in the same way an ingredient does:
uploaded once under a name made from its SHA-256, then picked from Flow's library, so a match in the library
always means the same picture.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import sha256_file

FRAME_SLOTS = ("frame_start_slot", "frame_end_slot")


def stage_by_content(paths: list[Path], stage: Path) -> dict[Path, Path]:
    """Copy each file to ``stage`` as ``agstudio-<sha256 prefix><suffix>``; {staged copy: original}, one per picture."""
    staged: dict[Path, Path] = {}
    for path in paths:
        target = stage / f"agstudio-{sha256_file(path)[:16]}{path.suffix.lower() or '.png'}"
        if target in staged:
            continue
        shutil.copyfile(path, target)
        staged[target] = path
    return staged


class FramesMixin:
    """Filling the Start and End slots. Mixed into ``FlowAdapter`` (uses its picker, pin and click helpers)."""

    _has: Callable[[str], bool]
    clear_prompt: Callable[[], None]
    click_named: Callable[..., None]
    present: Callable[..., bool]
    close_menus: Callable[[], None]
    _wait_for_any: Callable[..., Any]
    _upload_through_picker: Callable[[list[Path]], None]
    _pin: Callable[..., bool]

    def frames_captured(self) -> bool:
        """True when the page's Start slot (the one a frames run cannot do without) has a locator."""
        return self._has("frame_start_slot")

    def attach_frames(self, start: Path, end: Path | None = None) -> list[Path]:
        """Put the start keyframe (and the end keyframe when given) in Flow's slots.

        Returns the files left for the person to drop in, as ``attach_ingredients`` does: all of them when the page
        gives the studio no Upload media control, else any that never showed up in Flow's library."""
        wanted = [("frame_start_slot", start), *([("frame_end_slot", end)] if end is not None else [])]
        if not self._has("ingredient_upload_button") or not all(self._has(slot) for slot, _p in wanted):
            return [path for _slot, path in wanted]
        stage = Path(tempfile.mkdtemp(prefix="agstudio-flow-frames-"))
        try:
            self.clear_prompt()  # a frame left by the previous shot must never stay in a slot
            left: list[Path] = []
            for slot, path in wanted:
                staged = next(iter(stage_by_content([path], stage)))
                if not self._fill_slot(slot, staged):
                    left.append(path)
            return left
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def _fill_slot(self, slot: str, staged: Path) -> bool:
        """Open one slot's picker, upload the staged picture when Flow's library lacks it, and pick it."""
        self.click_named(slot)
        self._wait_for_any(("ingredient_upload_button",), 10.0)
        if not self.present("ingredient_option", value=staged.name):
            self._upload_through_picker([staged])
        picked = self._pin(staged.name, opener=slot)
        if self.present("ingredient_upload_button"):
            self.close_menus()
        return picked
