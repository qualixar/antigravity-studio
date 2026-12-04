#!/bin/sh
# Antigravity Studio installer for macOS and Linux. No prerequisites: it needs only curl or wget.
#
#   curl -LsSf https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.sh | sh
#   sh install.sh --yes        # any arguments are passed on to `agstudio setup`
#
# What it does, all inside your own home folder (never as an administrator):
#   1. installs `uv` (Astral's Python tool manager) if it is not already there, at a pinned version
#   2. installs antigravity-studio with uv; uv downloads Python 3.12 itself if you do not have it
#   3. runs `agstudio setup` (or `agstudio doctor` if this build has no setup command yet)
# Re-running is safe: it reinstalls or upgrades in place. No telemetry, no other downloads.

# Pinned versions. Override from the environment, e.g. AGSTUDIO_VERSION=0.3.3 sh install.sh
AGSTUDIO_VERSION="${AGSTUDIO_VERSION:-0.3.3}"
UV_VERSION="${UV_VERSION:-0.13.12}"
# Right after a release PyPI can take a minute to show the new version everywhere: retry a few times.
INSTALL_TRIES="${AGSTUDIO_INSTALL_TRIES:-5}"
INSTALL_WAIT="${AGSTUDIO_INSTALL_WAIT:-20}"

set -eu
# pipefail is not in every POSIX sh; turn it on only where it exists.
# shellcheck disable=SC3040
(set -o pipefail) 2>/dev/null && set -o pipefail

REPORTED=0

say() { printf '%s\n' "$*"; }

fail() {
  # fail "what went wrong" "one next step"
  REPORTED=1
  say ""
  say "Sorry, the install stopped: $1"
  say "Next step: $2"
  exit 1
}

on_exit() {
  code=$?
  if [ "$code" -ne 0 ] && [ "$REPORTED" -eq 0 ]; then
    say ""
    say "Sorry, the install stopped unexpectedly (exit code $code)."
    say "Next step: run the installer again. If it keeps failing, open an issue at"
    say "https://github.com/qualixar/antigravity-studio/issues and paste the lines above."
  fi
}
trap on_exit EXIT

# Reject odd version strings before they reach a URL or a command line.
case "$AGSTUDIO_VERSION$UV_VERSION" in
  *[!0-9A-Za-z.+!-]*) fail "AGSTUDIO_VERSION or UV_VERSION has unexpected characters." \
    "unset them, or set plain versions such as 0.3.3." ;;
esac

case "$INSTALL_TRIES$INSTALL_WAIT" in
  ''|*[!0-9]*) fail "AGSTUDIO_INSTALL_TRIES or AGSTUDIO_INSTALL_WAIT is not a whole number." \
    "unset them, or set plain numbers such as 5 and 20." ;;
esac

# Make the usual user-level install folders visible for the rest of this script.
PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
export PATH

find_uv() {
  if command -v uv >/dev/null 2>&1; then command -v uv; return 0; fi
  for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    if [ -x "$candidate" ]; then printf '%s\n' "$candidate"; return 0; fi
  done
  return 1
}

say "Antigravity Studio installer (version $AGSTUDIO_VERSION)"
say "This sets everything up in your home folder. It does not need administrator rights."
say ""

# ---- Step 1 of 3: uv --------------------------------------------------------------
say "Step 1 of 3: getting the installer (uv)..."
if UV_BIN="$(find_uv)"; then
  say "  uv is already installed, skipping."
else
  say "  Installing uv $UV_VERSION from astral.sh (a small download)..."
  UV_URL="https://astral.sh/uv/${UV_VERSION}/install.sh"
  if command -v curl >/dev/null 2>&1; then
    curl -LsSf "$UV_URL" | sh || fail "could not download or run the uv installer." \
      "check your internet connection and run this installer again."
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- "$UV_URL" | sh || fail "could not download or run the uv installer." \
      "check your internet connection and run this installer again."
  else
    fail "neither curl nor wget is available to download uv." \
      "install curl with your system's package manager, then run this installer again."
  fi
  UV_BIN="$(find_uv)" || fail "uv was installed but could not be found afterwards." \
    "open a new terminal window and run this installer again."
fi

# ---- Step 2 of 3: antigravity-studio ----------------------------------------------
say ""
say "Step 2 of 3: installing Antigravity Studio $AGSTUDIO_VERSION..."
say "  (If you have no Python 3.12, uv downloads one just for this tool. Nothing else changes.)"
install_agstudio() {
  try=1
  while :; do
    # After the first try, --refresh makes uv ask PyPI again instead of trusting its cached index.
    if [ "$try" -eq 1 ]; then
      "$UV_BIN" tool install --python 3.12 --force "antigravity-studio==${AGSTUDIO_VERSION}" && return 0
    else
      "$UV_BIN" tool install --python 3.12 --force --refresh "antigravity-studio==${AGSTUDIO_VERSION}" && return 0
    fi
    [ "$try" -ge "$INSTALL_TRIES" ] && return 1
    say "  PyPI may still be publishing version $AGSTUDIO_VERSION (this can take a minute after a release)."
    say "  Trying again in ${INSTALL_WAIT} seconds (attempt $((try + 1)) of $INSTALL_TRIES)..."
    sleep "$INSTALL_WAIT"
    try=$((try + 1))
  done
}
install_agstudio ||
  fail "uv could not install antigravity-studio $AGSTUDIO_VERSION after $INSTALL_TRIES tries." \
    "check your internet connection, wait a few minutes, then run this installer again."

# Make sure the tool folder is on PATH for new terminals too (safe to repeat).
"$UV_BIN" tool update-shell >/dev/null 2>&1 || true
TOOL_BIN="$("$UV_BIN" tool dir --bin 2>/dev/null || true)"
[ -n "$TOOL_BIN" ] || TOOL_BIN="$HOME/.local/bin"
PATH="$TOOL_BIN:$PATH"
export PATH
command -v agstudio >/dev/null 2>&1 ||
  fail "the agstudio command was installed but is not on your PATH yet." \
    "open a new terminal window and type: agstudio doctor"

# ---- Step 3 of 3: setup -----------------------------------------------------------
say ""
say "Step 3 of 3: setting up Antigravity Studio..."
if agstudio setup --help >/dev/null 2>&1; then
  # Under `curl ... | sh` our stdin is this script, not the keyboard. Give the setup wizard the
  # real terminal when there is one; agents run without a terminal and pass --yes instead.
  if [ -r /dev/tty ] && (: </dev/tty) 2>/dev/null; then
    agstudio setup "$@" </dev/tty || fail "agstudio setup did not finish." \
      "run: agstudio doctor   (it lists what is missing and how to fix it)."
  else
    agstudio setup "$@" || fail "agstudio setup did not finish." \
      "run: agstudio doctor   (it lists what is missing and how to fix it)."
  fi
else
  agstudio doctor || say "  The doctor found items to fix; the notes above say how."
  say ""
  say "Next steps:"
  say "  1. Install the Antigravity plugin:  agstudio install-plugin --target antigravity"
  say "  2. Restart Antigravity, then ask it to make a short film."
fi

say ""
say "All done. If a new terminal says 'agstudio: command not found', close it and open another."
