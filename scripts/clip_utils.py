#!/usr/bin/env python3
"""Shared utilities for adding and bulk-importing Lindy Collection video clips."""

from __future__ import annotations

from datetime import datetime, timezone
from html import unescape
import os
from pathlib import Path
import re
import sys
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
    "people": "_people",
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
UPPERCASE_ACRONYMS = frozenset({"ilhc", "alhc", "ulhs", "wnh", "dcss", "nyc", "uk", "us"})


class _YDLLogger:
    """Collect yt-dlp errors while suppressing noisy runtime deprecation banners."""

    def __init__(self) -> None:
        self.errors: list[str] = []

    def debug(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        self.errors.append(msg.strip())


def _is_shell_backgrounded() -> bool:
    """Return True if an interactive shell placed this process in the background (e.g. unquoted '&')."""
    try:
        return sys.stdin.isatty() and os.tcgetpgrp(sys.stdin.fileno()) != os.getpgrp()
    except OSError:
        return False


def create_video_ydl() -> yt_dlp.YoutubeDL:
    """Create a reusable yt-dlp instance for single-video metadata lookups."""
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True, "logger": _YDLLogger()}
    return yt_dlp.YoutubeDL(opts)


def parse_time_to_seconds(time_str: str | None) -> int | None:
    """Convert a duration string ('90', '1:30', '01:02:03', '1m30s') to integer seconds."""
    if not time_str or not time_str.strip():
        return None
    seconds = parse_duration(time_str.strip())
    if seconds is None or seconds < 0:
        raise ValueError(f"Invalid time format: {time_str!r}")
    return int(seconds)


def _parse_person_range_token(range_token: str) -> dict[str, int]:
    """Parse a single 'START-END' token (supporting open-ended 'START-' or '-END') into seconds."""
    token = range_token.strip()
    if "-" not in token:
        raise ValueError(
            f"Invalid person time range {range_token!r}: expected 'START-END' (e.g. '0:42-3:35', '42-', or '-48')."
        )
    raw_st, raw_et = token.split("-", 1)
    st = parse_time_to_seconds(raw_st) if raw_st.strip() else None
    et = parse_time_to_seconds(raw_et) if raw_et.strip() else None
    if st is None and et is None:
        raise ValueError(f"Invalid person time range {range_token!r}: both start and end are empty.")
    if st is not None and et is not None and et <= st:
        raise ValueError(f"Invalid person time range {range_token!r}: end_time ({et}) must be > start_time ({st}).")
    seg: dict[str, int] = {}
    if st is not None:
        seg["start_time"] = st
    if et is not None:
        seg["end_time"] = et
    return seg


def parse_person_spec(raw_spec: str) -> str | dict[str, object]:
    """
    Parse a CLI person spec into clip frontmatter form:
      - 'frankie_manning' -> 'frankie_manning' (full clip default)
      - 'chester_whitmore:0:42-3:35' or 'chester_whitmore@42-215' -> {'id': 'chester_whitmore', 'start_time': 42, 'end_time': 215}
      - 'norma_miller:10-40,180-225' -> {'id': 'norma_miller', 'segments': [{'start_time': 10, 'end_time': 40}, ...]}
    """
    cleaned = (raw_spec or "").strip()
    if not cleaned:
        raise ValueError("Person specification cannot be empty.")
    m = re.match(r"^([A-Za-z0-9_-]+?)(?:[@=:]\s*(.+))?$", cleaned)
    if not m:
        raise ValueError(f"Invalid person specification: {raw_spec!r}")
    person_id = slugify(m.group(1), separator="_")
    if not person_id:
        raise ValueError(f"Invalid person ID in {raw_spec!r}")
    raw_ranges = (m.group(2) or "").strip()
    if not raw_ranges:
        return person_id

    parts = [p.strip() for p in raw_ranges.split(",") if p.strip()]
    segments = [_parse_person_range_token(p) for p in parts]
    if len(segments) == 1:
        return {"id": person_id, **segments[0]}
    return {"id": person_id, "segments": segments}


def parse_person_specs(specs: list[str] | None) -> list[object]:
    """Parse multiple CLI --person arguments into a frontmatter `people` list."""
    return [parse_person_spec(s) for s in (specs or []) if s and s.strip()]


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


