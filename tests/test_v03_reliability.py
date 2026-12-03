"""WS6 reliability core: paths, error taxonomy, retry policy, operation ledger, MCP failure tool."""

from __future__ import annotations

import dataclasses
import http.client
import io
import json
import random
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import errors, ops, paths, retry
from antigravity_studio.errors import (
    ErrorClass,
    StudioError,
    StudioFailure,
    classify_exception,
    classify_http,
    failure_payload,
    redact,
)
from antigravity_studio.retry import RetryPolicy, backoff_delay, run_with_retry

# --------------------------------------------------------------------------- paths


def test_user_data_dir_per_platform(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert paths.user_data_dir(platform="darwin", env={}, home=home) == (
        home / "Library" / "Application Support" / "antigravity-studio"
    )
    assert paths.user_data_dir(platform="linux", env={}, home=home) == (
        home / ".local" / "share" / "antigravity-studio"
    )
    xdg = tmp_path / "xdg"
    assert paths.user_data_dir(platform="linux", env={"XDG_DATA_HOME": str(xdg)}, home=home) == (
        xdg / "antigravity-studio"
    )
    local = tmp_path / "local"
    assert paths.user_data_dir(platform="win32", env={"LOCALAPPDATA": str(local)}, home=home) == (
        local / "antigravity-studio"
    )
    assert paths.user_data_dir(platform="win32", env={}, home=home) == (
        home / "AppData" / "Local" / "antigravity-studio"
    )


def test_env_override_wins_and_runtimes_dir(tmp_path: Path) -> None:
    override = tmp_path / "custom"
    env = {"AGSTUDIO_DATA_DIR": str(override), "XDG_DATA_HOME": str(tmp_path / "x")}
    assert paths.user_data_dir(platform="linux", env=env, home=tmp_path) == override
    assert paths.runtimes_dir(platform="linux", env=env, home=tmp_path) == override / "runtimes"


def test_default_args_use_process_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "proc"))
    assert paths.user_data_dir() == tmp_path / "proc"


def test_plugins_dir_is_refused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    bad = home / ".gemini" / "config" / "plugins" / "antigravity-studio"
    with pytest.raises(StudioError) as info:
        paths.user_data_dir(platform="linux", env={"AGSTUDIO_DATA_DIR": str(bad)}, home=home)
    assert info.value.failure.error_class is ErrorClass.FIX_INPUT
    with pytest.raises(StudioError):
        paths.assert_not_plugin_dir(home / ".gemini" / "config" / "plugins", home=home)
    ok = home / ".gemini" / "config" / "other"
    assert paths.assert_not_plugin_dir(ok, home=home) == ok


# --------------------------------------------------------------------------- errors: HTTP


def _cls(status: int, body: Any = None, headers: dict[str, str] | None = None) -> StudioFailure:
    return classify_http(status, body, headers)


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (429, "Resource has been exhausted (e.g. check quota).", ErrorClass.RETRYABLE),
        (429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "slow"}}, ErrorClass.RETRYABLE),
        (429, "Quota exceeded for metric GenerateRequestsPerDayPerProject", ErrorClass.QUOTA),
        (429, "You exceeded your daily limit (RPD)", ErrorClass.QUOTA),
        (429, "spend limit reached", ErrorClass.QUOTA),
        (200, {"error": {"status": "RESOURCE_EXHAUSTED"}}, ErrorClass.RETRYABLE),
        (400, "Your prepayment credits are depleted. prepay required", ErrorClass.QUOTA),
        (400, "Please enable billing account", ErrorClass.QUOTA),
        (400, {"error": {"status": "FAILED_PRECONDITION", "message": "x"}}, ErrorClass.FIX_INPUT),
        (400, {"error": {"status": "INVALID_ARGUMENT", "message": "bad"}}, ErrorClass.FIX_INPUT),
        (400, "API_KEY_INVALID", ErrorClass.AUTH),
        (401, None, ErrorClass.AUTH),
        (403, "nope", ErrorClass.AUTH),
        (200, "PERMISSION_DENIED", ErrorClass.AUTH),
        (200, "UNAUTHENTICATED", ErrorClass.AUTH),
        (400, {"promptFeedback": {"blockReason": "SAFETY"}}, ErrorClass.POLICY),
        (200, {"candidates": [{"finishReason": "SAFETY"}]}, ErrorClass.POLICY),
        (400, "PROHIBITED_CONTENT", ErrorClass.POLICY),
        (400, "Blocked. Support code 12345678", ErrorClass.POLICY),
        (400, "request violates RAI policy", ErrorClass.POLICY),
        (500, None, ErrorClass.RETRYABLE),
        (502, "bad gateway", ErrorClass.RETRYABLE),
        (503, "UNAVAILABLE", ErrorClass.RETRYABLE),
        (504, "DEADLINE_EXCEEDED", ErrorClass.RETRYABLE),
        (200, "UNAVAILABLE", ErrorClass.RETRYABLE),
        (404, "not found", ErrorClass.INTERNAL),
        (418, None, ErrorClass.INTERNAL),
        (501, None, ErrorClass.INTERNAL),
        (400, "invalid safety_settings value", ErrorClass.INTERNAL),
    ],
)
def test_classify_http_table(status: int, body: Any, expected: ErrorClass) -> None:
    failure = _cls(status, body)
    assert failure.error_class is expected, failure
    assert failure.message.endswith(".") and failure.action.endswith(".")


