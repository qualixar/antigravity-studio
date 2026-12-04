"""Lane F browser: Chrome launcher, agent-browser wrapper, Flow adapter and tools.

Nothing here starts a real Chrome: agent-browser is a small fake executable written to tmp_path that
reads fake Flow HTML pages (normal, captcha, sign-in redirect, too-quickly, 4K-only).
"""

from __future__ import annotations

import http.server
import json
import re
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
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from tests.helpers import make_rich_motion_clip
from tests.test_v02_movie import _build_project

FAKE = r'''#!__PY__
import json, os, re, shutil, sys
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
    roles = {"textarea": "textbox", "button": "button", "li": "listitem", "span": "menuitem", "input": "button"}  # noqa: E501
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
    for k, up in enumerate(state.get("uploaded", [])):
        refs["e%d" % (8000 + k)] = {"role": "option", "name": up}
    for k in range(state["cards"]):
        refs["e%d" % (9000 + k)] = {"role": "button", "name": "Reuse prompt"}
    out({"origin": url, "refs": refs, "snapshot": "\n".join('- %s "%s" [ref=%s]' % (v["role"], v["name"], r) for r, v in refs.items())})
if cmd[0] == "click" and not cmd[1].startswith("@e"):  # a CSS selector: the tagged card's Download button
    state.setdefault("clicked", []).append(cmd[1])
    if "data-agstudio-download" in cmd[1]:
        dl = os.environ["FAKE_AB_DL_DIR"]; os.makedirs(dl, exist_ok=True)
        state["downloads"] = k = state.get("downloads", 0) + 1  # clip_<k>.mp4 when a test made one: distinct bytes per clip
        src = os.path.join(D, "clip_%d.mp4" % k)
        shutil.copy(src if os.path.exists(src) else os.path.join(D, "clip.mp4"), os.path.join(dl, "flow_card_%d.mp4" % k))
    out()
if cmd[0] == "click":
    n = int(cmd[1][2:])
    if n < len(p.els) and name_of(p.els[n]) in ("Generate", "Start generation"): state["cards"] += 1
    if n < len(p.els) and name_of(p.els[n]) == "New project": state["url"] = state["url"].rstrip("/") + "/project/1"
    # Like real Chrome: a download control saves into the browser's download folder (the menu button alone does not).
    nm = name_of(p.els[n]) if n < len(p.els) else ""
    state.setdefault("clicked", []).append(nm)
    if nm and nm == os.environ.get("FAKE_AB_FAIL_NAME"): out(ok=False, error=os.environ.get("FAKE_AB_FAIL_MSG", "boom"))
    on_edit_page = "/edit/" in (state["url"] or "")  # the edit page's Download only opens the quality menu
    if nm in ("720p Original", "360p", "Download") and not (nm == "Download" and on_edit_page):
        dl = os.environ["FAKE_AB_DL_DIR"]; os.makedirs(dl, exist_ok=True)
        target = os.path.join(dl, "flow_clip_%d.mp4" % len(os.listdir(dl)))
        if os.environ.get("FAKE_AB_EMPTY"): open(target, "w").close()
        else: shutil.copy(os.path.join(D, "clip.mp4"), target)
    out()
if cmd[0] == "download":
    n = int(cmd[1][2:])
    if os.environ.get("FAKE_AB_EMPTY"): open(cmd[2], "w").close()
    else: shutil.copy(os.path.join(D, "clip.mp4"), cmd[2])
    out()
if cmd[0] == "upload":
    state.setdefault("uploaded", []).extend(os.path.basename(f) for f in cmd[2:]); out()
if cmd[0] == "screenshot":
    open(cmd[1], "wb").write(b"png"); out()
if cmd[0] == "eval" and os.path.exists(os.path.join(D, "evals.json")):  # scripted replies, one per call
    for rule in json.load(open(os.path.join(D, "evals.json"))):
        if rule["contains"] in cmd[1]:
            pos = state.setdefault("evalpos", {}).get(rule["contains"], 0)
            state["evalpos"][rule["contains"]] = pos + 1
            out({"result": rule["replies"][min(pos, len(rule["replies"]) - 1)]})
if cmd[0] == "eval" and "type=range" in cmd[1] and "agstudio-length-readback" not in cmd[1]:  # the Length slider setter; a stuck slider ignores it
    m = re.search(r"set\.call\(s,'(\d+)'\)", cmd[1])
    if m and not os.environ.get("FAKE_AB_SLIDER_STUCK"): state["slider"] = int(m.group(1))
    out({"result": True})
if cmd[0] == "eval" and "agstudio-length-readback" in cmd[1]:  # slider value (0..12 = 3..15 s) and the settings summary
    v = state.get("slider", 0)
    summary = os.environ.get("FAKE_AB_SUMMARY")
    out({"result": {"value": v, "summary": ("Video %ds 720p" % (v + 3)) if summary is None else summary}})
if cmd[0] == "eval" and "data-agstudio-download" in cmd[1]:
    out({"result": "found" if int(os.environ.get("FAKE_AB_CARDS", "1")) >= 1 else "missing:end"})
if cmd[0] == "eval": out({"result": True})
if cmd[0] == "wait" and os.environ.get("FAKE_AB_WAIT_FAIL"): out(ok=False, error="element not found after wait")
out()
'''

