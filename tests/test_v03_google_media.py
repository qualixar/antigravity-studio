"""Lane K media client against a local fake of Google's Interactions API (the real API is never called)."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image

from antigravity_studio import budget, google_media, ops
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.hashing import sha256_file
from tests.access_helpers import FAKE_KEY
from tests.helpers import make_rich_motion_clip
from tests.production_helpers import FakeGoogle, error_body, isolate_google, png_bytes, save_png

IMG = "gemini-nano-banana-2.1"


@pytest.fixture(scope="module")
def video_bytes(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    path = tmp_path_factory.mktemp("vid") / "c.mp4"
    make_rich_motion_clip(path, duration=2.0, width=160, height=90)
    return path.read_bytes()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, video_bytes: bytes) -> Iterator[FakeGoogle]:
    server = FakeGoogle(video_bytes).start()
    isolate_google(monkeypatch, tmp_path, server)
    yield server
    server.stop()


def _failure(excinfo: pytest.ExceptionInfo[StudioError]):
    return excinfo.value.failure


def _image(tmp_path: Path, name: str = "out.png", project: Path | None = None, **kwargs):
    ref = save_png(tmp_path / "ref.png")
    return google_media.generate_image(
        prompt="A dam wall at dusk. Avoid: text.", reference_paths=[ref], model=IMG,
        out_path=tmp_path / name, project_dir=project, **kwargs)


# --------------------------------------------------------------------------- image


def test_image_success_shapes_request_and_never_puts_key_in_url(fake, tmp_path):
    project = tmp_path / "p"
    result = _image(tmp_path, project=project, aspect="9:16")
    assert result["ok"] and Path(result["path"]).is_file()
    assert result["sha256"] == sha256_file(tmp_path / "out.png")
    assert result["usd"] == 0.0336 and result["estimate"] is False and result["model"] == IMG
    with Image.open(tmp_path / "out.png") as img:
        assert img.size == (160, 90)
    req = fake.requests[0]
    assert req["key"] == FAKE_KEY and req["revision"] == google_media.API_REVISION
    assert FAKE_KEY not in req["path"] and req["path"] == "/v1beta/interactions"
    body = req["body"]
    assert body["model"] == IMG
    assert [p["type"] for p in body["input"]] == ["image", "text"]
    assert body["response_format"] == {"type": "image", "aspect_ratio": "9:16", "image_size": "1K"}
    assert budget.status(project)["spent_usd"] == 0.0336
    assert ops.OperationLedger(project).pending() == []


def test_image_without_project_dir_skips_budget_and_ledger(fake, tmp_path):
    result = _image(tmp_path)
    assert result["ok"] and not (tmp_path / ".studio").exists()


def test_image_is_idempotent_and_regenerates_when_file_is_gone(fake, tmp_path):
    project = tmp_path / "p"
    first = _image(tmp_path, project=project)
    second = _image(tmp_path, project=project)
    assert second["cached"] is True and second["sha256"] == first["sha256"]
    assert fake.count("image") == 1 and len(budget.status(project)["recent"]) == 1
    (tmp_path / "out.png").unlink()
    third = _image(tmp_path, project=project)
    assert third["cached"] is False and fake.count("image") == 2
    assert len(budget.status(project)["recent"]) == 2  # a new paid call is a new reservation


def test_image_candidates_with_different_outputs_are_separate_requests(fake, tmp_path):
    project = tmp_path / "p"
    _image(tmp_path, "a.png", project)
    _image(tmp_path, "b.png", project)
    assert fake.count("image") == 2


def test_image_retries_after_429_then_succeeds(fake, tmp_path):
    fake.queue["image"].append((429, error_body("RESOURCE_EXHAUSTED", "slow down")))
    result = _image(tmp_path)
    assert result["ok"] and fake.count("image") == 2


def test_image_safety_block_is_policy_and_marks_ledger_failed(fake, tmp_path):
    fake.queue["image"].append((400, error_body("INVALID_ARGUMENT", "blockReason: SAFETY")))
    project = tmp_path / "p"
    with pytest.raises(StudioError) as exc:
        _image(tmp_path, project=project)
    assert _failure(exc).error_class is ErrorClass.POLICY
    assert not (tmp_path / "out.png").exists()
    records = json.loads((project / ".studio" / "ops.json").read_text())["operations"]
    assert [r["state"] for r in records.values()] == ["failed"]


def test_image_401_is_auth_and_error_does_not_leak_the_key(fake, tmp_path):
    fake.queue["image"].append((401, error_body("UNAUTHENTICATED", f"bad key {FAKE_KEY}")))
    with pytest.raises(StudioError) as exc:
        _image(tmp_path)
    failure = _failure(exc)
    assert failure.error_class is ErrorClass.AUTH
    assert FAKE_KEY not in failure.detail and FAKE_KEY not in failure.message


def test_budget_cap_refuses_before_any_http_call(fake, tmp_path):
    project = tmp_path / "p"
    budget.set_cap(project, 0.01)
    with pytest.raises(StudioError) as exc:
        _image(tmp_path, project=project)
    assert _failure(exc).code == "spend_cap"
    assert fake.requests == []


def test_no_key_is_auth_and_reserves_nothing(fake, tmp_path, monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY")
    monkeypatch.setattr("antigravity_studio.keystore.resolve_key", lambda **_k: None)
    project = tmp_path / "p"
    with pytest.raises(StudioError) as exc:
        _image(tmp_path, project=project)
    assert _failure(exc).code == "no_api_key" and fake.requests == []
    assert budget.status(project)["spent_usd"] == 0


def test_image_input_validation(fake, tmp_path):
    ref = save_png(tmp_path / "ref.png")
    common = {"model": IMG, "out_path": tmp_path / "o.png"}
    cases = [
        ({"prompt": "  ", "reference_paths": []}, "empty_prompt"),
        ({"prompt": "x", "reference_paths": [], "aspect": "7:3"}, "bad_aspect"),
        ({"prompt": "x", "reference_paths": [ref] * 15}, "too_many_refs"),
        ({"prompt": "x", "reference_paths": [tmp_path / "nope.png"]}, "file_not_found"),
    ]
    for kwargs, code in cases:
        with pytest.raises(StudioError) as exc:
            google_media.generate_image(**kwargs, **common)
        assert _failure(exc).code == code
    with pytest.raises(StudioError) as exc:
        google_media.generate_image(prompt="x", reference_paths=[], model="mystery", out_path=tmp_path / "o.png")
    assert _failure(exc).code == "unknown_model"
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(StudioError) as exc:
        google_media.generate_image(prompt="x", reference_paths=[bad], **common)
    assert _failure(exc).code == "bad_reference_image"
    assert fake.requests == []


def test_image_reply_without_image_is_policy(fake, tmp_path):
    fake.queue["image"].append((200, {"id": "v1_t", "status": "completed", "steps": [
        {"type": "model_output", "content": [{"type": "text", "text": "I cannot draw that"}]}]}))
    with pytest.raises(StudioError) as exc:
        _image(tmp_path)
    assert _failure(exc).code == "no_media_returned"


def test_image_reply_with_garbage_image_is_rejected_and_not_written(fake, tmp_path):
    bad = base64.b64encode(b"garbage").decode()
    fake.queue["image"].append((200, {"id": "v1_g", "status": "completed", "steps": [
        {"type": "model_output", "content": [{"type": "image", "data": bad, "mime_type": "image/png"}]}]}))
    with pytest.raises(StudioError):
        _image(tmp_path)
    assert not (tmp_path / "out.png").exists()


def test_image_transparent_reference_is_sent_as_png(fake, tmp_path):
    ref = tmp_path / "alpha.png"
    Image.new("RGBA", (3000, 100), (1, 2, 3, 128)).save(ref)
    google_media.generate_image(prompt="x Avoid: y", reference_paths=[ref], model=IMG,
                                out_path=tmp_path / "o.png")
    part = fake.requests[0]["body"]["input"][0]
    assert part["mime_type"] == "image/png"
    with Image.open(__import__("io").BytesIO(base64.b64decode(part["data"]))) as sent:
        assert sent.size[0] == google_media.MAX_REF_SIDE


def test_insecure_base_url_is_refused(fake, tmp_path, monkeypatch):
    monkeypatch.setenv(google_media.ENV_BASE_URL, "http://example.com/v1beta")
    with pytest.raises(StudioError) as exc:
        _image(tmp_path)
    assert _failure(exc).code == "insecure_base_url"


def test_garbage_json_reply_is_internal(fake, tmp_path, monkeypatch):
    class Raw:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"<html>"

    monkeypatch.setattr(google_media, "_urlopen", lambda *a, **k: Raw())
    with pytest.raises(StudioError) as exc:
        _image(tmp_path)
    assert _failure(exc).code == "bad_response"
    monkeypatch.setattr(Raw, "read", lambda self: b"[1]")
    with pytest.raises(StudioError):
        _image(tmp_path)


# --------------------------------------------------------------------------- video


def _video(tmp_path: Path, project: Path | None = None, **kwargs):
    start = save_png(tmp_path / "start.png")
    args = {"prompt": "She walks. Avoid: text.", "out_path": tmp_path / "shots" / "s01.mp4",
            "start_frame": start, "project_dir": project}
    args.update(kwargs)
    return google_media.generate_video(**args)


def test_video_uri_delivery_polls_then_downloads(fake, tmp_path, video_bytes):
    fake.processing_polls = 2
    project = tmp_path / "p"
    end = save_png(tmp_path / "end.png")
    ref = save_png(tmp_path / "ref.png")
    result = _video(tmp_path, project, end_frame=end, reference_paths=[ref], duration_sec=8,
                    resolution="360p")
    assert result["ok"] and (tmp_path / "shots" / "s01.mp4").read_bytes() == video_bytes
    assert result["usd"] == round(8 * 0.023, 6) and result["interaction_id"].startswith("v1_")
    body = fake.requests[0]["body"]
    assert [p["type"] for p in body["input"]] == ["image", "image", "image", "text"]
    assert body["response_format"] == {"type": "video", "aspect_ratio": "16:9", "duration": "8s",
                                       "resolution": "360p", "delivery": "uri"}
    text = body["input"][-1]["text"]
    assert text.startswith("Use the first image as the exact starting frame.")
    assert "ending frame" in text and "remaining images only as references" in text
    assert fake.files_polls >= 3
    assert all(r["key"] == FAKE_KEY and FAKE_KEY not in r["path"] for r in fake.requests)


def test_video_inline_delivery_and_previous_interaction_id(fake, tmp_path, video_bytes):
    fake.inline_video = True
    result = _video(tmp_path, previous_interaction_id="v1_prev", duration_sec=5)
    assert (tmp_path / "shots" / "s01.mp4").read_bytes() == video_bytes
    assert fake.requests[0]["body"]["previous_interaction_id"] == "v1_prev"
    assert result["usd"] == round(5 * 0.07, 6)


def test_video_refs_only_instruction(fake, tmp_path):
    ref = save_png(tmp_path / "ref.png")
    google_media.generate_video(prompt="A road.", out_path=tmp_path / "v.mp4", reference_paths=[ref])
    assert fake.requests[0]["body"]["input"][-1]["text"].startswith("Use the provided images only")


def test_video_is_idempotent(fake, tmp_path):
    project = tmp_path / "p"
    first = _video(tmp_path, project)
    second = _video(tmp_path, project)
    assert second["cached"] is True and second["sha256"] == first["sha256"]
    assert fake.count("video") == 1 and len(budget.status(project)["recent"]) == 1


def test_video_budget_cap_refuses_before_http(fake, tmp_path):
    project = tmp_path / "p"
    budget.set_cap(project, 0.1)
    with pytest.raises(StudioError) as exc:
        _video(tmp_path, project, duration_sec=8)  # 8 s at 720p = 0.56
    assert _failure(exc).code == "spend_cap" and fake.requests == []


def test_video_reference_cap_is_fix_input_before_spending(fake, tmp_path):
    project = tmp_path / "p"
    refs = [save_png(tmp_path / f"r{i}.png") for i in range(7)]
    with pytest.raises(StudioError) as exc:
        _video(tmp_path, project, reference_paths=refs)
    assert _failure(exc).error_class is ErrorClass.FIX_INPUT and _failure(exc).code == "too_many_refs"
    assert fake.requests == [] and budget.status(project)["spent_usd"] == 0


def test_video_argument_validation(fake, tmp_path):
    end = save_png(tmp_path / "end.png")
    cases = [
        ({"prompt": ""}, "empty_prompt"),
        ({"aspect": "1:1"}, "bad_aspect"),
        ({"duration_sec": 2}, "bad_duration"),
        ({"duration_sec": 12, "end_frame": end}, "bad_duration"),
        ({"model": "gemini-nano-banana-2.1"}, "not_a_video_model"),
        ({"model": "nope"}, "unknown_model"),
        ({"resolution": "999p"}, "unpriced_request"),
    ]
    for extra, code in cases:
        with pytest.raises(StudioError) as exc:
            _video(tmp_path, **extra)
        assert _failure(exc).code == code, extra
    with pytest.raises(StudioError) as exc:
        google_media.generate_video(prompt="x", out_path=tmp_path / "v.mp4", end_frame=end)
    assert _failure(exc).code == "end_without_start"
    assert fake.requests == []


def test_video_in_progress_is_polled_by_interaction_id(fake, tmp_path, video_bytes):
    fake.queue["video"].append((200, {"id": "v1_slow", "status": "in_progress"}))
    fake.stored["v1_slow"] = {"id": "v1_slow", "status": "completed", "steps": [{
        "type": "model_output", "content": [{"type": "video", "mime_type": "video/mp4",
                                             "data": base64.b64encode(video_bytes).decode()}]}]}
    result = _video(tmp_path)
    assert result["interaction_id"] == "v1_slow"
    assert any("/interactions/v1_slow" in r["path"] for r in fake.requests if r["method"] == "GET")


def test_video_in_progress_forever_times_out_as_retryable(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(google_media, "POLL_TIMEOUT_SEC", -1.0)
    fake.queue["video"].append((200, {"id": "v1_never", "status": "in_progress"}))
    with pytest.raises(StudioError) as exc:
        _video(tmp_path)
    assert _failure(exc).error_class is ErrorClass.RETRYABLE


def test_video_failed_status_with_safety_text_is_policy(fake, tmp_path):
    fake.queue["video"].append((200, {"id": "v1_f", "status": "failed",
                                      "error": {"message": "output blocked for safety reasons"}}))
    with pytest.raises(StudioError) as exc:
        _video(tmp_path)
    assert _failure(exc).error_class is ErrorClass.POLICY


def test_video_file_failed_state_is_no_media(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(FakeGoogle, "respond", lambda self, body: (200, {
        "id": "v1_x", "status": "completed", "steps": [{"type": "model_output", "content": [
            {"type": "video", "uri": f"{self.base}/files/bad:download?alt=media"}]}]}))
    original = google_media._json_call

    def failing(method, url, key, body, timeout):
        return {"state": "FAILED"} if "/files/" in url else original(method, url, key, body, timeout)

    monkeypatch.setattr(google_media, "_json_call", failing)
    with pytest.raises(StudioError) as exc:
        _video(tmp_path)
    assert _failure(exc).code == "no_media_returned"


def test_video_uri_without_file_id_and_part_without_payload(fake, tmp_path):
    for part, code in (({"type": "video", "uri": "https://elsewhere/none"}, "bad_response"),
                       ({"type": "video"}, "no_media_returned")):
        fake.queue["video"].append((200, {"id": "v1_u", "status": "completed",
                                          "steps": [{"type": "model_output", "content": [part]}]}))
        with pytest.raises(StudioError) as exc:
            _video(tmp_path)
        assert _failure(exc).code == code


def test_video_file_stuck_processing_times_out(fake, tmp_path, monkeypatch):
    fake.processing_polls = 10**6
    monkeypatch.setattr(google_media, "POLL_TIMEOUT_SEC", -1.0)
    with pytest.raises(StudioError) as exc:
        _video(tmp_path)
    assert _failure(exc).error_class is ErrorClass.RETRYABLE


def test_crash_after_payment_recovers_by_interaction_id_without_paying_twice(fake, tmp_path, monkeypatch):
    project = tmp_path / "p"
    real = google_media._write_bytes_atomic
    state = {"boom": True}

    def flaky(path, payload):
        if state["boom"]:
            state["boom"] = False
            raise OSError("disk full")
        return real(path, payload)

    monkeypatch.setattr(google_media, "_write_bytes_atomic", flaky)
    with pytest.raises(OSError):
        _video(tmp_path, project)
    assert fake.count("video") == 1
    result = _video(tmp_path, project)
    assert result["ok"] and fake.count("video") == 1  # recovered by GET, not a second POST
    assert len(budget.status(project)["recent"]) == 1


def test_recovery_falls_back_to_a_new_call_when_remote_id_is_gone(fake, tmp_path, monkeypatch):
    project = tmp_path / "p"
    real = google_media._write_bytes_atomic
    state = {"boom": True}

    def flaky(path, payload):
        if state["boom"]:
            state["boom"] = False
            raise OSError("disk full")
        return real(path, payload)

    monkeypatch.setattr(google_media, "_write_bytes_atomic", flaky)
    with pytest.raises(OSError):
        _video(tmp_path, project)
    fake.stored.clear()  # Google no longer knows the id
    assert _video(tmp_path, project)["ok"] and fake.count("video") == 2


def test_too_many_regenerations_is_refused(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(google_media, "MAX_REGENERATIONS", 1)
    project = tmp_path / "p"
    _image(tmp_path, project=project)
    (tmp_path / "out.png").unlink()
    with pytest.raises(StudioError) as exc:
        _image(tmp_path, project=project)
    assert _failure(exc).code == "too_many_regenerations"


# --------------------------------------------------------------------------- judge


def _judge(tmp_path: Path, refs: bool = True, dimension: str = "wardrobe"):
    frame = save_png(tmp_path / "frame.png")
    ref_list = [save_png(tmp_path / "r.png")] if refs else []
    return google_media.judge_dimension(dimension=dimension, frame=frame, refs=ref_list, rubric="match it")


def test_judge_pass_and_request_shape(fake, tmp_path):
    result = _judge(tmp_path)
    assert result["status"] == "PASS" and result["dimension"] == "wardrobe"
    body = fake.requests[0]["body"]
    assert body["model"] == google_media.DEFAULT_JUDGE_MODEL
    assert [p["type"] for p in body["input"]] == ["image", "image", "text"]
    assert "response_format" not in body and "match it" in body["input"][-1]["text"]


def test_judge_fail_parses_fenced_json(fake, tmp_path):
    fake.text_reply = '```json\n{"status": "FAIL", "reason": "red coat instead of blue"}\n```'
    result = _judge(tmp_path, dimension="style")
    assert result["status"] == "FAIL" and "red coat" in result["reason"]


def test_judge_never_passes_when_unscorable(fake, tmp_path, monkeypatch):
    assert _judge(tmp_path, refs=False)["status"] == "UNSCORABLE"
    fake.text_reply = "no idea, sorry"
    assert _judge(tmp_path)["status"] == "UNSCORABLE"
    fake.text_reply = '{"status": "MAYBE", "reason": "hm"}'
    assert _judge(tmp_path)["status"] == "UNSCORABLE"
    fake.text_reply = "{broken"
    assert _judge(tmp_path)["status"] == "UNSCORABLE"
    for _ in range(4):
        fake.queue["text"].append((500, error_body("INTERNAL", "boom")))
    assert _judge(tmp_path)["status"] == "UNSCORABLE"
    monkeypatch.setattr("antigravity_studio.keystore.resolve_key", lambda **_k: None)
    monkeypatch.delenv("GOOGLE_API_KEY")
    assert _judge(tmp_path)["status"] == "UNSCORABLE"


def test_judge_unexpected_exception_is_unscorable(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(google_media, "_ask_judge", lambda *a, **k: 1 / 0)
    result = _judge(tmp_path)
    assert result["status"] == "UNSCORABLE" and "ZeroDivisionError" in result["reason"]


def test_judge_rejects_face_and_unknown_dimensions(fake, tmp_path):
    for dim in ("face", "mood"):
        with pytest.raises(ValueError):
            _judge(tmp_path, dimension=dim)


def test_judge_model_prefers_catalog_flash(fake, tmp_path, monkeypatch):
    from types import SimpleNamespace

    models = [SimpleNamespace(name=n, family="text") for n in ("gemini-9-pro", "gemini-9-flash-lite",
                                                               "gemini-9-flash")]
    monkeypatch.setattr("antigravity_studio.google_catalog.cached_catalog",
                        lambda key: SimpleNamespace(models=models))
    _judge(tmp_path)
    assert fake.requests[0]["body"]["model"] == "gemini-9-flash"
    monkeypatch.setattr("antigravity_studio.google_catalog.cached_catalog",
                        lambda key: (_ for _ in ()).throw(RuntimeError("damaged")))
    assert google_media._judge_model("k") == google_media.DEFAULT_JUDGE_MODEL


def test_png_bytes_helper_is_valid():
    assert Image.open(__import__("io").BytesIO(png_bytes())).size == (96, 54)


# --------------------------------------------------------------------------- never pay twice (pre-release review)


def test_a_dropped_billable_post_is_never_sent_twice(fake, tmp_path, monkeypatch):
    """A timeout after the request left may mean Google accepted it: no blind retry of a paid POST."""
    real = google_media._urlopen
    posts = {"n": 0}

    def drop(request, timeout):
        if request.get_method() == "POST":
            posts["n"] += 1
            raise TimeoutError("read timed out")
        return real(request, timeout=timeout)

    monkeypatch.setattr(google_media, "_urlopen", drop)
    with pytest.raises(StudioError) as exc:
        _image(tmp_path, project=tmp_path / "p")
    assert posts["n"] == 1
    failure = _failure(exc)
    assert failure.error_class is ErrorClass.RETRYABLE and failure.code == "request_outcome_unknown"
    assert "budget status" in failure.action


def test_a_poll_failure_after_acceptance_keeps_the_remote_id_and_recovers_without_paying(
        fake, tmp_path, monkeypatch, video_bytes):
    project = tmp_path / "p"
    fake.queue["video"].append((200, {"id": "v1_flaky", "status": "in_progress"}))
    fake.stored["v1_flaky"] = {"id": "v1_flaky", "status": "completed", "steps": [{
        "type": "model_output", "content": [{"type": "video", "mime_type": "video/mp4",
                                             "data": base64.b64encode(video_bytes).decode()}]}]}
    real_wait = google_media._wait_if_running
    state = {"boom": True}

    def flaky_wait(resp, key, project_dir=None):
        if state["boom"]:
            state["boom"] = False
            raise StudioError(google_media._remote_lost())  # any RETRYABLE failure while polling
        return real_wait(resp, key, project_dir)

    monkeypatch.setattr(google_media, "_wait_if_running", flaky_wait)
    with pytest.raises(StudioError):
        _video(tmp_path, project)
    states = [r["state"] for r in ops.OperationLedger(project).all()] if hasattr(ops.OperationLedger, "all") else None
    assert fake.count("video") == 1
    result = _video(tmp_path, project)
    assert result["ok"] and result["interaction_id"] == "v1_flaky"
    assert fake.count("video") == 1  # recovered by id: no second billable POST
    assert len(budget.status(project)["recent"]) == 1
    assert states is None or ops.STATE_ATTACHED in states


def test_budget_comes_back_only_when_google_never_took_the_job(fake, tmp_path, monkeypatch):
    """Review LOW 22: a refused call (401) frees its reservation; a timeout may have been billed, so it does not."""
    project = tmp_path / "p"
    fake.queue["image"].append((401, error_body("UNAUTHENTICATED", "API key not valid")))
    with pytest.raises(StudioError):
        _image(tmp_path, project=project)
    assert budget.status(project)["spent_usd"] == 0.0

    real = google_media._urlopen

    def drop(request, timeout):
        if request.get_method() == "POST":
            raise TimeoutError("read timed out")
        return real(request, timeout=timeout)

    monkeypatch.setattr(google_media, "_urlopen", drop)
    with pytest.raises(StudioError):
        _image(tmp_path, name="second.png", project=project)
    assert budget.status(project)["spent_usd"] > 0.0  # may already be running at Google: keep it counted
