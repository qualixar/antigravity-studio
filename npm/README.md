<p align="center">
  <img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/banner.png" alt="Antigravity Studio: one brief in Google Antigravity or the Gemini app, a verified film, movie or Short out" width="100%">
</p>

<h1 align="center">Antigravity Studio</h1>

<p align="center">
  <b>The verified AI film, movie and Shorts studio for Google Antigravity, the Gemini app, Claude Code and Codex.</b><br>
  One MCP server drives Google Flow, Flow Music, Genie, Stitch and NotebookLM, renders locally with FFmpeg and HyperFrames,
  and refuses to call anything "done" until 7 fail-closed reliability gates pass.
</p>

<p align="center">
  <a href="https://pypi.org/project/antigravity-studio/"><img alt="PyPI" src="https://img.shields.io/pypi/v/antigravity-studio?color=F59E0B&label=pypi"></a>
  <a href="https://www.npmjs.com/package/@qualixar/antigravity-studio"><img alt="npm" src="https://img.shields.io/npm/v/@qualixar/antigravity-studio?color=F59E0B&label=npm"></a>
  <a href="https://github.com/qualixar/antigravity-studio/actions"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/qualixar/antigravity-studio/ci.yml?label=tests"></a>
  <a href="https://github.com/qualixar/antigravity-studio/blob/main/LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-14151E"></a>
  <img alt="90 MCP tools" src="https://img.shields.io/badge/MCP-90%20tools-2563EB">
  <img alt="7 gates" src="https://img.shields.io/badge/reliability-7%20fail--closed%20gates-2E9E4F">
  <img alt="macOS Linux Windows" src="https://img.shields.io/badge/macOS%20%7C%20Linux%20%7C%20Windows-supported-14151E">
</p>

<p align="center">
  <a href="#install-in-one-minute">Install</a> ·
  <a href="#made-with-antigravity-studio">Made with it</a> ·
  <a href="#what-you-can-make">What you can make</a> ·
  <a href="#the-creative-hub">Creative hub</a> ·
  <a href="#the-7-reliability-gates">7 gates</a> ·
  <a href="#movie-engine-agstudio-movie">Movie engine</a> ·
  <a href="#shorts--reels">Shorts</a> ·
  <a href="#mcp-tools">All tools</a> ·
  <a href="#see-it-work">Watch</a> ·
  <a href="https://github.com/qualixar/antigravity-studio/tree/main/docs">Docs</a> ·
  <a href="https://qualixar.com/products/antigravity-studio">Product page</a>
</p>

---

AI video tools are good at making one beautiful clip. They are bad at the other 90% of a film: keeping the same
face and wardrobe across 30 shots, placing dialogue in two languages, mixing music under a voice without burying
it, hitting broadcast loudness, avoiding a copyright strike, and proving any of it. Antigravity Studio is that
other 90%. Your agent (Antigravity, Gemini or Claude) does the creative direction; the studio keeps state on disk,
hashes every artifact, and checks the result mechanically. This is AI Reliability Engineering applied to film:
the agent never grades its own homework.

## Made with Antigravity Studio

