"""Lane F browser: Chrome launcher, agent-browser wrapper, Flow adapter and tools.

Nothing here starts a real Chrome: agent-browser is a small fake executable written to tmp_path that
reads fake Flow HTML pages (normal, captcha, sign-in redirect, too-quickly, 4K-only).
"""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from antigravity_studio import lanes, runtimes, vault
from antigravity_studio.browser import agent_browser as ab
from antigravity_studio.browser import chrome, flow, tools
from antigravity_studio.browser.agent_browser import AgentBrowser
from antigravity_studio.errors import ErrorClass, StudioError
from tests.helpers import make_rich_motion_clip
from tests.test_v02_movie import _build_project

FAKE = r'''#!__PY__
import json, os, shutil, sys
from html.parser import HTMLParser

D = os.environ["FAKE_AB_DIR"]
args, flags, i = sys.argv[1:], {}, 0
while i < len(args):
    if args[i] in ("--cdp", "--download-path", "--input-mode"):
        flags[args[i]] = args[i + 1]; i += 2
    elif args[i] in ("--json", "--pin-tab"):
        flags[args[i]] = True; i += 1
    else:
        break
cmd = args[i:]
pages = json.load(open(os.path.join(D, "pages.json")))
state_path = os.path.join(D, "state.json")
state = json.load(open(state_path)) if os.path.exists(state_path) else {"url": None, "cards": 0}
with open(os.path.join(D, "calls.jsonl"), "a") as log:
    log.write(json.dumps({"cmd": cmd, "flags": flags}) + "\n")

def out(data=None, ok=True, error=None):
    json.dump(state, open(state_path, "w"))
    print(json.dumps({"success": ok, "data": data} if ok else {"success": False, "error": error}))
    sys.exit(0 if ok else 1)

class P(HTMLParser):
    def __init__(self):
        super().__init__(); self.els = []; self.stack = []; self.text = []
    def handle_starttag(self, tag, attrs):
        el = {"tag": tag, "attrs": dict(attrs), "text": ""}; self.els.append(el); self.stack.append(el)
    def handle_endtag(self, tag):
        if self.stack: self.stack.pop()
    def handle_data(self, data):
        self.text.append(data)
        for el in self.stack: el["text"] += data

def page():
    url = pages.get("redirects", {}).get(state["url"], state["url"])
    p = P(); p.feed(open(os.path.join(D, pages["files"][url])).read()); return url, p

def name_of(el): return (el["attrs"].get("aria-label") or el["text"]).strip()
def role_of(el):
    roles = {"textarea": "textbox", "button": "button", "li": "listitem", "span": "menuitem", "input": "button"}
    return el["attrs"].get("role") or roles.get(el["tag"], el["tag"])

if cmd[0] == "open":
    state["url"] = cmd[1]; out()
url, p = page() if state["url"] else (None, None)
if cmd[0] == "get" and cmd[1] == "url": out({"url": url})
if cmd[0] == "get" and cmd[1] == "text" and len(cmd) < 3:
    out(ok=False, error="Missing arguments for: get text\nUsage: agent-browser get text <selector>")
if cmd[0] == "get" and cmd[1] == "text": out({"text": " ".join(t.strip() for t in p.text if t.strip())})
if cmd[0] == "find":  # real 0.45.0: find <locator> <value> <action> [text]; no "list refs" mode
    out(ok=False, error="Unknown action '--name' for find. Valid actions: click, fill, check, hover, text.")
if cmd[0] == "snapshot":
    refs = {}
    for n, el in enumerate(p.els):
        nm = name_of(el)
        if nm and el["tag"] not in ("main", "menu", "p"):
            refs["e%d" % n] = {"role": role_of(el), "name": nm}
    for k in range(state["cards"]):
        refs["e%d" % (9000 + k)] = {"role": "listitem", "name": "clip %d" % k}
    out({"origin": url, "refs": refs, "snapshot": "\n".join('- %s "%s" [ref=%s]' % (v["role"], v["name"], r) for r, v in refs.items())})
if cmd[0] == "click":
    n = int(cmd[1][2:])
    if n < len(p.els) and name_of(p.els[n]) == "Generate": state["cards"] += 1
    out()
if cmd[0] == "download":
    n = int(cmd[1][2:])
    if os.environ.get("FAKE_AB_EMPTY"): open(cmd[2], "w").close()
    else: shutil.copy(os.path.join(D, "clip.mp4"), cmd[2])
    out()
if cmd[0] == "screenshot":
    open(cmd[1], "wb").write(b"png"); out()
if cmd[0] == "eval": out({"result": True})
if cmd[0] == "wait" and os.environ.get("FAKE_AB_WAIT_FAIL"): out(ok=False, error="element not found after wait")
out()
'''

