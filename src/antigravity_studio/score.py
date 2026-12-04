"""Music provenance (0.3.2): a film's score must say where it came from, under what licence, and which file it is.

A music file in the mix needs three facts: a ``source`` (for example ``youtube_audio_library``, ``flow_music``,
``licensed_stems`` or ``original``), a ``license`` (text or a URL) and the file's SHA-256. ``score register`` records
them: the file goes into the project, the SHA-256 goes into the project's receipts (stage ``score``), and a movie's
manifest gets a ``music_stems`` entry with the source and licence. The final cut refuses a score that is missing any of
the three, whose file changed after it was registered, or whose source is ``placeholder``. A film with no music
at all is fine and reports ``score: none``. Test beds the studio makes itself are always ``placeholder``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from antigravity_studio import vault
from antigravity_studio.audio_mix import require_ffmpeg
from antigravity_studio.hashing import copy_file_atomic
from antigravity_studio.production_common import fix_input
from antigravity_studio.provenance import artifact_valid_on_disk, load_state
from antigravity_studio.state import record_receipt
from antigravity_studio.tool_registry import studio_tool

MUSIC_DIR = "audio/music"
MUSIC_SUFFIXES = frozenset({".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff"})
PLACEHOLDER_SOURCE = "placeholder"
PLACEHOLDER_SOURCES = frozenset({PLACEHOLDER_SOURCE, "synthetic", "sine", "test", "unknown", "tbd", "todo", "none"})
PLACEHOLDER_LICENSE = "none: a synthetic bed made by the studio for previews, not releasable"
RECEIPT_STAGE = "score"
DEFAULT_GAIN_DB = -6.0
BED_FREQUENCY_HZ = 220
FFMPEG_TIMEOUT_SEC = 120


def _is_placeholder(source: str) -> bool:
    return source.strip().lower() in PLACEHOLDER_SOURCES


def _register_command(project_dir: Path) -> str:
    return (f"agstudio score register --project-dir {project_dir} --path <music file> "
            "--source <where it came from> --license <licence text or URL>")


# --------------------------------------------------------------------------- register


def _place_file(root: Path, path: str, score_id: str) -> str:
    """The file's project-relative path: where it already is, or a copy under audio/music/."""
    src = Path(path).expanduser()
    src = src if src.is_absolute() else root / src
    if not src.is_file():
        raise fix_input("score_missing", f"The music file {path} was not found.",
                        "Give the path to an existing music file (absolute, or inside the project).")
    if src.suffix.lower() not in MUSIC_SUFFIXES:
        raise fix_input("score_not_audio", f"{src.name} is not a music file type.",
                        f"Use one of: {', '.join(sorted(MUSIC_SUFFIXES))}.")
    resolved, base = src.resolve(), root.resolve()
    if resolved.is_relative_to(base):
        return resolved.relative_to(base).as_posix()
    rel = f"{MUSIC_DIR}/{score_id}{src.suffix.lower()}"
    copy_file_atomic(src, base / rel)
    return rel


def _record(root: Path, score_id: str, rel: str, source: str, license_text: str) -> dict[str, Any]:
    result = record_receipt(root, artifact_id=f"music_{score_id}", stage=RECEIPT_STAGE, tool=source[:80],
                            model="registered", rel_file_path=rel,
                            notes=json.dumps({"source": source, "license": license_text}))
    if not result.get("ok"):
        raise fix_input("score_receipt_failed", f"The music file could not be recorded: {result.get('error')}",
                        "Use a file name with only letters, digits, dots, dashes and underscores.")
    return result["receipt"]


def _add_stem(root: Path, score_id: str, rel: str, source: str, license_text: str, gain_db: float) -> None:
    """A movie lists its music in the manifest; a faceless project keeps music in receipts only."""
    found = vault.manifest_file(root)
    if found is None:
        raise fix_input("no_manifest", "No movie or faceless manifest was found in this project.",
                        "Run agstudio movie init (or faceless init) first.")
    if found[1] != "movie":
        return

    def change(manifest: dict[str, Any]) -> None:
        stems = [s for s in manifest["audio"]["music_stems"] if s["id"] != score_id]
        old = next((s for s in manifest["audio"]["music_stems"] if s["id"] == score_id), {})
        entry = {**{k: old[k] for k in ("prompt",) if k in old}, "id": score_id, "path": rel, "source": source,
                 "license": license_text, "gain_db": gain_db}
        manifest["audio"]["music_stems"] = [*stems, entry]

    try:
        vault.update_manifest(root, change)
    except ValueError as exc:
        raise fix_input("score_manifest_rejected", f"The manifest would not accept this music entry: {exc}",
                        "Fix the score id or remove an unused music entry, then register again.") from exc


