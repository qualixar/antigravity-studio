# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses semantic versioning.

## [0.3.3] - 2026-12-04

### Added
- **Plugins for Claude Code and Codex, and a complete Antigravity plugin.** One source (`plugin-src/`) generates
  all three with `scripts/build_plugins.py`; a test fails if any generated file drifts from it.
  - Six skills: `antigravity-studio` (the main one: conversation mode, approval modes, pipelines, reading results,
    the gates), `studio-film`, `studio-short`, `studio-brand`, `studio-cast-lock` and `studio-setup` (install,
    connect and repair for non-technical people).
  - Three agents: `studio-director`, `cast-guardian` (reads face scores and `UNSCORABLE` correctly) and
    `reliability-gatekeeper` (all seven gates).
  - Four commands: `studio`, `studio-status`, `studio-doctor`, `studio-verify`.
  - Claude Code: `claude plugin marketplace add qualixar/antigravity-studio`, then
    `claude plugin install antigravity-studio@antigravity-studio`. Passes `claude plugin validate`; installed and
    connected in a clean Claude Code config. About 1,000 tokens always on.
  - Codex: `codex plugin marketplace add qualixar/antigravity-studio`, then
    `codex plugin add antigravity-studio@antigravity-studio`. Codex plugins carry skills and MCP servers, so the
    agents and commands arrive as skills (13 in all, listed as `antigravity-studio:studio-film` and so on). The
    server gets 120 s to start and 900 s per tool call (Codex defaults are 10 s and 60 s). Installed in a clean Codex
    home: all 13 skills loaded and the MCP server registered.
  - Antigravity: the plugin now follows the documented layout (parts found by folder, slash commands are skills),
    so it gains the five new skills, the two new agents and the four commands as `/studio`, `/studio-verify` and so on.
    `studio-director` can be chosen as the main agent; tool calls may run 15 minutes (`timeoutSeconds: 900`; the
    default is 3). Passes `agy plugin validate --strict` with no findings.
  - `agstudio install-plugin --target codex` and the Claude Code target print the plugin commands, with an
    MCP-only command as a fallback; `agstudio setup` detects Codex; `agstudio uninstall` names the plugin removal
    commands.
- **MCP tool profiles.** `agstudio mcp --profile <names>` (or `AGSTUDIO_MCP_PROFILE`) lists a slice of the tools
  instead of all 90, so a host spends less context on schemas. Profiles: `all` (default, unchanged), `core` (21
  listed), `brand` (32), `short` (48) and `film` (every tool: a film and its Shorts use nearly all of them).
  Combine them with commas; `core` is always included and `--profile` wins over the environment variable. An
  unknown name stops the server with a plain message on stderr that lists the valid names.
- **Tool catalog.** Every trimmed profile adds `studio_tools_find`, `studio_tool_schema` and `studio_tool_call`, so
  any unlisted tool is still reachable over MCP. Calls go through the full server: same argument checks, same
  approvals, gates and receipts.
- **`agstudio mcp --list-profiles [--json]`** and a `mcp_profiles` block in `agstudio doctor` show each profile's
  tool count; doctor warns about an invalid `AGSTUDIO_MCP_PROFILE`.
- **`agstudio install-plugin --profile <names>`** writes the profile into the Antigravity plugin's
  `mcp_config.json` and into the printed Gemini app and Claude Code commands. The default (`all`) leaves them as
  before.

### Changed
- CI runs the tests in parallel (`pytest -n auto`, pytest-xdist added to the dev extras), no longer installs a
  system FFmpeg on macOS and Windows (the package bundles one, as on Linux), and checks that the plugins match their
  source. The job limit is back to 15 minutes.
- The `.antigravity/` workspace agents are regenerated from the same source; the old gatekeeper listed six gates.
- `mcp_server.build_server()` builds a server from a chosen set of tools, and `register_mcp` takes the same filter.
  With no profile the tool list is identical to 0.3.2, schema for schema. The CLI is unchanged.
