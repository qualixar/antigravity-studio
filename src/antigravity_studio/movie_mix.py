"""`agstudio movie mix`: stitch verified shots, place dialogue + SFX, duck music, master loudness.

Audio buses: native shot audio (lip-synced Flow dialogue, never muted) + external dialogue lines
form the dialogue bus; music stems are sidechain-ducked against it; SFX sit on their own bus.
Video gets a cloned-frame visual tail so the picture never ends the instant the last line does.
Intermediate audio stays 32-bit float (PCM in Matroska) so summing never clips before loudnorm.
"""

from __future__ import annotations

import contextlib
import shutil
from pathlib import Path
from typing import Any

from antigravity_studio import mix_impacts, score
from antigravity_studio.audio_mix import (
    encode_timeout,
    loudnorm_two_pass,
    mean_volume_db,
    require_ffmpeg,
    run_ffmpeg,
)
from antigravity_studio.derived import artifact_id_from_path, record_derived_receipt
from antigravity_studio.hashing import project_lock, safe_resolve_inside, sha256_file
from antigravity_studio.media import _escape_ffconcat_path, probe_media
from antigravity_studio.mix_transitions import (
    DEFAULT_OVERLAP_SEC,
    LUMA_TOLERANCE,
    brightness_offset,
    build_jl_audio,
    edge_luma,
    shot_location,
)
from antigravity_studio.movie import _load_valid, _write_captions
from antigravity_studio.movie_manifest import (
    MOVIE_MANIFEST,
    MOVIE_MASTER_REL,
    apply_edl,
    shot_timeline,
    target_lufs,
)
from antigravity_studio.originality import verify_copyright
from antigravity_studio.state import artifact_valid_on_disk, load_state


def _bus(labels: list[str], out: str, total: float) -> str:
    if len(labels) == 1:
        return f"[{labels[0]}]apad=whole_dur={total:.3f},atrim=duration={total:.3f}[{out}]"
    joined = "".join(f"[{lb}]" for lb in labels)
    return (
        f"{joined}amix=inputs={len(labels)}:duration=longest:normalize=0,"
        f"apad=whole_dur={total:.3f},atrim=duration={total:.3f}[{out}]"
    )


def _prep(idx: int, gain_db: float, label: str, delay_ms: int | None = None) -> str:
    chain = f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={gain_db:.2f}dB"
    if delay_ms:
        chain += f",adelay={delay_ms}|{delay_ms}"
    return f"{chain}[{label}]"


def _encode_shot(ffmpeg: str, src: Path, out: Path, shot: dict[str, Any], vf: str, *, keep: bool, native_gain: float) -> str:
    """Encode one normalised shot (video + native audio, or silence). Returns '' on success, else the error."""
    trim_in = float(shot.get("trim_in_sec", 0.0))
    cmd = [ffmpeg, "-y", "-v", "error"] + (["-ss", f"{trim_in:.3f}"] if trim_in else []) + ["-i", str(src)]
    if keep:
        cmd += ["-map", "0:v:0", "-map", "0:a:0", "-af", f"volume={native_gain:.2f}dB,aresample=48000"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000", "-map", "0:v:0",
                "-map", "1:a:0"]
    cmd += ["-t", f"{float(shot['duration_sec']):.3f}", "-vf", vf, "-c:v", "libx264", "-preset", "medium",
            "-crf", "18", "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2", str(out)]
    ok, err = run_ffmpeg(cmd, timeout=encode_timeout(float(shot["duration_sec"]) * 4))
    return "" if ok else err


