"""The stranger question for one video frame: is anyone in it who is not one of the expected characters?

One judge call per frame, with the shot's approved character plates as the references. The answer is
PASS (only the expected cast, or nobody), FAIL (an unexpected person) or UNSCORABLE (no judge, no
references, or the judge could not tell). A judge that is missing is reported as skipped, never as a pass.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio import google_media
from antigravity_studio.errors import StudioError
from antigravity_studio.judgements import judgement_from_vlm
from antigravity_studio.production_common import resolve_rel, shot_cast

DIMENSION = "stranger"
SKIPPED_PREFIX = "visual judge skipped"


def _prompt(names: list[str], n_refs: int) -> str:
    return (
        "You are checking one frame of a generated video for unexpected people. "
        f"The first image is the FRAME. The next {n_refs} image(s) are REFERENCES of the expected "
        f"characters ({', '.join(names)}). Question: is there any person in the frame who is not one of "
        "the expected characters? "
        'Reply with strict JSON only, no prose: {"status": "PASS" | "FAIL" | "UNSCORABLE", '
        '"reason": "<one plain sentence>", "timestamp": null}. '
        "Use FAIL when any person in the frame is clearly not one of the expected characters, even small or "
        "in the background. Use PASS when every visible person is an expected character, or nobody is "
        "visible. Use UNSCORABLE when you cannot tell."
    )


def _result(status: str, reason: str, *, score: float | None = None, skipped: bool = False) -> dict[str, Any]:
    evidence: dict[str, Any] = {"source": "vlm"}
    if skipped:
        evidence["skipped"] = True
    return {"dimension": DIMENSION, "status": status, "score": score, "reason": reason, "evidence": evidence}


def not_applicable(why: str) -> dict[str, Any]:
    return {"dimension": DIMENSION, "status": "PASS", "score": None, "reason": f"not applicable: {why}",
            "evidence": {"not_applicable": True}}


def _ask(frame: Path, refs: list[Path], names: list[str]) -> dict[str, Any]:
    key = google_media._require_key()
    model = google_media._judge_model(key)
    kept = refs[: google_media.JUDGE_MAX_REFS]
    images = [google_media._encode_image(p, google_media.JUDGE_SIDE) for p in [frame, *kept]]
    body = {"model": model, "input": [*images, google_media._text_part(_prompt(names, len(kept)))]}
    url = f"{google_media._base_url()}/interactions"
    resp = google_media._wait_if_running(
        google_media._json_call("POST", url, key, body, google_media.GET_TIMEOUT_SEC), key)
    google_media._raise_if_failed(resp)
    text = " ".join(str(p.get("text", "")) for p in google_media._model_parts(resp, "text"))
    verdict = judgement_from_vlm("face", google_media._extract_json(text))
    return _result(verdict.status, verdict.reason, score=verdict.score)


def judge_stranger(project_dir: Path, shot: dict[str, Any], frame_path: Path) -> dict[str, Any]:
    """Ask the visual judge about one frame. Never raises: any failure is UNSCORABLE."""
    from antigravity_studio import vault

    cast = shot_cast(shot)
    if not cast:
        return not_applicable("the shot has no characters, so there is no one to tell apart")
    chars = vault.shot_refs(project_dir, str(shot["id"])).get("characters") or {}
    refs = [p for rels in chars.values() for rel in rels if (p := resolve_rel(project_dir, rel)).is_file()]
    if not refs:
        return _result("UNSCORABLE", "no reference images of the expected characters to compare against")
    try:
        return _ask(Path(frame_path), refs, cast)
    except StudioError as exc:
        return _result("UNSCORABLE", f"{SKIPPED_PREFIX}: {exc.failure.message}", skipped=True)
    except Exception as exc:  # noqa: BLE001 - a judge failure must fail closed, never raise into a gate
        return _result("UNSCORABLE", f"{SKIPPED_PREFIX}: the judge failed ({type(exc).__name__})", skipped=True)
