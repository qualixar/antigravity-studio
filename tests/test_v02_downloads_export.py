"""Downloads watcher (Flow / Flow Music / Genie / Stitch intake) and Desktop launch packager."""

from __future__ import annotations

import json
import os
import time
import zipfile
from pathlib import Path

from antigravity_studio.downloads import watch_downloads
from antigravity_studio.export import export_desktop
from antigravity_studio.gates import run_all_gates
from antigravity_studio.hashing import read_json, sha256_file, write_json_atomic
from antigravity_studio.media import master_commercial
from antigravity_studio.reel import render_short_reel
from tests.helpers import (
    make_rich_motion_clip,
    make_wav,
    populate_valid_assets,
    setup_3shot_project,
)


def _age(path: Path, seconds: float) -> None:
    past = time.time() - seconds
    os.utime(path, (past, past))


def _fake_downloads(root: Path) -> Path:
    dl = root / "Downloads"
    dl.mkdir()
    make_rich_motion_clip(dl / "flow_monsoon_chase_720p.mp4", duration=1.0)
    make_rich_motion_clip(dl / "genie4-world-walk.mp4", duration=1.0, freq=660)
    make_wav(dl / "Flow Music - Rudra Theme.wav", duration=1.0)
    with zipfile.ZipFile(dl / "stitch-export-rudra-site.zip", "w") as zf:
        zf.writestr("index.html", "<html><body>Rudra</body></html>")
    (dl / "half-done.mp4.crdownload").write_bytes(b"partial")
    (dl / "notes.txt").write_text("ignore me", encoding="utf-8")
    (dl / "broken_clip.mp4").write_bytes(b"not really a video")
    for fp in dl.iterdir():
        _age(fp, 30)
    return dl


def test_watch_downloads_classifies_verifies_copies_and_is_idempotent(tmp_path: Path) -> None:
    dl = _fake_downloads(tmp_path)
    proj = tmp_path / "proj"
    proj.mkdir()

    res = watch_downloads(proj, downloads_dir=str(dl), since_hours=1.0)
    assert res["ok"] is True, res
    kinds = sorted(item["kind"] for item in res["ingested"])
    assert kinds == ["flow_music", "flow_video", "genie_clip", "stitch_export"]
    rejected = {Path(r["source"]).name for r in res["rejected"]}
    assert "broken_clip.mp4" in rejected  # ffprobe verification fails closed
    for item in res["ingested"]:
        dest = proj / item["dest"]
        assert dest.is_file() and sha256_file(dest) == item["sha256"]
        assert (proj / item["receipt"]).is_file()
    # Downloads are copied, never moved or deleted.
    assert (dl / "flow_monsoon_chase_720p.mp4").is_file()

    again = watch_downloads(proj, downloads_dir=str(dl), since_hours=1.0)
    assert again["ingested"] == []
    assert again["metrics"]["already_ingested"] >= 4


def test_watch_downloads_skips_files_still_being_written(tmp_path: Path) -> None:
    dl = tmp_path / "Downloads"
    dl.mkdir()
    make_rich_motion_clip(dl / "flow_fresh.mp4", duration=1.0)  # mtime = now -> still settling
    proj = tmp_path / "proj"
    proj.mkdir()
    res = watch_downloads(proj, downloads_dir=str(dl), since_hours=1.0, settle_sec=10.0)
    assert res["ingested"] == []
    assert res["metrics"]["still_settling"] == 1


def test_watch_downloads_rejects_zip_slip(tmp_path: Path) -> None:
    dl = tmp_path / "Downloads"
    dl.mkdir()
    with zipfile.ZipFile(dl / "stitch-evil.zip", "w") as zf:
        zf.writestr("../../escape.html", "x")
    _age(dl / "stitch-evil.zip", 30)
    proj = tmp_path / "proj"
    proj.mkdir()
    res = watch_downloads(proj, downloads_dir=str(dl), since_hours=1.0)
    assert res["ingested"] == []
    assert any("unsafe" in r["reason"].lower() for r in res["rejected"])


def test_export_desktop_refuses_unverified_and_packages_verified_master(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    manifest = setup_3shot_project(proj)
    populate_valid_assets(proj, manifest)
    assert master_commercial(proj)["ok"] is True
    desktop = tmp_path / "Desktop"

    refused = export_desktop(proj, dest_root=str(desktop))
    assert refused["ok"] is False and "gates" in refused["error"].lower()

    assert run_all_gates(proj)["overall_pass"] is True
    (proj / "captions").mkdir()
    (proj / "captions" / "master.en-IN.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
    res = export_desktop(proj, dest_root=str(desktop))
    assert res["ok"] is True, res
    pkg = Path(res["package_dir"])
    assert pkg.name == f"{manifest['project_id']}-Launch-Package"
    names = {p.name for p in pkg.iterdir()}
    assert {"master.mp4", "thumbnail.jpg", "master.en-IN.srt", "SEO.md", "PACKAGE.json"} <= names
    package = read_json(pkg / "PACKAGE.json")
    assert package["verification"]["gates_overall_pass"] is True
    assert package["files"]["master.mp4"] == sha256_file(pkg / "master.mp4")
    seo = (pkg / "SEO.md").read_text(encoding="utf-8")
    assert manifest["title"] in seo and "altered or synthetic" in seo.lower()

    # Existing package is never silently overwritten.
    assert export_desktop(proj, dest_root=str(desktop))["ok"] is False
    assert export_desktop(proj, dest_root=str(desktop), overwrite=True)["ok"] is True


def test_export_desktop_packages_verified_reel_and_blocks_tampering(tmp_path: Path) -> None:
    proj = tmp_path / "reelproj"
    make_rich_motion_clip(proj / "avatar.mp4", duration=2.0)
    write_json_atomic(proj / "movie.manifest.json", {"kind": "movie", "project_id": "reel-only", "title": "Original Reel"})
    assert render_short_reel(proj, avatar_rel="avatar.mp4", tail_sec=0.5)["ok"] is True
    desktop = tmp_path / "Desktop"
    res = export_desktop(proj, dest_root=str(desktop), master_rel="exports/reel_9x16.mp4")
    assert res["ok"] is True, res
    assert json.loads((Path(res["package_dir"]) / "PACKAGE.json").read_text())["master"]["is_vertical"] is True

    with (proj / "exports" / "reel_9x16.mp4").open("ab") as fh:
        fh.write(b"tamper")
    blocked = export_desktop(proj, dest_root=str(desktop), master_rel="exports/reel_9x16.mp4", overwrite=True)
    assert blocked["ok"] is False and "receipt" in blocked["error"].lower()
