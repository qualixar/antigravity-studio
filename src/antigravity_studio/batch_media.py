"""Gemini Batch API for images: half the price of a normal call, results usually within minutes (24 h at most).

``submit_images`` sends many image requests as one batch job (split into several jobs when the inline
requests pass Google's 20 MB limit). ``collect`` fetches a finished job and writes each picture. The money
rules match the normal path: every image is reserved against the budget before anything is sent, a job is
recorded in the operation ledger with its remote name the moment Google accepts it (so a crash or a second
run never pays twice), and an image that never came back has its reservation given back.

Jobs live in ``.studio/batches.json``. Endpoints (Google's Batch API page, saved 3 Dec 2026):
``POST {base}/models/{model}:batchGenerateContent``, ``GET {base}/batches/{id}``, ``POST {base}/batches/{id}:cancel``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from antigravity_studio import budget, google_media, model_caps
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import (
    project_lock,
    read_json,
    sha256_file,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.ops import STATE_ATTACHED, STATE_COMPLETED, STATE_STARTED, OperationLedger

BATCH_DISCOUNT = 0.5  # Batch API price is 50% of the standard price (Google pricing page, 3 Dec 2026)
INLINE_LIMIT_BYTES = 19 * 1024 * 1024  # Google's inline limit is 20 MB; keep a margin for the envelope
JOBS_FILE = ".studio/batches.json"
SCHEMA_VERSION = "1.0.0"
STAGE = "keyframe_batch"
DONE_OK = "JOB_STATE_SUCCEEDED"
DONE_BAD = ("JOB_STATE_FAILED", "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED")
_MAX_ATTEMPTS = google_media.MAX_REGENERATIONS


# --------------------------------------------------------------------------- job store


def _jobs_path(project_dir: Path) -> Path:
    return project_dir / JOBS_FILE


def load_jobs(project_dir: Path) -> dict[str, dict[str, Any]]:
    path = _jobs_path(project_dir)
    if not path.is_file():
        return {}
    try:
        jobs = read_json(path)["jobs"]
        if not isinstance(jobs, dict):
            raise TypeError("jobs must be an object")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StudioError(StudioFailure(
            ErrorClass.INTERNAL, "batches_corrupt", "The studio's list of batch jobs could not be read.",
            "Move .studio/batches.json aside and run again; open jobs can be found in Google AI Studio.",
            {"kind": "report_bug"}, None, f"{type(exc).__name__}: {exc}")) from exc
    return jobs


def _save_job(project_dir: Path, name: str, job: dict[str, Any]) -> dict[str, Any]:
    with project_lock(project_dir):
        jobs = load_jobs(project_dir)
        merged = {**jobs.get(name, {}), **job, "updated": utc_now_iso()}
        write_json_atomic(_jobs_path(project_dir), {"schema_version": SCHEMA_VERSION, "jobs": {**jobs, name: merged}})
        return merged


# --------------------------------------------------------------------------- request building


def _inline_part(path: Path) -> dict[str, Any]:
    encoded = google_media._encode_image(path, google_media.MAX_REF_SIDE)
    return {"inlineData": {"mimeType": encoded["mime_type"], "data": encoded["data"]}}


def _image_request(prompt: str, refs: list[Path], aspect: str) -> dict[str, Any]:
    parts = [_inline_part(p) for p in refs] + [{"text": prompt}]
    return {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"responseModalities": ["TEXT", "IMAGE"],
                             "imageConfig": {"aspectRatio": aspect, "imageSize": google_media.IMAGE_SIZE}},
    }


def _check_items(items: list[dict[str, Any]], model: str) -> None:
    if not items:
        raise google_media._fix("nothing_to_batch", "There is nothing to put in a batch.",
                                "Choose shots that still need a keyframe.")
    keys = [str(i["key"]) for i in items]
    if len(set(keys)) != len(keys):
        raise google_media._fix("duplicate_batch_key", "Two batch requests share a key.", "Give each request its own key.")
    try:
        caps = model_caps.caps_for(model)
    except ValueError as exc:
        raise google_media._fix("unknown_model", f"The studio has no limits on file for {model}.",
                                "Pick a listed image model.", str(exc)) from exc
    for item in items:
        if not str(item.get("prompt") or "").strip():
            raise google_media._fix("empty_prompt", f"The prompt for {item['key']} is empty.", "Write a prompt first.")
        if len(item.get("refs") or []) > caps.max_total_refs:
            raise google_media._fix("too_many_refs", f"{item['key']} has more reference images than {model} takes.",
                                    "Use fewer reference images for this shot.")


def _chunks(entries: list[tuple[dict[str, Any], dict[str, Any]]]) -> list[list[tuple[dict[str, Any], dict[str, Any]]]]:
    """Split (item, request) pairs so each job's inline requests stay under Google's limit."""
    chunks: list[list[tuple[dict[str, Any], dict[str, Any]]]] = [[]]
    size = 0
    for item, request in entries:
        weight = len(json.dumps(request))
        if weight > INLINE_LIMIT_BYTES:
            raise google_media._fix("batch_request_too_large", f"The request for {item['key']} is over 20 MB.",
                                    "Use fewer or smaller reference images for this shot.")
        if chunks[-1] and size + weight > INLINE_LIMIT_BYTES:
            chunks.append([])
            size = 0
        chunks[-1].append((item, request))
        size += weight
    return chunks


def _ledger_request(model: str, aspect: str, chunk: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
    described = []
    for item, _request in chunk:
        described.append({"key": str(item["key"]), "out": str(item["out"]),
                          "prompt_sha256": hashlib.sha256(str(item["prompt"]).encode("utf-8")).hexdigest(),
                          "refs": [sha256_file(Path(p)) for p in item.get("refs") or []]})
    return {"kind": "image_batch", "model": model, "aspect": aspect, "items": described}


def _ledger_key(request: dict[str, Any], attempt: int) -> str:
    canonical = json.dumps({**request, "attempt": attempt}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- submit


def _reserve(project_dir: Path, model: str, count: int, unit_usd: float) -> list[dict[str, Any]]:
    """One reservation per image, so an image that never comes back can be given back on its own."""
    reservations: list[dict[str, Any]] = []
    try:
        for _ in range(count):
            reservations.append(budget.check_and_reserve(
                project_dir, STAGE, model, unit_usd, estimate=True)["reservation"])
    except StudioError:
        for reservation in reservations:
            budget.release(project_dir, reservation)
        raise
    return reservations


def _outputs_intact(project_dir: Path, record: dict[str, Any]) -> bool:
    from antigravity_studio.production_common import resolve_rel

    written = (record.get("result") or {}).get("written") or {}
    if not written:
        return False
    return all(resolve_rel(project_dir, rel).is_file() and sha256_file(resolve_rel(project_dir, rel)) == sha
               for rel, sha in written.items())


def _job_items(chunk: list[tuple[dict[str, Any], dict[str, Any]]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in item.items() if k not in ("refs", "prompt")} for item, _request in chunk]


def _find_attempt(project_dir: Path, request: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The ledger key to use, plus a job to hand back instead of paying again (None: send a new job)."""
    ledger = OperationLedger(project_dir)
    for attempt in range(_MAX_ATTEMPTS):
        key = _ledger_key(request, attempt)
        record = ledger.get(key)
        if record is None or record["state"] == STATE_STARTED:
            return key, None
        if record["state"] == STATE_ATTACHED:  # Google already has this job: never pay twice
            name = str(record["remote_id"])
            job = load_jobs(project_dir).get(name) or {"name": name, "items": request["items"], "reservations": []}
            return key, {**job, "reused": True}
        if record["state"] == STATE_COMPLETED and _outputs_intact(project_dir, record):
            name = str(record["remote_id"])
            return key, {**load_jobs(project_dir).get(name, {"name": name}), "reused": True}
    raise google_media._fix("too_many_regenerations", "This exact batch has been sent too many times.",
                            "Change a prompt a little and run the step again.")


