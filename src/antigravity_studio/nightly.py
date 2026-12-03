"""Quota-aware continue (E12): run the next paid Lane K steps that need no human, then stop cleanly.

A long film cannot be paid for in one evening when Google allows a few dozen video requests a day.
``studio_continue`` makes keyframes for shots that have none (once the cast and style bible are
approved) and animates shots whose keyframe is approved and that have no take yet, one step at a time.
It stops when the daily quota runs out (and says when to come back), when a person has to decide
something, or when nothing is left. It reuses the production functions; it never installs a scheduler.
"""

from __future__ import annotations

import shlex
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from antigravity_studio import (
    keystore,
    lanes,
    progress,
    quota,
    shots,
    stage_graph,
    storyboard,
    vault,
)
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.production_common import (
    chosen_take,
    fix_input,
    keyframe_of,
    load_manifest,
    shot_list,
    shot_state,
)
from antigravity_studio.tool_registry import studio_tool

MAX_STEPS_LIMIT = 100
KEYFRAME_CANDIDATES = 2
LANE = "K"
RERUN_DELAY_MIN = 5  # come back this long after the quota resets
SEC_PER_MIN = 60
QUOTA_WAIT_CODES = frozenset({"daily_quota_reached", "quota_daily"})
_HAND_OFF_STATES = ("waiting_for_intake", "needs_human")

# Seams: tests replace these so pacing never sleeps for real.
_clock = time.monotonic
_sleep = time.sleep


# --------------------------------------------------------------------------- what is left


def _storyboard_block_reason(root: Path) -> str:
    """Empty when keyframes may start, else a plain reason naming which of cast / style bible is unapproved."""
    graph = stage_graph.load_graph(root)["nodes"]
    if graph["cast"]["state"] == "approved" and graph["bible"]["state"] == "approved":
        return ""
    if any(node["updated_at"] for node in graph.values()):
        cast_ok = graph["cast"]["state"] == "approved"
        bible_ok = graph["bible"]["state"] == "approved"
    else:
        asset_vault = vault.load_vault(root)
        characters = asset_vault["characters"]
        cast_ok = bool(characters) and all(c.get("approved") for c in characters)
        bible_ok = bool(asset_vault["style_bible"].get("approved"))
    if cast_ok and bible_ok:
        return ""
    if not cast_ok and not bible_ok:
        return "the cast and the style bible are not approved yet"
    return "the cast is not approved yet" if not cast_ok else "the style bible is not approved yet"


def _storyboard_unlocked(root: Path) -> bool:
    """Keyframes may start once the cast and the style bible are approved (graph, or the vault itself)."""
    return _storyboard_block_reason(root) == ""


def _shot_status(root: Path, shot: dict[str, Any]) -> tuple[str, str]:
    """(bucket, reason): keyframe | video | human, for one shot."""
    kf, state = keyframe_of(shot), shot_state(root, str(shot["id"]))
    if not kf.get("start"):
        if state.get("keyframe_status") in _HAND_OFF_STATES:
            return "human", "its keyframe is waiting for a picture from the hand-off"
        return "keyframe", ""
    if kf.get("status") != "approved":
        return "human", "its keyframe needs Gate 2A and your approval (storyboard approve)"
    if not shot.get("takes"):
        if state.get("video_status") in _HAND_OFF_STATES:
            return "human", "its video is waiting on a hand-off or a person"
        return "video", ""
    if chosen_take(shot) is None:
        return "human", "no take is chosen yet: choose one, or reshoot"
    return "done", ""


def _plan(root: Path, unlocked: bool) -> dict[str, Any]:
    keyframes: list[str] = []
    videos: list[str] = []
    human: list[dict[str, str]] = []
    block_reason = "" if unlocked else _storyboard_block_reason(root)
    for shot in shot_list(load_manifest(root)):
        sid = str(shot["id"])
        bucket, reason = _shot_status(root, shot)
        if bucket == "keyframe" and unlocked:
            keyframes.append(sid)
        elif bucket == "keyframe":
            human.append({"shot_id": sid, "why": block_reason or "the cast and the style bible are not approved yet"})
        elif bucket == "video":
            videos.append(sid)
        elif bucket == "human":
            human.append({"shot_id": sid, "why": reason})
    return {"keyframes": keyframes, "videos": videos, "human": human}


# --------------------------------------------------------------------------- stopping


def _stop(kind: str, *, shot_id: str = "", message: str = "", action: str = "") -> dict[str, str]:
    return {"kind": kind, "shot_id": shot_id, "message": message, "action": action}


