<p align="center">
  <img src="assets/banner.png" alt="Qualixar Antigravity Studio: one plain-English brief in Google Antigravity, full brand & 60s commercial out" width="100%">
</p>

<h1 align="center">Qualixar Antigravity Studio</h1>

<p align="center">
  <b>Human-in-the-loop AI film &amp; brand studio orchestrator for Google Antigravity and Google's Creative Ecosystem.</b><br>
  One brief in → studio photography (Pomelli) · storefront website (Stitch) · zero-credit cast posters (Nano Banana Pro) · character-locked multi-era video (Google Flow / Omni 1.2 Flash) · 3D flagship world (Project Genie 4) · bespoke score (Flow Music) · local edit &amp; mastering (HyperFrames) — with <b>Director Mode</b> review at every step.
</p>

<p align="center">
  <a href="https://github.com/qualixar/antigravity-studio/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/qualixar/antigravity-studio?style=flat&color=F59E0B"></a>
  <a href="https://github.com/qualixar/antigravity-studio/releases/tag/v0.1.0"><img alt="Release" src="https://img.shields.io/badge/release-v0.1.0-F59E0B"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-14151E"></a>
  <img alt="macOS | Windows | Linux" src="https://img.shields.io/badge/macOS%20%7C%20Windows%20%7C%20Linux-supported-14151E">
  <img alt="Google Antigravity MCP" src="https://img.shields.io/badge/Google%20Antigravity-14%20MCP%20Tools-2563EB">
  <img alt="Modes" src="https://img.shields.io/badge/Modes-Director%20%2B%20Autopilot-2E9E4F">
</p>

<p align="center">
  <a href="https://qualixar.com/products/antigravity-studio">Product Page (qualixar.com)</a> ·
  <a href="#launch-video--full-episode">Launch Video</a> ·
  <a href="#quick-start-zero-terminal-needed">Quick start</a> ·
  <a href="#director-mode-vs-autopilot-mode">Director Mode</a> ·
  <a href="#live-ecosystem-workflow">Live GIFs</a> ·
  <a href="#all-14-mcp-tools--cli-equivalents">14 MCP Tools</a> ·
  <a href="#6-fail-closed-verification-gates">Verification Gates</a> ·
  <a href="#faq">FAQ</a>
</p>

<p align="center">
  ⭐ <b>Free and MIT. If Antigravity Studio helps you direct an AI film, brand launch, or commercial, <a href="https://github.com/qualixar/antigravity-studio">star the repo</a></b> — it is how other Google Antigravity creators and builders find it.
</p>

---

## Launch Video & Full Episode

Watch the **54-second end-to-end launch trailer** (with Director Mode fix, MCP + CLI architecture, and finished 60s commercial) or the **full 8m48s walkthrough on YouTube**:

<table align="center">
  <tr>
    <td align="center" width="50%">
      <a href="https://github.com/qualixar/antigravity-studio/releases/download/v0.1.0/antigravity-studio-launch-1080p60.mp4"><img src="assets/launch-demo.webp" width="420" alt="54-second Launch Video: One Brief, 7 Google AI Tools, 60 Min to 1 Commercial"></a><br>
      <b><a href="https://github.com/qualixar/antigravity-studio/releases/download/v0.1.0/antigravity-studio-launch-1080p60.mp4">▶ Watch 54s Product Launch Video (1080p60 MP4)</a></b><br>
      <sub>Brief → 7 Google AI tools → Architecture → 60s Ad → Install (<a href="https://github.com/qualixar/antigravity-studio/releases/download/v0.1.0/antigravity-studio-launch-720p.mp4">720p fast stream</a>)</sub>
    </td>
    <td align="center" width="50%">
      <a href="https://youtu.be/DeZQVBWT-8I"><img src="assets/yt-ep1-thumb.png" width="420" alt="Full Episode 1 Walkthrough: Google Antigravity Turned One Brief Into a 60-Second Ad"></a><br>
      <b><a href="https://youtu.be/DeZQVBWT-8I">▶ Watch Full 8m48s Walkthrough on YouTube</a></b><br>
      <sub>Live demo, Stitch wrong-bag fix, cast lock, Genie 4, Flow Music &amp; full 60s KAIRO ad</sub>
    </td>
  </tr>
</table>

---

## Quick Start (Zero Terminal Needed)

**Fastest way (recommended for creators & non-technical users):** Open the **Google Antigravity App** — do **not** open a terminal or type `git clone` — and paste this single sentence:

> **Set up Qualixar Antigravity Studio from `https://github.com/qualixar/antigravity-studio` by following its SETUP.md, and start a new Director Mode project for my brand.**

Antigravity reads [SETUP.md](SETUP.md), checks Python & FFmpeg, installs `agstudio`, registers all 14 MCP tools, and launches your first studio project interactively.

<details>
<summary><b>Or install via CLI (Developers)</b></summary>

