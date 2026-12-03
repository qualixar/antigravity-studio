"""Asset vault: schema 2.0.0 mapping, receipts, approval, shot refs, takes, and the vault tools."""

from __future__ import annotations

import copy
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from antigravity_studio import identity, stage_graph, studio_tools, vault
from antigravity_studio.errors import StudioError
from antigravity_studio.hashing import read_json, sha256_file
from antigravity_studio.identity import FaceEmbedding, FaceIdentity
from antigravity_studio.movie_manifest import validate_movie_manifest
from antigravity_studio.provenance import VALID_RECEIPT_STAGES
from tests.helpers import make_textured_png
from tests.test_v02_movie import _build_project, _mini_manifest

SLOTS = ("front", "three_quarter", "profile")


def _plates(tmp_path: Path, cid: str = "rudra") -> dict[str, str]:
    out = {}
    for i, slot in enumerate(SLOTS):
        src = tmp_path / "incoming" / f"{cid}_{slot}.png"
        make_textured_png(src, "#808080", ["#D4A359", "#8C5A3C", "#3366AA"][i])
        out[slot] = str(src)
    return out


def _create(project: Path, cid: str = "hero", **extra: Any) -> dict[str, Any]:
    return studio_tools.studio_cast_create(
        project_dir=str(project), cid=cid, name=cid.upper(), identity_block="Tall, scar over left brow, grey eyes.",
        **extra)


class FakeBackend:
    """Returns one fixed face per image, picked by the image's width so tests control agreement."""

    def __init__(self, vectors: dict[int, tuple[float, ...]], score: float = 0.99, size: float = 80.0) -> None:
        self.vectors, self.score, self.size = vectors, score, size

    def embed(self, img: Any) -> list[FaceEmbedding]:
        vec = self.vectors.get(img.size[0])
        return [] if vec is None else [FaceEmbedding((0.0, 0.0, self.size, self.size), self.score, vec)]


@pytest.fixture(autouse=True)
def _own_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Never read the real face models in the user's data folder (these tests failed on a Mac that had them)."""
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "agstudio-data"))


def _patch_identity(monkeypatch: pytest.MonkeyPatch, backend: FakeBackend) -> None:
    monkeypatch.setattr(identity, "FaceIdentity", lambda *_paths: FaceIdentity(backend=backend))


def _sized_plates(tmp_path: Path) -> dict[str, str]:
    from PIL import Image

    out = {}
    for slot, width in zip(SLOTS, (101, 102, 103), strict=True):
        src = tmp_path / "incoming" / f"sized_{slot}.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        Image.effect_noise((width, 90), 40).convert("RGB").save(src)
        out[slot] = str(src)
    return out


# --------------------------------------------------------------------------- schema + legacy mapping


def test_v1_movie_manifest_still_validates_and_maps_into_the_vault(tmp_path: Path) -> None:
    _build_project(tmp_path)
    raw = _mini_manifest()
    assert raw["schema_version"] == "1.0.0" and validate_movie_manifest(raw)["ok"]
    chars = {c["id"]: c for c in vault.load_vault(tmp_path)["characters"]}
    assert set(chars) == {"rudra", "kavya"}
    assert chars["rudra"]["views"]["front"] == raw["cast_vault"][0]["reference_images"][0]
    assert chars["rudra"]["approved"] is True
    manifest = vault.load_manifest(tmp_path)
    assert manifest["schema_version"] == "2.0.0" and manifest["shots"][0]["characters"] == manifest["shots"][0]["cast_refs"]
    assert validate_movie_manifest(manifest)["ok"]
    assert read_json(tmp_path / "movie.manifest.json")["schema_version"] == "1.0.0"  # reading never rewrites


def test_legacy_references_are_verified_through_receipts(tmp_path: Path) -> None:
    _build_project(tmp_path)
    refs = vault.shot_refs(tmp_path, "shot_06")
    assert refs["characters"]["rudra"] == ["cast/rudra_master.png"] and refs["excluded"] == []
    (tmp_path / "cast" / "rudra_master.png").write_bytes(b"tampered")
    refs = vault.shot_refs(tmp_path, "shot_06")
    assert refs["characters"]["rudra"] == []
    assert any(e["owner"] == "rudra" and "receipt" in e["reason"] for e in refs["excluded"])
    assert vault.anchors(tmp_path).get("rudra") is None
    assert "kavya" in vault.anchors(tmp_path)


