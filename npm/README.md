# @qualixar/antigravity-studio

Verified AI film, movie and Shorts studio for **Google Antigravity**, the **Gemini app** and **Claude Code**.
This npm package is a zero-dependency launcher for the [`antigravity-studio`](https://pypi.org/project/antigravity-studio/)
Python package, so you can run it anywhere Node.js 18+ and [uv](https://docs.astral.sh/uv/) are available.

```bash
npx -y @qualixar/antigravity-studio doctor            # check ffmpeg, captions, plugins
npx -y @qualixar/antigravity-studio install-plugin --target all
npx -y @qualixar/antigravity-studio movie init ~/Movies/rudra
npx -y @qualixar/antigravity-studio mcp               # stdio MCP server (stdout = JSON-RPC only)
```

MCP client config:

```json
{ "mcpServers": { "antigravity-studio": { "command": "npx", "args": ["-y", "@qualixar/antigravity-studio", "mcp"] } } }
```

The launcher pins the Python package to the same version as this npm package and writes nothing to stdout.
Full documentation: https://github.com/qualixar/antigravity-studio#readme
