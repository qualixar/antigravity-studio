# Movie engine

![Movie pipeline](diagrams/movie-pipeline.png)

## Commands

| Step | MCP tool | CLI |
|---|---|---|
| Create a project | `studio_movie_init` | `agstudio movie init <dir> [--format long\|short] [--project-id id]` |
| Check the manifest | (CLI only) | `agstudio movie validate <dir>` |
| See progress and the next action | `studio_movie_status` | `agstudio movie status <dir>` |
| Pick up downloads | `studio_watch_downloads` | `agstudio watch-downloads <dir>` |
| Bind a file to a shot | `studio_ingest_downloads` | `agstudio ingest <dir> --source <file> --id shot_01 --stage shot --tool google_flow --model <m> --dest shots/shot_01.mp4` |
| Character continuity gate | `studio_movie_cast_check` | `agstudio movie cast-check <dir>` |
| Final mix | `studio_movie_mix` | `agstudio movie mix <dir> [--format long\|short]` |
| Originality and package | `studio_verify_copyright`, `studio_export_desktop` | `agstudio verify-copyright <dir>`, `agstudio export-desktop <dir>` |

## The Rudra template

`rudra-monsoon-vigilante` is an original Indian sci-fi story: a flooded Mumbai in 2047 where a water cartel padlocks
the drinking water, and a power-line technician wears a storm-drinking harness to give the rain back.

| Character | Role | Locked look |
|---|---|---|
| Veer Kadam / RUDRA | hero | charcoal rain-shell harness with three copper coil ribs, storm-grey poncho, brass gauntlet on the right forearm only, mouth always visible |
| Inspector Kavya Rao | ally | khaki flood-unit jacket with reflective bands, navy cap, side braid, silver watch |
| Dr. Zoya Qureshi | mentor | olive cardigan, reading glasses on a cord, grey-streaked bun, brass tool belt |
| Bhairav Sahukar | villain | cream silk bandhgala with gold raindrop embroidery, rimless gold glasses, black umbrella |

The long cut has 4 scenes and 8 shots (about 64 s plus a 3.5 s tail, 16:9). The short cut keeps 4 shots in 9:16.
Every shot prompt is self-contained (continuity block, timed beats, the spoken line in quotes, ambience, an Avoid
list with no on-screen text), and `PROMPTS.md` lists them with the character posters to generate first.

## `movie.manifest.json` reference

Top level (all required unless marked optional):

| Field | Type | Notes |
|---|---|---|
| `schema_version` | `"1.0.0"` | |
| `kind` | `"movie"` | |
| `project_id` | id | lowercase letters, digits, `_` and `-` |
| `title`, `logline` (optional), `genre` (optional) | string | `title` ≤ 100 characters |
| `format` | `long` \| `short` | `short` must be 9:16 and at most 180 s including the tail |
| `aspect_ratio`, `resolution`, `fps` | `16:9`\|`9:16`, `WxH`, 24/25/30/60 | resolution orientation must match the aspect ratio |
| `visual_tail_sec` | 2 to 10 | the last frame holds while the music resolves |
| `languages` | list | `en-IN`, `hi`, `en`, `ta`, `te`, `bn`, `mr` |
| `audio` | object | `target_lufs_long`, `target_lufs_short`, `max_true_peak_dbtp`, `native_audio_gain_db` (optional), `impacts[]` (optional), `music_stems[]` |
| `cast_vault` | 2 to 6 characters | `id`, `name`, `role`, `description`, `reference_images[]` (1 to 4), `wardrobe_invariants[]`, `voice_profiles{lang: {voice, style}}`, `poster_prompt` (optional) |
| `scenes` | 1 to 12 | `id`, `order`, `title`, optional `location`, `mood`, `summary` |
| `shots` | 1 to 30 | see below |

Each shot: `id`, `scene_id`, `order`, `duration_sec`, `cast_refs[]`, `tool` (`google_flow`, `project_genie`,
`hyperframes`, `stock_original`, `other`), `prompt`, `camera_beat`, `output_path`, `keep_native_audio` (default
true), `dialogue_lines[]` and `sfx_cues[]`.

