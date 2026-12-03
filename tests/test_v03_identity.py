"""WS4: face identity math, judging and fail-closed behaviour with synthetic vectors and fake backends."""

from __future__ import annotations

import math
import os
import random
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from antigravity_studio import identity as idn
from antigravity_studio.hashing import sha256_file
from antigravity_studio.identity import Calibration, FaceEmbedding, FaceIdentity

DIM = 8


def unit(i: int) -> tuple[float, ...]:
    return tuple(1.0 if k == i else 0.0 for k in range(DIM))


def noisy(base: tuple[float, ...], seed: int, scale: float = 0.1) -> tuple[float, ...]:
    rng = random.Random(seed)
    return tuple(b + rng.gauss(0, scale) for b in base)


ANCHORS = {"a": [unit(0)], "b": [unit(1)]}
CAL = Calibration(tau=0.5, delta=0.1, far=0.0, recall=1.0, n_pos=20, n_neg=20)


def face(vec: tuple[float, ...], size: float = 80.0, score: float = 0.99) -> FaceEmbedding:
    return FaceEmbedding(box=(10.0, 10.0, size, size), score=score, vector=vec)


# --- cosine and scores ---------------------------------------------------------------------------
def test_cosine_formula() -> None:
    assert idn.cosine(unit(0), unit(0)) == pytest.approx(1.0)
    assert idn.cosine(unit(0), unit(1)) == pytest.approx(0.0)
    assert idn.cosine((1, 1), (1, 0)) == pytest.approx(1 / math.sqrt(2))
    assert idn.cosine((2, 0), (-5, 0)) == pytest.approx(-1.0)  # scale invariant
    assert idn.cosine((0, 0), (1, 1)) == 0.0
    with pytest.raises(ValueError):
        idn.cosine((1, 2), (1, 2, 3))


def test_character_score_is_max_over_anchors() -> None:
    anchors = [unit(1), (1.0, 1.0, 0, 0, 0, 0, 0, 0)]
    assert idn.character_score(unit(0), anchors) == pytest.approx(1 / math.sqrt(2))
    assert idn.character_score(unit(0), []) is None


def test_margin_over_rivals() -> None:
    scores = {"a": 0.9, "b": 0.3, "c": None}
    assert idn.margin_over_rivals(scores, "a") == pytest.approx(0.6)
    assert idn.margin_over_rivals({"a": 0.7}, "a") is None  # no rival: the margin is undefined
    assert idn.margin_over_rivals({"a": 0.7, "b": None}, "a") is None
    with pytest.raises(ValueError):
        idn.margin_over_rivals(scores, "c")


# --- calibration -------------------------------------------------------------------------------------
def _samples(n: int, base: tuple[float, ...], claimed: str = "a", seed: int = 0, scale: float = 0.1):
    return [(claimed, noisy(base, seed + i, scale), ANCHORS) for i in range(n)]


def test_calibrate_separable_gives_zero_far_full_recall() -> None:
    pos = _samples(25, unit(0))
    neg = _samples(25, unit(2), seed=100)  # a stranger, orthogonal to both cast members
    cal = idn.calibrate(pos, neg)
    assert cal.far == 0.0 and cal.recall == 1.0 and cal.calibrated_ok
    assert (cal.n_pos, cal.n_neg) == (25, 25)
    neg_scores = [idn.character_score(v, a["a"]) for _, v, a in neg]
    assert cal.tau > max(s for s in neg_scores if s is not None) or cal.delta > 0
    for _, vec, anchors in neg:  # no negative is accepted under the chosen thresholds
        scores = idn.all_scores(vec, anchors)
        assert not idn._passes(scores["a"], idn.margin_over_rivals(scores, "a"), cal.tau, cal.delta)


def test_calibrate_tau_is_smallest_with_zero_far() -> None:
    pos = _samples(20, unit(0), scale=0.05)
    neg = _samples(20, unit(2), seed=500, scale=0.05)
    cal = idn.calibrate(pos, neg)
    lower = Calibration(cal.tau - 0.01, cal.delta, 0, 1, 20, 20)
    accepted = 0
    for _, vec, anchors in neg:
        s = idn.all_scores(vec, anchors)
        accepted += idn._passes(s["a"], idn.margin_over_rivals(s, "a"), lower.tau, lower.delta)
    assert accepted > 0 or cal.tau <= min(idn.character_score(v, ANCHORS["a"]) for _, v, _ in pos)


