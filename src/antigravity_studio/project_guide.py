"""The agent guide every studio project carries (0.3.2).

Whichever agent opens a film folder (Antigravity, Claude Code, Codex, Gemini) reads its own file:
AGENTS.md (Codex, Antigravity and most agents), CLAUDE.md (Claude Code), GEMINI.md (Gemini and Antigravity)
and .agents/rules/antigravity-studio.md (an always-on Antigravity workspace rule). All of them hold the same
text, so every agent runs the film the same way: in conversation with the person, showing
every artifact in the chat and in the folder, one question at a time.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio.project_view import project_path
from antigravity_studio.tool_registry import studio_tool

GUIDE_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".agents/rules/antigravity-studio.md")
# Antigravity loads workspace rules from .agents/rules/*.md; always_on keeps them in every conversation.
_RULE_FRONTMATTER = "---\ntrigger: always_on\n---\n\n"
MARKER = "<!-- antigravity-studio agent guide -->"

GUIDE = f"""{MARKER}
# How to run this film (for any AI agent)

This folder is an Antigravity Studio project. Use the `studio_*` MCP tools (or the `agstudio` CLI).
State lives on disk; read it back with `studio_stage_next`, `studio_conversation` and the status tools
before you claim anything. Never trust memory of an earlier chat.

## Conversation mode (always on)

You make this film WITH the person, in a conversation. Nothing is generated or changed silently.

1. **Show everything, in two places.** After you write or change anything (brief, script, scene
   breakdown, shot prompt, cast plate, keyframe, clip, voice line, music, cut, thumbnail, blog,
   settings), call `studio_present` with the stage, two or three plain sentences on what it is and what
   changed, the project files, and one question. Paste its `chat_markdown` into the chat exactly as
   returned: pictures appear inline, scripts as an excerpt, clips as a link with their contact strip.
   The same entry is saved in `review/CONVERSATION.md` and on the review page.
2. **One question at a time.** Ask one clear question, then stop and wait. Do not stack questions,
   and do not guess the answer.
3. **Record the answer.** Call `studio_reply` with the person's words and, when they decide,
   `approve`, `change` or `reject`. Then act on exactly what they said and present the result again.
4. **Changes are shown as changes.** When you revise something, say what changed (before and after,
   or the lines you edited) and present the new file. Keep old versions; never overwrite an approved
   file without telling the person.
5. **Money first.** Before any paid step, say what it costs (`studio_budget_status`) and ask.
6. **Never approve for the person.** Approvals (`studio_cast_approve`, `studio_storyboard_approve`,
   `studio_take_choose`, `studio_review_step`) follow the person's own words in the chat.
7. **Gates are the truth.** Quote a failed check's message and its fix; never call a step done on a FAIL.
8. **Picking up again.** At the start of every session, call `studio_conversation`. If
   `waiting_for_person` is true, ask the open question again before doing anything else.

## The order of work

Brief, then cast and world (characters, locations, style bible), then scene breakdown (each scene's
action and camera coverage, one shot per angle), then script and shot prompts (`studio_lint_prompts`
until clean), then storyboard keyframes, then shots (takes, checks, reshoots), then voice and music,
then the cut and export. `studio_stage_next` always says which stage is next and who acts.

## Prompts

Each shot prompt stands alone: who, wardrobe, place, what happens second by second, one camera move,
any spoken line in quotes (or "No dialogue, no voices, no speech." with `speech_mode: none`), sound,
look and an `Avoid:` line. No franchise or brand names anywhere, not even in `Avoid:`. No people in a
shot who are not in its cast list.
"""


def write_guide(project_dir: Path, *, force: bool = False) -> list[str]:
    """Write the guide files. An existing file that is not ours is left alone unless force is set."""
    written = []
    for name in GUIDE_FILES:
        path = project_dir / name
        try:
            if path.exists() and not force and MARKER not in path.read_text(encoding="utf-8", errors="replace"):
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text((_RULE_FRONTMATTER if name.startswith(".agents/") else "") + GUIDE, encoding="utf-8")
        except OSError:
            continue
        written.append(name)
    return written


@studio_tool("studio_agent_guide", cli=("guide", "write"))
def studio_agent_guide(project_dir: str, force: bool = False) -> dict[str, Any]:
    """Write AGENTS.md, CLAUDE.md, GEMINI.md and an Antigravity rule into a project so any agent runs it in conversation mode."""
    root = project_path(project_dir)
    written = write_guide(root, force=force)
    skipped = [name for name in GUIDE_FILES if name not in written]
    return {"ok": True, "written": written, "skipped": skipped,
            "next_step": ("Done. Agents opened in this folder now follow conversation mode." if not skipped else
                          "Some files already had your own text and were kept; pass force to replace them.")}
