"""Built-in original starter film: RUDRA - Monsoon Vigilante (Indian sci-fi, en-IN + Hindi).

Every character, place, and line here is original to this template. Prompts are self-contained
(Google Flow treats each prompt on its own): continuity block, timed beats, quoted speech,
ambience, style, and an Avoid list, with no on-screen text.
"""

from __future__ import annotations

from typing import Any

TEMPLATE_ID = "rudra-monsoon-vigilante"
TEMPLATES = (TEMPLATE_ID,)

CONTINUITY = (
    "CONTINUITY: Mumbai in the monsoon of 2047, a flooded coastal megacity of stilted towers, tarp markets "
    "and slow water taxis; heavy warm rain, sodium-orange streetlights mixed with cold cyan storm light, wet "
    "reflective surfaces everywhere; photoreal cinematic look, natural skin texture, 24 fps film grain, "
    "palette of storm slate, sodium amber and copper."
)
AVOID = (
    "Avoid: on-screen text, subtitles, captions, watermarks, logos, brand marks, chest emblems, franchise "
    "costumes, capes with symbols, extra fingers, face morphing, warped hands, lip-sync drift, jump cuts, "
    "cartoon look, oversaturated skin."
)
RUDRA_LOOK = (
    "RUDRA (the young Indian man from the attached RUDRA reference image, 29, lean athletic build, short wet "
    "black hair, light stubble) wears a matte charcoal rain-shell harness with three copper coil ribs across "
    "the chest, a storm-grey hooded poncho, a brass tidal-turbine gauntlet on the right forearm only, and "
    "smoked visor goggles pushed up on the forehead; mouth always uncovered"
)
KAVYA_LOOK = (
    "INSPECTOR KAVYA (the Indian woman from the attached KAVYA reference image, 34) wears a khaki flood-unit "
    "rain jacket with reflective sleeve bands, a navy cap, a short side braid and a silver wristwatch"
)
ZOYA_LOOK = (
    "DR. ZOYA (the Indian woman from the attached ZOYA reference image, 62) wears an olive cardigan, round "
    "reading glasses on a cord, grey-streaked hair in a low bun, and a leather tool belt with brass gauges"
)
SAHUKAR_LOOK = (
    "BHAIRAV SAHUKAR (the Indian man from the attached SAHUKAR reference image, late fifties, heavy-set) wears "
    "a cream silk bandhgala with gold-thread raindrop embroidery, rimless gold glasses, and carries a black "
    "umbrella with a brass handle"
)


def _prompt(*parts: str) -> str:
    return " ".join([CONTINUITY, *parts, AVOID])


