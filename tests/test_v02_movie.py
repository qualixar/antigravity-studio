"""Multi-scene movie engine: manifest contract, Rudra template, Cast Vault drift gate, and mix."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from antigravity_studio.captions import parse_srt
from antigravity_studio.derived import derived_receipt_is_fresh
from antigravity_studio.hashing import read_json, write_json_atomic
from antigravity_studio.media import measure_loudness, probe_media
from antigravity_studio.movie import movie_status, run_movie_cast_check, write_movie_project
from antigravity_studio.movie_manifest import validate_movie_manifest
from antigravity_studio.movie_mix import movie_mix
from antigravity_studio.movie_template import build_rudra_template
from antigravity_studio.originality import verify_copyright
from antigravity_studio.state import record_receipt
from tests.helpers import make_rich_motion_clip, make_solid_clip, make_textured_png, make_wav


def _mini_manifest(fmt: str = "long") -> dict[str, Any]:
    """Two characters, two 2-second shots in one scene: small enough to render in CI."""
    m = build_rudra_template("rudra-mini", fmt)
    m["cast_vault"] = [c for c in m["cast_vault"] if c["id"] in ("rudra", "kavya")]
    pick = [s for s in build_rudra_template("rudra-mini", "long")["shots"] if s["id"] in ("shot_06", "shot_07")]
    for order, shot in enumerate(pick, start=1):
        shot.update(order=order, duration_sec=2.0, scene_id="tank_heist")
        shot["dialogue_lines"] = [{**ln, "start_sec": 0.6} for ln in shot["dialogue_lines"]][:1]
        shot["sfx_cues"] = [{**c, "at_sec": 0.5} for c in shot["sfx_cues"]]
    pick[0]["dialogue_lines"][0]["audio_path"] = "dialogue/kavya_line.wav"
    pick[1]["sfx_cues"][0]["path"] = "sfx/valve.wav"
    m["shots"] = pick
    m["scenes"] = [{"id": "tank_heist", "order": 1, "title": "The Tank Heist"}]
    if fmt == "long":
        m["resolution"] = "640x360"
    else:
        m["resolution"] = "360x640"
    m["visual_tail_sec"] = 2.0
    return m


def _build_project(root: Path, fmt: str = "long", *, register_music: bool = True) -> dict[str, Any]:
    m = _mini_manifest(fmt)
    write_json_atomic(root / "movie.manifest.json", m)
    make_textured_png(root / "cast" / "rudra_master.png", "#1C1A1E", "#D4A359")
    make_textured_png(root / "cast" / "kavya_master.png", "#121214", "#8C5A3C")
    for cid in ("rudra", "kavya"):  # M7: reference images need SHA-256 receipts too
        assert record_receipt(root, artifact_id=f"cast_{cid}", stage="cast", tool="flow", model="nano",
                              rel_file_path=f"cast/{cid}_master.png")["ok"]
    for n, shot in enumerate(m["shots"]):
        make_rich_motion_clip(root / shot["output_path"], duration=2.2, freq=300 + 100 * n)
        assert record_receipt(root, artifact_id=shot["id"], stage="shot", tool="google_flow", model="omni-flash",
                              rel_file_path=shot["output_path"])["ok"]
    make_wav(root / "audio" / "rudra_theme.wav", duration=3.0, gain_db=-12.0, freq=110)
    if register_music:  # 0.3.2: a music file in the mix needs its SHA-256 receipt (see score.register_score)
        assert record_receipt(root, artifact_id="music_rudra_theme", stage="score", tool="flow_music",
                              model="flow-music", rel_file_path="audio/rudra_theme.wav")["ok"]
    make_wav(root / "dialogue" / "kavya_line.wav", duration=1.0, gain_db=-14.0, freq=520)
    make_wav(root / "sfx" / "valve.wav", duration=0.6, gain_db=-10.0, freq=900)
    return m


def test_rudra_template_is_valid_original_and_bilingual() -> None:
    for fmt in ("long", "short"):
        m = build_rudra_template(fmt=fmt)
        res = validate_movie_manifest(m)
        assert res["ok"], res["issues"]
        assert 2 <= res["metrics"]["cast_count"] <= 6
        assert res["metrics"]["shot_count"] <= 30
        assert set(res["metrics"]["dialogue_lines_by_lang"]) == {"en-IN", "hi"}
    short = build_rudra_template(fmt="short")
    assert short["aspect_ratio"] == "9:16" and short["resolution"] == "1080x1920"


def test_movie_manifest_semantic_negatives() -> None:
    base = build_rudra_template()

    def issues_for(mutate) -> list[str]:
        m = copy.deepcopy(base)
        mutate(m)
        return validate_movie_manifest(m)["issues"]

    assert any("unknown cast_ref" in i for i in issues_for(lambda m: m["shots"][0]["cast_refs"].append("ghost")))
    assert any("voice profile" in i for i in issues_for(
        lambda m: m["shots"][0]["dialogue_lines"][0].update(lang="ta")))
    assert any("beyond" in i for i in issues_for(lambda m: m["shots"][0]["dialogue_lines"][0].update(start_sec=9.0)))
    assert any("Duplicate shot id" in i for i in issues_for(lambda m: m["shots"][1].update(id="shot_01")))
    assert any("9:16" in i for i in issues_for(lambda m: m.update(format="short")))
    assert issues_for(lambda m: m.update(cast_vault=m["cast_vault"][:1]))  # schema: min 2 characters
    assert issues_for(lambda m: m["shots"].extend(copy.deepcopy(m["shots"][0]) for _ in range(23)))  # > 30 shots
    assert any("does not match" in i or "Unsafe path" in i for i in issues_for(
        lambda m: m["shots"][0].update(output_path="../evil.mp4")))


def test_movie_init_scaffolds_prompts_and_passes_gate7(tmp_path: Path) -> None:
    res = write_movie_project(tmp_path, project_id="rudra-ep1")
    assert res["ok"], res
    prompts = (tmp_path / "PROMPTS.md").read_text(encoding="utf-8")
    assert "Cast Vault posters" in prompts and "shot_08" in prompts and "Avoid:" in prompts
    assert verify_copyright(tmp_path)["passed"] is True
    assert write_movie_project(tmp_path)["ok"] is False  # never silently overwrites
    assert write_movie_project(tmp_path, force=True, fmt="short")["ok"] is True
    status = movie_status(tmp_path)
    assert status["ok"] and status["cast_refs_missing"]
    assert "poster" in status["next_step"].lower()


def test_cast_check_passes_with_strips_and_fails_closed(tmp_path: Path) -> None:
    _build_project(tmp_path)
    res = run_movie_cast_check(tmp_path)
    assert res["passed"] is True, res["issues"]
    for cid in ("rudra", "kavya"):
        strip = tmp_path / res["metrics"]["characters"][cid]["strip_path"]
        assert strip.is_file()
        assert len(res["metrics"]["characters"][cid]["appearances"]) == 2
    assert (tmp_path / "verification" / "cast_vault" / "report.json").is_file()

    # A flat/degenerate re-generation of shot_02 must fail the gate even with a fresh receipt.
    make_solid_clip(tmp_path / "shots" / "shot_07.mp4", duration=2.2, color="black")
    assert record_receipt(tmp_path, artifact_id="shot_07", stage="shot", tool="google_flow", model="omni",
                          rel_file_path="shots/shot_07.mp4")["ok"]
    bad = run_movie_cast_check(tmp_path)
    assert bad["passed"] is False and any("shot_07" in i for i in bad["issues"])


def test_cast_check_requires_receipts(tmp_path: Path) -> None:
    _build_project(tmp_path)
    with (tmp_path / "shots" / "shot_06.mp4").open("ab") as fh:
        fh.write(b"tampered")
    res = run_movie_cast_check(tmp_path)
    assert res["passed"] is False and any("receipt" in i for i in res["issues"])


def test_movie_mix_long_and_short_targets(tmp_path: Path) -> None:
    for fmt, lufs in (("long", -14.0), ("short", -13.0)):
        root = tmp_path / fmt
        root.mkdir()
        m = _build_project(root, fmt)
        res = movie_mix(root)
        assert res["ok"] is True, res
        out = root / "exports" / "movie_master.mp4"
        probe = probe_media(out)
        assert abs(probe["duration_sec"] - (4.0 + 2.0)) < 0.25, probe  # 2 shots + 2 s visual tail
        assert f"{probe['width']}x{probe['height']}" == m["resolution"]
        loud = measure_loudness(out)
        assert abs(loud["integrated_lufs"] - lufs) <= 1.0, (fmt, loud)
        assert res["metrics"]["music_ducked"] is True and res["metrics"]["sfx_files"] == 1
        assert res["metrics"]["dialogue_files"] == 1
        assert derived_receipt_is_fresh(root, "movie_master")
        captions = {Path(c).name for c in res["captions"]}
        assert captions == {"movie.en-IN.srt", "movie.hi.srt"}
        hi = parse_srt((root / "captions" / "movie.hi.srt").read_text(encoding="utf-8"))
        assert hi[0]["start"] == 2.6  # shot_07 starts at 2.0 s + line at 0.6 s
        assert res["gate7"]["passed"] is True


def test_movie_mix_fails_closed_on_missing_audio_and_unverified_shot(tmp_path: Path) -> None:
    _build_project(tmp_path)
    (tmp_path / "sfx" / "valve.wav").unlink()
    res = movie_mix(tmp_path)
    assert res["ok"] is False and "sfx/valve.wav" in json.dumps(res)

    make_wav(tmp_path / "sfx" / "valve.wav", duration=0.6)
    make_rich_motion_clip(tmp_path / "shots" / "shot_06.mp4", duration=2.2, freq=999)  # no new receipt
    res2 = movie_mix(tmp_path)
    assert res2["ok"] is False and "receipt" in res2["error"].lower()
    assert read_json(tmp_path / "movie.manifest.json")["project_id"] == "rudra-mini"
