"""Registry tools for storyboard, shots, takes, identity and prompt checks (one MCP tool + one CLI each)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio import identity_gate, shots, storyboard, storyboard_batch
from antigravity_studio.frames import sample_frames
from antigravity_studio.hashing import project_relative
from antigravity_studio.production_common import (
    fix_input,
    keyframe_of,
    load_manifest,
    shot_cast,
    shot_list,
)
from antigravity_studio.tool_registry import studio_tool

IDENTITY_CHECK_FRAMES = 8


def _root(project_dir: str) -> Path:
    return Path(project_dir).expanduser()


def _inside_project(root: Path, path: str) -> str:
    """An absolute path that resolves inside the project becomes project-relative; anything else is untouched.

    Relative paths go on to the strict check in the engine (no absolute paths, no ``..``). An absolute path
    outside the project, or a link that leads outside it, is refused here with what to do next.
    """
    if not Path(path).expanduser().is_absolute():
        return path
    try:
        return project_relative(root, path)
    except ValueError as exc:
        raise fix_input("unsafe_path", "That file is outside the project folder.",
                        "Copy it into the project (for example into shots/ or keyframes/), then give its path "
                        "inside the project.", str(exc)) from exc


# --------------------------------------------------------------------------- storyboard


@studio_tool("studio_storyboard_generate", cli=("storyboard", "generate"))
def studio_storyboard_generate(
    project_dir: str, shot_ids: list[str] | None = None, candidates: int = 2, lane: str | None = None,
) -> dict[str, Any]:
    """Make chained start keyframes shot by shot (lane K calls Nano Banana; F and H write a hand-off).

    Prompt problems stop the run before any money is spent. Then run keyframes and storyboard approve.
    """
    return storyboard.generate_keyframes(_root(project_dir), shot_ids, candidates, lane)


@studio_tool("studio_storyboard_batch", cli=("storyboard", "batch"))
def studio_storyboard_batch(
    project_dir: str, shot_ids: list[str] | None = None, candidates: int = 2, chain: bool = True,
) -> dict[str, Any]:
    """Send keyframes as one Gemini Batch API job at half price; collect them later.

    Needs the API key. A shot that would chain from a keyframe not approved yet is skipped with the reason
    (approve the shot before it, use storyboard generate, or pass chain false). Then run storyboard collect.
    """
    return storyboard_batch.batch_keyframes(_root(project_dir), shot_ids, candidates, chain)


@studio_tool("studio_storyboard_collect", cli=("storyboard", "collect"))
def studio_storyboard_collect(project_dir: str, batch: str | None = None, wait_minutes: float = 0) -> dict[str, Any]:
    """Collect finished keyframe batches: write the pictures, run Gate 2A and keep the best per shot.

    Images that never came back have their reserved money given back. wait_minutes keeps checking that long.
    """
    return storyboard_batch.collect_keyframes(_root(project_dir), batch, wait_minutes)


@studio_tool("studio_storyboard_batch_cancel", cli=("storyboard", "cancel-batch"))
def studio_storyboard_batch_cancel(project_dir: str, batch: str) -> dict[str, Any]:
    """Ask Google to stop a keyframe batch; collect afterwards to release the money for what never ran."""
    return storyboard_batch.cancel_batch(_root(project_dir), batch)


@studio_tool("studio_check_keyframes", cli=("keyframes",))
def studio_check_keyframes(project_dir: str, shot_ids: list[str] | None = None) -> dict[str, Any]:
    """Gate 2A: judge face, wardrobe, product, location and style on each shot's start keyframe."""
    root = _root(project_dir)
    manifest = load_manifest(root)
    targets = [s for s in shot_list(manifest, shot_ids) if keyframe_of(s).get("start")]
    reports = [storyboard.check_keyframe(root, str(s["id"])) for s in targets]
    summary = [{"shot_id": r["shot_id"], "status": r["status"], "reason": r["combined"]["reason"],
                "evidence_grid": r["evidence_grid"], "report": r["report"]} for r in reports]
    return {"ok": True, "checked": len(summary), "all_pass": all(r["passed"] for r in reports),
            "shots": summary}


@studio_tool("studio_storyboard_approve", cli=("storyboard", "approve"))
def studio_storyboard_approve(
    project_dir: str, shot_ids: list[str] | None = None, note: str = "", override_human: bool = False,
) -> dict[str, Any]:
    """Approve keyframes that passed Gate 2A. A human override needs shot ids and a note."""
    return storyboard.approve_storyboard(_root(project_dir), shot_ids, note, override_human)


@studio_tool("studio_keyframe_register", cli=("keyframe", "register"))
def studio_keyframe_register(project_dir: str, shot_id: str, path: str) -> dict[str, Any]:
    """Record a keyframe image that came back from Flow or intake as this shot's candidate."""
    root = _root(project_dir)
    return storyboard.register_keyframe(root, shot_id, _inside_project(root, path))


# --------------------------------------------------------------------------- shots and takes