def _cast() -> list[dict[str, Any]]:
    return [
        {
            "id": "rudra",
            "name": "Veer Kadam / RUDRA",
            "role": "hero",
            "description": "A monsoon power-line technician from a Koliwada fishing colony who wears a storm-drinking "
            "harness to break the water cartel's grip on the city.",
            "poster_prompt": f"Studio character reference poster, full body and face close-up side by side. {RUDRA_LOOK}. "
            "Neutral grey backdrop, soft key light, sharp facial detail. " + AVOID,
            "reference_images": ["cast/rudra_master.png"],
            "wardrobe_invariants": [
                "matte charcoal rain-shell harness with three copper coil ribs",
                "storm-grey hooded poncho with no symbol",
                "brass tidal-turbine gauntlet on RIGHT forearm only",
                "smoked visor goggles; mouth never covered",
            ],
            "voice_profiles": {
                "en-IN": {"voice": "warm low baritone, Mumbai Indian English", "style": "quiet, controlled, short sentences"},
                "hi": {"voice": "same actor, Mumbaiya Hindi", "style": "low and steady, never shouting"},
            },
        },
        {
            "id": "kavya",
            "name": "Inspector Kavya Rao",
            "role": "ally",
            "description": "An honest flood-response officer who distrusts masked vigilantes until she sees the water flow.",
            "poster_prompt": f"Studio character reference poster, full body and face close-up side by side. {KAVYA_LOOK}. "
            "Neutral grey backdrop, soft key light, sharp facial detail. " + AVOID,
            "reference_images": ["cast/kavya_master.png"],
            "wardrobe_invariants": ["khaki rain jacket with reflective sleeve bands", "navy cap", "short side braid",
                                    "silver wristwatch on left wrist"],
            "voice_profiles": {
                "en-IN": {"voice": "clear alto, Indian English", "style": "brisk, commanding"},
                "hi": {"voice": "same actor, Hindi", "style": "firm, clipped"},
            },
        },
        {
            "id": "zoya",
            "name": "Dr. Zoya Qureshi",
            "role": "mentor",
            "description": "A retired hydro-engineer who built the harness from salvaged tidal-turbine parts.",
            "poster_prompt": f"Studio character reference poster, full body and face close-up side by side. {ZOYA_LOOK}. "
            "Neutral grey backdrop, soft key light, sharp facial detail. " + AVOID,
            "reference_images": ["cast/zoya_master.png"],
            "wardrobe_invariants": ["olive cardigan", "round reading glasses on a cord", "grey-streaked low bun",
                                    "leather tool belt with brass gauges"],
            "voice_profiles": {
                "en-IN": {"voice": "dry, warm, elderly Indian English", "style": "wry, unhurried"},
                "hi": {"voice": "same actor, Urdu-tinged Hindi", "style": "gentle, precise"},
            },
        },
        {
            "id": "sahukar",
            "name": "Bhairav Sahukar",
            "role": "villain",
            "description": "Boss of the Neer Syndicate, who padlocks the city's drinking-water tanks during the floods.",
            "poster_prompt": f"Studio character reference poster, full body and face close-up side by side. {SAHUKAR_LOOK}. "
            "Neutral grey backdrop, soft key light, sharp facial detail. " + AVOID,
            "reference_images": ["cast/sahukar_master.png"],
            "wardrobe_invariants": ["cream silk bandhgala with gold raindrop embroidery", "rimless gold glasses",
                                    "black umbrella with brass handle"],
            "voice_profiles": {
                "en-IN": {"voice": "smooth gravelly bass, Indian English", "style": "soft, menacing, amused"},
                "hi": {"voice": "same actor, Hindi", "style": "slow, velvet threat"},
            },
        },
    ]


