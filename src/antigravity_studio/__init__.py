"""Antigravity Studio: zero-drift AI film & brand production orchestrator."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("antigravity-studio")
except PackageNotFoundError:  # pragma: no cover - editable/uninstalled fallback
    __version__ = "0.3.3"

VERIFIER_VERSION = f"agstudio-gates-{__version__}"
