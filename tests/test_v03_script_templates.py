"""E4 script import and E5 templates."""

from __future__ import annotations

import json
import zipfile

import pytest

from antigravity_studio import script_import, templates
from antigravity_studio.errors import StudioError
from antigravity_studio.script_import import studio_script_import
from antigravity_studio.templates import studio_template_apply, studio_templates_list

TEXT = """# INT. KITCHEN - MORNING

Steam rises from a kettle.

RUDRA
(quietly)
Is it time already?

MAYA (V.O.)
It is always time.

EXT. DAM - DAY

Wind over the water. The gate is closed.

RUDRA
We open it.
"""


def _fail(fn, **kw):
    with pytest.raises(StudioError) as exc:
        fn(**kw)
    return exc.value.failure


def _beats(root):
    return json.loads((root / "beats.json").read_text(encoding="utf-8"))


def test_text_script_becomes_beats_and_characters(tmp_path):
    src = tmp_path / "s.md"
    src.write_text(TEXT, encoding="utf-8")
    out = studio_script_import(project_dir=str(tmp_path), path=str(src))
    beats = _beats(tmp_path)
    assert out["ok"] and out["beats"] == 2 and out["characters"] == ["RUDRA", "MAYA"]
    assert beats[0] == {"id": "b01", "scene_heading": "INT. KITCHEN - MORNING", "action": "Steam rises from a kettle.",
                        "dialogue": [{"character": "RUDRA", "line": "Is it time already?"},
                                     {"character": "MAYA", "line": "It is always time."}]}
    assert beats[1]["scene_heading"] == "EXT. DAM - DAY" and beats[1]["dialogue"][0]["line"] == "We open it."


def test_text_without_headings_makes_one_beat_and_heading_with_inline_action(tmp_path):
    src = tmp_path / "s.txt"
    src.write_text("A lone figure walks.\n\nTHE END\n\n.NIGHT WALK\nShe stops.\n", encoding="utf-8")
    studio_script_import(project_dir=str(tmp_path), path=str(src))
    beats = _beats(tmp_path)
    assert beats[0]["scene_heading"] == "" and beats[0]["action"] == "A lone figure walks. THE END"
    assert beats[1]["scene_heading"] == "NIGHT WALK" and beats[1]["action"] == "She stops."


FDX = """<?xml version="1.0"?><FinalDraft><Content>
<Paragraph Type="Scene Heading"><Text>INT. LAB - NIGHT</Text></Paragraph>
<Paragraph Type="Action"><Text>A machine hums.</Text></Paragraph>
<Paragraph Type="Character"><Text>ANYA</Text></Paragraph>
<Paragraph Type="Dialogue"><Text>It </Text><Text>works.</Text></Paragraph>
<Paragraph Type="Dialogue"><Text>Stray line with no speaker is ignored? No: speaker stays.</Text></Paragraph>
<Paragraph Type="Action"><Text>   </Text></Paragraph>
</Content></FinalDraft>"""


def test_fdx_import(tmp_path):
    src = tmp_path / "s.fdx"
    src.write_text(FDX, encoding="utf-8")
    out = studio_script_import(project_dir=str(tmp_path), path=str(src))
    beat = _beats(tmp_path)[0]
    assert out["characters"] == ["ANYA"] and beat["action"] == "A machine hums."
    assert beat["dialogue"][0] == {"character": "ANYA", "line": "It works."}


def _docx(path, paragraphs):
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" if t else "<w:p><w:r><w:tab/></w:r></w:p>"
                   for t in paragraphs)
    xml = f'<?xml version="1.0"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)


def test_docx_import(tmp_path):
    src = tmp_path / "s.docx"
    _docx(src, ["INT. HALL - DAY", "", "Dust in the light.", "", "TARA", "Hello there.", ""])
    out = studio_script_import(project_dir=str(tmp_path), path=str(src))
    assert out["characters"] == ["TARA"] and _beats(tmp_path)[0]["action"] == "Dust in the light."


