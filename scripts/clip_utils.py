#!/usr/bin/env python3
"""Shared utilities for adding and bulk-importing Lindy Collection video clips."""

from __future__ import annotations

from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import frontmatter
from slugify import slugify
import yaml
import yt_dlp
from yt_dlp.extractor.instagram import InstagramIE
from yt_dlp.extractor.youtube import YoutubeIE
from yt_dlp.utils import ExtractorError, parse_duration

REPO_ROOT = Path(__file__).resolve().parents[1]

COLLECTIONS_MAP: dict[str, str] = {
    "aerials": "_aerials",
    "events": "_events",
    "historical_clips": "_historical_clips",
    "historical_figures": "_historical_figures",
    "jazz": "_jazz",
    "routines": "_routines",
}
collections_map = COLLECTIONS_MAP

VALID_CLIP_TYPES: tuple[str, ...] = (
    "tutorial",
    "interview",
    "competition",
    "performance",
    "routine",
    "social",
    "recap",
    "historical",
)

UNPLAYABLE_TITLES = frozenset({"[private video]", "[deleted video]", "[unavailable video]"})


def parse_time_to_seconds(time_str: str | None) -> int | None:
    """Convert a duration string ('90', '1:30', '01:02:03', '1m30s') to integer seconds."""
    if not time_str or not time_str.strip():
        return None
    seconds = parse_duration(time_str.strip())
    if seconds is None or seconds < 0:
        raise ValueError(f"Invalid time format: {time_str!r}")
    return int(seconds)


def parse_meta_pairs(pairs: list[str] | None) -> dict[str, object]:
    """Parse ['key=value', ...] CLI arguments into YAML-typed frontmatter values."""
    metadata: dict[str, object] = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise ValueError(f"Invalid --meta {pair!r}: expected KEY=VALUE.")
        key, raw_value = (part.strip() for part in pair.split("=", 1))
        if not key:
            raise ValueError(f"Invalid --meta {pair!r}: empty key.")
        parsed = yaml.safe_load(raw_value) if raw_value else ""
        metadata[key] = raw_value if isinstance(parsed, (dict, list)) or key == "event" else parsed
    return metadata


def _clean_url_input(raw_input: str) -> str:
    """Strip quotes, HTML entities, and shell backslash-escapes from a pasted URL or ID."""
    return unescape((raw_input or "").strip().strip("'\"")).replace("\\", "")


def parse_media_source(raw_input: str) -> dict[str, str]:
    """Parse a YouTube ID/URL or Instagram Post/Reel/TV URL using yt-dlp extractors."""
    source = _clean_url_input(raw_input)
    url_candidate = source if "://" in source else f"https://{source}"
    if InstagramIE.suitable(url_candidate):
        segments = urlparse(url_candidate).path.lower().split("/")
        ig_type = "reel" if {"reel", "reels"} & set(segments) else ("tv" if "tv" in segments else "p")
        return {
            "platform": "instagram",
            "instagram_id": InstagramIE._match_id(url_candidate),
            "instagram_type": ig_type,
        }
    try:
        return {"platform": "youtube", "youtube_id": YoutubeIE.extract_id(source)}
    except ExtractorError as exc:
        raise ValueError(f"Unsupported video URL or ID: {source!r}") from exc


def _format_upload_date(info: dict) -> str | None:
    """Format yt-dlp Unix timestamp or YYYYMMDD upload_date as ISO 8601."""
    if info.get("timestamp"):
        return datetime.fromtimestamp(int(info["timestamp"]), tz=timezone.utc).isoformat()
    raw_date = str(info.get("upload_date") or "").strip()
    if len(raw_date) == 8 and raw_date.isdigit():
        return f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
    return None


def fetch_clip_metadata(raw_source: str) -> dict[str, str]:
    """Fetch platform IDs, title, and upload_date for a YouTube or Instagram clip."""
    media = parse_media_source(raw_source)
    url = (
        f"https://www.instagram.com/{media['instagram_type']}/{media['instagram_id']}/"
        if media["platform"] == "instagram"
        else f"https://www.youtube.com/watch?v={media['youtube_id']}"
    )
    ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
        if info.get("title"):
            media["title"] = str(info["title"]).strip()
        upload_date = _format_upload_date(info)
        if upload_date:
            media["upload_date"] = upload_date
    except Exception as exc:
        print(f"Could not auto-fetch metadata from {media['platform']} ({exc}).")
    return media


def normalize_playlist_url(raw_playlist: str) -> str:
    """Extract the playlist ID from a YouTube playlist/watch URL or bare ID, stripping any video params."""
    value = _clean_url_input(raw_playlist)
    if "%3d" in value.lower():
        value = unquote(value)
    if not value:
        raise ValueError("Playlist URL or ID cannot be empty.")

    is_url = any(token in value.lower() for token in ("://", "youtube.", "youtu.be"))
    if is_url or "list=" in value:
        url_candidate = (
            value
            if "://" in value
            else (f"https://{value}" if is_url else f"https://www.youtube.com/?{value.lstrip('?&')}")
        )
        parsed = urlparse(url_candidate)
        playlist_ids = parse_qs(parsed.query).get("list") or parse_qs(parsed.fragment).get("list")
        if not playlist_ids:
            raise ValueError(
                f"No 'list=' parameter found in {raw_playlist!r}. "
                "If your URL contains '&list=', wrap it in quotes on the command line "
                "(or use scripts/add_clip.py for single videos)."
            )
        playlist_id = playlist_ids[0].strip()
    else:
        playlist_id = value.split("&", 1)[0].split("?", 1)[0].strip()

    return f"https://www.youtube.com/playlist?list={playlist_id}"