```bash
git clone https://github.com/qualixar/antigravity-studio.git
cd antigravity-studio
bash scripts/setup.sh
agy mcp add antigravity-studio agstudio mcp
agstudio doctor --json
```

**Requirements:** Python 3.11+, FFmpeg (`brew install ffmpeg` / `sudo apt install ffmpeg` / `winget install Gyan.FFmpeg`). Optional: Google Chrome with Remote Debugging (`chrome://inspect/#remote-debugging` on `127.0.0.1:9222`) and `hyperframes`.

</details>

---

## Director Mode vs Autopilot Mode

AI creative tools still make mistakes — a website generator puts the wrong bag on your homepage, a video model shifts a product clasp, or a soundtrack feels too fast. **Antigravity Studio** puts you in the director's chair by default:

| Mode | How It Works | When to Use It |
|---|---|---|
| **🎬 Director Mode** *(Default)* | Antigravity **pauses after every image, website, video shot, and music track** and asks for your review inside the chat. Type plain-English feedback (*"swap the brown weekender to matte black"*, *"slow the piano down"*) and Antigravity revises that exact asset before moving forward. Every review is SHA-256 bound to the exact file version. | **Professional client work, brand launches, and commercials** where your taste drives every frame. |
| **⚡ Autopilot Mode** | Runs the entire multi-tool brand & commercial workflow end-to-end without pausing for manual review gates. Switch anytime via `studio_set_mode` or by asking Antigravity in chat. | Fast first drafts, rapid concept exploration, and mood tests. |

---

## Live Ecosystem Workflow

Real unedited captures of Google Antigravity driving Google's creative tools hands-free from one shared `studio.manifest.json`:

<table align="center">
  <tr>
    <td align="center" width="50%">
      <img src="assets/demos/demo-pomelli-handsfree.gif" width="420" alt="Hands-off Google Pomelli Photoshoot driven by Antigravity"><br>
      <b>1. Hands-Off 2K Studio Photography (Pomelli)</b><br>
      <sub>Antigravity opens Pomelli, picks widescreen hero mode, and shoots studio product stills</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/demos/demo-flow-cast-lock.gif" width="420" alt="Zero-credit Nano Banana Pro cast lock + Omni 1.2 Flash Ingredients video"><br>
      <b>2. Zero-Credit Cast Lock + Multi-Era Video (Flow)</b><br>
      <sub>Lock actors &amp; hero prop in Image mode (0 credits), then pin all 3 into Omni 1.2 Flash Ingredients</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="assets/demos/demo-genie4-3d.gif" width="420" alt="DeepMind Project Genie 4 real-time 3D flagship gallery"><br>
      <b>3. Real-Time 3D Flagship Store (Project Genie 4)</b><br>
      <sub>Generate an interactive 3D travertine gallery and export clean video directly into the cut</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/demos/demo-kairo-commercial.gif" width="420" alt="Final 60-second KAIRO commercial assembled in HyperFrames"><br>
      <b>4. Local Edit, Audio Mix &amp; Master (HyperFrames)</b><br>
      <sub>Assemble brand reveal, commercial shots, Flow Music score, and title card locally at -14 LUFS</sub>
    </td>
  </tr>
</table>

---

## What `antigravity-studio` Orchestrates

| Stage | Google / Local Tool | Output Locked in `studio.manifest.json` |
|---|---|---|
| **1. Brand Brief** | **NotebookLM** | Story bible, character profiles, visual tone |
| **2. Studio Stills** | **Google Pomelli Photoshoot** | 2K hero product photography |
| **3. Storefront** | **Google Stitch** | Brand homepage HTML + hero visuals (reviewed in Director Mode!) |
| **4. Cast & Prop Lock** | **Google Flow (`Nano Banana Pro`)** | 3 zero-credit master reference posters (SHA-256 hashed) |
| **5. Multi-Era Shots** | **Google Flow (`Omni 1.2 Flash`)** | Continuous 720p/16:9 scenes with all 3 masters pinned in Ingredients |
| **6. 3D Showroom** | **DeepMind Project Genie (`Genie 4`)** | Interactive 3D flagship world exported to MP4 |
| **7. Original Score** | **Google Flow Music** | Bespoke instrumental soundtrack matched to scene duration |
| **8. Final Cut** | **HyperFrames + FFmpeg** | Local frame-accurate assembly, visual review, and `-14.0 LUFS` master |

---

## All 14 MCP Tools & CLI Equivalents

One unified MIT package shipping a single MCP server (`agstudio mcp`), a 100%-parity CLI (`agstudio`), and native `.antigravity/` skills, agents, and workflows:

