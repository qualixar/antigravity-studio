"""movie.manifest.json contract: Draft 2020-12 schema first, then semantic/timeline/path checks."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import safe_resolve_inside, validate_artifact_id
from antigravity_studio.manifest import validate_against_schema

MOVIE_MANIFEST = "movie.manifest.json"
MOVIE_MASTER_REL = "exports/movie_master.mp4"
SHORTS_MAX_SEC = 180.0
RESERVED = frozenset({MOVIE_MANIFEST, "state.json", ".agstudio.lock", MOVIE_MASTER_REL, "studio.manifest.json"})


def _norm(rel: str) -> str:
    from antigravity_studio.manifest import _normalize_rel_path

    return _normalize_rel_path(rel)


def shot_timeline(manifest: dict[str, Any]) -> list[tuple[dict[str, Any], float]]:
    """Return (shot, absolute start second) pairs in playback order."""
    out: list[tuple[dict[str, Any], float]] = []
    t = 0.0
    for shot in sorted(manifest["shots"], key=lambda s: int(s["order"])):
        out.append((shot, round(t, 3)))
        t += float(shot["duration_sec"])
    return out


def target_lufs(manifest: dict[str, Any], fmt: str | None = None) -> float:
    """Loudness target for the chosen delivery format (-14 long / -13 short by default)."""
    chosen = fmt or manifest["format"]
    key = "target_lufs_short" if chosen == "short" else "target_lufs_long"
    return float(manifest["audio"][key])


def estimate_line_end(line: dict[str, Any], shot_duration: float) -> float:
    """End time for a dialogue caption: explicit end_sec, else ~2.4 words/s, clamped to the shot."""
    if "end_sec" in line:
        return min(float(line["end_sec"]), shot_duration)
    words = max(1, len(str(line["text"]).split()))
    return round(min(shot_duration, float(line["start_sec"]) + max(1.4, words / 2.4)), 3)


def validate_movie_manifest(manifest: Any) -> dict[str, Any]:
    """Validate a movie manifest; schema errors stop before semantic checks run."""
    if not isinstance(manifest, dict):
        return {"ok": False, "issues": ["<root>: Movie manifest must be a JSON object."], "metrics": {}, "warnings": []}
    schema_issues = validate_against_schema(manifest, "movie.manifest.schema.json")
    if schema_issues:
        return {"ok": False, "issues": schema_issues, "metrics": {}, "warnings": []}

    issues: list[str] = []
    warnings: list[str] = []
    seen_paths: dict[str, str] = {}

    def claim(owner: str, rel: str) -> None:
        norm = _norm(rel)
        try:
            safe_resolve_inside(Path("/tmp/_agstudio_movie_check"), norm)
        except ValueError as exc:
            issues.append(f"{owner}: {exc}")
            return
        if norm in RESERVED or norm.startswith("receipts/"):
            issues.append(f"{owner}: path '{norm}' collides with a reserved studio path")
        elif norm in seen_paths:
            issues.append(f"{owner}: path '{norm}' already used by {seen_paths[norm]}")
        else:
            seen_paths[norm] = owner

    languages = set(manifest["languages"])
    cast: dict[str, dict[str, Any]] = {}
    for member in manifest.get("cast_vault", []):
        cid = member["id"]
        if cid in cast:
            issues.append(f"Duplicate cast id: {cid}")
        cast[cid] = member
        for i, ref in enumerate(member["reference_images"]):
            claim(f"cast:{cid}.reference_images[{i}]", ref)
        stray = sorted(set(member["voice_profiles"]) - languages)
        if stray:
            warnings.append(f"cast:{cid}: voice profiles {stray} are not in the movie's languages")
    vault = manifest.get("asset_vault") or {}
    for member in vault.get("characters", []):
        cast.setdefault(member["id"], member)  # a legacy cast_vault entry mirrored into the vault wins
    product_ids = {p["id"] for p in vault.get("products", [])}
    location_ids = {loc["id"] for loc in vault.get("locations", [])}

    scenes = sorted(manifest["scenes"], key=lambda s: int(s["order"]))
    scene_order = {s["id"]: int(s["order"]) for s in scenes}
    if len(scene_order) != len(scenes):
        issues.append("Duplicate scene id(s).")
    if [int(s["order"]) for s in scenes] != list(range(1, len(scenes) + 1)):
        issues.append(f"Scene order must be contiguous 1..{len(scenes)}")

    for stem in manifest["audio"]["music_stems"]:
        claim(f"music:{stem['id']}", stem["path"])

    shots = sorted(manifest["shots"], key=lambda s: int(s["order"]))
    if [int(s["order"]) for s in shots] != list(range(1, len(shots) + 1)):
        issues.append(f"Shot order must be contiguous 1..{len(shots)}")
    shot_ids: set[str] = set()
    sfx_ids: set[str] = set()
    last_scene_order = 0
    total = 0.0
    lines_by_lang: dict[str, int] = {}
    used_cast: set[str] = set()

    for shot in shots:
        sid = shot["id"]
        try:
            validate_artifact_id(sid)
        except ValueError as exc:
            issues.append(str(exc))
        if sid in shot_ids:
            issues.append(f"Duplicate shot id: {sid}")
        if sid in cast or sid in scene_order:
            issues.append(f"{sid}: shot id collides with a cast or scene id")
        shot_ids.add(sid)
        dur = float(shot["duration_sec"])
        total += dur
        claim(f"shot:{sid}", shot["output_path"])

        scene_id = shot["scene_id"]
        if scene_id not in scene_order:
            issues.append(f"{sid}: unknown scene_id '{scene_id}'")
        elif scene_order[scene_id] < last_scene_order:
            issues.append(f"{sid}: scenes must play in order (scene '{scene_id}' appears after a later scene)")
        else:
            last_scene_order = scene_order[scene_id]

        for ref in shot["cast_refs"]:
            if ref not in cast:
                issues.append(f"{sid}: unknown cast_ref '{ref}' (cast vault: {sorted(cast)})")
            used_cast.add(ref)

        for ref in shot.get("characters", []):
            if ref not in cast:
                issues.append(f"{sid}: unknown character '{ref}' (vault: {sorted(cast)})")
        for ref in shot.get("products", []):
            if ref not in product_ids:
                issues.append(f"{sid}: unknown product '{ref}' (vault: {sorted(product_ids)})")
        if shot.get("location") and shot["location"] not in location_ids:
            issues.append(f"{sid}: unknown location '{shot['location']}' (vault: {sorted(location_ids)})")

        for n, line in enumerate(shot["dialogue_lines"]):
            who, lang = line["character"], line["lang"]
            where = f"{sid}.dialogue_lines[{n}]"
            if who not in cast:
                issues.append(f"{where}: unknown character '{who}'")
            else:
                if "voice_profiles" in cast[who] and lang not in cast[who]["voice_profiles"]:
                    issues.append(f"{where}: '{who}' has no '{lang}' voice profile")
                if who not in shot["cast_refs"]:
                    warnings.append(f"{where}: '{who}' speaks off-screen (not in cast_refs)")
            if lang not in languages:
                issues.append(f"{where}: language '{lang}' not declared in movie languages {sorted(languages)}")
            if float(line["start_sec"]) >= dur:
                issues.append(f"{where}: start_sec {line['start_sec']} is beyond the {dur}s shot")
            if "end_sec" in line and not float(line["start_sec"]) < float(line["end_sec"]) <= dur:
                issues.append(f"{where}: end_sec must be after start_sec and within the shot")
            if "audio_path" in line:
                claim(where, line["audio_path"])
            lines_by_lang[lang] = lines_by_lang.get(lang, 0) + 1

        for cue in shot["sfx_cues"]:
            if cue["id"] in sfx_ids:
                issues.append(f"{sid}: duplicate sfx id '{cue['id']}'")
            sfx_ids.add(cue["id"])
            if float(cue["at_sec"]) >= dur:
                issues.append(f"{sid}.sfx '{cue['id']}': at_sec {cue['at_sec']} is beyond the {dur}s shot")
            if "path" in cue:
                claim(f"{sid}.sfx:{cue['id']}", cue["path"])

    unused = sorted(set(cast) - used_cast)
    if unused:
        warnings.append(f"Cast members never appear on screen: {unused}")

    w_s, _, h_s = manifest["resolution"].partition("x")
    vertical = int(h_s) > int(w_s)
    if (manifest["aspect_ratio"] == "9:16") != vertical:
        issues.append(f"resolution {manifest['resolution']} does not match aspect_ratio {manifest['aspect_ratio']}")
    with_tail = total + float(manifest["visual_tail_sec"])
    if manifest["format"] == "short":
        if manifest["aspect_ratio"] != "9:16":
            issues.append("format 'short' must be 9:16 vertical")
        if with_tail > SHORTS_MAX_SEC:
            issues.append(f"Short runs {with_tail:.1f}s including tail; Shorts must be <= {SHORTS_MAX_SEC:.0f}s")

    for n, impact in enumerate(manifest["audio"].get("impacts", [])):
        if float(impact["t"]) >= with_tail:
            issues.append(f"audio.impacts[{n}]: t {impact['t']} is beyond the {with_tail:.1f}s film")

    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "metrics": {
            "cast_count": len(cast),
            "scene_count": len(scenes),
            "shot_count": len(shots),
            "planned_duration_sec": round(total, 2),
            "duration_with_tail_sec": round(with_tail, 2),
            "dialogue_lines_by_lang": dict(sorted(lines_by_lang.items())),
            "format": manifest["format"],
            "target_lufs": target_lufs(manifest),
        },
    }


def apply_edl(manifest: dict[str, Any], edl: dict[str, Any] | None) -> dict[str, Any]:
    """Return a copy of ``manifest`` with a director's edit list applied (never touches native dialogue).

    ``edl`` = {"order": [shot ids] | None, "trims": {shot id: {"in": sec, "out": sec}}}. Shots left out of
    ``order`` are dropped. A trim that would cut into a dialogue line or a sound cue raises ValueError.
    """
    out = copy.deepcopy(manifest)
    if not edl:
        return out
    by_id = {s["id"]: s for s in out["shots"]}
    order = edl.get("order")
    if order is not None:
        unknown = [i for i in order if i not in by_id]
        if unknown or len(set(order)) != len(order):
            raise ValueError(f"order must list known shot ids once each (unknown: {unknown})")
        out["shots"] = [by_id[i] for i in order]
        for n, shot in enumerate(out["shots"], start=1):
            shot["order"] = n
    for sid, trim in (edl.get("trims") or {}).items():
        if sid not in by_id:
            raise ValueError(f"trim for unknown shot '{sid}'")
        _apply_trim(by_id[sid], float(trim.get("in", 0.0)), trim.get("out"))
    return out


def _apply_trim(shot: dict[str, Any], t_in: float, t_out_raw: Any) -> None:
    sid, full = shot["id"], float(shot["duration_sec"])
    t_out = full if t_out_raw is None else float(t_out_raw)
    if not 0.0 <= t_in < t_out <= full + 1e-6:
        raise ValueError(f"{sid}: trim must satisfy 0 <= in < out <= {full}")
    for line in shot["dialogue_lines"]:
        if t_in > float(line["start_sec"]) or t_out < estimate_line_end(line, full):
            raise ValueError(f"{sid}: trim would cut the dialogue line at {line['start_sec']}s")
    for cue in shot["sfx_cues"]:
        if not t_in <= float(cue["at_sec"]) < t_out:
            raise ValueError(f"{sid}: trim would cut the sound cue '{cue['id']}'")
    for line in shot["dialogue_lines"]:
        line["start_sec"] = round(float(line["start_sec"]) - t_in, 3)
        if "end_sec" in line:
            line["end_sec"] = round(float(line["end_sec"]) - t_in, 3)
    for cue in shot["sfx_cues"]:
        cue["at_sec"] = round(float(cue["at_sec"]) - t_in, 3)
    shot["trim_in_sec"] = round(float(shot.get("trim_in_sec", 0.0)) + t_in, 3)
    shot["duration_sec"] = round(t_out - t_in, 3)
