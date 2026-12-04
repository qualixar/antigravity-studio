"""Versioned cuts (WS5/M8): rough cut, director cut (order, trims, takes) and the final cut (mix + gates).

Every cut is written to ``cuts/<kind>_vN.mp4`` and recorded under ``cuts.versions`` in the manifest
with its SHA-256, so an earlier cut is never overwritten. Picking a take in the director cut goes
through ``vault.choose_take``, which re-receipts the shot, so the final mix uses the same take.
"""

from __future__ import annotations

import contextlib
import json
import shutil
from pathlib import Path
from typing import Any

from antigravity_studio import progress, score, stage_graph, vault
from antigravity_studio.audio_mix import encode_timeout, require_ffmpeg, run_ffmpeg
from antigravity_studio.derived import record_derived_receipt
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import (
    copy_file_atomic,
    project_lock,
    safe_resolve_inside,
    sha256_file,
    utc_now_iso,
)
from antigravity_studio.media import _escape_ffconcat_path, probe_media
from antigravity_studio.movie_manifest import apply_edl
from antigravity_studio.movie_mix import _encode_shot, movie_mix
from antigravity_studio.provenance import artifact_valid_on_disk, load_state
from antigravity_studio.tool_registry import studio_tool

STAGE_FOR = {"rough": "rough_cut", "director": "director_cut", "final": "final_cut"}


