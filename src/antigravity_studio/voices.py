"""E7: one voice per character, spoken with Gemini text-to-speech (Lane K; TTS has a free tier).

Request and response shapes follow Google's speech-generation guide (checked 3 Dec 2026): a POST to
``/v1beta/interactions`` with an ``audio`` response format and a ``speech_config`` voice, returning
base64 audio in a ``model_output`` step. Audio is requested as raw 16-bit PCM at 24 kHz and wrapped in a
WAV container here. The audio is never time-stretched. The API key travels only in the
``x-goog-api-key`` header. Like ``google_media`` it sends the ``Api-Revision`` header, honours
``AGSTUDIO_GOOGLE_BASE_URL``, writes the WAV atomically and records a ``dialogue`` receipt.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import io
import json
import os
import re
import tempfile
import urllib.request
import wave
from pathlib import Path
from typing import Any

from antigravity_studio import keystore, lanes
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.google_catalog import DEFAULT_BASE_URL, REQUEST_TIMEOUT_SEC, _check_base_url
from antigravity_studio.google_media import API_REVISION, ENV_BASE_URL
from antigravity_studio.hashing import (
    ARTIFACT_ID_RE,
    read_json,
    safe_resolve_inside,
    sha256_file,
    write_json_atomic,
)
from antigravity_studio.project_view import fix_input, project_path
from antigravity_studio.retry import DEFAULT_POLICY, run_with_retry
from antigravity_studio.state import record_receipt
from antigravity_studio.tool_registry import studio_tool

TTS_MODEL = "gemini-3.8-flash-tts"
DEFAULT_VOICE = "Kore"
SAMPLE_RATE = 24000
LANGS = ("en", "hi")
MAX_TEXT_CHARS = 2000
VOICES_FILE = "voices.json"
BASE_URL = DEFAULT_BASE_URL  # tests point this at a local fake server
POLICY = DEFAULT_POLICY
FREE_TIER_NOTICE = lanes.FREE_TIER_NOTICE
_VOICE_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def _check_voice(name: str) -> str:
    if not isinstance(name, str) or not _VOICE_RE.match(name):
        raise fix_input("bad_voice_name", f"'{name}' is not a valid voice name.",
                        "Use a prebuilt voice name such as Kore, Puck or Charon.")
    return name


def _check_character(character: str) -> str:
    if not isinstance(character, str) or not ARTIFACT_ID_RE.match(character):
        raise fix_input("bad_character_id", f"'{character}' is not a valid character id.",
                        "Use lowercase letters, numbers, - and _ (for example: rudra).")
    return character


def _load_map(root: Path) -> dict[str, dict[str, str]]:
    path = root / VOICES_FILE
    if not path.is_file():
        return {}
    try:
        data = read_json(path)
        characters = data["characters"]
        if not isinstance(characters, dict):
            raise TypeError("characters")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise fix_input("bad_voices_file", f"{VOICES_FILE} could not be read.",
                        f"Fix or delete {VOICES_FILE}, then run the step again.") from exc
    return {str(k): dict(v) for k, v in characters.items() if isinstance(v, dict)}


def _save_map(root: Path, voices: dict[str, dict[str, str]]) -> None:
    write_json_atomic(root / VOICES_FILE, {"characters": voices})


# --------------------------------------------------------------------------- the API call


def _request_body(text: str, voice: str, model: str) -> dict[str, Any]:
    return {
        "model": model,
        "input": [{"type": "user_input", "content": [{"type": "text", "text": text}]}],
        "response_format": {"type": "audio", "mime_type": "audio/l16", "sample_rate": SAMPLE_RATE},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }


def _bad_audio(detail: str) -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.INTERNAL, "bad_tts_response", "Google sent back speech the studio could not read.",
        "Try again in a moment; if it keeps happening, report it.", {"kind": "report_bug"}, None, detail))


def _audio_from(payload: Any) -> bytes:
    """Dig the base64 audio out of the response: Interactions ``steps`` first, then ``candidates``."""
    chunks: list[str] = []
    if isinstance(payload, dict):
        for step in payload.get("steps") or []:
            if isinstance(step, dict) and step.get("type") == "model_output":
                chunks += [c["data"] for c in step.get("content") or []
                           if isinstance(c, dict) and c.get("type") == "audio" and c.get("data")]
        for cand in payload.get("candidates") or []:
            parts = (cand.get("content") or {}).get("parts") or [] if isinstance(cand, dict) else []
            chunks += [p["inlineData"]["data"] for p in parts
                       if isinstance(p, dict) and isinstance(p.get("inlineData"), dict)
                       and p["inlineData"].get("data")]
    if not chunks:
        raise _bad_audio("no audio block in the response")
    try:
        return base64.b64decode(chunks[-1], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise _bad_audio("audio was not valid base64") from exc


def _post(key: str, body: dict[str, Any], base_url: str) -> Any:
    url = f"{base_url.rstrip('/')}/interactions"
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"x-goog-api-key": key, "Api-Revision": API_REVISION, "Content-Type": "application/json",
                 "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SEC) as response:
        raw = response.read()
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise _bad_audio(f"not JSON: {type(exc).__name__}") from exc


def synthesize(key: str, text: str, voice: str, *, model: str = TTS_MODEL) -> bytes:
    """Return WAV bytes for ``text`` spoken by ``voice``. Retries 429/5xx; other failures raise at once."""
    base_url = os.environ.get(ENV_BASE_URL) or BASE_URL
    _check_base_url(base_url)
    payload = run_with_retry(lambda: _post(key, _request_body(text, voice, model), base_url), policy=POLICY)
    audio = _audio_from(payload)
    return audio if audio[:4] == b"RIFF" else _wrap_pcm(audio)


def _write_wav_atomic(dest: Path, wav: bytes) -> None:
    """Temp file in the same folder, fsync, then replace: an interrupted write never leaves a partial WAV."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".voice.", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(wav)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, dest)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _receipt(root: Path, dest: Path, aid: str, voice: str) -> None:
    result = record_receipt(root, artifact_id=aid, stage="dialogue", tool="gemini-tts", model=TTS_MODEL,
                            rel_file_path=dest.relative_to(root.resolve()).as_posix(), notes=f"voice {voice}")
    if not result.get("ok"):
        raise fix_input("receipt_failed", "The voice file was written but its SHA-256 receipt could not be recorded.",
                        "Run the line again.")