def _stop_for(code: str, error_class: str, shot_id: str, message: str, action: str) -> dict[str, str]:
    if error_class == ErrorClass.QUOTA.value and code in QUOTA_WAIT_CODES:
        return _stop("quota", shot_id=shot_id, message=message, action=action)
    return _stop("human", shot_id=shot_id, message=message, action=action)


def _stop_from_error(exc: StudioError, shot_id: str = "") -> dict[str, str]:
    f = exc.failure
    return _stop_for(f.code, f.error_class.value, shot_id, f.message, f.action)


def _stop_from_payload(payload: dict[str, Any]) -> dict[str, str]:
    return _stop_for(str(payload.get("code", "")), str(payload.get("error_class", "")),
                     str(payload.get("shot_id", "")), str(payload.get("message", "")), str(payload.get("action", "")))


def schedule_hint(project_dir: Path, resume_iso: str, platform: str | None = None) -> str:
    """One line telling the user how to rerun ``agstudio continue`` daily from just after the reset."""
    when = datetime.fromisoformat(resume_iso) + timedelta(minutes=RERUN_DELAY_MIN)
    local = when.astimezone()
    command = f"agstudio continue --project-dir {shlex.quote(str(project_dir))}"
    clock = f"{local.hour:02d}:{local.minute:02d}"
    plat = platform if platform is not None else sys.platform
    if plat == "darwin":
        return (f"To finish unattended, add a launchd job (StartCalendarInterval Hour={local.hour} "
                f"Minute={local.minute}) that runs: {command}")
    if plat.startswith("win"):
        return f'To finish unattended, run: schtasks /Create /SC DAILY /ST {clock} /TN agstudio-continue /TR "{command}"'
    return f"To finish unattended, add this cron line: {local.minute} {local.hour} * * * {command}"


# --------------------------------------------------------------------------- steps


def _run_keyframes(root: Path, ids: list[str]) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    try:
        result = storyboard.generate_keyframes(root, ids, KEYFRAME_CANDIDATES, LANE)
    except StudioError as exc:
        return [], _stop_from_error(exc, ids[0] if ids else "")
    done: list[dict[str, Any]] = []
    for item in result["shots"]:
        if not item.get("ok"):
            return done, _stop_from_payload(item)
        if item.get("status") == "waiting_for_intake":
            return done, _stop("human", shot_id=str(item["shot_id"]),
                               message="This keyframe has to be made by hand.", action="Finish the hand-off, then continue.")
        done.append({"step": "keyframe", "shot_id": item["shot_id"], "gate": item.get("gate"),
                     "usd": item.get("usd", 0.0)})
    return done, None


def _video_model(manifest: dict[str, Any], shot: dict[str, Any]) -> str:
    return str(shot.get("video_model") or manifest.get("video_model") or lanes.DEFAULT_VIDEO_MODEL)


def _pace(model: str, last_start: float | None) -> None:
    """Keep to the model's per-minute limit when calls come faster than it allows."""
    limit = quota.limit_for(model)
    if limit is None or limit.rpm is None or last_start is None:
        return
    wait = SEC_PER_MIN / limit.rpm - (_clock() - last_start)
    if wait > 0:
        _sleep(wait)


def _run_one_video(root: Path, shot_id: str) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    try:
        result = shots.generate_shot(root, shot_id, lane=LANE, draft=True)
    except StudioError as exc:
        return None, _stop_from_error(exc, shot_id)
    if not result.get("ok") or result.get("needs_confirmation"):
        return None, _stop("human", shot_id=shot_id, message=str(result.get("reason") or "A person has to confirm this step."),
                           action="Run the shot yourself (shot generate) or confirm the paid step.")
    if result.get("status") == "waiting_for_intake":
        return None, _stop("human", shot_id=shot_id, message="This clip has to be made by hand.",
                           action="Finish the hand-off, then continue.")
    return {"step": "video", "shot_id": shot_id, "verdict": result.get("verdict"), "usd": result.get("usd", 0.0)}, None


def _run_videos(root: Path, ids: list[str]) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    manifest = load_manifest(root)
    by_id = {str(s["id"]): s for s in shot_list(manifest)}
    done: list[dict[str, Any]] = []
    last_start: float | None = None
    for shot_id in ids:
        model = _video_model(manifest, by_id[shot_id])
        _pace(model, last_start)
        last_start = _clock()
        step, stop = _run_one_video(root, shot_id)
        if stop is not None:
            return done, stop
        if step is not None:
            done.append(step)
    return done, None


# --------------------------------------------------------------------------- the run


