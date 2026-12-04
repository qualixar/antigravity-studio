"""The tool catalog (0.3.3): with a trimmed MCP profile, every unlisted tool is still one call away.

A trimmed server lists three extra tools:

- ``studio_tools_find``: search every studio tool by words in its name or description;
- ``studio_tool_schema``: the exact arguments of one tool;
- ``studio_tool_call``: run any tool by name.

``studio_tool_call`` runs the tool through the full server, so the arguments are checked against the same schema,
and the tool runs the same function with the same approvals, gates and receipts as a listed tool. Nothing here
writes to stdout.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import threading
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from antigravity_studio import tool_profiles
from antigravity_studio.errors import ErrorClass, StudioFailure, failure_payload

FIND_LIMIT = 25

_lock = threading.Lock()
_schemas: dict[str, dict[str, Any]] = {}


def _catalog(full: Any) -> dict[str, dict[str, Any]]:
    """name -> {description, input_schema} for every tool on the full server (read once)."""
    with _lock:
        if not _schemas:
            for tool in asyncio.run(full.list_tools()):
                _schemas[tool.name] = {"description": (tool.description or "").strip(), "input_schema": tool.input_schema}
        return _schemas


def _summary(description: str) -> str:
    return description.splitlines()[0] if description else ""


def _unknown(name: str, known: list[str]) -> dict[str, Any]:
    close = difflib.get_close_matches(name, known, n=3, cutoff=0.5)
    hint = f" Did you mean {', '.join(close)}?" if close else ""
    return failure_payload(StudioFailure(
        ErrorClass.FIX_INPUT, "unknown_tool", f"There is no studio tool named '{name}'.{hint}",
        "Call studio_tools_find to search the tools by what they do.", fix={"suggestions": close},
    ))


def _result_dict(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                parsed = json.loads(text)
            except ValueError:
                return {"ok": not getattr(result, "is_error", False), "text": text}
            return parsed if isinstance(parsed, dict) else {"ok": True, "result": parsed}
    return {"ok": not getattr(result, "is_error", False)}


def add_catalog_tools(server: Any, *, full: Callable[[], Any], listed: frozenset[str]) -> None:
    """Add the three catalog tools to a trimmed server. ``full`` returns the server that has every tool."""

    def studio_tools_find(query: str = "", limit: int = FIND_LIMIT) -> dict[str, Any]:
        """Search every Antigravity Studio tool, including the ones this profile does not list.

        Matches all words of ``query`` against each tool's name and description (empty query = every tool).
        Then read a tool's arguments with studio_tool_schema and run it with studio_tool_call.
        """
        words = [w for w in query.lower().split() if w]
        rows = []
        for name, info in sorted(_catalog(full()).items()):
            haystack = f"{name} {info['description']}".lower()
            if all(w in haystack for w in words):
                rows.append({"name": name, "summary": _summary(info["description"]), "listed": name in listed,
                             "profiles": tool_profiles.membership(name)})
        cap = max(1, min(int(limit), 200))
        return {"ok": True, "query": query, "matches": len(rows), "tools": rows[:cap], "truncated": len(rows) > cap}

    def studio_tool_schema(name: str) -> dict[str, Any]:
        """The description and exact JSON input schema of one Antigravity Studio tool, listed or not."""
        catalog = _catalog(full())
        if name not in catalog:
            return _unknown(name, list(catalog))
        info = catalog[name]
        return {"ok": True, "name": name, "listed": name in listed, "description": info["description"],
                "input_schema": info["input_schema"], "call_with": "studio_tool_call"}

    def studio_tool_call(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run an Antigravity Studio tool that this profile does not list, by name with its arguments.

        Find it with studio_tools_find and read its arguments with studio_tool_schema first. It runs exactly as a
        listed tool would: same argument checks, same approvals, gates and receipts. Listed tools are called
        directly, not through here. Returns that tool's own result.
        """
        catalog = _catalog(full())
        if name in tool_profiles.CATALOG_TOOLS or name not in catalog:
            return _unknown(name, list(catalog))
        if name in listed:
            # A listed tool is called directly, so any per-tool permission the host applies to it still holds.
            return failure_payload(StudioFailure(
                ErrorClass.FIX_INPUT, "tool_is_listed", f"{name} is listed by this server; call it directly.",
                f"Call {name} itself instead of studio_tool_call.", fix={"tool": name},
            ))
        try:
            result = asyncio.run(full().call_tool(name, dict(arguments or {})))
        except UnexpectedToolError as exc:  # a crash inside the tool, not the caller's arguments
            return failure_payload(StudioFailure(
                ErrorClass.INTERNAL, "tool_failed", f"{name} failed while running.",
                "Tell the person what you were doing; run studio_doctor and try once more.",
                fix={"tool": name}, detail=str(exc.__cause__ or exc),
            ))
        except ToolError as exc:  # schema validation, or a failure the tool reported on purpose
            return failure_payload(StudioFailure(
                ErrorClass.FIX_INPUT, "invalid_arguments", f"{name} did not accept the call: {exc}",
                f"Call studio_tool_schema with name '{name}' and send arguments that match its input_schema.",
                fix={"tool": name},
            ))
        return _result_dict(result)

    for fn in (studio_tools_find, studio_tool_schema, studio_tool_call):
        server.add_tool(fn)
