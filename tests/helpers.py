"""Shared media & project fixture helpers for antigravity-studio tests."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from antigravity_studio.gates import run_cast_drift_gate
from antigravity_studio.hashing import read_json, write_json_atomic
from antigravity_studio.hyperframes_engine import render_brand_reveal_video, render_endcard_video
from antigravity_studio.manifest import write_starter_project
from antigravity_studio.state import ingest_downloaded_file, record_receipt
from antigravity_studio.toolpaths import ffmpeg_exe

FFMPEG = ffmpeg_exe() or "ffmpeg"  # bundled FFmpeg, so tests pass on a clean machine


def make_rich_motion_clip(
    out_path: Path,
    *,
    duration: float,
    width: int = 640,
    height: int = 360,
    freq: int = 440,
) -> None:
    """Create a real moving, non-degenerate MP4 clip (testsrc2 has genuine motion + high detail)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=30:duration={duration}",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration}",
            "-af", "volume=-18dB",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"ffmpeg motion clip failed: {res.stderr}"


def make_solid_clip(out_path: Path, *, duration: float, color: str) -> None:
    """Create a degenerate flat solid-color clip (must be caught by Gate 2 & Gate 3!)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s=640x360:r=30:d={duration}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"ffmpeg solid clip failed: {res.stderr}"


def make_wav(out_path: Path, *, duration: float, gain_db: float = -16.0, freq: int = 220) -> None:
    """Create a synthetic WAV audio clip."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration}",
            "-af", f"volume={gain_db}dB",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"ffmpeg wav failed: {res.stderr}"


def make_textured_png(out_path: Path, primary: str, accent: str) -> None:
    """Create a structured non-blank image with high visual variance."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (320, 180), primary)
    draw = ImageDraw.Draw(img)
    for x in range(0, 320, 32):
        draw.rectangle([x, 20, x + 16, 160], fill=accent)
    draw.ellipse([110, 40, 210, 140], fill="#EDE7DC", outline="#121214", width=4)
    img.save(out_path)


def setup_3shot_project(tmp_path: Path, *, execution_mode: str = "autopilot") -> dict[str, Any]:
    """Create a complete 3-shot (Flow + Brand Reveal + Endcard) valid project."""
    write_starter_project(tmp_path, project_id="kairo-e2e-test", execution_mode=execution_mode)
    manifest = read_json(tmp_path / "studio.manifest.json")
    manifest["target_duration_sec"] = 14.0
    manifest["resolution"] = "640x360"
    manifest["shots"] = [
        {**manifest["shots"][0], "id": "shot_01", "order": 1, "duration_sec": 5.0, "output_path": "shots/shot_01.mp4"},
        {**manifest["shots"][6], "id": "shot_02", "order": 2, "duration_sec": 4.0, "anchor_from_shot": "shot_01", "output_path": "shots/shot_02.mp4"},
        {**manifest["shots"][7], "id": "shot_03", "order": 3, "duration_sec": 5.0, "anchor_from_shot": "shot_02", "output_path": "shots/shot_03.mp4"},
    ]
    write_json_atomic(tmp_path / "studio.manifest.json", manifest)
    return manifest


def populate_valid_assets(tmp_path: Path, manifest: dict[str, Any]) -> None:
    """Populate all valid artifacts, receipts, and passing drift verdicts for a 3-shot project."""
    (tmp_path / "brand" / "research_brief.md").write_text("# KAIRO Brief\nGrounded.", encoding="utf-8")
    assert record_receipt(
        tmp_path,
        artifact_id="research_brief",
        stage="research",
        tool="notebooklm",
        model="standard",
        rel_file_path="brand/research_brief.md",
    )["ok"]

    dl = tmp_path / "download_pomelli.png"
    make_textured_png(dl, "#1C1A1E", "#D4A359")
    assert ingest_downloaded_file(
        tmp_path,
        source_path=dl,
        artifact_id="pomelli_hero",
        stage="brand_dna",
        tool="google_pomelli",
        model="photoshoot",
        dest_rel_path="brand/pomelli_hero.png",
    )["ok"]

    (tmp_path / "website" / "index.html").write_text("<html><body>KAIRO</body></html>", encoding="utf-8")
    make_textured_png(tmp_path / "website" / "hero.png", "#121214", "#8C5A3C")
    assert record_receipt(
        tmp_path,
        artifact_id="stitch_site",
        stage="website",
        tool="stitch_mcp",
        model="stitch",
        rel_file_path="website/index.html",
    )["ok"]

    for member, cols in zip(manifest["cast"], (("#2D3A4B", "#D4A359"), ("#3B322C", "#EDE7DC"), ("#1C1C22", "#8C5A3C"))):
        make_textured_png(tmp_path / member["reference_path"], cols[0], cols[1])
        assert record_receipt(
            tmp_path,
            artifact_id=f"cast_{member['id']}",
            stage="cast",
            tool="google_flow",
            model="character-poster",
            rel_file_path=member["reference_path"],
        )["ok"]

    make_rich_motion_clip(tmp_path / "shots" / "shot_01.mp4", duration=5.0)
    assert record_receipt(
        tmp_path,
        artifact_id="shot_01",
        stage="shot",
        tool="google_flow",
        model="gemini-omni-1.2-flash",
        rel_file_path="shots/shot_01.mp4",
        duration_sec=5.0,
    )["ok"]
    assert run_cast_drift_gate(tmp_path, shot_id="shot_01")["passed"] is True

    br = render_brand_reveal_video(tmp_path, shot_id="shot_02")
    assert br["ok"] is True, br
    assert run_cast_drift_gate(tmp_path, shot_id="shot_02")["passed"] is True

    ec = render_endcard_video(tmp_path, prefer_hyperframes=False)
    assert ec["ok"] is True, ec
    assert run_cast_drift_gate(tmp_path, shot_id="shot_03")["passed"] is True

    make_wav(tmp_path / "audio" / "score_master.wav", duration=14.0)
    assert record_receipt(
        tmp_path,
        artifact_id="score_master",
        stage="score",
        tool="flow_music",
        model="lyria-3",
        rel_file_path="audio/score_master.wav",
        duration_sec=14.0,
    )["ok"]
