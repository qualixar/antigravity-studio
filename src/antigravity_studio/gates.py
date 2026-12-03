"""Seven independent, fail-closed mechanical reliability gates bound to SHA-256 fingerprints."""

from __future__ import annotations

import contextlib
import math
import os
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps, ImageStat

from antigravity_studio import VERIFIER_VERSION
from antigravity_studio.hashing import (
    project_lock,
    read_json,
    safe_resolve_inside,
    sha256_file,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.hyperframes_engine import lint_hyperframes_flicker
from antigravity_studio.manifest import validate_against_schema, validate_manifest
from antigravity_studio.media import (
    detect_black_and_freeze,
    extract_keyframe,
    measure_loudness,
    probe_media,
)
from antigravity_studio.originality import verify_copyright
from antigravity_studio.state import (
    artifact_valid_on_disk,
    compute_input_fingerprint,
    invalidate_gates_report,
    load_state,
    master_receipt_is_fresh,
    record_shot_gate_verdict,
    total_attempts,
)


def _image_rgb_histogram(path: Path) -> list[float]:
    with Image.open(path) as img:
        small = img.convert("RGB").resize((64, 64))
        hist = small.histogram()
    total = float(sum(hist)) or 1.0
    return [h / total for h in hist]


def _image_luma_stddev(path: Path) -> float:
    with Image.open(path) as img:
        gray = img.convert("L")
        stat = ImageStat.Stat(gray)
    return round(float(stat.stddev[0]), 3)


def _image_mean_rgb(path: Path) -> tuple[float, float, float]:
    with Image.open(path) as img:
        stat = ImageStat.Stat(img.convert("RGB"))
    return (float(stat.mean[0]), float(stat.mean[1]), float(stat.mean[2]))


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return round(dot / (na * nb), 4)


def _color_distance(rgb_a: tuple[float, float, float], rgb_b: tuple[float, float, float]) -> float:
    return round(math.sqrt(sum((x - y) ** 2 for x, y in zip(rgb_a, rgb_b))) / 441.67, 4)


def sanitize_pil_banner_text(text: str) -> str:
    """Normalize em/en dashes and non-ASCII characters so PIL default bitmap fonts never render tofu boxes."""
    return (
        str(text)
        .replace("\u2014", "-")
        .replace("\u2013", "-")
        .encode("ascii", "replace")
        .decode("ascii")
    )


def run_cast_drift_gate(project_dir: Path, shot_id: str | None = None) -> dict[str, Any]:
    """Gate 2: Fail-closed cast & prop drift verification with receipt-verified refs & full strips."""
    manifest_path = project_dir / "studio.manifest.json"
    if not manifest_path.is_file():
        return {
            "gate_id": "gate_2_cast_drift",
            "name": "Cast & Prop Anti-Drift Gate",
            "passed": False,
            "summary": "studio.manifest.json missing.",
            "metrics": {},
            "issues": ["studio.manifest.json not found"],
        }

    manifest = read_json(manifest_path)
    mval = validate_manifest(manifest)
    if not mval["ok"]:
        return {
            "gate_id": "gate_2_cast_drift",
            "name": "Cast & Prop Anti-Drift Gate",
            "passed": False,
            "summary": "Manifest invalid; cannot run cast drift check.",
            "metrics": {},
            "issues": mval["issues"],
        }

    state = load_state(project_dir)
    max_retries = int(manifest.get("max_retries_per_shot", 2))
    cast_map = {c["id"]: c for c in manifest["cast"]}

    shots = sorted(manifest["shots"], key=lambda s: int(s["order"]))
    if shot_id:
        shots = [s for s in shots if s["id"] == shot_id]
        if not shots:
            return {
                "gate_id": "gate_2_cast_drift",
                "name": "Cast & Prop Anti-Drift Gate",
                "passed": False,
                "summary": f"Unknown shot_id '{shot_id}'.",
                "metrics": {},
                "issues": [f"Unknown shot_id: {shot_id}"],
            }

    out_dir = project_dir / "verification" / "cast_drift"
    out_dir.mkdir(parents=True, exist_ok=True)

    issues: list[str] = []
    checked: dict[str, Any] = {}

    for shot in shots:
        sid = shot["id"]
        shot_issues: list[str] = []
        vid = safe_resolve_inside(project_dir, shot["output_path"])
        if not artifact_valid_on_disk(project_dir, state, sid, shot["output_path"]):
            shot_issues.append(f"{sid}: missing or unverified SHA-256 receipt for {shot['output_path']}")
            issues.extend(shot_issues)
            continue

        info = probe_media(vid)
        if not info.get("ok") or not info.get("has_video") or float(info.get("duration_sec", 0.0)) <= 0.5:
            shot_issues.append(f"{sid}: media probe failed ({info.get('error', 'invalid duration')})")
            issues.extend(shot_issues)
            continue

        dur = float(info["duration_sec"])
        timestamps = [round(max(0.2, dur * 0.2), 2), round(dur * 0.5, 2), round(min(dur - 0.15, dur * 0.85), 2)]
        extracted: list[tuple[float, Path]] = []
        for idx, ts in enumerate(timestamps):
            fp = out_dir / f"{sid}_f{idx}.jpg"
            if extract_keyframe(vid, ts, fp):
                extracted.append((ts, fp))

        if len(extracted) != 3:
            shot_issues.append(f"{sid}: required all 3 keyframes, extracted only {len(extracted)}")
            issues.extend(shot_issues)
            continue

        # Reject blank / solid-color degenerate video frames
        stddevs = [_image_luma_stddev(fp) for _, fp in extracted]
        min_std = min(stddevs)
        if min_std < 4.0:
            shot_issues.append(
                f"{sid}: degenerate/flat video frame detected (min_luma_stddev={min_std} < 4.0)"
            )

        # Intra-shot exposure/color continuity across all 3 keyframes
        hists = [_image_rgb_histogram(fp) for _, fp in extracted]
        intra_sim = min(_cosine_similarity(hists[0], h) for h in hists[1:])
        if intra_sim < 0.35:
            shot_issues.append(f"{sid}: abrupt intra-shot visual discontinuity (hist_sim={intra_sim} < 0.35)")

        # Verify EVERY cast reference exists AND matches its SHA-256 receipt AND compute ref-to-shot metric
        ref_pairs: list[tuple[str, Path]] = []
        ref_scores: dict[str, float] = {}
        cast_ref_hashes: dict[str, str] = {}
        mid_frame_path = extracted[1][1]
        mid_mean_rgb = _image_mean_rgb(mid_frame_path)

        for cref in shot["cast_refs"]:
            c_obj = cast_map.get(cref)
            if not c_obj:
                shot_issues.append(f"{sid}: undefined cast_ref '{cref}'")
                continue
            rrel = c_obj["reference_path"]
            if not artifact_valid_on_disk(project_dir, state, f"cast_{cref}", rrel):
                shot_issues.append(f"{sid}: cast reference 'cast_{cref}' missing or SHA-256 receipt mismatch")
                continue
            crec = state.get("receipts", {}).get(f"cast_{cref}")
            if isinstance(crec, dict) and crec.get("sha256"):
                cast_ref_hashes[str(cref)] = str(crec["sha256"])
            rpath = safe_resolve_inside(project_dir, rrel)
            if _image_luma_stddev(rpath) < 4.0:
                shot_issues.append(f"{sid}: cast reference '{cref}' is blank/solid-color (stddev < 4.0)")
                continue
            ref_pairs.append((cref, rpath))
            ref_dist = _color_distance(_image_mean_rgb(rpath), mid_mean_rgb)
            coherence = round(1.0 - ref_dist, 4)
            ref_scores[cref] = coherence
            # Enforce mechanical reference palette/tone coherence on AI-generated video shots
            if shot.get("tool") not in ("hyperframes_endcard", "pomelli_stitch_hyperframes") and coherence < 0.45:
                shot_issues.append(
                    f"{sid}: cast/prop reference '{cref}' drift detected (ref_palette_coherence={coherence} < 0.45)"
                )

        if not ref_pairs:
            shot_issues.append(f"{sid}: zero valid verified cast references available")

        # Render ALL cast references + all 3 timestamp-paired shot keyframes onto the evidence strip
        all_tiles: list[tuple[str, Path]] = [
            *[(f"REF:{cid}", rp) for cid, rp in ref_pairs],
            *[(f"{sid} @{ts:.1f}s", fp) for ts, fp in extracted],
        ]
        tile_w, tile_h = 320, 180
        strip = Image.new("RGB", (tile_w * len(all_tiles), tile_h + 32), "#121214")
        draw = ImageDraw.Draw(strip)
        for i, (label, tpath) in enumerate(all_tiles):
            with Image.open(tpath) as raw_tile:
                tile = ImageOps.fit(raw_tile.convert("RGB"), (tile_w, tile_h))
                strip.paste(tile, (i * tile_w, 32))
            draw.text((i * tile_w + 8, 8), label, fill="#EDE7DC")

        strip_path = out_dir / f"{sid}_strip.jpg"
        strip.save(strip_path, quality=88)

        attempts = total_attempts(state, sid)
        if attempts > max_retries + 1:
            shot_issues.append(f"{sid}: exceeded bounded retry cap ({attempts} > {max_retries + 1})")

        shot_passed = len(shot_issues) == 0
        shot_detail = {
            "passed": shot_passed,
            "intra_shot_similarity": intra_sim,
            "min_frame_luma_stddev": min_std,
            "ref_palette_coherence": ref_scores,
            "cast_refs_verified": len(ref_pairs),
            "cast_ref_hashes": dict(sorted(cast_ref_hashes.items())),
            "strip_path": str(strip_path.relative_to(project_dir)),
            "attempts": attempts,
            "note": "Mechanical continuity + SHA-256 ref integrity verified; inspect strip_path visually for facial likeness.",
        }
        checked[sid] = shot_detail

        rec = state["receipts"].get(sid)
        if isinstance(rec, dict) and rec.get("sha256"):
            record_shot_gate_verdict(
                project_dir,
                shot_id=sid,
                shot_sha256=rec["sha256"],
                cast_ref_hashes=cast_ref_hashes,
                passed=shot_passed,
                details=shot_detail,
            )

        issues.extend(shot_issues)

    passed = len(issues) == 0 and len(checked) == len(shots)
    return {
        "gate_id": "gate_2_cast_drift",
        "name": "Cast & Prop Anti-Drift Gate",
        "passed": passed,
        "summary": f"Verified {len(checked)}/{len(shots)} shot(s) against SHA-256 cast references; {len(issues)} issue(s).",
        "metrics": {"shots_checked": len(checked), "details": checked},
        "issues": issues,
    }


def run_all_gates(project_dir: Path, *, master_rel: str = "exports/master.mp4") -> dict[str, Any]:
    """Run all 7 fail-closed reliability gates under project lock and bind exports/gates.json to SHA-256."""
    from antigravity_studio import manifest_router

    routed = manifest_router.route("verify_all", project_dir, master_rel=master_rel)
    if routed is not None:
        return routed
    with project_lock(project_dir):
        return _run_all_gates_locked(project_dir, master_rel=master_rel)


def _run_all_gates_locked(project_dir: Path, *, master_rel: str = "exports/master.mp4") -> dict[str, Any]:
    invalidate_gates_report(project_dir)

    manifest_path = project_dir / "studio.manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "overall_pass": False, "error": "studio.manifest.json not found"}

    manifest = read_json(manifest_path)
    gates: list[dict[str, Any]] = []

    # Gate 1: Manifest & Schema Contract
    g1_res = validate_manifest(manifest)
    gates.append(
        {
            "gate_id": "gate_1_schema_contract",
            "name": "Manifest Schema & Runtime Budget Gate",
            "passed": bool(g1_res["ok"]),
            "summary": "Manifest passes Draft 2020-12 contract, unique paths, and runtime budget."
            if g1_res["ok"]
            else "Manifest contract violations detected.",
            "metrics": g1_res["metrics"],
            "issues": g1_res["issues"],
        }
    )

    if not g1_res["ok"]:
        return {
            "ok": False,
            "overall_pass": False,
            "error": "Gate 1 failed; fix studio.manifest.json before verifying media.",
            "issues": g1_res["issues"],
        }

    # Gate 7 is computed early so the evidence sheet badge reflects it; it is reported last.
    g7_res = verify_copyright(project_dir)

    # Gate 2: Cast & Prop Drift Gate
    gates.append(run_cast_drift_gate(project_dir))

    master_path = safe_resolve_inside(project_dir, master_rel)
    shots = sorted(manifest["shots"], key=lambda s: int(s["order"]))
    endcard_shot = shots[-1]
    non_endcard_cutoff = sum(float(s["duration_sec"]) for s in shots[:-1])

    # Gate 3: Seam, Black-Frame, Freeze & HyperFrames Flicker Gate
    g3_issues: list[str] = []
    hf_lint = lint_hyperframes_flicker(project_dir)
    g3_issues.extend(hf_lint["issues"])
    long_blacks = 0
    unintended_freezes = 0
    seams_checked = 0

    if not master_path.is_file():
        g3_issues.append(f"Master file missing: {master_rel}")
    else:
        bf = detect_black_and_freeze(master_path)
        if not bf.get("ok"):
            g3_issues.append(f"Black/freeze detector failed: {bf.get('error')}")
        else:
            bad_blacks = [b for b in bf["black_segments"] if float(b["duration"]) > 0.5]
            long_blacks = len(bad_blacks)
            if long_blacks > 0:
                g3_issues.append(f"Detected {long_blacks} black frame interval(s) exceeding 0.5s.")

            bad_freezes = [f for f in bf["freeze_segments"] if float(f["start"]) < max(0.0, non_endcard_cutoff - 0.3)]
            unintended_freezes = len(bad_freezes)
            if unintended_freezes > 0:
                g3_issues.append(f"Detected {unintended_freezes} unintended freeze segment(s) prior to endcard.")

        # Seam boundary check across shot transitions
        seam_dir = project_dir / "verification" / "seams"
        seam_dir.mkdir(parents=True, exist_ok=True)
        cum = 0.0
        for s in shots[:-1]:
            cum += float(s["duration_sec"])
            for tag, ts in (("pre", max(0.1, cum - 0.15)), ("post", cum + 0.15)):
                sf = seam_dir / f"seam_{s['id']}_{tag}.jpg"
                if not extract_keyframe(master_path, ts, sf) or _image_luma_stddev(sf) < 3.0:
                    g3_issues.append(f"Seam check failed at {ts:.2f}s ({s['id']} {tag}-boundary blank or unreadable)")
            seams_checked += 1

    gates.append(
        {
            "gate_id": "gate_3_seam_flicker",
            "name": "Seam, Black-Frame, Freeze & HyperFrames Flicker Gate",
            "passed": len(g3_issues) == 0,
            "summary": f"long_blacks={long_blacks}, unintended_freezes={unintended_freezes}, seams={seams_checked}, hf_files={hf_lint['scanned_files']}.",
            "metrics": {
                "long_black_segments": long_blacks,
                "unintended_freezes": unintended_freezes,
                "seams_checked": seams_checked,
                "hyperframes_files_linted": hf_lint["scanned_files"],
            },
            "issues": g3_issues,
        }
    )

    # Gate 4: Broadcast Audio Loudness Gate (fail closed, exact max true peak ceiling, accurate dBTP unit)
    g4_issues: list[str] = []
    target_lufs = float(manifest["audio"]["target_lufs"])
    lufs_tol = float(manifest["audio"].get("lufs_tolerance", 1.0))
    max_tp = float(manifest["audio"]["max_true_peak_dbtp"])
    loud: dict[str, Any] = {"ok": False}

    if not master_path.is_file():
        g4_issues.append(f"Master file missing for audio gate: {master_rel}")
    else:
        loud = measure_loudness(master_path)
        if not loud.get("ok"):
            g4_issues.append(str(loud.get("error", "Audio loudness measurement failed")))
        else:
            measured_i = float(loud["integrated_lufs"])
            tp = loud.get("true_peak_dbtp")
            if abs(measured_i - target_lufs) > lufs_tol:
                g4_issues.append(
                    f"Integrated loudness {measured_i:.2f} LUFS outside {target_lufs:.1f} ± {lufs_tol:.1f} LUFS"
                )
            if tp is None:
                g4_issues.append("True peak measurement unavailable (fail-closed).")
            elif float(tp) > max_tp:
                g4_issues.append(f"True peak {float(tp):.2f} dBTP exceeds strict ceiling {max_tp:.1f} dBTP")

    gates.append(
        {
            "gate_id": "gate_4_audio_lufs",
            "name": "EBU R128 Audio Loudness Gate",
            "passed": len(g4_issues) == 0,
            "summary": f"Integrated={loud.get('integrated_lufs')} LUFS, TruePeak={loud.get('true_peak_dbtp')} dBTP.",
            "metrics": {
                "target_lufs": target_lufs,
                "measured_lufs": loud.get("integrated_lufs"),
                "true_peak_dbtp": loud.get("true_peak_dbtp"),
                "max_true_peak_dbtp": max_tp,
            },
            "issues": g4_issues,
        }
    )

    # Gate 5: Master Technical Spec, Per-Shot Duration & Real Visual Tail Frame Verification
    g5_issues: list[str] = []
    target_dur = float(manifest["target_duration_sec"])
    dur_tol = float(manifest.get("duration_tolerance_sec", 2.0))
    req_tail = float(manifest["visual_tail_sec"])
    exp_w_s, _, exp_h_s = manifest.get("resolution", "1920x1080").partition("x")
    exp_w, exp_h = int(exp_w_s), int(exp_h_s)
    exp_fps = float(manifest.get("fps", 30))
    actual_dur = 0.0
    tail_frame_stds: list[float] = []

    if not master_path.is_file():
        g5_issues.append(f"Master file missing for duration/spec gate: {master_rel}")
    else:
        if not master_receipt_is_fresh(project_dir, load_state(project_dir), manifest):
            g5_issues.append("Master commercial receipt is missing or stale (shots or score changed since mastering)")
        probe = probe_media(master_path)
        if not probe.get("ok"):
            g5_issues.append(f"Master probe failed: {probe.get('error')}")
        else:
            actual_dur = float(probe["duration_sec"])
            if abs(actual_dur - target_dur) > dur_tol:
                g5_issues.append(
                    f"Master duration {actual_dur:.2f}s outside target {target_dur:.1f}s ± {dur_tol:.1f}s"
                )
            if int(probe["width"]) != exp_w or int(probe["height"]) != exp_h:
                g5_issues.append(
                    f"Master resolution {probe['width']}x{probe['height']} != manifest {exp_w}x{exp_h}"
                )
            if abs(float(probe["fps"]) - exp_fps) > 0.5:
                g5_issues.append(f"Master fps {probe['fps']} != manifest {exp_fps}")
            if not probe.get("has_video") or not probe.get("has_audio"):
                g5_issues.append("Master must contain both video and audio streams.")

            # Inspect actual frames inside the final visual breathing tail window
            tail_dir = project_dir / "verification" / "tail"
            tail_dir.mkdir(parents=True, exist_ok=True)
            for idx, offset in enumerate((min(req_tail * 0.5, actual_dur - 0.3), 0.25)):
                ts = max(0.1, actual_dur - offset)
                tf = tail_dir / f"tail_{idx}.jpg"
                if not extract_keyframe(master_path, ts, tf):
                    g5_issues.append(f"Failed extracting visual tail frame at {ts:.2f}s")
                else:
                    std = _image_luma_stddev(tf)
                    tail_frame_stds.append(std)
                    if std < 3.0:
                        g5_issues.append(f"Visual tail frame at {ts:.2f}s is black/blank (stddev={std})")

    # Verify individual shot durations & endcard tail duration
    for shot in shots:
        sp = safe_resolve_inside(project_dir, shot["output_path"])
        if not sp.is_file():
            g5_issues.append(f"{shot['id']}: missing shot file for duration verification")
            continue
        sprobe = probe_media(sp)
        if not sprobe.get("ok"):
            g5_issues.append(f"{shot['id']}: shot probe failed")
            continue
        sdur = float(sprobe["duration_sec"])
        planned_sdur = float(shot["duration_sec"])
        if sdur < planned_sdur - 0.6:
            g5_issues.append(f"{shot['id']}: source duration {sdur:.2f}s shorter than planned {planned_sdur}s")
        if shot["id"] == endcard_shot["id"] and sdur < req_tail:
            g5_issues.append(f"Endcard {shot['id']} duration {sdur:.2f}s < visual_tail_sec {req_tail:.1f}s")

    gates.append(
        {
            "gate_id": "gate_5_duration_tail",
            "name": "Duration, Technical Spec & Visual Breathing-Tail Gate",
            "passed": len(g5_issues) == 0,
            "summary": f"actual={actual_dur:.2f}s vs target={target_dur:.1f}s, visual_tail={req_tail:.1f}s, tail_stds={tail_frame_stds}.",
            "metrics": {
                "actual_duration_sec": actual_dur,
                "target_duration_sec": target_dur,
                "visual_tail_sec": req_tail,
                "tail_frame_stddevs": tail_frame_stds,
            },
            "issues": g5_issues,
        }
    )

    # Gate 6: Complete Evidence Contact Sheet (requires ALL manifest shots, atomic write)
    sheet_path = project_dir / "exports" / "gates-sheet.jpg"
    sheet_issues: list[str] = []
    thumbs: list[tuple[str, Path]] = []
    tmp_thumb_dir = project_dir / "verification" / "sheet_frames"
    tmp_thumb_dir.mkdir(parents=True, exist_ok=True)

    for shot in shots:
        sid = shot["id"]
        vid = safe_resolve_inside(project_dir, shot["output_path"])
        if not vid.is_file():
            sheet_issues.append(f"{sid}: missing video for contact sheet")
            continue
        tf = tmp_thumb_dir / f"{sid}.jpg"
        dur = float(shot["duration_sec"])
        if not extract_keyframe(vid, max(0.2, dur * 0.45), tf):
            sheet_issues.append(f"{sid}: failed extracting contact-sheet frame")
            continue
        thumbs.append((f"{sid} ({shot['era_label']})", tf))

    sheet_sha256: str | None = None
    if len(thumbs) != len(shots):
        sheet_issues.append(f"Incomplete contact sheet: rendered {len(thumbs)}/{len(shots)} shots.")
    else:
        cols = min(4, len(thumbs))
        rows = math.ceil(len(thumbs) / cols)
        tw, th = 400, 225
        header_h = 64
        canvas = Image.new("RGB", (cols * tw, header_h + rows * (th + 30)), "#121214")
        draw = ImageDraw.Draw(canvas)
        overall_with_sheet = all(g["passed"] for g in gates) and bool(g7_res["passed"]) and len(sheet_issues) == 0
        badge = "PASS" if overall_with_sheet else "FAIL"
        badge_color = "#00D4AA" if overall_with_sheet else "#FF5A5F"
        safe_title = sanitize_pil_banner_text(manifest["title"])
        draw.text((20, 20), f"ANTIGRAVITY STUDIO | {safe_title} | GATES: {badge}", fill=badge_color)
        for idx, (label, fp) in enumerate(thumbs):
            r, c = divmod(idx, cols)
            x, y = c * tw, header_h + r * (th + 30)
            with Image.open(fp) as t_img:
                tile = ImageOps.fit(t_img.convert("RGB"), (tw - 8, th - 8))
                canvas.paste(tile, (x + 4, y + 26))
            draw.text((x + 10, y + 4), label, fill="#EDE7DC")

        sheet_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_sheet_name = tempfile.mkstemp(prefix=".gates-sheet.", suffix=".jpg", dir=str(sheet_path.parent))
        os.close(fd)
        tmp_sheet = Path(tmp_sheet_name)
        try:
            canvas.save(tmp_sheet, quality=90)
            os.replace(tmp_sheet, sheet_path)
            sheet_sha256 = sha256_file(sheet_path)
        finally:
            with contextlib.suppress(OSError):
                if tmp_sheet.exists():
                    tmp_sheet.unlink()

    gates.append(
        {
            "gate_id": "gate_6_contact_sheet",
            "name": "Evidence Contact Sheet & Proof Artifact Gate",
            "passed": len(sheet_issues) == 0 and sheet_path.is_file(),
            "summary": f"Rendered {len(thumbs)}/{len(shots)}-shot proof contact sheet to exports/gates-sheet.jpg.",
            "metrics": {
                "shots_rendered": len(thumbs),
                "shots_expected": len(shots),
                "sheet_exists": sheet_path.is_file(),
                "sheet_sha256": sheet_sha256,
            },
            "issues": sheet_issues,
        }
    )

    gates.append(g7_res)

    overall_pass = all(g["passed"] for g in gates)
    fingerprint = compute_input_fingerprint(project_dir, master_rel=master_rel)
    report = {
        "schema_version": "1.1.0",
        "verifier_version": VERIFIER_VERSION,
        "project_id": manifest["project_id"],
        "input_fingerprint": fingerprint,
        "overall_pass": overall_pass,
        "checked_at": utc_now_iso(),
        "contact_sheet_path": "exports/gates-sheet.jpg" if sheet_path.is_file() else None,
        "gates": gates,
    }

    contract_errors = validate_against_schema(report, "gates.report.schema.json")
    if contract_errors:
        return {"ok": False, "overall_pass": False, "error": "Generated gates report failed schema contract", "issues": contract_errors}

    gates_json = project_dir / "exports" / "gates.json"
    write_json_atomic(gates_json, report)

    return {
        "ok": overall_pass,
        "overall_pass": overall_pass,
        "input_fingerprint": fingerprint,
        "gates_path": str(gates_json.resolve()),
        "contact_sheet_path": str(sheet_path.resolve()) if sheet_path.is_file() else None,
        "report": report,
    }
