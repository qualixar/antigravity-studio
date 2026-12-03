"""Built-in 9:16 Short/Reel engine: 1080x1920 @ 60 fps, split-screen, UI-safe captions, -13 LUFS.

Hard invariants (checked, not assumed):
- The avatar's native voice is mapped at unity gain and is never muted or replaced.
- The voice is never time-stretched: no atempo/asetrate; output = avatar duration + visual tail.
- Music (optional) is sidechain-ducked under the voice, then the whole mix is two-pass
  loudness-normalised to the target (default -13 LUFS, -1 dBTP ceiling).
"""

from __future__ import annotations

import contextlib
import shutil
from pathlib import Path
from typing import Any

from antigravity_studio.audio_mix import (
    encode_timeout,
    loudnorm_two_pass,
    mean_volume_db,
    require_ffmpeg,
    run_ffmpeg,
)
from antigravity_studio.captions import (
    box_inside_safe_zone,
    caption_position,
    parse_srt,
    render_caption_batch,
)
from antigravity_studio.derived import artifact_id_from_path, record_derived_receipt
from antigravity_studio.hashing import project_lock, safe_resolve_inside, sha256_file
from antigravity_studio.media import probe_media

REEL_W, REEL_H, REEL_FPS = 1080, 1920, 60
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
FORBIDDEN_VOICE_FILTERS = ("atempo", "asetrate", "rubberband", "volume=0")


def _resolve_input(project_dir: Path, rel: str | None, label: str) -> Path | None:
    if rel is None or rel == "":
        return None
    path = safe_resolve_inside(project_dir, rel)
    if not path.is_file():
        raise FileNotFoundError(f"{label} not found: {rel}")
    return path


def _fit(label_in: str, width: int, height: int, label_out: str, extra: str = "") -> str:
    chain = (
        f"[{label_in}]fps={REEL_FPS},scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},setsar=1"
    )
    return f"{chain}{extra}[{label_out}]"


