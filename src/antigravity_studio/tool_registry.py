"""One typed function -> one MCP tool AND one CLI command (v0.3+ tool surface).

Why: hand-writing every tool twice (mcp_server.py and cli.py) drifts. A tool registered here is
exposed on both surfaces from the same Python signature, so MCP/CLI parity holds by construction
and the parity test only has to prove the registry was loaded.

Contract for a tool function:
- keyword parameters only, annotated as str, int, float, bool, list[str], or Optional of those;
- returns a JSON-serialisable dict with an "ok" key;
- may raise StudioError (or any exception): ``call_tool`` turns it into the plain-language
  failure payload from errors.py, so neither the agent nor the user ever sees a stack trace.

Modules that define tools are listed in TOOL_MODULES and imported by ``load_all``. A missing
module is an error, never a silent skip.
"""

from __future__ import annotations

import argparse
import contextvars
import functools
import importlib
import inspect
import types
import typing
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from antigravity_studio.errors import classify_exception, failure_payload

TOOL_MODULES: tuple[str, ...] = (
    "antigravity_studio.setup_wizard",
    "antigravity_studio.maintenance",
    "antigravity_studio.access_tools",
    "antigravity_studio.review_page",
    "antigravity_studio.script_import",
    "antigravity_studio.templates",
    "antigravity_studio.character_library",
    "antigravity_studio.voices",
    "antigravity_studio.package",
    "antigravity_studio.export_presets",
    "antigravity_studio.production_tools",
    "antigravity_studio.studio_tools",
    "antigravity_studio.stage_graph",
    "antigravity_studio.scene_breakdown",
    "antigravity_studio.faceless",
    "antigravity_studio.ken_burns",
    "antigravity_studio.cuts",
    "antigravity_studio.score",
    "antigravity_studio.browser.tools",
    "antigravity_studio.browser.music_tools",
    "antigravity_studio.progress",
    "antigravity_studio.nightly",
    "antigravity_studio.demo",
    "antigravity_studio.conversation",
    "antigravity_studio.project_guide",
)
_SCALARS = (str, int, float, bool)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    cli: tuple[str, ...]
    func: Callable[..., dict[str, Any]]
    summary: str


_REGISTRY: dict[str, ToolSpec] = {}
# Which surface is running the tool: "cli" (a terminal user) or "mcp" (an agent over stdio). A tool
# that would read stdin or prompt a human must check this, because under MCP stdin is the protocol.
_SURFACE: contextvars.ContextVar[str] = contextvars.ContextVar("agstudio_surface", default="cli")


def current_surface() -> str:
    return _SURFACE.get()