def _normalize_shots(
    project_dir: Path, manifest: dict[str, Any], state: dict[str, Any], work: Path, ffmpeg: str,
    *, luma_match: bool = False,
) -> tuple[list[str], dict[str, str], str | None, list[dict[str, Any]]]:
    width_s, _, height_s = manifest["resolution"].partition("x")
    width, height, fps = int(width_s), int(height_s), int(manifest["fps"])
    native_gain = float(manifest["audio"].get("native_audio_gain_db", 0.0))
    concat_lines: list[str] = []
    upstream: dict[str, str] = {}
    luma_report: list[dict[str, Any]] = []
    prev: tuple[str | None, Path | None, str] = (None, None, "")
    for shot, _start in shot_timeline(manifest):
        sid = shot["id"]
        if not artifact_valid_on_disk(project_dir, state, sid, shot["output_path"]):
            return [], {}, f"Shot '{sid}' has no fresh SHA-256 receipt ({shot['output_path']}); ingest/receipt it first.", []
        src = safe_resolve_inside(project_dir, shot["output_path"])
        upstream[f"shot:{sid}"] = str(state["receipts"][sid]["sha256"])
        info = probe_media(src)
        if not info.get("ok") or not info.get("has_video"):
            return [], {}, f"Shot '{sid}' unreadable: {info.get('error')}", []
        needed = float(shot["duration_sec"]) + float(shot.get("trim_in_sec", 0.0))
        if float(info["duration_sec"]) < needed - 0.6:
            return [], {}, f"Shot '{sid}' is {info['duration_sec']}s, shorter than planned {needed}s.", []
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,fps={fps},setsar=1,format=yuv420p"
        )
        out = work / f"{sid}.mkv"
        keep = bool(shot.get("keep_native_audio", True)) and bool(info.get("has_audio"))
        err = _encode_shot(ffmpeg, src, out, shot, vf, keep=keep, native_gain=native_gain)
        if err:
            return [], {}, f"Normalising {sid} failed: {err}", []
        loc = shot_location(manifest, shot)
        if luma_match and loc and prev[0] == loc and prev[1] is not None:
            last, first = edge_luma(prev[1], "last"), edge_luma(out, "first")
            offset = brightness_offset(last, first) if last is not None and first is not None else None
            if offset is not None:
                err = _encode_shot(ffmpeg, src, out, shot, f"{vf},eq=brightness={offset}", keep=keep,
                                   native_gain=native_gain)
                if err:
                    return [], {}, f"Luma-matching {sid} failed: {err}", []
                after = edge_luma(out, "first")
                # Review LOW 24: a lighting jump too big for a gentle offset is kept and reported, not fatal
                # (luma match is an opt-in polish step; it must never block the whole film).
                unmatched = after is not None and abs(after - last) > LUMA_TOLERANCE
                luma_report.append({"between": [prev[2], sid], "delta_before": round(first - last, 4), "offset": offset,
                                    "delta_after": None if after is None else round(after - last, 4),
                                    "unmatched": unmatched})
        prev = (loc, out, sid)
        concat_lines.append(f"file '{_escape_ffconcat_path(out)}'")
    return concat_lines, upstream, None, luma_report


def _receipted_paths(state: dict[str, Any]) -> set[str]:
    """Project-relative paths that ever got a SHA-256 receipt."""
    return {Path(str(r["file_path"])).as_posix() for r in state.get("receipts", {}).values()
            if isinstance(r, dict) and r.get("file_path")}


def _loudness_findings(loud: dict[str, Any], target: float, max_tp: float) -> tuple[list[str], list[str]]:
    """Split loudness verification into hard issues and warnings (peak-bound quiet mixes only warn)."""
    issues: list[str] = []
    warnings: list[str] = []
    gap = float(loud["integrated_lufs"]) - target
    peak = float(loud["true_peak_dbtp"])
    if gap < -1.0 and peak >= max_tp - 1.5:  # quiet bed with loud peaks: the ceiling stops it getting louder
        warnings.append(
            f"Loudness is {loud['integrated_lufs']} LUFS, below the {target} LUFS target, because short loud peaks "
            "reach the true-peak ceiling. Raise the quiet parts (native_audio_gain_db) if you want it louder."
        )
    elif abs(gap) > 1.0:
        issues.append(f"Integrated loudness {loud['integrated_lufs']} LUFS outside {target} +/- 1.")
    if peak > max_tp + 0.5:
        issues.append(f"True peak {loud['true_peak_dbtp']} dBTP above {max_tp}.")
    return issues, warnings


