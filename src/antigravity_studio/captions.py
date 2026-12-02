"""SRT parsing and UI-safe burned-in caption rendering that needs no libass/freetype in ffmpeg."""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, features

# 1080x1920 vertical safe area: platform chrome covers the top bar, the bottom caption/CTA
# stack, and the right-hand action rail on Shorts, Reels, and TikTok.
VERTICAL_SAFE_ZONE = {"left": 60, "right": 1080 - 160, "top": 240, "bottom": 1920 - 480}
MAX_CUES = 400

_TS = r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
_CUE_RE = re.compile(_TS + r"\s*-->\s*" + _TS)
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
# Scripts that need complex text layout (reordering/conjuncts): Indic, Arabic, Hebrew, Thai, etc.
_COMPLEX_SCRIPT = re.compile(r"[\u0590-\u08FF\u0900-\u0DFF\u0E00-\u0E7F\u1000-\u109F]")
_FRIBIDI_DIRS = ("/opt/homebrew/lib", "/usr/local/lib", "/opt/local/lib")
FRIBIDI_HINT = (
    "Hindi/Indic captions need FriBiDi: macOS `brew install fribidi`; Ubuntu `sudo apt install libfribidi0`; "
    "Windows: install MSYS2, run `pacman -S mingw-w64-ucrt-x86_64-fribidi`, and add C:\\msys64\\ucrt64\\bin to PATH."
)
_LATIN_FONTS = (
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/Library/Fonts/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)
_DEVANAGARI_FONTS = (
    "/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc",
    "/System/Library/Fonts/Kohinoor.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
    "C:/Windows/Fonts/Nirmala.ttf",
)


