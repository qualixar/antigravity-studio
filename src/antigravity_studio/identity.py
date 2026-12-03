"""Face identity judging with YuNet + SFace (OpenCV), fail-closed.

OpenCV is optional at import. When it or the model files are missing, every judgement is UNSCORABLE
with a reason and never PASS. All decision math (cosine, margins, calibration) is pure Python so it is
testable with synthetic vectors. Nothing here prints to stdout (stdout is the MCP JSON-RPC stream).

Thresholds come from `calibrate()` over labelled positives and negatives; without a Calibration every
face is UNSCORABLE ("uncalibrated"). The constants below are heuristic defaults, recalibrate in pilot.
"""

from __future__ import annotations

import contextlib
import math
import os
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from PIL import Image

from antigravity_studio.hashing import sha256_file

try:  # OpenCV is optional: without it every judgement is UNSCORABLE.
    import cv2
except ImportError:  # pragma: no cover - exercised by monkeypatching the module attribute
    cv2 = None  # type: ignore[assignment]

# Heuristic default, recalibrate in pilot.
MIN_FACE_PX = 40  # faces with a shorter side than this are UNSCORABLE
MIN_DETECTOR_SCORE = 0.9
MIN_CALIBRATION_SAMPLES = 20  # per class (positives and negatives)
CALIBRATION_RECALL_MIN = 0.95
DELTA_FLOOR = 0.0  # smallest allowed margin over the best rival character
# With a single-character cast there is no rival, so the margin is undefined (None) and only tau applies.
# Lead fix 3 Dec (live E2E): the old "rival = -1" rule turned delta into a hidden second threshold.
THRESHOLD_EPS = 1e-6
# Lead safety floor (3 Dec): OpenCV's published SFace same-person cosine threshold
# (opencv/samples/dnn/face_detect.py). Calibration may only raise tau above it, never lower it.
TAU_FLOOR = 0.363
WEAK_CALIBRATION_REASON = "calibration did not reach 0 false accepts and 95% recall: a human must check"
# Detector settings verified on real faces: score threshold, NMS threshold, top-K.
DETECTOR_SCORE_THRESHOLD = 0.9
DETECTOR_NMS_THRESHOLD = 0.3
DETECTOR_TOP_K = 5000
# Live finding (3 Dec): YuNet misses close-up faces at full 1024 px (6 of 22 real portraits), yet finds
# them at 640 px. Detection runs at these long-side sizes (None = native) and the results are merged,
# so both a close-up and a small face in a wide shot are found. Cropping always uses full resolution.
DETECTION_SIDES: tuple[int | None, ...] = (None, 640, 320)
DUPLICATE_IOU = 0.5
ENV_YUNET = "AGSTUDIO_YUNET_MODEL"
ENV_SFACE = "AGSTUDIO_SFACE_MODEL"
UNCALIBRATED_REASON = "uncalibrated: run identity calibrate"

Vector = Sequence[float]


class IdentityUnavailable(RuntimeError):
    """OpenCV or a model file is missing; judgements must be UNSCORABLE."""


@dataclass(frozen=True)
class FaceEmbedding:
    box: tuple[float, float, float, float]  # x, y, w, h in pixels
    score: float
    vector: tuple[float, ...]


