"""E3: a single static review page (``review/index.html``) a non-technical person can open in a browser.

It lists the storyboard keyframes, every take with its gate results, the five identity judgements, the
spend so far and, for each item, the exact ``agstudio`` command to approve or reshoot it. There is no
server and no script: the buttons of an older design are plain text commands you copy.
"""

from __future__ import annotations

import base64
import html
import io
from pathlib import Path
from typing import Any

from antigravity_studio import budget
from antigravity_studio.hashing import utc_now_iso
from antigravity_studio.project_view import (
    judgements_of,
    keyframe_of,
    keyframe_rel,
    load_manifest,
    number,
    project_path,
    report_judgements,
    safe_file,
    shell_quote,
    shots_of,
)
from antigravity_studio.tool_registry import studio_tool

REVIEW_REL = "review/index.html"
THUMB_PX = 360
DIMENSIONS = ("face", "wardrobe", "product", "location", "style")
_STYLE = (
    "body{font:15px/1.5 system-ui,sans-serif;margin:0;padding:24px;background:#f6f4ef;color:#1d1d1f}"
    "h1{margin:0 0 4px}h2{margin-top:32px}.meta{color:#555}"
    ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}"
    ".card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:8px}"
    ".card img{width:100%;border-radius:4px;display:block}"
    ".ph{background:#e8e6e0;height:120px;display:flex;align-items:center;justify-content:center;color:#777}"
    "table{border-collapse:collapse;width:100%;background:#fff;margin:6px 0 12px}"
    "td,th{border:1px solid #ddd;padding:4px 8px;text-align:left;font-size:13px}"
    "code{display:block;background:#1d1d1f;color:#f1f1f1;padding:6px 8px;border-radius:4px;"
    "margin:4px 0;user-select:all;overflow-x:auto;white-space:pre}"
    ".PASS{color:#1a7f37}.FAIL{color:#b3261e}.LOOK,.UNSCORABLE{color:#9a6700}"
)


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _thumb_uri(path: Path) -> str | None:
    """A small base64 JPEG so the page needs no other file. None when the image cannot be read."""
    try:
        from PIL import Image

        with Image.open(path) as img:
            img = img.convert("RGB")
            img.thumbnail((THUMB_PX, THUMB_PX))
            buffer = io.BytesIO()
            img.save(buffer, "JPEG", quality=80)
    except Exception:  # noqa: BLE001 - a broken image must not stop the page; the card shows a placeholder
        return None
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _cmd(project: str, template: str, **names: str) -> str:
    return template.format(project=project, **{k: shell_quote(v) for k, v in names.items()})


def _score(value: Any) -> str:
    num = number(value)
    return f"{num:.2f}" if num is not None else "-"


def _judgement_rows(items: list[dict[str, Any]]) -> str:
    by_dim = {str(j.get("dimension")): j for j in items}
    rows = []
    for dim in DIMENSIONS:
        item = by_dim.get(dim, {})
        status = str(item.get("status") or "not judged")
        rows.append(
            f"<tr><td>{_e(dim)}</td><td class=\"{_e(status)}\">{_e(status)}</td>"
            f"<td>{_e(_score(item.get('score')))}</td><td>{_e(item.get('reason', ''))}</td></tr>"
        )
    return ("<table><tr><th>Judgement</th><th>Status</th><th>Score</th><th>Why</th></tr>"
            + "".join(rows) + "</table>")


def _takes_table(shot: dict[str, Any], project: str, shot_id: str) -> str:
    takes = [t for t in (shot.get("takes") or []) if isinstance(t, dict)]
    if not takes:
        return "<p class=\"meta\">No takes yet.</p>"
    rows = []
    for take in takes:
        gates = judgements_of(take)
        gate_text = ", ".join(
            f"{g.get('dimension', '?')}: {g.get('status', '?')} ({_score(g.get('score'))})" for g in gates
        ) or "no gate results yet"
        take_id = str(take.get("id", ""))
        choose = _cmd(project, "agstudio take choose --project-dir {project} --shot-id {shot} --take-id {take}",
                      shot=shot_id, take=take_id)
        rows.append(
            f"<tr><td>{_e(take_id)}{' (chosen)' if take.get('chosen') else ''}</td>"
            f"<td>{_e(take.get('lane', ''))} {_e(take.get('model', ''))}</td>"
            f"<td>{_e(take.get('path', ''))}</td><td>{_e(gate_text)}</td><td><code>{_e(choose)}</code></td></tr>"
        )
    return ("<table><tr><th>Take</th><th>Lane / model</th><th>File</th><th>Gates</th><th>Pick this take</th></tr>"
            + "".join(rows) + "</table>")