- A **dialogue line** has `character`, `lang`, `text`, `start_sec`, optional `end_sec`, `audio_path` and `gain_db`.
  Lines without `audio_path` are spoken in the shot's own lip-synced audio; lines with one are placed on the
  timeline at shot start plus `start_sec`. Every line becomes a caption in `captions/movie.<lang>.srt`.
- An **SFX cue** has `id`, `label`, `at_sec`, optional `path` and `gain_db`. Cues without a path are listed as
  unassigned so you know what to source.
- A **music stem** has `id`, `path`, `source`, `license`, optional `prompt` and `gain_db`. `source` must be a
  licensed origin for Gate 7.

Validation also checks that scenes play in order, every speaker exists and has a voice profile in that language,
lines and cues fall inside their shot, and no two files share a path.

## How the mix works

1. Every shot is checked against its SHA-256 receipt, conformed to the manifest's resolution and fps, and trimmed
   to its planned duration. Native audio is kept unless `keep_native_audio` is false.
2. Shots are concatenated; the last frame is held for `visual_tail_sec`.
3. The dialogue bus (native audio plus placed lines) keys a sidechain compressor on the music bus, so music dips
   under speech; music fades out over the final 3 s. SFX sit on their own bus.
4. The premix stays 32-bit float, then a two-pass EBU R128 normalisation brings it to -14 LUFS (long) or -13 LUFS
   (short) with a -1 dBTP ceiling.
5. The result is verified (duration, resolution, loudness, audible dialogue) before a derived receipt is written.

## Music from Gemini, and music that gets out of the way of impacts

**Create Music in the studio Chrome.** `agstudio music generate --project-dir <dir> --prompt "<genre, mood, tempo, language, lyrics>"`
opens gemini.google.com in the studio Chrome, starts Create Music (Lyria 3 Pro), and fills the prompt; `--instrumental`
(the default) adds a no-vocals line and `--length-sec` asks for a length. It leaves Create for you to press. With
`--auto-submit` (only when Lane F is in `auto_submit` mode) it presses Create once. `agstudio music download`
waits for the new track, takes the file Chrome saves into `audio/music/<score-id>`, and registers it through
`score register` as source `gemini_lyria` with the licence text "Generated with Google Gemini (Lyria) on the
person's account; check Google's terms for your use", plus its SHA-256. Gate 7 treats `gemini_lyria` as a licensed
origin. The page controls are in `browser/gemini_music_selectors.json`, which is marked `verified_live: false`
until someone captures them on the live page: a control the studio cannot find stops the run with `ui_changed`
before anything is clicked. The studio never signs in, never types a password and never works round a login or captcha.

**Impact-aware ducking.** A full-energy song under fight foley muddies splashes, slams and thunder. The final mix
now builds impact windows from two sources and ducks the music through them. The optional manifest list
`audio.impacts` is `[{"t": seconds, "strength": "hit" | "boom"}]` in film time (`strength` defaults to `hit`).
The mix also detects transients on the foley bed (the shots' native audio plus placed SFX cues): a 50 ms RMS
envelope, and an onset wherever the level rises by 9 dB or more over the previous 200 ms and is above -38 dB.
Onsets inside a spoken line are not impacts and are skipped. In each window the music drops 5.5 dB (`hit`, held
0.30 s) or 7.5 dB (`boom`, held 0.80 s) with a 25 ms attack and a 180 ms release, and is high-passed at 95 Hz
while the window is open so 30 to 90 Hz sub-booms cut through. It is one `volume` expression on the music bus, a
fixed function of the windows, so the same windows always give the same result. Dialogue and native voice are
never ducked or time-stretched, and the loudness target and true-peak ceiling are unchanged. The mix result lists
the windows in `metrics.impact_windows` (start, end, strength, depth and whether each came from the manifest or
from detection). `agstudio movie mix --no-duck-impacts` (MCP `duck_impacts: false`) leaves the music bus exactly
as it was before this feature.
