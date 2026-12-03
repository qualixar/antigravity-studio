"""Lane K media client: Nano Banana images and Gemini Omni video over REST (urllib, no SDK).

Both generators go through the Interactions API (``POST /v1beta/interactions``), which is how
Google's current docs (aistudio.google.com/docs/image-generation, /omni) show them. The API key
travels only in the ``x-goog-api-key`` header; it never appears in a URL, a log line or a result.

Every paid call follows one order: price it, reserve the budget, register an idempotent ledger
entry (key = SHA-256 of the canonical request), run with bounded retry, write the file atomically,
hash it. A repeated request finds its earlier result instead of paying twice; a crash after Google
accepted the request recovers the finished interaction by id instead of generating again.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image

from antigravity_studio import budget, keystore, model_caps, pricing, progress, quota
from antigravity_studio.errors import (
    ErrorClass,
    StudioError,
    StudioFailure,
    classify_exception,
    classify_http,
    redact,
)
from antigravity_studio.hashing import sha256_file
from antigravity_studio.judgements import DIMENSIONS, Judgement, judgement_from_vlm
from antigravity_studio.ops import STATE_ATTACHED, STATE_COMPLETED, STATE_STARTED, OperationLedger
from antigravity_studio.retry import DEFAULT_POLICY, run_with_retry

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
ENV_BASE_URL = "AGSTUDIO_GOOGLE_BASE_URL"  # tests and proxies only; https or a local http host
API_REVISION = "2026-05-20"  # from Google's Interactions docs
DEFAULT_IMAGE_MODEL = "gemini-nano-banana-2.1"
DEFAULT_VIDEO_MODEL = "gemini-omni-1.2-flash"
DEFAULT_JUDGE_MODEL = "gemini-3.8-flash"
IMAGE_SIZE = "1K"
CREATE_TIMEOUT_SEC = 900.0  # a video call is held open until the clip is ready
GET_TIMEOUT_SEC = 60.0
POLL_INTERVAL_SEC = 5.0
POLL_TIMEOUT_SEC = 900.0
WAIT_CURVE_SEC = 60.0  # progress shape while Google works: 50% after this long
MAX_REF_SIDE = 1536
JUDGE_SIDE = 1024
JUDGE_MAX_REFS = 4
MAX_REGENERATIONS = 5
VIDEO_MIN_SEC = 3
VIDEO_MAX_SEC = 15
INTERPOLATION_MAX_SEC = 10  # first+last frame supports 3 to 10 s only
ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4", "5:4", "4:5", "21:9")
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_FILE_ID_RE = re.compile(r"files/([A-Za-z0-9_\-]+)")

RETRY_POLICY = DEFAULT_POLICY  # seam: tests patch this
_urlopen = urllib.request.urlopen  # seam: tests patch this
_sleep = time.sleep  # seam: tests patch this


# --------------------------------------------------------------------------- errors


def _fix(code: str, message: str, action: str, detail: str = "") -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}, None, detail))


def _internal(code: str, message: str, detail: str = "") -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.INTERNAL, code, message, "Report this so the studio can be fixed.",
        {"kind": "report_bug"}, None, detail))


def _no_media(kind: str, detail: str) -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.POLICY, "no_media_returned",
        f"Google returned no {kind}; a safety filter usually causes this.",
        "Rewrite the prompt or pick a different reference, then try again.",
        {"kind": "rewrite_prompt"}, None, detail))


# --------------------------------------------------------------------------- HTTP


def _base_url() -> str:
    base = os.environ.get(ENV_BASE_URL) or DEFAULT_BASE_URL
    parts = urllib.parse.urlparse(base)
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS):
        return base.rstrip("/")
    raise _fix("insecure_base_url", "The Google API address must use https.",
               f"Unset {ENV_BASE_URL} or point it at an https address.")


def _headers(key: str, *, json_body: bool) -> dict[str, str]:
    headers = {"x-goog-api-key": key, "Api-Revision": API_REVISION, "Accept": "application/json"}
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers


def _send(method: str, url: str, key: str, body: dict[str, Any] | None, timeout: float) -> bytes:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method, headers=_headers(key, json_body=body is not None))
    with _urlopen(request, timeout=timeout) as response:
        return response.read()


# A billable POST may be retried only when Google clearly refused it before starting work (lead fix after
# the pre-release review, 3 Dec): a timeout or dropped connection may mean the job was accepted and billed.
SAFE_POST_RETRY_STATUS = frozenset({429, 503})


class _PostOutcomeUnknown(Exception):
    def __init__(self, failure: StudioFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


def _send_post(url: str, key: str, body: dict[str, Any] | None, timeout: float) -> bytes:
    try:
        return _send("POST", url, key, body, timeout)
    except urllib.error.HTTPError as exc:
        if exc.code in SAFE_POST_RETRY_STATUS:
            raise
        failure = classify_exception(exc)
    except Exception as exc:  # noqa: BLE001 - every other outcome is judged below
        failure = classify_exception(exc)
    if failure.error_class is ErrorClass.RETRYABLE:
        raise _PostOutcomeUnknown(failure)
    raise StudioError(failure)


def _post_classify(exc: Exception) -> StudioFailure:
    if isinstance(exc, _PostOutcomeUnknown):  # stop the loop: never send a billable request twice blindly
        return replace(exc.failure, error_class=ErrorClass.INTERNAL)
    if isinstance(exc, StudioError):
        return exc.failure
    return classify_exception(exc)


def _call_with_retry(method: str, url: str, key: str, body: dict[str, Any] | None, timeout: float) -> bytes:
    if method != "POST":
        return run_with_retry(lambda: _send(method, url, key, body, timeout), policy=RETRY_POLICY)
    try:
        return run_with_retry(lambda: _send_post(url, key, body, timeout), policy=RETRY_POLICY,
                              classify=_post_classify)
    except StudioError as exc:
        cause = exc.__cause__
        if isinstance(cause, _PostOutcomeUnknown):
            raise StudioError(replace(
                cause.failure, code="request_outcome_unknown",
                message="The connection to Google dropped after the request was sent, so it may already be running.",
                action="Wait a minute, check the budget status, then run the step again.")) from exc
        raise


def _json_call(method: str, url: str, key: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    raw = _call_with_retry(method, url, key, body, timeout)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise _internal("bad_response", "Google sent a reply the studio could not read.",
                        f"{type(exc).__name__}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise _internal("bad_response", "Google sent a reply the studio could not read.", "not an object")
    return parsed


def _require_key() -> str:
    return keystore.require_key().value


# --------------------------------------------------------------------------- inputs


def _encode_image(path: Path, max_side: int) -> dict[str, str]:
    """Image part {type, mime_type, data}; large images are downscaled, alpha stays PNG."""
    try:
        with Image.open(path) as img:
            img.load()
            work = img.copy()
    except (OSError, ValueError) as exc:
        raise _fix("bad_reference_image", f"The image {path.name} could not be read.",
                   "Replace it with a valid PNG, JPEG or WEBP file.", f"{type(exc).__name__}: {exc}") from exc
    if max(work.size) > max_side:
        work.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    has_alpha = work.mode in ("RGBA", "LA") or "transparency" in work.info
    buffer = io.BytesIO()
    if has_alpha:
        work.convert("RGBA").save(buffer, format="PNG")
        mime = "image/png"
    else:
        work.convert("RGB").save(buffer, format="JPEG", quality=92)
        mime = "image/jpeg"
    return {"type": "image", "mime_type": mime, "data": base64.b64encode(buffer.getvalue()).decode("ascii")}


def _text_part(text: str) -> dict[str, str]:
    return {"type": "text", "text": text}


def _check_aspect(aspect: str) -> None:
    if aspect not in ASPECTS:
        raise _fix("bad_aspect", f"'{aspect}' is not a supported aspect ratio.",
                   f"Choose one of: {', '.join(ASPECTS)}.")


def _price(model: str, **kwargs: Any) -> pricing.Estimate:
    try:
        return pricing.estimate(model, **kwargs)
    except ValueError as exc:
        raise _fix("unpriced_request", "The studio has no price for that model or setting.",
                   "Pick a priced model and a supported resolution.", str(exc)) from exc


def _existing_files(paths: list[Path], label: str) -> list[str]:
    hashes = []
    for path in paths:
        if not path.is_file():
            raise _fix("file_not_found", f"The {label} {path.name} does not exist.",
                       "Check the path and run the step again.")
        hashes.append(sha256_file(path))
    return hashes


# --------------------------------------------------------------------------- response parsing


def _model_parts(resp: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    parts = []
    for step in resp.get("steps") or []:
        if isinstance(step, dict) and step.get("type") == "model_output":
            for part in step.get("content") or []:
                if isinstance(part, dict) and part.get("type") == kind:
                    parts.append(part)
    return parts


def _wait_if_running(resp: dict[str, Any], key: str, project_dir: Path | None = None) -> dict[str, Any]:
    """Poll GET /interactions/{id} while the server reports in_progress (progress events when a project is given)."""
    started = time.monotonic()
    deadline = started + POLL_TIMEOUT_SEC
    current = resp
    polled = False
    try:
        while current.get("status") == "in_progress":
            if time.monotonic() > deadline or not current.get("id"):
                raise StudioError(StudioFailure(
                    ErrorClass.RETRYABLE, "generation_timeout", "Google is still working on this request.",
                    "Run the step again; the studio picks the finished result up by its id.",
                    {"kind": "retry_later", "after_sec": POLL_INTERVAL_SEC}, None, f"id={current.get('id')}"))
            _sleep(POLL_INTERVAL_SEC)
            current = _json_call("GET", f"{_base_url()}/interactions/{current['id']}", key, None, GET_TIMEOUT_SEC)
            polled = True
            waited = time.monotonic() - started  # a waiting curve (never 100%): Google reports no percent
            progress.emit(project_dir, "google_wait", 100.0 * waited / (waited + WAIT_CURVE_SEC),
                          f"Google is still generating ({round(waited)} s so far)")
    finally:
        if polled:
            progress.emit(project_dir, "google_wait", 100.0, "Google stopped waiting", done=True)
    return current


def _raise_if_failed(resp: dict[str, Any]) -> None:
    if resp.get("status") in ("failed", "cancelled"):
        raise StudioError(classify_http(400, json.dumps(resp, default=str)[:2000]))


def _fetch_uri_video(uri: str, key: str) -> bytes:
    """Poll the hosted file until ACTIVE, then download it. The host is always our own base URL."""
    match = _FILE_ID_RE.search(uri)
    if match is None:
        raise _internal("bad_response", "Google sent a video address the studio could not use.", uri[:120])
    base, file_id = _base_url(), match.group(1)
    deadline = time.monotonic() + POLL_TIMEOUT_SEC
    while True:
        state = str(_json_call("GET", f"{base}/files/{file_id}", key, None, GET_TIMEOUT_SEC).get("state", ""))
        if state == "ACTIVE":
            break
        if state == "FAILED":
            raise _no_media("video", f"file {file_id} state FAILED")
        if time.monotonic() > deadline:
            raise StudioError(StudioFailure(
                ErrorClass.RETRYABLE, "generation_timeout", "Google is still preparing the video.",
                "Run the step again.", {"kind": "retry_later", "after_sec": POLL_INTERVAL_SEC}))
        _sleep(POLL_INTERVAL_SEC)
    return run_with_retry(
        lambda: _send("GET", f"{base}/files/{file_id}:download?alt=media", key, None, CREATE_TIMEOUT_SEC),
        policy=RETRY_POLICY)


def _media_bytes(resp: dict[str, Any], kind: str, key: str) -> bytes:
    parts = _model_parts(resp, kind)
    if not parts:
        text = " ".join(str(p.get("text", "")) for p in _model_parts(resp, "text"))
        raise _no_media(kind, f"status={resp.get('status')} text={text[:300]}")
    part = parts[-1]
    if isinstance(part.get("data"), str) and part["data"]:
        try:
            return base64.b64decode(part["data"], validate=False)
        except ValueError as exc:
            raise _internal("bad_response", f"Google sent a {kind} the studio could not decode.",
                            str(exc)) from exc
    if isinstance(part.get("uri"), str) and part["uri"]:
        return _fetch_uri_video(part["uri"], key)
    raise _no_media(kind, "part has neither data nor uri")


# --------------------------------------------------------------------------- output


def _write_bytes_atomic(path: Path, payload: bytes) -> None:
    if not payload:
        raise _no_media("file", "empty payload")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gen.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _verify_image_bytes(payload: bytes) -> None:
    try:
        with Image.open(io.BytesIO(payload)) as img:
            img.verify()
    except (OSError, ValueError, SyntaxError) as exc:
        raise _no_media("image", f"undecodable image: {type(exc).__name__}") from exc


# --------------------------------------------------------------------------- idempotent runner


def _request_key(request: dict[str, Any], attempt: int) -> str:
    canonical = json.dumps({**request, "attempt": attempt}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _cached_result(record: dict[str, Any], out_path: Path) -> dict[str, Any] | None:
    result = record.get("result") or {}
    if out_path.is_file() and result.get("sha256") == sha256_file(out_path):
        return {**result, "cached": True}
    return None


def _run_paid(
    *, kind: str, request: dict[str, Any], out_path: Path, model: str, est: pricing.Estimate,
    project_dir: Path | None, stage: str, key: str, call: Any,
) -> dict[str, Any]:
    """``call(key, recovered_id)`` returns (payload_bytes, interaction_id); everything else is shared."""
    ledger = OperationLedger(project_dir) if project_dir is not None else None
    ledger_key: str | None = None
    recovered: dict[str, Any] | None = None
    reservation: dict[str, Any] | None = None
    if ledger is None:
        quota.check(model)
    if ledger is not None and project_dir is not None:
        for attempt in range(MAX_REGENERATIONS):
            ledger_key = _request_key(request, attempt)
            record = ledger.get(ledger_key)
            if record is None:
                quota.check(model)  # a daily quota stops here, before any budget is reserved
                reservation = budget.check_and_reserve(
                    project_dir, stage, model, est.usd, estimate=est.estimate).get("reservation")
                ledger.begin(ledger_key, kind, request)
                break
            if record["state"] == STATE_COMPLETED:
                cached = _cached_result(record, out_path)
                if cached is not None:
                    return cached
                continue  # the file is gone or changed: a new attempt, a new ledger entry
            if record["state"] == STATE_ATTACHED:
                recovered = _recover(record.get("remote_id"), key)
                if recovered is None:  # Google no longer has it: close the entry, pay for a fresh one
                    ledger.fail(ledger_key, _remote_lost())
                    continue
                break
            if record["state"] == "started":
                quota.check(model)  # the earlier try never reached Google, so this one is a new request
                break
        else:
            raise _fix("too_many_regenerations", "This exact request has been generated too many times.",
                       "Change the prompt a little and run the step again.")
    try:
        payload, interaction_id = call(key, recovered, ledger, ledger_key)
        if kind == "image":
            _verify_image_bytes(payload)
        _write_bytes_atomic(out_path, payload)
    except StudioError as exc:
        if ledger is not None and ledger_key is not None:
            record = ledger.get(ledger_key) or {}
            # Google already accepted (and billed) this job: a transient poll or download failure must keep the
            # remote id, so the next run fetches the result instead of paying again (pre-release review fix).
            keep = record.get("state") == STATE_ATTACHED and exc.failure.error_class is ErrorClass.RETRYABLE
            # Review LOW 22: give the money back only when Google clearly never took the job (the call never got
            # a remote id AND the failure is not one where the request may already be running, e.g. a timeout).
            never_reached = record.get("state") == STATE_STARTED and exc.failure.error_class is not ErrorClass.RETRYABLE
            if reservation is not None and never_reached and project_dir is not None:
                budget.release(project_dir, reservation)
            if not keep:
                ledger.fail(ledger_key, exc.failure)
        raise
    quota.record(model)  # only a call that succeeded uses up a request
    result = {
        "ok": True, "path": str(out_path), "sha256": sha256_file(out_path), "model": model,
        "usd": est.usd, "estimate": est.estimate, "basis": est.basis, "interaction_id": interaction_id,
        "cached": False,
    }
    if ledger is not None and ledger_key is not None:
        ledger.complete(ledger_key, result)
    return result


def _recover(remote_id: str | None, key: str) -> dict[str, Any] | None:
    """A crashed run already paid: fetch that interaction instead of paying again."""
    if not remote_id:
        return None
    with contextlib.suppress(StudioError):
        return _json_call("GET", f"{_base_url()}/interactions/{remote_id}", key, None, GET_TIMEOUT_SEC)
    return None


def _remote_lost() -> StudioFailure:
    return StudioFailure(
        ErrorClass.RETRYABLE, "remote_lost", "Google no longer has the earlier result of this request.",
        "The studio starts a new generation.", {"kind": "retry_later", "after_sec": 0.0})


def _make_call(body: dict[str, Any], kind: str, project_dir: Path | None = None) -> Any:
    def call(key: str, recovered: dict[str, Any] | None, ledger: OperationLedger | None,
             ledger_key: str | None) -> tuple[bytes, str | None]:
        base = _base_url()
        resp = recovered
        if resp is None:
            resp = _json_call("POST", f"{base}/interactions", key, body, CREATE_TIMEOUT_SEC)
            if ledger is not None and ledger_key is not None and resp.get("id"):
                ledger.attach_remote(ledger_key, str(resp["id"]))
        resp = _wait_if_running(resp, key, project_dir)
        _raise_if_failed(resp)
        return _media_bytes(resp, kind, key), (str(resp["id"]) if resp.get("id") else None)

    return call


# --------------------------------------------------------------------------- public: image


def generate_image(
    *, prompt: str, reference_paths: list[Path], model: str, out_path: Path,
    aspect: str = "16:9", project_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate one image with Nano Banana. Returns {ok, path, sha256, model, usd, estimate, ...}."""
    if not prompt.strip():
        raise _fix("empty_prompt", "The image prompt is empty.", "Write a prompt and run the step again.")
    _check_aspect(aspect)
    refs = [Path(p) for p in reference_paths]
    try:
        caps = model_caps.caps_for(model)
    except ValueError as exc:
        raise _fix("unknown_model", f"The studio has no limits on file for {model}.",
                   "Pick a listed image model.", str(exc)) from exc
    if len(refs) > caps.max_total_refs:
        raise _fix("too_many_refs", f"{len(refs)} reference images exceed the cap of {caps.max_total_refs}.",
                   "Use fewer reference images for this step.")
    est = _price(model, images=1, resolution=IMAGE_SIZE)
    ref_hashes = _existing_files(refs, "reference image")
    out = Path(out_path)
    request = {"kind": "image", "model": model, "prompt": prompt, "aspect": aspect, "refs": ref_hashes,
               "out": out.name}
    key = _require_key()
    parts = [_encode_image(p, MAX_REF_SIDE) for p in refs] + [_text_part(prompt)]
    body = {"model": model, "input": parts,
            "response_format": {"type": "image", "aspect_ratio": aspect, "image_size": IMAGE_SIZE}}
    return _run_paid(
        kind="image", request=request, out_path=out, model=model, est=est,
        project_dir=Path(project_dir) if project_dir else None, stage="image", key=key,
        call=_make_call(body, "image", Path(project_dir) if project_dir else None),
    )