| MCP Tool | CLI Command | Role |
|---|---|---|
| `studio_doctor` | `agstudio doctor [--json]` | Live-probes Chrome CDP `:9222`, FFmpeg, HyperFrames, Recordly, and MCP config |
| `studio_init` | `agstudio init <dir> [--mode director\|autopilot]` | Scaffolds project with validated `studio.manifest.json` (`director` default) |
| `studio_validate` | `agstudio validate <dir>` | Gate 1: Draft 2020-12 schema + unique paths + runtime budget |
| `studio_status` | `agstudio status <dir>` | SHA-256 verified artifact table, mode, review states, drift verdicts & next step |
| `studio_next_step` | `agstudio next <dir>` | Deterministic state machine (enforces Director Mode reviews, drift gate & freshness) |
| `studio_review_step` | `agstudio review <dir> ...` | Records SHA-256-bound user approval or creative revision request on any step |
| `studio_set_mode` | `agstudio mode <dir> director\|autopilot` | Switches execution mode safely (warns on unresolved change requests) |
| `studio_record_receipt` | `agstudio receipt <dir> ...` | Archives append-only versioned SHA-256 receipts (rejects unchanged re-receipts) |
| `studio_ingest_downloads` | `agstudio ingest <dir> ...` | Atomically copies browser downloads into canonical slots with SHA-256 lock |
| `studio_check_cast_drift` | `agstudio drift <dir>` | Gate 2: verifies SHA-256 cast refs, extracts 3 keyframes, rejects flat frames |
| `studio_render_hyperframes` | `agstudio render-endcard` / `render-brand-reveal` | Deterministic animated endcard & Pomelli+Stitch brand reveal |
| `studio_master_av` | `agstudio master <dir>` | Frame-normalized FFmpeg stitch + score + two-pass EBU R128 `-14.0 LUFS` |
| `studio_verify_all` | `agstudio verify <dir>` | Runs all 6 fail-closed gates → fingerprint-bound `gates.json` + `gates-sheet.jpg` |
| `studio_record_control` | `agstudio record status\|open\|toggle` | Honest macOS `Recordly.app` screen-capture controller |

---

## 6 Fail-Closed Verification Gates

Built on **AI Reliability Engineering** principles — the agent never claims "looks good" without mechanical proof:
1. **Gate 1 — Schema & Budget Contract:** Draft 2020-12 JSON Schema validation on `studio.manifest.json`, unique paths, and shot duration budgets.
2. **Gate 2 — Cast & Prop Reference Integrity:** SHA-256 lock on reference posters + 3-keyframe anti-drift visual contact strip per video shot.
3. **Gate 3 — Temporal & Seam Cleanliness:** Rejects black frames, frozen frames, and HyperFrames invisible-text flicker before final cut.
4. **Gate 4 — Broadcast Audio Mastering:** Two-pass EBU R128 loudness (`-14.0 LUFS`) with strict true-peak ceiling (`<= -1.0 dBTP`).
5. **Gate 5 — Delivery Geometry & Visual Tail:** Verifies resolution, 30fps cadence, duration match, and calm `>=3.5s` visual end-tail.
6. **Gate 6 — Fingerprint-Bound Evidence Sheet:** Writes `exports/gates.json` + `exports/gates-sheet.jpg` bound to upstream SHA-256 hashes (invalidated automatically if any asset changes).

---

## FAQ

**Do I need to know `git` or terminal commands to use Antigravity Studio?**
No. Open Google Antigravity, paste the repo URL (`https://github.com/qualixar/antigravity-studio`), and ask Antigravity to follow `SETUP.md`. It installs and configures everything for you.

**Why Director Mode instead of 100% autonomous AI?**
Because every AI creative tool still makes small mistakes — a wrong product photo on your storefront, a slightly drifted detail, or music that moves too fast. Director Mode pauses after every step so you catch and redirect mistakes immediately, turning AI tools into a real production studio you can trust professionally.

**How much did the 60-second KAIRO commercial cost?**
`$0` extra API spend outside an existing Google AI Ultra plan — `0 credits` for Nano Banana Pro reference posters, `120` included credits for the 5 Omni 1.2 Flash commercial clips (`720p` native HD, upscaled locally), and `$0` local editing in HyperFrames.

**Can I run automated tests on this repo?**
Yes: `uv run ruff check && uv run pytest -v` (19 end-to-end pipeline, locking, invalidation, and Director Mode tests included).

---

<p align="center">
  ⭐ <b>Found this useful? <a href="https://github.com/qualixar/antigravity-studio">Star qualixar/antigravity-studio on GitHub</a></b> and subscribe on <a href="https://youtube.com/@Qualixar-AI">YouTube (@Qualixar-AI)</a> for Episode 2: <i>Local AI + Claude Code vs Google Ecosystem</i>!<br><br>
  Built by <b><a href="https://qualixar.com">Qualixar</a></b> — Independent AI Reliability Engineering Research Initiative by Varun Pratap Bhardwaj (<a href="https://x.com/varunPbhardwaj">@varunPbhardwaj</a> · <a href="https://qualixar.com">qualixar.com</a>). MIT License.
</p>