def test_calibrate_overlap_reports_reduced_recall_and_zero_far() -> None:
    pos = _samples(20, unit(0), scale=0.05)
    # five negatives look just like the claimed character: recall must drop, far must stay 0
    close = [("a", noisy(unit(0), 900 + i, 0.05), ANCHORS) for i in range(5)]
    neg = _samples(15, unit(2), seed=700) + close
    cal = idn.calibrate(pos, neg)
    assert cal.far == 0.0
    assert cal.recall < 1.0 and not cal.calibrated_ok


def test_calibrate_inseparable_accepts_nothing() -> None:
    pos = _samples(20, unit(0), seed=3)
    neg = [("a", v, a) for _, v, a in pos]  # identical to the positives
    cal = idn.calibrate(pos, neg)
    assert cal.far == 0.0 and cal.recall == 0.0 and not cal.calibrated_ok


def test_calibrate_refuses_small_samples_and_missing_anchors() -> None:
    pos, neg = _samples(20, unit(0)), _samples(20, unit(2), seed=9)
    with pytest.raises(ValueError, match=">= 20"):
        idn.calibrate(pos[:19], neg)
    with pytest.raises(ValueError, match=">= 20"):
        idn.calibrate(pos, neg[:19])
    bad = [("zzz", v, a) for _, v, a in pos]
    with pytest.raises(ValueError, match="no anchors"):
        idn.calibrate(bad, neg)


def test_calibration_dict_roundtrip() -> None:
    raw = CAL.to_dict()
    assert raw["calibrated_ok"] is True
    assert Calibration.from_dict(raw) == CAL
    with pytest.raises(ValueError, match="malformed"):
        Calibration.from_dict({"tau": 1})
    assert not Calibration(0.5, 0.1, 0.0, 0.9, 20, 20).calibrated_ok
    assert not Calibration(0.5, 0.1, 0.05, 1.0, 20, 20).calibrated_ok


# --- judge_embeddings ------------------------------------------------------------------------------------
def test_uncalibrated_is_unscorable_but_reports_scores() -> None:
    res = idn.judge_embeddings([face(unit(0))], ["a"], ANCHORS, None)
    assert res["status"] == "UNSCORABLE" and "uncalibrated: run identity calibrate" in res["reason"]
    assert res["characters"]["a"]["score"] == pytest.approx(1.0)
    assert res["calibration"] is None


def test_pass_and_fail_on_tau_and_delta() -> None:
    assert idn.judge_embeddings([face(unit(0))], ["a"], ANCHORS, CAL)["status"] == "PASS"
    low = idn.judge_embeddings([face(unit(2))], ["a"], ANCHORS, CAL)
    assert low["status"] == "FAIL" and "tau" in low["characters"]["a"]["reason"]
    close = (1.0, 0.9, 0, 0, 0, 0, 0, 0)  # cos to a 0.74, to b 0.67
    near = idn.judge_embeddings([face(close)], ["a"], ANCHORS, Calibration(0.5, 0.2, 0.0, 1.0, 20, 20))
    assert near["status"] == "FAIL" and "delta" in near["characters"]["a"]["reason"]


def test_small_or_low_score_faces_are_unscorable() -> None:
    small = idn.judge_embeddings([face(unit(0), size=39.0)], ["a"], ANCHORS, CAL)
    assert small["status"] == "UNSCORABLE" and len(small["unusable_faces"]) == 1
    weak = idn.judge_embeddings([face(unit(0), score=0.89)], ["a"], ANCHORS, CAL)
    assert weak["status"] == "UNSCORABLE"
    edge = idn.judge_embeddings([face(unit(0), size=40.0, score=0.9)], ["a"], ANCHORS, CAL)
    assert edge["status"] == "PASS"


def test_missing_face_is_unscorable_not_fail() -> None:
    res = idn.judge_embeddings([], ["a"], ANCHORS, CAL)
    assert res["status"] == "UNSCORABLE" and "human" in res["characters"]["a"]["reason"]
    one_of_two = idn.judge_embeddings([face(unit(0))], ["a", "b"], ANCHORS, CAL)
    assert one_of_two["characters"]["a"]["status"] == "PASS"
    assert one_of_two["characters"]["b"]["status"] == "UNSCORABLE" and one_of_two["status"] == "UNSCORABLE"


def test_fail_beats_unscorable() -> None:
    res = idn.judge_embeddings([face(unit(2))], ["a", "b"], ANCHORS, CAL)  # a: wrong face, b: absent
    assert res["status"] == "FAIL"


def test_one_to_one_greedy_assignment_handles_swapped_positions() -> None:
    res = idn.judge_embeddings([face(unit(1)), face(unit(0))], ["a", "b"], ANCHORS, CAL)
    assert res["status"] == "PASS"
    assert res["characters"]["a"]["face_index"] == 1 and res["characters"]["b"]["face_index"] == 0


