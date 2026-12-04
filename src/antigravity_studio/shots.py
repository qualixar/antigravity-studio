"""Shot animation and takes: an approved keyframe goes in, a gated take comes out.

No video is generated for a shot whose keyframe is not approved. Every take is gated and recorded
through the asset vault; a take that fails stays on file but is never chosen. After two automatic
reshoots a shot becomes ``needs_human``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio import (
    prompt_lint_rules,
    frames,
    google_media,
    lanes,
    model_caps,
    pricing,
    prompt_lint,
    take_gates,
    take_speech,
)
from antigravity_studio.hashing import sha256_file, utc_now_iso, write_json_atomic
from antigravity_studio.production_common import (
    avoid_line,
    chosen_take,
    decide_route,
    fix_input,
    get_shot,
    keyframe_of,
    load_manifest,
    project_aspect,
    resolve_rel,
    shot_prompt,
    shot_state,
    update_shot_state,
    write_handoff_entry,
)

SHOT_DIR = "shots"
KEYFRAME_DIR = "keyframes"
HANDOFF_FILE = "shots.md"
MAX_AUTO_RESHOOTS = 2
DRAFT_RESOLUTION = "360p"
FINAL_RESOLUTION = "720p"
MIN_SEC, MAX_SEC, INTERPOLATION_MAX_SEC = 3, 15, 10
_AUTO_CHOOSE = "PASS"


# --------------------------------------------------------------------------- planning


def _duration(shot: dict[str, Any], has_end: bool) -> int:
    seconds = round(float(shot.get("duration_sec") or 8))
    return max(MIN_SEC, min(INTERPOLATION_MAX_SEC if has_end else MAX_SEC, seconds))


def _video_refs(refs: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    chars = {cid: list(rels) for cid, rels in (refs.get("characters") or {}).items()}
    objects = list(refs.get("products") or []) + list(refs.get("locations") or [])
    rels = [r for plates in chars.values() for r in plates] + objects
    counts = {"characters": {c: len(r) for c, r in chars.items()}, "objects": len(objects),
              "styles": len(refs.get("style") or [])}
    return rels, counts


def _existing_keyframe_end(root: Path, shot: dict[str, Any]) -> Path | None:
    rel = keyframe_of(shot).get("end")
    if not rel:
        return None
    path = resolve_rel(root, str(rel))
    return path if path.is_file() else None


def _approved_start(root: Path, shot: dict[str, Any]) -> Path:
    kf = keyframe_of(shot)
    if kf.get("status") != "approved" or not kf.get("start"):
        raise fix_input(
            "keyframe_not_approved", f"Shot {shot.get('id')} has no approved keyframe.",
            "Run keyframes, then storyboard approve, before making video for this shot.")
    path = resolve_rel(root, str(kf["start"]))
    if not path.is_file():
        raise fix_input("keyframe_missing", f"The approved keyframe {kf['start']} is missing.",
                        "Restore the file or generate the keyframe again.")
    return path


def _chain_start(root: Path, manifest: dict[str, Any], shot: dict[str, Any]) -> Path | None:
    """Last frame of the chained shot's chosen take, when this shot continues from it."""
    source = shot.get("chain_from_shot")
    if not source:
        return None
    done = bridge(root, str(source))
    return resolve_rel(root, done["path"])


def _next_take(root: Path, shot: dict[str, Any]) -> tuple[str, str]:
    n = len(shot.get("takes") or []) + 1
    while (root / SHOT_DIR / f"{shot['id']}_t{n}.mp4").exists():
        n += 1
    return f"t{n}", f"{SHOT_DIR}/{shot['id']}_t{n}.mp4"


def video_prompt(root: Path, shot: dict[str, Any], note: str) -> str:
    from antigravity_studio import vault

    parts = [vault.identity_block(root, str(shot["id"])).strip(), shot_prompt(shot, "video")]
    if note.strip():
        parts.append(f"Fix from the last attempt: {note.strip()}")
    parts.append(avoid_line(shot))
    return "\n\n".join(p for p in parts if p)