PAGES = {
    "normal": """<main><textarea aria-label="Prompt"></textarea><input type="file" aria-label="Add ingredient">
<button>Model</button><span>veo-test</span><button>Aspect</button><span>16:9</span><button>Duration</button><span>8</span>
<button>Generate</button><button>Download</button><menu><span>720p Original</span><span>360p</span><span>4K Upscaled</span></menu></main>""",
    "only4k": """<main><textarea aria-label="Prompt"></textarea><button>Generate</button><button>Download</button>
<menu><span>4K Upscaled</span></menu></main>""",
    "nodownload": """<main><textarea aria-label="Prompt"></textarea><button>Generate</button><button>Download</button></main>""",
    "nogen": '<main><textarea aria-label="Prompt"></textarea></main>',
    "captcha": "<main><p>Please solve this CAPTCHA to continue</p></main>",
    "signin": "<main><p>Choose an account</p></main>",
    "tooquick": "<main><p>You are requesting generations too quickly. Slow down.</p></main>",
}
SELECTORS = {
    "schema_version": "1.0.0", "captured_on": "2026-12-03", "flow_ui_version": "fake", "flow_url": "https://flow.test/",
    "selectors": {
        "prompt_box": {"by": "role", "value": "textbox", "name": "Prompt"},
        "generate_button": {"by": "role", "value": "button", "name": "Generate"},
        "ingredient_input": {"by": "label", "value": "Add ingredient", "name": None},
        "model_picker": {"by": "role", "value": "button", "name": "Model"},
        "model_option": {"by": "text", "value": "{value}", "name": None},
        "aspect_picker": {"by": "role", "value": "button", "name": "Aspect"},
        "aspect_option": {"by": "text", "value": "{value}", "name": None},
        "duration_picker": {"by": "role", "value": "button", "name": "Duration"},
        "duration_option": {"by": "text", "value": "{value}", "name": None},
        "result_card": {"by": "role", "value": "listitem", "name": None},
        "download_button": {"by": "role", "value": "button", "name": "Download"},
        "download_720p": {"by": "text", "value": "720p Original", "name": None},
        "download_360p": {"by": "text", "value": "360p", "name": None},
        "download_4k_upscaled": {"by": "text", "value": "4K Upscaled", "name": None},
    },
}


class Env(SimpleNamespace):
    def calls(self) -> list[dict[str, Any]]:
        path = self.dir / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []

    def goto(self, page: str, *, redirect: str | None = None) -> None:
        pages = json.loads((self.dir / "pages.json").read_text())
        pages["files"]["https://flow.test/"] = f"{page}.html"
        pages["redirects"] = {"https://flow.test/": "https://accounts.google.com/signin"} if redirect else {}
        (self.dir / "pages.json").write_text(json.dumps(pages))

    def set_state(self, **kw: Any) -> None:
        path = self.dir / "state.json"
        state = json.loads(path.read_text()) if path.is_file() else {"url": None, "cards": 0}
        path.write_text(json.dumps({**state, **kw}))

    def browser(self, **kw: Any) -> AgentBrowser:
        return AgentBrowser(self.binary, 9333, evidence_dir=self.dir / "evidence", raise_window=lambda: self.raised.append(1), **kw)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    d = tmp_path / "fake"
    d.mkdir()
    for name, html in PAGES.items():
        (d / f"{name}.html").write_text(html)
    (d / "signin.html").write_text(PAGES["signin"])
    (d / "pages.json").write_text(json.dumps({"files": {"https://flow.test/": "normal.html",
                                                        "https://accounts.google.com/signin": "signin.html"}, "redirects": {}}))
    make_rich_motion_clip(d / "clip.mp4", duration=1.2)
    binary = d / "agent-browser"
    binary.write_text(FAKE.replace("__PY__", sys.executable))
    binary.chmod(0o755)
    selectors = d / "selectors.json"
    selectors.write_text(json.dumps(SELECTORS))
    monkeypatch.setenv("FAKE_AB_DIR", str(d))
    monkeypatch.setenv(ab.BINARY_ENV, str(binary))
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    return Env(dir=d, binary=binary, selectors=selectors, raised=[], data=tmp_path / "data")


