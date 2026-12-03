"""E5: starter beat and shot skeletons for the five common film types. All wording is generic placeholder text.

Each template is plain data: (scene heading, what to show, seconds). The durations add up to the target
length, so the skeleton is a real budget you can edit rather than a blank page.
"""

from __future__ import annotations

from typing import Any

from antigravity_studio.hashing import write_json_atomic
from antigravity_studio.project_view import fix_input, project_path
from antigravity_studio.tool_registry import studio_tool

BEATS_REL = "beats.json"
TEMPLATE_REL = "template.json"

TEMPLATES: dict[str, dict[str, Any]] = {
    "short_film": {
        "summary": "A 2.5 minute story: setup, change, two attempts, the turn, resolution.",
        "aspect_ratio": "16:9", "faceless": False, "total_sec": 150,
        "beats": (
            ("Opening image", "Show the main character in their normal world.", 20),
            ("The change", "Something happens that the character cannot ignore.", 25),
            ("First attempt", "The character tries to fix it.", 30),
            ("It gets worse", "The fix makes the trouble bigger.", 30),
            ("The turn", "A choice that costs something.", 25),
            ("Resolution", "Show what is different now, in one clear image.", 20),
        ),
    },
    "youtube_short": {
        "summary": "A 45 second vertical film: a hook, three quick beats, a closing line.",
        "aspect_ratio": "9:16", "faceless": False, "total_sec": 45,
        "beats": (
            ("Hook", "One striking image or question in the first three seconds.", 5),
            ("Beat one", "The first fact, step or moment.", 12),
            ("Beat two", "The second fact, step or moment.", 12),
            ("Beat three", "The surprise or payoff.", 11),
            ("Closing line", "One sentence to remember, then end.", 5),
        ),
    },
    "ad": {
        "summary": "A 30 second product ad with hero shots of the product.",
        "aspect_ratio": "16:9", "faceless": False, "total_sec": 30,
        "beats": (
            ("Problem", "A person meets the everyday problem the product solves.", 6),
            ("Product hero shot", "The product alone, lit cleanly, label readable.", 8),
            ("Product in use", "The product being used; hands and result visible.", 8),
            ("Product hero close-up", "A close detail of the product and its material.", 5),
            ("Call to action", "The product, the name and one line to act on.", 3),
        ),
        "product_hero_beats": (1, 3),
    },
    "explainer": {
        "summary": "A 2 minute faceless explainer built from diagrams, footage and a voiceover.",
        "aspect_ratio": "16:9", "faceless": True, "total_sec": 120,
        "beats": (
            ("The question", "State the question the film answers.", 15),
            ("Why it matters", "One concrete example of the problem.", 20),
            ("How it works, part one", "The first idea, drawn or shown.", 25),
            ("How it works, part two", "The second idea, building on the first.", 25),
            ("Putting it together", "One worked example from start to finish.", 25),
            ("Takeaway", "The answer in one sentence and what to do next.", 10),
        ),
    },
    "music_video": {
        "summary": "A 2 minute music video: intro, two verses, a chorus and an outro.",
        "aspect_ratio": "16:9", "faceless": False, "total_sec": 120,
        "beats": (
            ("Intro", "Establish the place and the mood.", 12),
            ("Verse one", "The performer or character in the first location.", 24),
            ("Chorus", "The widest, most colourful images.", 24),
            ("Verse two", "A second location, a new angle on the same story.", 24),
            ("Final chorus", "Repeat the chorus images, bigger.", 24),
            ("Outro", "Slow down and fade to the closing image.", 12),
        ),
    },
}


def _skeleton(name: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    spec = TEMPLATES[name]
    hero = set(spec.get("product_hero_beats", ()))
    beats, shots = [], []
    for index, (heading, action, seconds) in enumerate(spec["beats"]):
        beat_id, shot_id = f"b{index + 1:02d}", f"s{index + 1:02d}"
        beats.append({"id": beat_id, "scene_heading": heading, "action": action, "dialogue": [],
                      "duration_sec": seconds})
        shots.append({"id": shot_id, "beat_id": beat_id, "order": index + 1, "duration_sec": seconds,
                      "kind": "product_hero" if index in hero else "standard",
                      "characters": [], "products": [], "prompt": ""})
    meta = {"template": name, "summary": spec["summary"], "aspect_ratio": spec["aspect_ratio"],
            "faceless": spec["faceless"], "total_sec": sum(s["duration_sec"] for s in shots), "shots": shots}
    return beats, meta


@studio_tool("studio_templates_list", ("templates", "list"))
def studio_templates_list() -> dict[str, Any]:
    """List the starter templates: short_film, youtube_short, ad, explainer, music_video."""
    items = [{"name": n, "summary": t["summary"], "total_sec": t["total_sec"],
              "aspect_ratio": t["aspect_ratio"], "beats": len(t["beats"])} for n, t in TEMPLATES.items()]
    return {"ok": True, "templates": items}


@studio_tool("studio_template_apply", ("template", "apply"))
def studio_template_apply(*, project_dir: str, name: str, overwrite: bool = False) -> dict[str, Any]:
    """Write a starter beats.json and template.json (shot skeleton with durations) into the project."""
    if name not in TEMPLATES:
        raise fix_input("unknown_template", f"There is no template called '{name}'.",
                        f"Choose one of: {', '.join(TEMPLATES)}.")
    root = project_path(project_dir)
    existing = [rel for rel in (BEATS_REL, TEMPLATE_REL) if (root / rel).exists()]
    if existing and not overwrite:
        raise fix_input("template_would_overwrite", f"{', '.join(existing)} already exists in this project.",
                        "Use --overwrite to replace it, or work in a new project folder.")
    beats, meta = _skeleton(name)
    write_json_atomic(root / BEATS_REL, beats)
    write_json_atomic(root / TEMPLATE_REL, meta)
    return {"ok": True, "template": name, "beats_path": str(root / BEATS_REL),
            "template_path": str(root / TEMPLATE_REL), "total_sec": meta["total_sec"],
            "aspect_ratio": meta["aspect_ratio"], "shots": len(meta["shots"])}
