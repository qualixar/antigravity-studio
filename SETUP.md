# SETUP.md: agent-guided setup for Antigravity Studio

> Follow this file step by step when a user says:
> **"Set up Antigravity Studio from https://github.com/qualixar/antigravity-studio by following its SETUP.md."**
> Most users are not technical. Explain each step in one plain sentence, ask before installing anything,
> and never run commands that need an administrator password on their behalf.

## Step 1: make sure `uv` exists

```bash
uv --version
```

If it is missing, ask the user, then install it the official way for their OS
(<https://docs.astral.sh/uv/getting-started/installation/>): macOS `brew install uv`,
Windows `winget install --id=astral-sh.uv -e`. Python and FFmpeg do **not** need to be installed separately:
`uv` fetches Python, and the package bundles an FFmpeg binary.

## Step 2: check the studio runs

```bash
uvx antigravity-studio doctor
```

Expect `[OK]`. If it reports that Hindi/Indic captions need FriBiDi and the user wants Hindi captions, suggest
`brew install fribidi` (macOS), `sudo apt install libfribidi0` (Ubuntu), or on Windows MSYS2's
`pacman -S mingw-w64-ucrt-x86_64-fribidi` with `C:\msys64\ucrt64\bin` on PATH, and let them run it.

## Step 3: connect it to the user's app

Ask which app they use, then run the matching command and read the printed instructions back to them:

| App | Command |
|---|---|
| Google Antigravity | `uvx antigravity-studio install-plugin --target antigravity` (then restart Antigravity) |
| Gemini app (Mac only; on Windows use Antigravity) | `uvx antigravity-studio install-plugin --target gemini-app` (prints Name, Description, Command and the Skill to paste) |
| Claude Code | `uvx antigravity-studio install-plugin --target claude-code` (prints one `claude mcp add` command) |
| All of them | `uvx antigravity-studio install-plugin --target all` |

For the Gemini app, read all printed steps back in order and make sure the user does the last two: switch the
**Chat | Task** switch under the message box to **Task** (or press **⌘.**), because Chat mode is cloud-only and never
loads Local MCP tools, and attach the project folder with the **Folders** chip. Only then ask Gemini to run
`studio_doctor`. Full guide: `docs/gemini-app.md`.

Optional companion skills for motion graphics and motion websites:

```bash
uvx antigravity-studio install-skills brief2mp4 brief2motion --target antigravity
```

## Step 4: first project

Ask what they want to make, then start in Director Mode (the studio pauses for their approval after every step):

- Brand film: `studio_init(project_dir, execution_mode="director")`, then loop on `studio_next_step`.
- Movie: `studio_movie_init(project_dir)` for the original Rudra template, then open `PROMPTS.md` with them.
- Short or Reel from an avatar clip: `studio_render_short_reel(project_dir, avatar_rel=...)`.

After they download anything from Flow, Flow Music, Genie or Stitch, call `studio_watch_downloads`. Before any
upload, call `studio_verify_copyright`, and finish with `studio_export_desktop`.

## Rules for the setup agent

- Never type passwords, API keys or one-time codes for the user; never bypass a login or CAPTCHA.
- Never delete files in the user's Downloads or Desktop; the studio only copies.
- Report gate failures verbatim. A film is done only when the gates pass.
