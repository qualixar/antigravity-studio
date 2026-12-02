# Creative hub and integrations

Antigravity Studio connects your agent to each creative tool through the most reliable path that exists, and
never pretends a tool has an API when it doesn't. Status as of December 2026.

| Tool | Official API or MCP | How the studio uses it |
|---|---|---|
| Google Stitch | Yes: remote MCP | Run Google's Stitch MCP alongside the studio; save exports into the project or let Downloads intake pick them up |
| NotebookLM (Gemini Notebook) | Yes: remote MCP, public preview | Research brief and story bible; save the brief to `brand/research_brief.md` |
| Google Flow | No public API | Browser generation; Downloads intake + ingest |
| Flow Music | No public API for the app | Browser generation; Downloads intake; declared as a licensed audio source |
| Project Genie | App: no API | Browser generation; Downloads intake (`genie` in the filename) |
| Pomelli | No public API | Browser generation; Downloads intake |
| FFmpeg, HyperFrames | Local | All normalising, mixing, mastering and deterministic graphics |

The studio does not scrape web apps, does not use private endpoints, and never automates a login or CAPTCHA.

## Google Stitch (official MCP)

Create an API key in Stitch (Settings → API Keys), then add Google's server next to the studio.

Antigravity (`~/.gemini/config/mcp_config.json`):

```json
{ "mcpServers": { "stitch": { "serverUrl": "https://stitch.googleapis.com/mcp", "headers": { "X-Goog-Api-Key": "YOUR_KEY" } } } }
```

Claude Code:

```bash
claude mcp add --transport http stitch https://stitch.googleapis.com/mcp --header "X-Goog-Api-Key: YOUR_KEY" --scope user
```

Keep the key out of project folders and out of version control.

## NotebookLM / Gemini Notebook (official MCP, preview)

Google's Notebook MCP lives at `https://notebook.googleapis.com/mcp` and needs a Google Cloud project with the
Notebook API enabled, the gcloud CLI, and an OAuth login with the notebook scope. It manages notebooks and sources;
it has no chat tool, so ask NotebookLM for the brief in the app and save it as `brand/research_brief.md`. Personal
accounts only during the preview. Setup guide: <https://developers.google.com/notebook/docs/mcp>.

## Downloads intake

`studio_watch_downloads` / `agstudio watch-downloads <project>` scans your Downloads folder once and:

- classifies files: video (`.mp4 .mov .m4v .webm`) as a Flow clip, or a Genie clip when `genie` is in the name;
  audio (`.wav .mp3 .m4a .aac .flac .ogg`) as Flow Music; `stitch` in the name with `.zip .html .png .jpg .webp .svg`
  as a Stitch export;
- skips partial downloads (`.crdownload`, `.part`, `.download`, `.tmp`) and files modified in the last few seconds;
- verifies every media file can be decoded, checks zips for unsafe paths;
- **copies** (never moves) into `assets/flow`, `assets/genie`, `assets/music`, `assets/stitch`, writes a SHA-256
  receipt in `receipts/downloads/` and records it in a ledger, so running it again ingests nothing twice.

Then bind a file to its slot: `agstudio ingest <project> --source <file> --id shot_03 --stage shot --tool google_flow --model <model> --dest shots/shot_03.mp4`.

## Companion skills: brief2mp4 and brief2motion

Two Qualixar skills extend the studio beyond generative video:

- **brief2mp4**: a written brief becomes a checked MP4 motion graphic (kinetic type, data stories, 3D product
  shots, explainers). Ideal for the top half of a Short.
- **brief2motion**: a brief becomes a measured motion website (GSAP, Three.js, Lottie, Rive) and can hand off to
  brief2mp4 for video.

```bash
agstudio install-skills brief2mp4 brief2motion --target antigravity   # into the Antigravity Studio plugin
agstudio install-skills brief2mp4 brief2motion --target claude-code   # into ~/.claude/skills
agstudio install-skills brief2mp4 --target gemini-app                 # a .zip to upload in Customise -> Skills
```

Each skill comes from a pinned, MIT-licensed GitHub release; only the skill folder is extracted (with
path-traversal checks) and the repository's LICENSE and NOTICE travel with it. Existing copies are backed up.

## Shared memory across apps

[SuperLocalMemory](https://superlocalmemory.com) gives Antigravity, the Gemini app and Claude Code one local
memory, so a decision made in one app (a palette, a character's wardrobe, an approval) is known in the others.
Install it separately; the studio works without it.