def _wrap_pcm(pcm: bytes) -> bytes:
    if len(pcm) % 2:
        pcm = pcm[:-1]
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(pcm)
    return buffer.getvalue()


# --------------------------------------------------------------------------- tools


@studio_tool("studio_voice_map", ("voice", "map"))
def studio_voice_map(*, project_dir: str, character: str, voice_name: str) -> dict[str, Any]:
    """Choose which Gemini voice speaks for a character; stored in the project's voices.json."""
    root = project_path(project_dir)
    _check_character(character)
    _check_voice(voice_name)
    voices = {**_load_map(root), character: {"voice_name": voice_name}}
    _save_map(root, voices)
    return {"ok": True, "character": character, "voice_name": voice_name, "path": str(root / VOICES_FILE)}


@studio_tool("studio_voice_line", ("voice", "line"))
def studio_voice_line(
    *, project_dir: str, character: str, text: str, lang: str = "en",
    voice_name: str | None = None, out: str | None = None,
) -> dict[str, Any]:
    """Speak one line for a character with Gemini TTS and write a WAV file (never time-stretched)."""
    root = project_path(project_dir)
    _check_character(character)
    if lang not in LANGS:
        raise fix_input("bad_language", f"Language '{lang}' is not supported here.", "Use en or hi.")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS:
        raise fix_input("bad_text", f"The line must be 1 to {MAX_TEXT_CHARS} characters.",
                        "Shorten or split the line and try again.")
    voices = _load_map(root)
    voice = _check_voice(voice_name or voices.get(character, {}).get("voice_name") or DEFAULT_VOICE)
    key = keystore.require_key()
    digest = hashlib.sha256(f"{character}|{lang}|{voice}|{text}".encode()).hexdigest()[:8]
    dest = safe_resolve_inside(root, out or f"audio/voice/{character}_{lang}_{digest}.wav")
    wav = synthesize(key.value, text, voice)
    _write_wav_atomic(dest, wav)
    from antigravity_studio.vault import make_artifact_id

    aid = make_artifact_id("voice", character, lang, digest)  # lowercase, at most 64 characters
    _receipt(root, dest, aid, voice)
    return {"ok": True, "path": str(dest), "sha256": sha256_file(dest), "receipt": aid, "character": character,
            "lang": lang, "voice_name": voice, "model": TTS_MODEL, "sample_rate": SAMPLE_RATE,
            "notice": FREE_TIER_NOTICE}
