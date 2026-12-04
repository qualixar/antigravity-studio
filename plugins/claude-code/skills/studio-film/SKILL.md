---
name: studio-film
description: "Make a film or movie with characters in Antigravity Studio, from one idea to a verified final cut and the Shorts cut from it: project, script, scene breakdown, cast, storyboard keyframes, Flow shots and takes, voices, music, cuts, mix, packaging. Use when the person wants a short film, movie, trailer, story or episode with the same characters across shots."
---

# Making a film

Follow the conversation rules in the `antigravity-studio` skill at every step: present each artifact with
`studio_present`, ask one question, record the answer with `studio_reply`. The project starts in director mode, so
every stage waits for the person. `studio_stage_next` always says what comes next and who must act; follow it
rather than this list when they differ.

## 1. Project and story

- `studio_movie_init` with template `blank` for the person's own film (or the sample `rudra-monsoon-vigilante`);
  `format` `long` is 16:9, `short` is 9:16.
- Write the script with the person, or bring one in with `studio_script_import`; `studio_template_apply` fills beats
  from a template (`studio_templates_list`).
- `studio_scene_breakdown` with `write_template` writes the scene skeleton: each scene's action beats and camera
  coverage. Fill it in with the person and run it again until it reports no problems.

## 2. Cast, places and style

Follow the `studio-cast-lock` skill: characters (`studio_cast_create`, `studio_cast_approve`), products, locations
and the style bible. Give each character a voice with `studio_voice_map`. Nothing is generated downstream until the
person approves the cast.

## 3. Storyboard

- `studio_lint_prompts` first. It is free and catches figures nobody referenced, quoted lines in a silent shot, an
  avatar line too long for its seconds, banned terms and missing Avoid lists. Fix every error.
- Before any paid step, show `studio_budget_status` and ask; `studio_budget_set_cap` sets the limit.
- `studio_storyboard_generate` makes chained start keyframes (Lane K calls the image model; Lanes F and H write a
  hand-off for the person). For many shots with a key, `studio_storyboard_batch` / `studio_storyboard_collect` halve
  the price; a batch spends money as soon as it is submitted, so tell the person the number of keyframes and the cap
  and wait for their yes first.
- `studio_check_keyframes` judges each keyframe on face, wardrobe, product, location and style; the worst decides.
  Present each one. `studio_storyboard_approve` approves the ones the person accepts.

## 4. Shots and takes

- Lane F (Google Flow in the person's Chrome): `studio_flow_generate` fills Flow for one shot from its approved
  keyframe (Frames mode), and the person presses Generate. Then `studio_flow_download` fetches the 720p original and
  registers it as a take. `studio_flow_wave` runs several shots; it submits by itself only in `auto_submit` mode,
  which the person must choose.
- Lane K: `studio_shot_generate` (a 360p draft first, then `draft: false` for 720p, with `confirmed_paid`).
- A clip from anywhere else: `studio_take_register` runs the take checks (sampled frames, contact strip, speech
  audit) and records it.
- If a take fails, present the strip and the reason, then `studio_shot_reshoot` with a fix note. After two
  automatic reshoots it returns `needs_human`: ask the person. `studio_take_choose` records which take counts;
  `studio_extract_last_frame` bridges one shot into the next.

## 5. Sound

- Dialogue: `studio_voice_line` for each line in the character's voice. An avatar clip keeps its own voice, never
  replaced or stretched.
- Music: `studio_music_generate` fills Gemini's Create Music in the studio Chrome (the person presses Create), then
  `studio_music_download`. Or register a licensed track with `studio_score_register` and its source and licence;
  a placeholder never reaches a final cut.

## 6. Cut, check, deliver

- `studio_cut_rough`, then `studio_cut_director`, then `studio_cut_final` (it runs the gates first). Or
  `studio_movie_mix` for the full stitch with dialogue, effects and ducked music.
- `studio_verify_all` must pass; quote any FAIL and fix it. `studio_verify_copyright` before any upload.
- `studio_review_page` writes `review/index.html` for the person to watch everything in one place.
- Delivery: `studio_package_youtube` (thumbnail, chapters, tags), `studio_export_preset` with `shorts_9x16` for the
  Short cut from the film (or follow `studio-short`), and `studio_export_desktop` for the verified package.

`studio_continue` can run the next paid Lane K steps that need no person, one at a time; it stops at the daily
quota or when a person must decide. `studio_progress` says what is running.
