"""Deterministic HyperFrames commercial renderers (shot_07 brand reveal & shot_08 endcard) + flicker guard."""

from __future__ import annotations

import contextlib
import html
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from antigravity_studio.hashing import read_json, safe_resolve_inside
from antigravity_studio.media import ENCODE_TIMEOUT_SEC, probe_media
from antigravity_studio.state import record_receipt


def find_hyperframes_bin() -> str | None:
    """Locate hyperframes CLI on PATH or standard local node bin."""
    found = shutil.which("hyperframes")
    if found:
        return found
    hermes_bin = Path.home() / ".hermes" / "node" / "bin" / "hyperframes"
    if hermes_bin.is_file():
        return str(hermes_bin)
    return None


def _parse_geometry(manifest: dict[str, Any]) -> tuple[int, int, int]:
    w_s, _, h_s = str(manifest.get("resolution", "1920x1080")).partition("x")
    return int(w_s), int(h_s), int(manifest.get("fps", 30))


def generate_endcard_html(project_dir: Path) -> Path:
    """Generate a deterministic, flicker-free HyperFrames HTML endcard honoring manifest geometry/fps."""
    manifest = read_json(project_dir / "studio.manifest.json")
    width, height, fps = _parse_geometry(manifest)
    brand = manifest["brand"]
    name = html.escape(brand["name"])
    tagline = html.escape(brand["tagline"])
    palette = brand.get("palette", ["#121214", "#EDE7DC", "#8C5A3C", "#D4A359"])
    bg = palette[0]
    fg = palette[1] if len(palette) > 1 else "#EDE7DC"
    accent = palette[-1]

    endcard_shot = next(
        (s for s in manifest["shots"] if s["tool"] == "hyperframes_endcard"),
        {"duration_sec": 6.0},
    )
    duration = float(endcard_shot["duration_sec"])
    tail_sec = float(manifest["visual_tail_sec"])
    intro_end = max(1.2, round(duration - tail_sec, 2))
    scale = height / 1080.0

    hf_dir = project_dir / "hyperframes" / "endcard"
    hf_dir.mkdir(parents=True, exist_ok=True)
    html_path = hf_dir / "index.html"

    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>{name} — Commercial End Card</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: {width}px; height: {height}px; overflow: hidden;
      background: radial-gradient(ellipse at 50% 44%, #2B2420 0%, {bg} 74%);
      color: {fg};
      font-family: "Georgia", "Times New Roman", serif;
      position: relative;
    }}
    #root {{
      width: 100%; height: 100%;
      display: flex; align-items: center; justify-content: center;
      position: relative;
    }}
    .border-frame {{
      position: absolute;
      inset: {round(44 * scale)}px;
      border: {max(1, round(2 * scale))}px solid rgba(212, 163, 89, 0.34);
      pointer-events: none;
    }}
    .frame {{
      text-align: center;
      display: flex; flex-direction: column; align-items: center; gap: {round(28 * scale)}px;
      animation: gentleDrift {duration:.2f}s ease-out forwards;
    }}
    .eyebrow {{
      font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif;
      font-size: {round(18 * scale)}px; letter-spacing: 0.42em; text-transform: uppercase;
      color: rgba(237, 231, 220, 0.65);
      animation: fadeRise 0.85s cubic-bezier(0.22, 1, 0.36, 1) 0.05s both;
    }}
    .wordmark {{
      font-size: {round(148 * scale)}px; letter-spacing: 0.34em; padding-left: 0.34em;
      font-weight: 400; color: {fg};
      text-shadow: 0 8px 42px rgba(0, 0, 0, 0.45);
      animation: fadeRise 0.95s cubic-bezier(0.22, 1, 0.36, 1) 0.15s both;
    }}
    .rule {{
      width: {round(240 * scale)}px; height: {max(2, round(2 * scale))}px;
      background: linear-gradient(90deg, transparent, {accent}, transparent);
      transform-origin: center;
      animation: expandRule 0.85s cubic-bezier(0.22, 1, 0.36, 1) 0.45s both;
    }}
    .tagline {{
      font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif;
      font-size: {round(32 * scale)}px; letter-spacing: 0.28em; text-transform: uppercase;
      color: {accent};
      animation: fadeRise 0.9s cubic-bezier(0.22, 1, 0.36, 1) 0.70s both;
    }}
    @keyframes fadeRise {{
      0% {{ opacity: 0.01; transform: translateY({round(18 * scale)}px); }}
      100% {{ opacity: 1; transform: translateY(0px); }}
    }}
    @keyframes expandRule {{
      0% {{ transform: scaleX(0.05); opacity: 0.2; }}
      100% {{ transform: scaleX(1); opacity: 0.95; }}
    }}
    @keyframes gentleDrift {{
      0% {{ transform: scale(0.985); }}
      100% {{ transform: scale(1.015); }}
    }}
  </style>