def fetch_playlist_videos(raw_playlist: str) -> tuple[str, list[dict[str, str]]]:
    """Return (playlist_title, playable_videos) for a YouTube playlist URL or ID."""
    url = normalize_playlist_url(raw_playlist)
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "ignoreerrors": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise RuntimeError(f"Could not load playlist: {raw_playlist}")

    playlist_title = str(info.get("title") or info.get("id") or raw_playlist).strip()
    videos: list[dict[str, str]] = []
    for entry in info.get("entries") or []:
        if not entry or not entry.get("id"):
            continue
        title = str(entry.get("title") or "").strip()
        if not title or title.lower() in UNPLAYABLE_TITLES:
            print(f"Skipping unavailable video {entry['id']}: {title or 'unavailable'}")
            continue
        videos.append({"youtube_id": str(entry["id"]), "title": title})
    return playlist_title, videos


def load_existing_clips(root_dir: Path = REPO_ROOT) -> tuple[set[str], set[str]]:
    """Return (existing_clip_ids_lowercase, existing_full_video_youtube_ids) from _clips/."""
    clips_dir = root_dir / "_clips"
    existing_ids: set[str] = set()
    full_youtube_ids: set[str] = set()
    if not clips_dir.is_dir():
        return existing_ids, full_youtube_ids

    for path in sorted(clips_dir.glob("*.md")):
        existing_ids.add(path.stem.lower())
        try:
            meta = frontmatter.load(path).metadata
        except Exception:
            continue
        if meta.get("clip_id"):
            existing_ids.add(str(meta["clip_id"]).strip().lower())
        yt_id = str(meta.get("youtube_id") or "").strip()
        if yt_id and meta.get("start_time") is None and meta.get("end_time") is None:
            full_youtube_ids.add(yt_id)
    return existing_ids, full_youtube_ids


def generate_unique_clip_id(
    title: str, existing_ids: set[str], prefix: str = "", max_length: int = 48
) -> str:
    """Create a unique lowercase_underscored slug from title and optional prefix."""
    clean_prefix = slugify(prefix, separator="_", max_length=24, word_boundary=True)
    budget = max(16, max_length - len(clean_prefix) - 1) if clean_prefix else max_length
    base = slugify(title, separator="_", max_length=budget, word_boundary=True) or "clip"
    candidate = (
        f"{clean_prefix}_{base}"
        if clean_prefix and not (base == clean_prefix or base.startswith(f"{clean_prefix}_"))
        else base
    )
    unique_id, suffix = candidate, 2
    while unique_id.lower() in existing_ids:
        unique_id = f"{candidate}_{suffix}"
        suffix += 1
    return unique_id


def build_clip_frontmatter(
    clip_id: str,
    title: str,
    media: dict[str, str],
    *,
    clip_type: str | None = None,
    event: str | None = None,
    start_time: int | None = None,
    end_time: int | None = None,
    upload_date: str | None = None,
    extra_meta: dict[str, object] | None = None,
) -> dict[str, object]:
    """Assemble ordered YAML frontmatter fields for a clip markdown file."""
    info: dict[str, object] = {"clip_id": clip_id, "layout": "post", "title": title}
    if media.get("platform") == "instagram":
        info["instagram_id"] = media["instagram_id"]
        info["instagram_type"] = media["instagram_type"]
    else:
        info["youtube_id"] = media["youtube_id"]

    optional = {
        "clip_type": clip_type,
        "event": event,
        "start_time": start_time,
        "end_time": end_time,
        "upload_date": upload_date,
        **(extra_meta or {}),
    }
    info.update({k: v for k, v in optional.items() if v is not None and v != ""})
    return info


def format_clip_markdown(clip_info: dict[str, object], body: str = "") -> str:
    """Serialize clip metadata and optional body as Jekyll frontmatter markdown."""
    return frontmatter.dumps(frontmatter.Post(body, **clip_info), sort_keys=False) + "\n"


def write_clip_file(clip_info: dict[str, object], root_dir: Path = REPO_ROOT) -> Path:
    """Write _clips/<clip_id>.md and return its path."""
    clips_dir = root_dir / "_clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clip_path = (clips_dir / f"{clip_info['clip_id']}.md").resolve()
    clip_path.write_text(format_clip_markdown(clip_info), encoding="utf-8")
    return clip_path