def _post_job(model: str, display_name: str, chunk: list[tuple[dict[str, Any], dict[str, Any]]], key: str) -> str:
    body = {"batch": {"display_name": display_name, "input_config": {"requests": {"requests": [
        {"request": request, "metadata": {"key": str(item["key"])}} for item, request in chunk]}}}}
    url = f"{google_media._base_url()}/models/{model}:batchGenerateContent"
    resp = google_media._json_call("POST", url, key, body, google_media.GET_TIMEOUT_SEC)
    name = str(resp.get("name") or "")
    if not name.startswith("batches/"):
        raise google_media._internal("bad_response", "Google accepted the batch but sent no job name.",
                                     f"keys={sorted(resp)}")
    return name


def _submit_chunk(
    project_dir: Path, model: str, aspect: str, chunk: list[tuple[dict[str, Any], dict[str, Any]]],
    display_name: str, unit_usd: float, key: str,
) -> dict[str, Any]:
    request = _ledger_request(model, aspect, chunk)
    ledger_key, existing = _find_attempt(project_dir, request)
    if existing is not None:
        return existing
    ledger = OperationLedger(project_dir)
    fresh = ledger.get(ledger_key) is None
    reservations = _reserve(project_dir, model, len(chunk), unit_usd) if fresh else []
    ledger.begin(ledger_key, "image_batch", request)
    try:
        name = _post_job(model, display_name, chunk, key)
    except StudioError as exc:
        if exc.failure.error_class is not ErrorClass.RETRYABLE:  # Google clearly never took it
            for reservation in reservations:
                budget.release(project_dir, reservation)
        ledger.fail(ledger_key, exc.failure)
        raise
    ledger.attach_remote(ledger_key, name)
    job = {"name": name, "model": model, "aspect": aspect, "ledger_key": ledger_key, "created": utc_now_iso(),
           "state": "JOB_STATE_PENDING", "collected": False, "items": _job_items(chunk),
           "reservations": reservations, "usd": round(unit_usd * len(chunk), 6)}
    return {**_save_job(project_dir, name, job), "reused": False}


