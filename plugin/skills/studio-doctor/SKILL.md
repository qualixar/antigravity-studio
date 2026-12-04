---
name: studio-doctor
description: Check that Antigravity Studio is installed and connected, and fix what is missing.
---

Check the Antigravity Studio setup, following the `studio-setup` skill:

1. Call `studio_doctor` (or run `agstudio doctor --json` if the tools are not connected).
2. List what is ready and what is not, in plain words. For each problem, do the fix from `install_hints` or the
   `studio-setup` skill, then run the check again.
3. Anything only the person can do (signing in to Google, pasting an API key into the hidden prompt, restarting the
   app) goes in one short list at the end.
