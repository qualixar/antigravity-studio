# Installation by host

Requirements: [uv](https://docs.astral.sh/uv/getting-started/installation/) (fetches Python 3.11+ for you) or
Node.js 18+ for the npm launcher. FFmpeg ships inside the `imageio-ffmpeg` wheel, so no system install is needed;
a system FFmpeg and ffprobe are used when present.

## Google Antigravity (App, IDE, CLI)

```bash
uvx antigravity-studio install-plugin --target antigravity
```

This copies the plugin (skill, studio-director agent, MCP config) to `~/.gemini/config/plugins/antigravity-studio/`
and writes an **absolute** launcher into its `mcp_config.json`, because GUI apps start MCP servers with a minimal
PATH. A previous install is moved to `antigravity-studio.bak-<timestamp>`; companion skills you added are kept.
Restart Antigravity and confirm with `agy plugin list`.

From a source checkout you can also use the Antigravity CLI directly:

```bash
agy plugin validate --strict ./plugin
agy plugin install ./plugin
```

## Gemini app

```bash
uvx antigravity-studio install-plugin --target gemini-app
```

The command prints three things: a connector **Name**, a **Command**, and the path of the Skill file.

- **Skill (documented by Google for the Mac app):** Customise → Skills → upload the printed `SKILL.md`.
- **Local MCP connector:** Customise → Connectors → + Custom → Local MCP; paste the printed command and allow file
  access if you want Downloads intake and Desktop export. This works on recent Mac builds; Google's public docs
  currently describe remote MCP connectors for the web app only, so availability depends on your app version.

## Claude Code

```bash
uvx antigravity-studio install-plugin --target claude-code
```

It prints one command for you to run, for example:

```bash
claude mcp add --scope user antigravity-studio -- /absolute/path/to/uvx --quiet --from antigravity-studio==0.2.1 agstudio mcp
```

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

- **Hindi and other Indic captions** need FriBiDi: `brew install fribidi` (macOS) or `sudo apt install libfribidi0`
  (Ubuntu). `agstudio doctor` reports whether shaping is ready.
- **HyperFrames** (brand reveal and end card): install the HyperFrames CLI; without it the studio renders an FFmpeg
  fallback and marks it as degraded.
- **Companion skills:** `agstudio install-skills brief2mp4 brief2motion --target antigravity` (see
  [Creative hub](creative-hub.md)).
