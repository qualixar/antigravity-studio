"""E3 review page and E9 YouTube package, plus the tolerant manifest reader they share."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from antigravity_studio import project_view, tool_registry
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.package import chapters_for, studio_package_youtube, tags_from
from antigravity_studio.review_page import studio_review_page


def _png(path, size=(400, 300), color=(200, 30, 30)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)


def _project(tmp_path):
    shots = [
        {"id": "s01", "order": 1, "duration_sec": 12, "prompt": "A <b>bold</b> opening",
         "keyframe": {"start": "keyframes/s01.png", "status": "approved", "score": 0.61},
         "takes": [{"id": "t1", "path": "shots/s01_t1.mp4", "lane": "K", "model": "m", "chosen": True,
                    "gates": {"face": {"status": "PASS", "score": 0.7, "reason": "ok"}, "style": "LOOK"}}]},
        {"id": "s02", "order": 2, "duration_sec": 15,
         "keyframe": {"start": "keyframes/s02.png", "status": "approved",
                      "candidates": [{"path": "keyframes/s02.png", "score": 0.9}]}},
        {"id": "s03", "order": 3, "duration_sec": 20,
         "keyframe": {"start": "keyframes/s03.png", "status": "candidate", "score": 0.99}},
        {"id": "s04", "order": 4},
    ]
    (tmp_path / "movie.manifest.json").write_text(
        json.dumps({"title": "Rain <Test>", "shots": shots}), encoding="utf-8")
    _png(tmp_path / "keyframes/s01.png")
    _png(tmp_path / "keyframes/s02.png", size=(800, 400), color=(10, 200, 10))
    _png(tmp_path / "keyframes/s03.png", color=(10, 10, 200))
    return tmp_path


def _fail(fn, **kw):
    with pytest.raises(StudioError) as exc:
        fn(**kw)
    return exc.value.failure


def test_review_page_is_self_contained_escaped_and_has_commands(tmp_path):
    root = _project(tmp_path)
    out = studio_review_page(project_dir=str(root))
    html = (root / "review" / "index.html").read_text(encoding="utf-8")
    assert out["ok"] and out["shots"] == 4 and out["relative_path"] == "review/index.html"
    assert "<script" not in html and "http://" not in html and "https://" not in html
    assert "Rain &lt;Test&gt;" in html and "A &lt;b&gt;bold&lt;/b&gt; opening" in html
    assert html.count("data:image/jpeg;base64,") == 3
    assert "agstudio storyboard approve --project-dir" in html and "--shot-id s01" in html
    assert "agstudio shot reshoot" in html and "agstudio take choose" in html and "--take-id t1" in html
    assert "face: PASS (0.70)" in html and "no keyframe yet" in html and "No takes yet." in html
    assert "Cost so far: $0.00 of a $25.00 limit." in html


def test_review_page_tolerates_bad_image_bad_budget_and_faceless_manifest(tmp_path):
    (tmp_path / "keyframes").mkdir()
    (tmp_path / "keyframes/s01.png").write_bytes(b"not an image")
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio/budget.json").write_text("{broken", encoding="utf-8")
    manifest = {"project_id": "faceless-one",
                "shots": [{"id": "s01", "order": 1, "keyframe": {"start": "keyframes/s01.png"}}]}
    (tmp_path / "faceless.manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    studio_review_page(project_dir=str(tmp_path))
    html = (tmp_path / "review/index.html").read_text(encoding="utf-8")
    assert "faceless.manifest.json" in html and "unavailable" in html and "no keyframe yet" in html


def test_review_page_with_no_shots_and_no_manifest(tmp_path):
    f = _fail(studio_review_page, project_dir=str(tmp_path))
    assert f.code == "no_manifest" and f.error_class is ErrorClass.FIX_INPUT
    (tmp_path / "movie.manifest.json").write_text("{}", encoding="utf-8")
    studio_review_page(project_dir=str(tmp_path))
    assert "no shots yet" in (tmp_path / "review/index.html").read_text(encoding="utf-8")
    assert _fail(studio_review_page, project_dir=str(tmp_path / "nope")).code == "no_project"


def test_manifest_reader_errors(tmp_path):
    (tmp_path / "movie.manifest.json").write_text("[1]", encoding="utf-8")
    assert _fail(project_view.load_manifest, project_dir=tmp_path).code == "bad_manifest"
    (tmp_path / "movie.manifest.json").write_text("{nope", encoding="utf-8")
    assert _fail(project_view.load_manifest, project_dir=tmp_path).code == "bad_manifest"


def test_project_view_helpers(tmp_path):
    assert project_view.safe_file(tmp_path, None) is None
    assert project_view.safe_file(tmp_path, "../x") is None
    assert project_view.safe_file(tmp_path, "missing.png") is None
    assert project_view.shot_duration({"duration_sec": True}) == project_view.DEFAULT_SHOT_SEC
    assert project_view.shots_of({"shots": "no"}) == []
    assert [s["id"] for s in project_view.shots_of({"shots": [{"id": "b", "order": "x"}, {"id": "a", "order": 1}, 3]})
            ] == ["b", "a"]
    assert project_view.keyframe_rel({"keyframe": "bad"}) is None
    judged = project_view.judgements_of({"judgements": [{"dimension": "face", "score": 1}], "gates": {}})
    assert judged == [{"dimension": "face", "score": 1}]
    assert project_view.candidate_score(
        {"keyframe": {"judgements": {"face": {"score": 0.5}, "style": {"score": 0.7}}}}, "x") == pytest.approx(0.6)
    assert project_view.candidate_score({"keyframe": {"candidates": [{"path": "x"}, "junk"]}}, "x") is None


def test_package_picks_highest_scoring_approved_keyframe_and_builds_json(tmp_path):
    root = _project(tmp_path)
    out = studio_package_youtube(project_dir=str(root), title="How Rain Makes Rivers: The Rain Story")
    thumb = root / "package/thumbnail.jpg"
    with Image.open(thumb) as img:
        assert img.size == (1280, 720) and img.format == "JPEG"
    data = json.loads((root / "package/youtube.json").read_text(encoding="utf-8"))
    assert out["ok"] and out["thumbnail_shot"] == "s02"  # 0.9 beats 0.61; unapproved s03 (0.99) is ignored
    assert data["thumbnail_source"] == "keyframes/s02.png" and len(data["thumbnail_sha256"]) == 64
    assert [c["time"] for c in data["chapters"]] == ["0:00", "0:12", "0:27", "0:47"]
    assert data["chapters_valid_for_youtube"] is False  # the last shot has the 5 s default
    assert "rain" in data["tags"] and "the" not in data["tags"] and data["tags"].count("rain") == 1
    assert data["description"].startswith("[Write a two or three sentence summary") and "0:12 Shot 2" in data["description"]


def test_package_hindi_placeholder_and_valid_chapters(tmp_path):
    shots = [{"id": f"s{i}", "order": i, "duration_sec": 20, "title": f"Part {i}",
              "keyframe": {"start": "k.png", "status": "approved"}} for i in range(1, 4)]
    (tmp_path / "movie.manifest.json").write_text(json.dumps({"shots": shots}), encoding="utf-8")
    _png(tmp_path / "k.png", size=(300, 900))
    studio_package_youtube(project_dir=str(tmp_path), title="Ek kahani", description_lang="hi")
    data = json.loads((tmp_path / "package/youtube.json").read_text(encoding="utf-8"))
    assert data["chapters_valid_for_youtube"] is True and "यहाँ" in data["description"]
    assert data["thumbnail_shot"] == "s1"  # no scores: the earliest approved shot wins


def test_package_errors(tmp_path):
    (tmp_path / "movie.manifest.json").write_text(json.dumps({"shots": [{"id": "s1", "order": 1}]}), encoding="utf-8")
    assert _fail(studio_package_youtube, project_dir=str(tmp_path), title="T").code == "no_approved_keyframe"
    assert _fail(studio_package_youtube, project_dir=str(tmp_path), title="  ").code == "missing_title"
    assert _fail(studio_package_youtube, project_dir=str(tmp_path), title="T", description_lang="fr").code == "bad_language"


def test_chapter_and_tag_helpers():
    assert chapters_for([{"duration_sec": 3700}, {}])[1]["time"] == "1:01:40"
    assert tags_from("A to Z of AI: the AI film") == ["film"]


def test_both_tools_are_registered_with_cli_paths():
    names = {s.name: s.cli for s in tool_registry.load_all()}
    assert names["studio_review_page"] == ("review-page",)
    assert names["studio_package_youtube"] == ("package", "youtube")


def test_every_printed_command_parses_with_the_real_cli():
    """The review page prints copy-paste commands; each must be accepted by agstudio's own parser."""
    import shlex

    from antigravity_studio import review_page
    from antigravity_studio.cli import build_parser

    parser = build_parser()
    project = "/tmp/proj"
    commands = [
        review_page._cmd(project, "agstudio take choose --project-dir {project} --shot-id {shot} --take-id {take}",
                         shot="s01", take="t1"),
        review_page._cmd(project, "agstudio storyboard approve --project-dir {project} --shot-ids {shot}", shot="s01"),
        review_page._cmd(project, 'agstudio shot reshoot --project-dir {project} --shot-id {shot} '
                                  '--reason "describe what to fix"', shot="s01"),
    ]
    source = Path(review_page.__file__).read_text(encoding="utf-8")
    assert source.count('"agstudio ') == len(commands), "a new printed command needs a parse check here"
    for command in commands:
        args = parser.parse_args(shlex.split(command)[1:])
        assert getattr(args, "_studio_tool", None), command
