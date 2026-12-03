"""A blank movie to start from: one shot, no cast, no music, nothing pre-written.

Live E2E finding (3 Dec 2026): `movie init` only offered the full RUDRA sample (eight shots, four
characters, a music stem that does not exist yet), so an agent had to hand-edit the manifest to make
its own film. The blank template has the same shape with nothing invented: the shot prompt is empty,
so `agstudio lint` refuses it until a real, self-contained prompt is written.
"""

from __future__ import annotations

from typing import Any

BLANK_ID = "blank"
# Deliberately fails `agstudio lint` (no Avoid: line), so nothing is generated from a placeholder.
PLACEHOLDER = ("WRITE THIS SHOT: who is in it and what they wear, where it is, what happens second by second, "
               "the one camera move, any line in quotes, the sound, and the look.")


def build_blank_template(project_id: str = "my-film", fmt: str = "long", shots: int = 1) -> dict[str, Any]:
    """A valid movie manifest with ``shots`` empty shots in one scene and an empty cast."""
    short = fmt == "short"
    return {
        "schema_version": "1.0.0",
        "kind": "movie",
        "template": BLANK_ID,
        "project_id": project_id,
        "title": "Untitled film",
        "logline": "",
        "genre": "",
        "format": fmt,
        "aspect_ratio": "9:16" if short else "16:9",
        "resolution": "1080x1920" if short else "1920x1080",
        "fps": 24,
        "visual_tail_sec": 2.0,
        "languages": ["en"],
        "seo_tags": [],
        "continuity_block": "",
        "audio": {
            "target_lufs_long": -14.0,
            "target_lufs_short": -13.0,
            "max_true_peak_dbtp": -1.0,
            "native_audio_gain_db": 0.0,
            "music_stems": [],
        },
        "cast_vault": [],
        "locations": [],
        "scenes": [{"id": "scene_01", "order": 1, "title": "Scene 1", "location": "", "mood": "", "summary": ""}],
        "shots": [
            {"id": f"shot_{n:02d}", "scene_id": "scene_01", "order": n, "duration_sec": 8.0, "cast_refs": [],
             "tool": "google_flow", "model": "omni-flash", "output_path": f"shots/shot_{n:02d}.mp4",
             "keep_native_audio": True, "dialogue_lines": [], "sfx_cues": [],
             "camera_beat": "WRITE THE CAMERA MOVE: one motivated move with its start position.",
             "prompt": PLACEHOLDER}
            for n in range(1, max(1, int(shots)) + 1)
        ],
    }