def test_new_receipt_stages_are_allowed() -> None:
    assert {"style_bible", "product", "plate", "keyframe", "frame_bridge", "dialogue", "sfx"} <= VALID_RECEIPT_STAGES
    assert {"research", "brand_dna", "website", "cast", "shot", "score", "hyperframes", "master"} <= VALID_RECEIPT_STAGES


def test_lookup_helpers_and_unknowns(tmp_path: Path) -> None:
    _build_project(tmp_path)
    assert vault.character(tmp_path, "rudra")["name"]
    for fn, arg in ((vault.character, "ghost"), (vault.product, "ghost"), (vault.location, "ghost")):
        with pytest.raises(KeyError):
            fn(tmp_path, arg)
    assert vault.style_bible(tmp_path)["approved"] is False
    with pytest.raises(KeyError):
        vault.shot_refs(tmp_path, "no_such_shot")
    with pytest.raises(FileNotFoundError):
        vault.load_vault(tmp_path / "nowhere")


def test_manifest_with_unknown_vault_ids_is_rejected(tmp_path: Path) -> None:
    _build_project(tmp_path)
    with pytest.raises(ValueError, match="invalid"):
        vault.update_manifest(tmp_path, lambda m: m["shots"][0].update(products=["ghost"]))
    with pytest.raises(ValueError, match="invalid"):
        vault.update_manifest(tmp_path, lambda m: m["shots"][0].update(location="ghost"))
    with pytest.raises(ValueError, match="invalid"):
        vault.update_manifest(tmp_path, lambda m: m["shots"][0].update(characters=["ghost"]))
    with pytest.raises(FileNotFoundError):
        vault.update_manifest(tmp_path / "empty", lambda m: None)


# --------------------------------------------------------------------------- cast tools


def test_cast_create_registers_receipts_and_hands_off_missing_views(tmp_path: Path) -> None:
    plates = _plates(tmp_path)
    res = _create(tmp_path / "p", front=plates["front"])
    assert res["ok"] and res["missing_views"] == ["three_quarter", "profile"]
    assert (tmp_path / "p" / res["handoff_prompts"]).is_file()
    assert "plain neutral grey" in (tmp_path / "p" / res["handoff_prompts"]).read_text()
    state = read_json(tmp_path / "p" / "state.json")
    receipt = state["receipts"]["cast_hero_front"]
    assert receipt["stage"] == "cast" and receipt["sha256"] == sha256_file(tmp_path / "p" / "cast" / "hero_front.png")
    assert read_json(tmp_path / "p" / "faceless.manifest.json")["asset_vault"]["characters"][0]["approved"] is False
    with pytest.raises(StudioError):
        studio_tools.studio_cast_create(project_dir=str(tmp_path / "p"), cid="hero", name="H", identity_block="  ")


def test_cast_approve_needs_views_then_a_human_when_no_face_models(tmp_path: Path) -> None:
    project, plates = tmp_path / "p", _plates(tmp_path)
    _create(project, front=plates["front"])
    with pytest.raises(StudioError) as err:
        studio_tools.studio_cast_approve(project_dir=str(project), cid="hero")
    assert err.value.failure.code == "views_incomplete"
    _create(project, three_quarter=plates["three_quarter"], profile=plates["profile"])
    with pytest.raises(StudioError) as err:
        studio_tools.studio_cast_approve(project_dir=str(project), cid="hero")
    assert err.value.failure.code == "identity_unconfirmed"
    ok = studio_tools.studio_cast_approve(project_dir=str(project), cid="hero", human_confirmed=True)
    assert ok["approved"] and ok["method"] == "human" and ok["identity_check"]["verdict"] == "unavailable"
    assert vault.character(project, "hero")["approved"] is True
    assert set(vault.anchors(project)["hero"]) == {f"cast/hero_{s}.png" for s in SLOTS}


