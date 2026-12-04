"""Thin wrapper over the agent-browser CLI (pinned 0.45.0), attached to the studio Chrome by CDP port.

Every call is ``agent-browser --cdp <port> --json --pin-tab [flags] <command> <args>`` run with an
argument list (never a shell string), a timeout, and utf-8 decoding. Only commands and flags the
lead verified on 0.45.0 are used: open, snapshot, click, fill, upload, download, wait, get, screenshot,
eval; and the flags --cdp, --json, --pin-tab, --download-path, --input-mode. Elements are located by
reading the accessibility ``snapshot`` (its ``refs`` map of role and name) and acting on the ``@eN``
ref, because 0.45.0's ``find`` always performs an action and cannot list matches (verified live 3 Dec).

Failures map to the studio error taxonomy: a timeout is RETRYABLE, a missing element is UI_CHANGED,
a Google check page is CHALLENGE (never retried automatically), a missing binary is FIX_INPUT.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure, challenge, ui_changed

BINARY_ENV = "AGSTUDIO_AGENT_BROWSER_BIN"  # developer override; normally the managed runtime is used
DEFAULT_TIMEOUT_SEC = 60.0
CHALLENGE_HOST = "accounts.google.com"
CHALLENGE_RE = re.compile(
    r"captcha|unusual traffic|verify it'?s you|requesting generations too quickly|sign in to continue", re.IGNORECASE)
_NOT_FOUND_RE = re.compile(r"not found|no element|no match|unable to (?:locate|find)|timed? ?out waiting|did not appear",
                           re.IGNORECASE)
FLOW_HOST = "flow.google.com"
# The helper's daemon was busy and sent no reply (live retest, 4 Dec 2026: a Gemini tab loading kept it busy ~24 s).
_NO_REPLY_RE = re.compile(r"no response came back|failed to read|resource temporarily unavailable", re.IGNORECASE)
BUSY_WAITS_SEC = (3.0, 6.0)  # waits between the tries of a command that is safe to repeat
_UNREACHABLE_RE = re.compile(r"econnrefused|connection refused|cannot connect|could not connect|websocket", re.IGNORECASE)
_TEXT_KEYS = ("url", "text", "result", "value", "title")
_REF_KEYS = ("ref", "selector", "id")

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def missing_binary() -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "agent_browser_missing", "The fast browser helper (agent-browser) is not installed.",
        "Run: agstudio runtimes install --names agent-browser",
        {"kind": "run", "command": "agstudio runtimes install --names agent-browser"}))


def resolve_binary() -> Path:
    """The agent-browser executable: the dev override, else the managed runtime, else FIX_INPUT."""
    override = os.environ.get(BINARY_ENV)
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return path
        raise missing_binary()
    from antigravity_studio.runtimes import find_runtime

    info = find_runtime("agent-browser")
    if info is None:
        raise missing_binary()
    return info.path


def _payload_text(data: Any) -> str:
    """Pull the main text value out of a tolerant --json reply."""
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        for key in _TEXT_KEYS:
            if isinstance(data.get(key), str):
                return str(data[key])
        for value in data.values():
            if isinstance(value, dict | str):
                found = _payload_text(value)
                if found:
                    return found
    return ""


def ref_of(data: Any) -> str | None:
    """The element reference (for example @e12) in a ``find`` reply, or None when nothing matched."""
    if isinstance(data, list):
        return ref_of(data[0]) if data else None
    if isinstance(data, dict):
        for key in _REF_KEYS:
            if isinstance(data.get(key), str) and data[key]:
                return str(data[key])
        for key in ("matches", "elements", "data"):
            if key in data:
                return ref_of(data[key])
    if isinstance(data, str) and data.startswith("@"):
        return data
    return None


def count_of(data: Any) -> int:
    """How many elements a ``find`` reply matched."""
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        if isinstance(data.get("count"), int):
            return int(data["count"])
        for key in ("matches", "elements"):
            if isinstance(data.get(key), list):
                return len(data[key])
        return 1 if ref_of(data) else 0
    return 1 if ref_of(data) else 0


class AgentBrowser:
    """One attached browser session. ``runner`` is injectable so tests never start a real browser."""

    def __init__(
        self, binary: Path | str, port: int, *, timeout: float = DEFAULT_TIMEOUT_SEC,
        download_path: Path | str | None = None, input_mode: str | None = None, runner: Runner = subprocess.run,
        evidence_dir: Path | None = None, raise_window: Callable[[], Any] | None = None,
        prefer_host: str = FLOW_HOST, sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.binary, self.port, self.timeout = str(binary), int(port), float(timeout)
        self._sleep = sleep
        self.prefer_host = prefer_host  # the tab to bind again to when the pinned one is closed
        self.download_path = str(download_path) if download_path else None
        self.input_mode = input_mode
        self._runner = runner
        self.evidence_dir = evidence_dir
        self._raise_window = raise_window

    def with_input_mode(self, mode: str) -> AgentBrowser:
        """A copy of this session that sends input the way a person does (``instant`` | ``smooth`` | ``human``)."""
        return AgentBrowser(self.binary, self.port, timeout=self.timeout, download_path=self.download_path,
                            input_mode=mode, runner=self._runner, evidence_dir=self.evidence_dir,
                            raise_window=self._raise_window, prefer_host=self.prefer_host, sleep=self._sleep)

    def raise_window(self) -> None:
        """Bring the Chrome window forward when a human is needed (no-op without a raiser)."""
        if self._raise_window is not None:
            self._raise_window()

    # ------------------------------------------------------------------ core call

    def _command(self, args: list[str]) -> list[str]:
        cmd = [self.binary, "--cdp", str(self.port), "--json", "--pin-tab"]
        if self.download_path:
            cmd += ["--download-path", self.download_path]
        if self.input_mode:
            cmd += ["--input-mode", self.input_mode]
        return [*cmd, *args]

    def run(self, args: list[str], *, timeout: float | None = None) -> Any:
        """Run one command and return its parsed ``data``. Raises StudioError on any failure.

        When the tab this session was bound to has been closed (found live, 3 Dec 2026), the session is
        bound again to the open Flow tab (or a new one) and the command runs once more.
        """
        try:
            return self._run_patiently(args, timeout)
        except StudioError as exc:
            # Every command rebinds, ``tab keep live`` included: it is the first call of every Flow and Gemini run, and
            # skipping all ``tab`` commands here left a closed tab fatal (Claude's live retest, 4 Dec 2026). rebind
            # uses _run_once, so it cannot loop; tab list, new and switch are the rebind's own commands and never rebind.
            if exc.failure.code != "browser_tab_gone" or (args[:1] == ["tab"] and args[1:2] != ["keep"]):
                raise
        self.rebind(self.prefer_host)
        return self._run_patiently(args, timeout)

    @staticmethod
    def _repeatable(args: list[str]) -> bool:
        """Commands that only read, or that land in the same state however often they run (never a click, a key,
        typing, an upload or a new tab)."""
        return args[:1] in (["snapshot"], ["get"]) or (args[:1] == ["tab"] and args[1:2] != ["new"])

    def _run_patiently(self, args: list[str], timeout: float | None) -> Any:
        """``_run_once``; a repeatable command whose reply never came is tried again after a pause."""
        for wait in (*BUSY_WAITS_SEC, None):
            try:
                return self._run_once(args, timeout)
            except StudioError as exc:
                if exc.failure.code != "browser_busy" or wait is None or not self._repeatable(args):
                    raise
            self._sleep(wait)
        raise AssertionError("unreachable")  # pragma: no cover

    def rebind(self, prefer: str = FLOW_HOST) -> str:
        """Bind to an open tab whose address contains ``prefer``, else the first page, else a new Flow tab."""
        data = self._run_once(["tab", "list"], None)
        tabs = [t for t in (data.get("tabs") if isinstance(data, dict) else None) or []
                if isinstance(t, dict) and t.get("type", "page") == "page" and t.get("tabId")]
        chosen = next((t for t in tabs if prefer in str(t.get("url") or "")), None)
        if chosen is None:
            self._run_once(["tab", "new", f"https://{prefer}/"], None)
            return "new"
        self._run_once(["tab", str(chosen["tabId"])], None)
        return str(chosen["tabId"])

    def press(self, key: str) -> None:
        self.run(["press", key])

    def keep_live(self) -> None:
        """Stop Chrome throttling the bound tab while its window is behind others (found live, 3 Dec 2026:
        the Flow tab sat at "throttled" and drew its controls slowly)."""
        self.run(["tab", "keep", "live"])

    def _run_once(self, args: list[str], timeout: float | None) -> Any:
        limit = self.timeout if timeout is None else timeout
        try:
            done = self._runner(self._command(args), capture_output=True, text=True, encoding="utf-8", errors="replace",
                                check=False, timeout=limit)
        except FileNotFoundError as exc:
            raise missing_binary() from exc
        except subprocess.TimeoutExpired as exc:
            raise StudioError(StudioFailure(
                ErrorClass.RETRYABLE, "browser_timeout", "The browser did not answer in time.",
                "The studio will wait and try again.", {"kind": "retry_later", "after_sec": 10.0},
                detail=f"agent-browser {args[0]} timed out after {limit}s")) from exc
        return self._parse(done, args)

    def _parse(self, done: Any, args: list[str]) -> Any:
        text = (done.stdout or "").strip()
        try:
            reply: Any = json.loads(text) if text else {}
        except json.JSONDecodeError:
            reply = {"success": done.returncode == 0, "data": text}
        failed = done.returncode != 0 or (isinstance(reply, dict) and reply.get("success") is False)
        if not failed:
            return reply.get("data", reply) if isinstance(reply, dict) else reply
        reason = str(reply.get("error", "") if isinstance(reply, dict) else "") or (done.stderr or "").strip()[-300:]
        if "is covered by" in reason:
            raise StudioError(StudioFailure(
                ErrorClass.RETRYABLE, "browser_covered", "Something on the Flow page was in the way of a click.",
                "The studio waits a moment and tries again.", {"kind": "retry_later", "after_sec": 1.0},
                detail=f"{args[0]}: {reason}"))
        if (isinstance(reply, dict) and reply.get("code") == "tab_gone") or reason.startswith("tab_gone"):
            raise StudioError(StudioFailure(
                ErrorClass.RETRYABLE, "browser_tab_gone", "The browser tab the studio was using was closed.",
                "The studio picks the open Flow tab and carries on.", {"kind": "retry_later", "after_sec": 0.0},
                detail=f"{args[0]}: {reason}"))
        if _NO_REPLY_RE.search(reason):
            raise StudioError(StudioFailure(
                ErrorClass.RETRYABLE, "browser_busy", "The browser helper was busy and did not answer.",
                "The studio waits and tries again; if it keeps happening, close tabs you do not need in the studio Chrome.",
                {"kind": "retry_later", "after_sec": 5.0}, detail=f"{args[0]}: {reason}"))
        if _UNREACHABLE_RE.search(reason):
            raise StudioError(StudioFailure(
                ErrorClass.RETRYABLE, "browser_unreachable", "The studio Chrome is not answering.",
                "Run browser setup to reopen it.", {"kind": "run", "command": "agstudio browser setup"}, detail=reason))
        if _NOT_FOUND_RE.search(reason):
            raise StudioError(ui_changed(f"agent-browser {args[0]}: {reason}"))
        raise StudioError(StudioFailure(
            ErrorClass.INTERNAL, "browser_error", "The browser helper reported an error.",
            "Report this so the studio can be fixed.", {"kind": "report_bug"}, detail=f"{args[0]}: {reason}"))

    # ------------------------------------------------------------------ commands

    def open(self, url: str) -> None:
        self.run(["open", url])

    def get_url(self) -> str:
        return _payload_text(self.run(["get", "url"]))

    def get_text(self, selector: str = "body") -> str:
        return _payload_text(self.run(["get", "text", selector]))

    def snapshot(self) -> Any:
        return self.run(["snapshot"])

    def click(self, selector: str) -> None:
        self.run(["click", selector])

    def hover(self, selector: str) -> None:
        self.run(["hover", selector])

    def fill(self, selector: str, text: str) -> None:
        self.run(["fill", selector, text])

    def upload(self, selector: str, paths: list[Path | str]) -> None:
        self.run(["upload", selector, *[str(p) for p in paths]])

    def download(self, selector: str, dest: Path | str) -> None:
        self.run(["download", selector, str(dest)])

    def wait_for(self, target: str | int, *, timeout: float | None = None) -> None:
        self.run(["wait", str(target)], timeout=timeout)

    def screenshot(self, path: Path | str) -> None:
        self.run(["screenshot", str(path)])

    def evaluate(self, script: str) -> Any:
        return self.run(["eval", script])

    def find(self, kind: str, value: str, *, name: str | None = None) -> list[dict[str, str]]:
        """Elements matching a locator, read from the accessibility snapshot: [{"ref": "@e4", ...}].

        ``role``: same role and (when given) the same accessible name. ``text`` / ``label``: the
        accessible name equals ``value``. Names compare case-insensitively; when nothing is equal, a
        single element whose name *contains* the wanted text is accepted, never several (no guessing).
        """
        if kind not in ("role", "text", "label"):
            raise ValueError(f"unsupported locator kind '{kind}'")
        snap = self.run(["snapshot"])
        refs = snap.get("refs", {}) if isinstance(snap, dict) else {}
        wanted = (name if kind == "role" else value)
        nodes = [(r, n) for r, n in refs.items() if isinstance(n, dict)]
        if kind == "role":
            nodes = [(r, n) for r, n in nodes if str(n.get("role", "")) == value]
        if wanted is None:
            hits = nodes
        else:
            low = wanted.strip().lower()
            hits = [(r, n) for r, n in nodes if str(n.get("name", "")).strip().lower() == low]
            if not hits:
                loose = [(r, n) for r, n in nodes if low and low in str(n.get("name", "")).lower()]
                hits = loose if len(loose) == 1 else []
        return [{"ref": "@" + r.lstrip("@"), "role": str(n.get("role", "")), "name": str(n.get("name", ""))}
                for r, n in hits]

    # ------------------------------------------------------------------ challenge detection

    def detect_challenge(self) -> str | None:
        """The reason when the page is a Google check, sign-in or rate-limit page; None when it looks normal."""
        url = self.get_url()
        host = re.sub(r"^[a-z]+://", "", url).split("/")[0].split(":")[0].lower()
        if host == CHALLENGE_HOST:
            return f"redirected to {CHALLENGE_HOST}"
        match = CHALLENGE_RE.search(self.get_text())
        return f"page says: {match.group(0)}" if match else None

    def guard(self, label: str = "page") -> None:
        """Raise CHALLENGE (after a screenshot and raising the window) if Google is asking for a human."""
        reason = self.detect_challenge()
        if reason is None:
            return
        if self.evidence_dir is not None:
            self.evidence_dir.mkdir(parents=True, exist_ok=True)
            try:
                self.screenshot(self.evidence_dir / f"challenge_{label}.png")
            except StudioError:
                pass  # the evidence is best effort; the challenge itself is what matters
        self.raise_window()
        raise StudioError(challenge(reason))
