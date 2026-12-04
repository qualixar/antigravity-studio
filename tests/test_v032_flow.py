# ruff: noqa: F811  (fixtures imported from test_v03_browser are used by name)
"""0.3.2 Flow: sanitized error detail and one retry, frames mode, silent background runs, the wave runner and
a card lookup that scrolls Flow's virtual list and fails fast on a failed generation.

Reuses the fake agent-browser and fake Flow pages from test_v03_browser. That fake cannot run JavaScript, so
the page script is also run against a small DOM stub in Node when Node is installed.
"""

from __future__ import annotations

import itertools
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import lanes, tool_registry, vault
from antigravity_studio.browser import flow, flow_cards, tools
from antigravity_studio.cli import build_parser
from antigravity_studio.errors import (
    ErrorClass,
    StudioError,
    StudioFailure,
    failure_payload,
    sanitize_detail,
)
from antigravity_studio.hashing import sha256_file
from antigravity_studio.production_common import shot_state, update_shot_state
from tests.helpers import make_rich_motion_clip
from tests.production_helpers import save_png
from tests.test_v03_browser import SELECTORS, Env, adapter, env, tool_env  # noqa: F401 - fixtures

# --------------------------------------------------------------------------- helpers


def clicked(e: Env) -> list[str]:
    path = e.dir / "state.json"
    return json.loads(path.read_text()).get("clicked", []) if path.is_file() else []


def uploaded(e: Env) -> list[str]:
    path = e.dir / "state.json"
    return json.loads(path.read_text()).get("uploaded", []) if path.is_file() else []


def scripted(e: Env, contains: str, *replies: Any) -> None:
    (e.dir / "evals.json").write_text(json.dumps([{"contains": contains, "replies": list(replies)}]))


def marks(e: Env) -> list[str]:
    return [c["cmd"][1] for c in e.calls() if c["cmd"][0] == "eval" and "data-agstudio-download" in c["cmd"][1]]


def approve(project: Path, shot_id: str, *, end: bool = False, shade: int = 40) -> None:
    kdir = project / "keyframes"
    save_png(kdir / f"{shot_id}_start.png", (shade, 90, 160))
    vault.record_keyframe(project, shot_id, "start", f"keyframes/{shot_id}_start.png", "approved")
    if end:
        save_png(kdir / f"{shot_id}_end.png", (shade, 160, 90))
        vault.record_keyframe(project, shot_id, "end", f"keyframes/{shot_id}_end.png", "approved")


def staged_name(path: Path) -> str:
    return f"agstudio-{sha256_file(path)[:16]}.png"


