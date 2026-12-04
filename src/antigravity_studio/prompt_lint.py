"""Gate 1B: zero-API, deterministic prompt linter for Flow / Veo / avatar prompts.

Catches the failure modes that burn paid generations: real-person names, literal camera gear on avatar
shots, prompts that lean on earlier shots, a missing Avoid list, and reference-count overflow.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from antigravity_studio import prompt_lint_rules as rules
from antigravity_studio.model_caps import MODEL_CAPS, check_refs

SHOT_KINDS = ("generic", "avatar")
# Flow renders these literally on avatar shots (a visible camera, a news set).
AVATAR_BANNED_TERMS = (
    "newsroom", "breaking news", "camera", "tripod", "sony fx3", "50mm lens", "dslr", "gimbal",
)
# Prompts are self-contained: Flow treats every prompt on its own.
NOT_SELF_CONTAINED_TERMS = ("same as before", "as before", "previous shot")
# Matches an "Avoid:" list anywhere (the built-in template appends it inline at the end).
_AVOID_RE = re.compile(r"\bavoid\s*:", re.IGNORECASE)
GATE_ID = "gate_1b_prompt_lint"


@dataclass(frozen=True)
class LintResult:
    ok: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]


def _has_term(text: str, term: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE) is not None


def _term_errors(text: str, terms: tuple[str, ...], template: str) -> list[str]:
    return [template.format(term=t) for t in terms if t.strip() and _has_term(text, t.strip())]


def _ref_errors(model_id: str, ref_counts: dict[str, Any]) -> list[str]:
    try:
        return check_refs(
            model_id,
            {str(k): int(v) for k, v in dict(ref_counts.get("characters", {})).items()},
            int(ref_counts.get("objects", 0)),
            int(ref_counts.get("styles", 0)),
        )
    except ValueError as exc:
        return [str(exc)]
    except (TypeError, AttributeError):
        return ["ref_counts is malformed (expected characters dict, objects int, styles int)"]


def manifest_forbidden_terms(manifest: dict[str, Any]) -> tuple[str, ...]:
    """Banned terms at manifest root: ``forbidden_prompt_terms`` (spec name) plus the older ``forbidden_terms``."""
    found: list[str] = []
    for key in ("forbidden_prompt_terms", "forbidden_terms"):
        raw = manifest.get(key) if isinstance(manifest, dict) else None
        if isinstance(raw, (list, tuple)):
            found += [str(t) for t in raw if str(t) not in found]
    return tuple(found)


def manifest_allowed_elements(manifest: dict[str, Any]) -> tuple[str, ...]:
    """Words the style bible explicitly allows in prompts (``asset_vault.style_bible.allowed_elements``)."""
    vault = manifest.get("asset_vault") if isinstance(manifest, dict) else None
    bible = vault.get("style_bible") if isinstance(vault, dict) else None
    raw = bible.get("allowed_elements") if isinstance(bible, dict) else None
    return tuple(str(w) for w in raw if str(w).strip()) if isinstance(raw, (list, tuple)) else ()


def shot_characters(shot: dict[str, Any]) -> list[str] | None:
    """The shot's character ids (``characters``, else ``cast_refs``); None when the shot lists neither."""
    for key in ("characters", "cast_refs"):
        raw = shot.get(key) if isinstance(shot, dict) else None
        if isinstance(raw, list):
            return [str(c) for c in raw]
    return None


def shot_kind_of(shot: dict[str, Any]) -> str:
    """The shot's ``shot_kind`` ("avatar" turns on the avatar rules); "generic" when absent."""
    kind = shot.get("shot_kind") if isinstance(shot, dict) else None
    return str(kind) if kind else "generic"


def lint_prompt(
    text: str,
    *,
    shot_kind: str = "generic",
    model_id: str | None = None,
    ref_counts: dict[str, Any] | None = None,
    forbidden_terms: tuple[str, ...] | list[str] = (),
    characters: list[str] | None = None,
    allowed_elements: tuple[str, ...] | list[str] = (),
    speech_mode: str | None = None,
    check_speech: bool = False,
    avatar: bool = False,
    duration_sec: float | None = None,
    dialogue_lines: tuple[str, ...] | list[str] = (),
) -> LintResult:
    """Lint one prompt. ref_counts is {"characters": {name: n}, "objects": int, "styles": int}.

    ``characters`` (the shot's cast ids) turns on the unreferenced-figure rule, ``allowed_elements`` is the
    style bible's list of words the particle rule lets through, and ``check_speech`` turns on the
    speech_mode rule (video prompts only: a keyframe is a still). ``avatar`` turns on the spoken word budget for
    a clip of ``duration_sec`` seconds; ``dialogue_lines`` are the shot's lines when the prompt quotes none.
    """
    errors: list[str] = []
    warnings: list[str] = []
    if shot_kind not in SHOT_KINDS:
        errors.append(f"unknown shot_kind '{shot_kind}' (use one of {SHOT_KINDS})")
    errors += _term_errors(text, tuple(forbidden_terms), "forbidden term '{term}' (real-person or banned name)")
    if shot_kind == "avatar":
        errors += _term_errors(text, AVATAR_BANNED_TERMS, "avatar prompt contains '{term}' (Flow renders it literally)")
    errors += _term_errors(
        text, NOT_SELF_CONTAINED_TERMS, "'{term}': prompts must be self-contained, restate the continuity block")
    if not _AVOID_RE.search(text):
        errors.append("missing 'Avoid:' line")
    errors += rules.ip_name_anywhere(text)
    fig_errors, fig_warnings = rules.unreferenced_figure(text, characters)
    errors += fig_errors
    warnings += [*fig_warnings, *rules.decorative_particles(text, tuple(allowed_elements))]
    if check_speech:
        speech_errors, speech_warnings = rules.speech_mode_issues(text, speech_mode)
        errors += speech_errors
        warnings += speech_warnings
    if avatar:
        errors += rules.spoken_word_budget(text, duration_sec, dialogue_lines)
    if ref_counts is not None:
        if model_id is None:
            warnings.append("ref_counts given without model_id; reference caps not checked")
        else:
            errors += _ref_errors(model_id, ref_counts)
    elif model_id is not None and model_id not in MODEL_CAPS:
        warnings.append(f"model '{model_id}' has no reference caps on file")
    return LintResult(ok=not errors, errors=tuple(errors), warnings=tuple(warnings))


