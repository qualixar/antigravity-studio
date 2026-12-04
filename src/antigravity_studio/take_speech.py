"""Speech audit for a registered take (0.3.1 field failure: Flow's native audio invents chatter on silent prompts).

For a shot whose ``speech_mode`` is ``none`` or not set, the take's audio is checked for speech. A speech
recogniser is used when one is installed (``whisper``, then ``faster-whisper``, then ``mlx_whisper``; each is an
optional extra, never a requirement). Without one, an ffmpeg voice-band energy check runs and the result is
labelled ``method: "heuristic"``: it flags any steady sound in the 300-3400 Hz band, so it can over-flag
foley. When speech is found, a muted copy ``<take>_nospeech.mp4`` is written next to the take (video copied,
audio removed) and recorded as the version the cut uses; the original is never touched.

``AGSTUDIO_SPEECH_ENGINE=heuristic`` forces the ffmpeg check; ``whisper``, ``faster-whisper`` or
``mlx_whisper`` forces that one engine.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import sha256_file
from antigravity_studio.media import probe_media
from antigravity_studio.production_common import resolve_rel
from antigravity_studio.toolpaths import ffmpeg_exe

ENGINE_ENV = "AGSTUDIO_SPEECH_ENGINE"
VOICE_BAND = "highpass=f=300,lowpass=f=3400"
SPEECH_FLOOR_DB = -32.0  # voice-band level above this counts as sound
MIN_SILENCE_SEC = 0.3
MIN_SPEECH_SEC = 0.4
MAX_NO_SPEECH_PROB = 0.6
WHISPER_MODEL = "base"
ENGINE_TIMEOUT_SEC = 600
FFMPEG_TIMEOUT_SEC = 180
MUTED_SUFFIX = "_nospeech"
Segments = list[dict[str, Any]]


@dataclass(frozen=True)
class Engine:
    name: str
    kind: str  # "module" or "cli"
    run: Callable[[Path], Segments]


def _module_present(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _norm(segments: Any) -> Segments:
    return [{"start": float(s["start"]), "end": float(s["end"]), "text": str(s.get("text", "")),
             "no_speech_prob": float(s.get("no_speech_prob", 0.0))} for s in segments]


def _whisper_module(path: Path) -> Segments:
    whisper = importlib.import_module("whisper")
    return _norm(whisper.load_model(WHISPER_MODEL).transcribe(str(path), fp16=False)["segments"])


def _as_dict(segment: Any) -> dict[str, Any]:
    if isinstance(segment, dict):
        return segment
    return segment._asdict() if hasattr(segment, "_asdict") else dict(vars(segment))


def _faster_whisper_module(path: Path) -> Segments:
    model = importlib.import_module("faster_whisper").WhisperModel(WHISPER_MODEL, compute_type="int8")
    return _norm(_as_dict(s) for s in model.transcribe(str(path))[0])


def _mlx_module(path: Path) -> Segments:
    return _norm(importlib.import_module("mlx_whisper").transcribe(str(path))["segments"])


def _cli_json(cmd: list[str], out_dir: Path, stem: str) -> Segments:
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                         timeout=ENGINE_TIMEOUT_SEC)
    produced = out_dir / f"{stem}.json"
    if res.returncode != 0 or not produced.is_file():
        raise RuntimeError(f"{cmd[0]} exited {res.returncode}: {res.stderr.strip()[-160:]}")
    return _norm(json.loads(produced.read_text(encoding="utf-8")).get("segments", []))


def _whisper_cli(path: Path) -> Segments:
    with tempfile.TemporaryDirectory(prefix="agstudio_whisper_") as tmp:
        cmd = ["whisper", str(path), "--model", WHISPER_MODEL, "--output_format", "json", "--output_dir", tmp,
               "--fp16", "False", "--verbose", "False"]
        return _cli_json(cmd, Path(tmp), path.stem)


def _mlx_cli(path: Path) -> Segments:
    with tempfile.TemporaryDirectory(prefix="agstudio_mlx_") as tmp:
        cmd = ["mlx_whisper", str(path), "--output-format", "json", "--output-dir", tmp]
        return _cli_json(cmd, Path(tmp), path.stem)


def engines() -> list[Engine]:
    """Installed recognisers in the order they are tried: whisper, faster-whisper, mlx_whisper."""
    wanted = os.environ.get(ENGINE_ENV, "auto").strip().lower()
    if wanted == "heuristic":
        return []
    found: list[Engine] = []
    for name, module, cli, module_run, cli_run in (
        ("whisper", "whisper", "whisper", _whisper_module, _whisper_cli),
        ("faster-whisper", "faster_whisper", None, _faster_whisper_module, None),
        ("mlx_whisper", "mlx_whisper", "mlx_whisper", _mlx_module, _mlx_cli),
    ):
        if _module_present(module):
            found.append(Engine(name, "module", module_run))
        elif cli and cli_run and shutil.which(cli):
            found.append(Engine(name, "cli", cli_run))
    return [e for e in found if wanted in ("auto", "", e.name)]


# --------------------------------------------------------------------------- heuristic


def _silences(stderr: str) -> list[tuple[float, float | None]]:
    out: list[tuple[float, float | None]] = []
    for line in stderr.splitlines():
        if (m := re.search(r"silence_start:\s*(-?\d+(?:\.\d+)?)", line)):
            out.append((max(0.0, float(m.group(1))), None))
        elif (m := re.search(r"silence_end:\s*(-?\d+(?:\.\d+)?)", line)) and out and out[-1][1] is None:
            out[-1] = (out[-1][0], float(m.group(1)))
    return out


def _voice_segments(silences: list[tuple[float, float | None]], duration: float) -> Segments:
    """The gaps between silences, longer than the minimum, as {start, end}."""
    segments: Segments = []
    cursor = 0.0
    for start, end in silences:
        if start - cursor >= MIN_SPEECH_SEC:
            segments.append({"start": round(cursor, 2), "end": round(start, 2)})
        cursor = duration if end is None else end
    if duration - cursor >= MIN_SPEECH_SEC:
        segments.append({"start": round(cursor, 2), "end": round(duration, 2)})
    return segments


def _heuristic(video: Path, duration: float) -> Segments:
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg not found")
    af = f"{VOICE_BAND},silencedetect=noise={SPEECH_FLOOR_DB:.0f}dB:d={MIN_SILENCE_SEC}"
    res = subprocess.run([exe, "-hide_banner", "-nostats", "-i", str(video), "-vn", "-af", af, "-f", "null", "-"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                         timeout=FFMPEG_TIMEOUT_SEC)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg could not read the audio: {res.stderr.strip()[-160:]}")
    return _voice_segments(_silences(res.stderr), duration)


# --------------------------------------------------------------------------- audit


def _transcribe(video: Path, duration: float) -> dict[str, Any]:
    """{"method", "segments", maybe "engine_error"}: a recogniser if one works, else the heuristic."""
    error = ""
    for engine in engines():
        try:
            kept = [s for s in engine.run(video) if str(s.get("text", "")).strip()
                    and float(s.get("no_speech_prob", 0.0)) <= MAX_NO_SPEECH_PROB]
        except Exception as exc:  # noqa: BLE001 - a broken optional engine must fall back, and say so
            error = f"{engine.name} failed ({type(exc).__name__}: {exc})"
            continue
        segments = [{"start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2),
                     "text": str(s["text"]).strip()} for s in kept]
        return {"method": engine.name, "segments": segments}
    return {"method": "heuristic", "segments": _heuristic(video, duration), **({"engine_error": error} if error else {})}


def _mute(src: Path, dest: Path) -> None:
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg not found")
    tmp = dest.with_name(f".{dest.name}.part.mp4")
    res = subprocess.run([exe, "-y", "-v", "error", "-i", str(src), "-c:v", "copy", "-an", "-movflags", "+faststart",
                          str(tmp)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                         check=False, timeout=FFMPEG_TIMEOUT_SEC)
    if res.returncode != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg could not write the muted copy: {res.stderr.strip()[-160:]}")
    os.replace(tmp, dest)


def audit_take(project_dir: Path, shot: dict[str, Any], rel: str) -> dict[str, Any]:
    """Audit the take at project-relative ``rel``. Never raises; a failed audit says so instead of passing."""
    if shot.get("speech_mode") == "dialogue":
        return {"audited": False, "speech_detected": False, "reason": "speech_mode is dialogue"}
    video = resolve_rel(project_dir, rel)
    info = probe_media(video)
    if not info.get("ok") or not info.get("has_audio"):
        return {"audited": True, "speech_detected": False, "method": "none", "segments": [],
                "reason": "the clip has no audio" if info.get("ok") else f"the clip could not be read: {info.get('error')}"}
    try:
        found = _transcribe(video, float(info.get("duration_sec") or 0.0))
    except Exception as exc:  # noqa: BLE001 - an audit that cannot run is reported, never a silent pass
        return {"audited": False, "speech_detected": False, "method": "none",
                "reason": f"the speech audit could not run: {exc}"}
    audit: dict[str, Any] = {"audited": True, "speech_detected": bool(found["segments"]), **found}
    if not audit["speech_detected"]:
        return audit
    cut_rel = Path(rel).with_name(f"{Path(rel).stem}{MUTED_SUFFIX}.mp4").as_posix()
    muted = resolve_rel(project_dir, cut_rel)
    try:
        _mute(video, muted)
    except RuntimeError as exc:
        return {**audit, "muted_error": str(exc)}
    if audit.get("method") == "heuristic":
        # The voice-band check also hears grunts, impacts and wind: keep the native foley until a person listens.
        return {**audit, "needs_listen": True, "muted_copy": cut_rel, "muted_sha256": sha256_file(muted),
                "action": (f"Possible speech (heuristic check). Listen to the take; if someone talks, use the muted "
                           f"copy {cut_rel}. Install whisper for an automatic decision.")}
    return {**audit, "cut_path": cut_rel, "cut_sha256": sha256_file(muted)}
