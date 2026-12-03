"""The v0.3 tool registry: one typed function -> MCP tool + CLI command, never a stack trace."""

from __future__ import annotations

import argparse

import pytest

from antigravity_studio import tool_registry as reg
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure


@pytest.fixture()
def clean_registry(monkeypatch):
    monkeypatch.setattr(reg, "_REGISTRY", {})
    monkeypatch.setattr(reg, "TOOL_MODULES", ())
    return reg


def _parser_with(registry, reserved=frozenset()):
    parser = argparse.ArgumentParser(prog="agstudio")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in reserved:
        sub.add_parser(name)
    registry.add_cli_commands(sub, set(reserved))
    return parser


def test_tool_is_exposed_on_cli_with_typed_flags(clean_registry):
    @clean_registry.studio_tool("studio_demo_add", cli=("demo", "add"))
    def demo_add(a: int, b: int = 2, label: str | None = None, loud: bool = False,
                 tags: list[str] | None = None) -> dict:
        """Add two numbers."""
        return {"ok": True, "sum": a + b, "label": label, "loud": loud, "tags": tags}

    args = _parser_with(clean_registry).parse_args(
        ["demo", "add", "--a", "3", "--label", "x", "--loud", "--tags", "p", "q", "--json"])
    out = clean_registry.run_cli_tool(args)
    assert out == {"ok": True, "sum": 5, "label": "x", "loud": True, "tags": ["p", "q"]}
    assert args.as_json is True


def test_missing_required_flag_is_a_usage_error(clean_registry):
    @clean_registry.studio_tool("studio_need", cli=("need",))
    def need(path: str) -> dict:
        return {"ok": True}

    with pytest.raises(SystemExit):
        _parser_with(clean_registry).parse_args(["need"])


def test_failures_become_plain_payloads_never_tracebacks(clean_registry):
    @clean_registry.studio_tool("studio_boom", cli=("boom",))
    def boom() -> dict:
        raise StudioError(StudioFailure(ErrorClass.AUTH, "auth_failed", "Key refused.", "Reconnect.",
                                        {"kind": "run", "command": "agstudio connect google"}))

    @clean_registry.studio_tool("studio_crash", cli=("crash",))
    def crash() -> dict:
        raise RuntimeError("internal detail with AIzaSyDUMMYDUMMYDUMMYDUMMYDUMMY12")

    spec = {s.name: s for s in clean_registry.registered_tools()}
    out = clean_registry.call_tool(spec["studio_boom"], {})
    assert out["ok"] is False and out["error_class"] == "AUTH" and "detail" not in out
    crashed = clean_registry.call_tool(spec["studio_crash"], {})
    assert crashed["ok"] is False and "AIza" not in repr(crashed)


def test_collision_with_hand_written_command_is_rejected(clean_registry):
    @clean_registry.studio_tool("studio_movie_x", cli=("movie", "x"))
    def movie_x() -> dict:
        return {"ok": True}

    with pytest.raises(ValueError, match="collides"):
        _parser_with(clean_registry, reserved={"movie"})


@pytest.mark.parametrize("bad", ["bad_name", "studio_ok"])
def test_registration_validates_name_and_signature(clean_registry, bad):
    if bad == "bad_name":
        with pytest.raises(ValueError):
            clean_registry.studio_tool(bad, cli=("x",))
        return
    with pytest.raises(TypeError):
        @clean_registry.studio_tool(bad, cli=("ok",))
        def unannotated(x) -> dict:
            return {"ok": True}


def test_mcp_registration_uses_same_function(clean_registry):
    calls = []

    @clean_registry.studio_tool("studio_ping", cli=("ping",))
    def ping(message: str = "hi") -> dict:
        """Ping."""
        return {"ok": True, "message": message}

    class FakeMCP:
        def add_tool(self, fn, name, description):
            calls.append((name, description, fn(message="yo")))

    assert clean_registry.register_mcp(FakeMCP()) == 1
    assert calls == [("studio_ping", "Ping.", {"ok": True, "message": "yo"})]


def test_cli_failure_text_shows_the_message_and_registry_facts():
    """Live finding (3 Dec clean install): a failed setup printed only '[FAIL]' and the action."""
    from antigravity_studio.cli import _format_human

    text = _format_human({"ok": False, "error_class": "FIX_INPUT", "code": "invalid_setup_option",
                          "message": "Lanes must be one or more of F, K, H.", "action": "Correct the option."})
    assert "Lanes must be one or more" in text and "invalid_setup_option" in text
    facts = _format_human({"ok": True, "video": "demo.mp4", "seconds": 20, "nested": {"x": 1}})
    assert "video: demo.mp4" in facts and "seconds: 20" in facts and "nested" not in facts
