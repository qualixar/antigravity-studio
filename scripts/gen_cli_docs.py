"""Regenerate the command tree and table in docs/cli.md from the real parser and tool registry.

Usage: ``uv run python scripts/gen_cli_docs.py`` (rewrites docs/cli.md in place) or ``--check`` (exit 1 when
the page is out of date). The page is generated, so it always matches the code.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from antigravity_studio import tool_registry
from antigravity_studio.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "cli.md"
START = "```text\nagstudio mcp"  # the block starts with the mcp command, whatever its flags
END_MARK = "## Regenerating this page"

# Hand-written commands that are also MCP tools (the registry covers the rest).
LEGACY_MCP: dict[str, str] = {
    "drift": "studio_check_cast_drift", "doctor": "studio_doctor", "export-desktop": "studio_export_desktop",
    "ingest": "studio_ingest_downloads", "init": "studio_init", "master": "studio_master_av",
    "movie cast-check": "studio_movie_cast_check", "movie init": "studio_movie_init", "movie mix": "studio_movie_mix",
    "movie status": "studio_movie_status", "next": "studio_next_step", "record": "studio_record_control",
    "record-failure": "studio_record_failure", "receipt": "studio_record_receipt",
    "render-endcard": "studio_render_hyperframes", "render-reel": "studio_render_short_reel",
    "review": "studio_review_step", "mode": "studio_set_mode", "status": "studio_status",
    "validate": "studio_validate", "verify": "studio_verify_all", "verify-copyright": "studio_verify_copyright",
    "watch-downloads": "studio_watch_downloads",
}


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    return next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)


def _usage(parser: argparse.ArgumentParser) -> str:
    parts: list[str] = []
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction) or action.dest in ("as_json", "_studio_tool"):
            continue
        if not action.option_strings:
            parts.append(f"<{action.dest}>")
            continue
        flag = action.option_strings[-1] if len(action.option_strings) > 1 else action.option_strings[0]
        if isinstance(action, argparse.BooleanOptionalAction):
            flag = "/".join(action.option_strings)
        parts.append(flag if action.required else f"[{flag}]")
    return " ".join(parts)


def walk(parser: argparse.ArgumentParser, prefix: tuple[str, ...] = ()) -> list[tuple[str, str, str]]:
    """[(command path, usage, help)] for every leaf command, in parser order."""
    out: list[tuple[str, str, str]] = []
    sub = _subparsers(parser)
    if sub is None:
        return out
    helps = {a.dest: (a.help or "") for a in sub._choices_actions}
    for name, child in sub.choices.items():
        path = (*prefix, name)
        if _subparsers(child) is not None:
            out.extend(walk(child, path))
        else:
            out.append((" ".join(path), _usage(child), helps.get(name, "")))
    return out


def render() -> str:
    registry = {" ".join(s.cli): s for s in tool_registry.load_all()}
    rows = walk(build_parser())
    tree = "\n".join(f"agstudio {cmd} {usage}".rstrip() for cmd, usage, _ in rows)
    table = ["| Command | MCP tool | What it does |", "|---|---|---|"]
    for cmd, _usage_text, help_text in rows:
        spec = registry.get(cmd)
        tool = spec.name if spec else LEGACY_MCP.get(cmd, "")
        text = (spec.summary.splitlines()[0] if spec else help_text).replace("|", "\\|")
        table.append(f"| `agstudio {cmd}` | {f'`{tool}`' if tool else '-'} | {text} |")
    return f"```text\n{tree}\n```\n\n" + "\n".join(table) + "\n\n"


def rewrite(text: str) -> str:
    start, end = text.index(START), text.index(END_MARK)
    return text[:start] + render() + text[end:]


def main(argv: list[str] | None = None) -> int:
    check = "--check" in (argv if argv is not None else sys.argv[1:])
    current = DOC.read_text(encoding="utf-8")
    fresh = rewrite(current)
    if check:
        return 0 if fresh == current else 1
    DOC.write_text(fresh, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