def fetch_clip_metadata(raw_source: str, ydl: yt_dlp.YoutubeDL | None = None) -> dict[str, str]:
    """Fetch platform IDs, title, and upload_date for a YouTube or Instagram clip."""
    media = parse_media_source(raw_source)
    url = (
        f"https://www.instagram.com/{media['instagram_type']}/{media['instagram_id']}/"
        if media["platform"] == "instagram"
        else f"https://www.youtube.com/watch?v={media['youtube_id']}"
    )
    try:
        if ydl is not None:
            info = ydl.extract_info(url, download=False) or {}
        else:
            with create_video_ydl() as local_ydl:
                info = local_ydl.extract_info(url, download=False) or {}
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
            bg_note = (
                " Your shell split on an unquoted '&' and ran the command in the background, cutting off '&list=...'."
                if _is_shell_backgrounded()
                else ""
            )
            raise ValueError(
                f"No 'list=' parameter found in {raw_playlist!r}.{bg_note}\n"
                "  Wrap URLs containing '&' in quotes:  'https://www.youtube.com/watch?v=...&list=...'\n"
                "  (Or omit the URL on the command line to paste it interactively without quotes.)"
            )
        playlist_id = playlist_ids[0].strip()
    else:
        playlist_id = value.split("&", 1)[0].split("?", 1)[0].strip()

    return f"https://www.youtube.com/playlist?list={playlist_id}"


def _collect_entries(entries: object) -> list[dict]:
    """Flatten playlist entries, expanding any nested tab/playlist containers."""
    collected: list[dict] = []
    for entry in entries or []:  # type: ignore[union-attr]
        if not isinstance(entry, dict):
            continue
        if entry.get("_type") == "playlist" and entry.get("entries"):
            collected.extend(_collect_entries(entry["entries"]))
        else:
            collected.append(entry)
    return collected


