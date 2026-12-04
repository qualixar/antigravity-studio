"""MCP tool profiles and the tool catalog (0.3.3), tested over real stdio sessions."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from antigravity_studio import tool_profiles
from antigravity_studio.cli import build_parser
from antigravity_studio.cli import main as cli_main
from antigravity_studio.mcp_server import all_tool_names
from antigravity_studio.plugin_install import install_plugin

ALL_TOOLS = all_tool_names()
CATALOG = set(tool_profiles.CATALOG_TOOLS)


def _env(profile_env: str | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != tool_profiles.ENV_VAR}
    if profile_env is not None:
        env[tool_profiles.ENV_VAR] = profile_env
    return env


def _params(*extra: str, profile_env: str | None = None) -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=["-m", "antigravity_studio.cli", "mcp", *extra],
                                 env=_env(profile_env))


def _listed(params: StdioServerParameters) -> tuple[set[str], str]:
    async def run() -> tuple[set[str], str]:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            init = await session.initialize()
            tools = await session.list_tools()
            return {t.name for t in tools.tools}, init.instructions or ""

    return asyncio.run(run())


def _expected(selection: str) -> set[str]:
    keep = tool_profiles.resolve_for(selection, ALL_TOOLS)
    return set(ALL_TOOLS) if keep is None else (set(keep) & set(ALL_TOOLS)) | CATALOG


# --------------------------------------------------------------------------- the profile data


def test_the_studio_has_90_tools_and_every_one_is_in_a_profile() -> None:
    assert len(ALL_TOOLS) == 90
    assert set().union(*tool_profiles.PROFILES.values()) == set(ALL_TOOLS)


def test_no_profile_names_a_tool_that_does_not_exist() -> None:
    for name, tools in tool_profiles.PROFILES.items():
        assert not tools - ALL_TOOLS, f"{name}: {sorted(tools - ALL_TOOLS)}"


def test_catalog_tools_never_collide_with_studio_tools() -> None:
    assert not CATALOG & ALL_TOOLS


def test_core_is_always_included_and_all_or_film_mean_every_tool() -> None:
    for name in ("short", "brand", "short,brand"):
        assert tool_profiles.PROFILES["core"] <= tool_profiles.resolve(name)
    for name in ("all", "film", "core,all", "brand,film"):
        assert tool_profiles.resolve_for(name, ALL_TOOLS) is None
    assert tool_profiles.resolve(None) is None and tool_profiles.resolve("  ") is None


def test_flag_beats_env_and_empty_flag_falls_back_to_env() -> None:
    assert tool_profiles.selected_raw("core", {tool_profiles.ENV_VAR: "brand"}) == "core"
    assert tool_profiles.selected_raw(None, {tool_profiles.ENV_VAR: "brand"}) == "brand"
    assert tool_profiles.selected_raw("", {}) is None


def test_unknown_profile_names_every_valid_one() -> None:
    with pytest.raises(tool_profiles.UnknownProfile) as err:
        tool_profiles.parse_selection("core,movie")
    assert "'movie'" in str(err.value)
    for name in tool_profiles.profile_names():
        assert name in str(err.value)


# --------------------------------------------------------------------------- real stdio sessions


@pytest.mark.parametrize("selection", ["core", "short", "brand", "short,brand"])
def test_each_trimmed_profile_lists_exactly_its_tools_over_stdio(selection: str) -> None:
    names, instructions = _listed(_params("--profile", selection))
    assert names == _expected(selection)
    assert "studio_tool_call" in instructions and f"'{selection}'" in instructions


@pytest.mark.parametrize("selection", ["all", "film"])
def test_all_and_film_list_all_90_tools_without_the_catalog(selection: str) -> None:
    names, _ = _listed(_params("--profile", selection))
    assert names == set(ALL_TOOLS)


def test_the_env_var_selects_a_profile_and_the_flag_wins_over_it() -> None:
    assert _listed(_params(profile_env="brand"))[0] == _expected("brand")
    assert _listed(_params("--profile", "core", profile_env="brand"))[0] == _expected("core")


def test_an_unknown_profile_fails_cleanly_with_nothing_on_stdout() -> None:
    proc = subprocess.run([sys.executable, "-m", "antigravity_studio.cli", "mcp", "--profile", "nope"],
                          check=False, capture_output=True, text=True, timeout=60, env=_env())
    assert proc.returncode == 2 and proc.stdout == ""
    assert "unknown MCP profile 'nope'" in proc.stderr and "core" in proc.stderr
    bad_env = subprocess.run([sys.executable, "-m", "antigravity_studio.cli", "mcp"],
                             check=False, capture_output=True, text=True, timeout=60, env=_env("nope"))
    assert bad_env.returncode == 2 and bad_env.stdout == ""


def test_stdout_is_pure_json_rpc_with_a_trimmed_profile() -> None:
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "studio_tools_find", "arguments": {"query": "flow"}}},
    ]
    proc = subprocess.Popen([sys.executable, "-m", "antigravity_studio.cli", "mcp", "--profile", "core"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=_env())
    assert proc.stdin and proc.stdout
    replies: list[dict[str, Any]] = []
    for msg in messages:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        if "id" in msg:
            line = proc.stdout.readline()
            replies.append(json.loads(line))  # any non-JSON line on stdout fails here
    proc.stdin.close()
    rest = proc.stdout.read()
    proc.wait(timeout=30)
    assert all(r["jsonrpc"] == "2.0" for r in replies) and [r["id"] for r in replies] == [1, 2, 3]
    assert {t["name"] for t in replies[1]["result"]["tools"]} == _expected("core")
    assert rest.strip() == ""


def test_core_reaches_an_unlisted_tool_through_the_catalog(tmp_path: Path) -> None:
    project = tmp_path / "film"

    async def run() -> list[dict[str, Any]]:
        out = []
        async with stdio_client(_params("--profile", "core")) as (read, write), ClientSession(read, write) as s:
            await s.initialize()
            for name, args in [
                ("studio_tools_find", {"query": "movie init"}),
                ("studio_tool_schema", {"name": "studio_movie_init"}),
                ("studio_tool_call", {"name": "studio_movie_init",
                                      "arguments": {"project_dir": str(project), "template": "blank"}}),
                ("studio_tool_call", {"name": "studio_movie_init", "arguments": {"bogus": 1}}),
                ("studio_tool_call", {"name": "studio_movie_int", "arguments": {}}),
                ("studio_tool_call", {"name": "studio_tool_call", "arguments": {}}),
            ]:
                res = await s.call_tool(name, args)
                out.append(res.structured_content or json.loads(res.content[0].text))
        return out

    found, schema, made, bad_args, typo, recursive = asyncio.run(run())
    hit = next(t for t in found["tools"] if t["name"] == "studio_movie_init")
    assert hit["listed"] is False and "film" in hit["profiles"]
    assert schema["listed"] is False and "project_dir" in schema["input_schema"]["properties"]
    assert made["ok"] is True and (project / "movie.manifest.json").is_file()
    assert bad_args["ok"] is False and bad_args["code"] == "invalid_arguments"
    assert typo["code"] == "unknown_tool" and "studio_movie_init" in typo["fix"]["suggestions"]
    assert recursive["code"] == "unknown_tool"


# --------------------------------------------------------------------------- CLI, doctor, installers


def test_the_cli_keeps_every_command_whatever_the_profile(monkeypatch) -> None:
    def commands() -> set[str]:
        action = next(a for a in build_parser()._actions if a.dest == "command")
        return set(action.choices)

    before = commands()
    monkeypatch.setenv(tool_profiles.ENV_VAR, "core")
    assert commands() == before and {"movie", "flow", "storyboard", "take"} <= before


def test_list_profiles_json_reports_each_count(capsys) -> None:
    assert cli_main(["mcp", "--list-profiles", "--json", "--profile", "brand"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["total_tools"] == 90 and report["selected"] == "brand"
    assert report["profiles"]["all"]["listed_tools"] == 90
    assert report["profiles"]["core"]["listed_tools"] == len(_expected("core"))
    assert report["profiles"]["brand"]["listed_tools"] == len(_expected("brand"))


def test_doctor_reports_profile_counts(monkeypatch) -> None:
    from antigravity_studio.doctor import _mcp_profiles

    monkeypatch.setenv(tool_profiles.ENV_VAR, "short")
    warnings: list[str] = []
    report = _mcp_profiles(warnings)
    assert report["selected"] == "short" and report["listed_tools"]["short"] == len(_expected("short"))
    assert not warnings
    monkeypatch.setenv(tool_profiles.ENV_VAR, "bogus")
    _mcp_profiles(warnings)
    assert warnings and "bogus" in warnings[0]


def test_install_plugin_bakes_the_profile_into_every_launcher(tmp_path: Path) -> None:
    res = install_plugin("all", launcher="installed", plugins_dir=str(tmp_path), dry_run=True, profile="core, short")
    assert res["ok"] and res["mcp_profile"] == "core,short"
    assert res["launcher"]["args"][-3:] == ["mcp", "--profile", "core,short"]
    by_target = {r["target"]: r for r in res["results"]}
    assert by_target["antigravity"]["launcher"]["args"][-2:] == ["--profile", "core,short"]
    assert "--profile core,short" in by_target["gemini-app"]["command"]
    assert "--profile core,short" in by_target["claude-code"]["mcp_command"]
    assert "--profile core,short" in by_target["codex"]["mcp_command"]


def test_install_plugin_default_is_unchanged_and_bad_profiles_are_refused(tmp_path: Path) -> None:
    res = install_plugin("claude-code", launcher="installed", dry_run=True)
    assert res["launcher"]["args"][-1] == "mcp" and "--profile" not in res["results"][0]["mcp_command"]
    bad = install_plugin("claude-code", launcher="installed", dry_run=True, profile="movie")
    assert bad["ok"] is False and bad["code"] == "unknown_profile"


def test_antigravity_plugin_config_carries_the_profile(tmp_path: Path) -> None:
    res = install_plugin("antigravity", launcher="installed", plugins_dir=str(tmp_path), profile="brand")
    assert res["ok"], res
    cfg = json.loads((tmp_path / "antigravity-studio" / "mcp_config.json").read_text())
    assert cfg["mcpServers"]["studio"]["args"][-2:] == ["--profile", "brand"]
