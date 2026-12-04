"""Which reference plates a keyframe really sends, decided in one place (0.3.2).

The image models cap character references as a total (4 for Nano Banana 2.1, 5 for the Pro model), so a
shot with two characters and three plates each used to fail the lint with "6 character refs exceed the cap
of 4". The cap counts plates, so the rule here is: with more than one character on a shot, send at most two
views per character (front and three-quarter first, then whatever exists). When three or more characters
would still not fit, the background characters share one picture, a "cast composite" built from their front
plates, and the shot sends the location, the foreground character (the first one listed) and that composite.

``plan_keyframe_refs`` is pure. Both the prompt lint and the generator call it, so the lint always counts
exactly what is sent. ``build_cast_composite`` writes the picture (ffmpeg, deterministic) and returns the
record that goes into the shot's state.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from antigravity_studio import model_caps
from antigravity_studio.hashing import sha256_file
from antigravity_studio.production_common import fix_input, resolve_rel
from antigravity_studio.toolpaths import ffmpeg_exe

VIEW_ORDER = ("front", "three_quarter", "profile", "outfit")
PREFERRED_VIEWS = ("front", "three_quarter")
MAX_VIEWS_WITH_COMPANY = 2
COMPOSITE_MIN_CHARACTERS = 3
COMPOSITE_KEY = "cast_composite"
COMPOSITE_DIR = "refs/composites"
FFMPEG_TIMEOUT_SEC = 60


@dataclass(frozen=True)
class RefPlan:
    """The references one keyframe sends, in order: characters, composite, objects (products, locations), style."""

    characters: dict[str, tuple[str, ...]]
    foreground: str | None
    composite_members: tuple[str, ...]
    composite_sources: tuple[str, ...]
    composite_rel: str | None
    products: tuple[str, ...]
    locations: tuple[str, ...]
    style: tuple[str, ...]

    def flat(self) -> list[str]:
        rels = [r for plates in self.characters.values() for r in plates]
        if self.composite_rel:
            rels.append(self.composite_rel)
        return [*rels, *self.products, *self.locations, *self.style]

    def counts(self, chained: bool) -> dict[str, Any]:
        """The ``ref_counts`` the prompt lint checks: characters per name, objects and styles."""
        chars = {cid: len(rels) for cid, rels in self.characters.items()}
        if self.composite_rel:
            chars[COMPOSITE_KEY] = 1
        return {"characters": chars, "objects": len(self.products) + len(self.locations) + int(chained),
                "styles": len(self.style)}


def composite_rel_for(shot_id: str) -> str:
    return f"{COMPOSITE_DIR}/{shot_id}_cast.png"


def _views_of(refs: dict[str, Any], cid: str) -> list[tuple[str, str]]:
    """(view name, path) for one character in VIEW_ORDER; positional when the vault gave no view names."""
    named = (refs.get("character_views") or {}).get(cid)
    if isinstance(named, dict):
        return [(v, str(named[v])) for v in VIEW_ORDER if named.get(v)]
    return [(VIEW_ORDER[min(i, len(VIEW_ORDER) - 1)], str(r)) for i, r in enumerate((refs.get("characters") or {}).get(cid) or [])]


def _pick(views: list[tuple[str, str]], limit: int | None) -> tuple[str, ...]:
    ordered = [p for name, p in views if name in PREFERRED_VIEWS] + [p for name, p in views if name not in PREFERRED_VIEWS]
    return tuple(ordered if limit is None else ordered[:limit])


def _front_plate(views: list[tuple[str, str]]) -> str:
    for name, path in views:
        if name == "front":
            return path
    return views[0][1]


def _limits(model: str, other: int, style: int) -> Any:
    """A function telling whether ``n`` character plates would break the model's caps."""
    if model not in model_caps.MODEL_CAPS:
        return lambda n: False
    caps = model_caps.caps_for(model)

    def over(n: int) -> bool:
        too_many_chars = caps.max_character_refs is not None and n > caps.max_character_refs
        return too_many_chars or n + other + style > caps.max_total_refs

    return over


def _trim_to_fit(picked: dict[str, tuple[str, ...]], over: Any) -> dict[str, tuple[str, ...]]:
    """Drop the last plate of the character holding the most, until the caps fit or each has one."""
    out = dict(picked)
    while over(sum(len(v) for v in out.values())):
        biggest = [c for c, v in out.items() if len(v) > 1]
        if not biggest:
            break
        longest = max(len(out[c]) for c in biggest)
        victim = [c for c in biggest if len(out[c]) == longest][-1]
        out[victim] = out[victim][:-1]
    return out