def _shots() -> list[dict[str, Any]]:
    return [
        {
            "id": "shot_01", "scene_id": "dry_monsoon", "order": 1, "duration_sec": 8.0, "cast_refs": ["sahukar"],
            "tool": "google_flow", "model": "omni-flash",
            "camera_beat": "Starts wide on the queue, slow push-in to a medium shot of Sahukar under his umbrella.",
            "prompt": _prompt(
                "A flooded night street: families holding steel pots queue in knee-deep water beside a blue water "
                f"tanker that syndicate guards are padlocking. {SAHUKAR_LOOK}.",
                "0-3 s: wide shot of the queue in the rain; 3-6 s: slow push-in as he snaps the padlock shut; "
                "6-8 s: medium shot, he looks along the queue and speaks in calm Indian English: "
                "\"Rain is free. Clean water is not.\"",
                "Audio: heavy rain, distant thunder, murmuring crowd, metal padlock click. Music: none.",
            ),
            "output_path": "shots/shot_01.mp4", "keep_native_audio": True,
            "dialogue_lines": [{"character": "sahukar", "lang": "en-IN", "text": "Rain is free. Clean water is not.",
                                "start_sec": 5.6}],
            "sfx_cues": [{"id": "thunder_open", "label": "distant thunder roll", "at_sec": 0.4}],
        },
        {
            "id": "shot_02", "scene_id": "dry_monsoon", "order": 2, "duration_sec": 8.0, "cast_refs": ["rudra"],
            "tool": "google_flow", "model": "omni-flash",
            "camera_beat": "Low angle from street level, crane up to his eye line on the pole.",
            "prompt": _prompt(
                "Veer, before he becomes RUDRA: the young Indian man from the attached RUDRA reference image, 29, "
                "wearing a soaked orange lineman's jacket and a safety harness, clings to a wet utility pole "
                "repairing a sparking line above the flooded street.",
                "0-3 s: low angle from the water, sparks hiss in the rain; 3-6 s: camera cranes up to his eye line "
                "as he looks down at the queue; 6-8 s: close-up, he says quietly in Hindi: \"पानी सबका है।\"",
                "Audio: rain on metal, electric crackle, faraway crowd. Music: none.",
            ),
            "output_path": "shots/shot_02.mp4", "keep_native_audio": True,
            "dialogue_lines": [{"character": "rudra", "lang": "hi", "text": "पानी सबका है।", "start_sec": 6.2}],
            "sfx_cues": [{"id": "line_spark", "label": "power-line spark crackle", "at_sec": 1.0}],
        },
        {
            "id": "shot_03", "scene_id": "the_harness", "order": 3, "duration_sec": 8.0, "cast_refs": ["zoya", "rudra"],
            "tool": "google_flow", "model": "omni-flash",
            "camera_beat": "Over-the-shoulder from Zoya, slow orbit 30 degrees left to a two-shot.",
            "prompt": _prompt(
                "A cramped rooftop workshop of salvaged turbine parts, warm amber work lamps, rain streaming down "
                f"tarp walls. {ZOYA_LOOK}. She clamps a brass tidal-turbine gauntlet onto the right forearm of the "
                "young man from the attached RUDRA reference image, who wears the charcoal harness with copper ribs.",
                "0-3 s: over her shoulder as the clamp locks; 3-6 s: slow orbit to a two-shot; 6-8 s: she looks up "
                "and says in dry Indian English: \"It drinks the storm, Veer. Don't let it drink you.\"",
                "Audio: rain on tarp, ratchet clicks, low electrical hum. Music: none.",
            ),
            "output_path": "shots/shot_03.mp4", "keep_native_audio": True,
            "dialogue_lines": [{"character": "zoya", "lang": "en-IN",
                                "text": "It drinks the storm, Veer. Don't let it drink you.", "start_sec": 5.4}],
            "sfx_cues": [{"id": "clamp_lock", "label": "heavy brass clamp lock", "at_sec": 2.2}],
        },
        {
            "id": "shot_04", "scene_id": "the_harness", "order": 4, "duration_sec": 8.0, "cast_refs": ["rudra"],
            "tool": "google_flow", "model": "omni-flash",
            "camera_beat": "Medium shot, slow push-in to a close-up as raindrops hang in the air.",
            "prompt": _prompt(
                f"On the workshop roof in the open rain, {RUDRA_LOOK}.",
                "0-3 s: medium shot, he raises the gauntlet and the copper ribs glow amber; 3-6 s: slow push-in as "
                "raindrops around him slow and hang in mid-air; 6-8 s: close-up, he pulls the goggles down and says "
                "in Hindi: \"आज रात बारिश हमारी तरफ़ है।\"",
                "Audio: rising electrical whine, rain suddenly hushed, deep resonant hum. Music: none.",
            ),
            "output_path": "shots/shot_04.mp4", "keep_native_audio": True,
            "dialogue_lines": [{"character": "rudra", "lang": "hi", "text": "आज रात बारिश हमारी तरफ़ है।",
                                "start_sec": 6.0}],
            "sfx_cues": [{"id": "coil_whine", "label": "copper coil power-up whine", "at_sec": 0.8}],
        },
        {
            "id": "shot_05", "scene_id": "tank_heist", "order": 5, "duration_sec": 8.0,
            "cast_refs": ["rudra", "sahukar"], "tool": "google_flow", "model": "omni-flash",
            "camera_beat": "Wide shot of the tank yard, track forward to a standoff two-shot.",
            "prompt": _prompt(
                "The Neer Syndicate tank yard: rows of padlocked blue water tanks under floodlights in driving rain. "
                f"{RUDRA_LOOK}, lands in a crouch and water sprays outward. {SAHUKAR_LOOK}, stands under his umbrella "
                "on a loading ramp.",
                "0-3 s: wide shot, the landing; 3-6 s: camera tracks forward as guards' umbrellas fold in the gust; "
                "6-8 s: two-shot, Sahukar says in Hindi: \"ये शहर मेरा है।\" and RUDRA replies in Indian English: "
                "\"Then pay it back.\"",
                "Audio: storm wind, splash impact, umbrellas snapping. Music: none.",
            ),
            "output_path": "shots/shot_05.mp4", "keep_native_audio": True,
            "dialogue_lines": [
                {"character": "sahukar", "lang": "hi", "text": "ये शहर मेरा है।", "start_sec": 5.8},
                {"character": "rudra", "lang": "en-IN", "text": "Then pay it back.", "start_sec": 7.0},
            ],
            "sfx_cues": [{"id": "landing_splash", "label": "heavy landing splash", "at_sec": 1.2}],
        },
        {
            "id": "shot_06", "scene_id": "tank_heist", "order": 6, "duration_sec": 8.0, "cast_refs": ["kavya", "rudra"],
            "tool": "google_flow", "model": "omni-flash",
            "camera_beat": "Handheld-feel medium shot behind Kavya, pull-back reveal of the standoff.",
            "prompt": _prompt(
                f"Same tank yard in the rain, blue-red police strobes. {KAVYA_LOOK}, steps out of a flood-unit boat with "
                "two constables behind her, torch raised toward the young man from the attached RUDRA reference image "
                "in the charcoal harness with copper ribs.",
                "0-3 s: medium shot from behind her shoulder; 3-6 s: pull-back reveal of both of them facing each "
                "other; 6-8 s: she shouts in Indian English: \"Rudra! Hands where I can see them.\"",
                "Audio: boat motor idling, rain, police radio chatter. Music: none.",
            ),
            "output_path": "shots/shot_06.mp4", "keep_native_audio": True,
            "dialogue_lines": [{"character": "kavya", "lang": "en-IN", "text": "Rudra! Hands where I can see them.",
                                "start_sec": 5.8}],
            "sfx_cues": [{"id": "radio_burst", "label": "police radio squelch", "at_sec": 0.6}],
        },
        {
            "id": "shot_07", "scene_id": "tank_heist", "order": 7, "duration_sec": 8.0, "cast_refs": ["rudra", "kavya"],
            "tool": "google_flow", "model": "omni-flash",
            "camera_beat": "Close-up on the gauntlet, then crane up and wide as the water flows out.",
            "prompt": _prompt(
                "Close-up of a brass tidal-turbine gauntlet gripping a tank valve wheel; the young man from the "
                "attached RUDRA reference image in the charcoal harness turns it, and the tanks burst open.",
                "0-3 s: close-up, the wheel turns, copper ribs glow; 3-6 s: crane up and wide as clean water floods "
                "down a chute toward the waiting families; 6-8 s: the woman from the attached KAVYA reference image, "
                "in a khaki rain jacket and navy cap, lowers her torch and whispers in Hindi: \"उसने पानी खोल दिया।\"",
                "Audio: valve groan, rushing water, a cheer rising from the crowd. Music: none.",
            ),
            "output_path": "shots/shot_07.mp4", "keep_native_audio": True,
            "dialogue_lines": [{"character": "kavya", "lang": "hi", "text": "उसने पानी खोल दिया।", "start_sec": 6.2}],
            "sfx_cues": [{"id": "valve_burst", "label": "valve burst and water rush", "at_sec": 2.6}],
        },
        {
            "id": "shot_08", "scene_id": "rain_for_all", "order": 8, "duration_sec": 8.0, "cast_refs": ["rudra", "kavya"],
            "tool": "google_flow", "model": "omni-flash",
            "camera_beat": "Locked wide on the rooftop at dawn, very slow push-in; holds for the visual tail.",
            "prompt": _prompt(
                f"Dawn on a wet rooftop as the rain thins to a drizzle and the sky turns pale gold. {RUDRA_LOOK}, sits "
                f"on the parapet; {KAVYA_LOOK}, stands beside him with her cap in her hand. Below, children fill steel "
                "pots at an open tank.",
                "0-3 s: locked wide shot; 3-6 s: very slow push-in; 6-8 s: he says softly in Indian English: "
                "\"The rain was never theirs to sell.\" and both keep watching the street.",
                "Audio: drizzle, children laughing far below, morning birds. Music: none.",
            ),
            "output_path": "shots/shot_08.mp4", "keep_native_audio": True,
            "dialogue_lines": [{"character": "rudra", "lang": "en-IN", "text": "The rain was never theirs to sell.",
                                "start_sec": 5.6}],
            "sfx_cues": [],
        },
    ]


