"""The access-lane registry tools, driven through call_tool, the MCP wrapper and the CLI parser."""

from __future__ import annotations

import json

import pytest

from antigravity_studio import access_tools, google_catalog, keystore, lanes, tool_registry
from antigravity_studio.cli import build_parser
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.google_catalog import Catalog, ModelInfo
from tests.access_helpers import FAKE_KEY, FakeKeyring, make_isolated


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    return make_isolated(tmp_path, monkeypatch)


def _spec(name):
    return next(s for s in tool_registry.load_all() if s.name == name)


def _cli(argv):
    args = build_parser().parse_args(argv)
    return tool_registry.run_cli_tool(args)


def _mcp(name, **kwargs):
    """Call a tool the way the MCP server does (surface = mcp)."""
    captured = {}

    class Fake:
        def add_tool(self, fn, name, description):
            captured[name] = fn

    tool_registry.register_mcp(Fake())
    return captured[name](**kwargs)


def _model(name, family, methods=("generateContent",)):
    return ModelInfo(name, name, methods, None, None, family)


CATALOG = Catalog((_model("gemini-3.1-flash", "text"), _model("gemini-nano-banana-2.1", "image"),
                   _model("gemini-omni-1.2-flash", "video")), False, 123.0)


@pytest.fixture()
def valid_key(monkeypatch):
    seen = []

    def fake_validate(key, **kwargs):
        seen.append(key)
        return {"ok": True, "models": 3, "families": {"text": 1, "image": 1, "video": 1}}

    monkeypatch.setattr(google_catalog, "validate_key", fake_validate)
    return seen


def _no_json_key_leak(payload):
    assert FAKE_KEY not in json.dumps(payload)


# --------------------------------------------------------------------------- registration


def test_all_tools_are_registered_with_the_right_cli_paths():
    paths = {s.name: s.cli for s in tool_registry.load_all()}
    assert paths["studio_connect_google"] == ("connect", "google")
    assert paths["studio_models_list"] == ("models", "list")
    assert paths["studio_lanes_status"] == ("lanes", "status")
    assert paths["studio_lanes_configure"] == ("lanes", "configure")
    assert paths["studio_budget_status"] == ("budget", "status")
    assert paths["studio_budget_set_cap"] == ("budget", "set-cap")


# --------------------------------------------------------------------------- connect


def test_connect_with_key_validates_then_stores_and_returns_only_the_masked_key(isolated, valid_key):
    out = _cli(["connect", "google", "--key", FAKE_KEY, "--json"])
    assert out["ok"] is True and out["stored_in"] == "keychain" and out["key"] == "...WXYZ"
    assert out["models"] == 3 and out["families"]["video"] == 1
    assert out["free_tier_notice"] == lanes.FREE_TIER_NOTICE
    assert any("command line" in w for w in out["warnings"])
    assert valid_key == [FAKE_KEY]
    assert isolated.store[(keystore.SERVICE, keystore.USERNAME)] == FAKE_KEY
    _no_json_key_leak(out)


def test_connect_does_not_store_a_key_that_fails_validation(isolated, monkeypatch):
    def refuse(key, **kwargs):
        raise StudioError(StudioFailure(ErrorClass.AUTH, "auth_failed", f"Key {key} refused.", "Reconnect."))

    monkeypatch.setattr(google_catalog, "validate_key", refuse)
    out = tool_registry.call_tool(_spec("studio_connect_google"), {"key": FAKE_KEY, "key_stdin": False,
                                                                 "remove": False})
    assert out["ok"] is False and out["error_class"] == "AUTH"
    assert isolated.store == {}
    _no_json_key_leak(out)