def test_extra_face_matching_cast_member_fails() -> None:
    res = idn.judge_embeddings([face(unit(0)), face(unit(1))], ["a"], ANCHORS, CAL)
    assert res["status"] == "FAIL" and "cast swap/extra face" in res["reason"]
    assert res["extra_faces"][0]["flagged"] is True and res["extra_faces"][0]["best_match"] == "b"


def test_unrelated_extra_face_is_ignored() -> None:
    res = idn.judge_embeddings([face(unit(0)), face(unit(5))], ["a"], ANCHORS, CAL)
    assert res["status"] == "PASS" and res["extra_faces"][0]["flagged"] is False


def test_empty_cast_and_missing_anchors() -> None:
    assert idn.judge_embeddings([face(unit(0))], [], ANCHORS, CAL)["status"] == "UNSCORABLE"
    res = idn.judge_embeddings([face(unit(5))], ["ghost"], ANCHORS, CAL)
    assert res["status"] == "UNSCORABLE" and "no anchor" in res["characters"]["ghost"]["reason"]
    swap = idn.judge_embeddings([face(unit(0))], ["ghost"], ANCHORS, CAL)  # face is a known cast member
    assert swap["status"] == "FAIL"
    assert idn.judge_embeddings([face(unit(0))], ["a", "a"], ANCHORS, CAL)["status"] == "PASS"  # duplicates collapsed


def test_extra_face_with_single_anchorless_universe() -> None:
    res = idn.judge_embeddings([face(unit(0)), face(unit(3))], ["a"], {"a": [unit(0)]}, CAL)
    assert res["status"] == "PASS"


# --- FaceIdentity + fakes ------------------------------------------------------------------------------------
class FakeBackend:
    def __init__(self, faces: list[FaceEmbedding] | Exception) -> None:
        self.faces = faces

    def embed(self, img: Image.Image) -> list[FaceEmbedding]:
        if isinstance(self.faces, Exception):
            raise self.faces
        return self.faces


def test_face_identity_with_injected_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGSTUDIO_YUNET_MODEL", raising=False)
    monkeypatch.delenv("AGSTUDIO_SFACE_MODEL", raising=False)
    fid = FaceIdentity(backend=FakeBackend([face(unit(0))]))
    assert fid.available and fid.unavailable_reason is None
    res = fid.judge_face(Image.new("RGB", (64, 64)), ["a"], ANCHORS, CAL)
    assert res["status"] == "PASS" and res["models"]["detector"]["sha256"] is None
    assert [f.score for f in fid.embed_faces(Image.new("RGB", (8, 8)))] == [0.99]


def test_backend_error_fails_closed() -> None:
    fid = FaceIdentity(backend=FakeBackend(RuntimeError("boom")))
    res = fid.judge_face(Image.new("RGB", (8, 8)), ["a"], ANCHORS, CAL)
    assert res["status"] == "UNSCORABLE" and "boom" in res["reason"]


def _model_files(tmp_path: Path) -> tuple[Path, Path]:
    yunet, sface = tmp_path / "face_detection_yunet_2023mar.onnx", tmp_path / "face_recognition_sface_2021dec.onnx"
    yunet.write_bytes(b"yunet")
    sface.write_bytes(b"sface")
    return yunet, sface


def test_cv2_missing_is_unscorable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(idn, "cv2", None)
    yunet, sface = _model_files(tmp_path)
    fid = FaceIdentity(yunet, sface)
    assert not fid.available and "opencv" in fid.unavailable_reason
    res = fid.judge_face(Image.new("RGB", (64, 64)), ["a"], ANCHORS, CAL)
    assert res["status"] == "UNSCORABLE" and "opencv" in res["reason"]
    with pytest.raises(idn.IdentityUnavailable):
        fid.embed_faces(Image.new("RGB", (8, 8)))


def test_missing_model_files_are_unscorable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(idn, "cv2", SimpleNamespace())
    monkeypatch.delenv(idn.ENV_YUNET, raising=False)
    monkeypatch.delenv(idn.ENV_SFACE, raising=False)
    res = FaceIdentity().judge_face(Image.new("RGB", (8, 8)), ["a"], ANCHORS, CAL)
    assert res["status"] == "UNSCORABLE" and "YuNet" in res["reason"]
    yunet, _ = _model_files(tmp_path)
    res = FaceIdentity(yunet, tmp_path / "nope.onnx").judge_face(Image.new("RGB", (8, 8)), ["a"], ANCHORS, CAL)
    assert "SFace" in res["reason"] and res["models"]["recognizer"] == {"file": "nope.onnx", "sha256": None}


