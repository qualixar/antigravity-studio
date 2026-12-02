# SETUP.md — Agent-Guided Setup for Qualixar Antigravity Studio

> Follow this file step by step whenever a user pastes:
> **"Set up Qualixar Antigravity Studio from `https://github.com/qualixar/antigravity-studio` by following its SETUP.md"**

## Step 1 — Check Prerequisites
Run a read-only check on the user's machine:
```bash
python3 --version
ffmpeg -version | head -n 1
uv --version || true
```
- Require **Python 3.11+** and **FFmpeg**.
- If FFmpeg is missing, ask the user before installing:
  - macOS: `brew install ffmpeg`
  - Ubuntu / Debian: `sudo apt install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg`
- Optional creative runtime helpers (check, do not force): `npx hyperframes --version`, Chrome remote debugging (`127.0.0.1:9222`).

## Step 2 — Clone & Install `agstudio` (`v0.1.0`)
Clone the repository into the user's workspace (or current directory) and run the one-command installer:
```bash
git clone https://github.com/qualixar/antigravity-studio.git
cd antigravity-studio
bash scripts/setup.sh
```
This installs `agstudio` into the local Python environment, exposes all 14 MCP tools via `agstudio mcp`, and installs the `.antigravity/` skills, agents, and workflows.

## Step 3 — Register the Single MCP Server in Google Antigravity
```bash
agy mcp add antigravity-studio agstudio mcp
```

## Step 4 — Verify Health (`studio_doctor`)
```bash
agstudio doctor --json
```
Confirm FFmpeg, Python, and MCP config report healthy. If the user plans to automate Google Flow, Pomelli, Stitch, or Project Genie in Chrome, remind them to enable Chrome Remote Debugging at `chrome://inspect/#remote-debugging` (`127.0.0.1:9222`).

## Step 5 — Scaffold Their First Project (Director Mode Default)
Ask the user for their brand name, hero product, and preferred mode (`director` default — pauses after every step for their creative review — or `autopilot` for a hands-off draft):
```bash
agstudio init projects/my-brand --project-id my-brand --mode director --json
agstudio next projects/my-brand --json
```
Show the user the first planned step and wait for their creative direction before proceeding.
