"""The parts of review/index.html that are useful before any keyframe exists (0.3.2).

A six-step progress bar from the real stage state, the cast / product / location / style plates with approved or
pending badges, the take evidence (contact strip, per-moment findings, speech note) and the conversation timeline.
Everything is self-contained (base64 thumbnails, no script, no external file) and every text is escaped.
"""

from __future__ import annotations

import base64
import html
import io
import json
from pathlib import Path
from typing import Any

from antigravity_studio import stage_graph
from antigravity_studio.project_view import safe_file

ASSET_THUMB_PX = 200
STRIP_THUMB_PX = 960
CONVERSATION_REL = "review/conversation.jsonl"
CONVERSATION_MAX = 500
MESSAGE_FILES_MAX = 12
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
CHARACTER_VIEWS = ("front", "three_quarter", "profile")
PRODUCT_VIEWS = ("front", "three_quarter", "back", "detail_macro", "in_hand")
STEPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Cast & world", ("cast", "bible")),
    ("Scene breakdown", ("story", "beat_sheet")),
    ("Storyboard", ("keyframes", "storyboard_approval")),
    ("Shots", ("animation", "voice")),
    ("Cut", ("rough_cut", "director_cut", "final_cut")),
    ("Export", ("export",)),
)
_WAITING = {"needs_approval": "waiting for your approval", "stale": "needs redoing", "failed": "failed",
            "running": "running"}

STYLE = (
    ".steps{display:flex;gap:6px;list-style:none;padding:0;margin:12px 0;flex-wrap:wrap}"
    ".step{flex:1;min-width:130px;padding:8px 10px;border-radius:6px;background:#e8e6e0;color:#777}"
    ".step .n{display:inline-block;width:20px;height:20px;line-height:20px;text-align:center;"
    "border-radius:50%;background:#bbb;color:#fff;font-size:12px;margin-right:6px}"
    ".step small{display:block;font-size:12px}"
    ".step.done{background:#dff3e4;color:#1a7f37}.step.done .n{background:#1a7f37}"
    ".step.current{background:#fff3cd;color:#7a5c00;border:1px solid #e0b400}.step.current .n{background:#9a6700}"
    ".asset{background:#fff;border:1px solid #ddd;border-radius:8px;padding:8px;margin:8px 0}"
    ".asset h3{margin:0 0 6px;font-size:15px}.kind{color:#777;font-weight:normal;font-size:12px}"
    ".badge{font-size:11px;padding:1px 7px;border-radius:10px;margin-left:6px}"
    ".badge.approved{background:#dff3e4;color:#1a7f37}.badge.pending{background:#fff3cd;color:#7a5c00}"
    ".plates{display:flex;gap:8px;flex-wrap:wrap}.plates figure{margin:0;width:140px;font-size:12px}"
    ".plates img{width:100%;border-radius:4px;display:block}"
    ".msg{border-left:4px solid #bbb;background:#fff;padding:6px 10px;margin:8px 0;border-radius:4px}"
    ".msg.studio{border-color:#3b6fd4}.msg.person{border-color:#1a7f37}"
    ".msg .who{font-size:12px;color:#555}.msg p{margin:4px 0;white-space:pre-wrap}"
    ".msg img{height:110px;border-radius:4px;margin:2px}.strip img{width:100%;max-width:960px;border-radius:4px}"
    ".note{color:#7a5c00}"
)


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def thumb_uri(path: Path, px: int = 360) -> str | None:
    """A small base64 JPEG so the page needs no other file. None when the image cannot be read."""
    try:
        from PIL import Image

        with Image.open(path) as img:
            img = img.convert("RGB")
            img.thumbnail((px, px))
            buffer = io.BytesIO()
            img.save(buffer, "JPEG", quality=80)
    except Exception:  # noqa: BLE001 - a broken image must not stop the page; the card shows a placeholder
        return None
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


# --------------------------------------------------------------------------- progress


def _node_states(project_dir: Path) -> dict[str, str] | None:
    try:
        return {node: str(entry.get("state", "todo")) for node, entry in stage_graph.observe(project_dir).items()}
    except Exception:  # noqa: BLE001 - the page must open even when the stage state cannot be read
        return None


def step_rows(project_dir: Path) -> list[tuple[str, str, str]]:
    """(label, done|current|pending, detail) for the six pipeline steps, from stage_graph's real state."""
    states = _node_states(project_dir)
    if states is None:
        return [(label, "current" if i == 0 else "pending", "stage state unavailable")
                for i, (label, _) in enumerate(STEPS)]
    done = [all(states.get(n) == "approved" for n in nodes) for _, nodes in STEPS]
    current = next((i for i, flag in enumerate(done) if not flag), -1)
    rows = []
    for i, (label, nodes) in enumerate(STEPS):
        kind = "done" if done[i] else ("current" if i == current else "pending")
        waiting = next((_WAITING[states[n]] for n in nodes if states.get(n) in _WAITING), "")
        rows.append((label, kind, waiting if kind == "current" else ""))
    return rows


