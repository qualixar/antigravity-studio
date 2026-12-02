# Troubleshooting

Start with `agstudio doctor` (or ask your agent to run `studio_doctor`). It reports the version, which FFmpeg is
in use, whether captions can be shaped, and whether the plugin and Gemini app are detected.

| Symptom | Cause and fix |
|---|---|
| The agent says the tools are not available | The host has not loaded the server. Antigravity: restart after `install-plugin` and check `agy plugin list`. Claude Code: run the printed `claude mcp add` command, then `/mcp`. Gemini app: switch to **Task** mode (⌘.) and attach the project folder; Chat mode never loads Local MCP tools. Still missing? Re-paste the printed command ([Gemini app setup](gemini-app.md)). |
| "uvx: command not found" in a GUI app | GUI apps don't load your shell PATH. Re-run `install-plugin`; it writes an absolute path. |
| `doctor` shows `ok: false` | No FFmpeg could be found. Reinstall the package (`uv cache clean antigravity-studio` then `uvx antigravity-studio doctor`); the wheel ships FFmpeg through `imageio-ffmpeg`. |
| Hindi captions refused | FriBiDi is missing: `brew install fribidi` (macOS), `sudo apt install libfribidi0` (Ubuntu), or on Windows MSYS2's `mingw-w64-ucrt-x86_64-fribidi` with `C:\msys64\ucrt64\bin` on PATH. The engine refuses rather than render broken glyphs. |
| "Avatar has no native audio stream" | Download the avatar clip with its audio, or pick the clip version with sound. The reel engine never replaces a voice. |
| "No fresh SHA-256 receipt" | The file changed after it was ingested, or it was never ingested. Run `agstudio ingest` (or `agstudio receipt`) for that file. |
| Gate 2 drift on a shot | Open the strip in `verification/`. Regenerate the shot with the character posters attached as Ingredients and the wardrobe invariants pasted into the prompt. |
| Gate 4 loudness | Re-run `master` (brand film) or `movie mix`; both normalise in two passes. If it still fails, check that the score stem is not clipped. |
| Gate 7 copyright | The issue names the field and the term. Rename it. Use a waiver only for a genuine non-franchise meaning, with a written reason. |
| `gates.json is stale` | Something changed after verification (manifest, receipt, review or master). Run `agstudio verify` again. |
| Export refused | Verification is not fresh and passing, or the deliverable changed after rendering. Re-verify or re-render, then export. |
| Downloads intake ingests nothing | Files are older than `--since-hours` (default 24 on first run), still downloading, or not a recognised type. Use `--dry-run`: the metrics show how many files were too old, still settling or ignored, and every rejected file with its reason. |
| `doctor` warns MCP 'antigravity-studio' is not usable from the native plugin | The plugin's launcher path is gone (for example after uninstalling the uv tool). Run `agstudio install-plugin --target antigravity --launcher installed` and restart Antigravity. `antigravity_studio_mcp` in the doctor output shows the plugin path, command and problem. |
| A plugin upgrade lost my settings | The previous install is kept next to it as `antigravity-studio.bak-<timestamp>`. |

Still stuck? Open an issue with the Bug template and attach `agstudio doctor --json`.