# --------------------------------------------------------------------------- public: video


def _video_instructions(has_start: bool, has_end: bool, n_refs: int) -> str:
    lines = []
    if has_start:
        lines.append("Use the first image as the exact starting frame.")
    if has_end:
        lines.append("Use the second image as the exact ending frame.")
    if n_refs:
        lines.append("Use the remaining images only as references for characters, wardrobe and "
                     "objects, never as literal frames." if (has_start or has_end) else
                     "Use the provided images only as references for characters, wardrobe and "
                     "objects, never as literal frames.")
    return " ".join(lines)


def _check_video_args(model: str, duration_sec: int, resolution: str, n_refs: int, has_end: bool) -> None:
    try:
        caps = model_caps.caps_for(model)
    except ValueError as exc:
        raise _fix("unknown_model", f"The studio has no limits on file for {model}.",
                   "Pick a listed video model.", str(exc)) from exc
    if caps.family != "video":
        raise _fix("not_a_video_model", f"{model} does not make video.", "Pick a video model.")
    if n_refs > caps.max_total_refs:
        raise _fix("too_many_refs", f"{n_refs} reference images exceed the video cap of {caps.max_total_refs}.",
                   "Use fewer references, or compose a keyframe first.")
    allowed = caps.durations_sec or tuple(range(VIDEO_MIN_SEC, VIDEO_MAX_SEC + 1))
    if duration_sec not in allowed:
        raise _fix("bad_duration", f"{duration_sec} seconds is not allowed for {model}.",
                   f"Choose between {min(allowed)} and {max(allowed)} seconds.")
    if has_end and duration_sec > INTERPOLATION_MAX_SEC:
        raise _fix("bad_duration", "A clip with both a first and last frame can be at most 10 seconds.",
                   "Shorten the clip or drop the end frame.")