def adapter(env: Env, **kw: Any) -> flow.FlowAdapter:
    return flow.FlowAdapter(env.browser(), json.loads(env.selectors.read_text()), **kw)


# --------------------------------------------------------------------------- chrome


def test_find_chrome_per_platform(tmp_path: Path) -> None:
    mac = chrome.find_chrome(platform="darwin", is_file=lambda p: str(p) == chrome.MAC_CHROME)
    assert str(mac) == chrome.MAC_CHROME
    assert chrome.find_chrome(platform="darwin", is_file=lambda p: False) is None
    env = {"ProgramFiles": "P", "LOCALAPPDATA": "L"}
    win = chrome.find_chrome(platform="win32", env=env, is_file=lambda p: p.parts[0] == "L")
    assert win is not None and win.parts[0] == "L" and win.name == "chrome.exe"
    on_path = {"chromium": "/usr/bin/chromium"}
    linux = chrome.find_chrome(platform="linux", is_file=lambda p: True, find_on_path=on_path.get)
    assert str(linux) == "/usr/bin/chromium"
    assert chrome.find_chrome(platform="linux", find_on_path=lambda n: None) is None


def test_chrome_command_has_no_automation_flags(tmp_path: Path) -> None:
    cmd = chrome.build_command(Path("/c/chrome"), tmp_path / "prof", 9444, "https://flow.test/")
    assert f"--user-data-dir={tmp_path / 'prof'}" in cmd and "--remote-debugging-port=9444" in cmd
    assert cmd[-1] == "https://flow.test/"
    assert not [a for a in cmd if a.startswith(chrome.FORBIDDEN_FLAGS)]
    assert chrome.build_command(Path("/c/chrome"), tmp_path, 1, None)[-1] != "None"


def test_ensure_chrome_reuses_launches_and_times_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    launched: list[list[str]] = []
    ticks = iter([False, False, True])
    info = chrome.ensure_chrome("https://flow.test/", popen=lambda cmd, **kw: launched.append(cmd), alive=lambda p: next(ticks),
                                sleep=lambda s: None, chrome=Path("/c/chrome"))
    assert info["relaunched"] is True and len(launched) == 1 and (tmp_path / "data" / "chrome-profile").is_dir()
    saved = chrome.read_state()
    assert saved["port"] == info["port"] and f"--remote-debugging-port={info['port']}" in launched[0]
    again = chrome.ensure_chrome(popen=lambda *a, **k: pytest.fail("must reuse"), alive=lambda p: True)
    assert again["relaunched"] is False and again["port"] == info["port"]
    with pytest.raises(StudioError) as err:
        chrome.ensure_chrome(popen=lambda *a, **k: None, alive=lambda p: False, sleep=lambda s: None,
                             chrome=Path("/c/chrome"), timeout=0.0)
    assert err.value.failure.code == "chrome_start_timeout"
    monkeypatch.setattr(chrome, "find_chrome", lambda: None)
    with pytest.raises(StudioError) as err2:
        chrome.ensure_chrome(popen=lambda *a, **k: None, alive=lambda p: False)
    assert err2.value.failure.code == "chrome_not_found"


def test_port_alive_and_free_port_and_bring_to_front(tmp_path: Path) -> None:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert chrome.port_alive(server.server_address[1]) is True
    finally:
        server.shutdown()
        server.server_close()
    assert chrome.port_alive(chrome.free_port(), timeout=0.2) is False
    assert chrome.read_state() == {} or isinstance(chrome.read_state(), dict)
    ran: list[list[str]] = []
    assert chrome.bring_to_front(platform="darwin", run=lambda cmd, **kw: ran.append(cmd)) is True and ran[0][:2] == ["open", "-a"]
    assert chrome.bring_to_front(platform="linux", run=lambda *a, **k: pytest.fail("no")) is False

    def boom(*a: Any, **k: Any) -> None:
        raise OSError("no open")

    assert chrome.bring_to_front(platform="darwin", run=boom) is False


# --------------------------------------------------------------------------- agent-browser wrapper


def _runner(stdout: str = "", code: int = 0, stderr: str = "", exc: Exception | None = None):
    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        run.last = cmd  # type: ignore[attr-defined]
        if exc:
            raise exc
        return subprocess.CompletedProcess(cmd, code, stdout, stderr)

    return run


