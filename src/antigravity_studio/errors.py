"""Error taxonomy: every failure becomes a plain-language, machine-actionable StudioFailure."""

from __future__ import annotations

import http.client
import json
import math
import re
import urllib.error
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any

_DETAIL_LIMIT = 500
_PAYLOAD_DETAIL_LIMIT = 300
_DEFAULT_RETRY_429_SEC = 30.0
_DEFAULT_RETRY_5XX_SEC = 10.0


class ErrorClass(str, Enum):
    """What kind of failure this is, which decides who acts next and whether to retry."""

    RETRYABLE = "RETRYABLE"
    FIX_INPUT = "FIX_INPUT"
    POLICY = "POLICY"
    AUTH = "AUTH"
    QUOTA = "QUOTA"
    UI_CHANGED = "UI_CHANGED"
    CHALLENGE = "CHALLENGE"
    INTERNAL = "INTERNAL"


# --------------------------------------------------------------------------- redaction

_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"AQ\.[0-9A-Za-z_\-.]{10,}"),
    re.compile(r"(?<![0-9A-Za-z_\-])(?=[A-Za-z_\-]*\d)[A-Za-z0-9_\-]{32,}={0,2}"),
)


def redact(text: str) -> str:
    """Mask API-key-like tokens (AIza..., AQ...., long base64/hex runs) as ``...LAST4``."""
    masked = text
    for pattern in _SECRET_PATTERNS:
        masked = pattern.sub(lambda m: "..." + m.group(0).rstrip("=")[-4:], masked)
    return masked


_HOME_PATTERNS = (
    re.compile(r"[A-Za-z]:\\Users\\[^\\/\s]+"),
    re.compile(r"/(?:Users|home)/[^/\s]+"),
)
_CREDENTIAL = re.compile(
    r"(?i)\b(?:set-cookie|cookie|authorization|auth|bearer|token|secret|password|passwd|api[_-]?key|sid|session(?:id)?)"
    r"\b\s*[=:]\s*(?:bearer\s+)?[^\s;,]+(?:\s*;\s*[A-Za-z_]+=[^\s;,]+)*")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
_PUBLIC_DETAIL_PREFIX = "browser_"
# Codes whose generic message says nothing on its own: the (sanitized) detail is what lets an agent act. Antigravity's
# 0.3.2 test (4 Dec 2026) got a bare "An input value was not valid." and a ui_changed with no detail.
_PUBLIC_DETAIL_CODES = frozenset({"ui_changed", "invalid_value", "internal_error", "file_not_found"})


def sanitize_detail(text: str, *, limit: int = _PAYLOAD_DETAIL_LIMIT) -> str:
    """Log detail made safe to show an agent: home paths become ``~``, tokens and cookies are removed, then cut."""
    if not text:
        return ""
    out = text
    home = str(Path.home())
    if len(home) > 1:
        out = out.replace(home, "~")
    for pattern in _HOME_PATTERNS:
        out = pattern.sub("~", out)
    for pattern in (_CREDENTIAL, _BEARER, *_SECRET_PATTERNS):
        out = pattern.sub("[removed]", out)
    return out.strip()[:limit]


# --------------------------------------------------------------------------- failure type


@dataclass(frozen=True)
class StudioFailure:
    """One failure, described twice: a plain sentence for people and a fix for agents."""

    error_class: ErrorClass
    code: str
    message: str
    action: str
    fix: dict[str, Any] = field(default_factory=dict)
    retry_after_sec: float | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        for name in ("message", "action", "detail"):
            object.__setattr__(self, name, redact(getattr(self, name)))


