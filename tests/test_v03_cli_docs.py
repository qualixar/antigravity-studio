"""docs/cli.md is generated from the real parser and registry; it must never drift from the code."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "gen_cli_docs.py"


def _load():
    spec = importlib.util.spec_from_file_location("gen_cli_docs", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_doc_is_up_to_date() -> None:
    gen = _load()
    assert gen.main(["--check"]) == 0, "docs/cli.md is stale: run `uv run python scripts/gen_cli_docs.py`"


def test_every_registry_command_is_documented() -> None:
    gen = _load()
    text = gen.DOC.read_text(encoding="utf-8")
    from antigravity_studio import tool_registry

    for spec in tool_registry.load_all():
        assert f"| `agstudio {' '.join(spec.cli)}` | `{spec.name}` |" in text
