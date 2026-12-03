"""E11 progress events, E12 quota-aware continue, E13 `agstudio demo`. No network, no real Google key."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from antigravity_studio import (
    cuts,
    demo,
    ken_burns,
    progress,
    vault,
)
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import sha256_file
from antigravity_studio.media import probe_media
from antigravity_studio.tool_registry import call_tool, load_all, registered_tools
from tests.e11_helpers import T0, Clock, events
from tests.test_v03_faceless_cuts import _faceless, _render_all

# =========================================================================== E11: progress


def test_emit_without_a_project_does_nothing(tmp_path: Path) -> None:
    progress.emit(None, "x", 10.0, "nothing")
    assert list(tmp_path.iterdir()) == []


def test_emit_writes_one_json_line_with_clamped_pct(tmp_path: Path, clock: Clock) -> None:
    progress.emit(tmp_path, "storyboard", 250.0, "over")
    progress.emit(tmp_path, "storyboard", -5.0, "under")
    first, second = events(tmp_path)
    assert set(first) == {"ts", "stage", "pct", "message", "done", "eta_sec"}
    assert first["pct"] == 100.0 and second["pct"] == 0.0 and first["done"] is False
    assert first["ts"] == "2026-12-03T12:00:00.000Z" and first["message"] == "over"


def test_eta_is_measured_from_the_first_event_of_the_run(tmp_path: Path, clock: Clock) -> None:
    progress.emit(tmp_path, "ken_burns", 0.0, "start")
    clock.advance(seconds=10)
    progress.emit(tmp_path, "ken_burns", 50.0, "half")
    clock.advance(seconds=10)
    progress.emit(tmp_path, "ken_burns", 25.0, "odd")
    written = events(tmp_path)
    assert written[0]["eta_sec"] is None  # pct 0: nothing to extrapolate from
    assert written[1]["eta_sec"] == 10.0  # 10 s for 50% -> 10 s left
    assert written[2]["eta_sec"] == 60.0  # 20 s for 25% -> 60 s left


def test_eta_is_none_when_no_time_has_passed_and_zero_when_done(tmp_path: Path, clock: Clock) -> None:
    progress.emit(tmp_path, "s", 40.0, "first")
    progress.emit(tmp_path, "s", 100.0, "end", done=True)
    first, last = events(tmp_path)
    assert first["eta_sec"] is None and last["eta_sec"] == 0.0 and last["done"] is True


def test_a_finished_run_starts_the_next_run_afresh(tmp_path: Path, clock: Clock) -> None:
    progress.emit(tmp_path, "s", 10.0)
    clock.advance(seconds=100)
    progress.emit(tmp_path, "s", 100.0, done=True)
    clock.advance(seconds=1000)
    progress.emit(tmp_path, "s", 10.0, "second run")
    clock.advance(seconds=5)
    progress.emit(tmp_path, "s", 50.0, "second run, half")
    assert events(tmp_path)[-1]["eta_sec"] == 5.0  # not measured from the first run


def test_stages_do_not_share_a_run(tmp_path: Path, clock: Clock) -> None:
    progress.emit(tmp_path, "a", 10.0)
    clock.advance(seconds=50)
    progress.emit(tmp_path, "b", 10.0)
    clock.advance(seconds=10)
    progress.emit(tmp_path, "b", 50.0)
    assert events(tmp_path)[-1]["eta_sec"] == 10.0


def test_the_file_keeps_only_the_last_500_lines(tmp_path: Path, clock: Clock) -> None:
    for n in range(progress.MAX_LINES + 20):
        progress.emit(tmp_path, "s", n % 100, f"event {n}")
    written = events(tmp_path)
    assert len(written) == progress.MAX_LINES
    assert written[-1]["message"] == f"event {progress.MAX_LINES + 19}" and written[0]["message"] == "event 20"


def test_latest_is_the_newest_event_per_stage_and_skips_damaged_lines(tmp_path: Path, clock: Clock) -> None:
    progress.emit(tmp_path, "a", 10.0, "a1")
    progress.emit(tmp_path, "b", 20.0, "b1")
    progress.emit(tmp_path, "a", 30.0, "a2")
    path = tmp_path / progress.PROGRESS_REL
    path.write_text(path.read_text() + "{torn line\n[1, 2]\n" + json.dumps({"no": "stage"}) + "\n")
    newest = progress.latest(tmp_path)
    assert list(newest) == ["a", "b"] and newest["a"]["message"] == "a2" and newest["b"]["pct"] == 20.0
    assert progress.latest(tmp_path / "missing") == {}


def test_unreadable_file_reads_as_empty(tmp_path: Path) -> None:
    path = tmp_path / progress.PROGRESS_REL
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00 not utf-8")
    assert progress.latest(tmp_path) == {}


def test_a_failing_disk_never_stops_real_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(progress, "_append", boom)
    progress.emit(tmp_path, "s", 5.0, "still fine")  # must not raise
    assert progress.latest(tmp_path) == {}


def test_a_failed_rewrite_leaves_the_old_file_and_cleans_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / progress.PROGRESS_REL
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(json.dumps({"stage": "s", "pct": 1}) for _ in range(progress.MAX_LINES)) + "\n")
    before = path.read_text()

    def boom(*_a: Any, **_k: Any) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(progress.os, "replace", boom)
    progress.emit(tmp_path, "s", 5.0)  # swallowed, as advisory
    assert path.read_text() == before
    assert [p.name for p in path.parent.iterdir()] == ["progress.jsonl"]


def test_summary_says_what_is_running_how_far_and_when_it_last_spoke(tmp_path: Path, clock: Clock) -> None:
    progress.emit(tmp_path, "storyboard", 0.0, "shot s01 (1 of 4)")
    clock.advance(seconds=30)
    progress.emit(tmp_path, "storyboard", 50.0, "shot s03 (3 of 4)")
    clock.advance(seconds=5)
    out = progress.summarise(tmp_path)
    assert out["ok"] and out["running"] == ["storyboard"]
    assert out["stages"]["storyboard"]["age_sec"] == 5.0
    assert out["message"] == ("storyboard is 50% done (shot s03 (3 of 4)), about 30 s left, "
                              "last update 5 s ago.")


def test_summary_when_finished_filtered_and_empty(tmp_path: Path, clock: Clock) -> None:
    assert "No progress" in progress.summarise(tmp_path)["message"]
    progress.emit(tmp_path, "cuts", 100.0, "done", done=True)
    progress.emit(tmp_path, "other", 10.0, "")
    done_only = progress.summarise(tmp_path, "cuts")
    assert done_only["running"] == [] and done_only["message"] == "Nothing is running now. cuts finished."
    assert list(progress.summarise(tmp_path, "nope")["stages"]) == []


@pytest.mark.parametrize(("seconds", "text"), [(0.4, "0 s"), (59, "59 s"), (125, "2 min"), (3700, "1 h 1 min")])
def test_human_durations(seconds: float, text: str) -> None:
    assert progress._human(seconds) == text


def test_age_is_unknown_for_a_bad_timestamp() -> None:
    assert progress._age({"ts": "garbage"}, T0) is None
    assert progress._parse("") is None


def test_progress_is_a_registered_tool(tmp_path: Path, clock: Clock) -> None:
    spec = next(s for s in registered_tools() if s.name == "studio_progress")
    assert spec.cli == ("progress",)
    progress.emit(tmp_path, "s", 10.0, "hello")
    out = call_tool(spec, {"project_dir": str(tmp_path), "stage": None})
    assert out["ok"] and out["running"] == ["s"]


def test_ken_burns_reports_each_beat_and_finishes(tmp_path: Path, data_dir: Path) -> None:
    project = _faceless(tmp_path)
    _render_all(project)
    stages = [e for e in events(project) if e["stage"] == "ken_burns"]
    assert [e["message"] for e in stages[:3]] == [f"beat beat_0{n} ({n} of 3)" for n in (1, 2, 3)]
    assert stages[-1]["done"] is True and stages[-1]["message"] == "3 clips rendered"


def test_ken_burns_closes_its_stage_even_when_it_fails(tmp_path: Path, data_dir: Path) -> None:
    project = _faceless(tmp_path, approve=False)
    with pytest.raises(StudioError):
        ken_burns.render_ken_burns(project, "beat_02", 30)
    assert progress.latest(project)["ken_burns"]["done"] is True


def test_final_cut_reports_start_and_end(tmp_path: Path, data_dir: Path) -> None:
    project = _faceless(tmp_path)
    _render_all(project)
    cuts.studio_cut_rough(project_dir=str(project))
    assert cuts.studio_cut_final(project_dir=str(project))["ok"]
    mix = [e for e in events(project) if e["stage"] == "final_mix"]
    assert mix[0]["done"] is False and mix[-1]["done"] is True and mix[-1]["message"] == "final cut written"


def test_final_cut_that_stops_on_a_gate_says_so(tmp_path: Path, data_dir: Path) -> None:
    project = _faceless(tmp_path)
    assert cuts.studio_cut_final(project_dir=str(project))["ok"] is False
    assert progress.latest(project)["final_mix"]["message"] == "stopped: a gate or the mix failed"


def test_final_cut_that_raises_closes_its_stage(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _faceless(tmp_path)

    def boom(*_a: Any, **_k: Any) -> None:
        raise StudioError(StudioFailure(ErrorClass.INTERNAL, "x", "m", "a"))

    monkeypatch.setattr(cuts, "_make_final", boom)
    with pytest.raises(StudioError):
        cuts.make_final(project)
    last = progress.latest(project)["final_mix"]
    assert last["done"] is True and last["message"] == "stopped by an error"



# =========================================================================== E13: demo


def test_stills_are_deterministic_smooth_and_text_free() -> None:
    first, again, other = demo.make_still(0), demo.make_still(0), demo.make_still(1)
    assert first.size == (1920, 1080) and first.tobytes() == again.tobytes() != other.tobytes()
    assert demo.make_still(0, seed=1).tobytes() != first.tobytes()
    pixels = first.resize((64, 36)).load()
    assert pixels is not None
    assert all(abs(sum(pixels[x, y]) - sum(pixels[x + 1, y])) < 120 for x in range(63) for y in range(36))  # no hard edges


def test_no_still_uses_teal_or_mint() -> None:
    import colorsys

    for index in range(demo.BEAT_COUNT):
        small = demo.make_still(index).resize((16, 9))
        raw = small.tobytes()
        for r, g, b in zip(raw[0::3], raw[1::3], raw[2::3], strict=True):
            hue, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            assert not (sat > 0.25 and val > 0.2 and 0.42 <= hue <= 0.52), (index, hue)


def test_the_demo_refuses_a_folder_that_holds_other_files(tmp_path: Path, data_dir: Path) -> None:
    target = tmp_path / "mine"
    target.mkdir()
    (target / "thesis.docx").write_text("do not touch")
    with pytest.raises(StudioError) as exc:
        demo.studio_demo(out_dir=str(target))
    assert exc.value.failure.code == "demo_dir_not_empty" and exc.value.failure.error_class is ErrorClass.FIX_INPUT
    assert [p.name for p in target.iterdir()] == ["thesis.docx"]
    plain_file = tmp_path / "afile"
    plain_file.write_text("x")
    with pytest.raises(StudioError) as exc:
        demo.studio_demo(out_dir=str(plain_file))
    assert exc.value.failure.code == "demo_dir_is_file"


def test_an_empty_folder_and_a_previous_demo_are_both_allowed(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    demo._check_target(empty)
    demo._check_target(tmp_path / "new")
    earlier = tmp_path / "earlier"
    earlier.mkdir()
    (earlier / demo.DEMO_MARKER).write_text("x")
    (earlier / "extra.txt").write_text("x")
    demo._check_target(earlier)


def test_a_rerun_clears_only_what_a_demo_made(tmp_path: Path) -> None:
    folder = tmp_path / "d"
    for name in ("keyframes", "clips", ".studio"):
        (folder / name).mkdir(parents=True)
        (folder / name / "f.txt").write_text("x")
    for name in ("faceless.manifest.json", demo.DEMO_MARKER):
        (folder / name).write_text("x")
    (folder / "notes.txt").write_text("keep me")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep me too")
    (folder / "cuts").symlink_to(outside, target_is_directory=True)
    demo._clear_previous_demo(folder)
    assert [p.name for p in folder.iterdir()] == ["notes.txt"]
    assert (outside / "precious.txt").read_text() == "keep me too"


@pytest.mark.parametrize("seconds", [demo.MIN_SECONDS - 1, demo.MAX_SECONDS + 1])
def test_demo_length_is_checked(seconds: int, tmp_path: Path) -> None:
    with pytest.raises(StudioError) as exc:
        demo.studio_demo(out_dir=str(tmp_path / "x"), seconds=seconds)
    assert exc.value.failure.code == "bad_demo_seconds" and not (tmp_path / "x").exists()


def test_demo_makes_a_real_film_with_receipts_and_no_network(
        tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*_a: Any, **_k: Any) -> None:
        raise AssertionError("the demo must not open a network connection")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    out_dir = tmp_path / "film"
    result = demo.studio_demo(out_dir=str(out_dir), seconds=8)
    assert result["ok"] and result["cost_usd"] == 0 and result["video"] == "cuts/rough_v1.mp4"
    assert abs(result["seconds"] - 8.0) < 0.5 and result["clips"] == 4
    assert any("connect google" in s for s in result["next_steps"]) and any("browser" in s for s in result["next_steps"])
    video = out_dir / result["video"]
    info = probe_media(video)
    assert info["ok"] and info["has_video"] and abs(info["duration_sec"] - 8.0) < 0.5
    state = json.loads((out_dir / "state.json").read_text())
    for n in range(1, 5):
        still = out_dir / f"keyframes/beat_0{n}.png"
        with Image.open(still) as img:
            assert img.size == (1920, 1080)
        assert state["receipts"][f"kf_beat_0{n}_start"]["sha256"] == sha256_file(still)
        assert (out_dir / f"clips/beat_0{n}.mp4").is_file() and f"beat_0{n}" in state["receipts"]
    manifest = vault.load_manifest(out_dir)
    assert [b["keyframe"]["status"] for b in manifest["beats"]] == ["approved"] * 4
    handoff = (out_dir / result["handoff"]).read_text()
    assert handoff.count("<!-- entry:beat_0") == 4 and "no text" in handoff
    last = progress.latest(out_dir)["demo"]
    assert last["done"] is True and last["message"] == "demo film ready"
    assert (out_dir / demo.DEMO_MARKER).is_file()


def test_demo_can_be_rerun_in_the_same_folder(tmp_path: Path, data_dir: Path) -> None:
    out_dir = tmp_path / "film"
    first = demo.studio_demo(out_dir=str(out_dir), seconds=8)
    (out_dir / "my-notes.txt").write_text("keep")
    again = demo.studio_demo(out_dir=str(out_dir), seconds=8)
    assert first["video"] == again["video"] == "cuts/rough_v1.mp4"
    assert (out_dir / "my-notes.txt").read_text() == "keep"
    assert len(vault.load_manifest(out_dir)["cuts"]["versions"]) == 1  # a clean project, not a second version


def test_a_demo_that_fails_closes_its_progress_and_says_why(
        tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_a: Any, **_k: Any) -> None:
        raise StudioError(StudioFailure(ErrorClass.FIX_INPUT, "ken_burns_failed", "FFmpeg failed.", "Try again."))

    monkeypatch.setattr(demo.ken_burns, "render_ken_burns", broken)
    with pytest.raises(StudioError) as exc:
        demo.studio_demo(out_dir=str(tmp_path / "film"), seconds=8)
    assert exc.value.failure.code == "ken_burns_failed"
    last = progress.latest(tmp_path / "film")["demo"]
    assert last["done"] is True and last["message"] == "stopped by an error"


def test_demo_is_registered_with_its_documented_parameters() -> None:
    spec = next(s for s in registered_tools() if s.name == "studio_demo")
    assert spec.cli == ("demo",)
    import inspect

    params = inspect.signature(spec.func).parameters
    assert params["out_dir"].default == "antigravity-studio-demo" and params["seconds"].default == 20


def test_all_three_tools_are_listed_in_the_registry() -> None:
    names = {s.name for s in load_all()}
    assert {"studio_progress", "studio_continue", "studio_demo"} <= names

