"""E19: storyboard keyframes through the Gemini Batch API (half price, never paid twice, money back on failure)."""

from __future__ import annotations

import base64
import json
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import (
    batch_media,
    budget,
    google_media,
    storyboard,
    storyboard_batch,
)
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.ops import OperationLedger
from tests.production_helpers import (
    FakeGoogle,
    anchor_matching_backend,
    install_face,
    install_vault,
    isolate_google,
    make_project,
    png_bytes,
)

UNIT = round(0.0336 * 0.5, 6)


class FakeBatchGoogle:
    """Batch endpoints on a local server; judge calls (POST /interactions) go to a FakeGoogle."""

    def __init__(self) -> None:
        self.judge = FakeGoogle()
        self.posts: list[dict[str, Any]] = []
        self.gets: list[str] = []
        self.jobs: dict[str, dict[str, Any]] = {}
        self.states: list[str] = []  # states handed out on successive GETs (last one repeats)
        self.item_errors: set[str] = set()
        self.submit_queue: list[tuple[int, dict[str, Any]]] = []
        self.use_file = False
        self.wrap_inline = False
        self.base = ""
        self._server: HTTPServer | None = None

    def _result(self, name: str) -> dict[str, Any]:
        state = self.states.pop(0) if len(self.states) > 1 else (self.states[0] if self.states else "JOB_STATE_SUCCEEDED")
        job = self.jobs[name]
        resp: dict[str, Any] = {"name": name, "metadata": {"state": state}, "done": state != "JOB_STATE_RUNNING"}
        if state == "JOB_STATE_FAILED":
            resp["error"] = {"message": "internal batch failure"}
        if state != "JOB_STATE_SUCCEEDED":
            return resp
        replies = []
        for req in job["requests"]:
            key = req["metadata"]["key"]
            if key in self.item_errors:
                replies.append({"metadata": {"key": key}, "error": {"code": 3, "message": "blocked"}})
                continue
            data = base64.b64encode(png_bytes((10, 120, 200), (160, 90))).decode()
            replies.append({"metadata": {"key": key}, "response": {"candidates": [{"content": {"parts": [
                {"text": "here"}, {"inlineData": {"mimeType": "image/png", "data": data}}]}}]}})
        if self.use_file:
            resp["response"] = {"responsesFile": f"files/out-{name.split('/')[1]}"}
            job["file"] = "\n".join(json.dumps({"key": r["metadata"]["key"], **{k: v for k, v in r.items() if k != "metadata"}})
                                    for r in replies)
        else:
            inline: Any = {"inlinedResponses": replies} if self.wrap_inline else replies
            resp["response"] = {"inlinedResponses": inline}
        return resp

    def start(self) -> FakeBatchGoogle:
        fake = self
        self.judge.base = "unused"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                return

            def _send(self, status: int, payload: Any, raw: bytes | None = None) -> None:
                data = raw if raw is not None else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                if status == 429:
                    self.send_header("Retry-After", "0")
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path.endswith(":batchGenerateContent"):
                    fake.posts.append({"path": self.path, "body": body, "key": self.headers.get("x-goog-api-key")})
                    if fake.submit_queue:
                        status, payload = fake.submit_queue.pop(0)
                        return self._send(status, payload)
                    name = f"batches/b{len(fake.jobs) + 1}"
                    fake.jobs[name] = {"requests": body["batch"]["input_config"]["requests"]["requests"]}
                    return self._send(200, {"name": name, "metadata": {"state": "JOB_STATE_PENDING"}})
                if self.path.endswith(":cancel"):
                    fake.posts.append({"path": self.path, "body": body})
                    fake.states = ["JOB_STATE_CANCELLED"]
                    return self._send(200, {})
                status, payload = fake.judge.respond(body)
                return self._send(status, payload)

            def do_GET(self) -> None:
                fake.gets.append(self.path)
                found = re.search(r"/(batches/[^/?:]+)$", self.path)
                if found and found.group(1) in fake.jobs:
                    return self._send(200, fake._result(found.group(1)))
                dl = re.search(r"/download/v1beta/files/out-([^:]+):download", self.path)
                if dl:
                    return self._send(200, None, fake.jobs[f"batches/{dl.group(1)}"]["file"].encode())
                return self._send(404, {"error": {"message": "not found", "status": "NOT_FOUND"}})

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self._server.server_port}/v1beta"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()


