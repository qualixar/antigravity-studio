"""``agstudio demo`` (E13): a finished 20-second film in under a minute, with no key, no network and no cost.

It builds a real faceless project: four abstract stills drawn locally with Pillow (smooth gradients
and soft shapes, no text, the same pictures every run), registered with SHA-256 receipts exactly like
generated keyframes, moved by the Ken Burns renderer and joined by the normal rough-cut path. The
result is the same folder layout a paid film uses, so every later command works on it.
"""

from __future__ import annotations

import colorsys
import random
import shutil
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from antigravity_studio import cuts, faceless, ken_burns, progress, vault
from antigravity_studio.errors import StudioError
from antigravity_studio.hashing import project_lock
from antigravity_studio.production_common import fix_input, write_handoff_entry
from antigravity_studio.tool_registry import studio_tool

DEMO_MARKER = ".agstudio-demo"
DEMO_SEED = 20261203
BEAT_COUNT = 4
MIN_SECONDS, MAX_SECONDS = 8, 60
STILL_SIZE = (1920, 1080)
SHAPE_SCALE = 4  # shapes are drawn at 1/4 size and blown up, which keeps them soft and fast
SHAPES_PER_STILL = 6
DEMO_FPS = 24
# One hue arc (0..1) per still: red-orange, blue, violet, magenta. No teal, no mint.
HUE_ARCS = ((0.0, 0.08), (0.58, 0.68), (0.72, 0.8), (0.85, 0.95))
RAMP_SIDE = 2400  # a square whose inscribed circle covers a 1920x1080 frame, so no rotated corner shows
MOTIONS = ("slow_push_in", "pan_right", "slow_pull_out", "pan_left")
PROMPTS = (
    "A wide abstract field of warm light fading into deep shadow, soft round shapes drifting, no text.",
    "Cool blue gradient with a few large soft circles of lighter blue, calm and spacious, no text.",
    "Violet and magenta glow rising from the bottom edge, gentle blurred shapes, no text.",
    "Amber to dark red gradient with slow overlapping soft forms, quiet and warm, no text.",
)
NEXT_STEPS = (
    "Open the video and see what the studio makes without any key or cost.",
    "Connect Google to make your own pictures and clips: run `agstudio connect google`.",
    "For Google Flow and the browser lane, run `agstudio setup` and follow the browser steps.",
    "Start a real film with `agstudio faceless init`, then `agstudio stage next` for the next step.",
)
# Everything a demo run creates, so a rerun can clear its own earlier output and nothing else.
_DEMO_ENTRIES = (
    *faceless.SCAFFOLD_DIRS, "handoff", ".studio", "faceless.manifest.json", ".agstudio.lock", DEMO_MARKER)


# --------------------------------------------------------------------------- the stills


def _hue_pair(rng: random.Random, arc: tuple[float, float]) -> tuple[float, float]:
    low, high = arc
    first = rng.uniform(low, high)
    second = min(max(first + rng.uniform(-0.05, 0.05), low), high)
    return first, second


def _rgb(hue: float, sat: float, val: float) -> tuple[int, int, int]:
    r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
    return round(r * 255), round(g * 255), round(b * 255)


def _gradient(rng: random.Random, arc: tuple[float, float]) -> Image.Image:
    hue_a, hue_b = _hue_pair(rng, arc)
    ramp = Image.linear_gradient("L").resize((RAMP_SIDE, RAMP_SIDE), Image.Resampling.BICUBIC)
    ramp = ramp.rotate(rng.uniform(0, 360), resample=Image.Resampling.BICUBIC)
    left, top = (RAMP_SIDE - STILL_SIZE[0]) // 2, (RAMP_SIDE - STILL_SIZE[1]) // 2
    ramp = ramp.crop((left, top, left + STILL_SIZE[0], top + STILL_SIZE[1]))
    dark = _rgb(hue_a, rng.uniform(0.6, 0.85), rng.uniform(0.15, 0.3))
    light = _rgb(hue_b, rng.uniform(0.4, 0.65), rng.uniform(0.75, 0.95))
    return ImageOps.colorize(ramp, black=dark, white=light).convert("RGBA")