_CONTROLS = """<button aria-label="Settings trigger">Video</button>
<div role="radio" aria-label="videocam Video"></div><div role="radio" aria-label="chrome_extension Ingredients"></div><div role="radio" aria-label="crop_free Frames"></div>
<button aria-label="Start">s</button><button aria-label="End">e</button>
<div role="radio" aria-label="crop_16_9 16:9"></div><div role="radio" aria-label="crop_9_16 9:16"></div>
<button aria-label="Select model family">Omni 1.2 Flash</button>
<div role="menuitem" aria-label="Omni 1.2 Flash"></div><div role="menuitem" aria-label="Veo 3.1 - Lite"></div>
<div role="radio" aria-label="720p"></div><div role="radio" aria-label="x1"></div>
<div role="slider" aria-label="Length"></div>
<button aria-label="Add ingredients to the prompt box">add</button><textarea aria-label="Search assets"></textarea>
<div role="option" aria-label="Me Avatar"></div><button aria-label="Add to prompt">ok</button>"""
PAGES = {
    "normal": "<main><textarea aria-label=\"What do you want to create?\"></textarea>" + _CONTROLS + """
<input type="file" aria-label="Add ingredient"><button aria-label="Start generation">go</button><button aria-label="Download">dl</button>
<menu><span>720p Original</span><span>360p</span><span>4K Upscaled</span></menu></main>""",
    "only4k": """<main><textarea aria-label="What do you want to create?"></textarea><button aria-label="Start generation">go</button>
<button aria-label="Download">dl</button><menu><span>4K Upscaled</span></menu></main>""",
    "nodownload": """<main><textarea aria-label="What do you want to create?"></textarea><button aria-label="Start generation">go</button>
<button aria-label="Download">dl</button></main>""",
    "nogen": '<main><textarea aria-label="What do you want to create?"></textarea></main>',
    "home": '<main><p>Welcome to Flow</p><button aria-label="New project">new</button></main>',
    "rendering": "<main><textarea aria-label=\"What do you want to create?\"></textarea><p>42%</p></main>",
    "captcha": "<main><p>Please solve this CAPTCHA to continue</p></main>",
    "signin": "<main><p>Choose an account</p></main>",
    "tooquick": "<main><p>You are requesting generations too quickly. Slow down.</p></main>",
}
SHIPPED = json.loads((Path(__file__).resolve().parents[1] / "src/antigravity_studio/browser/flow_selectors.json").read_text())
UNCAPTURED = {**SHIPPED, "captured_on": None, "selectors": {k: None for k in SHIPPED["selectors"]}}
WITH_FILE_INPUT = None  # set below, after SELECTORS
SELECTORS = {**SHIPPED, "flow_url": "https://flow.test/", "flow_ui_version": "fake",
             "selectors": {**SHIPPED["selectors"],
                           "ingredient_upload_button": None,
                           "download_720p": {"by": "text", "value": "720p Original", "name": None},
                           "download_360p": {"by": "text", "value": "360p", "name": None}}}


WITH_FILE_INPUT = {**SELECTORS, "selectors": {**SELECTORS["selectors"],
                                               "ingredient_input": {"by": "label", "value": "Add ingredient", "name": None}}}