def test_wrapper_builds_commands_and_parses() -> None:
    run = _runner('{"success": true, "data": {"url": "https://x/"}}')
    br = AgentBrowser("/bin/ab", 9222, runner=run, download_path="/dl", input_mode="human")
    assert br.get_url() == "https://x/"
    assert run.last[:5] == ["/bin/ab", "--cdp", "9222", "--json", "--pin-tab"]  # type: ignore[attr-defined]
    assert "--download-path" in run.last and "--input-mode" in run.last and run.last[-2:] == ["get", "url"]  # type: ignore[attr-defined]
    assert AgentBrowser("/bin/ab", 1, runner=_runner("plain words")).run(["snapshot"]) == "plain words"
    assert AgentBrowser("/bin/ab", 1, runner=_runner("")).snapshot() == {}
    assert br.with_input_mode("smooth").input_mode == "smooth"
    with pytest.raises(ValueError):
        br.find("css", "x")


@pytest.mark.parametrize(("kwargs", "klass", "code"), [
    ({"exc": subprocess.TimeoutExpired("ab", 1)}, ErrorClass.RETRYABLE, "browser_timeout"),
    ({"exc": FileNotFoundError("ab")}, ErrorClass.FIX_INPUT, "agent_browser_missing"),
    ({"stdout": '{"success": false, "error": "element not found: @e3"}', "code": 1}, ErrorClass.UI_CHANGED, "ui_changed"),
    ({"stderr": "Error: ECONNREFUSED 127.0.0.1:9", "code": 1}, ErrorClass.RETRYABLE, "browser_unreachable"),
    ({"stdout": '{"success": false, "error": "boom"}', "code": 1}, ErrorClass.INTERNAL, "browser_error"),
])
def test_wrapper_maps_failures_to_the_taxonomy(kwargs: dict[str, Any], klass: ErrorClass, code: str) -> None:
    with pytest.raises(StudioError) as err:
        AgentBrowser("/bin/ab", 1, runner=_runner(**kwargs)).click("@e1")
    assert (err.value.failure.error_class, err.value.failure.code) == (klass, code)


def test_reply_helpers() -> None:
    assert ab.ref_of({"ref": "@e4"}) == "@e4" and ab.ref_of([{"selector": "@e2"}]) == "@e2" and ab.ref_of([]) is None
    assert ab.ref_of({"matches": [{"id": "@e9"}]}) == "@e9" and ab.ref_of("@e5") == "@e5" and ab.ref_of(7) is None
    assert ab.count_of({"count": 3}) == 3 and ab.count_of([1, 2]) == 2 and ab.count_of({"elements": [1]}) == 1
    assert ab.count_of({"ref": "@e1"}) == 1 and ab.count_of({}) == 0 and ab.count_of("@e1") == 1 and ab.count_of(None) == 0
    assert ab._payload_text({"a": {"text": "deep"}}) == "deep" and ab._payload_text(5) == ""


def test_resolve_binary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe = tmp_path / "ab"
    exe.write_text("x")
    monkeypatch.setenv(ab.BINARY_ENV, str(exe))
    assert ab.resolve_binary() == exe
    monkeypatch.setenv(ab.BINARY_ENV, str(tmp_path / "gone"))
    with pytest.raises(StudioError, match="not installed"):
        ab.resolve_binary()
    monkeypatch.delenv(ab.BINARY_ENV)
    monkeypatch.setattr(runtimes, "find_runtime", lambda name: None)
    with pytest.raises(StudioError) as err:
        ab.resolve_binary()
    assert "runtimes install --names agent-browser" in err.value.failure.action
    monkeypatch.setattr(runtimes, "find_runtime", lambda name: SimpleNamespace(path=exe))
    assert ab.resolve_binary() == exe


# --------------------------------------------------------------------------- challenge detection


def test_challenges_are_detected_with_evidence(env: Env) -> None:
    browser = env.browser()
    browser.open("https://flow.test/")
    assert browser.detect_challenge() is None
    browser.guard("fine")
    for page, redirect in (("captcha", None), ("tooquick", None), ("normal", "signin")):
        env.goto(page, redirect=redirect)
        env.raised.clear()
        with pytest.raises(StudioError) as err:
            browser.guard(page)
        assert err.value.failure.error_class is ErrorClass.CHALLENGE and err.value.failure.fix["kind"] == "human"
        assert (env.dir / "evidence" / f"challenge_{page}.png").is_file() and env.raised == [1]


