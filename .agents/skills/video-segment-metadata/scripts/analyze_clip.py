#!/usr/bin/env python3
"""
Helper CLI for the `video-segment-metadata` agent skill on www.lindycollection.com.

Subcommands:
  prepare   Resolve a target clip and export the site's topic/people catalog (sandboxed).
  fetch     Fetch media metadata, chapters, captions, and optional video via yt-dlp.
  frames    Generate timestamp-badged contact-sheet grids via ffmpeg + Pillow (sandboxed).
  proxy     Build a compact low-bitrate MP4 proxy clip via ffmpeg for multimodal read_file (sandboxed).
  gemini    Analyze clip video + audio via the Gemini REST API when GEMINI_API_KEY is set.
  propose   Validate a structured proposal JSON and render a human verification report + YAML diff.
  apply     Apply an approved proposal JSON (creating frontmatter-only stubs + updating clip YAML).
  validate  Validate clip frontmatter timestamps, segment IDs, and cross-reference slugs.
"""

from __future__ import annotations

import argparse
import difflib
from html import unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]

TOPIC_COLLECTIONS: dict[str, str] = {
    "people": "_people",
    "events": "_events",
    "routines": "_routines",
    "aerials": "_aerials",
    "jazz": "_jazz",
    "historical_clips": "_historical_clips",
}

SEGMENT_TAG_KEYS: tuple[str, ...] = (
    "people",
    "aerials",
    "jazz",
    "routines",
    "historical_clips",
    "events",
)

GLOBAL_LIST_TAG_KEYS: tuple[str, ...] = (
    "people",
    "aerials",
    "jazz",
    "routines",
    "historical_clips",
    "events",
)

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

UPPERCASE_ACRONYMS = frozenset({"ilhc", "alhc", "ulhs", "wnh", "dcss", "nyc", "uk", "us", "rtsf", "ch"})

_MMSS_RE = re.compile(r"^\d+:\d{2}(?::\d{2})?$")


class QuotedTimeString(str):
    """Marker string subclass serialized with double quotes in YAML (e.g. "2:20")."""


class ClipYamlDumper(yaml.SafeDumper):
    """YAML SafeDumper preserving key insertion order, 2-space sequence indent, and double-quoted MM:SS."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        return super().increase_indent(flow, False)


def _quoted_str_representer(dumper: yaml.SafeDumper, data: QuotedTimeString) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", str(data), style='"')


ClipYamlDumper.add_representer(QuotedTimeString, _quoted_str_representer)


# ---------------------------------------------------------------------------
# Basic Slug, Frontmatter & Timestamp Utilities
# ---------------------------------------------------------------------------


def slugify_id(text: str, separator: str = "_") -> str:
    """Convert arbitrary text into a clean ASCII lowercase slug."""
    cleaned = unescape(str(text or "")).strip().lower()
    cleaned = cleaned.replace("'", "").replace("\u2019", "").replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9]+", separator, cleaned)
    cleaned = re.sub(rf"{re.escape(separator)}+", separator, cleaned).strip(separator)
    return cleaned


def normalize_lookup_key(text: str) -> str:
    """Normalize an ID or title for separator-insensitive catalog matching."""
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def collection_slug_separator(collection: str) -> str:
    """Return canonical filename slug separator for a collection."""
    return "-" if collection == "aerials" else "_"


def default_display_title(slug: str) -> str:
    """Derive a clean human title from a slug when not explicitly provided."""
    words = [w for w in re.split(r"[-_]+", slug.strip()) if w]
    return " ".join(w.upper() if w.lower() in UPPERCASE_ACRONYMS else w.capitalize() for w in words) or slug


def load_markdown_frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    """Read a Jekyll Markdown file and return (metadata_dict, raw_body_string)."""
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        return {}, raw
    match = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n(.*))?$", raw, flags=re.DOTALL)
    if not match:
        return {}, raw
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        meta = {}
    body = match.group(2) if match.group(2) is not None else ""
    return meta, body


def dump_markdown_frontmatter(meta: dict[str, Any], body: str = "") -> str:
    """Serialize (metadata_dict, body) back into Jekyll Markdown with clean formatting."""
    prepared = _prepare_for_yaml(meta)
    yaml_text = yaml.dump(
        prepared,
        Dumper=ClipYamlDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=1000,
    ).rstrip("\n")
    if body:
        body_clean = body.lstrip("\r\n")
        return f"---\n{yaml_text}\n---\n\n{body_clean}" if body_clean else f"---\n{yaml_text}\n---\n"
    return f"---\n{yaml_text}\n---\n"


def _prepare_for_yaml(obj: Any) -> Any:
    if isinstance(obj, QuotedTimeString):
        return obj
    if isinstance(obj, str) and _MMSS_RE.match(obj.strip()):
        return QuotedTimeString(obj.strip())
    if isinstance(obj, dict):
        return {k: _prepare_for_yaml(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_prepare_for_yaml(v) for v in obj]
    return obj


def parse_timestamp_seconds(val: Any) -> int | None:
    """Parse integer seconds, '140s', '2:20', '01:02:03', or '2m20s' into integer seconds."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        if math.isnan(val) or val < 0:
            raise ValueError(f"Invalid negative/NaN timestamp: {val!r}")
        return int(round(val))
    s = str(val).strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?s?", s, flags=re.IGNORECASE):
        return int(round(float(s.rstrip("sS"))))
    if ":" in s:
        parts = s.split(":")
        if len(parts) == 2 and all(p.strip().isdigit() for p in parts):
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3 and all(re.fullmatch(r"\d+(?:\.\d+)?", p.strip()) for p in parts):
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(float(parts[2]))
    hms = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?", s, flags=re.IGNORECASE)
    if hms and any(hms.groups()):
        hrs = int(hms.group(1) or 0)
        mins = int(hms.group(2) or 0)
        secs = int(round(float(hms.group(3) or 0)))
        return hrs * 3600 + mins * 60 + secs
    raise ValueError(f"Invalid timestamp {val!r}: expected seconds or MM:SS / HH:MM:SS.")


def format_timestamp_mmss(seconds: int) -> QuotedTimeString:
    """Format non-negative integer seconds as 'M:SS' or 'H:MM:SS'."""
    if seconds < 0:
        raise ValueError(f"Timestamp must be >= 0 (got {seconds})")
    hrs, rem = divmod(int(seconds), 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return QuotedTimeString(f"{hrs}:{mins:02d}:{secs:02d}")
    return QuotedTimeString(f"{mins}:{secs:02d}")


# ---------------------------------------------------------------------------
# Catalog & Clip Resolution
# ---------------------------------------------------------------------------


def build_site_catalog(repo_root: Path = REPO_ROOT) -> dict[str, list[dict[str, Any]]]:
    """Scan all topic/people collections and return a structured catalog dictionary."""
    catalog: dict[str, list[dict[str, Any]]] = {col: [] for col in TOPIC_COLLECTIONS}

    for col, folder in TOPIC_COLLECTIONS.items():
        col_dir = repo_root / folder
        if not col_dir.is_dir():
            continue
        paths = sorted(col_dir.rglob("*.md")) if col == "people" else sorted(col_dir.glob("*.md"))
        for p in paths:
            if p.name.startswith("#") or p.name.endswith("~"):
                continue
            meta, _ = load_markdown_frontmatter(p)
            stem = p.stem
            if col == "events":
                canonical_id = str(meta.get("crossref_id") or stem).strip()
            elif col == "people":
                canonical_id = str(meta.get("person_id") or stem).strip()
            else:
                canonical_id = stem
            title = str(meta.get("title") or default_display_title(canonical_id)).strip()
            entry: dict[str, Any] = {
                "id": canonical_id,
                "stem": stem,
                "title": title,
                "path": p.relative_to(repo_root).as_posix(),
            }
            if col == "people":
                is_hist = "historical_figures" in p.parts or bool(meta.get("historical_figure"))
                entry["historical_figure"] = is_hist
                if meta.get("categories"):
                    cats = meta["categories"]
                    entry["categories"] = cats if isinstance(cats, list) else [str(cats)]
            catalog[col].append(entry)
    return catalog


def resolve_catalog_id(
    collection: str, raw_id_or_title: str, catalog: dict[str, list[dict[str, Any]]]
) -> str | None:
    """Resolve an existing catalog ID by exact ID, stem, or normalized ID/title match."""
    cand = str(raw_id_or_title or "").strip()
    if not cand:
        return None
    entries = catalog.get(collection, [])
    for e in entries:
        if cand == e["id"] or cand == e["stem"]:
            return str(e["id"])
    norm = normalize_lookup_key(cand)
    if not norm:
        return None
    for e in entries:
        if normalize_lookup_key(e["id"]) == norm or normalize_lookup_key(e["stem"]) == norm:
            return str(e["id"])
    for e in entries:
        if normalize_lookup_key(e["title"]) == norm:
            return str(e["id"])
    return None


def extract_media_from_string(raw: str) -> dict[str, str] | None:
    """Extract YouTube ID or Instagram shortcode from a URL or 11-char YouTube ID."""
    s = unescape((raw or "").strip().strip("'\"")).replace("\\", "")
    if not s:
        return None
    ig_match = re.search(r"instagram\.com/(?:[^/?#]+/)?(reel|reels|p|tv)/([A-Za-z0-9_-]+)", s, flags=re.I)
    if ig_match:
        ig_type = "reel" if ig_match.group(1).lower() in {"reel", "reels"} else ig_match.group(1).lower()
        return {"platform": "instagram", "instagram_id": ig_match.group(2), "instagram_type": ig_type}
    yt_url = re.search(
        r"(?:youtube\.com/(?:watch\?.*?v=|embed/|shorts/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})",
        s,
    )
    if yt_url:
        return {"platform": "youtube", "youtube_id": yt_url.group(1)}
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s) and ("_" not in s or any(c.isupper() for c in s)):
        # Only treat bare 11-char token as YouTube ID if it doesn't match an existing clip file first
        return {"platform": "youtube", "youtube_id": s}
    return None


