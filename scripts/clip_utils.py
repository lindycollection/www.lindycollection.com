#!/usr/bin/env python3
"""Shared utilities for adding and bulk-importing Lindy Collection video clips."""

from __future__ import annotations

from datetime import datetime, timezone
import atexit
from html import unescape
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Any, Sequence
from urllib.parse import parse_qs, unquote, urlparse

import frontmatter
from slugify import slugify
import yaml
import yt_dlp
from yt_dlp.extractor.instagram import InstagramIE
from yt_dlp.extractor.youtube import YoutubeIE
from yt_dlp.utils import ExtractorError, parse_duration

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from scripts.tagging.clip_type_rules import (  # noqa: E402
    CLIP_TYPE_CHOICES,
    VALID_CLIP_TYPES,
    infer_clip_type_from_title,
    resolve_effective_clip_type,
)
from youtube_api import (  # noqa: E402
    YouTubeApiError,
    fetch_youtube_playlist_api,
    fetch_youtube_videos_batch,
    is_youtube_rate_limit_error,
    resolve_youtube_api_key,
)

COLLECTIONS_MAP: dict[str, str] = {
    "aerials": "_aerials",
    "bands": "_bands",
    "events": "_events",
    "historical_clips": "_historical_clips",
    "people": "_people",
    "jazz": "_jazz",
    "routines": "_routines",
    "songs": "_songs",
}
collections_map = COLLECTIONS_MAP

UNPLAYABLE_TITLES = frozenset({"[private video]", "[deleted video]", "[unavailable video]"})
UPPERCASE_ACRONYMS = frozenset(
    {
        "ilhc",
        "alhc",
        "ulhs",
        "wnh",
        "dcss",
        "nyc",
        "uk",
        "us",
        "sea",
        "jb",
        "esdc",
        "csc",
        "asdc",
        "mwlf",
        "sonh",
        "rtsf",
        "csi",
        "abw",
        "ebc",
        "ebf",
        "glbe",
        "nh",
        "njc",
        "hrh",
        "mlx",
        "elef",
    }
)
DEFAULT_YT_COOKIES_PATH = Path.home() / "yt-cookies.txt"
_TEMP_COOKIE_CACHE: dict[Path, str] = {}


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


def _is_usable_cookies_file(path: Path | None) -> bool:
    try:
        return path is not None and path.is_file() and os.access(path, os.R_OK)
    except OSError:
        return False


def resolve_yt_cookies_path(
    explicit_cookies: Path | str | None = None,
    *,
    use_default: bool = True,
) -> Path | None:
    """
    Optionally resolve a Netscape-format YouTube cookies.txt path for yt-dlp calls.
    Returns None if missing or unreadable so callers proceed unauthenticated:
    1. Explicit --cookies PATH
    2. YT_COOKIES_FILE env var
    3. ~/yt-cookies.txt default (when use_default=True)
    """
    if explicit_cookies is not None and str(explicit_cookies).strip():
        cand = Path(str(explicit_cookies)).expanduser()
        return cand if _is_usable_cookies_file(cand) else None

    env_val = os.environ.get("YT_COOKIES_FILE", "").strip()
    if env_val:
        env_p = Path(env_val).expanduser()
        if _is_usable_cookies_file(env_p):
            return env_p

    if use_default and _is_usable_cookies_file(DEFAULT_YT_COOKIES_PATH):
        return DEFAULT_YT_COOKIES_PATH
    return None


def _prepare_temp_cookiefile(cookies_path: Path | str | None) -> str | None:
    """Copy a readable cookies file once per process into a temp file so the original is never modified."""
    if not cookies_path:
        return None
    resolved = Path(cookies_path).expanduser().resolve()
    if not _is_usable_cookies_file(resolved):
        return None
    cached = _TEMP_COOKIE_CACHE.get(resolved)
    if cached and Path(cached).is_file():
        return cached
    fd, tmp_path = tempfile.mkstemp(prefix="lindy_yt_cookies_", suffix=".txt")
    os.close(fd)
    shutil.copyfile(resolved, tmp_path)
    _TEMP_COOKIE_CACHE[resolved] = tmp_path

    def _cleanup(p: str = tmp_path) -> None:
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:
            pass

    atexit.register(_cleanup)
    return tmp_path


def create_video_ydl(cookies_file: Path | str | None = None) -> yt_dlp.YoutubeDL:
    """Create a reusable yt-dlp instance for single-video metadata lookups."""
    opts: dict[str, object] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "ignore_no_formats_error": True,
        "logger": _YDLLogger(),
    }
    tmp_cookies = _prepare_temp_cookiefile(cookies_file)
    if tmp_cookies:
        opts["cookiefile"] = tmp_cookies
    return yt_dlp.YoutubeDL(opts)


