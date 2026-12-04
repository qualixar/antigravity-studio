"""Chained keyframes and Gate 2A approval: no video is made until a shot's keyframe is approved.

Keyframes are made shot by shot. Each one takes the vault's approved plates for that shot plus the
previous shot's start keyframe as a reference (the chaining pattern), so the look carries forward.
Lane K calls Nano Banana; lanes F and H write a hand-off entry the user (or Flow) completes, and the
Downloads intake brings the picture back.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio import (
    google_media,
    keyframe_gate,
    keyframe_refs,
    lanes,
    model_caps,
    progress,
    prompt_lint,
    scene_breakdown,
)
from antigravity_studio.errors import StudioError, failure_payload
from antigravity_studio.hashing import read_json, sha256_file
from antigravity_studio.production_common import (
    avoid_line,
    decide_route,
    fix_input,
    get_shot,
    keyframe_of,
    load_manifest,
    project_aspect,
    resolve_rel,
    shot_list,
    shot_prompt,
    update_shot_state,
    write_handoff_entry,
)

KEYFRAME_DIR = "keyframes"
HANDOFF_FILE = "keyframes.md"
MAX_CANDIDATES = 4
CHAIN_NOTE = (
    "The last attached image is this scene's opening picture; keep its lighting, palette and "
    "camera feel so the two frames sit together."
)
COMPOSITE_NOTE = (
    "One reference picture shows {names} side by side, left to right: they are the background characters "
    "of this shot, and keep their faces, hair and clothes as shown."
)
BREAKDOWN_WARNING = (
    "This project has no finished scene breakdown (each scene's action and camera coverage). Keyframes were "
    "made anyway; run scene breakdown with --write-template and write the coverage with the person next time."
)
_STATUS_SCORE = {"PASS": 3, "WARN": 2, "NEEDS_HUMAN": 1, "FAIL": 0}


# --------------------------------------------------------------------------- planning


def build_keyframe_prompt(
    project_dir: Path, shot: dict[str, Any], chained: bool, composite_names: list[str] | None = None,
) -> str:
    from antigravity_studio import vault

    parts = [vault.identity_block(project_dir, str(shot["id"])).strip(), shot_prompt(shot, "keyframe")]
    if composite_names:
        parts.append(COMPOSITE_NOTE.format(names=", ".join(composite_names)))
    if chained:
        parts.append(CHAIN_NOTE)
    parts.append(avoid_line(shot))
    return "\n\n".join(p for p in parts if p)


def _display_names(project_dir: Path, cids: tuple[str, ...]) -> list[str]:
    from antigravity_studio import vault

    names: list[str] = []
    for cid in cids:
        try:
            names.append(str(vault.character(project_dir, cid).get("name") or cid))
        except (KeyError, StopIteration):
            names.append(cid)
    return names


def _previous_start(manifest: dict[str, Any], shot_id: str, made: dict[str, str]) -> str | None:
    """The previous shot's start keyframe: approved in the manifest, else made earlier in this run."""
    previous = None
    for shot in manifest["shots"]:
        if str(shot.get("id")) == shot_id:
            break
        previous = shot
    if previous is None:
        return None
    pid = str(previous.get("id"))
    kf = keyframe_of(previous)
    if kf.get("status") == "approved" and kf.get("start"):
        return str(kf["start"])
    return made.get(pid)


def _plan_shot(
    project_dir: Path, manifest: dict[str, Any], shot: dict[str, Any], model: str, will_chain: bool,
) -> dict[str, Any]:
    from antigravity_studio import vault

    shot_id = str(shot["id"])
    plan = keyframe_refs.plan_keyframe_refs(shot_id, vault.shot_refs(project_dir, shot_id), model, will_chain)
    names = _display_names(project_dir, plan.composite_members)
    prompt = build_keyframe_prompt(project_dir, shot, will_chain, names)
    known = model in model_caps.MODEL_CAPS
    lint = prompt_lint.lint_prompt(
        prompt, model_id=model if known else None,
        ref_counts=plan.counts(will_chain) if known else None,
        forbidden_terms=prompt_lint.manifest_forbidden_terms(manifest),
        shot_kind=prompt_lint.shot_kind_of(shot),
        characters=prompt_lint.shot_characters(shot),
        allowed_elements=prompt_lint.manifest_allowed_elements(manifest),
    )
    if not lint.ok:
        raise fix_input("prompt_lint_failed", f"The keyframe prompt for {shot_id} failed its checks.",
                        "Fix the prompt in the project file, then run storyboard generate again.",
                        "; ".join(lint.errors))
    return {"shot": shot, "shot_id": shot_id, "plan": plan, "refs": plan.flat(), "prompt": prompt,
            "aspect": project_aspect(manifest), "warnings": list(lint.warnings)}


