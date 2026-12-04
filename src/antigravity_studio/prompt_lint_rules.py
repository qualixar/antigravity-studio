"""The 0.3.2 prompt lint rules, learned from a real 18-shot film made with 0.3.1.

Each rule is a pure function from prompt text to (errors, warnings), with a plain-language message and a
fix. Rules a, b and d read only the prompt body (everything before the ``Avoid:`` line, because an Avoid
list names things on purpose). Rule c reads the whole prompt: Flow's content filter trips on a franchise
name even when the name sits in the Avoid line.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from antigravity_studio.originality import scan_text_for_franchise_ip

SPEECH_MODES = ("none", "dialogue")
NO_SPEECH_SENTENCE = "No dialogue, no voices, no speech."

_AVOID_RE = re.compile(r"\bavoid\s*:", re.IGNORECASE)
_AUDIO_RE = re.compile(r"\baudio\s*:[^.\n]*\.?", re.IGNORECASE)
_NEGATION_BEFORE = re.compile(r"\b(?:no|without|never|zero|not|nor)\s+(?:any\s+|a\s+|an\s+|other\s+)?$", re.IGNORECASE)

_FIGURE_WORDS = (
    r"silhouettes?", r"figures?\s+in\s+the\s+background", r"background\s+figures?", r"crowds?",
    r"onlookers?", r"bystanders?", r"passers-?by", r"strangers?", r"another\s+(?:man|woman)",
)
_FIGURE_RE = re.compile(r"(?<!\w)(?:" + "|".join(_FIGURE_WORDS) + r")(?!\w)", re.IGNORECASE)

_PARTICLE_RE = re.compile(
    r"(?<!\w)(rose\s+petals?|flowers?|petals?|marigolds?|confetti|glitter|sparkles?)(?!\w)",
    re.IGNORECASE)
PHYSICAL_ALTERNATIVES = "dust, clods of earth, debris, rain"

# Franchise and brand names the existing copyright gate does not list (Thor is Flow-filtered by name).
_EXTRA_IP_RE = re.compile(r"(?<!\w)(thor|deadpool|black\s+panther|transformers|game\s+of\s+thrones)(?!\w)",
                          re.IGNORECASE)

_QUOTE_RE = re.compile(r"\"([^\"\n]*[A-Za-zऀ-ॿ][^\"\n]*)\"|“([^”\n]*[A-Za-zऀ-ॿ][^”\n]*)”")
_NOT_SPEECH_BEFORE = re.compile(
    r"\b(?:logo\s+text|text|reads?|sign|label|title[d]?|engraved|written|printed|stamped|spelled|spelling)"
    r"\W{0,12}(?:exactly\W{0,4})?$", re.IGNORECASE)
_NO_SPEECH_RE = re.compile(
    r"\b(?:no\s+(?:dialogue|speech|voices?|talking|spoken\s+words?)|without\s+(?:dialogue|speech|voices?)|"
    r"silent|nobody\s+speaks|no\s+one\s+speaks)\b", re.IGNORECASE)


def prompt_body(text: str) -> str:
    """The prompt before its ``Avoid:`` line."""
    found = _AVOID_RE.search(text)
    return text[: found.start()] if found else text


def visual_body(text: str) -> str:
    """The prompt body without its ``Audio:`` sentence: a murmuring crowd is a sound, not a person on screen."""
    return _AUDIO_RE.sub(" ", prompt_body(text))


def _stem(word: str) -> str:
    return re.sub(r"\s+", " ", word.strip().lower()).removesuffix("s")


def _negated(body: str, start: int) -> bool:
    return _NEGATION_BEFORE.search(body[max(0, start - 24): start]) is not None


def unreferenced_figure(text: str, characters: Sequence[str] | None) -> tuple[list[str], list[str]]:
    """Rule a: a background person nobody named. Flow invents a random face for it."""
    if characters is None:
        return [], []
    body = visual_body(text)
    hits = [m.group(0) for m in _FIGURE_RE.finditer(body) if not _negated(body, m.start())]
    if not hits:
        return [], []
    base = (f"unreferenced_figure: the prompt mentions '{hits[0]}' but no cast member covers it. Flow invents "
            "a random person for this; name a cast member or remove it")
    if len(characters) == 1:
        return [f"{base}."], []
    return [], [f"{base} (or add the person to the shot's character list)."]


def decorative_particles(text: str, allowed: Sequence[str] = ()) -> list[str]:
    """Rule b: petals, confetti and glitter read as AI filler. Allowed only when the style bible says so."""
    body = visual_body(text)
    ok = {_stem(a) for a in allowed}
    found: list[str] = []
    for match in _PARTICLE_RE.finditer(body):
        word = _stem(match.group(1))
        if word not in ok and _stem(match.group(1).split()[-1]) not in ok and word not in found:
            found.append(word)
    return [
        f"decorative_particles: '{w}' tends to look like AI filler. Use something physical instead "
        f"({PHYSICAL_ALTERNATIVES}), or list '{w}' in the style bible's allowed_elements if the look needs it."
        for w in found
    ]


def ip_name_anywhere(text: str) -> list[str]:
    """Rule c: a franchise or brand name is an error everywhere, the Avoid line included."""
    names = [h["match"] for h in scan_text_for_franchise_ip(text)]
    names += [m.group(0) for m in _EXTRA_IP_RE.finditer(text)]
    return [
        f"ip_name_anywhere: '{n}' is a franchise or brand name, and Flow's content filter trips on the word "
        "itself, even in the Avoid line. Remove the name and describe the look instead (costume, colours, "
        "shapes, mood)."
        for n in dict.fromkeys(n.lower() for n in names)
    ]


def _has_spoken_line(body: str) -> bool:
    for match in _QUOTE_RE.finditer(body):
        if _NOT_SPEECH_BEFORE.search(body[max(0, match.start() - 30): match.start()]) is None:
            return True
    return False


MSG_SPEECH_MISSING = (
    "speech_mode: the shot does not say whether anyone speaks. Set speech_mode to \"none\" (no dialogue, the "
    "default meaning for films without dialogue) or \"dialogue\"."
)
MSG_SPEECH_QUOTED = (
    "speech_mode: the prompt has a quoted spoken line but the shot's speech_mode is \"none\". "
    "Set speech_mode to \"dialogue\", or remove the quoted line."
)
MSG_SPEECH_UNSTATED = (
    "speech_mode: the shot has no dialogue but the prompt never says so, and Flow may add voices. "
    f"Add \"{NO_SPEECH_SENTENCE}\" to the prompt."
)


def speech_mode_issues(text: str, speech_mode: str | None) -> tuple[list[str], list[str]]:
    """Rule d: the shot's speech_mode ("none" | "dialogue") must agree with what the prompt says."""
    if speech_mode is None:
        return [], [MSG_SPEECH_MISSING]
    if speech_mode not in SPEECH_MODES:
        return [f"speech_mode: '{speech_mode}' is not valid. Use one of {list(SPEECH_MODES)}."], []
    if speech_mode == "dialogue":
        return [], []
    if _has_spoken_line(prompt_body(text)):
        return [MSG_SPEECH_QUOTED], []
    if _NO_SPEECH_RE.search(text) is None:
        return [], [MSG_SPEECH_UNSTATED]
    return [], []