def test_classify_http_fix_shapes_and_retry_after() -> None:
    limited = _cls(429, "slow", {"retry-after": "17"})
    assert limited.retry_after_sec == 17.0
    assert limited.fix == {"kind": "retry_later", "after_sec": 17.0}
    default = _cls(503, None)
    assert default.retry_after_sec is None
    assert default.fix["kind"] == "retry_later" and default.fix["after_sec"] > 0
    assert _cls(429, "x", {"Retry-After": "soon"}).retry_after_sec is None
    assert _cls(429, "x", {"Retry-After": "-5"}).retry_after_sec is None
    body_delay = _cls(429, {"error": {"details": [{"retryDelay": "34s"}]}})
    assert body_delay.retry_after_sec == 34.0
    assert _cls(401).fix == {"kind": "run", "command": "agstudio connect google"}
    assert _cls(400, "billing account missing").fix["kind"] == "human"
    assert "credit" in _cls(400, "billing account missing").action.lower()
    assert _cls(429, "per day quota").fix["kind"] == "human"
    assert _cls(400, "INVALID_ARGUMENT").fix["kind"] == "edit_input"
    assert _cls(400, "blockReason").fix["kind"] == "rewrite_prompt"
    assert _cls(404).fix["kind"] == "report_bug"


def test_classify_http_detail_is_redacted_and_truncated() -> None:
    key = "AIza" + "a1b2c3d4e5" * 3 + "WXYZ"
    failure = _cls(404, f"key={key} " + "pad" * 1000)
    assert key not in failure.detail
    assert "...WXYZ" in failure.detail
    assert len(failure.detail) < 700


def test_classify_http_unserialisable_body_does_not_crash() -> None:
    assert _cls(500, {"x": object()}).error_class is ErrorClass.RETRYABLE


# --------------------------------------------------------------------------- errors: misc


def test_failure_payload_never_leaks_detail_or_keys() -> None:
    key = "AIza" + "z9y8x7w6v5" * 3 + "LAST"
    failure = StudioFailure(
        error_class=ErrorClass.INTERNAL,
        code="boom",
        message=f"Failed with key {key}.",
        action="Report it.",
        fix={"kind": "report_bug"},
        detail=f"stack trace with {key}",
    )
    payload = failure_payload(failure)
    assert set(payload) == {
        "ok", "error_class", "code", "message", "action", "fix", "retry_after_sec",
    }
    assert payload["ok"] is False and payload["error_class"] == "INTERNAL"
    assert payload["retry_after_sec"] is None
    blob = json.dumps(payload)
    assert key not in blob and "stack trace" not in blob and "detail" not in blob
    assert "...LAST" in blob
    assert key not in failure.detail  # redaction is applied at construction


def test_redact_patterns() -> None:
    assert redact("AIza" + "A" * 31 + "wxyz") == "...wxyz"
    assert redact("tok AQ.Ab1" + "c" * 30 + "9876 end") == "tok ...9876 end"
    assert redact("secret " + "de4dbeef" * 8 + " tail") == "secret ...beef tail"
    assert redact("plain sentence with agstudio connect google") == (
        "plain sentence with agstudio connect google"
    )
    assert redact("a" * 40) == "a" * 40  # no digit: looks like a word, not a secret
    assert redact("") == ""