def build_rudra_template(project_id: str = TEMPLATE_ID, fmt: str = "long") -> dict[str, Any]:
    """Return the original RUDRA starter movie manifest (long 16:9 or short 9:16 cut)."""
    shots = _shots()
    scenes = [
        {"id": "dry_monsoon", "order": 1, "title": "The Dry Monsoon", "location": "Flooded Koliwada street",
         "mood": "oppressive, rain-soaked", "summary": "The Neer Syndicate padlocks the city's drinking water."},
        {"id": "the_harness", "order": 2, "title": "The Harness", "location": "Zoya's rooftop workshop",
         "mood": "intimate, charged", "summary": "Zoya fits Veer with the storm-drinking harness."},
        {"id": "tank_heist", "order": 3, "title": "The Tank Heist", "location": "Neer Syndicate tank yard",
         "mood": "kinetic, defiant", "summary": "RUDRA opens the tanks; Inspector Kavya arrives."},
        {"id": "rain_for_all", "order": 4, "title": "Rain For All", "location": "Koliwada rooftop at dawn",
         "mood": "quiet, earned", "summary": "Water flows to the people; an alliance begins."},
    ]
    if fmt == "short":
        keep = ["shot_02", "shot_04", "shot_07", "shot_08"]
        shots = [s for s in shots if s["id"] in keep]
        for order, shot in enumerate(shots, start=1):
            shot["order"] = order
            shot["prompt"] = shot["prompt"].replace(CONTINUITY, CONTINUITY + " Vertical 9:16 framing, subject centred.")
        used = {s["scene_id"] for s in shots}
        scenes = [s for s in scenes if s["id"] in used]
        for order, scene in enumerate(scenes, start=1):
            scene["order"] = order
    return {
        "schema_version": "1.0.0",
        "kind": "movie",
        "template": TEMPLATE_ID,
        "project_id": project_id,
        "title": "RUDRA: Monsoon Vigilante" if fmt == "long" else "RUDRA: Monsoon Vigilante (Short)",
        "logline": "In a flooded 2047 Mumbai where a cartel padlocks the drinking water, a power-line technician "
        "wears a storm-drinking harness to give the rain back to the people.",
        "genre": "Indian sci-fi vigilante",
        "format": fmt,
        "aspect_ratio": "9:16" if fmt == "short" else "16:9",
        "resolution": "1080x1920" if fmt == "short" else "1920x1080",
        "fps": 24,
        "visual_tail_sec": 3.5,
        "languages": ["en-IN", "hi"],
        "seo_tags": ["original Indian superhero", "Mumbai 2047", "monsoon sci-fi", "AI short film", "Hindi English"],
        "continuity_block": CONTINUITY,
        "audio": {
            "target_lufs_long": -14.0,
            "target_lufs_short": -13.0,
            "max_true_peak_dbtp": -1.0,
            "native_audio_gain_db": 0.0,
            "music_stems": [
                {
                    "id": "rudra_theme",
                    "path": "audio/rudra_theme.wav",
                    "source": "flow_music",
                    "license": "Original score generated in Google Flow Music under the creator's own account",
                    "prompt": "Original cinematic Indian sci-fi score, about 70 seconds: tabla and dhol pulse, low "
                    "cello drones and monsoon rain textures, a rising reed-like synth lead during the heist, resolving "
                    "to one warm major chord with a 4-second decay. No vocals.",
                    "gain_db": -6.0,
                }
            ],
        },
        "cast_vault": _cast(),
        "locations": [
            {"id": "koliwada_street", "name": "Flooded Koliwada street", "description": "Knee-deep water, tarp stalls."},
            {"id": "zoya_workshop", "name": "Zoya's rooftop workshop", "description": "Salvaged turbines, amber lamps."},
            {"id": "tank_yard", "name": "Neer Syndicate tank yard", "description": "Padlocked blue tanks, floodlights."},
        ],
        "scenes": scenes,
        "shots": shots,
    }
