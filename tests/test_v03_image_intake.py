"""M3: image-first downloads (Nano Banana keyframes, Flow/Pomelli stills) are ingested, not dropped."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PIL import Image

from antigravity_studio.downloads import DEST_DIRS, classify_download, watch_downloads
from antigravity_studio.hashing import read_json, sha256_file


def _age(path: Path, seconds: float = 30) -> None:
    past = time.time() - seconds
    os.utime(path, (past, past))


def _image(path: Path, size: tuple[int, int] = (128, 96), fmt: str | None = None) -> Path:
    Image.new("RGB", size, (200, 80, 40)).save(path, format=fmt)
    _age(path)
    return path


def _scan(tmp_path: Path, dl: Path) -> dict:
    proj = tmp_path / "proj"
    proj.mkdir(exist_ok=True)
    return watch_downloads(proj, downloads_dir=str(dl), since_hours=1.0)


def _downloads(tmp_path: Path) -> Path:
    dl = tmp_path / "Downloads"
    dl.mkdir()
    return dl


def test_classify_image_kinds() -> None:
    assert classify_download(Path("keyframe-01.png")) == "flow_image"
    assert classify_download(Path("sheet.JPG")) == "flow_image"
    assert classify_download(Path("a.jpeg")) == "flow_image"
    assert classify_download(Path("a.webp")) == "flow_image"
    assert classify_download(Path("Pomelli_packshot.jpg")) == "pomelli_image"
    assert classify_download(Path("stitch-home.png")) == "stitch_export"
    assert classify_download(Path("stitch-pomelli.png")) == "stitch_export"
    assert classify_download(Path("logo.svg")) is None
    assert classify_download(Path("pic.png.crdownload")) is None
    assert DEST_DIRS["flow_image"] == "assets/images"
    assert DEST_DIRS["pomelli_image"] == "assets/images"


def test_png_accepted_with_receipt(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    _image(dl / "nano-banana-keyframe.png")
    res = _scan(tmp_path, dl)
    assert res["ok"] is True and res["rejected"] == []
    (item,) = res["ingested"]
    assert item["kind"] == "flow_image"
    assert item["dest"] == "assets/images/nano-banana-keyframe.png"
    assert item["facts"] == {"width": 128, "height": 96, "format": "PNG"}
    proj = tmp_path / "proj"
    assert sha256_file(proj / item["dest"]) == item["sha256"]
    receipt = read_json(proj / item["receipt"])
    assert receipt["sha256"] == item["sha256"] and receipt["kind"] == "flow_image"


def test_jpeg_and_webp_accepted(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    _image(dl / "a.jpg", fmt="JPEG")
    _image(dl / "b.webp", fmt="WEBP")
    res = _scan(tmp_path, dl)
    assert sorted(i["facts"]["format"] for i in res["ingested"]) == ["JPEG", "WEBP"]


def test_pomelli_named_jpg_is_pomelli_image(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    _image(dl / "pomelli-product-packshot.jpg", fmt="JPEG")
    res = _scan(tmp_path, dl)
    (item,) = res["ingested"]
    assert item["kind"] == "pomelli_image" and item["dest"].startswith("assets/images/")


def test_stitch_png_still_stitch_export(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    _image(dl / "stitch-landing.png")
    res = _scan(tmp_path, dl)
    (item,) = res["ingested"]
    assert item["kind"] == "stitch_export" and item["dest"].startswith("assets/stitch/")


def test_corrupt_png_rejected_with_reason(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    (dl / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"garbage" * 10)
    _age(dl / "broken.png")
    res = _scan(tmp_path, dl)
    assert res["ingested"] == []
    (rej,) = res["rejected"]
    assert rej["kind"] == "flow_image" and "unreadable image" in rej["reason"]
    assert not (tmp_path / "proj" / "assets" / "images").exists()


def test_truncated_png_rejected(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    good = _image(dl / "good.png", size=(256, 256))
    data = good.read_bytes()
    good.unlink()
    (dl / "cut.png").write_bytes(data[: len(data) // 2])
    _age(dl / "cut.png")
    res = _scan(tmp_path, dl)
    assert res["ingested"] == [] and len(res["rejected"]) == 1


def test_tiny_image_rejected(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    _image(dl / "icon.png", size=(10, 10))
    _image(dl / "thin.png", size=(500, 63))
    res = _scan(tmp_path, dl)
    assert res["ingested"] == []
    assert len(res["rejected"]) == 2
    assert all("too small" in r["reason"] for r in res["rejected"])


def test_wrong_format_behind_extension_rejected(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    _image(dl / "really-a-gif.png", size=(100, 100), fmt="GIF")
    res = _scan(tmp_path, dl)
    assert res["ingested"] == []
    assert "format" in res["rejected"][0]["reason"]


def test_rescan_is_idempotent(tmp_path: Path) -> None:
    dl = _downloads(tmp_path)
    _image(dl / "keyframe.png")
    first = _scan(tmp_path, dl)
    assert len(first["ingested"]) == 1
    again = _scan(tmp_path, dl)
    assert again["ingested"] == []
    assert again["metrics"]["already_ingested"] == 1
