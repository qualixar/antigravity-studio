"""Pure-Pillow frame comparison math for the reliability gates (no OpenCV, no numpy).

Every threshold below is a heuristic default, recalibrate in pilot. They were chosen to be strict enough
to catch an obviously wrong start frame, endpoint, product or seam, and loose enough that re-encoding
and mild lighting change still pass. The verdict fields are advisory evidence for a gate, not proof.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

# Heuristic default, recalibrate in pilot: working resolution for all comparisons.
ANALYSIS_SIZE = (192, 108)
# Heuristic default, recalibrate in pilot: histogram bins per RGB channel.
HIST_BINS = 64
# Heuristic default, recalibrate in pilot: start-frame adherence (Check 1).
ADHERENCE_HIST_MIN = 0.72
ADHERENCE_LUMA_MIN = 0.78
# Heuristic default, recalibrate in pilot: endpoint distance (Check 2).
ENDPOINT_SPAN_FLOOR = 5.0
ENDPOINT_PASS_MAX = 1.3
ENDPOINT_LOOK_MAX = 2.0
# Heuristic default, recalibrate in pilot: product watch-box tier 1 (Check 3).
WATCH_HIST_MIN = 0.65
WATCH_EDGE_RATIO_MIN = 0.55
WATCH_EDGE_RATIO_MAX = 1.85
WATCH_MIN_ROI_PX = 8
# Heuristic default, recalibrate in pilot: seam continuity between consecutive shots (Check 4).
SEAM_HIST_MIN = 0.75
SEAM_LUMA_MIN = 0.80
# Heuristic default, recalibrate in pilot: watermark corner check (Check 5).
WATERMARK_PATCH_W_FRAC = 0.12
WATERMARK_PATCH_H_FRAC = 0.08
WATERMARK_LUMA_JUMP = 35.0
WATERMARK_EDGE_RATIO = 2.5
WATERMARK_COMPARE_SIZE = (640, 360)
WATERMARK_EDGE_FLOOR = 0.01  # avoids dividing by a zero-edge baseline
# Heuristic default, recalibrate in pilot: edge density = share of pixels with Sobel magnitude above this.
EDGE_MAGNITUDE_THRESHOLD = 32
# Evidence grid layout.
GRID_COLS = 4
GRID_ROWS = 3
GRID_TILE = (520, 293)
GRID_LABEL_H = 22
REF_STRIP_LABELS = ("REF_CAST", "REF_PRODUCT", "KEYFRAME_START")

_SOBEL_X = (-1, 0, 1, -2, 0, 2, -1, 0, 1)
_SOBEL_Y = (-1, -2, -1, 0, 0, 0, 1, 2, 1)


def _rgb(img: Image.Image, size: tuple[int, int] | None = None) -> Image.Image:
    out = img.convert("RGB")
    return out.resize(size, Image.Resampling.BILINEAR) if size and out.size != size else out


def _hist_vector(img: Image.Image) -> list[float]:
    """Normalized 64-bin-per-channel RGB histogram (concatenated, each channel sums to 1)."""
    raw = img.convert("RGB").histogram()
    per_bin = 256 // HIST_BINS
    total = float(img.size[0] * img.size[1]) or 1.0
    vec: list[float] = []
    for channel in range(3):
        base = channel * 256
        vec.extend(sum(raw[base + b * per_bin: base + (b + 1) * per_bin]) / total for b in range(HIST_BINS))
    return vec


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def _mean_abs_diff(a: Image.Image, b: Image.Image) -> float:
    """Mean absolute difference of two same-size grayscale images, 0..255."""
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


def _hist_and_luma(a: Image.Image, b: Image.Image, size: tuple[int, int]) -> tuple[float, float]:
    ra, rb = _rgb(a, size), _rgb(b, size)
    h_sim = _cosine(_hist_vector(ra), _hist_vector(rb))
    l_sim = 1.0 - _mean_abs_diff(ra.convert("L"), rb.convert("L")) / 255.0
    return round(h_sim, 4), round(l_sim, 4)


def edge_density(gray: Image.Image) -> float:
    """Fraction of pixels whose Sobel magnitude (|gx| + |gy|, clipped at 255) exceeds the threshold."""
    gray = gray.convert("L")
    if gray.size[0] < 3 or gray.size[1] < 3:
        return 0.0
    parts = []
    for kernel in (_SOBEL_X, _SOBEL_Y):
        pos = gray.filter(ImageFilter.Kernel((3, 3), kernel, scale=1, offset=0))
        neg = gray.filter(ImageFilter.Kernel((3, 3), tuple(-k for k in kernel), scale=1, offset=0))
        parts.append(ImageChops.add(pos, neg))
    magnitude = ImageChops.add(parts[0], parts[1])
    w, h = gray.size
    # Pillow leaves the 1px border unfiltered (raw copy), so score the interior only.
    hist = magnitude.crop((1, 1, w - 1, h - 1)).histogram()
    return sum(hist[EDGE_MAGNITUDE_THRESHOLD + 1:]) / ((w - 2) * (h - 2))


def start_frame_adherence(start_img: Image.Image, frame_img: Image.Image) -> dict[str, Any]:
    """Check 1: does the generated clip's first frame still look like the supplied start frame."""
    h_sim, l_sim = _hist_and_luma(start_img, frame_img, ANALYSIS_SIZE)
    passed = h_sim >= ADHERENCE_HIST_MIN and l_sim >= ADHERENCE_LUMA_MIN
    return {"verdict": "PASS" if passed else "FAIL", "passed": passed, "h_sim": h_sim, "l_sim": l_sim,
            "thresholds": {"h_sim": ADHERENCE_HIST_MIN, "l_sim": ADHERENCE_LUMA_MIN}}


