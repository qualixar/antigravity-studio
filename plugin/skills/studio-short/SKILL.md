---
name: studio-short
description: "Make 9:16 Shorts, Reels and faceless videos with Antigravity Studio: an avatar clip with captions and music, narrated stills with Ken Burns motion, a vertical cut from a film, and a local demo that needs no Google account. Use when the person wants a Short, Reel, TikTok, vertical video or faceless narrated video."
---

# Shorts, Reels and faceless videos

Present each result with `studio_present` and ask one question at a time, as in the `antigravity-studio` skill.

## A Short from an avatar or talking-head clip

`studio_render_short_reel` with `project_dir` and `avatar_rel` (the clip), and optionally `top_rel` (a picture or
clip for the top half), `captions_rel` (an .srt) and `music_rel`. It renders 1080x1920 at 60 fps with captions inside
the area the apps never cover, keeps the speaker's own voice at full level (never muted, replaced or stretched),
ducks the music under it, and masters to -13 LUFS. A clip without audio is refused. Hindi and other Indic scripts are
shaped correctly or the render refuses with an install hint.

## A faceless video (narrated stills with motion)

1. `studio_faceless_init` with a title and the beats (`beats_json`) or a number of beats. Only beats marked `hero`
   become generated video, within `hero_i2v_budget`.
2. Make or bring in one keyframe per beat, present them, and get approval (the `studio-cast-lock` skill applies if
   people appear).
3. `studio_voice_line` for the narration.
4. `studio_render_ken_burns` animates the approved stills (slow push or pull, pan, drift) at 24, 30 or 60 fps.
5. `studio_cut_rough`, then the final cut and the gates, as in a film.

## A vertical cut from a film

`studio_export_preset` with `preset` `shorts_9x16` (or `instagram_4x5`, `youtube_16x9`) re-frames a finished video;
`blur_pad` fills the sides instead of cropping. Loudness is not changed.

## Music

`studio_score_register` with the file, its `source` (`youtube_audio_library`, `flow_music`, `licensed_stems`,
`original`) and its licence line. A Short with commercial music will be claimed: never suggest one.

## Try it without any account

`studio_demo` (or `agstudio demo --out-dir demo-film`) makes a 20-second film from placeholder stills on this
computer, at no cost, with a receipt for every clip. Use it to show the person how the studio works before they
connect anything.

## Before upload

- In a studio project, `studio_verify_copyright` scans titles, prompts, captions and audio sources (it needs the
  project's manifest). A standalone clip has no manifest: check the music source and the words with the person.
- `studio_package_youtube` makes the thumbnail, chapters and tags from a project with an approved keyframe; its
  description is a starting point to edit with the person. For a standalone clip, write the title and description
  with the person instead.
