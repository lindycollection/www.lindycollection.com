#!/usr/bin/env python3
"""
Discover YouTube playlists and uploads for dance events using low-quota
YouTube Data API v3 endpoints (`channels.list`, `playlists.list`, `playlistItems.list`).

Avoids expensive `search.list` calls (100 units) by scanning a channel's playlists
and optional `UU...` uploads playlist (1 quota unit per 50 items).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.tagging.knowledge import is_valid_markdown_entry, load_frontmatter  # noqa: E402
from scripts.youtube_api import (  # noqa: E402
    YouTubeApiError,
    fetch_channel_playlists_api,
    fetch_youtube_playlist_api,
    resolve_youtube_api_key,
    resolve_youtube_channel_api,
)

_YEAR_RE = re.compile(r"\b(19[2-9]\d|20[0-3]\d)\b")


def parse_year_filter(raw: str | None) -> tuple[int, int] | None:
    """Parse a single year ('2007') or inclusive range ('2001-2013')."""
    text = str(raw or "").strip()
    if not text:
        return None
    m_range = re.fullmatch(r"(\d{4})\s*[-–—]\s*(\d{4})", text)
    if m_range:
        start_y, end_y = int(m_range.group(1)), int(m_range.group(2))
        if start_y > end_y:
            raise ValueError(f"Invalid --year range {raw!r}: start year exceeds end year.")
        return start_y, end_y
    if re.fullmatch(r"\d{4}", text):
        y = int(text)
        return y, y
    raise ValueError(f"Invalid --year value {raw!r}: expected YYYY or YYYY-YYYY.")


def extract_years_from_text(text: str) -> list[int]:
    return sorted({int(m.group(1)) for m in _YEAR_RE.finditer(str(text or ""))})


def _load_existing_full_youtube_ids(root_dir: Path) -> set[str]:
    clips_dir = root_dir / "_clips"
    existing: set[str] = set()
    if not clips_dir.is_dir():
        return existing
    for path in sorted(clips_dir.glob("*.md")):
        if not is_valid_markdown_entry(path):
            continue
        try:
            meta, _ = load_frontmatter(path)
        except Exception:
            continue
        yt_id = str(meta.get("youtube_id") or "").strip()
        if yt_id and meta.get("start_time") is None and meta.get("end_time") is None:
            existing.add(yt_id)
    return existing


def _matches_filters(
    title: str,
    description: str,
    published_at: str,
    query_re: re.Pattern[str] | None,
    year_range: tuple[int, int] | None,
    fallback_upload_year: bool,
) -> tuple[bool, list[int]]:
    haystack = f"{title}\n{description}"
    if query_re is not None and not query_re.search(haystack):
        return False, []
    title_years = extract_years_from_text(title)
    effective_years = list(title_years)
    if not effective_years and fallback_upload_year and len(published_at) >= 4 and published_at[:4].isdigit():
        effective_years = [int(published_at[:4])]
    if year_range is not None:
        lo, hi = year_range
        if not any(lo <= y <= hi for y in effective_years):
            return False, title_years
    return True, title_years


def discover_channel_event_videos(
    channel_spec: str,
    *,
    api_key: str,
    query: str | None = None,
    year: str | None = None,
    fallback_upload_year: bool = False,
    event_series: str | None = None,
    scan_uploads: bool = False,
    max_uploads: int = 0,
    root_dir: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Resolve a channel and return filtered playlists and optional upload videos."""
    query_re = re.compile(query, re.IGNORECASE) if query else None
    year_range = parse_year_filter(year)
    series_slug = str(event_series or "").strip().lower().replace("-", "_").strip("_")

    channel = resolve_youtube_channel_api(channel_spec, api_key)
    all_playlists = fetch_channel_playlists_api(channel["channel_id"], api_key)

    matched_playlists: list[dict[str, Any]] = []
    for pl in all_playlists:
        ok, title_years = _matches_filters(
            pl.get("title", ""),
            pl.get("description", ""),
            pl.get("published_at", ""),
            query_re,
            year_range,
            fallback_upload_year,
        )
        if not ok:
            continue
        suggested_event = f"{series_slug}_{title_years[0]}" if (series_slug and len(title_years) == 1) else None
        matched_playlists.append(
            {
                **pl,
                "url": f"https://www.youtube.com/playlist?list={pl['playlist_id']}",
                "detected_years": title_years,
                "suggested_event_id": suggested_event,
            }
        )

    matched_uploads: list[dict[str, Any]] = []
    total_uploads_scanned = 0
    if scan_uploads and channel.get("uploads_playlist_id"):
        existing_ids = _load_existing_full_youtube_ids(root_dir)
        _, raw_uploads = fetch_youtube_playlist_api(channel["uploads_playlist_id"], api_key)
        if max_uploads > 0:
            raw_uploads = raw_uploads[:max_uploads]
        total_uploads_scanned = len(raw_uploads)
        for vid in raw_uploads:
            pub_at = str(vid.get("upload_date") or "")
            ok, title_years = _matches_filters(
                str(vid.get("title") or ""),
                str(vid.get("description") or ""),
                pub_at,
                query_re,
                year_range,
                fallback_upload_year,
            )
            if not ok:
                continue
            yt_id = str(vid["youtube_id"])
            suggested_event = f"{series_slug}_{title_years[0]}" if (series_slug and len(title_years) == 1) else None
            matched_uploads.append(
                {
                    "youtube_id": yt_id,
                    "url": f"https://www.youtube.com/watch?v={yt_id}",
                    "title": str(vid.get("title") or yt_id),
                    "upload_date": pub_at,
                    "description": str(vid.get("description") or ""),
                    "channel": str(vid.get("channel") or ""),
                    "chapters": vid.get("chapters") or [],
                    "already_indexed": yt_id in existing_ids,
                    "detected_years": title_years,
                    "suggested_event_id": suggested_event,
                }
            )

    return {
        "channel": channel,
        "filters": {
            "query": query,
            "year": year,
            "fallback_upload_year": fallback_upload_year,
            "event_series": series_slug or None,
        },
        "playlists_total": len(all_playlists),
        "playlists": matched_playlists,
        "uploads_scanned": total_uploads_scanned,
        "uploads": matched_uploads,
    }


