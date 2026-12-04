"""`agstudio movie`: multi-scene AI movie projects (init, status, cast-check, mix).

The pipeline is fail-closed: shots must carry SHA-256 receipts, every character is checked
against its Cast Vault reference across all of its shots, and the final mix verifies duration,
loudness, and that native (lip-synced) dialogue is still audible before writing a receipt.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from antigravity_studio.captions import format_srt
from antigravity_studio.gates import (
    _color_distance,
    _cosine_similarity,
    _image_luma_stddev,
    _image_mean_rgb,
    _image_rgb_histogram,
)
from antigravity_studio.hashing import (
    read_json,
    safe_resolve_inside,
    sha256_file,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.media import extract_keyframe, probe_media
from antigravity_studio.movie_blank import BLANK_ID, build_blank_template
from antigravity_studio.movie_manifest import (
    MOVIE_MANIFEST,
    estimate_line_end,
    shot_timeline,
    validate_movie_manifest,
)
from antigravity_studio.movie_template import TEMPLATES, build_rudra_template
from antigravity_studio.state import artifact_valid_on_disk, load_state
from antigravity_studio.vault import CHARACTER_VIEWS, image_verified, load_vault

SCAFFOLD_DIRS = ("cast", "shots", "audio", "dialogue", "sfx", "captions", "receipts", "verification", "exports", "seo")
GENERATIVE_TOOLS = frozenset({"google_flow", "project_genie"})
COHERENCE_FLOOR = 0.45


def _load_valid(project_dir: Path) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    path = project_dir / MOVIE_MANIFEST
    if not path.is_file():
        return None, {"ok": False, "issues": [f"{MOVIE_MANIFEST} not found in {project_dir}"], "metrics": {}}
    try:
        manifest = read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        return None, {"ok": False, "issues": [f"{MOVIE_MANIFEST} unreadable: {exc}"], "metrics": {}}
    result = validate_movie_manifest(manifest)
    return (manifest if result["ok"] else None), result


def render_prompts_markdown(manifest: dict[str, Any]) -> str:
    """Copy-paste production sheet: character posters first, then one self-contained prompt per shot."""
    out = [
        f"# {manifest['title']} - production prompts",
        "",
        ("Generate each character poster first, save it to the listed path, and attach it as an Ingredient "
        "for every shot that character appears in."),
        "",
        "## Cast Vault posters",
    ]
    for member in manifest.get("cast_vault", []):
        out += [
            "",
            f"### {member['name']} -> `{member['reference_images'][0]}`",
            "",
            member.get("poster_prompt") or member["description"],
            "",
            "Wardrobe invariants: " + "; ".join(member["wardrobe_invariants"]),
        ]
    for shot, start in shot_timeline(manifest):
        lines = "; ".join(f"{d['character']} ({d['lang']}): {d['text']}" for d in shot["dialogue_lines"]) or "none"
        out += [
            "",
            f"## {shot['id']} - {shot['duration_sec']:.0f}s at {start:.1f}s -> `{shot['output_path']}`",
            "",
            f"Ingredients: {', '.join(shot['cast_refs']) or 'none'} | Camera: {shot['camera_beat']}",
            "",
            shot["prompt"],
            "",
            f"What to check: lips match the lines ({lines}); wardrobe invariants intact; no text burned in.",
        ]
    stems = manifest["audio"]["music_stems"]
    if stems:
        out += ["", "## Music (Flow Music)", "",
                "Optional: until a stem exists, the final cut goes ahead without music and says which stems are missing."]
        out += [f"- `{s['path']}`: {s.get('prompt', s['license'])}" for s in stems]
    sfx = [(s["id"], c) for s in manifest["shots"] for c in s["sfx_cues"]]
    if sfx:
        out += ["", "## Sound effects to source (original or licensed only)"]
        out += [f"- {sid}/{c['id']} at {c['at_sec']}s: {c['label']} -> add `path` when ready" for sid, c in sfx]
    return "\n".join(out) + "\n"


def write_movie_project(
    project_dir: Path,
    *,
    project_id: str | None = None,
    template: str = "rudra-monsoon-vigilante",
    fmt: str = "long",
    force: bool = False,
) -> dict[str, Any]:
    """Scaffold a multi-character movie project from a built-in original template."""
    project_dir = Path(project_dir).expanduser()
    if template not in (*TEMPLATES, BLANK_ID):
        return {"ok": False, "error": f"Unknown template '{template}'. Available: {[BLANK_ID, *TEMPLATES]}"}
    if fmt not in ("long", "short"):
        return {"ok": False, "error": "format must be 'long' or 'short'"}
    manifest_path = project_dir / MOVIE_MANIFEST
    if manifest_path.is_file() and not force:
        return {"ok": False, "error": f"{manifest_path} exists; pass --force / force=True to overwrite."}
    blank = template == BLANK_ID
    manifest = (build_blank_template(project_id or "my-film", fmt) if blank
                else build_rudra_template(project_id or template, fmt))
    check = validate_movie_manifest(manifest)
    if not check["ok"]:
        return {"ok": False, "error": "Template failed validation", "issues": check["issues"]}
    for sub in SCAFFOLD_DIRS:
        (project_dir / sub).mkdir(parents=True, exist_ok=True)
    write_json_atomic(manifest_path, manifest)
    (project_dir / "PROMPTS.md").write_text(render_prompts_markdown(manifest), encoding="utf-8")
    from antigravity_studio.project_guide import write_guide

    guide = write_guide(project_dir)
    return {
        "agent_guide": guide,
        "ok": True,
        "project_dir": str(project_dir.resolve()),
        "manifest_path": str(manifest_path.resolve()),
        "prompts_path": str((project_dir / "PROMPTS.md").resolve()),
        "validation": check,
        "next_step": ("Write the title, logline and each shot prompt in movie.manifest.json (agstudio lint checks "
                      "them), add characters with cast create, then run stage next." if blank else
                      "Generate the Cast Vault posters listed in PROMPTS.md into cast/, then each shot into shots/."),
    }


def movie_status(project_dir: Path) -> dict[str, Any]:
    """Report what exists, what is verified, and the next concrete action."""
    project_dir = Path(project_dir).expanduser()
    manifest, check = _load_valid(project_dir)
    if manifest is None:
        return {"ok": False, "error": "Movie manifest invalid", "issues": check["issues"]}
    state = load_state(project_dir)
    missing_refs = [
        ref
        for member in _cast_members(project_dir, manifest)
        for ref in member["refs"]
        if not image_verified(project_dir, state, ref)[0]
    ]
    shots = {
        s["id"]: artifact_valid_on_disk(project_dir, state, s["id"], s["output_path"]) for s, _ in shot_timeline(manifest)
    }
    missing_stems = [s["path"] for s in manifest["audio"]["music_stems"] if not (project_dir / s["path"]).is_file()]
    if missing_refs:
        nxt = f"Generate Cast Vault posters: {missing_refs}"
    elif not all(shots.values()):
        first = next(sid for sid, ok in shots.items() if not ok)
        nxt = f"Generate {first} (see PROMPTS.md), then `agstudio ingest` or `agstudio receipt` it."
    elif missing_stems:
        nxt = (f"Add Flow Music stems {missing_stems} (see PROMPTS.md), or continue: `agstudio cut final` "
               "goes ahead without music and lists them.")
    else:
        nxt = "Run `agstudio movie cast-check`, then `agstudio movie mix`."
    return {
        "ok": True,
        "title": manifest["title"],
        "metrics": check["metrics"],
        "warnings": check["warnings"],
        "cast_refs_missing": missing_refs,
        "shots_verified": shots,
        "music_stems_missing": missing_stems,
        "next_step": nxt,
    }


def _grid(tiles: list[tuple[str, Path]], out_path: Path, cols: int = 6) -> None:
    tw, th, header = 320, 180, 30
    rows = math.ceil(len(tiles) / cols)
    sheet = Image.new("RGB", (min(cols, len(tiles)) * tw, rows * (th + header)), "#15151a")
    draw = ImageDraw.Draw(sheet)
    for i, (label, path) in enumerate(tiles):
        r, c = divmod(i, cols)
        with Image.open(path) as raw:
            sheet.paste(ImageOps.fit(raw.convert("RGB"), (tw, th)), (c * tw, r * (th + header) + header))
        draw.text((c * tw + 8, r * (th + header) + 8), label.encode("ascii", "replace").decode(), fill="#EDE7DC")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=88)


def _cast_members(project_dir: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Every character Gate 2 must check: legacy ``cast_vault`` plus ``asset_vault.characters`` (v0.3).

    A legacy entry keeps all of its ``reference_images``; a vault-created character is checked against its
    front / three-quarter / profile views and must be approved.
    """
    legacy = {m["id"]: m for m in manifest.get("cast_vault", [])}
    members: list[dict[str, Any]] = []
    for char in load_vault(project_dir)["characters"]:
        cid = char["id"]
        if cid in legacy:
            members.append({"id": cid, "refs": list(legacy[cid]["reference_images"]), "approved": True})
        else:
            refs = [char["views"][v] for v in CHARACTER_VIEWS if char.get("views", {}).get(v)]
            members.append({"id": cid, "refs": refs, "approved": bool(char.get("approved"))})
    known = {m["id"] for m in members}
    members += [{"id": cid, "refs": list(m["reference_images"]), "approved": True}
                for cid, m in legacy.items() if cid not in known]
    return members