@pytest.fixture
def world(monkeypatch, tmp_path) -> Iterator[tuple[Path, FakeBatchGoogle]]:
    fake = FakeBatchGoogle().start()
    isolate_google(monkeypatch, tmp_path, fake)  # type: ignore[arg-type]
    install_vault(monkeypatch)
    install_face(monkeypatch, anchor_matching_backend())
    yield make_project(tmp_path), fake
    fake.stop()


def _spent(root: Path) -> float:
    return budget.status(root)["spent_usd"]


def _state(root: Path) -> dict[str, Any]:
    from antigravity_studio.production_common import load_state

    return load_state(root)


def _manifest(root: Path) -> dict[str, Any]:
    return json.loads((root / "movie.manifest.json").read_text())


def _set_manifest(root: Path, change: Any) -> None:
    data = _manifest(root)
    change(data)
    (root / "movie.manifest.json").write_text(json.dumps(data))


# --------------------------------------------------------------------------- submit


def test_batch_sends_first_shot_and_skips_a_shot_chained_to_an_unapproved_one(world):
    root, fake = world
    result = storyboard_batch.batch_keyframes(root, candidates=2)
    assert result["ok"] and result["shots"] == ["s01"] and result["images"] == 2
    assert [s["shot_id"] for s in result["skipped"]] == ["s02"] and "--no-chain" in result["skipped"][0]["reason"]
    assert result["usd"] == round(2 * UNIT, 6) and "Batch API at 50%" in result["basis"]
    assert len(fake.posts) == 1
    post = fake.posts[0]
    assert post["path"].endswith("/models/gemini-nano-banana-2.1:batchGenerateContent")
    requests = post["body"]["batch"]["input_config"]["requests"]["requests"]
    assert [r["metadata"]["key"] for r in requests] == ["s01_cand1", "s01_cand2"]
    parts = requests[0]["request"]["contents"][0]["parts"]
    assert [("inlineData" in p, "text" in p) for p in parts] == [(True, False), (True, False), (False, True)]
    assert "RUDRA: tall, grey beard." in parts[-1]["text"] and "opening picture" not in parts[-1]["text"]
    config = requests[0]["request"]["generationConfig"]
    assert config["imageConfig"] == {"aspectRatio": "16:9", "imageSize": "1K"} and "IMAGE" in config["responseModalities"]
    assert _spent(root) == round(2 * UNIT, 6)
    job = batch_media.load_jobs(root)["batches/b1"]
    assert job["collected"] is False and len(job["reservations"]) == 2 and "prompt" not in job["items"][0]
    assert OperationLedger(root).get(job["ledger_key"])["state"] == "remote_attached"
    assert _state(root)["shots"]["s01"]["keyframe_status"] == "batch_pending"


def test_batch_chains_from_an_approved_previous_keyframe(world):
    root, fake = world
    from antigravity_studio import vault

    (root / "keyframes").mkdir()
    (root / "keyframes" / "s01_ok.png").write_bytes(png_bytes())
    vault.record_keyframe(root, "s01", "start", "keyframes/s01_ok.png", "approved")
    result = storyboard_batch.batch_keyframes(root, shot_ids=["s02"], candidates=1)
    assert result["shots"] == ["s02"] and result["skipped"] == []
    parts = fake.posts[0]["body"]["batch"]["input_config"]["requests"]["requests"][0]["request"]["contents"][0]["parts"]
    assert len(parts) == 4 and "opening picture" in parts[-1]["text"]
    assert batch_media.load_jobs(root)["batches/b1"]["items"][0]["chained_from"] == "keyframes/s01_ok.png"


