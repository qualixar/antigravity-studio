---
name: antigravity-studio
description: "Make verified AI films, multi-character movies, faceless videos and 9:16 Shorts with the Antigravity Studio MCP tools (studio_*): Cast Lock keeps the same faces, clothes and places in every shot, Google Flow and API-key lanes make the shots, takes and reshoots, cuts, 7 fail-closed reliability gates and a YouTube copyright gate. Use for any film, movie, video, reel, Short, trailer or launch-video request, and whenever a folder holds movie.manifest.json, faceless.manifest.json or studio.manifest.json."
---

# Antigravity Studio

You drive a fail-closed production studio. State lives on disk (manifests, SHA-256 receipts, gate reports), never
in chat memory: read it back from the tools before you claim any progress.

## First, in every session

1. If the `studio_*` tools are missing, the studio is not installed or not connected: follow the
   `studio-setup` skill. If `studio_doctor` works, run it once and act on its `install_hints`.
2. In a project folder, call `studio_conversation`. If `waiting_for_person` is true, ask the open question again
   before anything else.
3. Ask `studio_stage_next` (Cast Lock films) or `studio_next_step` (brand films) what comes next. Do that step,
   nothing else.

## Conversation mode (always on)

Make every film WITH the person, as a conversation; nothing is generated or changed silently.

- After anything you write or change (brief, script, scene breakdown, prompt, cast plate, keyframe, clip, voice,
  music, cut, thumbnail, settings), call `studio_present` with the stage, a short plain description of what it is
  and what changed, the project files, and one question. Paste its `chat_markdown` into the chat exactly as
  returned, so the picture, script excerpt or clip link shows right there.
- Ask one question at a time, then stop and wait. Record the answer with `studio_reply` (their words plus
  `approve`, `change` or `reject`), act on exactly that, and present the result again.
- Show a revision as a change (what was there, what is there now) and keep the old version.
- Say the cost before any paid step (`studio_budget_status`) and ask first.
- Never approve anything on the person's behalf.

## How much the person approves

That is the project's mode, not a tool list. New projects start in **director** mode: every stage waits for the
person. `studio_stage_mode` can set `producer` (cast, scene breakdown, storyboard and final cut) or `auto` (no
approvals), only when the person asks for it. Flow starts in **assisted** mode: the studio fills Flow in and the
person presses Generate. The gates run in every mode.

## Pick the pipeline

| The person wants | Follow |
|---|---|
| A film or movie with characters | the `studio-film` skill (Cast Lock pipeline) |
| A Short, Reel or faceless video | the `studio-short` skill |
| A brand film or commercial | the `studio-brand` skill |
| The same faces in every shot, or a face check failed | the `studio-cast-lock` skill |
| To install, connect Google, or fix setup | the `studio-setup` skill |

## If a tool you need is not listed

The server may run a smaller tool profile (`core`, `short`, `brand`) to save context. Nothing is lost: find the
tool with `studio_tools_find` (describe what you need), read its arguments with `studio_tool_schema`, and run it
with `studio_tool_call`. It runs with the same checks, approvals and gates as a listed tool. Every tool is also a
terminal command, `agstudio <command> --json`.

## Reading results

Every result has `ok` (gates use `passed`). On `ok: false` read `error_class`, `message` and `action`:
`FIX_INPUT` means correct the input, `RETRYABLE` means try again later, `QUOTA` means wait or raise the limit,
`AUTH` or `CHALLENGE` means the key, sign-in or a CAPTCHA needs the person, `UI_CHANGED` means a Google page changed
(quote its `detail`). A judgement of `NEEDS_HUMAN` or `UNSCORABLE` means show the frames and ask the person. Quote
the `action` text to the person instead of retrying blindly. A gate result is the truth: report a FAIL verbatim, fix the cause and run the gate again; never say done
on a FAIL.

## The release check

`studio_verify_all` is the release check. It passes only when the result has `overall_pass: true`; `ok: true` alone
only means the check ran. What it checks depends on the project:

- **Brand film** (`studio.manifest.json`), the 7 gates: 1 contract (manifest schema, paths, runtime budget) ·
  2 cast drift (hashed references, palette coherence, contact strips) · 3 seams and flicker · 4 loudness (EBU R128)
  · 5 duration and visual tail · 6 evidence sheet · 7 copyright and originality.
- **Movie or faceless video** (`movie.manifest.json`, `faceless.manifest.json`): the manifest, the clips and their
  receipts, cast drift (movies), copyright and originality, music provenance, and a final cut from
  `studio_cut_final` that is unchanged since it was made.

## Hard rules

- Never mute, replace or time-stretch an avatar's own voice.
- Never suggest franchise characters or names, logos or commercial songs. Run `studio_verify_copyright` before any
  export, and rename rather than waive.
- Download Flow clips at their original resolution, never 4K or Upscaled.
- Never bypass a login or CAPTCHA in a browser; stop and hand control to the person.
- `studio_export_desktop` packages brand films and movies. A brand film needs a fresh, passing gate report; a movie
  needs a fresh SHA-256 receipt for its master and a copyright pass, so run `studio_verify_all` first and export
  only on `overall_pass: true`. A faceless video is delivered as the file `studio_cut_final` returns. Pass
  `allow_unverified` only when the person asks and understands the risk.
