# SETUP.md: agent-guided setup for Antigravity Studio

> Follow this file step by step when a user says something like:
> **"Install Antigravity Studio for me: follow https://github.com/qualixar/antigravity-studio/blob/main/SETUP.md
> exactly, then run agstudio setup and walk me through it."**
> Most users are not technical. Explain each step in one plain sentence, ask before installing anything,
> and never run commands that need an administrator password on their behalf.

## Step 1: install the studio

Use the installer for the user's system. It needs nothing pre-installed, runs inside the user's own home folder,
never asks for an administrator password, installs `uv` (a pinned version) if it is missing, installs the studio,
and then runs `agstudio setup`. Python and FFmpeg do **not** need to be installed separately: `uv` fetches Python,
and the package bundles an FFmpeg binary. There is no telemetry.

macOS and Linux:

```bash
curl -LsSf https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.ps1 | iex
```

Ask the user before running either line. To pass options on to setup, save the script and run it with arguments,
for example `sh install.sh --yes`. Re-running an installer is safe: it upgrades in place.

If the user already has `uv`, this also works: `uv tool install antigravity-studio`. If `uv` is missing and the user
prefers a package manager, macOS `brew install uv` and Windows `winget install --id=astral-sh.uv -e` are the official
alternatives (<https://docs.astral.sh/uv/getting-started/installation/>).

## Step 2: run setup and check it works

`agstudio setup` is a short guided first run: it connects the studio to the user's apps, fetches the small helper
downloads (face-check models and the fast browser helper), saves the order of access lanes, and finishes with a
health check. It asks a few yes/no questions when a person is at the terminal.

For an agent that cannot answer prompts, run it without them:

```bash
agstudio setup --yes --json
```

`--yes` takes the defaults and never prompts; `--json` prints one result you can read back to the user (each step
has `ok` and a plain `detail`). Use `--dry-run` first to show what would change without changing anything. Do not
paste the user's API key into setup; if they want to connect a Google AI Studio key, tell them to run
`agstudio connect google` themselves so the key goes straight to their keychain.

Then check the studio:

```bash
agstudio doctor
```

Expect `[OK]`. If it reports that Hindi/Indic captions need FriBiDi and the user wants Hindi captions, suggest
`brew install fribidi` (macOS), `sudo apt install libfribidi0` (Ubuntu), or on Windows MSYS2's
`pacman -S mingw-w64-ucrt-x86_64-fribidi` with `C:\msys64\ucrt64\bin` on PATH, and let them run it.

## Step 3: connect it to the user's app

Ask which app they use, then run the matching command and read the printed instructions back to them:

| App | Command |
|---|---|
| Google Antigravity | `agstudio install-plugin --target antigravity` (then restart Antigravity) |
| Gemini app (Mac only; on Windows use Antigravity) | `agstudio install-plugin --target gemini-app` (prints Name, Description, Command and the Skill to paste) |
| Claude Code | `claude plugin marketplace add qualixar/antigravity-studio` then `claude plugin install antigravity-studio@antigravity-studio` (MCP server, skills, agents, commands) |
| Codex | `codex plugin marketplace add qualixar/antigravity-studio` then `codex plugin add antigravity-studio@antigravity-studio` |
| All of them | `agstudio install-plugin --target all` |

For the Gemini app, read all printed steps back in order and make sure the user does the last two: switch the
**Chat | Task** switch under the message box to **Task** (or press **⌘.**), because Chat mode is cloud-only and never
loads Local MCP tools, and attach the project folder with the **Folders** chip. Only then ask Gemini to run
`studio_doctor`. Full guide: `docs/gemini-app.md`.

Optional companion skills for motion graphics and motion websites:

```bash
agstudio install-skills brief2mp4 brief2motion --target antigravity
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
