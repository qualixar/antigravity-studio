"""Dual-interface CLI (`agstudio`) with structured JSON error handling and human-readable mode."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from antigravity_studio import __version__, tool_profiles
from antigravity_studio.doctor import run_doctor
from antigravity_studio.downloads import watch_downloads
from antigravity_studio.export import export_desktop
from antigravity_studio.gates import run_all_gates, run_cast_drift_gate
from antigravity_studio.hashing import read_json
from antigravity_studio.hyperframes_engine import render_brand_reveal_video, render_endcard_video
from antigravity_studio.manifest import validate_manifest, write_starter_project
from antigravity_studio.mcp_server import run_mcp_server
from antigravity_studio.media import master_commercial
from antigravity_studio.movie import movie_status, run_movie_cast_check, write_movie_project
from antigravity_studio.movie_manifest import MOVIE_MANIFEST, validate_movie_manifest
from antigravity_studio.movie_mix import movie_mix
from antigravity_studio.originality import verify_copyright
from antigravity_studio.plugin_install import LAUNCHERS, TARGETS, install_plugin
from antigravity_studio.recordly import control_recordly
from antigravity_studio.reel import render_short_reel
from antigravity_studio.skills_install import COMPANIONS, SKILL_TARGETS, install_skills
from antigravity_studio.state import (
    compute_next_step,
    ingest_downloaded_file,
    record_attempt_failure,
    record_receipt,
    record_user_review,
    set_execution_mode,
    summarize_status,
)
from antigravity_studio.tool_registry import add_cli_commands, run_cli_tool


class _StructuredArgumentParser(argparse.ArgumentParser):
    """Emit structured JSON on parse errors when --json is present in argv."""

    def error(self, message: str) -> None:
        if "--json" in sys.argv:
            print(json.dumps({"ok": False, "error": message, "code": "USAGE_ERROR"}, indent=2))
            raise SystemExit(2)
        super().error(message)


def _format_human(payload: dict[str, Any]) -> str:
    ok = payload.get("ok", payload.get("passed", True))
    status_label = "OK" if ok else "FAIL"
    lines = [f"[{status_label}]"]
    for key in (
        "project_id",
        "title",
        "execution_mode",
        "stage",
        "action",
        "artifact_id",
        "artifact_sha256",
        "drift_strip_path",
        "review_status",
        "feedback",
        "warning",
        "summary",
        "message",
        "error",
        "code",
        "review_prompt",
        "instruction",
        "reel_path",
        "master_path",
        "package_dir",
        "next_step",
    ):
        if key in payload and payload[key] not in (None, ""):
            lines.append(f"  {key}: {payload[key]}")
    if len(lines) == 1:  # registry tools: show their plain top-level facts instead of a bare status
        for key, value in payload.items():
            if key != "ok" and isinstance(value, str | int | float | bool) and value not in ("", None):
                lines.append(f"  {key}: {value}")
    if payload.get("pending_change_requests"):
        lines.append("  pending_change_requests:")
        for item in payload["pending_change_requests"]:
            lines.append(f"    - {item.get('artifact_id')}: {item.get('feedback', '')}")
    if payload.get("instructions"):
        lines.append("  instructions:")
        for item in payload["instructions"]:
            lines.append(f"    - {item}")
    if isinstance(payload.get("ingested"), list):
        lines.append(f"  ingested: {len(payload['ingested'])} file(s)")
        for item in payload["ingested"]:
            lines.append(f"    - [{item.get('kind')}] {item.get('dest')}")
    if isinstance(payload.get("steps"), list):
        lines.append("  steps:")
        for item in payload["steps"]:
            if not isinstance(item, dict):
                continue
            lines.append(f"    [{'OK' if item.get('ok') else 'FAIL'}] {item.get('step')}: {item.get('detail', '')}")
            if item.get("fix"):
                lines.append(f"        fix: {item['fix'].get('command') or item['fix']}")
    if payload.get("issues"):
        lines.append("  issues:")
        for issue in payload["issues"]:
            lines.append(f"    - {issue}")
    if "report" in payload and isinstance(payload["report"], dict):
        lines.append("  gates:")
        for g in payload["report"].get("gates", []):
            badge = "PASS" if g.get("passed") else "FAIL"
            lines.append(f"    [{badge}] {g.get('gate_id')}: {g.get('summary')}")
    return "\n".join(lines)


def _emit(payload: dict[str, Any], as_json: bool) -> int:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(_format_human(payload))
    ok = payload.get("ok", payload.get("passed", True))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = _StructuredArgumentParser(
        prog="agstudio",
        description="Antigravity Studio: verified AI film, movie & Shorts studio (CLI + MCP + 7 Reliability Gates).",
    )
    parser.add_argument("--version", action="version", version=f"agstudio {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_mcp = sub.add_parser("mcp", help="Run the Antigravity Studio MCP server over stdio (no other stdout output).")
    p_mcp.add_argument("--profile", default=None,
                       help="Tool profile(s) to list, comma-separated: " + ", ".join(tool_profiles.profile_names())
                       + f". Default all, or ${tool_profiles.ENV_VAR}. Trimmed profiles reach every tool through "
                       "studio_tool_call.")
    p_mcp.add_argument("--list-profiles", action="store_true",
                       help="Print each profile's tool count and exit (does not start the server).")
    p_mcp.add_argument("--json", action="store_true", dest="as_json")

    p_doc = sub.add_parser("doctor", help="Verify ffmpeg, HyperFrames, live Chrome CDP, Recordly, and MCPs.")
    p_doc.add_argument("--json", action="store_true", dest="as_json")

    p_init = sub.add_parser("init", help="Scaffold a project directory with KAIRO starter manifest.")
    p_init.add_argument("project_dir", type=str)
    p_init.add_argument("--project-id", default="kairo-made-to-stay")
    p_init.add_argument("--mode", choices=["director", "autopilot"], default="director", help="Execution mode (default: director).")
    p_init.add_argument("--force", action="store_true", help="Overwrite an existing studio.manifest.json.")
    p_init.add_argument("--json", action="store_true", dest="as_json")

    p_mode = sub.add_parser("mode", help="Switch project execution mode between director and autopilot.")
    p_mode.add_argument("project_dir", type=str)
    p_mode.add_argument("execution_mode", choices=["director", "autopilot"])
    p_mode.add_argument("--json", action="store_true", dest="as_json")

    p_rev = sub.add_parser("review", help="Record user approval or creative feedback for an artifact (Director Mode).")
    p_rev.add_argument("project_dir", type=str)
    p_rev.add_argument("--artifact", required=True, dest="artifact_id")
    rev_group = p_rev.add_mutually_exclusive_group(required=True)
    rev_group.add_argument("--approve", action="store_true", help="Approve the current artifact SHA-256 and advance.")
    rev_group.add_argument("--feedback", type=str, default=None, help="Request creative changes with specific direction.")
    p_rev.add_argument("--expected-sha256", type=str, default=None, help="Require exact SHA-256 match before recording decision.")
    p_rev.add_argument("--json", action="store_true", dest="as_json")

    p_val = sub.add_parser("validate", help="Run Gate 1: validate studio.manifest.json contract.")
    p_val.add_argument("project_dir", type=str)
    p_val.add_argument("--json", action="store_true", dest="as_json")

    p_st = sub.add_parser("status", help="Show SHA-256 verified artifact progress.")
    p_st.add_argument("project_dir", type=str)
    p_st.add_argument("--json", action="store_true", dest="as_json")

    p_next = sub.add_parser("next", help="Return deterministic next production step.")
    p_next.add_argument("project_dir", type=str)
    p_next.add_argument("--json", action="store_true", dest="as_json")

    p_rec = sub.add_parser("receipt", help="Record SHA-256 receipt for an existing project artifact.")
    p_rec.add_argument("project_dir", type=str)
    p_rec.add_argument("--id", required=True, dest="artifact_id")
    p_rec.add_argument("--stage", required=True)
    p_rec.add_argument("--tool", required=True)
    p_rec.add_argument("--model", required=True)
    p_rec.add_argument("--file", required=True, dest="rel_file_path")
    p_rec.add_argument("--prompt", default="")
    p_rec.add_argument("--duration", type=float, default=None)
    p_rec.add_argument("--notes", default="")
    p_rec.add_argument("--json", action="store_true", dest="as_json")

    p_fail = sub.add_parser("record-failure", help="Record a rejected generation attempt against the retry cap.")
    p_fail.add_argument("project_dir", type=str)
    p_fail.add_argument("--id", required=True, dest="artifact_id")
    p_fail.add_argument("--reason", required=True)
    p_fail.add_argument("--json", action="store_true", dest="as_json")

    p_ing = sub.add_parser("ingest", help="Atomically ingest a downloaded browser file into canonical project slot.")
    p_ing.add_argument("project_dir", type=str)
    p_ing.add_argument("--source", required=True)
    p_ing.add_argument("--id", required=True, dest="artifact_id")
    p_ing.add_argument("--stage", required=True)
    p_ing.add_argument("--tool", required=True)
    p_ing.add_argument("--model", required=True)
    p_ing.add_argument("--dest", required=True, dest="dest_rel_path")
    p_ing.add_argument("--prompt", default="")
    p_ing.add_argument("--notes", default="")
    p_ing.add_argument("--json", action="store_true", dest="as_json")

    p_dr = sub.add_parser("drift", help="Run Gate 2: cast & prop anti-drift keyframe verification.")
    p_dr.add_argument("project_dir", type=str)
    p_dr.add_argument("--shot", default=None, dest="shot_id")
    p_dr.add_argument("--json", action="store_true", dest="as_json")

    p_hf = sub.add_parser("render-endcard", help="Render deterministic HyperFrames commercial endcard.")
    p_hf.add_argument("project_dir", type=str)
    p_hf.add_argument("--output", default=None)
    p_hf.add_argument("--no-hyperframes", action="store_true")
    p_hf.add_argument("--json", action="store_true", dest="as_json")

    p_br = sub.add_parser("render-brand-reveal", help="Render shot_07 Pomelli + Stitch brand reveal composite.")
    p_br.add_argument("project_dir", type=str)
    p_br.add_argument("--shot", default=None, dest="shot_id")
    p_br.add_argument("--output", default=None)
    p_br.add_argument("--json", action="store_true", dest="as_json")

    p_ms = sub.add_parser("master", help="Normalize all shots, mix verified score, and master to -14.0 LUFS.")
    p_ms.add_argument("project_dir", type=str)
    p_ms.add_argument("--output", default="exports/master.mp4")
    p_ms.add_argument("--allow-no-score", action="store_true")
    p_ms.add_argument("--json", action="store_true", dest="as_json")

    p_vf = sub.add_parser("verify", help="Run all 7 fail-closed reliability gates (incl. Gate 7 copyright).")
    p_vf.add_argument("project_dir", type=str)
    p_vf.add_argument("--master", default="exports/master.mp4")
    p_vf.add_argument("--json", action="store_true", dest="as_json")

    p_rd = sub.add_parser("record", help="Control macOS Recordly.app screen recording (status | open | toggle).")
    p_rd.add_argument("action", choices=["status", "open", "toggle"])
    p_rd.add_argument("--json", action="store_true", dest="as_json")

    p_cp = sub.add_parser("verify-copyright", help="Run Gate 7: YPP copyright & originality pre-flight scan.")
    p_cp.add_argument("project_dir", type=str)
    p_cp.add_argument("--json", action="store_true", dest="as_json")

    p_ip = sub.add_parser("install-plugin", help="Install the Antigravity plugin / print Gemini.app + Claude Code setup.")
    p_ip.add_argument("--target", choices=TARGETS, default="antigravity")
    p_ip.add_argument("--launcher", choices=LAUNCHERS, default="auto")
    p_ip.add_argument("--plugins-dir", default=None, help="Override the Antigravity global plugins folder.")
    p_ip.add_argument("--dry-run", action="store_true")
    p_ip.add_argument("--profile", default=tool_profiles.ALL,
                      help="MCP tool profile baked into the launcher (default all): " + ", ".join(tool_profiles.profile_names()))
    p_ip.add_argument("--json", action="store_true", dest="as_json")

    p_is = sub.add_parser("install-skills", help="Install companion skills (brief2mp4, brief2motion) from pinned releases.")
    p_is.add_argument("skills", nargs="+", choices=sorted(COMPANIONS))
    p_is.add_argument("--target", choices=SKILL_TARGETS, default="antigravity")
    p_is.add_argument("--dest-dir", default=None, help="Override the destination folder.")
    p_is.add_argument("--json", action="store_true", dest="as_json")

    p_wd = sub.add_parser("watch-downloads", help="Ingest new Flow / Flow Music / Genie / Stitch downloads (copy + verify).")
    p_wd.add_argument("project_dir", type=str)
    p_wd.add_argument("--downloads-dir", default=None)
    p_wd.add_argument("--since-hours", type=float, default=24.0)
    p_wd.add_argument("--dry-run", action="store_true")
    p_wd.add_argument("--json", action="store_true", dest="as_json")

    p_ex = sub.add_parser("export-desktop", help="Package a verified master + thumbnail + captions + SEO to ~/Desktop.")
    p_ex.add_argument("project_dir", type=str)
    p_ex.add_argument("--master", default=None, dest="master_rel")
    p_ex.add_argument("--thumbnail", default=None, dest="thumbnail_rel")
    p_ex.add_argument("--dest-root", default=None)
    p_ex.add_argument("--overwrite", action="store_true")
    p_ex.add_argument("--allow-unverified", action="store_true", help="Export even if verification fails (recorded).")
    p_ex.add_argument("--json", action="store_true", dest="as_json")

    p_rr = sub.add_parser("render-reel", help="Render a 1080x1920 60fps Short/Reel (avatar voice kept, -13 LUFS).")
    p_rr.add_argument("project_dir", type=str)
    p_rr.add_argument("--avatar", required=True, dest="avatar_rel")
    p_rr.add_argument("--top", default=None, dest="top_rel", help="Motion-graphics video or image for the top half.")
    p_rr.add_argument("--captions", default=None, dest="captions_rel", help=".srt to burn in (UI-safe zone).")
    p_rr.add_argument("--music", default=None, dest="music_rel", help="Licensed music, ducked under the voice.")
    p_rr.add_argument("--output", default="exports/reel_9x16.mp4")
    p_rr.add_argument("--tail", type=float, default=3.5, dest="tail_sec")
    p_rr.add_argument("--lufs", type=float, default=-13.0, dest="target_lufs")
    p_rr.add_argument("--json", action="store_true", dest="as_json")

    p_mv = sub.add_parser("movie", help="Multi-scene AI movie engine (init | validate | status | cast-check | mix).")
    mv_sub = p_mv.add_subparsers(dest="movie_command", required=True)
    m_init = mv_sub.add_parser("init", help="Scaffold a movie project from an original template.")
    m_init.add_argument("project_dir", type=str)
    m_init.add_argument("--template", default="rudra-monsoon-vigilante",
                        help="blank (one empty shot, your own film) or rudra-monsoon-vigilante (the sample)")
    m_init.add_argument("--project-id", default=None)
    m_init.add_argument("--format", choices=["long", "short"], default="long", dest="fmt")
    m_init.add_argument("--force", action="store_true")
    m_init.add_argument("--json", action="store_true", dest="as_json")
    for name, help_text in (
        ("validate", "Validate movie.manifest.json."),
        ("status", "Show verified shots, missing refs and the next action."),
        ("cast-check", "Gate 2: per-character drift strips across all shots."),
    ):
        mp = mv_sub.add_parser(name, help=help_text)
        mp.add_argument("project_dir", type=str)
        mp.add_argument("--json", action="store_true", dest="as_json")
    m_mix = mv_sub.add_parser("mix", help="Stitch shots + dialogue + SFX + ducked music + visual tail, master loudness.")
    m_mix.add_argument("project_dir", type=str)
    m_mix.add_argument("--format", choices=["long", "short"], default=None, dest="fmt")
    m_mix.add_argument("--output", default="exports/movie_master.mp4")
    m_mix.add_argument("--duck-impacts", action=argparse.BooleanOptionalAction, default=True, dest="duck_impacts",
                       help="Duck and high-pass the music for impacts (manifest audio.impacts and detected transients).")
    m_mix.add_argument("--json", action="store_true", dest="as_json")

    add_cli_commands(sub, set(sub.choices))  # v0.3+ registry tools (same functions as MCP)
    return parser


def _run_movie(args: argparse.Namespace) -> dict:
    pdir = Path(args.project_dir).expanduser()
    if args.movie_command == "init":
        return write_movie_project(pdir, project_id=args.project_id, template=args.template, fmt=args.fmt,
                                   force=args.force)
    if args.movie_command == "validate":
        path = pdir / MOVIE_MANIFEST
        if not path.is_file():
            return {"ok": False, "error": f"Manifest not found: {path}"}
        return validate_movie_manifest(read_json(path))
    if args.movie_command == "status":
        return movie_status(pdir)
    if args.movie_command == "cast-check":
        return run_movie_cast_check(pdir)
    return movie_mix(pdir, fmt=args.fmt, output_rel=args.output, duck_impacts=args.duck_impacts)


def _run_mcp(args: argparse.Namespace) -> int:
    """Start the server, or list profiles. A bad profile is reported on stderr: stdout belongs to JSON-RPC."""
    raw = tool_profiles.selected_raw(args.profile)
    try:
        tool_profiles.parse_selection(raw)
    except tool_profiles.UnknownProfile as exc:
        if args.list_profiles and args.as_json:
            print(json.dumps({"ok": False, "error": str(exc), "code": "unknown_profile"}, indent=2))
        else:
            print(f"agstudio mcp: {exc}", file=sys.stderr)
        return 2
    if args.list_profiles:
        from antigravity_studio.mcp_server import all_tool_names

        report = tool_profiles.describe(all_tool_names(), tool_profiles.canonical(raw))
        if args.as_json:
            print(json.dumps(report, indent=2))
        else:
            print(f"MCP tool profiles ({report['total_tools']} tools; selected: {report['selected']})")
            for name, row in report["profiles"].items():
                print(f"  {name:<6} {row['listed_tools']:>3} listed  {row['description']}")
            print(report["note"])
        return 0
    run_mcp_server(raw)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "mcp":
        return _run_mcp(args)

    as_json = bool(getattr(args, "as_json", False))

    if getattr(args, "_studio_tool", None):
        return _emit(run_cli_tool(args), as_json)

    try:
        if args.command == "doctor":
            return _emit(run_doctor(), as_json)
        if args.command == "init":
            return _emit(
                write_starter_project(
                    Path(args.project_dir).expanduser(),
                    project_id=args.project_id,
                    execution_mode=args.mode,
                    force=args.force,
                ),
                as_json,
            )
        if args.command == "mode":
            return _emit(
                set_execution_mode(Path(args.project_dir).expanduser(), args.execution_mode),
                as_json,
            )
        if args.command == "review":
            return _emit(
                record_user_review(
                    Path(args.project_dir).expanduser(),
                    artifact_id=args.artifact_id,
                    approved=bool(args.approve),
                    feedback=args.feedback or "",
                    expected_sha256=args.expected_sha256,
                ),
                as_json,
            )
        if args.command == "validate":
            p = Path(args.project_dir).expanduser() / "studio.manifest.json"
            if not p.is_file():
                return _emit({"ok": False, "error": f"Manifest not found: {p}"}, as_json)
            return _emit(validate_manifest(read_json(p)), as_json)
        if args.command == "status":
            return _emit(summarize_status(Path(args.project_dir).expanduser()), as_json)
        if args.command == "next":
            return _emit(compute_next_step(Path(args.project_dir).expanduser()), as_json)
        if args.command == "receipt":
            return _emit(
                record_receipt(
                    Path(args.project_dir).expanduser(),
                    artifact_id=args.artifact_id,
                    stage=args.stage,
                    tool=args.tool,
                    model=args.model,
                    rel_file_path=args.rel_file_path,
                    prompt_text=args.prompt,
                    duration_sec=args.duration,
                    notes=args.notes,
                ),
                as_json,
            )
        if args.command == "record-failure":
            return _emit(
                record_attempt_failure(Path(args.project_dir).expanduser(), args.artifact_id, args.reason),
                as_json,
            )
        if args.command == "ingest":
            return _emit(
                ingest_downloaded_file(
                    Path(args.project_dir).expanduser(),
                    source_path=Path(args.source).expanduser(),
                    artifact_id=args.artifact_id,
                    stage=args.stage,
                    tool=args.tool,
                    model=args.model,
                    dest_rel_path=args.dest_rel_path,
                    prompt_text=args.prompt,
                    notes=args.notes,
                ),
                as_json,
            )
        if args.command == "drift":
            return _emit(run_cast_drift_gate(Path(args.project_dir).expanduser(), shot_id=args.shot_id), as_json)
        if args.command == "render-endcard":
            return _emit(
                render_endcard_video(
                    Path(args.project_dir).expanduser(),
                    output_rel=args.output,
                    prefer_hyperframes=not args.no_hyperframes,
                ),
                as_json,
            )
        if args.command == "render-brand-reveal":
            return _emit(
                render_brand_reveal_video(
                    Path(args.project_dir).expanduser(),
                    shot_id=args.shot_id,
                    output_rel=args.output,
                ),
                as_json,
            )
        if args.command == "master":
            return _emit(
                master_commercial(
                    Path(args.project_dir).expanduser(),
                    output_rel=args.output,
                    allow_no_score=args.allow_no_score,
                ),
                as_json,
            )
        if args.command == "verify":
            return _emit(run_all_gates(Path(args.project_dir).expanduser(), master_rel=args.master), as_json)
        if args.command == "record":
            return _emit(control_recordly(args.action), as_json)
        if args.command == "verify-copyright":
            return _emit(verify_copyright(Path(args.project_dir).expanduser()), as_json)
        if args.command == "install-plugin":
            return _emit(
                install_plugin(args.target, launcher=args.launcher, plugins_dir=args.plugins_dir, dry_run=args.dry_run,
                               profile=args.profile),
                as_json,
            )
        if args.command == "install-skills":
            return _emit(install_skills(list(args.skills), target=args.target, dest_dir=args.dest_dir), as_json)
        if args.command == "watch-downloads":
            return _emit(
                watch_downloads(
                    Path(args.project_dir).expanduser(),
                    downloads_dir=args.downloads_dir,
                    since_hours=args.since_hours,
                    dry_run=args.dry_run,
                ),
                as_json,
            )
        if args.command == "export-desktop":
            return _emit(
                export_desktop(
                    Path(args.project_dir).expanduser(),
                    dest_root=args.dest_root,
                    master_rel=args.master_rel,
                    thumbnail_rel=args.thumbnail_rel,
                    overwrite=args.overwrite,
                    allow_unverified=args.allow_unverified,
                ),
                as_json,
            )
        if args.command == "render-reel":
            return _emit(
                render_short_reel(
                    Path(args.project_dir).expanduser(),
                    avatar_rel=args.avatar_rel,
                    top_rel=args.top_rel,
                    captions_rel=args.captions_rel,
                    music_rel=args.music_rel,
                    output_rel=args.output,
                    tail_sec=args.tail_sec,
                    target_lufs=args.target_lufs,
                ),
                as_json,
            )
        if args.command == "movie":
            return _emit(_run_movie(args), as_json)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, json.JSONDecodeError) as exc:  # fail closed
        return _emit({"ok": False, "error": str(exc)}, as_json)

    return 2


if __name__ == "__main__":
    sys.exit(main())
