"""Registry tools for Lane F: studio_browser_setup, studio_browser_selftest, studio_flow_generate, studio_flow_download."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio import downloads, lanes, shots, vault
from antigravity_studio.browser import chrome
from antigravity_studio.browser.agent_browser import AgentBrowser, resolve_binary
from antigravity_studio.browser.flow import FlowAdapter, load_selectors, selectors_status
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import safe_resolve_inside
from antigravity_studio.production_common import project_aspect, shot_state, update_shot_state
from antigravity_studio.prompt_lint import lint_prompt, manifest_forbidden_terms, shot_kind_of
from antigravity_studio.tool_registry import studio_tool

INCOMING_REL = "assets/incoming"
EVIDENCE_REL = "verification/browser"
RESULT_WAIT_SEC = 300.0  # Flow takes 60-90 s per clip; download waits for it
DEFAULT_FLOW_MODEL = "Omni 1.2 Flash"  # Flow's video default from 5 Dec 2026 (Omni 1.1 and Veo 3.1 Fast/Quality retire)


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


@studio_tool("studio_flow_generate", ("flow", "generate"))
def studio_flow_generate(
    *, project_dir: str, shot_id: str, auto_submit: bool = False, flow_assets: list[str] | None = None,
    model: str = DEFAULT_FLOW_MODEL, duration_sec: int = 8, aspect: str | None = None,
) -> dict[str, Any]:
    """Fill Flow for one shot: settings, saved Flow assets (e.g. your avatar), prompt. Assisted by default: you press Generate.

    aspect defaults to the film's frame shape (9:16 for a short)."""
    root = Path(project_dir).expanduser()
    selectors = load_selectors()
    FlowAdapter(None, selectors).require_captured()  # type: ignore[arg-type]
    text, _shot = _shot_prompt(root, shot_id)
    manifest = vault.load_manifest(root)
    aspect = aspect or project_aspect(manifest)
    verdict = lint_prompt(text, shot_kind=shot_kind_of(_shot), forbidden_terms=manifest_forbidden_terms(manifest))
    if not verdict.ok:
        raise _fix("prompt_lint_failed", f"The prompt for {shot_id} failed the lint: {'; '.join(verdict.errors)}",
                   "Fix the prompt (it must be self-contained and end with an Avoid: line), then run again.")
    if auto_submit and lanes.load_config().lane_f_mode != "auto_submit":
        raise _fix("auto_submit_off", "auto_submit was asked for, but Lane F is in assisted mode.",
                   "Switch with the lanes configure command (lane_f_mode auto_submit) if you want the studio to press Generate.")
    refs = vault.shot_refs(root, shot_id)
    rels = [rel for rels in refs["characters"].values() for rel in rels]
    rels += [*refs["products"], *refs["locations"], *refs["style"]]
    files = [safe_resolve_inside(root, rel) for rel in rels]  # a manifest path can never point outside
    browser, _info = _attach(root)
    flow = FlowAdapter(browser, selectors)
    flow.open_project()
    flow.configure_video(model=model, aspect=aspect, seconds=duration_sec)
    flow.add_library_ingredients(list(flow_assets or []))
    left = flow.attach_ingredients(files)
    if left and auto_submit:
        raise _fix("ingredients_need_human", f"{len(left)} reference image(s) must be dropped into Flow by hand first.",
                   "Run without auto_submit, drop the listed images into the Flow prompt, then press Generate.")
    flow.fill_prompt(text)
    # Clips already in this Flow project: download waits for one more than this (live check, 3 Dec 2026:
    # with a baseline of 0 an older clip could be taken while the new one had not appeared yet).
    baseline = flow.result_count()
    update_shot_state(root, shot_id, flow_result_baseline=baseline)
    outcome = flow.submit(auto_submit=auto_submit)
    status = "waiting_for_human" if outcome["waiting_for_human"] else "submitted"
    drop = [str(p.relative_to(root)) if p.is_relative_to(root) else str(p) for p in left]
    steps = (f"Drop these reference images into the Flow prompt: {', '.join(drop)}. " if drop else "") + (
        "Press Generate in Chrome, then run flow download." if status == "waiting_for_human"
        else "Wait for the clip, then run flow download.")
    return {"ok": True, "status": status, "shot_id": shot_id, "ingredients": len(files) - len(left),
            "flow_assets": list(flow_assets or []), "drop_by_hand": drop, "excluded_refs": refs["excluded"],
            "settings": {"model": model, "duration_sec": duration_sec, "aspect": aspect, "resolution": "720p", "count": 1},
            "submit": outcome, "next_step": steps}


@studio_tool("studio_flow_download", ("flow", "download"))
def studio_flow_download(*, project_dir: str, shot_id: str, quality: str = "720p") -> dict[str, Any]:
    """Download the finished Flow clip (720p original, or 360p draft; never the 4K upscale) and verify it into the project."""
    root = Path(project_dir).expanduser()
    selectors = load_selectors()
    FlowAdapter(None, selectors).require_captured()  # type: ignore[arg-type]
    prompt, _shot = _shot_prompt(root, shot_id)  # the shot must exist first (no path tricks in shot_id)
    name = f"{shot_id}_flow_{quality}.mp4"
    dest = safe_resolve_inside(root, f"{INCOMING_REL}/{name}")
    browser, _info = _attach(root)
    flow = FlowAdapter(browser, selectors)
    flow.wait_for_result(int(shot_state(root, shot_id).get("flow_result_baseline") or 0), timeout=RESULT_WAIT_SEC)
    incoming = root / INCOMING_REL
    flow.download_original(dest, quality, prompt=prompt)
    intake = downloads.watch_downloads(root, downloads_dir=str(incoming), since_hours=1.0, settle_sec=0.0)
    entry = next((e for e in intake.get("ingested", []) if Path(e["source"]).name == name), None)
    if entry is None:
        reason = next((r["reason"] for r in intake.get("rejected", []) if Path(r["source"]).name == name), "already ingested")
        return {"ok": True, "status": "not_ingested", "shot_id": shot_id, "reason": reason, "intake": intake["metrics"]}
    # Same take checks as every other lane (pre-release review HIGH 11): never record an unjudged take.
    take = shots.register_take(root, shot_id, entry["dest"], lane="F")
    return {"ok": True, "status": "downloaded", "shot_id": shot_id, "path": entry["dest"], "sha256": entry["sha256"],
            "take": take.get("take_id") or take.get("take", {}).get("id"), "verdict": take.get("verdict"),
            "next_step": take.get("next_step") or (
                f"Review the take, then run: agstudio take choose --project-dir {root} --shot-id {shot_id} "
                f"--take-id {take.get('take_id') or 'TAKE_ID'}")}
