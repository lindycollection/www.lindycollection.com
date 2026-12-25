#!/usr/bin/env python3
"""Back up source videos for Lindy Collection clips (_clips/*.md) using yt-dlp."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass, field
import os
from pathlib import Path
import random
import re
import shutil
import sys
import time
from urllib.parse import parse_qs, urlparse

import frontmatter
import yaml
import yt_dlp
from yt_dlp.extractor.instagram import InstagramIE
from yt_dlp.extractor.youtube import YoutubeIE
from yt_dlp.utils import ExtractorError, YoutubeDLError, parse_bytes

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from clip_utils import REPO_ROOT, normalize_playlist_url  # noqa: E402
from youtube_api import (  # noqa: E402
    is_youtube_bot_wall_error,
    is_youtube_rate_limit_error,
    resolve_backup_dir,
    serve_local_backup_media,
)

DEFAULT_OUTPUT_TEMPLATE = "%(id)s.%(ext)s"
DEFAULT_ARCHIVE_FILENAME = ".yt-dlp-archive.txt"
DEFAULT_SLEEP_REQUESTS = 2.0
DEFAULT_SLEEP_INTERVAL = 15.0
DEFAULT_MAX_SLEEP_INTERVAL = 45.0
DEFAULT_LIMIT_RATE = "3M"
RATE_LIMIT_RETRY_DELAYS = (30,)

MEDIA_EXTENSIONS = frozenset(
    {
        ".3gp",
        ".avi",
        ".flv",
        ".m4a",
        ".m4v",
        ".mkv",
        ".mov",
        ".mp4",
        ".mpeg",
        ".mpg",
        ".ogv",
        ".ts",
        ".webm",
    }
)
INCOMPLETE_SUFFIXES = (".part", ".ytdl", ".temp", ".tmp")
YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
INSTAGRAM_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass
class BackupTarget:
    """A deduplicated downloadable video or playlist referenced by one or more clip files."""

    kind: str  # 'youtube' | 'instagram' | 'youtube_playlist'
    media_id: str
    url: str
    clip_files: list[str] = field(default_factory=list)

    @property
    def platform(self) -> str:
        return "instagram" if self.kind == "instagram" else "youtube"

    @property
    def key(self) -> tuple[str, str]:
        return (self.kind, self.media_id)


def _has_value(val: object) -> bool:
    return val is not None and not isinstance(val, bool) and str(val).strip() != ""


def extract_target_from_metadata(meta: dict[str, object]) -> tuple[str, str, str]:
    """
    Extract (kind, media_id, canonical_url) from a clip's YAML frontmatter.
    Follows the same media precedence as _layouts/post.html.
    Raises ValueError if no supported or valid media identifier is present.
    """
    if _has_value(meta.get("youtube_id")):
        raw_yt = str(meta["youtube_id"]).strip()
        try:
            yt_id = YoutubeIE.extract_id(raw_yt) if ("://" in raw_yt or "youtu" in raw_yt.lower()) else raw_yt
        except ExtractorError as exc:
            raise ValueError(f"invalid youtube_id {raw_yt!r}") from exc
        if not YOUTUBE_ID_RE.fullmatch(yt_id):
            raise ValueError(f"invalid youtube_id {raw_yt!r} (expected 11-character YouTube ID)")
        return ("youtube", yt_id, f"https://www.youtube.com/watch?v={yt_id}")

    if _has_value(meta.get("youtube_playlist")):
        raw_pl = str(meta["youtube_playlist"]).strip()
        pl_url = normalize_playlist_url(raw_pl)
        pl_ids = parse_qs(urlparse(pl_url).query).get("list") or []
        if not pl_ids or not pl_ids[0].strip():
            raise ValueError(f"invalid youtube_playlist {raw_pl!r}")
        return ("youtube_playlist", pl_ids[0].strip(), pl_url)

    if _has_value(meta.get("instagram_id")):
        raw_ig = str(meta["instagram_id"]).strip()
        if "://" in raw_ig or "instagram.com" in raw_ig.lower():
            url_cand = raw_ig if "://" in raw_ig else f"https://{raw_ig}"
            if not InstagramIE.suitable(url_cand):
                raise ValueError(f"invalid instagram_id {raw_ig!r}")
            ig_id = InstagramIE._match_id(url_cand)
        else:
            ig_id = raw_ig
        if not INSTAGRAM_ID_RE.fullmatch(ig_id):
            raise ValueError(f"invalid instagram_id {raw_ig!r}")
        raw_type = str(meta.get("instagram_type") or "p").strip().lower()
        ig_type = "reel" if raw_type in {"reel", "reels"} else ("tv" if raw_type == "tv" else "p")
        return ("instagram", ig_id, f"https://www.instagram.com/{ig_type}/{ig_id}/")

    raise ValueError("no youtube_id, youtube_playlist, or instagram_id in frontmatter")


def resolve_clip_paths(clips_dir: Path, selectors: list[str] | None = None) -> tuple[list[Path], list[str]]:
    """Resolve sorted clip markdown paths in clips_dir, optionally filtered by clip stems or paths."""
    if not selectors:
        return sorted(clips_dir.glob("*.md")), []

    resolved: list[Path] = []
    seen: set[Path] = set()
    missing: list[str] = []
    for raw in selectors:
        candidate = Path(raw)
        if not candidate.is_file():
            stem = raw[:-3] if raw.endswith(".md") else raw
            candidate = clips_dir / f"{Path(stem).name}.md"
        if candidate.is_file():
            canon = candidate.resolve()
            if canon not in seen:
                seen.add(canon)
                resolved.append(candidate)
        else:
            missing.append(raw)
    return resolved, missing


def scan_existing_downloads(
    output_dir: Path,
    archive_file: Path | None = None,
    *,
    match_id_filenames: bool = True,
) -> set[tuple[str, str]]:
    """
    Return {(platform, media_id), ...} already downloaded in output_dir or recorded in archive_file.
    Ignores empty files and any IDs that still have incomplete (.part / .ytdl / .temp) artifacts.
    """
    incomplete_prefixes: set[str] = set()
    completed_file_ids: set[str] = set()

    if output_dir.is_dir():
        with os.scandir(output_dir) as scan_it:
            for entry in scan_it:
                if not entry.is_file():
                    continue
                name_lower = entry.name.lower()
                if name_lower.endswith(INCOMPLETE_SUFFIXES) or ".part-frag" in name_lower:
                    base_id = entry.name.split(".", 1)[0]
                    if base_id:
                        incomplete_prefixes.add(base_id)
                    continue
                if not match_id_filenames:
                    continue
                stem, ext = os.path.splitext(entry.name)
                if stem and ext.lower() in MEDIA_EXTENSIONS:
                    try:
                        if entry.stat().st_size > 0:
                            completed_file_ids.add(stem)
                    except OSError:
                        continue

    existing: set[tuple[str, str]] = set()
    for media_id in completed_file_ids - incomplete_prefixes:
        existing.add(("youtube", media_id))
        existing.add(("instagram", media_id))

    if archive_file and archive_file.is_file():
        try:
            for line in archive_file.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.strip().split()
                if len(parts) >= 2:
                    extractor, media_id = parts[0].lower(), parts[1]
                    if media_id in incomplete_prefixes:
                        continue
                    if extractor.startswith("youtube"):
                        existing.add(("youtube", media_id))
                    elif extractor.startswith("instagram"):
                        existing.add(("instagram", media_id))
        except OSError:
            pass

    return existing


def collect_backup_targets(
    clip_paths: list[Path],
    *,
    include_unpublished: bool = False,
    platform_filter: str = "all",
    skip_playlists: bool = False,
) -> tuple[list[BackupTarget], int, int, dict[str, str]]:
    """
    Parse clip frontmatter files and return:
      (deduplicated_targets, unpublished_skipped_count, filtered_skipped_count, parse_or_schema_errors)
    """
    targets_by_key: dict[tuple[str, str], BackupTarget] = {}
    unpublished_skipped = 0
    filtered_skipped = 0
    errors: dict[str, str] = {}

    for clip_path in clip_paths:
        try:
            post = frontmatter.load(clip_path)
            meta = post.metadata if isinstance(post.metadata, dict) else {}
        except (yaml.YAMLError, OSError, ValueError) as exc:
            errors[clip_path.name] = f"Failed to parse frontmatter in {clip_path.name}: {exc}"
            continue

        if not include_unpublished and meta.get("published") is False:
            unpublished_skipped += 1
            continue

        try:
            kind, media_id, url = extract_target_from_metadata(meta)
        except ValueError as exc:
            errors[clip_path.name] = f"{clip_path.name}: {exc}"
            continue

        if skip_playlists and kind == "youtube_playlist":
            filtered_skipped += 1
            continue

        target_platform = "instagram" if kind == "instagram" else "youtube"
        if platform_filter != "all" and target_platform != platform_filter:
            filtered_skipped += 1
            continue

        key = (kind, media_id)
        if key not in targets_by_key:
            targets_by_key[key] = BackupTarget(kind=kind, media_id=media_id, url=url)
        targets_by_key[key].clip_files.append(clip_path.name)

    return list(targets_by_key.values()), unpublished_skipped, filtered_skipped, errors


def _ensure_venv_bin_on_path() -> None:
    """Ensure the active virtual environment's bin/ directory is on PATH so yt-dlp finds venv tools (e.g. deno)."""
    candidate_dirs = [
        str(Path(sys.prefix) / ("Scripts" if os.name == "nt" else "bin")),
        str(Path(sys.executable).absolute().parent),
    ]
    path_entries = os.environ.get("PATH", "").split(os.pathsep) if os.environ.get("PATH") else []
    for candidate in reversed(candidate_dirs):
        if candidate and os.path.isdir(candidate) and candidate not in path_entries:
            path_entries.insert(0, candidate)
    if path_entries:
        os.environ["PATH"] = os.pathsep.join(path_entries)