def resolve_target_clip(target: str, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """
    Locate an existing `_clips/*.md` file (by path, `/clips/<id>/` URL, `clip_id`,
    `youtube_id`, or `instagram_id`) or return an unimported media descriptor.
    """
    clips_dir = repo_root / "_clips"
    cleaned = target.strip()

    # 1. Direct file path
    cand_path = Path(cleaned)
    if not cand_path.is_absolute():
        cand_path = repo_root / cand_path
    if cand_path.is_file() and cand_path.suffix == ".md":
        meta, body = load_markdown_frontmatter(cand_path)
        return _build_clip_context(cand_path, meta, body, repo_root)

    # 2. /clips/<slug>/ route or clip_id / stem match
    route_match = re.search(r"(?:^|/)clips/([^/?#]+)", cleaned)
    slug_cand = route_match.group(1) if route_match else cleaned.strip("/")
    direct_md = clips_dir / f"{slug_cand}.md"
    if direct_md.is_file():
        meta, body = load_markdown_frontmatter(direct_md)
        return _build_clip_context(direct_md, meta, body, repo_root)

    all_clips: list[tuple[Path, dict[str, Any], str]] = []
    if clips_dir.is_dir():
        for p in sorted(clips_dir.glob("*.md")):
            meta, body = load_markdown_frontmatter(p)
            all_clips.append((p, meta, body))
            if str(meta.get("clip_id") or "").strip().lower() == slug_cand.lower():
                return _build_clip_context(p, meta, body, repo_root)

    # 3. Media URL or ID match against existing _clips/*.md
    media = extract_media_from_string(cleaned)
    if not media and re.fullmatch(r"[A-Za-z0-9_-]{11}", cleaned):
        media = {"platform": "youtube", "youtube_id": cleaned}

    if media:
        for p, meta, body in all_clips:
            if media.get("youtube_id") and str(meta.get("youtube_id") or "").strip() == media["youtube_id"]:
                return _build_clip_context(p, meta, body, repo_root)
            if media.get("instagram_id") and str(meta.get("instagram_id") or "").strip() == media["instagram_id"]:
                return _build_clip_context(p, meta, body, repo_root)
        return {
            "exists": False,
            "clip_id": None,
            "clip_path": None,
            "media": media,
            "frontmatter": {},
            "body": "",
            "existing_page_backlinks": [],
        }

    raise ValueError(
        f"Could not resolve clip target {target!r}: not found in _clips/ and not a recognized YouTube/Instagram URL."
    )


def _build_clip_context(
    clip_path: Path, meta: dict[str, Any], body: str, repo_root: Path
) -> dict[str, Any]:
    clip_id = str(meta.get("clip_id") or clip_path.stem).strip()
    if meta.get("instagram_id"):
        ig_type = str(meta.get("instagram_type") or "p").strip()
        media = {
            "platform": "instagram",
            "instagram_id": str(meta["instagram_id"]).strip(),
            "instagram_type": ig_type,
            "url": f"https://www.instagram.com/{ig_type}/{meta['instagram_id']}/",
        }
    elif meta.get("youtube_id"):
        yt_id = str(meta["youtube_id"]).strip()
        media = {
            "platform": "youtube",
            "youtube_id": yt_id,
            "url": f"https://www.youtube.com/watch?v={yt_id}",
        }
    else:
        media = {"platform": "unknown"}

    backlinks: list[dict[str, str]] = []
    for col, folder in TOPIC_COLLECTIONS.items():
        col_dir = repo_root / folder
        if not col_dir.is_dir():
            continue
        paths = sorted(col_dir.rglob("*.md")) if col == "people" else sorted(col_dir.glob("*.md"))
        for p in paths:
            if p.name.startswith("#") or p.name.endswith("~"):
                continue
            p_meta, _ = load_markdown_frontmatter(p)
            clips_list = p_meta.get("clips") or []
            if isinstance(clips_list, str):
                clips_list = [clips_list]
            base_ids = [str(c).split("#", 1)[0].strip() for c in clips_list]
            if clip_id in base_ids:
                backlinks.append(
                    {
                        "collection": col,
                        "id": str(p_meta.get("crossref_id") or p_meta.get("person_id") or p.stem),
                        "title": str(p_meta.get("title") or p.stem),
                        "path": p.relative_to(repo_root).as_posix(),
                    }
                )

    return {
        "exists": True,
        "clip_id": clip_id,
        "clip_path": clip_path.relative_to(repo_root).as_posix(),
        "media": media,
        "frontmatter": meta,
        "body": body,
        "existing_page_backlinks": backlinks,
    }


# ---------------------------------------------------------------------------
# Subtitle / Transcript Parsing
# ---------------------------------------------------------------------------


def parse_vtt_transcript(vtt_text: str) -> list[dict[str, Any]]:
    """Parse WebVTT captions into deduplicated [{'start': int, 'time': 'M:SS', 'text': str}] lines."""
    lines = vtt_text.splitlines()
    cue_re = re.compile(
        r"((?:\d{2}:)?\d{2}:\d{2}\.\d{3})\s*-->\s*((?:\d{2}:)?\d{2}:\d{2}\.\d{3})"
    )
    entries: list[dict[str, Any]] = []
    idx = 0
    last_text = ""
    while idx < len(lines):
        m = cue_re.search(lines[idx])
        if not m:
            idx += 1
            continue
        start_raw = m.group(1).split(".")[0]
        start_sec = parse_timestamp_seconds(start_raw) or 0
        idx += 1
        buf: list[str] = []
        while idx < len(lines) and lines[idx].strip():
            cleaned = re.sub(r"<[^>]+>", "", lines[idx]).strip()
            cleaned = unescape(cleaned)
            if cleaned and cleaned != last_text:
                buf.append(cleaned)
                last_text = cleaned
            idx += 1
        text = " ".join(buf).strip()
        if text:
            if entries and text.startswith(entries[-1]["text"]):
                entries[-1]["text"] = text
            elif not entries or text != entries[-1]["text"]:
                entries.append(
                    {
                        "start": start_sec,
                        "time": str(format_timestamp_mmss(start_sec)),
                        "text": text,
                    }
                )
        idx += 1
    return entries


# ---------------------------------------------------------------------------
# Subcommand 1: prepare
# ---------------------------------------------------------------------------


def cmd_prepare(args: argparse.Namespace) -> int:
    repo_root = args.repo_root.resolve()
    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    clip_ctx = resolve_target_clip(args.target, repo_root=repo_root)
    catalog = build_site_catalog(repo_root=repo_root)

    (work_dir / "clip_context.json").write_text(json.dumps(clip_ctx, indent=2), encoding="utf-8")
    (work_dir / "catalog.json").write_text(json.dumps(catalog, indent=2), encoding="utf-8")

    counts = ", ".join(f"{col}={len(items)}" for col, items in catalog.items())
    print(f"Prepared work directory: {work_dir}")
    if clip_ctx["exists"]:
        fm = clip_ctx["frontmatter"]
        segs = fm.get("segments") or []
        print(f"  Clip file   : {clip_ctx['clip_path']} (clip_id={clip_ctx['clip_id']})")
        print(f"  Title       : {fm.get('title')}")
        print(f"  Media       : {clip_ctx['media']}")
        print(f"  Existing    : event={fm.get('event')!r}, clip_type={fm.get('clip_type')!r}, segments={len(segs)}")
        if clip_ctx["existing_page_backlinks"]:
            bl_summary = ", ".join(f"{b['collection']}:{b['id']}" for b in clip_ctx["existing_page_backlinks"])
            print(f"  Legacy refs : {bl_summary}")
    else:
        print(f"  New media   : {clip_ctx['media']} (not yet in _clips/)")
    print(f"  Catalog     : {counts}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 2: fetch (yt-dlp metadata, captions, and optional low-res video)
# ---------------------------------------------------------------------------


def _find_yt_dlp_cmd() -> list[str]:
    """Locate yt-dlp via current Python interpreter, PATH binary, or workspace venvs (including git worktrees)."""
    try:
        import yt_dlp  # noqa: F401

        return [sys.executable, "-m", "yt_dlp"]
    except ImportError:
        pass
    which_bin = shutil.which("yt-dlp")
    if which_bin:
        return [which_bin]
    search_roots = [REPO_ROOT, REPO_ROOT.parent, Path.home() / "lindycollection"]
    git_marker = REPO_ROOT / ".git"
    if git_marker.is_file():
        raw_gitdir = git_marker.read_text(encoding="utf-8", errors="ignore").strip()
        if raw_gitdir.startswith("gitdir:"):
            git_path = Path(raw_gitdir.split(":", 1)[1].strip())
            for anc in git_path.parents:
                if anc.name == ".git":
                    search_roots.insert(1, anc.parent)
                    search_roots.insert(2, anc.parent.parent)
                    break
    for root in search_roots:
        for venv_name in (".venv", "venv", "lcvenv", "lc_venv"):
            cand = root / venv_name / "bin" / "yt-dlp"
            if cand.is_file():
                return [str(cand)]
    local_bin = Path.home() / ".local" / "bin" / "yt-dlp"
    if local_bin.is_file():
        return [str(local_bin)]
    raise RuntimeError(
        "yt-dlp is not installed in the active environment. Activate lcvenv or install yt-dlp (`pip install yt-dlp`)."
    )


def cmd_fetch(args: argparse.Namespace) -> int:
    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    ctx_path = work_dir / "clip_context.json"
    if args.target:
        clip_ctx = resolve_target_clip(args.target, repo_root=args.repo_root.resolve())
        ctx_path.write_text(json.dumps(clip_ctx, indent=2), encoding="utf-8")
    elif ctx_path.is_file():
        clip_ctx = json.loads(ctx_path.read_text(encoding="utf-8"))
    else:
        raise ValueError("Provide a clip target or run `prepare` first.")

    media = clip_ctx.get("media") or {}
    url = media.get("url")
    if not url:
        if media.get("platform") == "youtube" and media.get("youtube_id"):
            url = f"https://www.youtube.com/watch?v={media['youtube_id']}"
        elif media.get("platform") == "instagram" and media.get("instagram_id"):
            url = f"https://www.instagram.com/{media.get('instagram_type', 'p')}/{media['instagram_id']}/"
        else:
            raise ValueError(f"Unsupported or missing media URL in clip context: {media}")

    yt_cmd = _find_yt_dlp_cmd()
    info_cmd = [*yt_cmd, "--dump-single-json", "--no-playlist", "--no-warnings", url]
    proc = subprocess.run(info_cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp metadata fetch failed ({proc.returncode}): {proc.stderr.strip()}")
    raw_info = json.loads(proc.stdout)

    subs_dir = work_dir / "subs"
    subs_dir.mkdir(parents=True, exist_ok=True)
    for old_vtt in subs_dir.glob("*.vtt"):
        old_vtt.unlink()

    sub_cmd = [
        *yt_cmd,
        "--skip-download",
        "--no-playlist",
        "--no-warnings",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs",
        "en.*,en",
        "--sub-format",
        "vtt",
        "-o",
        str(subs_dir / "sub.%(ext)s"),
        url,
    ]
    subprocess.run(sub_cmd, capture_output=True, text=True, check=False)

    transcript: list[dict[str, Any]] = []
    vtt_files = sorted(subs_dir.glob("*.vtt"))
    if vtt_files:
        transcript = parse_vtt_transcript(vtt_files[0].read_text(encoding="utf-8", errors="replace"))
        transcript_txt = "\n".join(f"[{t['time']}] {t['text']}" for t in transcript)
        (work_dir / "transcript.txt").write_text(transcript_txt + "\n", encoding="utf-8")

    video_file: str | None = None
    if args.download_video:
        out_mp4 = work_dir / "source.mp4"
        dl_cmd = [
            *yt_cmd,
            "--no-playlist",
            "--no-warnings",
            "-f",
            "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/best[height<=480][ext=mp4]/best[height<=480]/best",
            "--merge-output-format",
            "mp4",
            "-o",
            str(out_mp4),
            url,
        ]
        dl_proc = subprocess.run(dl_cmd, capture_output=True, text=True, check=False)
        if dl_proc.returncode != 0 or not out_mp4.is_file():
            raise RuntimeError(f"yt-dlp video download failed: {dl_proc.stderr.strip()}")
        video_file = str(out_mp4)

    summary = {
        "url": url,
        "platform": media.get("platform"),
        "youtube_id": media.get("youtube_id"),
        "instagram_id": media.get("instagram_id"),
        "title": raw_info.get("title"),
        "description": raw_info.get("description") or "",
        "uploader": raw_info.get("uploader"),
        "channel": raw_info.get("channel"),
        "duration": int(round(raw_info["duration"])) if raw_info.get("duration") else None,
        "duration_mmss": str(format_timestamp_mmss(int(round(raw_info["duration"]))))
        if raw_info.get("duration")
        else None,
        "upload_date": raw_info.get("upload_date"),
        "chapters": raw_info.get("chapters") or [],
        "tags": raw_info.get("tags") or [],
        "transcript_cue_count": len(transcript),
        "transcript": transcript,
        "downloaded_video": video_file,
    }
    (work_dir / "media_metadata.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"Fetched media metadata -> {work_dir / 'media_metadata.json'}")
    print(f"  Title      : {summary['title']}")
    print(f"  Duration   : {summary['duration_mmss']} ({summary['duration']}s)")
    print(f"  Chapters   : {len(summary['chapters'])}")
    print(f"  Transcript : {len(transcript)} cue(s)")
    if video_file:
        print(f"  Video file : {video_file}")
    if summary["description"]:
        preview = "\n    ".join(summary["description"].splitlines()[:12])
        print(f"  Description preview:\n    {preview}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 3: frames (Timestamp-badged contact sheets via ffmpeg + Pillow)
# ---------------------------------------------------------------------------


def generate_contact_sheets(
    video_path: Path,
    out_dir: Path,
    *,
    start_sec: int = 0,
    end_sec: int | None = None,
    fps: float = 0.5,
    cols: int = 4,
    rows: int = 4,
    tile_width: int = 320,
) -> list[Path]:
    """Extract frames with ffmpeg and compose timestamp-badged JPEG contact sheets."""
    from PIL import Image, ImageDraw, ImageFont

    if fps <= 0:
        raise ValueError("fps must be > 0")
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "_raw_frames"
    if raw_dir.exists():
        shutil.rmtree(raw_dir)
    raw_dir.mkdir(parents=True)

    ffmpeg_cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if start_sec > 0:
        ffmpeg_cmd.extend(["-ss", str(start_sec)])
    if end_sec is not None:
        if end_sec <= start_sec:
            raise ValueError(f"end_sec ({end_sec}) must be > start_sec ({start_sec})")
        ffmpeg_cmd.extend(["-t", str(end_sec - start_sec)])
    ffmpeg_cmd.extend(
        [
            "-i",
            str(video_path),
            "-vf",
            f"fps={fps},scale={tile_width}:-2",
            "-q:v",
            "4",
            str(raw_dir / "frame_%05d.jpg"),
        ]
    )
    proc = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg frame extraction failed: {proc.stderr.strip()}")

    frame_files = sorted(raw_dir.glob("frame_*.jpg"))
    if not frame_files:
        shutil.rmtree(raw_dir, ignore_errors=True)
        return []

    font = None
    for font_cand in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(font_cand).is_file():
            try:
                font = ImageFont.truetype(font_cand, size=14)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()
    per_sheet = cols * rows
    sheets: list[Path] = []

    with Image.open(frame_files[0]) as sample_im:
        tile_w, tile_h = sample_im.size

    for sheet_idx in range(0, len(frame_files), per_sheet):
        batch = frame_files[sheet_idx : sheet_idx + per_sheet]
        actual_rows = math.ceil(len(batch) / cols)
        canvas = Image.new("RGB", (cols * tile_w, actual_rows * tile_h), color=(15, 23, 42))
        draw = ImageDraw.Draw(canvas)

        first_t = int(round(start_sec + sheet_idx / fps))
        last_t = int(round(start_sec + (sheet_idx + len(batch) - 1) / fps))

        for i, fpath in enumerate(batch):
            r, c = divmod(i, cols)
            x0, y0 = c * tile_w, r * tile_h
            t_sec = start_sec + (sheet_idx + i) / fps
            t_int = int(round(t_sec))
            mmss = str(format_timestamp_mmss(t_int))
            label = f"{mmss} ({t_sec:.1f}s)" if fps > 1.0 else f"{mmss} ({t_int}s)"

            with Image.open(fpath) as tile_im:
                canvas.paste(tile_im.convert("RGB"), (x0, y0))

            try:
                bbox = draw.textbbox((0, 0), label, font=font)
                tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            except Exception:
                tw, th = max(48, len(label) * 7), 12
            draw.rectangle([x0 + 4, y0 + 4, x0 + tw + 14, y0 + th + 10], fill=(0, 0, 0))
            draw.text((x0 + 9, y0 + 7), label, fill=(255, 255, 0), font=font)
            draw.rectangle([x0, y0, x0 + tile_w - 1, y0 + tile_h - 1], outline=(71, 85, 105))

        s_lbl = str(format_timestamp_mmss(first_t)).replace(":", "m") + "s"
        e_lbl = str(format_timestamp_mmss(last_t)).replace(":", "m") + "s"
        sheet_path = out_dir / f"sheet_{len(sheets) + 1:03d}_{s_lbl}_to_{e_lbl}.jpg"
        canvas.save(sheet_path, format="JPEG", quality=82, optimize=True)
        sheets.append(sheet_path)

    shutil.rmtree(raw_dir, ignore_errors=True)
    return sheets


def cmd_frames(args: argparse.Namespace) -> int:
    work_dir = args.work_dir.resolve()
    video_path = Path(args.video).resolve() if args.video else (work_dir / "source.mp4")
    if not video_path.is_file():
        raise FileNotFoundError(
            f"Video file not found at {video_path}. Run `fetch --download-video` first."
        )
    start_sec = parse_timestamp_seconds(args.start) or 0
    end_sec = parse_timestamp_seconds(args.end) if args.end else None
    tag = f"zoom_{start_sec}_{end_sec or 'end'}_{args.fps}fps".replace(".", "p")
    out_dir = work_dir / "sheets" / tag
    sheets = generate_contact_sheets(
        video_path,
        out_dir,
        start_sec=start_sec,
        end_sec=end_sec,
        fps=args.fps,
        cols=args.cols,
        rows=args.rows,
    )
    print(f"Generated {len(sheets)} timestamped contact sheet(s) in {out_dir}:")
    for s in sheets:
        print(f"  {s}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 4: proxy (Compact low-bitrate MP4 for Antigravity read_file)
# ---------------------------------------------------------------------------


def cmd_proxy(args: argparse.Namespace) -> int:
    work_dir = args.work_dir.resolve()
    video_path = Path(args.video).resolve() if args.video else (work_dir / "source.mp4")
    if not video_path.is_file():
        raise FileNotFoundError(
            f"Video file not found at {video_path}. Run `fetch --download-video` first."
        )
    start_sec = parse_timestamp_seconds(args.start) or 0
    end_sec = parse_timestamp_seconds(args.end) if args.end else None
    suffix = f"_{start_sec}_{end_sec or 'end'}" if (start_sec or end_sec) else ""
    out_mp4 = work_dir / f"proxy{suffix}.mp4"

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if start_sec > 0:
        cmd.extend(["-ss", str(start_sec)])
    if end_sec is not None:
        if end_sec <= start_sec:
            raise ValueError(f"end ({end_sec}) must be > start ({start_sec})")
        cmd.extend(["-t", str(end_sec - start_sec)])
    cmd.extend(
        [
            "-i",
            str(video_path),
            "-vf",
            "fps=10,scale=480:-2",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "31",
            "-c:a",
            "aac",
            "-ac",
            "1",
            "-b:a",
            "48k",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg proxy creation failed: {proc.stderr.strip()}")
    size_mb = out_mp4.stat().st_size / (1024 * 1024)
    print(f"Created proxy video: {out_mp4} ({size_mb:.2f} MB)")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 5: gemini (Direct YouTube URL or Uploaded File Multimodal Pass)
# ---------------------------------------------------------------------------


def _upload_file_to_gemini(file_path: Path, api_key: str) -> str:
    """Upload a local MP4 via the Gemini resumable Files API and wait until ACTIVE."""
    num_bytes = file_path.stat().st_size
    init_url = f"https://generativelanguage.googleapis.com/upload/v1beta/files?key={urllib.parse.quote(api_key)}"
    init_req = urllib.request.Request(
        init_url,
        data=json.dumps({"file": {"display_name": file_path.name}}).encode("utf-8"),
        headers={
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(num_bytes),
            "X-Goog-Upload-Header-Content-Type": "video/mp4",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(init_req, timeout=60) as resp:
        upload_url = resp.headers.get("X-Goog-Upload-URL")
    if not upload_url:
        raise RuntimeError("Gemini Files API did not return an X-Goog-Upload-URL header.")

    video_bytes = file_path.read_bytes()
    up_req = urllib.request.Request(
        upload_url,
        data=video_bytes,
        headers={
            "Content-Length": str(num_bytes),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        },
        method="POST",
    )
    with urllib.request.urlopen(up_req, timeout=300) as resp:
        file_info = json.loads(resp.read().decode("utf-8")).get("file", {})

    file_name = file_info.get("name")
    file_uri = file_info.get("uri")
    state = file_info.get("state")
    poll_url = f"https://generativelanguage.googleapis.com/v1beta/{file_name}?key={urllib.parse.quote(api_key)}"
    for _ in range(60):
        if state == "ACTIVE":
            return str(file_uri)
        if state == "FAILED":
            raise RuntimeError(f"Gemini file processing failed for {file_name}.")
        time.sleep(2)
        with urllib.request.urlopen(poll_url, timeout=30) as resp:
            polled = json.loads(resp.read().decode("utf-8"))
            state = polled.get("state")
            file_uri = polled.get("uri") or file_uri
    raise TimeoutError(f"Timed out waiting for Gemini file {file_name} to become ACTIVE.")


def _build_gemini_prompt(
    clip_ctx: dict[str, Any],
    catalog: dict[str, list[dict[str, Any]]],
    media_meta: dict[str, Any],
) -> str:
    compact_catalog = {
        col: [{"id": item["id"], "title": item["title"]} for item in items]
        for col, items in catalog.items()
    }
    transcript_lines = [
        f"[{t['time']}] {t['text']}" for t in (media_meta.get("transcript") or [])[:250]
    ]
    return (
        "You are analyzing a Lindy Hop / swing dance video clip for www.lindycollection.com.\n"
        "Carefully watch the video and listen to the audio (MC announcements, musical phrases, applause).\n\n"
        "CRITICAL RULES:\n"
        "1. Distinguish HIGH-CONFIDENCE matches (explicitly supported by title, description, on-screen text, "
        "MC audio, or unmistakable execution of a cataloged routine/aerial/solo jazz step) from "
        "AMBIGUOUS / LOWER-CONFIDENCE candidates (e.g., unnamed competition spotlights, or finalists listed "
        "in the description without clear spotlight order).\n"
        "2. Never guess dancer identities by face alone without corroborating evidence; instead record "
        "unnamed/uncertain spotlights in `ambiguous_candidates` with a helpful `visual_cue` (e.g. attire, "
        "lead/follow positioning, bib number) and `candidate_options` so a human can confirm.\n"
        "3. In competitions or jam circles: DO NOT tag individual competitors during group warm-ups or "
        "all-skates; tag each couple/dancer specifically on their individual spotlight segment(s).\n"
        "4. Top-level `global` people/topics apply ONLY when present across the ENTIRE video.\n"
        "5. When a specific move/aerial segment occurs strictly inside a couple's spotlight segment, "
        "do NOT repeat `people` on the inner move segment.\n"
        "6. Format all segment `start_time` and `end_time` values as 'M:SS' or 'H:MM:SS'.\n\n"
        f"CURRENT CLIP CONTEXT:\n{json.dumps(clip_ctx.get('frontmatter') or {}, indent=2)}\n\n"
        f"MEDIA METADATA:\nTitle: {media_meta.get('title')}\n"
        f"Duration: {media_meta.get('duration_mmss')} ({media_meta.get('duration')}s)\n"
        f"Description:\n{media_meta.get('description')}\n\n"
        f"Chapters:\n{json.dumps(media_meta.get('chapters') or [], indent=2)}\n\n"
        f"Transcript cues:\n" + ("\n".join(transcript_lines) or "(none)") + "\n\n"
        f"EXISTING SITE CATALOG (prefer exact `id` when matching existing topics/people):\n"
        f"{json.dumps(compact_catalog, indent=2)}\n\n"
        "Return ONLY valid JSON with this exact top-level structure:\n"
        "{\n"
        '  "video_structure_summary": "Brief structural overview (e.g. warm-up 0:00-1:12, 2 rounds of 6 spotlights, all-skate 5:10-end)",\n'
        '  "global": {\n'
        '    "clip_type": "competition|performance|routine|social|tutorial|interview|recap|historical|null",\n'
        '    "event": "event_id_or_null",\n'
        '    "people": ["whole_clip_person_id"],\n'
        '    "routines": [], "jazz": [], "aerials": [], "historical_clips": [],\n'
        '    "evidence": "Evidence supporting global tags"\n'
        "  },\n"
        '  "segments": [\n'
        "    {\n"
        '      "id": "descriptive_snake_case_id",\n'
        '      "start_time": "2:20",\n'
        '      "end_time": "2:40",\n'
        '      "people": ["person_id"],\n'
        '      "aerials": [], "jazz": [], "routines": [], "historical_clips": [], "events": [],\n'
        '      "confidence": "high",\n'
        '      "evidence": "Why this tag and time window are high confidence"\n'
        "    }\n"
        "  ],\n"
        '  "new_stubs": [\n'
        '    {"collection": "people|events|aerials|jazz|routines|historical_clips", "id": "slug", "title": "Display Name", "historical_figure": false, "categories": []}\n'
        "  ],\n"
        '  "ambiguous_candidates": [\n'
        "    {\n"
        '      "start_time": "2:40",\n'
        '      "end_time": "3:01",\n'
        '      "kind": "spotlight_people|move|global",\n'
        '      "visual_cue": "Lead in black vest & white shirt, follow in green dress",\n'
        '      "question": "Which finalist couple is dancing in Spotlight #2 (2:40-3:01)?",\n'
        '      "candidate_options": ["Couple A", "Couple B"],\n'
        '      "evidence": "Listed among finalists in description, order not announced"\n'
        "    }\n"
        "  ]\n"
        "}\n"
    )


def _find_gemini_cli() -> str | None:
    """Locate the `gemini-api` CLI binary if installed."""
    which_bin = shutil.which("gemini-api")
    if which_bin:
        return which_bin
    for cand in (
        Path.home() / ".local" / "bin" / "gemini-api",
        Path.home() / ".gemini-api" / "bin" / "gemini-api",
    ):
        if cand.is_file():
            return str(cand)
    return None


def _extract_interaction_text(interaction: dict[str, Any]) -> str:
    """Extract concatenated text from trailing `model_output` steps of an Interaction response."""
    if isinstance(interaction.get("output_text"), str) and interaction["output_text"].strip():
        return interaction["output_text"].strip()
    chunks: list[str] = []
    for step in interaction.get("steps") or []:
        if step.get("type") == "model_output":
            for content in step.get("content") or []:
                if content.get("type") == "text" and content.get("text"):
                    chunks.append(str(content["text"]))
    return "".join(chunks).strip()


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _run_gemini_via_rest(
    video_part: dict[str, Any], prompt_text: str, model: str, api_key: str
) -> dict[str, Any]:
    """Call Gemini 4 Interactions API (`POST /v1beta/interactions`) with agentic video processing."""
    base_url = "https://generativelanguage.googleapis.com/v1beta/interactions"
    headers = {
        "x-goog-api-key": api_key,
        "Api-Revision": "2026-05-20",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "input": [video_part, {"type": "text", "text": prompt_text}],
        "response_format": {"type": "text", "mime_type": "application/json"},
        "background": True,
    }
    req = urllib.request.Request(
        base_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            interaction = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gemini Interactions API HTTP {exc.code}: {detail}") from exc

    interaction_id = interaction.get("id")
    for _ in range(180):
        status = interaction.get("status")
        if status == "completed" or (status is None and interaction.get("steps")):
            break
        if status in {"failed", "cancelled", "incomplete", "budget_exceeded"}:
            raise RuntimeError(f"Gemini interaction {interaction_id} ended with status={status!r}: {interaction.get('error')}")
        if not interaction_id:
            break
        time.sleep(5)
        poll_req = urllib.request.Request(
            f"{base_url}/{urllib.parse.quote(str(interaction_id))}",
            headers={"x-goog-api-key": api_key, "Api-Revision": "2026-05-20"},
            method="GET",
        )
        with urllib.request.urlopen(poll_req, timeout=120) as resp:
            interaction = json.loads(resp.read().decode("utf-8"))
    else:
        raise TimeoutError(f"Timed out waiting for Gemini interaction {interaction_id} to complete.")

    text_out = _extract_interaction_text(interaction)
    if not text_out:
        raise RuntimeError(f"Gemini Interactions API returned empty model_output: {json.dumps(interaction)[:500]}")
    return json.loads(_strip_json_fences(text_out))


def _run_gemini_via_cli(
    cli_bin: str,
    video_input: str,
    is_local_file: bool,
    prompt_text: str,
    model: str,
    work_dir: Path,
) -> dict[str, Any]:
    """Invoke the `gemini-api` CLI (supporting OS keychain / ~/.config/gemini-api/config.yaml auth)."""
    if is_local_file:
        up_proc = subprocess.run(
            [cli_bin, "files", "upload", video_input, "--wait", "--no-interactive"],
            capture_output=True,
            text=True,
            check=False,
        )
        if up_proc.returncode != 0:
            raise RuntimeError(f"gemini-api files upload failed ({up_proc.returncode}): {up_proc.stderr.strip()}")
        video_uri = up_proc.stdout.strip().splitlines()[-1].strip()
        video_part: dict[str, Any] = {"type": "video", "uri": video_uri, "mime_type": "video/mp4", "processing": "agentic"}
    else:
        video_part = {"type": "video", "uri": video_input, "processing": "agentic"}

    body_path = work_dir / "_gemini_cli_body.json"
    body_path.write_text(
        json.dumps(
            {
                "input": [video_part, {"type": "text", "text": prompt_text}],
                "response_format": {"type": "text", "mime_type": "application/json"},
            }
        ),
        encoding="utf-8",
    )
    run_proc = subprocess.run(
        [
            cli_bin,
            "agent",
            "run",
            "-m",
            model,
            "--background",
            "--stream=false",
            "--no-interactive",
            "--jq",
            ".id",
            "--body",
            f"@{body_path}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if run_proc.returncode != 0:
        raise RuntimeError(f"gemini-api agent run failed ({run_proc.returncode}): {run_proc.stderr.strip()}")
    run_id = run_proc.stdout.strip().splitlines()[-1].strip()
    for _ in range(180):
        st_proc = subprocess.run(
            [cli_bin, "agent", "status", run_id, "--stream=false", "-o", "json", "--no-interactive"],
            capture_output=True,
            text=True,
            check=False,
        )
        if st_proc.returncode != 0:
            raise RuntimeError(f"gemini-api agent status failed ({st_proc.returncode}): {st_proc.stderr.strip()}")
        interaction = json.loads(st_proc.stdout)
        status = interaction.get("status")
        if status == "completed":
            text_out = _extract_interaction_text(interaction)
            if not text_out:
                raise RuntimeError(f"gemini-api returned empty model_output for {run_id}")
            return json.loads(_strip_json_fences(text_out))
        if status in {"failed", "cancelled", "incomplete", "budget_exceeded"}:
            raise RuntimeError(f"gemini-api interaction {run_id} ended with status={status!r}")
        time.sleep(5)
    raise TimeoutError(f"Timed out waiting for gemini-api interaction {run_id}.")


def cmd_gemini(args: argparse.Namespace) -> int:
    api_key = args.api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    cli_bin = _find_gemini_cli()
    if not api_key and not cli_bin:
        raise RuntimeError(
            "Neither GEMINI_API_KEY nor the `gemini-api` CLI was found. "
            "Export GEMINI_API_KEY (or install `gemini-api` CLI and run `gemini-api configure --api-key ...`), "
            "or use `frames` / `proxy` with multimodal `read_file`."
        )
    work_dir = args.work_dir.resolve()
    clip_ctx = json.loads((work_dir / "clip_context.json").read_text(encoding="utf-8"))
    catalog = json.loads((work_dir / "catalog.json").read_text(encoding="utf-8"))
    media_path = work_dir / "media_metadata.json"
    media_meta = json.loads(media_path.read_text(encoding="utf-8")) if media_path.is_file() else {}

    prompt_text = _build_gemini_prompt(clip_ctx, catalog, media_meta)
    media = clip_ctx.get("media") or {}
    is_yt_direct = bool(media.get("platform") == "youtube" and media.get("youtube_id") and not args.use_local_video)

    if cli_bin and not api_key:
        if is_yt_direct:
            video_target = f"https://www.youtube.com/watch?v={media['youtube_id']}"
            parsed = _run_gemini_via_cli(cli_bin, video_target, False, prompt_text, args.model, work_dir)
        else:
            local_video = work_dir / "source.mp4"
            if not local_video.is_file():
                raise FileNotFoundError(
                    f"Local video required at {local_video}. Run `fetch --download-video` first."
                )
            parsed = _run_gemini_via_cli(cli_bin, str(local_video), True, prompt_text, args.model, work_dir)
    else:
        assert api_key is not None
        if is_yt_direct:
            video_part: dict[str, Any] = {
                "type": "video",
                "uri": f"https://www.youtube.com/watch?v={media['youtube_id']}",
                "processing": "agentic",
            }
        else:
            local_video = work_dir / "source.mp4"
            if not local_video.is_file():
                raise FileNotFoundError(
                    f"Local video required for non-YouTube clip at {local_video}. Run `fetch --download-video` first."
                )
            uploaded_uri = _upload_file_to_gemini(local_video, api_key=api_key)
            video_part = {
                "type": "video",
                "uri": uploaded_uri,
                "mime_type": "video/mp4",
                "processing": "agentic",
            }
        parsed = _run_gemini_via_rest(video_part, prompt_text, args.model, api_key)

    out_file = work_dir / "gemini_analysis.json"
    out_file.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    print(f"Saved Gemini video analysis -> {out_file}")
    print(f"  Structure            : {parsed.get('video_structure_summary')}")
    print(f"  High-conf segments   : {len(parsed.get('segments') or [])}")
    print(f"  Proposed new stubs   : {len(parsed.get('new_stubs') or [])}")
    print(f"  Ambiguous candidates : {len(parsed.get('ambiguous_candidates') or [])}")
    return 0


# ---------------------------------------------------------------------------
# Proposal Normalization, Validation, Diffing & Stub Generation
# ---------------------------------------------------------------------------


def _normalize_stub_spec(
    stub: dict[str, Any], catalog: dict[str, list[dict[str, Any]]], repo_root: Path
) -> dict[str, Any] | None:
    col = str(stub.get("collection") or "").strip()
    if col not in TOPIC_COLLECTIONS:
        raise ValueError(f"Invalid stub collection {col!r}; expected one of {sorted(TOPIC_COLLECTIONS)}.")
    raw_id = str(stub.get("id") or stub.get("title") or "").strip()
    if not raw_id:
        raise ValueError(f"Stub in collection {col!r} is missing both 'id' and 'title': {stub}")

    # Skip stub creation if catalog already has a matching page
    existing_id = resolve_catalog_id(col, raw_id, catalog) or (
        resolve_catalog_id(col, str(stub.get("title") or ""), catalog) if stub.get("title") else None
    )
    if existing_id:
        return None

    sep = collection_slug_separator(col)
    clean_id = slugify_id(raw_id, separator=sep)
    if not clean_id:
        raise ValueError(f"Could not derive valid slug from {raw_id!r}.")
    title = str(stub.get("title") or default_display_title(clean_id)).strip()

    if col == "people":
        is_hist = bool(stub.get("historical_figure"))
        rel_dir = Path("_people") / "historical_figures" if is_hist else Path("_people")
        rel_path = (rel_dir / f"{clean_id}.md").as_posix()
        fm: dict[str, Any] = {"layout": "post", "title": title}
        cats = stub.get("categories") or []
        if isinstance(cats, str):
            cats = [cats]
        cats = [str(c).strip() for c in cats if str(c).strip() and str(c).strip().lower() != "dancer"]
        if cats:
            fm["categories"] = cats
    elif col == "events":
        rel_path = f"_events/{clean_id}.md"
        fm = {
            "layout": "post",
            "title": title,
            "clips": [],
            "crossref": "event",
            "crossref_id": clean_id,
        }
    else:
        rel_path = f"{TOPIC_COLLECTIONS[col]}/{clean_id}.md"
        fm = {"layout": "post", "title": title, "clips": []}

    if (repo_root / rel_path).exists():
        return None

    return {
        "collection": col,
        "id": clean_id,
        "title": title,
        "path": rel_path,
        "frontmatter": fm,
        "markdown": dump_markdown_frontmatter(fm, body=""),
    }


def _strip_enclosed_inner_people(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Omit `people` on strictly shorter inner move segments when an enclosing outer
    segment `[st_outer, et_outer]` already tags all of those people.
    """
    parsed_bounds: list[tuple[int, int, set[str]]] = []
    for seg in segments:
        st = parse_timestamp_seconds(seg.get("start_time"))
        et = parse_timestamp_seconds(seg.get("end_time"))
        p_set = set(seg.get("people") or [])
        parsed_bounds.append((st if st is not None else -1, et if et is not None else -1, p_set))

    cleaned: list[dict[str, Any]] = []
    for i, seg in enumerate(segments):
        st_i, et_i, p_i = parsed_bounds[i]
        has_non_people_topic = any(seg.get(k) for k in SEGMENT_TAG_KEYS if k != "people")
        if p_i and has_non_people_topic and st_i >= 0 and et_i > st_i:
            enclosed_by_same_people = False
            for j, (st_j, et_j, p_j) in enumerate(parsed_bounds):
                if i == j or st_j < 0 or et_j <= st_j or not p_j:
                    continue
                if st_j <= st_i and et_i <= et_j and (st_j < st_i or et_i < et_j):
                    if p_i.issubset(p_j):
                        enclosed_by_same_people = True
                        break
            if enclosed_by_same_people:
                seg = {k: v for k, v in seg.items() if k != "people"}
        cleaned.append(seg)
    return cleaned


def build_normalized_proposal(
    proposal: dict[str, Any],
    clip_ctx: dict[str, Any],
    catalog: dict[str, list[dict[str, Any]]],
    *,
    duration_sec: int | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """
    Validate and normalize a proposal dict against schema & repository rules, returning:
      - updated_clip_frontmatter, updated_clip_markdown, clip_diff
      - normalized_stubs (frontmatter-only files with empty bodies)
      - verification_rows (for human chat table with clickable ?t= links)
    """
    orig_fm = dict(clip_ctx.get("frontmatter") or {})
    orig_body = str(clip_ctx.get("body") or "")
    media = clip_ctx.get("media") or proposal.get("media") or {}

    clip_path_rel = clip_ctx.get("clip_path")
    clip_id = str(clip_ctx.get("clip_id") or proposal.get("clip_id") or "").strip()
    if not clip_id:
        raw_title = str(proposal.get("title") or orig_fm.get("title") or "clip")
        clip_id = slugify_id(raw_title, separator="_")[:48] or "clip"
    if not clip_path_rel:
        clip_path_rel = f"_clips/{clip_id}.md"

    # 1. Normalize proposed new stubs and augment a working catalog for reference validation
    working_catalog: dict[str, list[dict[str, Any]]] = {
        col: list(items) for col, items in catalog.items()
    }
    normalized_stubs: list[dict[str, Any]] = []
    for raw_stub in proposal.get("new_stubs") or []:
        if raw_stub.get("body") or raw_stub.get("content"):
            raise ValueError(
                f"AGENTS.md violation: new stub {raw_stub!r} must not include body/prose content."
            )
        norm_stub = _normalize_stub_spec(raw_stub, working_catalog, repo_root=repo_root)
        if norm_stub is not None:
            normalized_stubs.append(norm_stub)
            working_catalog[norm_stub["collection"]].append(
                {
                    "id": norm_stub["id"],
                    "stem": norm_stub["id"],
                    "title": norm_stub["title"],
                    "path": norm_stub["path"],
                }
            )

    def _resolve_or_fail(col: str, raw_val: Any, context_label: str) -> str:
        if isinstance(raw_val, dict):
            raise ValueError(
                f"{context_label}: interval/object entries ({raw_val!r}) are not allowed in {col!r}; "
                "use plain slug IDs and put time-bounded tags in `segments:`."
            )
        resolved = resolve_catalog_id(col, str(raw_val), working_catalog)
        if not resolved:
            sep = collection_slug_separator(col)
            suggested = slugify_id(str(raw_val), separator=sep)
            raise ValueError(
                f"{context_label}: unknown {col} ID {raw_val!r} (not in _{col}/ and not listed in `new_stubs`; "
                f"add to `new_stubs` with id={suggested!r} if human-approved)."
            )
        return resolved

    # 2. Merge global clip fields
    global_prop = proposal.get("global") or {}
    new_fm: dict[str, Any] = {}
    new_fm["clip_id"] = orig_fm.get("clip_id") or clip_id
    new_fm["layout"] = orig_fm.get("layout") or "post"
    new_fm["title"] = orig_fm.get("title") or proposal.get("title") or default_display_title(clip_id)

    if "youtube_id" in orig_fm or media.get("youtube_id"):
        new_fm["youtube_id"] = orig_fm.get("youtube_id") or media["youtube_id"]
    elif "instagram_id" in orig_fm or media.get("instagram_id"):
        new_fm["instagram_id"] = orig_fm.get("instagram_id") or media["instagram_id"]
        new_fm["instagram_type"] = orig_fm.get("instagram_type") or media.get("instagram_type", "p")

    prop_ct = global_prop.get("clip_type") or orig_fm.get("clip_type")
    if prop_ct:
        if prop_ct not in VALID_CLIP_TYPES:
            raise ValueError(f"Invalid clip_type {prop_ct!r}; expected one of {VALID_CLIP_TYPES}.")
        new_fm["clip_type"] = prop_ct

    prop_ev = global_prop.get("event") or orig_fm.get("event")
    if prop_ev:
        new_fm["event"] = _resolve_or_fail("events", prop_ev, "global.event")

    for passthrough_key in ("start_time", "end_time", "upload_date", "youtube_playlist", "featured-img", "published", "comment"):
        if passthrough_key in orig_fm and orig_fm[passthrough_key] is not None:
            new_fm[passthrough_key] = orig_fm[passthrough_key]
    if "upload_date" not in new_fm and proposal.get("upload_date"):
        new_fm["upload_date"] = proposal["upload_date"]

    for key in GLOBAL_LIST_TAG_KEYS:
        existing_vals = orig_fm.get(key) or []
        if not isinstance(existing_vals, list):
            existing_vals = [existing_vals]
        proposed_vals = global_prop.get(key) or []
        if not isinstance(proposed_vals, list):
            proposed_vals = [proposed_vals]

        merged_ids: list[str] = []
        for v in [*existing_vals, *proposed_vals]:
            rid = _resolve_or_fail(key, v, f"global.{key}")
            if rid not in merged_ids:
                merged_ids.append(rid)
        if merged_ids:
            new_fm[key] = merged_ids

    # 3. Normalize existing + proposed segments
    existing_segs = list(orig_fm.get("segments") or [])
    existing_by_id: dict[str, dict[str, Any]] = {
        str(s.get("id")): dict(s) for s in existing_segs if isinstance(s, dict) and s.get("id")
    }
    replace_existing = bool(proposal.get("replace_existing_segments"))
    human_verified = bool(proposal.get("human_verified"))
    rejected_existing = {str(x) for x in (proposal.get("rejected_existing_ids") or [])}

    combined_raw_segs: list[tuple[dict[str, Any], bool]] = []
    if not replace_existing:
        combined_raw_segs = [
            (dict(s), True)
            for s in existing_segs
            if isinstance(s, dict) and str(s.get("id") or "") not in rejected_existing
        ]
    existing_ids_ordered = {str(s.get("id")) for s, _ in combined_raw_segs if s.get("id")}

    for prop_seg in proposal.get("segments") or []:
        if not isinstance(prop_seg, dict):
            raise ValueError(f"Invalid segment entry (expected mapping): {prop_seg!r}")
        sid = str(prop_seg.get("id") or "").strip()
        is_known_existing = sid in existing_by_id and sid not in rejected_existing
        if prop_seg.get("description") and not is_known_existing and not human_verified:
            raise ValueError(
                f"AGENTS.md violation on segment {prop_seg.get('id')!r}: agent proposals must not generate `description` prose."
            )
        if replace_existing and is_known_existing:
            merged_ex = dict(existing_by_id[sid])
            for k in ("start_time", "end_time", "title"):
                if prop_seg.get(k) is not None:
                    merged_ex[k] = prop_seg[k]
            if "description" in prop_seg and (
                human_verified or prop_seg.get("description") == merged_ex.get("description")
            ):
                desc_val = str(prop_seg.get("description") or "").strip()
                if desc_val:
                    merged_ex["description"] = desc_val
                else:
                    merged_ex.pop("description", None)
            for tk in SEGMENT_TAG_KEYS:
                if tk in prop_seg:
                    merged_ex[tk] = list(prop_seg[tk] or [])
                elif tk in merged_ex:
                    del merged_ex[tk]
            combined_raw_segs.append((merged_ex, True))
        elif sid and sid in existing_ids_ordered:
            # Merge tags into existing segment with matching ID
            for idx, (ex_s, is_ex) in enumerate(combined_raw_segs):
                if str(ex_s.get("id")) == sid:
                    merged_s = dict(ex_s)
                    for k in ("start_time", "end_time", "title"):
                        if prop_seg.get(k) is not None:
                            merged_s[k] = prop_seg[k]
                    if "description" in prop_seg and human_verified:
                        desc_val = str(prop_seg.get("description") or "").strip()
                        if desc_val:
                            merged_s["description"] = desc_val
                        else:
                            merged_s.pop("description", None)
                    for tk in SEGMENT_TAG_KEYS:
                        if prop_seg.get(tk):
                            cur_list = list(merged_s.get(tk) or [])
                            for item in prop_seg[tk]:
                                if item not in cur_list:
                                    cur_list.append(item)
                            merged_s[tk] = cur_list
                    combined_raw_segs[idx] = (merged_s, is_ex)
                    break
        else:
            combined_raw_segs.append((dict(prop_seg), False))

    used_seg_ids: set[str] = set()
    normalized_segs_with_meta: list[tuple[int, dict[str, Any], dict[str, Any]]] = []

    for idx, (raw_seg, is_existing) in enumerate(combined_raw_segs, 1):
        st_sec = parse_timestamp_seconds(raw_seg.get("start_time"))
        et_sec = parse_timestamp_seconds(raw_seg.get("end_time"))
        if st_sec is None or et_sec is None:
            raise ValueError(f"Segment #{idx} ({raw_seg.get('id')!r}) must specify both start_time and end_time.")
        if et_sec <= st_sec:
            raise ValueError(
                f"Segment #{idx} ({raw_seg.get('id')!r}) has end_time ({et_sec}s) <= start_time ({st_sec}s)."
            )
        if duration_sec is not None and et_sec > duration_sec + 2:
            raise ValueError(
                f"Segment #{idx} ({raw_seg.get('id')!r}) end_time ({et_sec}s) exceeds video duration ({duration_sec}s)."
            )

        resolved_tags: dict[str, list[str]] = {}
        for tk in SEGMENT_TAG_KEYS:
            vals = raw_seg.get(tk) or []
            if not isinstance(vals, list):
                vals = [vals]
            clean_vals: list[str] = []
            for v in vals:
                rv = _resolve_or_fail(tk, v, f"segments[{raw_seg.get('id') or idx}].{tk}")
                if rv not in clean_vals:
                    clean_vals.append(rv)
            if clean_vals:
                resolved_tags[tk] = clean_vals

        if not resolved_tags and not is_existing:
            raise ValueError(
                f"Proposed segment #{idx} ({raw_seg.get('id')!r}) has no topic or people tags."
            )

        raw_sid = slugify_id(str(raw_seg.get("id") or ""), separator="_")
        if not raw_sid:
            seed_parts = (
                resolved_tags.get("aerials")
                or resolved_tags.get("jazz")
                or resolved_tags.get("routines")
                or resolved_tags.get("people")
                or [f"seg_{idx}"]
            )
            raw_sid = slugify_id("_".join(seed_parts[:2]), separator="_") or f"seg_{idx}"
        unique_sid = raw_sid
        suffix = 2
        while unique_sid in used_seg_ids:
            unique_sid = f"{raw_sid}_{suffix}"
            suffix += 1
        used_seg_ids.add(unique_sid)

        seg_out: dict[str, Any] = {
            "id": unique_sid,
            "start_time": format_timestamp_mmss(st_sec),
            "end_time": format_timestamp_mmss(et_sec),
        }
        if raw_seg.get("title"):
            seg_out["title"] = str(raw_seg["title"]).strip()
        for tk in SEGMENT_TAG_KEYS:
            if tk in resolved_tags:
                seg_out[tk] = resolved_tags[tk]
        if (is_existing or human_verified) and raw_seg.get("description"):
            desc_clean = str(raw_seg["description"]).strip()
            if desc_clean:
                seg_out["description"] = desc_clean

        normalized_segs_with_meta.append(
            (
                st_sec,
                seg_out,
                {
                    "is_existing": is_existing,
                    "evidence": str(raw_seg.get("evidence") or ("Existing segment" if is_existing else "")),
                    "confidence": str(raw_seg.get("confidence") or ("existing" if is_existing else "high")),
                    "start_sec": st_sec,
                    "end_sec": et_sec,
                },
            )
        )

    # Sort segments chronologically by (start_sec, duration_desc_so_outer_spotlight_precedes_inner_move)
    normalized_segs_with_meta.sort(key=lambda item: (item[0], -(item[2]["end_sec"] - item[2]["start_sec"])))
    ordered_segs = _strip_enclosed_inner_people([item[1] for item in normalized_segs_with_meta])
    ordered_meta = [item[2] for item in normalized_segs_with_meta]

    if ordered_segs:
        new_fm["segments"] = ordered_segs

    # Prune unreferenced new_stubs so rejected candidate tags never leave orphan stub pages
    referenced_by_col: dict[str, set[str]] = {c: set() for c in TOPIC_COLLECTIONS}
    if new_fm.get("event"):
        referenced_by_col["events"].add(str(new_fm["event"]))
    for gk in GLOBAL_LIST_TAG_KEYS:
        for gv in new_fm.get(gk) or []:
            referenced_by_col[gk].add(str(gv))
    for seg in ordered_segs:
        for tk in SEGMENT_TAG_KEYS:
            for tv in seg.get(tk) or []:
                referenced_by_col[tk].add(str(tv))
    normalized_stubs = [
        st for st in normalized_stubs if st["id"] in referenced_by_col.get(st["collection"], set())
    ]

    for tail_key, tail_val in orig_fm.items():
        if tail_key not in new_fm and tail_key not in GLOBAL_LIST_TAG_KEYS and tail_key != "segments":
            new_fm[tail_key] = tail_val

    updated_md = dump_markdown_frontmatter(new_fm, body=orig_body)
    orig_path = repo_root / clip_path_rel
    orig_md = orig_path.read_text(encoding="utf-8") if orig_path.is_file() else ""
    clip_diff = "".join(
        difflib.unified_diff(
            orig_md.splitlines(keepends=True),
            updated_md.splitlines(keepends=True),
            fromfile=f"a/{clip_path_rel}" if orig_md else "/dev/null",
            tofile=f"b/{clip_path_rel}",
        )
    )

    yt_id = new_fm.get("youtube_id")
    ig_id = new_fm.get("instagram_id")
    ig_type = new_fm.get("instagram_type", "p")
    verification_rows: list[dict[str, Any]] = []
    for seg, smeta in zip(ordered_segs, ordered_meta):
        if yt_id:
            link = f"https://www.youtube.com/watch?v={yt_id}&t={smeta['start_sec']}s"
        elif ig_id:
            link = f"https://www.instagram.com/{ig_type}/{ig_id}/"
        else:
            link = ""
        tags_summary = []
        for tk in SEGMENT_TAG_KEYS:
            if seg.get(tk):
                tags_summary.append(f"{tk}: {', '.join(seg[tk])}")
        verification_rows.append(
            {
                "id": seg["id"],
                "start_time": str(seg["start_time"]),
                "end_time": str(seg["end_time"]),
                "watch_url": link,
                "tags": "; ".join(tags_summary),
                "status": "existing" if smeta["is_existing"] else "proposed",
                "evidence": smeta["evidence"],
            }
        )

    return {
        "clip_id": new_fm["clip_id"],
        "clip_path": clip_path_rel,
        "updated_frontmatter": new_fm,
        "updated_markdown": updated_md,
        "clip_diff": clip_diff,
        "normalized_stubs": normalized_stubs,
        "verification_rows": verification_rows,
        "global_evidence": str((proposal.get("global") or {}).get("evidence") or ""),
        "ambiguous_candidates": proposal.get("ambiguous_candidates") or [],
    }


def render_proposal_markdown(result: dict[str, Any]) -> str:
    """Format a normalized proposal into a concise human-review Markdown report."""
    lines: list[str] = []
    lines.append(f"## Proposed Metadata Changes for `{result['clip_path']}`")
    lines.append("")

    fm = result["updated_frontmatter"]
    global_bits: list[str] = []
    if fm.get("clip_type"):
        global_bits.append(f"`clip_type: {fm['clip_type']}`")
    if fm.get("event"):
        global_bits.append(f"`event: {fm['event']}`")
    for k in GLOBAL_LIST_TAG_KEYS:
        if fm.get(k):
            global_bits.append(f"`{k}: [{', '.join(fm[k])}]`")

    lines.append("### 1. Global Clip Metadata")
    lines.append("- " + (", ".join(global_bits) if global_bits else "*(No global topic/person tags)*"))
    if result.get("global_evidence"):
        lines.append(f"- **Evidence**: {result['global_evidence']}")
    lines.append("")

    lines.append("### 2. Segments (`segments:`)")
    rows = result["verification_rows"]
    if not rows:
        lines.append("*(No segments proposed)*")
    else:
        lines.append("| Status | Segment `id` | Time Window | Tags | Evidence |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for r in rows:
            window = f"{r['start_time']} – {r['end_time']}"
            time_cell = f"[{window}]({r['watch_url']})" if r["watch_url"] else window
            badge = "Existing" if r["status"] == "existing" else "**New**"
            ev = r["evidence"].replace("|", "\\|")
            tags = r["tags"].replace("|", "\\|")
            lines.append(f"| {badge} | `{r['id']}` | {time_cell} | `{tags}` | {ev} |")
    lines.append("")

    stubs = result["normalized_stubs"]
    lines.append("### 3. New Frontmatter-Only Stub Pages")
    if not stubs:
        lines.append("- *(None — all referenced IDs already exist in the site catalog)*")
    else:
        for s in stubs:
            lines.append(f"- `{s['path']}` (`title: \"{s['title']}\"` — frontmatter only, empty body)")
    lines.append("")

    lines.append("### 4. Proposed YAML Frontmatter Diff")
    lines.append("```diff")
    lines.append((result["clip_diff"] or "# No changes").rstrip("\n"))
    lines.append("```")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Subcommands 6, 7 & 8: propose, apply, validate
# ---------------------------------------------------------------------------


def _load_context_and_duration(
    proposal_data: dict[str, Any], work_dir: Path | None, target: str | None, repo_root: Path
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]], int | None]:
    catalog = build_site_catalog(repo_root=repo_root)
    if target:
        clip_ctx = resolve_target_clip(target, repo_root=repo_root)
    elif work_dir and (work_dir / "clip_context.json").is_file():
        clip_ctx = json.loads((work_dir / "clip_context.json").read_text(encoding="utf-8"))
        if clip_ctx.get("clip_path") and (repo_root / clip_ctx["clip_path"]).is_file():
            # Refresh frontmatter/body from disk in case edits occurred
            clip_ctx = resolve_target_clip(clip_ctx["clip_path"], repo_root=repo_root)
    elif proposal_data.get("clip_path") or proposal_data.get("clip_id"):
        clip_ctx = resolve_target_clip(
            str(proposal_data.get("clip_path") or proposal_data.get("clip_id")),
            repo_root=repo_root,
        )
    else:
        raise ValueError("Provide --target, --work-dir with clip_context.json, or `clip_id`/`clip_path` in proposal JSON.")

    duration_sec = proposal_data.get("duration")
    if duration_sec is None and work_dir and (work_dir / "media_metadata.json").is_file():
        mm = json.loads((work_dir / "media_metadata.json").read_text(encoding="utf-8"))
        duration_sec = mm.get("duration")
    return clip_ctx, catalog, (int(duration_sec) if duration_sec is not None else None)


def cmd_propose(args: argparse.Namespace) -> int:
    repo_root = args.repo_root.resolve()
    proposal_data = json.loads(Path(args.proposal).read_text(encoding="utf-8"))
    work_dir = args.work_dir.resolve() if args.work_dir else None
    clip_ctx, catalog, duration_sec = _load_context_and_duration(proposal_data, work_dir, args.target, repo_root)

    result = build_normalized_proposal(
        proposal_data, clip_ctx, catalog, duration_sec=duration_sec, repo_root=repo_root
    )
    report_md = render_proposal_markdown(result)
    if work_dir:
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "proposal_report.md").write_text(report_md + "\n", encoding="utf-8")
    print(report_md)
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    repo_root = args.repo_root.resolve()
    proposal_data = json.loads(Path(args.proposal).read_text(encoding="utf-8"))
    work_dir = args.work_dir.resolve() if args.work_dir else None
    clip_ctx, catalog, duration_sec = _load_context_and_duration(proposal_data, work_dir, args.target, repo_root)

    result = build_normalized_proposal(
        proposal_data, clip_ctx, catalog, duration_sec=duration_sec, repo_root=repo_root
    )

    for stub in result["normalized_stubs"]:
        stub_path = repo_root / stub["path"]
        stub_path.parent.mkdir(parents=True, exist_ok=True)
        stub_path.write_text(stub["markdown"], encoding="utf-8")
        print(f"Created frontmatter-only stub: {stub['path']}")

    clip_out = repo_root / result["clip_path"]
    clip_out.parent.mkdir(parents=True, exist_ok=True)
    clip_out.write_text(result["updated_markdown"], encoding="utf-8")
    print(f"Updated clip metadata: {result['clip_path']}")
    return 0


def validate_clip_file(
    clip_path: Path, catalog: dict[str, list[dict[str, Any]]]
) -> list[str]:
    """Return a list of validation errors for a single `_clips/*.md` file."""
    errors: list[str] = []
    meta, _ = load_markdown_frontmatter(clip_path)
    if not meta:
        return [f"{clip_path}: missing or empty YAML frontmatter."]

    if meta.get("clip_type") and meta["clip_type"] not in VALID_CLIP_TYPES:
        errors.append(f"{clip_path}: invalid clip_type {meta['clip_type']!r}.")

    if meta.get("event"):
        if not resolve_catalog_id("events", str(meta["event"]), catalog):
            errors.append(f"{clip_path}: event {meta['event']!r} not found in _events/.")

    c_st = parse_timestamp_seconds(meta.get("start_time")) if meta.get("start_time") is not None else None
    c_et = parse_timestamp_seconds(meta.get("end_time")) if meta.get("end_time") is not None else None
    if c_st is not None and c_et is not None and c_et <= c_st:
        errors.append(f"{clip_path}: top-level end_time ({c_et}) <= start_time ({c_st}).")

    for gk in GLOBAL_LIST_TAG_KEYS:
        if gk not in meta or meta[gk] is None:
            continue
        items = meta[gk] if isinstance(meta[gk], list) else [meta[gk]]
        for item in items:
            if isinstance(item, dict):
                errors.append(
                    f"{clip_path}: top-level `{gk}` contains object {item!r}; interval tags belong in `segments:`."
                )
                continue
            if not resolve_catalog_id(gk, str(item), catalog):
                errors.append(f"{clip_path}: top-level `{gk}` slug {item!r} not found in _{gk}/.")

    seen_sids: set[str] = set()
    for idx, seg in enumerate(meta.get("segments") or [], 1):
        if not isinstance(seg, dict):
            errors.append(f"{clip_path}: segment #{idx} is not a mapping.")
            continue
        sid = str(seg.get("id") or "").strip()
        if not sid:
            errors.append(f"{clip_path}: segment #{idx} is missing `id`.")
        elif sid in seen_sids:
            errors.append(f"{clip_path}: duplicate segment id {sid!r}.")
        else:
            seen_sids.add(sid)

        try:
            st = parse_timestamp_seconds(seg.get("start_time"))
            et = parse_timestamp_seconds(seg.get("end_time"))
        except ValueError as exc:
            errors.append(f"{clip_path}: segment {sid or idx}: {exc}")
            st = et = None
        if st is not None and et is not None and et <= st:
            errors.append(f"{clip_path}: segment {sid or idx}: end_time ({et}) <= start_time ({st}).")

        for tk in SEGMENT_TAG_KEYS:
            if tk not in seg or seg[tk] is None:
                continue
            titems = seg[tk] if isinstance(seg[tk], list) else [seg[tk]]
            for tval in titems:
                if isinstance(tval, dict):
                    errors.append(f"{clip_path}: segment {sid or idx} `{tk}` contains nested object {tval!r}.")
                    continue
                if not resolve_catalog_id(tk, str(tval), catalog):
                    errors.append(
                        f"{clip_path}: segment {sid or idx} `{tk}` slug {tval!r} not found in _{tk}/."
                    )
    return errors


def cmd_validate(args: argparse.Namespace) -> int:
    repo_root = args.repo_root.resolve()
    catalog = build_site_catalog(repo_root=repo_root)
    paths: list[Path] = []
    if args.all:
        paths = sorted((repo_root / "_clips").glob("*.md"))
    else:
        for t in args.targets:
            ctx = resolve_target_clip(t, repo_root=repo_root)
            if not ctx["exists"]:
                print(f"Error: clip {t!r} does not exist in _clips/.", file=sys.stderr)
                return 1
            paths.append(repo_root / ctx["clip_path"])

    all_errors: list[str] = []
    for p in paths:
        all_errors.extend(validate_clip_file(p, catalog))

    if all_errors:
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(f"Validated {len(paths)} clip file(s) with 0 errors.")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 9: review (Interactive Browser Verification Server)
# ---------------------------------------------------------------------------


def _load_media_metadata(work_dir: Path | None, clip_ctx: dict[str, Any]) -> dict[str, Any]:
    """Load fetched YouTube/Instagram metadata and transcript cues from work_dir if available."""
    meta: dict[str, Any] = {}
    has_fetched = False
    if work_dir and (work_dir / "media_metadata.json").is_file():
        try:
            loaded = json.loads((work_dir / "media_metadata.json").read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta.update(loaded)
                has_fetched = True
        except Exception:
            pass

    if not meta.get("transcript") and work_dir and (work_dir / "transcript.txt").is_file():
        cues: list[dict[str, Any]] = []
        for raw_line in (work_dir / "transcript.txt").read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            m = re.match(r"^\[(\d+:\d{2}(?::\d{2})?)\]\s*(.+)$", line)
            if m:
                sec = parse_timestamp_seconds(m.group(1)) or 0
                cues.append({"start": sec, "time": m.group(1), "text": m.group(2)})
            elif line:
                cues.append({"start": 0, "time": "0:00", "text": line})
        if cues:
            meta["transcript"] = cues

    fm = clip_ctx.get("frontmatter") or {}
    media = clip_ctx.get("media") or {}
    transcript = meta.get("transcript") if isinstance(meta.get("transcript"), list) else []
    return {
        "title": meta.get("title") or fm.get("title") or clip_ctx.get("clip_id") or "",
        "description": meta.get("description") or "",
        "uploader": meta.get("uploader") or "",
        "channel": meta.get("channel") or "",
        "upload_date": meta.get("upload_date") or "",
        "duration": meta.get("duration"),
        "duration_mmss": meta.get("duration_mmss") or "",
        "chapters": meta.get("chapters") if isinstance(meta.get("chapters"), list) else [],
        "tags": meta.get("tags") if isinstance(meta.get("tags"), list) else [],
        "transcript": transcript,
        "transcript_cue_count": len(transcript),
        "url": meta.get("url") or media.get("url") or "",
        "platform": meta.get("platform") or media.get("platform") or "",
        "has_fetched_metadata": has_fetched,
    }


def build_review_state(
    proposal_data: dict[str, Any],
    clip_ctx: dict[str, Any],
    catalog: dict[str, list[dict[str, Any]]],
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Assemble initial browser review state where every AI detection starts as `pending`."""
    media_meta = _load_media_metadata(work_dir, clip_ctx)
    if work_dir and (work_dir / "review_state.json").is_file():
        saved = json.loads((work_dir / "review_state.json").read_text(encoding="utf-8"))
        return {
            "clip_context": clip_ctx,
            "media_metadata": media_meta,
            "has_local_video": bool(work_dir and (work_dir / "source.mp4").is_file()),
            "catalog": catalog,
            "global_meta": saved.get("globalMeta") or {},
            "segments": saved.get("segments") or [],
            "new_stubs": saved.get("newStubs") or [],
        }

    orig_fm = clip_ctx.get("frontmatter") or {}
    g_prop = proposal_data.get("global") or {}
    global_meta: dict[str, Any] = {
        "clip_type": g_prop.get("clip_type") or orig_fm.get("clip_type") or "",
        "event": g_prop.get("event") or orig_fm.get("event") or "",
        "evidence": g_prop.get("evidence") or "",
    }
    for gk in GLOBAL_LIST_TAG_KEYS:
        vals: list[str] = []
        for raw_v in [*(orig_fm.get(gk) or []), *(g_prop.get(gk) or [])]:
            if isinstance(raw_v, str) and raw_v not in vals:
                vals.append(raw_v)
        global_meta[gk] = vals

    ui_segments: list[dict[str, Any]] = []
    for ex_idx, ex_seg in enumerate(orig_fm.get("segments") or [], 1):
        if not isinstance(ex_seg, dict):
            continue
        st_s = parse_timestamp_seconds(ex_seg.get("start_time")) or 0
        et_s = parse_timestamp_seconds(ex_seg.get("end_time")) or (st_s + 3)
        sid = str(ex_seg.get("id") or f"existing_{ex_idx}")
        item: dict[str, Any] = {
            "id": sid,
            "orig_id": sid,
            "start_time": str(format_timestamp_mmss(st_s)),
            "end_time": str(format_timestamp_mmss(et_s)),
            "origin": "existing",
            "category": "move",
            "decision": "approved",
            "description": str(ex_seg.get("description") or ex_seg.get("note") or ""),
            "evidence": "Existing segment in clip frontmatter",
        }
        for tk in SEGMENT_TAG_KEYS:
            if ex_seg.get(tk):
                item[tk] = list(ex_seg[tk]) if isinstance(ex_seg[tk], list) else [str(ex_seg[tk])]
        ui_segments.append(item)

    existing_ids = {s["id"] for s in ui_segments}
    for c_idx, cand in enumerate(proposal_data.get("segments") or [], 1):
        if not isinstance(cand, dict):
            continue
        sid = str(cand.get("id") or f"candidate_{c_idx}")
        if sid in existing_ids:
            continue
        st_s = parse_timestamp_seconds(cand.get("start_time")) or 0
        et_s = parse_timestamp_seconds(cand.get("end_time")) or (st_s + 3)
        cat = str(cand.get("category") or ("spotlight" if cand.get("people") and not any(cand.get(k) for k in SEGMENT_TAG_KEYS if k != "people") else "move"))
        item = {
            "id": sid,
            "_idAuto": bool(cand.get("_idAuto", False)),
            "start_time": str(format_timestamp_mmss(st_s)),
            "end_time": str(format_timestamp_mmss(et_s)),
            "origin": "candidate",
            "category": cat,
            "decision": str(cand.get("decision") or "pending"),
            "description": "",
            "evidence": str(cand.get("evidence") or ""),
            "visual_cue": str(cand.get("visual_cue") or ""),
            "pair_group": cand.get("pair_group"),
            "candidate_options": cand.get("candidate_options") or [],
        }
        for tk in SEGMENT_TAG_KEYS:
            if cand.get(tk):
                item[tk] = list(cand[tk]) if isinstance(cand[tk], list) else [str(cand[tk])]
        ui_segments.append(item)

    for a_idx, amb in enumerate(proposal_data.get("ambiguous_candidates") or [], 1):
        if not isinstance(amb, dict) or amb.get("start_time") is None or amb.get("end_time") is None:
            continue
        st_s = parse_timestamp_seconds(amb.get("start_time")) or 0
        et_s = parse_timestamp_seconds(amb.get("end_time")) or (st_s + 5)
        kind = str(amb.get("kind") or "spotlight_people")
        cat = "spotlight" if "spotlight" in kind else "move"
        ui_segments.append(
            {
                "id": str(amb.get("id") or f"{cat}_{a_idx}"),
                "_idAuto": True,
                "start_time": str(format_timestamp_mmss(st_s)),
                "end_time": str(format_timestamp_mmss(et_s)),
                "origin": "ambiguous",
                "category": cat,
                "decision": "pending",
                "description": "",
                "evidence": str(amb.get("evidence") or amb.get("question") or ""),
                "visual_cue": str(amb.get("visual_cue") or ""),
                "pair_group": amb.get("pair_group"),
                "candidate_options": amb.get("candidate_options") or [],
            }
        )

    ui_segments.sort(key=lambda s: parse_timestamp_seconds(s["start_time"]) or 0)
    return {
        "clip_context": clip_ctx,
        "media_metadata": media_meta,
        "has_local_video": bool(work_dir and (work_dir / "source.mp4").is_file()),
        "catalog": catalog,
        "global_meta": global_meta,
        "segments": ui_segments,
        "new_stubs": list(proposal_data.get("new_stubs") or []),
    }


def _serve_file_with_range(handler: BaseHTTPRequestHandler, file_path: Path, content_type: str) -> None:
    """Serve a binary file supporting HTTP 206 Partial Content Range requests for HTML5 <video> seeking."""
    total_size = file_path.stat().st_size
    range_header = handler.headers.get("Range")
    start, end = 0, total_size - 1
    status = 200

    if range_header and range_header.startswith("bytes="):
        m = re.match(r"bytes=(\d*)-(\d*)", range_header)
        if m:
            if m.group(1):
                start = int(m.group(1))
            if m.group(2):
                end = min(total_size - 1, int(m.group(2)))
            if start <= end < total_size:
                status = 206

    length = end - start + 1
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(length))
    if status == 206:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
    handler.end_headers()

    with file_path.open("rb") as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            chunk = fh.read(min(65536, remaining))
            if not chunk:
                break
            try:
                handler.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                break
            remaining -= len(chunk)


def cmd_review(args: argparse.Namespace) -> int:
    repo_root = args.repo_root.resolve()
    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    proposal_path = Path(args.proposal).resolve() if args.proposal else (work_dir / "proposal.json")
    proposal_data = json.loads(proposal_path.read_text(encoding="utf-8")) if proposal_path.is_file() else {}

    if args.reset_draft and (work_dir / "review_state.json").is_file():
        (work_dir / "review_state.json").unlink()

    clip_ctx, catalog, duration_sec = _load_context_and_duration(proposal_data, work_dir, args.target, repo_root)
    html_path = Path(__file__).resolve().parents[1] / "resources" / "review_ui.html"
    if not html_path.is_file():
        raise FileNotFoundError(f"Review UI HTML template missing at {html_path}")

    server_ref: dict[str, ThreadingHTTPServer] = {}

    class ReviewHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *log_args: Any) -> None:
            pass

        def _send_json(self, obj: dict[str, Any], code: int = 200) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed_path = urllib.parse.urlparse(self.path).path
            if parsed_path in {"/", "/index.html"}:
                html_bytes = html_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                self.send_header("Pragma", "no-cache")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return
            if parsed_path == "/api/state":
                state_obj = build_review_state(proposal_data, clip_ctx, catalog, work_dir=work_dir)
                self._send_json(state_obj)
                return
            if parsed_path == "/media/source.mp4":
                mp4_path = work_dir / "source.mp4"
                if not mp4_path.is_file():
                    self.send_error(404, "source.mp4 not found")
                    return
                _serve_file_with_range(self, mp4_path, "video/mp4")
                return
            self.send_error(404, "Not found")

        def do_POST(self) -> None:  # noqa: N802
            parsed_path = urllib.parse.urlparse(self.path).path
            content_len = int(self.headers.get("Content-Length") or 0)
            raw_body = self.rfile.read(content_len).decode("utf-8") if content_len > 0 else "{}"
            body = json.loads(raw_body)

            if parsed_path == "/api/save-draft":
                if "state_snapshot" in body:
                    (work_dir / "review_state.json").write_text(
                        json.dumps(body["state_snapshot"], indent=2), encoding="utf-8"
                    )
                if "proposal" in body:
                    (work_dir / "verified_proposal.json").write_text(
                        json.dumps(body["proposal"], indent=2), encoding="utf-8"
                    )
                self._send_json({"ok": True})
                return

            if parsed_path in {"/api/preview", "/api/submit"}:
                prop = body.get("proposal") or {}
                try:
                    fresh_catalog = build_site_catalog(repo_root=repo_root)
                    norm = build_normalized_proposal(
                        prop, clip_ctx, fresh_catalog, duration_sec=duration_sec, repo_root=repo_root
                    )
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)})
                    return

                if parsed_path == "/api/preview":
                    self._send_json(
                        {
                            "ok": True,
                            "diff": norm["clip_diff"],
                            "report_md": render_proposal_markdown(norm),
                            "stub_count": len(norm["normalized_stubs"]),
                        }
                    )
                    return

                # /api/submit: persist verified proposal + report and stop server cleanly
                if "state_snapshot" in body:
                    (work_dir / "review_state.json").write_text(
                        json.dumps(body["state_snapshot"], indent=2), encoding="utf-8"
                    )
                (work_dir / "verified_proposal.json").write_text(
                    json.dumps(prop, indent=2), encoding="utf-8"
                )
                report_md = render_proposal_markdown(norm)
                (work_dir / "proposal_report.md").write_text(report_md + "\n", encoding="utf-8")
                segs_count = len(norm["updated_frontmatter"].get("segments") or [])
                self._send_json(
                    {
                        "ok": True,
                        "approved_count": segs_count,
                        "clip_path": norm["clip_path"],
                    }
                )
                print("\n=== Human Verification Submitted ===")
                print(f"Saved verified proposal -> {work_dir / 'verified_proposal.json'}")
                print(report_md)
                if not args.keep_alive and "srv" in server_ref:
                    threading.Thread(target=server_ref["srv"].shutdown, daemon=True).start()
                return

            self.send_error(404, "Not found")

    srv = ThreadingHTTPServer((args.host, args.port), ReviewHandler)
    server_ref["srv"] = srv
    actual_port = srv.server_address[1]
    url = f"http://{args.host}:{actual_port}/"
    print(f"Review UI running at: {url}", flush=True)
    print(
        "Open the URL above in your browser to play each segment (1x / 0.5x / 0.25x), edit tags/timestamps, "
        "approve/reject detections, and click 'Finish & Send Verified Proposal'.",
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


# ---------------------------------------------------------------------------
# Argument Parser & Entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Analyze Lindy Collection clips and propose verified global + segment frontmatter."
    )
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)

    p_prep = sub.add_parser("prepare", help="Resolve clip context and export site catalog JSON.")
    p_prep.add_argument("target", help="Clip ID, _clips/<id>.md path, /clips/<id>/ URL, or YouTube/Instagram URL.")
    p_prep.add_argument("--work-dir", type=Path, required=True, help="Scratch directory for analysis artifacts.")
    p_prep.set_defaults(func=cmd_prepare)

    p_fetch = sub.add_parser("fetch", help="Fetch yt-dlp metadata, captions, and optional <=480p video.")
    p_fetch.add_argument("target", nargs="?", default=None, help="Optional clip target if `prepare` was not run.")
    p_fetch.add_argument("--work-dir", type=Path, required=True)
    p_fetch.add_argument("--download-video", action="store_true", help="Download <=480p source.mp4 for frames/proxy.")
    p_fetch.set_defaults(func=cmd_fetch)

    p_frames = sub.add_parser("frames", help="Generate timestamp-badged JPEG contact sheets via ffmpeg + Pillow.")
    p_frames.add_argument("--work-dir", type=Path, required=True)
    p_frames.add_argument("--video", default=None, help="Optional video path (defaults to <work-dir>/source.mp4).")
    p_frames.add_argument("--start", default=None, help="Start time (seconds or MM:SS).")
    p_frames.add_argument("--end", default=None, help="End time (seconds or MM:SS).")
    p_frames.add_argument("--fps", type=float, default=0.5, help="Frames per second (e.g. 0.5 overview, 2.0 zoom).")
    p_frames.add_argument("--cols", type=int, default=4)
    p_frames.add_argument("--rows", type=int, default=4)
    p_frames.set_defaults(func=cmd_frames)

    p_proxy = sub.add_parser("proxy", help="Create compact low-bitrate MP4 proxy clip for multimodal read_file.")
    p_proxy.add_argument("--work-dir", type=Path, required=True)
    p_proxy.add_argument("--video", default=None)
    p_proxy.add_argument("--start", default=None)
    p_proxy.add_argument("--end", default=None)
    p_proxy.set_defaults(func=cmd_proxy)

    p_gem = sub.add_parser("gemini", help="Run agentic video+audio analysis via Gemini 4 Interactions API / gemini-api CLI.")
    p_gem.add_argument("--work-dir", type=Path, required=True)
    p_gem.add_argument("--api-key", default=None, help="Gemini API key (defaults to GEMINI_API_KEY env var or gemini-api CLI).")
    p_gem.add_argument("--model", default="gemini-4-hydrogen", help="Gemini 4 model name (default: gemini-4-hydrogen).")
    p_gem.add_argument("--use-local-video", action="store_true", help="Upload <work-dir>/source.mp4 instead of YT URL.")
    p_gem.set_defaults(func=cmd_gemini)

    p_rev = sub.add_parser(
        "review", help="Launch local interactive browser UI to play, edit, and approve/reject candidate detections."
    )
    p_rev.add_argument("--proposal", default=None, help="Path to candidate detections JSON (defaults to <work-dir>/proposal.json).")
    p_rev.add_argument("--work-dir", type=Path, required=True)
    p_rev.add_argument("--target", default=None)
    p_rev.add_argument("--host", default="127.0.0.1")
    p_rev.add_argument("--port", type=int, default=8765, help="Local TCP port (0 for random free port; default 8765).")
    p_rev.add_argument("--reset-draft", action="store_true", help="Ignore any previously saved review_state.json draft.")
    p_rev.add_argument("--keep-alive", action="store_true", help="Keep server running after submit.")
    p_rev.set_defaults(func=cmd_review)

    p_prop = sub.add_parser("propose", help="Validate proposal JSON and render verification report + YAML diff.")
    p_prop.add_argument("--proposal", required=True, help="Path to structured proposal JSON.")
    p_prop.add_argument("--work-dir", type=Path, default=None)
    p_prop.add_argument("--target", default=None)
    p_prop.set_defaults(func=cmd_propose)

    p_app = sub.add_parser("apply", help="Write approved stubs and updated clip YAML frontmatter.")
    p_app.add_argument("--proposal", required=True, help="Path to human-approved proposal JSON.")
    p_app.add_argument("--work-dir", type=Path, default=None)
    p_app.add_argument("--target", default=None)
    p_app.set_defaults(func=cmd_apply)

    p_val = sub.add_parser("validate", help="Validate clip frontmatter timestamps, segment IDs, and catalog slugs.")
    p_val.add_argument("targets", nargs="*", help="Clip ID(s) or path(s) to validate.")
    p_val.add_argument("--all", action="store_true", help="Validate all _clips/*.md files.")
    p_val.set_defaults(func=cmd_validate)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, RuntimeError, FileNotFoundError, TimeoutError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