def pipeline_html(project_dir: Path) -> str:
    items = "".join(
        f"<li class=\"step {kind}\"><span class=\"n\">{i}</span> {esc(label)}"
        f"<small>{esc(detail or kind)}</small></li>"
        for i, (label, kind, detail) in enumerate(step_rows(project_dir), start=1))
    return f"<section id=\"pipeline\"><h2>Where the film stands</h2><ol class=\"steps\">{items}</ol></section>"


# --------------------------------------------------------------------------- assets


def _plate(project_dir: Path, label: str, rel: Any) -> str:
    image = safe_file(project_dir, rel)
    uri = thumb_uri(image, ASSET_THUMB_PX) if image else None
    picture = (f"<img alt=\"{esc(label)}\" src=\"{uri}\">" if uri
               else f"<div class=\"ph\">{esc('not made yet' if not rel else 'missing')}</div>")
    return f"<figure>{picture}<figcaption>{esc(label)}</figcaption></figure>"


def _asset(project_dir: Path, kind: str, name: str, approved: bool, plates: list[tuple[str, Any]]) -> str:
    badge = "approved" if approved else "pending"
    body = "".join(_plate(project_dir, label, rel) for label, rel in plates) or "<span class=\"meta\">no plates yet</span>"
    return (f"<div class=\"asset\"><h3>{esc(name)} <span class=\"kind\">{esc(kind)}</span>"
            f"<span class=\"badge {badge}\">{badge}</span></h3><div class=\"plates\">{body}</div></div>")


def _character_plates(item: dict[str, Any]) -> list[tuple[str, Any]]:
    views = item.get("views") if isinstance(item.get("views"), dict) else {}
    plates: list[tuple[str, Any]] = [(v, views.get(v)) for v in CHARACTER_VIEWS if v in views]
    plates += [(f"outfit {o.get('id', '')}", o.get("plate")) for o in item.get("outfits") or []
               if isinstance(o, dict) and o.get("plate")]
    if item.get("turnaround_sheet"):
        plates.append(("turnaround", item["turnaround_sheet"]))
    return plates


def _legacy_cast(manifest: dict[str, Any], known: set[str]) -> list[dict[str, Any]]:
    return [{"id": m.get("id"), "name": m.get("name") or m.get("id"), "approved": True,
             "views": {}, "_refs": m.get("reference_images") or []}
            for m in manifest.get("cast_vault") or [] if isinstance(m, dict) and m.get("id") not in known]


def assets_html(project_dir: Path, manifest: dict[str, Any]) -> str:
    vault = manifest.get("asset_vault") if isinstance(manifest.get("asset_vault"), dict) else {}
    chars = [c for c in vault.get("characters") or [] if isinstance(c, dict)]
    chars += _legacy_cast(manifest, {str(c.get("id")) for c in chars})
    cards = []
    for item in chars:
        plates = _character_plates(item) or [(f"reference {i}", r) for i, r in enumerate(item.get("_refs") or [], 1)]
        cards.append(_asset(project_dir, "character", item.get("name") or item.get("id"), bool(item.get("approved")), plates))
    for item in (p for p in vault.get("products") or [] if isinstance(p, dict)):
        views = item.get("views") if isinstance(item.get("views"), dict) else {}
        cards.append(_asset(project_dir, "product", item.get("name") or item.get("id"), bool(item.get("approved")),
                            [(v, views[v]) for v in PRODUCT_VIEWS if v in views]))
    for item in (p for p in vault.get("locations") or [] if isinstance(p, dict)):
        cards.append(_asset(project_dir, "location", item.get("name") or item.get("id"), bool(item.get("approved")),
                            [(f"plate {i}", r) for i, r in enumerate(item.get("plates") or [], 1)]))
    bible = vault.get("style_bible") if isinstance(vault.get("style_bible"), dict) else {}
    if bible.get("text") or bible.get("plates"):
        cards.append(_asset(project_dir, "style bible", "Style", bool(bible.get("approved")),
                            [(f"plate {i}", r) for i, r in enumerate(bible.get("plates") or [], 1)]))
    body = "".join(cards) or ("<p class=\"meta\">Nothing here yet. Create the cast, products, locations and the "
                              "style bible first (agstudio cast create, product create, location create, bible create).</p>")
    return f"<section id=\"assets\"><h2>Cast, products, locations and style</h2>{body}</section>"


