"""Registry tools for the asset vault: cast, products, locations, style bible, approvals.

Image generation is optional and goes through ``google_media.generate_image`` (imported lazily,
so a missing key or module only affects ``generate=True``). Without it, supplied images are
imported and receipted, and a hand-off prompt file is written for the human or another lane.
"""

from __future__ import annotations

import contextlib
import importlib
import math
from pathlib import Path
from typing import Any

from antigravity_studio import lanes, stage_graph, vault
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import safe_resolve_inside
from antigravity_studio.tool_registry import studio_tool

CAST_IMAGES = 4  # one turnaround sheet plus three single-angle plates
CHARACTER_SLOTS = vault.CHARACTER_VIEWS
GREY = "on a plain neutral grey seamless background, even soft light, no text, no props, no other people"
_VIEW_PROMPTS = {
    "front": "front view, facing the camera, neutral expression",
    "three_quarter": "three-quarter view, head and body turned about 45 degrees",
    "profile": "side profile view, facing left",
}
_PRODUCT_SLOTS = ("front", "three_quarter", "back", "detail_macro", "in_hand")


def _fix(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


def _check_id(kind: str, value: str) -> None:
    """Validate a vault id before anything is imported or generated (review MEDIUM 17)."""
    if not vault.is_valid_id(value):
        raise _fix("bad_id", f"'{value}' is not a valid {kind} id.",
                   "Use 2 to 64 lowercase letters, digits, - or _, starting with a letter or digit, for example rudra.")


def _image_route(confirmed_paid: bool) -> Any:
    """The lane router's decision for the 'image' stage (the user's lane order, key and paid-confirmation rules)."""
    from antigravity_studio import production_common

    return production_common.decide_route("image", confirmed_paid=confirmed_paid)


def _needs_confirmation(decision: Any, images: int) -> dict[str, Any]:
    from antigravity_studio import pricing

    try:
        usd: float | None = pricing.estimate(decision.model, images=images).usd if decision.model else None
    except ValueError:
        usd = None
    return {"ok": False, "needs_confirmation": True, "lane": decision.lane, "model": decision.model,
            "usd": usd, "reason": decision.reason,
            "next_step": "This will spend money on your Google key. Run the same command again with "
                         "--confirmed-paid to go ahead, or supply the images yourself."}


def _suffix(source: str) -> str:
    return Path(source).suffix.lower() or ".png"


def _import_and_receipt(project_dir: Path, source: str, rel: str, *, aid: str, stage: str) -> str:
    vault.import_image(project_dir, source, rel)
    vault.register_image(project_dir, rel, artifact_id=aid, stage=stage)
    return rel


def _generate(project_dir: Path, prompt: str, rel: str, refs: list[Path], aspect: str, model: str) -> None:
    media = importlib.import_module("antigravity_studio.google_media")
    result = media.generate_image(prompt=prompt, reference_paths=refs, model=model,
                                  out_path=safe_resolve_inside(project_dir, rel), aspect=aspect,
                                  project_dir=project_dir)
    if not result.get("ok"):
        raise _fix("image_generation_failed", "The image could not be generated.",
                   "Check the Google key and budget, or supply the images yourself.")


def _cast_prompts(cid: str, name: str, identity: str, negative: str) -> dict[str, str]:
    base = f"{name or cid}: {identity}"
    avoid = f" Avoid: {negative}." if negative else ""
    prompts = {"turnaround": f"Character turnaround sheet (front, three-quarter, side) of {base} {GREY}.{avoid}"}
    for view, text in _VIEW_PROMPTS.items():
        prompts[view] = f"Single image, one person, {text}. {base} {GREY}. Match the attached turnaround.{avoid}"
    return prompts


def _handoff(project_dir: Path, cid: str, prompts: dict[str, str]) -> str:
    rel = f"cast/{cid}_PROMPTS.md"
    body = [f"# {cid}: image prompts", "", "Save each image under the shown name, then run cast create again with them.", ""]
    body += [f"## {kind} -> cast/{cid}_{kind}.png\n\n{text}\n" for kind, text in prompts.items()]
    target = safe_resolve_inside(project_dir, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(body), encoding="utf-8")
    return rel


def _touch(project_dir: Path, node: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        stage_graph.touch(project_dir, node)


@studio_tool("studio_cast_create", ("cast", "create"))
def studio_cast_create(
    *, project_dir: str, cid: str, name: str, identity_block: str, negative_prompt: str = "",
    voice_id: str | None = None, front: str | None = None, three_quarter: str | None = None,
    profile: str | None = None, generate: bool = False, confirmed_paid: bool = False,
) -> dict[str, Any]:
    """Create or update a character: identity text, up to three single-angle plates on grey, optional generation.

    With generate the lane router decides: your own Google key (lane K) makes the images, any other lane writes
    the prompts for you to run there, and a paid fallback waits for --confirmed-paid before it spends.
    """
    root = Path(project_dir).expanduser()
    _check_id("character", cid)
    if not identity_block.strip():
        raise _fix("identity_block_empty", "A character needs a written identity block.",
                   "Describe face, hair, build and age in identity_block.")
    decision = _image_route(confirmed_paid) if generate else None
    if decision is not None and decision.requires_confirmation:
        return _needs_confirmation(decision, CAST_IMAGES)
    make_images = decision is not None and decision.lane == "K"
    model = (decision.model if decision is not None else None) or lanes.DEFAULT_IMAGE_MODEL
    try:
        existing = vault.character(root, cid)
    except (KeyError, FileNotFoundError):
        existing = {"views": {}, "outfits": [{"id": "default", "description": "", "plate": None}], "turnaround_sheet": None}
    views = dict(existing.get("views", {}))
    supplied = {"front": front, "three_quarter": three_quarter, "profile": profile}
    for slot, source in supplied.items():
        if source:
            views[slot] = _import_and_receipt(root, source, f"cast/{cid}_{slot}{_suffix(source)}",
                                              aid=vault.make_artifact_id("cast", cid, slot), stage="cast")
    sheet = existing.get("turnaround_sheet")
    prompts = _cast_prompts(cid, name, identity_block, negative_prompt)
    if make_images:
        sheet_rel = f"cast/{cid}_turnaround.png"
        _generate(root, prompts["turnaround"], sheet_rel, [], "16:9", model)
        vault.register_image(root, sheet_rel, artifact_id=vault.make_artifact_id("cast", cid, "sheet"), stage="cast",
                             model=model)
        sheet = sheet_rel
        for slot in CHARACTER_SLOTS:
            if slot in views:
                continue
            rel = f"cast/{cid}_{slot}.png"
            _generate(root, prompts[slot], rel, [safe_resolve_inside(root, sheet_rel)], "3:4", model)
            vault.register_image(root, rel, artifact_id=vault.make_artifact_id("cast", cid, slot), stage="cast",
                                 model=model)
            views[slot] = rel
    entry = {**existing, "id": cid, "name": name, "identity_block": identity_block, "negative_prompt": negative_prompt,
             "voice_id": voice_id, "turnaround_sheet": sheet, "views": views, "approved": False}
    vault.upsert_entry(root, "character", {k: v for k, v in entry.items() if k not in ("legacy", "approval")})
    _touch(root, "cast")
    missing = [s for s in CHARACTER_SLOTS if s not in views]
    result: dict[str, Any] = {"ok": True, "cid": cid, "views": views, "missing_views": missing, "approved": False}
    if missing:
        result["handoff_prompts"] = _handoff(root, cid, prompts)
        result["next_step"] = f"Create the missing views {missing} (see {result['handoff_prompts']}), then run cast create again."
    else:
        result["next_step"] = f"Look at the views, then run cast approve for {cid}."
    if decision is not None:
        result["lane"], result["generated"] = decision.lane, make_images
        if not make_images and missing:
            result["next_step"] = (f"Your lane order sends this step to lane {decision.lane}, which the studio does not "
                                   f"drive for cast images: make the images from {result['handoff_prompts']}, "
                                   "then run cast create again with them.")
    return result



def _views_agree(project_dir: Path, rels: list[str]) -> tuple[str, dict[str, Any]]:
    """('agree'|'disagree'|'unavailable'|'unverifiable', facts): do all views show the same face?"""
    from PIL import Image

    from antigravity_studio import identity, identity_gate

    judge = identity_gate.make_identity()  # the models setup downloaded, or the env paths (review HIGH 5)
    if not judge.available:
        return "unavailable", {"reason": judge.unavailable_reason}
    vectors: list[tuple[float, ...]] = []
    for rel in rels:
        with Image.open(safe_resolve_inside(project_dir, rel)) as img:
            faces = [f for f in judge.embed_faces(img.convert("RGB"))
                     if f.score >= identity.MIN_DETECTOR_SCORE and min(f.box[2], f.box[3]) >= identity.MIN_FACE_PX]
        if len(faces) != 1:
            return "unverifiable", {"view": rel, "faces_found": len(faces)}
        vectors.append(faces[0].vector)
    lowest = min(identity.cosine(a, b) for i, a in enumerate(vectors) for b in vectors[i + 1:])
    facts = {"min_cosine": round(lowest, 4), "threshold": identity.TAU_FLOOR}
    return ("agree" if lowest >= identity.TAU_FLOOR else "disagree"), facts


@studio_tool("studio_cast_approve", ("cast", "approve"))
def studio_cast_approve(*, project_dir: str, cid: str, human_confirmed: bool = False) -> dict[str, Any]:
    """Approve a character once all three views exist, are receipted and show the same face (SFace check)."""
    root = Path(project_dir).expanduser()
    member = vault.character(root, cid)
    state = vault.load_state(root)
    missing = [v for v in CHARACTER_SLOTS if not vault.image_verified(root, state, member["views"].get(v))[0]]
    if missing:
        raise _fix("views_incomplete", f"{cid} is missing verified views: {', '.join(missing)}.",
                   "Add the missing single-angle plates with cast create, then approve again.")
    verdict, facts = _views_agree(root, [member["views"][v] for v in CHARACTER_SLOTS])
    if verdict != "agree" and not human_confirmed:
        why = {"disagree": "the views do not look like the same person",
               "unavailable": "the face check is not available here",
               "unverifiable": "the face check could not read one view"}[verdict]
        raise _fix("identity_unconfirmed", f"Cannot approve {cid}: {why}.",
                   "Look at the three views yourself. If they are the same person, run cast approve again with human_confirmed=True.")
    method = "sface" if verdict == "agree" else "human"
    vault.upsert_entry(root, "character", {**member, "approved": True, "approval": {"method": method, **facts}})
    stage_graph_note = _complete_if_all_approved(root)
    return {"ok": True, "cid": cid, "approved": True, "method": method, "identity_check": {"verdict": verdict, **facts},
            "stage_graph": stage_graph_note}


def _complete_if_all_approved(project_dir: Path) -> str:
    chars = vault.load_vault(project_dir)["characters"]
    if chars and all(c.get("approved") for c in chars):
        with contextlib.suppress(FileNotFoundError, ValueError):
            res = stage_graph.complete(project_dir, "cast")
            return "cast stage approved" if res["state"] == "approved" else "cast stage waiting for stage approve"
    return "cast stage unchanged"


def _floats(values: list[str] | None) -> list[float] | None:
    if values is None:
        return None
    try:
        parsed = [float(v) for v in values]
    except ValueError as exc:
        raise _fix("bad_watch_box", "watch_box must be four numbers: x1 y1 x2 y2 (corners, 0 to 1).",
                   "Pass four numbers, for example 0.4 0.3 0.6 0.5.") from exc
    # Corners as fractions of the frame, the same format Gate 2A measures (review HIGH 7: the help used to say
    # "x y width height", which crashed the gate or cropped the wrong area).
    ok = (len(parsed) == 4 and all(math.isfinite(p) and 0.0 <= p <= 1.0 for p in parsed)
          and parsed[0] < parsed[2] and parsed[1] < parsed[3])
    if not ok:
        raise _fix("bad_watch_box", "watch_box must be four corners x1 y1 x2 y2 between 0 and 1, with x1 < x2 and y1 < y2.",
                   "Pass the box corners as fractions of the frame, for example 0.4 0.3 0.6 0.5.")
    return parsed


@studio_tool("studio_product_create", ("product", "create"))
def studio_product_create(
    *, project_dir: str, pid: str, name: str, logo_text_exact: str = "", brand_colors_hex: list[str] | None = None,
    geometry_invariants: list[str] | None = None, material_invariants: list[str] | None = None,
    watch_box: list[str] | None = None, turnaround_sheet: str | None = None, front: str | None = None,
    three_quarter: str | None = None, back: str | None = None, detail_macro: str | None = None,
    in_hand: str | None = None,
) -> dict[str, Any]:
    """Create or update a product: exact logo text, colours, invariants, watch box and its reference views."""
    root = Path(project_dir).expanduser()
    _check_id("product", pid)
    try:
        existing = vault.product(root, pid)
    except (KeyError, FileNotFoundError):
        existing = {"views": {}, "turnaround_sheet": None}
    views = dict(existing.get("views", {}))
    given = {"front": front, "three_quarter": three_quarter, "back": back, "detail_macro": detail_macro, "in_hand": in_hand}
    for slot, source in given.items():
        if source:
            views[slot] = _import_and_receipt(root, source, f"products/{pid}_{slot}{_suffix(source)}",
                                              aid=vault.make_artifact_id("product", pid, slot), stage="product")
    sheet = existing.get("turnaround_sheet")
    if turnaround_sheet:
        sheet = _import_and_receipt(root, turnaround_sheet, f"products/{pid}_turnaround{_suffix(turnaround_sheet)}",
                                    aid=vault.make_artifact_id("product", pid, "sheet"), stage="product")
    entry = {
        "id": pid, "name": name, "turnaround_sheet": sheet, "views": views, "logo_text_exact": logo_text_exact,
        "brand_colors_hex": list(brand_colors_hex or []), "geometry_invariants": list(geometry_invariants or []),
        "material_invariants": list(material_invariants or []), "watch_box": _floats(watch_box), "approved": False,
    }
    vault.upsert_entry(root, "product", entry)
    missing = [s for s in _PRODUCT_SLOTS if s not in views]
    return {"ok": True, "pid": pid, "views": views, "missing_views": missing, "approved": False,
            "next_step": f"Add views {missing}." if missing else f"Look at the views, then run asset approve for {pid}."}


@studio_tool("studio_location_create", ("location", "create"))
def studio_location_create(
    *, project_dir: str, lid: str, name: str, description: str, landmarks: list[str] | None = None,
    plates: list[str] | None = None,
) -> dict[str, Any]:
    """Create or update a location with its description, landmarks and plate images."""
    root = Path(project_dir).expanduser()
    _check_id("location", lid)
    rels = [
        _import_and_receipt(root, src, f"locations/{lid}_{i}{_suffix(src)}",
                            aid=vault.make_artifact_id("plate", lid, str(i)), stage="plate")
        for i, src in enumerate(plates or [], start=1)
    ]
    vault.upsert_entry(root, "location", {"id": lid, "name": name, "description": description,
                                          "landmarks": list(landmarks or []), "plates": rels, "approved": False})
    return {"ok": True, "lid": lid, "plates": rels, "approved": False,
            "next_step": f"Look at the plates, then run asset approve for {lid}." if rels else "Add plate images."}


@studio_tool("studio_bible_create", ("bible", "create"))
def studio_bible_create(
    *, project_dir: str, text: str, palette: list[str] | None = None, lens: str = "", lighting: str = "",
    plates: list[str] | None = None,
) -> dict[str, Any]:
    """Write the style bible: look text, hex palette, lens, lighting and reference plates."""
    root = Path(project_dir).expanduser()
    colors = list(palette or [])
    bad = [c for c in colors if not (len(c) == 7 and c.startswith("#") and all(h in "0123456789abcdefABCDEF" for h in c[1:]))]
    if bad:
        raise _fix("bad_palette", f"Palette colours must look like #RRGGBB, got {bad}.", "Fix the palette and run again.")
    rels = [
        _import_and_receipt(root, src, f"bible/plate_{i}{_suffix(src)}",
                            aid=vault.make_artifact_id("style", str(i)), stage="style_bible")
        for i, src in enumerate(plates or [], start=1)
    ]
    saved = vault.set_style_bible(root, {"text": text, "palette": colors, "lens": lens, "lighting": lighting,
                                         "plates": rels, "approved": False})
    _touch(root, "bible")
    return {
        "ok": True,
        "style_bible": saved,
        "next_step": "Look at the plates, then run asset approve with kind bible." if rels else "Add plate images.",
    }


@studio_tool("studio_asset_approve", ("asset", "approve"))
def studio_asset_approve(*, project_dir: str, kind: str, ident: str = "style") -> dict[str, Any]:
    """Approve a product, location or the style bible (kind: product | location | bible) after its images verify."""
    root = Path(project_dir).expanduser()
    state = vault.load_state(root)
    if kind == "bible":
        rels = list(vault.style_bible(root)["plates"])
    elif kind == "product":
        rels = [r for r in vault.product(root, ident)["views"].values() if r]
    elif kind == "location":
        rels = list(vault.location(root, ident)["plates"])
    else:
        raise _fix("bad_kind", f"kind must be product, location or bible, got '{kind}'.", "Choose one of those.")
    bad = [r for r in rels if not vault.image_verified(root, state, r)[0]]
    if not rels or bad:
        raise _fix("images_unverified", f"{kind} {ident} has no verified images yet ({bad or 'none registered'}).",
                   "Add images with the create command so they get SHA-256 receipts.")
    if kind == "bible":
        vault.set_style_bible(root, {"approved": True})
    else:
        vault.set_approved(root, kind, ident, True)
    return {"ok": True, "kind": kind, "ident": ident, "approved": True}