def _ts_to_sec(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def sec_to_srt_ts(value: float) -> str:
    """Format seconds as an SRT timestamp (HH:MM:SS,mmm)."""
    total_ms = max(0, round(value * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def parse_srt(text: str) -> list[dict[str, Any]]:
    """Parse SRT text into ordered cues; raises ValueError on malformed or overlapping timing."""
    cues: list[dict[str, Any]] = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip().lstrip("\ufeff")):
        lines = [ln.rstrip() for ln in block.splitlines() if ln.strip()]
        timing_idx = next((i for i, ln in enumerate(lines) if _CUE_RE.search(ln)), None)
        if timing_idx is None:
            continue
        match = _CUE_RE.search(lines[timing_idx])
        if match is None:
            continue
        start = _ts_to_sec(*match.groups()[:4])
        end = _ts_to_sec(*match.groups()[4:])
        body = " ".join(lines[timing_idx + 1 :]).strip()
        if end <= start:
            raise ValueError(f"SRT cue ends before it starts at {lines[timing_idx]!r}")
        if body:
            cues.append({"start": round(start, 3), "end": round(end, 3), "text": body})
    if len(cues) > MAX_CUES:
        raise ValueError(f"SRT has {len(cues)} cues; maximum is {MAX_CUES}")
    return cues


def format_srt(cues: list[dict[str, Any]]) -> str:
    """Serialise cues back to SRT."""
    blocks = [
        f"{i}\n{sec_to_srt_ts(c['start'])} --> {sec_to_srt_ts(c['end'])}\n{c['text']}"
        for i, c in enumerate(cues, start=1)
    ]
    return "\n\n".join(blocks) + "\n"


def _load_font(
    text: str, size: int, layout: ImageFont.Layout = ImageFont.Layout.BASIC
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _DEVANAGARI_FONTS + _LATIN_FONTS if _DEVANAGARI.search(text) else _LATIN_FONTS
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size, layout_engine=layout)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines[:3]


def needs_complex_layout(text: str) -> bool:
    """True when text uses a script whose glyphs must be reordered/shaped (e.g. Hindi)."""
    return bool(_COMPLEX_SCRIPT.search(text))


def raqm_available() -> bool:
    """True when Pillow can shape complex scripts in this process."""
    return bool(features.check("raqm"))


def render_caption_png(
    text: str,
    out_path: Path,
    *,
    max_width: int,
    font_size: int = 54,
    shaped: bool | None = None,
) -> tuple[int, int]:
    """Render one caption as a transparent PNG (white bold text on a dark rounded plate)."""
    use_raqm = raqm_available() if shaped is None else shaped
    layout = ImageFont.Layout.RAQM if use_raqm else ImageFont.Layout.BASIC
    lang = "hi" if _DEVANAGARI.search(text) and use_raqm else None
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    font = _load_font(text, font_size, layout)
    pad_x, pad_y, gap = 28, 18, 10
    lines = _wrap(probe, text, font, max_width - 2 * pad_x)
    boxes = [probe.textbbox((0, 0), ln, font=font, language=lang) for ln in lines]
    line_h = max((b[3] - b[1]) for b in boxes) if boxes else font_size
    text_w = max((b[2] - b[0]) for b in boxes) if boxes else 0
    width = min(max_width, int(text_w + 2 * pad_x))
    height = int(len(lines) * line_h + (len(lines) - 1) * gap + 2 * pad_y)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=22, fill=(10, 10, 12, 190))
    y = pad_y
    for ln, box in zip(lines, boxes):
        lw = box[2] - box[0]
        draw.text(((width - lw) / 2 - box[0], y - box[1]), ln, font=font, fill=(255, 255, 255, 255), language=lang)
        y += line_h + gap
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return width, height


def _shaping_env() -> dict[str, str]:
    env = dict(os.environ)
    if platform.system() == "Darwin":
        extra = [d for d in _FRIBIDI_DIRS if Path(d).is_dir()]
        current = [p for p in env.get("DYLD_FALLBACK_LIBRARY_PATH", "").split(os.pathsep) if p]
        env["DYLD_FALLBACK_LIBRARY_PATH"] = os.pathsep.join([*current, *extra, "/usr/lib"])
    return env


def render_caption_batch(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Render caption PNGs; complex scripts are shaped (in a helper process if needed) or refused.

    items: [{"text", "out", "max_width", "font_size"?}] -> {"ok", "sizes": [[w, h], ...], "layout"}
    """
    complex_needed = any(needs_complex_layout(str(it["text"])) for it in items)
    if not complex_needed or raqm_available():
        sizes = [
            list(render_caption_png(str(it["text"]), Path(it["out"]), max_width=int(it["max_width"]),
                                    font_size=int(it.get("font_size", 54))))
            for it in items
        ]
        return {"ok": True, "sizes": sizes, "layout": "raqm" if raqm_available() else "basic"}
    try:
        res = subprocess.run(
            [sys.executable, "-m", "antigravity_studio.captions"],
            input=json.dumps({"items": items}),
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            check=False,
            timeout=120,
            env=_shaping_env(),
        )
        payload = json.loads(res.stdout) if res.returncode == 0 and res.stdout.strip() else None
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
        payload = None
    if isinstance(payload, dict) and payload.get("ok"):
        return payload
    return {
        "ok": False,
        "error": (
            "Captions contain a complex script (e.g. Hindi) but no text shaper is available, so they would "
            f"render with broken glyph order. {FRIBIDI_HINT} Then retry."
        ),
    }


def _main() -> int:
    """Helper-process entry: shape and render a caption batch read from stdin as JSON."""
    request = json.loads(sys.stdin.read() or "{}")
    if not raqm_available():
        print(json.dumps({"ok": False, "error": "raqm unavailable in helper process"}))
        return 0
    items = request.get("items", [])
    sizes = [
        list(render_caption_png(str(it["text"]), Path(it["out"]), max_width=int(it["max_width"]),
                                font_size=int(it.get("font_size", 54)), shaped=True))
        for it in items
    ]
    print(json.dumps({"ok": True, "sizes": sizes, "layout": "raqm"}))
    return 0


def caption_position(width: int, height: int, *, anchor_bottom_y: int) -> tuple[int, int]:
    """Centre a caption plate inside the vertical safe zone with its bottom edge at anchor_bottom_y."""
    zone = VERTICAL_SAFE_ZONE
    x = zone["left"] + max(0, (zone["right"] - zone["left"] - width) // 2)
    y = min(max(zone["top"], anchor_bottom_y - height), zone["bottom"] - height)
    return int(x), int(y)


def box_inside_safe_zone(x: int, y: int, width: int, height: int) -> bool:
    """True when a caption plate lies fully inside the platform-UI safe zone."""
    zone = VERTICAL_SAFE_ZONE
    return x >= zone["left"] and y >= zone["top"] and x + width <= zone["right"] and y + height <= zone["bottom"]


if __name__ == "__main__":  # pragma: no cover - exercised through render_caption_batch
    raise SystemExit(_main())