- The README and `docs/mcp-tools.md` no longer repeat the tool count in several places; `--list-profiles` prints it.

### Fixed
- README (published to main before this release): the Episode 2 paragraph quoted face scores of 0.29 and 0.71 that
  were not drift scores, and "What it guarantees" said the studio does not recognise faces. Both now match the
  code and the film's own gate reports (Gate 2 checks palette and builds strips; Cast Lock compares faces with
  YuNet and SFace and reports `UNSCORABLE` rather than guessing).

## [0.3.2] - 2026-12-04

Everything here was found while making a real 18-shot film with 0.3.1.

### Fixed after Antigravity's release test (4 Dec 2026)
- **Flow settings.** The settings popover counts as open when the model picker or the Video choice shows (so an open
  popover is never clicked shut), gets time to slide in, and a dropped click on its trigger is made once more. Every
  control is given a moment to appear before the studio says the page changed. A clip's `/edit/` page is left for the
  project before filling in. The fill-in (never Generate) is tried once more on a page glitch, and the result reports
  `first_attempt_error`. `ui_changed` now carries a `detail`: the control it wanted and the controls on the page.
- **Gemini music.** Selectors captured live: the tools menu is "Upload & tools", the item "Create music", music mode
  a "Deselect Music" chip, and the send button ("Send message") appears only after the prompt is typed. The studio
  now fills the prompt first and then looks for it.
- **One lint for everything.** `prompt_lint.lint_shot_prompt` is the single call the lint command, the keyframe
  generator, the video generator and Flow make. `agstudio lint` now runs the unreferenced-figure, speech-mode and
  avatar word-budget rules, and checks a keyframe's references with the generator's own plan (two characters with
  three views each no longer report "6 character refs exceed the cap of 4").
- **Take register speed.** The sampled frames are judged at the same time; a take that took about 4 minutes (past
  the 3-minute MCP call) now takes about 1.5 minutes with the visual judge on and under 30 seconds without it.
- **Plain errors.** `invalid_value`, `internal_error` and `file_not_found` now include a sanitized `detail`.
- **Project-relative images.** Cast, bible, product and location images may be given relative to the project.
- **README.** A "Made with Antigravity Studio" section with four loops from the Episode 2 film.

### Added
- **Conversation mode.** The studio now makes a film as a conversation with the person. `studio_present`
  (`agstudio present`) returns `chat_markdown` for the chat (pictures inline, scripts as an excerpt, clips as
  links) and logs the same entry in `review/CONVERSATION.md`, `review/conversation.jsonl` and the review page.
  `studio_reply` records the person's answer and decision; `studio_conversation` reads it back; `stage next`
  carries any open question. The rules reach every agent: the MCP server instructions, an always-on Antigravity
  rule shipped in the plugin (`rules/AGENTS.md`), the plugin skill and agent, and `AGENTS.md`, `CLAUDE.md`,
  `GEMINI.md` and `.agents/rules/antigravity-studio.md` written into every new project (`studio_agent_guide`
  adds them to older ones). See `docs/conversation-mode.md`.
- **Scene breakdown before keyframes.** A new `scene_breakdown` stage and `studio_scene_breakdown`
  (`agstudio scene breakdown`, `--write-template`): each scene's action beats and camera coverage (worm's-eye,
  ankle tracking, over the shoulder, 50 mm close-up, behind reveal, and more), with at least three angles for an
  action scene, so two fighters are never left in one static wide shot. Older projects are not blocked.
- **Takes are checked across the whole clip.** Frames at 0.5, 2, 4 and 6 seconds (and near the end) go through
  the face check, the wardrobe, prop, location and style judges, and a new "is there a stranger?" question; the
  worst frame decides. A contact strip is written to `evidence/shots/<shot>/<take>_strip.jpg`.
- **Speech audit.** Flow sometimes invents voices on silent shots. Every take on a `speech_mode: none` shot is
  checked with whisper (or faster-whisper / mlx-whisper) when installed; found speech means the cut uses a muted
  copy and the original is kept. Without a recogniser, a voice-band check offers the muted copy and asks the
  person to listen, because fight foley sounds like speech to it.
