"""Cross-OS Chrome DevTools detection in the doctor."""

from __future__ import annotations

from pathlib import Path

import pytest

from antigravity_studio import doctor
from antigravity_studio.doctor import chrome_user_data_dirs


def test_macos_dirs(tmp_path: Path) -> None:
    dirs = chrome_user_data_dirs("Darwin", {}, tmp_path)
    base = tmp_path / "Library" / "Application Support" / "Google"
    assert dirs[0] == base / "Chrome"
    assert tmp_path / "Library" / "Application Support" / "Chromium" in dirs


def test_windows_dirs_use_localappdata(tmp_path: Path) -> None:
    local = tmp_path / "LocalApp"
    dirs = chrome_user_data_dirs("Windows", {"LOCALAPPDATA": str(local)}, tmp_path)
    assert dirs[0] == local / "Google" / "Chrome" / "User Data"
    assert local / "Chromium" / "User Data" in dirs


def test_windows_dirs_fall_back_to_home_when_localappdata_missing(tmp_path: Path) -> None:
    dirs = chrome_user_data_dirs("Windows", {}, tmp_path)
    assert dirs[0] == tmp_path / "AppData" / "Local" / "Google" / "Chrome" / "User Data"


def test_linux_dirs(tmp_path: Path) -> None:
    dirs = chrome_user_data_dirs("Linux", {}, tmp_path)
    assert dirs == [
        tmp_path / ".config" / "google-chrome",
        tmp_path / ".config" / "chromium",
        tmp_path / ".config" / "google-chrome-beta",
    ]


def test_linux_honours_xdg_config_home(tmp_path: Path) -> None:
    xdg = tmp_path / "xdg"
    dirs = chrome_user_data_dirs("Linux", {"XDG_CONFIG_HOME": str(xdg)}, tmp_path)
    assert dirs[0] == xdg / "google-chrome"


def test_unknown_system_returns_empty(tmp_path: Path) -> None:
    assert chrome_user_data_dirs("Plan9", {}, tmp_path) == []


def test_defaults_use_real_platform_and_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)  # CI runners set it
    monkeypatch.setattr(doctor.platform, "system", lambda: "Linux")
    assert chrome_user_data_dirs()[1] == Path.home() / ".config" / "chromium"


@pytest.mark.parametrize(
    ("system", "rel"),
    [
        ("Darwin", "Library/Application Support/Google/Chrome"),
        ("Linux", ".config/chromium"),
        ("Windows", "AppData/Local/Google/Chrome/User Data"),
    ],
)
def test_probe_reads_devtools_port_per_os(
    system: str, rel: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(doctor.platform, "system", lambda: system)
    port_file = tmp_path / rel / "DevToolsActivePort"
    port_file.parent.mkdir(parents=True)
    port_file.write_text("45871\n/devtools/browser/abc\n", encoding="utf-8")

    res = doctor._probe_chrome_cdp(timeout=0.1)
    assert res["port"] == 45871
    assert res["devtools_port_file_present"] is True or res["live"] is True


def test_probe_first_hit_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(doctor.platform, "system", lambda: "Linux")
    for name, port in (("google-chrome", "40001"), ("chromium", "40002")):
        f = tmp_path / ".config" / name / "DevToolsActivePort"
        f.parent.mkdir(parents=True)
        f.write_text(f"{port}\n/devtools/browser/x\n", encoding="utf-8")
    assert doctor._probe_chrome_cdp(timeout=0.1)["port"] == 40001


def test_probe_without_port_file_defaults_to_9222(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)  # CI runners set it
    monkeypatch.setattr(doctor.platform, "system", lambda: "Linux")
    res = doctor._probe_chrome_cdp(timeout=0.1)
    assert res["port"] == 9222 and res["devtools_port_file_present"] is False


def test_blocked_port_file_is_recorded_not_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)  # CI runners set it
    monkeypatch.setattr(doctor.platform, "system", lambda: "Linux")
    orig = Path.is_file

    def guarded(self: Path) -> bool:
        if "DevToolsActivePort" in str(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig(self)

    monkeypatch.setattr(Path, "is_file", guarded)
    blocked: list[str] = []
    res = doctor._probe_chrome_cdp(timeout=0.1, blocked=blocked)
    assert res["live"] is False
    assert len(blocked) == 3 and all("DevToolsActivePort" in b for b in blocked)


def test_doctor_hint_is_not_macos_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(doctor, "_probe_chrome_cdp", lambda **_k: {"live": False, "mode": "unreachable", "port": 9222})
    report = doctor.run_doctor()
    hint = next(w for w in report["warnings"] if "Chrome" in w and "CDP" in w)
    assert "agstudio browser setup" in hint  # the studio's own Chrome profile is the v0.3 path
    assert "--remote-debugging-port=9222" in hint
    assert "macOS" not in hint and "Library/Application Support" not in hint



def test_doctor_reports_key_lanes_and_runtimes_without_leaking_the_key(monkeypatch, tmp_path):
    """Review LOW 24 (WS1.7): one place to see whether setup worked."""
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaFAKEFAKEFAKEFAKEFAKEFAKEFAKEab12")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    studio = doctor._studio_readiness()
    assert studio["google_key"] == {"connected": True, "masked": "...ab12", "source": "env:GEMINI_API_KEY"}
    assert "FAKE" not in str(studio)
    assert studio["lanes"]["order"] and set(studio["runtimes"]) >= {"sface", "yunet", "agent-browser"}
