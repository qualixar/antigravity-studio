"""The five independent identity judgements (face, wardrobe, product, location, style) and how they combine.

Each dimension is judged on its own. A PASS in one dimension never offsets a FAIL in another: the overall
verdict is the worst dimension. Anything that cannot be judged is UNSCORABLE and routes to a human.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DIMENSIONS = ("face", "wardrobe", "product", "location", "style")
STATUSES = ("PASS", "FAIL", "LOOK", "UNSCORABLE")


@dataclass(frozen=True)
class Judgement:
    dimension: str
    status: str
    score: float | None
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.dimension not in DIMENSIONS:
            raise ValueError(f"unknown dimension '{self.dimension}' (use one of {DIMENSIONS})")
        if self.status not in STATUSES:
            raise ValueError(f"unknown status '{self.status}' (use one of {STATUSES})")

    def to_dict(self) -> dict[str, Any]:
        return {"dimension": self.dimension, "status": self.status, "score": self.score,
                "reason": self.reason, "evidence": dict(self.evidence)}


def combine(judgements: list[Judgement] | tuple[Judgement, ...]) -> dict[str, Any]:
    """Overall verdict: FAIL > NEEDS_HUMAN (any UNSCORABLE) > WARN (any LOOK) > PASS.

    No judgements at all is NEEDS_HUMAN (nothing was checked, so nothing can be passed).
    """
    by_status = {s: [j for j in judgements if j.status == s] for s in STATUSES}
    present = {j.dimension for j in judgements}
    missing = [d for d in DIMENSIONS if d not in present]
    if by_status["FAIL"]:
        overall, culprits = "FAIL", by_status["FAIL"]
    elif by_status["UNSCORABLE"] or not judgements:
        overall, culprits = "NEEDS_HUMAN", by_status["UNSCORABLE"]
    elif by_status["LOOK"]:
        overall, culprits = "WARN", by_status["LOOK"]
    else:
        overall, culprits = "PASS", []
    reason = "; ".join(f"{j.dimension}: {j.reason}" for j in culprits) or (
        "no judgements supplied" if not judgements else "all judged dimensions passed")
    return {
        "status": overall,
        "reason": reason,
        "by_dimension": {j.dimension: j.status for j in judgements},
        "failed": [j.dimension for j in by_status["FAIL"]],
        "unscorable": [j.dimension for j in by_status["UNSCORABLE"]],
        "look": [j.dimension for j in by_status["LOOK"]],
        "missing_dimensions": missing,
    }


def _unscorable(dimension: str, reason: str, evidence: dict[str, Any]) -> Judgement:
    return Judgement(dimension, "UNSCORABLE", None, reason, evidence)


def judgement_from_vlm(dimension: str, raw: Any) -> Judgement:
    """Validate a VLM judge reply {status, reason, timestamp?} and map anything malformed to UNSCORABLE.

    An unknown dimension is a caller bug and raises ValueError; a bad reply never raises.
    """
    if dimension not in DIMENSIONS:
        raise ValueError(f"unknown dimension '{dimension}' (use one of {DIMENSIONS})")
    if not isinstance(raw, dict):
        return _unscorable(dimension, "malformed VLM reply: not an object", {"source": "vlm"})
    status, reason = raw.get("status"), raw.get("reason")
    evidence: dict[str, Any] = {"source": "vlm"}
    stamp = raw.get("timestamp")
    if isinstance(stamp, (int, float, str)) and not isinstance(stamp, bool):
        evidence["timestamp"] = stamp
    if not isinstance(status, str) or status.strip().upper() not in STATUSES:
        return _unscorable(dimension, f"malformed VLM reply: bad status {status!r}", evidence)
    if not isinstance(reason, str) or not reason.strip():
        return _unscorable(dimension, "malformed VLM reply: missing reason", evidence)
    score = raw.get("score")
    clean = float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None
    return Judgement(dimension, status.strip().upper(), clean, reason.strip(), evidence)


def judgement_from_face_result(result: dict[str, Any]) -> Judgement:
    """Wrap an identity.judge_face / judge_embeddings result as the 'face' judgement."""
    status = result.get("status")
    if status not in STATUSES:
        return _unscorable("face", f"malformed face result: bad status {status!r}", {})
    scores = [c["score"] for c in result.get("characters", {}).values()
              if isinstance(c, dict) and isinstance(c.get("score"), (int, float))]
    return Judgement("face", status, min(scores) if scores else None, str(result.get("reason", "")), result)
