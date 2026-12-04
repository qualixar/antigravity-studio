"""Distribution: version lockstep, Antigravity plugin contract, installer, npm launcher, silent MCP stdio."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from antigravity_studio import __version__
from antigravity_studio.plugin_install import install_plugin, plugin_kit_dir, resolve_launcher
from antigravity_studio.tool_registry import load_all

LEGACY_TOOL_COUNT = 23  # hand-written v0.1-v0.2 tools; registry tools (v0.3+) are added on top

REPO = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
UV = shutil.which("uv")


def _frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, f"{path} has no YAML frontmatter"
    out: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip().strip('"')
    return out


def test_versions_are_in_lockstep() -> None:
    py = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    plugin = json.loads((REPO / "plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    npm = json.loads((REPO / "npm" / "package.json").read_text(encoding="utf-8"))["version"]
    mcp_args = json.loads((REPO / "plugin" / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]["studio"]["args"]
    server = json.loads((REPO / "server.json").read_text(encoding="utf-8"))["version"]
    assert py == plugin == npm == server == __version__ == "0.3.3"
    assert f"antigravity-studio=={py}" in mcp_args


def test_plugin_matches_published_antigravity_schema_and_layout() -> None:
    schema = json.loads((REPO / "tests" / "fixtures" / "antigravity-plugin.schema.json").read_text(encoding="utf-8"))
    manifest = json.loads((REPO / "plugin" / "plugin.json").read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(schema).iter_errors(manifest), key=str)
    assert not errors, [e.message for e in errors]
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", manifest["name"])  # marketplace naming rule
    assert len(manifest["suggestedPrompts"]) <= 3
    assert (REPO / "plugin" / manifest["logo"]).is_file()
    skill = _frontmatter(REPO / "plugin" / "skills" / "antigravity-studio" / "SKILL.md")
    assert skill["name"] == "antigravity-studio" and len(skill["description"]) > 40
    agent = _frontmatter(REPO / "plugin" / "agents" / "studio-director.md")
    assert agent["name"] == "studio-director" and agent["description"]


def test_install_plugin_antigravity_writes_absolute_launcher_and_backs_up(tmp_path: Path) -> None:
    res = install_plugin("antigravity", launcher="installed", plugins_dir=str(tmp_path))
    assert res["ok"], res
    dest = tmp_path / "antigravity-studio"
    cfg = json.loads((dest / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]["studio"]
    assert Path(cfg["command"]).is_absolute() and cfg["args"][-1] == "mcp"
    assert (dest / "skills" / "antigravity-studio" / "SKILL.md").is_file()
    again = install_plugin("antigravity", launcher="installed", plugins_dir=str(tmp_path))
    backup = again["results"][0]["backup_of_previous"]
    assert backup and Path(backup).is_dir()  # previous install preserved, never silently destroyed


def test_install_plugin_prints_gemini_app_and_claude_code_setup(tmp_path: Path) -> None:
    res = install_plugin("all", launcher="installed", plugins_dir=str(tmp_path))
    assert res["ok"]
    by_target = {r["target"]: r for r in res["results"]}
    gem = by_target["gemini-app"]
    assert gem["name"] == "Antigravity Studio"
    assert gem["command"].endswith(" mcp")
    first = shlex.split(gem["command"], posix=os.name != "nt")[0].strip('"')
    assert Path(first).is_absolute()
    assert "Local MCP" in " ".join(gem["instructions"])
    assert gem["skill_markdown"].startswith("---\nname: antigravity-studio")
    assert by_target["claude-code"]["mcp_command"].startswith("claude mcp add --scope user antigravity-studio -- ")
    assert by_target["claude-code"]["command"].startswith("claude plugin marketplace add qualixar/antigravity-studio")
    assert install_plugin("vscode")["ok"] is False


def test_resolve_launcher_modes() -> None:
    assert resolve_launcher("installed")["args"][-1] == "mcp"
    if shutil.which("uvx"):
        uvx = resolve_launcher("uvx")
        assert uvx["args"][:4] == ["--quiet", "--from", f"antigravity-studio=={__version__}", "agstudio"]
    with pytest.raises(ValueError):
        resolve_launcher("curl")
    assert (plugin_kit_dir() / "plugin.json").is_file()


def _mcp_exchange(cmd: list[str], env: dict[str, str] | None = None) -> tuple[list[dict], str]:
    """Raw newline-delimited JSON-RPC: initialize -> initialized -> tools/list; returns parsed stdout lines."""
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "agstudio-test", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env)
    assert proc.stdin and proc.stdout
    responses: list[dict] = []
    proc.stdin.write(json.dumps(requests[0]) + "\n")
    proc.stdin.flush()
    responses.append(json.loads(proc.stdout.readline()))
    for req in requests[1:]:
        proc.stdin.write(json.dumps(req) + "\n")
    proc.stdin.flush()
    responses.append(json.loads(proc.stdout.readline()))
    proc.stdin.close()  # EOF -> server shuts down cleanly
    assert proc.stderr is not None
    rest = proc.stdout.read()
    stderr = proc.stderr.read()
    proc.wait(timeout=60)
    for line in rest.splitlines():  # anything else on stdout must still be JSON-RPC
        if line.strip():
            responses.append(json.loads(line))
    return responses, stderr


def test_mcp_stdio_is_pure_json_rpc_with_all_tools() -> None:
    responses, stderr = _mcp_exchange([sys.executable, "-m", "antigravity_studio", "mcp"])
    assert all(r.get("jsonrpc") == "2.0" for r in responses)
    tools = {t["name"] for t in responses[1]["result"]["tools"]}
    assert len(tools) == LEGACY_TOOL_COUNT + len(load_all())
    assert {"studio_movie_mix", "studio_render_short_reel", "studio_verify_copyright", "studio_export_desktop",
            "studio_watch_downloads", "studio_movie_init", "studio_movie_cast_check"} <= tools
    assert stderr.strip() == "", stderr


@pytest.mark.skipif(not (NODE and UV), reason="node and uv required for the npm launcher")
def test_npm_launcher_doctor_and_silent_mcp() -> None:
    launcher = str(REPO / "npm" / "bin" / "antigravity-studio.js")
    doc = subprocess.run([NODE, launcher, "doctor", "--json"], capture_output=True, text=True, check=False,
                         timeout=180)
    assert doc.returncode == 0, doc.stderr
    assert json.loads(doc.stdout)["version"] == __version__
    assert doc.stderr == ""
    responses, stderr = _mcp_exchange([NODE, launcher, "mcp"], env={**os.environ})
    assert len(responses[1]["result"]["tools"]) == LEGACY_TOOL_COUNT + len(load_all())
    assert stderr.strip() == "", stderr


@pytest.mark.skipif(not NODE, reason="node required")
def test_npm_launcher_explains_missing_python_on_stderr_only(tmp_path: Path) -> None:
    launcher = str(REPO / "npm" / "bin" / "antigravity-studio.js")
    env = {"PATH": str(tmp_path), "HOME": str(tmp_path), "AGSTUDIO_NPM_FORCE_PYPI": "1"}
    res = subprocess.run([NODE, launcher, "mcp"], capture_output=True, text=True, check=False, env=env, timeout=30)
    if res.returncode == 127:  # only meaningful when no uv/pipx/python is reachable via the fallback dirs
        assert res.stdout == ""
        assert "uv" in res.stderr


def test_mcp_registry_metadata_is_valid_and_consistent() -> None:
    from jsonschema import validators

    schema = json.loads((REPO / "tests" / "fixtures" / "mcp-registry-server.schema.json").read_text(encoding="utf-8"))
    server = json.loads((REPO / "server.json").read_text(encoding="utf-8"))
    errors = list(validators.validator_for(schema)(schema).iter_errors(server))
    assert not errors, [e.message for e in errors]
    assert len(server["description"]) <= 100
    assert {p["version"] for p in server["packages"]} == {__version__} == {server["version"]}
    name = server["name"]
    assert f"mcp-name: {name} " in (REPO / "README.md").read_text(encoding="utf-8")  # PyPI ownership proof
    assert json.loads((REPO / "npm" / "package.json").read_text(encoding="utf-8"))["mcpName"] == name  # npm ownership proof


def test_npm_readme_is_the_full_product_readme() -> None:
    """The npm page must show the same README as GitHub and PyPI (no thin launcher README)."""
    assert (REPO / "npm" / "README.md").read_text(encoding="utf-8") == (REPO / "README.md").read_text(encoding="utf-8")
