---
name: studio-verify
description: Run the release checks (gates, copyright, music, final cut) before export or upload.
---

Verify the Antigravity Studio project in the folder the person named (or the current folder) as the reliability-gatekeeper would:

1. `studio_verify_all`. Its verdict is `overall_pass`; `ok: true` only means the check ran.
2. Report every failing check with its exact issue text and its fix. Never call the film ready while one fails.
3. Only on `overall_pass: true`, say so and offer the delivery: `studio_export_desktop` for a brand film or a movie,
   or the file `studio_cut_final` returned for a faceless video.