def submit_images(
    project_dir: Path, items: list[dict[str, Any]], *, model: str = google_media.DEFAULT_IMAGE_MODEL,
    aspect: str = "16:9", display_name: str = "agstudio-batch",
) -> dict[str, Any]:
    """Send image requests as batch jobs. Each item: {key, prompt, refs: [Path], out: project-relative path, ...}.

    Extra item fields (for example ``shot_id``) are kept on the job so ``collect`` can report them.
    """
    root = Path(project_dir)
    google_media._check_aspect(aspect)
    _check_items(items, model)
    est = google_media._price(model, images=1, resolution=google_media.IMAGE_SIZE)
    unit_usd = round(est.usd * BATCH_DISCOUNT, 6)
    for item in items:
        google_media._existing_files([Path(p) for p in item.get("refs") or []], "reference image")
    entries = [(item, _image_request(str(item["prompt"]), [Path(p) for p in item.get("refs") or []], aspect))
               for item in items]
    key = google_media._require_key()
    jobs = [_submit_chunk(root, model, aspect, chunk, display_name, unit_usd, key) for chunk in _chunks(entries)]
    new_usd = sum(float(j.get("usd") or 0.0) for j in jobs if not j.get("reused"))
    return {"ok": True, "model": model, "jobs": jobs, "images": len(items), "usd": round(new_usd, 6),
            "unit_usd": unit_usd, "basis": f"{est.basis}; Batch API at {int(BATCH_DISCOUNT * 100)}% of that"}


# --------------------------------------------------------------------------- collect


def _state_of(resp: dict[str, Any]) -> str:
    """Job state in one spelling: the docs say JOB_STATE_*, the live API (3 Dec 2026) says BATCH_STATE_*."""
    raw = str((resp.get("metadata") or {}).get("state") or resp.get("state") or "JOB_STATE_UNSPECIFIED")
    return "JOB_STATE_" + raw[len("BATCH_STATE_"):] if raw.startswith("BATCH_STATE_") else raw


def _download_base() -> str:
    base = google_media._base_url()
    root, _sep, version = base.rpartition("/")
    return f"{root}/download/{version}" if version.startswith("v1") else base