def test_no_chain_batches_every_shot_and_vertical_films_get_vertical_frames(world):
    root, fake = world
    _set_manifest(root, lambda d: d.update(aspect_ratio="9:16"))
    result = storyboard_batch.batch_keyframes(root, candidates=1, chain=False)
    assert result["shots"] == ["s01", "s02"] and result["skipped"] == []
    requests = fake.posts[0]["body"]["batch"]["input_config"]["requests"]["requests"]
    assert {r["request"]["generationConfig"]["imageConfig"]["aspectRatio"] for r in requests} == {"9:16"}


def test_running_the_batch_twice_never_pays_twice(world):
    root, fake = world
    first = storyboard_batch.batch_keyframes(root, candidates=2)
    again = storyboard_batch.batch_keyframes(root, candidates=2)
    assert len(fake.posts) == 1 and again["reused"] == first["jobs"] and again["usd"] == 0
    assert _spent(root) == round(2 * UNIT, 6)


def test_prompt_problems_and_bad_arguments_stop_before_any_spend(world):
    root, fake = world
    _set_manifest(root, lambda d: d["shots"][0].update(prompt="Real Person on the dam."))
    with pytest.raises(StudioError):
        storyboard_batch.batch_keyframes(root, shot_ids=["s01"])
    for bad in (0, 9):
        with pytest.raises(StudioError) as exc:
            storyboard_batch.batch_keyframes(root, candidates=bad)
        assert exc.value.failure.code == "bad_candidates"
    with pytest.raises(StudioError) as exc:
        storyboard_batch.batch_keyframes(root, shot_ids=["s02"])
    assert exc.value.failure.code == "nothing_to_batch"
    assert fake.posts == [] and _spent(root) == 0


def test_a_refused_batch_gives_the_money_back(world):
    root, fake = world
    fake.submit_queue.append((400, {"error": {"message": "bad request", "status": "INVALID_ARGUMENT"}}))
    with pytest.raises(StudioError):
        storyboard_batch.batch_keyframes(root, candidates=2)
    assert _spent(root) == 0 and batch_media.load_jobs(root) == {}
    # the next run is a fresh attempt and succeeds
    assert storyboard_batch.batch_keyframes(root, candidates=2)["jobs"] == ["batches/b1"]


def test_a_rate_limited_batch_is_retried_and_sent_once(world):
    root, fake = world
    fake.submit_queue.append((429, {"error": {"message": "slow down", "status": "RESOURCE_EXHAUSTED"}}))
    result = storyboard_batch.batch_keyframes(root, candidates=1)
    assert result["jobs"] == ["batches/b1"] and len(fake.posts) == 2 and _spent(root) == UNIT


def test_an_unknown_outcome_keeps_the_money_reserved(world, monkeypatch):
    root, _fake = world

    def dropped(*_a: Any, **_k: Any) -> Any:
        raise StudioError(StudioFailure(ErrorClass.RETRYABLE, "request_outcome_unknown", "dropped", "wait"))

    monkeypatch.setattr(batch_media, "_post_job", dropped)
    with pytest.raises(StudioError):
        storyboard_batch.batch_keyframes(root, candidates=1)
    assert _spent(root) == UNIT


def test_big_batches_are_split_under_the_inline_limit(world, monkeypatch):
    root, fake = world
    monkeypatch.setattr(batch_media, "INLINE_LIMIT_BYTES", 1)
    with pytest.raises(StudioError) as exc:
        storyboard_batch.batch_keyframes(root, candidates=1)
    assert exc.value.failure.code == "batch_request_too_large"
    refs = [root / "cast" / "rudra_front.png", root / "locations" / "dam.png"]
    one = len(json.dumps(batch_media._image_request("x" * 2000, refs, "16:9")))
    monkeypatch.setattr(batch_media, "INLINE_LIMIT_BYTES", int(2.5 * one))
    result = storyboard_batch.batch_keyframes(root, candidates=3, chain=False)
    assert len(result["jobs"]) > 1 and sum(len(j["requests"]) for j in fake.jobs.values()) == 6