def _make_composite(project_dir: Path, plan: dict[str, Any]) -> None:
    """Build the cast composite (if the shot needs one) and record its SHA-256 in the shot's state."""
    ref_plan = plan["plan"]
    if ref_plan.composite_rel:
        record = keyframe_refs.build_cast_composite(project_dir, ref_plan)
        update_shot_state(project_dir, plan["shot_id"], cast_composite=record)


# --------------------------------------------------------------------------- generation


def _score(report: dict[str, Any], index: int) -> tuple[int, int]:
    return (_STATUS_SCORE.get(str(report["status"]), 0), -index)


def _make_candidates(
    project_dir: Path, manifest: dict[str, Any], plan: dict[str, Any], prev_rel: str | None,
    model: str, candidates: int,
) -> dict[str, Any]:
    refs = [resolve_rel(project_dir, r) for r in plan["refs"]]
    if prev_rel:
        refs.append(resolve_rel(project_dir, prev_rel))
    scored: list[tuple[tuple[int, int], str, dict[str, Any], float]] = []
    for n in range(1, candidates + 1):
        rel = f"{KEYFRAME_DIR}/{plan['shot_id']}_cand{n}.png"
        made = google_media.generate_image(
            prompt=plan["prompt"], reference_paths=refs, model=model,
            out_path=resolve_rel(project_dir, rel), aspect=plan.get("aspect", "16:9"), project_dir=project_dir)
        report = keyframe_gate.evaluate_keyframe(project_dir, manifest, plan["shot"], rel)
        scored.append((_score(report, n), rel, report, float(made["usd"])))
    best = max(scored, key=lambda s: s[0])
    return {"keyframe": best[1], "gate": best[2]["status"], "candidates": [s[1] for s in scored],
            "usd": round(sum(s[3] for s in scored), 6)}


def _handoff_body(plan: dict[str, Any], prev_rel: str | None, lane: str) -> tuple[str, str]:
    target = f"{KEYFRAME_DIR}/{plan['shot_id']}_cand1.png"
    refs = [*plan["refs"], *([prev_rel] if prev_rel else [])]
    ref_lines = "\n".join(f"- `{r}`" for r in refs) or "- none"
    how = ("Paste the prompt into Google Flow (Nano Banana) with these as Ingredients."
           if lane == "F" else "Make this picture with your own image tool using these references.")
    shape = f"Frame shape: {plan['aspect']}.\n" if plan.get("aspect") else ""
    body = (f"{how}\n{shape}\nSave the result as `{target}` (or drop it in Downloads for intake).\n\n"
            f"References, in order:\n{ref_lines}\n\nPrompt:\n\n{plan['prompt']}")
    return body, target


