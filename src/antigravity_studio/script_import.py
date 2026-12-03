"""E4: turn a screenplay (.txt, .md, .fdx, .docx) into ``beats.json`` and a list of character names.

Only the standard library is used. Files over 5 MB are refused. XML (Final Draft, and the document part
of a .docx) is parsed with ElementTree after a hard refusal of any DOCTYPE or ENTITY declaration, so the
"billion laughs" and external-entity tricks never reach the parser.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from antigravity_studio.hashing import write_json_atomic
from antigravity_studio.project_view import fix_input, project_path
from antigravity_studio.tool_registry import studio_tool

MAX_BYTES = 5 * 1024 * 1024
MAX_XML_BYTES = 20 * 1024 * 1024
BEATS_REL = "beats.json"
SUPPORTED = (".txt", ".md", ".fdx", ".docx")
_HEADING = re.compile(r"^(?:#{1,6}\s+|\.(?=\w)|(?:INT|EXT|EST|INT\.?/EXT|I/E)[.\s/])", re.IGNORECASE)
_EXTENSION = re.compile(r"\s*\((?:V\.?O\.?|O\.?S\.?|O\.?C\.?|CONT'?D)\)\s*$", re.IGNORECASE)
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _too_big(what: str) -> Exception:
    return fix_input("file_too_large", f"The {what} is too large to import.",
                     "Use a file under 5 MB, or split the script.")


def _read_limited(path: Path) -> bytes:
    if path.stat().st_size > MAX_BYTES:
        raise _too_big("script file")
    return path.read_bytes()


def _check_xml(data: bytes) -> None:
    if len(data) > MAX_XML_BYTES:
        raise _too_big("script text")
    head = data.lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise fix_input("unsafe_xml", "The script file contains XML declarations the studio will not read.",
                        "Export the script again as plain text or a standard .fdx / .docx.")


def _parse_xml(data: bytes) -> ElementTree.Element:
    _check_xml(data)
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise fix_input("bad_script_xml", "The script file is not valid XML.",
                        "Export the script again and retry.") from exc


# --------------------------------------------------------------------------- source readers


def _docx_lines(path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_XML_BYTES:
                raise _too_big("document")
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise fix_input("bad_docx", "That .docx file could not be opened.",
                        "Save the script again as .docx, .txt or .fdx.") from exc
    root = _parse_xml(xml)
    lines = []
    for para in root.iter(f"{_W}p"):
        parts = []
        for node in para.iter():
            if node.tag == f"{_W}t":
                parts.append(node.text or "")
            elif node.tag in (f"{_W}tab", f"{_W}br"):
                parts.append(" ")
        lines.append("".join(parts).strip())
    return lines


def _fdx_blocks(data: bytes) -> list[tuple[str, str]]:
    root = _parse_xml(data)
    blocks = []
    for para in root.iter("Paragraph"):
        text = "".join(t.text or "" for t in para.iter("Text")).strip()
        if text:
            blocks.append((str(para.get("Type", "Action")), text))
    return blocks


def _text_of(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise fix_input("bad_encoding", "The script is not saved as UTF-8 text.",
                        "Save it as UTF-8 (or export a .docx / .fdx) and retry.") from exc


# --------------------------------------------------------------------------- plain-text parsing


def _is_character(line: str) -> bool:
    name = _EXTENSION.sub("", line).strip()
    letters = [c for c in name if c.isalpha()]
    return bool(letters) and name == name.upper() and len(name) <= 40 and not name.endswith((".", ":", "!", "?"))


def _clean_character(line: str) -> str:
    return _EXTENSION.sub("", line).strip().lstrip("@").strip()


def _clean_heading(line: str) -> str:
    return re.sub(r"^(?:#{1,6}\s+|\.(?=\w))", "", line).strip()


def _text_blocks(lines: list[str]) -> list[tuple[str, str]]:
    """Group lines separated by blank lines into typed blocks (Scene Heading / Character+Dialogue / Action)."""
    blocks: list[tuple[str, str]] = []
    group: list[str] = []
    for line in [*lines, ""]:
        if line.strip():
            group.append(line.strip())
            continue
        if group:
            blocks.extend(_classify(group))
        group = []
    return blocks


def _classify(group: list[str]) -> list[tuple[str, str]]:
    if _HEADING.match(group[0]):
        rest = group[1:]
        head = [("Scene Heading", _clean_heading(group[0]))]
        return head + (_classify(rest) if rest else [])
    if len(group) > 1 and _is_character(group[0]):
        spoken = " ".join(g for g in group[1:] if not (g.startswith("(") and g.endswith(")")))
        return [("Character", _clean_character(group[0])), ("Dialogue", spoken)] if spoken else []
    return [("Action", " ".join(group))]


# --------------------------------------------------------------------------- beats


def _beats_from(blocks: list[tuple[str, str]]) -> tuple[list[dict[str, Any]], list[str]]:
    beats: list[dict[str, Any]] = []
    names: list[str] = []
    current: dict[str, Any] | None = None
    speaker: str | None = None

    def start(heading: str) -> dict[str, Any]:
        beat = {"id": f"b{len(beats) + 1:02d}", "scene_heading": heading, "action": "", "dialogue": []}
        beats.append(beat)
        return beat

    for kind, text in blocks:
        norm = kind.strip().lower()
        if norm == "scene heading":
            current, speaker = start(text), None
            continue
        if current is None:
            current = start("")
        if norm == "character":
            speaker = _clean_character(text)
            if speaker and speaker not in names:
                names.append(speaker)
        elif norm == "dialogue":
            if speaker:
                current["dialogue"].append({"character": speaker, "line": text})
        elif norm == "action":
            speaker = None
            current["action"] = f"{current['action']} {text}".strip()
    return beats, names


def _blocks_for(path: Path) -> list[tuple[str, str]]:
    suffix = path.suffix.lower()
    if suffix == ".fdx":
        return _fdx_blocks(_read_limited(path))
    if suffix == ".docx":
        if path.stat().st_size > MAX_BYTES:
            raise _too_big("script file")
        return _text_blocks(_docx_lines(path))
    return _text_blocks(_text_of(_read_limited(path)).splitlines())


@studio_tool("studio_script_import", ("script", "import"))
def studio_script_import(*, project_dir: str, path: str) -> dict[str, Any]:
    """Import a .txt, .md, .fdx or .docx script into beats.json and list the character names found."""
    root = project_path(project_dir)
    source = Path(path).expanduser()
    if not source.is_file():
        raise fix_input("no_script", "The script file was not found.", "Check the file path and try again.")
    if source.suffix.lower() not in SUPPORTED:
        raise fix_input("unsupported_script", f"Scripts must be one of: {', '.join(SUPPORTED)}.",
                        "Save the script in one of those formats and retry.")
    beats, names = _beats_from(_blocks_for(source))
    if not beats:
        raise fix_input("empty_script", "No scenes or text were found in that script.",
                        "Check that the file has the script text in it.")
    write_json_atomic(root / BEATS_REL, beats)
    return {"ok": True, "path": str(root / BEATS_REL), "beats": len(beats), "characters": names}