def test_submit_checks_its_items(world):
    root, _fake = world
    good = {"key": "a", "prompt": "p", "refs": [], "out": "keyframes/a.png"}
    cases = [([], "nothing_to_batch"), ([good, good], "duplicate_batch_key"),
             ([{**good, "prompt": " "}], "empty_prompt"),
             ([{**good, "refs": [root / "cast" / "rudra_front.png"] * 30}], "too_many_refs")]
    for items, code in cases:
        with pytest.raises(StudioError) as exc:
            batch_media.submit_images(root, items)
        assert exc.value.failure.code == code
    with pytest.raises(StudioError) as exc:
        batch_media.submit_images(root, [good], model="no-such-model")
    assert exc.value.failure.code == "unknown_model"
    with pytest.raises(StudioError) as exc:
        batch_media.submit_images(root, [good], aspect="2:1")
    assert exc.value.failure.code == "bad_aspect"


# --------------------------------------------------------------------------- collect


def test_collect_waits_then_writes_gates_and_records_the_best(world):
    root, fake = world
    storyboard_batch.batch_keyframes(root, candidates=2)
    fake.states = ["JOB_STATE_RUNNING", "JOB_STATE_SUCCEEDED"]
    early = storyboard_batch.collect_keyframes(root)
    assert early["waiting"] == ["batches/b1"] and early["shots"] == [] and not (root / "keyframes").exists()
    done = storyboard_batch.collect_keyframes(root)
    assert done["ok"] and done["waiting"] == [] and done["shots"][0]["status"] == "candidate"
    shot = done["shots"][0]
    assert shot["keyframe"] in ("keyframes/s01_cand1.png", "keyframes/s01_cand2.png") and shot["usd"] == round(2 * UNIT, 6)
    assert (root / "keyframes" / "s01_cand1.png").is_file() and (root / "keyframes" / "s01_cand2.png").is_file()
    assert (root / "evidence/keyframes/s01/s01_cand1_report.json").is_file()
    assert _manifest(root)["shots"][0]["keyframe"]["status"] == "candidate"
    job = batch_media.load_jobs(root)["batches/b1"]
    assert job["collected"] and OperationLedger(root).get(job["ledger_key"])["state"] == "completed"
    assert storyboard_batch.collect_keyframes(root)["jobs"] == []
    assert batch_media.collect(root, "batches/b1")["already_collected"] is True
    # collected and intact: asking again reuses the finished job, nothing is sent or paid
    again = storyboard_batch.batch_keyframes(root, candidates=2)
    assert again["reused"] == ["batches/b1"] and len(fake.posts) == 1 and _spent(root) == round(2 * UNIT, 6)


def test_collect_wait_minutes_polls_until_done(world, monkeypatch):
    root, fake = world
    storyboard_batch.batch_keyframes(root, candidates=1)
    fake.states = ["JOB_STATE_RUNNING", "JOB_STATE_RUNNING", "JOB_STATE_SUCCEEDED"]
    naps: list[float] = []
    monkeypatch.setattr(google_media, "_sleep", naps.append)
    result = storyboard_batch.collect_keyframes(root, wait_minutes=5)
    assert result["ok"] and len(naps) == 2 and result["waiting"] == []


def test_failed_images_give_their_money_back_and_a_shot_with_none_is_marked(world):
    root, fake = world
    storyboard_batch.batch_keyframes(root, candidates=2, chain=False)
    fake.item_errors = {"s01_cand2", "s02_cand1", "s02_cand2"}
    result = storyboard_batch.collect_keyframes(root, batch="batches/b1")
    assert result["ok"] is False
    by_shot = {s["shot_id"]: s for s in result["shots"]}
    assert by_shot["s01"]["keyframe"] == "keyframes/s01_cand1.png" and by_shot["s02"]["status"] == "batch_failed"
    assert _spent(root) == UNIT
    assert set(result["jobs"][0]["failed"]) == {"s01_cand2", "s02_cand1", "s02_cand2"}
    assert _state(root)["shots"]["s02"]["keyframe_status"] == "batch_failed"