def test_cast_approve_with_the_face_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, plates = tmp_path / "p", _sized_plates(tmp_path)
    _create(project, **plates)
    same = (1.0, 0.0, 0.0, 0.0)
    _patch_identity(monkeypatch, FakeBackend({101: same, 102: same, 103: (0.9, 0.1, 0.0, 0.0)}))
    ok = studio_tools.studio_cast_approve(project_dir=str(project), cid="hero")
    assert ok["method"] == "sface" and ok["identity_check"]["verdict"] == "agree"
    assert read_json(project / "faceless.manifest.json")["asset_vault"]["characters"][0]["approval"]["method"] == "sface"

    _create(project, **plates)  # editing resets approval
    assert vault.character(project, "hero")["approved"] is False
    _patch_identity(monkeypatch, FakeBackend({101: same, 102: (0.0, 1.0, 0.0, 0.0), 103: same}))
    with pytest.raises(StudioError, match="same person"):
        studio_tools.studio_cast_approve(project_dir=str(project), cid="hero")
    assert studio_tools.studio_cast_approve(project_dir=str(project), cid="hero", human_confirmed=True)["method"] == "human"

    _patch_identity(monkeypatch, FakeBackend({101: same, 102: same}))  # no face in the third view
    with pytest.raises(StudioError, match="could not read"):
        studio_tools.studio_cast_approve(project_dir=str(project), cid="hero")


def test_cast_generate_uses_google_media_with_turnaround_then_plates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_generate(**kw: Any) -> dict[str, Any]:
        calls.append(kw)
        make_textured_png(Path(kw["out_path"]), "#808080", "#D4A359")
        return {"ok": True, "path": str(kw["out_path"])}

    fake = types.ModuleType("antigravity_studio.google_media")
    fake.generate_image = fake_generate  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "antigravity_studio.google_media", fake)
    from antigravity_studio import lanes, production_common

    monkeypatch.setattr(production_common, "decide_route", lambda stage, **kw: lanes.RouteDecision(
        stage, "K", lanes.DEFAULT_IMAGE_MODEL, "test key"))  # review MEDIUM 17: generation follows the lane router
    res = _create(tmp_path / "p", generate=True)
    assert res["missing_views"] == [] and len(calls) == 4 and {c["model"] for c in calls} == {lanes.DEFAULT_IMAGE_MODEL}
    assert calls[0]["reference_paths"] == [] and "turnaround" in calls[0]["prompt"].lower()
    assert all("grey" in c["prompt"] for c in calls)
    assert [Path(p).name for p in calls[1]["reference_paths"]] == ["hero_turnaround.png"]
    assert read_json(tmp_path / "p" / "state.json")["receipts"]["cast_hero_sheet"]["stage"] == "cast"

    fake.generate_image = lambda **kw: {"ok": False}  # type: ignore[attr-defined]
    with pytest.raises(StudioError, match="could not be generated"):
        _create(tmp_path / "q", generate=True)


# --------------------------------------------------------------------------- products, locations, bible


