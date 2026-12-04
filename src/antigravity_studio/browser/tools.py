"""Registry tools for Lane F: studio_browser_setup, studio_browser_selftest, studio_flow_generate,
studio_flow_download and studio_flow_wave."""

from __future__ import annotations

import math
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from antigravity_studio import downloads, lanes, shots, vault
from antigravity_studio.browser import chrome
from antigravity_studio.browser.agent_browser import AgentBrowser, resolve_binary
from antigravity_studio.browser.flow import (
    MIN_SUBMIT_SPACING_SEC,
    FlowAdapter,
    load_selectors,
    selectors_status,
)
from antigravity_studio.errors import (
    ErrorClass,
    StudioError,
    StudioFailure,
    failure_payload,
    sanitize_detail,
    with_detail,
)
from antigravity_studio.hashing import safe_resolve_inside
from antigravity_studio.production_common import (
    chosen_take,
    keyframe_of,
    load_manifest,
    project_aspect,
    resolve_rel,
    shot_list,
    shot_state,
    update_shot_state,
)
from antigravity_studio.prompt_lint import lint_shot_prompt
from antigravity_studio.storyboard import keyframe_is_approved
from antigravity_studio.tool_registry import studio_tool

INCOMING_REL = "assets/incoming"
EVIDENCE_REL = "verification/browser"
RESULT_WAIT_SEC = 300.0  # Flow takes 60-90 s per clip; download waits for it
DEFAULT_FLOW_DURATION_SEC = 8  # only when the shot states no length of its own
DEFAULT_FLOW_MODEL = "Omni 1.2 Flash"  # Flow's video default from 5 Dec 2026 (Omni 1.1 and Veo 3.1 Fast/Quality retire)
RETRY_PAUSE_SEC = 3.0  # between the two tries of a browser step that failed on a passing error
REFERENCE_MODES = ("auto", "frames", "ingredients")
DEFAULT_WAVE_SIZE = 3
MAX_WAVE_SIZE = 10
DEFAULT_SPACING_SEC = 22.0
_KEPT_ROW_KEYS = ("reference_mode", "attempts", "duration_sec", "duration_source")  # a shot's submit facts stay on its row
_STOPPING = (ErrorClass.CHALLENGE, ErrorClass.QUOTA)  # a wave never goes on into a Google check or a spent quota
_T = TypeVar("_T")


def _nap(seconds: float) -> None:
    """Sleep. Looked up at call time, so tests can replace it and the adapter's waits stay instant."""
    time.sleep(seconds)


def _now() -> float:
    """The clock the adapter uses; looked up at call time so tests can drive it."""
    return time.time()


