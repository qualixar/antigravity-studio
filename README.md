<p align="center">
  <img src="assets/antigravity-studio-logo.png" alt="Qualixar Antigravity Studio Logo" width="128" height="128" />
</p>

<h1 align="center">Qualixar Antigravity Studio (<code>v0.1.0</code>)</h1>

<p align="center">
  <strong>Human-in-the-loop AI film &amp; brand studio orchestrator for Google Antigravity and Google's Creative Ecosystem.</strong><br/>
  Built by <a href="https://qualixar.com">Qualixar</a> · MIT License · <a href="https://youtube.com/@Qualixar-AI">YouTube (@Qualixar-AI)</a>
</p>

---

## Start in 10 Seconds (Zero Terminal Needed)

You do **not** need to type `git clone` or touch a terminal. Open the **Google Antigravity App** and paste this single sentence:

> **"Install Qualixar Antigravity Studio from `https://github.com/qualixar/antigravity-studio` and start a new Director Mode video project for my brand."**

Antigravity clones the repository, installs `agstudio`, registers the MCP server, and walks you through your entire brand + commercial workflow step by step.

---

## Two Creative Modes: You Decide How Much Control You Want

| Mode | How It Works | Best For |
|---|---|---|
| **Director Mode** *(Default)* | Antigravity pauses after **every image, website, video shot, and music track** so you can inspect the result and give creative direction (*"swap the bag to matte black"*, *"make the piano slower"*) before moving on. Every approval or revision request is cryptographically bound to the exact file hash. | Real brand launches, commercials, and films where your taste drives the cut. |
| **Autopilot Mode** | Runs the entire multi-tool workflow end-to-end without pausing for manual review gates so you get a fast first draft. Switch modes anytime with `studio_set_mode` or `agstudio mode`. | Rapid prototyping and first-pass drafts. |

---

## What `antigravity-studio` Connects

One shared story brief orchestrated across:
- **NotebookLM** — Brand brief, story bible, and research grounding
- **Google Pomelli** — 2K studio product photography
- **Google Stitch** — Brand storefront & web design
- **Google Flow (`Nano Banana Pro` + `Omni 1.2 Flash`)** — Zero-credit reference cast posters + multi-era character-locked video shots
- **DeepMind Project Genie (`Genie 4`)** — Interactive 3D flagship environments exported to video
- **Google Flow Music** — Original bespoke soundtrack generation
- **HyperFrames** — Local HTML/GSAP video assembly, previewing, and mastering

---

## Architecture — One Unified MIT Package

1. **Single MCP Server (`agstudio mcp`)** — 14 typed MCP tools over `stdio` (MCP SDK `>=2.2,<3.0`) with Draft 2020-12 contract validation on manifests, receipts, creative reviews, and gate reports.
2. **Full CLI (`agstudio ...`)** — 100% parity with human-readable output and `--json` machine mode.
3. **Native Antigravity Skills, Agents & Workflows (`.antigravity/` — also bundled in the wheel at `antigravity_studio/antigravity_kit/`)** — Drop-in orchestration so Antigravity drives the entire Google creative stack without drifting.
4. **6 Fail-Closed Mechanical Verification Gates** — Packaged Draft 2020-12 schema contracts, SHA-256 cast reference + 3-keyframe anti-drift strips, seam/black-frame/freeze/HyperFrames-flicker enforcement, exact two-pass EBU R128 `-14.0 LUFS` & strict `dBTP` ceiling, resolution/fps/duration + real visual tail frame checks, and fingerprint-bound `exports/gates.json` + `exports/gates-sheet.jpg`.

---

## All 14 MCP Tools & CLI Equivalents

| MCP Tool | CLI Command | Role |
|---|---|---|
| `studio_doctor` | `agstudio doctor [--json]` | Live-probes Chrome CDP `:9222`, FFmpeg, HyperFrames, Recordly, and MCP config |
| `studio_init` | `agstudio init <dir> [--mode director\|autopilot]` | Scaffolds project with validated `studio.manifest.json` (`director` default) |
| `studio_validate` | `agstudio validate <dir>` | Gate 1: packaged Draft 2020-12 schema + unique paths + runtime budget |
| `studio_status` | `agstudio status <dir>` | SHA-256 verified artifact table, execution mode, review states, drift verdicts & next step |
| `studio_next_step` | `agstudio next <dir>` | Deterministic state-machine next action (enforces Director Mode reviews, drift gate & fresh fingerprint) |
| `studio_review_step` | `agstudio review <dir> ...` | Records SHA-256-bound user approval or creative change request on any asset/stage |
| `studio_set_mode` | `agstudio mode <dir> director\|autopilot` | Switches project execution mode safely (warns on unresolved change requests) |
| `studio_record_receipt` | `agstudio receipt <dir> ...` | Archives append-only versioned SHA-256 receipts (rejects path traversal & unchanged re-receipts) |
| `studio_ingest_downloads` | `agstudio ingest <dir> ...` | Atomically copies browser downloads into canonical slots with SHA-256 lock |
| `studio_check_cast_drift` | `agstudio drift <dir>` | Gate 2: verifies SHA-256 cast refs, extracts 3 keyframes, rejects flat frames, saves strip |
| `studio_render_hyperframes` | `agstudio render-endcard` / `render-brand-reveal` | Deterministic animated endcard (`shot_08`) & Pomelli+Stitch reveal (`shot_07`) |
| `studio_master_av` | `agstudio master <dir>` | Frame-normalized FFmpeg stitch + verified score + two-pass `-14.0 LUFS` |
| `studio_verify_all` | `agstudio verify <dir>` | Runs all 6 fail-closed gates → fingerprint-bound `gates.json` + `gates-sheet.jpg` |
| `studio_record_control` | `agstudio record status\|open\|toggle` | Honest macOS `Recordly.app` controller |

---

## Developer Quick Start (Optional CLI)

```bash
# Prerequisites: Python 3.11+ and FFmpeg (brew install ffmpeg)
bash scripts/setup.sh

# Register as a single MCP server in Antigravity
agy mcp add antigravity-studio agstudio mcp

# Verify tests & lint
uv run ruff check
uv run pytest -v
```

---

Made by **[Qualixar](https://qualixar.com)** — independent AI Reliability Engineering research initiative by Varun Pratap Bhardwaj ([@varunPbhardwaj](https://x.com/varunPbhardwaj) · [YouTube @Qualixar-AI](https://youtube.com/@Qualixar-AI)). MIT License.
