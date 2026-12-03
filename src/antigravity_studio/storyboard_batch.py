"""Storyboard keyframes through the Gemini Batch API: half price, collected later.

A shot goes into the batch when its keyframe needs nothing that does not exist yet: the first shot, a shot
whose previous shot already has an approved keyframe (it chains from that one), or every shot when chaining
is turned off. A shot that would chain from a keyframe still being made is skipped with the reason, so the
user can make it with ``storyboard generate`` or batch it after approving the shot before it.
``collect`` writes the pictures, runs Gate 2A on each candidate and records the best one, as the normal path does.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from antigravity_studio import batch_media, google_media, keyframe_gate, lanes, storyboard
from antigravity_studio.production_common import (
    fix_input,
    get_shot,
    keyframe_of,
    load_manifest,
    project_aspect,
    resolve_rel,
    shot_list,
    update_shot_state,
)

PURPOSE = "keyframes"
POLL_SEC = 20.0


def _approved_previous(manifest: dict[str, Any], shot_id: str) -> tuple[bool, str | None]:
    """(is_first_shot, previous shot's approved start keyframe or None)."""
    ids = [str(s.get("id")) for s in manifest["shots"]]
    index = ids.index(shot_id)
    if index == 0:
        return True, None
    kf = keyframe_of(manifest["shots"][index - 1])
    return False, (str(kf["start"]) if kf.get("status") == "approved" and kf.get("start") else None)


def _shot_items(root: Path, manifest: dict[str, Any], shot: dict[str, Any], model: str, chain: bool,
                candidates: int) -> tuple[list[dict[str, Any]], str | None]:
    sid = str(shot["id"])
    first, previous = _approved_previous(manifest, sid)
    if chain and not first and previous is None:
        return [], (f"Shot {sid} chains from the shot before it, which has no approved keyframe yet. Approve that "
                    "one first, make this shot with storyboard generate, or batch with --no-chain.")
    plan = storyboard._plan_shot(root, manifest, shot, model, will_chain=bool(chain and previous))
    refs = [resolve_rel(root, r) for r in plan["refs"]]
    if chain and previous:
        refs.append(resolve_rel(root, previous))
    items = [{"key": f"{sid}_cand{n}", "shot_id": sid, "purpose": PURPOSE, "chained_from": previous if chain else None,
              "out": f"{storyboard.KEYFRAME_DIR}/{sid}_cand{n}.png", "prompt": plan["prompt"], "refs": refs}
             for n in range(1, candidates + 1)]
    return items, None


def batch_keyframes(
    project_dir: Path | str, shot_ids: list[str] | None = None, candidates: int = 2, chain: bool = True,
) -> dict[str, Any]:
    """Send keyframes for the selected shots as one Batch API job at half price. Prompt problems stop first."""
    root = Path(project_dir).expanduser()
    if not 1 <= candidates <= storyboard.MAX_CANDIDATES:
        raise fix_input("bad_candidates", f"Candidates must be between 1 and {storyboard.MAX_CANDIDATES}.",
                        "Choose a smaller number of candidates per shot.")
    manifest = load_manifest(root)
    model = lanes.DEFAULT_IMAGE_MODEL
    items: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for shot in shot_list(manifest, shot_ids):
        if shot_ids is None and keyframe_of(shot).get("status") == "approved":
            sid = str(shot["id"])
            skipped.append({
                "shot_id": sid,
                "reason": f"Shot {sid} already has an approved keyframe (pass --shot-ids {sid} to replace it).",
            })
            continue
        shot_items, why = _shot_items(root, manifest, shot, model, chain, candidates)
        if why:
            skipped.append({"shot_id": str(shot["id"]), "reason": why})
        items.extend(shot_items)
    if not items:
        raise fix_input("nothing_to_batch", "No selected shot can go in a batch yet.",
                        "Approve the previous shot's keyframe, run storyboard generate, or use --no-chain.",
                        "; ".join(s["reason"] for s in skipped))
    sent = batch_media.submit_images(root, items, model=model, aspect=project_aspect(manifest),
                                     display_name=f"agstudio-keyframes-{root.name}"[:120])
    batched = sorted({str(i["shot_id"]) for i in items})
    names = [str(j["name"]) for j in sent["jobs"]]
    for sid in batched:
        update_shot_state(root, sid, keyframe_status="batch_pending", keyframe_batches=names)
    return {"ok": True, "model": model, "shots": batched, "skipped": skipped, "jobs": names,
            "images": sent["images"], "usd": sent["usd"], "unit_usd": sent["unit_usd"], "basis": sent["basis"],
            "reused": [str(j["name"]) for j in sent["jobs"] if j.get("reused")],
            "next_step": "Google usually finishes in minutes (24 hours at most). Run agstudio storyboard collect."}


def _best_for_shot(root: Path, manifest: dict[str, Any], sid: str, rels: list[str], unit_usd: float) -> dict[str, Any]:
    from antigravity_studio import vault

    shot = get_shot(manifest, sid)
    scored = []
    for n, rel in enumerate(sorted(rels), start=1):
        report = keyframe_gate.evaluate_keyframe(root, manifest, shot, rel)
        scored.append((storyboard._score(report, n), rel, report))
    best = max(scored, key=lambda s: s[0])
    vault.record_keyframe(root, sid, "start", best[1], "candidate")
    update_shot_state(root, sid, keyframe_status="candidate")
    return {"ok": True, "shot_id": sid, "status": "candidate", "keyframe": best[1], "gate": best[2]["status"],
            "candidates": [s[1] for s in scored], "usd": round(unit_usd * len(scored), 6)}


def _finish_job(root: Path, job: dict[str, Any], outcome: dict[str, Any]) -> list[dict[str, Any]]:
    manifest = load_manifest(root)
    unit = float(job.get("usd") or 0.0) / max(len(job.get("items") or []), 1)
    by_shot: dict[str, list[str]] = {}
    for item in job.get("items") or []:
        if item.get("purpose") == PURPOSE and str(item["out"]) in outcome["written"]:
            by_shot.setdefault(str(item["shot_id"]), []).append(str(item["out"]))
    results = [_best_for_shot(root, manifest, sid, rels, unit) for sid, rels in sorted(by_shot.items())]
    cancelled = outcome.get("state") == "JOB_STATE_CANCELLED"
    for sid in sorted({str(i["shot_id"]) for i in job.get("items") or [] if i.get("purpose") == PURPOSE} - set(by_shot)):
        if cancelled:
            update_shot_state(root, sid, keyframe_status="cancelled")
            results.append({"ok": True, "shot_id": sid, "status": "cancelled",
                            "message": "Batch was cancelled; reserved budget was released.",
                            "action": "Run storyboard generate or storyboard batch again when ready."})
        else:
            update_shot_state(root, sid, keyframe_status="batch_failed")
            results.append({"ok": False, "shot_id": sid, "status": "batch_failed",
                            "message": "No picture came back for this shot.",
                            "action": "Run storyboard generate for it, or batch it again."})
    return results


def collect_keyframes(project_dir: Path | str, batch: str | None = None, wait_minutes: float = 0) -> dict[str, Any]:
    """Collect finished keyframe batches (all open ones, or one by name); wait up to ``wait_minutes`` for them."""
    root = Path(project_dir).expanduser()
    names = [batch] if batch else [str(j["name"]) for j in batch_media.open_jobs(root)]
    if not names:
        return {"ok": True, "jobs": [], "shots": [], "message": "No batch jobs are waiting."}
    deadline = time.monotonic() + max(0.0, float(wait_minutes)) * 60.0
    outcomes: dict[str, dict[str, Any]] = {}
    while True:
        for name in names:
            if name not in outcomes or not outcomes[name]["done"]:
                outcomes[name] = batch_media.collect(root, name)
        if all(o["done"] for o in outcomes.values()) or time.monotonic() >= deadline:
            break
        google_media._sleep(POLL_SEC)
    jobs = batch_media.load_jobs(root)
    shots: list[dict[str, Any]] = []
    for name, outcome in outcomes.items():
        if outcome["done"] and not outcome.get("already_collected"):
            shots.extend(_finish_job(root, jobs[name], outcome))
    waiting = [n for n, o in outcomes.items() if not o["done"]]
    cancelled_only = bool(outcomes) and all(o.get("state") == "JOB_STATE_CANCELLED" for o in outcomes.values())
    job_ok = all(o["ok"] or o.get("state") == "JOB_STATE_CANCELLED" for o in outcomes.values())
    next_step = (
        "Run agstudio storyboard collect again in a few minutes." if waiting
        else "Batch cancelled and reserved budget released. Run storyboard generate or storyboard batch when ready."
        if cancelled_only
        else "Run agstudio keyframes, then agstudio storyboard approve."
    )
    return {"ok": job_ok and all(s["ok"] for s in shots),
            "jobs": [{k: o.get(k) for k in ("name", "state", "done", "failed")} for o in outcomes.values()],
            "shots": shots, "waiting": waiting, "next_step": next_step}


def cancel_batch(project_dir: Path | str, batch: str) -> dict[str, Any]:
    return batch_media.cancel(Path(project_dir).expanduser(), batch)
