# Architecture

![Antigravity Studio architecture](diagrams/architecture.png)

Antigravity Studio is one local process. A host app (Google Antigravity, the Gemini app, Claude Code or any MCP
client) starts `agstudio mcp` over stdio; the same functions are available as `agstudio` CLI commands. The agent
makes creative decisions. The studio owns state, files and verification.

## Design principles

1. **State lives on disk, never in chat.** Every project is a folder with a manifest, `state.json`, receipts and
   gate reports. Any agent, in any app, can resume a project by reading it.
2. **Hash before trust.** Every artifact gets a SHA-256 receipt when it enters the project. Gates, approvals and
   the master all refer to hashes, so a changed file is detected, never assumed.
3. **Fail closed.** A gate that cannot measure something reports FAIL with the reason.
4. **The agent never grades its own work.** Completion comes from the gate report, not from the model's claim.
5. **Your files stay yours.** The studio copies from Downloads, writes only inside the project and the documented
   install folders, and backs up anything it replaces.

## Project folder

```text
my-film/
├── studio.manifest.json | movie.manifest.json   # the contract (JSON Schema, Draft 2020-12)
├── state.json                                   # receipts, retries, reviews, per-shot gate verdicts
├── PROMPTS.md                                   # movie projects: copy-paste production sheet
├── cast/ shots/ audio/ dialogue/ sfx/ captions/ # inputs
├── assets/                                      # Downloads intake (flow, genie, music, stitch) + ledger
├── receipts/                                    # receipts/<id>.receipt.json, history/, downloads/, derived/
├── verification/                                # drift strips, seam frames, tail frames, cast_vault/report.json
└── exports/                                     # master.mp4, movie_master.mp4, reel_9x16.mp4, gates.json, gates-sheet.jpg
```

## Receipts and fingerprints

- **Input receipts** (`state.json` → `receipts`) record path, SHA-256, size, tool, model, prompt hash and attempt
  number. Shots and cast references are inputs.
- **Derived receipts** (`receipts/derived/`) cover deliverables such as reels and movie masters. They are kept out
  of `state.json` on purpose: the gate report is bound to a fingerprint of every input receipt, review and the
  master, so recording a reel in `state.json` would make an already-verified master look stale.
- **Gate report freshness.** `exports/gates.json` stores the fingerprint it was computed against. If the manifest,
  any receipt, any review or the master changes, the fingerprint no longer matches and the next step is `verify`.

## Concurrency and crash safety

Every write is atomic (temporary file, fsync, rename, directory fsync). A per-project advisory lock serialises
writers, so two agents working on the same project cannot interleave state updates. Ingest stages the file next
to its destination and validates it before the rename.

## Modules

| Module | Responsibility |
|---|---|
| `mcp_server.py`, `cli.py` | The MCP tools, their profiles and the matching CLI commands |
| `manifest.py`, `movie_manifest.py`, `contracts/` | Schemas and semantic validation for brand films and movies |
| `state.py`, `provenance.py`, `scheduler.py`, `reviews.py` | Receipts, fingerprints, the next-step state machine, Director Mode reviews |
| `gates.py`, `originality.py` | Gates 1–6 and Gate 7 |
| `media.py`, `audio_mix.py`, `toolpaths.py` | FFmpeg probing, mastering, two-pass loudness, binary discovery (bundled FFmpeg) |
| `movie.py`, `movie_mix.py`, `movie_template.py` | Movie init, status, Cast Vault gate, mix, the Rudra template |
| `reel.py`, `captions.py` | 9:16 reel engine, SRT parsing, shaped caption rendering |
| `downloads.py`, `export.py`, `derived.py` | Intake, launch packages, derived receipts |
| `plugin_install.py`, `skills_install.py` | Host setup and companion skills |
| `hyperframes_engine.py`, `recordly.py` | Deterministic end card and brand reveal, macOS Recordly control |

## Distribution

| Channel | Artifact |
|---|---|
| PyPI | `antigravity-studio` (wheel bundles the plugin kit, the Antigravity kit and all schemas) |
| npm | `@qualixar/antigravity-studio`, a zero-dependency launcher pinned to the PyPI version |
| Antigravity | `plugin/` (plugin.json, mcp_config.json, skill, agent), installed by `install-plugin` |
| MCP Registry | `server.json` (`io.github.qualixar/antigravity-studio`) |
