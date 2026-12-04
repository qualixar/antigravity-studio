"""0.3.2 conversation mode: every artifact is shown in chat AND logged in the project folder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from antigravity_studio import conversation
from antigravity_studio.errors import StudioError
from antigravity_studio.mcp_server import mcp
from antigravity_studio.project_guide import GUIDE, GUIDE_FILES, MARKER, studio_agent_guide
from antigravity_studio.tool_registry import call_tool, load_all

REPO = Path(__file__).resolve().parents[1]


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "film"
    (root / "keyframes").mkdir(parents=True)
    (root / "keyframes" / "shot_01_start.png").write_bytes(b"\x89PNG fake")
    (root / "script.md").write_text("\n".join(f"line {i}" for i in range(60)), encoding="utf-8")
    (root / "clip.mp4").write_bytes(b"\x00\x00")
    return root


def test_present_logs_to_file_and_returns_chat_markdown(tmp_path: Path) -> None:
    root = _project(tmp_path)
    out = conversation.studio_present(
        project_dir=str(root), stage="storyboard", text="Shot 1 keyframe is ready.",
        files=["keyframes/shot_01_start.png", "script.md", "clip.mp4"], question="Approve shot 1?",
    )
    assert out["ok"] is True
    md = out["chat_markdown"]
    assert "Shot 1 keyframe is ready." in md
    assert f"![shot_01_start.png]({(root / 'keyframes/shot_01_start.png').resolve()})" in md
    assert "line 0" in md and "line 39" in md and "line 45" not in md  # text excerpt is capped
    assert "clip.mp4" in md
    assert md.rstrip().endswith("**Approve shot 1?**")
    kinds = {f["path"]: f["kind"] for f in out["files"]}
    assert kinds == {"keyframes/shot_01_start.png": "image", "script.md": "text", "clip.mp4": "video"}
    assert all(len(f["sha256"]) == 64 for f in out["files"])
    lines = (root / conversation.LOG_REL).read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[-1])
    assert entry["role"] == "studio" and entry["stage"] == "storyboard"
    assert entry["question"] == "Approve shot 1?"
    log_md = (root / conversation.MARKDOWN_REL).read_text(encoding="utf-8")
    assert "Shot 1 keyframe is ready." in log_md and "](../keyframes/shot_01_start.png)" in log_md
    assert "studio_reply" in out["next_step"]


def test_reply_records_the_person_and_conversation_reads_back(tmp_path: Path) -> None:
    root = _project(tmp_path)
    conversation.studio_present(project_dir=str(root), stage="cast", text="Cast plates.", question="OK?")
    out = conversation.studio_reply(project_dir=str(root), stage="cast", text="Beard shorter.", decision="change")
    assert out["ok"] is True and out["entry"]["role"] == "person"
    history = conversation.studio_conversation(project_dir=str(root), last=10)
    assert [e["role"] for e in history["entries"]] == ["studio", "person"]
    assert history["waiting_for_person"] is False
    assert history["entries"][-1]["decision"] == "change"


def test_open_question_means_waiting_for_person(tmp_path: Path) -> None:
    root = _project(tmp_path)
    conversation.studio_present(project_dir=str(root), stage="script", text="Draft 1.", question="Which ending?")
    assert conversation.studio_conversation(project_dir=str(root))["waiting_for_person"] is True


@pytest.mark.parametrize("bad", ["../outside.png", "/etc/hosts", "missing.png"])
def test_present_refuses_files_outside_or_missing(tmp_path: Path, bad: str) -> None:
    root = _project(tmp_path)
    (tmp_path / "outside.png").write_bytes(b"x")
    with pytest.raises(StudioError):
        conversation.studio_present(project_dir=str(root), stage="x", text="t", files=[bad])


def test_absolute_path_inside_project_is_accepted(tmp_path: Path) -> None:
    root = _project(tmp_path)
    out = conversation.studio_present(project_dir=str(root), stage="x", text="t",
                                      files=[str(root / "script.md")])
    assert out["files"][0]["path"] == "script.md"


def test_reply_rejects_unknown_decision_and_empty_text(tmp_path: Path) -> None:
    root = _project(tmp_path)
    with pytest.raises(StudioError):
        conversation.studio_reply(project_dir=str(root), stage="x", text="hi", decision="maybe")
    with pytest.raises(StudioError):
        conversation.studio_present(project_dir=str(root), stage="x", text="   ")


def test_tools_registered_on_both_surfaces() -> None:
    names = {s.name for s in load_all()}
    assert {"studio_present", "studio_reply", "studio_conversation"} <= names
    spec = next(s for s in load_all() if s.name == "studio_present")
    assert call_tool(spec, {"project_dir": "/nonexistent/x", "stage": "s", "text": "t"})["ok"] is False


def test_every_agent_surface_carries_the_conversation_rule() -> None:
    """Antigravity, Claude Code, Codex and Gemini all read one of these; each must state the rule."""
    surfaces = [
        mcp.instructions or "",
        (REPO / "plugin/skills/antigravity-studio/SKILL.md").read_text(encoding="utf-8"),
        (REPO / "plugin/agents/studio-director.md").read_text(encoding="utf-8"),
        (REPO / ".antigravity/skills/studio-director/SKILL.md").read_text(encoding="utf-8"),
        GUIDE,
        (REPO / "plugin/rules/AGENTS.md").read_text(encoding="utf-8"),
    ]
    for text in surfaces:
        assert "studio_present" in text and "studio_reply" in text
        assert "one question" in text.lower()


def test_movie_init_writes_the_agent_guide_for_every_agent(tmp_path: Path) -> None:
    from antigravity_studio.movie import write_movie_project

    out = write_movie_project(tmp_path / "f", template="blank", fmt="short")
    assert out["ok"] is True and sorted(out["agent_guide"]) == sorted(GUIDE_FILES)
    for name in GUIDE_FILES:
        assert (tmp_path / "f" / name).read_text(encoding="utf-8").endswith(GUIDE)
    rule = (tmp_path / "f" / ".agents/rules/antigravity-studio.md").read_text(encoding="utf-8")
    assert rule.startswith("---\ntrigger: always_on\n---")


def test_agent_guide_keeps_a_users_own_file_unless_forced(tmp_path: Path) -> None:
    root = _project(tmp_path)
    (root / "CLAUDE.md").write_text("my notes", encoding="utf-8")
    out = studio_agent_guide(project_dir=str(root))
    assert out["skipped"] == ["CLAUDE.md"] and (root / "CLAUDE.md").read_text() == "my notes"
    assert MARKER in (root / "AGENTS.md").read_text()
    assert studio_agent_guide(project_dir=str(root), force=True)["skipped"] == []


def test_antigravity_plugin_ships_an_always_on_rule(tmp_path: Path) -> None:
    """Antigravity merges a plugin's rules/ folder into its active rules; install must carry it."""
    from antigravity_studio.plugin_install import install_antigravity

    out = install_antigravity({"command": "agstudio", "args": ["mcp"], "mode": "test"}, plugins_dir=str(tmp_path))
    rule = tmp_path / "antigravity-studio" / "rules" / "AGENTS.md"
    assert out.get("ok", True) and rule.is_file()
    text = rule.read_text(encoding="utf-8")  # rules/AGENTS.md is always on and takes no trigger header
    assert not text.startswith("---") and "studio_present" in text


def test_stage_next_carries_the_open_question_and_the_rule(tmp_path: Path) -> None:
    from antigravity_studio.movie import write_movie_project
    from antigravity_studio.stage_graph import studio_stage_next

    root = tmp_path / "f"
    write_movie_project(root, template="blank", fmt="short")
    conversation.studio_present(project_dir=str(root), stage="brief", text="Brief draft.", question="Who is it for?")
    out = studio_stage_next(project_dir=str(root))
    assert out["conversation"]["waiting_for_person"] is True
    assert out["conversation"]["open_question"] == "Who is it for?"
    assert "studio_present" in out["conversation"]["rule"]
