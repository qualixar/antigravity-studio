"""Registry tools for the music lane: studio_music_generate and studio_music_download (Gemini Create Music).

Generate fills Gemini's music prompt in the studio Chrome and leaves Create for the person (auto_submit presses it
once when Lane F is in auto_submit mode). Download waits for the new track, takes the file Chrome saves into
``audio/music/`` and registers it with ``score.register_score`` as ``gemini_lyria``, with its SHA-256.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from antigravity_studio import lanes, score, vault
from antigravity_studio.browser import chrome
from antigravity_studio.browser.agent_browser import AgentBrowser, resolve_binary
from antigravity_studio.browser.gemini_music import (
    GEMINI_HOST,
    GeminiMusicAdapter,
    compose_prompt,
    load_selectors,
)
from antigravity_studio.browser.tools import (
    EVIDENCE_REL,
    INCOMING_REL,
    RESULT_WAIT_SEC,
    _attempt,
    _fix,
)
from antigravity_studio.hashing import (
    project_lock,
    read_json,
    sha256_file,
    utc_now_iso,
    write_json_atomic,
)
from antigravity_studio.tool_registry import studio_tool

SOURCE = "gemini_lyria"
LYRIA_LICENSE = ("Generated with Google Gemini (Lyria) on the person's account; "
                 "check Google's terms for your use")
PENDING_REL = f"{EVIDENCE_REL}/gemini-music-pending.json"
DEFAULT_SCORE_ID = "score"


def _nap(seconds: float) -> None:
    """Sleep. Looked up at call time, so tests can replace it."""
    time.sleep(seconds)


def _now() -> float:
    return time.time()


def _attach_music(project_dir: Path) -> AgentBrowser:
    """Make sure the studio Chrome is up and return a browser bound to it, preferring a Gemini tab."""
    binary = resolve_binary()
    info = chrome.ensure_chrome(None)
    return AgentBrowser(
        binary, info["port"], raise_window=chrome.bring_to_front, download_path=project_dir / INCOMING_REL,
        evidence_dir=project_dir / EVIDENCE_REL, prefer_host=GEMINI_HOST)


def _project(project_dir: str) -> Path:
    root = Path(project_dir).expanduser()
    if not root.is_dir():
        raise _fix("no_project_dir", f"The project folder {project_dir} does not exist.",
                   "Give the path to an existing project (agstudio movie init makes one).")
    return root


def _adapter(root: Path, *, background: bool) -> GeminiMusicAdapter:
    return GeminiMusicAdapter(_attach_music(root), load_selectors(), sleep=_nap, clock=_now, background=background)


@studio_tool("studio_music_generate", ("music", "generate"))
def studio_music_generate(
    *, project_dir: str, prompt: str, instrumental: bool = True, length_sec: int | None = None,
    auto_submit: bool = False, background: bool = True,
) -> dict[str, Any]:
    """Fill Gemini's Create Music prompt (Lyria 3 Pro) in the studio Chrome. Assisted by default: you press Create.

    instrumental adds a no-vocals line; length_sec asks for a length (5 to 300). Run music download afterwards."""
    root = _project(project_dir)
    text = compose_prompt(prompt, instrumental=instrumental, length_sec=length_sec)  # validates before any browser work
    if auto_submit and lanes.load_config().lane_f_mode != "auto_submit":
        raise _fix("auto_submit_off", "auto_submit was asked for, but Lane F is in assisted mode.",
                   "Switch with the lanes configure command (lane_f_mode auto_submit) if you want the studio to press Create.")
    quiet = bool(background) and auto_submit
    adapter = _adapter(root, background=quiet)
    if auto_submit and not quiet:
        adapter.browser.raise_window()

    def prepare() -> int:
        adapter.open_music()
        adapter.fill_prompt(text)
        return adapter.result_count()

    baseline, attempts = _attempt(prepare)  # never presses Create, so a second try cannot spend a generation twice
    with project_lock(root):
        write_json_atomic(root / PENDING_REL, {"baseline": baseline, "prompt": text, "requested_at": utc_now_iso()})
    outcome = adapter.submit(auto_submit=auto_submit)  # never retried
    status = "waiting_for_human" if outcome["waiting_for_human"] else "submitted"
    step = ("Press Create in Chrome, then run music download." if status == "waiting_for_human"
            else "Wait for the track, then run music download.")
    return {"ok": True, "status": status, "prompt": text, "attempts": attempts, "submit": outcome,
            "selectors_verified_live": bool(adapter.data.get("verified_live")),
            "verified_note": adapter.data.get("note", ""), "next_step": step}


def _baseline(root: Path) -> int:
    try:
        return int(read_json(root / PENDING_REL).get("baseline", 0))
    except (OSError, ValueError, AttributeError):
        return 0


@studio_tool("studio_music_download", ("music", "download"))
def studio_music_download(
    *, project_dir: str, score_id: str = DEFAULT_SCORE_ID, gain_db: float = score.DEFAULT_GAIN_DB,
    wait_sec: float = RESULT_WAIT_SEC,
) -> dict[str, Any]:
    """Wait for the Gemini track, download it into audio/music/ and register it (source gemini_lyria, licence text, SHA-256)."""
    root = _project(project_dir)
    if not vault.is_valid_id(score_id):  # a bad id must fail before the browser is touched
        raise _fix("bad_score_id", f"'{score_id}' is not a valid score id.",
                   "Use 2 to 64 lowercase letters, digits, dashes or underscores.")
    adapter = _adapter(root, background=True)
    adapter.require_ready()
    adapter.wait_for_result(_baseline(root), timeout=float(wait_sec))
    saved = adapter.download_track(root / score.MUSIC_DIR / score_id)
    registered = score.register_score(root, saved.relative_to(root).as_posix(), SOURCE, LYRIA_LICENSE, score_id, gain_db)
    (root / PENDING_REL).unlink(missing_ok=True)
    return {**registered, "status": "downloaded", "sha256": sha256_file(saved),
            "next_step": "Run the movie mix; the score is registered with its source, licence and SHA-256."}
