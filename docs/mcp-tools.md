# MCP tools and CLI reference

The server exposes 23 tools over stdio (`agstudio mcp`). Every tool returns a JSON object; failures carry
`ok: false` (or `passed: false` for gates) and a human-readable `error` or `issues` list. Parameters below are
generated from the server's own schemas. `project_dir` accepts `~`.

| Tool | Parameters (default) | What it does |
|---|---|---|
| `studio_doctor` | none | Check ffmpeg, ffprobe, HyperFrames, live Chrome CDP, Recordly.app, and MCP configs. |
| `studio_init` | `project_dir`, `project_id` = `"kairo-made-to-stay"`, `execution_mode` = `"director"`, `force` = `False` | Scaffold a new studio project directory with a schema-validated studio.manifest.json. |
| `studio_validate` | `project_dir` | Run Gate 1: validate studio.manifest.json against Draft 2020-12 schema, unique paths, and runtime budget. |
| `studio_status` | `project_dir` | Return SHA-256 verified artifact status, per-shot drift checks, and next deterministic step. |
| `studio_next_step` | `project_dir` | Deterministically return the exact next incomplete or unverified production stage. |
| `studio_record_receipt` | `project_dir`, `artifact_id`, `stage`, `tool`, `model`, `rel_file_path`, `prompt_text` = `""`, `duration_sec` = `None`, `notes` = `""` | SHA-256 hash a generated artifact, archive an immutable receipt, and advance resumable state. |
| `studio_record_failure` | `project_dir`, `artifact_id`, `reason` | Record a rejected generation attempt against the bounded retry cap (same as `agstudio record-failure`). |
| `studio_ingest_downloads` | `project_dir`, `source_path`, `artifact_id`, `stage`, `tool`, `model`, `dest_rel_path`, `prompt_text` = `""`, `notes` = `""` | Atomically ingest a file downloaded from Flow, Pomelli, Flow Music, or Genie into its canonical slot. |
| `studio_check_cast_drift` | `project_dir`, `shot_id` = `None` | Run Gate 2: verify SHA-256 cast refs, extract all 3 keyframes, check stability, and persist verdict. |
| `studio_render_hyperframes` | `project_dir`, `mode` = `"endcard"`, `output_rel` = `None`, `prefer_hyperframes` = `True` | Render deterministic commercial shots (mode: 'endcard' for shot_08 or 'brand_reveal' for shot_07). |
| `studio_master_av` | `project_dir`, `output_rel` = `"exports/master.mp4"`, `allow_no_score` = `False` | Deterministically normalize all shots, mix verified score, and master to -14.0 LUFS. |
| `studio_verify_all` | `project_dir`, `master_rel` = `"exports/master.mp4"` | Run all 6 fail-closed reliability gates and bind exports/gates.json to live SHA-256 fingerprint. |
| `studio_review_step` | `project_dir`, `artifact_id`, `approved`, `feedback` = `""`, `expected_sha256` = `None` | Record SHA-256-bound user approval or creative direction feedback for a produced artifact. |
| `studio_set_mode` | `project_dir`, `execution_mode` | Switch a project seamlessly between 'director' (interactive review) and 'autopilot' (end-to-end) mode. |
| `studio_record_control` | `action` = `"status"` | Control macOS Recordly.app cleanly (action: status | open | toggle). |
| `studio_verify_copyright` | `project_dir` | Gate 7: fail-closed scan of manifests, prompts, titles, dialogue and audio receipts for franchise IP (Batman, Marvel, Spider-Man, Disney, Star Wars, ...) and unlicensed music. Not legal clearance. |
| `studio_watch_downloads` | `project_dir`, `downloads_dir` = `None`, `since_hours` = `24.0`, `dry_run` = `False` | Copy new Flow .mp4, Flow Music audio, Genie clips and Stitch exports from ~/Downloads into assets/, ffprobe-verified with SHA-256 receipts. Never moves or deletes the user's files. Idempotent. |
| `studio_export_desktop` | `project_dir`, `master_rel` = `None`, `thumbnail_rel` = `None`, `dest_root` = `None`, `overwrite` = `False`, `allow_unverified` = `False` | Package a VERIFIED master (gates.json or fresh receipt + Gate 7) with thumbnail, .srt captions, SEO.md and PACKAGE.json into ~/Desktop/<project_id>-Launch-Package/. Refuses unverified masters. |
| `studio_render_short_reel` | `project_dir`, `avatar_rel`, `top_rel` = `None`, `captions_rel` = `None`, `music_rel` = `None`, `output_rel` = `"exports/reel_9x16.mp4"`, `tail_sec` = `3.5`, `target_lufs` = `-13.0` | Render a 1080x1920 60 fps Short/Reel: avatar bottom (native voice kept, never stretched), motion graphics top, UI-safe burned-in captions (Hindi shaped), ducked music, two-pass -13 LUFS. |
| `studio_movie_init` | `project_dir`, `project_id` = `None`, `template` = `"rudra-monsoon-vigilante"`, `format` = `"long"`, `force` = `False` | Scaffold a multi-character movie (Cast Vault of 2-6 locked characters, scenes, up to 30 shots, en-IN + Hindi dialogue) from the original Rudra template, plus a copy-paste PROMPTS.md. |
| `studio_movie_status` | `project_dir` | Report Cast Vault refs, SHA-256-verified shots, missing music stems, and the next concrete action. |
| `studio_movie_cast_check` | `project_dir` | Gate 2 for movies: per-character drift contact strips and palette coherence across every shot. |
| `studio_movie_mix` | `project_dir`, `format` = `None`, `output_rel` = `"exports/movie_master.mp4"` | Stitch verified shots + character dialogue + SFX + sidechain-ducked Flow Music stems + visual tail; master to -14 LUFS (long) / -13 LUFS (short); writes per-language .srt captions. |

