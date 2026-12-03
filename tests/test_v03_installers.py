"""WS1: zero-prerequisite installers (install.sh, install.ps1) at the repo root."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SH = ROOT / "install.sh"
PS1 = ROOT / "install.ps1"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _sh_version(name: str) -> str:
    match = re.search(rf'^{name}="\$\{{{name}:-([0-9][0-9A-Za-z.]*)\}}"', _text(SH), re.MULTILINE)
    assert match, f"{name} default not found in install.sh"
    return match.group(1)


def _ps1_version(var: str) -> str:
    match = re.search(rf'^\${var} = .*else \{{ "([0-9][0-9A-Za-z.]*)" \}}', _text(PS1), re.MULTILINE)
    assert match, f"{var} default not found in install.ps1"
    return match.group(1)


def test_both_installers_exist() -> None:
    assert SH.is_file() and PS1.is_file()


def test_installers_pin_the_same_versions() -> None:
    assert _sh_version("AGSTUDIO_VERSION") == _ps1_version("AgstudioVersion")
    assert _sh_version("UV_VERSION") == _ps1_version("UvVersion")


def test_versions_are_overridable_from_the_environment() -> None:
    assert "AGSTUDIO_VERSION:-" in _text(SH) and "UV_VERSION:-" in _text(SH)
    assert "$env:AGSTUDIO_VERSION" in _text(PS1) and "$env:UV_VERSION" in _text(PS1)


def test_uv_download_is_version_pinned() -> None:
    assert "https://astral.sh/uv/${UV_VERSION}/install.sh" in _text(SH)
    assert "https://astral.sh/uv/$UvVersion/install.ps1" in _text(PS1)


def test_antigravity_studio_install_is_pinned_and_forced() -> None:
    assert '--python 3.12 --force "antigravity-studio==${AGSTUDIO_VERSION}"' in _text(SH)
    assert '--force --refresh "antigravity-studio==${AGSTUDIO_VERSION}"' in _text(SH)
    assert "antigravity-studio==$AgstudioVersion" in _text(PS1)
    assert '"--python", "3.12", "--force"' in _text(PS1)


@pytest.mark.parametrize("path", [SH, PS1], ids=["sh", "ps1"])
def test_no_privilege_escalation_or_machine_wide_policy(path: Path) -> None:
    text = _text(path).lower()
    assert "sudo" not in text
    assert "set-executionpolicy" not in text
    assert "-scope localmachine" not in text


@pytest.mark.parametrize("path", [SH, PS1], ids=["sh", "ps1"])
def test_no_personal_paths_or_telemetry(path: Path) -> None:
    text = _text(path)
    assert "/Use" + "rs/" not in text
    assert not re.search(r"analytics|telemetry\s*=\s*true|segment\.io", text, re.IGNORECASE)


def test_setup_passthrough_and_doctor_fallback() -> None:
    sh = _text(SH)
    assert 'agstudio setup --help' in sh and 'agstudio setup "$@"' in sh and "agstudio doctor" in sh
    ps = _text(PS1)
    assert "ValueFromRemainingArguments" in ps and '"setup", "--help"' in ps and '"doctor"' in ps


def test_sh_has_strict_mode_and_failure_path() -> None:
    sh = _text(SH)
    assert re.search(r"^set -eu$", sh, re.MULTILINE)
    assert "pipefail" in sh and "Next step:" in sh and "exit 1" in sh
    assert "wget" in sh  # fallback when curl is missing


def test_ps1_does_not_close_the_callers_window() -> None:
    ps = _text(PS1)
    assert "Next step:" in ps
    assert "if ($PSCommandPath) { exit 1 }" in ps
    # Stop-Install must unwind with throw, never a bare exit (irm | iex would close the window).
    start = ps.index("function Stop-Install")
    body = ps[start : ps.index("}", start)]
    assert "throw" in body and "exit" not in body


@pytest.mark.skipif(shutil.which("bash") is None or sys.platform == "win32",
                    reason="bash not available (on Windows runners 'bash' is the WSL launcher)")
def test_install_sh_parses_with_bash() -> None:
    res = subprocess.run(["bash", "-n", str(SH)], check=False, capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr


@pytest.mark.skipif(shutil.which("sh") is None, reason="sh not available")
def test_install_sh_parses_with_posix_sh() -> None:
    res = subprocess.run(["sh", "-n", str(SH)], check=False, capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("sh") is None, reason="POSIX sh not available")
def test_install_sh_rejects_bad_version_before_any_download(tmp_path: Path) -> None:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "UV_VERSION": "1;touch pwned"}
    res = subprocess.run(["sh", str(SH)], check=False, capture_output=True, text=True, timeout=30, env=env, cwd=tmp_path)
    assert res.returncode != 0
    assert "unexpected characters" in res.stdout and "Next step:" in res.stdout
    assert not (tmp_path / "pwned").exists()


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh not available")
def test_install_ps1_parses_without_errors() -> None:
    cmd = (
        "$errs = $null; $tokens = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{PS1}', [ref]$tokens, [ref]$errs); "
        "if ($errs.Count -gt 0) { $errs | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    res = subprocess.run(["pwsh", "-NoProfile", "-Command", cmd], check=False, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr


def test_installers_are_in_the_sdist_include_list() -> None:
    data = tomllib.loads(_text(ROOT / "pyproject.toml"))
    include = data["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    assert "install.sh" in include and "install.ps1" in include


def test_install_sh_gives_setup_the_terminal_under_curl_pipe():
    # `curl ... | sh` makes stdin the script itself; the interactive wizard must read /dev/tty.
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert 'agstudio setup "$@" </dev/tty' in text


def test_installers_pin_the_package_version():
    import tomllib
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert f"AGSTUDIO_VERSION:-{version}}}" in (ROOT / "install.sh").read_text(encoding="utf-8")
    assert f'else {{ "{version}" }}' in (ROOT / "install.ps1").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- 0.3.1: PyPI publishing lag


def _fake_uv(home: Path, fail_first: int) -> Path:
    """A uv that fails `tool install` the first N times, then installs a fake agstudio."""
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    log = home / "uv.log"
    uv = bin_dir / "uv"
    uv.write_text(f"""#!/bin/sh