def test_constructors_and_studio_error() -> None:
    ui = errors.ui_changed("selector #x missing")
    assert ui.error_class is ErrorClass.UI_CHANGED and ui.detail == "selector #x missing"
    ch = errors.challenge("captcha frame")
    assert ch.error_class is ErrorClass.CHALLENGE
    assert ch.fix == {"kind": "human", "reason": "google_challenge"}
    assert "Chrome window" in ch.message + ch.action and "you" in ch.message.lower()
    err = StudioError(ch)
    assert err.failure is ch and str(err) == ch.message
    with pytest.raises(dataclasses.FrozenInstanceError):
        ch.code = "x"  # type: ignore[misc]


class _UnreadableHttpError(urllib.error.HTTPError):
    def read(self, *args: Any, **kwargs: Any) -> bytes:
        raise OSError("gone")


def test_classify_exception_variants() -> None:
    inner = errors.challenge("c")
    assert classify_exception(StudioError(inner)) is inner
    http_err = urllib.error.HTTPError(
        "http://x", 429, "Too Many", {"Retry-After": "9"},  # type: ignore[arg-type]
        io.BytesIO(b"RESOURCE_EXHAUSTED"),
    )
    got = classify_exception(http_err)
    assert got.error_class is ErrorClass.RETRYABLE and got.retry_after_sec == 9.0
    unreadable = _UnreadableHttpError("http://x", 401, "m", {}, None)  # type: ignore[arg-type]
    assert classify_exception(unreadable).error_class is ErrorClass.AUTH
    for exc in (
        TimeoutError("t"), TimeoutError("t"), ConnectionResetError("r"),
        urllib.error.URLError("dns"), http.client.IncompleteRead(b"x"),
    ):
        assert classify_exception(exc).error_class is ErrorClass.RETRYABLE
    assert classify_exception(FileNotFoundError("f")).error_class is ErrorClass.FIX_INPUT
    assert classify_exception(ValueError("v")).error_class is ErrorClass.FIX_INPUT
    internal = classify_exception(RuntimeError("secret AIza" + "q" * 35 + "ABCD"))
    assert internal.error_class is ErrorClass.INTERNAL
    assert "q" * 35 not in internal.detail and "RuntimeError" in internal.detail


# --------------------------------------------------------------------------- retry


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FixedRng(random.Random):
    """uniform(a, b) returns b so delays equal their exponential cap."""

    def uniform(self, a: float, b: float) -> float:
        return b


class Flaky:
    def __init__(self, failures: int, exc: Exception | None = None) -> None:
        self.failures = failures
        self.exc = exc
        self.calls = 0

    def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc or TimeoutError("slow")
        return "ok"


def test_retry_policy_defaults_and_backoff_bounds() -> None:
    policy = RetryPolicy()
    assert (
        policy.max_attempts, policy.base_delay_sec, policy.max_delay_sec, policy.total_budget_sec
    ) == (4, 1.0, 60.0, 300.0)
    rng = random.Random(7)
    for attempt in range(1, 12):
        cap = min(60.0, 1.0 * 2 ** (attempt - 1))
        assert 0.0 <= backoff_delay(attempt, policy, rng) <= cap
    assert backoff_delay(1, policy, FixedRng()) == 1.0
    assert backoff_delay(4, policy, FixedRng()) == 8.0
    assert backoff_delay(40, policy, FixedRng()) == 60.0
    with pytest.raises(ValueError):
        backoff_delay(0, policy, rng)


def test_retry_succeeds_after_transient_failures() -> None:
    ft = FakeTime()
    fn = Flaky(2)
    seen: list[tuple[int, ErrorClass, float]] = []
    out = run_with_retry(
        fn, sleep=ft.sleep, clock=ft.clock, rng=FixedRng(),
        on_attempt=lambda n, f, d: seen.append((n, f.error_class, d)),
    )
    assert out == "ok" and fn.calls == 3
    assert ft.sleeps == [1.0, 2.0]
    assert seen == [(1, ErrorClass.RETRYABLE, 1.0), (2, ErrorClass.RETRYABLE, 2.0)]


def test_retry_gives_up_after_max_attempts_with_attempt_count() -> None:
    ft = FakeTime()
    fn = Flaky(99)
    with pytest.raises(StudioError) as info:
        run_with_retry(fn, sleep=ft.sleep, clock=ft.clock, rng=FixedRng())
    assert fn.calls == 4
    failure = info.value.failure
    assert failure.error_class is ErrorClass.RETRYABLE
    assert "attempts=4" in failure.detail
    assert isinstance(info.value.__cause__, TimeoutError)


