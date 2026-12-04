"""Gate 7: deterministic YPP copyright & originality pre-flight gate (fail-closed).

This is a mechanical pre-flight scan, not legal clearance and not YouTube Content ID.
It blocks the two failure modes that most often demonetise AI films on day one:
trademarked franchise IP in titles/prompts/dialogue, and audio whose source is not a
declared, licensable origin.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from antigravity_studio.hashing import read_json

GATE_ID = "gate_7_copyright_originality"
GATE_NAME = "YPP Copyright & Originality Safety Gate"
WAIVERS_FILENAME = "originality.waivers.json"
MIN_WAIVER_REASON_CHARS = 20

# term -> (regex, rights holder). Regexes run on NFKC-normalised, zero-width-stripped, lowercased text.
_SEP = r"[\s\-_.]*"
FRANCHISE_TERMS: dict[str, tuple[str, str]] = {
    "batman": (r"\bbat" + _SEP + r"man\b", "DC / Warner Bros."),
    "superman": (r"\bsuper" + _SEP + r"man\b", "DC / Warner Bros."),
    "joker": (r"\bjoker\b", "DC / Warner Bros."),
    "wonder woman": (r"\bwonder" + _SEP + r"woman\b", "DC / Warner Bros."),
    "gotham": (r"\bgotham\b", "DC / Warner Bros."),
    "justice league": (r"\bjustice" + _SEP + r"league\b", "DC / Warner Bros."),
    "dc comics": (r"\bdc" + _SEP + r"comics\b", "DC / Warner Bros."),
    "marvel": (r"\bmarvel\b", "Marvel / Disney"),
    "avengers": (r"\bavengers?\b", "Marvel / Disney"),
    "spider-man": (r"\bspider" + _SEP + r"man\b", "Marvel / Sony"),
    "iron man": (r"\biron" + _SEP + r"man\b", "Marvel / Disney"),
    "captain america": (r"\bcaptain" + _SEP + r"america\b", "Marvel / Disney"),
    "hulk": (r"\bhulk\b", "Marvel / Disney"),
    "x-men": (r"\bx" + _SEP + r"men\b", "Marvel / Disney"),
    "wolverine": (r"\bwolverine\b", "Marvel / Disney"),
    "thanos": (r"\bthanos\b", "Marvel / Disney"),
    "disney": (r"\bdisney\b", "The Walt Disney Company"),
    "pixar": (r"\bpixar\b", "The Walt Disney Company"),
    "mickey mouse": (r"\bmickey" + _SEP + r"mouse\b", "The Walt Disney Company"),
    "star wars": (r"\bstar" + _SEP + r"wars\b", "Lucasfilm / Disney"),
    "jedi": (r"\bjedi\b", "Lucasfilm / Disney"),
    "darth vader": (r"\bdarth" + _SEP + r"vader\b", "Lucasfilm / Disney"),
    "lightsaber": (r"\blight" + _SEP + r"sabers?\b", "Lucasfilm / Disney"),
    "harry potter": (r"\bharry" + _SEP + r"potter\b", "Warner Bros. / J.K. Rowling"),
    "hogwarts": (r"\bhogwarts\b", "Warner Bros. / J.K. Rowling"),
    "pokemon": (r"\bpok[eé]mon\b", "Nintendo / The Pokemon Company"),
    "krrish": (r"\bkrrish\b", "Filmkraft Productions"),
    "shaktimaan": (r"\bshakti" + _SEP + r"maan\b", "Bheeshm International"),
    "ra.one": (r"\bra" + _SEP + r"one\b", "Red Chillies Entertainment"),
    "minnal murali": (r"\bminnal" + _SEP + r"murali\b", "Weekend Blockbusters"),
}
_COMPILED = {term: re.compile(rx, re.IGNORECASE) for term, (rx, _owner) in FRANCHISE_TERMS.items()}

# Audio origins that are licensable for monetised uploads when the creator holds the account/licence.
LICENSED_AUDIO_SOURCES = frozenset(
    {
        "flow_music",
        "lyria",
        "gemini_lyria",
        "google_flow",
        "google_flow_native",
        "project_genie",
        "gemini_tts",
        "varun_voice",
        "user_original",
        "self_recorded",
        "youtube_audio_library",
        "licensed_stock",
        "elevenlabs",
        "antigravity-studio-ffmpeg",
        "synthetic_test",
    }
)
AUDIO_EXTENSIONS = frozenset({".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus"})
RIP_MARKERS = re.compile(
    r"(official\s*(audio|video|music\s*video)|lyrics?\s*video|yt-?dlp|youtube-?dl|y2mate|savefrom|"
    r"mp3juice|spotify|ripped|\brip\b|320\s*kbps|full\s*song|bollywood\s*hit|t-?series|zee\s*music|"
    r"sony\s*music|saregama)",
    re.IGNORECASE,
)
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b‌‍⁠﻿­"), None)
_SCANNED_TEXT_DIRS = ("seo", "prompts")
_SCANNED_TEXT_SUFFIXES = frozenset({".md", ".txt", ".json"})


def normalize_for_scan(text: str) -> str:
    """NFKC-normalise and strip zero-width/soft-hyphen characters used to evade keyword scans."""
    return unicodedata.normalize("NFKC", str(text)).translate(_ZERO_WIDTH)


def scan_text_for_franchise_ip(text: str) -> list[dict[str, str]]:
    """Return every franchise term found in text (word-boundary, case-insensitive)."""
    norm = normalize_for_scan(text)
    hits: list[dict[str, str]] = []
    for term, rx in _COMPILED.items():
        match = rx.search(norm)
        if match:
            hits.append({"term": term, "owner": FRANCHISE_TERMS[term][1], "match": match.group(0)})
    return hits


def _walk_strings(node: Any, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for key, value in node.items():
            child = f"{path}.{key}" if path else str(key)
            yield from _walk_strings(value, child)
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            yield from _walk_strings(value, f"{path}[{idx}]")


def _load_waivers(project_dir: Path) -> tuple[dict[str, str], list[str]]:
    path = project_dir / WAIVERS_FILENAME
    if not path.is_file():
        return {}, []
    try:
        raw = read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"{WAIVERS_FILENAME}: unreadable ({exc})"]
    waivers: dict[str, str] = {}
    issues: list[str] = []
    entries = raw.get("waivers", []) if isinstance(raw, dict) else []
    if not isinstance(entries, list):
        return {}, [f"{WAIVERS_FILENAME}: 'waivers' must be a list"]
    for idx, entry in enumerate(entries):
        term = str(entry.get("term", "")).strip().lower() if isinstance(entry, dict) else ""
        reason = str(entry.get("reason", "")).strip() if isinstance(entry, dict) else ""
        if term not in FRANCHISE_TERMS:
            issues.append(f"{WAIVERS_FILENAME}: waivers[{idx}] term '{term}' is not a known franchise term")
        elif len(reason) < MIN_WAIVER_REASON_CHARS:
            issues.append(
                f"{WAIVERS_FILENAME}: waivers[{idx}] for '{term}' needs a reason of at least "
                f"{MIN_WAIVER_REASON_CHARS} characters"
            )
        else:
            waivers[term] = reason
    return waivers, issues


def _load_json_object(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        raw = read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"{path.name}: unreadable ({exc})"
    if not isinstance(raw, dict):
        return None, f"{path.name}: top-level value must be a JSON object"
    return raw, None


def _audio_stem_issues(movie: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    stems = movie.get("audio", {}).get("music_stems", []) if isinstance(movie.get("audio"), dict) else []
    for idx, stem in enumerate(stems if isinstance(stems, list) else []):
        if not isinstance(stem, dict):
            continue
        sid = stem.get("id", f"music_stems[{idx}]")
        source = str(stem.get("source", "")).strip().lower()
        if source not in LICENSED_AUDIO_SOURCES:
            issues.append(
                f"audio stem '{sid}': source '{source or 'undeclared'}' is not a licensed audio origin "
                f"(allowed: {', '.join(sorted(LICENSED_AUDIO_SOURCES))})"
            )
        marker = RIP_MARKERS.search(normalize_for_scan(f"{stem.get('path', '')} {stem.get('license', '')}"))
        if marker:
            issues.append(f"audio stem '{sid}': path/licence contains unlicensed-music marker '{marker.group(0)}'")
    return issues


def _audio_receipt_issues(state: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    receipts = state.get("receipts", {}) if isinstance(state.get("receipts"), dict) else {}
    for aid, rec in sorted(receipts.items()):
        if not isinstance(rec, dict):
            continue
        file_path = str(rec.get("file_path", ""))
        is_audio = rec.get("stage") == "score" or Path(file_path).suffix.lower() in AUDIO_EXTENSIONS
        if not is_audio:
            continue
        tool = str(rec.get("tool", "")).strip().lower()
        if tool not in LICENSED_AUDIO_SOURCES:
            issues.append(f"audio receipt '{aid}': tool '{tool or 'undeclared'}' is not a licensed audio origin")
        marker = RIP_MARKERS.search(normalize_for_scan(f"{file_path} {rec.get('notes', '')}"))
        if marker:
            issues.append(f"audio receipt '{aid}': file/notes contain unlicensed-music marker '{marker.group(0)}'")
    return issues


def verify_copyright(project_dir: Path) -> dict[str, Any]:
    """Run Gate 7 over manifests, prompts, titles, dialogue, SEO text, and audio receipts."""
    project_dir = Path(project_dir)
    issues: list[str] = []
    waived: list[dict[str, str]] = []
    sources: list[tuple[str, dict[str, Any]]] = []

    for name in ("studio.manifest.json", "movie.manifest.json", "faceless.manifest.json"):
        obj, err = _load_json_object(project_dir / name)
        if err:
            issues.append(err)
        if obj is not None:
            sources.append((name, obj))

    if not sources and not issues:
        issues.append("No studio.manifest.json or movie.manifest.json found; nothing to certify (fail-closed).")

    waivers, waiver_issues = _load_waivers(project_dir)
    issues.extend(waiver_issues)

    strings_scanned = 0
    ip_hits = 0

    def _check(origin: str, text: str) -> None:
        nonlocal ip_hits
        for hit in scan_text_for_franchise_ip(text):
            if hit["term"] in waivers:
                waived.append({"where": origin, **hit, "reason": waivers[hit["term"]]})
                continue
            ip_hits += 1
            issues.append(
                f"{origin}: trademarked franchise IP '{hit['match']}' ({hit['owner']}) - "
                "replace with an original name or add a justified waiver"
            )

    for name, obj in sources:
        for path, text in _walk_strings(obj, ""):
            strings_scanned += 1
            _check(f"{name}:{path}", text)

    for sub in _SCANNED_TEXT_DIRS:
        folder = project_dir / sub
        if not folder.is_dir():
            continue
        for fp in sorted(folder.rglob("*")):
            if fp.is_file() and fp.suffix.lower() in _SCANNED_TEXT_SUFFIXES and fp.stat().st_size < 2_000_000:
                strings_scanned += 1
                _check(str(fp.relative_to(project_dir)), fp.read_text(encoding="utf-8", errors="replace"))

    movie = next((obj for name, obj in sources if name == "movie.manifest.json"), None)
    audio_issues = _audio_stem_issues(movie) if movie else []

    state_obj, state_err = _load_json_object(project_dir / "state.json")
    if state_err:
        audio_issues.append(state_err)
    if state_obj:
        audio_issues.extend(_audio_receipt_issues(state_obj))
    issues.extend(audio_issues)

    passed = not issues
    return {
        "gate_id": GATE_ID,
        "name": GATE_NAME,
        "passed": passed,
        "summary": (
            f"Scanned {strings_scanned} text field(s): {ip_hits} franchise hit(s), "
            f"{len(waived)} waived, {len(audio_issues)} audio licence issue(s)."
        ),
        "metrics": {
            "strings_scanned": strings_scanned,
            "franchise_hits": ip_hits,
            "waived_hits": len(waived),
            "waived": waived,
            "audio_issues": len(audio_issues),
            "scope_note": "Mechanical pre-flight scan; not legal clearance and not a Content ID match.",
        },
        "issues": issues,
    }