def _check_character(
    project_dir: Path, state: dict[str, Any], member: dict[str, Any], manifest: dict[str, Any],
    frames: dict[str, Path], shot_tool: dict[str, str], out_dir: Path, issues: list[str],
) -> dict[str, Any] | None:
    """Verify one character's references and score their shots. Returns its report block, or None without refs."""
    cid = member["id"]
    appearances = [s["id"] for s in manifest["shots"]
                   if cid in (*s.get("characters", []), *s.get("cast_refs", []))]
    if not member["approved"]:
        if appearances:
            issues.append(f"{cid}: character is not approved yet but appears in {', '.join(appearances)}; "
                          f"run cast approve for {cid} first")
        return None
    refs: list[Path] = []
    ref_hashes: dict[str, str] = {}
    for rel in member["refs"]:
        path = safe_resolve_inside(project_dir, rel)
        ref_ok, why = image_verified(project_dir, state, rel)
        if not ref_ok:
            issues.append(f"{cid}: reference image {why} ({rel})")
            continue
        if _image_luma_stddev(path) < 4.0:
            issues.append(f"{cid}: reference image is blank/solid ({rel})")
            continue
        refs.append(path)
        ref_hashes[rel] = sha256_file(path)
    if not refs:
        return None
    ref_rgb = _image_mean_rgb(refs[0])
    scores: dict[str, float] = {}
    for sid in appearances:
        if sid not in frames:
            continue
        score = round(1.0 - _color_distance(ref_rgb, _image_mean_rgb(frames[sid])), 4)
        scores[sid] = score
        if shot_tool[sid] in GENERATIVE_TOOLS and score < COHERENCE_FLOOR:
            issues.append(f"{cid} drift in {sid}: palette coherence {score} < {COHERENCE_FLOOR}")
    tiles = [(f"REF {cid}", p) for p in refs] + [(f"{sid}", frames[sid]) for sid in appearances if sid in frames]
    strip = out_dir / f"{cid}_strip.jpg"
    _grid(tiles, strip)
    return {"appearances": appearances, "ref_palette_coherence": scores, "reference_sha256": ref_hashes,
            "strip_path": str(strip.relative_to(project_dir))}