def _lint_video(manifest: dict[str, Any], shot: dict[str, Any], prompt: str, model: str,
                counts: dict[str, Any]) -> None:
    known = model in model_caps.MODEL_CAPS
    result = prompt_lint.lint_prompt(
        prompt, model_id=model if known else None, ref_counts=counts if known else None,
        forbidden_terms=prompt_lint.manifest_forbidden_terms(manifest), shot_kind=prompt_lint.shot_kind_of(shot))
    errors = list(result.errors)
    if prompt_lint_rules.is_avatar_shot(shot):  # a talking clip with too many words stutters: stop before spending
        errors += prompt_lint_rules.spoken_word_budget(prompt, shot.get("duration_sec"),
                                                       prompt_lint_rules.explicit_lines(shot))
    if errors:
        raise fix_input("prompt_lint_failed", f"The video prompt for {shot['id']} failed its checks.",
                        "Fix the prompt in the project file, then run the shot again.",
                        "; ".join(errors))


def _estimate_usd(model: str | None, seconds: int, resolution: str) -> float | None:
    if not model:
        return None
    try:
        return pricing.estimate(model, seconds=float(seconds), resolution=resolution).usd
    except ValueError:
        return None


# --------------------------------------------------------------------------- generate


def generate_shot(
    project_dir: Path | str, shot_id: str, lane: str | None = None, draft: bool = True,
    confirmed_paid: bool = False, fix_note: str = "",
) -> dict[str, Any]:
    """Animate one shot from its approved keyframe (draft 360p by default, final 720p)."""
    root = Path(project_dir).expanduser()
    manifest = load_manifest(root)
    shot = get_shot(manifest, shot_id)
    keyframe = _approved_start(root, shot)  # no approved keyframe, no video, whatever the lane
    from antigravity_studio import vault

    refs = vault.shot_refs(root, shot_id)
    ref_rels, counts = _video_refs(refs)
    end_image = _existing_keyframe_end(root, shot)
    decision = decide_route(
        "video", lane=lane, shot_refs=counts, video_model=shot.get("video_model") or manifest.get("video_model"),
        confirmed_paid=confirmed_paid)
    model = decision.model or lanes.DEFAULT_VIDEO_MODEL
    resolution = DRAFT_RESOLUTION if draft else FINAL_RESOLUTION
    seconds = _duration(shot, end_image is not None)
    if decision.requires_confirmation:
        return {"ok": False, "needs_confirmation": True, "lane": decision.lane,
                "usd": _estimate_usd(model, seconds, resolution), "reason": decision.reason}
    prompt = video_prompt(root, shot, fix_note)
    use_refs = [] if decision.compose_keyframe_first else ref_rels  # C2: the keyframe carries them
    _lint_video(manifest, shot, prompt, model,
                counts if use_refs else {"characters": {}, "objects": 0, "styles": 0})
    take_id, rel = _next_take(root, shot)
    start = _chain_start(root, manifest, shot) or keyframe
    if decision.lane != "K":
        return _handoff(root, shot, decision.lane, prompt, start, end_image, use_refs, rel,
                        f"{resolution}, frame shape {project_aspect(manifest)}")
    made = google_media.generate_video(
        prompt=prompt, out_path=resolve_rel(root, rel), model=model, duration_sec=seconds,
        resolution=resolution, aspect=project_aspect(manifest), start_frame=start, end_frame=end_image,
        reference_paths=[resolve_rel(root, r) for r in use_refs], project_dir=root)
    taken = _record(root, manifest, shot, take_id, rel, "K", model, start, end_image, made)
    return {"ok": True, "lane": "K", "model": model, "resolution": resolution,
            "composed_keyframe_first": decision.compose_keyframe_first, "usd": made["usd"], **taken}


def _handoff(root: Path, shot: dict[str, Any], lane: str, prompt: str, start: Path,
             end: Path | None, refs: list[str], target: str, resolution: str) -> dict[str, Any]:
    shot_id = str(shot["id"])
    ref_lines = "\n".join(f"- `{r}`" for r in refs) or "- none (the keyframe carries them)"
    end_line = f"\nEnd frame: `{_rel(root, end)}`" if end else ""
    how = ("Open Google Flow, choose Frames to Video, and use the start frame below."
           if lane == "F" else "Make this clip with your own video tool, starting from the frame below.")
    body = (f"{how}\n\nStart frame: `{_rel(root, start)}`{end_line}\nResolution: {resolution}\n"
            f"Save the clip as `{target}` (or drop it in Downloads for intake), then register it.\n\n"
            f"Extra references:\n{ref_lines}\n\nPrompt:\n\n{prompt}")
    handoff = write_handoff_entry(root, HANDOFF_FILE, "Shot hand-off", shot_id, body)
    update_shot_state(root, shot_id, video_status="waiting_for_intake", video_target=target)
    return {"ok": True, "lane": lane, "status": "waiting_for_intake", "handoff": handoff, "target": target}