def fetch_playlist_videos(raw_playlist: str) -> tuple[str, list[dict[str, str]]]:
    """Return (playlist_title, playable_videos) for a YouTube playlist URL or ID."""
    url = normalize_playlist_url(raw_playlist)
    logger = _YDLLogger()
    ydl_opts = {
        "quiet": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "ignoreerrors": True,
        "logger": logger,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        detail = f" ({'; '.join(logger.errors)})" if logger.errors else ""
        raise RuntimeError(
            f"Could not load playlist {url}{detail}. "
            f"Ensure yt-dlp is up to date (installed: {yt_dlp.version.__version__}; run 'pip install -U yt-dlp')."
        )

    playlist_title = str(info.get("title") or info.get("id") or raw_playlist).strip()
    videos: list[dict[str, str]] = []
    for entry in _collect_entries(info.get("entries")):
        video_id = str(entry.get("id") or "").strip()
        if not video_id and entry.get("url"):
            try:
                video_id = YoutubeIE.extract_id(str(entry["url"]))
            except ExtractorError:
                continue
        if not video_id:
            continue
        title = str(entry.get("title") or "").strip()
        if title.lower() in UNPLAYABLE_TITLES or entry.get("availability") in {"private", "needs_auth"}:
            print(f"Skipping unavailable video {video_id}: {title or entry.get('availability')}")
            continue
        videos.append({"youtube_id": video_id, "title": title or video_id})

    if not videos:
        detail = f" yt-dlp reported: {'; '.join(logger.errors)}." if logger.errors else ""
        raise RuntimeError(
            f"Playlist '{playlist_title}' ({url}) returned 0 playable videos.{detail}\n"
            f"  Installed yt-dlp version is {yt_dlp.version.__version__}; "
            "if the playlist is public and non-empty, upgrade yt-dlp with: pip install -U yt-dlp"
        )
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
    people: list[object] | None = None,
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

    optional: dict[str, object] = {
        "clip_type": clip_type,
        "event": event,
        "people": people if people else None,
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


def _default_event_title(event_id: str) -> str:
    words = [w for w in event_id.replace("-", "_").split("_") if w]
    return " ".join(w.upper() if w.lower() in UPPERCASE_ACRONYMS else w.capitalize() for w in words) or event_id


def create_event_page(event_id: str, title: str | None = None, root_dir: Path = REPO_ROOT) -> Path:
    """Create _events/<event_id>.md using the site's 'crossref: event' convention."""
    events_dir = root_dir / "_events"
    events_dir.mkdir(parents=True, exist_ok=True)
    event_path = events_dir / f"{event_id}.md"
    display_title = (title or "").strip() or _default_event_title(event_id)
    post = frontmatter.Post(
        display_title, layout="post", title=display_title, clips=[], crossref="event", crossref_id=event_id
    )
    event_path.write_text(frontmatter.dumps(post, sort_keys=False) + "\n", encoding="utf-8")
    return event_path


def _list_known_events(root_dir: Path) -> list[tuple[str, str]]:
    events_dir = root_dir / "_events"
    if not events_dir.is_dir():
        return []
    return [
        (str(m.get("crossref_id") or p.stem), str(m.get("title") or p.stem))
        for p in sorted(events_dir.glob("*.md"))
        for m in [frontmatter.load(p).metadata]
    ]


def ensure_event_page(
    event_id: str,
    root_dir: Path = REPO_ROOT,
    *,
    interactive: bool = True,
    create_event: bool = False,
) -> None:
    """Ensure _events/<event_id>.md exists, creating or prompting if missing."""
    known_ids = {ev_id for ev_id, _ in _list_known_events(root_dir)}
    if event_id in known_ids or (root_dir / "_events" / f"{event_id}.md").exists():
        return
    default_title = _default_event_title(event_id)
    if create_event:
        print(f"Created event page: {create_event_page(event_id, default_title, root_dir)}")
    elif interactive:
        if input(f"Create missing event page '_events/{event_id}.md' [y/N]? ").strip().lower().startswith("y"):
            title = input(f"Event display title [{default_title}]: ").strip() or default_title
            print(f"Created event page: {create_event_page(event_id, title, root_dir)}")


def _default_person_title(person_id: str) -> str:
    words = [w for w in person_id.replace("-", "_").split("_") if w]
    return " ".join(w.capitalize() for w in words) or person_id


def create_person_page(
    person_id: str,
    title: str | None = None,
    *,
    historical_figure: bool = False,
    categories: list[str] | None = None,
    root_dir: Path = REPO_ROOT,
) -> Path:
    """Create a minimal structural _people/[historical_figures/]<person_id>.md stub without generated biography."""
    target_dir = root_dir / "_people" / "historical_figures" if historical_figure else root_dir / "_people"
    target_dir.mkdir(parents=True, exist_ok=True)
    person_path = target_dir / f"{person_id}.md"
    display_title = (title or "").strip() or _default_person_title(person_id)
    meta: dict[str, object] = {"layout": "post", "title": display_title}
    if categories:
        meta["categories"] = list(categories)
    post = frontmatter.Post(display_title, **meta)
    person_path.write_text(frontmatter.dumps(post, sort_keys=False) + "\n", encoding="utf-8")
    return person_path


def ensure_person_page(
    person_id: str,
    root_dir: Path = REPO_ROOT,
    *,
    interactive: bool = False,
    create_person: bool = False,
) -> None:
    """Ensure a person page for `person_id` exists anywhere under _people/ when requested."""
    people_dir = root_dir / "_people"
    if people_dir.is_dir():
        for p in people_dir.rglob("*.md"):
            if p.stem == person_id:
                return
            try:
                if str(frontmatter.load(p).metadata.get("person_id") or "") == person_id:
                    return
            except Exception:
                continue
    default_title = _default_person_title(person_id)
    if create_person:
        print(f"Created person page: {create_person_page(person_id, default_title, root_dir=root_dir)}")
    elif interactive:
        if input(f"Create missing person page '_people/{person_id}.md' [y/N]? ").strip().lower().startswith("y"):
            title = input(f"Person display title [{default_title}]: ").strip() or default_title
            print(f"Created person page: {create_person_page(person_id, title, root_dir=root_dir)}")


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


def prompt_event(root_dir: Path = REPO_ROOT, *, allow_create: bool = True) -> str | None:
    """Interactively select an existing event in _events/ or enter/create a new event_id."""
    events = _list_known_events(root_dir)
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
    if event_id and allow_create:
        ensure_event_page(event_id, root_dir, interactive=True)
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

        pages = sorted((root_dir / COLLECTIONS_MAP[collection]).rglob("*.md"))
        if not pages:
            print(f"No pages found in '{collection}'.")
            continue

        col_root = root_dir / COLLECTIONS_MAP[collection]
        for idx, page in enumerate(pages, 1):
            rel_label = page.relative_to(col_root).as_posix()
            print(f"  {idx}. {frontmatter.load(page).metadata.get('title', page.stem)} ({rel_label})")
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
