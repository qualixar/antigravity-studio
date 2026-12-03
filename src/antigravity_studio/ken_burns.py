"""Ken Burns motion (M2): FFmpeg zoompan/crop moves over an approved keyframe, at 24, 30 or 60 fps.

The still is scaled to twice the output size first so the slow moves stay smooth (zoompan rounds
its crop window to whole pixels). Every rendered clip gets a SHA-256 receipt under the beat's id.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio import progress, vault
from antigravity_studio.audio_mix import encode_timeout, require_ffmpeg, run_ffmpeg
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import project_lock, safe_resolve_inside
from antigravity_studio.media import probe_media
from antigravity_studio.provenance import load_state
from antigravity_studio.tool_registry import studio_tool

FPS_CHOICES = (24, 30, 60)
SUPERSAMPLE = 2
PUSH = 0.15  # total zoom travel for push/pull/pan moves
DRIFT = 0.012  # drift amplitude as a fraction of the frame


def _fix(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def zoompan_expressions(preset: str, frames: int, fps: int) -> tuple[str, str, str]:
    """(zoom, x, y) FFmpeg expressions for a preset; ``on`` is the output frame number."""
    n = max(1, frames - 1)
    centre_x, centre_y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if preset == "slow_push_in":
        return f"1+{PUSH}*on/{n}", centre_x, centre_y
    if preset == "slow_pull_out":
        return f"1+{PUSH}-{PUSH}*on/{n}", centre_x, centre_y
    if preset == "pan_left":
        return f"1+{PUSH}", f"(iw-iw/zoom)*(1-on/{n})", centre_y
    if preset == "pan_right":
        return f"1+{PUSH}", f"(iw-iw/zoom)*on/{n}", centre_y
    if preset == "static_drift":
        return (
            "1.06",
            f"{centre_x}+iw*{DRIFT}*sin(on/{fps}*0.8)",
            f"{centre_y}+ih*{DRIFT}*cos(on/{fps}*0.6)",
        )
    raise _fix("bad_motion", f"Unknown motion preset '{preset}'.",
               "Use slow_push_in, slow_pull_out, pan_left, pan_right or static_drift.")


def render_clip(still: Path, out: Path, *, preset: str, width: int, height: int, fps: int, duration: float) -> None:
    """Render one Ken Burns clip. Raises StudioError(FIX_INPUT) with the FFmpeg reason on failure."""
    frames = max(2, round(duration * fps))
    zoom, x, y = zoompan_expressions(preset, frames, fps)
    big_w, big_h = width * SUPERSAMPLE, height * SUPERSAMPLE
    vf = (
        f"scale={big_w}:{big_h}:force_original_aspect_ratio=increase,crop={big_w}:{big_h},setsar=1,"
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:s={width}x{height}:fps={fps},format=yuv420p"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [require_ffmpeg(), "-y", "-v", "error", "-i", str(still), "-vf", vf, "-frames:v", str(frames),
           "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-an", str(out)]
    ok, err = run_ffmpeg(cmd, timeout=encode_timeout(duration * 4))
    if not ok:
        raise _fix("ken_burns_failed", f"FFmpeg could not render the clip: {err[-200:]}", "Check the keyframe image is valid.")


def _render_beat(project_dir: Path, beat: dict[str, Any], manifest: dict[str, Any], fps: int) -> dict[str, Any]:
    width_s, _, height_s = manifest["resolution"].partition("x")
    still = safe_resolve_inside(project_dir, beat["keyframe"]["start"])
    out_rel = beat["output_path"]
    out = safe_resolve_inside(project_dir, out_rel)
    duration = float(beat.get("duration_sec", 4.0))
    render_clip(still, out, preset=beat["motion"], width=int(width_s), height=int(height_s), fps=fps, duration=duration)
    info = probe_media(out)
    if not info.get("ok") or abs(float(info.get("duration_sec", 0)) - duration) > 0.25:
        raise _fix("ken_burns_bad_output", f"{beat['id']}: rendered clip is {info.get('duration_sec')}s, expected {duration}s.",
                   "Run the render again.")
    vault.reset_retry_budget(project_dir, beat["id"])  # a deterministic re-render is not a failed generation
    receipt = vault.register_image(project_dir, out_rel, artifact_id=beat["id"], stage="shot", tool="ffmpeg-ken-burns",
                                   model=beat["motion"], notes=f"{fps} fps from {beat['keyframe']['start']}")
    return {"id": beat["id"], "path": out_rel, "motion": beat["motion"], "fps": fps, "sha256": receipt["sha256"],
            "duration_sec": info["duration_sec"]}


def _skip_reason(project_dir: Path, beat: dict[str, Any], state: dict[str, Any]) -> str:
    kf = beat["keyframe"]
    if beat["hero"]:
        return "hero beat: route to an image-to-video shot"
    if kf.get("status") != "approved":
        return "keyframe is not approved"
    ok, why = vault.image_verified(project_dir, state, kf.get("start"))
    return "" if ok else f"keyframe {why}"


def _render_all(project_dir: Path, beats: list[dict[str, Any]], manifest: dict[str, Any], fps: int,
                only_beat: str | None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    state = load_state(project_dir)
    rendered: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    try:
        for index, beat in enumerate(beats):
            progress.emit(project_dir, "ken_burns", 100.0 * index / len(beats),
                          f"beat {beat['id']} ({index + 1} of {len(beats)})")
            reason = _skip_reason(project_dir, beat, state)
            if reason and only_beat is not None and not beat["hero"]:
                raise _fix("keyframe_not_ready", f"{beat['id']}: {reason}.", "Approve a verified keyframe first.")
            if reason:
                skipped.append({"id": beat["id"], "reason": reason})
            else:
                rendered.append(_render_beat(project_dir, beat, manifest, fps))
    finally:
        progress.emit(project_dir, "ken_burns", 100.0, f"{len(rendered)} clips rendered", done=True)
    return rendered, skipped


def render_ken_burns(project_dir: Path, beat_id: str | None = None, fps: int = 30) -> dict[str, Any]:
    project_dir = Path(project_dir).expanduser()
    if fps not in FPS_CHOICES:
        raise _fix("bad_fps", f"fps must be one of {FPS_CHOICES}, got {fps}.", "Choose 24, 30 or 60.")
    with project_lock(project_dir):
        manifest = vault.load_manifest(project_dir)
        beats = sorted(manifest.get("beats", []), key=lambda b: int(b["order"]))
        if manifest.get("kind") == "movie" and not beats:
            return {
                "ok": True,
                "rendered": [],
                "skipped": [],
                "fps": fps,
                "next_step": ("Ken Burns renders faceless projects (beats); this is a movie project. "
                              "Animate shots with `agstudio flow generate` or `agstudio shot generate`."),
            }
        if beat_id is not None:
            beats = [b for b in beats if b["id"] == beat_id]
            if not beats:
                raise _fix("unknown_beat", f"No beat '{beat_id}' in this project.", "Check the beat id.")
        rendered, skipped = _render_all(project_dir, beats, manifest, fps, beat_id)
    return {"ok": True, "rendered": rendered, "skipped": skipped, "fps": fps,
            "next_step": "Run `agstudio cut rough` to assemble the rough cut." if rendered else
            "Approve keyframes first, then render again."}


@studio_tool("studio_render_ken_burns", ("ken-burns",))
def studio_render_ken_burns(*, project_dir: str, beat_id: str | None = None, fps: int = 30) -> dict[str, Any]:
    """Render Ken Burns motion (slow push or pull, pan, drift) for approved keyframes at 24, 30 or 60 fps."""
    return render_ken_burns(Path(project_dir), beat_id, fps)