def test_a_failed_job_releases_everything(world):
    root, fake = world
    storyboard_batch.batch_keyframes(root, candidates=2)
    fake.states = ["JOB_STATE_FAILED"]
    result = storyboard_batch.collect_keyframes(root)
    assert result["ok"] is False and result["jobs"][0]["state"] == "JOB_STATE_FAILED" and _spent(root) == 0
    job = batch_media.load_jobs(root)["batches/b1"]
    assert OperationLedger(root).get(job["ledger_key"])["state"] == "failed"
    # the failed attempt is closed, so batching again sends a new job
    assert storyboard_batch.batch_keyframes(root, candidates=2)["jobs"] == ["batches/b2"]


def test_cancel_then_collect_releases_the_money(world):
    root, fake = world
    storyboard_batch.batch_keyframes(root, candidates=1)
    out = storyboard_batch.cancel_batch(root, "batches/b1")
    assert out["state"] == "cancel_requested" and fake.posts[-1]["path"].endswith("batches/b1:cancel")
    result = storyboard_batch.collect_keyframes(root)
    assert result["ok"] is True
    assert result["jobs"][0]["state"] == "JOB_STATE_CANCELLED" and _spent(root) == 0
    assert result["shots"][0]["status"] == "cancelled"
    assert "released" in result["next_step"].lower()
    assert batch_media.cancel(root, "batches/b1")["already_finished"] is True
    for bad in (lambda: batch_media.cancel(root, "batches/zz"), lambda: batch_media.collect(root, "batches/zz")):
        with pytest.raises(StudioError) as exc:
            bad()
        assert exc.value.failure.code == "unknown_batch"


def test_batch_skips_already_approved_shots_when_shot_ids_omitted(world):
    root, _fake = world
    from antigravity_studio import vault

    (root / "keyframes").mkdir()
    (root / "keyframes" / "s01_ok.png").write_bytes(png_bytes())
    vault.record_keyframe(root, "s01", "start", "keyframes/s01_ok.png", "approved")
    result = storyboard_batch.batch_keyframes(root, candidates=1)
    assert result["shots"] == ["s02"]
    assert any(s["shot_id"] == "s01" and "already has an approved keyframe" in s["reason"] for s in result["skipped"])
    assert result["usd"] == UNIT and _spent(root) == UNIT
    done = storyboard_batch.collect_keyframes(root)
    assert done["ok"] and [s["shot_id"] for s in done["shots"]] == ["s02"]
    assert _manifest(root)["shots"][0]["keyframe"]["status"] == "approved"


def test_031_ux_fixes_bible_ken_burns_and_continue_reason(tmp_path: Path):
    from antigravity_studio import ken_burns, movie, nightly, stage_graph, studio_tools, vault

    proj = tmp_path / "blank_movie"
    movie.write_movie_project(proj, template="blank")
    bible = studio_tools.studio_bible_create(project_dir=str(proj), text="Natural look")
    assert bible["next_step"] == "Add plate images."
    kb = ken_burns.render_ken_burns(proj)
    assert kb["ok"] and kb["rendered"] == [] and "movie project" in kb["next_step"]
    # cast approved, style_bible unapproved -> reason names only style bible
    img = tmp_path / "p.png"
    img.write_bytes(png_bytes())
    studio_tools.studio_cast_create(
        project_dir=str(proj), cid="hero", name="Hero", identity_block="Adult",
        front=str(img), three_quarter=str(img), profile=str(img),
    )
    studio_tools.studio_cast_approve(project_dir=str(proj), cid="hero", human_confirmed=True)
    stage_graph.set_state(proj, "cast", "approved")
    assert vault.load_vault(proj)["characters"][0]["approved"] is True
    assert nightly._storyboard_block_reason(proj) == "the style bible is not approved yet"


@pytest.mark.parametrize("mode", ["file", "wrapped"])
def test_results_file_and_wrapped_inline_replies_are_read(world, mode):
    root, fake = world
    fake.use_file, fake.wrap_inline = mode == "file", mode == "wrapped"
    storyboard_batch.batch_keyframes(root, candidates=1)
    result = storyboard_batch.collect_keyframes(root)
    assert result["ok"] and (root / "keyframes" / "s01_cand1.png").is_file()
    if mode == "file":
        assert any("/download/v1beta/files/out-b1:download" in g for g in fake.gets)


