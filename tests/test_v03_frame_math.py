"""WS4: frame comparison math on synthetic images (no network, no models)."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFilter

from antigravity_studio import frame_math as fm


def solid(value: int | tuple[int, int, int], size: tuple[int, int] = (320, 180)) -> Image.Image:
    color = (value, value, value) if isinstance(value, int) else value
    return Image.new("RGB", size, color)


def noise(seed: int = 1, size: tuple[int, int] = (160, 90)) -> Image.Image:
    rng = random.Random(seed)
    small = Image.new("RGB", size)
    small.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(size[0] * size[1])])
    return small


def checker(lo: int, hi: int, size: tuple[int, int], cell: int = 2) -> Image.Image:
    img = Image.new("RGB", size, (lo,) * 3)
    d = ImageDraw.Draw(img)
    for y in range(0, size[1], cell):
        for x in range(0, size[0], cell):
            if (x // cell + y // cell) % 2:
                d.rectangle([x, y, x + cell - 1, y + cell - 1], fill=(hi,) * 3)
    return img


# --- Check 1: start frame adherence -------------------------------------------------------------
def test_adherence_same_and_reencoded_pass() -> None:
    base = noise(2)
    assert fm.start_frame_adherence(base, base)["verdict"] == "PASS"
    shifted = base.point(lambda v: min(255, v + 3))
    assert fm.start_frame_adherence(base, shifted)["passed"] is True


def test_adherence_different_fails_and_rgba_ok() -> None:
    res = fm.start_frame_adherence(solid((250, 10, 10)), solid((10, 10, 250)))
    assert res["verdict"] == "FAIL" and res["h_sim"] < fm.ADHERENCE_HIST_MIN
    assert fm.start_frame_adherence(solid(100).convert("RGBA"), solid(100))["passed"] is True


def test_adherence_requires_both_thresholds() -> None:
    # same colour distribution, scrambled layout: histogram passes, luma MAE fails
    a = Image.new("RGB", (200, 100), (0, 0, 0))
    ImageDraw.Draw(a).rectangle([0, 0, 99, 99], fill=(255, 255, 255))
    b = a.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    res = fm.start_frame_adherence(a, b)
    assert res["h_sim"] >= fm.ADHERENCE_HIST_MIN and res["l_sim"] < fm.ADHERENCE_LUMA_MIN
    assert res["verdict"] == "FAIL"


# --- Check 2: endpoint distance -----------------------------------------------------------------
def test_endpoint_interpolated_frame_passes() -> None:
    res = fm.endpoint_distance(solid(50), solid(200), [solid(50), solid(125), solid(200)])
    assert res["verdict"] == "PASS" and res["D"] == pytest.approx(0.5, abs=0.01)
    assert len(res["per_frame"]) == 3


def test_endpoint_look_and_flag_bands() -> None:
    a, b = solid(100), solid(110)  # span 10
    assert fm.endpoint_distance(a, b, [solid(120)])["verdict"] == "PASS"  # D=1.0
    look = fm.endpoint_distance(a, b, [solid(125)])  # D=1.5
    assert look["verdict"] == "LOOK" and 1.3 < look["D"] <= 2.0
    flag = fm.endpoint_distance(a, b, [solid(200)])
    assert flag["verdict"] == "FLAG" and flag["D"] > 2.0


def test_endpoint_span_floor_and_worst_frame_wins() -> None:
    res = fm.endpoint_distance(solid(100), solid(100), [solid(104)])  # span floored to 5 -> D=0.8
    assert res["D"] == pytest.approx(0.8, abs=0.01) and res["span"] == fm.ENDPOINT_SPAN_FLOOR
    res = fm.endpoint_distance(solid(100), solid(110), [solid(105), solid(250)])
    assert res["verdict"] == "FLAG"


def test_endpoint_empty_is_unscorable() -> None:
    res = fm.endpoint_distance(solid(1), solid(2), [])
    assert res["verdict"] == "UNSCORABLE" and res["D"] is None


# --- Check 3: watch box ---------------------------------------------------------------------------
def test_watch_box_pass_on_matching_roi() -> None:
    ref = noise(3, (120, 120))
    frame = Image.new("RGB", (400, 300), (30, 30, 30))
    frame.paste(ref.resize((100, 100)), (150, 100))
    box = (150 / 400, 100 / 300, 250 / 400, 200 / 300)
    res = fm.watch_box_tier1(frame, ref, box)
    assert res["verdict"] == "PASS", res
    assert res["box_px"] == (150, 100, 250, 200)


def test_watch_box_fails_on_wrong_colour_and_on_lost_texture() -> None:
    ref = noise(4, (120, 120))
    assert fm.watch_box_tier1(solid((0, 0, 255)), ref, (0, 0, 1, 1))["verdict"] == "FAIL"
    blurred = ref.filter(ImageFilter.GaussianBlur(4))
    res = fm.watch_box_tier1(blurred, ref, (0, 0, 1, 1))
    assert res["verdict"] == "FAIL" and res["edge_ratio"] < fm.WATCH_EDGE_RATIO_MIN


def test_watch_box_flat_reference_and_tiny_roi() -> None:
    flat = solid(120, (100, 100))
    assert fm.watch_box_tier1(flat, flat, (0, 0, 1, 1))["verdict"] == "PASS"  # both edge-free: ratio 1.0
    over = fm.watch_box_tier1(noise(5), flat, (0, 0, 1, 1))  # ref has no edges, ROI has: inf ratio
    assert over["verdict"] == "FAIL" and over["edge_ratio"] is None
    tiny = fm.watch_box_tier1(solid(1, (100, 100)), flat, (0.0, 0.0, 0.05, 0.05))
    assert tiny["verdict"] == "UNSCORABLE" and tiny["passed"] is False


@pytest.mark.parametrize(
    "box",
    [(0.5, 0.1, 0.4, 0.9), (0.1, 0.5, 0.9, 0.5), (-0.1, 0, 1, 1), (0, 0, 1.1, 1), (0, 0, float("nan"), 1),
     (0, 0, 1), ("a", 0, 1, 1)],
)
def test_watch_box_rejects_bad_boxes(box: tuple) -> None:
    with pytest.raises(ValueError):
        fm.watch_box_tier1(solid(1), solid(1), box)  # type: ignore[arg-type]


# --- Check 4: seam ----------------------------------------------------------------------------------
def test_seam_continuity() -> None:
    base = noise(6)
    assert fm.seam_continuity(base, base)["verdict"] == "PASS"
    assert fm.seam_continuity(solid(10), solid(240))["verdict"] == "FAIL"


# --- Check 5: watermark -----------------------------------------------------------------------------
def _with_corner(base: Image.Image, patch: Image.Image) -> Image.Image:
    out = base.copy()
    w, h = out.size
    pw, ph = int(w * 0.12) + 4, int(h * 0.08) + 4
    out.paste(patch.resize((pw, ph)), (w - pw, h - ph))
    return out


def test_watermark_flags_bright_detailed_patch() -> None:
    start = solid(100, (640, 360))
    marked = _with_corner(start, checker(160, 255, (60, 30)))
    res = fm.watermark_corner_check(start, marked)
    assert res["verdict"] == "FLAG" and res["flagged"] is True and res["luma_jump"] > 35


def test_watermark_needs_both_signals() -> None:
    start = solid(100, (640, 360))
    assert fm.watermark_corner_check(start, start)["verdict"] == "PASS"
    bright_flat = _with_corner(start, solid(230, (60, 30)))
    assert fm.watermark_corner_check(start, bright_flat)["verdict"] == "PASS"  # luma only
    detailed_same_luma = _with_corner(start, checker(90, 110, (60, 30), 1))
    assert fm.watermark_corner_check(start, detailed_same_luma)["verdict"] == "PASS"  # edges only


# --- evidence grid and edge density -----------------------------------------------------------------
def test_edge_density_basics() -> None:
    assert fm.edge_density(solid(128)) == 0.0
    assert fm.edge_density(checker(0, 255, (40, 40), 4)) > 0.2
    assert fm.edge_density(Image.new("L", (2, 2))) == 0.0


def test_evidence_grid_full_and_padded(tmp_path: Path) -> None:
    frames = [solid(i * 10, (200, 100)) for i in range(30)]
    out = fm.evidence_grid(frames, {"REF_CAST": solid(1), "REF_PRODUCT": solid(2), "KEYFRAME_START": solid(3)},
                           tmp_path / "sub" / "grid.png")
    assert out.is_file()
    with Image.open(out) as img:
        assert img.format == "PNG"
        assert img.size == (fm.GRID_TILE[0] * 4, fm.GRID_TILE[1] * 4)
    few = fm.evidence_grid(frames[:3], {}, tmp_path / "few.png")  # pads, no refs
    assert few.is_file()
    extra = fm.evidence_grid([], {"OTHER": solid(9), "A": solid(1), "B": solid(2), "C": solid(3), "D": solid(4)},
                             tmp_path / "wide.png")
    with Image.open(extra) as img:
        assert img.size[0] == fm.GRID_TILE[0] * 5


def test_pick_indices_even_spread() -> None:
    idx = fm._pick_indices(100, 12)
    assert idx[0] == 0 and idx[-1] == 99 and len(set(idx)) == 12
    assert fm._pick_indices(2, 4) == [0, 1, None, None]