def _responses(resp: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Inline responses (a list, or wrapped once more), else the JSONL results file."""
    body = resp.get("response") or (resp.get("metadata") or {}).get("output") or {}
    inline = body.get("inlinedResponses")
    if isinstance(inline, dict):
        inline = inline.get("inlinedResponses")
    if isinstance(inline, list):
        return [r for r in inline if isinstance(r, dict)]
    name = body.get("responsesFile")
    if not name:
        return []
    raw = google_media._call_with_retry("GET", f"{_download_base()}/{name}:download?alt=media", key, None,
                                        google_media.GET_TIMEOUT_SEC)
    lines = [line for line in raw.decode("utf-8").splitlines() if line.strip()]
    return [json.loads(line) for line in lines]


def _entry_key(entry: dict[str, Any]) -> str | None:
    meta = entry.get("metadata") or {}
    value = meta.get("key") if isinstance(meta, dict) else None
    return str(value or entry.get("key") or "") or None


def _image_bytes(entry: dict[str, Any]) -> bytes:
    import base64

    if entry.get("error"):
        detail = entry["error"].get("message") if isinstance(entry["error"], dict) else entry["error"]
        raise google_media._no_media("image", f"request failed: {detail}")
    response = entry.get("response") or {}
    for candidate in response.get("candidates") or []:
        for part in ((candidate or {}).get("content") or {}).get("parts") or []:
            blob = part.get("inlineData") or part.get("inline_data") or {}
            if blob.get("data"):
                return base64.b64decode(blob["data"])
    reason = (response.get("promptFeedback") or {}).get("blockReason") or "no picture in the reply"
    raise google_media._no_media("image", str(reason))


def _write_outputs(project_dir: Path, job: dict[str, Any], responses: list[dict[str, Any]]) -> tuple[dict[str, str], dict[str, str]]:
    from antigravity_studio.production_common import resolve_rel

    by_key = {k: r for r in responses if (k := _entry_key(r))}
    written: dict[str, str] = {}
    failed: dict[str, str] = {}
    for index, item in enumerate(job.get("items") or []):
        entry = by_key.get(str(item["key"])) or (responses[index] if not by_key and index < len(responses) else None)
        try:
            if entry is None:
                raise google_media._no_media("image", "Google sent no reply for this request")
            payload = _image_bytes(entry)
            google_media._verify_image_bytes(payload)
            path = resolve_rel(project_dir, str(item["out"]))
            google_media._write_bytes_atomic(path, payload)
            written[str(item["out"])] = sha256_file(path)
        except StudioError as exc:
            failed[str(item["key"])] = exc.failure.message if not exc.failure.detail else str(exc.failure.detail)
    return written, failed


def _give_back(project_dir: Path, job: dict[str, Any], count: int) -> list[dict[str, Any]]:
    """Release ``count`` of the job's reservations; returns the ones still held."""
    held = list(job.get("reservations") or [])
    for reservation in held[:count]:
        budget.release(project_dir, reservation)
    return held[count:]


def _close_failed(project_dir: Path, job: dict[str, Any], state: str, resp: dict[str, Any]) -> dict[str, Any]:
    error = resp.get("error") or {}
    message = (error.get("message") if isinstance(error, dict) else str(error)) or state
    held = _give_back(project_dir, job, len(job.get("reservations") or []))
    failure = StudioFailure(ErrorClass.RETRYABLE, "batch_failed", f"The batch job ended as {state}.",
                            "Run the batch again, or make these keyframes one by one.", {"kind": "run"}, None, message)
    OperationLedger(project_dir).fail(str(job["ledger_key"]), failure)
    saved = _save_job(project_dir, str(job["name"]), {"state": state, "collected": True, "reservations": held,
                                                       "written": {}, "failed": {"*": message}})
    return {"ok": False, "name": job["name"], "state": state, "done": True, "written": {}, "failed": saved["failed"],
            "message": failure.message, "action": failure.action}


def collect(project_dir: Path, name: str) -> dict[str, Any]:
    """Check one job; when it is finished, write its pictures and give back the money for any that failed."""
    root = Path(project_dir)
    job = load_jobs(root).get(name)
    if job is None:
        raise google_media._fix("unknown_batch", f"The studio has no batch job called {name}.",
                                "Run agstudio storyboard collect without a name to see open jobs.")
    if job.get("collected"):
        return {"ok": not job.get("failed"), "name": name, "state": job.get("state"), "done": True,
                "written": job.get("written") or {}, "failed": job.get("failed") or {}, "already_collected": True}
    key = google_media._require_key()
    resp = google_media._json_call("GET", f"{google_media._base_url()}/{name}", key, None, google_media.GET_TIMEOUT_SEC)
    state = _state_of(resp)
    if state in DONE_BAD or (resp.get("done") and resp.get("error")):
        return _close_failed(root, job, state, resp)
    if state != DONE_OK and not resp.get("done"):
        _save_job(root, name, {"state": state})
        return {"ok": True, "name": name, "state": state, "done": False, "written": {}, "failed": {}}
    written, failed = _write_outputs(root, job, _responses(resp, key))
    held = _give_back(root, job, len(failed))
    OperationLedger(root).complete(str(job["ledger_key"]), {"name": name, "written": written})
    _save_job(root, name, {"state": DONE_OK, "collected": True, "reservations": held,
                           "written": written, "failed": failed})
    return {"ok": not failed, "name": name, "state": DONE_OK, "done": True, "written": written, "failed": failed}


def cancel(project_dir: Path, name: str) -> dict[str, Any]:
    """Ask Google to stop a job. Collect it afterwards to release the money for what never ran."""
    root = Path(project_dir)
    job = load_jobs(root).get(name)
    if job is None:
        raise google_media._fix("unknown_batch", f"The studio has no batch job called {name}.",
                                "Run agstudio storyboard collect without a name to see open jobs.")
    if job.get("collected"):
        return {"ok": True, "name": name, "state": job.get("state"), "already_finished": True}
    key = google_media._require_key()
    google_media._json_call("POST", f"{google_media._base_url()}/{name}:cancel", key, {}, google_media.GET_TIMEOUT_SEC)
    _save_job(root, name, {"state": "cancel_requested"})
    return {"ok": True, "name": name, "state": "cancel_requested",
            "next_step": "Run agstudio storyboard collect to release the money for images that never ran."}


def open_jobs(project_dir: Path) -> list[dict[str, Any]]:
    return [job for job in load_jobs(Path(project_dir)).values() if not job.get("collected")]
