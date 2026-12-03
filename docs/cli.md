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

<!-- verify-after-merge: regenerate after the vault, storyboard, shot, cast, browser and cut commands are merged;
     see "Regenerating this page" at the end. -->

```text
agstudio mcp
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
agstudio install-plugin [--target] [--launcher] [--plugins-dir] [--dry-run]
agstudio install-skills <skills> [--target] [--dest-dir]
agstudio watch-downloads <project_dir> [--downloads-dir] [--since-hours] [--dry-run]
agstudio export-desktop <project_dir> [--master] [--thumbnail] [--dest-root] [--overwrite] [--allow-unverified]
agstudio render-reel <project_dir> --avatar [--top] [--captions] [--music] [--output] [--tail] [--lufs]
agstudio movie init <project_dir> [--template] [--project-id] [--format] [--force]
agstudio movie validate <project_dir>
agstudio movie status <project_dir>
agstudio movie cast-check <project_dir>
agstudio movie mix <project_dir> [--format] [--output]
agstudio budget set-cap --project-dir --usd
agstudio budget status --project-dir
agstudio connect google [--key] [--key-stdin/--no-key-stdin] [--remove/--no-remove]
agstudio export preset --project-dir --input --preset [--out] [--blur-pad/--no-blur-pad]
agstudio lanes configure [--order] [--lane-f-mode] [--has-flow-subscription] [--acknowledge-free-tier/--no-acknowledge-free-tier]
agstudio lanes status [--check-browser/--no-check-browser]
agstudio library list
agstudio library save --project-dir --cid
agstudio library use --project-dir --cid
agstudio models list [--refresh/--no-refresh] [--family]
agstudio package youtube --project-dir --title [--description-lang]
agstudio review-page --project-dir
agstudio runtimes install --names
agstudio runtimes status
agstudio script import --project-dir --path
agstudio setup [--yes/--no-yes] [--lanes] [--hosts] [--with-identity/--no-with-identity] [--with-browser/--no-with-browser] [--with-node/--no-with-node] [--skip-hosts/--no-skip-hosts] [--dry-run/--no-dry-run]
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
| `agstudio budget set-cap` | `studio_budget_set_cap` | Set a project's spending limit in US dollars (paid steps that would pass it are refused). |
| `agstudio budget status` | `studio_budget_status` | Show a project's spending limit, what has been spent, and the last few paid steps. |
| `agstudio connect google` | `studio_connect_google` | Connect a Google AI Studio API key (checked with one model-list call before it is stored). |
| `agstudio export preset` | `studio_export_preset` | Re-frame a video to youtube_16x9, shorts_9x16 or instagram_4x5 (H.264 High, AAC 48 kHz, no loudness change). |
| `agstudio lanes configure` | `studio_lanes_configure` | Set the lane order (F K V H), Flow mode (assisted or auto_submit) and whether you have Flow. |
| `agstudio lanes status` | `studio_lanes_status` | Show which access lanes work and which lane would run each stage, with reasons and costs. |
| `agstudio library list` | `studio_library_list` | List the characters saved in your user library. |
| `agstudio library save` | `studio_library_save` | Save an approved character (entry plus all view files, with SHA-256) to your user library. |
| `agstudio library use` | `studio_library_use` | Copy a library character's files into the project's cast/ folder and return how to register it. |
| `agstudio models list` | `studio_models_list` | List the Gemini models your key can use (cached for a day; --refresh fetches again). |
| `agstudio package youtube` | `studio_package_youtube` | Build package/thumbnail.jpg (1280x720) and package/youtube.json (title, chapters, tags, placeholders). |
| `agstudio review-page` | `studio_review_page` | Write review/index.html: storyboard, takes, gate scores, cost and copy-paste approve/reshoot commands. |
| `agstudio runtimes install` | `studio_runtimes_install` | Download and verify managed runtimes from the approved list: node, agent-browser, sface, yunet. |
| `agstudio runtimes status` | `studio_runtimes_status` | Show which managed runtimes (Node, browser helper, face models) are installed. Never downloads. |
| `agstudio script import` | `studio_script_import` | Import a .txt, .md, .fdx or .docx script into beats.json and list the character names found. |
| `agstudio setup` | `studio_setup` | First-run setup: install the plugin for your hosts, fetch the small helpers, save lane order, run the doctor. |
| `agstudio template apply` | `studio_template_apply` | Write a starter beats.json and template.json (shot skeleton with durations) into the project. |
| `agstudio templates list` | `studio_templates_list` | List the starter templates: short_film, youtube_short, ad, explainer, music_video. |
| `agstudio uninstall` | `studio_uninstall` | Uninstall the studio. Without confirm it only shows the plan; purge_data also deletes the data folder. |
| `agstudio upgrade` | `studio_upgrade` | Upgrade Antigravity Studio to the newest release (keeps keys, projects and settings). |
| `agstudio voice line` | `studio_voice_line` | Speak one line for a character with Gemini TTS and write a WAV file (never time-stretched). |
| `agstudio voice map` | `studio_voice_map` | Choose which Gemini voice speaks for a character; stored in the project's voices.json. |

## Regenerating this page

The tree above comes from `antigravity_studio.cli.build_parser()` and the tool registry
(`antigravity_studio.tool_registry.load_all()`). When commands are added, walk the parser's sub-parsers
and rewrite the two blocks. The parity test (`tests/test_v03_parity.py`) fails if an MCP tool has no command.
