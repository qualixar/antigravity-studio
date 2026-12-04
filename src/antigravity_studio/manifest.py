"""Packaged Draft 2020-12 JSON Schema loading, strict manifest validation, and KAIRO starter."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from antigravity_studio.hashing import safe_resolve_inside, write_json_atomic

RESERVED_PROJECT_PATHS = frozenset(
    {
        "studio.manifest.json",
        "state.json",
        ".agstudio.lock",
        "exports/gates.json",
        "exports/gates-sheet.jpg",
        "exports/master.mp4",
    }
)


def load_schema(schema_filename: str) -> dict[str, Any]:
    """Load a packaged JSON Schema cleanly via importlib.resources (wheel-safe)."""
    pkg = resources.files("antigravity_studio.contracts")
    target = pkg.joinpath(schema_filename)
    if not target.is_file():
        raise FileNotFoundError(f"Missing packaged contract schema: {schema_filename}")
    return json.loads(target.read_text(encoding="utf-8"))


def validate_against_schema(payload: Any, schema_filename: str) -> list[str]:
    """Validate payload against a packaged Draft 2020-12 schema."""
    schema = load_schema(schema_filename)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda err: list(err.path))
    formatted: list[str] = []
    for err in errors:
        loc = ".".join(str(p) for p in err.path) or "<root>"
        formatted.append(f"{loc}: {err.message}")
    return formatted


def _normalize_rel_path(rel_path: str) -> str:
    """Drop only literal leading './' segments (str.lstrip('./') would turn '../x' into 'x')."""
    norm = Path(rel_path).as_posix()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def validate_manifest(manifest: Any) -> dict[str, Any]:
    """Run strict schema validation FIRST, then semantic/path/budget validation."""
    if not isinstance(manifest, dict):
        return {
            "ok": False,
            "issues": ["<root>: Manifest must be a JSON object."],
            "metrics": {},
        }

    schema_issues = validate_against_schema(manifest, "studio.manifest.schema.json")
    if schema_issues:
        # Stop before semantic checks so malformed types never cause runtime crashes
        return {"ok": False, "issues": schema_issues, "metrics": {}}

    issues: list[str] = []
    seen_paths: dict[str, str] = {}

    def _register_path(owner: str, rel_path: str) -> None:
        norm = _normalize_rel_path(rel_path)
        try:
            safe_resolve_inside(Path("/tmp/_agstudio_check"), norm)
        except ValueError as exc:
            issues.append(f"{owner}: {exc}")
            return
        if norm in RESERVED_PROJECT_PATHS or norm.startswith("receipts/"):
            issues.append(f"{owner}: path '{norm}' collides with reserved studio state/receipt path")
            return
        if norm in seen_paths:
            issues.append(f"{owner}: path '{norm}' duplicates path already claimed by {seen_paths[norm]}")
            return
        seen_paths[norm] = owner

    # Cast uniqueness & path safety
    cast_ids: set[str] = set()
    for member in manifest["cast"]:
        cid = member["id"]
        if cid in cast_ids:
            issues.append(f"Duplicate cast id: {cid}")
        cast_ids.add(cid)
        _register_path(f"cast:{cid}", member["reference_path"])

    # Score path safety
    _register_path("audio:score", manifest["audio"]["score_path"])

    # Shot uniqueness, ordering, cast references, anchor order, and duration budget
    shots = manifest["shots"]
    shot_ids: set[str] = set()
    orders: list[int] = []
    total_duration = 0.0
    endcard_count = 0

    for shot in shots:
        sid = shot["id"]
        if sid in shot_ids:
            issues.append(f"Duplicate shot id: {sid}")
        shot_ids.add(sid)
        orders.append(int(shot["order"]))
        dur = float(shot["duration_sec"])
        total_duration += dur
        _register_path(f"shot:{sid}", shot["output_path"])

        if shot["tool"] == "hyperframes_endcard":
            endcard_count += 1

        for ref in shot["cast_refs"]:
            if ref not in cast_ids:
                issues.append(f"{sid}: unknown cast_ref '{ref}' (defined cast: {sorted(cast_ids)})")

        anchor = shot.get("anchor_from_shot")
        if anchor is not None and anchor not in shot_ids:
            issues.append(f"{sid}: anchor_from_shot '{anchor}' must reference an earlier shot")

    if orders != list(range(1, len(orders) + 1)):
        issues.append(f"Shot order must be contiguous 1..{len(orders)}, got {orders}")

    if endcard_count == 0:
        issues.append("Manifest must include a final shot with tool='hyperframes_endcard' to guarantee visual tail.")
    elif shots[-1]["tool"] != "hyperframes_endcard":
        issues.append("The final shot must use tool='hyperframes_endcard' for deterministic visual tail enforcement.")
    elif float(shots[-1]["duration_sec"]) < float(manifest["visual_tail_sec"]):
        issues.append(
            f"Final endcard duration ({shots[-1]['duration_sec']}s) is shorter than visual_tail_sec ({manifest['visual_tail_sec']}s)."
        )

    target = float(manifest["target_duration_sec"])
    tolerance = float(manifest.get("duration_tolerance_sec", 2.0))
    if abs(total_duration - target) > tolerance:
        issues.append(
            f"Shot duration sum ({total_duration:.1f}s) deviates from target ({target:.1f}s ± {tolerance:.1f}s)"
        )

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "metrics": {
            "cast_count": len(cast_ids),
            "shot_count": len(shots),
            "planned_duration_sec": round(total_duration, 2),
            "target_duration_sec": target,
            "visual_tail_sec": float(manifest["visual_tail_sec"]),
            "execution_mode": manifest.get("execution_mode", "director"),
        },
    }


def build_kairo_manifest(
    project_id: str = "kairo-made-to-stay",
    execution_mode: str = "director",
) -> dict[str, Any]:
    """Return the Episode 1 KAIRO 30-year minimalist leather bag commercial manifest."""
    return {
        "schema_version": "1.0.0",
        "project_id": project_id,
        "title": "KAIRO — Made to Stay (60s Brand Ad Film)",
        "execution_mode": execution_mode,
        "aspect_ratio": "16:9",
        "fps": 30,
        "resolution": "1920x1080",
        "target_duration_sec": 60.0,
        "duration_tolerance_sec": 2.0,
        "visual_tail_sec": 3.5,
        "max_retries_per_shot": 2,
        "brand": {
            "name": "KAIRO",
            "tagline": "Made to stay.",
            "category": "Minimalist architectural full-grain leather heritage bags",
            "palette": ["#121214", "#EDE7DC", "#8C5A3C", "#D4A359"],
            "notebooklm_topic": "Luxury heritage minimalist leather bag storytelling, 30-year generational commercial arcs, and Google AI creative pipeline proof",
            "pomelli_brief": "Extract Business DNA and generate luxury studio Photoshoot hero product shots for KAIRO, an architectural matte-obsidian full-grain leather heritage bag brand on warm travertine stone with subtle burnished brass hardware. Tone: restrained, timeless, confident.",
            "stitch_prompt": "Design a luxury minimalist desktop e-commerce flagship landing page for KAIRO (architectural full-grain leather heritage bags). Palette: obsidian #121214 background, warm travertine bone #EDE7DC typography, aged cognac #8C5A3C and burnished amber #D4A359 accents. Sections: full-bleed hero with 'Made to stay.' serif headline, 30-year patina timeline slider, craftsmanship material closeup, and minimalist checkout card."
        },
        "cast": [
            {
                "id": "aarav",
                "name": "Aarav",
                "role": "character",
                "master_prompt": "Photorealistic studio Character Poster of Aarav, a 24-year-old South Asian male architect, warm expressive dark eyes, defined jawline, charcoal tailored wool overcoat, subtle stubble, neutral warm studio key lighting, 85mm cinema lens, sharp facial detail.",
                "reference_path": "cast/aarav_master.png",
                "age_progression": ["1996 age 24", "2004 age 32", "2012 age 40", "2019 age 47", "2026 age 54 silver-streaked hair"]
            },
            {
                "id": "meera",
                "name": "Meera",
                "role": "character",
                "master_prompt": "Photorealistic studio Character Poster of Meera, a 24-year-old South Asian female industrial designer, warm intelligent gaze, natural wavy dark hair, cream minimalist trench coat, soft warm rim lighting, 85mm cinema lens, sharp facial detail.",
                "reference_path": "cast/meera_master.png",
                "age_progression": ["1996 age 24", "2004 age 32", "2012 age 40", "2019 age 47", "2026 age 54 graceful silver strands"]
            },
            {
                "id": "kairo_bag",
                "name": "KAIRO Heritage Bag",
                "role": "prop",
                "master_prompt": "Studio hero product reference sheet of the KAIRO minimalist structured architectural tote-briefcase in matte obsidian full-grain leather, single clean brushed-brass rectangular magnetic clasp, structured gusset, zero loud logos, front and 3/4 angles on warm travertine stone.",
                "reference_path": "cast/kairo_bag_master.png",
                "age_progression": ["1996 crisp new matte leather", "2004 softly creased", "2012 rich travel patina", "2019 worn softened corners", "2026 deep heirloom gloss"]
            }
        ],
        "audio": {
            "target_lufs": -14.0,
            "lufs_tolerance": 1.0,
            "max_true_peak_dbtp": -1.0,
            "score_tool": "flow_music",
            "score_prompt": "60-second evolving cinematic minimalist luxury ad film score in D minor resolving to D major. 0:00-0:15 urgent soft felt piano ostinato; 0:15-0:31 warm solo cello enters with intimate breath; 0:31-0:47 lush strings swell with golden emotional lift; 0:47-0:60 restrained modern piano and cello resolve to one resonant warm major chord with clean 3.5-second decay tail. Zero vocals, cinema mix.",
            "score_path": "audio/score_master.wav",
            "stems": ["piano", "cello", "strings", "percussion"]
        },
        "shots": [
            {
                "id": "shot_01",
                "order": 1,
                "era_label": "1996",
                "duration_sec": 7.0,
                "tool": "google_flow",
                "model": "gemini-omni-1.2-flash",
                "flow_features": ["Character Poster", "Ingredients", "Native Audio"],
                "camera": "Low-angle 35mm anamorphic handheld tracking shot chasing from side-rear",
                "lighting": "Wet monsoon night, amber tungsten platform lamps reflecting off rain puddles",
                "audio_cue": "Monsoon rain hiss, distant train whistle, running footsteps, joyful breath",
                "prompt": "1996 rainy vintage train platform at dusk. Aarav (age 24, charcoal coat) sprints clutching his crisp brand-new matte obsidian KAIRO leather bag with brass clasp. Meera (age 24, cream trench) leans from the open train doorway, catches his wrist, and pulls him aboard laughing. Cinematic 35mm film grain, realistic water spray.",
                "cast_refs": ["aarav", "meera", "kairo_bag"],
                "anchor_from_shot": None,
                "output_path": "shots/shot_01.mp4"
            },
            {
                "id": "shot_02",
                "order": 2,
                "era_label": "2004",
                "duration_sec": 8.0,
                "tool": "google_flow",
                "model": "gemini-omni-1.2-flash",
                "flow_features": ["Character Arc", "Lucid Glass", "Ingredients"],
                "camera": "Overhead Dutch top-down drifting into a slow 50mm gimbal push-in",
                "lighting": "2 AM warm tungsten desk lamp + rain-streaked window neon refraction via Lucid Glass",
                "audio_cue": "Soft rain against window glass, gentle fabric rustle",
                "prompt": "2004 cramped startup studio apartment at 2 AM. Blueprints and prototypes cover the desk. Aarav (age 32, tired, subtle stubble) rests his head beside his softly creased matte obsidian KAIRO bag. Meera (age 32) enters frame gently and drapes her warm coat over his shoulders. Optical glass reflections, intimate cinema realism.",
                "cast_refs": ["aarav", "meera", "kairo_bag"],
                "anchor_from_shot": "shot_01",
                "output_path": "shots/shot_02.mp4"
            },
            {
                "id": "shot_03",
                "order": 3,
                "era_label": "2012",
                "duration_sec": 8.0,
                "tool": "google_flow",
                "model": "gemini-omni-1.2-flash",
                "flow_features": ["Character Arc", "Ingredients", "Frames"],
                "camera": "Wide 24mm anamorphic Steadicam lateral dolly-track moving left-to-right",
                "lighting": "High-contrast architectural morning sunbeams slicing across glass airport terminal",
                "audio_cue": "Echoing terminal footsteps, subtle airport ambience",
                "prompt": "2012 towering sunlit glass airport terminal. Aarav (age 40, tailored dark blazer) and Meera (age 40, structured ivory coat) stride confidently side by side through golden sunbeams. The weathered obsidian KAIRO leather bag swings naturally at Aarav's side, showing authentic travel patina and brass clasp glint.",
                "cast_refs": ["aarav", "meera", "kairo_bag"],
                "anchor_from_shot": "shot_02",
                "output_path": "shots/shot_03.mp4"
            },
            {
                "id": "shot_04",
                "order": 4,
                "era_label": "2019",
                "duration_sec": 8.0,
                "tool": "google_flow",
                "model": "gemini-omni-1.2-flash",
                "flow_features": ["Character Arc", "Ingredients"],
                "camera": "Tight 85mm cinema macro close-up, f/1.4 shallow depth of field, locked tripod",
                "lighting": "Quiet cool corridor daylight balanced with soft warm skin key",
                "audio_cue": "Near-silent breath, subtle creak of worn leather, solo cello entry",
                "prompt": "2019 quiet minimalist hospital corridor bench. Zero dialogue. Tight frame on Aarav's (age 47) weathered hands resting firmly on top of the softened, well-traveled obsidian KAIRO leather bag on his lap. Meera's (age 47) hand enters frame slowly and squeezes his hand with deep quiet love.",
                "cast_refs": ["aarav", "meera", "kairo_bag"],
                "anchor_from_shot": "shot_03",
                "output_path": "shots/shot_04.mp4"
            },
            {
                "id": "shot_05",
                "order": 5,
                "era_label": "2026",
                "duration_sec": 8.0,
                "tool": "google_flow",
                "model": "gemini-omni-1.2-flash",
                "flow_features": ["Character Arc", "Lucid Glass", "Ingredients"],
                "camera": "Low-angle 40mm crane-up into warm golden backlight rim flare",
                "lighting": "Golden-hour rooftop sunset with natural Lucid Glass anamorphic lens bloom",
                "audio_cue": "Warm breeze, soft brass magnetic clasp click, swelling strings",
                "prompt": "2026 golden-hour architectural studio rooftop overlooking dusk skyline. Silver-streaked Aarav (age 54) and Meera (age 54) smile warmly as Aarav hands the beautifully patinaed 30-year-old obsidian KAIRO bag across to their 22-year-old daughter stepping forward for her own first journey.",
                "cast_refs": ["aarav", "meera", "kairo_bag"],
                "anchor_from_shot": "shot_04",
                "output_path": "shots/shot_05.mp4"
            },
            {
                "id": "shot_06",
                "order": 6,
                "era_label": "THE WORLD",
                "duration_sec": 8.0,
                "tool": "project_genie",
                "model": "genie-4",
                "flow_features": ["Photo-to-3D-World", "Live Walk"],
                "camera": "Continuous forward first-person 3D glide into architectural space",
                "lighting": "Sunlit minimalist travertine stone showroom with warm skylight shafts",
                "audio_cue": "Quiet gallery reverb, rising orchestral harmonics",
                "prompt": "Explorable 3D minimalist KAIRO flagship gallery crafted from warm travertine stone pillars, brushed brass pedestals, and dramatic skylight shafts displaying the matte obsidian KAIRO bag at center stage.",
                "cast_refs": ["kairo_bag"],
                "anchor_from_shot": "shot_05",
                "output_path": "shots/shot_06.mp4"
            },
            {
                "id": "shot_07",
                "order": 7,
                "era_label": "THE BRAND",
                "duration_sec": 7.0,
                "tool": "pomelli_stitch_hyperframes",
                "model": "pomelli+stitch+hyperframes",
                "flow_features": ["Pomelli Photoshoot", "Stitch MCP", "HyperFrames 60fps"],
                "camera": "Deterministic 60fps motion-graphics pullback from studio hero photo into live website frame",
                "lighting": "Obsidian #121214 and warm bone #EDE7DC luxury digital presentation",
                "audio_cue": "Crisp minimalist swell into peak chord",
                "prompt": "Composite Pomelli Photoshoot hero still of the KAIRO bag transitioning cleanly into the live interactive Stitch-designed KAIRO e-commerce website scrolling smoothly inside a sleek browser bezel.",
                "cast_refs": ["kairo_bag"],
                "anchor_from_shot": "shot_06",
                "output_path": "shots/shot_07.mp4"
            },
            {
                "id": "shot_08",
                "order": 8,
                "era_label": "KAIRO",
                "duration_sec": 6.0,
                "tool": "hyperframes_endcard",
                "model": "hyperframes-deterministic",
                "flow_features": ["HyperFrames Endcard", "3.5s Visual Tail"],
                "camera": "Locked minimalist title card with subtle 2% slow drift and 3.5s clean breathing tail",
                "lighting": "Matte obsidian texture with burnished amber hairline accent",
                "audio_cue": "Final resonant major piano/cello chord decays cleanly with 3.5s visual tail",
                "prompt": "Deterministic HyperFrames luxury end card: KAIRO serif wordmark above 'Made to stay.' tagline, holding cleanly for 3.5 seconds after final audio resolve.",
                "cast_refs": ["kairo_bag"],
                "anchor_from_shot": "shot_07",
                "output_path": "shots/shot_08.mp4"
            }
        ]
    }


def write_starter_project(
    project_dir: Path,
    project_id: str = "kairo-made-to-stay",
    *,
    execution_mode: str = "director",
    force: bool = False,
) -> dict[str, Any]:
    """Scaffold a production project directory with validated starter manifest (refuses overwrite unless force=True)."""
    if execution_mode not in ("director", "autopilot"):
        return {
            "ok": False,
            "error": f"Invalid execution_mode '{execution_mode}': expected 'director' or 'autopilot'.",
        }
    manifest_path = project_dir / "studio.manifest.json"
    if manifest_path.is_file() and not force:
        return {
            "ok": False,
            "error": f"Manifest already exists at {manifest_path}. Refusing to overwrite without --force / force=True.",
        }
    for sub in ("cast", "shots", "audio", "brand", "website", "receipts", "receipts/history", "verification", "exports", "hyperframes"):
        (project_dir / sub).mkdir(parents=True, exist_ok=True)
    manifest = build_kairo_manifest(project_id=project_id, execution_mode=execution_mode)
    validation = validate_manifest(manifest)
    if not validation["ok"]:
        return {"ok": False, "error": "Starter manifest failed validation", "issues": validation["issues"]}
    write_json_atomic(manifest_path, manifest)
    from antigravity_studio.project_guide import write_guide

    return {
        "ok": True,
        "agent_guide": write_guide(project_dir),
        "project_dir": str(project_dir.resolve()),
        "manifest_path": str(manifest_path.resolve()),
        "execution_mode": execution_mode,
        "validation": validation,
    }
