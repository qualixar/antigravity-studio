"""`agstudio setup` / MCP `studio_setup`: one guided first-run that never leaves you guessing.

The wizard asks at most four plain questions, and only when a person is typing at a terminal. Prompts
go to STDERR so that stdout stays clean for ``--json`` and for MCP. Every step is recorded as
``{step, ok, detail, fix?}``; a failed download never stops the rest of setup.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from antigravity_studio.doctor import run_doctor
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure, classify_exception
from antigravity_studio.fetch import fetch_allowlisted
from antigravity_studio.paths import mark_data_dir, user_data_dir
from antigravity_studio.plugin_install import (
    PLUGIN_NAME,
    TARGETS,
    antigravity_plugins_root,
    install_plugin,
)
from antigravity_studio.runtimes import ensure_runtime, resolve_node
from antigravity_studio.skills_install import COMPANIONS, install_skills
from antigravity_studio.tool_registry import studio_tool

LANE_CHOICES = ("F", "K", "H")
HOST_CHOICES = tuple(t for t in TARGETS if t != "all")
SKILL_HOSTS = ("antigravity", "claude-code")
LANES_FILE = "lanes.json"
Step = dict[str, Any]


@dataclass(frozen=True)
class SetupOptions:
    yes: bool = False
    lanes: list[str] | None = None
    hosts: list[str] | None = None
    with_identity: bool = True
    with_browser: bool = True
    with_node: bool = False
    skip_hosts: bool = False
    dry_run: bool = False
    with_skills: bool = True


# --------------------------------------------------------------------------- real collaborators


def detect_hosts() -> list[str]:
    """Hosts whose config folder exists on this computer (never creates anything)."""
    home = Path.home()
    found: list[str] = []
    if (home / ".gemini").is_dir() or antigravity_plugins_root().parent.is_dir():
        found.append("antigravity")
    if (home / ".claude").is_dir():
        found.append("claude-code")
    if sys.platform == "darwin" and Path("/Applications/Gemini.app").exists():
        found.append("gemini-app")
    if Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser().is_dir():
        found.append("codex")
    return found


def skill_present(host: str, name: str) -> bool:
    """Is the companion skill already installed for this host?"""
    if host == "antigravity":
        return (antigravity_plugins_root() / PLUGIN_NAME / "skills" / name).is_dir()
    if host == "claude-code":
        return (Path.home() / ".claude" / "skills" / name).is_dir()
    return False


def _stdin_is_tty() -> bool:
    try:
        return bool(sys.stdin is not None and sys.stdin.isatty())
    except (ValueError, OSError):
        return False


def _ask_stderr(prompt: str) -> str:
    """Show ``prompt`` on stderr (stdout is reserved for results) and read one answer."""
    print(prompt, end="", file=sys.stderr, flush=True)
    return input()


@dataclass(frozen=True)
class SetupDeps:
    """Everything setup touches outside itself, so tests can swap each piece."""

    fetcher: Callable[..., Any] = fetch_allowlisted
    platform: str | None = None
    dest_root: Path | None = None
    detect_hosts: Callable[[], list[str]] = detect_hosts
    install_plugin: Callable[..., dict[str, Any]] = install_plugin
    install_skills: Callable[..., dict[str, Any]] = install_skills
    skill_present: Callable[[str, str], bool] = skill_present
    doctor: Callable[[], dict[str, Any]] = run_doctor
    is_tty: Callable[[], bool] = _stdin_is_tty
    ask: Callable[[str], str] = _ask_stderr
    data_dir: Callable[[], Path] = user_data_dir
    resolve_node: Callable[[], str | None] = resolve_node


def default_deps() -> SetupDeps:
    return SetupDeps()


# --------------------------------------------------------------------------- steps


def _step(name: str, ok: bool, detail: str, fix: dict[str, Any] | None = None) -> Step:
    step: Step = {"step": name, "ok": ok, "detail": detail}
    if fix:
        step["fix"] = dict(fix)
    return step


def _exc_step(name: str, exc: BaseException) -> Step:
    failure = classify_exception(exc)
    return _step(name, False, f"{failure.message} {failure.action}", failure.fix)


def _invalid(field_name: str, message: str) -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "invalid_setup_option", message, "Correct the option and run setup again.",
        {"kind": "edit_input", "field": field_name}, detail=f"{field_name} rejected",
    ))


def _clean_lanes(lanes: list[str] | None) -> list[str]:
    if lanes is None:
        return list(LANE_CHOICES)
    names = {"FLOW": "F", "BROWSER": "F", "KEY": "K", "API": "K", "AISTUDIO": "K", "HANDOFF": "H", "HAND-OFF": "H",
             "VERTEX": "V"}
    words = [w for x in lanes for w in str(x).replace(",", " ").split()]
    cleaned = list(dict.fromkeys(names.get(w.strip().upper(), w.strip().upper()) for w in words))
    if not cleaned or any(x not in LANE_CHOICES for x in cleaned):
        raise _invalid("lanes", f"Lanes must be one or more of {', '.join(LANE_CHOICES)} "
                                "(or the names flow, key, handoff).")
    return cleaned


def _clean_hosts(hosts: list[str] | None) -> list[str] | None:
    if hosts is None:
        return None
    cleaned = list(dict.fromkeys(str(x).strip().lower() for x in hosts))
    if any(x not in HOST_CHOICES for x in cleaned):
        raise _invalid("hosts", f"Hosts must be among {', '.join(HOST_CHOICES)}.")
    return cleaned


@dataclass(frozen=True)
class _Answers:
    has_flow: bool | None = None
    connect_google: bool = False
    identity: bool = True
    browser: bool = True


def _yes_no(raw: str, default: bool) -> bool:
    word = raw.strip().lower()
    if word in ("y", "yes"):
        return True
    if word in ("n", "no"):
        return False
    return default


def _ask(deps: SetupDeps, prompt: str) -> str:
    try:
        return deps.ask(prompt)
    except (EOFError, KeyboardInterrupt):
        return ""


def _interview(opts: SetupOptions, deps: SetupDeps) -> _Answers:
    """At most four questions, asked only at a real terminal; otherwise the defaults stand."""
    if opts.yes or opts.dry_run or not deps.is_tty():
        return _Answers()
    plan = _ask(deps, "Do you have a Google AI Pro or Ultra plan? (y/n/skip) ").strip().lower()
    has_flow = True if plan in ("y", "yes") else False if plan in ("n", "no") else None
    key = _yes_no(_ask(deps, "Do you want to connect a Google AI Studio API key now? (y/n) "), False)
    identity, browser = opts.with_identity, opts.with_browser
    if identity:
        identity = _yes_no(_ask(deps, "Download the face-check models (40 MB)? (y/n, default y) "), True)
    if browser:
        browser = _yes_no(_ask(deps, "Install the fast browser helper (20 MB)? (y/n, default y) "), True)
    return _Answers(has_flow, key, identity, browser)


def _plugin_detail(host: str, result: dict[str, Any]) -> str:
    first = (result.get("results") or [{}])[0]
    if host == "antigravity":
        return f"Installed the Antigravity plugin at {first.get('plugin_dir')}. Restart Antigravity to load it."
    if host == "claude-code":
        return f"Run this once in a terminal to add the Claude Code plugin: {first.get('command')}"
    if host == "codex":
        return f"Run this once in a terminal to add the Codex plugin: {first.get('command')}"
    return ("Gemini for Mac needs one manual step: add the Local MCP connector and switch to Task mode. "
            "Run `agstudio install-plugin --target gemini-app` for the exact values.")


def _plugin_step(host: str, deps: SetupDeps, dry_run: bool) -> Step:
    name = f"plugin:{host}"
    if dry_run:
        return _step(name, True, f"Would set up the Antigravity Studio plugin for {host}.")
    try:
        result = deps.install_plugin(host)
    except Exception as exc:  # noqa: BLE001 - one failed step must not stop setup
        return _exc_step(name, exc)
    if not result.get("ok"):
        return _step(name, False, f"Could not set up {host}: {result.get('error', 'unknown problem')}.",
                     {"kind": "run", "command": f"agstudio install-plugin --target {host}"})
    return _step(name, True, _plugin_detail(host, result))


def _skills_step(host: str, deps: SetupDeps, dry_run: bool) -> Step:
    name = f"skills:{host}"
    missing = [s for s in COMPANIONS if not deps.skill_present(host, s)]
    if not missing:
        return _step(name, True, "The companion skills are already installed.")
    if dry_run:
        return _step(name, True, f"Would install the companion skills {', '.join(missing)} for {host}.")
    command = f"agstudio install-skills {' '.join(missing)} --target {host}"
    try:
        result = deps.install_skills(missing, target=host)
    except Exception as exc:  # noqa: BLE001
        return _exc_step(name, exc)
    if not result.get("ok"):
        return _step(name, False, f"Could not install the companion skills: {result.get('error', 'unknown problem')}.",
                     {"kind": "run", "command": command})
    return _step(name, True, f"Installed {', '.join(missing)}.")


def _runtime_step(runtime: str, label: str, deps: SetupDeps, dry_run: bool) -> Step:
    name = f"runtime:{runtime}"
    if dry_run:
        return _step(name, True, f"Would download {label}.")
    try:
        info = ensure_runtime(runtime, platform=deps.platform, dest_root=deps.dest_root, fetcher=deps.fetcher)
    except Exception as exc:  # noqa: BLE001
        return _exc_step(name, exc)
    state = "was already downloaded" if info.cached else "downloaded"
    return _step(name, True, f"{label} {info.version} {state}.")


def _node_step(deps: SetupDeps, dry_run: bool) -> Step:
    existing = deps.resolve_node()
    if existing:
        return _step("runtime:node", True, f"Node.js is already available ({existing}); nothing to download.")
    return _runtime_step("node", "Node.js (for HyperFrames)", deps, dry_run)


def _lanes_step(opts: SetupOptions, lanes: list[str], answers: _Answers, deps: SetupDeps) -> Step:
    path = deps.data_dir() / LANES_FILE
    if path.exists() and opts.lanes is not None and not opts.dry_run:
        # Review LOW 20: an explicit --lanes must win over an older file; keep the other settings.
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
            path.write_text(json.dumps({**current, "order": lanes}, indent=2) + "\n", encoding="utf-8")
        except (OSError, ValueError) as exc:
            return _exc_step("lanes", exc)
        return _step("lanes", True, f"Updated your lane order to {''.join(lanes)}.")
    if path.exists():
        return _step("lanes", True, "Kept your existing lanes preference.")
    if opts.dry_run:
        return _step("lanes", True, f"Would save lane order {''.join(lanes)} in {LANES_FILE}.")
    payload = {"order": lanes, "lane_f_mode": "assisted", "has_flow_subscription": answers.has_flow,
               "free_tier_acknowledged": False}
    try:
        mark_data_dir(path.parent)  # lets uninstall --purge-data recognise this folder as the studio's
        with path.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
    except FileExistsError:
        return _step("lanes", True, "Kept your existing lanes preference.")
    except OSError as exc:
        return _exc_step("lanes", exc)
    return _step("lanes", True, f"Saved lane order {''.join(lanes)}.")


# --------------------------------------------------------------------------- orchestration


def _host_steps(opts: SetupOptions, hosts: list[str] | None, deps: SetupDeps) -> list[Step]:
    if opts.skip_hosts:
        return [_step("detect", True, "Skipped host setup as requested.")]
    chosen = hosts if hosts is not None else deps.detect_hosts()
    where = ", ".join(chosen) if chosen else "no supported host found (Antigravity, Claude Code, Gemini app)"
    steps = [_step("detect", True, f"Hosts to set up: {where}.")]
    steps += [_plugin_step(h, deps, opts.dry_run) for h in chosen]
    if opts.with_skills:
        steps += [_skills_step(h, deps, opts.dry_run) for h in chosen if h in SKILL_HOSTS]
    return steps


def _runtime_steps(opts: SetupOptions, answers: _Answers, deps: SetupDeps) -> list[Step]:
    steps: list[Step] = []
    if opts.with_identity and answers.identity:
        steps.append(_runtime_step("sface", "the SFace face-check model", deps, opts.dry_run))
        steps.append(_runtime_step("yunet", "the YuNet face-finder model", deps, opts.dry_run))
    if opts.with_browser and answers.browser:
        steps.append(_runtime_step("agent-browser", "the fast browser helper", deps, opts.dry_run))
    if opts.with_node:
        steps.append(_node_step(deps, opts.dry_run))
    return steps


def _doctor_step(deps: SetupDeps) -> tuple[Step, dict[str, Any]]:
    try:
        report = deps.doctor()
    except Exception as exc:  # noqa: BLE001
        return _exc_step("doctor", exc), {"ok": False, "warnings": [], "install_hints": []}
    summary = {"ok": bool(report.get("ok")), "warnings": list(report.get("warnings", [])),
               "install_hints": list(report.get("install_hints", []))}
    return _step("doctor", True, f"The doctor check finished with {len(summary['warnings'])} note(s)."), summary


def _summary(steps: list[Step], doctor: dict[str, Any], opts: SetupOptions, answers: _Answers) -> str:
    failed = [s["step"] for s in steps if not s["ok"]]
    if opts.dry_run:
        return (f"Dry run: setup would take {len(steps)} step(s) and nothing was changed. "
                "Run it again without --dry-run to apply them.")
    parts = [f"Setup did not finish: {', '.join(failed)} failed; each failed step lists the fix, "
             "and everything else was set up." if failed else "Setup finished and every step worked."]
    if any(s["step"] == "plugin:antigravity" and s["ok"] for s in steps):
        parts.append("Restart Antigravity so it loads the studio.")
    if answers.connect_google:
        parts.append("To connect your Google AI Studio API key, run: agstudio connect google.")
    if doctor and not doctor.get("ok"):
        hint = (doctor.get("install_hints") or ["run agstudio doctor to see what is missing"])[0]
        parts.append(f"One required tool is still missing: {hint}")
    else:
        parts.append("Run agstudio doctor any time to re-check.")
    return " ".join(parts)


def run_setup(opts: SetupOptions, deps: SetupDeps | None = None) -> dict[str, Any]:
    """Run every setup step and return ``{ok, steps, summary, doctor}``."""
    deps = deps or default_deps()
    lanes = _clean_lanes(opts.lanes)
    hosts = _clean_hosts(opts.hosts)
    answers = _interview(opts, deps)
    steps = _host_steps(opts, hosts, deps)
    steps += _runtime_steps(opts, answers, deps)
    steps.append(_lanes_step(opts, lanes, answers, deps))
    doctor: dict[str, Any] = {}
    if not opts.dry_run:
        doc_step, doctor = _doctor_step(deps)
        steps.append(doc_step)
    return {"ok": all(s["ok"] for s in steps), "steps": steps,
            "summary": _summary(steps, doctor, opts, answers), "doctor": doctor}


@studio_tool("studio_setup", cli=("setup",))
def studio_setup(
    yes: bool = False,
    lanes: list[str] | None = None,
    hosts: list[str] | None = None,
    with_identity: bool = True,
    with_browser: bool = True,
    with_node: bool = False,
    skip_hosts: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """First-run setup: install the plugin for your hosts, fetch the small helpers, save lane order, run the doctor."""
    opts = SetupOptions(yes=yes, lanes=lanes, hosts=hosts, with_identity=with_identity,
                        with_browser=with_browser, with_node=with_node, skip_hosts=skip_hosts, dry_run=dry_run)
    return run_setup(opts, default_deps())