def render_short_reel(
    project_dir: Path,
    *,
    avatar_rel: str,
    top_rel: str | None = None,
    captions_rel: str | None = None,
    music_rel: str | None = None,
    output_rel: str = "exports/reel_9x16.mp4",
    tail_sec: float = 3.5,
    target_lufs: float = -13.0,
    max_true_peak_dbtp: float = -1.0,
) -> dict[str, Any]:
    """Render a 1080x1920 60 fps Short/Reel; fail closed on any broken invariant."""
    project_dir = Path(project_dir).expanduser()
    try:
        avatar = _resolve_input(project_dir, avatar_rel, "Avatar video")
        top = _resolve_input(project_dir, top_rel, "Top motion-graphics media")
        srt = _resolve_input(project_dir, captions_rel, "Captions .srt")
        music = _resolve_input(project_dir, music_rel, "Music")
        out = safe_resolve_inside(project_dir, output_rel)
        ffmpeg = require_ffmpeg()
    except (ValueError, FileNotFoundError) as exc:
        return {"ok": False, "error": str(exc)}
    assert avatar is not None
    if not 0.0 <= float(tail_sec) <= 10.0:
        return {"ok": False, "error": "tail_sec must be between 0 and 10 seconds."}

    info = probe_media(avatar)
    if not info.get("ok") or not info.get("has_video"):
        return {"ok": False, "error": f"Avatar video unreadable: {info.get('error', 'no video stream')}"}
    if not info.get("has_audio"):
        return {
            "ok": False,
            "error": "Avatar has no native audio stream. The reel engine never replaces or mutes the avatar "
            "voice; download the Flow avatar clip with its synced audio and retry.",
        }
    voice_dur = float(info["duration_sec"])
    total = round(voice_dur + float(tail_sec), 3)

    cues: list[dict[str, Any]] = []
    if srt is not None:
        try:
            cues = parse_srt(srt.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            return {"ok": False, "error": f"Invalid captions: {exc}"}
        late = [c for c in cues if c["start"] >= total]
        if late:
            return {"ok": False, "error": f"{len(late)} caption cue(s) start after the reel ends ({total:.2f}s)."}

    layout = "split" if top is not None else "full"
    work = project_dir / "exports" / "_reel"
    work.mkdir(parents=True, exist_ok=True)

    with project_lock(project_dir):
        inputs: list[str] = ["-i", str(avatar)]
        idx = 1
        top_idx = music_idx = None
        if top is not None:
            loop_flag = ["-loop", "1"] if top.suffix.lower() in IMAGE_EXTENSIONS else ["-stream_loop", "-1"]
            inputs += [*loop_flag, "-i", str(top)]
            top_idx, idx = idx, idx + 1
        if music is not None:
            inputs += ["-stream_loop", "-1", "-i", str(music)]
            music_idx, idx = idx, idx + 1

        tpad = f",tpad=stop_mode=clone:stop_duration={tail_sec:.3f}" if tail_sec > 0 else ""
        graph: list[str] = []
        if layout == "split":
            half = REEL_H // 2
            graph.append(_fit("0:v", REEL_W, half, "av", tpad))
            graph.append(_fit(f"{top_idx}:v", REEL_W, half, "tv", f",trim=duration={total:.3f},setpts=PTS-STARTPTS"))
            graph.append(f"[tv][av]vstack=inputs=2,trim=duration={total:.3f}[base]")
            anchor_bottom = half - 28  # caption sits just above the seam, never over the face
        else:
            graph.append(_fit("0:v", REEL_W, REEL_H, "base", f"{tpad},trim=duration={total:.3f}"))
            anchor_bottom = 1400

        caption_boxes: list[dict[str, Any]] = []
        current = "base"
        pngs = [work / f"cap_{n:03d}.png" for n in range(len(cues))]
        batch = render_caption_batch(
            [{"text": c["text"], "out": str(png), "max_width": 860} for c, png in zip(cues, pngs)]
        )
        if not batch.get("ok"):
            return {"ok": False, "error": batch.get("error")}
        for n, (cue, png, (w, h)) in enumerate(zip(cues, pngs, batch["sizes"])):
            x, y = caption_position(int(w), int(h), anchor_bottom_y=anchor_bottom)
            inside = box_inside_safe_zone(x, y, int(w), int(h))
            caption_boxes.append(
                {"start": cue["start"], "end": cue["end"], "x": x, "y": y, "w": w, "h": h, "inside_safe_zone": inside}
            )
            inputs += ["-i", str(png)]
            nxt = f"c{n}"
            graph.append(
                f"[{current}][{idx}:v]overlay=x={x}:y={y}:enable='between(t,{cue['start']:.3f},{cue['end']:.3f})'[{nxt}]"
            )
            current, idx = nxt, idx + 1
        graph.append(f"[{current}]format=yuv420p[vout]")

        graph.append(f"[0:a]aresample=48000,aformat=channel_layouts=stereo,apad=whole_dur={total:.3f}[voice]")
        if music_idx is not None:
            graph.append(
                f"[{music_idx}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={total:.3f},"
                "volume=-4dB[mus]"
            )
            graph.append("[voice]asplit=2[vo][vsc]")
            graph.append("[mus][vsc]sidechaincompress=threshold=0.015:ratio=12:attack=10:release=400[duck]")
            graph.append("[vo][duck]amix=inputs=2:duration=first:normalize=0[aout]")
        else:
            graph.append("[voice]anull[aout]")

        filter_graph = ";".join(graph)
        voice_chain = next(part for part in graph if part.startswith("[0:a]"))
        if any(tok in voice_chain for tok in FORBIDDEN_VOICE_FILTERS):
            return {"ok": False, "error": "Internal invariant violated: voice chain would alter the avatar voice."}

        premix = work / "premix.mkv"  # float PCM: summing voice + music never clips before loudnorm
        cmd = [
            ffmpeg, "-y", "-v", "error", *inputs,
            "-filter_complex", filter_graph,
            "-map", "[vout]", "-map", "[aout]",
            "-t", f"{total:.3f}", "-r", str(REEL_FPS),
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2",
            str(premix),
        ]
        timeout = encode_timeout(total * 2)
        ok, err = run_ffmpeg(cmd, timeout=timeout)
        if not ok:
            return {"ok": False, "error": f"Reel composite failed: {err}"}

        norm = loudnorm_two_pass(
            premix, out, target_lufs=target_lufs, max_true_peak_dbtp=max_true_peak_dbtp, timeout=timeout
        )
        if not norm.get("ok"):
            return {"ok": False, "error": norm.get("error")}

        probe = probe_media(out)
        issues: list[str] = []
        if (probe.get("width"), probe.get("height")) != (REEL_W, REEL_H):
            issues.append(f"Output is {probe.get('width')}x{probe.get('height')}, expected {REEL_W}x{REEL_H}.")
        if abs(float(probe.get("fps", 0)) - REEL_FPS) > 0.5:
            issues.append(f"Output fps {probe.get('fps')} != {REEL_FPS}.")
        if abs(float(probe.get("duration_sec", 0)) - total) > 0.15:
            issues.append(f"Output duration {probe.get('duration_sec')}s != voice {voice_dur:.3f}s + tail {tail_sec}s.")
        loud = norm["loudness"]
        if norm.get("silent"):
            issues.append("The reel audio is silent: the avatar voice must stay audible.")
        else:
            lufs_used = float(norm.get("target_lufs_used", target_lufs))
            if abs(float(loud["integrated_lufs"]) - lufs_used) > 1.0:
                issues.append(f"Integrated loudness {loud['integrated_lufs']} LUFS outside {lufs_used} +/- 1.")
            if float(loud["true_peak_dbtp"]) > max_true_peak_dbtp + 0.5:
                issues.append(f"True peak {loud['true_peak_dbtp']} dBTP above ceiling {max_true_peak_dbtp}.")
        src_vol = mean_volume_db(avatar)
        out_vol = mean_volume_db(out, duration=voice_dur)
        voice_ok = src_vol is not None and out_vol is not None
        if not voice_ok:
            issues.append("Avatar voice window is silent in source or output (voice must stay audible).")
        outside = [b for b in caption_boxes if not b["inside_safe_zone"]]
        if outside:
            issues.append(f"{len(outside)} caption plate(s) fall outside the platform UI safe zone.")
        if issues:
            with contextlib.suppress(OSError):
                out.unlink()
            return {"ok": False, "error": "Reel failed verification.", "issues": issues}

        upstream = {"avatar": sha256_file(avatar)}
        for label, path in (("top", top), ("music", music), ("captions", srt)):
            if path is not None:
                upstream[label] = sha256_file(path)
        metrics = {
            "layout": layout,
            "width": REEL_W,
            "height": REEL_H,
            "fps": probe.get("fps"),
            "duration_sec": probe.get("duration_sec"),
            "voice_duration_sec": voice_dur,
            "visual_tail_sec": float(tail_sec),
            "integrated_lufs": loud["integrated_lufs"],
            "true_peak_dbtp": loud["true_peak_dbtp"],
            "music_ducked": music is not None,
            "avatar_audio_preserved": voice_ok,
            "time_stretch_applied": False,
            "caption_boxes": caption_boxes,
            "caption_layout": batch.get("layout") if cues else None,
        }
        receipt = record_derived_receipt(
            project_dir,
            artifact_id=artifact_id_from_path(output_rel, "reel_9x16"),
            rel_file_path=output_rel,
            kind="short_reel_9x16",
            tool="antigravity-studio-ffmpeg",
            upstream_hashes=upstream,
            metrics=metrics,
        )
        shutil.rmtree(work, ignore_errors=True)
    return {"ok": True, "reel_path": str(out.resolve()), "metrics": metrics, "receipt": receipt}
