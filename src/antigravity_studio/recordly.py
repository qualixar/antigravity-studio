"""Honest macOS Recordly.app automation driver (zero false idempotency claims, bounded timeouts)."""

from __future__ import annotations

import platform
import subprocess
from pathlib import Path
from typing import Any

RECORDLY_APP = Path("/Applications/Recordly.app")
SUBPROCESS_TIMEOUT_SEC = 15


def control_recordly(action: str) -> dict[str, Any]:
    """Inspect, open, or toggle Recordly.app on macOS without faking recording state."""
    if platform.system() != "Darwin":
        return {
            "ok": False,
            "error": "Recordly automation is only supported on macOS.",
            "next_step": "Record your screen using OBS or your platform capture tool.",
        }
    try:
        installed = RECORDLY_APP.exists()
    except OSError as exc:
        return {
            "ok": False,
            "action": action,
            "error": f"OS/sandbox blocked inspecting {RECORDLY_APP}: {exc}",
            "next_step": "Grant 'Allow full file access' (Gemini.app) or Full Disk Access, or control Recordly manually.",
        }
    if not installed:
        return {
            "ok": False,
            "error": f"Recordly.app not found at {RECORDLY_APP}",
            "next_step": "Install Recordly.app into /Applications or capture with OBS.",
        }

    try:
        if action == "status":
            res = subprocess.run(
                ["pgrep", "-x", "Recordly"],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                check=False,
                timeout=SUBPROCESS_TIMEOUT_SEC,
            )
            running = res.returncode == 0
            return {
                "ok": True,
                "installed": True,
                "app_running": running,
                "recording_state": "unknown_via_process_check",
                "pids": [int(p) for p in res.stdout.split() if p.isdigit()],
                "note": "Process presence confirms Recordly.app is open, not whether a capture is active.",
            }

        if action == "open":
            res = subprocess.run(
                ["open", "-a", str(RECORDLY_APP)],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                check=False,
                timeout=SUBPROCESS_TIMEOUT_SEC,
            )
            return {"ok": res.returncode == 0, "action": "open", "stderr": res.stderr.strip()}

        if action == "toggle":
            script = (
                'tell application "Recordly" to activate\n'
                "delay 0.4\n"
                'tell application "System Events" to tell process "Recordly"\n'
                '  keystroke "r" using {command down, shift down}\n'
                "end tell"
            )
            res = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                check=False,
                timeout=SUBPROCESS_TIMEOUT_SEC,
            )
            if res.returncode != 0:
                return {
                    "ok": False,
                    "action": "toggle",
                    "error": res.stderr.strip() or "AppleScript rejected (grant Accessibility permission to terminal/Antigravity).",
                    "next_step": "Keep Recordly open and press Cmd+Shift+R or click Record via macos-computer-use MCP.",
                }
            return {
                "ok": True,
                "action": "toggle",
                "shortcut_sent": "Cmd+Shift+R",
                "note": "Sent toggle shortcut; verify Recordly toolbar state visually.",
            }
    except subprocess.TimeoutExpired:
        return {"ok": False, "action": action, "error": f"Recordly command timed out after {SUBPROCESS_TIMEOUT_SEC}s."}
    except OSError as exc:
        return {
            "ok": False,
            "action": action,
            "error": f"OS/sandbox blocked Recordly '{action}': {exc}",
            "next_step": "Keep Recordly open and press Cmd+Shift+R manually, or run from Antigravity/Terminal.",
        }

    return {
        "ok": False,
        "error": f"Unsupported Recordly action '{action}' (supported: status | open | toggle; start/stop are not separately distinguishable via shortcut).",
    }