def _fix(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def _shot_like(manifest: dict[str, Any]) -> dict[str, Any]:
    """A movie-shaped view of the project: movie shots as they are, faceless beats as shots without sound cues."""
    if manifest.get("kind") == "faceless":
        beats = sorted(manifest.get("beats", []), key=lambda b: int(b["order"]))
        return {"kind": "faceless", "shots": [{**b, "dialogue_lines": [], "sfx_cues": [], "keep_native_audio": False,
                                               "duration_sec": float(b.get("duration_sec", 4.0))} for b in beats]}
    return {"kind": "movie", "shots": sorted(manifest["shots"], key=lambda s: int(s["order"]))}


def _read_json_arg(value: str | None, label: str) -> dict[str, Any] | None:
    if not value:
        return None
    text = value.strip()
    try:
        raw = json.loads(text if text.startswith("{") else Path(text).expanduser().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _fix("bad_json", f"{label} is not valid JSON or a readable JSON file: {exc}",
                   "Pass JSON text or a path to a JSON file.") from exc
    if not isinstance(raw, dict):
        raise _fix("bad_json", f"{label} must be a JSON object.", "Pass an object keyed by shot id.")
    return raw


def _next_version(manifest: dict[str, Any], kind: str) -> int:
    return 1 + sum(1 for v in manifest["cuts"]["versions"] if v.get("kind") == kind)


def _assemble(project_dir: Path, manifest: dict[str, Any], entries: list[dict[str, Any]], out_rel: str) -> dict[str, Any]:
    """Normalise every clip to the project's size and fps, concat them and write ``out_rel`` (mp4)."""
    ffmpeg = require_ffmpeg()
    width_s, _, height_s = manifest["resolution"].partition("x")
    fps = int(manifest["fps"])
    vf = (f"scale={width_s}:{height_s}:force_original_aspect_ratio=decrease,"
          f"pad={width_s}:{height_s}:(ow-iw)/2:(oh-ih)/2:color=black,fps={fps},setsar=1,format=yuv420p")
    state = load_state(project_dir)
    work = project_dir / "exports" / "_cut"
    work.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    upstream: dict[str, str] = {}
    try:
        for entry in entries:
            sid = entry["id"]
            if not artifact_valid_on_disk(project_dir, state, sid, entry["output_path"]):
                raise _fix("clip_unverified", f"{sid}: {entry['output_path']} has no valid SHA-256 receipt.",
                           "Render or ingest that clip and record its receipt first.")
            src = safe_resolve_inside(project_dir, entry["output_path"])
            info = probe_media(src)
            if not info.get("ok") or not info.get("has_video"):
                raise _fix("clip_unreadable", f"{sid}: clip cannot be read ({info.get('error')}).", "Re-render the clip.")
            upstream[f"clip:{sid}"] = str(state["receipts"][sid]["sha256"])
            keep = bool(entry.get("keep_native_audio", True)) and bool(info.get("has_audio"))
            out = work / f"{sid}.mkv"
            err = _encode_shot(ffmpeg, src, out, entry, vf, keep=keep, native_gain=0.0)
            if err:
                raise _fix("clip_encode_failed", f"{sid}: {err[-160:]}", "Check the clip and run again.")
            lines.append(f"file '{_escape_ffconcat_path(out)}'")
        concat = work / "concat.txt"
        concat.write_text("\n".join(lines) + "\n", encoding="utf-8")
        target = safe_resolve_inside(project_dir, out_rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        total = sum(float(e["duration_sec"]) for e in entries)
        ok, err = run_ffmpeg([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-c:v", "libx264",
                              "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                              str(target)], timeout=encode_timeout(total * 4))
        if not ok:
            raise _fix("cut_failed", f"FFmpeg could not write the cut: {err[-160:]}", "Run the cut again.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    probe = probe_media(target)
    return {"duration_sec": probe.get("duration_sec"), "upstream": upstream}


def _record_version(project_dir: Path, kind: str, version: int, rel: str, extra: dict[str, Any],
                    upstream: dict[str, str]) -> dict[str, Any]:
    receipt = record_derived_receipt(project_dir, artifact_id=f"cut_{kind}_v{version}", rel_file_path=rel, kind="cut",
                                     tool="antigravity-studio-ffmpeg", upstream_hashes=upstream)
    record = {"kind": kind, "version": version, "path": rel, "sha256": receipt["sha256"], "created_at": utc_now_iso(), **extra}

    def change(manifest: dict[str, Any]) -> None:
        cuts = manifest["cuts"]
        manifest["cuts"] = {**cuts, kind: rel, "versions": [*cuts["versions"], record],
                            **({"edl": extra["edl"]} if kind == "director" else {})}

    vault.update_manifest(project_dir, change)
    with contextlib.suppress(ValueError, FileNotFoundError, StudioError):
        stage_graph.complete(project_dir, STAGE_FOR[kind])
    return record


def make_cut(project_dir: Path, kind: str, *, edl: dict[str, Any] | None = None, takes: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a rough or director cut as the next version."""
    project_dir = Path(project_dir).expanduser()
    with project_lock(project_dir):
        for sid, take_id in (takes or {}).items():
            vault.choose_take(project_dir, sid, str(take_id))
        manifest = vault.load_manifest(project_dir)
        try:
            view = apply_edl(_shot_like(manifest), edl)
        except ValueError as exc:
            raise _fix("edl_rejected", f"The edit list was rejected: {exc}", "Fix the order or trims and run again.") from exc
        version = _next_version(manifest, kind)
        rel = f"cuts/{kind}_v{version}.mp4"
        built = _assemble(project_dir, manifest, view["shots"], rel)
        record = _record_version(project_dir, kind, version, rel,
                                 {"clips": [s["id"] for s in view["shots"]], "duration_sec": built["duration_sec"],
                                  "edl": edl or {}, "takes": takes or {}}, built["upstream"])
    return {"ok": True, "kind": kind, "version": version, "path": rel, "sha256": record["sha256"],
            "duration_sec": built["duration_sec"], "clips": record["clips"]}


def make_final(project_dir: Path, *, luma_match: bool = False, jl_cuts: bool = False) -> dict[str, Any]:
    """Final cut: gates first (fail closed), then the mix (movie) or assembly (faceless), then a version record."""
    root = Path(project_dir).expanduser()
    progress.emit(root, "final_mix", 0.0, "checking the gates, then mixing the final cut")
    outcome = "stopped by an error"
    try:
        result = _make_final(root, luma_match=luma_match, jl_cuts=jl_cuts)
        outcome = "final cut written" if result.get("ok") else "stopped: a gate or the mix failed"
        return result
    finally:
        progress.emit(root, "final_mix", 100.0, outcome, done=True)


def _make_final(project_dir: Path, *, luma_match: bool, jl_cuts: bool) -> dict[str, Any]:
    from antigravity_studio import manifest_router

    with project_lock(project_dir):
        manifest = vault.load_manifest(project_dir)
        gates = manifest_router.verify_all(project_dir, require_final_cut=False)  # the cut is made after this check
        if not gates.get("overall_pass"):
            return {"ok": False, "error": "A gate failed, so no final cut was made.", "gates": gates["gates"]}
        edl = manifest["cuts"].get("edl") or None
        version = _next_version(manifest, "final")
        rel = f"cuts/final_v{version}.mp4"
        if manifest.get("kind") == "faceless":
            view = apply_edl(_shot_like(manifest), edl)
            built = _assemble(project_dir, manifest, view["shots"], rel)
            result: dict[str, Any] = {"ok": True, "metrics": {"duration_sec": built["duration_sec"]}}
            upstream = built["upstream"]
        else:
            result = movie_mix(project_dir, output_rel=rel, edl=edl, luma_match=luma_match, jl_cuts=jl_cuts)
            if not result.get("ok"):
                return {**result, "gates": gates["gates"]}
            upstream = {"mix": result["receipt"]["sha256"]}
            master = safe_resolve_inside(project_dir, "exports/movie_master.mp4")
            copy_file_atomic(safe_resolve_inside(project_dir, rel), master)
            record_derived_receipt(project_dir, artifact_id="movie_master", rel_file_path="exports/movie_master.mp4",
                                   kind="movie_master", tool="antigravity-studio-ffmpeg", upstream_hashes=upstream,
                                   metrics=result.get("metrics"))
        record = _record_version(project_dir, "final", version, rel,
                                 {"duration_sec": result["metrics"].get("duration_sec"), "edl": edl or {}}, upstream)
        if sha256_file(safe_resolve_inside(project_dir, rel)) != record["sha256"]:
            raise _fix("cut_changed", "The final cut changed while it was being recorded.", "Run the final cut again.")
    return {"ok": True, "kind": "final", "version": version, "path": rel, "sha256": record["sha256"],
            "metrics": result.get("metrics"), "gates": gates["gates"], "warnings": result.get("warnings", []),
            "score": score.score_findings(project_dir, manifest)["status"],
            "next_step": "Run `agstudio export-desktop` to package the master." if manifest.get("kind") != "faceless"
            else "Review the final cut, then export."}


@studio_tool("studio_cut_rough", ("cut", "rough"))
def studio_cut_rough(*, project_dir: str) -> dict[str, Any]:
    """Assemble every verified clip in story order into the next rough cut (cuts/rough_vN.mp4)."""
    return make_cut(Path(project_dir), "rough")


@studio_tool("studio_cut_director", ("cut", "director"))
def studio_cut_director(*, project_dir: str, order: list[str] | None = None, trims_json: str | None = None,
                        takes_json: str | None = None) -> dict[str, Any]:
    """Make the director cut: choose clip order, trims (JSON {id: {in, out}}) and takes (JSON {id: take_id})."""
    edl: dict[str, Any] = {"order": list(order) if order else None, "trims": _read_json_arg(trims_json, "trims_json") or {}}
    return make_cut(Path(project_dir), "director", edl=edl, takes=_read_json_arg(takes_json, "takes_json") or {})


@studio_tool("studio_cut_final", ("cut", "final"))
def studio_cut_final(*, project_dir: str, luma_match: bool = False, jl_cuts: bool = False) -> dict[str, Any]:
    """Run the gates, then mix and write the final cut. Opt-in: luma_match (picture) and jl_cuts (J/L audio overlaps)."""
    return make_final(Path(project_dir), luma_match=luma_match, jl_cuts=jl_cuts)