class StudioError(Exception):
    """Raised anywhere in the studio; carries the structured failure."""

    def __init__(self, failure: StudioFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


def failure_payload(failure: StudioFailure) -> dict[str, Any]:
    """Public JSON shape for CLI and MCP output.

    ``detail`` is left out, except for browser errors (code ``browser_*``) and the generic codes in
    ``_PUBLIC_DETAIL_CODES``: their detail is the only thing that says what went wrong, so an agent can diagnose a
    failure it cannot reproduce. It is sanitized first (home paths, tokens and cookies removed, length cut).
    """
    payload: dict[str, Any] = {
        "ok": False,
        "error_class": failure.error_class.value,
        "code": failure.code,
        "message": redact(failure.message),
        "action": redact(failure.action),
        "fix": dict(failure.fix),
        "retry_after_sec": failure.retry_after_sec,
    }
    public = failure.code.startswith(_PUBLIC_DETAIL_PREFIX) or failure.code in _PUBLIC_DETAIL_CODES
    if public and failure.detail:
        payload["detail"] = sanitize_detail(failure.detail)
    return payload


def with_detail(failure: StudioFailure, extra: str) -> StudioFailure:
    """Return a copy of ``failure`` with ``extra`` appended to its log-only detail."""
    joined = f"{failure.detail}; {extra}" if failure.detail else extra
    return replace(failure, detail=joined)


# --------------------------------------------------------------------------- constructors


def ui_changed(detail: str = "") -> StudioFailure:
    """A Google web page no longer looks the way the studio expects."""
    return StudioFailure(
        error_class=ErrorClass.UI_CHANGED,
        code="ui_changed",
        message="A Google page looks different from what the studio expected.",
        action="The studio stopped before clicking anything; please update the studio or report this.",
        fix={"kind": "report_bug", "reason": "ui_changed"},
        detail=detail,
    )


def challenge(detail: str = "") -> StudioFailure:
    """Google wants a human to prove it is them (sign-in check, captcha, 2-step prompt)."""
    return StudioFailure(
        error_class=ErrorClass.CHALLENGE,
        code="google_challenge",
        message="Google wants to confirm it is you, so the studio paused.",
        action="Finish the check in the Chrome window, then tell the studio to continue.",
        fix={"kind": "human", "reason": "google_challenge"},
        detail=detail,
    )


# --------------------------------------------------------------------------- HTTP classification

_DAILY_RE = re.compile(r"daily|per day|perday|\brpd\b|exceeded for the day|spend limit")
_BILLING_RE = re.compile(r"billing|prepay")
_REGION_RE = re.compile(r"location is not supported|not (?:available|supported) in your (?:country|region)")
_AUTH_RE = re.compile(r"permission_denied|api_key_invalid|unauthenticated")
_POLICY_RE = re.compile(
    r"blockreason|finishreason\W+safety|prohibited_content|support code|\brai\b"
    r"|blocked\b.{0,40}\bsafety\b|\bsafety\b.{0,40}\bblocked?\b"
)
_RETRY_DELAY_RE = re.compile(r"retrydelay\W+(\d+(?:\.\d+)?)s")


def _body_text(body: str | bytes | Mapping[str, Any] | None) -> str:
    if body is None:
        return ""
    if isinstance(body, bytes):
        return body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        return body
    try:
        return json.dumps(body, default=str)
    except (TypeError, ValueError):
        return str(body)


def _retry_after(headers: Mapping[str, str] | None, text: str) -> float | None:
    for key, value in (headers or {}).items():
        if key.lower() == "retry-after":
            try:
                seconds = float(str(value).strip())
            except ValueError:
                break
            if math.isfinite(seconds) and seconds >= 0:
                return seconds
            break
    match = _RETRY_DELAY_RE.search(text.lower())
    return float(match.group(1)) if match else None


def _retryable(status: int, code: str, retry_after: float | None, text: str) -> StudioFailure:
    default = _DEFAULT_RETRY_429_SEC if code == "rate_limited" else _DEFAULT_RETRY_5XX_SEC
    wait = retry_after if retry_after is not None else default
    message = (
        "Google is rate-limiting the studio for a moment."
        if code == "rate_limited"
        else "Google's service is temporarily unavailable."
    )
    return StudioFailure(
        ErrorClass.RETRYABLE, code, message,
        "The studio will wait and try again automatically.",
        {"kind": "retry_later", "after_sec": wait}, retry_after, _http_detail(status, text),
    )


def _http_detail(status: int, text: str) -> str:
    return f"HTTP {status}: {text[:_DETAIL_LIMIT]}"


def _quota_failure(status: int, text: str, daily: bool) -> StudioFailure:
    return StudioFailure(
        ErrorClass.QUOTA, "quota_daily" if daily else "billing_required",
        "Google says the daily usage limit has been reached." if daily
        else "Google needs a billing account or prepaid credit before it will run this.",
        "Wait for the daily limit to reset, or use another account or project." if daily
        else "Add credit to your Google billing account, then run the step again.",
        {"kind": "human", "reason": "daily_quota" if daily else "add_credit"},
        None, _http_detail(status, text),
    )


def _simple(status: int, text: str, cls: ErrorClass, code: str, message: str, action: str,
            fix: dict[str, Any]) -> StudioFailure:
    return StudioFailure(cls, code, message, action, fix, None, _http_detail(status, text))


def classify_http(
    status: int,
    body: str | bytes | Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> StudioFailure:
    """Map a Google Gemini/Vertex HTTP response to a StudioFailure."""
    text = _body_text(body)
    low = text.lower()
    if _POLICY_RE.search(low):
        return _simple(status, text, ErrorClass.POLICY, "policy_blocked",
                       "Google's safety checks blocked this request.",
                       "Rewrite the prompt or pick a different reference, then try again.",
                       {"kind": "rewrite_prompt"})
    if status == 429 or "resource_exhausted" in low:
        if _DAILY_RE.search(low):
            return _quota_failure(status, text, daily=True)
        return _retryable(status, "rate_limited", _retry_after(headers, low), text)
    if _REGION_RE.search(low):
        return _simple(status, text, ErrorClass.POLICY, "region_unsupported",
                       "Google does not offer this model in your country or region yet.",
                       "Use another access lane (Google Flow or manual hand-off) for this step.",
                       {"kind": "switch_lane", "reason": "region_unsupported"})
    if _BILLING_RE.search(low) and (status == 400 or "failed_precondition" in low):
        return _quota_failure(status, text, daily=False)
    if "failed_precondition" in low:
        return _simple(status, text, ErrorClass.FIX_INPUT, "precondition_failed",
                       "Google said this request cannot run in its current setup.",
                       "Check the step's settings and inputs, then run it again.",
                       {"kind": "edit_input"})
    if status in (401, 403) or _AUTH_RE.search(low):
        return _simple(status, text, ErrorClass.AUTH, "auth_failed",
                       "Google did not accept the studio's sign-in or API key.",
                       "Reconnect your Google account by running the connect command.",
                       {"kind": "run", "command": "agstudio connect google"})
    if status == 400 and "invalid_argument" in low:
        return _simple(status, text, ErrorClass.FIX_INPUT, "bad_request",
                       "Google rejected part of the request as invalid.",
                       "Change the inputs for this step and run it again.",
                       {"kind": "edit_input"})
    if status in (500, 502, 503, 504) or "unavailable" in low or "deadline_exceeded" in low:
        return _retryable(status, "server_unavailable", _retry_after(headers, low), text)
    return _simple(status, text, ErrorClass.INTERNAL, f"http_{status}",
                   "The studio hit an unexpected response from the service.",
                   "Report this so the studio can be fixed.",
                   {"kind": "report_bug"})


# --------------------------------------------------------------------------- exception classification


def _http_error_failure(exc: urllib.error.HTTPError) -> StudioFailure:
    try:
        raw = exc.read()  # best effort: the body may be gone, closed or absent
        body = raw[:4096].decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - classification must never raise
        body = ""
    headers = dict(exc.headers.items()) if exc.headers is not None else {}
    return classify_http(exc.code, body, headers)


def _simple_exception(exc: BaseException, cls: ErrorClass, code: str, message: str, action: str,
                      fix: dict[str, Any]) -> StudioFailure:
    return StudioFailure(cls, code, message, action, fix, None, f"{type(exc).__name__}: {exc}")


def classify_exception(exc: BaseException) -> StudioFailure:
    """Map any exception raised by the studio or the network stack to a StudioFailure."""
    if isinstance(exc, StudioError):
        return exc.failure
    if isinstance(exc, urllib.error.HTTPError):
        return _http_error_failure(exc)
    if isinstance(exc, (TimeoutError, ConnectionError, urllib.error.URLError, http.client.HTTPException)):
        return _simple_exception(
            exc, ErrorClass.RETRYABLE, "network_error",
            "The connection to the service dropped or timed out.",
            "The studio will wait and try again automatically.",
            {"kind": "retry_later", "after_sec": _DEFAULT_RETRY_5XX_SEC},
        )
    if isinstance(exc, FileNotFoundError):
        return _simple_exception(
            exc, ErrorClass.FIX_INPUT, "file_not_found",
            "A file this step needs could not be found.",
            "Check the path and run the step again.", {"kind": "edit_input"},
        )
    if isinstance(exc, ValueError):
        return _simple_exception(
            exc, ErrorClass.FIX_INPUT, "invalid_value",
            "An input value was not valid.",
            "Correct the input and run the step again.", {"kind": "edit_input"},
        )
    return _simple_exception(
        exc, ErrorClass.INTERNAL, "internal_error",
        "Something unexpected went wrong inside the studio.",
        "Report this so the studio can be fixed.", {"kind": "report_bug"},
    )