def generate_video(
    *, prompt: str, out_path: Path, model: str = DEFAULT_VIDEO_MODEL, duration_sec: int = 8,
    resolution: str = "720p", aspect: str = "16:9", start_frame: Path | None = None,
    end_frame: Path | None = None, reference_paths: list[Path] | None = None,
    previous_interaction_id: str | None = None, project_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate one clip with Gemini Omni. Checks reference caps before any spend."""
    if not prompt.strip():
        raise _fix("empty_prompt", "The video prompt is empty.", "Write a prompt and run the step again.")
    if aspect not in ("16:9", "9:16"):
        raise _fix("bad_aspect", f"'{aspect}' is not a video aspect ratio.", "Use 16:9 or 9:16.")
    if end_frame is not None and start_frame is None:
        raise _fix("end_without_start", "An end frame needs a start frame.", "Provide the start frame too.")
    refs = [Path(p) for p in (reference_paths or [])]
    frames_in = [Path(p) for p in (start_frame, end_frame) if p is not None]
    _check_video_args(model, int(duration_sec), resolution, len(refs) + len(frames_in), end_frame is not None)
    est = _price(model, seconds=float(duration_sec), resolution=resolution)
    hashes = _existing_files(frames_in + refs, "input image")
    out = Path(out_path)
    full_prompt = (_video_instructions(start_frame is not None, end_frame is not None, len(refs))
                   + " " + prompt).strip()
    request = {"kind": "video", "model": model, "prompt": full_prompt, "duration": int(duration_sec),
               "resolution": resolution, "aspect": aspect, "inputs": hashes,
               "previous": previous_interaction_id, "out": out.name}
    key = _require_key()
    parts = [_encode_image(p, MAX_REF_SIDE) for p in frames_in + refs] + [_text_part(full_prompt)]
    body: dict[str, Any] = {
        "model": model, "input": parts,
        "response_format": {"type": "video", "aspect_ratio": aspect, "duration": f"{int(duration_sec)}s",
                            "resolution": resolution, "delivery": "uri"},
    }
    if previous_interaction_id:
        body["previous_interaction_id"] = previous_interaction_id
    stage = "video"
    return _run_paid(
        kind="video", request=request, out_path=out, model=model, est=est,
        project_dir=Path(project_dir) if project_dir else None, stage=stage, key=key,
        call=_make_call(body, "video", Path(project_dir) if project_dir else None),
    )


# --------------------------------------------------------------------------- public: judge


def _unscorable(dimension: str, reason: str) -> dict[str, Any]:
    return Judgement(dimension, "UNSCORABLE", None, redact(reason), {"source": "vlm"}).to_dict()


def _judge_model(key: str) -> str:
    from antigravity_studio import google_catalog

    try:
        catalog = google_catalog.cached_catalog(key)
    except Exception:  # noqa: BLE001 - a damaged cache just means the default model
        catalog = None
    names = sorted(m.name for m in catalog.models if m.family == "text") if catalog else []
    flash = [n for n in names if "flash" in n and "lite" not in n]
    return DEFAULT_JUDGE_MODEL if DEFAULT_JUDGE_MODEL in names or not flash else flash[0]


def _judge_prompt(dimension: str, rubric: str, n_refs: int) -> str:
    return (
        f"You are a strict continuity checker for the '{dimension}' dimension only. "
        f"The first image is the FRAME to check. The next {n_refs} image(s) are the REFERENCES "
        f"it must match. Rubric: {rubric}\n"
        'Reply with strict JSON only, no prose: {"status": "PASS" | "FAIL" | "UNSCORABLE", '
        '"reason": "<one plain sentence>", "timestamp": null}. '
        "Use FAIL when the frame clearly differs from the references on this dimension, "
        "UNSCORABLE when it cannot be judged (not visible, too small, no references)."
    )


def _extract_json(text: str) -> Any:
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(cleaned[start:end + 1])
    except ValueError:
        return None


def _ask_judge(dimension: str, frame: Path, refs: list[Path], rubric: str) -> dict[str, Any]:
    key = _require_key()
    model = _judge_model(key)
    images = [_encode_image(p, JUDGE_SIDE) for p in [frame, *refs[:JUDGE_MAX_REFS]]]
    body = {"model": model,
            "input": [*images, _text_part(_judge_prompt(dimension, rubric, len(images) - 1))]}
    resp = _wait_if_running(_json_call("POST", f"{_base_url()}/interactions", key, body, GET_TIMEOUT_SEC), key)
    _raise_if_failed(resp)
    text = " ".join(str(p.get("text", "")) for p in _model_parts(resp, "text"))
    return judgement_from_vlm(dimension, _extract_json(text)).to_dict()


def judge_dimension(*, dimension: str, frame: Path, refs: list[Path], rubric: str) -> dict[str, Any]:
    """Ask a free Flash model whether ``frame`` matches ``refs`` on one dimension. Never raises:
    no key, no references, a missing file or any failure is UNSCORABLE, never PASS."""
    if dimension not in DIMENSIONS or dimension == "face":
        raise ValueError(f"dimension must be one of wardrobe, product, location, style, not '{dimension}'")
    if not refs:
        return _unscorable(dimension, "no reference images to compare against")
    try:
        return _ask_judge(dimension, Path(frame), [Path(p) for p in refs], rubric)
    except StudioError as exc:
        return _unscorable(dimension, f"judge unavailable: {exc.failure.message}")
    except Exception as exc:  # noqa: BLE001 - a judge failure must fail closed, never raise into a gate
        return _unscorable(dimension, f"judge failed: {type(exc).__name__}")