@pytest.mark.parametrize("text", [
    "Please complete the CAPTCHA", "Our systems have detected unusual traffic from your network",
    "Verify it's you", "Verify its you to continue", "You are requesting generations too quickly",
    "Sign in to continue to Flow",
])
def test_every_challenge_phrase_is_a_challenge(text: str) -> None:
    calls: list[list[str]] = []

    def runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        value = "https://flow.google.com/project/1" if cmd[-1] == "url" else text
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"success": True, "data": {"text": value, "url": value}}), "")

    browser = AgentBrowser("agent-browser", 9222, runner=runner)
    assert browser.detect_challenge() is not None
    with pytest.raises(StudioError) as err:
        browser.guard("phrase")
    assert err.value.failure.error_class is ErrorClass.CHALLENGE


def test_ordinary_flow_text_is_not_a_challenge() -> None:
    def runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        value = "https://flow.google.com/" if cmd[-1] == "url" else "New project. Generate a video with Omni."
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"success": True, "data": {"text": value, "url": value}}), "")

    assert AgentBrowser("agent-browser", 9222, runner=runner).detect_challenge() is None


# --------------------------------------------------------------------------- flow adapter


def test_selectors_file_ships_uncaptured() -> None:
    data = flow.load_selectors()
    status = flow.selectors_status(data)
    assert data["captured_on"] is None and status["captured"] is False and "generate_button" in status["missing"]
    assert all(v is None for v in data["selectors"].values())  # never ship guessed selectors as verified
    with pytest.raises(StudioError, match="not been captured"):
        flow.FlowAdapter(None, data).require_captured()  # type: ignore[arg-type]
    out = flow.FlowAdapter(None, data).selftest()  # type: ignore[arg-type]
    assert out["ready"] is False and out["status"] == "not_captured" and "not captured yet" in out["message"]


def test_load_selectors_rejects_garbage(tmp_path: Path) -> None:
    bad = tmp_path / "s.json"
    bad.write_text('{"nope": 1}')
    with pytest.raises(ValueError):
        flow.load_selectors(bad)


def test_assisted_fill_then_wait_for_human(env: Env) -> None:
    fa = adapter(env)
    fa.require_captured()
    fa.open_project()
    fa.set_model("veo-test")
    fa.set_aspect("16:9")
    fa.set_duration(8)
    fa.attach_ingredients([])
    fa.attach_ingredients([Path("/p/a.png"), Path("/p/b.png")])
    fa.fill_prompt("A calm lake. Avoid: text.")
    out = fa.submit()
    assert out["waiting_for_human"] is True and out["focused"] is True and env.raised
    kinds = [c["cmd"][0] for c in env.calls()]
    assert "upload" in kinds and "fill" in kinds and "eval" in kinds
    clicks = [c for c in env.calls() if c["cmd"][0] == "click"]
    assert len(clicks) == 6  # three pickers and three options; Generate was never clicked
    assert not any(c["flags"].get("--input-mode") for c in env.calls())
    assert fa.result_count() == 0


def test_auto_submit_is_human_paced_and_one_at_a_time(env: Env) -> None:
    clock = {"now": 1000.0}
    slept: list[float] = []

    def sleep(sec: float) -> None:
        slept.append(sec)
        clock["now"] += sec

    fa = adapter(env, sleep=sleep, clock=lambda: clock["now"], state_dir=env.data)
    fa.open_project()
    first = fa.submit(auto_submit=True)
    assert first["submitted"] is True and first["waited_sec"] == 0.0 and slept == []
    gen_clicks = [c for c in env.calls() if c["cmd"][0] == "click"]
    assert gen_clicks[-1]["flags"]["--input-mode"] == "human"
    clock["now"] += 5.0
    second = fa.submit(auto_submit=True)
    assert second["waited_sec"] == pytest.approx(15.0) and slept == [pytest.approx(15.0)]
    assert fa.result_count() == 2


def test_wait_for_result_polls_then_times_out(env: Env) -> None:
    clock = {"now": 0.0}
    polls: list[float] = []

    def sleep(sec: float) -> None:
        polls.append(sec)
        clock["now"] += sec
        if len(polls) == 2:
            env.set_state(cards=1)  # the human pressed Generate and a clip card appeared

    fa = adapter(env, sleep=sleep, clock=lambda: clock["now"])
    fa.open_project()
    assert fa.wait_for_result(0, timeout=60, poll=5) == 1 and polls == [5, 5]
    with pytest.raises(StudioError) as err:
        fa.wait_for_result(1, timeout=10, poll=5)
    assert err.value.failure.code == "flow_result_timeout" and err.value.failure.error_class is ErrorClass.RETRYABLE