def test_unsafe_and_broken_inputs_are_refused(tmp_path):
    p = str(tmp_path)
    bomb = tmp_path / "bomb.fdx"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><FinalDraft>&a;</FinalDraft>', encoding="utf-8")
    assert _fail(studio_script_import, project_dir=p, path=str(bomb)).code == "unsafe_xml"
    bad = tmp_path / "bad.fdx"
    bad.write_text("<FinalDraft><oops></FinalDraft>", encoding="utf-8")
    assert _fail(studio_script_import, project_dir=p, path=str(bad)).code == "bad_script_xml"
    notzip = tmp_path / "x.docx"
    notzip.write_bytes(b"plain")
    assert _fail(studio_script_import, project_dir=p, path=str(notzip)).code == "bad_docx"
    nodoc = tmp_path / "y.docx"
    with zipfile.ZipFile(nodoc, "w") as z:
        z.writestr("other.xml", "<a/>")
    assert _fail(studio_script_import, project_dir=p, path=str(nodoc)).code == "bad_docx"
    latin = tmp_path / "l.txt"
    latin.write_bytes(b"caf\xe9\n")
    assert _fail(studio_script_import, project_dir=p, path=str(latin)).code == "bad_encoding"
    empty = tmp_path / "e.txt"
    empty.write_text("\n\n", encoding="utf-8")
    assert _fail(studio_script_import, project_dir=p, path=str(empty)).code == "empty_script"
    assert _fail(studio_script_import, project_dir=p, path=str(tmp_path / "none.txt")).code == "no_script"
    pdf = tmp_path / "s.pdf"
    pdf.write_text("x", encoding="utf-8")
    assert _fail(studio_script_import, project_dir=p, path=str(pdf)).code == "unsupported_script"


def test_size_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(script_import, "MAX_BYTES", 50)
    big = tmp_path / "big.txt"
    big.write_text("x" * 100, encoding="utf-8")
    assert _fail(studio_script_import, project_dir=str(tmp_path), path=str(big)).code == "file_too_large"
    bigdocx = tmp_path / "big.docx"
    _docx(bigdocx, ["INT. A - DAY"] * 40)
    assert _fail(studio_script_import, project_dir=str(tmp_path), path=str(bigdocx)).code == "file_too_large"
    monkeypatch.setattr(script_import, "MAX_BYTES", 10_000_000)
    monkeypatch.setattr(script_import, "MAX_XML_BYTES", 100)
    assert _fail(studio_script_import, project_dir=str(tmp_path), path=str(bigdocx)).code == "file_too_large"
    fdx = tmp_path / "f.fdx"
    fdx.write_text(FDX, encoding="utf-8")
    assert _fail(studio_script_import, project_dir=str(tmp_path), path=str(fdx)).code == "file_too_large"


def test_templates_list_and_totals():
    listed = studio_templates_list()["templates"]
    totals = {t["name"]: t["total_sec"] for t in listed}
    assert totals == {"short_film": 150, "youtube_short": 45, "ad": 30, "explainer": 120, "music_video": 120}
    assert {t["name"]: t["aspect_ratio"] for t in listed}["youtube_short"] == "9:16"


@pytest.mark.parametrize("name", list(templates.TEMPLATES))
def test_every_template_applies_with_exact_durations(tmp_path, name):
    out = studio_template_apply(project_dir=str(tmp_path), name=name)
    meta = json.loads((tmp_path / "template.json").read_text(encoding="utf-8"))
    beats = _beats(tmp_path)
    assert out["ok"] and meta["total_sec"] == templates.TEMPLATES[name]["total_sec"]
    assert sum(b["duration_sec"] for b in beats) == meta["total_sec"] == sum(s["duration_sec"] for s in meta["shots"])
    assert all(0.5 < s["duration_sec"] <= 30 for s in meta["shots"])


def test_ad_has_product_hero_shots_and_explainer_is_faceless(tmp_path):
    studio_template_apply(project_dir=str(tmp_path), name="ad")
    kinds = [s["kind"] for s in json.loads((tmp_path / "template.json").read_text(encoding="utf-8"))["shots"]]
    assert kinds.count("product_hero") == 2
    studio_template_apply(project_dir=str(tmp_path), name="explainer", overwrite=True)
    assert json.loads((tmp_path / "template.json").read_text(encoding="utf-8"))["faceless"] is True


def test_template_errors(tmp_path):
    assert _fail(studio_template_apply, project_dir=str(tmp_path), name="western").code == "unknown_template"
    studio_template_apply(project_dir=str(tmp_path), name="ad")
    assert _fail(studio_template_apply, project_dir=str(tmp_path), name="ad").code == "template_would_overwrite"
