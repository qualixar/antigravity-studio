# Getting started

This walks you from nothing to a verified deliverable. Every step works from your agent's chat (the MCP tool name
is shown) or from a terminal (the `agstudio` command).

## 1. Install (one minute)

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if you don't have it, then connect the
studio to your app. FFmpeg is bundled; nothing else is needed.

```bash
uvx antigravity-studio install-plugin --target antigravity   # or gemini-app, claude-code, all
```

Restart the app and ask your agent: **"Run studio_doctor."** You should see `ok: true`. Details per app are in
[Installation by host](installation.md).

## 2. Pick what to make

### A Short from an avatar clip (fastest)

1. Put your avatar clip (with its own voice) in a folder, for example `~/Shorts/launch/avatar.mp4`.
2. Optional: a top-half motion graphic (`motion.mp4` or a still image), captions (`captions.srt`) and licensed
   music (`theme.wav`).
3. Ask: *"Render a Short in ~/Shorts/launch from avatar.mp4 with motion.mp4 on top and captions.srt."*
   Or run:
   ```bash
   agstudio render-reel ~/Shorts/launch --avatar avatar.mp4 --top motion.mp4 --captions captions.srt
   ```
4. Result: `exports/reel_9x16.mp4` at 1080×1920 and 60 fps, -13 LUFS, with a SHA-256 receipt.

### A multi-character movie

1. *"Start a new movie from the Rudra template in ~/Movies/rudra"* (`studio_movie_init`).
2. Open `~/Movies/rudra/PROMPTS.md`. Generate each character poster in Google Flow, save them to the listed
   `cast/` paths, then generate each shot with those posters attached as Ingredients.
3. After each download: *"Pick up my downloads"* (`studio_watch_downloads`), then
   *"Ingest the newest Flow clip as shot_01"* (`studio_ingest_downloads`).
4. *"Run the cast check"* (`studio_movie_cast_check`) and look at the drift strips in `verification/cast_vault/`.
5. Add the Flow Music score as `audio/rudra_theme.wav`, then *"Mix the movie"* (`studio_movie_mix`).

`studio_movie_status` always tells you the next concrete step.

### A 60-second brand film

1. *"Start a brand film for <brand> in ~/Films/brand in Director Mode"* (`studio_init`).
2. Keep asking *"What's next?"* (`studio_next_step`). The studio tells you which tool to use, which prompt to
   paste and where the file goes, and pauses for your approval after each artifact.
3. *"Master and verify"* (`studio_master_av`, then `studio_verify_all`).

## 3. Check originality and package

```bash
agstudio verify-copyright ~/Movies/rudra
agstudio export-desktop ~/Movies/rudra
```

The package lands in `~/Desktop/<project>-Launch-Package/` with the master, thumbnail, captions, an `SEO.md`
upload sheet and `PACKAGE.json` (SHA-256 of every file). The exporter refuses anything that failed verification.
