"""WS7: every MCP tool has a CLI command an agent can call with --json (and vice versa for the registry)."""

from __future__ import annotations

import asyncio

from antigravity_studio import tool_registry
from antigravity_studio.cli import build_parser
from antigravity_studio.mcp_server import mcp

# Hand-written v0.1-v0.2 tools -> their CLI command path. A new hand-written MCP tool must be added
# here with its CLI twin, or (preferred) be written once through tool_registry.studio_tool.
LEGACY_MCP_TO_CLI: dict[str, tuple[str, ...]] = {
    "studio_check_cast_drift": ("drift",),
    "studio_doctor": ("doctor",),
    "studio_export_desktop": ("export-desktop",),
    "studio_ingest_downloads": ("ingest",),
    "studio_init": ("init",),
    "studio_master_av": ("master",),
    "studio_movie_cast_check": ("movie", "cast-check"),
    "studio_movie_init": ("movie", "init"),
    "studio_movie_mix": ("movie", "mix"),
    "studio_movie_status": ("movie", "status"),
    "studio_next_step": ("next",),
    "studio_record_control": ("record",),
    "studio_record_failure": ("record-failure",),
    "studio_record_receipt": ("receipt",),
    "studio_render_hyperframes": ("render-endcard",),
    "studio_render_short_reel": ("render-reel",),
    "studio_review_step": ("review",),
    "studio_set_mode": ("mode",),
    "studio_status": ("status",),
    "studio_validate": ("validate",),
    "studio_verify_all": ("verify",),
    "studio_verify_copyright": ("verify-copyright",),
    "studio_watch_downloads": ("watch-downloads",),
}


def _mcp_tool_names() -> set[str]:
    return {tool.name for tool in asyncio.run(mcp.list_tools())}


def _cli_has(path: tuple[str, ...]) -> bool:
    action = next(a for a in build_parser()._actions if a.dest == "command")
    parser = action.choices.get(path[0])
    for token in path[1:]:
        if parser is None:
            return False
        sub = next((a for a in parser._actions if getattr(a, "choices", None) and token in a.choices), None)
        parser = sub.choices[token] if sub else None
    return parser is not None


def test_every_mcp_tool_has_a_cli_command():
    registry = {spec.name: spec.cli for spec in tool_registry.load_all()}
    expected = {**LEGACY_MCP_TO_CLI, **registry}
    unmapped = sorted(_mcp_tool_names() - set(expected))
    assert not unmapped, f"MCP tools without a CLI twin: {unmapped}"
    missing = sorted(name for name, path in expected.items() if not _cli_has(path))
    assert not missing, f"CLI commands missing for: {missing}"


def test_every_registry_tool_is_on_mcp():
    names = {spec.name for spec in tool_registry.load_all()}
    assert names <= _mcp_tool_names()


def test_registry_tools_accept_json_flag():
    for spec in tool_registry.load_all():
        args = ["--json"]
        assert _cli_has(spec.cli), spec.name
        # parse with only --json when the tool has no required params; otherwise just check the flag exists
        action = next(a for a in build_parser()._actions if a.dest == "command")
        parser = action.choices[spec.cli[0]]
        for token in spec.cli[1:]:
            parser = next(a for a in parser._actions if getattr(a, "choices", None) and token in a.choices).choices[token]
        assert any("--json" in a.option_strings for a in parser._actions), (spec.name, args)