## CLI commands

Every command accepts `--json` for machine-readable output; without it, a short human summary is printed. Exit
code is 0 on success and 1 on any failure.

| Command | Purpose |
|---|---|
| `agstudio mcp` | Run the MCP server over stdio |
| `agstudio doctor` | Readiness: FFmpeg (bundled or system), caption shaping, Chrome CDP, plugin, Gemini app |
| `agstudio init <dir> [--mode director\|autopilot] [--project-id id] [--force]` | New brand-film project |
| `agstudio validate`, `status`, `next <dir>` | Gate 1, verified progress, next step |
| `agstudio receipt <dir> --id --stage --tool --model --file` | Record a receipt for a file already in the project |
| `agstudio ingest <dir> --source --id --stage --tool --model --dest` | Atomically copy a file into its slot with a receipt |
| `agstudio review <dir> --artifact id (--approve \| --feedback "...")` | Director Mode decision, bound to the file's SHA-256 |
| `agstudio mode <dir> director\|autopilot` | Switch execution mode |
| `agstudio record-failure <dir> --id --reason` | Count a rejected attempt against the retry cap |
| `agstudio drift <dir> [--shot id]` | Gate 2 for brand films |
| `agstudio render-endcard`, `render-brand-reveal <dir>` | Deterministic HyperFrames renders |
| `agstudio master <dir> [--allow-no-score]` | Normalise, mix and master to -14 LUFS |
| `agstudio verify <dir>` | All 7 gates |
| `agstudio verify-copyright <dir>` | Gate 7 only |
| `agstudio watch-downloads <dir> [--downloads-dir] [--since-hours 24] [--dry-run]` | Downloads intake |
| `agstudio render-reel <dir> --avatar ... [--top] [--captions] [--music] [--tail 3.5] [--lufs -13]` | 9:16 reel |
| `agstudio export-desktop <dir> [--master] [--thumbnail] [--dest-root] [--overwrite] [--allow-unverified]` | Launch package |
| `agstudio movie init\|validate\|status\|cast-check\|mix <dir>` | Movie engine |
| `agstudio install-plugin [--target antigravity\|gemini-app\|claude-code\|all] [--launcher auto\|installed\|uvx\|npx] [--dry-run]` | Host setup |
| `agstudio install-skills brief2mp4 brief2motion [--target antigravity\|claude-code\|gemini-app] [--dest-dir]` | Companion skills |
| `agstudio record status\|open\|toggle` | macOS Recordly control |

`antigravity-studio` is an alias of `agstudio`, so `uvx antigravity-studio <command>` works without installing.
