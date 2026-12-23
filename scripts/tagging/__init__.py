"""Principled multi-topic local video triage, Gemini validation, and review package."""

from __future__ import annotations

from pathlib import Path

SCHEMA_VERSION = 1

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parents[1]
TRACKED_DATA_DIR = PACKAGE_DIR / "data"
DEFAULT_WORKSPACE_DIR = REPO_ROOT / ".tagging"
DEFAULT_SQLITE_PATH = DEFAULT_WORKSPACE_DIR / "workspace.sqlite3"

TOPICS: tuple[str, ...] = (
    "people",
    "music",
    "aerials",
    "jazz",
    "routines",
    "historical_clips",
    "events",
)

CATALOG_COLLECTIONS: tuple[str, ...] = (
    "people",
    "aerials",
    "jazz",
    "routines",
    "historical_clips",
    "events",
    "songs",
    "bands",
)

TOPIC_META: dict[str, dict[str, str]] = {
    "people": {"label": "People", "emoji": "🧑", "sep": "_", "default_mode": "whole_clip"},
    "music": {"label": "Music", "emoji": "🎵", "sep": "_", "default_mode": "whole_clip"},
    "aerials": {"label": "Aerials", "emoji": "🤸", "sep": "-", "default_mode": "segment_window"},
    "jazz": {"label": "Solo Jazz", "emoji": "🎷", "sep": "_", "default_mode": "segment_window"},
    "routines": {"label": "Routines", "emoji": "📋", "sep": "_", "default_mode": "whole_clip"},
    "historical_clips": {"label": "Historical Clips", "emoji": "🎞️", "sep": "_", "default_mode": "whole_clip"},
    "events": {"label": "Events", "emoji": "📅", "sep": "_", "default_mode": "whole_clip"},
}

REVIEW_STATUS_VALUES = ("unreviewed", "partial", "complete")