echo "$*" >> "{log}"
case "$1 $2" in
  "tool install")
    n=$(grep -c "^tool install" "{log}")
    [ "$n" -le {fail_first} ] && {{ echo "no version found" >&2; exit 1; }}
    printf '#!/bin/sh\\necho "agstudio $*"\\n' > "{bin_dir}/agstudio"; chmod +x "{bin_dir}/agstudio"; exit 0 ;;
  "tool dir") echo "{bin_dir}"; exit 0 ;;
esac
exit 0
""")
    uv.chmod(0o755)
    return log


def _run_sh(home: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "AGSTUDIO_INSTALL_WAIT": "0", **extra}
    return subprocess.run(["sh", str(SH), "--yes"], check=False, capture_output=True, text=True, timeout=60,
                          env=env, cwd=home, stdin=subprocess.DEVNULL)


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("sh") is None, reason="POSIX sh not available")
def test_install_sh_retries_with_refresh_while_pypi_publishes(tmp_path: Path) -> None:
    log = _fake_uv(tmp_path, fail_first=2)
    res = _run_sh(tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    installs = [line for line in log.read_text().splitlines() if line.startswith("tool install")]
    assert len(installs) == 3 and "--refresh" not in installs[0] and all("--refresh" in i for i in installs[1:])
    assert "PyPI may still be publishing" in res.stdout and "attempt 3 of 5" in res.stdout


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("sh") is None, reason="POSIX sh not available")
def test_install_sh_gives_up_after_the_last_try(tmp_path: Path) -> None:
    log = _fake_uv(tmp_path, fail_first=99)
    res = _run_sh(tmp_path, AGSTUDIO_INSTALL_TRIES="3")
    assert res.returncode == 1 and "after 3 tries" in res.stdout and "Next step:" in res.stdout
    assert sum(1 for line in log.read_text().splitlines() if line.startswith("tool install")) == 3


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("sh") is None, reason="POSIX sh not available")
def test_install_sh_rejects_a_bad_retry_setting(tmp_path: Path) -> None:
    res = _run_sh(tmp_path, AGSTUDIO_INSTALL_TRIES="5;x")
    assert res.returncode == 1 and "not a whole number" in res.stdout


def test_install_ps1_retries_with_refresh() -> None:
    text = _text(PS1)
    assert 'if ($try -gt 1) { $installArgs += "--refresh" }' in text
    assert "PyPI may still be publishing" in text and "Start-Sleep -Seconds ([int]$InstallWait)" in text
