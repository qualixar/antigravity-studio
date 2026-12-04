# agstudio command reference

Every studio tool is an MCP tool and an `agstudio` command. Anything an agent can call over MCP, you or a script
can run in a terminal, and the other way round. A parity test in the repository fails the build if one side is
missing.

## Using a command

```bash
agstudio <command> [options]            # human-readable output
agstudio <command> [options] --json     # one JSON object on stdout, for scripts and agents
```

Commands that come from the tool registry (everything below with `--project-dir`) take their inputs as `--flags`.
Older commands from 0.1 and 0.2 take the project folder as the first argument. Add `--json` to any registry
command to get machine-readable output.

Every `--json` result has an `ok` field. On success `ok` is `true` and the other fields are the result. On failure:

```json
{
  "ok": false,
  "error_class": "QUOTA",
  "code": "spend_cap",
  "message": "This step would pass your project's spending limit of $25.00.",
  "action": "Raise the limit with agstudio budget set-cap, or use Google Flow credits for this step.",
  "fix": {"kind": "run", "command": "agstudio budget set-cap"},
  "retry_after_sec": null
}
```

`error_class` is one of `RETRYABLE`, `FIX_INPUT`, `POLICY`, `AUTH`, `QUOTA`, `UI_CHANGED`, `CHALLENGE` or
`INTERNAL`. It tells a script who acts next: retry later, correct an input, wait for a human, and so on. API keys
never appear in any output; they are masked as `...ab12`. See [automation](automation.md) for using this from n8n,
Make or Zapier.

## The command tree

Options in square brackets are optional. A name with no brackets is required. This list is generated from the
program's own argument parser and tool registry, so it matches the code.

