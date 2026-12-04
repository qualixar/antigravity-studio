# Installation by host

Requirements: [uv](https://docs.astral.sh/uv/getting-started/installation/) (fetches Python 3.11+ for you) or
Node.js 18+ for the npm launcher. FFmpeg ships inside the `imageio-ffmpeg` wheel, so no system install is needed;
a system FFmpeg and ffprobe are used when present.

## Where it runs

| | macOS | Windows | Linux |
|---|---|---|---|
| Studio engine, CLI and MCP server (90 tools, FFmpeg bundled) | Yes | Yes | Yes |
| Google Antigravity plugin (App, IDE, CLI) | Yes | Yes | Yes |
| Claude Code, Cursor and any other MCP client | Yes | Yes | Yes |
| Gemini app Local MCP connector | Yes, in Task mode | Not yet: the Windows app's Task mode has no Local MCP connector (December 2026) | No desktop app |
| Hindi and other Indic captions | `brew install fribidi` | FriBiDi from MSYS2 on PATH | `sudo apt install libfribidi0` |
| Recordly screen-recording control | Yes | No | No |

Install uv with `brew install uv` (macOS), `winget install --id=astral-sh.uv -e` (Windows) or the
[official installer](https://docs.astral.sh/uv/getting-started/installation/) (Linux).

## Google Antigravity (App, IDE, CLI)

```bash
uvx antigravity-studio install-plugin --target antigravity
```

This copies the plugin (skill, studio-director agent, MCP config) to `~/.gemini/config/plugins/antigravity-studio/`
(on Windows, `C:\Users\<you>\.gemini\config\plugins\antigravity-studio\`)
and writes an **absolute** launcher into its `mcp_config.json`, because GUI apps start MCP servers with a minimal
PATH. A previous install is moved to `antigravity-studio.bak-<timestamp>`; companion skills you added are kept.
Restart Antigravity and confirm with `agy plugin list`.

From a source checkout you can also use the Antigravity CLI directly:

```bash
agy plugin validate --strict ./plugin
agy plugin install ./plugin
```

## Gemini app (macOS)

Local MCP connectors are available in the Gemini app for Mac. The Windows app's Task mode has no Local MCP connector
yet (December 2026), so on Windows use Antigravity or Claude Code.

```bash
uvx antigravity-studio install-plugin --target gemini-app
```

The command prints a connector **Name**, a **Description**, a **Command**, and the path of the Skill file.

- **Local MCP connector:** Customise → Connectors → + Custom → Local MCP; paste the printed values and allow full
  file access if you want Downloads intake and Desktop export.
- **Skill (documented by Google for the Mac app):** Customise → Skills → add the printed `SKILL.md`.
- **Task mode is required.** Local MCP tools load only in **Task** mode: flip the **Chat | Task** switch under the
  message box (or press **⌘.**), then attach your project folder with the **Folders** chip. Chat mode is
  cloud-only.

Step-by-step guide with upgrades and fixes: [Gemini app setup](gemini-app.md).

## Claude Code

Install the plugin (MCP server, skills, agents and commands) from this repository's marketplace:

```bash
claude plugin marketplace add qualixar/antigravity-studio
claude plugin install antigravity-studio@antigravity-studio
```

Restart Claude Code and run `/mcp` to see it connected. The plugin starts the server with
`uvx --from antigravity-studio==<version>`, so uv must be installed. `claude plugin update antigravity-studio` gets
new versions. If you connected the studio earlier with `claude mcp add`, remove that entry
(`claude mcp remove antigravity-studio`) so the tools are not listed twice.

MCP server only, without skills: `uvx antigravity-studio install-plugin --target claude-code` prints a
`claude mcp add` command with an absolute launcher, for example:

```bash
claude mcp add --scope user antigravity-studio -- /absolute/path/to/uvx --quiet --from antigravity-studio==0.3.3 agstudio mcp
```

## Codex

```bash
codex plugin marketplace add qualixar/antigravity-studio
codex plugin add antigravity-studio@antigravity-studio
```

Start a new Codex session to load it. Codex plugins carry skills and MCP servers, so the studio's agents and commands
arrive as skills (Codex lists them as `antigravity-studio:studio-film`, `antigravity-studio:studio-verify`, ...). The plugin
passes `AGSTUDIO_MCP_PROFILE` through to the server. MCP server only: `agstudio install-plugin --target codex` prints
a `codex mcp add` command.

## What each plugin contains

| Part | Antigravity | Claude Code | Codex |
|---|---|---|---|
| MCP server | `mcp_config.json` | `.mcp.json` | `.mcp.json` |
| Skills: antigravity-studio, studio-film, studio-short, studio-brand, studio-cast-lock, studio-setup | yes | yes | yes |
| Agents: studio-director, cast-guardian, reliability-gatekeeper | subagents | agents | skills (`antigravity-studio:studio-director`, ...) |
| Commands: studio, studio-status, studio-doctor, studio-verify | skills (`/studio`, ...) | slash commands (`/antigravity-studio:studio`, ...) | skills (`antigravity-studio:studio`, ...) |
| Always-on conversation rule | `rules/AGENTS.md` | in the main skill | in the main skill |

All three are generated from `plugin-src/` by `scripts/build_plugins.py`; a test fails if any of them drifts.

## Fewer tools in the host (optional)

Add `--profile` to the `install-plugin` commands above to list fewer tools, for example
`install-plugin --target all --profile core` (21 tools listed; the rest stay reachable through
`studio_tool_call`). For another client, add `"--profile", "core"` after `"mcp"` in its args, or set
`AGSTUDIO_MCP_PROFILE` (for the Claude Code and Codex plugins, set it in your shell profile and restart the app).
See [Tool profiles](mcp-tools.md#tool-profiles).

## Any other MCP client

```json
{ "mcpServers": { "antigravity-studio": { "command": "uvx", "args": ["--from", "antigravity-studio", "agstudio", "mcp"] } } }
```

Node alternative: `"command": "npx", "args": ["-y", "@qualixar/antigravity-studio", "mcp"]`. The npm package is a
zero-dependency launcher that pins the Python package to the same version and never writes to stdout.

## Launcher choices

`install-plugin --launcher` accepts:

| Value | Writes | Use when |
|---|---|---|
| `auto` (default) | `installed` normally; `uvx` when run from a temporary uvx environment | Almost always |
| `installed` | The absolute path of the current `agstudio` | You installed with `uv tool install` or pip |
| `uvx` | `uvx --from antigravity-studio==<version> agstudio mcp` | You want version-pinned, self-updating environments |
| `npx` | `npx -y @qualixar/antigravity-studio@<version> mcp` | Node-first setups |

## Optional extras

- **Hindi and other Indic captions** need FriBiDi: `brew install fribidi` (macOS), `sudo apt install libfribidi0`
  (Ubuntu), or on Windows install [MSYS2](https://www.msys2.org/), run `pacman -S mingw-w64-ucrt-x86_64-fribidi`
  and add `C:\msys64\ucrt64\bin` to PATH. `agstudio doctor` reports whether shaping is ready.
- **HyperFrames** (brand reveal and end card): install the HyperFrames CLI; without it the studio renders an FFmpeg
  fallback and marks it as degraded.
- **Companion skills:** `agstudio install-skills brief2mp4 brief2motion --target antigravity` (see
  [Creative hub](creative-hub.md)).