def _result(status: str, done: list[dict[str, Any]], message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": True, "status": status, "done": done, "message": message, **extra}


def _finish(root: Path, done: list[dict[str, Any]], stop: dict[str, str] | None, unlocked: bool,
            limit_hit: bool) -> dict[str, Any]:
    after = _plan(root, unlocked)
    nxt = stage_graph.next_actions(root)["next"]
    if stop is not None and stop["kind"] == "quota":
        resume = quota.resume_after()
        return _result("quota_wait", done, f"Today's Google limit is used up after {len(done)} step(s). {stop['message']}".strip(),
                       resume_after=resume, schedule_hint=schedule_hint(root, resume), next=nxt)
    if stop is not None:
        return _result("needs_human", done, stop["message"] or "A person has to decide before the studio can go on.",
                       needs_human=[{"shot_id": stop["shot_id"], "why": stop["message"], "action": stop["action"]}, *after["human"]],
                       next=nxt)
    pending = len(after["keyframes"]) + len(after["videos"])
    if limit_hit and pending:
        return _result("max_steps", done, f"Stopped after {len(done)} step(s); {pending} more can run. Run continue again.",
                       remaining=pending, next=nxt)
    if after["human"]:
        return _result("needs_human", done, f"{len(after['human'])} shot(s) need a person before the studio can go on.",
                       needs_human=after["human"], next=nxt)
    return _result("complete", done, "Nothing is left for the studio to make by itself.", next=nxt)


def _dry_run(plan: dict[str, Any], max_steps: int) -> dict[str, Any]:
    steps = [{"step": "keyframe", "shot_id": s} for s in plan["keyframes"]]
    steps += [{"step": "video", "shot_id": s} for s in plan["videos"]]
    models = (lanes.DEFAULT_IMAGE_MODEL, lanes.DEFAULT_VIDEO_MODEL)
    return {"ok": True, "status": "dry_run", "would_run": steps[:max_steps], "needs_human": plan["human"],
            "quota_remaining": {m: quota.remaining(m) for m in models},
            "message": f"Would run {min(len(steps), max_steps)} of {len(steps)} step(s). Nothing was changed."}


def _no_key_stop() -> dict[str, Any]:
    return _result("needs_human", [], "No Google key is connected, so the studio cannot make paid images or video.",
                   needs_human=[{"shot_id": "", "why": "no Google API key", "action": "Run: agstudio connect google"}])


def run_continue(root: Path, max_steps: int, dry_run: bool) -> dict[str, Any]:
    if not 1 <= max_steps <= MAX_STEPS_LIMIT:
        raise fix_input("bad_max_steps", f"max_steps must be between 1 and {MAX_STEPS_LIMIT}.",
                        "Choose a smaller number of steps for one run.")
    found = vault.manifest_file(root)
    if found is not None and found[1] == "faceless":
        return _result("needs_human", [], "Faceless projects are finished beat by beat, not by continue.",
                       needs_human=[{"shot_id": "", "why": "faceless project", "action": "Use keyframes, ken-burns and cut rough."}])
    load_manifest(root)  # a folder with no project file fails here with a plain message
    unlocked = _storyboard_unlocked(root)
    plan = _plan(root, unlocked)
    if dry_run:
        return _dry_run(plan, max_steps)
    if (plan["keyframes"] or plan["videos"]) and keystore.resolve_key() is None:
        return _no_key_stop()
    done: list[dict[str, Any]] = []
    stop: dict[str, str] | None = None
    progress.emit(root, "continue", 0.0, f"starting: up to {max_steps} step(s)")
    try:
        done, stop = _run_keyframes(root, plan["keyframes"][:max_steps]) if plan["keyframes"] else ([], None)
        if stop is None and plan["videos"] and len(done) < max_steps:
            more, stop = _run_videos(root, plan["videos"][: max_steps - len(done)])
            done = [*done, *more]
        limit_hit = len(done) >= max_steps
        return _finish(root, done, stop, unlocked, limit_hit)
    finally:
        progress.emit(root, "continue", 100.0, f"{len(done)} step(s) done", done=True)


@studio_tool("studio_continue", ("continue",))
def studio_continue(*, project_dir: str, max_steps: int = 10, dry_run: bool = False) -> dict[str, Any]:
    """Run the next paid Lane K steps that need no person (keyframes, then shots), one at a time, then stop cleanly.

    Stops on the daily Google quota (status quota_wait, with the time to come back and a scheduler hint),
    on anything a person must decide (needs_human), or when nothing is left (complete).
    """
    return run_continue(Path(project_dir).expanduser(), max_steps, dry_run)