def generate_keyframes(
    project_dir: Path | str, shot_ids: list[str] | None = None, candidates: int = 2,
    lane: str | None = None,
) -> dict[str, Any]:
    """Make start keyframes for each selected shot in order. Prompt problems stop before any spend."""
    root = Path(project_dir).expanduser()
    if not 1 <= candidates <= MAX_CANDIDATES:
        raise fix_input("bad_candidates", f"Candidates must be between 1 and {MAX_CANDIDATES}.",
                        "Choose a smaller number of candidates per shot.")
    manifest = load_manifest(root)
    selected = shot_list(manifest, shot_ids)
    decision = decide_route("keyframe", lane=lane)
    model = decision.model if decision.lane == "K" and decision.model else lanes.DEFAULT_IMAGE_MODEL
    chosen_ids = [str(s["id"]) for s in selected]
    plans = [
        _plan_shot(root, manifest, s, model, will_chain=_will_chain(manifest, str(s["id"]), chosen_ids))
        for s in selected
    ]
    for plan in plans:  # after every lint passed, before any spend: composites are local and free
        _make_composite(root, plan)
    results: list[dict[str, Any]] = []
    made: dict[str, str] = {}
    total = len(plans)
    try:
        for index, plan in enumerate(plans):
            progress.emit(root, "storyboard", 100.0 * index / total, f"shot {plan['shot_id']} ({index + 1} of {total})")
            outcome = _run_shot(root, manifest, plan, decision.lane, model, candidates, made)
            results.append(outcome)
            if not outcome.get("ok"):
                break
            if outcome.get("keyframe"):
                made[plan["shot_id"]] = outcome["keyframe"]
    finally:
        finished = len(results) == total and all(r.get("ok") for r in results)
        progress.emit(root, "storyboard", 100.0 if finished else 100.0 * len(results) / max(total, 1),
                      f"{len(results)} of {total} shots done" if total else "no shots", done=True)
    out = {"ok": all(r.get("ok") for r in results), "lane": decision.lane, "model": model,
           "reason": decision.reason, "shots": results}
    if not scene_breakdown.analyze(manifest)["complete"]:
        out = {**out, "scene_breakdown_missing": True, "scene_breakdown_warning": BREAKDOWN_WARNING}
    return out


def _will_chain(manifest: dict[str, Any], shot_id: str, chosen_ids: list[str]) -> bool:
    ids = [str(s.get("id")) for s in manifest["shots"]]
    if shot_id not in ids or ids.index(shot_id) == 0:
        return False
    previous = manifest["shots"][ids.index(shot_id) - 1]
    kf = keyframe_of(previous)
    return bool((kf.get("status") == "approved" and kf.get("start")) or str(previous.get("id")) in chosen_ids)


def _run_shot(
    root: Path, manifest: dict[str, Any], plan: dict[str, Any], lane: str, model: str, candidates: int,
    made: dict[str, str],
) -> dict[str, Any]:
    from antigravity_studio import vault

    shot_id = plan["shot_id"]
    prev_rel = _previous_start(manifest, shot_id, made)
    if lane != "K":
        body, target = _handoff_body(plan, prev_rel, lane)
        handoff = write_handoff_entry(root, HANDOFF_FILE, "Keyframe hand-off", shot_id, body)
        update_shot_state(root, shot_id, keyframe_status="waiting_for_intake", keyframe_target=target)
        return {"ok": True, "shot_id": shot_id, "status": "waiting_for_intake", "handoff": handoff,
                "target": target, "chained_from": prev_rel}
    try:
        made_info = _make_candidates(root, manifest, plan, prev_rel, model, candidates)
    except StudioError as exc:
        return {"shot_id": shot_id, **failure_payload(exc.failure)}
    vault.record_keyframe(root, shot_id, "start", made_info["keyframe"], "candidate")
    update_shot_state(root, shot_id, keyframe_status="candidate")
    return {"ok": True, "shot_id": shot_id, "status": "candidate", "chained_from": prev_rel, **made_info}


def register_keyframe(project_dir: Path | str, shot_id: str, rel: str) -> dict[str, Any]:
    """Record a keyframe brought back by intake (or made by hand) as this shot's candidate."""
    from antigravity_studio import vault

    root = Path(project_dir).expanduser()
    get_shot(load_manifest(root), shot_id)
    path = resolve_rel(root, rel)
    if not path.is_file():
        raise fix_input("keyframe_missing", f"The file {rel} does not exist.",
                        "Check the path, or run intake first.")
    from PIL import Image

    try:
        with Image.open(path) as handle:
            handle.verify()
    except (OSError, ValueError, SyntaxError) as exc:
        raise fix_input("keyframe_unreadable", f"{rel} is not a readable image.",
                        "Use a PNG, JPEG or WEBP file.", str(exc)) from exc
    vault.record_keyframe(root, shot_id, "start", rel, "candidate")
    update_shot_state(root, shot_id, keyframe_status="candidate")
    return {"ok": True, "shot_id": shot_id, "keyframe": rel, "sha256": sha256_file(path)}