def _rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


# --------------------------------------------------------------------------- record + gates


def _record(
    root: Path, manifest: dict[str, Any], shot: dict[str, Any], take_id: str, rel: str, lane: str,
    model: str, start: Path, end: Path | None, made: dict[str, Any] | None,
) -> dict[str, Any]:
    from antigravity_studio import vault

    shot_id = str(shot["id"])
    video = resolve_rel(root, rel)
    prev_last = _seam_source(root, shot)
    cast_ref = _first_cast_ref(root, shot_id)
    result = take_gates.evaluate_take(root, manifest, shot, take_id, video, start, end, prev_last, cast_ref)
    avatar = take_speech.audit_avatar_speech(root, shot, rel)
    if avatar is not None:  # a stutter, a cut-off line or a missing recogniser changes the take's verdict
        result = take_gates.with_gate(result, "avatar_speech", avatar)
    speech = take_speech.audit_take(root, shot, rel)
    take = {"id": take_id, "path": rel, "sha256": sha256_file(video), "lane": lane, "model": model,
            "created_at": utc_now_iso(), "interaction_id": (made or {}).get("interaction_id"),
            "gates": {**result["gates"], "verdict": result["verdict"],
                      "evidence_grid": result["evidence_grid"]}, "chosen": False,
            "evidence_strip": result.get("evidence_strip"), "speech_detected": bool(speech["speech_detected"]),
            "speech": speech, **{k: speech[k] for k in ("cut_path", "cut_sha256") if k in speech}}
    vault.record_take(root, shot_id, take)
    chosen = False
    already = chosen_take(get_shot(load_manifest(root), shot_id)) is not None
    if result["verdict"] == _AUTO_CHOOSE and not already:
        vault.choose_take(root, shot_id, take_id)
        chosen = True
        update_shot_state(root, shot_id, reshoots=0, video_status="chosen")
    else:
        update_shot_state(root, shot_id, video_status=f"take_{result['verdict'].lower()}")
    return {"take_id": take_id, "take": rel, "verdict": result["verdict"], "gates": result["gates"],
            "evidence_grid": result["evidence_grid"], "evidence_strip": result.get("evidence_strip"),
            "speech_detected": take["speech_detected"], "speech": speech, "chosen": chosen}


def _seam_source(root: Path, shot: dict[str, Any]) -> Path | None:
    source = shot.get("chain_from_shot")
    if not source:
        return None
    path = root / KEYFRAME_DIR / f"{source}_last.png"
    return path if path.is_file() else None


def _first_cast_ref(root: Path, shot_id: str) -> Path | None:
    from antigravity_studio import vault

    for rels in (vault.shot_refs(root, shot_id).get("characters") or {}).values():
        for rel in rels:
            path = resolve_rel(root, rel)
            if path.is_file():
                return path
    return None


def register_take(
    project_dir: Path | str, shot_id: str, rel: str, lane: str = "F", model: str = "",
) -> dict[str, Any]:
    """Gate and record a clip that came back from Flow or a hand-off (it already sits in the project)."""
    root = Path(project_dir).expanduser()
    manifest = load_manifest(root)
    shot = get_shot(manifest, shot_id)
    start = _approved_start(root, shot)
    path = resolve_rel(root, rel)
    if not path.is_file():
        raise fix_input("take_missing", f"The clip {rel} does not exist.", "Check the path, or run intake.")
    take_id, _ = _next_take(root, shot)
    chain = _chain_start(root, manifest, shot)
    taken = _record(root, manifest, shot, take_id, rel, lane, model or "manual", chain or start,
                    _existing_keyframe_end(root, shot), None)
    return {"ok": True, "shot_id": shot_id, **taken}


# --------------------------------------------------------------------------- reshoot, choose, bridge


