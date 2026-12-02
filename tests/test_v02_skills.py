"""Companion skills installer (brief2mp4 / brief2motion) - offline, using GitHub-shaped archives."""

from __future__ import annotations

import io
import json
import tarfile
import zipfile
from pathlib import Path

from antigravity_studio.plugin_install import install_plugin
from antigravity_studio.skills_install import COMPANIONS, install_skills


def _fake_release(tmp: Path, name: str, *, evil: bool = False) -> Path:
    spec = COMPANIONS[name]
    root = f"{spec['repo'].split('/')[1]}-{spec['tag'].lstrip('v')}"
    archive = tmp / f"{name}.tar.gz"
    files = {
        f"{root}/LICENSE": "MIT License",
        f"{root}/README.md": "not part of the skill",
        f"{root}/{spec['path']}/SKILL.md": f"---\nname: {name}\ndescription: test\n---\n",
        f"{root}/{spec['path']}/scripts/run.py": "print('ok')",
    }
    if evil:
        files[f"{root}/../../escape.txt"] = "boom"
    with tarfile.open(archive, "w:gz") as tar:
        for member, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(member)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return archive


def test_install_skills_claude_code_extracts_only_skill_plus_license(tmp_path: Path) -> None:
    archives = {n: str(_fake_release(tmp_path, n)) for n in COMPANIONS}
    res = install_skills(list(COMPANIONS), target="claude-code", dest_dir=str(tmp_path / "skills"), archives=archives)
    assert res["ok"], res
    for name in COMPANIONS:
        dest = tmp_path / "skills" / name
        assert (dest / "SKILL.md").is_file() and (dest / "LICENSE").is_file()
        assert (dest / "scripts" / "run.py").is_file()
        assert not (dest / "README.md").exists()
    again = install_skills(["brief2mp4"], target="claude-code", dest_dir=str(tmp_path / "skills"), archives=archives)
    assert again["installed"][0]["backup"]  # previous copy kept


def test_install_skills_rejects_traversal_and_unknown(tmp_path: Path) -> None:
    evil = _fake_release(tmp_path, "brief2mp4", evil=True)
    res = install_skills(["brief2mp4"], target="claude-code", dest_dir=str(tmp_path / "s"),
                         archives={"brief2mp4": str(evil)})
    assert res["ok"] is False and "unsafe" in res["error"]
    assert not (tmp_path / "escape.txt").exists()
    assert install_skills(["brief2wordpress"])["ok"] is False
    assert install_skills(["brief2mp4"], target="vscode")["ok"] is False


def test_install_skills_gemini_app_zip(tmp_path: Path) -> None:
    archives = {"brief2motion": str(_fake_release(tmp_path, "brief2motion"))}
    res = install_skills(["brief2motion"], target="gemini-app", dest_dir=str(tmp_path / "out"), archives=archives)
    assert res["ok"]
    with zipfile.ZipFile(res["installed"][0]["zip"]) as zf:
        assert "brief2motion/SKILL.md" in zf.namelist()


def test_plugin_upgrade_keeps_companion_skills(tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    assert install_plugin("antigravity", launcher="installed", plugins_dir=str(plugins))["ok"]
    archives = {"brief2mp4": str(_fake_release(tmp_path, "brief2mp4"))}
    skills_dir = plugins / "antigravity-studio" / "skills"
    assert install_skills(["brief2mp4"], target="antigravity", dest_dir=str(skills_dir), archives=archives)["ok"]
    upgrade = install_plugin("antigravity", launcher="installed", plugins_dir=str(plugins))
    assert upgrade["results"][0]["companion_skills_kept"] == ["brief2mp4"]
    assert (skills_dir / "brief2mp4" / "SKILL.md").is_file()
    assert json.loads((plugins / "antigravity-studio" / "plugin.json").read_text())["name"] == "antigravity-studio"