def fake_take(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    made: list[str] = []

    def register(root: Path, shot_id: str, rel: str, lane: str = "F", model: str = "") -> dict[str, Any]:
        made.append(shot_id)
        return {"ok": True, "take_id": f"t_{shot_id}", "verdict": "PASS"}

    monkeypatch.setattr(tools.shots, "register_take", register)
    return made


@pytest.fixture
def upload_env(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    """The live-style upload picker (Upload media + library options), quiet sleeps, recorded raises."""
    html = (tool_env.dir / "normal.html").read_text().replace(
        '<button aria-label="Add to prompt">ok</button>',
        '<button aria-label="Upload media">up</button><button aria-label="Add to prompt">ok</button>')
    (tool_env.dir / "normal.html").write_text(html)
    with_upload = {**SELECTORS, "selectors": {**SELECTORS["selectors"], "download_720p": None, "download_360p": None,
                                              "ingredient_upload_button": {"by": "role", "value": "button",
                                                                           "name": "Upload media"}}}  # live Flow: direct Download
    monkeypatch.setattr(tools, "load_selectors", lambda: with_upload)
    tool_env.slept = []
    tool_env.raised = []
    tool_env.clock = {"t": 1000.0}  # a clock that only moves when the studio sleeps: spacing is then exact

    def nap(seconds: float) -> None:
        tool_env.slept.append(seconds)
        tool_env.clock["t"] += seconds

    monkeypatch.setattr(tools, "_nap", nap)
    monkeypatch.setattr(tools, "_now", lambda: tool_env.clock["t"])
    monkeypatch.setattr(tools, "RETRY_PAUSE_SEC", 0.0)
    monkeypatch.setattr(tools, "RESULT_WAIT_SEC", 0.05)
    monkeypatch.setattr(flow_cards, "CARD_SCROLL_SETTLE_SEC", 0.0)
    monkeypatch.setattr(chrome_module(), "bring_to_front", lambda **kw: tool_env.raised.append(1) or True)
    return tool_env


def chrome_module() -> Any:
    from antigravity_studio.browser import chrome

    return chrome


def auto_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lanes, "load_config", lambda *a, **k: lanes.LaneConfig(lane_f_mode="auto_submit"))


# --------------------------------------------------------------------------- 1: error detail and one retry


def test_sanitize_detail_strips_home_paths_tokens_and_cuts() -> None:
    home = str(Path.home())
    raw = (f"click: failed at {home}/proj/x.png and /Users/someone/secret/a.png; cookie=SID=abc123def456; "
           "Authorization: Bearer abcDEF123456789xyz; token=ghp_ABC123 " + "filler " * 200)
    out = sanitize_detail(raw)
    assert home not in out and "/Users/someone" not in out and "~/proj/x.png" in out and "~/secret/a.png" in out
    for secret in ("abc123def456", "abcDEF123456789xyz", "ghp_ABC123"):
        assert secret not in out
    assert len(out) <= 300 and sanitize_detail("") == ""
    assert sanitize_detail(r"open C:\Users\someone\Documents\f.png") == r"open ~\Documents\f.png"


def test_browser_failures_carry_a_sanitized_detail_and_others_do_not() -> None:
    failure = StudioFailure(ErrorClass.INTERNAL, "browser_error", "The browser helper reported an error.", "Report it.",
                            {"kind": "report_bug"}, detail=f"click: boom in {Path.home()}/x token=abc123secretvalue")
    payload = failure_payload(failure)
    assert payload["detail"].startswith("click: boom in ~/x") and "abc123secretvalue" not in payload["detail"]
    other = StudioFailure(ErrorClass.INTERNAL, "boom", "m", "a", detail="stack trace")
    assert "detail" not in failure_payload(other)
    assert "detail" not in failure_payload(StudioFailure(ErrorClass.INTERNAL, "browser_error", "m", "a"))


def test_a_browser_error_reaches_the_agent_with_its_detail_through_call_tool() -> None:
    def boom() -> dict[str, Any]:
        raise StudioError(StudioFailure(ErrorClass.INTERNAL, "browser_error", "The browser helper reported an error.",
                                        "Report this.", {"kind": "report_bug"}, detail="fill: no editable element"))

    spec = tool_registry.ToolSpec("studio_boom", ("boom",), boom, "boom")
    out = tool_registry.call_tool(spec, {})
    assert out["ok"] is False and out["code"] == "browser_error" and out["detail"] == "fill: no editable element"


def _flaky_fill(monkeypatch: pytest.MonkeyPatch, *, fail_times: int, error: StudioError) -> dict[str, int]:
    real = flow.FlowAdapter.fill_prompt
    count = {"n": 0}

    def fill(self: flow.FlowAdapter, text: str) -> None:
        count["n"] += 1
        if count["n"] <= fail_times:
            raise error
        real(self, text)

    monkeypatch.setattr(flow.FlowAdapter, "fill_prompt", fill)
    return count


def test_flow_generate_retries_a_browser_error_once_and_reports_attempts(upload_env: Env,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    error = StudioError(StudioFailure(ErrorClass.INTERNAL, "browser_error", "x", "y", detail="fill: boom"))
    count = _flaky_fill(monkeypatch, fail_times=1, error=error)
    res = tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_06")
    assert res["attempts"] == 2 and count["n"] == 2 and res["status"] == "waiting_for_human"
    clean = tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_06")
    assert clean["attempts"] == 1


def test_flow_generate_retries_retryable_errors_but_gives_up_after_one_retry(upload_env: Env,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    error = StudioError(StudioFailure(ErrorClass.RETRYABLE, "browser_timeout", "slow", "wait", detail="eval timed out"))
    count = _flaky_fill(monkeypatch, fail_times=9, error=error)
    with pytest.raises(StudioError) as err:
        tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_06")
    assert err.value.failure.code == "browser_timeout" and count["n"] == 2


def test_flow_generate_never_retries_a_challenge_or_a_bad_input(upload_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    challenge = StudioError(StudioFailure(ErrorClass.CHALLENGE, "google_challenge", "check", "do it"))
    count = _flaky_fill(monkeypatch, fail_times=9, error=challenge)
    with pytest.raises(StudioError):
        tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_06")
    assert count["n"] == 1


def test_flow_generate_never_retries_after_the_submit_click(upload_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    submits = {"n": 0}

    def submit(self: flow.FlowAdapter, *, auto_submit: bool = False) -> dict[str, Any]:
        submits["n"] += 1
        raise StudioError(StudioFailure(ErrorClass.INTERNAL, "browser_error", "x", "y", detail="after click"))

    monkeypatch.setattr(flow.FlowAdapter, "submit", submit)
    with pytest.raises(StudioError):
        tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_06")
    assert submits["n"] == 1  # a retry could press Generate twice and spend credits twice


# --------------------------------------------------------------------------- 2: frames mode


def test_cli_exposes_the_new_options() -> None:
    parser = build_parser()
    args = parser.parse_args(["flow", "generate", "--project-dir", "p", "--shot-id", "s"])
    assert args.reference_mode == "auto" and args.background is True
    args = parser.parse_args(["flow", "generate", "--project-dir", "p", "--shot-id", "s", "--reference-mode", "frames",
                              "--no-background"])
    assert args.reference_mode == "frames" and args.background is False
    wave = parser.parse_args(["flow", "wave", "--project-dir", "p", "--shot-ids", "a", "b"])
    assert wave.wave_size == 3 and wave.spacing_sec == 22.0 and wave.shot_ids == ["a", "b"]


def test_configure_video_picks_the_requested_reference_mode(env: Env) -> None:
    fa = adapter(env, sleep=lambda _s: None)
    fa.open_project()
    fa.configure_video(model="Omni 1.2 Flash", aspect="16:9", seconds=8, reference_mode="Frames")
    names = clicked(env)
    assert "crop_free Frames" in names and "chrome_extension Ingredients" not in names


def test_auto_picks_frames_when_the_start_keyframe_is_approved(upload_env: Env) -> None:
    project = upload_env.project
    approve(project, "shot_06", end=True)
    res = tools.studio_flow_generate(project_dir=str(project), shot_id="shot_06")
    assert res["reference_mode"] == "frames" and "approved start keyframe" in res["reference_reason"]
    assert res["frames"] == {"start": "keyframes/shot_06_start.png", "end": "keyframes/shot_06_end.png"}
    assert res["ingredients"] == 0 and res["drop_by_hand"] == []
    names = clicked(upload_env)
    assert "crop_free Frames" in names and "chrome_extension Ingredients" not in names
    assert names.index("Start") < names.index("End")
    assert sorted(uploaded(upload_env)) == sorted([staged_name(project / "keyframes" / "shot_06_start.png"),
                                                   staged_name(project / "keyframes" / "shot_06_end.png")])
    assert not any("rudra" in n or "kavya" in n for n in uploaded(upload_env))  # no vault refs in frames mode


def test_frames_without_an_approved_end_frame_fills_only_the_start_slot(upload_env: Env) -> None:
    approve(upload_env.project, "shot_06")
    res = tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_06")
    assert res["frames"] == {"start": "keyframes/shot_06_start.png", "end": None}
    assert "End" not in clicked(upload_env) and len(uploaded(upload_env)) == 1


def test_auto_falls_back_to_ingredients_without_an_approved_keyframe(upload_env: Env) -> None:
    res = tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_07")
    assert res["reference_mode"] == "ingredients" and "no approved start keyframe" in res["reference_reason"]
    assert res["frames"] is None and res["ingredients"] == 2
    assert "chrome_extension Ingredients" in clicked(upload_env) and "Start" not in clicked(upload_env)


def test_explicit_modes_and_their_refusals(upload_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    project = str(upload_env.project)
    approve(upload_env.project, "shot_06")
    forced = tools.studio_flow_generate(project_dir=project, shot_id="shot_06", reference_mode="ingredients")
    assert forced["reference_mode"] == "ingredients" and "asked for ingredients" in forced["reference_reason"]
    with pytest.raises(StudioError) as err:
        tools.studio_flow_generate(project_dir=project, shot_id="shot_07", reference_mode="frames")
    assert err.value.failure.code == "frames_need_keyframe" and err.value.failure.error_class is ErrorClass.FIX_INPUT
    with pytest.raises(StudioError) as err2:
        tools.studio_flow_generate(project_dir=project, shot_id="shot_06", reference_mode="stills")
    assert err2.value.failure.code == "bad_reference_mode"
    bare = {**SELECTORS, "selectors": {**SELECTORS["selectors"], "frame_start_slot": None, "frame_end_slot": None}}
    monkeypatch.setattr(tools, "load_selectors", lambda: bare)
    auto = tools.studio_flow_generate(project_dir=project, shot_id="shot_06")
    assert auto["reference_mode"] == "ingredients" and "not captured" in auto["reference_reason"]
    with pytest.raises(StudioError) as err3:
        tools.studio_flow_generate(project_dir=project, shot_id="shot_06", reference_mode="frames")
    assert err3.value.failure.code == "flow_frames_unavailable"


def test_frames_need_the_upload_picker_in_auto_submit(tool_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    approve(tool_env.project, "shot_06")
    auto_mode(monkeypatch)
    with pytest.raises(StudioError) as err:  # the shipped test selectors have no Upload media button
        tools.studio_flow_generate(project_dir=str(tool_env.project), shot_id="shot_06", auto_submit=True)
    assert err.value.failure.code == "ingredients_need_human"


def test_shipped_selectors_name_the_frames_controls() -> None:
    chosen = flow.load_selectors()["selectors"]
    assert chosen["frame_start_slot"]["name"] == "Start" and chosen["frame_end_slot"]["name"] == "End"
    assert chosen["reference_mode_option"]["name"] == "{value}" and chosen["retry_button"]["name"] == "Retry"
    assert chosen["result_viewport"]["value"] == "cdk-virtual-scroll-viewport"
    assert flow.selectors_status(flow.load_selectors()) == {"captured": True, "missing": []}


# --------------------------------------------------------------------------- 3: silent background mode


def test_assisted_runs_raise_the_window_once_to_hand_over(upload_env: Env) -> None:
    res = tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_07")
    assert res["background"] is False and upload_env.raised == [1]


def test_auto_submit_runs_never_raise_the_window_or_take_screenshots(upload_env: Env,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    auto_mode(monkeypatch)
    res = tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_07", auto_submit=True)
    assert res["status"] == "submitted" and res["background"] is True and upload_env.raised == []
    kinds = [c["cmd"][:3] for c in upload_env.calls()]
    assert ["tab", "keep", "live"] in kinds and not [k for k in kinds if k[0] == "screenshot"]


def test_auto_submit_can_ask_for_the_window_with_no_background(upload_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    auto_mode(monkeypatch)
    res = tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_07", auto_submit=True,
                                     background=False)
    assert res["background"] is False and upload_env.raised == [1]


def test_a_google_check_still_brings_the_window_forward(upload_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """A person has to act on a challenge, so it is the one case a background run raises the window."""
    auto_mode(monkeypatch)
    upload_env.goto("normal")
    upload_env.set_state(url="https://flow.test/")
    (upload_env.dir / "normal.html").write_text("<main><p>Please solve this CAPTCHA to continue</p></main>")
    with pytest.raises(StudioError) as err:
        tools.studio_flow_generate(project_dir=str(upload_env.project), shot_id="shot_07", auto_submit=True)
    assert err.value.failure.error_class is ErrorClass.CHALLENGE and upload_env.raised


# --------------------------------------------------------------------------- 5: card lookup


def _download(env_: Env, tmp_path: Path, prompt: str = "A cinematic shot of chai.") -> Path:
    shipped = {**SELECTORS, "selectors": {**SELECTORS["selectors"], "download_720p": None, "download_360p": None}}
    fa = flow.FlowAdapter(env_.browser(), shipped, sleep=lambda _s: None)
    fa.open_project()
    return fa.download_original(tmp_path / "out" / "clip.mp4", prompt=prompt)


def test_the_card_lookup_scrolls_the_list_until_the_card_is_found(env: Env, tmp_path: Path) -> None:
    scripted(env, "data-agstudio-download", "missing:more", "missing:more", "missing:more", "missing:more", "found")
    assert _download(env, tmp_path).is_file()
    sent = marks(env)
    modes = [m for s in sent for m in ("none", "top", "down") if f'mode="{m}"' in s]
    assert modes == ["none", "top", "down", "down", "down"]
    assert all("cdk-virtual-scroll-viewport" in s and 'dl="Download"' in s and 'rt="Retry"' in s for s in sent)


def test_the_card_lookup_is_bounded(env: Env, tmp_path: Path) -> None:
    scripted(env, "data-agstudio-download", "missing:more")
    with pytest.raises(StudioError) as err:
        _download(env, tmp_path)
    assert err.value.failure.code == "flow_clip_not_found" and len(marks(env)) == flow_cards.MAX_CARD_STEPS == 12


def test_the_card_lookup_stops_at_the_end_of_the_list(env: Env, tmp_path: Path) -> None:
    scripted(env, "data-agstudio-download", "missing:more", "missing:more", "missing:end")
    with pytest.raises(StudioError) as err:
        _download(env, tmp_path)
    assert err.value.failure.code == "flow_clip_not_found" and len(marks(env)) == 3


def test_a_failed_card_fails_fast_without_waiting_or_clicking(env: Env, tmp_path: Path) -> None:
    scripted(env, "data-agstudio-download", "failed")
    with pytest.raises(StudioError) as err:
        _download(env, tmp_path)
    failure = err.value.failure
    assert failure.code == "flow_generation_failed" and failure.error_class is ErrorClass.FIX_INPUT
    assert "Retry" in failure.message and "prompt" in failure.action
    assert len(marks(env)) == 1 and not [c for c in clicked(env) if "data-agstudio" in c]


# The page script itself, run against a stub DOM: a virtual list of 30 cards, 5 on screen at a time.
_HARNESS = r"""
const [builder] = [JSON.parse(process.argv[2])];
const mk = (tag, attrs={}, text='') => ({tag, attrs:{...attrs}, own:text, children:[], parentElement:null,
  get textContent(){ return this.own + this.children.map(c=>c.textContent).join(''); },
  getAttribute(k){ return k in this.attrs ? this.attrs[k] : null; },
  setAttribute(k,v){ this.attrs[k]=String(v); }, removeAttribute(k){ delete this.attrs[k]; },
  scrollIntoView(){ this.shown = true; },
  querySelectorAll(sel){ return find(this, sel); } });
const add = (p, c) => { c.parentElement = p; p.children.push(c); return c; };
function walk(n, out){ for (const c of n.children){ out.push(c); walk(c, out);} return out; }
function find(root, sel){
  const all = walk(root, []);
  if (sel === 'button') return all.filter(n => n.tag === 'button');
  const m = /^\[(.+)\]$/.exec(sel);
  if (m) return all.filter(n => m[1] in n.attrs);
  throw new Error('stub does not support ' + sel);
}
const ITEM = 100, HEIGHT = 500, TOTAL = builder.cards.length * ITEM;
const vp = {scrollTop: 0, clientHeight: HEIGHT, scrollHeight: TOTAL, tag: 'cdk-virtual-scroll-viewport'};
let page = null;
function render(){
  page = mk('body'); const list = add(page, mk('div'));
  const first = Math.floor(vp.scrollTop / ITEM);
  for (let i = first; i < Math.min(first + 6, builder.cards.length); i++){
    const spec = builder.cards[i]; const card = add(list, mk('div', {}, spec.text));
    for (const b of spec.buttons) add(card, mk('button', b.attrs, b.text || ''));
  }
}
let y = 0;
global.window = {innerHeight: 800, get scrollY(){ return y; }, scrollBy(){ }, scrollTo(){ y = 0; }};
const docs = {querySelectorAll: s => find(page, s), querySelector: s => (s === builder.vsel ? vp : null)};
global.document = docs;
const maxTop = TOTAL - HEIGHT;
Object.defineProperty(vp, 'scrollTop', {get(){ return this._t || 0; }, set(v){ this._t = Math.max(0, Math.min(maxTop, v)); }});
const results = [];
for (const script of builder.scripts){
  render();
  const out = eval(script);
  results.push(out);
  if (!String(out).startsWith('missing')) {
    const tagged = find(page, '[' + builder.attr + ']');
    results.push(tagged.length ? tagged[0].parentElement.own : null);
    break;
  }
}
console.log(JSON.stringify(results));
"""


def _run_script(cards: list[dict[str, Any]], want: str, tmp_path: Path) -> list[Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed; the page script is covered by the fake browser tests only")
    kwargs = {"download": "Download", "retry": "Retry", "viewport": "cdk-virtual-scroll-viewport"}
    modes = ["none", "top", *["down"] * 10]
    payload = {"cards": cards, "vsel": kwargs["viewport"], "attr": flow_cards.CARD_DOWNLOAD_ATTR,
               "scripts": [flow_cards.card_script(want, mode, **kwargs) for mode in modes]}
    harness = tmp_path / "harness.js"
    harness.write_text(_HARNESS)
    done = subprocess.run([node, str(harness), json.dumps(payload)], capture_output=True, text=True, check=False,
                          timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _cards(done: set[int] = frozenset(), failed: set[int] = frozenset(), busy: set[int] = frozenset()) -> list[dict[str, Any]]:
    cards = []
    for i in range(30):
        text = f"prompt number {i:04d} avoid text"
        if i in failed:
            buttons = [{"attrs": {"aria-label": "Retry"}}]
        elif i in busy:
            text += " 42%"
            buttons = [{"attrs": {"aria-label": "Download"}}]
        else:
            buttons = [{"attrs": {"aria-label": "Download"}}, {"attrs": {"aria-label": "Reuse prompt"}}]
        cards.append({"text": text, "buttons": buttons})
    return cards


def test_the_page_script_finds_a_card_far_down_a_virtual_list(tmp_path: Path) -> None:
    out = _run_script(_cards(), "promptnumber0021avoidtext", tmp_path)
    assert out[-2] == "found" and out[-1] == "prompt number 0021 avoid text" and len(out) - 1 <= flow_cards.MAX_CARD_STEPS


def test_the_page_script_reports_a_failed_card_and_prefers_a_good_one(tmp_path: Path) -> None:
    out = _run_script(_cards(failed={3}), "promptnumber0003avoidtext", tmp_path)
    assert out == ["failed", None]  # reported at once, and no Download button was tagged
    cards = _cards(failed={3})  # the same prompt made twice: a failed card and, next to it, a good one
    cards[4] = {"text": cards[3]["text"], "buttons": [{"attrs": {"aria-label": "Download"}}]}
    both = _run_script(cards, "promptnumber0003avoidtext", tmp_path)
    assert both[-2] == "found"


def test_the_page_script_skips_a_card_still_rendering_and_ends_when_nothing_matches(tmp_path: Path) -> None:
    out = _run_script(_cards(busy={5}), "promptnumber0005avoidtext", tmp_path)
    assert out[-1] == "missing:end" and not any(r == "found" for r in out)
    absent = _run_script(_cards(), "nosuchprompt", tmp_path)
    assert absent[-1] == "missing:end" and len(absent) <= flow_cards.MAX_CARD_STEPS


def test_the_page_script_matches_download_by_exact_label_only(tmp_path: Path) -> None:
    cards = _cards()
    cards[2] = {"text": cards[2]["text"], "buttons": [{"attrs": {"aria-label": "Download all"}}]}
    out = _run_script(cards, "promptnumber0002avoidtext", tmp_path)
    assert "found" not in out and out[-1] == "missing:end"


# --------------------------------------------------------------------------- 4: the wave runner


@pytest.fixture
def wave_env(upload_env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    """Four approved shots (shot_06..shot_09), Lane F in auto_submit, take registration faked."""
    root = upload_env.project

    def add_shots(manifest: dict[str, Any]) -> None:
        import copy

        for n in (8, 9):
            clone = copy.deepcopy(manifest["shots"][1])
            clone.update(id=f"shot_{n:02d}", order=n - 5, output_path=f"shots/shot_{n:02d}.mp4",
                         dialogue_lines=[], sfx_cues=[])
            manifest["shots"].append(clone)

    vault.update_manifest(root, add_shots)
    for k in range(1, 6):  # Flow gives a different clip each time; the same bytes twice would be refused as a duplicate
        make_rich_motion_clip(upload_env.dir / f"clip_{k}.mp4", duration=1.2, freq=300 + 90 * k)
    for n, shot in enumerate(("shot_06", "shot_07", "shot_08", "shot_09")):
        approve(root, shot, shade=30 + 40 * n)
    auto_mode(monkeypatch)
    upload_env.takes = fake_take(monkeypatch)
    return upload_env


def _rows(res: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["shot_id"]: row for row in res["shots"]}


def _generates(e: Env) -> int:
    return len([c for c in e.calls() if c["cmd"][0] == "click" and c["flags"].get("--input-mode") == "human"])


def test_wave_refuses_in_assisted_mode_and_touches_nothing(tool_env: Env) -> None:
    res = tools.studio_flow_wave(project_dir=str(tool_env.project))
    assert res["ok"] is False and res["code"] == "wave_needs_auto_submit" and res["error_class"] == "FIX_INPUT"
    assert "lanes configure --lane-f-mode auto_submit" in res["action"] and not tool_env.calls()


def test_wave_runs_every_approved_shot_without_a_take_in_waves(wave_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    vault.update_manifest(wave_env.project, lambda m: m["shots"][0].update(
        takes=[{"id": "t0", "chosen": True, "path": "assets/flow/x.mp4"}]))  # shot_06 already has its take
    submitted: list[float] = []
    real_submit = flow.FlowAdapter.submit

    def timed(self: flow.FlowAdapter, *, auto_submit: bool = False) -> dict[str, Any]:
        out = real_submit(self, auto_submit=auto_submit)
        submitted.append(wave_env.clock["t"])
        return out

    monkeypatch.setattr(flow.FlowAdapter, "submit", timed)
    res = tools.studio_flow_wave(project_dir=str(wave_env.project), wave_size=2)
    rows = _rows(res)
    assert res["ok"] is True and res["waves"] == 2 and list(rows) == ["shot_07", "shot_08", "shot_09"]
    assert {r["status"] for r in rows.values()} == {"downloaded"} and res["summary"] == {"downloaded": 3}
    assert rows["shot_07"]["take"] == "t_shot_07" and rows["shot_07"]["verdict"] == "PASS"
    assert rows["shot_07"]["reference_mode"] == "frames" and wave_env.takes == ["shot_07", "shot_08", "shot_09"]
    assert _generates(wave_env) == 3 and wave_env.raised == []
    assert not [c for c in wave_env.calls() if c["cmd"][0] == "screenshot"]
    assert shot_state(wave_env.project, "shot_08")["flow_wave"] == "downloaded"
    assert len(submitted) == 3 and all(b - a >= 22.0 - 1e-6 for a, b in itertools.pairwise(submitted))  # 22 s apart


def test_a_rerun_skips_shots_already_downloaded(wave_env: Env) -> None:
    root = str(wave_env.project)
    first = tools.studio_flow_wave(project_dir=root, shot_ids=["shot_07", "shot_08"], wave_size=3)
    assert first["summary"] == {"downloaded": 2}
    again = tools.studio_flow_wave(project_dir=root, shot_ids=["shot_07", "shot_08", "shot_09"], wave_size=3)
    rows = _rows(again)
    assert rows["shot_07"]["status"] == "skipped" and "already downloaded" in rows["shot_07"]["reason"]
    assert rows["shot_09"]["status"] == "downloaded" and _generates(wave_env) == 3  # only shot_09 was submitted again


def test_a_failed_generation_is_listed_and_the_run_carries_on(wave_env: Env) -> None:
    scripted(wave_env, "data-agstudio-download", "found", "failed", "found")
    res = tools.studio_flow_wave(project_dir=str(wave_env.project), shot_ids=["shot_07", "shot_08", "shot_09"],
                                 wave_size=3)
    rows = _rows(res)
    assert [rows[s]["status"] for s in ("shot_07", "shot_08", "shot_09")] == ["downloaded", "failed", "downloaded"]
    assert rows["shot_08"]["code"] == "flow_generation_failed" and "Retry" in rows["shot_08"]["reason"]
    assert res["summary"] == {"downloaded": 2, "failed": 1} and res["ok"] is True
    state = shot_state(wave_env.project, "shot_08")
    assert state["flow_wave"] == "failed" and state["flow_wave_reason"]


def test_a_clip_not_ready_stays_pending_and_is_collected_on_the_next_run_without_submitting_again(
        wave_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    root = str(wave_env.project)
    monkeypatch.setenv("FAKE_AB_CARDS", "0")
    first = tools.studio_flow_wave(project_dir=root, shot_ids=["shot_07"])
    assert _rows(first)["shot_07"]["status"] == "pending" and shot_state(wave_env.project, "shot_07")["flow_wave"] == "submitted"
    monkeypatch.setenv("FAKE_AB_CARDS", "1")
    second = tools.studio_flow_wave(project_dir=root, shot_ids=["shot_07"])
    assert _rows(second)["shot_07"]["status"] == "downloaded" and _generates(wave_env) == 1


def test_a_shot_that_cannot_start_is_listed_and_the_others_still_run(wave_env: Env) -> None:
    vault.update_manifest(wave_env.project, lambda m: m["shots"][2].update(prompt="No avoid line at all"))
    res = tools.studio_flow_wave(project_dir=str(wave_env.project), shot_ids=["shot_07", "shot_08", "shot_09"])
    rows = _rows(res)
    assert rows["shot_08"]["status"] == "failed" and rows["shot_08"]["code"] == "prompt_lint_failed"
    assert rows["shot_07"]["status"] == rows["shot_09"]["status"] == "downloaded", res["shots"]
    assert _generates(wave_env) == 2


def test_a_google_check_stops_the_whole_run_and_keeps_submitted_shots_pending(wave_env: Env,
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    real = flow.FlowAdapter.submit
    calls = {"n": 0}

    def submit(self: flow.FlowAdapter, *, auto_submit: bool = False) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 2:
            raise StudioError(StudioFailure(ErrorClass.CHALLENGE, "google_challenge", "Google wants to confirm it is you.",
                                            "Finish the check in the Chrome window."))
        return real(self, auto_submit=auto_submit)

    monkeypatch.setattr(flow.FlowAdapter, "submit", submit)
    res = tools.studio_flow_wave(project_dir=str(wave_env.project), shot_ids=["shot_07", "shot_08", "shot_09"], wave_size=2)
    assert res["ok"] is False and res["code"] == "google_challenge" and res["status"] == "stopped"
    rows = _rows(res)
    assert rows["shot_07"]["status"] == "pending" and shot_state(wave_env.project, "shot_07")["flow_wave"] == "submitted"
    assert rows["shot_08"]["status"] == rows["shot_09"]["status"] == "not_started" and rows["shot_08"]["code"] == "google_challenge"
    assert calls["n"] == 2 and wave_env.takes == []


def test_a_submitted_shot_is_not_submitted_again_after_a_crash(wave_env: Env) -> None:
    update_shot_state(wave_env.project, "shot_07", flow_wave="submitted")
    res = tools.studio_flow_wave(project_dir=str(wave_env.project), shot_ids=["shot_07", "shot_08"])
    assert _rows(res)["shot_07"]["status"] == "downloaded" and _generates(wave_env) == 1


def test_wave_checks_its_options(wave_env: Env) -> None:
    root = str(wave_env.project)
    for bad in ({"wave_size": 0}, {"wave_size": 99}, {"spacing_sec": 5.0}):
        with pytest.raises(StudioError) as err:
            tools.studio_flow_wave(project_dir=root, **bad)
        assert err.value.failure.error_class is ErrorClass.FIX_INPUT
    with pytest.raises(StudioError, match="No shot"):
        tools.studio_flow_wave(project_dir=root, shot_ids=["ghost"])


def test_the_wave_tool_is_registered_with_a_cli_twin() -> None:
    spec = next(s for s in tool_registry.load_all() if s.name == "studio_flow_wave")
    assert spec.cli == ("flow", "wave")


def test_an_empty_shot_list_means_all_approved_shots_and_nothing_to_do_opens_no_browser(wave_env: Env) -> None:
    vault.update_manifest(wave_env.project, lambda m: [s.update(takes=[{"id": "t0", "chosen": True, "path": "x.mp4"}])
                                                       for s in m["shots"]])
    res = tools.studio_flow_wave(project_dir=str(wave_env.project), shot_ids=[])
    assert res["ok"] is True and res["shots"] == [] and "Nothing to do" in res["next_step"] and not wave_env.calls()


def test_running_flow_generate_by_hand_starts_a_shot_over_for_the_wave_runner(wave_env: Env) -> None:
    root = str(wave_env.project)
    tools.studio_flow_wave(project_dir=root, shot_ids=["shot_07"])
    assert shot_state(wave_env.project, "shot_07")["flow_wave"] == "downloaded"
    tools.studio_flow_generate(project_dir=root, shot_id="shot_07", auto_submit=True)
    assert shot_state(wave_env.project, "shot_07")["flow_wave"] is None
    again = tools.studio_flow_wave(project_dir=root, shot_ids=["shot_07"])
    assert _rows(again)["shot_07"]["status"] == "downloaded"