def _fix(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def _attach(project_dir: Path | None, *, url: str | None = None) -> tuple[AgentBrowser, dict[str, Any]]:
    """Find the binary, make sure the studio Chrome is up, and return a browser bound to it."""
    binary = resolve_binary()
    info = chrome.ensure_chrome(url)
    browser = AgentBrowser(
        binary, info["port"], raise_window=chrome.bring_to_front,
        download_path=(project_dir / INCOMING_REL) if project_dir else None,
        evidence_dir=(project_dir / EVIDENCE_REL) if project_dir else None,
    )
    return browser, info


def _open_flow(root: Path, selectors: dict[str, Any], *, auto_submit: bool, background: bool,
               spacing_sec: float = MIN_SUBMIT_SPACING_SEC) -> FlowAdapter:
    """Attach to the studio Chrome. A background run (auto-submit only) never raises the window; asking for
    ``background=False`` on an auto-submit run raises it once, up front, so the person can watch."""
    browser, _info = _attach(root)
    quiet = bool(background) and auto_submit
    if auto_submit and not quiet:
        browser.raise_window()
    return FlowAdapter(browser, selectors, sleep=_nap, clock=_now, background=quiet, spacing_sec=spacing_sec)


@studio_tool("studio_browser_setup", ("browser", "setup"))
def studio_browser_setup(*, url: str | None = None) -> dict[str, Any]:
    """Open the studio's own Chrome window (dedicated profile, loopback debugging port) for you to sign in to Google once."""
    selectors = load_selectors()
    try:
        binary_ready, binary_note = bool(resolve_binary()), ""
    except StudioError as err:
        binary_ready, binary_note = False, err.failure.action
    info = chrome.ensure_chrome(url or str(selectors.get("flow_url") or "") or None)
    steps = ["In the Chrome window that opened, sign in to Google yourself and open Flow once. The studio never types your password."]
    if not binary_ready:
        steps.append(binary_note)
    return {"ok": True, "port": info["port"], "relaunched": info["relaunched"], "profile": info["profile"],
            "agent_browser_ready": binary_ready, "selectors": selectors_status(selectors), "next_step": " ".join(steps)}


@studio_tool("studio_browser_selftest", ("browser", "selftest"))
def studio_browser_selftest() -> dict[str, Any]:
    """Check that every Flow control the studio relies on still exists on the live page; says so plainly if not captured yet."""
    selectors = load_selectors()
    if not selectors_status(selectors)["captured"]:
        return FlowAdapter(None, selectors).selftest()  # type: ignore[arg-type]  # nothing is touched when not captured
    browser, _info = _attach(None)
    return FlowAdapter(browser, selectors).selftest()


def _shot_prompt(project_dir: Path, shot_id: str) -> tuple[str, dict[str, Any]]:
    manifest = vault.load_manifest(project_dir)
    try:
        shot = vault.find_shot(manifest, shot_id)
    except KeyError as exc:
        raise _fix("unknown_shot", f"No shot or beat '{shot_id}' in this project.", "Check the shot id.") from exc
    prompt = str(shot.get("prompt") or "").strip()
    if not prompt:
        raise _fix("no_prompt", f"{shot_id} has no prompt text.", "Write the shot prompt in the manifest first.")
    block = vault.identity_block(project_dir, shot_id)
    return (f"{block}\n\n{prompt}" if block else prompt), shot


# --------------------------------------------------------------------------- reference mode: frames or ingredients


@dataclass(frozen=True)
class RefPlan:
    """How one shot is fed to Flow: ``frames`` (approved keyframes in the Start/End slots) or ``ingredients``."""

    mode: str
    reason: str
    start: Path | None = None
    end: Path | None = None
    start_rel: str | None = None
    end_rel: str | None = None

    def frames_report(self) -> dict[str, str | None] | None:
        return {"start": self.start_rel, "end": self.end_rel} if self.mode == "frames" else None


def _approved_keyframes(root: Path, shot: dict[str, Any]) -> tuple[Path, str, Path | None, str | None] | None:
    """The shot's approved start keyframe (and its end keyframe, when that file exists), or None."""
    if not keyframe_is_approved(shot):
        return None
    block = keyframe_of(shot)
    start_rel = str(block["start"])
    start = resolve_rel(root, start_rel)
    if not start.is_file():
        return None
    end_rel = str(block["end"]) if block.get("end") else None
    end = resolve_rel(root, end_rel) if end_rel else None
    if end is None or not end.is_file():
        end, end_rel = None, None
    return start, start_rel, end, end_rel


def _plan_reference(root: Path, shot: dict[str, Any], requested: str, selectors: dict[str, Any]) -> RefPlan:
    """Pick frames or ingredients. ``auto`` is frames exactly when the shot has an approved start keyframe."""
    mode = str(requested or "auto").strip().lower()
    if mode not in REFERENCE_MODES:
        raise _fix("bad_reference_mode", f"'{requested}' is not a reference mode.",
                   f"Use one of: {', '.join(REFERENCE_MODES)}.")
    if mode == "ingredients":
        return RefPlan("ingredients", "you asked for ingredients")
    found = _approved_keyframes(root, shot)
    captured = bool(selectors["selectors"].get("frame_start_slot"))
    if mode == "frames" and found is None:
        raise _fix("frames_need_keyframe", f"Shot {shot.get('id')} has no approved start keyframe, so Frames mode has nothing to use.",
                   "Run keyframes, then storyboard approve, or use --reference-mode ingredients.")
    if mode == "frames" and not captured:
        raise _fix("flow_frames_unavailable", "Flow's Start and End frame controls are not captured in the selectors file.",
                   "Update the studio, or use --reference-mode ingredients.")
    if found is None:
        return RefPlan("ingredients", "no approved start keyframe for this shot")
    if not captured:
        return RefPlan("ingredients", "Flow's Frames controls are not captured in the selectors file yet")
    start, start_rel, end, end_rel = found
    why = f"approved start keyframe {start_rel}" + (f" and end keyframe {end_rel}" if end_rel else "")
    return RefPlan("frames", ("you asked for frames; " if mode == "frames" else "") + why, start, end, start_rel, end_rel)


# --------------------------------------------------------------------------- one shot: check, fill, submit


@dataclass(frozen=True)
class _Job:
    shot_id: str
    text: str
    aspect: str
    plan: RefPlan
    files: list[Path]
    excluded: list[Any]
    seconds: int = DEFAULT_FLOW_DURATION_SEC
    seconds_source: str = ""


def _flow_length(shot: dict[str, Any], requested: int | None, selectors: dict[str, Any]) -> tuple[int, str]:
    """The clip length for one shot and where it came from: the value passed in, else the shot's own length
    (``duration_sec``, then ``duration``), else the default. Shots shorter than Flow's minimum are raised to it (the
    clip is trimmed later); a shot longer than Flow can make is refused, because the clip would fall short of it."""
    if requested is not None:
        return int(requested), "the duration_sec you passed"
    spec = selectors["selectors"].get("duration_slider") or {}
    low, high = int(spec.get("min_seconds", 3)), int(spec.get("max_seconds", 15))
    for key in ("duration_sec", "duration"):
        try:
            raw = float(shot[key])
        except (KeyError, TypeError, ValueError):
            continue
        if raw <= 0:
            continue
        seconds, label = math.floor(raw + 0.5), f"the shot's {key} ({raw:g} s)"
        if seconds > high:
            raise _fix("flow_duration_out_of_range", f"{shot.get('id')} needs {raw:g} s, but Flow clips are {low} to {high} seconds.",
                       "Split the shot into shorter shots, or pass duration_sec to make a shorter clip on purpose.")
        if seconds < low:
            return low, f"{label}, raised to Flow's {low} s minimum"
        return seconds, label
    return DEFAULT_FLOW_DURATION_SEC, f"the default {DEFAULT_FLOW_DURATION_SEC} s (this shot has no duration_sec)"


def _preflight(root: Path, shot_id: str, *, auto_submit: bool, aspect: str | None, reference_mode: str,
               selectors: dict[str, Any], duration_sec: int | None = None, avatar: bool = False) -> _Job:
    """Every check that needs no browser: prompt, lint, lane mode, clip length, reference plan and the files to send."""
    text, shot = _shot_prompt(root, shot_id)
    seconds, seconds_source = _flow_length(shot, duration_sec, selectors)
    manifest = vault.load_manifest(root)
    aspect = aspect or project_aspect(manifest)
    # every rule the lint command runs; Flow's own length sets the avatar word budget (its voice stutters past it)
    verdict = lint_shot_prompt(manifest, shot, text, kind="video", duration_sec=seconds, avatar=avatar)
    errors = list(verdict.errors)
    if errors:
        raise _fix("prompt_lint_failed", f"The prompt for {shot_id} failed the lint: {'; '.join(errors)}",
                   "Fix the prompt (it must be self-contained and end with an Avoid: line), then run again.")
    if auto_submit and lanes.load_config().lane_f_mode != "auto_submit":
        raise _fix("auto_submit_off", "auto_submit was asked for, but Lane F is in assisted mode.",
                   "Switch with the lanes configure command (lane_f_mode auto_submit) if you want the studio to press Generate.")
    plan = _plan_reference(root, shot, reference_mode, selectors)
    if plan.mode == "frames":
        return _Job(shot_id, text, aspect, plan, [], [], seconds, seconds_source)
    refs = vault.shot_refs(root, shot_id)
    rels = [rel for rels in refs["characters"].values() for rel in rels]
    rels += [*refs["products"], *refs["locations"], *refs["style"]]
    files = [safe_resolve_inside(root, rel) for rel in rels]  # a manifest path can never point outside
    return _Job(shot_id, text, aspect, plan, files, list(refs["excluded"]), seconds, seconds_source)


def _retryable_here(err: StudioError) -> bool:
    """A failure worth one more try of the fill-in. A page that looked changed counts: the step never presses
    Generate, so trying again cannot spend, and a popover that was still sliding in is usually there the second time
    (Antigravity's 0.3.2 test, 4 Dec 2026). A real page change fails the second time too, with its detail."""
    failure = err.failure
    if failure.error_class is ErrorClass.CHALLENGE:
        return False  # a Google check is never retried
    return failure.error_class in (ErrorClass.RETRYABLE, ErrorClass.UI_CHANGED) or failure.code == "browser_error"


def _attempt(step: Callable[[], _T], notes: dict[str, Any] | None = None) -> tuple[_T, int]:
    """Run ``step``; on a passing browser error run it once more. Returns (result, attempts). When ``notes`` is
    given, a retried first failure is recorded there (``first_attempt_error``), so a report can say what went wrong."""
    try:
        return step(), 1
    except StudioError as err:
        if not _retryable_here(err):
            raise
        first = err
    if notes is not None:
        notes["first_attempt_error"] = {"code": first.failure.code, "detail": sanitize_detail(first.failure.detail)}
    _nap(RETRY_PAUSE_SEC)
    try:
        return step(), 2
    except StudioError as err:
        raise StudioError(with_detail(err.failure, f"gave up after 2 attempts; the first was {first.failure.code}")) from err


def _prepare(flow: FlowAdapter, root: Path, job: _Job, *, model: str, flow_assets: list[str],
             auto_submit: bool) -> tuple[list[Path], int]:
    """Everything up to (not including) Generate: project, settings, references, prompt, baseline.

    This is the part that may run twice. It never presses Generate, so a second try cannot spend credits twice."""
    flow.open_project()
    flow.configure_video(model=model, aspect=job.aspect, seconds=job.seconds,
                         reference_mode="Frames" if job.plan.mode == "frames" else "Ingredients")
    if job.plan.start is not None:
        left = flow.attach_frames(job.plan.start, job.plan.end)
    else:
        flow.add_library_ingredients(list(flow_assets))
        left = flow.attach_ingredients(job.files)
    if left and auto_submit:
        raise _fix("ingredients_need_human", f"{len(left)} reference image(s) must be dropped into Flow by hand first.",
                   "Run without auto_submit, drop the listed images into the Flow prompt, then press Generate.")
    flow.fill_prompt(job.text)
    # Clips already in this Flow project: download waits for one more than this (live check, 3 Dec 2026:
    # with a baseline of 0 an older clip could be taken while the new one had not appeared yet).
    baseline = flow.result_count()
    update_shot_state(root, job.shot_id, flow_result_baseline=baseline)
    return left, baseline


@studio_tool("studio_flow_generate", ("flow", "generate"))
def studio_flow_generate(
    *, project_dir: str, shot_id: str, auto_submit: bool = False, flow_assets: list[str] | None = None,
    model: str = DEFAULT_FLOW_MODEL, duration_sec: int | None = None, aspect: str | None = None,
    reference_mode: str = "auto", background: bool = True,
) -> dict[str, Any]:
    """Fill Flow for one shot: settings, saved Flow assets (e.g. your avatar), prompt. Assisted by default: you press Generate.

    duration_sec defaults to the shot's own length (the result says which value was used and why); the studio reads
    the length back from Flow and refuses to submit or hand over if it differs. aspect defaults to the film's frame
    shape (9:16 for a short). reference_mode is frames, ingredients or auto
    (frames when the shot has an approved start keyframe). background keeps the Chrome window where it is during
    an auto_submit run; an assisted run always brings it forward so you can press Generate."""
    root = Path(project_dir).expanduser()
    selectors = load_selectors()
    FlowAdapter(None, selectors).require_captured()  # type: ignore[arg-type]
    job = _preflight(root, shot_id, auto_submit=auto_submit, aspect=aspect, reference_mode=reference_mode,
                     selectors=selectors, duration_sec=duration_sec, avatar=bool(flow_assets))
    flow = _open_flow(root, selectors, auto_submit=auto_submit, background=background)
    assets = list(flow_assets or [])
    notes: dict[str, Any] = {}
    (left, _baseline), attempts = _attempt(lambda: _prepare(
        flow, root, job, model=model, flow_assets=assets, auto_submit=auto_submit), notes)
    update_shot_state(root, shot_id, flow_wave=None)  # a hand-run generate starts the shot over for the wave runner
    outcome = flow.submit(auto_submit=auto_submit)  # never retried: a second Generate would spend credits twice
    return {**_generate_report(root, job, left, outcome, attempts, flow.background, assets,
                               {"model": model, "duration_sec": job.seconds, "duration_source": job.seconds_source,
                                "aspect": job.aspect, "resolution": "720p", "count": 1}), **notes}


def _generate_report(root: Path, job: _Job, left: list[Path], outcome: dict[str, Any], attempts: int,
                     background: bool, assets: list[str], settings: dict[str, Any]) -> dict[str, Any]:
    status = "waiting_for_human" if outcome["waiting_for_human"] else "submitted"
    drop = [str(p.relative_to(root)) if p.is_relative_to(root) else str(p) for p in left]
    steps = (f"Drop these reference images into the Flow prompt: {', '.join(drop)}. " if drop else "") + (
        "Press Generate in Chrome, then run flow download." if status == "waiting_for_human"
        else "Wait for the clip, then run flow download.")
    frames = job.plan.mode == "frames"
    return {"ok": True, "status": status, "shot_id": job.shot_id, "ingredients": 0 if frames else len(job.files) - len(left),
            "flow_assets": [] if frames else assets, "drop_by_hand": drop,
            "excluded_refs": job.excluded, "reference_mode": job.plan.mode, "reference_reason": job.plan.reason,
            "frames": job.plan.frames_report(), "background": background, "attempts": attempts,
            "settings": settings, "submit": outcome, "next_step": steps}


# --------------------------------------------------------------------------- download one clip


def _collect_clip(root: Path, flow: FlowAdapter, shot_id: str, prompt: str, quality: str) -> dict[str, Any]:
    """Download the shot's finished clip by its prompt card, ingest it and run the take checks."""
    name = f"{shot_id}_flow_{quality}.mp4"
    dest = safe_resolve_inside(root, f"{INCOMING_REL}/{name}")
    flow.download_original(dest, quality, prompt=prompt)
    intake = downloads.watch_downloads(root, downloads_dir=str(root / INCOMING_REL), since_hours=1.0, settle_sec=0.0)
    entry = next((e for e in intake.get("ingested", []) if Path(e["source"]).name == name), None)
    if entry is None:
        reason = next((r["reason"] for r in intake.get("rejected", []) if Path(r["source"]).name == name), "already ingested")
        return {"ok": True, "status": "not_ingested", "shot_id": shot_id, "reason": reason, "intake": intake["metrics"]}
    # Same take checks as every other lane (pre-release review HIGH 11): never record an unjudged take.
    take = shots.register_take(root, shot_id, entry["dest"], lane="F")
    return {"ok": True, "status": "downloaded", "shot_id": shot_id, "path": entry["dest"], "sha256": entry["sha256"],
            "route": flow.last_download_route, "take": take.get("take_id") or take.get("take", {}).get("id"), "verdict": take.get("verdict"),
            "next_step": take.get("next_step") or (
                f"Review the take, then run: agstudio take choose --project-dir {root} --shot-id {shot_id} "
                f"--take-id {take.get('take_id') or 'TAKE_ID'}")}


@studio_tool("studio_flow_download", ("flow", "download"))
def studio_flow_download(*, project_dir: str, shot_id: str, quality: str = "720p") -> dict[str, Any]:
    """Download the finished Flow clip (720p original, or 360p draft; never the 4K upscale) and verify it into the project."""
    root = Path(project_dir).expanduser()
    selectors = load_selectors()
    FlowAdapter(None, selectors).require_captured()  # type: ignore[arg-type]
    prompt, _shot = _shot_prompt(root, shot_id)  # the shot must exist first (no path tricks in shot_id)
    safe_resolve_inside(root, f"{INCOMING_REL}/{shot_id}_flow_{quality}.mp4")
    browser, _info = _attach(root)
    flow = FlowAdapter(browser, selectors, sleep=_nap, clock=_now)
    flow.wait_for_result(int(shot_state(root, shot_id).get("flow_result_baseline") or 0), timeout=RESULT_WAIT_SEC)
    return _collect_clip(root, flow, shot_id, prompt, quality)


# --------------------------------------------------------------------------- the wave runner


def _refusal(code: str, message: str, action: str) -> dict[str, Any]:
    return failure_payload(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def _check_wave_options(wave_size: int, spacing_sec: float) -> None:
    if not 1 <= int(wave_size) <= MAX_WAVE_SIZE:
        raise _fix("bad_wave_size", f"A wave is 1 to {MAX_WAVE_SIZE} shots; {wave_size} was asked for.",
                   f"Pick a wave size between 1 and {MAX_WAVE_SIZE} (3 is the default).")
    if float(spacing_sec) < MIN_SUBMIT_SPACING_SEC:
        raise _fix("bad_spacing", f"Submits must be at least {MIN_SUBMIT_SPACING_SEC:.0f} seconds apart; {spacing_sec} was asked for.",
                   f"Use {MIN_SUBMIT_SPACING_SEC:.0f} seconds or more (22 is the default).")


def _wave_queue(root: Path, shot_ids: list[str] | None) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """The shots to run, in project order, and rows for those skipped because an earlier run already downloaded them."""
    manifest = load_manifest(root)
    chosen = list(shot_ids) if shot_ids else None
    wanted = shot_list(manifest, chosen)
    if chosen is None:  # default: approved keyframe, no chosen take yet
        wanted = [s for s in wanted if keyframe_is_approved(s) and chosen_take(s) is None]
    queue: list[str] = []
    skipped: dict[str, dict[str, Any]] = {}
    for shot in wanted:
        sid = str(shot["id"])
        if shot_state(root, sid).get("flow_wave") == "downloaded":
            skipped[sid] = {"shot_id": sid, "status": "skipped", "reason": "already downloaded by an earlier wave run"}
        else:
            queue.append(sid)
    return queue, skipped


def _row(shot_id: str, status: str, **extra: Any) -> dict[str, Any]:
    return {"shot_id": shot_id, "status": status, **extra}


def _failed_row(root: Path, shot_id: str, err: StudioError, **extra: Any) -> dict[str, Any]:
    failure = err.failure
    update_shot_state(root, shot_id, flow_wave="failed", flow_wave_reason=failure.message[:200])
    return _row(shot_id, "failed", code=failure.code, reason=failure.message, action=failure.action, **extra)


@dataclass(frozen=True)
class _WaveOpts:
    model: str
    duration_sec: int | None
    aspect: str | None
    reference_mode: str
    quality: str
    flow_assets: list[str]
    selectors: dict[str, Any]


def _submit_one(flow: FlowAdapter, root: Path, shot_id: str, opts: _WaveOpts) -> tuple[_Job, int, int]:
    """Check, fill and press Generate for one shot. Returns (job, baseline, attempts)."""
    job = _preflight(root, shot_id, auto_submit=True, aspect=opts.aspect, reference_mode=opts.reference_mode,
                     selectors=opts.selectors, duration_sec=opts.duration_sec, avatar=bool(opts.flow_assets))
    (_left, baseline), attempts = _attempt(lambda: _prepare(
        flow, root, job, model=opts.model, flow_assets=opts.flow_assets, auto_submit=True))
    flow.submit(auto_submit=True)
    update_shot_state(root, shot_id, flow_wave="submitted")
    return job, baseline, attempts


def _submit_wave(flow: FlowAdapter, root: Path, ids: list[str], opts: _WaveOpts,
                 rows: dict[str, dict[str, Any]]) -> tuple[list[str], int, int | None]:
    """Press Generate for each shot (shots already submitted by an earlier run are only collected).

    Returns (shots to collect, how many were submitted now, results count before the first new submit)."""
    collect: list[str] = []
    fresh, base = 0, None
    for shot_id in ids:
        if shot_state(root, shot_id).get("flow_wave") == "submitted":
            collect.append(shot_id)
            continue
        try:
            job, baseline, attempts = _submit_one(flow, root, shot_id, opts)
        except StudioError as err:
            if err.failure.error_class in _STOPPING:
                rows[shot_id] = _row(shot_id, "not_started", code=err.failure.code, reason=err.failure.message)
                _park(collect, rows)
                raise
            rows[shot_id] = _failed_row(root, shot_id, err)
            continue
        collect.append(shot_id)
        base = baseline if base is None else base
        fresh += 1
        rows[shot_id] = _row(shot_id, "submitted", reference_mode=job.plan.mode, attempts=attempts,
                             duration_sec=job.seconds, duration_source=job.seconds_source)
    return collect, fresh, base


def _park(collect: list[str], rows: dict[str, dict[str, Any]]) -> None:
    """Shots submitted but not yet collected when a wave stops stay ``pending``: a rerun collects them without
    submitting again."""
    for shot_id in collect:
        if rows.get(shot_id, {}).get("status") in (None, "submitted", "pending"):
            rows[shot_id] = {**rows.get(shot_id, {}), "shot_id": shot_id, "status": "pending",
                             "reason": "submitted; the run stopped before the clip was collected. Run the wave again."}


def _collect_wave(flow: FlowAdapter, root: Path, collect: list[str], opts: _WaveOpts, fresh: int, base: int | None,
                  rows: dict[str, dict[str, Any]]) -> None:
    """Wait once for the wave's results, then download each shot's clip by its prompt card and register the take."""
    flow.browser.keep_live()
    try:
        if fresh and base is not None:
            flow.wait_for_result(base + fresh - 1, timeout=RESULT_WAIT_SEC)
    except StudioError as err:
        if err.failure.code != "flow_result_timeout":
            _park(collect, rows)
            raise
    for shot_id in collect:
        try:
            _download_one(flow, root, shot_id, opts, rows)
        except StudioError as err:
            if err.failure.error_class in _STOPPING:
                _park(collect, rows)
                raise
            if err.failure.code == "flow_clip_not_found":
                rows[shot_id] = {**rows.get(shot_id, {}), "shot_id": shot_id, "status": "pending", "code": err.failure.code,
                                 "reason": "Flow has not finished this clip yet. Run the wave again to collect it, or run "
                                           "flow generate for this shot by hand to start it over."}
                continue
            mine = {k: v for k, v in rows.get(shot_id, {}).items() if k in _KEPT_ROW_KEYS}
            rows[shot_id] = _failed_row(root, shot_id, err, **mine)


def _download_one(flow: FlowAdapter, root: Path, shot_id: str, opts: _WaveOpts, rows: dict[str, dict[str, Any]]) -> None:
    prompt, _shot = _shot_prompt(root, shot_id)
    got = _collect_clip(root, flow, shot_id, prompt, opts.quality)
    mine = {k: v for k, v in rows.get(shot_id, {}).items() if k in _KEPT_ROW_KEYS}
    if got["status"] != "downloaded":
        rows[shot_id] = _row(shot_id, "failed", reason=f"the clip was not taken in: {got['reason']}", **mine)
        update_shot_state(root, shot_id, flow_wave="failed", flow_wave_reason=str(got["reason"])[:200])
        return
    update_shot_state(root, shot_id, flow_wave="downloaded", flow_wave_take=got["take"])
    rows[shot_id] = _row(shot_id, "downloaded", path=got["path"], take=got["take"], verdict=got["verdict"],
                         route=got["route"], **mine)


def _wave_report(queue: list[str], skipped: dict[str, dict[str, Any]], rows: dict[str, dict[str, Any]],
                 waves: int, stop: StudioError | None) -> dict[str, Any]:
    """The per-shot table, in project order, with a count per status."""
    order = [*skipped, *queue]
    table = [skipped.get(s) or rows.get(s) or _row(s, "not_started", reason="the run stopped before this shot") for s in order]
    summary = dict(Counter(r["status"] for r in table))
    done = summary.get("downloaded", 0)
    pending = summary.get("pending", 0)
    next_step = ("Nothing to do: every selected shot is already downloaded or has a chosen take." if not table else
                 f"{done} clip(s) downloaded; review the takes, then choose each with take choose."
                 + (f" {pending} clip(s) are not ready: run flow wave again to collect them (no credits are spent twice)."
                    if pending else ""))
    body = {"waves": waves, "shots": table, "summary": summary, "next_step": next_step}
    if stop is None:
        return {"ok": True, "status": "finished", **body}
    return {**failure_payload(stop.failure), "status": "stopped", **body}


@studio_tool("studio_flow_wave", ("flow", "wave"))
def studio_flow_wave(
    *, project_dir: str, shot_ids: list[str] | None = None, wave_size: int = DEFAULT_WAVE_SIZE,
    spacing_sec: float = DEFAULT_SPACING_SEC, model: str = DEFAULT_FLOW_MODEL, duration_sec: int | None = None,
    aspect: str | None = None, reference_mode: str = "auto", quality: str = "720p",
    flow_assets: list[str] | None = None,
) -> dict[str, Any]:
    """Make many shots in Flow, a few at a time: submit a wave of shots spaced apart, wait once, download each clip.

    Needs Lane F in auto_submit mode. Without shot_ids it takes every shot with an approved keyframe and no chosen
    take. A rerun skips shots already downloaded and only collects clips submitted earlier, so credits are never
    spent twice. Shots that fail are listed with the reason and the run goes on."""
    root = Path(project_dir).expanduser()
    selectors = load_selectors()
    FlowAdapter(None, selectors).require_captured()  # type: ignore[arg-type]
    if lanes.load_config().lane_f_mode != "auto_submit":
        return _refusal("wave_needs_auto_submit", "The wave runner presses Generate for you, but Lane F is in assisted mode.",
                        "Switch with: agstudio lanes configure --lane-f-mode auto_submit (then run the wave again).")
    _check_wave_options(wave_size, spacing_sec)
    queue, skipped = _wave_queue(root, shot_ids)
    rows: dict[str, dict[str, Any]] = {}
    if not queue:
        return _wave_report(queue, skipped, rows, 0, None)
    opts = _WaveOpts(model, duration_sec, aspect, reference_mode, quality, list(flow_assets or []), selectors)
    flow = _open_flow(root, selectors, auto_submit=True, background=True, spacing_sec=spacing_sec)
    waves, stop = 0, None
    for start in range(0, len(queue), int(wave_size)):
        waves += 1
        try:
            collect, fresh, base = _submit_wave(flow, root, queue[start:start + int(wave_size)], opts, rows)
            _collect_wave(flow, root, collect, opts, fresh, base, rows)
        except StudioError as err:
            stop = err
            break
    return _wave_report(queue, skipped, rows, waves, stop)