def test_env_paths_and_model_hashes_recorded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    yunet, sface = _model_files(tmp_path)
    monkeypatch.setenv(idn.ENV_YUNET, str(yunet))
    monkeypatch.setenv(idn.ENV_SFACE, str(sface))
    fid = FaceIdentity()
    assert fid.models["detector"] == {"file": yunet.name, "sha256": sha256_file(yunet)}
    assert fid.models["recognizer"] == {"file": sface.name, "sha256": sha256_file(sface)}


class _FakeDetector:
    def __init__(self, rows: object) -> None:
        self.rows, self.sizes = rows, []

    def setInputSize(self, size: tuple[int, int]) -> None:
        self.sizes.append(size)

    def detect(self, img: object) -> tuple[int, object]:
        return 1, self.rows


class _FakeRecognizer:
    def alignCrop(self, img: object, row: object) -> object:
        return img

    def feature(self, aligned: object):
        import numpy as np

        return np.array([[3.0, 4.0, 0.0]])


def _fake_cv2(rows: object, log: list, *, with_logging: bool = True) -> SimpleNamespace:
    detector = _FakeDetector(rows)

    def create_detector(path: str, cfg: str, size: tuple[int, int], score: float, nms: float, top_k: int):
        log.append(("detector", Path(path).name, size, score, nms, top_k))
        return detector

    def create_recognizer(path: str, cfg: str):
        log.append(("recognizer", Path(path).name))
        return _FakeRecognizer()

    ns = SimpleNamespace(
        FaceDetectorYN=SimpleNamespace(create=create_detector),
        FaceRecognizerSF=SimpleNamespace(create=create_recognizer),
        detector=detector,
    )
    if with_logging:
        ns.utils = SimpleNamespace(logging=SimpleNamespace(
            LOG_LEVEL_ERROR=2, setLogLevel=lambda level: log.append(("loglevel", level))))
    return ns


def test_cv_backend_with_fake_opencv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import numpy as np

    row = np.array([[10, 12, 60, 70, *([1.0] * 10), 0.97]], dtype="float32")
    log: list = []
    fake = _fake_cv2(row, log)
    monkeypatch.setattr(idn, "cv2", fake)
    yunet, sface = _model_files(tmp_path)
    fid = FaceIdentity(yunet, sface)
    assert fid.available
    faces = fid.embed_faces(Image.new("RGB", (200, 100)))
    assert len(faces) == 1 and faces[0].vector == (3.0, 4.0, 0.0)
    assert faces[0].box == (10.0, 12.0, 60.0, 70.0) and faces[0].score == pytest.approx(0.97, abs=1e-6)
    assert ("loglevel", 2) in log  # OpenCV warnings silenced before the models load
    assert ("detector", yunet.name, (200, 100), 0.9, 0.3, 5000) in log
    fid.embed_faces(Image.new("RGB", (300, 150)))
    assert fake.detector.sizes == [(200, 100), (300, 150)]  # input size set per image
    assert sum(1 for e in log if e[0] == "detector") == 1  # models loaded once


def test_cv_backend_no_faces_and_missing_logging_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = _fake_cv2(None, [], with_logging=False)
    monkeypatch.setattr(idn, "cv2", fake)
    yunet, sface = _model_files(tmp_path)
    fid = FaceIdentity(yunet, sface)
    assert fid.embed_faces(Image.new("RGB", (64, 64))) == []
    assert fid.judge_face(Image.new("RGB", (64, 64)), ["a"], ANCHORS, CAL)["status"] == "UNSCORABLE"


@pytest.mark.skipif(
    not (os.environ.get(idn.ENV_YUNET) and os.environ.get(idn.ENV_SFACE) and idn.cv2 is not None),
    reason="set AGSTUDIO_YUNET_MODEL and AGSTUDIO_SFACE_MODEL to run the real-model test",
)
def test_real_models_blank_image_has_no_faces() -> None:  # pragma: no cover - optional integration
    fid = FaceIdentity()
    assert fid.available
    assert fid.embed_faces(Image.new("RGB", (320, 240), (90, 90, 90))) == []


# --- lead safety additions (3 Dec) ----------------------------------------------------------------
def _blend(a: tuple[float, ...], b: tuple[float, ...], w: float) -> tuple[float, ...]:
    return tuple(w * x + (1 - w) * y for x, y in zip(a, b, strict=True))