class Env(SimpleNamespace):
    def calls(self) -> list[dict[str, Any]]:
        path = self.dir / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []

    def goto(self, page: str, *, redirect: str | None = None) -> None:
        pages = json.loads((self.dir / "pages.json").read_text())
        pages["files"]["https://flow.test/"] = f"{page}.html"
        pages["files"]["https://flow.test/project/1"] = "normal.html"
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
    if sys.platform == "win32":  # the fake agent-browser is a Python script; Windows cannot exec it directly
        pytest.skip("fake agent-browser runs on POSIX only; the real helper ships as a .exe on Windows")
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
    monkeypatch.setenv("FAKE_AB_DL_DIR", str(tmp_path / "chrome-downloads"))
    monkeypatch.setattr(chrome, "download_dir", lambda: tmp_path / "chrome-downloads")
    monkeypatch.setattr(flow, "DOWNLOAD_POLL_SEC", 0.0)
    monkeypatch.setattr(flow, "DOWNLOAD_WAIT_SEC", 3.0)
    monkeypatch.setenv(ab.BINARY_ENV, str(binary))
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    return Env(dir=d, binary=binary, selectors=selectors, raised=[], data=tmp_path / "data")


def adapter(env: Env, **kw: Any) -> flow.FlowAdapter:
    return flow.FlowAdapter(env.browser(), json.loads(env.selectors.read_text()), **kw)


# --------------------------------------------------------------------------- chrome


def test_find_chrome_per_platform(tmp_path: Path) -> None:
    mac = chrome.find_chrome(platform="darwin", is_file=lambda p: p.as_posix() == chrome.MAC_CHROME)
    assert mac is not None and mac.as_posix() == chrome.MAC_CHROME
    assert chrome.find_chrome(platform="darwin", is_file=lambda p: False) is None
    env = {"ProgramFiles": "P", "LOCALAPPDATA": "L"}
    win = chrome.find_chrome(platform="win32", env=env, is_file=lambda p: p.parts[0] == "L")
    assert win is not None and win.parts[0] == "L" and win.name == "chrome.exe"
    on_path = {"chromium": "/usr/bin/chromium"}
    linux = chrome.find_chrome(platform="linux", is_file=lambda p: True, find_on_path=on_path.get)
    assert linux is not None and linux.as_posix() == "/usr/bin/chromium"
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


def test_shipped_selectors_are_captured_and_complete() -> None:
    data = flow.load_selectors()
    status = flow.selectors_status(data)
    assert data["captured_on"] == "2026-12-03" and status == {"captured": True, "missing": []}
    assert data["flow_url"] == "https://flow.google.com/" and data["in_progress_pattern"]
    assert data["selectors"]["generate_button"]["name"] == "Start generation"
    flow.FlowAdapter(None, data).require_captured()  # type: ignore[arg-type]


def test_uncaptured_selectors_refuse_and_touch_nothing() -> None:
    status = flow.selectors_status(UNCAPTURED)
    assert status["captured"] is False and "generate_button" in status["missing"]
    with pytest.raises(StudioError, match="not been captured"):
        flow.FlowAdapter(None, UNCAPTURED).require_captured()  # type: ignore[arg-type]
    out = flow.FlowAdapter(None, UNCAPTURED).selftest()  # type: ignore[arg-type]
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
    fa.configure_video(model="Omni 1.2 Flash", aspect="16:9", seconds=8)
    fa.add_library_ingredients(["Me Avatar"])
    assert fa.attach_ingredients([]) == []
    left = fa.attach_ingredients([Path("/p/a.png"), Path("/p/b.png")])
    assert left == [Path("/p/a.png"), Path("/p/b.png")]  # no file input captured: the human drops them in
    fa.fill_prompt("A calm lake. Avoid: text.")
    out = fa.submit()
    assert out["waiting_for_human"] is True and out["focused"] is True and env.raised
    kinds = [c["cmd"][0] for c in env.calls()]
    assert "upload" not in kinds and "fill" in kinds and "eval" in kinds and "find" not in kinds
    slider = [c["cmd"][1] for c in env.calls() if c["cmd"][0] == "eval" and "range" in c["cmd"][1]]
    assert slider and "'5'" in slider[0] and "Length" in slider[0]  # 8 s = slider step 5 (3..15 s)
    clicks = [c for c in env.calls() if c["cmd"][0] == "click"]
    # mode, reference mode, aspect, model picker + option, resolution, count, ingredient button + option + confirm
    assert len(clicks) == 10  # and Start generation was never clicked
    assert not any(c["flags"].get("--input-mode") for c in env.calls())
    assert fa.result_count() == 0
    with pytest.raises(StudioError, match="3 to 15 seconds"):
        fa.set_duration(20)