- **Music provenance gate.** `studio_score_register` (`agstudio score register`) records a music file with its
  source, licence and SHA-256. The final cut refuses a score without them, or one marked `placeholder`; a film
  with no music passes and says `score: none`.
- **Flow: Frames mode, background waves and clearer errors.** `flow generate --reference-mode auto` (the default)
  puts an approved keyframe into Flow's Start frame; `ingredients` keeps the 0.3.1 behaviour. `studio_flow_wave`
  (`agstudio flow wave`) submits shots a few at a time (22 s apart), waits once per wave, downloads and checks
  each clip, and resumes where it stopped. Auto-submit runs no longer pull Chrome to the front. Browser errors
  now carry a short, cleaned `detail`, and a transient error while filling in Flow is retried once (Generate
  itself is never pressed twice). The result card is found by scrolling Flow's list, and a failed card with
  Retry is reported at once.
- **Music from Gemini, mixed under the fight.** `studio_music_generate` and `studio_music_download` make a track
  with Gemini's Create Music (Lyria) in the studio Chrome and register it as the score. The movie mix now ducks
  the music under impacts (5.5 dB for a hit, 7.5 dB for a boom, 25 ms attack, 180 ms release) and high-passes it
  at 95 Hz during each impact, so slams and booms cut through; impacts come from `audio.impacts` in the
  manifest and from detected transients. `--no-duck-impacts` keeps the old mix.
- **Talking-avatar clips are checked for rushed speech.** Lint caps the spoken words at 14 for an 8-second clip
  and 26 for 15 seconds (Flow's voice stutters or cuts the last sentence above that), and a word-level
  recogniser checks every avatar take for repeated words, a cut-off ending and missing words. Without a
  recogniser the take waits for a person to listen.
- **Review page useful from the start.** A six-step progress bar, the cast, product, location and style plates
  with their approval state, take contact strips, and the conversation timeline.
- **Prompt lint learned from the film.** Unnamed people (silhouette, crowd, stranger) on a one-character shot are
  an error, because Flow invents a face for them; decorative petals, confetti and glitter warn unless the style
  bible allows them; franchise names are an error even inside the `Avoid:` line, because Flow's filter trips on
  the word itself; `speech_mode` (`none` or `dialogue`) must agree with the prompt.

### Fixed
- **Two characters on one keyframe no longer fail lint** with "6 character refs exceed the cap of 4": each
  character sends at most two views, and lint counts exactly what is sent.
- **Flow clip length is checked before Generate.** The studio reads Flow's Length control back (and the settings
  summary) and refuses to submit when it does not show the length the shot needs, so a 15-second script is never
  sent as an 8-second clip. The length now comes from the shot when it is not given.
- **Clearing an empty Flow prompt no longer fails a download.**
- **Downloads work when Flow hides the grid's Download buttons.** The studio hovers the card, then falls back to
  the clip's edit page and picks the 720p original; a 4K or upscaled option is never chosen.
- **Talking-avatar prompts over the word budget are refused before any Lane K or Flow spend.**
- **Three or more characters** that exceed the image model's reference limit are combined into one cast sheet
  (`refs/composites/<shot>_cast.png`) instead of dropping a character.

## [0.3.1] - 2026-12-03

### Added
- **Half-price keyframes with the Gemini Batch API.** `storyboard batch` sends keyframes as one Batch API job
  (50% of the normal image price), `storyboard collect` writes the pictures, runs Gate 2A on every candidate and
  keeps the best, and `storyboard cancel-batch` stops a job (three new MCP tools, 81 in all). Each image is
  reserved against the budget before sending; a job Google already accepted is recorded in the operation ledger,
  so a second run or a crash never pays twice; an image that never comes back gets its money back. Large batches
  are split under Google's 20 MB inline limit, and results arriving inline or as a file are both read.