def resolve_ffmpeg_location(explicit_location: Path | None = None) -> str | None:
    """Return an explicit or auto-detected ffmpeg executable/directory path, falling back to imageio-ffmpeg."""
    if explicit_location is not None:
        return str(explicit_location)
    if shutil.which("ffmpeg"):
        return None  # Available natively on PATH
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return str(exe)
    except Exception:
        pass
    return ""


def is_bot_wall_error(message: str) -> bool:
    """Return True if a yt-dlp error indicates an IP/account bot challenge or HTTP 429 block."""
    return is_youtube_bot_wall_error(message)


def is_rate_limit_error(message: str) -> bool:
    """Return True if a yt-dlp error indicates YouTube session expiration, 403 token rejection, or rate-limiting."""
    return is_youtube_rate_limit_error(message)


def parse_rate_limit_bytes(rate_spec: str | None) -> int | None:
    """Parse a human-readable rate string (e.g. '3M', '500K', '0', 'none') into integer bytes/sec."""
    if rate_spec is None:
        return None
    cleaned = str(rate_spec).strip()
    if not cleaned or cleaned.lower() in {"0", "none", "off", "unlimited"}:
        return None
    parsed = parse_bytes(cleaned)
    if parsed is None or parsed <= 0:
        raise ValueError(f"Invalid --limit-rate value {rate_spec!r} (expected e.g. '3M', '500K', or '0').")
    return int(parsed)