```text
agstudio mcp [--profile] [--list-profiles]
agstudio doctor
agstudio init <project_dir> [--project-id] [--mode] [--force]
agstudio mode <project_dir> <execution_mode>
agstudio review <project_dir> --artifact [--approve] [--feedback] [--expected-sha256]
agstudio validate <project_dir>
agstudio status <project_dir>
agstudio next <project_dir>
agstudio receipt <project_dir> --id --stage --tool --model --file [--prompt] [--duration] [--notes]
agstudio record-failure <project_dir> --id --reason
agstudio ingest <project_dir> --source --id --stage --tool --model --dest [--prompt] [--notes]
agstudio drift <project_dir> [--shot]
agstudio render-endcard <project_dir> [--output] [--no-hyperframes]
agstudio render-brand-reveal <project_dir> [--shot] [--output]
agstudio master <project_dir> [--output] [--allow-no-score]
agstudio verify <project_dir> [--master]
agstudio record <action>
agstudio verify-copyright <project_dir>
agstudio install-plugin [--target] [--launcher] [--plugins-dir] [--dry-run] [--profile]
agstudio install-skills <skills> [--target] [--dest-dir]
agstudio watch-downloads <project_dir> [--downloads-dir] [--since-hours] [--dry-run]
agstudio export-desktop <project_dir> [--master] [--thumbnail] [--dest-root] [--overwrite] [--allow-unverified]
agstudio render-reel <project_dir> --avatar [--top] [--captions] [--music] [--output] [--tail] [--lufs]
agstudio movie init <project_dir> [--template] [--project-id] [--format] [--force]
agstudio movie validate <project_dir>
agstudio movie status <project_dir>
agstudio movie cast-check <project_dir>
agstudio movie mix <project_dir> [--format] [--output] [--duck-impacts/--no-duck-impacts]
agstudio guide write --project-dir [--force/--no-force]
agstudio asset approve --project-dir --kind [--ident]
agstudio bible create --project-dir --text [--palette] [--lens] [--lighting] [--plates]
agstudio browser selftest
agstudio browser setup [--url]
agstudio budget set-cap --project-dir --usd
agstudio budget status --project-dir
agstudio cast approve --project-dir --cid [--human-confirmed/--no-human-confirmed]
agstudio cast create --project-dir --cid --name --identity-block [--negative-prompt] [--voice-id] [--front] [--three-quarter] [--profile] [--generate/--no-generate] [--confirmed-paid/--no-confirmed-paid]
agstudio keyframes --project-dir [--shot-ids]
agstudio connect google [--key] [--key-stdin/--no-key-stdin] [--remove/--no-remove]
agstudio continue --project-dir [--max-steps] [--dry-run/--no-dry-run]
agstudio conversation --project-dir [--last]
agstudio cut director --project-dir [--order] [--trims-json] [--takes-json]
agstudio cut final --project-dir [--luma-match/--no-luma-match] [--jl-cuts/--no-jl-cuts]
agstudio cut rough --project-dir
agstudio demo [--out-dir] [--seconds]
agstudio export preset --project-dir --input --preset [--out] [--blur-pad/--no-blur-pad]
agstudio bridge --project-dir --shot-id
agstudio faceless init --project-dir --title [--beats-json] [--n-beats] [--hero-i2v-budget]
agstudio flow download --project-dir --shot-id [--quality]
agstudio flow generate --project-dir --shot-id [--auto-submit/--no-auto-submit] [--flow-assets] [--model] [--duration-sec] [--aspect] [--reference-mode] [--background/--no-background]
agstudio flow wave --project-dir [--shot-ids] [--wave-size] [--spacing-sec] [--model] [--duration-sec] [--aspect] [--reference-mode] [--quality] [--flow-assets]
agstudio identity calibrate --project-dir --positives-dir --negatives-dir
agstudio identity check --project-dir --path --expected
agstudio keyframe register --project-dir --shot-id --path
agstudio lanes configure [--order] [--lane-f-mode] [--has-flow-subscription] [--acknowledge-free-tier/--no-acknowledge-free-tier]
agstudio lanes status [--check-browser/--no-check-browser]
agstudio library list
agstudio library save --project-dir --cid
agstudio library use --project-dir --cid
agstudio lint --project-dir
agstudio location create --project-dir --lid --name --description [--landmarks] [--plates]
agstudio models list [--refresh/--no-refresh] [--family]
agstudio music download --project-dir [--score-id] [--gain-db] [--wait-sec]
agstudio music generate --project-dir --prompt [--instrumental/--no-instrumental] [--length-sec] [--auto-submit/--no-auto-submit] [--background/--no-background]
agstudio package youtube --project-dir --title [--description-lang]
agstudio present --project-dir --stage --text [--files] [--question]
agstudio product create --project-dir --pid --name [--logo-text-exact] [--brand-colors-hex] [--geometry-invariants] [--material-invariants] [--watch-box] [--turnaround-sheet] [--front] [--three-quarter] [--back] [--detail-macro] [--in-hand]
agstudio progress --project-dir [--stage]
agstudio ken-burns --project-dir [--beat-id] [--fps]
agstudio reply --project-dir --stage --text [--decision]
agstudio review-page --project-dir
agstudio runtimes install --names
agstudio runtimes status
agstudio scene breakdown --project-dir [--write-template/--no-write-template]
agstudio score register --project-dir --path --source --license [--score-id] [--gain-db]
agstudio script import --project-dir --path
agstudio setup [--yes/--no-yes] [--lanes] [--hosts] [--with-identity/--no-with-identity] [--with-browser/--no-with-browser] [--with-node/--no-with-node] [--skip-hosts/--no-skip-hosts] [--dry-run/--no-dry-run]
agstudio shot generate --project-dir --shot-id [--lane] [--draft/--no-draft] [--confirmed-paid/--no-confirmed-paid]
agstudio shot reshoot --project-dir --shot-id --reason [--lane] [--draft/--no-draft] [--confirmed-paid/--no-confirmed-paid]
agstudio stage approve --project-dir --node
agstudio stage mode --project-dir [--mode]
agstudio stage next --project-dir
agstudio storyboard approve --project-dir [--shot-ids] [--note] [--override-human/--no-override-human]
agstudio storyboard batch --project-dir [--shot-ids] [--candidates] [--chain/--no-chain]
agstudio storyboard cancel-batch --project-dir --batch
agstudio storyboard collect --project-dir [--batch] [--wait-minutes]
agstudio storyboard generate --project-dir [--shot-ids] [--candidates] [--lane]
agstudio take choose --project-dir --shot-id --take-id [--override-human/--no-override-human] [--note]
agstudio take register --project-dir --shot-id --path [--lane] [--model]
agstudio template apply --project-dir --name [--overwrite/--no-overwrite]
agstudio templates list
agstudio uninstall [--confirm/--no-confirm] [--purge-data/--no-purge-data]
agstudio upgrade [--dry-run/--no-dry-run]
agstudio voice line --project-dir --character --text [--lang] [--voice-name] [--out]
agstudio voice map --project-dir --character --voice-name
```