def _judgements_for(project_dir: Path, shot: dict[str, Any]) -> list[dict[str, Any]]:
    from_shot = judgements_of(shot)
    if from_shot:
        return from_shot
    from_kf = judgements_of(keyframe_of(shot))
    if from_kf:
        return from_kf
    from_report = report_judgements(project_dir, shot)  # the saved Gate 2A report for this exact keyframe
    if from_report:
        return from_report
    for take in reversed([t for t in (shot.get("takes") or []) if isinstance(t, dict)]):
        found = judgements_of(take)
        if found:
            return found
    return []


def _shot_card(project_dir: Path, shot: dict[str, Any]) -> str:
    shot_id = str(shot.get("id", "?"))
    rel = keyframe_rel(shot)
    image = safe_file(project_dir, rel)
    uri = _thumb_uri(image) if image else None
    picture = (f"<img alt=\"Keyframe for {_e(shot_id)}\" src=\"{uri}\">" if uri
               else "<div class=\"ph\">no keyframe yet</div>")
    status = keyframe_of(shot).get("status", "todo")
    return (f"<div class=\"card\"><a href=\"#shot-{_e(shot_id)}\">{picture}</a>"
            f"<strong>{_e(shot_id)}</strong> <span class=\"meta\">keyframe: {_e(status)}</span></div>")


def _shot_section(project_dir: Path, shot: dict[str, Any]) -> str:
    project = shell_quote(str(project_dir))
    shot_id = str(shot.get("id", "?"))
    approve = _cmd(project, "agstudio storyboard approve --project-dir {project} --shot-ids {shot}", shot=shot_id)
    reshoot = _cmd(project, "agstudio shot reshoot --project-dir {project} --shot-id {shot} --reason \"describe what to fix\"", shot=shot_id)
    prompt = shot.get("prompt")
    return (
        f"<section id=\"shot-{_e(shot_id)}\"><h2>Shot {_e(shot_id)}</h2>"
        f"<p class=\"meta\">{_e(shot.get('duration_sec', ''))} s. {_e(prompt) if prompt else ''}</p>"
        + _judgement_rows(_judgements_for(project_dir, shot))
        + _takes_table(shot, project, shot_id)
        + f"<p>Approve the keyframe:</p><code>{_e(approve)}</code>"
        + f"<p>Reshoot this shot only:</p><code>{_e(reshoot)}</code></section>"
    )


def _cost_line(project_dir: Path) -> str:
    try:
        spent = budget.status(project_dir)
    except Exception:  # noqa: BLE001 - an unreadable budget file must not block the review page
        return "Cost so far: unavailable (the budget file could not be read)."
    return f"Cost so far: ${spent['spent_usd']:.2f} of a ${spent['cap_usd']:.2f} limit."


def build_html(project_dir: Path, manifest_name: str, manifest: dict[str, Any]) -> str:
    shots = shots_of(manifest)
    title = str(manifest.get("title") or manifest.get("project_id") or "Untitled project")
    cards = "".join(_shot_card(project_dir, s) for s in shots) or "<p>This project has no shots yet.</p>"
    sections = "".join(_shot_section(project_dir, s) for s in shots)
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>Review: {_e(title)}</title><style>{_STYLE}</style></head><body>"
        f"<h1>Review: {_e(title)}</h1>"
        f"<p class=\"meta\">Built {_e(utc_now_iso())} from {_e(manifest_name)}. {_e(_cost_line(project_dir))}</p>"
        "<p>Look at each shot, then copy the command you want and run it in a terminal "
        "(or give it to your AI agent). This page is a snapshot: run review-page again to refresh it.</p>"
        f"<h2>Storyboard</h2><div class=\"grid\">{cards}</div>{sections}</body></html>\n"
    )


@studio_tool("studio_review_page", ("review-page",))
def studio_review_page(*, project_dir: str) -> dict[str, Any]:
    """Write review/index.html: storyboard, takes, gate scores, cost and copy-paste approve/reshoot commands."""
    root = project_path(project_dir)
    name, manifest = load_manifest(root)
    out = root / REVIEW_REL
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_html(root, name, manifest), encoding="utf-8")
    return {"ok": True, "path": str(out), "relative_path": REVIEW_REL, "shots": len(shots_of(manifest))}
