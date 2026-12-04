"""Build the Antigravity, Claude Code and Codex plugins from one source (plugin-src/).

    python scripts/build_plugins.py           # write plugin/, plugins/claude-code/, plugins/codex/ and the marketplaces
    python scripts/build_plugins.py --check   # exit 1 if any generated file is out of date (the test suite runs this)

plugin-src/ holds the skills, agents, commands and rules once. Each host gets them in the shape it loads:

- Antigravity (plugin/, also bundled in the wheel as antigravity_studio/plugin_kit): skills, agents (as subagents),
  the always-on conversation rule and mcp_config.json, found by folder (antigravity.google/docs/build-plugins).
  Antigravity's slash commands are skills (/<skill-name>), so the commands become skills. `agstudio install-plugin`
  copies the kit and writes an absolute launcher.
- Claude Code (plugins/claude-code/, marketplace .claude-plugin/marketplace.json): skills, agents, commands, .mcp.json.
- Codex (plugins/codex/, marketplace .agents/plugins/marketplace.json): Codex plugins carry skills and MCP servers,
  so the agents and commands become skills too (call them with $name).

The version comes from pyproject.toml, so the plugins can never disagree with the package.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "plugin-src"
NAME = "antigravity-studio"
MARKETPLACE = "antigravity-studio"
DISPLAY = "Antigravity Studio"
HOMEPAGE = "https://github.com/qualixar/antigravity-studio"
AUTHOR = {"name": "Qualixar", "url": "https://qualixar.com"}
LICENSE = "MIT"
KEYWORDS = ["video", "film", "shorts", "google-flow", "gemini", "mcp", "cast-lock", "ai-reliability-engineering"]
SHORT = "Verified AI films, movies and Shorts from one conversation"
# Antigravity's plugin cards show about 160 characters (antigravity.google/docs/build-plugins, field reference).
CARD = "Verified AI films, movies and Shorts made as a conversation: Cast Lock keeps faces consistent, fail-closed gates check every release."
# The director is the one agent a person may pick as their main agent; the two reviewers only run as subagents.
MAIN_AGENTS = {"studio-director"}
# Antigravity stops a tool call after 180 s by default (antigravity.google/docs/mcp); a take check, a final cut or a
# batch collect can take longer, and the first start downloads the package. Kept in step with plugin_install.
ANTIGRAVITY_TIMEOUT_SEC = 900
DESCRIPTION = (
    "Verified AI film, movie and Shorts studio: Cast Lock keeps the same faces, clothes and places in every shot, "
    "Google Flow and API-key lanes make the shots, and 7 fail-closed gates plus a YouTube copyright gate check the "
    "result. Skills, agents and commands for making a film as a conversation."
)
LONG = (
    "Antigravity Studio turns one idea into a verified film, movie or Short. Your agent directs; the studio keeps "
    "state on disk, hashes every file, keeps characters consistent with Cast Lock, drives Google Flow and Gemini "
    "music in your own browser, and refuses to call anything done until the gates pass. Every step is presented to "
    "you for a decision."
)
PROMPTS = [
    "Make a 60-second film about a village wrestler, with the same faces in every shot.",
    "Turn my talking-head clip into a 9:16 Short with captions.",
    "Check my film for copyright problems before I upload it.",
]
# network.hosts is left out of the Claude Code manifest: hosts before Claude Code 2.1.328 do not know the field.
MARKETPLACE_DESCRIPTION = "Antigravity Studio: verified AI films, movies and Shorts, with Cast Lock and 7 fail-closed gates."
ARGUMENT_TEXT = {
    "> $ARGUMENTS": "> the person's request",
    "`$ARGUMENTS` (or the current folder)": "the folder the person named (or the current folder)",
}


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def launcher_args(ver: str) -> list[str]:
    return ["--quiet", "--from", f"antigravity-studio=={ver}", "agstudio", "mcp"]


def _json(data: object) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not match:
        raise ValueError("missing frontmatter")
    meta = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, text[match.end():]


def _with_frontmatter(meta: dict[str, str], body: str) -> str:
    return "---\n" + "\n".join(f"{k}: {v}" for k, v in meta.items()) + "\n---\n" + body


def _sources(kind: str) -> list[Path]:
    return sorted((SRC / kind).glob("*.md")) if kind != "skills" else sorted((SRC / "skills").glob("*/SKILL.md"))


# --------------------------------------------------------------------------- host renderers


def _commands_as_skills(kinds: tuple[str, ...] = ("commands",)) -> dict[str, str]:
    """Agents or commands rendered as skills, for hosts whose plugins carry skills instead."""
    out: dict[str, str] = {}
    for kind in kinds:
        for path in _sources(kind):
            meta, body = _frontmatter(path.read_text(encoding="utf-8"))
            for old, new in ARGUMENT_TEXT.items():
                body = body.replace(old, new)
            name = meta.get("name") or path.stem
            out[f"skills/{name}/SKILL.md"] = _with_frontmatter({"name": name, "description": meta["description"]},
                                                              body)
    return out


def antigravity(ver: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in _sources("skills"):
        out[f"skills/{path.parent.name}/SKILL.md"] = path.read_text(encoding="utf-8")
    for path in _sources("agents"):
        meta, body = _frontmatter(path.read_text(encoding="utf-8"))
        main = "true" if path.stem in MAIN_AGENTS else "false"
        out[f"agents/{path.name}"] = _with_frontmatter({**meta, "subagent": "true", "mainAgent": main}, body)
    out.update(_commands_as_skills())
    # rules/AGENTS.md is always on and takes no frontmatter (a trigger header would be injected as text).
    out["rules/AGENTS.md"] = _frontmatter((SRC / "rules" / "AGENTS.md").read_text(encoding="utf-8"))[1].lstrip("\n")
    out["mcp_config.json"] = _json({"mcpServers": {"studio": {
        "command": "uvx", "args": launcher_args(ver), "timeoutSeconds": ANTIGRAVITY_TIMEOUT_SEC}}})
    out["plugin.json"] = _json({
        "$schema": "https://antigravity.google/schemas/v1/plugin.json",
        "name": NAME, "displayName": DISPLAY, "version": ver, "description": CARD,
        "logo": "assets/logo.svg", "suggestedPrompts": PROMPTS, "author": AUTHOR, "homepage": HOMEPAGE,
        "repository": HOMEPAGE, "license": LICENSE, "keywords": KEYWORDS,
    })
    out["README.md"] = _readme("Antigravity", "agstudio install-plugin --target antigravity", ver)
    return out


def claude_code(ver: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in _sources("skills"):
        out[f"skills/{path.parent.name}/SKILL.md"] = path.read_text(encoding="utf-8")
    for path in _sources("agents"):
        out[f"agents/{path.name}"] = path.read_text(encoding="utf-8")
    for path in _sources("commands"):
        out[f"commands/{path.name}"] = path.read_text(encoding="utf-8")
    out[".mcp.json"] = _json({"mcpServers": {NAME: {"command": "uvx", "args": launcher_args(ver)}}})
    out[".claude-plugin/plugin.json"] = _json({
        "name": NAME, "version": ver, "description": DESCRIPTION, "author": AUTHOR, "homepage": HOMEPAGE,
        "repository": HOMEPAGE, "license": LICENSE, "keywords": KEYWORDS,
    })
    out["README.md"] = _readme(
        "Claude Code",
        f"claude plugin marketplace add qualixar/antigravity-studio\nclaude plugin install {NAME}@{MARKETPLACE}", ver)
    return out


def codex(ver: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in _sources("skills"):
        out[f"skills/{path.parent.name}/SKILL.md"] = path.read_text(encoding="utf-8")
    out.update(_commands_as_skills(("agents", "commands")))
    # Codex gives a server 10 s to start and 60 s per tool call by default; the first start downloads the package
    # and a take check or final cut takes minutes (mcp_servers.<id>.startup_timeout_sec / tool_timeout_sec).
    out[".mcp.json"] = _json({"mcpServers": {NAME: {
        "command": "uvx", "args": launcher_args(ver), "env_vars": ["AGSTUDIO_MCP_PROFILE"],
        "startup_timeout_sec": 120, "tool_timeout_sec": 900}}})
    out[".codex-plugin/plugin.json"] = _json({
        "name": NAME, "version": ver, "description": DESCRIPTION, "author": AUTHOR, "homepage": HOMEPAGE,
        "repository": HOMEPAGE, "license": LICENSE, "keywords": KEYWORDS,
        "skills": "./skills/", "mcpServers": "./.mcp.json",
        "interface": {
            "displayName": DISPLAY, "shortDescription": SHORT, "longDescription": LONG, "developerName": "Qualixar",
            "category": "Productivity", "capabilities": ["Interactive", "Write"], "websiteURL": HOMEPAGE,
            "privacyPolicyURL": "https://qualixar.com/privacy", "termsOfServiceURL": "https://qualixar.com/terms",
            "logo": "./assets/logo.svg", "composerIcon": "./assets/logo.svg", "defaultPrompt": PROMPTS,
        },
    })
    out["README.md"] = _readme(
        "Codex", f"codex plugin marketplace add qualixar/antigravity-studio\ncodex plugin add {NAME}@{MARKETPLACE}", ver)
    return out


def _readme(host: str, install: str, ver: str) -> str:
    return (
        f"# {DISPLAY} plugin for {host} ({ver})\n\n"
        "Generated by `scripts/build_plugins.py` from `plugin-src/`; edit the source, not this folder.\n\n"
        f"```bash\n{install}\n```\n\n"
        "It starts the studio's MCP server with `uvx` (install uv first: https://docs.astral.sh/uv/) and adds skills "
        "for films, Shorts, brand films, Cast Lock and setup, plus the studio-director, cast-guardian and "
        "reliability-gatekeeper roles and the studio, studio-status, studio-doctor and studio-verify commands. "
        "Set `AGSTUDIO_MCP_PROFILE=core` to list fewer tools; every tool stays reachable through `studio_tool_call`.\n"
    )


def marketplaces(ver: str) -> dict[str, str]:
    return {
        ".claude-plugin/marketplace.json": _json({
            "name": MARKETPLACE, "description": MARKETPLACE_DESCRIPTION, "owner": {"name": "Qualixar"},
            "plugins": [{"name": NAME, "source": "./plugins/claude-code", "description": DESCRIPTION, "version": ver,
                         "author": {"name": "Qualixar"}, "homepage": HOMEPAGE, "license": LICENSE,
                         "keywords": KEYWORDS}],
        }),
        ".agents/plugins/marketplace.json": _json({
            "name": MARKETPLACE, "interface": {"displayName": DISPLAY},
            "plugins": [{"name": NAME, "source": {"source": "local", "path": "./plugins/codex"},
                         "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                         "category": "Productivity"}],
        }),
    }


# --------------------------------------------------------------------------- write / check

TARGETS = {"plugin": antigravity, "plugins/claude-code": claude_code, "plugins/codex": codex}
LOGO = ROOT / "plugin" / "assets" / "logo.svg"


def expected() -> dict[str, bytes]:
    ver = version()
    files: dict[str, bytes] = {}
    logo = LOGO.read_bytes()
    for base, render in TARGETS.items():
        for rel, text in render(ver).items():
            files[f"{base}/{rel}"] = text.encode("utf-8")
        files[f"{base}/assets/logo.svg"] = logo
    for rel, text in marketplaces(ver).items():
        files[rel] = text.encode("utf-8")
    # The older workspace kit (.antigravity/, linked by scripts/setup.sh) gets the same agents, so it never goes stale.
    for rel, text in antigravity(ver).items():
        if rel.startswith("agents/"):
            files[f".antigravity/{rel}"] = text.encode("utf-8")
    return files


def _generated_dirs() -> list[Path]:
    return [ROOT / base / sub for base in TARGETS for sub in ("skills", "agents", "commands")]


def _lf(data: bytes) -> bytes:
    """Git on Windows checks text files out with CRLF; compare content, not line endings."""
    return data.replace(b"\r\n", b"\n")


def stale() -> list[str]:
    want = expected()
    problems = [rel for rel, data in want.items()
                if not (ROOT / rel).is_file() or _lf((ROOT / rel).read_bytes()) != _lf(data)]
    for folder in _generated_dirs():
        if folder.is_dir():
            for path in folder.rglob("*"):
                rel = path.relative_to(ROOT).as_posix()
                if path.is_file() and rel not in want:
                    problems.append(f"{rel} (not generated)")
    return sorted(problems)


def write() -> list[str]:
    want = expected()
    for folder in _generated_dirs():
        if folder.is_dir():
            shutil.rmtree(folder)
    for rel, data in want.items():
        path = ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return sorted(want)


def main(argv: list[str] | None = None) -> int:
    if "--check" in (argv if argv is not None else sys.argv[1:]):
        problems = stale()
        for rel in problems:
            print(f"out of date: {rel}")
        return 1 if problems else 0
    print(f"wrote {len(write())} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