def run_movie_cast_check(project_dir: Path) -> dict[str, Any]:
    """Gate 2 (multi-character): per-character drift contact strips across every shot they appear in."""
    project_dir = Path(project_dir).expanduser()
    gate = {"gate_id": "gate_2_cast_vault", "name": "Multi-Character Cast Vault Drift Gate"}
    manifest, check = _load_valid(project_dir)
    if manifest is None:
        return {**gate, "passed": False, "summary": "Movie manifest invalid.", "metrics": {}, "issues": check["issues"]}
    state = load_state(project_dir)
    out_dir = project_dir / "verification" / "cast_vault"
    out_dir.mkdir(parents=True, exist_ok=True)
    issues: list[str] = []
    frames: dict[str, Path] = {}
    shot_tool: dict[str, str] = {}

    for shot, _start in shot_timeline(manifest):
        sid = shot["id"]
        shot_tool[sid] = shot["tool"]
        if not artifact_valid_on_disk(project_dir, state, sid, shot["output_path"]):
            issues.append(f"{sid}: missing or stale SHA-256 receipt for {shot['output_path']}")
            continue
        video = safe_resolve_inside(project_dir, shot["output_path"])
        info = probe_media(video)
        if not info.get("ok") or not info.get("has_video") or float(info.get("duration_sec", 0)) <= 0.5:
            issues.append(f"{sid}: unreadable video ({info.get('error', 'too short')})")
            continue
        dur = float(info["duration_sec"])
        grabbed: list[Path] = []
        for k, ts in enumerate((max(0.2, dur * 0.2), dur * 0.5, min(dur - 0.15, dur * 0.85))):
            fp = out_dir / f"{sid}_f{k}.jpg"
            if extract_keyframe(video, ts, fp):
                grabbed.append(fp)
        if len(grabbed) != 3:
            issues.append(f"{sid}: extracted {len(grabbed)}/3 keyframes")
            continue
        min_std = min(_image_luma_stddev(fp) for fp in grabbed)
        if min_std < 4.0:
            issues.append(f"{sid}: flat/degenerate frame (luma stddev {min_std} < 4.0)")
        hists = [_image_rgb_histogram(fp) for fp in grabbed]
        sim = min(_cosine_similarity(hists[0], h) for h in hists[1:])
        if sim < 0.35:
            issues.append(f"{sid}: abrupt intra-shot discontinuity (hist_sim {sim} < 0.35)")
        frames[sid] = grabbed[1]

    members = _cast_members(project_dir, manifest)
    characters: dict[str, Any] = {}
    for member in members:
        block = _check_character(project_dir, state, member, manifest, frames, shot_tool, out_dir, issues)
        if block is not None:
            characters[member["id"]] = block

    passed = not issues
    report = {
        **gate,
        "passed": passed,
        "summary": f"{len(characters)}/{len(members)} character strips, "
        f"{len(frames)}/{len(manifest['shots'])} shots verified, {len(issues)} issue(s).",
        "metrics": {"characters": characters, "shots_verified": sorted(frames)},
        "issues": issues,
        "checked_at": utc_now_iso(),
        "note": "Mechanical continuity + SHA-256 integrity; open each strip to judge facial likeness by eye.",
    }
    write_json_atomic(out_dir / "report.json", report)
    return report


def _write_captions(project_dir: Path, manifest: dict[str, Any]) -> list[str]:
    by_lang: dict[str, list[dict[str, Any]]] = {}
    for shot, start in shot_timeline(manifest):
        for line in shot["dialogue_lines"]:
            by_lang.setdefault(line["lang"], []).append(
                {
                    "start": round(start + float(line["start_sec"]), 3),
                    "end": round(start + estimate_line_end(line, float(shot["duration_sec"])), 3),
                    "text": line["text"],
                }
            )
    written = []
    for lang, cues in sorted(by_lang.items()):
        rel = f"captions/movie.{lang}.srt"
        path = safe_resolve_inside(project_dir, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(format_srt(sorted(cues, key=lambda c: c["start"])), encoding="utf-8")
        written.append(rel)
    return written