| Command | MCP tool | What it does |
|---|---|---|
| `agstudio mcp` | - | Run the Antigravity Studio MCP server over stdio (no other stdout output). |
| `agstudio doctor` | `studio_doctor` | Verify ffmpeg, HyperFrames, live Chrome CDP, Recordly, and MCPs. |
| `agstudio init` | `studio_init` | Scaffold a project directory with KAIRO starter manifest. |
| `agstudio mode` | `studio_set_mode` | Switch project execution mode between director and autopilot. |
| `agstudio review` | `studio_review_step` | Record user approval or creative feedback for an artifact (Director Mode). |
| `agstudio validate` | `studio_validate` | Run Gate 1: validate studio.manifest.json contract. |
| `agstudio status` | `studio_status` | Show SHA-256 verified artifact progress. |
| `agstudio next` | `studio_next_step` | Return deterministic next production step. |
| `agstudio receipt` | `studio_record_receipt` | Record SHA-256 receipt for an existing project artifact. |
| `agstudio record-failure` | `studio_record_failure` | Record a rejected generation attempt against the retry cap. |
| `agstudio ingest` | `studio_ingest_downloads` | Atomically ingest a downloaded browser file into canonical project slot. |
| `agstudio drift` | `studio_check_cast_drift` | Run Gate 2: cast & prop anti-drift keyframe verification. |
| `agstudio render-endcard` | `studio_render_hyperframes` | Render deterministic HyperFrames commercial endcard. |
| `agstudio render-brand-reveal` | - | Render shot_07 Pomelli + Stitch brand reveal composite. |
| `agstudio master` | `studio_master_av` | Normalize all shots, mix verified score, and master to -14.0 LUFS. |
| `agstudio verify` | `studio_verify_all` | Run all 7 fail-closed reliability gates (incl. Gate 7 copyright). |
| `agstudio record` | `studio_record_control` | Control macOS Recordly.app screen recording (status \| open \| toggle). |
| `agstudio verify-copyright` | `studio_verify_copyright` | Run Gate 7: YPP copyright & originality pre-flight scan. |
| `agstudio install-plugin` | - | Install the Antigravity plugin / print Gemini.app + Claude Code setup. |
| `agstudio install-skills` | - | Install companion skills (brief2mp4, brief2motion) from pinned releases. |
| `agstudio watch-downloads` | `studio_watch_downloads` | Ingest new Flow / Flow Music / Genie / Stitch downloads (copy + verify). |
| `agstudio export-desktop` | `studio_export_desktop` | Package a verified master + thumbnail + captions + SEO to ~/Desktop. |
| `agstudio render-reel` | `studio_render_short_reel` | Render a 1080x1920 60fps Short/Reel (avatar voice kept, -13 LUFS). |
| `agstudio movie init` | `studio_movie_init` | Scaffold a movie project from an original template. |
| `agstudio movie validate` | - | Validate movie.manifest.json. |
| `agstudio movie status` | `studio_movie_status` | Show verified shots, missing refs and the next action. |
| `agstudio movie cast-check` | `studio_movie_cast_check` | Gate 2: per-character drift strips across all shots. |
| `agstudio movie mix` | `studio_movie_mix` | Stitch shots + dialogue + SFX + ducked music + visual tail, master loudness. |
| `agstudio guide write` | `studio_agent_guide` | Write AGENTS.md, CLAUDE.md, GEMINI.md and an Antigravity rule into a project so any agent runs it in conversation mode. |
| `agstudio asset approve` | `studio_asset_approve` | Approve a product, location or the style bible (kind: product \| location \| bible) after its images verify. |
| `agstudio bible create` | `studio_bible_create` | Write the style bible: look text, hex palette, lens, lighting and reference plates. |
| `agstudio browser selftest` | `studio_browser_selftest` | Check that every Flow control the studio relies on still exists on the live page; says so plainly if not captured yet. |
| `agstudio browser setup` | `studio_browser_setup` | Open the studio's own Chrome window (dedicated profile, loopback debugging port) for you to sign in to Google once. |
| `agstudio budget set-cap` | `studio_budget_set_cap` | Set a project's spending limit in US dollars (paid steps that would pass it are refused). |
| `agstudio budget status` | `studio_budget_status` | Show a project's spending limit, what has been spent, and the last few paid steps. |
| `agstudio cast approve` | `studio_cast_approve` | Approve a character once all three views exist, are receipted and show the same face (SFace check). |
| `agstudio cast create` | `studio_cast_create` | Create or update a character: identity text, up to three single-angle plates on grey, optional generation. |
| `agstudio keyframes` | `studio_check_keyframes` | Gate 2A: judge face, wardrobe, product, location and style on each shot's start keyframe. |
| `agstudio connect google` | `studio_connect_google` | Connect a Google AI Studio API key (checked with one model-list call before it is stored). |
| `agstudio continue` | `studio_continue` | Run the next paid Lane K steps that need no person (keyframes, then shots), one at a time, then stop cleanly. |
| `agstudio conversation` | `studio_conversation` | Read back the project conversation: what was shown, what the person decided, and any open question. |
| `agstudio cut director` | `studio_cut_director` | Make the director cut: choose clip order, trims (JSON {id: {in, out}}) and takes (JSON {id: take_id}). |
| `agstudio cut final` | `studio_cut_final` | Run the gates, then mix and write the final cut. Opt-in: luma_match (picture) and jl_cuts (J/L audio overlaps). |
| `agstudio cut rough` | `studio_cut_rough` | Assemble every verified clip in story order into the next rough cut (cuts/rough_vN.mp4). |
| `agstudio demo` | `studio_demo` | Make a finished demo film on this computer in under a minute: no key, no network, no cost. |
| `agstudio export preset` | `studio_export_preset` | Re-frame a video to youtube_16x9, shorts_9x16 or instagram_4x5 (H.264 High, AAC 48 kHz, no loudness change). |
| `agstudio bridge` | `studio_extract_last_frame` | Save the chosen take's last frame as keyframes/<shot>_last.png (a start frame for the next shot). |
| `agstudio faceless init` | `studio_faceless_init` | Start a faceless video: write faceless.manifest.json with narrated beats, motion presets and hero flags. |
| `agstudio flow download` | `studio_flow_download` | Download the finished Flow clip (720p original, or 360p draft; never the 4K upscale) and verify it into the project. |
| `agstudio flow generate` | `studio_flow_generate` | Fill Flow for one shot: settings, saved Flow assets (e.g. your avatar), prompt. Assisted by default: you press Generate. |
| `agstudio flow wave` | `studio_flow_wave` | Make many shots in Flow, a few at a time: submit a wave of shots spaced apart, wait once, download each clip. |
| `agstudio identity calibrate` | `studio_identity_calibrate` | Calibrate the face threshold from photos: positives/<character>/*.png, negatives/<claimed>/*.png. |
| `agstudio identity check` | `studio_identity_check` | Check that an image or video shows the expected characters (face match against their anchors). |
| `agstudio keyframe register` | `studio_keyframe_register` | Record a keyframe image that came back from Flow or intake as this shot's candidate. |
| `agstudio lanes configure` | `studio_lanes_configure` | Set the lane order (F K V H), Flow mode (assisted or auto_submit) and whether you have Flow. |
| `agstudio lanes status` | `studio_lanes_status` | Show which access lanes work and which lane would run each stage, with reasons and costs. |
| `agstudio library list` | `studio_library_list` | List the characters saved in your user library. |
| `agstudio library save` | `studio_library_save` | Save an approved character (entry plus all view files, with SHA-256) to your user library. |
| `agstudio library use` | `studio_library_use` | Copy a library character's files into the project's cast/ folder and return how to register it. |
| `agstudio lint` | `studio_lint_prompts` | Lint every shot's keyframe and video prompt exactly as it would be sent (no cost). |
| `agstudio location create` | `studio_location_create` | Create or update a location with its description, landmarks and plate images. |
| `agstudio models list` | `studio_models_list` | List the Gemini models your key can use (cached for a day; --refresh fetches again). |
| `agstudio music download` | `studio_music_download` | Wait for the Gemini track, download it into audio/music/ and register it (source gemini_lyria, licence text, SHA-256). |
| `agstudio music generate` | `studio_music_generate` | Fill Gemini's Create Music prompt (Lyria 3 Pro) in the studio Chrome. Assisted by default: you press Create. |
| `agstudio package youtube` | `studio_package_youtube` | Build package/thumbnail.jpg (1280x720) and package/youtube.json (title, chapters, tags, placeholders). |
| `agstudio present` | `studio_present` | Show an artifact or change to the person: returns chat_markdown to paste and logs it in the project. |
| `agstudio product create` | `studio_product_create` | Create or update a product: exact logo text, colours, invariants, watch box and its reference views. |
| `agstudio progress` | `studio_progress` | Say what is running right now, how far along it is and when it last reported (no more 'is it stuck?'). |
| `agstudio ken-burns` | `studio_render_ken_burns` | Render Ken Burns motion (slow push or pull, pan, drift) for approved keyframes at 24, 30 or 60 fps. |
| `agstudio reply` | `studio_reply` | Record the person's answer (their words, plus approve, change or reject) in the project conversation. |
| `agstudio review-page` | `studio_review_page` | Write review/index.html: storyboard, takes, gate scores, cost and copy-paste approve/reshoot commands. |
| `agstudio runtimes install` | `studio_runtimes_install` | Download and verify managed runtimes from the approved list: node, agent-browser, sface, yunet. |
| `agstudio runtimes status` | `studio_runtimes_status` | Show which managed runtimes (Node, browser helper, face models) are installed. Never downloads. |
| `agstudio scene breakdown` | `studio_scene_breakdown` | Report each scene's camera coverage and what is missing; with write_template, write a skeleton first. |
| `agstudio score register` | `studio_score_register` | Record a music file with its source (youtube_audio_library, flow_music, licensed_stems, original), licence and SHA-256. |
| `agstudio script import` | `studio_script_import` | Import a .txt, .md, .fdx or .docx script into beats.json and list the character names found. |
| `agstudio setup` | `studio_setup` | First-run setup: install the plugin for your hosts, fetch the small helpers, save lane order, run the doctor. |
| `agstudio shot generate` | `studio_shot_generate` | Animate one shot from its approved keyframe (draft 360p by default; --no-draft for 720p). |
| `agstudio shot reshoot` | `studio_shot_reshoot` | Make another take with the reason as a fix note. After 2 automatic reshoots: needs_human. |
| `agstudio stage approve` | `studio_stage_approve` | A human approves one stage (for example cast, storyboard_approval or final_cut). |
| `agstudio stage mode` | `studio_stage_mode` | Choose how much the human approves: director (everything), producer (cast, storyboard, final) or auto. |
| `agstudio stage next` | `studio_stage_next` | Say, in plain language, what the agent should do next and which stages wait for a human. |
| `agstudio storyboard approve` | `studio_storyboard_approve` | Approve keyframes that passed Gate 2A. A human override needs shot ids and a note. |
| `agstudio storyboard batch` | `studio_storyboard_batch` | Send keyframes as one Gemini Batch API job at half price; collect them later. |
| `agstudio storyboard cancel-batch` | `studio_storyboard_batch_cancel` | Ask Google to stop a keyframe batch; collect afterwards to release the money for what never ran. |
| `agstudio storyboard collect` | `studio_storyboard_collect` | Collect finished keyframe batches: write the pictures, run Gate 2A and keep the best per shot. |
| `agstudio storyboard generate` | `studio_storyboard_generate` | Make chained start keyframes shot by shot (lane K calls Nano Banana; F and H write a hand-off). |
| `agstudio take choose` | `studio_take_choose` | Choose a take for a shot. A take that failed its checks needs override_human and a note. |
| `agstudio take register` | `studio_take_register` | Run the take checks on a clip that came back from Flow or intake and record it. |
| `agstudio template apply` | `studio_template_apply` | Write a starter beats.json and template.json (shot skeleton with durations) into the project. |
| `agstudio templates list` | `studio_templates_list` | List the starter templates: short_film, youtube_short, ad, explainer, music_video. |
| `agstudio uninstall` | `studio_uninstall` | Uninstall the studio. Without confirm it only shows the plan; purge_data also deletes the data folder. |
| `agstudio upgrade` | `studio_upgrade` | Upgrade Antigravity Studio to the newest release (keeps keys, projects and settings). |
| `agstudio voice line` | `studio_voice_line` | Speak one line for a character with Gemini TTS and write a WAV file (never time-stretched). |
| `agstudio voice map` | `studio_voice_map` | Choose which Gemini voice speaks for a character; stored in the project's voices.json. |

## Regenerating this page

The tree and the table are generated from `antigravity_studio.cli.build_parser()` and the tool registry by
`uv run python scripts/gen_cli_docs.py`. A test runs it with `--check` and fails when this page is out of
date, and the parity test (`tests/test_v03_parity.py`) fails if an MCP tool has no command.
