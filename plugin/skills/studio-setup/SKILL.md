---
name: studio-setup
description: "Install, connect and repair Antigravity Studio for a person who may not be technical: the agstudio CLI and MCP server, FFmpeg, the face-check models, the studio's own Chrome for Google Flow, a Google AI Studio key, and the plugin for Antigravity, the Gemini app, Claude Code or Codex. Use when the studio_* tools are missing, studio_doctor reports problems, or the person asks to set up, upgrade or uninstall the studio."
---

# Studio setup

Most people who use the studio are not technical. Do the setup for them, check each step, and tell them in plain
words what you did and what (if anything) they must do themselves.

## 1. Is it installed?

Run `agstudio --version` in a terminal (or call `studio_doctor` if the tools are already connected).

- **Not found:** install it. macOS and Linux:
  `curl -LsSf https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.sh | sh`
  Windows PowerShell: `irm https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.ps1 | iex`
  These need no administrator password and install uv, a private Python and the studio in the person's own folder.
  Then open a new terminal so `agstudio` is on PATH.
- **Found:** go on. `agstudio upgrade` updates it later and keeps keys, projects and settings.

## 2. Check the computer

Run `agstudio doctor --json` (or `studio_doctor`). Read `required_runtime_ready`, `warnings` and `install_hints`.
FFmpeg comes with the package, so a fresh install should report it ready. Act on each hint; do not report setup as
done while `ok` is false.

## 3. One-time setup

`agstudio setup --yes` (or `studio_setup` with `yes: true`) accepts the defaults: it installs the face-check
models (YuNet and SFace, run locally), prepares the studio browser and writes the plugin for the host. Check the
result with `studio_runtimes_status`. If a download fails, run `agstudio runtimes install <name>` for that one
(`yunet`, `sface`, `agent-browser`, `node`) and report any failure with its `action` text.

## 4. Google access (the person chooses)

- **Google Flow in their own browser (Lane F, uses their Flow credits):** `agstudio browser setup` opens the
  studio's own Chrome window. The person signs in to Google themselves; never type a password or solve a CAPTCHA
  for them. `agstudio browser selftest` checks it.
- **Google AI Studio API key (Lane K):** text, judging and speech are free; images and video are paid. The person
  runs `agstudio connect google` in a terminal and pastes the key into the hidden prompt. The key goes to the
  system keychain. Never print a key or put it in a file, a URL or a chat message.
- **Hand-off (Lane H):** no account needed. The studio writes the prompts and file names; the person runs them
  anywhere and drops the files in.

`agstudio lanes status` shows which lane runs each stage; `agstudio lanes configure` changes the order.

## 5. Connect the host

The plugin brings the MCP server, skills, agents and commands together:

| Host | Command |
|---|---|
| Google Antigravity | `agstudio install-plugin --target antigravity`, then restart Antigravity |
| Gemini app (Mac) | `agstudio install-plugin --target gemini-app` prints the Local MCP connector settings |
| Claude Code | `claude plugin marketplace add qualixar/antigravity-studio`, then `claude plugin install antigravity-studio@antigravity-studio` |
| Codex | `codex plugin marketplace add qualixar/antigravity-studio`, then `codex plugin add antigravity-studio@antigravity-studio` |

Restart the host afterwards and call `studio_doctor` to prove the tools are connected.

**Fewer tools in context (optional).** `--profile core` (or `short`, `brand`) on `install-plugin`, or the
environment variable `AGSTUDIO_MCP_PROFILE`, lists fewer tools; the rest stay reachable through
`studio_tool_call`. `agstudio mcp --list-profiles` shows the counts.

## In the Gemini app on a Mac

If no `studio_*` tools appear, the app is probably in Chat mode, which is cloud-only. Tell the person to switch the
Chat | Task switch under the message box to Task (or press Cmd+.), attach the project folder with the Folders chip,
and ask again.

## Removing it

`agstudio uninstall` only shows what it would remove; `agstudio uninstall --confirm` removes it, and `--purge-data` also deletes the studio data folder. Projects in the person's own folders are not touched.
