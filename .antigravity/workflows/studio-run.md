---
description: Run Antigravity Studio end-to-end production loop without drift (/studio-run)
---

# /studio-run

1. Run `studio_doctor` and confirm all binaries and MCPs are green.
2. Confirm execution mode with the user at kickoff: **Director Mode** (`director`, default — pauses after every artifact for creative review/feedback) or **Autopilot Mode** (`autopilot` — runs end-to-end without review pauses). Switch anytime via `studio_set_mode` or `agstudio mode <dir> director|autopilot`.
3. Run `studio_status(project_dir)` and `studio_next_step(project_dir)`.
4. Execute ONLY the exact step returned by `studio_next_step`:
   - In **Director Mode**, when `action == "await_user_review"`, show the produced artifact (`rel_path` / `abs_path`) to the user, ask for approval or creative direction, and record via `studio_review_step` (`agstudio review`). When `action == "regenerate_with_feedback"`, apply the user's feedback, regenerate that asset, and record a new receipt.
   - Otherwise execute the returned production stage (NotebookLM -> Pomelli -> Stitch MCP -> Flow Cast Posters -> Flow 8 Shots + Genie 4 -> Flow Music -> HyperFrames Endcard -> FFmpeg Master -> 7 Mechanical Reliability Gates).
5. Record a SHA-256 receipt after every produced file so progress and SHA-256-bound reviews are 100% resumable.
6. Finish only when `studio_verify_all` outputs `"overall_pass": true` and `exports/gates-sheet.jpg`.
