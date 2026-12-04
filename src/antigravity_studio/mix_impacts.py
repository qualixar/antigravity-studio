"""Impact-aware ducking for the movie mix (0.3.2): a full-energy score must not muddy a splash, a slam or thunder.

Impact windows come from two places: the manifest's optional ``audio.impacts`` list (``{"t": seconds, "strength":
"hit"|"boom"}``, film time) and automatic detection of transients on the foley bed (the shots' native audio plus
the placed SFX cues). Detection reads a 50 ms RMS envelope from ffmpeg's ``astats`` and calls an onset wherever
the level jumps by 9 dB or more over the previous 200 ms (and is not near silence). Onsets inside a spoken line
are skipped, because a speech onset is not an impact; a manifest impact is always honoured.

For each window the music drops 5.5 dB (hit) or 7.5 dB (boom) with a 25 ms attack and a 180 ms release, and is
high-passed at 95 Hz while the window is open (and through its release) so 30 to 90 Hz sub-booms cut through.

Why one ``volume`` expression and not a sidechain: the gain curve is a plain function of time built from the
windows, so the same windows always give the same samples (no detector state, no dependence on a key track's
level), and the depth, attack and release are the numbers above exactly. Windows are merged until the gap
between them is longer than the release, so at most one window shapes the gain at any instant and the terms
simply add in dB. Only the music bus is touched: dialogue and native voice are never ducked or time-stretched.
"""

from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Any

from antigravity_studio.audio_mix import encode_timeout
from antigravity_studio.movie_manifest import estimate_line_end

SILENCE_DB = -90.0
ENVELOPE_SEC = 0.05  # one RMS value per 50 ms
LOOKBACK_FRAMES = 4  # the previous 200 ms
ONSET_JUMP_DB = 9.0
BOOM_JUMP_DB = 15.0
ONSET_FLOOR_DB = -38.0  # a jump that ends below this is room noise, not an impact
REFRACTORY_SEC = 0.3
DUCK_DB = {"hit": 5.5, "boom": 7.5}
HOLD_SEC = {"hit": 0.30, "boom": 0.80}  # how long the duck is held before the release begins
ATTACK_SEC = 0.025
RELEASE_SEC = 0.18
HIGHPASS_HZ = 95
GAIN_FRAME_SAMPLES = 240  # 5 ms at 48 kHz, so a 25 ms attack is shaped in five steps
SPEECH_GUARD_SEC = 0.1
DETECT_RATE = 16000
SOURCES = ("manifest", "detected")
_LEVEL_RE = re.compile(r"lavfi\.astats\.Overall\.RMS_level=(\S+)")
_TIME_RE = re.compile(r"pts_time:([0-9.]+)")


def parse_astats_levels(text: str) -> list[tuple[float, float]]:
    """[(seconds, RMS dB)] from ``ametadata=print`` output; -inf and nan become ``SILENCE_DB``."""
    levels: list[tuple[float, float]] = []
    when = 0.0
    for line in text.splitlines():
        stamp = _TIME_RE.search(line)
        if stamp:
            when = float(stamp.group(1))
            continue
        found = _LEVEL_RE.search(line)
        if found:
            try:
                value = float(found.group(1))
            except ValueError:
                value = SILENCE_DB
            levels.append((when, SILENCE_DB if math.isnan(value) else max(SILENCE_DB, value)))
    return levels


def detect_onsets(levels: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """Transients: a level at least 9 dB above the mean of the previous 200 ms and above the noise floor."""
    onsets: list[dict[str, Any]] = []
    last = -1e9
    for i in range(1, len(levels)):
        when, level = levels[i]
        before = [lv for _, lv in levels[max(0, i - LOOKBACK_FRAMES):i]]
        jump = level - sum(before) / len(before)
        if jump >= ONSET_JUMP_DB - 1e-9 and level >= ONSET_FLOOR_DB and when - last >= REFRACTORY_SEC:
            onsets.append({"t": round(when, 3), "jump_db": round(jump, 2), "level_db": round(level, 2),
                           "strength": "boom" if jump >= BOOM_JUMP_DB else "hit"})
            last = when
    return onsets


def _bed_graph(sfx: list[tuple[Path, float, int]], total: float) -> tuple[list[str], str]:
    prep = f"aresample={DETECT_RATE},aformat=sample_fmts=fltp:channel_layouts=mono"
    parts = [f"[0:a]{prep}[b0]"]
    for n, (_path, gain, delay_ms) in enumerate(sfx, start=1):
        parts.append(f"[{n}:a]{prep},volume={gain:.2f}dB,adelay={max(0, int(delay_ms))}[b{n}]")
    labels = "".join(f"[b{n}]" for n in range(len(sfx) + 1))
    mix = f"{labels}amix=inputs={len(sfx) + 1}:duration=longest:normalize=0" if sfx else f"{labels}anull"
    window = int(DETECT_RATE * ENVELOPE_SEC)
    parts.append(f"{mix},atrim=duration={total:.3f},asetnsamples=n={window}:p=0,astats=metadata=1:reset=1,"
                 "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-[o]")
    return parts, "[o]"


def detect_transients(
    ffmpeg: str, bed: Path, sfx: list[tuple[Path, float, int]], *, total: float,
    speech_spans: list[tuple[float, float]],
) -> dict[str, Any]:
    """Onsets on the foley bed (``bed``'s audio plus ``sfx`` as (path, gain dB, delay ms)), minus those in speech.

    Returns {"ok": True, "onsets": [...], "skipped_in_speech": n} or {"ok": False, "error": text}."""
    graph, out = _bed_graph(sfx, total)
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(bed)]
    for path, _gain, _delay in sfx:
        cmd += ["-i", str(path)]
    cmd += ["-filter_complex", ";".join(graph), "-map", out, "-f", "null", "-"]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                              timeout=encode_timeout(total * 2))
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"ok": False, "error": f"transient detection could not run: {exc}"}
    if done.returncode != 0:
        return {"ok": False, "error": (done.stderr or "ffmpeg failed").strip()[-300:]}
    found = detect_onsets(parse_astats_levels(done.stdout))
    kept = [o for o in found if not any(s - SPEECH_GUARD_SEC <= o["t"] <= e for s, e in speech_spans)]
    return {"ok": True, "onsets": kept, "skipped_in_speech": len(found) - len(kept)}


