#!/usr/bin/env python3
"""
Shared YouTube Data API v3 metadata client, bot-wall / rate-limit classifiers,
and Git-worktree-aware local `./backup/` directory discovery.

Uses only the Python standard library (with optional PyYAML config reading) so
both standalone CLI scripts (`scripts/*.py`) and the tagging studio (`scripts/tagging/`)
can share official API lookups and polite fallback guardrails.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import threading
from typing import Any, Sequence
import urllib.error
from urllib.parse import parse_qs, unquote, urlencode, urlparse
import urllib.request

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore

YOUTUBE_DATA_API_BASE = "https://www.googleapis.com/youtube/v3"
YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

MEDIA_EXT_PRIORITY: tuple[str, ...] = (
    ".mp4",
    ".webm",
    ".mkv",
    ".m4v",
    ".mov",
    ".ogv",
    ".avi",
    ".flv",
    ".mpeg",
    ".mpg",
    ".3gp",
    ".ts",
    ".m4a",
)
INCOMPLETE_SUFFIXES: tuple[str, ...] = (".part", ".ytdl", ".temp", ".tmp")
_UNMERGED_STREAM_STEM_RE = re.compile(r"\.f\d+$", re.IGNORECASE)

_ISO8601_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)
_CHAPTER_LINE_RE = re.compile(
    r"^\s*(?:[\[\(\-•*]+\s*)?(?P<ts>(?:\d{1,2}:)?\d{1,2}:\d{2})(?:\s*[\]\)\-–—:]+\s*|\s+)(?P<title>\S.*)$"
)
_LOCAL_CORS_ORIGIN_RE = re.compile(
    r"^https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?$",
    re.IGNORECASE,
)

_UNPLAYABLE_API_TITLES = frozenset(
    {
        "private video",
        "deleted video",
        "[private video]",
        "[deleted video]",
        "[unavailable video]",
    }
)

_BOT_WALL_MARKERS: tuple[str, ...] = (
    "sign in to confirm you",
    "confirm that you're not a bot",
    "confirm that you\u2019re not a bot",
    "http error 429",
    "too many requests",
    "unusual traffic",
    "automated queries",
    "detected unusual traffic",
)

_SESSION_RATE_LIMIT_MARKERS: tuple[str, ...] = (
    "rate-limited by youtube",
    "this content isn't available, try again later",
    "this content isn\u2019t available, try again later",
    "http error 403",
)


class YouTubeApiError(RuntimeError):
    """Raised when an official YouTube Data API v3 request fails."""

    def __init__(self, message: str, *, status_code: int | None = None, reason: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.reason = reason


def is_youtube_bot_wall_error(message: str) -> bool:
    """
    Return True when an error indicates an IP/account bot challenge or HTTP 429 block
    where immediate retries will only extend YouTube's cooldown penalty.
    """
    lowered = (message or "").lower()
    return any(marker in lowered for marker in _BOT_WALL_MARKERS)


def is_youtube_rate_limit_error(message: str) -> bool:
    """
    Return True when an error indicates any YouTube bot challenge, HTTP 429,
    session rate-limit, or 403 token/throttle rejection.
    """
    if is_youtube_bot_wall_error(message):
        return True
    lowered = (message or "").lower()
    return any(marker in lowered for marker in _SESSION_RATE_LIMIT_MARKERS)


def is_allowed_local_cors_origin(origin: str | None) -> bool:
    """Allow cross-port browser requests strictly from local loopback dev servers (e.g. localhost:4000)."""
    if not origin:
        return False
    return bool(_LOCAL_CORS_ORIGIN_RE.match(origin.strip()))


def guess_media_mime_type(path: Path) -> str:
    """Return an HTML5 `<video>`-compatible MIME type for a local backup media file."""
    mapping = {
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
        ".mov": "video/quicktime",
        ".ogv": "video/ogg",
        ".m4a": "audio/mp4",
    }
    return mapping.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "video/mp4"


def discover_git_main_worktree(repo_root: Path) -> Path | None:
    """
    If `repo_root` is a linked Git worktree (`.git` is a `gitdir:` file), locate and
    return the main repository checkout root directory, or `None` if not in a linked worktree
    (or if the main worktree path is inaccessible in the current environment).
    """
    try:
        dot_git = repo_root / ".git"
        if not dot_git.is_file():
            return None
        first_line = dot_git.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
        if not first_line.lower().startswith("gitdir:"):
            return None
        raw_gitdir = first_line.split(":", 1)[1].strip()
        if not raw_gitdir:
            return None
        gitdir = Path(raw_gitdir)
        if not gitdir.is_absolute():
            gitdir = (repo_root / gitdir).resolve()
        else:
            gitdir = gitdir.resolve()

        common_dir: Path | None = None
        commondir_file = gitdir / "commondir"
        if commondir_file.is_file():
            rel_common = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
            if rel_common:
                cand = Path(rel_common)
                common_dir = cand.resolve() if cand.is_absolute() else (gitdir / cand).resolve()
        elif gitdir.parent.name == "worktrees":
            common_dir = gitdir.parent.parent.resolve()

        if common_dir is None:
            return None
        main_root = common_dir.parent if common_dir.name == ".git" else common_dir
        if main_root.is_dir() and main_root.resolve() != repo_root.resolve():
            return main_root.resolve()
    except OSError:
        return None
    return None


def _dir_has_media_or_archive(directory: Path) -> bool:
    try:
        if not directory.is_dir():
            return False
        with os.scandir(directory) as scan_it:
            for entry in scan_it:
                if entry.name == ".yt-dlp-archive.txt":
                    return True
                if not entry.name.startswith(".") and entry.is_file():
                    return True
    except OSError:
        return False
    return False


def resolve_backup_dir(repo_root: Path, explicit_backup_dir: Path | str | None = None) -> Path:
    """
    Resolve the local video backup directory with worktree awareness:
      1. Explicit `--backup-dir` / `--output-dir` CLI path
      2. `LINDY_BACKUP_DIR` environment variable
      3. `<repo_root>/backup` if it already exists and is non-empty (including symlinks)
      4. `<git_main_worktree>/backup` if `repo_root` is a Git worktree and the main checkout has `backup/`
      5. Default `<repo_root>/backup`
    """
    if explicit_backup_dir is not None and str(explicit_backup_dir).strip():
        return Path(str(explicit_backup_dir)).expanduser().resolve()

    env_dir = os.environ.get("LINDY_BACKUP_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    local_dir = repo_root / "backup"
    if _dir_has_media_or_archive(local_dir):
        return local_dir.resolve()

    main_wt = discover_git_main_worktree(repo_root)
    if main_wt is not None:
        main_backup = main_wt / "backup"
        try:
            if main_backup.is_dir():
                return main_backup.resolve()
        except OSError:
            pass

    return local_dir.resolve()


def index_backup_files_by_id(backup_dir: Path) -> dict[str, Path]:
    """
    Scan `backup_dir` and return `{media_id: resolved_file_path}` choosing the highest-priority
    browser-playable container (`.mp4` before `.webm` before `.mkv`) and ignoring incomplete/0-byte files.
    """
    found: dict[str, tuple[int, Path]] = {}
    try:
        if not backup_dir.is_dir():
            return {}
        with os.scandir(backup_dir) as scan_it:
            entries = list(scan_it)
    except OSError:
        return {}

    incomplete_prefixes: set[str] = set()
    for entry in entries:
        name_lower = entry.name.lower()
        if name_lower.endswith(INCOMPLETE_SUFFIXES) or ".part-frag" in name_lower:
            base_id = entry.name.split(".", 1)[0]
            if base_id:
                incomplete_prefixes.add(base_id)

    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if not entry.is_file() or entry.stat().st_size <= 0:
                continue
        except OSError:
            continue
        name_lower = entry.name.lower()
        if name_lower.endswith(INCOMPLETE_SUFFIXES) or ".part-frag" in name_lower:
            continue
        stem, ext = os.path.splitext(entry.name)
        ext_l = ext.lower()
        if not stem or stem in incomplete_prefixes or _UNMERGED_STREAM_STEM_RE.search(stem):
            continue
        if ext_l not in MEDIA_EXT_PRIORITY:
            continue
        prio = MEDIA_EXT_PRIORITY.index(ext_l)
        prev = found.get(stem)
        if prev is None or prio < prev[0]:
            found[stem] = (prio, Path(entry.path).resolve())

    return {media_id: pair[1] for media_id, pair in found.items()}


_BACKUP_INDEX_CACHE_LOCK = threading.Lock()
_BACKUP_INDEX_CACHE: dict[Path, tuple[tuple[Any, ...], dict[str, Path]]] = {}


def invalidate_backup_index_cache(backup_dir: Path | None = None) -> None:
    """Clear cached `./backup/` media indices."""
    with _BACKUP_INDEX_CACHE_LOCK:
        if backup_dir is None:
            _BACKUP_INDEX_CACHE.clear()
        else:
            _BACKUP_INDEX_CACHE.pop(backup_dir.resolve(), None)


def get_cached_backup_files_by_id(backup_dir: Path) -> dict[str, Path]:
    """
    Return `index_backup_files_by_id(backup_dir)` backed by a directory-mtime-validated
    in-memory cache so Review Studio endpoints avoid `stat()`ing thousands of video files per request.
    """
    try:
        resolved_dir = backup_dir.resolve()
        dir_st = resolved_dir.stat()
    except OSError:
        return {}
    if not os.path.isdir(resolved_dir):
        return {}

    fast_sig: tuple[Any, ...] = (dir_st.st_mtime_ns, dir_st.st_ctime_ns)
    with _BACKUP_INDEX_CACHE_LOCK:
        cached = _BACKUP_INDEX_CACHE.get(resolved_dir)
        if cached is not None and cached[0] == fast_sig and len(cached[1]) > 64:
            return cached[1]

    # For small directories (<=64 files, e.g. unit tests mutating a 0-byte file in-place) or cache miss,
    # compute or verify the full index.
    if cached is not None and len(cached[1]) <= 64:
        try:
            small_sig_parts: list[Any] = [dir_st.st_mtime_ns, dir_st.st_ctime_ns]
            with os.scandir(resolved_dir) as scan_it:
                for entry in sorted(scan_it, key=lambda e: e.name):
                    if not entry.name.startswith("."):
                        est = entry.stat(follow_symlinks=False)
                        small_sig_parts.append((entry.name, est.st_size, est.st_mtime_ns))
            small_sig = tuple(small_sig_parts)
            with _BACKUP_INDEX_CACHE_LOCK:
                cached2 = _BACKUP_INDEX_CACHE.get(resolved_dir)
                if cached2 is not None and cached2[0] == small_sig:
                    return cached2[1]
        except OSError:
            small_sig = fast_sig
    else:
        small_sig = fast_sig

    indexed = index_backup_files_by_id(resolved_dir)
    store_sig = fast_sig
    if len(indexed) <= 64:
        try:
            parts_after: list[Any] = [dir_st.st_mtime_ns, dir_st.st_ctime_ns]
            with os.scandir(resolved_dir) as scan_it:
                for entry in sorted(scan_it, key=lambda e: e.name):
                    if not entry.name.startswith("."):
                        est = entry.stat(follow_symlinks=False)
                        parts_after.append((entry.name, est.st_size, est.st_mtime_ns))
            store_sig = tuple(parts_after)
        except OSError:
            store_sig = small_sig

    with _BACKUP_INDEX_CACHE_LOCK:
        _BACKUP_INDEX_CACHE[resolved_dir] = (store_sig, indexed)
    return indexed


def resolve_youtube_api_key(explicit_key: str | None = None) -> str | None:
    """
    Resolve an optional YouTube Data API v3 key from:
      1. Explicit `--youtube-api-key` argument
      2. `YOUTUBE_API_KEY` environment variable
      3. `~/.config/lindycollection/config.yaml` or `~/.config/youtube-api/config.yaml` (`youtube_api_key` / `api_key`)
      4. `~/.config/gemini-api/config.yaml` (`youtube_api_key` field only)
    """
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()

    env_val = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if env_val:
        return env_val

    if yaml is not None:
        config_candidates: tuple[tuple[Path, tuple[str, ...]], ...] = (
            (Path.home() / ".config" / "lindycollection" / "config.yaml", ("youtube_api_key", "youtubeApiKey", "api_key")),
            (Path.home() / ".config" / "youtube-api" / "config.yaml", ("youtube_api_key", "youtubeApiKey", "api_key", "apiKey")),
            (Path.home() / ".config" / "gemini-api" / "config.yaml", ("youtube_api_key", "youtubeApiKey")),
        )
        for cfg_path, keys in config_candidates:
            try:
                if cfg_path.is_file():
                    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
                    if isinstance(cfg, dict):
                        for k in keys:
                            val = str(cfg.get(k) or "").strip()
                            if val:
                                return val
            except Exception:
                continue
    return None


def parse_iso8601_duration(raw_duration: str | None) -> int | None:
    """Convert a YouTube ISO-8601 duration string (e.g. 'PT3M42S', 'PT1H02M03S') to integer seconds."""
    text = str(raw_duration or "").strip().upper()
    if not text:
        return None
    match = _ISO8601_DURATION_RE.match(text)
    if not match or text == "P" or text == "PT":
        return None
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def _timestamp_to_seconds(ts: str) -> int:
    parts = [int(p) for p in ts.strip().split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0


def parse_chapters_from_description(
    description: str,
    duration_sec: int | None = None,
) -> list[dict[str, Any]]:
    """
    Extract YouTube-style chapter markers (`0:00 Intro`, `1:24 Jam`, ...) from a video description.
    Requires at least 2 strictly increasing timestamps starting at `0:00` per YouTube's chapter rules.
    """
    if not description:
        return []
    raw_markers: list[tuple[int, str]] = []
    for line in description.splitlines():
        m = _CHAPTER_LINE_RE.match(line)
        if not m:
            continue
        sec = _timestamp_to_seconds(m.group("ts"))
        title = m.group("title").strip(" -–—:\t")
        if not title:
            continue
        raw_markers.append((sec, title))

    if len(raw_markers) < 2 or raw_markers[0][0] != 0:
        return []
    for i in range(1, len(raw_markers)):
        if raw_markers[i][0] <= raw_markers[i - 1][0]:
            return []
        if duration_sec is not None and duration_sec > 0 and raw_markers[i][0] >= duration_sec:
            return []

    chapters: list[dict[str, Any]] = []
    for idx, (start_s, title) in enumerate(raw_markers):
        if idx + 1 < len(raw_markers):
            end_s: int | None = raw_markers[idx + 1][0]
        else:
            end_s = duration_sec if (duration_sec is not None and duration_sec > start_s) else None
        chapters.append(
            {
                "start_time": start_s,
                "end_time": end_s,
                "title": title,
            }
        )
    return chapters


def _youtube_api_get(
    endpoint: str,
    params: dict[str, str],
    api_key: str,
    *,
    timeout: int = 30,
) -> dict[str, Any]:
    url = f"{YOUTUBE_DATA_API_BASE}/{endpoint.lstrip('/')}?{urlencode(params)}"
    req = urllib.request.Request(
        url,
        headers={
            "X-Goog-Api-Key": api_key.strip(),
            "Accept": "application/json",
            "User-Agent": "LindyCollection-MetadataSync/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw_body = exc.read().decode("utf-8", errors="replace")
        reason = ""
        detail = f"HTTP {exc.code}"
        try:
            err_json = json.loads(raw_body)
            err_obj = err_json.get("error") or {}
            msg = str(err_obj.get("message") or "").strip()
            errs = err_obj.get("errors") or []
            if errs and isinstance(errs[0], dict):
                reason = str(errs[0].get("reason") or "").strip()
            if msg:
                detail = f"HTTP {exc.code} ({reason}): {msg}" if reason else f"HTTP {exc.code}: {msg}"
        except Exception:
            if raw_body.strip():
                detail = f"HTTP {exc.code}: {raw_body.strip()[:240]}"
        raise YouTubeApiError(
            f"YouTube Data API v3 error — {detail}",
            status_code=exc.code,
            reason=reason,
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise YouTubeApiError(f"YouTube Data API v3 request failed: {exc}") from exc


def fetch_youtube_videos_batch(
    video_ids: Sequence[str],
    api_key: str,
    *,
    timeout: int = 30,
) -> dict[str, dict[str, Any]]:
    """
    Fetch metadata for any number of YouTube video IDs via official YouTube Data API v3 `videos.list`,
    batching up to 50 IDs per single HTTP request (1 quota unit per 50 videos).

    Returns `{youtube_id: {...}}` for every video returned by YouTube. Videos that are deleted,
    invalid, or private (inaccessible to public API keys) are omitted from the returned dict.
    """
    if not api_key or not api_key.strip():
        raise ValueError("YouTube Data API v3 key is required.")

    unique_ids: list[str] = []
    seen: set[str] = set()
    for raw_id in video_ids:
        vid = str(raw_id or "").strip()
        if vid and YOUTUBE_ID_RE.fullmatch(vid) and vid not in seen:
            seen.add(vid)
            unique_ids.append(vid)

    results: dict[str, dict[str, Any]] = {}
    for offset in range(0, len(unique_ids), 50):
        chunk = unique_ids[offset : offset + 50]
        payload = _youtube_api_get(
            "videos",
            {
                "part": "snippet,contentDetails,status",
                "id": ",".join(chunk),
                "maxResults": "50",
            },
            api_key,
            timeout=timeout,
        )
        for item in payload.get("items") or []:
            if not isinstance(item, dict):
                continue
            vid = str(item.get("id") or "").strip()
            if not vid:
                continue
            snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
            content_details = item.get("contentDetails") if isinstance(item.get("contentDetails"), dict) else {}
            status = item.get("status") if isinstance(item.get("status"), dict) else {}
            privacy = str(status.get("privacyStatus") or "public").strip().lower()
            title = str(snippet.get("title") or "").strip()
            description = str(snippet.get("description") or "").strip()
            published_at = str(snippet.get("publishedAt") or "").strip() or None
            duration_sec = parse_iso8601_duration(content_details.get("duration"))
            channel = str(snippet.get("channelTitle") or "").strip()
            results[vid] = {
                "youtube_id": vid,
                "title": title,
                "description": description,
                "upload_date": published_at,
                "duration_sec": duration_sec,
                "channel": channel,
                "chapters": parse_chapters_from_description(description, duration_sec),
                "privacy_status": privacy,
            }

    return results


def _extract_playlist_id(playlist_url_or_id: str) -> str:
    val = str(playlist_url_or_id or "").strip()
    if "://" in val or "list=" in val:
        cand = val if "://" in val else f"https://www.youtube.com/playlist?{val.lstrip('?&')}"
        parsed = urlparse(cand)
        ids = parse_qs(parsed.query).get("list") or parse_qs(parsed.fragment).get("list")
        if ids and ids[0].strip():
            return ids[0].strip()
    return val.split("&", 1)[0].split("?", 1)[0].strip()


def _parse_channel_spec(channel_spec: str) -> tuple[str, str]:
    """
    Parse a YouTube channel URL, UC... ID, @handle, /user/, or /c/ identifier.
    Returns `(lookup_kind, value)` where `lookup_kind` is one of `'id'`, `'handle'`, `'username'`, `'ambiguous'`.
    """
    val = str(channel_spec or "").strip()
    if not val:
        raise ValueError("Channel URL, handle, or ID cannot be empty.")

    if re.fullmatch(r"UC[A-Za-z0-9_-]{22}", val):
        return "id", val
    if val.startswith("@") and "/" not in val:
        return "handle", val

    if "://" in val or "youtube." in val.lower():
        cand = val if "://" in val else f"https://{val}"
        parsed = urlparse(cand)
        parts = [p for p in parsed.path.split("/") if p]
        if parts:
            if parts[0].startswith("@"):
                return "handle", parts[0]
            if len(parts) >= 2:
                kind = parts[0].lower()
                if kind == "channel" and re.fullmatch(r"UC[A-Za-z0-9_-]{22}", parts[1]):
                    return "id", parts[1]
                if kind == "user":
                    return "username", parts[1]
                if kind == "c":
                    return "ambiguous", parts[1]
            if len(parts) == 1:
                return "ambiguous", parts[0]

    return "ambiguous", val.lstrip("@")


def resolve_youtube_channel_api(
    channel_spec: str,
    api_key: str,
    *,
    timeout: int = 30,
) -> dict[str, str]:
    """
    Resolve a YouTube channel ID, @handle, /user/, /c/, or URL via `channels.list`
    (1 quota unit) and return `{channel_id, title, description, uploads_playlist_id}`.
    """
    if not api_key or not api_key.strip():
        raise ValueError("YouTube Data API v3 key is required.")

    kind, value = _parse_channel_spec(channel_spec)
    attempts: list[dict[str, str]] = []
    if kind == "id":
        attempts.append({"part": "snippet,contentDetails", "id": value})
    elif kind == "handle":
        handle = value if value.startswith("@") else f"@{value}"
        attempts.append({"part": "snippet,contentDetails", "forHandle": handle})
    elif kind == "username":
        attempts.append({"part": "snippet,contentDetails", "forUsername": value})
    else:
        attempts.append({"part": "snippet,contentDetails", "forHandle": f"@{value}"})
        attempts.append({"part": "snippet,contentDetails", "forUsername": value})

    items: list[dict[str, Any]] = []
    for params in attempts:
        resp = _youtube_api_get("channels", params, api_key, timeout=timeout)
        items = [x for x in (resp.get("items") or []) if isinstance(x, dict)]
        if items:
            break

    if not items:
        raise YouTubeApiError(
            f"Channel {channel_spec!r} not found via YouTube Data API v3.",
            status_code=404,
            reason="channelNotFound",
        )

    item = items[0]
    channel_id = str(item.get("id") or "").strip()
    snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
    content_details = item.get("contentDetails") if isinstance(item.get("contentDetails"), dict) else {}
    related = content_details.get("relatedPlaylists") if isinstance(content_details.get("relatedPlaylists"), dict) else {}
    uploads_id = str(related.get("uploads") or "").strip()
    if not uploads_id and channel_id.startswith("UC") and len(channel_id) > 2:
        uploads_id = "UU" + channel_id[2:]

    return {
        "channel_id": channel_id,
        "title": str(snippet.get("title") or channel_id).strip(),
        "description": str(snippet.get("description") or "").strip(),
        "uploads_playlist_id": uploads_id,
    }


def fetch_channel_playlists_api(
    channel_id: str,
    api_key: str,
    *,
    timeout: int = 30,
) -> list[dict[str, Any]]:
    """
    List public playlists belonging to `channel_id` via paginated `playlists.list`
    (1 quota unit per 50 playlists).
    """
    if not api_key or not api_key.strip():
        raise ValueError("YouTube Data API v3 key is required.")
    cid = str(channel_id or "").strip()
    if not cid:
        raise ValueError("channel_id is required.")

    playlists: list[dict[str, Any]] = []
    page_token: str | None = None
    while True:
        params: dict[str, str] = {
            "part": "snippet,contentDetails",
            "channelId": cid,
            "maxResults": "50",
        }
        if page_token:
            params["pageToken"] = page_token
        page = _youtube_api_get("playlists", params, api_key, timeout=timeout)
        for item in page.get("items") or []:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            if not pid:
                continue
            snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
            content_details = item.get("contentDetails") if isinstance(item.get("contentDetails"), dict) else {}
            playlists.append(
                {
                    "playlist_id": pid,
                    "title": str(snippet.get("title") or pid).strip(),
                    "description": str(snippet.get("description") or "").strip(),
                    "published_at": str(snippet.get("publishedAt") or "").strip(),
                    "item_count": int(content_details.get("itemCount") or 0),
                }
            )
        next_tok = str(page.get("nextPageToken") or "").strip()
        if not next_tok:
            break
        page_token = next_tok

    return playlists


def fetch_youtube_playlist_api(
    playlist_url_or_id: str,
    api_key: str,
    *,
    timeout: int = 30,
) -> tuple[str, list[dict[str, Any]]]:
    """
    Fetch `(playlist_title, playable_videos)` using official YouTube Data API v3
    `playlists.list` + paginated `playlistItems.list` (50 videos per request).
    Each entry includes `youtube_id`, `title`, and (when present) `upload_date`,
    `description`, `channel`, `chapters`, and `has_yt_metadata`.
    """
    if not api_key or not api_key.strip():
        raise ValueError("YouTube Data API v3 key is required.")

    playlist_id = _extract_playlist_id(playlist_url_or_id)
    if not playlist_id:
        raise ValueError(f"Invalid playlist identifier: {playlist_url_or_id!r}")

    pl_resp = _youtube_api_get(
        "playlists",
        {"part": "snippet", "id": playlist_id},
        api_key,
        timeout=timeout,
    )
    pl_items = pl_resp.get("items") or []
    if not pl_items:
        raise YouTubeApiError(
            f"Playlist {playlist_id!r} was not found or is private via YouTube Data API v3.",
            status_code=404,
            reason="playlistNotFound",
        )
    pl_snippet = pl_items[0].get("snippet") if isinstance(pl_items[0], dict) else {}
    playlist_title = str((pl_snippet or {}).get("title") or playlist_id).strip()

    videos: list[dict[str, Any]] = []
    page_token: str | None = None
    while True:
        params: dict[str, str] = {
            "part": "snippet,contentDetails,status",
            "playlistId": playlist_id,
            "maxResults": "50",
        }
        if page_token:
            params["pageToken"] = page_token
        page = _youtube_api_get("playlistItems", params, api_key, timeout=timeout)
        for item in page.get("items") or []:
            if not isinstance(item, dict):
                continue
            snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
            content_details = item.get("contentDetails") if isinstance(item.get("contentDetails"), dict) else {}
            status = item.get("status") if isinstance(item.get("status"), dict) else {}

            res_id = snippet.get("resourceId") if isinstance(snippet.get("resourceId"), dict) else {}
            video_id = str(res_id.get("videoId") or content_details.get("videoId") or "").strip()
            if not video_id:
                continue

            title = str(snippet.get("title") or "").strip()
            privacy = str(status.get("privacyStatus") or "").strip().lower()
            if privacy in {"private", "privacyStatusUnspecified".lower()} or title.lower() in _UNPLAYABLE_API_TITLES:
                if privacy == "private" or title.lower() in _UNPLAYABLE_API_TITLES:
                    print(f"Skipping unavailable video {video_id}: {title or privacy}")
                    continue

            entry: dict[str, Any] = {
                "youtube_id": video_id,
                "title": title or video_id,
            }
            published_at = str(content_details.get("videoPublishedAt") or "").strip()
            if published_at:
                entry["upload_date"] = published_at
            channel = str(snippet.get("videoOwnerChannelTitle") or snippet.get("channelTitle") or "").strip()
            if channel:
                entry["channel"] = channel
            if "description" in snippet:
                desc = str(snippet.get("description") or "").strip()
                entry["description"] = desc
                entry["chapters"] = parse_chapters_from_description(desc, None)
                entry["has_yt_metadata"] = True
            videos.append(entry)

        next_tok = str(page.get("nextPageToken") or "").strip()
        if not next_tok:
            break
        page_token = next_tok

    if not videos:
        raise RuntimeError(f"Playlist '{playlist_title}' ({playlist_id}) returned 0 playable videos.")
    return playlist_title, videos


def stream_media_file_http(
    handler: BaseHTTPRequestHandler,
    abs_file: Path,
    *,
    head_only: bool = False,
    cors_origin: str | None = None,
) -> None:
    """Stream `abs_file` over HTTP with RFC 7233 206 Partial Content byte-range support."""
    total_size = abs_file.stat().st_size
    mime_type = guess_media_mime_type(abs_file)
    range_hdr = (handler.headers.get("Range") or "").strip()

    start = 0
    end = total_size - 1
    is_partial = False

    if range_hdr.startswith("bytes=") and total_size > 0:
        spec = range_hdr[len("bytes=") :].split(",", 1)[0].strip()
        if "-" in spec:
            raw_s, raw_e = spec.split("-", 1)
            try:
                if raw_s == "":
                    suffix_len = int(raw_e)
                    start = max(0, total_size - suffix_len)
                    end = total_size - 1
                else:
                    start = int(raw_s)
                    end = int(raw_e) if raw_e else (total_size - 1)
                    end = min(end, total_size - 1)
                is_partial = True
            except ValueError:
                is_partial = False

    if total_size > 0 and (start < 0 or start >= total_size or start > end):
        handler.send_response(416)
        if cors_origin:
            handler.send_header("Access-Control-Allow-Origin", cors_origin)
            handler.send_header("Vary", "Origin")
        handler.send_header("Content-Range", f"bytes */{total_size}")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return

    chunk_len = (end - start + 1) if total_size > 0 else 0
    handler.send_response(206 if is_partial else 200)
    if cors_origin:
        handler.send_header("Access-Control-Allow-Origin", cors_origin)
        handler.send_header("Access-Control-Expose-Headers", "Accept-Ranges, Content-Range, Content-Length")
        handler.send_header("Vary", "Origin")
    handler.send_header("Content-Type", mime_type)
    handler.send_header("Accept-Ranges", "bytes")
    if is_partial:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
    handler.send_header("Content-Length", str(chunk_len))
    handler.send_header("Cache-Control", "private, max-age=3600")
    handler.end_headers()

    if head_only or chunk_len <= 0:
        return

    remaining = chunk_len
    buf_size = 64 * 1024
    try:
        with abs_file.open("rb") as fh:
            fh.seek(start)
            while remaining > 0:
                data = fh.read(min(buf_size, remaining))
                if not data:
                    break
                handler.wfile.write(data)
                remaining -= len(data)
    except (BrokenPipeError, ConnectionResetError):
        return


def serve_local_backup_media(
    backup_dir: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> int:
    """
    Run a lightweight HTTP byte-range server exposing `backup_dir` at:
      - `GET /api/backup-index` -> `{"backups": {"<youtube_id>": ".mp4", ...}, "count": N}`
      - `GET/HEAD /api/backup-by-yt/<media_id>` -> HTTP 200/206 video stream
    Used by local Jekyll previews (`http://localhost:4000`) when Review Studio is not already running.
    """
    resolved_dir = backup_dir.resolve()

    class BackupMediaHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _cors_origin(self) -> str | None:
            origin = (self.headers.get("Origin") or "").strip()
            return origin if is_allowed_local_cors_origin(origin) else None

        def do_OPTIONS(self) -> None:
            cors = self._cors_origin()
            self.send_response(204)
            if cors:
                self.send_header("Access-Control-Allow-Origin", cors)
                self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")
                self.send_header("Vary", "Origin")
            self.end_headers()

        def _handle(self, *, head_only: bool) -> None:
            parsed = urlparse(self.path)
            cors = self._cors_origin()
            if parsed.path == "/api/backup-index":
                by_id = index_backup_files_by_id(resolved_dir)
                payload = json.dumps(
                    {
                        "ok": True,
                        "backup_dir": str(resolved_dir),
                        "count": len(by_id),
                        "backups": {k: v.suffix.lower() for k, v in sorted(by_id.items())},
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                if cors:
                    self.send_header("Access-Control-Allow-Origin", cors)
                    self.send_header("Vary", "Origin")
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                if not head_only:
                    self.wfile.write(payload)
                return

            if parsed.path.startswith("/api/backup-by-yt/"):
                media_id = unquote(parsed.path[len("/api/backup-by-yt/") :].strip("/"))
                by_id = index_backup_files_by_id(resolved_dir)
                target = by_id.get(media_id)
                if target is None or not target.is_relative_to(resolved_dir) or not target.is_file():
                    err = json.dumps({"error": f"No local backup found for {media_id!r}."}).encode("utf-8")
                    self.send_response(404)
                    if cors:
                        self.send_header("Access-Control-Allow-Origin", cors)
                        self.send_header("Vary", "Origin")
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(err)
                    return
                stream_media_file_http(self, target, head_only=head_only, cors_origin=cors)
                return

            self.send_response(404)
            self.end_headers()

        def do_HEAD(self) -> None:
            self._handle(head_only=True)

        def do_GET(self) -> None:
            self._handle(head_only=False)

    srv = ThreadingHTTPServer((host, port), BackupMediaHandler)
    count = len(index_backup_files_by_id(resolved_dir))
    print(f"Serving {count} local backup video(s) from {resolved_dir} at http://{host}:{port}/")
    print("Open http://localhost:4000/ (ghrocker) to review clips using local backups. Press Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped local backup media server.")
    finally:
        srv.server_close()
    return 0
