"""Faceless projects, Ken Burns motion, versioned cuts, mix polish, the manifest router and the stage graph."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import (
    cuts,
    faceless,
    ken_burns,
    manifest_router,
    mix_transitions,
    stage_graph,
    vault,
)
from antigravity_studio.errors import StudioError
from antigravity_studio.gates import run_all_gates
from antigravity_studio.hashing import read_json
from antigravity_studio.media import probe_media
from antigravity_studio.movie_manifest import apply_edl
from antigravity_studio.movie_mix import movie_mix
from antigravity_studio.state import (
    compute_next_step,
    record_receipt,
    record_user_review,
    summarize_status,
)
from tests.helpers import make_rich_motion_clip, make_solid_clip, make_textured_png
from tests.test_v02_movie import _build_project


def _faceless(tmp_path: Path, n: int = 3, hero: int = 0, approve: bool = True) -> Path:
    project = tmp_path / "f"
    tmp_path.mkdir(parents=True, exist_ok=True)
    beats = tmp_path / "beats.json"
    beats.write_text(json.dumps([{"narration": f"line {i}", "duration_sec": 1.0, "hero": i < hero} for i in range(n)]))
    res = faceless.studio_faceless_init(project_dir=str(project), title="Test film", beats_json=str(beats))
    assert res["ok"] and res["beats"] == n
    if approve:
        for beat in vault.load_manifest(project)["beats"]:
            rel = f"keyframes/{beat['id']}.png"
            make_textured_png(project / rel, "#203040", "#CCAA55")
            vault.record_keyframe(project, beat["id"], "start", rel, "approved")
    return project


def _render_all(project: Path) -> dict[str, Any]:
    res = ken_burns.render_ken_burns(project, None, 24)
    assert res["ok"], res
    return res


# --------------------------------------------------------------------------- faceless init


def test_faceless_init_variants_and_errors(tmp_path: Path) -> None:
    project = tmp_path / "p"
    res = faceless.studio_faceless_init(project_dir=str(project), title="T", n_beats=6, hero_i2v_budget=1)
    manifest = read_json(project / "faceless.manifest.json")
    assert res["ok"] and manifest["schema_version"] == "2.0.0" and manifest["kind"] == "faceless"
    assert [b["motion"] for b in manifest["beats"][:5]] == list(faceless.MOTION_PRESETS)
    assert manifest["beats"][0]["output_path"] == "clips/beat_01.mp4" and (project / "keyframes").is_dir()
    with pytest.raises(StudioError, match="already has"):
        faceless.studio_faceless_init(project_dir=str(project), title="T", n_beats=2)
    cases = [
        {"n_beats": 0},
        {"n_beats": 3, "hero_i2v_budget": -1},
        {"beats_json": str(tmp_path / "missing.json")},
    ]
    for case in cases:
        with pytest.raises(StudioError):
            faceless.studio_faceless_init(project_dir=str(tmp_path / "q"), title="T", **case)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(StudioError, match="not valid JSON"):
        faceless.studio_faceless_init(project_dir=str(tmp_path / "q"), title="T", beats_json=str(bad))
    bad.write_text('{"a": 1}')
    with pytest.raises(StudioError, match="non-empty list"):
        faceless.studio_faceless_init(project_dir=str(tmp_path / "q"), title="T", beats_json=str(bad))
    bad.write_text(json.dumps([{"hero": True}, {"hero": True}, "plain text"]))
    with pytest.raises(StudioError, match="budget"):
        faceless.studio_faceless_init(project_dir=str(tmp_path / "q"), title="T", beats_json=str(bad), hero_i2v_budget=1)
    bad.write_text(json.dumps(["plain text", {"motion": "spin"}]))
    with pytest.raises(StudioError, match="motion"):
        faceless.studio_faceless_init(project_dir=str(tmp_path / "q"), title="T", beats_json=str(bad))
    _build_project(tmp_path / "m")
    with pytest.raises(StudioError, match="movie project"):
        faceless.studio_faceless_init(project_dir=str(tmp_path / "m"), title="T", n_beats=2)


def test_faceless_status_next_steps(tmp_path: Path) -> None:
    project = _faceless(tmp_path, approve=False)
    assert "keyframes" in faceless.faceless_status(project)["next_step"]
    project = _faceless(tmp_path / "again")
    assert "ken-burns" in faceless.faceless_status(project)["next_step"]
    _render_all(project)
    assert "cut rough" in faceless.faceless_status(project)["next_step"]
    vault.update_manifest(project, lambda m: m.update(hero_i2v_budget=0, beats=[{**m["beats"][0], "hero": True}]))
    st = faceless.faceless_status(project)
    assert st["ok"] is False and "budget" in st["next_step"]
    assert faceless.faceless_status(tmp_path / "nowhere")["ok"] is False


# --------------------------------------------------------------------------- Ken Burns


@pytest.mark.parametrize("fps", [24, 30, 60])
def test_ken_burns_fps(tmp_path: Path, fps: int) -> None:
    project = _faceless(tmp_path, n=1)
    res = ken_burns.studio_render_ken_burns(project_dir=str(project), beat_id="beat_01", fps=fps)
    info = probe_media(project / "clips" / "beat_01.mp4")
    assert res["ok"] and abs(info["fps"] - fps) < 0.5 and abs(info["duration_sec"] - 1.0) < 0.2
    assert (info["width"], info["height"]) == (1920, 1080)
    assert read_json(project / "state.json")["receipts"]["beat_01"]["tool"] == "ffmpeg-ken-burns"


def test_every_preset_renders_and_rerender_is_not_capped(tmp_path: Path) -> None:
    project = _faceless(tmp_path, n=5)
    res = _render_all(project)
    assert [r["motion"] for r in res["rendered"]] == list(faceless.MOTION_PRESETS)
    for _ in range(4):  # more renders than the bounded generation retry cap
        assert ken_burns.render_ken_burns(project, "beat_02", 24)["rendered"]


def test_ken_burns_skips_and_errors(tmp_path: Path) -> None:
    project = _faceless(tmp_path, n=3, hero=1)
    vault.record_keyframe(project, "beat_03", "start", "keyframes/beat_03.png", "candidate")
    res = ken_burns.render_ken_burns(project, None, 30)
    reasons = {s["id"]: s["reason"] for s in res["skipped"]}
    assert "hero" in reasons["beat_01"] and "not approved" in reasons["beat_03"] and len(res["rendered"]) == 1
    assert "Approve keyframes" in ken_burns.render_ken_burns(_faceless(tmp_path / "x", n=1, approve=False), None, 30)["next_step"]
    assert "hero" in ken_burns.render_ken_burns(project, "beat_01", 30)["skipped"][0]["reason"]
    with pytest.raises(StudioError, match="not approved"):
        ken_burns.render_ken_burns(project, "beat_03", 30)
    with pytest.raises(StudioError, match="fps must"):
        ken_burns.render_ken_burns(project, None, 25)
    with pytest.raises(StudioError, match="No beat"):
        ken_burns.render_ken_burns(project, "ghost", 30)
    with pytest.raises(StudioError, match="Unknown motion"):
        ken_burns.zoompan_expressions("spin", 10, 30)
    (project / "keyframes" / "beat_02.png").write_bytes(b"not an image")  # tampered after its receipt
    assert any("receipt" in s["reason"] for s in ken_burns.render_ken_burns(project, None, 30)["skipped"])
    record_receipt(project, artifact_id="kf_beat_02_start", stage="keyframe", tool="x", model="x",
                   rel_file_path="keyframes/beat_02.png")
    with pytest.raises(StudioError, match="could not render"):
        ken_burns.render_ken_burns(project, "beat_02", 30)


# --------------------------------------------------------------------------- cuts (faceless)


def test_rough_director_final_cuts_are_versioned(tmp_path: Path) -> None:
    project = _faceless(tmp_path)
    _render_all(project)
    r1 = cuts.studio_cut_rough(project_dir=str(project))
    r2 = cuts.studio_cut_rough(project_dir=str(project))
    assert (r1["path"], r2["path"]) == ("cuts/rough_v1.mp4", "cuts/rough_v2.mp4")
    assert abs(r1["duration_sec"] - 3.0) < 0.4 and (project / r1["path"]).is_file() and (project / r2["path"]).is_file()
    d = cuts.studio_cut_director(project_dir=str(project), order=["beat_03", "beat_01"],
                                 trims_json=json.dumps({"beat_01": {"in": 0.2, "out": 0.8}}))
    assert d["clips"] == ["beat_03", "beat_01"] and abs(d["duration_sec"] - 1.6) < 0.4
    cut_info = vault.load_manifest(project)["cuts"]
    assert cut_info["director"] == "cuts/director_v1.mp4" and len(cut_info["versions"]) == 3
    assert cut_info["versions"][0]["sha256"] and cut_info["edl"]["order"] == ["beat_03", "beat_01"]
    final = cuts.studio_cut_final(project_dir=str(project))
    assert final["ok"] and final["path"] == "cuts/final_v1.mp4" and all(g["passed"] for g in final["gates"])
    assert abs(final["metrics"]["duration_sec"] - 1.6) < 0.4  # the final follows the director's edit list
    assert manifest_router.next_step(project)["done"] is True
    graph = stage_graph.load_graph(project)["nodes"]
    assert graph["rough_cut"]["state"] == "needs_approval" and graph["final_cut"]["state"] == "needs_approval"


def test_cut_errors(tmp_path: Path) -> None:
    project = _faceless(tmp_path)
    with pytest.raises(StudioError, match="no valid SHA-256 receipt"):
        cuts.studio_cut_rough(project_dir=str(project))  # clips not rendered yet
    gate = cuts.studio_cut_final(project_dir=str(project))
    assert gate["ok"] is False and any(not g["passed"] for g in gate["gates"])
    _render_all(project)
    with pytest.raises(StudioError, match="edit list"):
        cuts.studio_cut_director(project_dir=str(project), order=["ghost"])
    with pytest.raises(StudioError, match="valid JSON"):
        cuts.studio_cut_director(project_dir=str(project), trims_json="{oops")
    listing_list = tmp_path / "list.json"
    listing_list.write_text('["a"]')
    with pytest.raises(StudioError, match="JSON object"):
        cuts.studio_cut_director(project_dir=str(project), takes_json=str(listing_list))
    listing = tmp_path / "trims.json"
    listing.write_text('{"beat_01": {"in": 0.1, "out": 0.9}}')
    assert cuts.studio_cut_director(project_dir=str(project), trims_json=str(listing))["ok"]
    (project / "clips" / "beat_01.mp4").write_bytes(b"broken")
    assert cuts.studio_cut_final(project_dir=str(project))["ok"] is False


def test_apply_edl_rules() -> None:
    manifest = vault.upgrade_manifest(json.loads(json.dumps(_mini())))
    out = apply_edl(manifest, {"order": ["shot_07", "shot_06"], "trims": {"shot_06": {"in": 0.2, "out": 2.0}}})
    assert [s["id"] for s in out["shots"]] == ["shot_07", "shot_06"] and out["shots"][1]["trim_in_sec"] == 0.2
    assert out["shots"][1]["duration_sec"] == 1.8 and manifest["shots"][0]["duration_sec"] == 2.0  # input untouched
    assert apply_edl(manifest, None) == manifest
    for bad in (
        {"order": ["shot_06", "shot_06"]},
        {"trims": {"ghost": {"in": 0}}},
        {"trims": {"shot_06": {"in": 1.9, "out": 1.0}}},
        {"trims": {"shot_06": {"in": 1.0}}},  # would cut the dialogue line at 0.6s
        {"trims": {"shot_07": {"in": 0.55}}},  # cuts the 0.5s sound cue
    ):
        with pytest.raises(ValueError):
            apply_edl(manifest, bad)


def _mini() -> dict[str, Any]:
    from tests.test_v02_movie import _mini_manifest

    return _mini_manifest()


# --------------------------------------------------------------------------- movie: cuts, polish, router


def test_movie_final_cut_with_director_takes_and_router(tmp_path: Path) -> None:
    _build_project(tmp_path)
    assert manifest_router.detect(tmp_path) == "movie"
    assert compute_next_step(tmp_path)["kind"] == "movie" and summarize_status(tmp_path)["kind"] == "movie"
    take = tmp_path / "shots" / "shot_06_t2.mp4"
    make_rich_motion_clip(take, duration=2.2, freq=700)
    vault.record_take(tmp_path, "shot_06", {"id": "t2", "path": "shots/shot_06_t2.mp4", "lane": "K"})
    rough = cuts.studio_cut_rough(project_dir=str(tmp_path))
    assert rough["clips"] == ["shot_06", "shot_07"]
    cuts.studio_cut_director(project_dir=str(tmp_path), takes_json=json.dumps({"shot_06": "t2"}))
    assert (tmp_path / "shots" / "shot_06.mp4").read_bytes() == take.read_bytes()

    gates = run_all_gates(tmp_path)  # routed: movie projects no longer bypass the gates
    assert gates["kind"] == "movie" and gates["overall_pass"] is False  # no final cut yet (review MEDIUM 16)
    assert [g["gate_id"] for g in gates["gates"] if not g["passed"]] == ["gate_8_final_cut"]
    assert any(g["gate_id"] == "gate_2_cast_vault" for g in gates["gates"])


def test_movie_final_runs_gates_then_mix_and_copies_master(tmp_path: Path) -> None:
    _build_project(tmp_path)
    final = cuts.studio_cut_final(project_dir=str(tmp_path))
    assert final["ok"], final
    assert final["path"] == "cuts/final_v1.mp4" and (tmp_path / "exports" / "movie_master.mp4").is_file()
    assert (tmp_path / "exports" / "movie_master.mp4").read_bytes() == (tmp_path / final["path"]).read_bytes()
    assert manifest_router.next_step(tmp_path)["done"] is True
    again = cuts.studio_cut_final(project_dir=str(tmp_path))
    assert again["path"] == "cuts/final_v2.mp4"


def test_review_through_the_router(tmp_path: Path) -> None:
    _build_project(tmp_path)
    digest = read_json(tmp_path / "state.json")["receipts"]["shot_06"]["sha256"]
    blocked = record_user_review(tmp_path, artifact_id="shot_06", approved=True)
    assert blocked["ok"] is False and blocked["code"] == "shot_drift_unverified"
    assert manifest_router.verify_all(tmp_path)["gates"][2]["passed"]
    ok = record_user_review(tmp_path, artifact_id="shot_06", approved=True, expected_sha256=digest)
    assert ok["ok"] and ok["status"] == "approved"
    stale = record_user_review(tmp_path, artifact_id="shot_06", approved=True, expected_sha256="0" * 64)
    assert stale["code"] == "stale_review_target"
    rejected = record_user_review(tmp_path, artifact_id="shot_06", approved=False, feedback="too dark")
    assert rejected["status"] == "changes_requested"
    assert read_json(tmp_path / "state.json")["creative_revisions"]["shot_06"] == 1
    assert record_user_review(tmp_path, artifact_id="shot_06", approved=False)["ok"] is False
    assert record_user_review(tmp_path, artifact_id="Bad Id", approved=True)["ok"] is False
    assert record_user_review(tmp_path, artifact_id="shot_06", approved="yes")["ok"] is False  # type: ignore[arg-type]
    assert "No recorded receipt" in record_user_review(tmp_path, artifact_id="ghost", approved=True)["error"]
    (tmp_path / "shots" / "shot_07.mp4").write_bytes(b"changed")
    assert "modified" in record_user_review(tmp_path, artifact_id="shot_07", approved=True)["error"]


def test_router_leaves_studio_projects_alone(tmp_path: Path) -> None:
    assert manifest_router.detect(tmp_path) == "none" and manifest_router.route("status", tmp_path) is None
    (tmp_path / "studio.manifest.json").write_text("{}")
    (tmp_path / "movie.manifest.json").write_text("{}")
    assert manifest_router.detect(tmp_path) == "studio" and manifest_router.route("next_step", tmp_path) is None


def test_router_invalid_and_faceless_paths(tmp_path: Path) -> None:
    project = _faceless(tmp_path)
    assert compute_next_step(project)["kind"] == "faceless" and not compute_next_step(project)["done"]
    _render_all(project)
    digest = read_json(project / "state.json")["receipts"]["beat_01"]["sha256"]
    ok = record_user_review(project, artifact_id="beat_01", approved=True, expected_sha256=digest)
    assert ok["ok"] and "next_step" in ok  # faceless beats are stills with motion: no cast drift gate
    assert summarize_status(project)["kind"] == "faceless"
    gates = run_all_gates(project)
    # schema, clips, copyright, score provenance (0.3.2; "score: none" passes), then the missing final cut
    assert [g["passed"] for g in gates["gates"]] == [True, True, True, True, False] and not gates["overall_pass"]
    assert cuts.make_final(project)["ok"]
    assert run_all_gates(project)["overall_pass"]
    (project / "faceless.manifest.json").write_text("{broken")
    assert manifest_router.verify_all(project)["ok"] is False
    broken = tmp_path / "b"
    broken.mkdir()
    (broken / "movie.manifest.json").write_text('{"nope": 1}')
    res = compute_next_step(broken)
    assert res["ok"] is False and res["done"] is False


def test_luma_match_and_jl_cuts(tmp_path: Path) -> None:
    _build_project(tmp_path)
    make_solid_clip(tmp_path / "shots" / "shot_06.mp4", duration=2.2, color="#808080")
    make_solid_clip(tmp_path / "shots" / "shot_07.mp4", duration=2.2, color="#404040")
    for sid in ("shot_06", "shot_07"):
        assert record_receipt(tmp_path, artifact_id=sid, stage="shot", tool="x", model="x",
                              rel_file_path=f"shots/{sid}.mp4")["ok"]
    vault.upsert_entry(tmp_path, "location", {"id": "dam", "name": "Dam", "description": "d", "plates": [], "approved": False})
    vault.update_manifest(tmp_path, lambda m: [s.update(location="dam") for s in m["shots"]])
    plain = movie_mix(tmp_path, output_rel="exports/plain.mp4")
    assert plain["ok"] and plain["metrics"]["luma_match"] is None and plain["metrics"]["jl_cuts"] is None
    polished = movie_mix(tmp_path, output_rel="exports/polished.mp4", luma_match=True, jl_cuts=True, jl_overlap_sec=0.15)
    assert polished["ok"], polished
    luma = polished["metrics"]["luma_match"][0]
    assert abs(luma["delta_before"]) > mix_transitions.LUMA_TOLERANCE and abs(luma["delta_after"]) <= mix_transitions.LUMA_TOLERANCE
    assert polished["metrics"]["jl_cuts"]["joins"][0]["type"] == "L"
    assert abs(polished["metrics"]["duration_sec"] - plain["metrics"]["duration_sec"]) < 0.1  # nothing stretched
    j = movie_mix(tmp_path, output_rel="exports/j.mp4", jl_cuts=True, jl_overlap_sec=0.15,
                  edl={"trims": {"shot_07": {"in": 0.2, "out": 2.0}}})
    assert j["ok"] and j["metrics"]["jl_cuts"]["joins"][0]["type"] == "J"
    none = movie_mix(tmp_path, output_rel="exports/n.mp4", jl_cuts=True, jl_overlap_sec=1.5)
    assert none["ok"] and none["metrics"]["jl_cuts"]["joins"][0]["type"] == "none"
    rejected = movie_mix(tmp_path, output_rel="exports/x.mp4", edl={"order": ["ghost"]})
    assert rejected["ok"] is False and "Edit list" in rejected["error"]


def test_mix_transition_helpers(tmp_path: Path) -> None:
    assert mix_transitions.brightness_offset(0.5, 0.55) is None
    assert mix_transitions.brightness_offset(0.5, 0.3) == 0.2
    assert mix_transitions.brightness_offset(0.9, 0.1) == mix_transitions.MAX_BRIGHTNESS_OFFSET
    assert mix_transitions.edge_luma(tmp_path / "missing.mp4", "first") is None
    plan = mix_transitions.plan_joins(
        [{"native": True, "trim_in": 0.0, "src_dur": 2.0, "dur": 2.0}, {"native": False, "trim_in": 1.0, "src_dur": 2.0, "dur": 1.0}],
        0.2)
    assert plan == [""]


# --------------------------------------------------------------------------- stage graph


def test_stage_graph_states_staleness_and_modes(tmp_path: Path) -> None:
    project = tmp_path / "p"
    first = stage_graph.next_actions(project)
    assert first["mode"] == "director" and first["next"].startswith("Do: Write the story")
    for node in ("story", "beat_sheet", "cast", "bible", "scene_breakdown", "keyframes"):
        stage_graph.set_state(project, node, "approved")
    stage_graph.set_state(project, "animation", "running")
    stage_graph.set_state(project, "cast", "needs_approval")  # re-opening an approved node
    nodes = stage_graph.load_graph(project)["nodes"]
    assert nodes["keyframes"]["state"] == "stale" and nodes["animation"]["state"] == "stale"
    assert nodes["bible"]["state"] == "approved" and nodes["story"]["state"] == "approved"
    assert stage_graph.dependents("cast") == ["keyframes", "storyboard_approval", "animation", "rough_cut", "director_cut",
                                              "final_cut", "export"]
    plan = stage_graph.next_actions(project)
    assert plan["actions"][0] == {"node": "cast", "state": "needs_approval",
                                  "action": "Ask the human to approve 'cast', then run stage approve."}
    assert not any(a["node"] == "keyframes" for a in plan["actions"])  # blocked until cast is approved
    stage_graph.approve(project, "cast")
    redo = stage_graph.next_actions(project)["actions"][0]
    assert redo["node"] == "keyframes" and redo["action"].startswith("Redo (an earlier step changed)")
    assert stage_graph.approve(project, "story") == {"node": "story", "state": "approved", "already": True}
    with pytest.raises(ValueError, match="Unknown stage"):
        stage_graph.set_state(project, "nope", "todo")
    with pytest.raises(ValueError, match="state must"):
        stage_graph.set_state(project, "story", "weird")
    stage_graph.set_state(project, "story", "failed")
    assert stage_graph.next_actions(project)["actions"][0]["action"].startswith("Retry")


def test_stage_modes_decide_approvals(tmp_path: Path) -> None:
    assert [n for n in stage_graph.NODES if stage_graph.requires_approval("producer", n)] == [
        "cast", "scene_breakdown", "storyboard_approval", "final_cut"]
    assert not any(stage_graph.requires_approval("auto", n) for n in stage_graph.NODES)
    assert all(stage_graph.requires_approval("director", n) for n in stage_graph.NODES)
    project = tmp_path / "p"
    assert stage_graph.studio_stage_mode(project_dir=str(project), mode="producer")["mode"] == "producer"
    assert stage_graph.complete(project, "story")["state"] == "approved"  # producer: story needs no human
    assert stage_graph.complete(project, "cast")["state"] == "needs_approval"
    with pytest.raises(StudioError, match="before beat_sheet"):  # review HIGH 9: no approval on unapproved work
        stage_graph.studio_stage_approve(project_dir=str(project), node="cast")
    assert stage_graph.complete(project, "beat_sheet")["state"] == "approved"
    assert stage_graph.studio_stage_approve(project_dir=str(project), node="cast")["state"] == "approved"
    assert stage_graph.mark_changed(project, "story")["graph"]["cast"]["state"] == "stale"
    stage_graph.set_state(project, "story", "approved")
    stage_graph.set_state(project, "beat_sheet", "approved")
    with pytest.raises(ValueError, match="redo it first"):  # a stale stage is redone, not rubber-stamped
        stage_graph.approve(project, "cast")
    stage_graph.set_mode(project, "auto")
    assert stage_graph.mark_changed(project, "bible")["graph"]["bible"]["state"] == "todo"
    with pytest.raises(ValueError):
        stage_graph.set_mode(project, "chaos")
    assert stage_graph.studio_stage_next(project_dir=str(project))["ok"]


def test_stage_next_edge_cases(tmp_path: Path) -> None:
    project = tmp_path / "p"
    for node in stage_graph.NODES:
        stage_graph.set_state(project, node, "approved")
    assert stage_graph.next_actions(project)["done"] is True
    stage_graph.set_state(project, "story", "running")
    plan = stage_graph.next_actions(project)
    assert plan["actions"][0]["action"].endswith("wait for it to finish.")
    fresh = tmp_path / "q"
    stage_graph.set_state(fresh, "story", "failed")
    stage_graph.set_state(fresh, "beat_sheet", "running")
    stage_graph.set_state(fresh, "story", "running")
    blocked = {n: "running" for n in stage_graph.NODES}
    vault.update_manifest(fresh, lambda m: m.update(stage_graph={n: {"state": s} for n, s in blocked.items()}))
    assert stage_graph.touch(fresh, "cast") is None



def test_stage_graph_follows_the_project_facts(tmp_path: Path) -> None:
    """Live E2E finding (3 Dec): 'stage next' said 'Write the story' forever; nothing completed story etc."""
    from antigravity_studio import faceless as fl

    project = tmp_path / "fx"
    fl.init_faceless(project, "Facts", [{"narration": "One."}, {"narration": "Two."}], 0)
    first = stage_graph.next_actions(project)
    assert stage_graph.observe(project)["story"]["state"] == "needs_approval" and "approve 'story'" in first["next"]
    raw = json.loads((project / "faceless.manifest.json").read_text())
    assert not raw.get("stage_graph")  # reading the graph never rewrites the project file
    assert stage_graph.approve(project, "story")["state"] == "approved"
    assert stage_graph.load_graph(project)["nodes"]["story"]["state"] == "approved"  # the human act is stored
    stage_graph.set_mode(project, "auto")
    nodes = stage_graph.observe(project)
    assert [nodes[n]["state"] for n in ("story", "beat_sheet", "cast")] == ["approved"] * 3  # no characters: cast done
    assert nodes["bible"]["state"] == "todo" and nodes["keyframes"]["state"] == "todo"
    with pytest.raises(ValueError, match="asset approve --kind bible"):
        stage_graph.approve(project, "bible")  # the graph never overrides the vault
    out = stage_graph.studio_stage_next(project_dir=str(project))
    assert "style bible" in out["next"]


def test_stage_approve_tool_explains_why(tmp_path: Path) -> None:
    from antigravity_studio import faceless as fl

    project = tmp_path / "fy"
    fl.init_faceless(project, "Why", [{"narration": "One."}], 0)
    with pytest.raises(StudioError) as err:
        stage_graph.studio_stage_approve(project_dir=str(project), node="keyframes")
    assert err.value.failure.code == "stage_not_ready" and "keyframes" in err.value.failure.message
    with pytest.raises(StudioError, match="mode must be"):
        stage_graph.studio_stage_mode(project_dir=str(project), mode="chaos")


def test_production_tools_read_faceless_beats_as_shots(tmp_path: Path) -> None:
    from antigravity_studio import faceless as fl
    from antigravity_studio.production_common import load_manifest

    project = tmp_path / "fz"
    fl.init_faceless(project, "Beats", [{"narration": "One."}, {"narration": "Two."}], 0)
    data = load_manifest(project)
    assert [s["id"] for s in data["shots"]] == ["beat_01", "beat_02"]
    assert "shots" not in json.loads((project / "faceless.manifest.json").read_text())  # read-only view