These loops come from *Rural Ragnarok*, a 78-second short film made with this studio for
[Episode 2 on YouTube](https://www.youtube.com/watch?v=FXMymsgAOsU), where the whole film is built shot by shot. The gates did not wave it through. Across the film's ten keyframe
reports, the vision rubric failed five on style, location or wardrobe. The face check passed none on its own: this
cast was never calibrated, so it marked every face `UNSCORABLE` and sent it to a person instead of guessing. When a
stray Roman gladiator turned up in one clip, it was caught in frame review and the shot was reshot.

<table>
  <tr>
    <td width="50%"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/film/transformation.gif" alt="A sweet-shop cook turns green mid-scene" width="100%"></td>
    <td width="50%"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/film/lightning.gif" alt="A villager raises a hammer as lightning strikes behind him" width="100%"></td>
  </tr>
  <tr>
    <td width="50%"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/film/clash.gif" alt="Hammer meets fist in a mud wrestling pit, clods flying" width="100%"></td>
    <td width="50%"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/film/jalebi-ending.gif" alt="The two fighters share tea and jalebi at the end" width="100%"></td>
  </tr>
</table>

<p align="center"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/docs/diagrams/architecture.png" alt="Antigravity Studio architecture: hosts, MCP server, engines, reliability layer, local media and Google tools" width="100%"></p>

## See it work

<table align="center">
  <tr>
    <td align="center" width="50%">
      <a href="https://github.com/qualixar/antigravity-studio/releases/download/v0.1.0/antigravity-studio-launch-1080p60.mp4"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/launch-demo.webp" width="100%" alt="54-second launch video: one brief, Google's creative tools, one finished commercial"></a><br>
      <b><a href="https://github.com/qualixar/antigravity-studio/releases/download/v0.1.0/antigravity-studio-launch-1080p60.mp4">&#9654; Launch video (54 s, 1080p60)</a></b><br>
      <sub>One brief in, a finished commercial out &middot; <a href="https://github.com/qualixar/antigravity-studio/releases/download/v0.1.0/antigravity-studio-launch-720p.mp4">720p</a></sub>
    </td>
    <td align="center" width="50%">
      <a href="https://youtu.be/DeZQVBWT-8I"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/yt-ep1-thumb.png" width="100%" alt="Episode 1 on YouTube: Google Antigravity turned one brief into a 60-second ad"></a><br>
      <b><a href="https://youtu.be/DeZQVBWT-8I">&#9654; Episode 1 on YouTube (8m48s)</a></b><br>
      <sub>The full live run, step by step</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="https://www.youtube.com/watch?v=FXMymsgAOsU"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/yt-ep2-thumb.jpg" width="100%" alt="Episode 2 on YouTube: one sentence, an 18-shot AI movie with the same faces in every shot"></a><br>
      <b><a href="https://www.youtube.com/watch?v=FXMymsgAOsU">&#9654; Episode 2 on YouTube: an 18-shot AI movie</a></b><br>
      <sub>One sentence in, 18 shots out, the same faces throughout</sub>
    </td>
    <td align="center" width="50%">
      <a href="https://www.youtube.com/watch?v=FXMymsgAOsU"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/film/lightning.gif" width="100%" alt="A shot from Rural Ragnarok, the film made in Episode 2"></a><br>
      <b><a href="#made-with-antigravity-studio">Rural Ragnarok, made with the studio</a></b><br>
      <sub>Google Antigravity, Claude, Flow and Gemini</sub>
    </td>
  </tr>
</table>

<table align="center">
  <tr>
    <td align="center" width="50%"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/demos/demo-pomelli-handsfree.gif" width="100%" alt="Pomelli studio stills driven from Antigravity"><br><sub><b>1.</b> Studio product stills (Pomelli)</sub></td>
    <td align="center" width="50%"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/demos/demo-flow-cast-lock.gif" width="100%" alt="Cast lock and multi-era shots in Google Flow"><br><sub><b>2.</b> Cast lock and multi-era shots (Flow)</sub></td>
  </tr>
  <tr>
    <td align="center" width="50%"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/demos/demo-genie4-3d.gif" width="100%" alt="Explorable 3D store in Project Genie"><br><sub><b>3.</b> Explorable 3D world (Genie)</sub></td>
    <td align="center" width="50%"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/assets/demos/demo-kairo-commercial.gif" width="100%" alt="Final commercial assembled locally"><br><sub><b>4.</b> Local edit, mix and master, then the 7 gates</sub></td>
  </tr>
</table>

## Install in one minute

### Try it locally first (no Google account needed)

With only [uv](https://docs.astral.sh/uv/getting-started/installation/) installed:

```bash
uvx --from antigravity-studio agstudio doctor
uvx --from antigravity-studio agstudio demo --out-dir demo-film
uvx --from antigravity-studio agstudio movie init my-film && uvx --from antigravity-studio agstudio movie validate my-film
```

`doctor` checks the runtime, using the FFmpeg bundled with the package. `demo` makes a 20-second film from
placeholder stills on your computer, at no cost, and writes a SHA-256 receipt for every clip in
`demo-film/receipts/`. `movie init` scaffolds the sample movie project, and `movie validate` checks its manifest.
On a Mac with an empty cache, the first command downloaded everything and finished in 13 seconds; the demo took 7.
Generating real shots is the part that needs Google's tools.

### For everyone (one line to your AI agent)

Open Claude Code or Google Antigravity and paste this one line:

```text
Install Antigravity Studio for me: follow https://github.com/qualixar/antigravity-studio/blob/main/SETUP.md exactly, then run agstudio setup and walk me through it.
```

The agent installs the studio, asks you a few plain questions and checks that everything works.

Prefer to install it yourself? These installers need nothing pre-installed, run inside your own user folder and
never ask for an administrator password. macOS and Linux:

```bash
curl -LsSf https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.ps1 | iex
```

**Privacy:** no telemetry. Your Google API key is kept in your operating system's keychain, and your Google login
stays in your own browser. Hindi quick start: [docs/quickstart-hi.md](https://github.com/qualixar/antigravity-studio/blob/main/docs/quickstart-hi.md).

### With uv (for developers)

You need nothing pre-installed except [uv](https://docs.astral.sh/uv/getting-started/installation/) (`brew install uv`,
or `winget install astral-sh.uv`). FFmpeg comes **bundled** with the package, so there is no Homebrew step and
nothing changes on your system.

### Where it runs

| | macOS | Windows | Linux |
|---|---|---|---|
| Studio engine, CLI and MCP server (FFmpeg bundled) | Yes | Yes | Yes |
| Google Antigravity plugin (App, IDE, CLI) | Yes | Yes | Yes |
| Claude Code, Cursor and any other MCP client | Yes | Yes | Yes |
| Gemini app Local MCP connector | Yes, in Task mode | Not yet: the Windows app's Task mode has no Local MCP connector (December 2026) | No desktop app |
| Hindi and other Indic captions | `brew install fribidi` | FriBiDi from MSYS2 on PATH | `sudo apt install libfribidi0` |
| Recordly screen-recording control | Yes | No | No |

Every release is tested on macOS, Windows and Linux with Python 3.11 to 3.13. On Windows or Linux, use Google
Antigravity or Claude Code; the studio, its tools and its gates are the same everywhere.

**Not technical?** Use the one-line prompt at the top of this section.

### Google Antigravity (native plugin: skill + director agent + MCP)

```bash
uvx antigravity-studio install-plugin --target antigravity
```

Restart Antigravity, then ask: *"Run studio_doctor."* The installer writes an absolute launcher, so the
Antigravity App finds the server even though GUI apps start with a minimal PATH.

### Gemini app (macOS)

The Gemini app for Mac can run local MCP servers. On Windows, use Antigravity or Claude Code until the Windows app
offers Local MCP.

```bash
uvx antigravity-studio install-plugin --target gemini-app
```

It prints the exact **Name**, **Description**, **Command** and the Skill file to paste into the Gemini app.

1. **Local MCP:** Customise (left sidebar) → Connectors → + Custom → Local MCP. Paste the Name, Description and Command.
2. **Skill (optional):** Customise → Skills → add the printed `SKILL.md`.
3. **Switch to Task mode.** Under the "Ask Gemini" box, flip **Chat | Task** to **Task** (or press **⌘.**).
   Chat mode runs in the cloud and never loads Local MCP tools.
4. **Attach your project folder** with the **Folders** chip, then ask: *"Run studio_doctor."*

Full walkthrough, upgrades and fixes: [Gemini app setup](https://github.com/qualixar/antigravity-studio/blob/main/docs/gemini-app.md).
The Local MCP connector and Task mode were tested on the Mac app in December 2026; Google's public docs currently
cover Skills on Mac and remote connectors on the web, so labels can vary by app version.

### Claude Code (plugin)

```bash
claude plugin marketplace add qualixar/antigravity-studio
claude plugin install antigravity-studio@antigravity-studio
```

The plugin brings the MCP server, six skills (`antigravity-studio`, `studio-film`, `studio-short`, `studio-brand`,
`studio-cast-lock`, `studio-setup`), three agents (`studio-director`, `cast-guardian`, `reliability-gatekeeper`)
and the `studio`, `studio-status`, `studio-doctor` and `studio-verify` commands (in Claude Code
`/antigravity-studio:studio` and so on). It starts the server with
`uvx`, so install uv first. If you connected the studio earlier with `claude mcp add`, run
`claude mcp remove antigravity-studio` so the tools are not listed twice.

### Codex (plugin)

```bash
codex plugin marketplace add qualixar/antigravity-studio
codex plugin add antigravity-studio@antigravity-studio
```

Codex plugins carry skills and MCP servers, so the agents and commands arrive as skills; Codex lists them as
`antigravity-studio:studio-film`, `antigravity-studio:studio-director`, `antigravity-studio:studio-verify` and so on. The Antigravity plugin
(`agstudio install-plugin --target antigravity`) has the same skills and agents; its slash commands are skills too
(`/studio`, `/studio-verify`).

### Any MCP client (Cursor, Windsurf, Claude Desktop, custom agents)

```json
{ "mcpServers": { "antigravity-studio": { "command": "uvx", "args": ["--from", "antigravity-studio", "agstudio", "mcp"] } } }
```

or with Node: `"command": "npx", "args": ["-y", "@qualixar/antigravity-studio", "mcp"]`.
The server writes nothing but JSON-RPC to stdout (tested on every build).

## What you can make

| You ask for | Pipeline | What you get |
|---|---|---|
| A 60-second brand film or ad | `studio_init` → `studio_next_step` loop → `studio_master_av` → `studio_verify_all` | Research brief, product stills, storefront, locked cast, shots, score, a -14 LUFS master and a gate report |
| A multi-character movie in English and Hindi | `agstudio movie init` → `PROMPTS.md` → shots → `cast-check` → `mix` | Up to 30 shots, 2–6 locked characters, dialogue + SFX + ducked music, per-language `.srt`, a visual tail |
| A YouTube Short / Instagram Reel | `agstudio render-reel` | 1080×1920 at 60 fps, avatar on the bottom, motion graphics on top, UI-safe captions, -13 LUFS |
| A ready-to-upload package | `agstudio export-desktop` | `~/Desktop/<project>-Launch-Package/` with master, thumbnail, captions, `SEO.md`, `PACKAGE.json` |

Director Mode (default) pauses after every artifact for your approval or creative direction, and approvals are
bound to the file's SHA-256, so a regenerated file needs a fresh approval. Autopilot runs end to end and still
enforces every gate.

## The creative hub

Antigravity Studio connects your agent to each tool through the most reliable path that exists today, and says so.

| Tool | How the studio uses it | Connection |
|---|---|---|
| **Google Stitch** | UI and storefront designs for brand films | Google's official Stitch MCP (`stitch.googleapis.com/mcp`, API key) alongside this server |
| **NotebookLM / Gemini Notebook** | Research brief and story bible | Google's official Notebook MCP (public preview, `notebook.googleapis.com/mcp`) or the web app |
| **Google Flow** | Character posters and shots (with Ingredients) | You generate in the browser; `studio_watch_downloads` ingests and verifies the files |
| **Flow Music** | Original score and stems | Browser → Downloads intake; stems are declared licensed sources for Gate 7 |
| **Project Genie** | Explorable 3D world plates | Browser → Downloads intake (`genie` in the filename) |
| **Pomelli** | Brand DNA and studio product stills | Browser → Downloads intake |
| **HyperFrames + FFmpeg** | Brand reveal, end card, normalising, mixing, mastering | Local and deterministic; FFmpeg bundled |
| **brief2mp4** (Qualixar) | Motion graphics, kinetic type, 3D product shots for the top half of a Short | `agstudio install-skills brief2mp4` |
| **brief2motion** (Qualixar) | Motion websites and scroll stories, handed to brief2mp4 for video | `agstudio install-skills brief2motion` |
| **SuperLocalMemory** (Qualixar) | One memory shared by Antigravity, Gemini and Claude sessions | [superlocalmemory.com](https://superlocalmemory.com) |

Flow, Flow Music, Genie and Pomelli have no public API today, so the studio never scrapes them and never touches a
login or CAPTCHA. You click Generate; the studio does everything before and after. Companion skills come from
pinned, MIT-licensed GitHub releases, extracted with path-traversal checks, licence files included.

```bash
agstudio install-skills brief2mp4 brief2motion --target antigravity    # or claude-code, or gemini-app (zip for upload)
```

## The 7 reliability gates

<p align="center"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/docs/diagrams/reliability-gates.png" alt="The 7 fail-closed reliability gates" width="100%"></p>

Every gate runs on files on disk and fails closed: a missing measurement is a failure, not a pass.

| Gate | Checks | Fails when |
|---|---|---|
| 1 · Contract | Manifest against a Draft 2020-12 schema, unique safe paths, runtime budget | Any schema or path violation, duration off target |
| 2 · Cast drift | SHA-256-verified references, 3 keyframes per shot, palette coherence, per-character contact strips | Missing receipt, flat frame, abrupt discontinuity, drift below threshold |
| 3 · Seams & flicker | Black frames, unintended freezes, shot boundaries, HyperFrames hide-before-entrance race | Black > 0.5 s, freeze before the end card, blank seam |
| 4 · Loudness | EBU R128 integrated loudness and true peak | Outside target ± 1 LU, true peak above ceiling |
| 5 · Duration & tail | Resolution, fps, durations, real frames inside the visual tail | Spec mismatch, blank tail |
| 6 · Evidence sheet | Contact sheet of every shot, hashed into the report | Any shot missing |
| 7 · Copyright & originality | Franchise IP (Batman, Superman, Joker, Marvel, Avengers, Spider-Man, Disney, Star Wars and more) in titles, prompts, dialogue and SEO text; audio sources and rip markers | Any franchise term, an audio file without a licensed origin |

`exports/gates.json` is bound to a SHA-256 fingerprint of every input, so editing anything afterwards marks the
report stale. Gate 7 is a mechanical pre-flight scan; it is not legal advice and it is not YouTube Content ID.

## Movie engine (`agstudio movie`)

<p align="center"><img src="https://raw.githubusercontent.com/qualixar/antigravity-studio/main/docs/diagrams/movie-pipeline.png" alt="Movie pipeline: init, generate, intake, cast-check, mix" width="100%"></p>

```bash
agstudio movie init ~/Movies/rudra                  # long, 16:9; add --format short for a 9:16 cut
agstudio movie status ~/Movies/rudra                # what exists, what is verified, the next action
agstudio watch-downloads ~/Movies/rudra             # after each Flow / Flow Music download
agstudio ingest ~/Movies/rudra --source ~/Movies/rudra/assets/flow/clip.mp4 --id shot_01 --stage shot \
  --tool google_flow --model omni-flash --dest shots/shot_01.mp4
agstudio movie cast-check ~/Movies/rudra            # per-character drift strips across every shot
agstudio movie mix ~/Movies/rudra                   # -14 LUFS long / -13 LUFS short, captions per language
agstudio export-desktop ~/Movies/rudra
```

The built-in template, **RUDRA: Monsoon Vigilante**, is an original Indian sci-fi story written for this project:
flooded Mumbai in 2047, a power-line technician in a storm-drinking harness, an honest flood-unit inspector, a
retired hydro-engineer and a water-cartel boss. It ships with four Cast Vault characters (wardrobe invariants plus
en-IN and Hindi voice profiles), four scenes, eight shots with timed beats and quoted lines, SFX cues, a Flow
Music brief, and a `PROMPTS.md` you can paste straight into Flow. Every prompt is self-contained and ends with an
Avoid list (no on-screen text, no emblems, no franchise costumes).

The mix keeps each shot's native lip-synced audio, places external dialogue and SFX at exact timeline positions,
ducks music under the dialogue bus with a sidechain compressor, holds the last frame for the visual tail, and
verifies duration, loudness and that dialogue is still audible before writing a receipt.

## Shorts & Reels

```bash
agstudio render-reel my-project --avatar avatar/take3.mp4 --top motion/explainer.mp4 \
  --captions captions/reel.srt --music audio/theme.wav
```

- 1080×1920, 60 fps, avatar on the bottom half, motion graphics (video or image) on the top half.
- Captions are rendered as images, so they work on any FFmpeg build, inside the area that Shorts, Reels and
  TikTok chrome never covers. Hindi and other Indic scripts are shaped correctly, or the render refuses with an
  install hint. It never ships broken glyphs.
- The avatar's native voice is mapped at unity gain and is never muted, replaced or time-stretched; a clip
  without audio is refused. Music is sidechain-ducked under the voice, then the mix is two-pass normalised to
  -13 LUFS with a -1 dBTP ceiling.

<a id="all-90-mcp-tools"></a>

## MCP tools

Every tool is also an `agstudio` command, and every command takes `--json` for scripts and agents. The full, generated list of commands and options is in [docs/cli.md](https://github.com/qualixar/antigravity-studio/blob/main/docs/cli.md). The table below covers the hand-written core tools; the production tools (Cast Lock, lanes, Faceless mode, takes, cuts) are listed by area in [docs/mcp-tools.md](https://github.com/qualixar/antigravity-studio/blob/main/docs/mcp-tools.md). `agstudio mcp --list-profiles` prints the current count.

**Tool profiles.** Every tool schema costs your host context before any work starts, so the server can list a slice instead: `agstudio mcp --profile core` lists 21 tools rather than 90, and three catalog tools (`studio_tools_find`, `studio_tool_schema`, `studio_tool_call`) still reach every other tool with the same argument checks, approvals and gates. Profiles are `all` (the default), `core`, `short`, `brand` and `film` (a film uses nearly every tool, so `film` lists them all); combine them with commas, or set `AGSTUDIO_MCP_PROFILE`. `agstudio install-plugin --profile core` writes the choice into the Antigravity, Gemini app or Claude Code setup. Profiles change only the MCP list, never the CLI, and they do not change how much you approve: that is Director mode (the default) and Flow's assisted mode. Details: [docs/mcp-tools.md](https://github.com/qualixar/antigravity-studio/blob/main/docs/mcp-tools.md#tool-profiles).

| Tool | CLI | Purpose |
|---|---|---|
| `studio_doctor` | `agstudio doctor` | FFmpeg (bundled or system), caption shaping, Chrome CDP, plugin and Gemini app status |
| `studio_init` / `studio_validate` | `init` / `validate` | Scaffold and validate a brand-film project |
| `studio_status` / `studio_next_step` | `status` / `next` | Verified progress and the deterministic next step |
| `studio_record_receipt` / `studio_ingest_downloads` | `receipt` / `ingest` | SHA-256 receipts; atomic ingest into a manifest slot |
| `studio_review_step` / `studio_set_mode` | `review` / `mode` | Director Mode approvals and feedback; switch modes |
| `studio_check_cast_drift` | `drift` | Gate 2 for brand films |
| `studio_render_hyperframes` | `render-endcard` / `render-brand-reveal` | Deterministic end card and brand reveal |
| `studio_master_av` / `studio_verify_all` | `master` / `verify` | Two-pass -14 LUFS master; all 7 gates |
| `studio_record_control` | `record` | macOS Recordly screen-recording control |
| `studio_verify_copyright` | `verify-copyright` | Gate 7 on its own |
| `studio_watch_downloads` | `watch-downloads` | Flow / Flow Music / Genie / Stitch intake (copy, verify, receipt) |
| `studio_render_short_reel` | `render-reel` | 9:16 Short/Reel engine |
| `studio_export_desktop` | `export-desktop` | Verified launch package on the Desktop |
| `studio_movie_init` / `studio_movie_status` | `movie init` / `movie status` | Multi-character movie projects |
| `studio_movie_cast_check` / `studio_movie_mix` | `movie cast-check` / `movie mix` | Cast Vault drift gate; final movie mix |
| — | `install-plugin` / `install-skills` | Antigravity plugin, Gemini app, Claude Code and Codex setup; companion skills |

## What it guarantees, and what it doesn't

It guarantees that every artifact it reports was hashed, every gate result came from a measurement, loudness and
durations match the manifest, the avatar voice was not altered, and an exported package matches a fresh
verification.

Faces are checked in two separate places. **Gate 2** (`drift`, `movie cast-check`) is the continuity gate: it
checks that references are hashed and not blank, fails a shot whose reference palette coherence is below 0.45, and
builds per-character contact strips for a person to judge. Gate 2 does not recognise faces. **Cast Lock's face
judgement** (Gate 2A on keyframes, and on the frames sampled from every take) does. OpenCV YuNet finds the faces
and SFace compares each one with the character's approved anchor faces by cosine similarity, on your computer. A
face passes only if its score reaches the threshold tau and, when the cast has more than one character, beats its
closest rival by the margin delta. Tau never goes below 0.363, OpenCV's published SFace threshold.
`agstudio identity calibrate` can raise it for your cast from at least 20 same-person and 20 different-person
samples, and the calibration counts only if it reaches zero false accepts and 95% recall. Until it does, and
whenever the models are missing, no usable face is found (under 40 px or a weak detection) or a character has no
anchors, the face result is `UNSCORABLE`: the shot goes to a person with the reason and the frames, and it is never
passed. Wardrobe, product, location and style are judged separately by a vision model against a written rubric,
which needs a Google AI Studio key. Details: [docs/cast-lock.md](https://github.com/qualixar/antigravity-studio/blob/main/docs/cast-lock.md).

It does not clear rights (Gate 7 is a pre-flight scan), and it does not generate video itself. Generation happens
in Google's tools under your own account and plan.

## Documentation

| Guide | |
|---|---|
| [Getting started](https://github.com/qualixar/antigravity-studio/blob/main/docs/getting-started.md) | First Short, movie or brand film in ten minutes |
| [Installation by host](https://github.com/qualixar/antigravity-studio/blob/main/docs/installation.md) | Antigravity, Gemini app, Claude Code, any MCP client |
| [Gemini app setup](https://github.com/qualixar/antigravity-studio/blob/main/docs/gemini-app.md) | Local MCP connector, Task mode, Folders, upgrades and fixes on Mac |
| [Creative hub](https://github.com/qualixar/antigravity-studio/blob/main/docs/creative-hub.md) | Stitch and NotebookLM MCPs, Downloads intake, brief2mp4, brief2motion |
| [Reliability gates](https://github.com/qualixar/antigravity-studio/blob/main/docs/reliability-gates.md) | Every check, threshold and how to fix a FAIL |
| [Movie engine](https://github.com/qualixar/antigravity-studio/blob/main/docs/movie-engine.md) | Full `movie.manifest.json` reference |
| [Shorts and Reels](https://github.com/qualixar/antigravity-studio/blob/main/docs/shorts-and-reels.md) | Layout, safe zones, voice rules |
| [MCP tools and CLI](https://github.com/qualixar/antigravity-studio/blob/main/docs/mcp-tools.md) | Every tool with parameters |
| [Command reference](https://github.com/qualixar/antigravity-studio/blob/main/docs/cli.md) | Every `agstudio` command, with `--json` output and error classes |
| [Cast Lock](https://github.com/qualixar/antigravity-studio/blob/main/docs/cast-lock.md) | How faces, clothes and places stay the same, and what UNSCORABLE means |
| [Access lanes](https://github.com/qualixar/antigravity-studio/blob/main/docs/access-lanes.md) | Flow, API key, hand-off; what a free key covers; spend cap |
| [Lane F browser](https://github.com/qualixar/antigravity-studio/blob/main/docs/browser.md) | The studio Chrome profile, assisted mode and challenges |
| [Automation](https://github.com/qualixar/antigravity-studio/blob/main/docs/automation.md) | n8n, Make, Zapier and shell scripts with `--json` |
| [Hindi quick start](https://github.com/qualixar/antigravity-studio/blob/main/docs/quickstart-hi.md) | हिंदी में जल्दी शुरुआत |
| [Architecture](https://github.com/qualixar/antigravity-studio/blob/main/docs/architecture.md) | State, receipts, fingerprints, modules |
| [Troubleshooting](https://github.com/qualixar/antigravity-studio/blob/main/docs/troubleshooting.md) | Fixes for common failures |

Project policies: [Security](https://github.com/qualixar/antigravity-studio/blob/main/SECURITY.md) ·
[Contributing](https://github.com/qualixar/antigravity-studio/blob/main/CONTRIBUTING.md) ·
[Code of conduct](https://github.com/qualixar/antigravity-studio/blob/main/CODE_OF_CONDUCT.md) ·
[Changelog](https://github.com/qualixar/antigravity-studio/blob/main/CHANGELOG.md) ·
[Cite this project](https://github.com/qualixar/antigravity-studio/blob/main/CITATION.cff)

## FAQ

**Do I need to install FFmpeg?** No. The package depends on `imageio-ffmpeg`, which ships an FFmpeg binary inside
its wheel. If `ffprobe` is missing, the studio reads stream facts from FFmpeg directly. A system FFmpeg is used
when present. `agstudio doctor` shows which one is active.

**Does it use my Gemini API key or cost money?** The studio itself makes no paid API calls. Google's official
Stitch MCP needs a Stitch API key; Flow, Flow Music and Genie run under your own Google plan in the browser.

**Hindi captions look wrong.** Run `agstudio doctor`. Complex-script captions need FriBiDi (`brew install fribidi`
on macOS, `sudo apt install libfribidi0` on Ubuntu, FriBiDi from MSYS2 on Windows). The reel engine refuses to render rather than ship broken text.

**Can I use my own story instead of Rudra?** Yes. Edit `movie.manifest.json` (2–6 characters, up to 30 shots) and
run `agstudio movie validate`.

**Where is my data?** On your disk, in the project folder. Nothing is uploaded by the studio.

## Development

```bash
git clone https://github.com/qualixar/antigravity-studio && cd antigravity-studio
uv sync --extra dev
uv run pytest            # full suite, incl. real FFmpeg renders, MCP stdio and the npm launcher
uv run ruff check src tests
node npm/bin/antigravity-studio.js doctor --json
```

Contributions are welcome: read [CONTRIBUTING.md](https://github.com/qualixar/antigravity-studio/blob/main/CONTRIBUTING.md) first.

<p align="center">
  <a href="https://github.com/qualixar/antigravity-studio/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/qualixar/antigravity-studio?style=social"></a><br>
  <b>Found it useful? <a href="https://github.com/qualixar/antigravity-studio">Star qualixar/antigravity-studio</a></b> and subscribe on
  <a href="https://youtube.com/@Qualixar-AI">YouTube (@Qualixar-AI)</a> for the build episodes.
</p>

---

<p align="center">
  Built by <a href="https://qualixar.com"><b>Qualixar</b></a>, the independent AI Reliability Engineering research initiative of
  Varun Pratap Bhardwaj (<a href="https://x.com/varunPbhardwaj">@varunPbhardwaj</a>) · MIT License<br>
  <sub>Antigravity Studio is an independent open-source project. It is not affiliated with, endorsed by, or sponsored by Google.
  Google, Antigravity, Gemini, Flow, Stitch, NotebookLM and Genie are trademarks of Google LLC.</sub>
</p>

<!-- mcp-name: io.github.qualixar/antigravity-studio -->
