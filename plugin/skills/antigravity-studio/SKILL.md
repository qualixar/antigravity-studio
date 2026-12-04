---
name: antigravity-studio
description: "Produce verified AI films, multi-character movies, faceless videos and 9:16 Shorts with the Antigravity Studio MCP tools (Cast Lock for the same faces, clothes and places in every shot, Google Flow and API-key lanes, takes and reshoots, cuts, 7 reliability gates, YPP copyright gate). Use for any video, movie, reel, Short or launch-package request."
---

# Antigravity Studio

You drive a fail-closed production studio. State lives on disk (manifests, SHA-256 receipts,
gate reports), never in chat memory. Always read it back from the tools before claiming progress.

## Conversation mode (always on, 0.3.2)

Make every film WITH the person, as a conversation; nothing is generated or changed silently.

- After anything you write or change (brief, script, scene breakdown, prompt, cast plate, keyframe, clip,
  voice, music, cut, thumbnail, blog, settings), call `studio_present` with the stage, a short plain
  description of what it is and what changed, the project files, and one question. Paste its
  `chat_markdown` into the chat as-is, so the picture, the script excerpt or the clip link shows right there.
  The same entry is saved in `review/CONVERSATION.md` and on the review page.
- Ask one question at a time and wait. Record the answer with `studio_reply` (their words, plus
  `approve`, `change` or `reject`), act on exactly that, and present the result again.
- Show revisions as changes (what was there, what is there now) and keep the old version.
- Say the cost before any paid step. Never approve on the person's behalf.
- At the start of a session call `studio_conversation`; if `waiting_for_person` is true, ask the open
  question again first. New projects carry `AGENTS.md`, `CLAUDE.md` and `GEMINI.md` with these rules
  (`studio_agent_guide` adds them to older projects).

## Pick the pipeline

- **Brand film / commercial** (`studio.manifest.json`): `studio_init` -> loop `studio_next_step` ->
  `studio_master_av` -> `studio_verify_all` (7 gates).
- **Multi-character movie** (`movie.manifest.json`): `studio_movie_init` (template
  `rudra-monsoon-vigilante`, `long` 16:9 or `short` 9:16) -> follow `PROMPTS.md` -> ingest shots ->
  `studio_movie_cast_check` -> `studio_movie_mix`.
- **Short / Reel** from an avatar clip: `studio_render_short_reel` (1080x1920, 60 fps, UI-safe
  captions, -13 LUFS).
- **Cast Lock film** (0.3, `movie.manifest.json` or `faceless.manifest.json`, schema 2.0.0): the same
  faces, clothes, products and places in every shot. See "Cast Lock workflow" below.
- **Faceless video** (narrated stills with motion): `studio_faceless_init`, approve keyframes,
  `studio_render_ken_burns`, then the cuts. Only the beats marked `hero` become video.

## Every session

1. `studio_doctor` first. If ffmpeg is missing, stop and give the user the install hint it returns.
   If no `studio_*` tools are available and you are running in the Gemini app on a Mac, you are most
   likely in Chat mode, which is cloud-only. Tell the user to switch the Chat | Task switch under the
   message box to Task (or press ⌘.), attach their project folder with the Folders chip, and ask again.
2. After the user downloads from Flow, Flow Music, Genie or Stitch, call `studio_watch_downloads`
   (copies, never moves; verifies with ffprobe; writes receipts), then bind files to shots with
   `studio_ingest_downloads`.
3. Before any upload, run `studio_verify_copyright` (Gate 7). Never suggest franchise names
   (Batman, Marvel, Spider-Man, Disney, Star Wars ...) or commercial songs. Rename, don't waive.
4. Finish with `studio_export_desktop`. It refuses unverified masters; pass `allow_unverified`
   only when the user explicitly asks and understands the risk.

## Cast Lock workflow (0.3)

Ask `studio_stage_next` what to do next and which stages wait for a person; it answers in plain language and
is the loop to follow. `studio_stage_mode` sets how much the person approves (`director` everything,
`producer` cast, storyboard and final cut, `auto` nothing). Never approve a stage on the person's behalf.

1. **Start.** `studio_setup` once per computer (`yes` accepts the defaults), then `studio_lanes_status` to see
   which lane runs each stage. Lanes: **F** Google Flow in the person's own Chrome (their Flow credits),
   **K** their Google AI Studio API key (free for text, judging and speech; images and video are paid),
   **H** hand-off (the studio writes the prompt and file name, the person runs it anywhere). Connect a key with
   `studio_connect_google`; set the order with `studio_lanes_configure`. A step never moves to a paid lane
   without `confirmed_paid`, and every project has a spending limit (`studio_budget_status`,
   `studio_budget_set_cap`).
2. **Project.** `studio_movie_init` with template `blank` for a film of the person's own, or
   `studio_faceless_init`. `studio_script_import` and `studio_template_apply` fill in beats.
3. **Cast.** `studio_cast_create` (identity block plus three single-angle plates), then `studio_cast_approve`
   after a face check or a human look. `studio_product_create`, `studio_location_create` and
   `studio_bible_create` do the same for products, places and the style, approved with `studio_asset_approve`.
   Ids are lowercase letters, digits, `-` and `_`. `studio_library_save` and `studio_library_use` reuse an
   approved character in another project. `studio_voice_map` and `studio_voice_line` give each character a voice.
4. **Storyboard.** `studio_lint_prompts` first (free; it catches banned terms, missing Avoid lists and too many
   references). `studio_storyboard_generate` makes chained start keyframes, `studio_check_keyframes` judges each
   on five questions (face, wardrobe, product, location, style; the worst one decides), and
   `studio_storyboard_approve` approves the ones that passed. A human override needs shot ids and a note.
5. **Shots.** `studio_shot_generate` animates one shot from its approved keyframe (draft first), and each
   attempt is a take. `studio_take_register` checks a clip that came back from Flow or a download.
   `studio_shot_reshoot` makes another take with a fix note (after two automatic reshoots it returns
   `needs_human`). `studio_take_choose` picks the take that counts; `studio_extract_last_frame` bridges to the
   next shot. Lane F: `studio_flow_generate` then `studio_flow_download`. Lane H: follow the files in `handoff/`.
6. **Cuts and delivery.** `studio_cut_rough`, `studio_cut_director`, then `studio_cut_final` (runs the gates
   first). For movie and faceless projects `studio_verify_all` does not pass until a final cut exists.
   `studio_review_page` writes `review/index.html` for the person, `studio_package_youtube` makes the
   thumbnail, chapters and tags, `studio_export_preset` re-frames for YouTube, Shorts or Instagram, and
   `studio_export_desktop` packages a verified master.
7. **Overnight.** `studio_continue` runs the next paid Lane K steps that need no person, one at a time, and
   stops on the daily quota (`quota_wait`) or when a person must decide (`needs_human`). `studio_progress` says
   what is running and when it last reported.

Every result has `ok`. On `ok: false`, read `error_class`, `message` and `action`: `FIX_INPUT` means correct the
input, `QUOTA` means wait or raise the limit, `AUTH` means the key or sign-in needs the person. Quote the
`action` text to the person instead of retrying blindly. The full tool list by area is in `docs/mcp-tools.md`.

## Hard rules

- Never mute, replace or time-stretch an avatar's native voice. The reel engine enforces this.
- Download Flow clips at their original resolution; upscale locally only if the delivery spec needs it.
- Keep a visual tail after the last line (default 3.5 s).
- Never bypass a login or CAPTCHA in a browser; pause and hand control to the user.
- A gate result is the truth. Report FAIL issues verbatim and fix them; never say "done" on a FAIL.