def register_score(
    project_dir: Path | str, path: str, source: str, license_text: str, score_id: str = "score",
    gain_db: float = DEFAULT_GAIN_DB,
) -> dict[str, Any]:
    """Record a music file with its source, licence and SHA-256 (see the module docstring)."""
    root = Path(project_dir).expanduser()
    if not source.strip() or not license_text.strip():
        raise fix_input("score_needs_provenance", "A music file needs a source and a licence.",
                        "Say where it came from (for example youtube_audio_library, flow_music, licensed_stems "
                        "or original) and give the licence text or a URL.")
    if not vault.is_valid_id(score_id):
        raise fix_input("bad_score_id", f"'{score_id}' is not a valid score id.",
                        "Use 2 to 64 lowercase letters, digits, dashes or underscores.")
    rel = _place_file(root, path, score_id)
    receipt = _record(root, score_id, rel, source.strip(), license_text.strip())
    _add_stem(root, score_id, rel, source.strip(), license_text.strip(), gain_db)
    placeholder = _is_placeholder(source)
    out = {"ok": True, "score_id": score_id, "path": rel, "sha256": receipt["sha256"], "source": source.strip(),
           "license": license_text.strip(), "placeholder": placeholder}
    if placeholder:
        out["warning"] = "This is a placeholder: the final cut will refuse it until real music is registered."
    return out


def make_placeholder_bed(project_dir: Path | str, seconds: float = 10.0, score_id: str = "placeholder_bed",
                         ) -> dict[str, Any]:
    """A synthetic sine bed for previews. Always registered as ``placeholder``, so the final cut refuses it."""
    root = Path(project_dir).expanduser()
    out = root / MUSIC_DIR / f"{score_id}.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [require_ffmpeg(), "-y", "-v", "error", "-f", "lavfi", "-i",
           f"sine=frequency={BED_FREQUENCY_HZ}:sample_rate=48000:duration={max(1.0, seconds):.2f}",
           "-af", "volume=-18dB", str(out)]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                         timeout=FFMPEG_TIMEOUT_SEC)
    if res.returncode != 0:
        raise fix_input("placeholder_failed", "The placeholder bed could not be made.",
                        "Check that ffmpeg works.") from None
    return register_score(root, out.relative_to(root).as_posix(), PLACEHOLDER_SOURCE, PLACEHOLDER_LICENSE, score_id)


# --------------------------------------------------------------------------- check


def _receipt_for(state: dict[str, Any], rel: str) -> tuple[str, dict[str, Any]] | None:
    for aid, rec in (state.get("receipts") or {}).items():
        if isinstance(rec, dict) and rec.get("file_path") == rel:
            return aid, rec
    return None


def _entries(root: Path, manifest: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    """Movie: the manifest's music files that exist. Faceless: every score receipt."""
    if manifest.get("kind") == "faceless":
        out = []
        for aid, rec in (state.get("receipts") or {}).items():
            if isinstance(rec, dict) and rec.get("stage") == RECEIPT_STAGE:
                try:
                    notes = json.loads(rec.get("notes") or "{}")
                except ValueError:
                    notes = {}
                out.append({"id": aid.removeprefix("music_"), "path": rec.get("file_path", ""),
                            "source": str(notes.get("source", "")), "license": str(notes.get("license", ""))})
        return out
    stems = (manifest.get("audio") or {}).get("music_stems") or []
    return [{k: s.get(k, "") for k in ("id", "path", "source", "license")} for s in stems
            if isinstance(s, dict) and (root / str(s.get("path", ""))).is_file()]


def _problems(root: Path, state: dict[str, Any], entry: dict[str, Any]) -> list[str]:
    name = f"Music '{entry['id']}' ({entry['path']})"
    found = _receipt_for(state, entry["path"])
    problems = []
    if _is_placeholder(str(entry["source"])) or not str(entry["source"]).strip():
        source = str(entry["source"]).strip()
        problems.append(f"{name} is a placeholder, not releasable music." if source else f"{name} has no source.")
    if not str(entry["license"]).strip():
        problems.append(f"{name} has no licence.")
    if found is None:
        problems.append(f"{name} has no SHA-256 receipt.")
    elif not artifact_valid_on_disk(root, state, found[0], entry["path"]):
        problems.append(f"{name} changed or went missing after it was registered (its SHA-256 no longer matches).")
    return problems


def score_findings(project_dir: Path | str, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """{"status": "none" | "ok" | "fail", "entries": [...], "issues": [...]} for the project's music."""
    root = Path(project_dir).expanduser()
    try:
        data = manifest if manifest is not None else vault.load_manifest(root)
    except (FileNotFoundError, ValueError):
        return {"status": "none", "entries": [], "issues": []}
    state = load_state(root)
    entries = _entries(root, data, state)
    issues = [p for e in entries for p in _problems(root, state, e)]
    if issues:
        issues.append(f"Fix it with: {_register_command(root)}")
    status = "fail" if issues else ("ok" if entries else "none")
    shown = [{**e, "sha256": (_receipt_for(state, e["path"]) or ("", {}))[1].get("sha256")} for e in entries]
    return {"status": status, "entries": shown, "issues": issues}


def provenance_error(project_dir: Path | str, manifest: dict[str, Any] | None = None) -> str | None:
    """A plain sentence for the mix and the final cut when the score fails its check, else None."""
    found = score_findings(project_dir, manifest)
    if found["status"] != "fail":
        return None
    return "The score has no provenance, so the final cut was not made. " + " ".join(found["issues"])


@studio_tool("studio_score_register", ("score", "register"))
def studio_score_register(
    *, project_dir: str, path: str, source: str, license: str, score_id: str = "score",
    gain_db: float = DEFAULT_GAIN_DB,
) -> dict[str, Any]:
    """Record a music file with its source (youtube_audio_library, flow_music, licensed_stems, original), licence and SHA-256."""
    return register_score(project_dir, path, source, license, score_id, gain_db)