@studio_tool("studio_shot_generate", cli=("shot", "generate"))
def studio_shot_generate(
    project_dir: str, shot_id: str, lane: str | None = None, draft: bool = True,
    confirmed_paid: bool = False,
) -> dict[str, Any]:
    """Animate one shot from its approved keyframe (draft 360p by default; --no-draft for 720p)."""
    return shots.generate_shot(_root(project_dir), shot_id, lane, draft, confirmed_paid)


@studio_tool("studio_shot_reshoot", cli=("shot", "reshoot"))
def studio_shot_reshoot(
    project_dir: str, shot_id: str, reason: str, lane: str | None = None, draft: bool = True,
    confirmed_paid: bool = False,
) -> dict[str, Any]:
    """Make another take with the reason as a fix note. After 2 automatic reshoots: needs_human."""
    return shots.reshoot(_root(project_dir), shot_id, reason, lane, draft, confirmed_paid)


@studio_tool("studio_take_choose", cli=("take", "choose"))
def studio_take_choose(
    project_dir: str, shot_id: str, take_id: str, override_human: bool = False, note: str = "",
) -> dict[str, Any]:
    """Choose a take for a shot. A take that failed its checks needs override_human and a note."""
    return shots.choose_take(_root(project_dir), shot_id, take_id, override_human, note)


@studio_tool("studio_take_register", cli=("take", "register"))
def studio_take_register(
    project_dir: str, shot_id: str, path: str, lane: str = "F", model: str = "",
) -> dict[str, Any]:
    """Run the take checks on a clip that came back from Flow or intake and record it."""
    root = _root(project_dir)
    return shots.register_take(root, shot_id, _inside_project(root, path), lane, model)


@studio_tool("studio_extract_last_frame", cli=("bridge",))
def studio_extract_last_frame(project_dir: str, shot_id: str) -> dict[str, Any]:
    """Save the chosen take's last frame as keyframes/<shot>_last.png (a start frame for the next shot)."""
    return shots.bridge(_root(project_dir), shot_id)


# --------------------------------------------------------------------------- identity and lint


@studio_tool("studio_identity_check", cli=("identity", "check"))
def studio_identity_check(project_dir: str, path: str, expected: list[str]) -> dict[str, Any]:
    """Check that an image or video shows the expected characters (face match against their anchors)."""
    root = _root(project_dir)
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = root / target
    if not target.is_file():
        raise fix_input("file_not_found", f"The file {target.name} does not exist.",
                        "Check the path and run the check again.")
    suffix = target.suffix.lower()
    if suffix in identity_gate.VIDEO_SUFFIXES:
        images = sample_frames(target, fps=2.0, max_frames=IDENTITY_CHECK_FRAMES)
    elif suffix in identity_gate.IMAGE_SUFFIXES:
        images = [identity_gate.open_rgb(target)]
    else:
        raise fix_input("unsupported_file", f"{target.name} is not an image or a video.",
                        "Use PNG, JPEG, WEBP, MP4, MOV or WEBM.")
    judged = identity_gate.judge_images(root, load_manifest(root), list(expected), images)
    return {"ok": True, "status": judged.status, "reason": judged.reason, "score": judged.score,
            "frames": len(images), "detail": judged.evidence}


@studio_tool("studio_identity_calibrate", cli=("identity", "calibrate"))
def studio_identity_calibrate(project_dir: str, positives_dir: str, negatives_dir: str) -> dict[str, Any]:
    """Calibrate the face threshold from photos: positives/<character>/*.png, negatives/<claimed>/*.png."""
    return identity_gate.calibrate_project(
        _root(project_dir), Path(positives_dir).expanduser(), Path(negatives_dir).expanduser())


@studio_tool("studio_lint_prompts", cli=("lint",))
def studio_lint_prompts(project_dir: str) -> dict[str, Any]:
    """Lint every shot's keyframe and video prompt exactly as it would be sent (no cost)."""
    from antigravity_studio import keyframe_refs, lanes, model_caps, prompt_lint, vault

    root = _root(project_dir)
    manifest = load_manifest(root)
    image_model = lanes.DEFAULT_IMAGE_MODEL
    known = image_model in model_caps.MODEL_CAPS
    rows: list[dict[str, Any]] = []
    for shot in shot_list(manifest):
        sid = str(shot["id"])
        # The keyframe is checked with the very reference plan the generator sends (two views a character when
        # there is company, a cast sheet for three or more), never the raw sum of every plate on file.
        plan = keyframe_refs.plan_keyframe_refs(sid, vault.shot_refs(root, sid), image_model, False)
        checks = (
            ("keyframe", storyboard.build_keyframe_prompt(root, shot, False), plan.counts(False) if known else None),
            # A clip's references are chosen when it is made (Frames carry the keyframe); its text rules are here.
            ("video", shots.video_prompt(root, shot, ""), None),
        )
        for kind, prompt, counts in checks:
            res = prompt_lint.lint_shot_prompt(manifest, shot, prompt, kind=kind,
                                               model_id=image_model if counts is not None else None, ref_counts=counts)
            rows.append({"shot_id": str(shot["id"]), "kind": kind, "ok": res.ok,
                         "errors": list(res.errors), "warnings": list(res.warnings),
                         "cast": shot_cast(shot)})
    return {"ok": True, "all_ok": all(r["ok"] for r in rows), "checked": len(rows), "prompts": rows}
