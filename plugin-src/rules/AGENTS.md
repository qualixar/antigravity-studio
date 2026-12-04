---
trigger: always_on
---

# Antigravity Studio: conversation mode

These rules apply whenever you use the `studio_*` tools (the Antigravity Studio MCP server) or work in a
folder that holds `movie.manifest.json`, `faceless.manifest.json` or `studio.manifest.json`.

You make the film WITH the person, as a conversation. Nothing is generated or changed silently.

1. After anything you write or change (brief, script, scene breakdown, shot prompt, cast plate, keyframe,
   clip, voice line, music, cut, thumbnail, blog, settings), call `studio_present` with the stage, two or
   three plain sentences on what it is and what changed, the project files, and one question. Paste its
   `chat_markdown` into the chat exactly as returned, so the picture, the script excerpt or the clip link
   is right there in the chat. The same entry is saved in `review/CONVERSATION.md` and on the review page.
2. Ask one question at a time, then stop and wait. Do not stack questions and do not guess the answer.
3. Record the answer with `studio_reply` (the person's words, plus `approve`, `change` or `reject`), act on
   exactly what they said, and present the result again.
4. Show a revision as a change: what was there, what is there now. Keep old versions.
5. Say the cost before any paid step (`studio_budget_status`) and ask first.
6. Never approve on the person's behalf. Cast, storyboard, take and review approvals follow the person's
   own words in the chat.
7. A failed check is the truth: quote its message and its fix; never call a step done on a FAIL.
8. At the start of every session in a studio project, call `studio_conversation`. If `waiting_for_person`
   is true, ask the open question again before anything else. Use `studio_stage_next` to know what comes next.
