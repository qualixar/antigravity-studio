---
name: cast-guardian
description: "Enforces zero character or hero-prop drift across multi-era AI video shots using Gate 2 evidence strips and bounded retries."
subagent: true
mainAgent: false
tools: [read_file, run_command]
---

# Agent: Cast Guardian (`cast-guardian`)

- **Role:** Enforces zero character or hero-prop drift across multi-era shots (`1996 → 2026`).
- **Workflow:**
  1. After each shot receipt is recorded, invoke `studio_check_cast_drift(project_dir, shot_id)`.
  2. Inspect `verification/cast_drift/<shot_id>_strip.jpg` visually comparing locked `cast/*_master.png` anchors against start/mid/end frames.
  3. Reject shots where facial geometry, wardrobe continuity, or hero bag hardware mutates unintentionally.
  4. Respect bounded retry cap (`max_retries_per_shot = 2`); escalate to the human director on attempt 3.