# --------------------------------------------------------------------------- take evidence


def _frame_line(frames: list[Any]) -> str:
    return ", ".join(f"{f.get('t_sec')} s {f.get('verdict')}" for f in frames if isinstance(f, dict))


def take_evidence_html(project_dir: Path, shot_id: str, take: dict[str, Any]) -> str:
    """The contact strip, the per-moment verdicts and the speech note for one take; empty when it has none."""
    take_id = str(take.get("id", ""))
    parts: list[str] = []
    strip = safe_file(project_dir, take.get("evidence_strip"))
    uri = thumb_uri(strip, STRIP_THUMB_PX) if strip else None
    if uri:
        parts.append(f"<div class=\"strip\"><img alt=\"Contact strip for {esc(shot_id)} {esc(take_id)}\" src=\"{uri}\"></div>")
    gates = take.get("gates") if isinstance(take.get("gates"), dict) else {}
    findings = gates.get("frame_findings") if isinstance(gates.get("frame_findings"), dict) else {}
    if findings.get("frames"):
        worst = f" Worst moment: {esc(findings.get('worst_t_sec'))} s." if findings.get("verdict") != "PASS" else ""
        parts.append(f"<p class=\"meta\">Frames checked: {esc(_frame_line(findings['frames']))}.{worst}</p>")
    if findings.get("note"):
        parts.append(f"<p class=\"note\">{esc(findings['note'])}</p>")
    if take.get("speech_detected"):
        speech = take.get("speech") if isinstance(take.get("speech"), dict) else {}
        parts.append(f"<p class=\"note\">Speech detected ({esc(speech.get('method', '?'))}) on a shot meant to be silent. "
                     f"The cut uses the muted copy {esc(take.get('cut_path', ''))}; the original is kept.</p>")
    if not parts:
        return ""
    return f"<div class=\"evidence\"><strong>Take {esc(take_id)}</strong>{''.join(parts)}</div>"


# --------------------------------------------------------------------------- conversation


def _read_conversation(project_dir: Path) -> tuple[list[dict[str, Any]], int] | None:
    path = project_dir / CONVERSATION_REL
    if not path.is_file():
        return None
    entries: list[dict[str, Any]] = []
    unreadable = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            unreadable += 1
            continue
        if isinstance(item, dict):
            entries.append(item)
        else:
            unreadable += 1
    if entries and all(isinstance(e.get("ts"), str) and e["ts"] for e in entries):
        entries.sort(key=lambda e: e["ts"])  # stable: equal times keep file order
    return entries[-CONVERSATION_MAX:], unreadable


def _file_chip(project_dir: Path, rel: Any) -> str:
    name = str(rel)
    path = safe_file(project_dir, rel)
    if path is None:
        return f"<span class=\"meta\">{esc(name)} (not found)</span> "
    uri = thumb_uri(path, ASSET_THUMB_PX) if path.suffix.lower() in IMAGE_SUFFIXES else None
    return f"<img alt=\"{esc(name)}\" src=\"{uri}\"> " if uri else f"<span class=\"meta\">{esc(name)}</span> "


def _message(project_dir: Path, entry: dict[str, Any]) -> str:
    role = str(entry.get("role"))
    kind = role if role in ("studio", "person") else "other"
    files = entry.get("files") if isinstance(entry.get("files"), list) else []
    chips = "".join(_file_chip(project_dir, f) for f in files[:MESSAGE_FILES_MAX])
    who = {"studio": "Studio", "person": "You"}.get(kind, esc(role))
    when = ", ".join(esc(entry[k]) for k in ("ts", "stage") if entry.get(k))
    files_html = f"<div class=\"files\">{chips}</div>" if chips else ""
    return (f"<div class=\"msg {kind}\"><div class=\"who\">{who} <span class=\"meta\">{when}</span></div>"
            f"<p>{esc(entry.get('text', ''))}</p>{files_html}</div>")


def conversation_html(project_dir: Path) -> str:
    read = _read_conversation(project_dir)
    if read is None or not read[0]:
        body = "<p class=\"meta\">No conversation yet. Messages between you and the studio appear here as the film moves.</p>"
    else:
        entries, unreadable = read
        skipped = (f"<p class=\"meta\">{unreadable} line{'s' if unreadable != 1 else ''} could not be read.</p>"
                   if unreadable else "")
        body = "".join(_message(project_dir, e) for e in entries) + skipped
    return f"<section id=\"conversation\"><h2>Conversation</h2>{body}</section>"
