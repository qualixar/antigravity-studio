"""Conversation mode (0.3.2): the studio talks with the person, one artifact and one question at a time.

Every picture, script, clip or change the agent makes is shown twice: in the chat (``chat_markdown``,
pasted as-is) and in the project folder (``review/conversation.jsonl`` for tools, ``review/CONVERSATION.md``
for people, and the timeline at the bottom of ``review/index.html``). The person's answer is recorded
with ``studio_reply``, so the next session, or another agent, reads the decisions from disk instead
of from a chat it never saw.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import safe_resolve_inside, sha256_file, utc_now_iso
from antigravity_studio.project_view import fix_input, project_path
from antigravity_studio.tool_registry import studio_tool

LOG_REL = "review/conversation.jsonl"
MARKDOWN_REL = "review/CONVERSATION.md"
EXCERPT_LINES = 40
MAX_TEXT = 4000
DECISIONS = ("approve", "change", "reject")
_KINDS = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".gif"},
    "video": {".mp4", ".mov", ".webm", ".m4v"},
    "audio": {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"},
    "text": {".md", ".txt", ".json", ".srt", ".vtt", ".csv", ".yaml", ".yml", ".html"},
}

# One rule, quoted by the MCP server instructions and checked against every shipped skill by a test.
CONVERSATION_RULE = (
    "Conversation mode: work WITH the person, never silently. After anything you generate or change "
    "(script, prompt, image, keyframe, clip, voice, mix, cut, blog, settings), call studio_present with the "
    "stage, a short plain description, the project files and one question; paste its chat_markdown into the "
    "chat as-is so the person sees the picture, the excerpt or the change right there, and it is also saved "
    "in review/CONVERSATION.md. Ask one question at a time, wait for the answer, record it with "
    "studio_reply, then act on it. Say the cost before any paid step."
)


def _kind(path: Path) -> str:
    suffix = path.suffix.lower()
    return next((kind for kind, suffixes in _KINDS.items() if suffix in suffixes), "file")


def _clean_text(text: str, field: str) -> str:
    value = (text or "").strip()
    if not value:
        raise fix_input("empty_text", f"The {field} is empty.", f"Write a short {field} for the person.")
    return value[:MAX_TEXT]


def _resolve(root: Path, raw: str) -> tuple[str, Path]:
    candidate = Path(raw).expanduser()
    rel = raw
    if candidate.is_absolute():
        try:
            rel = candidate.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            rel = raw
    try:
        path = safe_resolve_inside(root, rel)
    except ValueError:
        path = None
    if path is None or not path.is_file():
        raise fix_input("file_not_in_project", f"{raw} is not a file inside the project.",
                        "Save the file into the project folder first, then present it.")
    return Path(rel).as_posix(), path


def _excerpt(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    more = f"\n... ({len(lines) - EXCERPT_LINES} more lines in the file)" if len(lines) > EXCERPT_LINES else ""
    return "\n".join(lines[:EXCERPT_LINES]) + more


def _file_block(item: dict[str, Any], path: Path) -> str:
    name, abs_path = path.name, str(path.resolve())
    if item["kind"] == "image":
        return f"![{name}]({abs_path})\n`{item['path']}`"
    if item["kind"] == "text":
        return f"`{item['path']}`\n```\n{_excerpt(path)}\n```"
    return f"{item['kind'].capitalize()}: [{name}]({abs_path}) (`{item['path']}`)"


def _append(root: Path, entry: dict[str, Any], markdown: str) -> None:
    log = root / LOG_REL
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    md = root / MARKDOWN_REL
    if not md.exists():
        md.write_text("# Conversation\n\nWhat the studio showed and what the person decided, oldest first.\n",
                      encoding="utf-8")
    with md.open("a", encoding="utf-8") as handle:
        handle.write("\n" + markdown + "\n")


def _log_markdown(entry: dict[str, Any]) -> str:
    who = "Studio" if entry["role"] == "studio" else "Person"
    lines = [f"### {entry['ts']} · {who} · {entry['stage']}", "", entry["text"]]
    for rel in entry.get("files", []):
        prefix = "!" if Path(rel).suffix.lower() in _KINDS["image"] else ""
        lines.append(f"{prefix}[{Path(rel).name}](../{rel})")
    if entry.get("decision"):
        lines.append(f"Decision: **{entry['decision']}**")
    if entry.get("question"):
        lines.append(f"**Question:** {entry['question']}")
    return "\n".join(lines)


def _read_log(root: Path) -> list[dict[str, Any]]:
    log = root / LOG_REL
    if not log.is_file():
        return []
    entries = []
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def conversation_state(root: Path) -> dict[str, Any]:
    """The open question (if any) and the rule, attached to stage next so every agent sees both each step."""
    entries = _read_log(root) if root.is_dir() else []
    waiting = bool(entries) and entries[-1]["role"] == "studio" and bool(entries[-1].get("question"))
    return {"waiting_for_person": waiting, "open_question": entries[-1].get("question") if waiting else None,
            "rule": CONVERSATION_RULE}


@studio_tool("studio_present", cli=("present",))
def studio_present(
    project_dir: str, stage: str, text: str, files: list[str] | None = None, question: str | None = None,
) -> dict[str, Any]:
    """Show an artifact or change to the person: returns chat_markdown to paste and logs it in the project."""
    root = project_path(project_dir)
    body = _clean_text(text, "description")
    items, blocks = [], []
    for raw in files or []:
        rel, path = _resolve(root, raw)
        item = {"path": rel, "abs_path": str(path.resolve()), "kind": _kind(path), "sha256": sha256_file(path)}
        items.append(item)
        blocks.append(_file_block(item, path))
    ask = (question or "").strip() or None
    entry = {"ts": utc_now_iso(), "role": "studio", "stage": stage.strip() or "general", "text": body,
             "files": [i["path"] for i in items], "question": ask}
    _append(root, entry, _log_markdown(entry))
    chat = "\n\n".join([body, *blocks] + ([f"**{ask}**"] if ask else []))
    return {
        "ok": True, "chat_markdown": chat, "ask": ask, "files": items,
        "log": {"jsonl": LOG_REL, "markdown": MARKDOWN_REL},
        "next_step": ("Paste chat_markdown into the chat as-is. " + (
            "Wait for the person's answer and record it with studio_reply before going on." if ask
            else "Carry on; nothing is waiting for the person.")),
    }


@studio_tool("studio_reply", cli=("reply",))
def studio_reply(project_dir: str, stage: str, text: str, decision: str | None = None) -> dict[str, Any]:
    """Record the person's answer (their words, plus approve, change or reject) in the project conversation."""
    root = project_path(project_dir)
    body = _clean_text(text, "reply")
    if decision is not None and decision not in DECISIONS:
        raise fix_input("bad_decision", f"decision must be one of {', '.join(DECISIONS)}.",
                        "Pass approve, change or reject, or leave it out.")
    entry = {"ts": utc_now_iso(), "role": "person", "stage": stage.strip() or "general", "text": body,
             "files": [], "decision": decision}
    _append(root, entry, _log_markdown(entry))
    return {"ok": True, "entry": entry,
            "next_step": "Act on the person's words now, then present the result with studio_present."}


@studio_tool("studio_conversation", cli=("conversation",))
def studio_conversation(project_dir: str, last: int = 20) -> dict[str, Any]:
    """Read back the project conversation: what was shown, what the person decided, and any open question."""
    root = project_path(project_dir)
    entries = _read_log(root)
    return {"ok": True, "entries": entries[-max(1, last):], "total": len(entries), **conversation_state(root)}
