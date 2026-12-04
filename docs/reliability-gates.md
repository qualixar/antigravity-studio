# The 7 reliability gates

![The 7 fail-closed reliability gates](diagrams/reliability-gates.png)

Run them all with `studio_verify_all` / `agstudio verify <project>`. The result is written to
`exports/gates.json` (schema 1.1.0) with an evidence sheet at `exports/gates-sheet.jpg`. `overall_pass` is true
only when every gate passes, and the report is bound to a SHA-256 fingerprint of all inputs.

| Gate | What is measured | Fails when |
|---|---|---|
| **1 · Contract** | The manifest against its JSON Schema; unique, project-contained paths; the sum of shot durations | Any schema error, a duplicated or unsafe path, duration outside target ± tolerance, a missing final end card |
| **2 · Cast drift** | Each shot's receipt and every cast reference's receipt; three keyframes per shot; luma variance; histogram continuity; palette coherence against each reference | A missing or stale receipt; a frame with luma standard deviation below 4 (flat or blank); keyframe histogram similarity below 0.35; palette coherence below 0.45 on a generated shot; the retry cap exceeded |
| **3 · Seams & flicker** | `blackdetect` and `freezedetect` on the master; frames either side of every shot boundary; HyperFrames compositions | Any black interval over 0.5 s; a freeze before the end card; a blank seam frame; a hide scheduled before an entrance animation finishes (the flicker race) |
| **4 · Loudness** | EBU R128 integrated loudness and true peak of the master | Outside the manifest target ± tolerance (default -14 LUFS ± 1); true peak above the ceiling (default -1 dBTP); no measurement |
| **5 · Duration & tail** | Master duration, resolution, fps, both streams present; per-shot durations; real frames inside the visual tail | Any mismatch; a shot shorter than planned; a black frame in the tail; a stale master receipt |
| **6 · Evidence sheet** | A labelled frame of every shot in one sheet, hashed into the report | Any shot missing from the sheet |
| **7 · Copyright & originality** | Every string in the manifests, files in `seo/` and `prompts/`, and every audio receipt and music stem | A franchise term in any title, prompt, name or line; an audio source not on the licensed list; rip markers such as "Official Audio", "yt-dlp" or label names |

## Gate 2 for movies

`studio_movie_cast_check` runs the same checks per character instead of per shot: for each Cast Vault member it
builds a strip of the reference image(s) next to the middle frame of every shot that character appears in, and
writes `verification/cast_vault/<character>_strip.jpg` plus `report.json`. Palette coherence measures colour and
lighting continuity, not identity. Open the strips to judge faces by eye; the gate makes sure you have the
evidence and that nothing is flat, blank or unverified.

## Gate 7 in detail

- **Franchise terms** are matched case-insensitively with word boundaries, after Unicode normalisation and removal
  of zero-width characters, so "Spider-Man", "spiderman" and "Star Wars" with a hidden zero-width space inside it are caught while "marvelous" is not.
  The list covers DC, Marvel, Disney, Lucasfilm, Pixar, Harry Potter, Pokémon and well-known Indian superhero IP.
- **Licensed audio sources** are: `flow_music`, `lyria`, `gemini_lyria`, `google_flow`, `google_flow_native`, `project_genie`,
  `gemini_tts`, `user_original`, `self_recorded`, `youtube_audio_library`, `licensed_stock`, `elevenlabs`,
  `antigravity-studio-ffmpeg` (and `synthetic_test` for tests). Any other value fails.
- **Waivers** live in `originality.waivers.json` and need a written reason of at least 20 characters:

  ```json
  { "waivers": [ { "term": "joker", "reason": "A playing card in a poker scene, not the DC character." } ] }
  ```

  Waived hits are listed in the report, so a reviewer can see every exception.
- Gate 7 is a mechanical pre-flight check. It is not legal advice and it is not YouTube Content ID.

## Fixing a FAIL

Every issue string names the file, field or shot. Fix the cause (regenerate, re-ingest, rename, adjust the
manifest), record a fresh receipt, and run the gate again. The studio never lets you mark a failed gate as passed.
