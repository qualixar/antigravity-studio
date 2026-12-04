"""The Antigravity, Claude Code and Codex plugins (0.3.3): one source, three hosts, never out of date."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

from antigravity_studio import __version__, tool_profiles
from antigravity_studio.maintenance import PACKAGE
from antigravity_studio.mcp_server import all_tool_names
from antigravity_studio.plugin_install import install_plugin, plugin_kit_dir

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "plugin-src"
SKILLS = sorted(p.parent.name for p in (SRC / "skills").glob("*/SKILL.md"))
AGENTS = sorted(p.stem for p in (SRC / "agents").glob("*.md"))
COMMANDS = sorted(p.stem for p in (SRC / "commands").glob("*.md"))


def _builder():
    spec = importlib.util.spec_from_file_location("build_plugins", ROOT / "scripts" / "build_plugins.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    sys.modules["build_plugins"] = module
    spec.loader.exec_module(module)
    return module


def _meta(path: Path) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.DOTALL)
    assert match, path
    return {k.strip(): v.strip() for k, _, v in (line.partition(":") for line in match.group(1).splitlines())}


def _json(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def test_the_source_has_the_planned_skills_agents_and_commands() -> None:
    assert SKILLS == ["antigravity-studio", "studio-brand", "studio-cast-lock", "studio-film", "studio-setup",
                      "studio-short"]
    assert AGENTS == ["cast-guardian", "reliability-gatekeeper", "studio-director"]
    assert COMMANDS == ["studio", "studio-doctor", "studio-status", "studio-verify"]


def test_generated_plugins_are_up_to_date_with_the_source() -> None:
    assert _builder().stale() == [], "run: python scripts/build_plugins.py"


def test_every_manifest_carries_the_package_version() -> None:
    for rel in ("plugin/plugin.json", "plugins/claude-code/.claude-plugin/plugin.json",
                "plugins/codex/.codex-plugin/plugin.json"):
        assert _json(rel)["version"] == __version__, rel
    assert _json(".claude-plugin/marketplace.json")["plugins"][0]["version"] == __version__
    for rel in ("plugin/mcp_config.json", "plugins/claude-code/.mcp.json", "plugins/codex/.mcp.json"):
        server = next(iter(_json(rel)["mcpServers"].values()))
        assert server["command"] == "uvx" and server["args"] == [
            "--quiet", "--from", f"antigravity-studio=={__version__}", "agstudio", "mcp"], rel


def test_every_skill_and_agent_has_a_name_and_a_usable_description() -> None:
    for name in SKILLS:
        meta = _meta(SRC / "skills" / name / "SKILL.md")
        assert meta["name"] == name
        assert 80 <= len(meta["description"]) <= 1024, name
    for name in AGENTS:
        meta = _meta(SRC / "agents" / f"{name}.md")
        assert meta["name"] == name and len(meta["description"]) >= 80
    for name in COMMANDS:
        assert _meta(SRC / "commands" / f"{name}.md")["description"]


def test_the_plugin_text_names_only_tools_that_exist() -> None:
    known = set(all_tool_names()) | set(tool_profiles.CATALOG_TOOLS)
    for path in SRC.rglob("*.md"):
        named = set(re.findall(r"\bstudio_[a-z_]+\b", path.read_text(encoding="utf-8")))
        assert not named - known, f"{path.relative_to(ROOT)}: {sorted(named - known)}"


def test_claude_code_plugin_has_every_part() -> None:
    base = ROOT / "plugins" / "claude-code"
    assert sorted(p.parent.name for p in (base / "skills").glob("*/SKILL.md")) == SKILLS
    assert sorted(p.stem for p in (base / "agents").glob("*.md")) == AGENTS
    assert sorted(p.stem for p in (base / "commands").glob("*.md")) == COMMANDS
    manifest = _json("plugins/claude-code/.claude-plugin/plugin.json")
    assert manifest["name"] == "antigravity-studio" and "network" not in manifest  # older Claude Code rejects it
    market = _json(".claude-plugin/marketplace.json")
    assert market["name"] == "antigravity-studio" and market["plugins"][0]["source"] == "./plugins/claude-code"


def test_codex_plugin_turns_agents_and_commands_into_skills() -> None:
    base = ROOT / "plugins" / "codex"
    names = sorted(p.parent.name for p in (base / "skills").glob("*/SKILL.md"))
    assert names == sorted(SKILLS + AGENTS + COMMANDS)
    for name in names:
        meta = _meta(base / "skills" / name / "SKILL.md")
        assert meta["name"] == name and meta["description"]
        assert "$ARGUMENTS" not in (base / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    manifest = _json("plugins/codex/.codex-plugin/plugin.json")
    assert manifest["skills"] == "./skills/" and manifest["mcpServers"] == "./.mcp.json"
    assert (base / manifest["interface"]["logo"]).is_file()
    server = _json("plugins/codex/.mcp.json")["mcpServers"]["antigravity-studio"]
    assert tool_profiles.ENV_VAR in server["env_vars"]
    assert server["startup_timeout_sec"] >= 60 and server["tool_timeout_sec"] >= 900  # Codex: 10 s and 60 s
    market = _json(".agents/plugins/marketplace.json")
    assert market["plugins"][0]["source"] == {"source": "local", "path": "./plugins/codex"}


def test_antigravity_kit_follows_the_documented_layout() -> None:
    """antigravity.google/docs/build-plugins: parts are found by folder; slash commands are skills."""
    kit = plugin_kit_dir()
    manifest = json.loads((kit / "plugin.json").read_text(encoding="utf-8"))
    assert not {"agents", "commands", "mcpServers"} & set(manifest)  # not manifest keys in Antigravity
    assert sorted(p.parent.name for p in (kit / "skills").glob("*/SKILL.md")) == sorted(SKILLS + COMMANDS)
    assert not (kit / "commands").exists()
    for name in AGENTS:
        meta = _meta(kit / "agents" / f"{name}.md")
        assert meta["name"] == name and meta["subagent"] == "true"
        assert meta["mainAgent"] == ("true" if name == "studio-director" else "false")
    for name in COMMANDS:
        assert "$ARGUMENTS" not in (kit / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    rule = (kit / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert not rule.startswith("---") and "studio_present" in rule  # always on; no trigger header
    assert len(manifest["description"]) <= 160


def test_installed_antigravity_plugin_has_the_skills_and_agents(tmp_path: Path) -> None:
    from antigravity_studio.plugin_install import ANTIGRAVITY_TIMEOUT_SEC

    res = install_plugin("antigravity", launcher="installed", plugins_dir=str(tmp_path))
    assert res["ok"], res
    dest = tmp_path / "antigravity-studio"
    server = json.loads((dest / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]["studio"]
    assert server["timeoutSeconds"] == ANTIGRAVITY_TIMEOUT_SEC == _builder().ANTIGRAVITY_TIMEOUT_SEC
    assert {p.parent.name for p in (dest / "skills").glob("*/SKILL.md")} == set(SKILLS + COMMANDS)
    assert {p.stem for p in (dest / "agents").glob("*.md")} == set(AGENTS)


def test_install_plugin_prints_the_plugin_routes_for_claude_code_and_codex() -> None:
    res = install_plugin("all", launcher="installed", dry_run=True)
    by_target = {r["target"]: r for r in res["results"]}
    assert by_target["claude-code"]["command"] == (
        "claude plugin marketplace add qualixar/antigravity-studio; "
        "claude plugin install antigravity-studio@antigravity-studio")
    assert by_target["codex"]["command"] == (
        "codex plugin marketplace add qualixar/antigravity-studio; "
        "codex plugin add antigravity-studio@antigravity-studio")
    assert by_target["codex"]["mcp_command"].startswith("codex mcp add antigravity-studio -- ")
    note = install_plugin("codex", launcher="installed", dry_run=True, profile="core")["instructions"]
    assert any(f"{tool_profiles.ENV_VAR}=core" in line for line in note)


def test_the_catalog_refuses_listed_tools_and_names_crashes_as_crashes(tmp_path: Path) -> None:
    from mcp.server.mcpserver import MCPServer

    from antigravity_studio import mcp_server
    from antigravity_studio.tool_catalog import add_catalog_tools

    keep = tool_profiles.resolve("core")
    server = mcp_server.build_server(keep, profile="core")
    tools = {t.name: t for t in __import__("asyncio").run(server.list_tools())}
    assert "studio_tool_call" in tools
    full = MCPServer("x")

    def boom() -> dict:
        raise RuntimeError("kaput")

    full.add_tool(boom, name="studio_boom")
    probe = MCPServer("probe")
    add_catalog_tools(probe, full=lambda: full, listed=frozenset({"studio_doctor"}))
    import asyncio

    def call(name: str, args: dict) -> dict:
        res = asyncio.run(probe.call_tool("studio_tool_call", {"name": name, "arguments": args}))
        return res.structured_content or json.loads(res.content[0].text)

    from antigravity_studio import tool_catalog

    tool_catalog._schemas.clear()
    assert call("studio_boom", {})["code"] == "tool_failed"
    tool_catalog._schemas.clear()
    full.add_tool(lambda: {"ok": True}, name="studio_doctor")
    assert call("studio_doctor", {})["code"] == "tool_is_listed"
    tool_catalog._schemas.clear()


def test_uninstall_names_the_plugin_removal_commands() -> None:
    from antigravity_studio import maintenance

    steps = maintenance._manual_steps(Path("/nonexistent")) if hasattr(maintenance, "_manual_steps") else None
    text = (ROOT / "src" / "antigravity_studio" / "maintenance.py").read_text(encoding="utf-8")
    assert "claude plugin uninstall {PACKAGE}@{PACKAGE}" in text and "codex plugin remove" in text
    assert PACKAGE == "antigravity-studio"
    if steps is not None:
        assert any("codex plugin remove" in s for s in steps)
