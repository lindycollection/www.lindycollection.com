#!/usr/bin/env python3
"""Add a single YouTube or Instagram video clip to Lindy Collection."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from clip_utils import (  # noqa: E402
    CLIP_TYPE_CHOICES,
    COLLECTIONS_MAP,
    REPO_ROOT,
    VALID_CLIP_TYPES,
    associate_clip_with_pages,
    build_clip_frontmatter,
    cache_imported_yt_metadata,
    collections_map,
    ensure_event_page,
    ensure_person_page,
    fetch_clip_metadata,
    format_clip_markdown,
    generate_unique_clip_id,
    load_existing_clips,
    parse_media_source,
    parse_meta_pairs,
    parse_person_specs,
    parse_time_to_seconds,
    prompt_clip_type,
    prompt_event,
    resolve_effective_clip_type,
    resolve_yt_cookies_path,
    write_clip_file,
)


def _prompt_timestamp(label: str) -> int | None:
    while True:
        try:
            return parse_time_to_seconds(input(f"Enter {label} (e.g. 90 or 1:30): "))
        except ValueError:
            print("Invalid format. Enter seconds or MM:SS / HH:MM:SS.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Clip Metadata (YouTube or Instagram)")
    parser.add_argument("clip_id", nargs="?", default=None, help="YouTube ID/URL or Instagram URL")
    parser.add_argument("-e", "--event", default=None, help="Event ID to tag on the clip")
    parser.add_argument("--create-event", action="store_true", help="Create _events/<event>.md if missing")
    parser.add_argument("--id-prefix", default=None, help="Optional prefix for generated clip_id filename")
    parser.add_argument(
        "--cookies",
        type=Path,
        default=None,
        help="Path to Netscape-format cookies.txt file for yt-dlp (defaults to ~/yt-cookies.txt if present)",
    )
    parser.add_argument("--no-cookies", action="store_true", help="Do not load default YouTube cookies file")
    parser.add_argument(
        "-p",
        "--person",
        action="append",
        default=[],
        metavar="PERSON_ID",
        help="Identify person present across the whole clip (e.g. frankie_manning); repeatable",
    )
    parser.add_argument(
        "--create-people",
        action="store_true",
        help="Create minimal _people/<id>.md stub pages for any --person IDs not yet in _people/",
    )
    parser.add_argument("-t", "--clip-type", choices=CLIP_TYPE_CHOICES, default=None)
    parser.add_argument(
        "--no-cache-metadata",
        action="store_true",
        help="Do not persist fetched YouTube descriptions to .tagging/workspace.sqlite3",
    )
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
    parser.add_argument("-n", "--dry-run", action="store_true", help="Print metadata without writing")
    parser.add_argument("-y", "--yes", action="store_true", help="Run non-interactively")
    parser.add_argument("--root-dir", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    interactive = not args.yes
    cookies_file = resolve_yt_cookies_path(args.cookies, use_default=not args.no_cookies)
    try:
        extra_meta = parse_meta_pairs(args.meta)
        people_list = parse_person_specs(args.person)
        raw_source = args.clip_id or input("Please enter a YouTube ID/URL or Instagram Post/Reel URL: ").strip()
        media = fetch_clip_metadata(
            raw_source,
            youtube_api_key=args.youtube_api_key,
            use_youtube_api=not args.no_youtube_api,
            cookies_file=cookies_file,
        )
    except (ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if media.get("unavailable"):
        print(f"Error: video is unavailable ({media['unavailable']}).", file=sys.stderr)
        return 1

    fetched_title = media.get("title", "")
    upload_date = media.get("upload_date", "")
    if fetched_title:
        print(f"Title: {fetched_title}")
    if upload_date:
        print(f"Upload Date: {upload_date}")

    if media["platform"] == "instagram" and interactive:
        if fetched_title:
            title = input("Enter clip title (press Enter to use fetched title): ").strip() or fetched_title
        else:
            title = ""
            while not title:
                title = input("Please enter the clip title: ").strip()
    else:
        title = fetched_title or (
            input("Please enter the clip title: ").strip() if interactive else media.get("youtube_id", "clip")
        )

    existing_ids, _ = load_existing_clips(args.root_dir)
    suggested_id = generate_unique_clip_id(title, existing_ids, prefix=(args.id_prefix or ""))
    clip_id = (
        input(f"Please enter the clip shortname, lowercase_underscored [{suggested_id}]: ").strip() or suggested_id
        if interactive
        else suggested_id
    )

    raw_clip_type = args.clip_type or (prompt_clip_type() if interactive else None)
    clip_type, _ = resolve_effective_clip_type(raw_clip_type, title)
    event_id = args.event or (prompt_event(args.root_dir, allow_create=not args.dry_run) if interactive else None)
    if args.event and not args.dry_run:
        ensure_event_page(args.event, args.root_dir, interactive=interactive, create_event=args.create_event)

    start_time = end_time = None
    if media["platform"] == "youtube" and interactive:
        if input("Is there a starting time in the video [y/N]? ").lower().startswith("y"):
            start_time = _prompt_timestamp("start time")
            if start_time is not None and input("Is there an end time in the video [y/N]? ").lower().startswith("y"):
                end_time = _prompt_timestamp("end time")

    if not upload_date and interactive:
        upload_date = input(
            "Could not automatically fetch upload_date. Enter upload date (YYYY-MM-DD or ISO 8601, Enter to skip): "
        ).strip()

    clip_info = build_clip_frontmatter(
        clip_id=clip_id,
        title=title,
        media=media,
        clip_type=clip_type,
        event=event_id,
        people=people_list or None,
        start_time=start_time,
        end_time=end_time,
        upload_date=upload_date or None,
        extra_meta=extra_meta,
    )

    print(format_clip_markdown(clip_info))
    if args.dry_run:
        return 0

    clip_file = write_clip_file(clip_info, root_dir=args.root_dir, clip_id=clip_id)
    print(f"Created file: {clip_file} (reference with '{clip_id}')")
    if not args.no_cache_metadata and media.get("platform") == "youtube":
        cached = cache_imported_yt_metadata([media], root_dir=args.root_dir)
        if cached:
            print(f"Cached YouTube metadata for {media['youtube_id']} in .tagging/workspace.sqlite3")
    if args.create_people and people_list:
        for pid in people_list:
            ensure_person_page(str(pid), args.root_dir, create_person=True)
    if interactive:
        associate_clip_with_pages(clip_id, root_dir=args.root_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
