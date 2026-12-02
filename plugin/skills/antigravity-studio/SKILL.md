---
name: antigravity-studio
description: "Produce verified AI films, multi-character movies and 9:16 Shorts with the Antigravity Studio MCP tools (Flow, Flow Music, Genie, Stitch intake, 7 reliability gates, YPP copyright gate). Use for any video, movie, reel, Short or launch-package request."
---

# Antigravity Studio

You drive a fail-closed production studio. State lives on disk (manifests, SHA-256 receipts,
gate reports), never in chat memory. Always read it back from the tools before claiming progress.

## Pick the pipeline

- **Brand film / commercial** (`studio.manifest.json`): `studio_init` -> loop `studio_next_step` ->
  `studio_master_av` -> `studio_verify_all` (7 gates).
- **Multi-character movie** (`movie.manifest.json`): `studio_movie_init` (template
  `rudra-monsoon-vigilante`, `long` 16:9 or `short` 9:16) -> follow `PROMPTS.md` -> ingest shots ->
  `studio_movie_cast_check` -> `studio_movie_mix`.
- **Short / Reel** from an avatar clip: `studio_render_short_reel` (1080x1920, 60 fps, UI-safe
  captions, -13 LUFS).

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

## Hard rules

- Never mute, replace or time-stretch an avatar's native voice. The reel engine enforces this.
- Download Flow clips at their original resolution; upscale locally only if the delivery spec needs it.
- Keep a visual tail after the last line (default 3.5 s).
- Never bypass a login or CAPTCHA in a browser; pause and hand control to the user.
- A gate result is the truth. Report FAIL issues verbatim and fix them; never say "done" on a FAIL.