def speech_spans(timeline: list[tuple[dict[str, Any], float]]) -> list[tuple[float, float]]:
    """Film-time spans of spoken lines carried by the shots' own audio (lines with an audio_path are not in the bed)."""
    spans: list[tuple[float, float]] = []
    for shot, start in timeline:
        for line in shot.get("dialogue_lines", []):
            if "audio_path" not in line:
                end = estimate_line_end(line, float(shot["duration_sec"]))
                spans.append((start + float(line["start_sec"]), start + end))
    return spans


def build_windows(manual: list[dict[str, Any]], detected: list[dict[str, Any]], *, total: float) -> list[dict[str, Any]]:
    """Sorted, merged windows: {start_sec, end_sec, strength, duck_db, sources}. Times outside the film are dropped."""
    raw = [(float(i["t"]), str(i.get("strength") or "hit"), "manifest") for i in manual]
    raw += [(float(i["t"]), str(i.get("strength") or "hit"), "detected") for i in detected]
    merged: list[dict[str, Any]] = []
    for t, strength, source in sorted(x for x in raw if 0.0 <= x[0] < total):
        win = {"start_sec": t, "end_sec": min(total, t + HOLD_SEC[strength]), "strength": strength, "sources": {source}}
        if merged and win["start_sec"] <= merged[-1]["end_sec"] + RELEASE_SEC:
            prev = merged[-1]
            prev["end_sec"] = max(prev["end_sec"], win["end_sec"])
            prev["strength"] = "boom" if "boom" in (prev["strength"], strength) else "hit"
            prev["sources"] |= win["sources"]
        else:
            merged.append(win)
    return [{"start_sec": round(w["start_sec"], 3), "end_sec": round(w["end_sec"], 3), "strength": w["strength"],
             "duck_db": DUCK_DB[w["strength"]], "sources": [s for s in SOURCES if s in w["sources"]]} for w in merged]


def duck_filter(windows: list[dict[str, Any]]) -> str | None:
    """One linear filter chain (no pad labels) for the music bus, or None when there is nothing to duck."""
    if not windows:
        return None
    terms = []
    for w in windows:
        a, b = float(w["start_sec"]), float(w["end_sec"])
        terms.append(f"{float(w['duck_db']):g}*clip((t-{a:.3f})/{ATTACK_SEC:g},0,1)*clip(1-(t-{b:.3f})/{RELEASE_SEC:g},0,1)")
    gain = "pow(10,-(" + "+".join(terms) + ")/20)"
    active = "+".join(f"between(t,{float(w['start_sec']):.3f},{float(w['end_sec']) + RELEASE_SEC:.3f})" for w in windows)
    return (f"asetnsamples=n={GAIN_FRAME_SAMPLES}:p=0,highpass=f={HIGHPASS_HZ}:enable='{active}',"
            f"volume='{gain}':eval=frame")


def plan_impacts(
    ffmpeg: str, bed: Path, manifest: dict[str, Any], timeline: list[tuple[dict[str, Any], float]],
    sfx: list[tuple[Path, float, int]], total: float,
) -> dict[str, Any]:
    """The windows for this mix and any warnings: {"windows": [...], "warnings": [...]}."""
    manual = list((manifest.get("audio") or {}).get("impacts") or [])
    warnings: list[str] = []
    found = detect_transients(ffmpeg, bed, sfx, total=total, speech_spans=speech_spans(timeline))
    if not found["ok"]:
        warnings.append(f"Impact detection was skipped ({found['error']}); only the impacts listed in the manifest "
                        "duck the music.")
    outside = [i for i in manual if not 0.0 <= float(i["t"]) < total]
    if outside:
        warnings.append(f"{len(outside)} manifest impact(s) fall outside the {total}s film and were ignored.")
    detected = found.get("onsets", []) if found["ok"] else []
    return {"windows": build_windows(manual, detected, total=total), "warnings": warnings}
