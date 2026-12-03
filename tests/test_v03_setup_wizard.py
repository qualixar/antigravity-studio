"""`agstudio setup`: plain steps, honest failures, no prompts off a terminal, stdout stays clean."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from antigravity_studio import setup_wizard
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.fetch import FetchResult, load_allowlist, select_item
from antigravity_studio.setup_wizard import SetupDeps, SetupOptions, run_setup

PLAT = "linux-x64"


class Recorder:
    """Fake collaborators that remember what they were asked and touch nothing real."""

    def __init__(self, tmp_path: Path, *, hosts=("antigravity", "claude-code")) -> None:
        self.tmp = tmp_path
        self.fetched: list[str] = []
        self.plugins: list[str] = []
        self.skills: list[tuple[tuple[str, ...], str]] = []
        self.hosts = list(hosts)
        self.fail_fetch: dict[str, Exception] = {}
        self.fail_plugin: set[str] = set()
        self.skills_result: dict | None = None
        self.node: str | None = None
        self.doctor_report = {"ok": True, "warnings": ["w1", "w2"], "install_hints": ["h1"]}
        self.asked: list[str] = []
        self.answers: list[str] = []
        self.present_skills: set[tuple[str, str]] = set()

    def fetcher(self, item_id, *, platform=None, dest_root=None, **_kw):
        self.fetched.append(item_id)
        if item_id in self.fail_fetch:
            raise self.fail_fetch[item_id]
        item = select_item(load_allowlist(), item_id, platform)
        base = dest_root / item.id / item.version
        base.mkdir(parents=True, exist_ok=True)
        if item.archive:
            top = base / "extracted" / "node-top" / "bin"
            top.mkdir(parents=True)
            for exe in ("node", "npm", "npx"):
                (top / exe).write_bytes(b"x")
            path = base / "extracted"
        else:
            path = base / item.filename
            path.write_bytes(b"x")
        return FetchResult(path=path, sha256=item.sha256, cached=False, item=item)

    def install_plugin(self, target, **_kw):
        self.plugins.append(target)
        if target in self.fail_plugin:
            return {"ok": False, "error": "disk is read-only"}
        if target == "antigravity":
            return {"ok": True, "results": [{"target": target, "plugin_dir": "/x/plugins/antigravity-studio"}]}
        if target == "claude-code":
            return {"ok": True, "results": [{"target": target, "command": "claude mcp add studio"}]}
        return {"ok": True, "results": [{"target": target}]}

    def install_skills(self, names, *, target):
        self.skills.append((tuple(names), target))
        if self.skills_result is not None:
            return self.skills_result
        return {"ok": True, "installed": [{"skill": n} for n in names]}

    def ask(self, prompt):
        self.asked.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def deps(self, **over) -> SetupDeps:
        base = SetupDeps(
            fetcher=self.fetcher, platform=PLAT, dest_root=self.tmp / "rt",
            detect_hosts=lambda: list(self.hosts), install_plugin=self.install_plugin,
            install_skills=self.install_skills, skill_present=lambda host, name: (host, name) in self.present_skills,
            doctor=lambda: self.doctor_report, is_tty=lambda: False, ask=self.ask,
            data_dir=lambda: self.tmp / "data", resolve_node=lambda: self.node,
        )
        return replace(base, **over)


@pytest.fixture()
def rec(tmp_path: Path) -> Recorder:
    return Recorder(tmp_path)


def _step(result: dict, name: str) -> dict:
    return next(s for s in result["steps"] if s["step"] == name)


def test_default_non_tty_run(rec: Recorder, tmp_path: Path):
    result = run_setup(SetupOptions(), rec.deps())
    assert result["ok"] is True
    names = [s["step"] for s in result["steps"]]
    assert names == ["detect", "plugin:antigravity", "plugin:claude-code", "skills:antigravity",
                     "skills:claude-code", "runtime:sface", "runtime:yunet", "runtime:agent-browser",
                     "lanes", "doctor"]
    assert all(set(s) <= {"step", "ok", "detail", "fix"} and s["ok"] for s in result["steps"])
    assert rec.plugins == ["antigravity", "claude-code"]
    assert rec.fetched == ["sface", "yunet", "agent-browser"]  # node only on request
    assert rec.asked == []
    lanes = json.loads((tmp_path / "data" / "lanes.json").read_text(encoding="utf-8"))
    assert lanes == {"order": ["F", "K", "H"], "lane_f_mode": "assisted",
                     "has_flow_subscription": None, "free_tier_acknowledged": False}
    assert result["doctor"]["warnings"] == ["w1", "w2"]
    assert isinstance(result["summary"], str) and "\n" not in result["summary"]
    assert "Restart Antigravity" in result["summary"]
    assert "claude mcp add studio" in _step(result, "plugin:claude-code")["detail"]


def test_yes_never_prompts_even_on_a_terminal(rec: Recorder):
    result = run_setup(SetupOptions(yes=True), rec.deps(is_tty=lambda: True))
    assert result["ok"] is True and rec.asked == []


def test_dry_run_plans_but_changes_nothing(rec: Recorder, tmp_path: Path):
    result = run_setup(SetupOptions(dry_run=True, with_node=True), rec.deps(is_tty=lambda: True))
    assert result["ok"] is True
    assert rec.fetched == [] and rec.plugins == [] and rec.skills == [] and rec.asked == []
    assert not (tmp_path / "data").exists() and not (tmp_path / "rt").exists()
    assert all(s["ok"] for s in result["steps"])
    assert any("would" in s["detail"].lower() for s in result["steps"])
    assert "node" in [s["step"].split(":")[-1] for s in result["steps"]]
    assert result["summary"].lower().startswith("dry run")


def test_failed_download_does_not_stop_setup(rec: Recorder, tmp_path: Path):
    rec.fail_fetch["yunet"] = StudioError(StudioFailure(
        ErrorClass.RETRYABLE, "network_error", "The connection to the service dropped or timed out.",
        "Check your internet and run setup again.", {"kind": "retry_later"}, detail="secret-internal"))
    rec.fail_fetch["agent-browser"] = OSError("disk full")
    result = run_setup(SetupOptions(), rec.deps())
    assert result["ok"] is False
    bad = _step(result, "runtime:yunet")
    assert bad["ok"] is False
    assert "dropped or timed out" in bad["detail"] and "secret-internal" not in bad["detail"]
    assert bad["fix"] == {"kind": "retry_later"}
    assert _step(result, "runtime:agent-browser")["ok"] is False
    assert _step(result, "runtime:sface")["ok"] is True
    assert _step(result, "lanes")["ok"] and _step(result, "doctor")["ok"]  # setup went on
    assert (tmp_path / "data" / "lanes.json").exists()
    assert "did not finish" in result["summary"] and "yunet" in result["summary"]


def test_plugin_failure_is_a_failed_step_with_a_fix(rec: Recorder):
    rec.fail_plugin.add("antigravity")
    result = run_setup(SetupOptions(), rec.deps())
    step = _step(result, "plugin:antigravity")
    assert step["ok"] is False and "read-only" in step["detail"]
    assert step["fix"] == {"kind": "run", "command": "agstudio install-plugin --target antigravity"}
    assert result["ok"] is False
    assert "plugin:claude-code" in [s["step"] for s in result["steps"]]


def test_plugin_exception_is_classified(rec: Recorder):
    def boom(target, **_kw):
        raise PermissionError("denied")

    result = run_setup(SetupOptions(), rec.deps(install_plugin=boom))
    assert _step(result, "plugin:antigravity")["ok"] is False
    assert result["ok"] is False


def test_skills_install_only_missing_and_skipped_when_present(rec: Recorder):
    rec.present_skills = {("antigravity", "brief2mp4"), ("antigravity", "brief2motion")}
    result = run_setup(SetupOptions(), rec.deps())
    assert "already installed" in _step(result, "skills:antigravity")["detail"]
    assert rec.skills == [(("brief2mp4", "brief2motion"), "claude-code")]
    rec.present_skills = {("claude-code", "brief2mp4")}
    rec.skills.clear()
    run_setup(SetupOptions(), rec.deps())
    assert (("brief2motion",), "claude-code") in rec.skills


def test_skills_failure_is_a_failed_step(rec: Recorder):
    rec.skills_result = {"ok": False, "error": "brief2mp4: offline"}
    result = run_setup(SetupOptions(hosts=["claude-code"]), rec.deps())
    step = _step(result, "skills:claude-code")
    assert step["ok"] is False and "offline" in step["detail"]
    assert step["fix"]["command"] == "agstudio install-skills brief2mp4 brief2motion --target claude-code"


def test_gemini_app_gets_plugin_step_but_no_skills_step(rec: Recorder):
    result = run_setup(SetupOptions(hosts=["gemini-app"]), rec.deps())
    names = [s["step"] for s in result["steps"]]
    assert "plugin:gemini-app" in names and not any(n.startswith("skills:") for n in names)
    assert "Task mode" in _step(result, "plugin:gemini-app")["detail"]


def test_skip_hosts_and_with_skills_off(rec: Recorder):
    result = run_setup(SetupOptions(skip_hosts=True), rec.deps())
    assert rec.plugins == [] and rec.skills == []
    assert "skipped" in _step(result, "detect")["detail"].lower()
    result = run_setup(SetupOptions(with_skills=False), rec.deps())
    assert not [s for s in result["steps"] if s["step"].startswith("skills:")]


def test_no_hosts_found_is_not_a_failure(tmp_path: Path):
    rec = Recorder(tmp_path, hosts=())
    result = run_setup(SetupOptions(), rec.deps())
    assert result["ok"] is True
    assert "no supported host" in _step(result, "detect")["detail"].lower()


def test_explicit_hosts_win_over_detection(rec: Recorder):
    run_setup(SetupOptions(hosts=["gemini-app"]), rec.deps())
    assert rec.plugins == ["gemini-app"]


def test_invalid_hosts_and_lanes_are_rejected_early(rec: Recorder):
    with pytest.raises(StudioError) as exc:
        run_setup(SetupOptions(hosts=["vim"]), rec.deps())
    assert exc.value.failure.error_class is ErrorClass.FIX_INPUT
    with pytest.raises(StudioError):
        run_setup(SetupOptions(hosts=["all"]), rec.deps())
    with pytest.raises(StudioError):
        run_setup(SetupOptions(lanes=["X"]), rec.deps())
    with pytest.raises(StudioError):
        run_setup(SetupOptions(lanes=[]), rec.deps())
    assert rec.plugins == [] and rec.fetched == []


def test_lanes_order_is_kept_and_normalised(rec: Recorder, tmp_path: Path):
    run_setup(SetupOptions(lanes=["k", "F", "k"]), rec.deps())
    data = json.loads((tmp_path / "data" / "lanes.json").read_text(encoding="utf-8"))
    assert data["order"] == ["K", "F"]


def test_existing_lanes_file_is_never_overwritten(rec: Recorder, tmp_path: Path):
    path = tmp_path / "data" / "lanes.json"
    path.parent.mkdir()
    path.write_text('{"order": ["H"]}', encoding="utf-8")
    result = run_setup(SetupOptions(), rec.deps())
    assert path.read_text(encoding="utf-8") == '{"order": ["H"]}'
    assert "kept" in _step(result, "lanes")["detail"].lower()


def test_with_node_downloads_only_without_a_good_system_node(rec: Recorder):
    rec.node = "/usr/bin/node"
    result = run_setup(SetupOptions(with_node=True), rec.deps())
    assert "node" not in rec.fetched
    assert "already" in _step(result, "runtime:node")["detail"].lower()
    rec.node = None
    run_setup(SetupOptions(with_node=True), rec.deps())
    assert "node" in rec.fetched


def test_flags_turn_runtimes_off(rec: Recorder):
    result = run_setup(SetupOptions(with_identity=False, with_browser=False), rec.deps())
    assert rec.fetched == []
    assert not [s for s in result["steps"] if s["step"].startswith("runtime:")]


def test_doctor_failure_is_reported_in_the_summary(rec: Recorder):
    rec.doctor_report = {"ok": False, "warnings": [], "install_hints": ["Install FFmpeg: brew install ffmpeg"]}
    result = run_setup(SetupOptions(), rec.deps())
    assert result["ok"] is True  # setup's own steps worked; the doctor note is advice
    assert "ffmpeg" in result["summary"].lower()
    assert result["doctor"]["ok"] is False


def test_doctor_crash_does_not_crash_setup(rec: Recorder):
    def boom():
        raise OSError("probe failed")

    result = run_setup(SetupOptions(), rec.deps(doctor=boom))
    assert _step(result, "doctor")["ok"] is False
    assert result["ok"] is False


# --------------------------------------------------------------------------- interactive


class _Tty:
    def isatty(self) -> bool:
        return True


def test_interactive_prompts_go_to_stderr_only(rec: Recorder, tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", _Tty())
    answers = iter(["y", "y", "n", "y"])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    deps = rec.deps(is_tty=setup_wizard._stdin_is_tty, ask=setup_wizard._ask_stderr)
    result = run_setup(SetupOptions(), deps)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Google AI Pro or Ultra plan? (y/n/skip)" in captured.err
    assert "Google AI Studio API key" in captured.err
    assert "face-check models (40 MB)" in captured.err
    assert "fast browser helper (20 MB)" in captured.err
    assert captured.err.count("?") == 4
    assert "sface" not in rec.fetched and "yunet" not in rec.fetched  # answered n to models
    assert "agent-browser" in rec.fetched
    lanes = json.loads((tmp_path / "data" / "lanes.json").read_text(encoding="utf-8"))
    assert lanes["has_flow_subscription"] is True
    assert "agstudio connect google" in result["summary"]


def test_interactive_skip_and_junk_answers_use_defaults(rec: Recorder, tmp_path: Path, monkeypatch):
    monkeypatch.setattr("sys.stdin", _Tty())
    answers = iter(["skip", "maybe", "", "whatever"])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    result = run_setup(SetupOptions(),
                       rec.deps(is_tty=setup_wizard._stdin_is_tty, ask=setup_wizard._ask_stderr))
    lanes = json.loads((tmp_path / "data" / "lanes.json").read_text(encoding="utf-8"))
    assert lanes["has_flow_subscription"] is None
    assert rec.fetched == ["sface", "yunet", "agent-browser"]
    assert "agstudio connect google" not in result["summary"]


def test_interactive_no_plan_means_false(rec: Recorder, tmp_path: Path):
    rec.answers = ["n", "n", "y", "y"]
    run_setup(SetupOptions(), rec.deps(is_tty=lambda: True))
    lanes = json.loads((tmp_path / "data" / "lanes.json").read_text(encoding="utf-8"))
    assert lanes["has_flow_subscription"] is False


def test_interactive_eof_falls_back_to_defaults(rec: Recorder):
    result = run_setup(SetupOptions(), rec.deps(is_tty=lambda: True))  # ask raises EOFError
    assert result["ok"] is True and rec.fetched == ["sface", "yunet", "agent-browser"]


def test_flags_off_are_not_asked_about(rec: Recorder):
    rec.answers = ["y", "n"]
    run_setup(SetupOptions(with_identity=False, with_browser=False), rec.deps(is_tty=lambda: True))
    assert len(rec.asked) == 2


def test_stdin_is_tty_handles_missing_stdin(monkeypatch):
    monkeypatch.setattr("sys.stdin", None)
    assert setup_wizard._stdin_is_tty() is False

    class Broken:
        def isatty(self):
            raise ValueError("closed")

    monkeypatch.setattr("sys.stdin", Broken())
    assert setup_wizard._stdin_is_tty() is False


# --------------------------------------------------------------------------- registry + real wiring


def test_tool_is_registered_and_runs_through_call_tool(rec: Recorder, monkeypatch):
    from antigravity_studio import tool_registry

    spec = next(s for s in tool_registry.load_all() if s.name == "studio_setup")
    assert spec.cli == ("setup",)
    monkeypatch.setattr(setup_wizard, "default_deps", lambda: rec.deps())
    out = tool_registry.call_tool(spec, {"yes": True, "dry_run": True, "lanes": None, "hosts": None})
    assert out["ok"] is True and out["steps"]
    bad = tool_registry.call_tool(spec, {"lanes": ["Z"]})
    assert bad["ok"] is False and bad["error_class"] == "FIX_INPUT"


@pytest.fixture()
def fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".claude").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("AGSTUDIO_ANTIGRAVITY_PLUGINS_DIR", raising=False)
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "appdata"))
    return home


def test_default_host_detection_uses_config_dirs(fake_home: Path, monkeypatch):
    monkeypatch.setattr(setup_wizard.sys, "platform", "linux")
    assert setup_wizard.detect_hosts() == ["antigravity", "claude-code"]
    (fake_home / ".claude").rmdir()
    assert setup_wizard.detect_hosts() == ["antigravity"]
    (fake_home / ".gemini" / "config").rmdir()
    (fake_home / ".gemini").rmdir()
    assert setup_wizard.detect_hosts() == []


def test_default_skill_present_checks_real_locations(fake_home: Path):
    assert setup_wizard.skill_present("claude-code", "brief2mp4") is False
    (fake_home / ".claude" / "skills" / "brief2mp4").mkdir(parents=True)
    assert setup_wizard.skill_present("claude-code", "brief2mp4") is True
    plugin_skill = fake_home / ".gemini" / "config" / "plugins" / "antigravity-studio" / "skills" / "x"
    plugin_skill.mkdir(parents=True)
    assert setup_wizard.skill_present("antigravity", "x") is True
    assert setup_wizard.skill_present("gemini-app", "x") is False


def test_end_to_end_with_real_plugin_installer_in_a_fake_home(fake_home: Path, rec: Recorder, tmp_path: Path):
    deps = rec.deps(detect_hosts=setup_wizard.detect_hosts, install_plugin=setup_wizard.install_plugin,
                    data_dir=setup_wizard.user_data_dir)
    result = run_setup(SetupOptions(with_skills=False, with_identity=False, with_browser=False,
                                    hosts=["antigravity"]), deps)
    assert result["ok"] is True
    assert (fake_home / ".gemini" / "config" / "plugins" / "antigravity-studio" / "plugin.json").is_file()
    assert (tmp_path / "appdata" / "lanes.json").is_file()


def test_lane_names_and_comma_lists_are_accepted(rec: Recorder, tmp_path: Path):
    """Live finding (3 Dec clean install): users and docs write lane names, not letters."""
    run_setup(SetupOptions(lanes=["handoff"]), rec.deps())
    data = json.loads((tmp_path / "data" / "lanes.json").read_text(encoding="utf-8"))
    assert data["order"] == ["H"]


def test_lane_name_list_normalises(rec: Recorder, tmp_path: Path):
    run_setup(SetupOptions(lanes=["flow,key", "Hand-off"]), rec.deps())
    data = json.loads((tmp_path / "data" / "lanes.json").read_text(encoding="utf-8"))
    assert data["order"] == ["F", "K", "H"]



def test_explicit_lanes_update_an_existing_file_and_keep_other_settings(rec: Recorder, tmp_path: Path):
    """Review LOW 20: setup --lanes was silently ignored once lanes.json existed."""
    path = tmp_path / "data" / "lanes.json"
    path.parent.mkdir()
    path.write_text('{"order": ["H"], "lane_f_mode": "auto_submit"}', encoding="utf-8")
    run_setup(SetupOptions(lanes=["key", "handoff"]), rec.deps())
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"order": ["K", "H"], "lane_f_mode": "auto_submit"}