@dataclass(frozen=True)
class Calibration:
    tau: float
    delta: float
    far: float
    recall: float
    n_pos: int
    n_neg: int

    @property
    def calibrated_ok(self) -> bool:
        return self.far == 0.0 and self.recall >= CALIBRATION_RECALL_MIN

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "calibrated_ok": self.calibrated_ok}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Calibration:
        try:
            return cls(float(raw["tau"]), float(raw["delta"]), float(raw["far"]), float(raw["recall"]),
                       int(raw["n_pos"]), int(raw["n_neg"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"malformed calibration: {exc}") from exc


class FaceBackend(Protocol):
    def embed(self, img: Image.Image) -> list[FaceEmbedding]: ...


# --- pure math -----------------------------------------------------------------------------------
def cosine(u: Vector, v: Vector) -> float:
    """s(u,v) = u.v / (|u||v|). A zero vector scores 0.0 (never a match)."""
    if len(u) != len(v):
        raise ValueError(f"embedding length mismatch: {len(u)} vs {len(v)}")
    nu = math.sqrt(sum(x * x for x in u))
    nv = math.sqrt(sum(y * y for y in v))
    if nu == 0.0 or nv == 0.0:
        return 0.0
    return sum(x * y for x, y in zip(u, v, strict=True)) / (nu * nv)


def character_score(vec: Vector, anchors: Sequence[Vector]) -> float | None:
    """S_c(f) = max over the character's anchor embeddings of s(e(f), e(a)); None without anchors."""
    return max((cosine(vec, a) for a in anchors), default=None)


def all_scores(vec: Vector, anchors: dict[str, list[Vector]]) -> dict[str, float | None]:
    return {cid: character_score(vec, vecs) for cid, vecs in anchors.items()}


def margin_over_rivals(scores: dict[str, float | None], cid: str) -> float | None:
    """S_c*(f) - max_{c != c*} S_c(f); None when no other character has anchors (the margin is undefined)."""
    own = scores[cid]
    if own is None:
        raise ValueError(f"no score for '{cid}'")
    rivals = [s for c, s in scores.items() if c != cid and s is not None]
    return own - max(rivals) if rivals else None


def _calibration_points(
    samples: list[tuple[str, Vector, dict[str, list[Vector]]]],
) -> list[tuple[float, float | None]]:
    points = []
    for cid, vec, anchors in samples:
        scores = all_scores(vec, anchors)
        if scores.get(cid) is None:
            raise ValueError(f"calibration sample has no anchors for '{cid}'")
        points.append((scores[cid], margin_over_rivals(scores, cid)))  # type: ignore[arg-type]
    return points


def _passes(score: float, margin: float | None, tau: float, delta: float) -> bool:
    """A face passes when it clears tau and, if it has a rival, the margin delta."""
    return score >= tau and (margin is None or margin >= delta)


def calibrate(
    positives: list[tuple[str, Vector, dict[str, list[Vector]]]],
    negatives: list[tuple[str, Vector, dict[str, list[Vector]]]],
) -> Calibration:
    """Choose (tau, delta): zero false accepts on negatives, maximal recall on positives, smallest tau.

    Each sample is (claimed_character_id, face_vector, anchors_by_character). A positive really is the
    claimed character; a negative is someone else being claimed as that character.
    """
    if len(positives) < MIN_CALIBRATION_SAMPLES or len(negatives) < MIN_CALIBRATION_SAMPLES:
        raise ValueError(
            f"calibration needs >= {MIN_CALIBRATION_SAMPLES} positives and negatives "
            f"(got {len(positives)} / {len(negatives)})")
    pos, neg = _calibration_points(positives), _calibration_points(negatives)
    raw = {s for s, _ in pos + neg} | {s + THRESHOLD_EPS for s, _ in neg} | {1.0 + THRESHOLD_EPS}
    taus = sorted({t for t in raw if t >= TAU_FLOOR} | {TAU_FLOOR})
    best: tuple[float, float, float] | None = None  # (recall, tau, delta)
    for tau in taus:
        blocked = [m for s, m in neg if s >= tau and m is not None]
        delta = max(DELTA_FLOOR, max(blocked) + THRESHOLD_EPS) if blocked else DELTA_FLOOR
        if any(_passes(s, m, tau, delta) for s, m in neg):
            continue  # a negative with no rival can only be stopped by tau, so tau must rise
        recall = sum(1 for s, m in pos if _passes(s, m, tau, delta)) / len(pos)
        if best is None or recall > best[0]:
            best = (recall, tau, delta)
    if best is None:  # unreachable: tau above every score accepts nothing
        raise RuntimeError("calibration search found no threshold")
    recall, tau, delta = best
    return Calibration(tau=round(tau, 6), delta=round(delta, 6), far=0.0, recall=round(recall, 4),
                       n_pos=len(pos), n_neg=len(neg))


# --- judging from embeddings (backend-free) ------------------------------------------------------
def _usable(face: FaceEmbedding) -> bool:
    return min(face.box[2], face.box[3]) >= MIN_FACE_PX and face.score >= MIN_DETECTOR_SCORE


def _face_json(index: int, face: FaceEmbedding) -> dict[str, Any]:
    return {"face_index": index, "box": [round(v, 1) for v in face.box], "detector_score": round(face.score, 3)}


def _assign(
    usable: list[tuple[int, FaceEmbedding]], cast: list[str], anchors: dict[str, list[Vector]]
) -> dict[str, int]:
    """One-to-one greedy assignment of faces to cast ids by descending score."""
    pairs = []
    for order, cid in enumerate(cast):
        for idx, face in usable:
            score = character_score(face.vector, anchors.get(cid, []))
            if score is not None:
                pairs.append((-score, order, idx, cid))
    chosen: dict[str, int] = {}
    taken: set[int] = set()
    for _, _, idx, cid in sorted(pairs):
        if cid not in chosen and idx not in taken:
            chosen[cid] = idx
            taken.add(idx)
    return chosen


def _judge_assigned(
    cid: str, face: FaceEmbedding, idx: int, anchors: dict[str, list[Vector]], cal: Calibration | None
) -> dict[str, Any]:
    scores = all_scores(face.vector, anchors)
    score, margin = float(scores[cid]), margin_over_rivals(scores, cid)  # type: ignore[arg-type]
    out = {**_face_json(idx, face), "score": round(score, 4), "margin": None if margin is None else round(margin, 4),
           "scores": {c: None if s is None else round(s, 4) for c, s in scores.items()}}
    if cal is None:
        return {**out, "status": "UNSCORABLE", "reason": UNCALIBRATED_REASON}
    tau = max(cal.tau, TAU_FLOOR)  # a hand-edited calibration can never go below the floor
    if not _passes(score, margin, tau, cal.delta):
        why = f"score {score:.3f} < tau {tau}" if score < tau else f"margin {margin:.3f} < delta {cal.delta}"
        return {**out, "status": "FAIL", "reason": why}
    if not cal.calibrated_ok:
        return {**out, "status": "UNSCORABLE", "reason": WEAK_CALIBRATION_REASON}
    rival = "no rival character" if margin is None else f"margin {margin:.3f} >= delta {cal.delta}"
    return {**out, "status": "PASS", "reason": f"score {score:.3f} >= tau {tau}, {rival}"}


def _judge_extras(
    usable: list[tuple[int, FaceEmbedding]], used: set[int], anchors: dict[str, list[Vector]], cal: Calibration | None
) -> list[dict[str, Any]]:
    extras = []
    for idx, face in usable:
        if idx in used:
            continue
        scores = {c: s for c, s in all_scores(face.vector, anchors).items() if s is not None}
        best_id, best = max(scores.items(), key=lambda kv: kv[1], default=(None, None))
        flagged = cal is not None and best is not None and best >= max(cal.tau, TAU_FLOOR)
        extras.append({**_face_json(idx, face), "best_match": best_id,
                       "score": None if best is None else round(best, 4), "flagged": flagged,
                       "reason": f"cast swap/extra face: matches {best_id}" if flagged else "unrelated extra face"})
    return extras


def _overall(chars: dict[str, dict[str, Any]], extras: list[dict[str, Any]]) -> tuple[str, str]:
    failed = [c for c, r in chars.items() if r["status"] == "FAIL"]
    swaps = [e for e in extras if e["flagged"]]
    if failed or swaps:
        parts = [f"{c}: {chars[c]['reason']}" for c in failed] + [e["reason"] for e in swaps]
        return "FAIL", "; ".join(parts)
    unscorable = [c for c, r in chars.items() if r["status"] == "UNSCORABLE"]
    if unscorable:
        return "UNSCORABLE", "; ".join(f"{c}: {chars[c]['reason']}" for c in unscorable)
    return "PASS", "all expected characters matched"


def unscorable_result(reason: str, models: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    return {"dimension": "face", "status": "UNSCORABLE", "reason": reason, "characters": {}, "extra_faces": [],
            "unusable_faces": [], "faces_detected": 0, "calibration": None, "models": models or {}, **extra}


def judge_embeddings(
    faces: list[FaceEmbedding],
    expected_cast: list[str],
    anchors: dict[str, list[Vector]],
    calibration: Calibration | None,
    models: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Judge detected faces against the expected cast. Never PASS without a calibration."""
    cal_json = None if calibration is None else calibration.to_dict()
    cast = list(dict.fromkeys(expected_cast))
    if not cast:
        return unscorable_result("no expected cast to judge", models, faces_detected=len(faces), calibration=cal_json)
    usable = [(i, f) for i, f in enumerate(faces) if _usable(f)]
    unusable = [{**_face_json(i, f), "reason": f"face under {MIN_FACE_PX}px or detector score under {MIN_DETECTOR_SCORE}"}
                for i, f in enumerate(faces) if not _usable(f)]
    chosen = _assign(usable, cast, anchors)
    by_idx = dict(usable)
    chars: dict[str, dict[str, Any]] = {}
    for cid in cast:
        if not anchors.get(cid):
            chars[cid] = {"status": "UNSCORABLE", "reason": "no anchor embeddings for this character"}
        elif cid not in chosen:
            chars[cid] = {"status": "UNSCORABLE", "reason": "no usable face found (needs a human look)"}
        else:
            chars[cid] = _judge_assigned(cid, by_idx[chosen[cid]], chosen[cid], anchors, calibration)
    extras = _judge_extras(usable, set(chosen.values()), anchors, calibration)
    status, reason = _overall(chars, extras)
    return {"dimension": "face", "status": status, "reason": reason, "characters": chars, "extra_faces": extras,
            "unusable_faces": unusable, "faces_detected": len(faces), "calibration": cal_json,
            "models": models or {}}


# --- OpenCV backend ------------------------------------------------------------------------------
def _silence_cv2_logging() -> None:
    # Logging control differs across OpenCV builds; failing to silence warnings is never fatal.
    with contextlib.suppress(Exception):
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)


def _iou(a: Sequence[float], b: Sequence[float]) -> float:
    ax, ay, aw, ah = a[:4]
    bx, by, bw, bh = b[:4]
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def merge_detections(
    per_scale: list[tuple[float | tuple[float, float], list[list[float]]]],
) -> list[list[float]]:
    """Map each scale's YuNet rows back to full resolution and drop overlapping duplicates.

    A row is [x, y, w, h, 5 landmark pairs, score]; even indices are x-like, odd are y-like. ``scale`` is
    detection size / full size, either one number or (sx, sy) (review LOW 24: rounding the resized size
    makes the two axes differ slightly). The highest-scoring copy of a face wins.
    """
    rows: list[list[float]] = []
    for scale, found in per_scale:
        sx, sy = scale if isinstance(scale, tuple) else (scale, scale)
        for row in found:
            mapped = [v / (sx if i % 2 == 0 else sy) for i, v in enumerate(row[:14])] + [float(row[14])]
            rows.append(mapped)
    rows.sort(key=lambda r: r[14], reverse=True)
    kept: list[list[float]] = []
    for row in rows:
        if all(_iou(row, k) < DUPLICATE_IOU for k in kept):
            kept.append(row)
    return kept


class _CvBackend:
    """YuNet detector + SFace recogniser, created lazily on first use."""

    def __init__(self, yunet: Path, sface: Path) -> None:
        self._yunet, self._sface = yunet, sface
        self._detector: Any = None
        self._recognizer: Any = None

    def _load(self, size: tuple[int, int]) -> None:
        if self._detector is not None:
            return
        _silence_cv2_logging()
        self._detector = cv2.FaceDetectorYN.create(
            str(self._yunet), "", size, DETECTOR_SCORE_THRESHOLD, DETECTOR_NMS_THRESHOLD, DETECTOR_TOP_K)
        self._recognizer = cv2.FaceRecognizerSF.create(str(self._sface), "")

    def _detect_all_scales(self, rgb: Image.Image) -> list[list[float]]:
        import numpy as np  # installed together with opencv

        w, h = rgb.size
        per_scale: list[tuple[float | tuple[float, float], list[list[float]]]] = []
        for side in DETECTION_SIDES:
            scale = 1.0 if side is None else min(1.0, side / max(w, h))
            if side is not None and scale >= 1.0:
                continue  # the native pass already covered this size
            sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
            small = rgb if scale == 1.0 else rgb.resize((sw, sh), Image.Resampling.BILINEAR)
            self._detector.setInputSize((sw, sh))
            _, rows = self._detector.detect(np.ascontiguousarray(np.asarray(small)[:, :, ::-1]))
            per_scale.append(((sw / w, sh / h), [] if rows is None else [list(map(float, r)) for r in rows]))
        return merge_detections(per_scale)

    def embed(self, img: Image.Image) -> list[FaceEmbedding]:
        import numpy as np  # installed together with opencv

        rgb = img.convert("RGB")
        w, h = rgb.size
        bgr = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])
        self._load((w, h))
        out: list[FaceEmbedding] = []
        for merged in self._detect_all_scales(rgb):
            row = np.asarray(merged, dtype=np.float32)
            feature = self._recognizer.feature(self._recognizer.alignCrop(bgr, row)).flatten()
            out.append(FaceEmbedding(
                box=tuple(float(v) for v in row[:4]),  # type: ignore[arg-type]
                score=float(row[-1]),
                vector=tuple(float(v) for v in feature.tolist()),
            ))
        return out


class FaceIdentity:
    """Face identity judge. Model paths default to AGSTUDIO_YUNET_MODEL / AGSTUDIO_SFACE_MODEL."""

    def __init__(self, yunet_path: Path | str | None = None, sface_path: Path | str | None = None,
                 *, backend: FaceBackend | None = None) -> None:
        yunet = yunet_path or os.environ.get(ENV_YUNET)
        sface = sface_path or os.environ.get(ENV_SFACE)
        self._yunet = Path(yunet) if yunet else None
        self._sface = Path(sface) if sface else None
        self._injected = backend
        self._backend: FaceBackend | None = backend
        self.models: dict[str, Any] = {"detector": self._describe(self._yunet), "recognizer": self._describe(self._sface)}

    @staticmethod
    def _describe(path: Path | None) -> dict[str, Any]:
        if path is None or not path.is_file():
            return {"file": None if path is None else path.name, "sha256": None}
        return {"file": path.name, "sha256": sha256_file(path)}  # computed once, at construction

    @property
    def unavailable_reason(self) -> str | None:
        if self._injected is not None:
            return None
        if cv2 is None:
            return "opencv is not installed (pip install 'antigravity-studio[identity]')"
        for label, path, env in (("YuNet", self._yunet, ENV_YUNET), ("SFace", self._sface, ENV_SFACE)):
            if path is None or not path.is_file():
                return f"{label} model file missing (set {env})"
        return None

    @property
    def available(self) -> bool:
        return self.unavailable_reason is None

    def embed_faces(self, img: Image.Image) -> list[FaceEmbedding]:
        reason = self.unavailable_reason
        if reason is not None:
            raise IdentityUnavailable(reason)
        if self._backend is None:
            self._backend = _CvBackend(self._yunet, self._sface)  # type: ignore[arg-type]
        return self._backend.embed(img)

    def judge_face(
        self,
        frame_img: Image.Image,
        expected_cast: list[str],
        anchors: dict[str, list[Vector]],
        calibration: Calibration | None,
    ) -> dict[str, Any]:
        """Judge a frame. UNSCORABLE (with a reason) when unavailable, uncalibrated or no usable face."""
        try:
            faces = self.embed_faces(frame_img)
        except IdentityUnavailable as exc:
            return unscorable_result(str(exc), self.models)
        except Exception as exc:  # noqa: BLE001 - any backend failure must fail closed, with the reason kept
            return unscorable_result(f"face backend error: {type(exc).__name__}: {exc}", self.models)
        return judge_embeddings(faces, expected_cast, anchors, calibration, self.models)