def reshoot(
    project_dir: Path | str, shot_id: str, reason: str, lane: str | None = None, draft: bool = True,
    confirmed_paid: bool = False,
) -> dict[str, Any]:
    """Generate another take with the reason as a fix note; after 2 automatic retries: needs_human."""
    if not reason.strip():
        raise fix_input("reshoot_needs_reason", "Say what was wrong with the last take.",
                        "Give a short reason so the next take can fix it.")
    root = Path(project_dir).expanduser()
    get_shot(load_manifest(root), shot_id)
    used = int(shot_state(root, shot_id).get("reshoots", 0))
    if used >= MAX_AUTO_RESHOOTS:
        update_shot_state(root, shot_id, video_status="needs_human")
        return {"ok": False, "status": "needs_human", "shot_id": shot_id, "reshoots": used,
                "message": f"This shot already had {used} automatic reshoots. A person needs to look at it."}
    result = generate_shot(root, shot_id, lane=lane, draft=draft, confirmed_paid=confirmed_paid,
                           fix_note=reason)
    if result.get("ok"):
        count = 0 if result.get("chosen") else used + 1
        update_shot_state(root, shot_id, reshoots=count, last_reshoot_reason=reason.strip())
    return {**result, "shot_id": shot_id, "reshoots_used": int(shot_state(root, shot_id).get("reshoots", 0))}


def choose_take(
    project_dir: Path | str, shot_id: str, take_id: str, override_human: bool = False, note: str = "",
) -> dict[str, Any]:
    """Make ``take_id`` the shot's chosen take. A take that failed its gates needs a human override."""
    from antigravity_studio import vault

    root = Path(project_dir).expanduser()
    shot = get_shot(load_manifest(root), shot_id)
    take = next((t for t in shot.get("takes") or [] if t.get("id") == take_id), None)
    if take is None:
        raise fix_input("unknown_take", f"Shot {shot_id} has no take {take_id}.",
                        "Choose one of: " + ", ".join(str(t.get("id")) for t in shot.get("takes") or []))
    if (take.get("gates") or {}).get("verdict") == "FAIL" and not (override_human and note.strip()):
        raise fix_input("take_failed_gates", f"Take {take_id} failed its checks, so it was not chosen.",
                        "Reshoot, or pass override_human with a note saying why you accept it.")
    chosen = vault.choose_take(root, shot_id, take_id)
    update_shot_state(root, shot_id, reshoots=0, video_status="chosen",
                      **({"take_override": {"take": take_id, "note": note.strip()}} if override_human else {}))
    return {"ok": True, "shot_id": shot_id, "take_id": take_id, "result": chosen}


def bridge(project_dir: Path | str, shot_id: str) -> dict[str, Any]:
    """Save the chosen take's lossless last frame as keyframes/<shot>_last.png with a receipt."""
    from antigravity_studio import vault

    root = Path(project_dir).expanduser()
    shot = get_shot(load_manifest(root), shot_id)
    take = chosen_take(shot)
    if take is None:
        raise fix_input("no_chosen_take", f"Shot {shot_id} has no chosen take yet.",
                        "Choose a take first.")
    video = resolve_rel(root, str(take["path"]))
    if not video.is_file():
        raise fix_input("take_missing", f"The clip {take['path']} is missing.", "Restore the file.")
    rel = f"{KEYFRAME_DIR}/{shot_id}_last.png"
    try:
        info = frames.extract_last_frame(video, resolve_rel(root, rel))
    except frames.FrameExtractionError as exc:
        raise fix_input("bridge_failed", "The last frame could not be taken from the clip.",
                        "Check that the clip plays, or reshoot.", str(exc)) from exc
    receipt = {"kind": "frame_bridge", "shot_id": shot_id, "take_id": take.get("id"),
               "source": take["path"], "source_sha256": sha256_file(video), "frame": rel,
               "frame_sha256": info["sha256"], "t_sec": info["t_sec"], "created_at": utc_now_iso()}
    receipt_rel = f"receipts/frame_bridge/{shot_id}_last.json"
    write_json_atomic(resolve_rel(root, receipt_rel), receipt)
    vault.register_image(root, rel, artifact_id=vault.make_artifact_id("bridge", shot_id), stage="frame_bridge",
                         tool="ffmpeg", model="last-frame", notes=f"last frame of take {take.get('id')}")
    return {"ok": True, "shot_id": shot_id, "path": rel, "sha256": info["sha256"], "t_sec": info["t_sec"],
            "receipt": receipt_rel}