def test_rendering_card_is_not_a_result(env: Env) -> None:
    fa = adapter(env)
    fa.open_project()
    env.goto("rendering")
    assert fa.rendering() is True
    env.goto("normal")
    assert fa.rendering() is False


def test_wait_for_result_ignores_a_card_that_is_still_rendering(env: Env) -> None:
    clock = {"now": 0.0}

    def sleep(sec: float) -> None:
        clock["now"] += sec

    fa = adapter(env, sleep=sleep, clock=lambda: clock["now"])
    fa.open_project()
    env.goto("rendering")
    env.set_state(cards=1)
    with pytest.raises(StudioError) as err:
        fa.wait_for_result(0, timeout=20, poll=5)
    assert err.value.failure.error_class is ErrorClass.RETRYABLE
    env.goto("normal")
    assert fa.wait_for_result(0, timeout=20, poll=5) == 1


def test_direct_download_with_shipped_selectors(env: Env) -> None:
    shipped = {**SELECTORS, "selectors": {**SELECTORS["selectors"], "download_720p": None, "download_360p": None}}
    fa = flow.FlowAdapter(env.browser(), shipped)
    fa.open_project()
    dest = fa.download_original(env.dir / "out" / "clip.mp4")
    assert dest.is_file() and dest.stat().st_size > 0
    assert not [c for c in env.calls() if c["cmd"][0] == "download"]  # never agent-browser's download (fails over CDP)
    assert not list((env.dir.parent / "chrome-downloads").glob("*.mp4"))  # the file was moved, not copied
    with pytest.raises(StudioError, match="only the original"):
        fa.download_original(env.dir / "out" / "d.mp4", "360p")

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
    monkeypatch.setattr(tools, "load_selectors", lambda: UNCAPTURED)
    assert tools.studio_browser_selftest()["status"] == "not_captured"


