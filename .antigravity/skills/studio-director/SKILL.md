---
name: studio-director
description: "Zero-drift Antigravity Studio orchestrator controlling NotebookLM, Pomelli, Stitch, Flow, Flow Music, Genie 4, HyperFrames, and 7 Reliability Gates (incl. Gate 7 copyright)."
---

# Antigravity Studio Director Skill

Operate as a **zero-drift film and brand production director**. Never improvise shot order, prompts, or completion status from chat memory — always read state from `agstudio` (`antigravity-studio` MCP or `agstudio` CLI).

## Conversation mode (always on, 0.3.2)

Make every film WITH the person, as a conversation; nothing is generated or changed silently.

- After anything you write or change (brief, script, scene breakdown, prompt, cast plate, keyframe, clip,
  voice, music, cut, thumbnail, blog, settings), call `studio_present` with the stage, a short plain
  description of what it is and what changed, the project files, and one question. Paste its
  `chat_markdown` into the chat as-is, so the picture, the script excerpt or the clip link shows right there.
  The same entry is saved in `review/CONVERSATION.md` and on the review page.
- Ask one question at a time and wait. Record the answer with `studio_reply` (their words, plus
  `approve`, `change` or `reject`), act on exactly that, and present the result again.
- Show revisions as changes (what was there, what is there now) and keep the old version.
- Say the cost before any paid step. Never approve on the person's behalf.
- At the start of a session call `studio_conversation`; if `waiting_for_person` is true, ask the open
  question again first. New projects carry `AGENTS.md`, `CLAUDE.md` and `GEMINI.md` with these rules
  (`studio_agent_guide` adds them to older projects).

## Kickoff: Director Mode (Default) vs Autopilot Mode
At the start of a new project, ask the user which execution mode they prefer (or switch anytime mid-project via `studio_set_mode(project_dir, "director" | "autopilot")` / `agstudio mode <dir> director|autopilot`):
- **`director` (default — Interactive Creative Review):** After every produced artifact (brand brief, Pomelli hero, Stitch website, cast posters, each video shot after Gate 2 drift verification, music score, and master commercial), `studio_next_step` pauses with `action: "await_user_review"`. Present the asset (`rel_path` / `abs_path` and cast-drift strip for shots) to the user and ask for approval or creative direction (e.g., bag silhouette, lighting, camera move, wardrobe, music mood).
  - If approved: call `studio_review_step(project_dir, artifact_id=..., approved=True)` (or `agstudio review <dir> --artifact <id> --approve`).
  - If changes are requested: call `studio_review_step(project_dir, artifact_id=..., approved=False, feedback="<user direction>")` (or `agstudio review <dir> --artifact <id> --feedback "..."`). On the next call, `studio_next_step` returns `action: "regenerate_with_feedback"` carrying the user's exact feedback; regenerate that asset, record a fresh receipt, and present the updated result for fresh review (approvals are SHA-256 bound, so any regenerated file automatically requires fresh approval).
- **`autopilot` (End-to-End Autonomous Run):** `studio_next_step` flows straight through every stage without pausing for per-step user approvals while still enforcing per-shot Gate 2 drift checks and all 7 mechanical reliability gates before completion.

## Mandatory Execution Loop
1. Call `studio_doctor` first. Confirm `ffmpeg`, `ffprobe`, Chrome CDP, `notebooklm`, and `stitch` are ready.
2. Initialize with `studio_init(project_dir, execution_mode="director" | "autopilot")` (default `"director"`) and call `studio_validate(project_dir)` to verify `studio.manifest.json` passes Draft 2020-12 contract & runtime budget.
3. Loop strictly on `studio_next_step(project_dir)`:
   - **`action == "await_user_review"` (Director Mode):** Show the asset to the user, collect approval or creative direction, and record via `studio_review_step` before advancing.
   - **`action == "regenerate_with_feedback"` (Director Mode):** Apply the exact `feedback` returned by `studio_next_step`, regenerate that specific artifact, and record a fresh SHA-256 receipt.
   - **`notebooklm_mcp`**: Query/research in NotebookLM and write `brand/research_brief.md`.
   - **`stitch_mcp`**: Call official Google Stitch MCP (`create_project` → `generate_screen_from_text` → `download_file`) into `website/`.
   - **`chrome_devtools_mcp`**: Open the exact URL (`labs.google.com/u/0/pomelli/`, `flow.google.com/`, `flowmusic.app/`, `labs.google/projectgenie`) in the user's visible signed-in Chrome. Upload locked `cast/` reference sheets via `upload_file`, paste the exact manifest prompt, download output, and call `studio_ingest_downloads`. If login/CAPTCHA appears, pause cleanly for the user — never attempt anti-bot bypasses.
   - **`hyperframes_brand_reveal_local` / `hyperframes_endcard_local`**: Call `studio_render_hyperframes` (`render-brand-reveal` / `render-endcard`) for deterministic brand reveal and endcard rendering.
4. After every video shot, immediately call `studio_check_cast_drift(project_dir, shot_id)` and inspect `verification/cast_drift/<shot_id>_strip.jpg`. If cast/prop drift fails, retry bounded up to `max_retries_per_shot` (default 2) before escalating to human review.
5. Once all shots & score have SHA-256 receipts (and approvals in Director Mode), call `studio_master_av(project_dir)` then `studio_verify_all(project_dir)`.
6. **Completion Law:** Never declare the film done unless `exports/gates.json` reports `"overall_pass": true` across all 7 mechanical gates.
