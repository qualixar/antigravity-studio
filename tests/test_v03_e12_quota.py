"""E11 progress events, E12 quota-aware continue, E13 `agstudio demo`. No network, no real Google key."""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from antigravity_studio import (
    google_media,
    progress,
    quota,
    storyboard,
)
from antigravity_studio.errors import ErrorClass, StudioError
from tests.access_helpers import FAKE_KEY
from tests.e11_helpers import IMG, OMNI, Clock, events
from tests.helpers import make_rich_motion_clip
from tests.production_helpers import (
    FakeGoogle,
    anchor_matching_backend,
    error_body,
    install_face,
    install_vault,
    isolate_google,
    make_project,
    save_png,
)

# =========================================================================== E12: quota


@pytest.mark.parametrize(("when", "expected"), [
    (datetime(2026, 12, 3, 7, 59, tzinfo=UTC), "2026-12-02"),   # 23:59 PST
    (datetime(2026, 12, 3, 8, 0, tzinfo=UTC), "2026-12-03"),    # 00:00 PST
    (datetime(2026, 7, 1, 6, 59, tzinfo=UTC), "2026-06-30"),    # 23:59 PDT
    (datetime(2026, 7, 1, 7, 0, tzinfo=UTC), "2026-07-01"),     # 00:00 PDT
])
@pytest.mark.parametrize("tz_database", [True, False])
def test_pacific_date_rolls_over_at_pacific_midnight(
        when: datetime, expected: str, tz_database: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    if not tz_database:
        monkeypatch.setattr(quota, "_zone", lambda: None)
    assert quota.pacific_date(when) == expected


@pytest.mark.parametrize(("when", "expected"), [
    (datetime(2026, 12, 3, 10, 0, tzinfo=UTC), "2026-12-04T08:00:00Z"),   # winter: PST = UTC-8
    (datetime(2026, 7, 1, 12, 0, tzinfo=UTC), "2026-07-02T07:00:00Z"),    # summer: PDT = UTC-7
    (datetime(2026, 3, 7, 20, 0, tzinfo=UTC), "2026-03-08T08:00:00Z"),    # the day before spring forward
    (datetime(2026, 3, 8, 12, 0, tzinfo=UTC), "2026-03-09T07:00:00Z"),    # spring-forward day itself
    (datetime(2026, 10, 31, 20, 0, tzinfo=UTC), "2026-11-01T07:00:00Z"),  # the day before fall back
    (datetime(2026, 11, 1, 12, 0, tzinfo=UTC), "2026-11-02T08:00:00Z"),   # fall-back day itself
])
@pytest.mark.parametrize("tz_database", [True, False])
def test_resume_after_is_the_next_pacific_midnight(
        when: datetime, expected: str, tz_database: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    if not tz_database:
        monkeypatch.setattr(quota, "_zone", lambda: None)
    assert quota.resume_after(when) == expected


def test_default_clock_is_utc_now() -> None:
    assert abs((quota._now() - datetime.now(UTC)).total_seconds()) < 5
    assert abs((progress._now() - datetime.now(UTC)).total_seconds()) < 5
    assert quota.pacific_date() == quota.pacific_date(datetime.now(UTC))


def test_limits_table_default_and_environment_override() -> None:
    assert quota.limit_for(OMNI, {}) == quota.Limit(rpd=40, rpm=8)
    assert quota.limit_for(IMG, {}) == quota.Limit(rpd=250)
    assert quota.limit_for("gemini-3-pro-image", {}) == quota.Limit(rpd=250)
    assert quota.limit_for("some-nano-banana-x", {}) == quota.Limit(rpd=250)
    assert quota.limit_for("gemini-3.8-flash", {}) is None
    assert quota.limit_for(IMG, {"AGSTUDIO_QUOTA_GEMINI_NANO_BANANA_2_1": " 7 "}) == quota.Limit(rpd=7)
    assert quota.limit_for(OMNI, {"AGSTUDIO_QUOTA_GEMINI_OMNI_1_2_FLASH": "12"}) == quota.Limit(rpd=12, rpm=8)
    assert quota.limit_for("gemini-3.8-flash", {"AGSTUDIO_QUOTA_GEMINI_3_8_FLASH": "5"}) == quota.Limit(rpd=5)
    assert quota.limit_for(IMG, {"AGSTUDIO_QUOTA_GEMINI_NANO_BANANA_2_1": "  "}) == quota.Limit(rpd=250)


@pytest.mark.parametrize("bad", ["many", "-3", "4.5"])
def test_bad_override_is_a_plain_fix_input_error(bad: str) -> None:
    with pytest.raises(StudioError) as exc:
        quota.limit_for(OMNI, {"AGSTUDIO_QUOTA_GEMINI_OMNI_1_2_FLASH": bad})
    failure = exc.value.failure
    assert failure.error_class is ErrorClass.FIX_INPUT and failure.code == "bad_quota_override"
    assert failure.fix["field"] == "AGSTUDIO_QUOTA_GEMINI_OMNI_1_2_FLASH" and OMNI in failure.message
    assert "AGSTUDIO_QUOTA_<MODEL>" in failure.action


def test_limit_for_reads_the_real_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGSTUDIO_QUOTA_GEMINI_OMNI_1_2_FLASH", "3")
    assert quota.limit_for(OMNI) == quota.Limit(rpd=3, rpm=8)


def test_record_counts_and_check_stops_at_the_limit(data_dir: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGSTUDIO_QUOTA_GEMINI_OMNI_1_2_FLASH", "2")
    assert quota.remaining(OMNI) == 2
    quota.check(OMNI)
    assert quota.record(OMNI) == 1 and quota.record(OMNI) == 2
    assert quota.used(OMNI) == 2 and quota.remaining(OMNI) == 0
    with pytest.raises(StudioError) as exc:
        quota.check(OMNI)
    failure = exc.value.failure
    assert failure.error_class is ErrorClass.QUOTA and failure.code == "daily_quota_reached"
    assert failure.fix["resume_after"] == quota.resume_after() == "2026-12-04T08:00:00Z"
    assert failure.retry_after_sec == 72000 and failure.fix["after_sec"] == 72000  # 12:00Z -> 08:00Z next day
    assert "resume_after=2026-12-04T08:00:00Z" in failure.detail and "midnight US Pacific" in failure.action
    assert quota.check.__doc__ and "daily_quota_reached" in quota.check.__doc__


def test_usage_resets_at_pacific_midnight_and_old_days_are_dropped(data_dir: Path, clock: Clock) -> None:
    clock.now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)  # 23:00 PST on the 2nd
    quota.record(IMG)
    assert quota.used(IMG) == 1
    clock.now = datetime(2026, 12, 3, 8, 1, tzinfo=UTC)  # just past midnight PST: a new quota day
    assert quota.used(IMG) == 0 and quota.remaining(IMG) == 250
    quota.record(IMG)
    stored = json.loads((data_dir / quota.QUOTA_FILE).read_text())
    assert list(stored["days"]) == ["2026-12-03"] and stored["version"] == 1


def test_a_damaged_usage_file_means_nothing_used_yet(data_dir: Path, clock: Clock) -> None:
    path = data_dir / quota.QUOTA_FILE
    path.parent.mkdir(parents=True)
    for junk in ("{not json", "[1]", json.dumps({"days": []}), json.dumps({"days": {"2026-12-03": 5}})):
        path.write_text(junk)
        assert quota.used(IMG) == 0
    path.write_text(json.dumps({"days": {"2026-12-03": {IMG: 3, "bad": "x", "neg": -1, "flag": True}}}))
    assert quota.used(IMG) == 3 and quota.used("bad") == 0 and quota.used("neg") == 0 and quota.used("flag") == 0
    assert quota.record(IMG) == 4


def test_a_model_without_a_limit_is_never_blocked(data_dir: Path, clock: Clock) -> None:
    quota.check("gemini-3.8-flash")
    assert quota.remaining("gemini-3.8-flash") is None
    assert quota.record("gemini-3.8-flash") == 1


def test_zero_override_blocks_everything(data_dir: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGSTUDIO_QUOTA_GEMINI_NANO_BANANA_2_1", "0")
    with pytest.raises(StudioError) as exc:
        quota.check(IMG)
    assert exc.value.failure.code == "daily_quota_reached"


def test_dst_boundaries_of_the_fallback_rule() -> None:
    assert quota._is_dst_utc(datetime(2026, 3, 8, 10, 0, tzinfo=UTC))
    assert not quota._is_dst_utc(datetime(2026, 3, 8, 9, 59, tzinfo=UTC))
    assert not quota._is_dst_utc(datetime(2026, 11, 1, 9, 0, tzinfo=UTC))
    assert quota._is_dst_utc(datetime(2026, 11, 1, 8, 59, tzinfo=UTC))
    assert quota._zone() is not None


def test_a_missing_tz_database_falls_back_to_the_built_in_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    from zoneinfo import ZoneInfoNotFoundError

    def missing(_name: str) -> None:
        raise ZoneInfoNotFoundError("no tzdata")

    monkeypatch.setattr(quota, "ZoneInfo", missing)
    assert quota._zone() is None
    assert quota.pacific_date(datetime(2026, 12, 3, 7, 59, tzinfo=UTC)) == "2026-12-02"


# --------------------------------------------------------------------------- hook in google_media


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, data_dir: Path) -> Iterator[FakeGoogle]:
    clip = tmp_path / "c.mp4"
    make_rich_motion_clip(clip, duration=1.0, width=160, height=90)
    server = FakeGoogle(clip.read_bytes()).start()
    isolate_google(monkeypatch, tmp_path, server)
    yield server
    server.stop()


def _image(tmp_path: Path, name: str, project: Path | None, prompt: str = "A dam wall at dusk. Avoid: text."):
    ref = save_png(tmp_path / "ref.png")
    return google_media.generate_image(
        prompt=prompt, reference_paths=[ref], model=IMG, out_path=tmp_path / name, project_dir=project)


def test_a_paid_call_is_counted_only_after_it_succeeds(fake: FakeGoogle, tmp_path: Path) -> None:
    fake.queue["image"].append((400, error_body("INVALID_ARGUMENT", "blockReason: SAFETY")))
    with pytest.raises(StudioError):
        _image(tmp_path, "a.png", tmp_path / "p")
    assert quota.used(IMG) == 0
    _image(tmp_path, "b.png", tmp_path / "p", prompt="A second try. Avoid: text.")
    assert quota.used(IMG) == 1


def test_daily_limit_stops_before_money_is_reserved_or_a_request_is_sent(
        fake: FakeGoogle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGSTUDIO_QUOTA_GEMINI_NANO_BANANA_2_1", "1")
    project = tmp_path / "p"
    _image(tmp_path, "a.png", project, prompt="First picture. Avoid: text.")
    posts = fake.count("image")
    with pytest.raises(StudioError) as exc:
        _image(tmp_path, "b.png", project, prompt="Second picture. Avoid: text.")
    assert exc.value.failure.code == "daily_quota_reached" and exc.value.failure.error_class is ErrorClass.QUOTA
    assert fake.count("image") == posts
    spent = json.loads((project / ".studio" / "budget.json").read_text())["entries"]
    assert len(spent) == 1  # nothing was reserved for the refused call
    assert not (tmp_path / "b.png").exists()


def test_daily_limit_also_stops_a_call_that_has_no_project(
        fake: FakeGoogle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGSTUDIO_QUOTA_GEMINI_NANO_BANANA_2_1", "0")
    with pytest.raises(StudioError) as exc:
        _image(tmp_path, "a.png", None)
    assert exc.value.failure.code == "daily_quota_reached" and fake.requests == []


def test_a_repeated_finished_request_is_free_even_when_the_quota_is_used_up(
        fake: FakeGoogle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGSTUDIO_QUOTA_GEMINI_NANO_BANANA_2_1", "1")
    project = tmp_path / "p"
    first = _image(tmp_path, "a.png", project)
    again = _image(tmp_path, "a.png", project)
    assert again["cached"] is True and again["sha256"] == first["sha256"] and quota.used(IMG) == 1


def test_a_crashed_earlier_try_is_a_new_request_for_the_quota(
        fake: FakeGoogle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "p"
    _image(tmp_path, "a.png", project)  # learn the request key from the ledger
    ledger_path = project / ".studio" / "ops.json"
    ops = json.loads(ledger_path.read_text())
    record = next(iter(ops["operations"].values()))
    record.update({"state": "started", "result": None, "remote_id": None})
    ledger_path.write_text(json.dumps(ops))
    (tmp_path / "a.png").unlink()
    monkeypatch.setenv("AGSTUDIO_QUOTA_GEMINI_NANO_BANANA_2_1", "1")
    with pytest.raises(StudioError) as exc:
        _image(tmp_path, "a.png", project)
    assert exc.value.failure.code == "daily_quota_reached"


def test_waiting_for_google_reports_progress_and_closes_it(
        fake: FakeGoogle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import base64

    clip = tmp_path / "out.mp4"
    steps = itertools.count(0, 30)
    monkeypatch.setattr(google_media, "time", SimpleNamespace(monotonic=lambda: float(next(steps))))
    fake.queue["video"].append((200, {"id": "v1_slow", "status": "in_progress"}))
    fake.stored["v1_slow"] = {"id": "v1_slow", "status": "completed", "steps": [{
        "type": "model_output", "content": [{"type": "video", "mime_type": "video/mp4",
                                             "data": base64.b64encode(fake.video_bytes).decode()}]}]}
    start = save_png(tmp_path / "start.png")
    project = tmp_path / "p"
    google_media.generate_video(prompt="Slow push.", out_path=clip, model=OMNI, duration_sec=3,
                                resolution="360p", start_frame=start, project_dir=project)
    waits = [e for e in events(project) if e["stage"] == "google_wait"]
    assert waits[0]["done"] is False and waits[0]["pct"] == 50.0  # 60 s waited on the 60 s curve
    assert waits[0]["message"] == "Google is still generating (60 s so far)"
    assert waits[-1]["done"] is True and waits[-1]["pct"] == 100.0
    assert quota.used(OMNI) == 1


def test_waiting_without_a_project_writes_nothing(fake: FakeGoogle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([{"id": "x", "status": "in_progress"}, {"id": "x", "status": "completed"}])
    monkeypatch.setattr(google_media, "_json_call", lambda *_a, **_k: next(responses))
    out = google_media._wait_if_running({"id": "x", "status": "in_progress"}, FAKE_KEY)
    assert out["status"] == "completed" and not list(tmp_path.glob("**/progress.jsonl"))


def test_a_wait_that_times_out_still_closes_its_progress(
        fake: FakeGoogle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(google_media, "_json_call", lambda *_a, **_k: {"id": "x", "status": "in_progress"})
    ticks = iter([0.0, 1.0, 2.0, 10_000.0])
    monkeypatch.setattr(google_media, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    project = tmp_path / "p"
    with pytest.raises(StudioError) as exc:
        google_media._wait_if_running({"id": "x", "status": "in_progress"}, FAKE_KEY, project)
    assert exc.value.failure.code == "generation_timeout"
    assert progress.latest(project)["google_wait"]["done"] is True


def test_storyboard_reports_each_shot(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_google = FakeGoogle(b"").start()
    isolate_google(monkeypatch, tmp_path, fake_google)
    install_vault(monkeypatch)
    install_face(monkeypatch, anchor_matching_backend())
    try:
        root = make_project(tmp_path)
        result = storyboard.generate_keyframes(root, candidates=1, lane="K")
    finally:
        fake_google.stop()
    assert result["ok"]
    stages = [e for e in events(root) if e["stage"] == "storyboard"]
    assert [e["message"] for e in stages] == ["shot s01 (1 of 2)", "shot s02 (2 of 2)", "2 of 2 shots done"]
    assert stages[-1]["done"] is True and stages[-1]["pct"] == 100.0
    assert quota.used(IMG) == 2