@pytest.mark.parametrize(
    "failure",
    [
        errors.challenge("c"),
        errors.ui_changed("u"),
        classify_http(401),
        classify_http(400, "INVALID_ARGUMENT"),
        classify_http(400, "blockReason"),
        classify_http(429, "per day"),
    ],
)
def test_retry_never_retries_non_retryable(failure: StudioFailure) -> None:
    ft = FakeTime()
    fn = Flaky(99, StudioError(failure))
    with pytest.raises(StudioError) as info:
        run_with_retry(fn, sleep=ft.sleep, clock=ft.clock, rng=FixedRng())
    assert fn.calls == 1 and ft.sleeps == []
    assert info.value.failure.error_class is failure.error_class
    assert "attempts=1" in info.value.failure.detail


def test_retry_honours_retry_after_and_budget_cap() -> None:
    ft = FakeTime()
    limited = StudioError(dataclasses.replace(classify_http(429, "x"), retry_after_sec=20.0))
    out = run_with_retry(Flaky(1, limited), sleep=ft.sleep, clock=ft.clock, rng=FixedRng())
    assert out == "ok" and ft.sleeps == [20.0]  # max(retry_after, jitter=1.0)

    ft2 = FakeTime()
    huge = StudioError(dataclasses.replace(classify_http(429, "x"), retry_after_sec=900.0))
    fn = Flaky(99, huge)
    with pytest.raises(StudioError) as info:
        run_with_retry(
            fn, policy=RetryPolicy(total_budget_sec=50.0),
            sleep=ft2.sleep, clock=ft2.clock, rng=FixedRng(),
        )
    assert ft2.sleeps == [50.0]  # capped by the remaining budget, which is then exhausted
    assert fn.calls == 2
    assert "attempts=2" in info.value.failure.detail
    assert "budget" in info.value.failure.detail


def test_retry_internal_wrap_default_rng_and_custom_classify() -> None:
    calls = {"n": 0}

    def boom() -> int:
        calls["n"] += 1
        raise RuntimeError("boom")

    with pytest.raises(StudioError) as info:
        run_with_retry(boom, sleep=lambda s: None)
    assert calls["n"] == 1 and info.value.failure.error_class is ErrorClass.INTERNAL

    sleeps: list[float] = []

    def always_retry(exc: Exception) -> StudioFailure:
        return StudioFailure(
            ErrorClass.RETRYABLE, "x", "Retry.", "Retrying.", {"kind": "retry_later", "after_sec": 0}
        )

    state = {"n": 0}

    def eventually() -> str:
        state["n"] += 1
        if state["n"] < 3:
            raise RuntimeError("again")
        return "done"

    assert run_with_retry(eventually, classify=always_retry, sleep=sleeps.append) == "done"
    assert len(sleeps) == 2
    assert retry.RetryPolicy() == retry.RetryPolicy()


def test_retry_does_not_swallow_keyboard_interrupt() -> None:
    def interrupted() -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_with_retry(interrupted, sleep=lambda s: None)


# --------------------------------------------------------------------------- ops ledger


def test_ops_lifecycle(tmp_path: Path) -> None:
    ledger = ops.OperationLedger(tmp_path)
    assert ledger.get("k1") is None and ledger.pending() == []
    rec = ledger.begin("k1", "video.generate", {"prompt": "a", "n": 1})
    assert rec["state"] == "started" and rec["kind"] == "video.generate"
    assert rec["created"].endswith("Z") and rec["updated"].endswith("Z")
    assert len(rec["request_sha256"]) == 64 and rec["remote_id"] is None
    assert (tmp_path / ".studio" / "ops.json").is_file()
    assert [r["key"] for r in ledger.pending()] == ["k1"]

    same = ledger.begin("k1", "video.generate", {"n": 1, "prompt": "a"})  # key order irrelevant
    assert same == rec

    attached = ledger.attach_remote("k1", "op-123")
    assert attached["state"] == "remote_attached" and attached["remote_id"] == "op-123"
    assert ledger.attach_remote("k1", "op-123")["state"] == "remote_attached"  # idempotent
    with pytest.raises(StudioError) as info:
        ledger.attach_remote("k1", "other")
    assert info.value.failure.error_class is ErrorClass.FIX_INPUT
    assert [r["key"] for r in ledger.pending()] == ["k1"]

    done = ledger.complete("k1", {"path": "shots/a.mp4"})
    assert done["state"] == "completed" and done["result"] == {"path": "shots/a.mp4"}
    assert ledger.complete("k1", {"path": "different"}) == done  # terminal and idempotent
    assert ledger.pending() == []
    assert ledger.get("k1") == done
    with pytest.raises(StudioError):
        ledger.fail("k1", errors.challenge("late"))
    with pytest.raises(StudioError):
        ledger.attach_remote("k1", "op-123")


