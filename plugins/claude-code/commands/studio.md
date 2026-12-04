---
description: Start or continue a film, Short or brand film with Antigravity Studio, as a conversation.
argument-hint: "[what you want to make, or a project folder]"
---

Make this with Antigravity Studio, following the `antigravity-studio` skill:

> $ARGUMENTS

1. If this folder (or the folder named above) holds `movie.manifest.json`, `faceless.manifest.json` or
   `studio.manifest.json`, continue that project: call `studio_conversation` and ask any open question first, then
   `studio_stage_next` or `studio_next_step`.
2. Otherwise ask the person, in one question, what they want to make and where to keep it, then start it with the
   matching skill: `studio-film`, `studio-short` or `studio-brand`.
3. Present every result with `studio_present` and wait for the person's answer before the next step.