def test_challenge_pages_stop_the_flow_and_are_never_retried(env: Env) -> None:
    for page, redirect in (("captcha", None), ("normal", "signin"), ("tooquick", None)):
        env.goto(page, redirect=redirect)
        with pytest.raises(StudioError) as err:
            adapter(env).open_project()
        assert err.value.failure.error_class is ErrorClass.CHALLENGE
    env.goto("normal")
    fa = adapter(env)
    fa.open_project()
    env.goto("tooquick")
    with pytest.raises(StudioError) as err:
        fa.submit(auto_submit=True)
    assert err.value.failure.error_class is ErrorClass.CHALLENGE
    assert not [c for c in env.calls() if c["cmd"][0] == "click"]  # blocked before any click


def test_download_original_quality_rules(env: Env, tmp_path: Path) -> None:
    fa = adapter(env)
    fa.open_project()
    got = fa.download_original(tmp_path / "out" / "a.mp4")
    assert got.is_file() and got.stat().st_size > 0
    assert fa.download_original(tmp_path / "out" / "b.mp4", "360p").is_file()
    for bad in ("4k", "1080p", "720P"):
        with pytest.raises(StudioError) as err:
            fa.download_original(tmp_path / "x.mp4", bad)
        assert err.value.failure.code == "flow_quality_blocked"
    env.goto("only4k")
    with pytest.raises(StudioError) as err2:
        fa.download_original(tmp_path / "y.mp4")
    assert err2.value.failure.code == "flow_only_upscaled" and err2.value.failure.error_class is ErrorClass.POLICY
    env.goto("nodownload")
    with pytest.raises(StudioError, match="page changed: download_720p"):
        fa.download_original(tmp_path / "z.mp4")


