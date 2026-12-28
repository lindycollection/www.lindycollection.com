#!/usr/bin/env python3
"""Bulk-import videos from one or more YouTube playlists as clips in Lindy Collection."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from clip_utils import (  # noqa: E402
    CLIP_TYPE_CHOICES,
    REPO_ROOT,
    VALID_CLIP_TYPES,
    associate_clips_with_pages,
    build_clip_frontmatter,
    cache_imported_yt_metadata,
    create_video_ydl,
    ensure_event_page,
    fetch_clip_metadata,
    fetch_playlist_videos,
    format_clip_markdown,
    generate_unique_clip_id,
    load_existing_clips,
    normalize_playlist_url,
    parse_meta_pairs,
    prompt_clip_type,
    prompt_event,
    resolve_effective_clip_type,
    resolve_yt_cookies_path,
    write_clip_file,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bulk-import videos from one or more YouTube playlists as clips with shared metadata."
    )
    parser.add_argument("playlists", nargs="*", help="One or more YouTube playlist URLs or IDs")
    parser.add_argument("-e", "--event", default=None, help="Tag all imported clips with an Event ID")
    parser.add_argument("--create-event", action="store_true", help="Create _events/<event>.md if missing")
    parser.add_argument("-t", "--clip-type", choices=CLIP_TYPE_CHOICES, default=None)
    parser.add_argument(
        "--no-cache-metadata",
        action="store_true",
        help="Do not persist fetched YouTube descriptions to .tagging/workspace.sqlite3",
    )
    parser.add_argument("--id-prefix", default=None, help="Optional prefix for generated clip_id filenames")
    parser.add_argument(
        "--cookies",
        type=Path,
        default=None,
        help="Path to Netscape-format cookies.txt file for yt-dlp (defaults to ~/yt-cookies.txt if present)",
    )
    parser.add_argument("--no-cookies", action="store_true", help="Do not load default YouTube cookies file")
    parser.add_argument("-m", "--meta", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument(
        "--youtube-api-key",
        default=None,
        help="Optional YouTube Data API v3 key override (defaults to YOUTUBE_API_KEY env var if set)",
    )
    parser.add_argument(
        "--no-youtube-api",
        action="store_true",
        help="Disable official YouTube Data API v3 lookup and force yt-dlp",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=1.0,
        help="Seconds to sleep between per-video yt-dlp metadata lookups when Data API v3 is not used (default: 1.0)",
    )
    parser.add_argument("--no-sleep", action="store_true", help="Disable delay between per-video yt-dlp lookups")
    parser.add_argument("-n", "--dry-run", action="store_true", help="Preview clips without writing files")
    parser.add_argument("-y", "--yes", action="store_true", help="Run non-interactively")
    parser.add_argument("--root-dir", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    interactive = not args.yes
    cookies_file = resolve_yt_cookies_path(args.cookies, use_default=not args.no_cookies)
    try:
        extra_meta = parse_meta_pairs(args.meta)
        raw_playlists = list(args.playlists)
        if not raw_playlists and interactive:
            entered = input("Please enter YouTube Playlist ID(s) or URL(s) (space-separated): ").strip()
            raw_playlists = [item for item in entered.replace(",", " ").split() if item]
        if not raw_playlists:
            parser.error("At least one YouTube playlist URL or ID is required.")

        normalized_urls = [normalize_playlist_url(raw) for raw in raw_playlists]
        playlists_data = [
            fetch_playlist_videos(
                url,
                youtube_api_key=args.youtube_api_key,
                use_youtube_api=not args.no_youtube_api,
                cookies_file=cookies_file,
            )
            for url in normalized_urls
        ]
    except (ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    from clip_utils import resolve_youtube_api_key

    if not args.no_youtube_api and not resolve_youtube_api_key(args.youtube_api_key):
        print(
            "Tip: YOUTUBE_API_KEY is not set — set YOUTUBE_API_KEY or ~/.config/lindycollection/config.yaml "
            "(https://developers.google.com/youtube/v3/getting-started) to import playlists via official YouTube Data API v3 without yt-dlp scraping."
        )

    for playlist_title, videos in playlists_data:
        print(f"Playlist: {playlist_title} ({len(videos)} playable video(s))")

    if args.event:
        event_id = args.event
        if not args.dry_run:
            ensure_event_page(event_id, args.root_dir, interactive=interactive, create_event=args.create_event)
    elif interactive:
        event_id = prompt_event(args.root_dir, allow_create=not args.dry_run)
    else:
        event_id = None

    clip_type = args.clip_type or (prompt_clip_type() if interactive else None)
    id_prefix = (
        args.id_prefix
        if args.id_prefix is not None
        else (input("Optional prefix for generated clip_ids (press Enter for none): ").strip() if interactive else "")
    )

    existing_ids, existing_youtube_ids = load_existing_clips(args.root_dir)
    created_ids: list[str] = []
    metadata_to_cache: list[dict[str, object]] = []
    skipped = 0
    unavailable_skipped = 0
    sleep_sec = 0.0 if args.no_sleep else max(0.0, args.sleep)
    ydl_calls_made = 0
    rate_limit_tripped = False

    from contextlib import ExitStack

    with ExitStack() as stack:
        video_ydl = None
        for playlist_idx, (playlist_title, videos) in enumerate(playlists_data, 1):
            if rate_limit_tripped:
                break
            if len(playlists_data) > 1:
                print(f"\n--- Importing Playlist {playlist_idx}/{len(playlists_data)}: {playlist_title} ---")
            for idx, video in enumerate(videos, 1):
                youtube_id = video["youtube_id"]
                if youtube_id in existing_youtube_ids:
                    if video.get("has_yt_metadata"):
                        metadata_to_cache.append(video)
                    skipped += 1
                    print(f"[{idx}/{len(videos)}] Skipping {youtube_id} ({video['title']}): already in _clips/")
                    continue

                if video.get("title") and video["title"] != youtube_id and video.get("upload_date"):
                    # Already populated in batch via YouTube Data API v3 playlistItems.list — 0 extra requests needed!
                    details: dict[str, object] = {
                        "platform": "youtube",
                        "youtube_id": youtube_id,
                        "title": video["title"],
                        "upload_date": video["upload_date"],
                    }
                    if video.get("has_yt_metadata"):
                        details["description"] = video.get("description", "")
                        details["channel"] = video.get("channel", "")
                        details["chapters"] = video.get("chapters", [])
                        details["has_yt_metadata"] = True
                else:
                    if video_ydl is None:
                        video_ydl = stack.enter_context(create_video_ydl(cookies_file=cookies_file))
                    if ydl_calls_made > 0 and sleep_sec > 0:
                        time.sleep(sleep_sec)
                    details = fetch_clip_metadata(
                        youtube_id,
                        ydl=video_ydl,
                        youtube_api_key=args.youtube_api_key,
                        use_youtube_api=not args.no_youtube_api,
                        cookies_file=cookies_file,
                    )
                    ydl_calls_made += 1

                if details.get("rate_limited"):
                    rate_limit_tripped = True
                    print(
                        f"Circuit breaker tripped: YouTube rate-limited metadata lookup on {youtube_id}. "
                        "Stopping remaining playlist lookups to avoid extending IP cooldown "
                        "(tip: set YOUTUBE_API_KEY to import playlists via official YouTube Data API v3).",
                        file=sys.stderr,
                    )
                    break
                if details.get("unavailable"):
                    unavailable_skipped += 1
                    print(f"[{idx}/{len(videos)}] Skipping unavailable video {youtube_id}: {details['unavailable']}")
                    continue
                if details.get("has_yt_metadata"):
                    metadata_to_cache.append(details)
                title = str(details.get("title") or video["title"])
                effective_clip_type, _ = resolve_effective_clip_type(clip_type, title)
                clip_id = generate_unique_clip_id(title, existing_ids, prefix=id_prefix)
                clip_info = build_clip_frontmatter(
                    clip_id=clip_id,
                    title=title,
                    media={"platform": "youtube", "youtube_id": youtube_id},
                    clip_type=effective_clip_type,
                    event=event_id,
                    upload_date=str(details.get("upload_date")) if details.get("upload_date") else None,
                    extra_meta=extra_meta,
                )

                if args.dry_run:
                    print(f"[{idx}/{len(videos)}] [DRY RUN] _clips/{clip_id}.md\n{format_clip_markdown(clip_info)}")
                else:
                    write_clip_file(clip_info, root_dir=args.root_dir, clip_id=clip_id)
                    print(f"[{idx}/{len(videos)}] Created _clips/{clip_id}.md — {title}")

                existing_ids.add(clip_id.lower())
                existing_youtube_ids.add(youtube_id)
                created_ids.append(clip_id)

    cached_count = 0
    if not args.dry_run and not args.no_cache_metadata and metadata_to_cache:
        cached_count = cache_imported_yt_metadata(metadata_to_cache, root_dir=args.root_dir)

    if interactive and not args.dry_run and created_ids:
        associate_clips_with_pages(created_ids, root_dir=args.root_dir)

    unavail_note = f", {unavailable_skipped} unavailable skipped" if unavailable_skipped else ""
    cache_note = f", {cached_count} description(s) cached" if cached_count else ""
    print(
        f"\nDone: {len(created_ids)} clip(s) added across {len(playlists_data)} playlist(s), "
        f"{skipped} existing skipped{unavail_note}{cache_note}."
    )
    return 1 if rate_limit_tripped else 0


if __name__ == "__main__":
    sys.exit(main())
