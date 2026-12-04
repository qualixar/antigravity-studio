# Conversation mode

From 0.3.2 the studio makes every film as a conversation between the agent and the person. Whatever the
agent writes or changes (a brief, script, scene breakdown, prompt, cast plate, keyframe, clip, voice line,
music, cut, thumbnail or blog) is shown in the chat and saved in the project folder at the same time, and
the agent asks one question and waits for the answer before it goes on.

## The three tools

`studio_present` (`agstudio present`) takes the stage, a short plain description, the project files and
one question. It returns `chat_markdown`, which the agent pastes into the chat as-is: pictures appear
inline, text files as an excerpt of the first 40 lines, clips and audio as links. It appends the same
entry to `review/conversation.jsonl` (for tools) and `review/CONVERSATION.md` (for people), and the review
page shows the timeline at the bottom. Files must be inside the project; each one is recorded with its
SHA-256, so a later change to a file is visible.

`studio_reply` (`agstudio reply`) records the person's answer in their own words, with an optional
decision: `approve`, `change` or `reject`.

`studio_conversation` (`agstudio conversation`) reads the timeline back. When the last entry is a studio
question with no reply, `waiting_for_person` is true and `open_question` holds it, so an agent that picks
the project up in a new session asks that question again before doing anything else.

## Every agent gets the same rules

The rules reach each agent where it already looks:

| Agent | Where the rules come from |
|---|---|
| Any MCP client (Antigravity, Claude Code, Codex, Gemini) | the studio MCP server's instructions |
| Antigravity | the `antigravity-studio` plugin skill and the `studio-director` agent |
| Codex and most agents | `AGENTS.md` in the project folder |
| Claude Code | `CLAUDE.md` in the project folder |
| Gemini | `GEMINI.md` in the project folder |

`movie init`, `faceless init` and `init` write the three project files. For a project made with an older
version, run `agstudio guide write --project-dir <folder>`. A file you wrote yourself is kept unless you
pass `--force`.

## Example

```
agstudio present --project-dir ~/Movies/akhada --stage storyboard \
  --text "Shot 3 keyframe: low worm's-eye angle, the warrior mid-leap, dust in the light." \
  --files keyframes/shot_03_start.png --question "Approve shot 3, or what should change?"
agstudio reply --project-dir ~/Movies/akhada --stage storyboard --text "Less dust, keep the angle." --decision change
```
