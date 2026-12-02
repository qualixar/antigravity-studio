# Security policy

Antigravity Studio runs on your own machine. It is an MCP server and CLI that reads and writes files inside the
project folder you give it, runs FFmpeg as a subprocess, and makes no network calls of its own, with two
exceptions you start yourself: `agstudio install-skills` downloads pinned release archives from
`codeload.github.com`, and `uvx` / `npx` fetch the package from PyPI or npm.

## Design guarantees we treat as security properties

- **Path containment.** Every manifest path, artifact path and output path is resolved strictly inside the
  project folder. Absolute paths, `..` segments and symlinked artifact targets are refused.
- **Your files are never moved or deleted.** The Downloads watcher copies; the Desktop exporter builds in a
  staging folder and never overwrites an existing package without `--overwrite`. Plugin and skill installs back
  up whatever they replace.
- **Archive safety.** Stitch zips and skill release archives are checked for path traversal (zip-slip, tar
  `..`, absolute names); links and device files are skipped.
- **Nothing is executed from content.** Manifests, prompts, captions and briefs are data. No field is evaluated.
- **Clean MCP channel.** In `mcp` mode stdout carries only JSON-RPC; the npm launcher never writes to stdout.
- **No credentials.** The studio never asks for, stores or types passwords, API keys or one-time codes, and it
  never automates a login or CAPTCHA.

## Supported versions

Only the latest release receives fixes.

## Report a vulnerability

Please do not open a public issue. Use GitHub's private reporting: **Security → Report a vulnerability** on
this repository. Include the version (`agstudio --version`), your OS, the host app (Antigravity, Gemini app,
Claude Code or other) and steps to reproduce. You should get a reply within seven days.

We treat as security issues: any read or write outside the project folder or the documented install folders,
any deletion of user files, any execution of manifest or caption content, stdout pollution that breaks the MCP
channel, and dependency pins with known critical vulnerabilities.
