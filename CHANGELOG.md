# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses semantic versioning.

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
