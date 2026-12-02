#!/usr/bin/env node
/*
 * @qualixar/antigravity-studio: zero-dependency launcher for the `antigravity-studio` Python package.
 *
 *   npx -y @qualixar/antigravity-studio mcp | init | doctor | movie | install-plugin | ...
 *
 * Contract: this wrapper writes NOTHING to stdout. In `mcp` mode stdout is the JSON-RPC stream, so the
 * Python process inherits stdin/stdout/stderr directly and the wrapper only speaks on stderr, and only
 * when it cannot start Python at all.
 *
 * Resolution order (first match wins):
 *   1. AGSTUDIO_BIN                     explicit override (absolute path to an `agstudio` executable)
 *   2. source checkout + uv             `uv run --project <repo> agstudio` (contributors)
 *   3. uvx                              `uvx --from antigravity-studio==<this version> agstudio`
 *   4. pipx                             `pipx run --spec antigravity-studio==<this version> agstudio`
 *   5. python3 / python                 `-m antigravity_studio` if that exact version is installed
 */
"use strict";

const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const VERSION = require("../package.json").version;
const PY_PACKAGE = "antigravity-studio";

// GUI hosts (Gemini.app, Antigravity App, Claude Desktop) start MCP servers with a minimal PATH.
const EXTRA_DIRS = [
  "/opt/homebrew/bin",
  "/usr/local/bin",
  path.join(os.homedir(), ".local", "bin"),
  path.join(os.homedir(), ".cargo", "bin"),
];

function augmentedPath() {
  const parts = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  for (const dir of EXTRA_DIRS) {
    if (!parts.includes(dir) && fs.existsSync(dir)) parts.push(dir);
  }
  return parts.join(path.delimiter);
}

const ENV = { ...process.env, PATH: augmentedPath(), UV_NO_PROGRESS: "1" };

function which(cmd) {
  const exts = process.platform === "win32" ? (process.env.PATHEXT || ".EXE;.CMD;.BAT").split(";") : [""];
  for (const dir of ENV.PATH.split(path.delimiter)) {
    for (const ext of exts) {
      const candidate = path.join(dir, cmd + ext);
      try {
        if (fs.statSync(candidate).isFile()) {
          fs.accessSync(candidate, fs.constants.X_OK);
          return candidate;
        }
      } catch {
        /* not here */
      }
    }
  }
  return null;
}

function sourceCheckout() {
  if (process.env.AGSTUDIO_NPM_FORCE_PYPI === "1") return null;
  const root = path.resolve(__dirname, "..", "..");
  try {
    const text = fs.readFileSync(path.join(root, "pyproject.toml"), "utf8");
    return /^name\s*=\s*"antigravity-studio"/m.test(text) ? root : null;
  } catch {
    return null;
  }
}

function resolveLauncher(args) {
  if (process.env.AGSTUDIO_BIN) {
    return { cmd: process.env.AGSTUDIO_BIN, argv: args, via: "AGSTUDIO_BIN" };
  }
  const root = sourceCheckout();
  const uv = which("uv");
  if (root && uv) {
    return { cmd: uv, argv: ["run", "--quiet", "--project", root, "agstudio", ...args], via: "source-checkout" };
  }
  const uvx = which("uvx");
  if (uvx) {
    return { cmd: uvx, argv: ["--quiet", "--from", `${PY_PACKAGE}==${VERSION}`, "agstudio", ...args], via: "uvx" };
  }
  const pipx = which("pipx");
  if (pipx) {
    return { cmd: pipx, argv: ["run", "--quiet", "--spec", `${PY_PACKAGE}==${VERSION}`, "agstudio", ...args], via: "pipx" };
  }
  for (const name of ["python3", "python"]) {
    const py = which(name);
    if (!py) continue;
    const probe = spawnSync(py, ["-c", "import sys, antigravity_studio as a; sys.stdout.write(a.__version__)"], {
      env: ENV,
      encoding: "utf8",
    });
    if (probe.status === 0 && probe.stdout.trim() === VERSION) {
      return { cmd: py, argv: ["-m", "antigravity_studio", ...args], via: "python" };
    }
  }
  return null;
}

function main() {
  const args = process.argv.slice(2);
  const launcher = resolveLauncher(args);
  if (!launcher) {
    process.stderr.write(
      [
        `antigravity-studio ${VERSION}: Python 3.11+ is needed and the fastest way is uv (one install, no admin rights).`,
        "  macOS:   brew install uv        (or see https://docs.astral.sh/uv/getting-started/installation/)",
        "  Windows: winget install --id=astral-sh.uv -e",
        "  Linux:   see https://docs.astral.sh/uv/getting-started/installation/",
        `Then run this command again. Alternative: pipx install ${PY_PACKAGE}==${VERSION}`,
        "",
      ].join("\n"),
    );
    process.exit(127);
  }
  const child = spawn(launcher.cmd, launcher.argv, { stdio: "inherit", env: ENV, windowsHide: true });
  for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) {
    process.on(signal, () => {
      if (!child.killed) child.kill(signal);
    });
  }
  child.on("error", (err) => {
    process.stderr.write(`antigravity-studio: could not start ${launcher.cmd} (${launcher.via}): ${err.message}\n`);
    process.exit(127);
  });
  child.on("exit", (code, signal) => {
    if (signal) {
      process.kill(process.pid, signal);
      return;
    }
    process.exit(code === null ? 1 : code);
  });
}

main();