def test_product_location_bible_and_asset_approval(tmp_path: Path) -> None:
    project = tmp_path / "p"
    img = tmp_path / "img.png"
    make_textured_png(img, "#202020", "#AA5533")
    prod = studio_tools.studio_product_create(
        project_dir=str(project), pid="bottle", name="Bottle", logo_text_exact="AQUA", brand_colors_hex=["#112233"],
        geometry_invariants=["tall neck"], watch_box=["0.1", "0.2", "0.3", "0.4"], front=str(img), in_hand=str(img))
    assert prod["missing_views"] == ["three_quarter", "back", "detail_macro"]
    assert vault.product(project, "bottle")["watch_box"] == [0.1, 0.2, 0.3, 0.4]
    for bad in (["1", "2"], ["a", "b", "c", "d"], ["nan", "1", "2", "3"]):
        with pytest.raises(StudioError):
            studio_tools.studio_product_create(project_dir=str(project), pid="bottle", name="B", watch_box=bad)
    studio_tools.studio_product_create(project_dir=str(project), pid="bottle", name="Bottle", turnaround_sheet=str(img))
    assert vault.product(project, "bottle")["watch_box"] is None

    loc = studio_tools.studio_location_create(project_dir=str(project), lid="dam", name="Dam", description="Concrete dam",
                                              landmarks=["spillway"], plates=[str(img)])
    assert loc["plates"] == ["locations/dam_1.png"]
    assert studio_tools.studio_location_create(project_dir=str(project), lid="shed", name="Shed", description="x")["plates"] == []

    with pytest.raises(StudioError, match="#RRGGBB"):
        studio_tools.studio_bible_create(project_dir=str(project), text="t", palette=["red"])
    bible = studio_tools.studio_bible_create(project_dir=str(project), text="Warm film look", palette=["#112233"],
                                             lens="35mm", lighting="soft", plates=[str(img)])
    assert bible["style_bible"]["plates"] == ["bible/plate_1.png"]

    for kind, ident in (("product", "bottle"), ("location", "dam"), ("bible", "style")):
        assert studio_tools.studio_asset_approve(project_dir=str(project), kind=kind, ident=ident)["approved"]
    with pytest.raises(StudioError, match="no verified images"):
        studio_tools.studio_asset_approve(project_dir=str(project), kind="location", ident="shed")
    with pytest.raises(StudioError, match="kind must be"):
        studio_tools.studio_asset_approve(project_dir=str(project), kind="prop", ident="x")
    assert vault.style_bible(project)["approved"] is True


def test_shot_refs_identity_block_and_exclusions(tmp_path: Path) -> None:
    project, plates = tmp_path / "p", _plates(tmp_path)
    img = tmp_path / "img.png"
    make_textured_png(img, "#202020", "#AA5533")
    _create(project, **plates)
    studio_tools.studio_cast_approve(project_dir=str(project), cid="hero", human_confirmed=True)
    studio_tools.studio_product_create(project_dir=str(project), pid="bottle", name="Bottle", logo_text_exact="AQUA",
                                       geometry_invariants=["tall neck"], front=str(img))
    studio_tools.studio_location_create(project_dir=str(project), lid="dam", name="Dam", description="Concrete dam",
                                        landmarks=["spillway"], plates=[str(img)])
    studio_tools.studio_asset_approve(project_dir=str(project), kind="location", ident="dam")
    studio_tools.studio_bible_create(project_dir=str(project), text="look", plates=[str(img)])

    def add_beat(m: dict[str, Any]) -> None:
        m["beats"] = [{"id": "b1", "order": 1, "narration": "n", "motion": "static_drift", "hero": False,
                       "characters": ["hero", "ghost"], "products": ["bottle"], "location": "dam"}]

    vault.update_manifest(project, add_beat)
    refs = vault.shot_refs(project, "b1")
    assert refs["characters"]["hero"] == [f"cast/hero_{s}.png" for s in SLOTS]
    assert refs["locations"] == ["locations/dam_1.png"] and refs["products"] == [] and refs["style"] == []
    reasons = {(e["owner"], e["reason"]) for e in refs["excluded"]}
    assert ("ghost", "unknown character") in reasons and ("bottle", "not approved") in reasons
    block = vault.identity_block(project, "b1")
    assert "HERO: Tall, scar over left brow" in block and 'exactly: "AQUA"' in block and "Concrete dam" in block
    studio_tools.studio_asset_approve(project_dir=str(project), kind="product", ident="bottle")
    studio_tools.studio_asset_approve(project_dir=str(project), kind="bible")
    refs = vault.shot_refs(project, "b1")
    assert refs["products"] == ["products/bottle_front.png"] and refs["style"] == ["bible/plate_1.png"]


