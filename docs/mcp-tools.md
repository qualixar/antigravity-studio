# MCP tools and CLI reference

The server exposes every studio tool over stdio (`agstudio mcp`; `agstudio mcp --list-profiles` prints the count): the hand-written core tools in the first table, and the production tools added from 0.3 in the tables grouped by area after it. [Tool profiles](#tool-profiles) let a host list fewer of them. Every tool returns a JSON object; failures carry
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

## Tool profiles

Every tool schema a host loads costs context before the agent does any work. A profile lists a slice of the tools;
the rest stay reachable, so choosing a small profile never takes a capability away.

| Profile | Listed tools | For |
|---|---|---|
| `all` (default) | 90 | Every tool listed, exactly as before 0.3.3. |
| `film` | 90 | Movies and the Shorts cut from them. A film uses nearly every tool, so `film` lists them all. |
| `short` | 48 | Shorts, Reels and faceless videos, with Flow and Downloads intake. |
| `brand` | 32 | Brand films in Director Mode: review steps, end card, master, copyright pre-flight, Desktop package. |
| `core` | 21 | The smallest list: doctor, status, next step, receipts, the gates, conversation mode and setup. |

The counts include the three catalog tools that every trimmed profile adds. `agstudio mcp --list-profiles --json`
prints the counts for the installed version, and `agstudio doctor` reports them too.

**The catalog.** A trimmed server also lists `studio_tools_find` (search every tool by what it does),
`studio_tool_schema` (one tool's exact arguments) and `studio_tool_call` (run any tool by name). `studio_tool_call`
runs the tool through the full server, so its arguments are checked against the same schema and it runs the same
function with the same approvals, gates and receipts as a listed tool. The server's instructions tell the agent
this, so with `core` an agent can still make a whole film: it simply looks a tool up before its first use.

**Choosing.**

```bash
agstudio mcp --profile core              # one profile
agstudio mcp --profile short,brand       # a union; core is always included
AGSTUDIO_MCP_PROFILE=brand agstudio mcp  # the environment variable; --profile wins over it
agstudio install-plugin --target all --profile core   # write the choice into every host's launcher
```

`all` (or `film`) anywhere in a selection means every tool. An unknown name stops the server before it starts,
with a plain message on stderr listing the valid names; stdout carries nothing but JSON-RPC.

**What profiles do not change.** The CLI always has every command (`agstudio <command> --json`). How much a person
approves is not a profile: a project starts in Director mode (`studio_init` defaults to `execution_mode` =
`director`) and Flow in assisted mode (you press Generate), whatever tools are listed.

## Production tools (0.3)

These tools run the Cast Lock pipeline, access lanes, Faceless mode and the cut stages. Each one is also an `agstudio` command with `--project-dir` and `--flags`; the full option list is in [cli.md](cli.md). The `studio_stage_next` tool tells an agent what to do next and which stages wait for a person. Tools that spend money on your Google key refuse to run past the project's spending limit, and a step that would fall over to a paid lane waits for `confirmed_paid`.

### Setup, access and lanes

| Tool | CLI | What it does |
|---|---|---|
| `studio_setup` | `agstudio setup` | First-run setup: install the plugin for your hosts, fetch the small helpers, save lane order, run the doctor. |
| `studio_connect_google` | `agstudio connect google` | Connect a Google AI Studio API key (checked with one model-list call before it is stored). |
| `studio_lanes_configure` | `agstudio lanes configure` | Set the lane order (F K V H), Flow mode (assisted or auto_submit) and whether you have Flow. |
| `studio_lanes_status` | `agstudio lanes status` | Show which access lanes work and which lane would run each stage, with reasons and costs. |
| `studio_models_list` | `agstudio models list` | List the Gemini models your key can use (cached for a day; --refresh fetches again). |
| `studio_runtimes_status` | `agstudio runtimes status` | Show which managed runtimes (Node, browser helper, face models) are installed. Never downloads. |
| `studio_runtimes_install` | `agstudio runtimes install` | Download and verify managed runtimes from the approved list: node, agent-browser, sface, yunet. |
| `studio_browser_setup` | `agstudio browser setup` | Open the studio's own Chrome window (dedicated profile, loopback debugging port) for you to sign in to Google once. |
| `studio_browser_selftest` | `agstudio browser selftest` | Check that every Flow control the studio relies on still exists on the live page; says so plainly if not captured yet. |
| `studio_budget_status` | `agstudio budget status` | Show a project's spending limit, what has been spent, and the last few paid steps. |
| `studio_budget_set_cap` | `agstudio budget set-cap` | Set a project's spending limit in US dollars (paid steps that would pass it are refused). |
| `studio_upgrade` | `agstudio upgrade` | Upgrade Antigravity Studio to the newest release (keeps keys, projects and settings). |
| `studio_uninstall` | `agstudio uninstall` | Uninstall the studio. Without confirm it only shows the plan; purge_data also deletes the data folder. |
| `studio_demo` | `agstudio demo` | Make a finished demo film on this computer in under a minute: no key, no network, no cost. |

### Project start and scripts

| Tool | CLI | What it does |
|---|---|---|
| `studio_faceless_init` | `agstudio faceless init` | Start a faceless video: write faceless.manifest.json with narrated beats, motion presets and hero flags. |
| `studio_templates_list` | `agstudio templates list` | List the starter templates: short_film, youtube_short, ad, explainer, music_video. |
| `studio_template_apply` | `agstudio template apply` | Write a starter beats.json and template.json (shot skeleton with durations) into the project. |
| `studio_script_import` | `agstudio script import` | Import a .txt, .md, .fdx or .docx script into beats.json and list the character names found. |

### Cast Lock: characters, products, places, style

| Tool | CLI | What it does |
|---|---|---|
| `studio_cast_create` | `agstudio cast create` | Create or update a character: identity text, up to three single-angle plates on grey, optional generation. |
| `studio_cast_approve` | `agstudio cast approve` | Approve a character once all three views exist, are receipted and show the same face (SFace check). |
| `studio_product_create` | `agstudio product create` | Create or update a product: exact logo text, colours, invariants, watch box and its reference views. |
| `studio_location_create` | `agstudio location create` | Create or update a location with its description, landmarks and plate images. |
| `studio_bible_create` | `agstudio bible create` | Write the style bible: look text, hex palette, lens, lighting and reference plates. |
| `studio_asset_approve` | `agstudio asset approve` | Approve a product, location or the style bible (kind: product | location | bible) after its images verify. |
| `studio_library_save` | `agstudio library save` | Save an approved character (entry plus all view files, with SHA-256) to your user library. |
| `studio_library_list` | `agstudio library list` | List the characters saved in your user library. |
| `studio_library_use` | `agstudio library use` | Copy a library character's files into the project's cast/ folder and return how to register it. |
| `studio_voice_map` | `agstudio voice map` | Choose which Gemini voice speaks for a character; stored in the project's voices.json. |
| `studio_voice_line` | `agstudio voice line` | Speak one line for a character with Gemini TTS and write a WAV file (never time-stretched). |
| `studio_identity_calibrate` | `agstudio identity calibrate` | Calibrate the face threshold from photos: positives/<character>/*.png, negatives/<claimed>/*.png. |
| `studio_identity_check` | `agstudio identity check` | Check that an image or video shows the expected characters (face match against their anchors). |

### Storyboard, shots and takes

| Tool | CLI | What it does |
|---|---|---|
| `studio_lint_prompts` | `agstudio lint` | Lint every shot's keyframe and video prompt exactly as it would be sent (no cost). |
| `studio_storyboard_generate` | `agstudio storyboard generate` | Make chained start keyframes shot by shot (lane K calls Nano Banana; F and H write a hand-off). |
| `studio_storyboard_batch` | `agstudio storyboard batch` | Send keyframes as one Gemini Batch API job at half price; collect them later. |
| `studio_storyboard_collect` | `agstudio storyboard collect` | Collect finished keyframe batches: write the pictures, run Gate 2A and keep the best per shot. |
| `studio_storyboard_batch_cancel` | `agstudio storyboard cancel-batch` | Ask Google to stop a keyframe batch; collect afterwards to release the money for what never ran. |
| `studio_check_keyframes` | `agstudio keyframes` | Gate 2A: judge face, wardrobe, product, location and style on each shot's start keyframe. |
| `studio_storyboard_approve` | `agstudio storyboard approve` | Approve keyframes that passed Gate 2A. A human override needs shot ids and a note. |
| `studio_keyframe_register` | `agstudio keyframe register` | Record a keyframe image that came back from Flow or intake as this shot's candidate. |
| `studio_shot_generate` | `agstudio shot generate` | Animate one shot from its approved keyframe (draft 360p by default; --no-draft for 720p). |
| `studio_shot_reshoot` | `agstudio shot reshoot` | Make another take with the reason as a fix note. After 2 automatic reshoots: needs_human. |
| `studio_take_register` | `agstudio take register` | Run the take checks on a clip that came back from Flow or intake and record it. |
| `studio_take_choose` | `agstudio take choose` | Choose a take for a shot. A take that failed its checks needs override_human and a note. |
| `studio_extract_last_frame` | `agstudio bridge` | Save the chosen take's last frame as keyframes/<shot>_last.png (a start frame for the next shot). |
| `studio_render_ken_burns` | `agstudio ken-burns` | Render Ken Burns motion (slow push or pull, pan, drift) for approved keyframes at 24, 30 or 60 fps. |

### Google Flow (lane F)

| Tool | CLI | What it does |
|---|---|---|
| `studio_flow_generate` | `agstudio flow generate` | Fill Flow for one shot: settings, saved Flow assets (e.g. your avatar), prompt. Assisted by default: you press Generate. |
| `studio_flow_download` | `agstudio flow download` | Download the finished Flow clip (720p original, or 360p draft; never the 4K upscale) and verify it into the project. |
| `studio_flow_wave` | `agstudio flow wave` | Make many shots in Flow, a few at a time: submit a wave of shots spaced apart, wait once, download each clip. |

### Conversation (0.3.2)

| Tool | CLI | What it does |
|---|---|---|
| `studio_present` | `agstudio present` | Show an artifact or change to the person: returns chat_markdown to paste and logs it in the project. |
| `studio_reply` | `agstudio reply` | Record the person's answer (their words, plus approve, change or reject) in the project conversation. |
| `studio_conversation` | `agstudio conversation` | Read back the project conversation: what was shown, what the person decided, and any open question. |
| `studio_agent_guide` | `agstudio guide write` | Write AGENTS.md, CLAUDE.md, GEMINI.md and an Antigravity rule into a project so any agent runs it in conversation mode. |

### Stages and automation

| Tool | CLI | What it does |
|---|---|---|
| `studio_stage_next` | `agstudio stage next` | Say, in plain language, what the agent should do next and which stages wait for a human. |
| `studio_stage_approve` | `agstudio stage approve` | A human approves one stage (for example cast, storyboard_approval or final_cut). |
| `studio_stage_mode` | `agstudio stage mode` | Choose how much the human approves: director (everything), producer (cast, storyboard, final) or auto. |
| `studio_scene_breakdown` | `agstudio scene breakdown` | Check each scene's action and camera coverage before keyframes; write a starting template. |
| `studio_continue` | `agstudio continue` | Run the next paid Lane K steps that need no person (keyframes, then shots), one at a time, then stop cleanly. |
| `studio_progress` | `agstudio progress` | Say what is running right now, how far along it is and when it last reported (no more 'is it stuck?'). |

### Cuts, review and delivery

| Tool | CLI | What it does |
|---|---|---|
| `studio_cut_rough` | `agstudio cut rough` | Assemble every verified clip in story order into the next rough cut (cuts/rough_vN.mp4). |
| `studio_cut_director` | `agstudio cut director` | Make the director cut: choose clip order, trims (JSON {id: {in, out}}) and takes (JSON {id: take_id}). |
| `studio_music_generate` | `agstudio music generate` | Make a song or score with Gemini's Create Music (Lyria) in the studio Chrome; the person presses Create unless auto-submit is on. |
| `studio_music_download` | `agstudio music download` | Download the finished Gemini track and register it as the film's score (source gemini_lyria, licence note, SHA-256). |
| `studio_score_register` | `agstudio score register` | Record a music file with its source, licence and SHA-256; the final cut refuses a score without them. |
| `studio_cut_final` | `agstudio cut final` | Run the gates, then mix and write the final cut. Opt-in: luma_match (picture) and jl_cuts (J/L audio overlaps). |
| `studio_review_page` | `agstudio review-page` | Write review/index.html: storyboard, takes, gate scores, cost and copy-paste approve/reshoot commands. |
| `studio_package_youtube` | `agstudio package youtube` | Build package/thumbnail.jpg (1280x720) and package/youtube.json (title, chapters, tags, placeholders). |
| `studio_export_preset` | `agstudio export preset` | Re-frame a video to youtube_16x9, shorts_9x16 or instagram_4x5 (H.264 High, AAC 48 kHz, no loudness change). |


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
