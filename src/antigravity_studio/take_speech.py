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
import itertools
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
from antigravity_studio.prompt_lint_rules import (
    is_avatar_shot,
    normalise_word,
    scripted_lines,
    spoken_tokens,
)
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


def _norm_words(words: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for word in words or []:
        w = _as_dict(word)
        out.append({"word": str(w.get("word", "")), "start": float(w["start"]), "end": float(w["end"])})
    return out


def _norm(segments: Any) -> Segments:
    return [{"start": float(s["start"]), "end": float(s["end"]), "text": str(s.get("text", "")),
             "no_speech_prob": float(s.get("no_speech_prob", 0.0)), "words": _norm_words(s.get("words"))}
            for s in segments]


def _whisper_module(path: Path) -> Segments:
    whisper = importlib.import_module("whisper")
    return _norm(whisper.load_model(WHISPER_MODEL).transcribe(str(path), fp16=False, word_timestamps=True)["segments"])


def _as_dict(segment: Any) -> dict[str, Any]:
    if isinstance(segment, dict):
        return segment
    return segment._asdict() if hasattr(segment, "_asdict") else dict(vars(segment))


def _faster_whisper_module(path: Path) -> Segments:
    model = importlib.import_module("faster_whisper").WhisperModel(WHISPER_MODEL, compute_type="int8")
    return _norm(_as_dict(s) for s in model.transcribe(str(path), word_timestamps=True)[0])


def _mlx_module(path: Path) -> Segments:
    return _norm(importlib.import_module("mlx_whisper").transcribe(str(path), word_timestamps=True)["segments"])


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
               "--fp16", "False", "--verbose", "False",
               "--word_timestamps", "True"]
        return _cli_json(cmd, Path(tmp), path.stem)


def _mlx_cli(path: Path) -> Segments:
    with tempfile.TemporaryDirectory(prefix="agstudio_mlx_") as tmp:
        cmd = ["mlx_whisper", str(path), "--output-format", "json", "--output-dir", tmp,
               "--word-timestamps", "True"]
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


# --------------------------------------------------------------------------- avatar speech (0.3.2b)
#
# Live finding (4 Dec 2026): too many words in a 15 s Flow talking-avatar clip make the native voice rush,
# stutter, double a word ("inside, inside") or cut the last sentence. The take is checked with a word-level
# recogniser against the scripted line. Without a recogniser the take is "unchecked" and a person must listen.

END_MARGIN_SEC = 0.15
MIN_SCRIPT_RECALL = 0.85
TAIL_SCRIPT_WORDS = 2
TAIL_HEARD_WORDS = 3
MAX_LISTED_WORDS = 8
AVATAR_REASON = "avatar_speech"
_LISTEN = ("Listen to the take for a stutter or doubled words, a rushed voice and a cut-off last sentence, "
           "then approve it or reshoot.")


def _same_word(a: str, b: str) -> bool:
    """Equal, or one is the start of the other (a recogniser often drops a plural s)."""
    return a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))


def _heard_words(segments: Segments) -> list[dict[str, Any]]:
    """Recognised words in order, ``{"norm", "start", "end"}``; a segment without word times shares its own."""
    heard: list[dict[str, Any]] = []
    for seg in segments:
        if not str(seg.get("text", "")).strip() or float(seg.get("no_speech_prob", 0.0)) > MAX_NO_SPEECH_PROB:
            continue
        words = seg.get("words") or [{"word": t, "start": seg["start"], "end": seg["end"]}
                                     for t in str(seg["text"]).split()]
        for w in words:
            if norm := normalise_word(str(w.get("word", ""))):
                heard.append({"norm": norm, "start": float(w["start"]), "end": float(w["end"])})
    return heard


def _recognise(video: Path) -> tuple[list[dict[str, Any]] | None, str, str]:
    """(words, engine name, error): the first engine that works; words is None when none does."""
    error = ""
    for engine in engines():
        try:
            return _heard_words(engine.run(video)), engine.name, ""
        except Exception as exc:  # noqa: BLE001 - a broken optional engine is reported, never a silent pass
            error = f"{engine.name} failed ({type(exc).__name__}: {exc})"
    return None, "none", error