def test_shot_refs_excludes_unapproved_location_and_unknown_place(tmp_path: Path) -> None:
    project = tmp_path / "p"
    img = tmp_path / "img.png"
    make_textured_png(img, "#202020", "#AA5533")
    studio_tools.studio_location_create(project_dir=str(project), lid="dam", name="Dam", description="d", plates=[str(img)])
    vault.update_manifest(project, lambda m: m.update(beats=[{"id": "b1", "order": 1, "narration": "n",
                                                              "motion": "static_drift", "hero": False, "location": "dam"}]))
    assert {"owner": "dam", "path": None, "reason": "not approved"} in vault.shot_refs(project, "b1")["excluded"]


# --------------------------------------------------------------------------- keyframes + takes


def test_keyframes_and_takes(tmp_path: Path) -> None:
    _build_project(tmp_path)
    make_textured_png(tmp_path / "keyframes" / "s6_start.png", "#303030", "#CCAA55")
    kf = vault.record_keyframe(tmp_path, "shot_06", "start", "keyframes/s6_start.png", "candidate")
    assert kf["status"] == "candidate" and kf["candidates"][0]["sha256"] == sha256_file(tmp_path / "keyframes" / "s6_start.png")
    assert vault.record_keyframe(tmp_path, "shot_06", "start", "keyframes/s6_start.png", "approved")["status"] == "approved"
    assert read_json(tmp_path / "state.json")["receipts"]["kf_shot_06_start"]["stage"] == "keyframe"
    for bad in (("middle", "approved"), ("start", "great")):
        with pytest.raises(ValueError):
            vault.record_keyframe(tmp_path, "shot_06", bad[0], "keyframes/s6_start.png", bad[1])

    shutil_src = tmp_path / "shots" / "shot_06.mp4"
    original = shutil_src.read_bytes()
    take = tmp_path / "shots" / "shot_06_t1.mp4"
    take.write_bytes(original + b"\0")
    with pytest.raises(ValueError):
        vault.record_take(tmp_path, "shot_06", {"id": "t1"})
    with pytest.raises(FileNotFoundError):
        vault.record_take(tmp_path, "shot_06", {"id": "t1", "path": "shots/missing.mp4"})
    rec = vault.record_take(tmp_path, "shot_06", {"id": "t1", "path": "shots/shot_06_t1.mp4", "lane": "K", "model": "m"})
    assert rec["sha256"] == sha256_file(take) and rec["created_at"] and rec["chosen"] is False
    with pytest.raises(ValueError, match="already exists"):
        vault.record_take(tmp_path, "shot_06", {"id": "t1", "path": "shots/shot_06_t1.mp4"})
    with pytest.raises(KeyError):
        vault.choose_take(tmp_path, "shot_06", "nope")

    for _ in range(4):  # more picks than the bounded retry cap: a human choice restarts it
        chosen = vault.choose_take(tmp_path, "shot_06", "t1")
    assert chosen["chosen"] is True and shutil_src.read_bytes() == original + b"\0"
    receipt = read_json(tmp_path / "state.json")["receipts"]["shot_06"]
    assert receipt["sha256"] == sha256_file(shutil_src)
    take.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        vault.choose_take(tmp_path, "shot_06", "t1")


def test_stage_hooks_and_misc(tmp_path: Path) -> None:
    project, plates = tmp_path / "p", _plates(tmp_path)
    stage_graph.set_state(project, "cast", "approved")
    stage_graph.set_state(project, "keyframes", "approved")
    _create(project, **plates)  # an edit to cast marks keyframes stale
    graph = stage_graph.load_graph(project)["nodes"]
    assert graph["cast"]["state"] == "needs_approval" and graph["keyframes"]["state"] == "stale"
    studio_tools.studio_cast_approve(project_dir=str(project), cid="hero", human_confirmed=True)
    assert stage_graph.load_graph(project)["nodes"]["cast"]["state"] == "needs_approval"  # director mode: human approves node


def test_upgrade_is_pure_and_idempotent() -> None:
    raw = _mini_manifest()
    before = copy.deepcopy(raw)
    once = vault.upgrade_manifest(raw)
    assert raw == before and vault.upgrade_manifest(once) == once


def test_manifest_file_is_none_for_empty_project(tmp_path: Path) -> None:
    assert vault.manifest_file(tmp_path) is None