def test_connect_prompts_with_getpass_on_a_terminal(isolated, valid_key, monkeypatch):
    monkeypatch.setattr(access_tools, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(access_tools, "_prompt_secret", lambda: f"  {FAKE_KEY}  ")
    out = _cli(["connect", "google"])
    assert out["ok"] is True and valid_key == [FAKE_KEY]
    assert not any("command line" in w for w in out.get("warnings", []))


def test_connect_without_a_key_and_without_a_terminal_explains_what_to_do(isolated, monkeypatch):
    monkeypatch.setattr(access_tools, "_stdin_is_tty", lambda: False)
    out = _cli(["connect", "google"])
    assert out["ok"] is False and out["error_class"] == "FIX_INPUT" and out["code"] == "no_key_given"
    assert "terminal" in out["action"] and "key" in out["action"]


def test_under_mcp_a_missing_key_is_a_plain_failure_and_stdin_is_never_touched(isolated, monkeypatch):
    def boom(*a):
        raise AssertionError("stdin or the prompt was read under MCP")

    monkeypatch.setattr(access_tools, "_stdin_is_tty", lambda: True)  # even if stdin looks like a tty
    monkeypatch.setattr(access_tools, "_prompt_secret", boom)
    monkeypatch.setattr(access_tools, "_read_stdin", boom)
    out = _mcp("studio_connect_google")
    assert out["ok"] is False and out["code"] == "no_key_given"
    stdin_out = _mcp("studio_connect_google", key_stdin=True)
    assert stdin_out["ok"] is False and stdin_out["code"] == "stdin_not_available"


def test_under_mcp_a_passed_key_works(isolated, valid_key):
    out = _mcp("studio_connect_google", key=FAKE_KEY)
    assert out["ok"] is True and out["key"] == "...WXYZ"
    _no_json_key_leak(out)


def test_connect_key_stdin_on_the_cli(isolated, valid_key, monkeypatch):
    monkeypatch.setattr(access_tools, "_read_stdin", lambda: f"{FAKE_KEY}\nignored second line\n")
    out = _cli(["connect", "google", "--key-stdin"])
    assert out["ok"] is True and valid_key == [FAKE_KEY]


def test_connect_rejects_key_and_key_stdin_together(isolated):
    out = _cli(["connect", "google", "--key", FAKE_KEY, "--key-stdin"])
    assert out["ok"] is False and out["code"] == "conflicting_inputs"


def test_connect_empty_stdin_is_a_plain_failure(isolated, monkeypatch):
    monkeypatch.setattr(access_tools, "_read_stdin", lambda: "\n")
    out = _cli(["connect", "google", "--key-stdin"])
    assert out["ok"] is False and out["code"] == "no_key_given"


def test_connect_on_a_system_without_a_keychain_uses_the_private_file(tmp_path, monkeypatch, valid_key):
    make_isolated(tmp_path, monkeypatch)
    monkeypatch.setattr(keystore, "_default_keyring", lambda: FakeKeyring(priority=0))
    out = _cli(["connect", "google", "--key", FAKE_KEY])
    assert out["stored_in"] == "file" and any("no keychain" in w for w in out["warnings"])
    assert (tmp_path / "data" / "secrets" / "google_api_key").is_file()


def test_connect_warns_when_an_env_var_will_override_the_stored_key(isolated, valid_key, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyENVENVENVENVENVENVENVENV99ZZZZ")
    out = _cli(["connect", "google", "--key", FAKE_KEY])
    assert any("GEMINI_API_KEY" in w and "overrides" in w for w in out["warnings"])


def test_connect_remove(isolated, valid_key):
    _cli(["connect", "google", "--key", FAKE_KEY])
    out = _cli(["connect", "google", "--remove"])
    assert out == {"ok": True, "removed_from": ["keychain"], "warnings": []}
    assert keystore.resolve_key() is None
    again = _cli(["connect", "google", "--remove"])
    assert again["ok"] is True and again["removed_from"] == []


def test_connect_remove_warns_when_env_key_remains(isolated, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", FAKE_KEY)
    out = _cli(["connect", "google", "--remove"])
    assert any("GOOGLE_API_KEY" in w for w in out["warnings"])
    _no_json_key_leak(out)


def test_real_stdin_helpers(monkeypatch):
    import io
    import sys

    monkeypatch.setattr(sys, "stdin", io.StringIO("abc\n"))
    assert access_tools._read_stdin() == "abc\n"
    assert access_tools._stdin_is_tty() is False
    seen = {}

    def fake_getpass(prompt, stream=None):
        seen["prompt"], seen["stream"] = prompt, stream
        return "secret"

    monkeypatch.setattr(access_tools.getpass, "getpass", fake_getpass)
    assert access_tools._prompt_secret() == "secret"
    assert seen["stream"] is sys.stderr and "API key" in seen["prompt"]


# --------------------------------------------------------------------------- models


def test_models_list_masks_the_key_and_filters_by_family(isolated, monkeypatch):
    keystore.store_key(FAKE_KEY, keyring_module=isolated)
    calls = []

    def fake_get(key, *, refresh=False, **kwargs):
        calls.append((key, refresh))
        return CATALOG

    monkeypatch.setattr(google_catalog, "get_catalog", fake_get)
    out = _cli(["models", "list", "--refresh", "--family", "video"])
    assert out["ok"] is True and calls == [(FAKE_KEY, True)]
    assert out["key"] == {"source": "keychain", "masked": "...WXYZ"}
    assert out["cached"] is False and out["count"] == 1
    assert out["models"] == [{"name": "gemini-omni-1.2-flash", "family": "video", "methods": ["generateContent"]}]
    assert out["families"] == {"text": 1, "image": 1, "video": 1}
    _no_json_key_leak(out)


def test_models_list_without_a_key_says_how_to_connect(isolated):
    out = _cli(["models", "list"])
    assert out["ok"] is False and out["error_class"] == "AUTH"


def test_models_list_rejects_an_unknown_family(isolated, monkeypatch):
    keystore.store_key(FAKE_KEY, keyring_module=isolated)
    monkeypatch.setattr(google_catalog, "get_catalog", lambda *a, **k: CATALOG)
    out = _cli(["models", "list", "--family", "sound"])
    assert out["ok"] is False and out["error_class"] == "FIX_INPUT"


# --------------------------------------------------------------------------- lanes


def test_lanes_status_without_a_key_does_not_touch_the_network(isolated, monkeypatch):
    monkeypatch.setattr(google_catalog, "get_catalog", lambda *a, **k: pytest.fail("network"))
    out = _cli(["lanes", "status"])
    assert out["ok"] is True and out["key"]["connected"] is False
    assert out["lanes"]["H"]["available"] is True


def test_lanes_status_uses_only_the_cached_catalog(isolated, monkeypatch):
    keystore.store_key(FAKE_KEY, keyring_module=isolated)
    monkeypatch.setattr(google_catalog, "cached_catalog", lambda key: CATALOG)
    out = _cli(["lanes", "status"])
    assert out["stages"]["image"]["lane"] in ("F", "K")
    assert out["key"] == {"connected": True, "source": "keychain", "masked": "...WXYZ"}
    _no_json_key_leak(out)


def test_lanes_status_probes_the_browser_only_when_asked(isolated, monkeypatch):
    probes = []
    monkeypatch.setattr(access_tools, "_probe_browser", lambda: probes.append(1) or False)
    cfg = lanes.LaneConfig(has_flow_subscription=True)
    lanes.save_config(cfg)
    assert _cli(["lanes", "status"])["lanes"]["F"]["available"] is True and probes == []
    out = _cli(["lanes", "status", "--check-browser"])
    assert probes == [1] and out["lanes"]["F"]["available"] is False


def test_probe_browser_reads_the_doctor_probe(monkeypatch):
    from antigravity_studio import doctor

    monkeypatch.setattr(doctor, "_probe_chrome_cdp", lambda: {"live": True})
    assert access_tools._probe_browser() is True
    monkeypatch.setattr(doctor, "_probe_chrome_cdp", lambda: {"live": False})
    assert access_tools._probe_browser() is False


def test_lanes_configure_sets_and_persists(isolated):
    out = _cli(["lanes", "configure", "--order", "k", "h", "--lane-f-mode", "auto_submit",
                "--has-flow-subscription", "yes", "--acknowledge-free-tier"])
    assert out["ok"] is True
    assert out["config"] == {"order": ["K", "H"], "lane_f_mode": "auto_submit",
                             "has_flow_subscription": True, "free_tier_acknowledged": True}
    assert lanes.load_config().order == ("K", "H")
    shown = _cli(["lanes", "configure"])  # no changes: shows the current settings
    assert shown["config"] == out["config"]


@pytest.mark.parametrize("word,expected", [("yes", True), ("NO", False), ("unknown", None), ("true", True),
                                           ("false", False)])
def test_flow_subscription_tristate(isolated, word, expected):
    out = _cli(["lanes", "configure", "--has-flow-subscription", word])
    assert out["ok"] is True and out["config"]["has_flow_subscription"] is expected


@pytest.mark.parametrize("argv", [
    ["--has-flow-subscription", "maybe"], ["--order"], ["--order", "X"], ["--lane-f-mode", "yolo"]])
def test_lanes_configure_rejects_bad_input_in_plain_words(isolated, argv):
    out = _cli(["lanes", "configure", *argv])
    assert out["ok"] is False and out["error_class"] == "FIX_INPUT"


def test_lanes_configure_keeps_unrelated_settings(isolated):
    _cli(["lanes", "configure", "--has-flow-subscription", "yes", "--acknowledge-free-tier"])
    out = _cli(["lanes", "configure", "--lane-f-mode", "auto_submit"])
    assert out["config"]["has_flow_subscription"] is True and out["config"]["free_tier_acknowledged"] is True


# --------------------------------------------------------------------------- budget


def test_budget_status_and_set_cap(tmp_path):
    project = str(tmp_path / "proj")
    assert _cli(["budget", "status", "--project-dir", project])["cap_usd"] == 25.0
    out = _cli(["budget", "set-cap", "--project-dir", project, "--usd", "5"])
    assert out["ok"] is True and out["cap_usd"] == 5.0
    assert _cli(["budget", "status", "--project-dir", project])["cap_usd"] == 5.0


def test_budget_set_cap_rejects_a_negative_amount(tmp_path):
    out = _cli(["budget", "set-cap", "--project-dir", str(tmp_path), "--usd", "-3"])
    assert out["ok"] is False and out["error_class"] == "FIX_INPUT"


def test_empty_hidden_prompt_is_a_plain_failure(isolated, monkeypatch):
    monkeypatch.setattr(access_tools, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(access_tools, "_prompt_secret", lambda: "   ")
    out = _cli(["connect", "google"])
    assert out["ok"] is False and out["code"] == "no_key_given"