def movie_mix(
    project_dir: Path,
    *,
    fmt: str | None = None,
    output_rel: str = MOVIE_MASTER_REL,
    edl: dict[str, Any] | None = None,
    luma_match: bool = False,
    jl_cuts: bool = False,
    jl_overlap_sec: float = DEFAULT_OVERLAP_SEC,
    duck_impacts: bool = True,
) -> dict[str, Any]:
    """Mix the movie to a verified master with dialogue, SFX, ducked music, and visual tail.

    ``edl`` applies a director's order and trims; ``luma_match`` and ``jl_cuts`` are opt-in polish (default off).
    ``duck_impacts`` (default on) also ducks and high-passes the music for impacts (see ``mix_impacts``); False
    leaves the music bus exactly as before.
    """
    project_dir = Path(project_dir).expanduser()
    manifest, check = _load_valid(project_dir)
    if manifest is None:
        return {"ok": False, "error": "Movie manifest invalid", "issues": check["issues"]}
    try:
        manifest = apply_edl(manifest, edl)
    except ValueError as exc:
        return {"ok": False, "error": f"Edit list rejected: {exc}"}
    if fmt not in (None, "long", "short"):
        return {"ok": False, "error": "format must be 'long' or 'short'"}
    try:
        ffmpeg = require_ffmpeg()
        out_path = safe_resolve_inside(project_dir, output_rel)
    except (FileNotFoundError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    timeline = shot_timeline(manifest)
    tail = float(manifest["visual_tail_sec"])
    total = round(sum(float(s["duration_sec"]) for s, _ in timeline) + tail, 3)
    lufs = target_lufs(manifest, fmt)
    max_tp = float(manifest["audio"]["max_true_peak_dbtp"])

    missing: list[str] = []
    extra_inputs: list[tuple[str, Path, float, int | None, bool]] = []  # kind, path, gain, delay, loop
    unassigned_sfx: list[str] = []
    for shot, start in timeline:
        for line in shot["dialogue_lines"]:
            if "audio_path" in line:
                path = safe_resolve_inside(project_dir, line["audio_path"])
                delay = round((start + float(line["start_sec"])) * 1000)
                if path.is_file():
                    extra_inputs.append(("dlg", path, float(line.get("gain_db", 0.0)), delay, False))
                else:
                    missing.append(line["audio_path"])
        for cue in shot["sfx_cues"]:
            if "path" not in cue:
                unassigned_sfx.append(f"{shot['id']}/{cue['id']}")
                continue
            path = safe_resolve_inside(project_dir, cue["path"])
            delay = round((start + float(cue["at_sec"])) * 1000)
            if path.is_file():
                extra_inputs.append(("sfx", path, float(cue.get("gain_db", -6.0)), delay, False))
            else:
                missing.append(cue["path"])
    recorded = _receipted_paths(load_state(project_dir))
    skipped_stems: list[str] = []
    lost_stems: list[str] = []
    for stem in manifest["audio"]["music_stems"]:
        path = safe_resolve_inside(project_dir, stem["path"])
        if path.is_file():
            extra_inputs.append(("mus", path, float(stem.get("gain_db", -6.0)), None, True))
        elif Path(stem["path"]).as_posix() in recorded:
            lost_stems.append(stem["path"])  # it existed once: lost or deleted, never silently skipped
        else:
            skipped_stems.append(stem["path"])  # a placeholder nobody has generated yet (the movie template)
    if missing or lost_stems:
        error = "Referenced audio files are missing (add them or remove the entries)."
        if lost_stems:
            error = (f"Music stem(s) {', '.join(lost_stems)} have a SHA-256 receipt but the file is gone. Restore the "
                     "file from your backup, then run the final cut again.")
        return {"ok": False, "error": error, "missing": [*missing, *lost_stems]}

    blocked = score.provenance_error(project_dir, manifest)  # 0.3.2: no placeholder or unsourced music in a final
    if blocked:
        return {"ok": False, "error": blocked, "issues": score.score_findings(project_dir, manifest)["issues"]}

    work = project_dir / "exports" / "_movie"
    with project_lock(project_dir):
        state = load_state(project_dir)
        work.mkdir(parents=True, exist_ok=True)
        concat_lines, upstream, err, luma_report = _normalize_shots(
            project_dir, manifest, state, work, ffmpeg, luma_match=luma_match)
        if err:
            return {"ok": False, "error": err}
        concat = work / "concat.txt"
        concat.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
        stitched = work / "stitched.mkv"
        ok, err_cat = run_ffmpeg(
            [ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(stitched)],
            timeout=encode_timeout(total),
        )
        if not ok:
            return {"ok": False, "error": f"Concat failed: {err_cat}"}

        jl_report: dict[str, Any] | None = None
        if jl_cuts:
            jl_audio, jl_report = build_jl_audio(project_dir, manifest, timeline, work, ffmpeg, overlap=jl_overlap_sec)
            if jl_report.get("error"):
                return {"ok": False, "error": jl_report["error"]}
            if jl_audio is not None:
                swapped = work / "stitched_jl.mkv"
                ok, err_jl = run_ffmpeg(
                    [ffmpeg, "-y", "-v", "error", "-i", str(stitched), "-i", str(jl_audio), "-map", "0:v:0", "-map",
                     "1:a:0", "-c:v", "copy", "-c:a", "pcm_f32le", str(swapped)],
                    timeout=encode_timeout(total),
                )
                if not ok:
                    return {"ok": False, "error": f"J/L audio swap failed: {err_jl}"}
                stitched = swapped

        impacts = {"windows": [], "warnings": []}
        if duck_impacts and any(kind == "mus" for kind, *_ in extra_inputs):
            sfx_bed = [(p, g, d or 0) for kind, p, g, d, _loop in extra_inputs if kind == "sfx"]
            impacts = mix_impacts.plan_impacts(ffmpeg, stitched, manifest, timeline, sfx_bed, total)
        duck_chain = mix_impacts.duck_filter(impacts["windows"])

        inputs = ["-i", str(stitched)]
        graph = [
            "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[nat]",
            f"[0:v]tpad=stop_mode=clone:stop_duration={tail:.3f},trim=duration={total:.3f},format=yuv420p[vout]",
        ]
        buses: dict[str, list[str]] = {"dlg": ["nat"], "sfx": [], "mus": []}
        for n, (kind, path, gain, delay, loop) in enumerate(extra_inputs, start=1):
            inputs += (["-stream_loop", "-1"] if loop else []) + ["-i", str(path)]
            label = f"{kind}{n}"
            graph.append(_prep(n, gain, label, delay))
            buses[kind].append(label)
            upstream[f"{kind}:{path.relative_to(project_dir.resolve()).as_posix()}"] = sha256_file(path)
        graph.append(_bus(buses["dlg"], "dlg", total))
        final = ["dlgo"]
        if buses["mus"]:
            fade_start = max(0.0, total - 3.0)
            graph.append(_bus(buses["mus"], "musraw", total))
            graph.append(f"[musraw]afade=t=out:st={fade_start:.3f}:d=3[mus]")
            graph.append("[dlg]asplit=2[dlgo][dlgsc]")
            keyed = "mus"
            if duck_chain:  # impacts: duck and high-pass the music bus only; dialogue and native voice are untouched
                graph.append(f"[mus]{duck_chain}[musd]")
                keyed = "musd"
            graph.append(f"[{keyed}][dlgsc]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450[duck]")
            final.append("duck")
        else:
            graph.append("[dlg]anull[dlgo]")
        if buses["sfx"]:
            graph.append(_bus(buses["sfx"], "sfx", total))
            final.append("sfx")
        graph.append(_bus(final, "aout", total) if len(final) > 1 else f"[{final[0]}]anull[aout]")

        premix = work / "premix.mkv"
        timeout = encode_timeout(total * 3)
        ok, err_mix = run_ffmpeg(
            [ffmpeg, "-y", "-v", "error", *inputs, "-filter_complex", ";".join(graph), "-map", "[vout]",
             "-map", "[aout]", "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
             "-pix_fmt", "yuv420p", "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2", str(premix)],
            timeout=timeout,
        )
        if not ok:
            return {"ok": False, "error": f"Movie mix failed: {err_mix}"}
        norm = loudnorm_two_pass(premix, out_path, target_lufs=lufs, max_true_peak_dbtp=max_tp, timeout=timeout)
        if not norm.get("ok"):
            return {"ok": False, "error": norm.get("error")}

        probe = probe_media(out_path)
        loud = norm["loudness"]
        issues: list[str] = []
        if abs(float(probe.get("duration_sec", 0)) - total) > 0.25:
            issues.append(f"Master is {probe.get('duration_sec')}s; expected {total}s (shots + {tail}s tail).")
        if manifest["resolution"] != f"{probe.get('width')}x{probe.get('height')}":
            issues.append(f"Master is {probe.get('width')}x{probe.get('height')}, manifest says {manifest['resolution']}.")
        silent = bool(norm.get("silent"))
        lufs_used = float(norm.get("target_lufs_used", lufs))
        warnings = [*norm.get("warnings", []), *impacts["warnings"]]
        if skipped_stems:
            warnings.append(
                f"Music stem(s) not found, so the cut has no music from them: {', '.join(skipped_stems)}. Generate "
                "them in Flow Music (see PROMPTS.md), save them there, and run the final cut again to add music.")
        if not silent:
            loud_issues, loud_warnings = _loudness_findings(loud, lufs_used, max_tp)
            issues += loud_issues
            warnings += loud_warnings
        speech_window = sum(float(s["duration_sec"]) for s, _ in timeline)
        if any(s.get("keep_native_audio", True) for s, _ in timeline) and mean_volume_db(
            out_path, duration=speech_window
        ) is None:
            issues.append("Dialogue window is silent: native shot audio must stay audible.")
        if issues:
            with contextlib.suppress(OSError):
                out_path.unlink()
            return {"ok": False, "error": "Movie master failed verification.", "issues": issues}

        captions = _write_captions(project_dir, manifest)
        upstream["manifest"] = sha256_file(project_dir / MOVIE_MANIFEST)
        metrics = {
            "format": fmt or manifest["format"],
            "duration_sec": probe.get("duration_sec"),
            "visual_tail_sec": tail,
            "resolution": manifest["resolution"],
            "fps": probe.get("fps"),
            "integrated_lufs": loud["integrated_lufs"],
            "true_peak_dbtp": loud["true_peak_dbtp"],
            "target_lufs": lufs_used,
            "silent_mix": silent,
            "dialogue_files": len(buses["dlg"]) - 1,
            "sfx_files": len(buses["sfx"]),
            "music_stems": len(buses["mus"]),
            "music_ducked": bool(buses["mus"]),
            "impacts_ducked": bool(duck_chain),
            "impact_windows": impacts["windows"],
            "music_stems_skipped": skipped_stems,
            "unassigned_sfx": unassigned_sfx,
            "luma_match": luma_report if luma_match else None,
            "jl_cuts": jl_report,
        }
        receipt = record_derived_receipt(
            project_dir,
            artifact_id=artifact_id_from_path(output_rel, "movie_master"),
            rel_file_path=output_rel,
            kind="movie_master",
            tool="antigravity-studio-ffmpeg",
            upstream_hashes=upstream,
            metrics=metrics,
        )
        shutil.rmtree(work, ignore_errors=True)
    gate7 = verify_copyright(project_dir)
    return {
        "ok": True,
        "master_path": str(out_path.resolve()),
        "captions": captions,
        "metrics": metrics,
        "warnings": warnings,
        "receipt": receipt,
        "gate7": {"passed": gate7["passed"], "summary": gate7["summary"], "issues": gate7["issues"]},
        "next_step": "Run `agstudio export-desktop` to package the master, captions, thumbnail and SEO sheet."
        if gate7["passed"]
        else "Fix Gate 7 copyright issues before exporting.",
    }


__all__ = ["movie_mix"]