def plan_keyframe_refs(shot_id: str, refs: dict[str, Any], model: str, chained: bool) -> RefPlan:
    """Decide the exact reference list for one shot's keyframe (pure: no files are read or written)."""
    views = {cid: _views_of(refs, cid) for cid in (refs.get("characters") or {})}
    views = {cid: v for cid, v in views.items() if v}
    keep_style = model not in model_caps.MODEL_CAPS or model_caps.caps_for(model).max_style_refs != 0
    style = tuple(refs.get("style") or ()) if keep_style else ()
    products, locations = tuple(refs.get("products") or ()), tuple(refs.get("locations") or ())
    over = _limits(model, len(products) + len(locations) + int(chained), len(style))
    limit = MAX_VIEWS_WITH_COMPANY if len(views) > 1 else None
    picked = {cid: _pick(v, limit) for cid, v in views.items()}
    if not over(sum(len(v) for v in picked.values())):
        return RefPlan(picked, None, (), (), None, products, locations, style)
    if len(views) >= COMPOSITE_MIN_CHARACTERS:
        lead, *background = list(views)
        members = tuple(background)
        return RefPlan({lead: picked[lead]}, lead, members, tuple(_front_plate(views[c]) for c in members),
                       composite_rel_for(shot_id), products, locations, style)
    return RefPlan(_trim_to_fit(picked, over), None, (), (), None, products, locations, style)


# --------------------------------------------------------------------------- the composite picture


def _composite_command(ffmpeg: str, sources: list[Path], height: int, out: Path) -> list[str]:
    inputs = [arg for src in sources for arg in ("-i", str(src))]
    scaled = ";".join(f"[{i}:v]scale=-2:{height}:flags=bicubic,format=rgb24[v{i}]" for i in range(len(sources)))
    stack = "".join(f"[v{i}]" for i in range(len(sources))) + f"hstack=inputs={len(sources)}[out]"
    return [ffmpeg, "-y", "-nostdin", "-hide_banner", "-loglevel", "error", *inputs,
            "-filter_complex", f"{scaled};{stack}", "-map", "[out]", "-frames:v", "1",
            "-fflags", "+bitexact", "-flags:v", "+bitexact", "-map_metadata", "-1", str(out)]


def _min_height(sources: list[Path]) -> int:
    heights: list[int] = []
    for src in sources:
        try:
            with Image.open(src) as img:
                heights.append(img.height)
        except (OSError, ValueError) as exc:
            raise fix_input("composite_plate_unreadable", f"The picture {src.name} could not be read.",
                            "Replace that character plate with a PNG, JPEG or WEBP file.", str(exc)) from exc
    return max(2, min(heights))


def build_cast_composite(project_dir: Path, plan: RefPlan) -> dict[str, Any]:
    """Write the composite (background characters side by side, same height) and return its state record."""
    if not plan.composite_rel:
        raise ValueError("this plan has no cast composite")
    sources = [resolve_rel(project_dir, rel) for rel in plan.composite_sources]
    missing = [rel for rel, path in zip(plan.composite_sources, sources, strict=True) if not path.is_file()]
    if missing:
        raise fix_input("composite_plate_missing", f"A background character plate is missing: {missing[0]}.",
                        "Restore that plate (or re-approve the character), then run storyboard generate again.")
    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        raise fix_input("ffmpeg_missing", "ffmpeg is needed to combine the background characters into one picture.",
                        "Install ffmpeg (see doctor), then run storyboard generate again.")
    out = resolve_rel(project_dir, plan.composite_rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    scratch = out.with_name(f".{out.stem}.tmp{out.suffix}")
    try:
        run = subprocess.run(_composite_command(ffmpeg, sources, _min_height(sources), scratch),
                             capture_output=True, text=True, timeout=FFMPEG_TIMEOUT_SEC, check=False)
        if run.returncode != 0 or not scratch.is_file():
            raise fix_input("composite_failed", "The background characters could not be combined into one picture.",
                            "Check that the character plates are valid images, then run storyboard generate again.",
                            run.stderr.strip()[-400:])
        os.replace(scratch, out)
    except subprocess.TimeoutExpired as exc:
        raise fix_input("composite_failed", "Combining the background characters took too long.",
                        "Try again; if it keeps happening run doctor.", str(exc)) from exc
    finally:
        scratch.unlink(missing_ok=True)
    return {"path": plan.composite_rel, "sha256": sha256_file(out), "characters": list(plan.composite_members),
            "sources": list(plan.composite_sources)}


__all__ = ["COMPOSITE_KEY", "RefPlan", "build_cast_composite", "composite_rel_for", "plan_keyframe_refs"]
