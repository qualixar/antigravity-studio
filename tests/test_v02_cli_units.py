"""In-process coverage for v0.2 CLI commands, doctor, toolpaths, captions helper and derived receipts."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from antigravity_studio import captions, toolpaths
from antigravity_studio.cli import main as cli_main
from antigravity_studio.derived import (
    artifact_id_from_path,
    derived_receipt_is_fresh,
    find_fresh_receipt_for_path,
    load_derived_receipt,
    record_derived_receipt,
)
from antigravity_studio.doctor import run_doctor
from tests.helpers import make_rich_motion_clip


def _json(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


def test_doctor_reports_v02_readiness_fields() -> None:
    res = run_doctor()
    for key in ("version", "antigravity_plugin_installed", "gemini_app_installed", "complex_script_captions"):
        assert key in res
    assert set(res["binaries"]) >= {"ffmpeg", "ffprobe", "uvx", "node", "npx"}


def test_toolpaths_falls_back_to_well_known_dirs(tmp_path: Path, monkeypatch) -> None:
    fake = tmp_path / "bin"
    fake.mkdir()
    tool = fake / ("agstudio-probe-tool.exe" if os.name == "nt" else "agstudio-probe-tool")
    tool.write_text("#!/bin/sh\n", encoding="utf-8")
    tool.chmod(0o755)
    monkeypatch.setattr(toolpaths, "_EXTRA_DIRS", (str(fake),))
    monkeypatch.delenv("AGSTUDIO_STRICT_PATH", raising=False)
    gui_path = r"C:\Windows\System32" if os.name == "nt" else "/usr/bin:/bin"
    monkeypatch.setenv("PATH", gui_path)  # what GUI apps hand to MCP servers
    found = toolpaths.which("agstudio-probe-tool")
    assert found and os.path.normcase(found) == os.path.normcase(str(tool))
    assert toolpaths.which("definitely-not-a-real-binary-xyz") is None
    assert toolpaths.extra_search_dirs() == [str(fake)]


def test_caption_helper_process_entrypoint(tmp_path: Path, monkeypatch, capsys) -> None:
    out = tmp_path / "c.png"
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"items": [{"text": "Hello", "out": str(out),
                                                                         "max_width": 600}]})))
    monkeypatch.setattr(captions, "raqm_available", lambda: True)
    monkeypatch.setattr(captions, "render_caption_png", lambda *a, **k: (100, 40))
    assert captions._main() == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "sizes": [[100, 40]], "layout": "raqm"}

    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    monkeypatch.setattr(captions, "raqm_available", lambda: False)
    assert captions._main() == 0
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_caption_batch_refuses_when_no_shaper_anywhere(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(captions, "raqm_available", lambda: False)
    monkeypatch.setattr(captions, "_shaping_env", lambda: {**os.environ, "PATH": "", "DYLD_FALLBACK_LIBRARY_PATH": ""})
    monkeypatch.setattr(captions.sys, "executable", "/nonexistent/python")
    res = captions.render_caption_batch([{"text": "हिंदी", "out": str(tmp_path / "x.png"), "max_width": 400}])
    assert res["ok"] is False and "fribidi" in res["error"].lower()
    latin = captions.render_caption_batch([{"text": "Plain English", "out": str(tmp_path / "y.png"), "max_width": 400}])
    assert latin["ok"] is True and (tmp_path / "y.png").is_file()


def test_caption_geometry_and_srt_timestamps() -> None:
    assert captions.sec_to_srt_ts(3725.5) == "01:02:05,500"
    x, y = captions.caption_position(600, 100, anchor_bottom_y=5000)
    assert captions.box_inside_safe_zone(x, y, 600, 100)
    assert not captions.box_inside_safe_zone(0, 0, 600, 100)
    assert captions.parse_srt("garbage without timing") == []


def test_derived_receipts_lifecycle(tmp_path: Path) -> None:
    (tmp_path / "exports").mkdir()
    (tmp_path / "exports" / "My Reel!.mp4").write_bytes(b"abc")
    assert artifact_id_from_path("exports/My Reel!.mp4", "fallback") == "my_reel"
    assert artifact_id_from_path("exports/x.mp4", "fallback") == "fallback"
    rec = record_derived_receipt(tmp_path, artifact_id="my_reel", rel_file_path="exports/My Reel!.mp4",
                                 kind="short_reel_9x16", tool="test")
    assert load_derived_receipt(tmp_path, "my_reel")["sha256"] == rec["sha256"]
    assert find_fresh_receipt_for_path(tmp_path, "exports/My Reel!.mp4")["artifact_id"] == "my_reel"
    (tmp_path / "exports" / "My Reel!.mp4").write_bytes(b"changed")
    assert derived_receipt_is_fresh(tmp_path, "my_reel") is False
    assert find_fresh_receipt_for_path(tmp_path, "exports/My Reel!.mp4") is None
    assert load_derived_receipt(tmp_path, "../escape") is None
    with pytest.raises(FileNotFoundError):
        record_derived_receipt(tmp_path, artifact_id="ghost", rel_file_path="exports/none.mp4", kind="x", tool="y")


def test_cli_movie_commands_round_trip(tmp_path: Path, capsys) -> None:
    proj = tmp_path / "rudra"
    assert cli_main(["movie", "init", str(proj), "--project-id", "rudra-cli", "--json"]) == 0
    assert _json(capsys)["ok"] is True
    assert cli_main(["movie", "validate", str(proj), "--json"]) == 0
    assert _json(capsys)["metrics"]["cast_count"] == 4
    assert cli_main(["movie", "status", str(proj)]) == 0
    assert "next_step" in capsys.readouterr().out
    assert cli_main(["movie", "cast-check", str(proj), "--json"]) == 1  # no shots yet -> fail closed
    assert _json(capsys)["passed"] is False
    assert cli_main(["movie", "mix", str(proj), "--json"]) == 1
    mix_error = json.dumps(_json(capsys)).lower()  # fails closed: an unmade music placeholder is skipped, but
    assert "missing" in mix_error or "receipt" in mix_error  # shots with no SHA-256 receipt still stop the mix
    assert cli_main(["movie", "validate", str(tmp_path / "nowhere"), "--json"]) == 1
    capsys.readouterr()


def test_cli_copyright_plugin_downloads_reel_export(tmp_path: Path, capsys) -> None:
    proj = tmp_path / "p"
    assert cli_main(["movie", "init", str(proj), "--json"]) == 0
    capsys.readouterr()
    assert cli_main(["verify-copyright", str(proj), "--json"]) == 0
    assert _json(capsys)["gate_id"] == "gate_7_copyright_originality"

    assert cli_main(["install-plugin", "--target", "antigravity", "--dry-run", "--launcher", "installed",
                     "--plugins-dir", str(tmp_path / "plugins")]) == 0
    assert "[OK]" in capsys.readouterr().out
    assert not (tmp_path / "plugins" / "antigravity-studio").exists()

    dl = tmp_path / "dl"
    dl.mkdir()
    assert cli_main(["watch-downloads", str(proj), "--downloads-dir", str(dl)]) == 0
    assert "ingested: 0" in capsys.readouterr().out

    assert cli_main(["render-reel", str(proj), "--avatar", "missing.mp4", "--json"]) == 1
    assert _json(capsys)["ok"] is False
    assert cli_main(["export-desktop", str(proj), "--dest-root", str(tmp_path / "Desktop"), "--json"]) == 1
    assert "not found" in _json(capsys)["error"].lower()


def test_cli_render_reel_success_human_mode(tmp_path: Path, capsys) -> None:
    make_rich_motion_clip(tmp_path / "a.mp4", duration=1.5)
    assert cli_main(["render-reel", str(tmp_path), "--avatar", "a.mp4", "--tail", "0.5"]) == 0
    assert "reel_path" in capsys.readouterr().out


def test_ffmpeg_fallback_probe_matches_ffprobe(tmp_path: Path) -> None:
    from antigravity_studio.media import _probe_with_ffmpeg, probe_media
    from antigravity_studio.toolpaths import ffprobe_exe
    from tests.helpers import make_wav

    make_rich_motion_clip(tmp_path / "v.mp4", duration=1.5)
    make_wav(tmp_path / "a.wav", duration=1.0)
    (tmp_path / "bad.mp4").write_bytes(b"nope")
    fb = _probe_with_ffmpeg(tmp_path / "v.mp4")
    assert fb["ok"] and fb["has_video"] and fb["has_audio"] and (fb["width"], fb["height"]) == (640, 360)
    assert abs(fb["fps"] - 30) < 0.5 and abs(fb["duration_sec"] - 1.5) < 0.1
    audio = _probe_with_ffmpeg(tmp_path / "a.wav")
    assert audio["ok"] and audio["has_audio"] and not audio["has_video"]
    assert _probe_with_ffmpeg(tmp_path / "bad.mp4")["ok"] is False
    if ffprobe_exe():
        real = probe_media(tmp_path / "v.mp4")
        for key in ("has_video", "has_audio", "width", "height"):
            assert real[key] == fb[key]
        assert abs(real["duration_sec"] - fb["duration_sec"]) < 0.1