def _matched_script_positions(script: list[str], heard: list[str]) -> set[int]:
    """Indexes of the scripted words found, in order, in the recognised words (longest common subsequence)."""
    rows = [[0] * (len(heard) + 1) for _ in range(len(script) + 1)]
    for i in range(len(script) - 1, -1, -1):
        for j in range(len(heard) - 1, -1, -1):
            rows[i][j] = (rows[i + 1][j + 1] + 1 if _same_word(script[i], heard[j])
                          else max(rows[i + 1][j], rows[i][j + 1]))
    found: set[int] = set()
    i = j = 0
    while i < len(script) and j < len(heard):
        if _same_word(script[i], heard[j]) and rows[i][j] == rows[i + 1][j + 1] + 1:
            found.add(i)
            i, j = i + 1, j + 1
        elif rows[i + 1][j] >= rows[i][j + 1]:
            i += 1
        else:
            j += 1
    return found


def _repeat_findings(heard: list[dict[str, Any]], script: list[str]) -> list[str]:
    deliberate = {a for a, b in itertools.pairwise(script) if a == b}
    return [f"repeated word '{a['norm']}' at {b['start']:.1f} s"
            for a, b in itertools.pairwise(heard) if a["norm"] == b["norm"] and a["norm"] not in deliberate]


def _ending_findings(heard: list[dict[str, Any]], script: list[str], duration: float) -> list[str]:
    findings: list[str] = []
    tail = [w["norm"] for w in heard[-TAIL_HEARD_WORDS:]]
    wanted = script[-TAIL_SCRIPT_WORDS:]
    if wanted and not all(any(_same_word(t, h) for h in tail) for t in wanted):
        findings.append(f"cut off: the line ends '{' '.join(wanted)}' but the clip ends on "
                        f"'{' '.join(tail) or 'silence'}'")
    if heard and duration > 0 and heard[-1]["end"] >= duration - END_MARGIN_SEC:
        findings.append(f"speech is still running at the clip end (the last word ends at {heard[-1]['end']:.2f} s "
                        f"of {duration:.2f} s)")
    return findings


def _recall_findings(heard: list[dict[str, Any]], script: list[str]) -> list[str]:
    if not script:
        return []
    found = _matched_script_positions(script, [w["norm"] for w in heard])
    if len(found) / len(script) >= MIN_SCRIPT_RECALL:
        return []
    missing = [w for i, w in enumerate(script) if i not in found][:MAX_LISTED_WORDS]
    return [(f"missing words: only {len(found)} of {len(script)} scripted words heard in order "
            f"({100 * len(found) // len(script)}%); missing: {', '.join(missing)}")]


def _avatar_result(verdict: str, findings: list[str], **extra: Any) -> dict[str, Any]:
    status = {"PASS": "pass", "FAIL": "fail"}.get(verdict, "unchecked")
    return {"avatar_speech": status, "verdict": verdict, "findings": findings,
            **({"reason": AVATAR_REASON} if verdict == "FAIL" else {}), **extra}


def _judge_heard(heard: list[dict[str, Any]], method: str, shot: dict[str, Any], duration: float) -> dict[str, Any]:
    script = spoken_tokens(" ".join(scripted_lines(shot)))
    findings = _repeat_findings(heard, script)
    counts = {"script_words": len(script), "heard_words": len(heard)}
    if script:
        findings += _ending_findings(heard, script, duration)
        findings += _recall_findings(heard, script)
    if findings:
        return _avatar_result("FAIL", findings, method=method, **counts)
    if not script:
        return _avatar_result(
            "NEEDS_HUMAN", [], method=method, **counts,
            action=f"The shot has no scripted line to compare with, so only repeats were checked. {_LISTEN}")
    return _avatar_result("PASS", [], method=method, **counts)


def audit_avatar_speech(project_dir: Path, shot: dict[str, Any], rel: str) -> dict[str, Any] | None:
    """Gate for a talking-avatar take: repeats, a cut-off ending, missing words. None for any other shot.

    Never a silent pass: with no working word recogniser (or no scripted line to compare) the result is
    ``avatar_speech: "unchecked"`` with verdict NEEDS_HUMAN and an action telling the person to listen.
    """
    if not is_avatar_shot(shot):
        return None
    info = probe_media(resolve_rel(project_dir, rel))
    if not info.get("ok"):
        return _avatar_result("NEEDS_HUMAN", [], method="none",
                              action=f"The clip could not be read ({info.get('error')}). {_LISTEN}")
    if not info.get("has_audio"):
        return _avatar_result("FAIL", ["the clip has no audio, so the avatar says nothing"], method="none")
    heard, method, error = _recognise(resolve_rel(project_dir, rel))
    if heard is None:
        return _avatar_result(
            "NEEDS_HUMAN", [], method="none", **({"engine_error": error} if error else {}),
            action=("No word-level speech recogniser worked (whisper, faster-whisper or mlx_whisper), so this take "
                    f"was not checked. {_LISTEN}"))
    return _judge_heard(heard, method, shot, float(info.get("duration_sec") or 0.0))
