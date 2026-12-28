#!/usr/bin/env python3
"""
Unified, re-entrant multi-topic clip triage, Gemini validation, and review CLI.

Subcommands:
  status   Show per-topic Complete / Partial / Unreviewed & pending proposal matrix (default)
  sync     Reconcile .tagging/workspace.sqlite3 with _clips/*.md (and optionally fetch YT descriptions)
  propose  Generate proposals for a topic (people, music, aerials, jazz, routines, historical_clips, events)
  review   Open the local browser Review Studio with controlled YouTube IFrame API (YT.Player) embeds
  apply    Write human-approved tags, stubs, and frontmatter review_status to _clips/*.md & _people/*.md
  service  Manage a user-level systemd background service & print LAN URLs on a headless host
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.tagging import DEFAULT_SQLITE_PATH, TOPICS  # noqa: E402
from scripts.tagging.applier import apply_approved_proposals  # noqa: E402
from scripts.tagging.db import (  # noqa: E402
    fetch_yt_description,
    get_status_dashboard,
    merge_workspace_into_target,
    now_utc_iso,
    open_workspace_db,
    resolve_yt_cookies_path,
    sync_workspace,
)
from scripts.tagging.gemini import GeminiValidator, resolve_gemini_api_key  # noqa: E402
from scripts.tagging.knowledge import load_knowledge_store  # noqa: E402
from scripts.tagging.review_ui import (  # noqa: E402
    ensure_studio_token,
    format_lan_access_urls,
    serve_review_studio,
)
from scripts.tagging.topics import run_proposer_for_topic  # noqa: E402
from scripts.youtube_api import (  # noqa: E402
    YouTubeApiError,
    discover_git_main_worktree,
    fetch_youtube_videos_batch,
    is_youtube_rate_limit_error,
    resolve_youtube_api_key,
)

SYSTEMD_UNIT_NAME = "lindy-tagging-studio.service"


def cmd_status(args: argparse.Namespace) -> int:
    conn = open_workspace_db(args.db)
    try:
        sync_workspace(conn, args.root_dir, backup_dir=args.backup_dir)
        dash = get_status_dashboard(conn, event_id=args.event, topic_filter=args.topic)
    finally:
        conn.close()

    ev_label = f"Event: {args.event}" if args.event else "All Clips"
    print(
        f"\nLindy Collection Tagging Status — {ev_label} "
        f"({dash['total_clips']} clips, {dash['youtube_clips']} YouTube)"
    )
    print("─" * 92)
    print(
        f"{'Topic':18s} {'Complete':>9s} {'Partial':>8s} {'Unreviewed':>11s} "
        f"{'With Tags':>10s} {'Pending Prop':>13s} {'Ready to Apply':>15s}"
    )
    print("─" * 92)
    total_ready = 0
    total_pending = 0
    first_pending_topic = None
    for row in dash["topics"]:
        total_ready += row["approved_unapplied"]
        total_pending += row["pending_proposals"]
        if row["pending_proposals"] > 0 and first_pending_topic is None:
            first_pending_topic = row["topic"]
        print(
            f"{row['topic']:18s} {row['complete']:9d} {row['partial']:8d} {row['unreviewed']:11d} "
            f"{row['clips_with_tags']:10d} {row['pending_proposals']:13d} {row['approved_unapplied']:15d}"
        )
    print("─" * 92)
    scopes_txt = " | ".join(f"{cnt} {sc}" for sc, cnt in sorted(dash["structural_scopes"].items()))
    print(f"Structural breakdown: {scopes_txt or 'none'}")

    ev_flag = f" --event {args.event}" if args.event else ""
    t_hint = args.topic or first_pending_topic or "people"
    print("\nSuggested next command:")
    if total_ready > 0:
        print(f"  python3 scripts/tag_clips.py apply{ev_flag}")
    elif total_pending > 0:
        print(f"  python3 scripts/tag_clips.py review --topic {t_hint}{ev_flag}")
    else:
        print(f"  python3 scripts/tag_clips.py propose --topic {t_hint}{ev_flag}")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    conn = open_workspace_db(args.db)
    try:
        stats = sync_workspace(conn, args.root_dir, backup_dir=args.backup_dir)
        print(
            f"Synced workspace {args.db}: {stats['total']} total clips "
            f"({stats['updated']} updated, {stats['unchanged']} unchanged, {stats['removed']} pruned)."
        )
        if args.fetch_yt:
            yt_api_key = (
                None
                if getattr(args, "no_youtube_api", False)
                else resolve_youtube_api_key(getattr(args, "youtube_api_key", None))
            )
            cookies_path = resolve_yt_cookies_path(
                args.cookies,
                use_default=not getattr(args, "no_cookies", False),
            )
            sql = """
                SELECT DISTINCT c.youtube_id, c.clip_id
                FROM clips c
                LEFT JOIN yt_metadata ym ON ym.youtube_id = c.youtube_id
                WHERE c.youtube_id IS NOT NULL AND ym.youtube_id IS NULL
            """
            params: list[Any] = []
            if args.event:
                sql += " AND c.event_id = ?"
                params.append(args.event)
            targets = conn.execute(sql, params).fetchall()
            if args.limit > 0:
                targets = targets[: args.limit]

            fetched = 0
            remaining_targets = list(targets)
            if yt_api_key and remaining_targets:
                print(
                    f"Fetching YouTube descriptions for {len(remaining_targets)} clip(s) "
                    "via official YouTube Data API v3 (50 videos/request)..."
                )
                try:
                    for offset in range(0, len(remaining_targets), 50):
                        chunk_rows = remaining_targets[offset : offset + 50]
                        batch_map = fetch_youtube_videos_batch(
                            [r["youtube_id"] for r in chunk_rows],
                            yt_api_key,
                        )
                        with conn:
                            for row in chunk_rows:
                                info = batch_map.get(row["youtube_id"])
                                if info is None:
                                    print(
                                        f"  Skipped {row['clip_id']} "
                                        "(private or unavailable via YouTube Data API v3)"
                                    )
                                    continue
                                conn.execute(
                                    """
                                    INSERT OR REPLACE INTO yt_metadata (
                                        youtube_id, description, duration_sec, channel, chapters_json, fetched_at
                                    ) VALUES (?, ?, ?, ?, ?, ?)
                                    """,
                                    (
                                        row["youtube_id"],
                                        info["description"],
                                        info["duration_sec"],
                                        info["channel"],
                                        json.dumps(info["chapters"]),
                                        now_utc_iso(),
                                    ),
                                )
                                fetched += 1
                    print(f"Cached {fetched} YouTube description(s) via YouTube Data API v3.")
                    remaining_targets = []
                except KeyboardInterrupt:
                    print(f"\nInterrupted cleanly after caching {fetched} YouTube description(s).")
                    remaining_targets = []
                except YouTubeApiError as api_exc:
                    print(
                        f"Note: YouTube Data API v3 failed ({api_exc}); "
                        "falling back to polite yt-dlp for remaining clips.",
                        file=sys.stderr,
                    )
                    remaining_targets = [
                        r
                        for r in remaining_targets
                        if conn.execute(
                            "SELECT 1 FROM yt_metadata WHERE youtube_id = ?",
                            (r["youtube_id"],),
                        ).fetchone()
                        is None
                    ]

            if remaining_targets:
                if not yt_api_key and not getattr(args, "no_youtube_api", False):
                    print(
                        "Tip: YOUTUBE_API_KEY is not set — configure YOUTUBE_API_KEY or ~/.config/lindycollection/config.yaml "
                        "(https://developers.google.com/youtube/v3/getting-started) to batch-fetch 50 videos/request via official YouTube Data API v3."
                    )
                if cookies_path:
                    print(f"Using YouTube cookies: {cookies_path}")
                elif args.cookies is not None:
                    print(f"Note: YouTube cookies file not found ({args.cookies}); continuing without cookies.")
                print(
                    f"Fetching YouTube descriptions for {len(remaining_targets)} clip(s) "
                    "via yt-dlp (Ctrl+C safe; resumes anytime)..."
                )
                try:
                    for idx, row in enumerate(remaining_targets, 1):
                        info, err = fetch_yt_description(
                            row["youtube_id"],
                            cookies_path=cookies_path,
                            repo_root=args.root_dir,
                            use_youtube_api=False,
                        )
                        if err == "missing_yt_dlp":
                            print("  yt-dlp not available (set YOUTUBE_API_KEY, activate lcvenv, or install yt-dlp).")
                            break
                        if info is None:
                            print(f"  [{idx}/{len(remaining_targets)}] Skipped {row['clip_id']} ({err})")
                            if is_youtube_rate_limit_error(err or ""):
                                print(
                                    "  Circuit breaker tripped: YouTube flagged or rate-limited yt-dlp. "
                                    "Stopping immediately to avoid extending IP cooldown "
                                    "(tip: set YOUTUBE_API_KEY to fetch metadata via official YouTube Data API v3).",
                                    file=sys.stderr,
                                )
                                return 1
                            continue
                        with conn:
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO yt_metadata (
                                    youtube_id, description, duration_sec, channel, chapters_json, fetched_at
                                ) VALUES (?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    row["youtube_id"],
                                    info["description"],
                                    info["duration_sec"],
                                    info["channel"],
                                    json.dumps(info["chapters"]),
                                    now_utc_iso(),
                                ),
                            )
                        fetched += 1
                        print(f"  [{idx}/{len(remaining_targets)}] Cached {row['clip_id']} ({len(info['description'])} chars)")
                        if args.sleep > 0 and idx < len(remaining_targets):
                            time.sleep(args.sleep)
                except KeyboardInterrupt:
                    print(f"\nInterrupted cleanly after caching {fetched} YouTube description(s).")
                else:
                    print(f"Cached {fetched} YouTube description(s).")
    finally:
        conn.close()
    return 0


def cmd_propose(args: argparse.Namespace) -> int:
    conn = open_workspace_db(args.db)
    try:
        sync_workspace(conn, args.root_dir, backup_dir=args.backup_dir)
        ks = load_knowledge_store(args.root_dir)
        gemini: GeminiValidator | None = None
        if args.escalate != "none":
            key = resolve_gemini_api_key(args.api_key)
            if not key:
                print(
                    "Error: --escalate requires GEMINI_API_KEY (export GEMINI_API_KEY or pass --api-key).",
                    file=sys.stderr,
                )
                return 1
            gemini = GeminiValidator(conn, key)

        try:
            res = run_proposer_for_topic(
                conn,
                ks,
                topic=args.topic,
                repo_root=args.root_dir,
                event_id=args.event,
                scope_filter=args.scope,
                include_partial=args.include_partial,
                escalate=args.escalate,
                gemini=gemini,
                model=args.model,
                limit=args.limit,
                overwrite_reviewed=args.repropose,
            )
        except KeyboardInterrupt:
            print("\nInterrupted cleanly; all completed proposals and Gemini responses are saved in SQLite.")
            return 130

        print(
            f"Proposed {res['proposals_written']} `{args.topic}` item(s) across {res['clips_processed']} clip(s) "
            f"(preserved {res['skipped_already_reviewed']} already-reviewed item(s))."
        )
        if res["tier_counts"]:
            tiers_str = ", ".join(f"{k}: {v}" for k, v in sorted(res["tier_counts"].items()))
            print(f"  Tiers: {tiers_str}")
        ev_flag = f" --event {args.event}" if args.event else ""
        print(f"Next: python3 scripts/tag_clips.py review --topic {args.topic}{ev_flag}")
    finally:
        conn.close()
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    cookies_path = resolve_yt_cookies_path(
        args.cookies,
        use_default=not getattr(args, "no_cookies", False),
    )
    if args.cookies is not None and cookies_path is None:
        print(f"Note: YouTube cookies file not found ({args.cookies}); continuing without cookies.")
    return serve_review_studio(
        db_path=args.db,
        repo_root=args.root_dir,
        backup_dir=args.backup_dir,
        host=args.host,
        port=args.port,
        lan_mode=args.lan,
        rotate_token=args.rotate_token,
        initial_topic=args.topic,
        initial_event=args.event,
        open_browser=args.open,
        cookies_path=cookies_path,
        youtube_api_key=getattr(args, "youtube_api_key", None),
        use_youtube_api=not getattr(args, "no_youtube_api", False),
    )


def _render_systemd_user_unit(
    repo_root: Path,
    python_exe: str,
    port: int,
    backup_dir: Path | None = None,
) -> str:
    script_path = (repo_root / "scripts" / "tag_clips.py").resolve()
    b_arg = f" --backup-dir {backup_dir.expanduser().resolve()}" if backup_dir is not None else ""
    return (
        "[Unit]\n"
        "Description=Lindy Collection Multi-Topic Tagging Studio (LAN)\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={repo_root.resolve()}\n"
        f"ExecStart={python_exe} {script_path} review --lan --port {port}{b_arg}\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def cmd_service(args: argparse.Namespace) -> int:
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_path = unit_dir / SYSTEMD_UNIT_NAME
    token = ensure_studio_token(args.db.parent, rotate=args.rotate_token)
    unit_text = _render_systemd_user_unit(args.root_dir, sys.executable, args.port, args.backup_dir)

    if args.action == "print":
        print(f"# Target path: {unit_path}\n")
        print(unit_text)
        return 0

    if args.action == "url":
        print("Token-authenticated LAN URLs for this headless machine:")
        for u in format_lan_access_urls("0.0.0.0", args.port, token):
            print(f"  {u}")
        return 0

    if args.action == "install":
        unit_dir.mkdir(parents=True, exist_ok=True)
        unit_path.write_text(unit_text, encoding="utf-8")
        print(f"Wrote systemd user service: {unit_path}")
        for sc_cmd in (
            ["systemctl", "--user", "daemon-reload"],
            ["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT_NAME],
        ):
            proc = subprocess.run(sc_cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                print(f"Note: `{ ' '.join(sc_cmd) }` returned {proc.returncode}: {(proc.stderr or proc.stdout).strip()}")
                print("Run `systemctl --user daemon-reload && systemctl --user enable --now lindy-tagging-studio.service` in your host SSH shell.")
                break
        else:
            print(f"Started `{SYSTEMD_UNIT_NAME}` on port {args.port}!")

        print("\nConnect from any browser on your local network:")
        for u in format_lan_access_urls("0.0.0.0", args.port, token):
            print(f"  {u}")
        print("\nTip: To keep user services running after SSH logout/reboot, run once: `loginctl enable-linger $USER`")
        print(f"Tip: If UFW firewall is enabled on this host, allow your LAN subnet: `sudo ufw allow from 192.168.0.0/16 to any port {args.port} proto tcp`")
        return 0

    if args.action == "uninstall":
        subprocess.run(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT_NAME], capture_output=True, check=False)
        if unit_path.is_file():
            unit_path.unlink()
            print(f"Removed {unit_path}")
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, check=False)
        return 0

    # status
    proc = subprocess.run(["systemctl", "--user", "status", "--no-pager", SYSTEMD_UNIT_NAME], check=False)
    print("\nLAN Access URLs:")
    for u in format_lan_access_urls("0.0.0.0", args.port, token):
        print(f"  {u}")
    return proc.returncode


def cmd_handoff(args: argparse.Namespace) -> int:
    source_db = args.from_db or args.db
    target_db = args.to_db
    if target_db is None:
        main_root = discover_git_main_worktree(args.root_dir)
        if main_root is None:
            print(
                "Error: --to-db is required when running `handoff` from the default checkout "
                "(could not detect a linked Git main worktree).",
                file=sys.stderr,
            )
            return 1
        target_db = main_root / ".tagging" / "workspace.sqlite3"

    try:
        stats = merge_workspace_into_target(
            source_db,
            target_db,
            event_id=args.event,
            topic=args.topic,
            dry_run=args.dry_run,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    prefix = "[DRY RUN] " if args.dry_run else ""
    print(f"{prefix}Workspace handoff: {source_db} -> {target_db}")
    print(f"  yt_metadata merged:          {stats['yt_metadata_merged']}")
    print(f"  gemini_cache merged:         {stats['gemini_cache_merged']}")
    print(f"  live proposals merged:       {stats['live_proposals_merged']}")
    print(f"  staged proposals queued:     {stats['staged_proposals_queued']}")
    print(f"  existing reviews preserved:  {stats['preserved_existing_reviews']}")
    print(f"  skipped already complete:    {stats['skipped_already_complete']}")
    if stats["staged_proposals_queued"] > 0 and not args.dry_run:
        print(
            "\nQueued proposals will automatically promote into the main Review Studio "
            "once those _clips/*.md files are merged and `tag_clips.py sync` / `review` runs."
        )
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    conn = open_workspace_db(args.db)
    try:
        sync_workspace(conn, args.root_dir, backup_dir=args.backup_dir)
        res = apply_approved_proposals(
            conn,
            repo_root=args.root_dir,
            topic_filter=args.topic,
            event_id=args.event,
            dry_run=args.dry_run,
        )
    finally:
        conn.close()

    prefix = "[DRY RUN] " if args.dry_run else ""
    print(f"{prefix}Applied approved tags across {res['clips_processed']} clip(s):")
    print(f"  Modified clip files: {len(res['modified_clips'])}")
    print(f"  Created frontmatter-only stubs: {len(res['created_stubs'])}")
    for st in res["created_stubs"]:
        print(f"    + {st}")
    if res["errors"]:
        print(f"  Errors ({len(res['errors'])}):", file=sys.stderr)
        for err in res["errors"]:
            print(f"    ! {err['clip_path']}: {err['error']}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", type=Path, default=DEFAULT_SQLITE_PATH, help=argparse.SUPPRESS)
    common.add_argument("--root-dir", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    common.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="Optional local video backup directory (defaults to LINDY_BACKUP_DIR, ./backup, or main git worktree backup/)",
    )

    parser = argparse.ArgumentParser(
        prog="scripts/tag_clips.py",
        parents=[common],
        description="Re-entrant multi-topic clip triage, Gemini validation, and YouTube Review Studio.",
    )
    sub = parser.add_subparsers(dest="subcommand")

    p_status = sub.add_parser("status", parents=[common], help="Show multi-topic review & proposal dashboard")
    p_status.add_argument("-e", "--event", default=None, help="Filter to a single event ID (e.g. ilhc_2022)")
    p_status.add_argument("-t", "--topic", choices=TOPICS, default=None, help="Filter to a single topic")

    p_sync = sub.add_parser("sync", parents=[common], help="Sync SQLite workspace with _clips/*.md and optional YT metadata")
    p_sync.add_argument("-e", "--event", default=None, help="Filter YouTube fetch to an event ID")
    p_sync.add_argument("--fetch-yt", action="store_true", help="Fetch missing YouTube descriptions via yt-dlp")
    p_sync.add_argument(
        "--cookies",
        type=Path,
        default=None,
        help="Netscape-format cookies.txt path for yt-dlp (defaults to ~/yt-cookies.txt if present)",
    )
    p_sync.add_argument("--no-cookies", action="store_true", help="Disable automatic ~/yt-cookies.txt detection")
    p_sync.add_argument(
        "--youtube-api-key",
        default=None,
        help="Optional YouTube Data API v3 key override (defaults to YOUTUBE_API_KEY env var if set)",
    )
    p_sync.add_argument(
        "--no-youtube-api",
        action="store_true",
        help="Disable official YouTube Data API v3 batch lookup and force yt-dlp",
    )
    p_sync.add_argument("--limit", type=int, default=0, help="Max YouTube descriptions to fetch (0 = all)")
    p_sync.add_argument("--sleep", type=float, default=2.0, help="Delay in seconds between yt-dlp requests (default: 2.0)")

    p_prop = sub.add_parser("propose", parents=[common], help="Generate proposals for a topic into SQLite")
    p_prop.add_argument("-t", "--topic", choices=TOPICS, default="people", help="Topic class to propose (default: people)")
    p_prop.add_argument("-e", "--event", default=None, help="Filter to a single event ID")
    p_prop.add_argument(
        "--scope",
        choices=("couple", "solo", "team", "multi_spotlight", "other"),
        default=None,
        help="Optional structural scope filter (e.g. couple)",
    )
    p_prop.add_argument("--include-partial", action="store_true", help="Also propose on clips marked partial")
    p_prop.add_argument(
        "--escalate",
        choices=("none", "web", "decisions", "video"),
        default="none",
        help=(
            "Escalation level: 'none' (offline metadata + corpus partial matches), "
            "'web' (Google Search event website competition results), "
            "'decisions' (gemini-decision-1), 'video' (gemini-4-hydrogen video + web results)"
        ),
    )
    p_prop.add_argument("--model", default="gemini-4-hydrogen", help="Gemini model for --escalate video")
    p_prop.add_argument("--api-key", default=None, help="Optional Gemini API key override")
    p_prop.add_argument("--limit", type=int, default=0, help="Max clips to process in this run (0 = all)")
    p_prop.add_argument("--repropose", action="store_true", help="Overwrite previously reviewed proposals in SQLite")

    p_rev = sub.add_parser("review", parents=[common], help="Launch local browser Review Studio with YT.Player embeds")
    p_rev.add_argument("-t", "--topic", choices=TOPICS, default="people", help="Initial topic mode (default: people)")
    p_rev.add_argument("-e", "--event", default=None, help="Initial event filter")
    p_rev.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1; use --lan for 0.0.0.0)")
    p_rev.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    p_rev.add_argument(
        "--lan",
        action="store_true",
        help="Bind 0.0.0.0 for headless LAN access with automatic token-cookie authentication",
    )
    p_rev.add_argument("--rotate-token", action="store_true", help="Regenerate .tagging/studio_token before starting")
    p_rev.add_argument(
        "--cookies",
        type=Path,
        default=None,
        help="Netscape-format cookies.txt path for server-side yt-dlp metadata calls (defaults to ~/yt-cookies.txt if present)",
    )
    p_rev.add_argument("--no-cookies", action="store_true", help="Disable automatic ~/yt-cookies.txt detection")
    p_rev.add_argument(
        "--youtube-api-key",
        default=None,
        help="Optional YouTube Data API v3 key for 📥 YT Desc button (defaults to YOUTUBE_API_KEY env var)",
    )
    p_rev.add_argument(
        "--no-youtube-api",
        action="store_true",
        help="Disable official YouTube Data API v3 in Review Studio",
    )
    p_rev.add_argument("--open", action="store_true", help="Open browser tab automatically (desktop only)")

    p_app = sub.add_parser("apply", parents=[common], help="Write approved tags, stubs, and review_status to repo")
    p_app.add_argument("-t", "--topic", choices=TOPICS, default=None, help="Only apply a specific topic")
    p_app.add_argument("-e", "--event", default=None, help="Only apply clips in a specific event")
    p_app.add_argument("-n", "--dry-run", action="store_true", help="Validate in temp copy without modifying repo")

    p_ho = sub.add_parser(
        "handoff",
        parents=[common],
        help="Merge cached yt_metadata, gemini_cache, and pending proposals into the default checkout workspace",
    )
    p_ho.add_argument(
        "--from-db",
        type=Path,
        default=None,
        help="Source SQLite workspace (defaults to this checkout's .tagging/workspace.sqlite3)",
    )
    p_ho.add_argument(
        "--to-db",
        type=Path,
        default=None,
        help="Target SQLite workspace (defaults to main Git worktree's .tagging/workspace.sqlite3)",
    )
    p_ho.add_argument("-e", "--event", default=None, help="Optional event ID filter")
    p_ho.add_argument("-t", "--topic", choices=TOPICS, default=None, help="Optional topic filter")
    p_ho.add_argument("-n", "--dry-run", action="store_true", help="Preview handoff counts without modifying target DB")

    p_srv = sub.add_parser(
        "service",
        parents=[common],
        help="Manage a persistent systemd --user background service on a headless LAN machine",
    )
    p_srv.add_argument(
        "action",
        nargs="?",
        default="url",
        choices=("url", "install", "status", "uninstall", "print"),
        help="Service action: 'url' (print LAN URLs + token), 'install', 'status', 'uninstall', or 'print'",
    )
    p_srv.add_argument("--port", type=int, default=8765, help="Port for the LAN service (default: 8765)")
    p_srv.add_argument("--rotate-token", action="store_true", help="Rotate the LAN studio access token")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.subcommand:
        args.event = None
        args.topic = None
        if not hasattr(args, "backup_dir"):
            args.backup_dir = None
        return cmd_status(args)
    dispatch = {
        "status": cmd_status,
        "sync": cmd_sync,
        "propose": cmd_propose,
        "review": cmd_review,
        "handoff": cmd_handoff,
        "apply": cmd_apply,
        "service": cmd_service,
    }
    return dispatch[args.subcommand](args)


if __name__ == "__main__":
    sys.exit(main())