def parse_time_to_seconds(time_str: str | None) -> int | None:
    """Convert a duration string ('90', '1:30', '01:02:03', '1m30s') to integer seconds."""
    if not time_str or not time_str.strip():
        return None
    seconds = parse_duration(time_str.strip())
    if seconds is None or seconds < 0:
        raise ValueError(f"Invalid time format: {time_str!r}")
    return int(seconds)


def parse_person_spec(raw_spec: str) -> str:
    """
    Parse a CLI person spec into a whole-clip frontmatter `person_id` slug:
      - 'frankie_manning' -> 'frankie_manning'
    Interval-bounded appearances belong in `segments:` rather than top-level `people:`.
    """
    cleaned = (raw_spec or "").strip()
    if not cleaned:
        raise ValueError("Person specification cannot be empty.")
    if any(sep in cleaned for sep in ("@", "=", ":")):
        raise ValueError(
            f"Top-level 'people' only accepts whole-clip person IDs (got {raw_spec!r}). "
            "Use 'segments:' in clip frontmatter for interval-bounded appearances."
        )
    if not re.match(r"^[A-Za-z0-9_ -]+$", cleaned):
        raise ValueError(f"Invalid person specification: {raw_spec!r}")
    person_id = slugify(cleaned, separator="_")
    if not person_id:
        raise ValueError(f"Invalid person ID in {raw_spec!r}")
    return person_id


def parse_person_specs(specs: list[str] | None) -> list[str]:
    """Parse multiple CLI --person arguments into a deduplicated whole-clip frontmatter `people` list."""
    seen: set[str] = set()
    result: list[str] = []
    for s in specs or []:
        if not s or not s.strip():
            continue
        pid = parse_person_spec(s)
        if pid not in seen:
            seen.add(pid)
            result.append(pid)
    return result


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
        metadata[key] = raw_value if isinstance(parsed, (dict, list)) or key in ("event", "song") else parsed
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


def is_unavailable_video_error(message: str) -> bool:
    """Return True if a yt-dlp error indicates a private, deleted, or permanently unavailable video."""
    lowered = message.lower()
    if any(
        transient in lowered
        for transient in (
            "rate-limited by youtube",
            "this content isn't available, try again later",
            "http error 429",
            "too many requests",
            "http error 403",
            "sign in to confirm you",
        )
    ):
        return False
    return any(
        marker in lowered
        for marker in (
            "private video",
            "this video is private",
            "this video has been removed",
            "video unavailable",
            "this video is no longer available",
            "this video is not available",
            "account associated with this video has been terminated",
            "members-only content",
            "join this channel to get access",
        )
    )


def fetch_clip_metadata(
    raw_source: str,
    ydl: yt_dlp.YoutubeDL | None = None,
    *,
    youtube_api_key: str | None = None,
    use_youtube_api: bool = True,
    cookies_file: Path | str | None = None,
) -> dict[str, Any]:
    """
    Fetch platform IDs, title, upload_date, and optional YouTube description/duration/chapters
    for a YouTube or Instagram clip.
    Prefers official YouTube Data API v3 (`YOUTUBE_API_KEY` or `--youtube-api-key`) when configured
    to avoid unauthenticated `yt-dlp` scraping, falling back transparently to `yt-dlp`.
    """
    media: dict[str, Any] = dict(parse_media_source(raw_source))
    if media["platform"] == "youtube" and use_youtube_api:
        eff_key = resolve_youtube_api_key(youtube_api_key)
        if eff_key:
            try:
                batch = fetch_youtube_videos_batch([media["youtube_id"]], eff_key)
                item = batch.get(media["youtube_id"])
                if item is None:
                    media["unavailable"] = "Video unavailable or private (not returned by YouTube Data API v3)"
                    return media
                raw_title = str(item.get("title") or "").strip()
                privacy = str(item.get("privacy_status") or "").strip().lower()
                if raw_title.lower() in UNPLAYABLE_TITLES or privacy == "private":
                    media["unavailable"] = privacy or raw_title or "unavailable"
                    return media
                if raw_title:
                    media["title"] = raw_title
                if item.get("upload_date"):
                    media["upload_date"] = str(item["upload_date"])
                media["description"] = str(item.get("description") or "").strip()
                media["duration_sec"] = item.get("duration_sec")
                media["channel"] = str(item.get("channel") or "").strip()
                media["chapters"] = item.get("chapters") or []
                media["has_yt_metadata"] = True
                return media
            except YouTubeApiError as api_exc:
                print(f"Note: YouTube Data API v3 unavailable ({api_exc}); falling back to yt-dlp.", file=sys.stderr)

    url = (
        f"https://www.instagram.com/{media['instagram_type']}/{media['instagram_id']}/"
        if media["platform"] == "instagram"
        else f"https://www.youtube.com/watch?v={media['youtube_id']}"
    )

    def _attempt(active_cookies: Path | str | None) -> dict:
        if ydl is not None:
            return ydl.extract_info(url, download=False) or {}
        with create_video_ydl(cookies_file=active_cookies) as local_ydl:
            return local_ydl.extract_info(url, download=False) or {}

    try:
        try:
            info = _attempt(cookies_file)
        except Exception as first_exc:
            if (
                ydl is None
                and cookies_file is not None
                and not is_unavailable_video_error(str(first_exc))
                and not is_youtube_rate_limit_error(str(first_exc))
            ):
                info = _attempt(None)
            else:
                raise
        raw_title = str(info.get("title") or "").strip()
        availability = str(info.get("availability") or "").strip()
        if raw_title.lower() in UNPLAYABLE_TITLES or availability in {"private", "needs_auth", "subscriber_only"}:
            media["unavailable"] = availability or raw_title or "unavailable"
        elif raw_title:
            media["title"] = raw_title
        upload_date = _format_upload_date(info)
        if upload_date:
            media["upload_date"] = upload_date
        if media["platform"] == "youtube" and ("description" in info or info.get("duration") is not None):
            media["description"] = str(info.get("description") or "").strip()
            media["duration_sec"] = info.get("duration")
            media["channel"] = str(info.get("channel") or info.get("uploader") or "").strip()
            media["chapters"] = info.get("chapters") or []
            media["has_yt_metadata"] = True
    except Exception as exc:
        err_msg = str(exc)
        if is_youtube_rate_limit_error(err_msg):
            media["rate_limited"] = err_msg
        elif is_unavailable_video_error(err_msg):
            media["unavailable"] = err_msg
        print(f"Could not auto-fetch metadata from {media['platform']} ({exc}).")
    return media