def test_calibration_never_goes_below_tau_floor() -> None:
    # Separable data whose naive optimum would be a very low tau.
    pos = [("a", _blend(unit(0), unit(2), 0.2), ANCHORS) for _ in range(20)]  # weak but true matches
    neg = [("a", unit(3), ANCHORS) for _ in range(20)]  # strangers: cosine 0 to everyone
    cal = idn.calibrate(pos, neg)
    assert cal.tau >= idn.TAU_FLOOR


def test_hand_lowered_tau_is_clamped_to_floor() -> None:
    low = Calibration(tau=0.05, delta=0.0, far=0.0, recall=1.0, n_pos=20, n_neg=20)
    weak_match = _blend(unit(0), unit(2), 0.25)  # cosine to anchor a ~0.32 < floor
    out = idn.judge_embeddings([face(weak_match)], ["a"], {"a": [unit(0)]}, low)
    assert out["characters"]["a"]["status"] == "FAIL"


def test_weak_calibration_never_passes() -> None:
    weak = Calibration(tau=0.5, delta=0.1, far=0.0, recall=0.80, n_pos=20, n_neg=20)
    out = idn.judge_embeddings([face(unit(0))], ["a"], ANCHORS, weak)
    assert out["characters"]["a"]["status"] == "UNSCORABLE"
    assert out["status"] == "UNSCORABLE"


# --- multi-scale detection merge (live finding 3 Dec: YuNet misses close-ups at full size) -------
def test_merge_detections_maps_back_to_full_size_and_drops_duplicates():
    from antigravity_studio.identity import merge_detections

    face_native = [100.0, 100.0, 50.0, 50.0] + [110.0, 120.0] * 5 + [0.91]
    same_face_half = [50.0, 50.0, 25.0, 25.0] + [55.0, 60.0] * 5 + [0.95]  # detected at scale 0.5
    other_face_half = [300.0, 300.0, 40.0, 40.0] + [310.0, 320.0] * 5 + [0.93]
    rows = merge_detections([(1.0, [face_native]), (0.5, [same_face_half, other_face_half])])
    assert len(rows) == 2
    best = rows[0]
    assert best[14] == 0.95  # the higher-scoring copy of the duplicate face wins
    assert best[:4] == [100.0, 100.0, 50.0, 50.0]  # mapped back to full resolution
    assert rows[1][:4] == [600.0, 600.0, 80.0, 80.0]


def test_merge_detections_empty_and_iou_edge():
    from antigravity_studio.identity import _iou, merge_detections

    assert merge_detections([(1.0, []), (0.5, [])]) == []
    assert _iou([0, 0, 0, 0], [0, 0, 0, 0]) == 0.0
    assert _iou([0, 0, 10, 10], [20, 20, 10, 10]) == 0.0


def test_single_character_calibration_raises_tau_not_a_hidden_delta() -> None:
    """Live E2E finding (3 Dec): one character + a look-alike negative gave tau=0.363 but delta=1.45."""
    solo = {"a": [unit(0)]}
    pos = [("a", noisy(unit(0), i, 0.05), solo) for i in range(20)]
    look = [("a", noisy(unit(0), 900 + i, 0.6), solo) for i in range(3)]  # close-ish strangers
    neg = [("a", noisy(unit(2), 300 + i, 0.05), solo) for i in range(17)] + look
    cal = idn.calibrate(pos, neg)
    worst_neg = max(idn.character_score(v, solo["a"]) for _, v, _ in neg)
    assert cal.delta == idn.DELTA_FLOOR
    assert cal.tau > worst_neg or cal.tau == idn.TAU_FLOOR and worst_neg < idn.TAU_FLOOR
    assert cal.far == 0.0
    res = idn.judge_embeddings([face(unit(0))], ["a"], solo, Calibration(cal.tau, cal.delta, 0.0, 1.0, 20, 20))
    char = res["characters"]["a"]
    assert char["status"] == "PASS" and char["margin"] is None and "no rival character" in char["reason"]



def test_merge_detections_unscales_each_axis_on_its_own():
    """Review LOW 24: a 1001x700 frame resized to 640x448 has different x and y scales."""
    from antigravity_studio.identity import merge_detections

    sx, sy = 640 / 1001, 448 / 700
    row = [64.0, 44.8, 64.0, 44.8] + [64.0, 44.8] * 5 + [0.9]
    (mapped,) = merge_detections([((sx, sy), [row])])
    assert mapped[0] == pytest.approx(64 / sx) and mapped[1] == pytest.approx(44.8 / sy)
    assert mapped[2] == pytest.approx(64 / sx) and mapped[3] == pytest.approx(44.8 / sy)
