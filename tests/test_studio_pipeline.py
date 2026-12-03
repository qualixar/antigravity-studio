"""Adversarial + end-to-end tests for antigravity-studio v0.1.0 (wheel, MCP stdio, all 6 gates)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from antigravity_studio.cli import main as cli_main
from antigravity_studio.gates import run_all_gates, run_cast_drift_gate, sanitize_pil_banner_text
from antigravity_studio.hashing import read_json, sha256_file, write_json_atomic
from antigravity_studio.hyperframes_engine import (
    generate_endcard_html,
    lint_hyperframes_flicker,
)
from antigravity_studio.manifest import (
    build_kairo_manifest,
    validate_manifest,
    write_starter_project,
)
from antigravity_studio.media import master_commercial
from antigravity_studio.state import (
    compute_next_step,
    ingest_downloaded_file,
    load_state,
    record_attempt_failure,
    record_receipt,
    record_user_review,
    set_execution_mode,
    shot_drift_passed,
    summarize_status,
)
from antigravity_studio.tool_registry import load_all
from tests.helpers import (
    FFMPEG,
    make_rich_motion_clip,
    make_solid_clip,
    make_textured_png,
    make_wav,
    populate_valid_assets,
    setup_3shot_project,
)

_make_rich_motion_clip, _make_solid_clip, _make_textured_png = make_rich_motion_clip, make_solid_clip, make_textured_png
_make_wav, _populate_valid_assets, _setup_3shot_project = make_wav, populate_valid_assets, setup_3shot_project



def _venv_bin(venv_dir: Path, name: str) -> Path:
    """Console scripts live in bin/ on POSIX and Scripts/<name>.exe on Windows."""
    if os.name == "nt":
        return venv_dir / "Scripts" / f"{name}.exe"
    return venv_dir / "bin" / name

def test_kairo_manifest_contract_and_negative_semantic_checks() -> None:
    manifest = build_kairo_manifest()
    ok_res = validate_manifest(manifest)
    assert ok_res["ok"] is True, ok_res["issues"]
    assert ok_res["metrics"]["shot_count"] == 8
    assert ok_res["metrics"]["planned_duration_sec"] == 60.0

    # Duplicate cast ID + duplicate output path + reserved path collision must fail
    bad = build_kairo_manifest()
    bad["cast"].append({**bad["cast"][0], "reference_path": "cast/dup.png"})
    bad["shots"][1]["output_path"] = bad["shots"][0]["output_path"]
    bad["audio"]["score_path"] = "state.json"
    bad_res = validate_manifest(bad)
    assert bad_res["ok"] is False
    assert any("Duplicate cast id" in i for i in bad_res["issues"])
    assert any("duplicates path" in i for i in bad_res["issues"])
    assert any("reserved studio state" in i for i in bad_res["issues"])

    # Malformed non-dict or bad field types must return structured failure, never crash
    assert validate_manifest(["not", "a", "dict"])["ok"] is False
    malformed = build_kairo_manifest()
    malformed["shots"][0]["order"] = "not-an-int"  # type: ignore[assignment]
    assert validate_manifest(malformed)["ok"] is False


def test_artifact_id_path_traversal_and_corrupted_state_rejected(tmp_path: Path) -> None:
    write_starter_project(tmp_path)
    (tmp_path / "brand" / "ok.txt").write_text("hi", encoding="utf-8")

    # Path traversal in artifact_id must fail cleanly
    res = record_receipt(
        tmp_path,
        artifact_id="../../evil",
        stage="research",
        tool="test",
        model="test",
        rel_file_path="brand/ok.txt",
    )
    assert res["ok"] is False
    assert not (tmp_path.parent / "evil.receipt.json").exists()

    # Corrupted state.json (list instead of object) must return structured error, not traceback
    (tmp_path / "state.json").write_text("[1, 2, 3]", encoding="utf-8")
    nxt = compute_next_step(tmp_path)
    assert nxt["ok"] is False
    assert nxt["stage"] == "state_error"


def test_full_end_to_end_passes_all_6_gates_and_detects_stale_gates(tmp_path: Path) -> None:
    manifest = _setup_3shot_project(tmp_path)
    _populate_valid_assets(tmp_path, manifest)

    # Mastering must require score unless explicitly allowed
    assert compute_next_step(tmp_path)["stage"] == "master"
    m_res = master_commercial(tmp_path)
    assert m_res["ok"] is True, m_res
    assert m_res["score_mixed"] is True

    # Run all 6 fail-closed gates
    assert compute_next_step(tmp_path)["stage"] == "verify"
    v_res = run_all_gates(tmp_path)
    assert v_res["overall_pass"] is True, json.dumps(v_res.get("report"), indent=2)
    assert (tmp_path / "exports" / "gates-sheet.jpg").is_file()
    assert summarize_status(tmp_path)["next_step"]["stage"] == "complete"

    # ADVERSARIAL: tampering/mutating manifest invalidates stale gates.json!
    manifest["title"] = "KAIRO — Tampered After Gates"
    write_json_atomic(tmp_path / "studio.manifest.json", manifest)
    after_tamper = compute_next_step(tmp_path)
    assert after_tamper["stage"] == "verify"
    assert "stale" in after_tamper.get("reason", "")


def test_adversarial_gates_reject_black_freeze_flat_and_missing_score(tmp_path: Path) -> None:
    manifest = _setup_3shot_project(tmp_path)
    _populate_valid_assets(tmp_path, manifest)

    # 1. Missing score rejected by mastering
    (tmp_path / "audio" / "score_master.wav").unlink()
    no_score = master_commercial(tmp_path)
    assert no_score["ok"] is False
    assert "score_master" in no_score["error"]

    # Restore score, then replace shot_01 with a 5s pure black clip -> Gate 2 AND Gate 3 must FAIL!
    _make_wav(tmp_path / "audio" / "score_master.wav", duration=14.0)
    record_receipt(tmp_path, artifact_id="score_master", stage="score", tool="flow_music", model="lyria-3", rel_file_path="audio/score_master.wav", duration_sec=14.0)

    _make_solid_clip(tmp_path / "shots" / "shot_01.mp4", duration=5.0, color="black")
    record_receipt(tmp_path, artifact_id="shot_01", stage="shot", tool="google_flow", model="bad", rel_file_path="shots/shot_01.mp4", duration_sec=5.0)
    g2 = run_cast_drift_gate(tmp_path, shot_id="shot_01")
    assert g2["passed"] is False
    assert any("degenerate/flat" in i for i in g2["issues"])

    m_res = master_commercial(tmp_path)
    assert m_res["ok"] is True
    v_res = run_all_gates(tmp_path)
    assert v_res["overall_pass"] is False
    gate_map = {g["gate_id"]: g for g in v_res["report"]["gates"]}
    assert gate_map["gate_2_cast_drift"]["passed"] is False
    assert gate_map["gate_3_seam_flicker"]["passed"] is False


def test_retry_budget_counts_rejected_attempts_and_escalates(tmp_path: Path) -> None:
    manifest = _setup_3shot_project(tmp_path)
    _populate_valid_assets(tmp_path, manifest)
    # Delete shot_01 and record 3 failed attempts -> must trigger human_escalation
    (tmp_path / "shots" / "shot_01.mp4").unlink()
    for i in range(3):
        res = record_attempt_failure(tmp_path, "shot_01", f"face drift attempt {i}")
        assert res["ok"] is True
    nxt = compute_next_step(tmp_path)
    assert nxt["stage"] == "human_escalation"
    assert nxt["ok"] is False


def test_hyperframes_flicker_linter_catches_race_bug(tmp_path: Path) -> None:
    write_starter_project(tmp_path)
    generate_endcard_html(tmp_path)
    assert lint_hyperframes_flicker(tmp_path)["ok"] is True

    bad = tmp_path / "hyperframes" / "bad_scene.js"
    bad.write_text("gsap.to('.chip', {opacity: 1}); gsap.set('.chip', {opacity: 0});", encoding="utf-8")
    dirty = lint_hyperframes_flicker(tmp_path)
    assert dirty["ok"] is False
    assert len(dirty["issues"]) == 1


def test_cli_human_and_json_modes(tmp_path: Path, capsys) -> None:
    proj = tmp_path / "cli_proj"
    assert cli_main(["init", str(proj), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    # Human mode prints [OK] instead of raw JSON
    assert cli_main(["validate", str(proj)]) == 0
    human_out = capsys.readouterr().out
    assert human_out.startswith("[OK]")


def test_live_mcp_stdio_exchange(tmp_path: Path) -> None:
    async def _run() -> None:
        params = StdioServerParameters(command=sys.executable, args=["-m", "antigravity_studio.cli", "mcp"])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            tool_names = {t.name for t in tools.tools}
            assert len(tools.tools) == 23 + len(load_all())  # 23 hand-written + registry tools
            assert {"studio_review_step", "studio_set_mode"}.issubset(tool_names)

            proj = tmp_path / "mcp_proj"
            init_res = await session.call_tool("studio_init", {"project_dir": str(proj), "execution_mode": "director"})
            assert '"ok": true' in str(init_res.content).lower()
            val_res = await session.call_tool("studio_validate", {"project_dir": str(proj)})
            assert '"ok": true' in str(val_res.content).lower()

            # Write research brief & record receipt -> studio_next_step must pause for user review
            (proj / "brand" / "research_brief.md").write_text("# Brief\nMCP review test.", encoding="utf-8")
            rec_res = await session.call_tool(
                "studio_record_receipt",
                {
                    "project_dir": str(proj),
                    "artifact_id": "research_brief",
                    "stage": "research",
                    "tool": "notebooklm",
                    "model": "standard",
                    "rel_file_path": "brand/research_brief.md",
                },
            )
            assert '"ok": true' in str(rec_res.content).lower()

            nxt_res = await session.call_tool("studio_next_step", {"project_dir": str(proj)})
            assert "await_user_review" in str(nxt_res.content)
            stale_mcp = await session.call_tool(
                "studio_review_step",
                {"project_dir": str(proj), "artifact_id": "research_brief", "approved": True, "expected_sha256": "0" * 64},
            )
            assert "stale_review_target" in str(stale_mcp.content)

            rev_res = await session.call_tool(
                "studio_review_step",
                {"project_dir": str(proj), "artifact_id": "research_brief", "approved": True},
            )
            assert '"ok": true' in str(rev_res.content).lower()
            assert '"brand_dna"' in str(rev_res.content)

            mode_res = await session.call_tool(
                "studio_set_mode",
                {"project_dir": str(proj), "execution_mode": "autopilot"},
            )
            assert '"ok": true' in str(mode_res.content).lower()
            assert '"autopilot"' in str(mode_res.content)

    asyncio.run(_run())


def test_wheel_install_works_outside_repo(tmp_path: Path) -> None:
    """Build an actual wheel and install into an isolated venv outside repo to prove contracts/ are packaged."""
    uv = shutil.which("uv")
    assert uv is not None
    repo_root = Path(__file__).resolve().parents[1]
    dist_dir = tmp_path / "dist"
    res_build = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(dist_dir)],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_build.returncode == 0, res_build.stderr
    wheels = list(dist_dir.glob("*.whl"))
    assert len(wheels) == 1

    venv_dir = tmp_path / "clean_venv"
    assert subprocess.run([uv, "venv", str(venv_dir)], capture_output=True, check=False).returncode == 0
    venv_py = _venv_bin(venv_dir, "python")
    res_inst = subprocess.run(
        [uv, "pip", "install", "--python", str(venv_py), str(wheels[0])],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_inst.returncode == 0, res_inst.stderr

    # Run agstudio init + validate from /tmp (completely outside git repo!)
    ext_proj = tmp_path / "outside_proj"
    agstudio_bin = _venv_bin(venv_dir, "agstudio")
    res_init = subprocess.run(
        [str(agstudio_bin), "init", str(ext_proj), "--json"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_init.returncode == 0, res_init.stderr
    assert json.loads(res_init.stdout)["ok"] is True

    res_val = subprocess.run(
        [str(agstudio_bin), "validate", str(ext_proj), "--json"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_val.returncode == 0, res_val.stderr
    assert json.loads(res_val.stdout)["ok"] is True

    # Prove .antigravity kit is packaged inside the wheel for PyPI consumers
    res_kit = subprocess.run(
        [
            str(venv_py),
            "-c",
            (
                "from importlib.resources import files; "
                "p = files('antigravity_studio').joinpath('antigravity_kit/skills/studio-director/SKILL.md'); "
                "assert p.is_file(), 'missing bundled SKILL.md'; "
                "k = files('antigravity_studio').joinpath('plugin_kit/plugin.json'); "
                "assert k.is_file(), 'missing bundled Antigravity plugin kit'; "
                "m = files('antigravity_studio').joinpath('contracts/movie.manifest.schema.json'); "
                "assert m.is_file(), 'missing movie schema'"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_kit.returncode == 0, res_kit.stderr
    # `uvx antigravity-studio ...` needs a console script named after the package.
    assert _venv_bin(venv_dir, "antigravity-studio").is_file()


def test_gate2_rejects_cast_palette_drift_swap(tmp_path: Path) -> None:
    manifest = _setup_3shot_project(tmp_path)
    _populate_valid_assets(tmp_path, manifest)

    # Replace cast_aarav with dark obsidian/brown portrait and shot_01 with bright white/cyan video
    dark_ref = tmp_path / "cast" / "aarav_ref.png"
    img = Image.new("RGB", (320, 180), "#100805")
    for x in range(0, 320, 4):
        for y in range(0, 180, 4):
            img.putpixel((x, y), (25, 14, 10) if (x + y) % 8 == 0 else (12, 8, 6))
    img.save(dark_ref)
    assert record_receipt(
        tmp_path, artifact_id="cast_aarav", stage="cast", tool="google_flow", model="omni", rel_file_path="cast/aarav_ref.png"
    )["ok"] is True

    # Generate bright high-key white/cyan moving shot (non-flat, smooth continuity, extreme drift vs dark ref)
    shot1 = tmp_path / "shots" / "shot_01.mp4"
    res = subprocess.run(
        [
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0xF5FFFF:s=320x180:d=3.0:r=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3.0",
            "-vf", "drawbox=x='mod(t*60,260)':y=20:w=50:h=140:color=0x80D0FF:t=fill",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(shot1),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert record_receipt(
        tmp_path, artifact_id="shot_01", stage="shot", tool="google_flow", model="omni", rel_file_path="shots/shot_01.mp4", duration_sec=3.0
    )["ok"] is True

    g2 = run_cast_drift_gate(tmp_path, shot_id="shot_01")
    assert g2["passed"] is False
    assert any("drift detected" in issue for issue in g2["issues"])


def test_init_refuses_silent_overwrite_without_force(tmp_path: Path, capsys) -> None:
    proj = tmp_path / "no_clobber"
    assert cli_main(["init", str(proj), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    # Second init without --force must refuse cleanly
    assert cli_main(["init", str(proj), "--json"]) == 1
    out2 = json.loads(capsys.readouterr().out)
    assert out2["ok"] is False
    assert "Refusing to overwrite" in out2["error"]

    # Explicit --force succeeds
    assert cli_main(["init", str(proj), "--force", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_corrupted_state_submaps_and_symlink_escape_rejected(tmp_path: Path, capsys) -> None:
    proj = tmp_path / "sec_proj"
    assert write_starter_project(proj)["ok"] is True

    # Corrupt failed_attempts to a string -> CLI must return structured JSON error, never traceback
    (proj / "state.json").write_text(
        json.dumps({"receipts": {}, "retries": {}, "failed_attempts": "broken", "shot_gates": {}}),
        encoding="utf-8",
    )
    assert cli_main(["next", str(proj), "--json"]) == 1
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert "failed_attempts" in err["error"]

    # Reset valid state and test symlink target refusal
    (proj / "state.json").unlink()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")
    link_in_proj = proj / "brand" / "escape.md"
    link_in_proj.symlink_to(outside)
    rec = record_receipt(
        proj, artifact_id="research_brief", stage="research", tool="notebooklm", model="standard", rel_file_path="brand/escape.md"
    )
    assert rec["ok"] is False
    assert "escape" in rec["error"].lower() or "symlink" in rec["error"].lower()


def test_director_mode_step_review_feedback_and_sha256_invalidation(tmp_path: Path) -> None:
    """Director Mode pauses after each artifact, routes feedback -> regenerate_with_feedback, and invalidates stale approvals on SHA-256 change."""
    proj = tmp_path / "director_proj"
    init_res = write_starter_project(proj, project_id="kairo-director-test")
    assert init_res["ok"] is True
    manifest = read_json(proj / "studio.manifest.json")
    assert manifest["execution_mode"] == "director"

    # Legacy manifest compatibility: removing execution_mode still validates and defaults to director mode
    legacy_manifest = {k: v for k, v in manifest.items() if k != "execution_mode"}
    assert validate_manifest(legacy_manifest)["ok"] is True
    write_json_atomic(proj / "studio.manifest.json", legacy_manifest)

    # 1. Record research_brief -> must pause with await_user_review
    brief_path = proj / "brand" / "research_brief.md"
    brief_path.write_text("# KAIRO Research v1\nInitial arc.", encoding="utf-8")
    assert record_receipt(proj, artifact_id="research_brief", stage="research", tool="notebooklm", model="standard", rel_file_path="brand/research_brief.md")["ok"] is True

    nxt = compute_next_step(proj)
    assert nxt["ok"] is True and nxt["execution_mode"] == "director" and nxt["action"] == "await_user_review"
    assert nxt["artifact_id"] == "research_brief" and nxt["stage"] == "research"
    assert nxt["rel_path"] == "brand/research_brief.md" and nxt["abs_path"] == str(brief_path.resolve())
    assert nxt["feedback_history"] == [] and "research_brief" in nxt["review_prompt"]

    # 2. Requesting changes without feedback must fail cleanly
    assert record_user_review(proj, artifact_id="research_brief", approved=False, feedback="   ")["ok"] is False

    # 3. Requesting changes with creative direction -> regenerate_with_feedback
    req_chg = record_user_review(proj, artifact_id="research_brief", approved=False, feedback="Emphasize matte obsidian brass clasp and 30-year leather patina")
    assert req_chg["ok"] is True and req_chg["status"] == "changes_requested"

    regen = compute_next_step(proj)
    assert regen["ok"] is True and regen["action"] == "regenerate_with_feedback" and regen["artifact_id"] == "research_brief"
    assert regen["feedback"] == "Emphasize matte obsidian brass clasp and 30-year leather patina" and len(regen["feedback_history"]) == 1

    # 4. Regenerate file with new content -> new SHA-256 automatically requires fresh review
    brief_path.write_text("# KAIRO Research v2\nMatte obsidian leather, brass clasp, 30-year patina.", encoding="utf-8")
    assert record_receipt(proj, artifact_id="research_brief", stage="research", tool="notebooklm", model="standard", rel_file_path="brand/research_brief.md")["ok"] is True

    after_regen = compute_next_step(proj)
    assert after_regen["action"] == "await_user_review" and after_regen["artifact_id"] == "research_brief" and len(after_regen["feedback_history"]) == 1

    # 5. Approve v2 -> advances to Stage 2 (pomelli_hero)
    approved = record_user_review(proj, artifact_id="research_brief", approved=True)
    assert approved["ok"] is True and approved["status"] == "approved"
    assert approved["next_step"]["stage"] == "brand_dna" and approved["next_step"]["artifact_id"] == "pomelli_hero"

    # 6. Modifying & re-recording research_brief invalidates stale approval automatically via SHA-256!
    brief_path.write_text("# KAIRO Research v3\nUnexpected late edit.", encoding="utf-8")
    assert record_receipt(proj, artifact_id="research_brief", stage="research", tool="notebooklm", model="standard", rel_file_path="brand/research_brief.md")["ok"] is True
    stale_check = compute_next_step(proj)
    assert stale_check["action"] == "await_user_review" and stale_check["artifact_id"] == "research_brief"

    # 7. Verify video shot Director Mode flow (drift check -> await_user_review -> feedback -> regen -> approve)
    shot_proj = tmp_path / "director_shot_proj"
    s_manifest = _setup_3shot_project(shot_proj, execution_mode="director")
    _populate_valid_assets(shot_proj, s_manifest)

    # Approve prerequisites up through cast so we reach shot_01 review directly
    for prereq in ("research_brief", "pomelli_hero", "stitch_site", "cast_aarav", "cast_meera", "cast_kairo_bag"):
        assert record_user_review(shot_proj, artifact_id=prereq, approved=True)["ok"] is True

    shot_review = compute_next_step(shot_proj)
    assert shot_review["action"] == "await_user_review"
    assert shot_review["artifact_id"] == "shot_01"
    assert shot_review["stage"] == "shot"
    assert shot_review.get("drift_strip_path") == "verification/cast_drift/shot_01_strip.jpg"

    assert record_user_review(shot_proj, artifact_id="shot_01", approved=False, feedback="Tighter framing on bag")["ok"]
    shot_regen = compute_next_step(shot_proj)
    assert shot_regen["action"] == "regenerate_with_feedback"
    assert shot_regen["artifact_id"] == "shot_01"
    assert shot_regen["feedback"] == "Tighter framing on bag"

    # Re-render shot_01 with slightly different duration/bytes so SHA-256 changes -> drift check -> fresh review
    _make_rich_motion_clip(shot_proj / "shots" / "shot_01.mp4", duration=5.2)
    assert record_receipt(
        shot_proj,
        artifact_id="shot_01",
        stage="shot",
        tool="google_flow",
        model="gemini-omni-1.2-flash",
        rel_file_path="shots/shot_01.mp4",
        duration_sec=5.2,
    )["ok"]
    assert compute_next_step(shot_proj)["stage"] == "shot_drift_check"
    assert run_cast_drift_gate(shot_proj, shot_id="shot_01")["passed"] is True
    assert compute_next_step(shot_proj)["action"] == "await_user_review"
    assert record_user_review(shot_proj, artifact_id="shot_01", approved=True)["ok"]
    assert compute_next_step(shot_proj)["artifact_id"] == "shot_02"


def test_autopilot_mode_mid_project_switching_and_cli_commands(tmp_path: Path, capsys) -> None:
    """Autopilot flows end-to-end without pausing; studio_set_mode and CLI commands switch modes seamlessly."""
    proj = tmp_path / "mode_switch_proj"
    assert cli_main(["init", str(proj), "--mode", "autopilot", "--json"]) == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["ok"] is True
    assert init_out["execution_mode"] == "autopilot"

    # Record research_brief in autopilot -> advances immediately to brand_dna without pausing
    (proj / "brand" / "research_brief.md").write_text("# Autopilot Brief\nReady.", encoding="utf-8")
    assert record_receipt(
        proj,
        artifact_id="research_brief",
        stage="research",
        tool="notebooklm",
        model="standard",
        rel_file_path="brand/research_brief.md",
    )["ok"] is True
    nxt_auto = compute_next_step(proj)
    assert nxt_auto["execution_mode"] == "autopilot"
    assert nxt_auto["stage"] == "brand_dna"

    # Switch mid-project to director via CLI -> pauses immediately on unapproved research_brief
    assert cli_main(["mode", str(proj), "director", "--json"]) == 0
    mode_out = json.loads(capsys.readouterr().out)
    assert mode_out["ok"] is True
    assert mode_out["previous_mode"] == "autopilot"
    assert mode_out["execution_mode"] == "director"
    assert mode_out["next_step"]["action"] == "await_user_review"
    assert mode_out["next_step"]["artifact_id"] == "research_brief"

    # Submit feedback via CLI `agstudio review --feedback`
    assert cli_main(
        ["review", str(proj), "--artifact", "research_brief", "--feedback", "Swap Stitch bag to black briefcase", "--json"]
    ) == 0
    fb_out = json.loads(capsys.readouterr().out)
    assert fb_out["ok"] is True
    assert fb_out["status"] == "changes_requested"
    assert fb_out["next_step"]["action"] == "regenerate_with_feedback"

    # Approve via CLI `agstudio review --approve`
    assert cli_main(["review", str(proj), "--artifact", "research_brief", "--approve", "--json"]) == 0
    app_out = json.loads(capsys.readouterr().out)
    assert app_out["ok"] is True
    assert app_out["status"] == "approved"
    assert app_out["next_step"]["stage"] == "brand_dna"

    # Reject invalid execution mode cleanly
    bad_mode = set_execution_mode(proj, "turbo")
    assert bad_mode["ok"] is False


def test_phase2_dogfooding_regressions_hyperframes_gate5_and_ascii_banner(tmp_path: Path) -> None:
    """Lock regressions for all 3 Phase-2 dogfooding fixes."""
    # 1. HyperFrames endcard uses CSS @keyframes + #root flex centering and NO window.__seek()
    manifest = _setup_3shot_project(tmp_path, execution_mode="autopilot")
    html_path = generate_endcard_html(tmp_path)
    html_text = html_path.read_text(encoding="utf-8")
    assert "@keyframes fadeRise" in html_text
    assert "@keyframes gentleDrift" in html_text
    assert "#root" in html_text and "display: flex" in html_text and "align-items: center" in html_text
    assert "window.__seek" not in html_text
    assert lint_hyperframes_flicker(tmp_path)["ok"] is True

    # 2. ASCII-safe PIL contact sheet banner helper strips em-dash / en-dash (no tofu boxes)
    cleaned = sanitize_pil_banner_text("KAIRO \u2014 Made to Stay \u2013 30 Years")
    assert cleaned == "KAIRO - Made to Stay - 30 Years"
    assert cleaned.isascii()

    # Use a title with Unicode em-dash & en-dash in the live project
    manifest["title"] = "KAIRO \u2014 Made to Stay \u2013 30 Years"
    write_json_atomic(tmp_path / "studio.manifest.json", manifest)
    _populate_valid_assets(tmp_path, manifest)

    # 3a. Gate 5 ALLOWS longer raw 8.0s Flow/Genie clip for a 5.0s planned shot (media.py trims cleanly)
    _make_rich_motion_clip(tmp_path / "shots" / "shot_01.mp4", duration=8.0)
    assert record_receipt(
        tmp_path,
        artifact_id="shot_01",
        stage="shot",
        tool="google_flow",
        model="gemini-omni-1.2-flash",
        rel_file_path="shots/shot_01.mp4",
        duration_sec=8.0,
    )["ok"] is True
    assert run_cast_drift_gate(tmp_path, shot_id="shot_01")["passed"] is True

    m_long = master_commercial(tmp_path)
    assert m_long["ok"] is True, m_long
    v_long = run_all_gates(tmp_path)
    assert v_long["overall_pass"] is True, json.dumps(v_long.get("report"), indent=2)
    assert (tmp_path / "exports" / "gates-sheet.jpg").is_file()

    # 3b. Gate 5 REJECTS a raw clip shorter than planned duration (3.5s < 5.0s - 0.6s)
    _make_rich_motion_clip(tmp_path / "shots" / "shot_01.mp4", duration=3.5)
    assert record_receipt(
        tmp_path,
        artifact_id="shot_01",
        stage="shot",
        tool="google_flow",
        model="gemini-omni-1.2-flash",
        rel_file_path="shots/shot_01.mp4",
        duration_sec=3.5,
    )["ok"] is True
    assert run_cast_drift_gate(tmp_path, shot_id="shot_01")["passed"] is True
    assert master_commercial(tmp_path)["ok"] is True
    v_short = run_all_gates(tmp_path)
    assert v_short["overall_pass"] is False
    g5 = next(g for g in v_short["report"]["gates"] if g["gate_id"] == "gate_5_duration_tail")
    assert g5["passed"] is False
    assert any("shorter than planned" in issue for issue in g5["issues"])


def test_director_creative_revisions_drift_loop_and_stage_cap(tmp_path: Path) -> None:
    """Fix 1: >3 Director revisions never deadlock, failures reset on success, unchanged rejects don't burn cap, drift failures don't loop, stage derived from manifest."""
    proj = tmp_path / "dir_iter"
    manifest = _setup_3shot_project(proj, execution_mode="director")
    _populate_valid_assets(proj, manifest)
    for pre in ("research_brief", "pomelli_hero", "stitch_site", "cast_aarav", "cast_meera", "cast_kairo_bag"):
        assert record_user_review(proj, artifact_id=pre, approved=True)["ok"]

    # 1a. Two pre-success failures + 4 creative revisions (exceeds default max_retries+1=3) must NOT deadlock
    for rev_idx in range(1, 5):
        assert record_user_review(proj, artifact_id="shot_01", approved=False, feedback=f"Rev {rev_idx}")["ok"]
        # Unchanged-byte re-receipt after creative rejection must fail cleanly without burning attempts
        same = record_receipt(proj, artifact_id="shot_01", stage="shot", tool="google_flow", model="omni", rel_file_path="shots/shot_01.mp4", duration_sec=5.0)
        assert same["ok"] is False and same.get("code") == "unchanged_rejected_artifact"
        assert compute_next_step(proj)["action"] == "regenerate_with_feedback"
        # Two failed generation attempts before success must reset on success
        assert record_attempt_failure(proj, "shot_01", "gen err 1")["ok"]
        assert record_attempt_failure(proj, "shot_01", "gen err 2")["ok"]
        _make_rich_motion_clip(proj / "shots" / "shot_01.mp4", duration=5.0 + rev_idx * 0.1, freq=440 + rev_idx * 40)
        rec = record_receipt(proj, artifact_id="shot_01", stage="shot", tool="google_flow", model="omni", rel_file_path="shots/shot_01.mp4", duration_sec=5.0 + rev_idx * 0.1)
        assert rec["ok"] is True, rec
        assert load_state(proj)["failed_attempts"].get("shot_01") == 0
        assert run_cast_drift_gate(proj, shot_id="shot_01")["passed"] is True
        assert compute_next_step(proj)["action"] == "await_user_review"

    # 1b. Persisted failed drift verdict returns replacement below cap, human_escalation at cap; mismatched stage cannot bypass cap
    _make_solid_clip(proj / "shots" / "shot_01.mp4", duration=5.0, color="black")
    assert record_receipt(proj, artifact_id="shot_01", stage="shot", tool="google_flow", model="bad", rel_file_path="shots/shot_01.mp4", duration_sec=5.0)["ok"]
    assert run_cast_drift_gate(proj, shot_id="shot_01")["passed"] is False
    below_cap = compute_next_step(proj)
    assert below_cap["stage"] == "shot" and below_cap.get("action") == "regenerate_after_drift_failure"
    # Consume remaining cap (attempt 3) and fail drift -> escalates to human_escalation
    _make_solid_clip(proj / "shots" / "shot_01.mp4", duration=5.1, color="black")
    assert record_receipt(proj, artifact_id="shot_01", stage="shot", tool="google_flow", model="bad", rel_file_path="shots/shot_01.mp4", duration_sec=5.1)["ok"]
    assert run_cast_drift_gate(proj, shot_id="shot_01")["passed"] is False
    assert compute_next_step(proj)["stage"] == "human_escalation"
    # Spoofing stage="research" for manifest shot_01 cannot bypass cap!
    spoof = record_receipt(proj, artifact_id="shot_01", stage="research", tool="google_flow", model="bad", rel_file_path="shots/shot_01.mp4", duration_sec=5.1)
    assert spoof["ok"] is False and spoof.get("stage") == "human_escalation"


def test_stale_sha_and_pre_drift_shot_review_rejected(tmp_path: Path, capsys) -> None:
    """Fix 2: Stale expected_sha256 rejected with stale_review_target; pre-drift shot review rejected; CLI renders digest & strip."""
    proj = tmp_path / "toctou_proj"
    manifest = _setup_3shot_project(proj, execution_mode="director")
    _populate_valid_assets(proj, manifest)

    # Show SHA A for research_brief, overwrite & record SHA B, submit review for SHA A -> rejected!
    nxt_a = compute_next_step(proj)
    sha_a = nxt_a["artifact_sha256"]
    assert sha_a == nxt_a["sha256"] and len(sha_a) == 64
    (proj / "brand" / "research_brief.md").write_text("# KAIRO Brief v2\nUpdated.", encoding="utf-8")
    assert record_receipt(proj, artifact_id="research_brief", stage="research", tool="notebooklm", model="standard", rel_file_path="brand/research_brief.md")["ok"]
    stale = record_user_review(proj, artifact_id="research_brief", approved=True, expected_sha256=sha_a)
    assert stale["ok"] is False and stale.get("code") == "stale_review_target"
    assert cli_main(["review", str(proj), "--artifact", "research_brief", "--approve", "--expected-sha256", sha_a, "--json"]) == 1
    assert json.loads(capsys.readouterr().out).get("code") == "stale_review_target"
    # SHA B stays pending until approved with SHA B
    sha_b = compute_next_step(proj)["artifact_sha256"]
    assert sha_b != sha_a
    assert record_user_review(proj, artifact_id="research_brief", approved=True, expected_sha256=sha_b)["ok"] is True

    for pre in ("pomelli_hero", "stitch_site", "cast_aarav", "cast_meera", "cast_kairo_bag"):
        assert record_user_review(proj, artifact_id=pre, approved=True)["ok"]
    # Human CLI output for shot_01 review must expose artifact_sha256 and drift_strip_path
    assert cli_main(["next", str(proj)]) == 0
    human = capsys.readouterr().out
    assert "artifact_sha256:" in human and "drift_strip_path:" in human

    # Re-record shot_01 without running Gate 2 drift -> pre-drift review MUST be rejected!
    _make_rich_motion_clip(proj / "shots" / "shot_01.mp4", duration=5.3, freq=520)
    assert record_receipt(proj, artifact_id="shot_01", stage="shot", tool="google_flow", model="omni", rel_file_path="shots/shot_01.mp4", duration_sec=5.3)["ok"]
    pre_drift = record_user_review(proj, artifact_id="shot_01", approved=True)
    assert pre_drift["ok"] is False and pre_drift.get("code") == "shot_drift_unverified"


def test_downstream_invalidation_cast_shot_score_and_website_hero(tmp_path: Path) -> None:
    """Fix 3: Cast ref invalidates shot drift; shot/score invalidates master; website/hero.png invalidates stitch_site review."""
    proj = tmp_path / "downstream_proj"
    manifest = _setup_3shot_project(proj, execution_mode="director")
    _populate_valid_assets(proj, manifest)

    # 3a. Approve stitch_site, then modify website/hero.png -> invalidates disk check & review even if HTML unchanged!
    for pre in ("research_brief", "pomelli_hero", "stitch_site"):
        assert record_user_review(proj, artifact_id=pre, approved=True)["ok"]
    _make_textured_png(proj / "website" / "hero.png", "#222024", "#C89B3C")
    assert compute_next_step(proj)["stage"] == "website"
    assert record_receipt(proj, artifact_id="stitch_site", stage="website", tool="stitch_mcp", model="stitch", rel_file_path="website/index.html")["ok"]
    assert compute_next_step(proj)["action"] == "await_user_review"
    assert compute_next_step(proj)["artifact_id"] == "stitch_site"
    assert record_user_review(proj, artifact_id="stitch_site", approved=True)["ok"]

    # 3b. Replacing cast_aarav invalidates shot_01's old drift verdict!
    assert shot_drift_passed(load_state(proj), "shot_01") is True
    _make_textured_png(proj / "cast" / "aarav_master.png", "#334455", "#E0B460")
    assert record_receipt(proj, artifact_id="cast_aarav", stage="cast", tool="google_flow", model="omni", rel_file_path="cast/aarav_master.png")["ok"]
    assert shot_drift_passed(load_state(proj), "shot_01") is False
    for pre in ("cast_aarav", "cast_meera", "cast_kairo_bag"):
        assert record_user_review(proj, artifact_id=pre, approved=True)["ok"]
    assert compute_next_step(proj)["stage"] == "shot_drift_check"
    assert compute_next_step(proj)["artifact_id"] == "shot_01"
    assert run_cast_drift_gate(proj, shot_id="shot_01")["passed"] is True

    # 3c. Master commercial + approve all -> replacing score_master or shot_01 invalidates master receipt & approval!
    for aid in ("shot_01", "shot_02", "shot_03", "score_master"):
        assert record_user_review(proj, artifact_id=aid, approved=True)["ok"]
    assert master_commercial(proj)["ok"] is True
    assert record_user_review(proj, artifact_id="master_commercial", approved=True)["ok"]
    assert run_all_gates(proj)["overall_pass"] is True
    assert compute_next_step(proj)["stage"] == "complete"

    # Replace score_master -> old master receipt & approval invalidated -> must re-master!
    _make_wav(proj / "audio" / "score_master.wav", duration=14.0, freq=330)
    assert record_receipt(proj, artifact_id="score_master", stage="score", tool="flow_music", model="lyria-3", rel_file_path="audio/score_master.wav", duration_sec=14.0)["ok"]
    assert record_user_review(proj, artifact_id="score_master", approved=True)["ok"]
    assert compute_next_step(proj)["stage"] == "master"
    assert record_user_review(proj, artifact_id="master_commercial", approved=True).get("code") == "stale_master_artifact"
    # Re-master, then replace shot_01 -> also invalidates master receipt & approval!
    assert master_commercial(proj)["ok"] and record_user_review(proj, artifact_id="master_commercial", approved=True)["ok"]
    _make_rich_motion_clip(proj / "shots" / "shot_01.mp4", duration=5.2, freq=560)
    assert record_receipt(proj, artifact_id="shot_01", stage="shot", tool="google_flow", model="omni", rel_file_path="shots/shot_01.mp4", duration_sec=5.2)["ok"]
    assert run_cast_drift_gate(proj, shot_id="shot_01")["passed"] and record_user_review(proj, artifact_id="shot_01", approved=True)["ok"]
    assert compute_next_step(proj)["stage"] == "master"


def test_capped_ingest_preserves_bytes_and_mode_switch_warns_rejections(tmp_path: Path) -> None:
    """Fix 4 & Fix 5: Capped/invalid ingest preserves original file & ledger; director->autopilot reports pending_change_requests."""
    proj = tmp_path / "ingest_mode_proj"
    manifest = _setup_3shot_project(proj, execution_mode="director")
    _populate_valid_assets(proj, manifest)

    # Fix 4: Zero-byte ingest & exhausted cap ingest must both fail AND preserve original bytes & receipt!
    orig_path = proj / "shots" / "shot_01.mp4"
    orig_sha = sha256_file(orig_path)
    empty_dl = tmp_path / "empty.mp4"
    empty_dl.write_bytes(b"")
    assert ingest_downloaded_file(proj, source_path=empty_dl, artifact_id="shot_01", stage="shot", tool="google_flow", model="omni", dest_rel_path="shots/shot_01.mp4")["ok"] is False
    assert sha256_file(orig_path) == orig_sha
    assert record_attempt_failure(proj, "shot_01", "fail 1")["ok"]
    assert record_attempt_failure(proj, "shot_01", "fail 2")["ok"]
    replacement = tmp_path / "new_download.mp4"
    _make_rich_motion_clip(replacement, duration=5.4, freq=600)
    ing_res = ingest_downloaded_file(
        proj, source_path=replacement, artifact_id="shot_01", stage="shot",
        tool="google_flow", model="omni", dest_rel_path="shots/shot_01.mp4",
    )
    assert ing_res["ok"] is False and ing_res.get("stage") == "human_escalation"
    assert sha256_file(orig_path) == orig_sha
    assert load_state(proj)["receipts"]["shot_01"]["sha256"] == orig_sha

    # Fix 5: Director -> Autopilot with active changes_requested emits pending_change_requests warning!
    assert record_user_review(proj, artifact_id="research_brief", approved=False, feedback="Needs stronger opening hook")["ok"]
    sw = set_execution_mode(proj, "autopilot")
    assert sw["ok"] is True and sw["execution_mode"] == "autopilot"
    pending = sw.get("pending_change_requests", [])
    assert len(pending) == 1 and pending[0]["artifact_id"] == "research_brief"
    assert "Needs stronger opening hook" in pending[0]["feedback"]
    assert sw.get("warning") and "research_brief" in sw["warning"]