def _gray_small(img: Image.Image) -> Image.Image:
    return _rgb(img, ANALYSIS_SIZE).convert("L")


def endpoint_distance(start_img: Image.Image, end_img: Image.Image, frames: list[Image.Image]) -> dict[str, Any]:
    """Check 2: how far sampled frames stray from the start/end keyframes, relative to their own span.

    D = max over frames of min(mean|F-A|, mean|F-B|) / max(mean|A-B|, floor).
    """
    if not frames:
        return {"verdict": "UNSCORABLE", "D": None, "per_frame": [], "span": None,
                "reason": "no frames to score"}
    a, b = _gray_small(start_img), _gray_small(end_img)
    span = max(_mean_abs_diff(a, b), ENDPOINT_SPAN_FLOOR)
    per_frame = []
    for frame in frames:
        f = _gray_small(frame)
        per_frame.append(round(min(_mean_abs_diff(f, a), _mean_abs_diff(f, b)) / span, 4))
    worst = max(per_frame)
    verdict = "PASS" if worst <= ENDPOINT_PASS_MAX else "LOOK" if worst <= ENDPOINT_LOOK_MAX else "FLAG"
    return {"verdict": verdict, "D": worst, "per_frame": per_frame, "span": round(span, 4),
            "thresholds": {"pass_max": ENDPOINT_PASS_MAX, "look_max": ENDPOINT_LOOK_MAX}}


def _validate_box(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    try:
        x1, y1, x2, y2 = (float(v) for v in box)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"box must be four numbers [x1,y1,x2,y2], got {box!r}") from exc
    if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in (x1, y1, x2, y2)):
        raise ValueError(f"box values must be finite and within [0,1], got {box!r}")
    if not (x1 < x2 and y1 < y2):
        raise ValueError(f"box must satisfy x1<x2 and y1<y2, got {box!r}")
    return x1, y1, x2, y2


def watch_box_tier1(
    frame_img: Image.Image, ref_img: Image.Image, box: tuple[float, float, float, float]
) -> dict[str, Any]:
    """Check 3 (tier 1): colour and edge-density similarity of a frame ROI to the product reference."""
    x1, y1, x2, y2 = _validate_box(box)
    frame = frame_img.convert("RGB")
    w, h = frame.size
    px = (math.floor(x1 * w), math.floor(y1 * h), math.ceil(x2 * w), math.ceil(y2 * h))
    roi = frame.crop(px)
    if roi.size[0] < WATCH_MIN_ROI_PX or roi.size[1] < WATCH_MIN_ROI_PX:
        return {"verdict": "UNSCORABLE", "passed": False, "reason": f"ROI {roi.size} below {WATCH_MIN_ROI_PX}px",
                "box_px": px}
    ref = _rgb(ref_img, roi.size)
    h_sim = _cosine(_hist_vector(roi), _hist_vector(ref))
    ref_density = edge_density(ref.convert("L"))
    roi_density = edge_density(roi.convert("L"))
    ratio = roi_density / ref_density if ref_density > 0 else (1.0 if roi_density == 0 else math.inf)
    passed = h_sim >= WATCH_HIST_MIN and WATCH_EDGE_RATIO_MIN <= ratio <= WATCH_EDGE_RATIO_MAX
    return {"verdict": "PASS" if passed else "FAIL", "passed": passed, "h_sim": round(h_sim, 4),
            "edge_ratio": round(ratio, 4) if math.isfinite(ratio) else None, "box_px": px,
            "thresholds": {"h_sim": WATCH_HIST_MIN,
                           "edge_ratio": [WATCH_EDGE_RATIO_MIN, WATCH_EDGE_RATIO_MAX]}}