def test_download_with_empty_file_is_retryable(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_AB_EMPTY", "1")
    fa = adapter(env)
    fa.open_project()
    with pytest.raises(StudioError) as err:
        fa.download_original(tmp_path / "e.mp4")
    assert err.value.failure.code == "flow_download_empty"


def test_selftest_reports_changed_page_by_name(env: Env) -> None:
    fa = adapter(env)
    fa.open_project()
    ok = fa.selftest()
    assert ok["ready"] is True and "prompt_box" in ok["checked"] and "result_card" not in ok["checked"]
    env.goto("nogen")
    with pytest.raises(StudioError) as err:
        fa.selftest()
    assert err.value.failure.error_class is ErrorClass.UI_CHANGED
    assert "generate_button" in err.value.failure.message and "Flow's page changed" in err.value.failure.message
    data = json.loads(env.selectors.read_text())
    data["selectors"]["prompt_box"] = None
    with pytest.raises(StudioError, match="prompt_box"):
        flow.FlowAdapter(env.browser(), data).selftest()
    data["selectors"]["prompt_box"] = SELECTORS["selectors"]["prompt_box"]
    data["selectors"]["generate_button"] = {"by": "role", "value": "button", "name": "Vanished"}
    env.goto("normal")
    with pytest.raises(StudioError, match="Vanished|generate_button"):
        flow.FlowAdapter(env.browser(), data).resolve("generate_button")


def test_resolve_and_focus_edge_cases(env: Env) -> None:
    data = json.loads(env.selectors.read_text())
    data["selectors"]["generate_button"] = {"by": "role", "value": "button", "name": None}
    fa = flow.FlowAdapter(env.browser(), data)
    fa.open_project()
    assert fa.focus_generate() is False  # no accessible name to focus by
    assert fa._locator("nope") is None and fa.present("model_option", value="no such option") is False
    with pytest.raises(StudioError, match="not been captured"):
        fa.resolve("nope")


# --------------------------------------------------------------------------- tools


@pytest.fixture
def tool_env(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    monkeypatch.setattr(chrome, "ensure_chrome", lambda url=None, **kw: {"port": 9333, "relaunched": False, "profile": "p",
                                                                         "chrome": "c"})
    monkeypatch.setattr(chrome, "bring_to_front", lambda **kw: True)
    live = json.loads(env.selectors.read_text())
    monkeypatch.setattr(tools, "load_selectors", lambda path=None: live)
    env.project = tmp_path / "proj"
    _build_project(env.project)
    return env


def test_setup_and_selftest_tools(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    res = tools.studio_browser_setup()
    assert res["ok"] and res["port"] == 9333 and res["agent_browser_ready"] is True and "sign in to Google yourself" in res["next_step"]
    monkeypatch.setenv(ab.BINARY_ENV, str(tool_env.dir / "gone"))
    missing = tools.studio_browser_setup(url="https://flow.test/")
    assert missing["agent_browser_ready"] is False and "runtimes install" in missing["next_step"]
    monkeypatch.setenv(ab.BINARY_ENV, str(tool_env.binary))
    tool_env.set_state(url="https://flow.test/")
    assert tools.studio_browser_selftest()["ready"] is True
    monkeypatch.setattr(tools, "load_selectors", flow.load_selectors)
    assert tools.studio_browser_selftest()["status"] == "not_captured"


def test_flow_tools_refuse_until_selectors_are_captured(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "load_selectors", flow.load_selectors)
    for call in (lambda: tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06"),
                 lambda: tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")):
        with pytest.raises(StudioError, match="not been captured"):
            call()
    assert not tool_env.calls()  # the browser was never touched


def test_flow_generate_assisted_then_download_hands_file_to_intake(tool_env: Env) -> None:
    res = tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06")
    assert res["status"] == "waiting_for_human" and res["ingredients"] == 2 and res["excluded_refs"] == []
    fills = [c["cmd"] for c in tool_env.calls() if c["cmd"][0] == "fill"]
    assert "Avoid:" in fills[0][2] and "RUDRA" in fills[0][2].upper()  # identity block + the linted prompt
    uploads = [c["cmd"] for c in tool_env.calls() if c["cmd"][0] == "upload"]
    assert len(uploads[0]) == 4 and all(p.endswith(".png") for p in uploads[0][2:])
    assert not [c for c in tool_env.calls() if c["flags"].get("--input-mode")]

    tool_env.set_state(cards=1)  # the human pressed Generate; the clip finished
    done = tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    assert done["status"] == "downloaded" and done["path"].startswith("assets/flow/")
    taken = vault.load_manifest(tool_env.project)["shots"][0]["takes"][0]
    assert taken["lane"] == "F" and taken["sha256"] == done["sha256"] and (tool_env.project / done["path"]).is_file()
    dl_flags = [c["flags"] for c in tool_env.calls() if c["cmd"][0] == "download"]
    assert dl_flags[0]["--download-path"].endswith("assets/incoming")
    again = tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    assert again["status"] == "not_ingested" and again["reason"] == "already ingested"


def test_flow_generate_guards(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    project = str(tool_env.project)
    with pytest.raises(StudioError, match="No shot"):
        tools.studio_flow_generate(project_dir=project, shot_id="ghost")
    vault.update_manifest(tool_env.project, lambda m: m["shots"][0].update(prompt="A calm lake at dawn, no avoid line"))
    with pytest.raises(StudioError, match="failed the lint"):
        tools.studio_flow_generate(project_dir=project, shot_id="shot_06")
    with pytest.raises(StudioError, match="assisted mode"):
        tools.studio_flow_generate(project_dir=project, shot_id="shot_07", auto_submit=True)
    monkeypatch.setattr(lanes, "load_config", lambda *a, **k: lanes.LaneConfig(lane_f_mode="auto_submit"))
    fixed = tools.studio_flow_generate(project_dir=project, shot_id="shot_07", auto_submit=True)
    assert fixed["status"] == "submitted" and fixed["submit"]["submitted"] is True
    gen = [c for c in tool_env.calls() if c["cmd"][0] == "click" and c["flags"].get("--input-mode") == "human"]
    assert len(gen) == 1
    from antigravity_studio import faceless

    faceless.studio_faceless_init(project_dir=str(tool_env.dir / "fp"), title="F", n_beats=1)
    with pytest.raises(StudioError, match="no prompt"):
        tools._shot_prompt(tool_env.dir / "fp", "beat_01")


def test_flow_generate_reports_unapproved_refs(tool_env: Env) -> None:
    (tool_env.project / "cast" / "rudra_master.png").write_bytes(b"changed")
    res = tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06")
    assert res["ingredients"] == 1 and any(e["owner"] == "rudra" for e in res["excluded_refs"])