def studio_tool(name: str, cli: tuple[str, ...], summary: str | None = None) -> Callable:
    """Register ``fn`` as MCP tool ``name`` and CLI command ``agstudio <cli...>``."""
    if not name.startswith("studio_"):
        raise ValueError(f"tool name must start with 'studio_': {name}")
    if not cli or not all(part and part == part.lower() for part in cli):
        raise ValueError(f"cli path must be non-empty lowercase tokens: {cli}")

    def decorator(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        _check_signature(name, fn)
        doc = (summary or inspect.getdoc(fn) or name).strip()
        existing = _REGISTRY.get(name)
        if existing is not None and existing.func is not fn:
            raise ValueError(f"tool registered twice: {name}")
        _REGISTRY[name] = ToolSpec(name, tuple(cli), fn, doc)
        return fn

    return decorator


def registered_tools() -> tuple[ToolSpec, ...]:
    return tuple(sorted(_REGISTRY.values(), key=lambda s: s.name))


def load_all() -> tuple[ToolSpec, ...]:
    for module in TOOL_MODULES:
        importlib.import_module(module)
    return registered_tools()


def call_tool(spec: ToolSpec, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Run a tool; never raises. Failures become the user-safe failure payload."""
    try:
        result = spec.func(**kwargs)
    except Exception as exc:  # noqa: BLE001 - the boundary that guarantees no stack traces
        return failure_payload(classify_exception(exc))
    if not isinstance(result, dict):
        raise TypeError(f"{spec.name} must return a dict, got {type(result).__name__}")
    return result


# --------------------------------------------------------------------------- signatures


def _unwrap_optional(annotation: Any) -> Any:
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _param_kind(annotation: Any) -> str:
    inner = _unwrap_optional(annotation)
    if inner in _SCALARS:
        return inner.__name__
    if typing.get_origin(inner) is list and typing.get_args(inner) == (str,):
        return "list"
    raise TypeError(f"unsupported parameter annotation: {annotation!r}")


def _check_signature(name: str, fn: Callable[..., Any]) -> None:
    hints = typing.get_type_hints(fn)
    for param in inspect.signature(fn).parameters.values():
        if param.kind not in (param.KEYWORD_ONLY, param.POSITIONAL_OR_KEYWORD):
            raise TypeError(f"{name}: parameter {param.name} must be a plain keyword parameter")
        if param.name not in hints:
            raise TypeError(f"{name}: parameter {param.name} needs a type annotation")
        _param_kind(hints[param.name])


# --------------------------------------------------------------------------- MCP surface


def register_mcp(mcp: Any, keep: frozenset[str] | None = None) -> int:
    """Add registered tools to an MCPServer (only those in ``keep`` when given). Returns the count added."""
    added = 0
    for spec in load_all():
        if keep is None or spec.name in keep:
            mcp.add_tool(_mcp_wrapper(spec), name=spec.name, description=spec.summary)
            added += 1
    return added


def _mcp_wrapper(spec: ToolSpec) -> Callable[..., dict[str, Any]]:
    @functools.wraps(spec.func)
    def wrapper(**kwargs: Any) -> dict[str, Any]:
        token = _SURFACE.set("mcp")
        try:
            return call_tool(spec, kwargs)
        finally:
            _SURFACE.reset(token)

    return wrapper


# --------------------------------------------------------------------------- CLI surface


def add_cli_commands(sub: argparse._SubParsersAction, reserved: set[str]) -> None:
    """Attach registry commands to the top-level subparsers; ``reserved`` = hand-written commands."""
    groups: dict[str, argparse._SubParsersAction] = {}
    for spec in load_all():
        head, *rest = spec.cli
        if head in reserved:
            raise ValueError(f"CLI command '{head}' for {spec.name} collides with an existing command")
        if not rest:
            parser = sub.add_parser(head, help=spec.summary.splitlines()[0])
        else:
            if head not in groups:
                group_parser = sub.add_parser(head, help=f"{head} commands")
                groups[head] = group_parser.add_subparsers(dest=f"{head}_command", required=True)
            parser = groups[head].add_parser(rest[0], help=spec.summary.splitlines()[0])
        _add_arguments(parser, spec)
        parser.add_argument("--json", dest="as_json", action="store_true", help="Emit machine-readable JSON.")
        parser.set_defaults(_studio_tool=spec.name)


def _add_arguments(parser: argparse.ArgumentParser, spec: ToolSpec) -> None:
    hints = typing.get_type_hints(spec.func)
    for param in inspect.signature(spec.func).parameters.values():
        flag = "--" + param.name.replace("_", "-")
        kind = _param_kind(hints[param.name])
        required = param.default is inspect.Parameter.empty
        default = None if required else param.default
        if kind == "bool":
            parser.add_argument(flag, dest=param.name, action=argparse.BooleanOptionalAction, default=bool(default))
        elif kind == "list":
            parser.add_argument(flag, dest=param.name, nargs="*", default=default, required=required)
        else:
            caster = {"str": str, "int": int, "float": float}[kind]
            parser.add_argument(flag, dest=param.name, type=caster, default=default, required=required)


def run_cli_tool(args: argparse.Namespace) -> dict[str, Any]:
    spec = _REGISTRY[args._studio_tool]
    names = inspect.signature(spec.func).parameters
    return call_tool(spec, {name: getattr(args, name) for name in names})