def seam_continuity(prev_last_img: Image.Image, curr_first_img: Image.Image) -> dict[str, Any]:
    """Check 4: does the first frame of a shot continue the previous shot's last frame."""
    h_sim, l_sim = _hist_and_luma(prev_last_img, curr_first_img, ANALYSIS_SIZE)
    passed = h_sim >= SEAM_HIST_MIN and l_sim >= SEAM_LUMA_MIN
    return {"verdict": "PASS" if passed else "FAIL", "passed": passed, "h_sim": h_sim, "l_sim": l_sim,
            "thresholds": {"h_sim": SEAM_HIST_MIN, "l_sim": SEAM_LUMA_MIN}}


def _corner_patch(img: Image.Image) -> Image.Image:
    w, h = img.size
    pw, ph = max(1, int(w * WATERMARK_PATCH_W_FRAC)), max(1, int(h * WATERMARK_PATCH_H_FRAC))
    return img.crop((w - pw, h - ph, w, h)).convert("L")


def watermark_corner_check(start_img: Image.Image, frame_img: Image.Image) -> dict[str, Any]:
    """Check 5: a bright, high-detail patch that appeared in the bottom-right corner (a generator watermark)."""
    start_patch = _corner_patch(_rgb(start_img, WATERMARK_COMPARE_SIZE))
    frame_patch = _corner_patch(_rgb(frame_img, WATERMARK_COMPARE_SIZE))
    luma_jump = ImageStat.Stat(frame_patch).mean[0] - ImageStat.Stat(start_patch).mean[0]
    start_edges = max(edge_density(start_patch), WATERMARK_EDGE_FLOOR)
    edge_jump = edge_density(frame_patch) / start_edges
    flagged = luma_jump > WATERMARK_LUMA_JUMP and edge_jump > WATERMARK_EDGE_RATIO
    return {"verdict": "FLAG" if flagged else "PASS", "flagged": flagged, "luma_jump": round(luma_jump, 2),
            "edge_jump": round(edge_jump, 3),
            "thresholds": {"luma_jump": WATERMARK_LUMA_JUMP, "edge_jump": WATERMARK_EDGE_RATIO}}


def _pick_indices(n: int, count: int) -> list[int | None]:
    if n <= count:
        return [*range(n), *([None] * (count - n))]
    return [round(i * (n - 1) / (count - 1)) for i in range(count)]


def _fit_tile(img: Image.Image | None, label: str, size: tuple[int, int]) -> Image.Image:
    tile = Image.new("RGB", size, (24, 24, 28))
    if img is not None:
        fitted = ImageOps.contain(img.convert("RGB"), (size[0], size[1] - GRID_LABEL_H))
        tile.paste(fitted, ((size[0] - fitted.size[0]) // 2, GRID_LABEL_H + (size[1] - GRID_LABEL_H - fitted.size[1]) // 2))
    ImageDraw.Draw(tile).text((6, 5), label if img is not None else f"{label} (none)", fill=(240, 240, 240))
    return tile


def evidence_grid(frames: list[Image.Image], refs: dict[str, Image.Image], out_path: Path | str) -> Path:
    """Write a PNG: 12 sampled frames in a 4x3 grid, then a strip of labelled reference images."""
    tw, th = GRID_TILE
    labels = [k for k in REF_STRIP_LABELS if k in refs] + [k for k in refs if k not in REF_STRIP_LABELS]
    strip_count = max(len(labels), 1)
    width = tw * max(GRID_COLS, strip_count)
    canvas = Image.new("RGB", (width, th * GRID_ROWS + th), (12, 12, 14))
    picks = _pick_indices(len(frames), GRID_COLS * GRID_ROWS)
    for slot, idx in enumerate(picks):
        tile = _fit_tile(None if idx is None else frames[idx], f"F{slot + 1}" if idx is None else f"F{idx}", GRID_TILE)
        canvas.paste(tile, ((slot % GRID_COLS) * tw, (slot // GRID_COLS) * th))
    for pos, label in enumerate(labels):
        canvas.paste(_fit_tile(refs[label], label, GRID_TILE), (pos * tw, GRID_ROWS * th))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, format="PNG")
    return out