def test_reply_parsing_edges():
    assert batch_media._state_of({"state": "JOB_STATE_RUNNING"}) == "JOB_STATE_RUNNING"
    assert batch_media._state_of({}) == "JOB_STATE_UNSPECIFIED"
    assert batch_media._state_of({"metadata": {"state": "BATCH_STATE_CANCELLED"}}) == "JOB_STATE_CANCELLED"
    assert batch_media._entry_key({"key": "k"}) == "k" and batch_media._entry_key({}) is None
    with pytest.raises(StudioError):
        batch_media._image_bytes({"response": {"promptFeedback": {"blockReason": "SAFETY"}}})
    with pytest.raises(StudioError):
        batch_media._image_bytes({"error": "plain text error"})
    assert batch_media._responses({"response": {}}, "k") == []


def test_unkeyed_replies_match_by_order(world):
    root, _fake = world
    job = {"items": [{"key": "a", "out": "keyframes/a.png"}]}
    data = base64.b64encode(png_bytes()).decode()
    reply = {"response": {"candidates": [{"content": {"parts": [{"inline_data": {"data": data}}]}}]}}
    written, failed = batch_media._write_outputs(root, job, [reply])
    assert list(written) == ["keyframes/a.png"] and failed == {}
    written, failed = batch_media._write_outputs(root, {"items": [{"key": "b", "out": "keyframes/b.png"}]}, [])
    assert written == {} and "no reply" in failed["b"]


def test_a_corrupt_jobs_file_is_reported(world):
    root, _fake = world
    (root / ".studio").mkdir(exist_ok=True)
    (root / ".studio" / "batches.json").write_text("{not json")
    with pytest.raises(StudioError) as exc:
        batch_media.load_jobs(root)
    assert exc.value.failure.code == "batches_corrupt"


def _call(name: str, **kwargs: Any) -> dict[str, Any]:
    from antigravity_studio import production_tools

    return getattr(production_tools, name)(**kwargs)


def test_nothing_to_collect_and_registry_tools(world):
    root, _fake = world
    assert storyboard_batch.collect_keyframes(root)["message"] == "No batch jobs are waiting."
    sent = _call("studio_storyboard_batch", project_dir=str(root), candidates=1)
    assert sent["ok"] and sent["jobs"] == ["batches/b1"]
    got = _call("studio_storyboard_collect", project_dir=str(root))
    assert got["ok"] and got["shots"][0]["shot_id"] == "s01"
    cancelled = _call("studio_storyboard_batch_cancel", project_dir=str(root), batch="batches/b1")
    assert cancelled["already_finished"] is True


def test_normal_keyframes_use_the_film_frame_shape(world, monkeypatch):
    root, _fake = world
    _set_manifest(root, lambda d: d.update(aspect_ratio="9:16"))
    seen: list[str] = []

    def fake_image(**kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs["aspect"])
        kwargs["out_path"].parent.mkdir(parents=True, exist_ok=True)
        kwargs["out_path"].write_bytes(png_bytes())
        return {"usd": 0.0336}

    monkeypatch.setattr(google_media, "generate_image", fake_image)
    storyboard.generate_keyframes(root, shot_ids=["s01"], candidates=1, lane="K")
    assert seen == ["9:16"]
    handoff = storyboard.generate_keyframes(root, shot_ids=["s01"], candidates=1, lane="H")
    assert handoff["ok"] and "Frame shape: 9:16." in (root / handoff["shots"][0]["handoff"]).read_text()


def test_batch_tools_are_registered_for_mcp_and_cli():
    specs = {s.name: s for s in __import__("antigravity_studio.tool_registry", fromlist=["load_all"]).load_all()}
    assert specs["studio_storyboard_batch"].cli == ("storyboard", "batch")
    assert specs["studio_storyboard_collect"].cli == ("storyboard", "collect")
    assert specs["studio_storyboard_batch_cancel"].cli == ("storyboard", "cancel-batch")