def test_flow_tools_refuse_until_selectors_are_captured(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "load_selectors", lambda: UNCAPTURED)
    for call in (lambda: tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06"),
                 lambda: tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")):
        with pytest.raises(StudioError, match="not been captured"):
            call()
    assert not tool_env.calls()  # the browser was never touched


def test_flow_generate_assisted_then_download_hands_file_to_intake(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    res = tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06")
    assert res["status"] == "waiting_for_human" and res["ingredients"] == 0 and res["excluded_refs"] == []
    assert len(res["drop_by_hand"]) == 2 and "Drop these reference images" in res["next_step"]
    # No duration passed: the shot's own 2 s is raised to Flow's 3 s minimum, and the result says so (0.3.2b).
    assert res["settings"] == {"model": "Omni 1.2 Flash", "duration_sec": 3, "aspect": "16:9", "resolution": "720p", "count": 1,
                               "duration_source": "the shot's duration_sec (2 s), raised to Flow's 3 s minimum"}
    fills = [c["cmd"] for c in tool_env.calls() if c["cmd"][0] == "fill"]
    assert "Avoid:" in fills[0][2] and "RUDRA" in fills[0][2].upper()  # identity block + the linted prompt
    assert not [c for c in tool_env.calls() if c["cmd"][0] == "upload"]
    assert not [c for c in tool_env.calls() if c["flags"].get("--input-mode")]
    presses = [c["cmd"] for c in tool_env.calls() if c["cmd"][0] == "press"]
    assert presses == [["press", "Escape"]] * 3  # stray menus closed before configuring, popover before submit
    from antigravity_studio.production_common import shot_state

    assert shot_state(tool_env.project, "shot_06")["flow_result_baseline"] == 0

    tool_env.set_state(cards=1)  # the human pressed Generate; the clip finished
    gated: list[tuple[Any, ...]] = []

    def fake_register(root: Path, shot_id: str, rel: str, lane: str = "F", model: str = "") -> dict[str, Any]:
        gated.append((shot_id, rel, lane))
        return {"ok": True, "shot_id": shot_id, "take_id": "t1", "verdict": "PASS"}

    monkeypatch.setattr(tools.shots, "register_take", fake_register)
    done = tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    assert done["status"] == "downloaded" and done["path"].startswith("assets/flow/")
    assert gated == [("shot_06", done["path"], "F")] and done["take"] == "t1" and done["verdict"] == "PASS"
    assert (tool_env.project / done["path"]).is_file()
    again = tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    assert again["status"] == "not_ingested" and again["reason"] == "already ingested"


def test_flow_download_runs_the_take_gates_and_refuses_unknown_shots(tool_env: Env) -> None:
    """Pre-release review: Flow takes were recorded with empty gates, and shot_id could carry '../'."""
    tool_env.set_state(url="https://flow.test/", cards=1)
    with pytest.raises(StudioError, match="no approved keyframe"):  # the real gate: no keyframe, no take
        tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    for bad in ("../../outside/x", "ghost"):
        with pytest.raises(StudioError, match="No shot"):
            tools.studio_flow_download(project_dir=str(tool_env.project), shot_id=bad)
    assert not (tool_env.project.parent / "outside").exists()


def test_open_project_stays_on_an_open_flow_project(env: Env) -> None:
    fa = adapter(env)
    pages = json.loads((env.dir / "pages.json").read_text())
    pages["files"]["https://flow.google.com/project/abc"] = "normal.html"
    (env.dir / "pages.json").write_text(json.dumps(pages))
    env.set_state(url="https://flow.google.com/project/abc")
    fa.open_project()
    assert not [c for c in env.calls() if c["cmd"][0] == "open"]  # never navigates away from the user's project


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
    with pytest.raises(StudioError, match="dropped into Flow by hand"):
        tools.studio_flow_generate(project_dir=project, shot_id="shot_07", auto_submit=True)
    monkeypatch.setattr(tools, "load_selectors", lambda: WITH_FILE_INPUT)
    fixed = tools.studio_flow_generate(project_dir=project, shot_id="shot_07", auto_submit=True)
    uploads = [c["cmd"] for c in tool_env.calls() if c["cmd"][0] == "upload"]
    assert uploads and all(p.endswith(".png") for p in uploads[0][2:])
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
    assert len(res["drop_by_hand"]) == 1 and any(e["owner"] == "rudra" for e in res["excluded_refs"])


def test_attach_ingredients_via_upload_button_and_auto_submit(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    html = (tool_env.dir / "normal.html").read_text()
    html = html.replace(
        '<button aria-label="Add to prompt">ok</button>',
        '<button aria-label="Upload media">up</button>'
        '<div role="option" aria-label="rudra_master.png"></div>'  # same name, possibly another picture: never trusted
        '<button aria-label="Add to prompt">ok</button>',
    )
    (tool_env.dir / "normal.html").write_text(html)
    with_upload = {**SELECTORS, "selectors": {**SELECTORS["selectors"],
                                              "ingredient_upload_button": {"by": "role", "value": "button", "name": "Upload media"}}}
    monkeypatch.setattr(tools, "load_selectors", lambda: with_upload)
    monkeypatch.setattr(lanes, "load_config", lambda *a, **k: lanes.LaneConfig(lane_f_mode="auto_submit"))
    monkeypatch.setattr(flow.time, "sleep", lambda _s: None)
    res = tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_07", auto_submit=True)
    assert res["status"] == "submitted" and res["drop_by_hand"] == [] and res["ingredients"] == 2
    uploads = [c["cmd"] for c in tool_env.calls() if c["cmd"][0] == "upload"]
    assert len(uploads) == 1 and uploads[0][1] == 'input[data-agstudio-captured-file="1"]'
    names = [Path(f).name for f in uploads[0][2:]]
    assert len(names) == 2 and all(re.fullmatch(r"agstudio-[0-9a-f]{16}\.png", n) for n in names)
    picked = [c["cmd"] for c in tool_env.calls() if c["cmd"][0] == "click"]
    assert not any("rudra_master" in str(c) for c in picked)
    # a second run finds the same pictures already in the library and uploads nothing
    again = tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_07", auto_submit=True)
    assert again["ingredients"] == 2 and len([c for c in tool_env.calls() if c["cmd"][0] == "upload"]) == 1


def test_click_and_collect_reclicks_when_first_click_drops(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 0.0}

    def sleep(sec: float) -> None:
        clock["now"] += max(sec, 5.0)

    monkeypatch.setattr(flow, "DOWNLOAD_WAIT_SEC", 40.0)
    fa = adapter(env, sleep=sleep, clock=lambda: clock["now"])
    fa.open_project()
    clicks = {"n": 0}

    def flaky_click(name: str, **fmt: str) -> None:
        clicks["n"] += 1
        if clicks["n"] >= 2:
            dl = tmp_path / "chrome-downloads"
            dl.mkdir(parents=True, exist_ok=True)
            (dl / "flow_retry.mp4").write_bytes(b"video-bytes")

    monkeypatch.setattr(fa, "click_named", flaky_click)
    dest = tmp_path / "out" / "clip.mp4"
    fa._click_and_collect("download_button", {}, dest)
    assert clicks["n"] == 2 and dest.is_file() and dest.read_bytes() == b"video-bytes"


def test_clear_prompt_clicks_when_present(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    html = (env.dir / "normal.html").read_text() + '<button aria-label="Clear prompt">x</button>'
    (env.dir / "normal.html").write_text(html)
    fa = adapter(env, sleep=lambda _s: None)
    fa.open_project()
    fa.clear_prompt()
    clicks = [c["cmd"] for c in env.calls() if c["cmd"][0] == "click"]
    assert len(clicks) == 1


# --------------------------------------------------------------------------- 0.3.1: closed tab (found live)

_GONE = json.dumps({"success": False, "code": "tab_gone", "data": {"targetId": "X"},
                    "error": "tab_gone: bound tab is gone (target X). Run `agent-browser tab new <url>`"})


def _scripted(replies: dict[str, list[str]]):
    calls: list[list[str]] = []

    def runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        args = cmd[cmd.index("--pin-tab") + 1:]
        calls.append(args)
        key = " ".join(args[:2]) if args[0] == "tab" else args[0]
        queue = replies.get(key) or ['{"success": true, "data": {}}']
        out = queue.pop(0) if len(queue) > 1 else queue[0]
        return subprocess.CompletedProcess(cmd, 0, out, "")

    return runner, calls


def _tabs(*urls: str) -> str:
    tabs = [{"tabId": f"t{i}", "type": "page", "url": u} for i, u in enumerate(urls, start=1)]
    return json.dumps({"success": True, "data": {"tabs": tabs}})


def test_a_closed_tab_rebinds_to_the_open_flow_tab_and_retries():
    runner, calls = _scripted({"get": [_GONE, '{"success": true, "data": {"url": "https://flow.google.com/x"}}'],
                               "tab list": [_tabs("https://chatgpt.com/", "https://flow.google.com/?pli=1")]})
    assert AgentBrowser("ab", 9222, runner=runner).get_url() == "https://flow.google.com/x"
    assert calls == [["get", "url"], ["tab", "list"], ["tab", "t2"], ["get", "url"]]


def test_no_flow_tab_opens_a_new_one():
    runner, calls = _scripted({"tab list": [_tabs("https://chatgpt.com/")]})
    assert AgentBrowser("ab", 9222, runner=runner).rebind() == "new"
    assert calls[-1] == ["tab", "new", "https://flow.google.com/"]


def test_a_tab_command_that_finds_its_tab_gone_is_not_retried_forever():
    runner, calls = _scripted({"tab t9": [_GONE]})
    with pytest.raises(StudioError) as exc:
        AgentBrowser("ab", 9222, runner=runner).run(["tab", "t9"])
    assert exc.value.failure.code == "browser_tab_gone" and len(calls) == 1


def test_selftest_from_flow_home_enters_a_project_first(env: Env) -> None:
    fa = adapter(env)
    env.goto("home")
    out = fa.selftest()
    assert out["ready"] is True and out["opened_new_project"] is True
    assert fa.selftest()["opened_new_project"] is False


class _SlowFlow:
    """A Flow that draws late and drops the first New project clicks (both seen live on 3 Dec 2026)."""

    def __init__(self, *, drop_clicks: int, draw_after: float, never_open: bool = False) -> None:
        self.now = 0.0
        self.url = "https://flow.test/"
        self.clicks = 0
        self.drop_clicks, self.draw_after, self.never_open = drop_clicks, draw_after, never_open
        self.opened_at: float | None = None

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def get_url(self) -> str:
        return self.url

    def open(self, url: str) -> None:
        self.url = url

    def guard(self, _label: str = "") -> None:
        return None

    def keep_live(self) -> None:
        self.kept = True

    def click(self, _ref: str) -> None:
        self.clicks += 1
        if self.clicks > self.drop_clicks and not self.never_open:
            self.url, self.opened_at = "https://flow.test/project/1", self.now

    def find(self, _by: str, _value: str, *, name: str | None = None) -> list[dict[str, str]]:
        in_project = self.opened_at is not None and self.now - self.opened_at >= self.draw_after
        visible = {"Start generation", "What do you want to create?", "Settings trigger",
                   "Add ingredients to the prompt box"} if in_project else {"New project"}
        return [{"ref": "@e1", "role": "button", "name": str(name)}] if name in visible or _value in visible else []


def _slow_adapter(fake: _SlowFlow) -> flow.FlowAdapter:
    return flow.FlowAdapter(fake, SELECTORS, sleep=fake.sleep, clock=fake.clock)  # type: ignore[arg-type]


def test_new_project_is_clicked_again_when_flow_drops_the_click() -> None:
    fake = _SlowFlow(drop_clicks=1, draw_after=4.0)
    out = _slow_adapter(fake).selftest()
    assert out["ready"] is True and out["opened_new_project"] is True and fake.clicks == 2 and fake.kept
    assert fake.now >= flow.NEW_PROJECT_WAIT_SEC  # it waited for the first click before trying again


def test_a_project_that_never_opens_stops_after_three_clicks_and_names_the_controls() -> None:
    fake = _SlowFlow(drop_clicks=0, draw_after=0.0, never_open=True)
    with pytest.raises(StudioError) as err:
        _slow_adapter(fake).selftest()
    assert err.value.failure.error_class is ErrorClass.UI_CHANGED and fake.clicks == flow.NEW_PROJECT_TRIES


def test_flow_download_waits_for_a_clip_newer_than_the_ones_already_there(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Live check (3 Dec 2026): with a baseline of 0, an older clip in the Flow project could be taken."""
    tool_env.set_state(url="https://flow.test/", cards=2)
    tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06")
    monkeypatch.setattr(tools, "RESULT_WAIT_SEC", 0.0)
    with pytest.raises(StudioError) as err:
        tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    assert err.value.failure.code == "flow_result_timeout"
    monkeypatch.setattr(tools.shots, "register_take", lambda *a, **k: {"ok": True, "take_id": "t1", "verdict": "PASS"})
    tool_env.set_state(cards=3)
    assert tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")["status"] == "downloaded"


def test_covered_clicks_are_retried_then_reported() -> None:
    covered = json.dumps({"success": False, "error": "Element '@e1' is covered by <div#cdk-overlay-1> at its click point"})
    with pytest.raises(StudioError) as err:
        AgentBrowser("ab", 1, runner=_runner(covered)).click("@e1")
    assert err.value.failure.code == "browser_covered"

    class Stub(_SlowFlow):
        def __init__(self, fail: int) -> None:
            super().__init__(drop_clicks=0, draw_after=0.0)
            self.fail = fail

        def click(self, ref: str) -> None:
            self.clicks += 1
            if self.clicks <= self.fail:
                raise StudioError(StudioFailure(ErrorClass.RETRYABLE, "browser_covered", "in the way", "wait"))

        def find(self, _by: str, _value: str, *, name: str | None = None) -> list[dict[str, str]]:
            return [{"ref": "@e1", "role": "button", "name": str(name)}]

    ok = Stub(fail=2)
    _slow_adapter(ok).click_named("generate_button")
    assert ok.clicks == 3 and ok.now == pytest.approx(2 * flow.COVERED_WAIT_SEC)
    stuck = Stub(fail=99)
    with pytest.raises(StudioError):
        _slow_adapter(stuck).click_named("generate_button")
    assert stuck.clicks == flow.COVERED_TRIES


def test_flow_download_takes_the_card_that_shows_this_shots_prompt(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Live (3 Dec 2026): the first Download button was another shot's clip or an uploaded cast photo."""
    tool_env.set_state(url="https://flow.test/", cards=1)
    monkeypatch.setattr(tools.shots, "register_take", lambda *a, **k: {"ok": True, "take_id": "t1", "verdict": "PASS"})
    done = tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    assert done["status"] == "downloaded"
    evals = [c["cmd"][1] for c in tool_env.calls() if c["cmd"][0] == "eval" and "data-agstudio-download" in c["cmd"][1]]
    prompt, _shot = tools._shot_prompt(tool_env.project, "shot_06")
    assert len(evals) == 1 and json.dumps(re.sub(r"\s+", "", prompt)) in evals[0]
    clicks = [c["cmd"][1] for c in tool_env.calls() if c["cmd"][0] == "click"]
    assert '[data-agstudio-download="1"]' in clicks


def test_flow_download_says_so_when_the_shots_clip_is_not_on_the_page(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    tool_env.set_state(url="https://flow.test/", cards=1)
    monkeypatch.setenv("FAKE_AB_CARDS", "0")
    with pytest.raises(StudioError) as err:
        tools.studio_flow_download(project_dir=str(tool_env.project), shot_id="shot_06")
    assert err.value.failure.code == "flow_clip_not_found" and err.value.failure.error_class is ErrorClass.RETRYABLE


def test_direct_download_with_a_prompt_clicks_that_cards_button(env: Env) -> None:
    shipped = {**SELECTORS, "selectors": {**SELECTORS["selectors"], "download_720p": None, "download_360p": None}}
    fa = flow.FlowAdapter(env.browser(), shipped)
    fa.open_project()
    dest = fa.download_original(env.dir / "out" / "card.mp4", prompt="A cinematic shot\nof chai.")
    assert dest.is_file()
    clicks = [c["cmd"][1] for c in env.calls() if c["cmd"][0] == "click"]
    assert clicks[-1] == '[data-agstudio-download="1"]'
    marks = [c["cmd"][1] for c in env.calls() if c["cmd"][0] == "eval" and "data-agstudio-download" in c["cmd"][1]]
    assert len(marks) == 1 and '"Acinematicshotofchai."' in marks[0]


def test_keep_live_on_a_closed_tab_rebinds_instead_of_failing_the_run():
    """Claude's live retest (4 Dec 2026): ``tab keep live`` is the first call of every run; when the bound tab had
    been closed it failed the whole run with browser_tab_gone instead of binding to the open Flow tab."""
    runner, calls = _scripted({"tab keep": [_GONE, '{"success": true, "data": {}}'],
                               "tab list": [_tabs("https://www.youtube.com/", "https://flow.google.com/project/1")]})
    AgentBrowser("ab", 9222, runner=runner).keep_live()
    assert calls == [["tab", "keep", "live"], ["tab", "list"], ["tab", "t2"], ["tab", "keep", "live"]]


_BUSY = json.dumps({"success": False, "error": "Failed to read: Resource temporarily unavailable (os error 35) (the "
                    "command reached the daemon but no response came back; it may or may not have run, so it was not retried)"})


def test_a_busy_helper_is_waited_for_on_commands_that_are_safe_to_repeat():
    runner, calls = _scripted({"tab keep": [_BUSY, _BUSY, '{"success": true, "data": {}}']})
    naps: list[float] = []
    AgentBrowser("ab", 9222, runner=runner, sleep=naps.append).keep_live()
    assert len(calls) == 3 and naps == [3.0, 6.0]


def test_a_busy_helper_never_repeats_a_click():
    runner, calls = _scripted({"click": [_BUSY]})
    with pytest.raises(StudioError) as exc:
        AgentBrowser("ab", 9222, runner=runner, sleep=lambda _s: None).click("@e1")
    assert exc.value.failure.code == "browser_busy" and len(calls) == 1