def _shapes(rng: random.Random, arc: tuple[float, float]) -> Image.Image:
    width, height = STILL_SIZE[0] // SHAPE_SCALE, STILL_SIZE[1] // SHAPE_SCALE
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for _ in range(SHAPES_PER_STILL):
        hue = _hue_pair(rng, arc)[0]
        radius = rng.randint(height // 8, height // 2)
        cx, cy = rng.randint(0, width), rng.randint(0, height)
        colour = (*_rgb(hue, rng.uniform(0.35, 0.75), rng.uniform(0.7, 1.0)), rng.randint(70, 150))
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=colour)
    soft = layer.filter(ImageFilter.GaussianBlur(radius=height // 12))
    return soft.resize(STILL_SIZE, Image.Resampling.BICUBIC)


def make_still(index: int, seed: int = DEMO_SEED) -> Image.Image:
    """One abstract 1920x1080 picture. The same ``index`` and ``seed`` always give the same pixels."""
    rng = random.Random(seed * 1000 + index)
    arc = HUE_ARCS[index % len(HUE_ARCS)]
    return Image.alpha_composite(_gradient(rng, arc), _shapes(rng, arc)).convert("RGB")


# --------------------------------------------------------------------------- the folder


def _check_target(out: Path) -> None:
    if out.exists() and not out.is_dir():
        raise fix_input("demo_dir_is_file", "The demo folder name belongs to a file, not a folder.",
                        "Choose a different out_dir.")
    if out.is_dir() and any(out.iterdir()) and not (out / DEMO_MARKER).is_file():
        raise fix_input("demo_dir_not_empty", "That folder already has files in it and is not an earlier demo.",
                        "Choose an empty or new folder for out_dir; the demo never overwrites your files.")


def _clear_previous_demo(out: Path) -> None:
    """Remove only what an earlier demo run created, so a rerun starts clean."""
    for name in _DEMO_ENTRIES:
        target = out / name
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()


def _beats(seconds: int) -> list[dict[str, Any]]:
    each = round(seconds / BEAT_COUNT, 3)
    return [{"id": f"beat_{i + 1:02d}", "narration": f"Demo beat {i + 1}: {MOTIONS[i].replace('_', ' ')} over an abstract still.",
             "motion": MOTIONS[i], "duration_sec": each} for i in range(BEAT_COUNT)]


def _register_stills(out: Path, beats: list[dict[str, Any]]) -> list[str]:
    rels: list[str] = []
    for index, beat in enumerate(beats):
        rel = f"keyframes/{beat['id']}.png"
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        make_still(index).save(target, format="PNG")
        vault.record_keyframe(out, beat["id"], "start", rel, "approved")
        write_handoff_entry(out, "keyframes.md", "Keyframe hand-off", beat["id"],
                            f"To replace this demo still with your own picture, make it in your image tool and "
                            f"save it as `{rel}`.\n\nPrompt:\n\n{PROMPTS[index]}")
        rels.append(rel)
    return rels


def build_demo(out: Path, seconds: int) -> dict[str, Any]:
    _check_target(out)
    out.mkdir(parents=True, exist_ok=True)
    _clear_previous_demo(out)
    (out / DEMO_MARKER).write_text("This folder was made by `agstudio demo`; a rerun may replace it.\n", encoding="utf-8")
    beats = _beats(seconds)
    progress.emit(out, "demo", 5.0, "drawing the stills")
    try:
        with project_lock(out):
            faceless.init_faceless(out, "Antigravity Studio demo", beats, hero_i2v_budget=0)
        _register_stills(out, beats)
        progress.emit(out, "demo", 35.0, "moving the stills (Ken Burns)")
        rendered = ken_burns.render_ken_burns(out, None, DEMO_FPS)
        progress.emit(out, "demo", 80.0, "joining the clips into the film")
        cut = cuts.make_cut(out, "rough")
    except StudioError:
        progress.emit(out, "demo", 100.0, "stopped by an error", done=True)
        raise
    progress.emit(out, "demo", 100.0, "demo film ready", done=True)
    return {"ok": True, "video": cut["path"], "seconds": cut["duration_sec"], "cost_usd": 0,
            "project_dir": str(out.resolve()), "clips": len(rendered["rendered"]),
            "handoff": "handoff/keyframes.md", "next_steps": list(NEXT_STEPS)}


@studio_tool("studio_demo", ("demo",))
def studio_demo(*, out_dir: str = "antigravity-studio-demo", seconds: int = 20) -> dict[str, Any]:
    """Make a finished demo film on this computer in under a minute: no key, no network, no cost."""
    if not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise fix_input("bad_demo_seconds", f"The demo can be {MIN_SECONDS} to {MAX_SECONDS} seconds long.",
                        "Choose a length in that range.")
    return build_demo(Path(out_dir).expanduser(), seconds)