def cache_imported_yt_metadata(
    entries: Sequence[dict[str, Any]],
    root_dir: Path = REPO_ROOT,
    db_path: Path | None = None,
) -> int:
    """
    Persist fetched YouTube descriptions/channels/durations/chapters into `.tagging/workspace.sqlite3`
    without creating `.tagging/` when no entries carry YouTube metadata.
    """
    valid_entries = [
        e for e in entries if e.get("youtube_id") and e.get("has_yt_metadata")
    ]
    if not valid_entries:
        return 0
    from scripts.tagging.db import open_workspace_db, upsert_yt_metadata_batch

    target_db = db_path or (root_dir / ".tagging" / "workspace.sqlite3")
    conn = open_workspace_db(target_db)
    try:
        return upsert_yt_metadata_batch(conn, valid_entries)
    finally:
        conn.close()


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


def fetch_playlist_videos(
    raw_playlist: str,
    *,
    youtube_api_key: str | None = None,
    use_youtube_api: bool = True,
    cookies_file: Path | str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """
    Return (playlist_title, playable_videos) for a YouTube playlist URL or ID.
    Prefers official YouTube Data API v3 (`YOUTUBE_API_KEY` or `--youtube-api-key`) when configured,
    falling back transparently to `yt-dlp`.
    """
    url = normalize_playlist_url(raw_playlist)
    if use_youtube_api:
        eff_key = resolve_youtube_api_key(youtube_api_key)
        if eff_key:
            try:
                return fetch_youtube_playlist_api(url, eff_key)
            except YouTubeApiError as api_exc:
                print(
                    f"Note: YouTube Data API v3 playlist lookup unavailable ({api_exc}); falling back to yt-dlp.",
                    file=sys.stderr,
                )

    def _extract(active_cookies: Path | str | None) -> tuple[dict | None, _YDLLogger]:
        logger = _YDLLogger()
        ydl_opts: dict[str, object] = {
            "quiet": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
            "ignoreerrors": True,
            "logger": logger,
        }
        tmp_cookies = _prepare_temp_cookiefile(active_cookies)
        if tmp_cookies:
            ydl_opts["cookiefile"] = tmp_cookies
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            return ydl.extract_info(url, download=False), logger

    info, logger = _extract(cookies_file)
    if not info and cookies_file is not None:
        info, logger = _extract(None)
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
        yt_id = str(meta.get("youtube_id") or "").strip()
        if yt_id and meta.get("start_time") is None and meta.get("end_time") is None:
            full_youtube_ids.add(yt_id)
    return existing_ids, full_youtube_ids


def generate_unique_clip_id(
    title: str, existing_ids: set[str], prefix: str = "", max_length: int = 48
) -> str:
    """Create a unique lowercase_underscored slug from title and optional prefix."""
    clean_prefix = slugify(prefix, separator="_", max_length=48, word_boundary=True)
    if clean_prefix:
        full_base = slugify(title, separator="_") or "clip"
        if full_base == clean_prefix:
            candidate = clean_prefix
        else:
            if full_base.startswith(f"{clean_prefix}_"):
                remainder = full_base[len(clean_prefix) + 1 :]
            else:
                remainder = full_base
            rem_budget = max(24, max_length - len(clean_prefix) - 1)
            trimmed_rem = slugify(remainder, separator="_", max_length=rem_budget, word_boundary=True) or "clip"
            candidate = f"{clean_prefix}_{trimmed_rem}"
    else:
        candidate = slugify(title, separator="_", max_length=max_length, word_boundary=True) or "clip"
    unique_id, suffix = candidate, 2
    while unique_id.lower() in existing_ids:
        unique_id = f"{candidate}_{suffix}"
        suffix += 1
    return unique_id


def build_clip_frontmatter(
    clip_id: str | None = None,
    title: str = "",
    media: dict[str, Any] | None = None,
    *,
    clip_type: str | None = None,
    event: str | None = None,
    people: list[object] | None = None,
    start_time: int | None = None,
    end_time: int | None = None,
    upload_date: str | None = None,
    extra_meta: dict[str, object] | None = None,
) -> dict[str, object]:
    """Assemble ordered YAML frontmatter fields for a clip markdown file (ID is encoded in the filename)."""
    del clip_id  # Clip ID is derived strictly from `_clips/<clip_id>.md` filename
    media = media or {}
    effective_clip_type = infer_clip_type_from_title(title)[0] if clip_type == "auto" else clip_type
    info: dict[str, object] = {"layout": "post", "title": title}
    if media.get("platform") == "instagram":
        info["instagram_id"] = media["instagram_id"]
        info["instagram_type"] = media["instagram_type"]
    else:
        info["youtube_id"] = media["youtube_id"]

    optional: dict[str, object] = {
        "clip_type": effective_clip_type,
        "event": event,
        "people": people if people else None,
        "start_time": start_time,
        "end_time": end_time,
        "upload_date": upload_date,
        **(extra_meta or {}),
    }
    info.update({k: v for k, v in optional.items() if v is not None and v != "" and k != "clip_id"})
    return info


def format_clip_markdown(clip_info: dict[str, object], body: str = "") -> str:
    """Serialize clip metadata and optional body as Jekyll frontmatter markdown."""
    clean_info = {k: v for k, v in clip_info.items() if k != "clip_id"}
    return frontmatter.dumps(frontmatter.Post(body, **clean_info), sort_keys=False) + "\n"


def write_clip_file(
    clip_info: dict[str, object],
    root_dir: Path = REPO_ROOT,
    *,
    clip_id: str | None = None,
) -> Path:
    """Write _clips/<clip_id>.md and return its path."""
    resolved_id = (clip_id or str(clip_info.get("clip_id") or "")).strip()
    if not resolved_id or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", resolved_id):
        raise ValueError(f"Invalid clip filename identifier {resolved_id!r} (expected lowercase [a-z0-9_-]+).")
    clips_dir = root_dir / "_clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clip_path = (clips_dir / f"{resolved_id}.md").resolve()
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
        "", layout="post", title=display_title, clips=[], crossref="event", crossref_id=event_id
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
    post = frontmatter.Post("", **meta)
    person_path.write_text(frontmatter.dumps(post, sort_keys=False) + "\n", encoding="utf-8")
    return person_path


def create_band_page(
    band_id: str,
    title: str | None = None,
    *,
    people: list[object] | None = None,
    root_dir: Path = REPO_ROOT,
) -> Path:
    """Create a frontmatter-only `_bands/<band_id>.md` stub without generated prose."""
    bands_dir = root_dir / "_bands"
    bands_dir.mkdir(parents=True, exist_ok=True)
    band_path = bands_dir / f"{band_id}.md"
    display_title = (title or "").strip() or _default_person_title(band_id)
    meta: dict[str, object] = {"layout": "post", "title": display_title}
    if people:
        meta["people"] = list(people)
    meta["clips"] = []
    post = frontmatter.Post("", **meta)
    band_path.write_text(frontmatter.dumps(post, sort_keys=False) + "\n", encoding="utf-8")
    return band_path


def create_song_page(
    song_id: str,
    title: str | None = None,
    *,
    root_dir: Path = REPO_ROOT,
) -> Path:
    """Create a frontmatter-only `_songs/<song_id>.md` stub without generated prose."""
    songs_dir = root_dir / "_songs"
    songs_dir.mkdir(parents=True, exist_ok=True)
    song_path = songs_dir / f"{song_id}.md"
    display_title = (title or "").strip() or _default_person_title(song_id)
    post = frontmatter.Post("", layout="post", title=display_title, clips=[])
    song_path.write_text(frontmatter.dumps(post, sort_keys=False) + "\n", encoding="utf-8")
    return song_path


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