</head>
<body>
  <div id="root" data-composition-id="studio-endcard" data-start="0" data-duration="{duration:.2f}" data-fps="{fps}" data-width="{width}" data-height="{height}">
    <div class="border-frame"></div>
    <div class="frame">
      <div class="eyebrow">1996 — 2026</div>
      <div class="wordmark">{name}</div>
      <div class="rule"></div>
      <div class="tagline">{tagline}</div>
    </div>
  </div>
  <script>
    window.__HF_DURATION__ = {duration:.2f};
    window.__HF_VISUAL_TAIL__ = {tail_sec:.2f};
    window.__HF_INTRO_END__ = {intro_end:.2f};
  </script>
</body>
</html>
"""
    html_path.write_text(doc, encoding="utf-8")
    return html_path


def lint_hyperframes_flicker(project_dir: Path) -> dict[str, Any]:
    """Static guard catching the known parallel-worker opacity:0 hide-before-entrance bug."""
    hf_root = project_dir / "hyperframes"
    issues: list[str] = []
    scanned = 0
    if hf_root.is_dir():
        for file_path in sorted(hf_root.rglob("*")):
            if file_path.suffix.lower() not in (".html", ".js", ".ts"):
                continue
            scanned += 1
            text = file_path.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"gsap\.set\([^)]*opacity\s*:\s*0", text) and re.search(
                r"gsap\.(to|from)\([^)]*opacity\s*:\s*1", text
            ):
                issues.append(
                    f"{file_path.relative_to(project_dir)}: Detected gsap.set opacity:0 alongside opacity:1 tween — verify hide time > entrance end to prevent parallel-worker flicker."
                )
    return {"ok": len(issues) == 0, "scanned_files": scanned, "issues": issues}


def _render_animated_zoom_mp4(
    frame_png: Path,
    out_path: Path,
    *,
    width: int,
    height: int,
    fps: int,
    duration: float,
) -> tuple[bool, str]:
    """Render an animated subtle-push MP4 at exact manifest geometry/fps (never a frozen static image)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False, "ffmpeg not found on PATH"

    total_frames = max(1, round(duration * fps))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{out_path.name}.", suffix=".mp4", dir=str(out_path.parent))
    os.close(fd)
    tmp_out = Path(tmp_name)
    try:
        # Subtle 1.00 -> 1.06 smooth push-in honors luxury motion and prevents frozen-frame triggers
        vf = (
            f"zoompan=z='1+0.06*on/{total_frames}':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_frames}:s={width}x{height}:fps={fps},format=yuv420p"
        )
        res = subprocess.run(
            [
                ffmpeg, "-y", "-v", "error",
                "-i", str(frame_png),
                "-t", f"{duration:.3f}",
                "-vf", vf,
                "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                str(tmp_out),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=ENCODE_TIMEOUT_SEC,
        )
        if res.returncode != 0:
            return False, res.stderr.strip() or f"ffmpeg exited {res.returncode}"
        os.replace(tmp_out, out_path)
        return True, ""
    except subprocess.TimeoutExpired:
        return False, f"Render timed out after {ENCODE_TIMEOUT_SEC}s"
    finally:
        with contextlib.suppress(OSError):
            if tmp_out.exists():
                tmp_out.unlink()


def render_brand_reveal_video(
    project_dir: Path,
    *,
    shot_id: str | None = None,
    output_rel: str | None = None,
) -> dict[str, Any]:
    """Render the dedicated shot_07 Pomelli Photoshoot + Stitch website reveal composite."""
    manifest = read_json(project_dir / "studio.manifest.json")
    width, height, fps = _parse_geometry(manifest)
    shot = next(
        (
            s
            for s in manifest["shots"]
            if (shot_id and s["id"] == shot_id) or (not shot_id and s["tool"] == "pomelli_stitch_hyperframes")
        ),
        None,
    )
    if not shot:
        return {"ok": False, "error": "No shot with tool='pomelli_stitch_hyperframes' found in manifest."}

    dest_rel = output_rel or shot["output_path"]
    out_path = safe_resolve_inside(project_dir, dest_rel)
    duration = float(shot["duration_sec"])

    pomelli_path = project_dir / "brand" / "pomelli_hero.png"
    site_img_path = project_dir / "website" / "hero.png"
    if not pomelli_path.is_file():
        return {"ok": False, "error": "Missing brand/pomelli_hero.png required for brand reveal shot."}

    brand = manifest["brand"]
    palette = brand.get("palette", ["#121214", "#EDE7DC", "#8C5A3C", "#D4A359"])
    scale = height / 1080.0
    canvas = Image.new("RGB", (width, height), palette[0])
    draw = ImageDraw.Draw(canvas)

    # Left panel: Pomelli studio product hero; Right panel: Stitch website showcase frame
    pad = max(16, round(48 * scale))
    half_w = (width - pad * 3) // 2
    panel_h = height - pad * 2
    with Image.open(pomelli_path) as p_img:
        left_tile = ImageOps.fit(p_img.convert("RGB"), (half_w, panel_h))
        canvas.paste(left_tile, (pad, pad))

    right_x = pad * 2 + half_w
    if site_img_path.is_file():
        with Image.open(site_img_path) as s_img:
            right_tile = ImageOps.fit(s_img.convert("RGB"), (half_w, panel_h), centering=(0.5, 0.0))
            canvas.paste(right_tile, (right_x, pad))
    else:
        draw.rectangle([right_x, pad, right_x + half_w, pad + panel_h], fill="#1E1C22", outline=palette[-1], width=2)
        font_h = ImageFont.load_default(size=max(20, round(48 * scale)))
        font_s = ImageFont.load_default(size=max(14, round(24 * scale)))
        draw.text((right_x + half_w // 2, height // 2 - round(30 * scale)), brand["name"], fill=palette[1], anchor="mm", font=font_h)
        draw.text((right_x + half_w // 2, height // 2 + round(24 * scale)), brand["tagline"].upper(), fill=palette[-1], anchor="mm", font=font_s)

    comp_dir = project_dir / "hyperframes" / "brand_reveal"
    comp_dir.mkdir(parents=True, exist_ok=True)
    comp_png = comp_dir / "composite.png"
    canvas.save(comp_png)

    ok, err = _render_animated_zoom_mp4(comp_png, out_path, width=width, height=height, fps=fps, duration=duration)
    if not ok:
        return {"ok": False, "error": f"Brand reveal render failed: {err}"}

    info = probe_media(out_path)
    if not info.get("ok"):
        return {"ok": False, "error": f"Brand reveal probe failed: {info.get('error')}"}

    rec = record_receipt(
        project_dir,
        artifact_id=shot["id"],
        stage="shot",
        tool="pomelli_stitch_hyperframes",
        model="ffmpeg-animated-composite",
        rel_file_path=dest_rel,
        duration_sec=info["duration_sec"],
        notes="Composite Pomelli Photoshoot + Stitch website showcase",
    )
    if not rec.get("ok"):
        return {"ok": False, "error": f"Receipt recording failed: {rec.get('error')}"}

    return {
        "ok": True,
        "shot_id": shot["id"],
        "video_path": str(out_path.resolve()),
        "probe": info,
        "receipt": rec["receipt"],
    }


def render_endcard_video(
    project_dir: Path,
    *,
    output_rel: str | None = None,
    prefer_hyperframes: bool = True,
) -> dict[str, Any]:
    """Render the deterministic endcard MP4 honoring manifest geometry, fps, and receipt checks."""
    manifest = read_json(project_dir / "studio.manifest.json")
    width, height, fps = _parse_geometry(manifest)
    html_path = generate_endcard_html(project_dir)

    endcard_shot = next(
        (s for s in manifest["shots"] if s["tool"] == "hyperframes_endcard"),
        None,
    )
    if not endcard_shot:
        return {"ok": False, "error": "No shot with tool='hyperframes_endcard' found in manifest."}

    dest_rel = output_rel or endcard_shot["output_path"]
    out_path = safe_resolve_inside(project_dir, dest_rel)
    duration = float(endcard_shot["duration_sec"])

    engine_used = "ffmpeg-animated-fallback"
    degraded_fallback = True
    hf_bin = find_hyperframes_bin() if prefer_hyperframes else None

    rendered = False
    if hf_bin:
        try:
            res = subprocess.run(
                [hf_bin, "render", str(html_path.parent), "--output", str(out_path)],
                capture_output=True,
                text=True,
                check=False,
                timeout=ENCODE_TIMEOUT_SEC,
            )
            if res.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 1024:
                rendered = True
                engine_used = "hyperframes-cli"
                degraded_fallback = False
        except subprocess.TimeoutExpired:
            rendered = False

    if not rendered:
        brand = manifest["brand"]
        palette = brand.get("palette", ["#121214", "#EDE7DC", "#8C5A3C", "#D4A359"])
        scale = height / 1080.0
        frame_img = project_dir / "hyperframes" / "endcard" / "fallback_card.png"
        img = Image.new("RGB", (width, height), palette[0])
        draw = ImageDraw.Draw(img)
        # Rich luxury textured architectural frame lines so frame variance & polish are authentic
        margin = max(14, round(36 * scale))
        draw.rectangle([margin, margin, width - margin, height - margin], outline=palette[2], width=max(1, round(2 * scale)))
        font_lg = ImageFont.load_default(size=max(32, round(96 * scale)))
        font_sm = ImageFont.load_default(size=max(14, round(32 * scale)))
        draw.text((width // 2, round(height * 0.44)), brand["name"], fill=palette[1], anchor="mm", font=font_lg)
        half_rule = round(120 * scale)
        rule_y = round(height * 0.51)
        draw.line([(width // 2 - half_rule, rule_y), (width // 2 + half_rule, rule_y)], fill=palette[-1], width=max(2, round(3 * scale)))
        draw.text((width // 2, round(height * 0.57)), brand["tagline"].upper(), fill=palette[-1], anchor="mm", font=font_sm)
        img.save(frame_img)

        ok, err = _render_animated_zoom_mp4(frame_img, out_path, width=width, height=height, fps=fps, duration=duration)
        if not ok:
            return {"ok": False, "error": f"Endcard render failed: {err}"}

    info = probe_media(out_path)
    if not info.get("ok"):
        return {"ok": False, "error": f"Endcard probe failed: {info.get('error')}"}

    rec = record_receipt(
        project_dir,
        artifact_id=endcard_shot["id"],
        stage="shot",
        tool="hyperframes_endcard",
        model=engine_used,
        rel_file_path=dest_rel,
        duration_sec=info["duration_sec"],
        notes=f"Rendered endcard ({width}x{height}@{fps}fps, degraded_fallback={degraded_fallback})",
    )
    if not rec.get("ok"):
        return {"ok": False, "error": f"Endcard receipt recording failed: {rec.get('error')}"}

    return {
        "ok": True,
        "engine": engine_used,
        "degraded_fallback": degraded_fallback,
        "html_path": str(html_path.resolve()),
        "video_path": str(out_path.resolve()),
        "probe": info,
        "receipt": rec["receipt"],
    }
