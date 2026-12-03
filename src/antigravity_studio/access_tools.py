"""Registry tools for the access lanes: connect a Google key, list models, lanes, budget.

Each function here is one MCP tool and one CLI command (see tool_registry). None of them ever
returns a full API key: results carry the masked form only.
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path
from typing import Any

from antigravity_studio import budget, google_catalog, keystore, lanes
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.tool_registry import current_surface, studio_tool

_PROMPT = "Paste your Google AI Studio API key (input is hidden): "
_TRISTATE = {"yes": True, "true": True, "no": False, "false": False, "unknown": None}
_CLI_KEY_WARNING = (
    "A key typed on the command line can be kept in your shell history; "
    "next time use the hidden prompt or --key-stdin."
)


def _fix(code: str, message: str, action: str) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, code, message, action, {"kind": "edit_input"}))


# --------------------------------------------------------------------------- input seams (patched in tests)


def _stdin_is_tty() -> bool:
    return sys.stdin.isatty()


def _read_stdin() -> str:
    return sys.stdin.read()


def _prompt_secret() -> str:
    return getpass.getpass(_PROMPT, stream=sys.stderr)  # the prompt goes to stderr; typing is hidden


def _probe_browser() -> bool:
    from antigravity_studio import doctor

    return bool(doctor._probe_chrome_cdp().get("live"))


# --------------------------------------------------------------------------- connect


def _no_key_error() -> StudioError:
    return _fix(
        "no_key_given", "No API key was provided.",
        "Pass the key with the key argument, or run agstudio connect google in a terminal "
        "to be asked for it with hidden input.",
    )


def _obtain_key(key: str | None, key_stdin: bool) -> tuple[str, tuple[str, ...]]:
    """Return the key to connect and any warnings about how it was supplied."""
    if key and key_stdin:
        raise _fix("conflicting_inputs", "Give the key one way only.", "Use either key or key_stdin, not both.")
    if key:
        return key, ((_CLI_KEY_WARNING,) if current_surface() == "cli" else ())
    on_cli = current_surface() == "cli"
    if key_stdin:
        if not on_cli:
            raise _fix("stdin_not_available", "Reading the key from standard input only works in a terminal.",
                       "Pass the key with the key argument instead.")
        lines = [ln.strip() for ln in _read_stdin().splitlines() if ln.strip()]
        if not lines:
            raise _no_key_error()
        return lines[0], ()
    if on_cli and _stdin_is_tty():
        value = _prompt_secret().strip()
        if not value:
            raise _no_key_error()
        return value, ()
    raise _no_key_error()


def _env_override_warnings() -> tuple[str, ...]:
    return tuple(
        f"{name} is set in your environment and overrides the stored key; unset it to use the stored one."
        for name in keystore.ENV_NAMES if os.environ.get(name, "").strip()
    )


@studio_tool("studio_connect_google", cli=("connect", "google"))
def studio_connect_google(key: str | None = None, key_stdin: bool = False, remove: bool = False) -> dict[str, Any]:
    """Connect a Google AI Studio API key (checked with one model-list call before it is stored).

    In a terminal, run with no arguments to be asked for the key with hidden input; --key-stdin
    reads it from a pipe. Under MCP, pass the key argument. The key goes to the system keychain,
    or to a private file when the system has none. Use --remove to forget the stored key.
    """
    if remove:
        removed = keystore.delete_key()
        return {"ok": True, "removed_from": list(removed), "warnings": list(_env_override_warnings())}
    value, warnings = _obtain_key(key, key_stdin)
    checked = google_catalog.validate_key(value)  # a key that fails here is never stored
    stored = keystore.store_key(value)
    return {
        "ok": True,
        "stored_in": stored.stored_in,
        "key": stored.masked,
        "models": checked["models"],
        "families": checked["families"],
        "free_tier_notice": lanes.FREE_TIER_NOTICE,
        "warnings": [*warnings, *stored.warnings, *_env_override_warnings()],
    }


# --------------------------------------------------------------------------- models


@studio_tool("studio_models_list", cli=("models", "list"))
def studio_models_list(refresh: bool = False, family: str | None = None) -> dict[str, Any]:
    """List the Gemini models your key can use (cached for a day; --refresh fetches again).

    Family filter: text, image, video, tts, music, embedding or other.
    """
    if family is not None and family not in google_catalog.FAMILIES:
        raise _fix("bad_family", f"'{family}' is not a model family.",
                   f"Choose one of: {', '.join(google_catalog.FAMILIES)}.")
    source = keystore.require_key()
    catalog = google_catalog.get_catalog(source.value, refresh=refresh)
    shown = [m for m in catalog.models if family is None or m.family == family]
    counts: dict[str, int] = {}
    for model in catalog.models:
        counts[model.family] = counts.get(model.family, 0) + 1
    return {
        "ok": True,
        "key": {"source": source.source, "masked": source.masked},
        "cached": catalog.cached,
        "fetched_at": catalog.fetched_at,
        "count": len(shown),
        "families": counts,
        "models": [{"name": m.name, "family": m.family, "methods": list(m.methods)} for m in shown],
        "warnings": [*source.warnings, *catalog.warnings],
    }


# --------------------------------------------------------------------------- lanes


@studio_tool("studio_lanes_status", cli=("lanes", "status"))
def studio_lanes_status(check_browser: bool = False) -> dict[str, Any]:
    """Show which access lanes work and which lane would run each stage, with reasons and costs.

    Never calls Google. Add --check-browser to also test whether Chrome is reachable for Flow.
    """
    config = lanes.load_config()
    source = keystore.resolve_key()
    catalog = google_catalog.cached_catalog(source.value) if source else None
    reachable = _probe_browser() if check_browser else None
    status = lanes.lanes_status(config, source, catalog, reachable)
    return {**status, "warnings": list(source.warnings) if source else []}


def _parse_tristate(word: str) -> bool | None:
    try:
        return _TRISTATE[word.strip().lower()]
    except KeyError:
        raise _fix("bad_lane_config", "Say yes, no or unknown for the Flow subscription.",
                   "Use --has-flow-subscription yes, no or unknown.") from None


@studio_tool("studio_lanes_configure", cli=("lanes", "configure"))
def studio_lanes_configure(
    order: list[str] | None = None,
    lane_f_mode: str | None = None,
    has_flow_subscription: str | None = None,
    acknowledge_free_tier: bool = False,
) -> dict[str, Any]:
    """Set the lane order (F K V H), Flow mode (assisted or auto_submit) and whether you have Flow.

    has_flow_subscription is the text yes, no or unknown (a plain on/off flag cannot say unknown).
    acknowledge_free_tier records that you read the free-tier data-use notice. With no options,
    shows the current settings.
    """
    current = lanes.load_config()
    changes: dict[str, Any] = {}
    if order is not None:
        changes["order"] = tuple(item.strip().upper() for item in order)
    if lane_f_mode is not None:
        changes["lane_f_mode"] = lane_f_mode.strip().lower()
    if has_flow_subscription is not None:
        changes["has_flow_subscription"] = _parse_tristate(has_flow_subscription)
    if acknowledge_free_tier:
        changes["free_tier_acknowledged"] = True
    updated = lanes.with_changes(current, **changes)
    if changes:
        lanes.save_config(updated)
    return {"ok": True, "config": updated.to_dict()}


# --------------------------------------------------------------------------- budget


@studio_tool("studio_budget_status", cli=("budget", "status"))
def studio_budget_status(project_dir: str) -> dict[str, Any]:
    """Show a project's spending limit, what has been spent, and the last few paid steps."""
    return budget.status(Path(project_dir).expanduser())


@studio_tool("studio_budget_set_cap", cli=("budget", "set-cap"))
def studio_budget_set_cap(project_dir: str, usd: float) -> dict[str, Any]:
    """Set a project's spending limit in US dollars (paid steps that would pass it are refused)."""
    return budget.set_cap(Path(project_dir).expanduser(), usd)