def test_ops_failure_path_and_persistence(tmp_path: Path) -> None:
    ledger = ops.OperationLedger(tmp_path)
    ledger.begin("k2", "image.generate", {"p": 1})
    failed = ledger.fail("k2", classify_http(401, "key AIza" + "k" * 35 + "ABCD"))
    assert failed["state"] == "failed"
    assert failed["failure"]["error_class"] == "AUTH"
    assert "detail" not in failed["failure"] and "k" * 35 not in json.dumps(failed)
    assert ledger.pending() == []
    assert ledger.fail("k2", errors.challenge("x"))["failure"]["error_class"] == "AUTH"
    again = ops.OperationLedger(tmp_path)  # a fresh instance reads the same file
    assert again.get("k2") == failed
    assert again.begin("k2", "image.generate", {"p": 1}) == failed
    with pytest.raises(StudioError):
        ledger.complete("k2", {})


def test_ops_rejects_conflicts_bad_input_and_corruption(tmp_path: Path) -> None:
    ledger = ops.OperationLedger(tmp_path)
    ledger.begin("k3", "a", {"x": 1})
    with pytest.raises(StudioError) as info:
        ledger.begin("k3", "a", {"x": 2})
    assert info.value.failure.error_class is ErrorClass.FIX_INPUT
    with pytest.raises(StudioError):
        ledger.begin("", "a", {})
    with pytest.raises(StudioError):
        ledger.begin("k4", "", {})
    with pytest.raises(StudioError) as bad:
        ledger.begin("k5", "a", {"x": object()})
    assert bad.value.failure.error_class is ErrorClass.FIX_INPUT
    for call in (
        lambda: ledger.attach_remote("nope", "r"),
        lambda: ledger.complete("nope", {}),
        lambda: ledger.fail("nope", errors.challenge("c")),
    ):
        with pytest.raises(StudioError):
            call()
    with pytest.raises(StudioError):
        ledger.attach_remote("k3", "")

    ops_file = tmp_path / ".studio" / "ops.json"
    ops_file.write_text("{not json", encoding="utf-8")
    with pytest.raises(StudioError) as corrupt:
        ledger.get("k3")
    assert corrupt.value.failure.error_class is ErrorClass.INTERNAL
    ops_file.write_text('{"operations": []}', encoding="utf-8")
    with pytest.raises(StudioError):
        ledger.pending()


def test_ops_returned_records_are_copies(tmp_path: Path) -> None:
    ledger = ops.OperationLedger(tmp_path)
    rec = ledger.begin("k6", "a", {"x": 1})
    rec["state"] = "hacked"
    stored = ledger.get("k6")
    assert stored is not None and stored["state"] == "started"


# --------------------------------------------------------------------------- MCP tool


def test_mcp_studio_record_failure_matches_cli_helper(tmp_path: Path) -> None:
    from antigravity_studio.mcp_server import studio_record_failure
    from antigravity_studio.state import record_attempt_failure

    first = studio_record_failure(str(tmp_path), "shot_01", "drift")
    assert first == {"ok": True, "artifact_id": "shot_01", "total_attempts": 1, "reason": "drift"}
    expected = record_attempt_failure(tmp_path, "shot_01", "again")
    assert expected["total_attempts"] == 2
    assert studio_record_failure(str(tmp_path), "shot_01", "third")["total_attempts"] == 3
    assert studio_record_failure(str(tmp_path), "BAD ID", "x")["ok"] is False


def test_failed_precondition_region_is_policy_not_quota():
    from antigravity_studio.errors import ErrorClass, classify_http
    body = {"error": {"status": "FAILED_PRECONDITION", "message": "User location is not supported for the API use."}}
    f = classify_http(400, body)
    assert f.error_class is ErrorClass.POLICY and f.code == "region_unsupported"
    assert f.fix["kind"] == "switch_lane"


def test_failed_precondition_billing_is_quota_and_other_is_fix_input():
    from antigravity_studio.errors import ErrorClass, classify_http
    billing = classify_http(400, {"error": {"status": "FAILED_PRECONDITION", "message": "Billing account required (prepay)."}})
    assert billing.error_class is ErrorClass.QUOTA
    other = classify_http(400, {"error": {"status": "FAILED_PRECONDITION", "message": "Model not ready."}})
    assert other.error_class is ErrorClass.FIX_INPUT