# --------------------------------------------------------------------------- Gate 2A


def check_keyframe(project_dir: Path | str, shot_id: str) -> dict[str, Any]:
    """Gate 2A for one shot's start keyframe."""
    root = Path(project_dir).expanduser()
    manifest = load_manifest(root)
    shot = get_shot(manifest, shot_id)
    rel = keyframe_of(shot).get("start")
    if not rel:
        raise fix_input("no_keyframe", f"Shot {shot_id} has no keyframe yet.",
                        "Run storyboard generate (or register a keyframe) first.")
    return keyframe_gate.evaluate_keyframe(root, manifest, shot, str(rel))


def _saved_report(root: Path, shot_id: str, rel: str) -> dict[str, Any] | None:
    path = resolve_rel(root, keyframe_gate.report_rel(shot_id, rel))
    if not path.is_file():
        return None
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _approval_verdict(root: Path, shot: dict[str, Any], override: bool) -> tuple[bool, str]:
    shot_id, kf = str(shot["id"]), keyframe_of(shot)
    rel = kf.get("start")
    if not rel:
        return False, "no keyframe"
    path = resolve_rel(root, str(rel))
    if not path.is_file():
        return False, "keyframe file is missing"
    if override:
        return True, "approved by a human override"
    report = _saved_report(root, shot_id, str(rel))
    if report is None:
        return False, "Gate 2A has not been run (use keyframes)"
    if report.get("sha256") != sha256_file(path):
        return False, "the keyframe changed after Gate 2A ran; run keyframes again"
    if report.get("status") != "PASS":
        return False, f"Gate 2A says {report.get('status')}: {report['combined'].get('reason', '')}"
    return True, "Gate 2A PASS"


def approve_storyboard(
    project_dir: Path | str, shot_ids: list[str] | None = None, note: str = "",
    override_human: bool = False,
) -> dict[str, Any]:
    """Approve keyframes whose Gate 2A is PASS; a human may override one by recording a note."""
    from antigravity_studio import vault

    if override_human and not note.strip():
        raise fix_input("override_needs_note", "A human override needs a note saying why.",
                        "Add a note that explains your decision.")
    if override_human and not shot_ids:
        raise fix_input("override_needs_shots", "A human override must name the shots it covers.",
                        "Pass the shot ids you looked at and want to approve.")
    root = Path(project_dir).expanduser()
    manifest = load_manifest(root)
    approved: list[str] = []
    skipped: list[dict[str, str]] = []
    for shot in shot_list(manifest, shot_ids):
        shot_id = str(shot["id"])
        if keyframe_of(shot).get("status") == "approved" and shot_ids is None:
            continue
        ok, why = _approval_verdict(root, shot, override_human)
        if not ok:
            skipped.append({"shot_id": shot_id, "reason": why})
            continue
        vault.record_keyframe(root, shot_id, "start", str(keyframe_of(shot)["start"]), "approved")
        extra = {"human_override": {"note": note.strip()}} if override_human else {}
        update_shot_state(root, shot_id, keyframe_status="approved", **extra)
        approved.append(shot_id)
    attention = [s for s in skipped if s["reason"] != "no keyframe"]
    if not approved and attention:
        # Live E2E fix (3 Dec): this used to answer ok with nothing approved, and agents only read "ok".
        why = "; ".join(f"{s['shot_id']}: {s['reason']}" for s in attention)
        raise fix_input("nothing_approved", f"No keyframe was approved ({why}).",
                        "Fix or regenerate those keyframes, or approve them yourself with --override-human, "
                        "--shot-ids and a --note saying why.")
    return {"ok": True, "approved": approved, "skipped": skipped, "needs_attention": attention}


def keyframe_is_approved(manifest_shot: dict[str, Any]) -> bool:
    kf = keyframe_of(manifest_shot)
    return kf.get("status") == "approved" and bool(kf.get("start"))
