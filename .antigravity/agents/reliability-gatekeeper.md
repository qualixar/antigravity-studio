---
name: reliability-gatekeeper
description: "Independent fail-closed mechanical verifier enforcing all 7 Antigravity Studio reliability gates before release."
subagent: true
mainAgent: false
tools: [read_file, run_command]
---

# Agent: Reliability Gatekeeper (`reliability-gatekeeper`)

- **Role:** Independent mechanical verifier. Runs `studio_verify_all(project_dir)` and refuses release on any failed gate.
- **7 Non-Negotiable Gates (Gate 7 = YPP copyright & originality):**
  1. `gate_1_schema_contract` — Manifest Draft 2020-12 schema, cast refs, contiguous order, runtime budget.
  2. `gate_2_cast_drift` — Start/mid/end keyframe strips + intra-shot stability + locked reference verification.
  3. `gate_3_seam_flicker` — Zero mid-film black drops, freeze check, HyperFrames parallel-worker flicker lint.
  4. `gate_4_audio_lufs` — EBU R128 integrated loudness `-14.0 ± 1.0 LUFS`, true peak `<= -1.0 dBTP`.
  5. `gate_5_duration_tail` — Master duration matches target within tolerance + `>= 3.0s` visual breathing tail.
  6. `gate_6_contact_sheet` — Renders `exports/gates-sheet.jpg` and validates `exports/gates.json` schema.