def build_ydl_options(
    output_dir: Path,
    *,
    output_template: str = DEFAULT_OUTPUT_TEMPLATE,
    archive_file: Path | None = None,
    format_spec: str | None = None,
    ffmpeg_location: str | None = None,
    cookies_file: Path | None = None,
    cookies_from_browser: str | None = None,
    sleep_requests: float = 0.0,
    ratelimit_bytes: int | None = None,
    quiet: bool = False,
    is_playlist: bool = False,
) -> dict[str, object]:
    """Construct yt-dlp options for downloading either a single clip or a playlist."""
    opts: dict[str, object] = {
        "outtmpl": str(output_dir / output_template),
        "noplaylist": not is_playlist,
        "ignoreerrors": is_playlist,
        "quiet": quiet,
        "no_warnings": quiet,
        "noprogress": quiet or not sys.stdout.isatty(),
    }
    if sleep_requests > 0:
        opts["sleep_interval_requests"] = sleep_requests
    if ratelimit_bytes is not None and ratelimit_bytes > 0:
        opts["ratelimit"] = ratelimit_bytes
    if archive_file is not None:
        opts["download_archive"] = str(archive_file)
    if ffmpeg_location:
        opts["ffmpeg_location"] = ffmpeg_location
    if format_spec:
        opts["format"] = format_spec
    elif ffmpeg_location == "":
        # Neither system ffmpeg nor imageio-ffmpeg is available; avoid multi-stream merge crash.
        opts["format"] = "best"
    if cookies_file is not None:
        opts["cookiefile"] = str(cookies_file)
    if cookies_from_browser:
        parsed = yt_dlp.parse_options(["--cookies-from-browser", cookies_from_browser]).ydl_opts
        opts["cookiesfrombrowser"] = parsed["cookiesfrombrowser"]
    return opts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Back up source videos for Lindy Collection clips (_clips/*.md) using yt-dlp."
    )
    parser.add_argument(
        "clips",
        nargs="*",
        help="Optional clip IDs (e.g. al_minns_and_leon_james) or paths to back up; defaults to all _clips/*.md",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        "--backup-dir",
        dest="output_dir",
        type=Path,
        default=None,
        help="Directory to store downloaded videos (default: LINDY_BACKUP_DIR, <repo_root>/backup, or main git worktree backup/)",
    )
    parser.add_argument(
        "--output-template",
        default=DEFAULT_OUTPUT_TEMPLATE,
        help=f"yt-dlp filename template inside --output-dir (default: {DEFAULT_OUTPUT_TEMPLATE!r})",
    )
    parser.add_argument(
        "--archive-file",
        type=Path,
        default=None,
        help=f"Path to yt-dlp download archive file (default: <output-dir>/{DEFAULT_ARCHIVE_FILENAME})",
    )
    parser.add_argument(
        "--no-archive",
        action="store_true",
        help="Disable yt-dlp download archive file",
    )
    parser.add_argument(
        "--no-skip-existing",
        action="store_true",
        help="Do not pre-skip videos that already exist in --output-dir",
    )
    parser.add_argument(
        "--platform",
        choices=("all", "youtube", "instagram"),
        default="all",
        help="Filter clips by media platform (default: all)",
    )
    parser.add_argument(
        "--skip-playlists",
        action="store_true",
        help="Skip clips defined with youtube_playlist frontmatter",
    )
    parser.add_argument(
        "--include-unpublished",
        action="store_true",
        help="Attempt to back up clips marked 'published: false' (skipped by default)",
    )
    parser.add_argument(
        "-f",
        "--format",
        dest="format_spec",
        default=None,
        help="Optional yt-dlp format selector",
    )
    parser.add_argument(
        "-r",
        "--limit-rate",
        default=DEFAULT_LIMIT_RATE,
        help=f"Maximum download bandwidth (e.g. 3M, 500K, or 0 for unlimited; default: {DEFAULT_LIMIT_RATE})",
    )
    parser.add_argument(
        "--no-limit-rate",
        action="store_true",
        help="Disable download bandwidth throttling",
    )
    parser.add_argument(
        "--no-circuit-breaker",
        action="store_true",
        help="Continue attempting remaining clips even after YouTube triggers a bot check or persistent rate limit",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Serve local backup videos over HTTP byte-range for localhost:4000 Jekyll previews without downloading",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Bind port on 127.0.0.1 when running with --serve (default: 8765)",
    )
    parser.add_argument(
        "--ffmpeg-location",
        type=Path,
        default=None,
        help="Optional path to ffmpeg binary or directory (auto-detects PATH and imageio-ffmpeg)",
    )
    parser.add_argument(
        "--cookies",
        type=Path,
        default=None,
        help="Path to Netscape-format cookies.txt file for yt-dlp",
    )
    parser.add_argument(
        "--cookies-from-browser",
        default=None,
        metavar="BROWSER",
        help="Load cookies from browser for yt-dlp (e.g. firefox, chrome, chromium)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of pending targets to download in this run",
    )
    parser.add_argument(
        "--sleep-interval",
        type=float,
        default=DEFAULT_SLEEP_INTERVAL,
        help=f"Minimum seconds to sleep between video downloads (default: {DEFAULT_SLEEP_INTERVAL})",
    )
    parser.add_argument(
        "--max-sleep-interval",
        type=float,
        default=DEFAULT_MAX_SLEEP_INTERVAL,
        help=f"Maximum seconds to sleep between video downloads (default: {DEFAULT_MAX_SLEEP_INTERVAL})",
    )
    parser.add_argument(
        "--sleep-requests",
        type=float,
        default=DEFAULT_SLEEP_REQUESTS,
        help=f"Seconds to sleep between HTTP extraction requests (default: {DEFAULT_SLEEP_REQUESTS})",
    )
    parser.add_argument(
        "--no-sleep",
        action="store_true",
        help="Disable inter-video and extraction request sleep delays",
    )
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="Audit clips and existing local backups without downloading or creating files",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress routine status output and yt-dlp progress banners",
    )
    parser.add_argument("--root-dir", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(line_buffering=True)
            except Exception:
                pass
    _ensure_venv_bin_on_path()

    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be a positive integer.")

    try:
        ratelimit_bytes = None if args.no_limit_rate else parse_rate_limit_bytes(args.limit_rate)
    except ValueError as exc:
        parser.error(str(exc))

    output_dir = resolve_backup_dir(args.root_dir, args.output_dir)
    if args.serve:
        return serve_local_backup_media(output_dir, host="127.0.0.1", port=args.port)

    sleep_min = 0.0 if args.no_sleep else max(0.0, args.sleep_interval)
    sleep_max = 0.0 if args.no_sleep else max(sleep_min, args.max_sleep_interval)
    sleep_requests = 0.0 if args.no_sleep else max(0.0, args.sleep_requests)

    clips_dir = args.root_dir / "_clips"
    if not clips_dir.is_dir():
        print(f"Error: clips directory not found at {clips_dir}", file=sys.stderr)
        return 1

    archive_file = (
        None
        if args.no_archive
        else (args.archive_file.resolve() if args.archive_file is not None else (output_dir / DEFAULT_ARCHIVE_FILENAME))
    )

    clip_paths, missing_selectors = resolve_clip_paths(clips_dir, args.clips)
    errors: dict[str, str] = {}
    for missing in missing_selectors:
        msg = f"Clip selector {missing!r} did not match any file in {clips_dir}"
        print(f"Error: {msg}", file=sys.stderr)
        errors[missing] = msg

    targets, unpublished_skipped, filtered_skipped, parse_errors = collect_backup_targets(
        clip_paths,
        include_unpublished=args.include_unpublished,
        platform_filter=args.platform,
        skip_playlists=args.skip_playlists,
    )
    for key, msg in parse_errors.items():
        print(f"Error: {msg}", file=sys.stderr)
        errors[key] = msg

    existing_downloads: set[tuple[str, str]] = set()
    if not args.no_skip_existing:
        existing_downloads = scan_existing_downloads(
            output_dir,
            archive_file,
            match_id_filenames=(args.output_template == DEFAULT_OUTPUT_TEMPLATE),
        )

    pending: list[BackupTarget] = []
    already_backed_up = 0
    for target in targets:
        if target.kind != "youtube_playlist" and (target.platform, target.media_id) in existing_downloads:
            already_backed_up += 1
            continue
        pending.append(target)

    total_pending = len(pending)
    if args.limit is not None and len(pending) > args.limit:
        pending = pending[: args.limit]

    if not args.quiet:
        mode_prefix = "[DRY RUN] " if args.dry_run else ""
        print(
            f"{mode_prefix}Clips scanned: {len(clip_paths)} | "
            f"Unique targets: {len(targets)} | "
            f"Already backed up: {already_backed_up} | "
            f"Pending: {total_pending}"
            + (f" (limited to {len(pending)})" if len(pending) != total_pending else "")
            + (f" | Unpublished skipped: {unpublished_skipped}" if unpublished_skipped else "")
            + (f" | Filtered skipped: {filtered_skipped}" if filtered_skipped else "")
        )
        print(f"{mode_prefix}Backup directory: {output_dir}")

    if args.dry_run:
        if not args.quiet:
            for idx, target in enumerate(pending, 1):
                sources = ", ".join(target.clip_files)
                print(f"  [{idx}/{len(pending)}] Would back up {target.kind} {target.media_id} ({sources}) -> {target.url}")
        if errors:
            print(f"\nFound {len(errors)} error(s) during dry-run audit.", file=sys.stderr)
            return 1
        return 0

    downloaded = 0
    interrupted = False
    circuit_broken = False
    if pending:
        output_dir.mkdir(parents=True, exist_ok=True)
        if archive_file is not None:
            archive_file.parent.mkdir(parents=True, exist_ok=True)

        ffmpeg_loc = resolve_ffmpeg_location(args.ffmpeg_location)
        if ffmpeg_loc == "" and not args.format_spec:
            print(
                "Warning: ffmpeg not found on PATH (and imageio-ffmpeg not installed); "
                "falling back to single-stream 'best' format. Install ffmpeg or 'pip install imageio-ffmpeg' "
                "for full-resolution merged streams.",
                file=sys.stderr,
            )

        single_opts = build_ydl_options(
            output_dir,
            output_template=args.output_template,
            archive_file=archive_file,
            format_spec=args.format_spec,
            ffmpeg_location=ffmpeg_loc,
            cookies_file=args.cookies,
            cookies_from_browser=args.cookies_from_browser,
            sleep_requests=sleep_requests,
            ratelimit_bytes=ratelimit_bytes,
            quiet=args.quiet,
            is_playlist=False,
        )

        stack = ExitStack()
        single_ydl = stack.enter_context(yt_dlp.YoutubeDL(single_opts))
        try:
            for idx, target in enumerate(pending, 1):
                sources = ", ".join(target.clip_files)
                if not args.quiet:
                    print(f"[{idx}/{len(pending)}] Backing up {target.kind} {target.media_id} ({sources})")
                try:
                    if idx > 1 and sleep_max > 0:
                        delay = random.uniform(sleep_min, sleep_max) if sleep_max > sleep_min else sleep_min
                        if delay > 0:
                            time.sleep(delay)

                    if target.kind == "youtube_playlist":
                        playlist_opts = build_ydl_options(
                            output_dir,
                            output_template=args.output_template,
                            archive_file=archive_file,
                            format_spec=args.format_spec,
                            ffmpeg_location=ffmpeg_loc,
                            cookies_file=args.cookies,
                            cookies_from_browser=args.cookies_from_browser,
                            sleep_requests=sleep_requests,
                            ratelimit_bytes=ratelimit_bytes,
                            quiet=args.quiet,
                            is_playlist=True,
                        )
                        if sleep_min > 0:
                            playlist_opts["sleep_interval"] = sleep_min
                            playlist_opts["max_sleep_interval"] = sleep_max
                        with yt_dlp.YoutubeDL(playlist_opts) as playlist_ydl:
                            retcode = playlist_ydl.download([target.url])
                        if retcode:
                            msg = (
                                f"Playlist {target.media_id} ({sources}) finished with partial or full errors "
                                f"(exit status {retcode})"
                            )
                            print(f"Error: {msg}", file=sys.stderr)
                            errors[f"{target.kind}:{target.media_id}"] = msg
                        else:
                            downloaded += 1
                    else:
                        attempt = 0
                        while True:
                            try:
                                single_ydl._download_retcode = 0
                                retcode = single_ydl.download([target.url])
                                if retcode:
                                    msg = (
                                        f"Failed to back up {target.media_id} ({sources}): "
                                        f"yt-dlp returned status {retcode}"
                                    )
                                    print(f"Error: {msg}", file=sys.stderr)
                                    errors[f"{target.kind}:{target.media_id}"] = msg
                                else:
                                    downloaded += 1
                                break
                            except YoutubeDLError as exc:
                                err_text = str(exc)
                                if (
                                    not is_bot_wall_error(err_text)
                                    and is_rate_limit_error(err_text)
                                    and attempt < len(RATE_LIMIT_RETRY_DELAYS)
                                ):
                                    wait_s = 0 if args.no_sleep else RATE_LIMIT_RETRY_DELAYS[attempt]
                                    attempt += 1
                                    print(
                                        f"Warning: YouTube rate-limit detected on {target.media_id}; "
                                        f"rotating session and retrying in {wait_s}s "
                                        f"(attempt {attempt}/{len(RATE_LIMIT_RETRY_DELAYS)})...",
                                        file=sys.stderr,
                                    )
                                    stack.close()
                                    if wait_s > 0:
                                        time.sleep(wait_s)
                                    stack = ExitStack()
                                    single_ydl = stack.enter_context(yt_dlp.YoutubeDL(single_opts))
                                    continue
                                raise
                except YoutubeDLError as exc:
                    err_text = str(exc)
                    msg = f"Failed to back up {target.media_id} ({sources}): {exc}"
                    print(f"Error: {msg}", file=sys.stderr)
                    errors[f"{target.kind}:{target.media_id}"] = msg
                    if not args.no_circuit_breaker and is_rate_limit_error(err_text):
                        circuit_broken = True
                        remaining = len(pending) - idx
                        print(
                            f"\nCircuit breaker tripped: YouTube flagged or rate-limited this connection "
                            f"on {target.media_id}. Stopping immediately ({remaining} remaining clip(s) skipped) "
                            "to avoid extending YouTube's IP cooldown. Completed downloads are saved; "
                            "wait for the block to clear before resuming.",
                            file=sys.stderr,
                        )
                        break
                except KeyboardInterrupt:
                    interrupted = True
                    print(
                        "\nInterrupted by user — stopping cleanly. Re-run to resume remaining clips.",
                        file=sys.stderr,
                    )
                    break
        finally:
            stack.close()

    if not args.quiet or errors or circuit_broken:
        print(
            f"\nBackup summary: {downloaded} downloaded, {already_backed_up} already backed up, "
            f"{unpublished_skipped} unpublished skipped, {len(errors)} error(s)."
        )
    if errors:
        print("Errors encountered:", file=sys.stderr)
        for key, msg in errors.items():
            print(f"  - [{key}] {msg}", file=sys.stderr)

    if interrupted:
        return 130
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