def create_event_page(event_id: str, title: str, root_dir: Path = REPO_ROOT) -> Path:
    """Create _events/<event_id>.md using the site's 'crossref: event' convention."""
    events_dir = root_dir / "_events"
    events_dir.mkdir(parents=True, exist_ok=True)
    event_path = events_dir / f"{event_id}.md"
    post = frontmatter.Post(
        title, layout="post", title=title, clips=[], crossref="event", crossref_id=event_id
    )
    event_path.write_text(frontmatter.dumps(post, sort_keys=False) + "\n", encoding="utf-8")
    return event_path


def _select_index(prompt: str, names: list[str], allow_empty: bool = False) -> int | None:
    while True:
        choice = input(prompt).strip()
        if not choice and allow_empty:
            return None
        if choice.isdigit() and 1 <= int(choice) <= len(names):
            return int(choice) - 1
        matches = [i for i, name in enumerate(names) if choice.lower() == name.lower()]
        if matches:
            return matches[0]
        print(f"Invalid selection {choice!r}. Please try again.")


def prompt_clip_type() -> str | None:
    """Interactively prompt for an optional clip_type from VALID_CLIP_TYPES."""
    print("Clip types: " + ", ".join(f"{i}={t}" for i, t in enumerate(VALID_CLIP_TYPES, 1)))
    idx = _select_index("Select clip_type by number or name (press Enter for none): ", list(VALID_CLIP_TYPES), allow_empty=True)
    return VALID_CLIP_TYPES[idx] if idx is not None else None


def prompt_event(root_dir: Path = REPO_ROOT) -> str | None:
    """Interactively select an existing event in _events/ or enter/create a new event_id."""
    events_dir = root_dir / "_events"
    events = [
        (str(m.get("crossref_id") or p.stem), str(m.get("title") or p.stem))
        for p in (sorted(events_dir.glob("*.md")) if events_dir.is_dir() else [])
        for m in [frontmatter.load(p).metadata]
    ]
    if events:
        print("Available events:")
        for idx, (ev_id, ev_title) in enumerate(events, 1):
            print(f"  {idx}. {ev_title} ({ev_id})")

    choice = input("Tag with Event (select number, enter event_id, or press Enter to skip): ").strip()
    if not choice:
        return None
    if choice.isdigit() and 1 <= int(choice) <= len(events):
        return events[int(choice) - 1][0]

    event_id = slugify(choice, separator="_")
    if event_id and event_id not in {ev_id for ev_id, _ in events}:
        if input(f"Create missing event page '_events/{event_id}.md' [y/N]? ").strip().lower().startswith("y"):
            default_title = event_id.replace("_", " ").title()
            title = input(f"Event display title [{default_title}]: ").strip() or default_title
            print(f"Created event page: {create_event_page(event_id, title, root_dir)}")
    return event_id or None


def associate_clips_with_pages(clip_ids: list[str], root_dir: Path = REPO_ROOT) -> None:
    """Interactively associate one or more clip_ids with existing collection pages."""
    if not clip_ids:
        return
    label = "this clip" if len(clip_ids) == 1 else f"these {len(clip_ids)} clips"
    while input(f"Do you want to associate {label} with an existing page [y/N]? ").lower().startswith("y"):
        collections = sorted(COLLECTIONS_MAP.keys())
        for idx, name in enumerate(collections, 1):
            print(f"  {idx}. {name}")
        collection = collections[_select_index("Select collection by number or name: ", collections)]  # type: ignore[index]

        pages = sorted((root_dir / COLLECTIONS_MAP[collection]).glob("*.md"))
        if not pages:
            print(f"No pages found in '{collection}'.")
            continue

        for idx, page in enumerate(pages, 1):
            print(f"  {idx}. {frontmatter.load(page).metadata.get('title', page.stem)} ({page.name})")
        selected_page = pages[_select_index("Select page by number or filename: ", [p.stem for p in pages])]  # type: ignore[index]

        post = frontmatter.load(selected_page)
        if post.metadata.get("crossref") == "event" and post.metadata.get("crossref_id"):
            ev_id = str(post.metadata["crossref_id"])
            for cid in clip_ids:
                clip_path = root_dir / "_clips" / f"{cid}.md"
                if clip_path.is_file():
                    clip_post = frontmatter.load(clip_path)
                    clip_post.metadata["event"] = ev_id
                    clip_path.write_text(frontmatter.dumps(clip_post, sort_keys=False) + "\n", encoding="utf-8")
            print(f"Tagged 'event: {ev_id}' on {len(clip_ids)} clip(s).\n")
            continue

        existing = post.metadata.get("clips") or []
        clips_list = existing if isinstance(existing, list) else [existing]
        added = [cid for cid in clip_ids if cid not in clips_list]
        post.metadata["clips"] = clips_list + added
        selected_page.write_text(frontmatter.dumps(post, sort_keys=False) + "\n", encoding="utf-8")
        print(f"Added {len(added)} clip(s) to {selected_page.name}.\n")


def associate_clip_with_pages(clip_id: str, root_dir: Path = REPO_ROOT) -> None:
    """Associate a single clip_id with existing collection pages."""
    associate_clips_with_pages([clip_id], root_dir=root_dir)