def format_discovery_output(result: dict[str, Any], fmt: str = "table") -> str:
    if fmt == "json":
        return json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if fmt == "yaml":
        return yaml.safe_dump(result, sort_keys=False, allow_unicode=True)

    lines: list[str] = []
    ch = result["channel"]
    if fmt == "commands":
        lines.append(f"# Channel: {ch['title']} ({ch['channel_id']})")
        for pl in result["playlists"]:
            ev = pl.get("suggested_event_id") or "<event_id>"
            lines.append(f"# Playlist ({pl['item_count']} videos): {pl['title']}")
            lines.append(
                f"python3 scripts/add_playlist.py {pl['playlist_id']} "
                f"--event {ev} --create-event --id-prefix {ev} --clip-type auto --yes"
            )
        for vid in result["uploads"]:
            if vid.get("already_indexed"):
                lines.append(f"# Already indexed: {vid['youtube_id']} — {vid['title']}")
                continue
            ev = vid.get("suggested_event_id") or "<event_id>"
            lines.append(
                f"python3 scripts/add_clip.py {vid['youtube_id']} "
                f"--event {ev} --create-event --id-prefix {ev} --clip-type auto --yes"
            )
        return "\n".join(lines) + "\n"

    # Human-readable table
    lines.append(f"Channel: {ch['title']} ({ch['channel_id']})")
    lines.append(f"Uploads playlist: {ch.get('uploads_playlist_id') or '(none)'}")
    lines.append(f"Playlists matched: {len(result['playlists'])} / {result['playlists_total']}")
    for pl in result["playlists"]:
        ev_note = f"  -> {pl['suggested_event_id']}" if pl.get("suggested_event_id") else ""
        lines.append(f"  [PL] {pl['playlist_id']}  ({pl['item_count']:3d} items)  {pl['title']}{ev_note}")
    if result.get("uploads_scanned"):
        new_cnt = sum(1 for v in result["uploads"] if not v.get("already_indexed"))
        lines.append(
            f"\nUploads scanned: {result['uploads_scanned']}, matched: {len(result['uploads'])} ({new_cnt} new)"
        )
        for vid in result["uploads"]:
            status = "EXISTS" if vid.get("already_indexed") else "NEW   "
            ev_note = f"  -> {vid['suggested_event_id']}" if vid.get("suggested_event_id") else ""
            lines.append(f"  [{status}] {vid['youtube_id']}  {vid['title']}{ev_note}")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Discover YouTube event playlists and uploads using low-quota Data API v3 calls."
    )
    parser.add_argument("channel", help="YouTube channel URL, UC... ID, @handle, or username")
    parser.add_argument("-q", "--query", default=None, help="Case-insensitive regex filter on title and description")
    parser.add_argument("--year", default=None, help="Single year (YYYY) or inclusive range (YYYY-YYYY)")
    parser.add_argument(
        "--fallback-upload-year",
        action="store_true",
        help="Use upload/publish year when no 4-digit year appears in the title",
    )
    parser.add_argument(
        "--event-series",
        default=None,
        help="Optional event series slug (e.g. ulhs, alhc) to suggest <series>_<YYYY> event IDs",
    )
    parser.add_argument(
        "--scan-uploads",
        action="store_true",
        help="Scan the channel's UU... uploads playlist (1 quota unit per 50 videos)",
    )
    parser.add_argument("--max-uploads", type=int, default=0, help="Optional cap on uploads scanned (0 = all)")
    parser.add_argument(
        "--format",
        choices=("table", "json", "yaml", "commands"),
        default="table",
        help="Output format (default: table)",
    )
    parser.add_argument("-o", "--output", type=Path, default=None, help="Optional output file path")
    parser.add_argument(
        "--youtube-api-key",
        default=None,
        help="Optional YouTube Data API v3 key override (defaults to YOUTUBE_API_KEY env/config)",
    )
    parser.add_argument("--root-dir", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    api_key = resolve_youtube_api_key(args.youtube_api_key)
    if not api_key:
        print(
            "Error: YOUTUBE_API_KEY is required (set YOUTUBE_API_KEY, configure "
            "~/.config/lindycollection/config.yaml, or pass --youtube-api-key).",
            file=sys.stderr,
        )
        return 1
    try:
        result = discover_channel_event_videos(
            args.channel,
            api_key=api_key,
            query=args.query,
            year=args.year,
            fallback_upload_year=args.fallback_upload_year,
            event_series=args.event_series,
            scan_uploads=args.scan_uploads,
            max_uploads=args.max_uploads,
            root_dir=args.root_dir,
        )
        rendered = format_discovery_output(result, args.format)
    except (ValueError, RuntimeError, YouTubeApiError, re.error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote discovery report to {args.output}")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