def lint_shot_prompt(
    manifest: dict[str, Any], shot: dict[str, Any], prompt: str, *, kind: str, model_id: str | None = None,
    ref_counts: dict[str, Any] | None = None, duration_sec: float | None = None, avatar: bool = False,
) -> LintResult:
    """Lint one shot's prompt with every rule that applies to it: the one call the lint command, the keyframe
    generator, the video generator and Flow all make, so they can never disagree (Antigravity's 0.3.2 test,
    4 Dec 2026: the lint command passed none of the 0.3.2 shot context and missed four rules).

    ``kind`` is "keyframe" (a still: no speech rules) or "video". ``duration_sec`` overrides the shot's own length
    (Flow's real setting); ``avatar`` turns the spoken word budget on for a shot that is not marked as one."""
    if kind not in ("keyframe", "video"):
        raise ValueError(f"unknown prompt kind '{kind}'")
    video = kind == "video"
    seconds = duration_sec if duration_sec is not None else shot.get("duration_sec")
    return lint_prompt(
        prompt,
        shot_kind=shot_kind_of(shot),
        model_id=model_id,
        ref_counts=ref_counts,
        forbidden_terms=manifest_forbidden_terms(manifest),
        characters=shot_characters(shot),
        allowed_elements=manifest_allowed_elements(manifest),
        speech_mode=shot.get("speech_mode"),
        check_speech=video,
        avatar=video and (avatar or rules.is_avatar_shot(shot)),
        duration_sec=float(seconds) if isinstance(seconds, int | float) else None,
        dialogue_lines=rules.explicit_lines(shot),
    )


def _gate(passed: bool, summary: str, metrics: dict[str, Any], issues: list[str]) -> dict[str, Any]:
    return {
        "gate_id": GATE_ID,
        "name": "Prompt Lint Gate",
        "passed": passed,
        "summary": summary,
        "metrics": metrics,
        "issues": issues,
    }


def _shot_ref_counts(shot: dict[str, Any]) -> dict[str, Any] | None:
    refs = shot.get("cast_refs")
    if not isinstance(refs, list) or not isinstance(shot.get("model"), str):
        return None
    return {"characters": {str(r): 1 for r in refs}, "objects": 0, "styles": 0}


def lint_manifest_prompts(manifest: dict[str, Any]) -> dict[str, Any]:
    """Lint every shots[] prompt ("prompt" or "shot_prompt") and return a gate-style dict."""
    shots = None
    if isinstance(manifest, dict):  # faceless projects keep beats; only hero beats are prompted for video
        shots = manifest.get("shots") if isinstance(manifest.get("shots"), list) else [
            b for b in manifest.get("beats") or [] if isinstance(b, dict) and (b.get("prompt") or b.get("hero"))]
    if not isinstance(shots, list) or not shots:
        return _gate(False, "No shots[] to lint.", {"shots_checked": 0, "shots_failed": 0},
                     ["manifest has no shots[] list"])
    issues: list[str] = []
    warnings: list[str] = []
    checked = failed = 0
    for index, shot in enumerate(shots):
        if not isinstance(shot, dict):
            issues.append(f"shots[{index}]: not an object")
            failed += 1
            continue
        sid = str(shot.get("id", f"shots[{index}]"))
        prompt = shot.get("prompt", shot.get("shot_prompt"))
        if not isinstance(prompt, str) or not prompt.strip():
            issues.append(f"{sid}: no prompt text")
            failed += 1
            continue
        checked += 1
        model = shot.get("model") if shot.get("model") in MODEL_CAPS else None
        res = lint_shot_prompt(manifest, shot, prompt, kind="video", model_id=model,
                               ref_counts=_shot_ref_counts(shot) if model else None)
        warnings += [f"{sid}: {w}" for w in res.warnings]
        if not res.ok:
            failed += 1
            issues += [f"{sid}: {e}" for e in res.errors]
    passed = not issues
    return _gate(
        passed,
        f"Linted {checked}/{len(shots)} shot prompt(s); {len(issues)} issue(s).",
        {"shots_checked": checked, "shots_failed": failed, "warnings": warnings},
        issues,
    )