- **Installers wait out PyPI's publishing lag.** `install.sh` and `install.ps1` retry the install up to five times,
  20 seconds apart, with `--refresh`, and say that PyPI may still be publishing the new version.

### Fixed
- **Vertical films get vertical pictures.** Keyframes, Lane K clips, hand-offs and Flow now use the film's frame
  shape (9:16 for a short) instead of always 16:9.
- **Flow lane, found by running it live on a signed-in Chrome:** a closed tab no longer stops every command (the
  studio rebinds to the Flow tab); the selftest works from Flow's home page (it opens a project first) and takes
  about 10 seconds instead of 50; a New project click Flow drops while still loading is repeated; menus left open
  are closed first; clicks that land on a menu still sliding in are retried; the Flow tab is kept unthrottled;
  `flow download` waits for a clip newer than the ones already in the Flow project (up to 5 minutes) and saves it
  through Chrome's own download, because the browser helper cannot save files from an attached Chrome.
- **Found by Antigravity's release test (3 Dec 2026) and fixed:** `storyboard batch` without shot ids no longer
  re-makes (and pays for) shots whose keyframe is already approved, and `collect` no longer resets them; a
  cancelled batch reports "cancelled, money released" instead of a failure; Lane F uploads the local cast and
  location plates into Flow itself (through Flow's Upload media), so auto-submit works with local references;
  a style bible with no plates says to add plates instead of pointing at an approval that cannot pass; `continue`
  names only the part (cast or style bible) that is still unapproved; Ken Burns on a movie project says what to
  run instead; Flow's prompt bar is cleared before Download, and a dropped Download click is repeated.
- **Flow picks the right picture and the right clip.** Reference plates are uploaded under a name made from
  their SHA-256, so a different file with the same name already in the Flow library is never pinned instead of
  yours. `flow download` takes the card that shows this shot's own prompt, not the first Download button on the
  page (which could be another shot's clip or an uploaded cast photo), and says so plainly when that clip is not
  on the open page.
- Tests no longer read face models installed in the user's own data folder.

### Verified live
- Batch API on the real key: one keyframe in 157 s for $0.0168 (half of $0.0336), 1376x768, face matches the reference.
- Flow on a signed-in studio Chrome through agent-browser: selftest from the home page in 10 s; five 4-second
  720p clips filled and submitted with x1 (12 credits each) in 6 to 18 s per clip; a finished clip downloaded in
  about 10 s (1280x720 H.264 + AAC, 4.03 s).
- Antigravity's release test on a 9:16 short (installed wheel, MCP and CLI): 81 tools listed, demo, setup, cast
  approval by face check (min cosine 0.6724), 9:16 keyframe ($0.0336), chained batch, re-run reuse, cancel with
  refund, Flow selftest after closing the tab (7.3 s), assisted and auto-submitted 9:16 clips with three uploaded
  cast plates. After the card fix, shot_02's own clip (2,082,789 bytes) downloaded on the first try in 31 s.

## [0.3.0] - 2026-12-03

Cast Lock: the same face, outfit, product and place from the first frame to the last, with Google tools only.

### Added
- **Cast Lock and the asset vault.** Characters, products, locations and a style bible live in one vault (manifest
  schema 2.0.0; 1.0.0 projects still load). Every reference image needs a SHA-256 receipt that still matches the file
  before it is used, and each shot gets the exact identity text and approved plates for its cast.
- **Face identity gate.** OpenCV YuNet + SFace (Apache-2.0 / MIT weights, pinned by SHA-256) score every keyframe and
  take against the approved anchors. `identity calibrate` fits the threshold from your own photos (zero false accepts,
  at least 95% recall, never below OpenCV's 0.363 floor); anything it cannot score goes to a human. Faces are found
  at several scales, so close-ups and small faces in wide shots are both measured.
- **Chained storyboard and shots (Lane K).** Start keyframes are made shot by shot with Nano Banana, each conditioned
  on the last, and judged by Gate 2A (face, wardrobe, product, location, style) before any video money is spent. Shots
  animate with Gemini Omni 1.2 Flash through the Interactions API, with takes, reshoots with a fix note, a two-reshoot
  cap and last-frame bridging between shots.
- **Lane F: Google Flow through your own Chrome.** A dedicated Chrome profile you sign in to yourself, driven by the
  pinned agent-browser helper (about 16 ms per element lookup). Flow's controls were captured from the live page and
  proven with a real clip. Assisted by default (you press Start generation); auto-submit is opt-in, one at a time and
  at least 20 seconds apart. Challenges (sign-in, captcha, "too quickly") stop the run with a screenshot and are never
  retried; paid 4K upscales are refused.
- **Access lanes, key store and budget.** `connect google` stores an AI Studio key in the OS keychain (masked as
  `...ab12` everywhere), `models list` shows what the key can use, and a per-stage router picks Flow, the key, Vertex
  or a hand-off file and never switches to a paid lane silently. Every paid call reserves budget first (default cap
  $25 per project) and is recorded in an idempotent ledger, so a crash never pays twice.
- **One-line install for non-technical users.** `install.sh` / `install.ps1` bring uv (which brings Python), then
  `agstudio setup` installs the plugin, the face models, the browser helper and a pinned Node runtime. Every download
  comes from an allowlist with a pinned SHA-256. `upgrade`, `uninstall` (dry run first) and `runtimes status|install`.
- **Director workflow.** A stage graph (director, producer or auto approvals) with `stage next` in plain language,
  versioned rough, director and final cuts (J/L-cuts and luma match opt-in), a faceless mode with Ken Burns, a review
  page with copy-paste approve and reshoot commands, a YouTube package, export presets, script import, templates, a
  character library and Gemini TTS voices.
- **Every tool on both surfaces.** One typed function defines each MCP tool and its CLI command (`--json` on all of
  them); a parity test fails if they drift, and `docs/cli.md` is generated from the parser.
- **Retries everywhere.** Errors are classified (RETRYABLE, FIX_INPUT, POLICY, AUTH, QUOTA, UI_CHANGED, CHALLENGE,
  INTERNAL) with full-jitter backoff only where a retry can help, and every failure tells the agent what to do next.

### Verified live on 3 December 2026
- Lane K image and video against the real API: a Nano Banana 2.1 portrait from one reference photo (16 s, $0.0336)
  and a 4-second Omni 1.2 Flash clip from it (39 s, $0.28), both receipted and on the budget ledger.
- Lane F in Flow: an Omni 1.2 Flash avatar clip (15 s, 720p) from a saved avatar plus a studio portrait; every
  second of it passes the calibrated face gate (0.59 to 0.70).
- Identity calibration on real data: 24 frames of one person against 22 different people, including look-alikes:
  zero false accepts, 95.8% recall.

### Reviewed before release
An independent review (Antigravity) and a live end-to-end run found real problems; all were fixed with tests before
this release, the money and file-safety ones mutation-tested:
- a dropped connection or slow poll could pay Google twice for one generation; the studio now recovers the job by
  its id, never resends a billable request blindly, and gives budget back only when Google clearly never took it;
- a crafted shot id could place a Flow download outside the project, and Flow takes skipped the take gates;
- `uninstall --purge-data` accepted any folder named like the studio (now: the default data folder, or a custom one
  carrying the studio's marker; never a symlink or a git repository);
- archive symlink chains, stale extracted runtimes, single-character face calibration, watch-box coordinates,
  stage approvals on unapproved work, faceless projects in every tool, silent or quiet final mixes, and the cast
  gate on vault characters.

### Known limits
- The Batch API path for cheaper keyframes (E19) moves to 0.3.1, after it is tested against the live API.
- The product watch box uses Tier 1 (colour histogram and edge ratio) plus the model judge. The Tier 2 keypoint
  match (ORB/AKAZE) from the design is not in this release.
- Flow accepts new reference images only through your computer's file dialog, so in assisted mode you drop them in;
  auto-submit waits until no files are left to drop.
- Wardrobe, product, location and style on a take are judged on its last frame. Without an API key those checks
  are unscorable and the take goes to a human instead of passing.

### Changed
- Version 0.3.0 across Python, npm, the MCP registry entry and both installers (a test keeps them in step).
- Uninstall only ever deletes a data folder that is provably the studio's.

## [0.2.3] - 2026-12-03

### Fixed
- **Plugin upgrades no longer break Antigravity.** Earlier versions kept the previous plugin as
  `antigravity-studio.bak-<timestamp>` inside `~/.gemini/config/plugins/`. Antigravity loads every folder there that
  has a `plugin.json`, so after an upgrade it mounted the stale backup as a second `studio` MCP server. Backups now go
  to the sibling folder `~/.gemini/config/plugins-backups/` with collision-free names, the install is staged there too,
  and any old `.bak-*` folders left inside `plugins/` are moved out automatically on the next install.
- **Sandboxed hosts get clean answers instead of crashes.** Inside the Gemini app's Task mode, macOS can refuse file
  and process probes with `Operation not permitted`. `studio_doctor` and `studio_record_control` now catch these, still
  return structured JSON, and say which probes were blocked and how to allow them.

### Changed
- CI: pull requests run one fast lane (Linux, Python 3.12); the full macOS, Windows and Linux matrix runs on `main`,
  on manual runs and on PRs labelled `full-ci`. Newer pushes cancel older runs, uv downloads are cached, and every
  job has a 15-minute limit.

### Documentation
- The README now shows the launch video, the Episode 1 walkthrough and the workflow GIFs in a "See it work" section,
  and the architecture, reliability-gate and movie-pipeline diagrams are redrawn to match the project banner
  (sources in `docs/diagrams/src/`).

## [0.2.2] - 2026-12-03

### Fixed
- **`studio_doctor` no longer reports a false negative for the native plugin.**
  `antigravity_mcps_configured["antigravity-studio"]` is now true when the MCP server is configured by the native
  Antigravity plugin (`~/.gemini/config/plugins/antigravity-studio/mcp_config.json`) or by
  `~/.gemini/config/mcp_config.json`. A plugin entry counts only if it is enabled and has a command, and an absolute
  launcher must still exist, so a plugin whose `agstudio` was uninstalled is reported with the exact problem and fix.
  The new `antigravity_studio_mcp` field shows the source (`plugin`, `mcp_config` or both), the plugin path and the
  launcher. Doctor also honours `AGSTUDIO_ANTIGRAVITY_PLUGINS_DIR`, like the installer.
- **Gemini app setup now covers Task mode.** `install-plugin --target gemini-app` prints numbered steps with the
  connector **Description**, and tells you to switch the **Chat | Task** switch to **Task** (**⌘.**) and attach your
  project folder with the **Folders** chip before asking for `studio_doctor`. Chat mode in the Gemini app for Mac is
  cloud-only and never loads Local MCP tools. The bundled skill tells Gemini to send you to Task mode when the tools
  are missing.

- **Windows.** CI now runs the full suite on Windows as well as macOS and Linux (Python 3.11 to 3.13). FFmpeg and
  ffprobe output is decoded as UTF-8 everywhere, so a Hindi file name can no longer crash a render on a Windows
  code page. On Windows, `install-plugin` now prints the Gemini app and Claude Code commands with Windows quoting
  (double quotes) instead of POSIX single quotes, which Windows would not understand. The uvx-cache check that picks the `install-plugin` launcher now recognises Windows paths. The FriBiDi
  hint for Hindi captions includes a Windows recipe (MSYS2), proven in CI.

### Documentation
- A "Where it runs" table in the README and installation guide shows what works on macOS, Windows and Linux. The
  Gemini app's Local MCP connector is Mac-only for now; on Windows the docs point to Antigravity or Claude Code.
- New [Gemini app setup](docs/gemini-app.md) guide: Chat versus Task mode, the full connector walkthrough, upgrades
  for each launcher type, and fixes. README, SETUP.md, installation and troubleshooting pages updated to match.

## [0.2.1] - 2026-12-03

### Changed
- The npm package now ships the full product README (diagrams, install guide for every host, docs links), so the
  npm page matches GitHub and PyPI. A test keeps `npm/README.md` identical to the main README.
- No code changes; the Python package and npm launcher behave exactly as in 0.2.0.

## [0.2.0] - 2026-12-02

### Added
- **Universal distribution.** PyPI package with `agstudio` and `antigravity-studio` console scripts (so
  `uvx antigravity-studio ...` works), the npm launcher `@qualixar/antigravity-studio` (zero dependencies,
  silent stdout, pinned to the same version), `python -m antigravity_studio`, and MCP Registry metadata
  (`server.json`).
- **Native Antigravity plugin** (`plugin/`: `plugin.json`, `mcp_config.json`, skill, director agent), validated
  against Google's published plugin schema, plus `agstudio install-plugin --target antigravity|gemini-app|claude-code|all`
  that writes an absolute launcher for GUI hosts and backs up any previous install.
- **Companion skills:** `agstudio install-skills brief2mp4 brief2motion` from pinned MIT releases with
  traversal-safe extraction; kept across plugin upgrades.
- **Downloads intake:** `studio_watch_downloads` / `agstudio watch-downloads` copies (never moves) new Flow,
  Flow Music, Genie and Stitch exports into `assets/`, skips partial downloads, verifies media, rejects zip-slip,
  writes SHA-256 receipts and an idempotent ledger.
- **9:16 reel engine:** `studio_render_short_reel` / `agstudio render-reel` renders 1080x1920 at 60 fps with a
  split-screen layout, UI-safe captions (Hindi shaped correctly or refused), sidechain-ducked music and two-pass
  -13 LUFS. The avatar voice is never muted or time-stretched.
- **Multi-scene movie engine:** `movie.manifest.json` schema (2-6 character Cast Vault, scenes, up to 30 shots,
  dialogue lines, SFX cues, camera beats), the original `rudra-monsoon-vigilante` template (long 16:9 and short
  9:16) with a copy-paste `PROMPTS.md`, `movie status`, a per-character Cast Vault drift gate, and `movie mix`
  (dialogue and SFX placement, ducked Flow Music stems, visual tail, -14/-13 LUFS, per-language `.srt`).
- **Gate 7 (YPP copyright & originality):** fail-closed scan for franchise IP and unlicensed audio, with
  auditable waivers that need a written reason. `run_all_gates` now reports 7 gates.
- **Desktop launch package:** `studio_export_desktop` / `agstudio export-desktop` packages a verified master,
  thumbnail, captions, `SEO.md` and `PACKAGE.json`, and refuses unverified or tampered masters.
- **Self-provisioning FFmpeg:** depends on `imageio-ffmpeg` (FFmpeg inside the wheel) with an ffprobe-free probe
  fallback, so a plain install works with no Homebrew. The full suite passes on a simulated clean machine.
- Doctor reports version, plugin and Gemini app status, media probe mode and caption-shaping readiness.

### Changed
- MCP tools: 14 -> 22. Gates report schema 1.0.0 -> 1.1.0 (7 gates); older `gates.json` files are treated as stale.
- Binary discovery searches well-known install folders, so MCP servers started by GUI apps find their tools.
- Derived deliverables (reels, movie masters) get receipts in `receipts/derived/`, outside `state.json`, so they
  never invalidate an already-verified brand-film master.

### Fixed
- Manifest path normalisation used `str.lstrip("./")`, which turned `../x` into `x` and `.cast/x` into `cast/x`.
  The schema pattern caught traversal in v0.1, so no path escaped, but the normaliser now strips only literal
  `./` prefixes and the movie schema rejects `..` as well.

## [0.1.0] - 2026-12-01

- First release: Director and Autopilot modes, 14 MCP tools, 6 fail-closed gates, HyperFrames end card and brand
  reveal, two-pass EBU R128 mastering, SHA-256 receipts and resumable state.
