---
name: studio-brand
description: "Make a brand film or product commercial with Antigravity Studio in Director Mode: research brief, product stills, brand reveal, Flow shots, music, deterministic end card, -14 LUFS master, the 7 gates and a verified Desktop launch package. Use when the person wants an ad, commercial, product launch video or brand film."
---

# Brand films

A brand film runs on `studio.manifest.json` and a fixed sequence of stages. Director Mode (the default) pauses after
every artifact for the person's approval or direction.

1. `studio_init` scaffolds the project (`execution_mode` `director`; `autopilot` runs without pauses and is chosen
   only by the person, with `studio_set_mode`).
2. Loop on `studio_next_step` and do exactly the step it returns, nothing else:
   - When it returns `await_user_review`, show the artifact (its path, and the drift strip for a shot), ask for
     approval or direction, and record the answer with `studio_review_step` (`approved`, `feedback`). The approval
     is bound to the file's SHA-256, so a changed file needs a new review.
   - When it returns `regenerate_with_feedback`, apply the feedback, make the asset again and record a new receipt.
   - Otherwise make the stage it names (research brief, product stills, brand reveal, cast posters, shots, music,
     end card) in the tool it names, then `studio_record_receipt` for the file.
3. After the person downloads from Flow, Flow Music, Genie or Stitch: `studio_watch_downloads` copies and verifies
   the files (it never moves them), then `studio_ingest_downloads` binds each to its shot.
4. `studio_check_cast_drift` (Gate 2) for each character shot; present the strip.
5. `studio_render_hyperframes` renders the end card (`endcard`) or brand reveal (`brand_reveal`) deterministically.
6. `studio_master_av` normalises every shot, mixes the verified score and masters to -14 LUFS.
7. `studio_verify_all` runs the 7 gates; `studio_verify_copyright` on its own is Gate 7. Quote any FAIL verbatim,
   fix the cause and run it again.
8. `studio_export_desktop` packages the verified master, thumbnail, captions and SEO text. It refuses an unverified
   master.

A failed attempt is recorded with `studio_record_failure`; retries are bounded by the manifest, after which the
person decides.
