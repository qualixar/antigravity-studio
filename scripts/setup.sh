#!/usr/bin/env bash
# Antigravity Studio idempotent setup (clean MIT external dependency wiring)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "▶ Setting up Antigravity Studio (v0.1.0) from $REPO_ROOT"

if ! command -v uv >/dev/null 2>&1; then
  echo "✗ uv is required. Install from https://docs.astral.sh/uv/"
  exit 1
fi

echo "1/4 Installing antigravity-studio CLI & MCP server (editable)..."
uv tool install --editable "$REPO_ROOT" --reinstall

AGSTUDIO_BIN="${HOME}/.local/bin/agstudio"
if [ ! -x "$AGSTUDIO_BIN" ]; then
  AGSTUDIO_BIN="$(command -v agstudio || true)"
fi
if [ -z "$AGSTUDIO_BIN" ] || [ ! -x "$AGSTUDIO_BIN" ]; then
  echo "✗ Could not locate installed agstudio binary after uv tool install."
  exit 1
fi

echo "2/4 Checking NotebookLM MCP companion (external MIT dependency: notebooklm-mcp-cli)..."
if ! command -v notebooklm-mcp >/dev/null 2>&1; then
  uv tool install notebooklm-mcp-cli
else
  echo "    ✓ notebooklm-mcp already installed"
fi

echo "3/5 Registering antigravity-studio MCP server in Antigravity..."
if command -v agy >/dev/null 2>&1; then
  if agy mcp add antigravity-studio "$AGSTUDIO_BIN" mcp; then
    echo "    ✓ Configured antigravity-studio MCP ($AGSTUDIO_BIN mcp)"
  else
    echo "    ! Failed to register antigravity-studio MCP via 'agy mcp add'. Register '$AGSTUDIO_BIN mcp' manually." >&2
  fi
else
  echo "    ! agy CLI not found; add '$AGSTUDIO_BIN mcp' manually to your MCP client."
fi

echo "4/5 Linking Antigravity Skills, Agents & Workflows..."
AGY_CONFIG_DIR="${HOME}/.gemini/config"
AGY_APP_DIR="${HOME}/.gemini/antigravity"
if [ -d "$AGY_CONFIG_DIR" ]; then
  mkdir -p "${AGY_CONFIG_DIR}/skills" "${AGY_CONFIG_DIR}/agents" "${AGY_APP_DIR}/global_workflows"
  ln -sfn "${REPO_ROOT}/.antigravity/skills/studio-director" "${AGY_CONFIG_DIR}/skills/studio-director"
  for agent_md in "${REPO_ROOT}/.antigravity/agents/"*.md; do
    [ -f "$agent_md" ] && ln -sfn "$agent_md" "${AGY_CONFIG_DIR}/agents/$(basename "$agent_md")"
  done
  for wf_md in "${REPO_ROOT}/.antigravity/workflows/"*.md; do
    [ -f "$wf_md" ] && ln -sfn "$wf_md" "${AGY_APP_DIR}/global_workflows/$(basename "$wf_md")"
  done
  echo "    ✓ Linked skill (studio-director), 3 agents (studio-director, cast-guardian, reliability-gatekeeper), and 2 workflows (/studio-run, /studio-record)"
else
  echo "    ! ${AGY_CONFIG_DIR} not found; copy .antigravity/ into your workspace manually."
fi

echo "5/5 Running pre-flight doctor..."
"$AGSTUDIO_BIN" doctor --json
echo "✅ Antigravity Studio setup complete. Run 'nlm login' once if NotebookLM cookies need refresh."
