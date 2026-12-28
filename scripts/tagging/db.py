#!/usr/bin/env python3
"""Re-entrant SQLite operational workspace (.tagging/workspace.sqlite3)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
from typing import Any, Sequence

from scripts.tagging import DEFAULT_SQLITE_PATH, REPO_ROOT, TOPICS
from scripts.tagging.knowledge import is_valid_markdown_entry, load_frontmatter
from scripts.youtube_api import (
    MEDIA_EXT_PRIORITY,
    YouTubeApiError,
    fetch_youtube_videos_batch,
    get_cached_backup_files_by_id,
    index_backup_files_by_id,
    is_youtube_rate_limit_error,
    resolve_backup_dir,
    resolve_youtube_api_key,
)

DEFAULT_YT_COOKIES_PATH = Path.home() / "yt-cookies.txt"

TEAM_TITLE_RE = re.compile(
    r"\b(open\s+team|student\s+team|solo\s+team|solo\s+jazz\s+team|jazz\s+team|lindy\s+hop\s+team|"
    r"team\s+finals?|team\s+division|chorus\s+line|troupe)\b"
    r"|(?:[-:]|\s{2,})\s*team\s*(?:[-:]|\s{2,})",
    re.IGNORECASE,
)
MULTI_SPOTLIGHT_TITLE_RE = re.compile(
    r"\b(all[- ]?skates?|full\s+contest|complete\s+contest|prelims?|preliminaries|semi[- ]?finals?|"
    r"phrase\s+battle|spotlights?\b|jam\s+circle|awards)\b",
    re.IGNORECASE,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS clips (
    clip_id TEXT PRIMARY KEY,
    clip_path TEXT NOT NULL,
    frontmatter_sha256 TEXT NOT NULL,
    youtube_id TEXT,
    title TEXT NOT NULL,
    event_id TEXT,
    clip_type TEXT,
    local_backup_relpath TEXT,
    structural_scope TEXT NOT NULL,
    p_has_aerials REAL,
    synced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clip_topic_status (
    clip_id TEXT NOT NULL REFERENCES clips(clip_id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    review_status TEXT NOT NULL,
    whole_clip_tags_json TEXT NOT NULL,
    segment_tag_count INTEGER NOT NULL,
    PRIMARY KEY (clip_id, topic)
);

CREATE TABLE IF NOT EXISTS yt_metadata (
    youtube_id TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    duration_sec REAL,
    channel TEXT,
    chapters_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gemini_cache (
    cache_key TEXT PRIMARY KEY,
    clip_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    rung INTEGER NOT NULL,
    model TEXT NOT NULL,
    response_json TEXT NOT NULL,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gemini_files (
    local_abspath TEXT PRIMARY KEY,
    file_uri TEXT NOT NULL,
    file_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    uploaded_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS proposals (
    proposal_key TEXT PRIMARY KEY,
    clip_id TEXT NOT NULL REFERENCES clips(clip_id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    scope_kind TEXT NOT NULL,
    tier TEXT NOT NULL,
    rung_used INTEGER NOT NULL,
    confidence REAL NOT NULL,
    window_start_sec REAL,
    window_end_sec REAL,
    proposed_payload_json TEXT NOT NULL,
    signals_json TEXT NOT NULL,
    decision TEXT NOT NULL DEFAULT 'pending',
    proposed_review_status TEXT NOT NULL DEFAULT 'complete',
    revised_payload_json TEXT,
    reason_code TEXT,
    updated_at TEXT NOT NULL,
    applied_at TEXT
);

CREATE TABLE IF NOT EXISTS staged_proposals (
    proposal_key TEXT PRIMARY KEY,
    clip_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    scope_kind TEXT NOT NULL,
    tier TEXT NOT NULL,
    rung_used INTEGER NOT NULL,
    confidence REAL NOT NULL,
    window_start_sec REAL,
    window_end_sec REAL,
    proposed_payload_json TEXT NOT NULL,
    signals_json TEXT NOT NULL,
    decision TEXT NOT NULL DEFAULT 'pending',
    proposed_review_status TEXT NOT NULL DEFAULT 'complete',
    revised_payload_json TEXT,
    reason_code TEXT,
    updated_at TEXT NOT NULL,
    applied_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_proposals_topic_decision ON proposals(topic, decision);
CREATE INDEX IF NOT EXISTS idx_staged_proposals_clip ON staged_proposals(clip_id);
CREATE INDEX IF NOT EXISTS idx_clips_event ON clips(event_id);

CREATE TABLE IF NOT EXISTS feedback_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    clip_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    action TEXT NOT NULL,
    proposed_payload_json TEXT NOT NULL,
    final_payload_json TEXT,
    reason_code TEXT,
    signals_json TEXT
);
"""


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def open_workspace_db(db_path: Path = DEFAULT_SQLITE_PATH) -> sqlite3.Connection:
    """Open (and initialize once if needed) the SQLite operational workspace in WAL mode."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    user_ver = int(conn.execute("PRAGMA user_version;").fetchone()[0])
    if user_ver < 1:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.executescript(SCHEMA_SQL)
        conn.execute("PRAGMA user_version=2;")
        conn.commit()
    elif user_ver < 2:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS staged_proposals (
                proposal_key TEXT PRIMARY KEY,
                clip_id TEXT NOT NULL,
                topic TEXT NOT NULL,
                scope_kind TEXT NOT NULL,
                tier TEXT NOT NULL,
                rung_used INTEGER NOT NULL,
                confidence REAL NOT NULL,
                window_start_sec REAL,
                window_end_sec REAL,
                proposed_payload_json TEXT NOT NULL,
                signals_json TEXT NOT NULL,
                decision TEXT NOT NULL DEFAULT 'pending',
                proposed_review_status TEXT NOT NULL DEFAULT 'complete',
                revised_payload_json TEXT,
                reason_code TEXT,
                updated_at TEXT NOT NULL,
                applied_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_staged_proposals_clip ON staged_proposals(clip_id);
            """
        )
        conn.execute("PRAGMA user_version=2;")
        conn.commit()
    return conn


def _format_local_backups_map(
    by_id: dict[str, Path],
    backup_dir: Path,
    *,
    repo_root: Path | None = None,
) -> dict[str, str]:
    if not by_id:
        return {}

    if repo_root is None:
        return {media_id: f"{backup_dir.name}/{abs_p.name}" for media_id, abs_p in by_id.items()}

    root_resolved = repo_root.resolve()
    local_backup_slot = repo_root / "backup"
    is_symlinked_repo_backup = False
    try:
        if local_backup_slot.exists() and local_backup_slot.resolve() == backup_dir.resolve():
            is_symlinked_repo_backup = True
    except OSError:
        is_symlinked_repo_backup = False

    out: dict[str, str] = {}
    for media_id, abs_p in by_id.items():
        if abs_p.is_relative_to(root_resolved):
            out[media_id] = abs_p.relative_to(root_resolved).as_posix()
        elif is_symlinked_repo_backup:
            out[media_id] = f"backup/{abs_p.name}"
        else:
            out[media_id] = str(abs_p)
    return out


def scan_local_backups(
    backup_dir: Path,
    *,
    repo_root: Path | None = None,
) -> dict[str, str]:
    """
    Index optional `./backup/<youtube_id>.*` (or external/worktree `--backup-dir`) files
    for local player streaming and Gemini Files API fallback.
    """
    return _format_local_backups_map(index_backup_files_by_id(backup_dir), backup_dir, repo_root=repo_root)


_FORMATTED_BACKUPS_LOCK = threading.Lock()
_FORMATTED_BACKUPS_CACHE: dict[tuple[Path, Path | None], tuple[int, dict[str, str]]] = {}


def get_cached_local_backups(
    backup_dir: Path,
    *,
    repo_root: Path | None = None,
) -> dict[str, str]:
    """Cached variant of `scan_local_backups()` invalidated automatically when `backup_dir` mtime changes."""
    by_id = get_cached_backup_files_by_id(backup_dir)
    if not by_id:
        return {}
    key = (backup_dir.resolve(), repo_root.resolve() if repo_root is not None else None)
    by_id_ident = id(by_id)
    with _FORMATTED_BACKUPS_LOCK:
        cached = _FORMATTED_BACKUPS_CACHE.get(key)
        if cached is not None and cached[0] == by_id_ident:
            return cached[1]
    formatted = _format_local_backups_map(by_id, backup_dir, repo_root=repo_root)
    with _FORMATTED_BACKUPS_LOCK:
        _FORMATTED_BACKUPS_CACHE[key] = (by_id_ident, formatted)
    return formatted


def resolve_backup_media_path(
    stored_path: str | None,
    *,
    repo_root: Path = REPO_ROOT,
    backup_dir: Path | None = None,
) -> Path | None:
    """
    Safely resolve a stored `local_backup_relpath` (repo-relative, symlinked `./backup`,
    worktree backup, or explicit `--backup-dir`) while enforcing directory confinement.
    """
    raw = str(stored_path or "").strip()
    if not raw:
        return None

    root_resolved = repo_root.resolve()
    eff_backup_dir = resolve_backup_dir(repo_root, backup_dir)
    allowed_roots: list[Path] = [eff_backup_dir, root_resolved]
    try:
        local_slot = repo_root / "backup"
        if local_slot.exists():
            allowed_roots.append(local_slot.resolve())
    except OSError:
        pass

    cand = Path(raw)
    candidates: list[Path] = []
    if cand.is_absolute():
        candidates.append(cand)
    else:
        candidates.append(root_resolved / cand)
        candidates.append(eff_backup_dir / cand.name)

    for c_path in candidates:
        try:
            resolved = c_path.resolve()
        except OSError:
            continue
        if any(resolved.is_relative_to(ar) for ar in allowed_roots) and resolved.is_file():
            return resolved
    return None


def infer_quick_structural_scope(title: str) -> str:
    """Fast structural hint ('couple', 'solo', 'multi_spotlight', 'team', 'other') refined by PeopleProposer."""
    from scripts.tagging.topics.people import parse_clip_title_structure

    parsed = parse_clip_title_structure(title)
    mapping = {
        "two_dancer": "couple",
        "solo_dancer": "solo",
        "multi_dancer_named": "multi_spotlight",
        "multi_couple": "multi_spotlight",
        "team": "team",
    }
    return mapping.get(parsed["bucket"], "other")


def sync_workspace(
    conn: sqlite3.Connection,
    repo_root: Path = REPO_ROOT,
    *,
    backup_dir: Path | None = None,
) -> dict[str, int]:
    """
    Idempotently reconcile SQLite `clips` and `clip_topic_status` with `_clips/*.md`.
    Uses SHA-256 content hashes so unchanged clips skip YAML parsing on subsequent runs.
    """
    clips_dir = repo_root / "_clips"
    eff_backup_dir = resolve_backup_dir(repo_root, backup_dir)
    backups = scan_local_backups(eff_backup_dir, repo_root=repo_root)
    existing_hashes = {
        row["clip_id"]: (row["frontmatter_sha256"], row["local_backup_relpath"], row["youtube_id"])
        for row in conn.execute("SELECT clip_id, frontmatter_sha256, local_backup_relpath, youtube_id FROM clips")
    }
    topic_placeholders = ",".join("?" for _ in TOPICS)
    existing_topic_counts = {
        row["clip_id"]: int(row["cnt"])
        for row in conn.execute(
            f"SELECT clip_id, COUNT(*) AS cnt FROM clip_topic_status WHERE topic IN ({topic_placeholders}) GROUP BY clip_id",
            TOPICS,
        )
    }

    seen_ids: set[str] = set()
    updated = 0
    unchanged = 0
    now_iso = now_utc_iso()

    with conn:
        conn.execute(f"DELETE FROM clip_topic_status WHERE topic NOT IN ({topic_placeholders})", TOPICS)
        conn.execute(f"DELETE FROM proposals WHERE topic NOT IN ({topic_placeholders})", TOPICS)
        if clips_dir.is_dir():
            for md_path in sorted(clips_dir.glob("*.md")):
                if not is_valid_markdown_entry(md_path):
                    continue
                raw_bytes = md_path.read_bytes()
                sha = hashlib.sha256(raw_bytes).hexdigest()
                clip_id = md_path.stem

                # Skip full YAML parse when frontmatter SHA-256 matches and all TOPICS rows exist
                prev = existing_hashes.get(clip_id)
                if prev is not None and prev[0] == sha and existing_topic_counts.get(clip_id, 0) == len(TOPICS):
                    prev_b_rel, prev_yt_id = prev[1], prev[2]
                    if prev_yt_id:
                        new_b_rel = backups.get(prev_yt_id)
                    elif backups:
                        fm_cached, _ = load_frontmatter(md_path)
                        ig_cached = str(fm_cached.get("instagram_id") or "").strip() or None
                        new_b_rel = backups.get(ig_cached) if ig_cached else None
                    else:
                        new_b_rel = None
                    seen_ids.add(clip_id)
                    if new_b_rel != prev_b_rel:
                        conn.execute(
                            "UPDATE clips SET local_backup_relpath = ?, synced_at = ? WHERE clip_id = ?",
                            (new_b_rel, now_iso, clip_id),
                        )
                        updated += 1
                    else:
                        unchanged += 1
                    continue

                fm, _ = load_frontmatter(md_path)
                if fm.get("published") is False:
                    continue

                seen_ids.add(clip_id)
                yt_id = str(fm.get("youtube_id") or "").strip() or None
                ig_id = str(fm.get("instagram_id") or "").strip() or None
                media_key = yt_id or ig_id
                title = str(fm.get("title") or clip_id).strip()
                ev_id = str(fm.get("event") or "").strip() or None
                c_type = str(fm.get("clip_type") or "").strip() or None
                b_rel = backups.get(media_key) if media_key else None
                scope = infer_quick_structural_scope(title)

                conn.execute(
                    """
                    INSERT INTO clips (
                        clip_id, clip_path, frontmatter_sha256, youtube_id, title,
                        event_id, clip_type, local_backup_relpath, structural_scope, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(clip_id) DO UPDATE SET
                        clip_path=excluded.clip_path,
                        frontmatter_sha256=excluded.frontmatter_sha256,
                        youtube_id=excluded.youtube_id,
                        title=excluded.title,
                        event_id=excluded.event_id,
                        clip_type=excluded.clip_type,
                        local_backup_relpath=excluded.local_backup_relpath,
                        structural_scope=excluded.structural_scope,
                        synced_at=excluded.synced_at
                    """,
                    (
                        clip_id,
                        str(md_path.relative_to(repo_root)),
                        sha,
                        yt_id,
                        title,
                        ev_id,
                        c_type,
                        b_rel,
                        scope,
                        now_iso,
                    ),
                )

                raw_rs = fm.get("review_status") if isinstance(fm.get("review_status"), dict) else {}
                segs = [s for s in (fm.get("segments") or []) if isinstance(s, dict)]

                for topic in TOPICS:
                    t_status = str(raw_rs.get(topic) or "unreviewed").strip().lower()
                    if t_status not in ("unreviewed", "partial", "complete"):
                        t_status = "unreviewed"

                    if topic == "events":
                        whole_tags = [ev_id] if ev_id else []
                        for extra_ev in fm.get("events") or []:
                            s_ev = str(extra_ev).strip()
                            if s_ev and s_ev not in whole_tags:
                                whole_tags.append(s_ev)
                        seg_cnt = sum(1 for s in segs if s.get("events"))
                    elif topic == "music":
                        whole_tags = []
                        s_val = str(fm.get("song") or "").strip()
                        if s_val:
                            whole_tags.append(f"song:{s_val}")
                        raw_perfs = fm.get("performers") or []
                        if not isinstance(raw_perfs, list):
                            raw_perfs = [raw_perfs]
                        for pv in raw_perfs:
                            ps = str(pv).strip()
                            if ps:
                                whole_tags.append(f"performer:{ps}")
                        seg_cnt = sum(
                            1
                            for s in segs
                            if str(s.get("song") or "").strip() or bool(s.get("performers"))
                        )
                    else:
                        raw_list = fm.get(topic) or []
                        if not isinstance(raw_list, list):
                            raw_list = [raw_list]
                        whole_tags = [str(x).strip() for x in raw_list if str(x).strip()]
                        seg_cnt = sum(1 for s in segs if s.get(topic))
                    conn.execute(
                        """
                        INSERT INTO clip_topic_status (
                            clip_id, topic, review_status, whole_clip_tags_json, segment_tag_count
                        ) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(clip_id, topic) DO UPDATE SET
                            review_status=excluded.review_status,
                            whole_clip_tags_json=excluded.whole_clip_tags_json,
                            segment_tag_count=excluded.segment_tag_count
                        """,
                        (clip_id, topic, t_status, json.dumps(whole_tags), seg_cnt),
                    )
                updated += 1

        # Park unapplied proposals before pruning clips absent from the current checkout
        stale_ids = set(existing_hashes.keys()) - seen_ids
        removed = len(stale_ids)
        for sid in stale_ids:
            conn.execute(
                """
                INSERT OR REPLACE INTO staged_proposals (
                    proposal_key, clip_id, topic, scope_kind, tier, rung_used, confidence,
                    window_start_sec, window_end_sec, proposed_payload_json, signals_json,
                    decision, proposed_review_status, revised_payload_json, reason_code,
                    updated_at, applied_at
                )
                SELECT
                    proposal_key, clip_id, topic, scope_kind, tier, rung_used, confidence,
                    window_start_sec, window_end_sec, proposed_payload_json, signals_json,
                    decision, proposed_review_status, revised_payload_json, reason_code,
                    updated_at, applied_at
                FROM proposals
                WHERE clip_id = ? AND applied_at IS NULL AND decision != 'applied'
                """,
                (sid,),
            )
            conn.execute("DELETE FROM clips WHERE clip_id = ?", (sid,))

        # Promote any staged proposals whose clips are now checked out in this workspace
        promoted = 0
        staged_rows = conn.execute(
            """
            SELECT sp.*, cts.review_status AS cur_review_status
            FROM staged_proposals sp
            JOIN clips c ON c.clip_id = sp.clip_id
            LEFT JOIN clip_topic_status cts ON cts.clip_id = sp.clip_id AND cts.topic = sp.topic
            """
        ).fetchall()
        for sr in staged_rows:
            if sr["topic"] not in TOPICS or sr["cur_review_status"] == "complete":
                conn.execute("DELETE FROM staged_proposals WHERE proposal_key = ?", (sr["proposal_key"],))
                continue
            existing_p = conn.execute(
                """
                SELECT decision, revised_payload_json, applied_at, rung_used, confidence
                FROM proposals
                WHERE proposal_key = ?
                """,
                (sr["proposal_key"],),
            ).fetchone()
            if existing_p is None:
                conn.execute(
                    """
                    INSERT INTO proposals (
                        proposal_key, clip_id, topic, scope_kind, tier, rung_used, confidence,
                        window_start_sec, window_end_sec, proposed_payload_json, signals_json,
                        decision, proposed_review_status, revised_payload_json, reason_code,
                        updated_at, applied_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sr["proposal_key"],
                        sr["clip_id"],
                        sr["topic"],
                        sr["scope_kind"],
                        sr["tier"],
                        sr["rung_used"],
                        sr["confidence"],
                        sr["window_start_sec"],
                        sr["window_end_sec"],
                        sr["proposed_payload_json"],
                        sr["signals_json"],
                        sr["decision"],
                        sr["proposed_review_status"],
                        sr["revised_payload_json"],
                        sr["reason_code"],
                        sr["updated_at"],
                        sr["applied_at"],
                    ),
                )
                promoted += 1
            elif (
                existing_p["decision"] == "pending"
                and existing_p["revised_payload_json"] is None
                and existing_p["applied_at"] is None
                and (int(sr["rung_used"]), float(sr["confidence"]))
                > (int(existing_p["rung_used"]), float(existing_p["confidence"]))
            ):
                conn.execute(
                    """
                    UPDATE proposals
                    SET scope_kind = ?, tier = ?, rung_used = ?, confidence = ?,
                        window_start_sec = ?, window_end_sec = ?,
                        proposed_payload_json = ?, signals_json = ?,
                        proposed_review_status = ?, updated_at = ?
                    WHERE proposal_key = ?
                    """,
                    (
                        sr["scope_kind"],
                        sr["tier"],
                        sr["rung_used"],
                        sr["confidence"],
                        sr["window_start_sec"],
                        sr["window_end_sec"],
                        sr["proposed_payload_json"],
                        sr["signals_json"],
                        sr["proposed_review_status"],
                        sr["updated_at"],
                        sr["proposal_key"],
                    ),
                )
                promoted += 1
            conn.execute("DELETE FROM staged_proposals WHERE proposal_key = ?", (sr["proposal_key"],))

    _migrate_legacy_music_proposals(conn, repo_root)

    return {
        "total": len(seen_ids),
        "updated": updated,
        "unchanged": unchanged,
        "removed": removed,
        "promoted_staged": promoted,
    }


def _migrate_legacy_music_proposals(conn: sqlite3.Connection, repo_root: Path) -> int:
    """
    Normalize unapplied `topic='music'` proposal rows that still carry pre-refactor `band`/`bands`
    keys or stale `bands` stubs for musicians already present in `_people/`.
    Also clears accidental `revised_payload_json` drafts that dropped a legacy `band` performer
    while keeping the identical song (when `performers` was not explicitly cleared).
    """
    rows = conn.execute(
        """
        SELECT proposal_key, scope_kind, decision, proposed_payload_json, revised_payload_json, signals_json
        FROM proposals
        WHERE topic = 'music' AND applied_at IS NULL
        """
    ).fetchall()
    if not rows:
        return 0

    needs_scan = any(
        ("band" in (r["proposed_payload_json"] or ""))
        or ("band" in (r["revised_payload_json"] or ""))
        or ("band" in (r["signals_json"] or ""))
        or ("new_stubs" in (r["proposed_payload_json"] or ""))
        or ("new_stubs" in (r["revised_payload_json"] or ""))
        or (r["scope_kind"] == "verify_empty")
        for r in rows
    )
    if not needs_scan:
        return 0

    from scripts.tagging.knowledge import load_knowledge_store
    from scripts.tagging.topics.music import normalize_music_payload, normalize_music_signals

    ks = load_knowledge_store(repo_root)
    updates: list[tuple[str, str | None, str, str, str]] = []
    for r in rows:
        old_prop = json.loads(r["proposed_payload_json"] or "{}")
        old_sig = json.loads(r["signals_json"] or "{}")
        old_rev_raw = r["revised_payload_json"]
        old_rev = json.loads(old_rev_raw) if old_rev_raw else None

        norm_prop = normalize_music_payload(old_prop, ks)
        norm_sig = normalize_music_signals(old_sig, ks)

        new_rev_raw = old_rev_raw
        eff_payload = norm_prop
        if old_rev is not None:
            orig_prop_g = old_prop.get("global") if isinstance(old_prop.get("global"), dict) else {}
            old_rev_g = old_rev.get("global") if isinstance(old_rev.get("global"), dict) else {}
            norm_prop_g = norm_prop.get("global") if isinstance(norm_prop.get("global"), dict) else {}
            dropped_hidden_legacy_band = (
                r["decision"] == "pending"
                and ("band" in orig_prop_g or "bands" in orig_prop_g)
                and "performers" not in old_rev_g
                and not old_rev.get("segments")
                and old_rev_g.get("song") == norm_prop_g.get("song")
            )
            if dropped_hidden_legacy_band:
                new_rev_raw = None
            else:
                norm_rev = normalize_music_payload(old_rev, ks)
                eff_payload = norm_rev
                if norm_rev != old_rev:
                    new_rev_raw = json.dumps(norm_rev, ensure_ascii=False)

        new_scope = str(r["scope_kind"] or "whole_clip")
        if new_scope == "verify_empty":
            eff_segs = [
                s
                for s in (eff_payload.get("segments") or [])
                if isinstance(s, dict) and (s.get("song") or s.get("performers"))
            ]
            eff_g = eff_payload.get("global") if isinstance(eff_payload.get("global"), dict) else {}
            if eff_segs:
                new_scope = "multi_segment" if len(eff_segs) > 1 else "segment_window"
            elif eff_g.get("song") or eff_g.get("performers"):
                new_scope = "whole_clip"

        if (
            norm_prop != old_prop
            or norm_sig != old_sig
            or new_rev_raw != old_rev_raw
            or new_scope != r["scope_kind"]
        ):
            updates.append(
                (
                    json.dumps(norm_prop, ensure_ascii=False),
                    new_rev_raw,
                    json.dumps(norm_sig, ensure_ascii=False),
                    new_scope,
                    r["proposal_key"],
                )
            )

    if updates:
        with conn:
            conn.executemany(
                """
                UPDATE proposals
                SET proposed_payload_json = ?, revised_payload_json = ?, signals_json = ?, scope_kind = ?
                WHERE proposal_key = ?
                """,
                updates,
            )
    return len(updates)


def upsert_proposal(
    conn: sqlite3.Connection,
    *,
    proposal_key: str,
    clip_id: str,
    topic: str,
    scope_kind: str,
    tier: str,
    rung_used: int,
    confidence: float,
    proposed_payload: dict[str, Any],
    signals: dict[str, Any],
    window_start_sec: float | None = None,
    window_end_sec: float | None = None,
    proposed_review_status: str = "complete",
    overwrite_reviewed: bool = False,
) -> bool:
    """
    Insert or update a proposal without clobbering existing human decisions
    ('accepted', 'revised', 'rejected', 'applied') unless overwrite_reviewed=True.
    Returns True if inserted/updated, False if skipped to protect human review state.
    """
    existing = conn.execute(
        "SELECT decision, revised_payload_json, rung_used FROM proposals WHERE proposal_key = ?",
        (proposal_key,),
    ).fetchone()
    if existing and not overwrite_reviewed:
        if existing["decision"] != "pending" or existing["revised_payload_json"] is not None:
            return False
        if int(existing["rung_used"] or 0) > int(rung_used):
            return False

    now_iso = now_utc_iso()
    conn.execute(
        """
        INSERT INTO proposals (
            proposal_key, clip_id, topic, scope_kind, tier, rung_used, confidence,
            window_start_sec, window_end_sec, proposed_payload_json, signals_json,
            decision, proposed_review_status, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
        ON CONFLICT(proposal_key) DO UPDATE SET
            scope_kind=excluded.scope_kind,
            tier=excluded.tier,
            rung_used=excluded.rung_used,
            confidence=excluded.confidence,
            window_start_sec=excluded.window_start_sec,
            window_end_sec=excluded.window_end_sec,
            proposed_payload_json=excluded.proposed_payload_json,
            signals_json=excluded.signals_json,
            proposed_review_status=excluded.proposed_review_status,
            revised_payload_json=CASE WHEN ? THEN NULL ELSE proposals.revised_payload_json END,
            decision=CASE WHEN ? THEN 'pending' ELSE proposals.decision END,
            updated_at=excluded.updated_at
        """,
        (
            proposal_key,
            clip_id,
            topic,
            scope_kind,
            tier,
            rung_used,
            round(float(confidence), 4),
            window_start_sec,
            window_end_sec,
            json.dumps(proposed_payload, ensure_ascii=False),
            json.dumps(signals, ensure_ascii=False),
            proposed_review_status,
            now_iso,
            1 if overwrite_reviewed else 0,
            1 if overwrite_reviewed else 0,
        ),
    )
    return True


def get_status_dashboard(
    conn: sqlite3.Connection,
    *,
    event_id: str | None = None,
    topic_filter: str | None = None,
) -> dict[str, Any]:
    """Aggregate multi-topic review_status and proposal progress across the workspace."""
    where_ev = "WHERE c.event_id = ?" if event_id else ""
    params_ev: tuple[Any, ...] = (event_id,) if event_id else ()

    total_clips = conn.execute(f"SELECT COUNT(*) AS cnt FROM clips c {where_ev}", params_ev).fetchone()["cnt"]
    yt_clips = conn.execute(
        f"SELECT COUNT(*) AS cnt FROM clips c {where_ev + (' AND' if where_ev else 'WHERE')} c.youtube_id IS NOT NULL",
        params_ev,
    ).fetchone()["cnt"]

    scopes: dict[str, int] = {}
    for row in conn.execute(
        f"SELECT structural_scope, COUNT(*) AS cnt FROM clips c {where_ev} GROUP BY structural_scope",
        params_ev,
    ):
        scopes[row["structural_scope"]] = row["cnt"]

    topics_to_show = [topic_filter] if (topic_filter and topic_filter in TOPICS) else list(TOPICS)
    topic_rows: list[dict[str, Any]] = []

    for topic in topics_to_show:
        t_params = params_ev + (topic,)
        join_where = f"{where_ev} {'AND' if where_ev else 'WHERE'} cts.topic = ?"
        rs_counts = {"complete": 0, "partial": 0, "unreviewed": 0}
        tagged_any = 0
        for r in conn.execute(
            f"""
            SELECT cts.review_status,
                   COUNT(*) AS cnt,
                   SUM(CASE WHEN cts.whole_clip_tags_json != '[]' OR cts.segment_tag_count > 0 THEN 1 ELSE 0 END) AS with_tags
            FROM clips c
            JOIN clip_topic_status cts ON cts.clip_id = c.clip_id
            {join_where}
            GROUP BY cts.review_status
            """,
            t_params,
        ):
            rs_counts[r["review_status"]] = r["cnt"]
            tagged_any += int(r["with_tags"] or 0)

        p_where = f"{where_ev} {'AND' if where_ev else 'WHERE'} p.topic = ?"
        prop_counts = {"pending": 0, "approved_unapplied": 0, "rejected": 0, "applied": 0}
        for r in conn.execute(
            f"""
            SELECT p.decision, COUNT(*) AS cnt
            FROM proposals p
            JOIN clips c ON c.clip_id = p.clip_id
            {p_where}
            GROUP BY p.decision
            """,
            t_params,
        ):
            dec = r["decision"]
            if dec == "pending":
                prop_counts["pending"] = r["cnt"]
            elif dec in ("accepted", "revised"):
                prop_counts["approved_unapplied"] += r["cnt"]
            elif dec == "rejected":
                prop_counts["rejected"] = r["cnt"]
            elif dec == "applied":
                prop_counts["applied"] = r["cnt"]

        topic_rows.append(
            {
                "topic": topic,
                "complete": rs_counts["complete"],
                "partial": rs_counts["partial"],
                "unreviewed": rs_counts["unreviewed"],
                "clips_with_tags": tagged_any,
                "pending_proposals": prop_counts["pending"],
                "approved_unapplied": prop_counts["approved_unapplied"],
            }
        )

    return {
        "event_id": event_id,
        "total_clips": total_clips,
        "youtube_clips": yt_clips,
        "structural_scopes": scopes,
        "topics": topic_rows,
    }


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
    Optionally resolve a Netscape-format YouTube cookies.txt path for server-side yt-dlp calls.
    Never fails if the file is missing or unreadable—returns `None` so callers proceed without cookies:
    1. Explicit `--cookies PATH` (used if readable file exists; otherwise returns `None`)
    2. `YT_COOKIES_FILE` env var (used if readable file exists)
    3. `~/yt-cookies.txt` default (used when `use_default=True` and readable file exists)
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


def find_yt_dlp_binary(repo_root: Path = REPO_ROOT) -> str | None:
    """Locate `yt-dlp` on PATH or in standard workspace/user virtual environments."""
    direct = shutil.which("yt-dlp")
    if direct:
        return direct
    candidates = (
        repo_root / ".venv" / "bin" / "yt-dlp",
        repo_root.parent / "lcvenv" / "bin" / "yt-dlp",
        Path.home() / ".local" / "bin" / "yt-dlp",
    )
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _run_yt_description_once(
    url: str,
    *,
    active_cookies: Path | None,
    repo_root: Path,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        import yt_dlp  # type: ignore

        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
        }
        if active_cookies is not None:
            opts["cookiefile"] = str(active_cookies)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False) or {}
        except Exception as exc:
            return None, str(exc)
    except ImportError:
        yt_bin = find_yt_dlp_binary(repo_root)
        if not yt_bin:
            return None, "missing_yt_dlp"
        cmd = [yt_bin, "--dump-single-json", "--skip-download", "--no-playlist"]
        if active_cookies is not None:
            cmd.extend(["--cookies", str(active_cookies)])
        cmd.append(url)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=35,
                check=False,
            )
        except Exception as exc:
            return None, str(exc)
        if proc.returncode != 0 or not proc.stdout.strip():
            err_line = ((proc.stderr or "").strip().splitlines() or ["yt-dlp failed"])[-1]
            return None, err_line
        try:
            info = json.loads(proc.stdout)
        except Exception as exc:
            return None, str(exc)

    return (
        {
            "description": str((info or {}).get("description") or "").strip(),
            "duration_sec": (info or {}).get("duration"),
            "channel": str((info or {}).get("channel") or (info or {}).get("uploader") or "").strip(),
            "chapters": (info or {}).get("chapters") or [],
        },
        None,
    )


def upsert_yt_metadata_batch(
    conn: sqlite3.Connection,
    entries: Sequence[dict[str, Any]],
) -> int:
    """
    Persist fetched YouTube descriptions/channels/durations/chapters into `yt_metadata`
    without overwriting existing richer cached fields with empty defaults.
    """
    now_iso = now_utc_iso()
    written = 0
    with conn:
        for entry in entries:
            yt_id = str(entry.get("youtube_id") or "").strip()
            if not yt_id:
                continue
            if not entry.get("has_yt_metadata") and "description" not in entry:
                continue
            desc = str(entry.get("description") or "").strip()
            raw_dur = entry.get("duration_sec")
            dur: float | None = float(raw_dur) if raw_dur is not None else None
            channel = str(entry.get("channel") or "").strip()
            chapters = entry.get("chapters")
            chapters_json = json.dumps(chapters if isinstance(chapters, list) else [])
            conn.execute(
                """
                INSERT INTO yt_metadata (
                    youtube_id, description, duration_sec, channel, chapters_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(youtube_id) DO UPDATE SET
                    description = CASE
                        WHEN excluded.description != '' OR yt_metadata.description = '' THEN excluded.description
                        ELSE yt_metadata.description
                    END,
                    duration_sec = COALESCE(excluded.duration_sec, yt_metadata.duration_sec),
                    channel = CASE
                        WHEN excluded.channel != '' THEN excluded.channel
                        ELSE yt_metadata.channel
                    END,
                    chapters_json = CASE
                        WHEN excluded.chapters_json != '[]' THEN excluded.chapters_json
                        ELSE yt_metadata.chapters_json
                    END,
                    fetched_at = excluded.fetched_at
                """,
                (yt_id, desc, dur, channel, chapters_json, now_iso),
            )
            written += 1
    return written


def fetch_yt_description(
    youtube_id: str,
    *,
    cookies_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
    youtube_api_key: str | None = None,
    use_youtube_api: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    """
    Fetch YouTube description, duration, channel, and chapters.
    Prefers official YouTube Data API v3 (`YOUTUBE_API_KEY` or `youtube_api_key`) when configured,
    falling back to `yt_dlp` (using `cookies_path` opportunistically if present).
    """
    if use_youtube_api:
        eff_key = resolve_youtube_api_key(youtube_api_key)
        if eff_key:
            try:
                batch = fetch_youtube_videos_batch([youtube_id], eff_key)
                item = batch.get(youtube_id)
                if item is None:
                    return None, "Video unavailable or private (not returned by YouTube Data API v3)"
                return (
                    {
                        "description": item["description"],
                        "duration_sec": item["duration_sec"],
                        "channel": item["channel"],
                        "chapters": item["chapters"],
                    },
                    None,
                )
            except YouTubeApiError:
                pass

    url = f"https://www.youtube.com/watch?v={youtube_id}"
    active_cookies = cookies_path if _is_usable_cookies_file(cookies_path) else None
    info, err = _run_yt_description_once(url, active_cookies=active_cookies, repo_root=repo_root)
    if (
        info is None
        and active_cookies is not None
        and err != "missing_yt_dlp"
        and not is_youtube_rate_limit_error(err or "")
    ):
        # Retry unauthenticated only if cookies file was stale/malformed — NEVER double-hit on a bot/429 block!
        info, err = _run_yt_description_once(url, active_cookies=None, repo_root=repo_root)
    return info, err


def merge_workspace_into_target(
    source_db_path: Path,
    target_db_path: Path,
    *,
    event_id: str | None = None,
    topic: str | None = None,
    dry_run: bool = False,
) -> dict[str, int]:
    """
    Merge `yt_metadata`, `gemini_cache`, and unapplied `proposals`/`staged_proposals` from
    `source_db_path` (e.g. a feature worktree) into `target_db_path` (e.g. the default checkout).

    - Never overwrites reviewed/edited/applied decisions in `target_db_path`.
    - Proposals whose `clip_id` already exists in `target_db_path.clips` go straight into `proposals`.
    - Proposals whose `clip_id` is not yet checked out on the target land in `staged_proposals`
      so they survive `sync_workspace()` and auto-promote once those `_clips/*.md` files arrive.
    """
    src_resolved = source_db_path.resolve()
    dst_resolved = target_db_path.resolve()
    if src_resolved == dst_resolved:
        raise ValueError("Source and target workspace databases must be different files.")
    if not src_resolved.is_file():
        raise FileNotFoundError(f"Source workspace database not found: {src_resolved}")

    src = open_workspace_db(src_resolved) if not dry_run else sqlite3.connect(f"file:{src_resolved}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    dst_exists = dst_resolved.is_file()
    if dry_run:
        if dst_exists:
            dst = sqlite3.connect(f"file:{dst_resolved}?mode=ro", uri=True)
            dst.row_factory = sqlite3.Row
        else:
            dst = None
    else:
        dst = open_workspace_db(dst_resolved)

    stats = {
        "yt_metadata_merged": 0,
        "gemini_cache_merged": 0,
        "live_proposals_merged": 0,
        "staged_proposals_queued": 0,
        "preserved_existing_reviews": 0,
        "skipped_already_complete": 0,
    }

    def _table_exists(conn: sqlite3.Connection | None, name: str) -> bool:
        if conn is None:
            return False
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (name,),
        ).fetchone()
        return row is not None

    try:
        # 1. yt_metadata
        src_yt_rows = src.execute("SELECT * FROM yt_metadata").fetchall() if _table_exists(src, "yt_metadata") else []
        dst_yt: dict[str, tuple[str, float | None, str, str]] = {}
        if _table_exists(dst, "yt_metadata"):
            for r in dst.execute("SELECT youtube_id, description, duration_sec, channel, chapters_json FROM yt_metadata"):
                dst_yt[r["youtube_id"]] = (
                    str(r["description"] or ""),
                    r["duration_sec"],
                    str(r["channel"] or ""),
                    str(r["chapters_json"] or "[]"),
                )
        yt_to_write: list[tuple[Any, ...]] = []
        for r in src_yt_rows:
            yt_id = str(r["youtube_id"] or "").strip()
            if not yt_id:
                continue
            s_desc = str(r["description"] or "")
            s_dur = r["duration_sec"]
            s_ch = str(r["channel"] or "")
            s_chap = str(r["chapters_json"] or "[]")
            prev = dst_yt.get(yt_id)
            if prev is None:
                stats["yt_metadata_merged"] += 1
                yt_to_write.append((yt_id, s_desc, s_dur, s_ch, s_chap, r["fetched_at"]))
            else:
                p_desc, p_dur, p_ch, p_chap = prev
                n_desc = s_desc if len(s_desc) > len(p_desc) else p_desc
                n_dur = p_dur if p_dur is not None else s_dur
                n_ch = p_ch if p_ch else s_ch
                n_chap = s_chap if (p_chap == "[]" and s_chap != "[]") else p_chap
                if (n_desc, n_dur, n_ch, n_chap) != prev:
                    stats["yt_metadata_merged"] += 1
                    yt_to_write.append((yt_id, n_desc, n_dur, n_ch, n_chap, r["fetched_at"]))

        # 2. gemini_cache
        src_gem_rows = src.execute("SELECT * FROM gemini_cache").fetchall() if _table_exists(src, "gemini_cache") else []
        dst_gem_keys: set[str] = set()
        if _table_exists(dst, "gemini_cache"):
            dst_gem_keys = {str(r["cache_key"]) for r in dst.execute("SELECT cache_key FROM gemini_cache")}
        gem_to_write: list[tuple[Any, ...]] = []
        for r in src_gem_rows:
            ck = str(r["cache_key"])
            if ck not in dst_gem_keys:
                stats["gemini_cache_merged"] += 1
                gem_to_write.append(
                    (
                        ck,
                        r["clip_id"],
                        r["topic"],
                        r["rung"],
                        r["model"],
                        r["response_json"],
                        r["tokens_used"],
                        r["created_at"],
                    )
                )

        # 3. Unapplied proposals + staged_proposals
        def _collect_source_proposals(table_name: str, join_clips_for_event: bool) -> list[dict[str, Any]]:
            if not _table_exists(src, table_name):
                return []
            clauses = ["p.applied_at IS NULL", "p.decision != 'applied'"]
            params: list[Any] = []
            if topic:
                clauses.append("p.topic = ?")
                params.append(topic)
            if event_id:
                if join_clips_for_event:
                    clauses.append("c.event_id = ?")
                    params.append(event_id)
                else:
                    clauses.append("p.clip_id LIKE ?")
                    params.append(f"{event_id}_%")
            join_sql = "LEFT JOIN clips c ON c.clip_id = p.clip_id" if join_clips_for_event else ""
            sql = f"SELECT p.* FROM {table_name} p {join_sql} WHERE {' AND '.join(clauses)}"
            return [dict(row) for row in src.execute(sql, params).fetchall()]

        src_props_by_key: dict[str, dict[str, Any]] = {}
        for item in _collect_source_proposals("staged_proposals", False):
            src_props_by_key[item["proposal_key"]] = item
        for item in _collect_source_proposals("proposals", True):
            src_props_by_key[item["proposal_key"]] = item

        dst_clips: set[str] = set()
        if _table_exists(dst, "clips"):
            dst_clips = {str(r["clip_id"]) for r in dst.execute("SELECT clip_id FROM clips")}
        dst_complete: set[tuple[str, str]] = set()
        if _table_exists(dst, "clip_topic_status"):
            dst_complete = {
                (str(r["clip_id"]), str(r["topic"]))
                for r in dst.execute(
                    "SELECT clip_id, topic FROM clip_topic_status WHERE review_status = 'complete'"
                )
            }
        dst_live: dict[str, sqlite3.Row] = {}
        if _table_exists(dst, "proposals"):
            dst_live = {
                str(r["proposal_key"]): r
                for r in dst.execute(
                    "SELECT proposal_key, decision, revised_payload_json, applied_at, rung_used, confidence FROM proposals"
                )
            }
        dst_staged: dict[str, sqlite3.Row] = {}
        if _table_exists(dst, "staged_proposals"):
            dst_staged = {
                str(r["proposal_key"]): r
                for r in dst.execute(
                    "SELECT proposal_key, decision, revised_payload_json, applied_at, rung_used, confidence FROM staged_proposals"
                )
            }

        live_writes: list[dict[str, Any]] = []
        staged_writes: list[dict[str, Any]] = []
        for pk, sp in src_props_by_key.items():
            cid = str(sp["clip_id"])
            top = str(sp["topic"])
            if (cid, top) in dst_complete:
                stats["skipped_already_complete"] += 1
                continue

            if cid in dst_clips:
                prev = dst_live.get(pk)
                if prev is not None:
                    if (
                        prev["decision"] != "pending"
                        or prev["revised_payload_json"] is not None
                        or prev["applied_at"] is not None
                    ):
                        stats["preserved_existing_reviews"] += 1
                        continue
                    if (int(sp["rung_used"]), float(sp["confidence"])) < (
                        int(prev["rung_used"]),
                        float(prev["confidence"]),
                    ):
                        stats["preserved_existing_reviews"] += 1
                        continue
                live_writes.append(sp)
                stats["live_proposals_merged"] += 1
            else:
                prev_st = dst_staged.get(pk)
                if prev_st is not None:
                    if (
                        prev_st["decision"] != "pending"
                        or prev_st["revised_payload_json"] is not None
                        or prev_st["applied_at"] is not None
                    ):
                        stats["preserved_existing_reviews"] += 1
                        continue
                    if (int(sp["rung_used"]), float(sp["confidence"])) < (
                        int(prev_st["rung_used"]),
                        float(prev_st["confidence"]),
                    ):
                        stats["preserved_existing_reviews"] += 1
                        continue
                staged_writes.append(sp)
                stats["staged_proposals_queued"] += 1

        if not dry_run and dst is not None:
            with dst:
                if yt_to_write:
                    dst.executemany(
                        """
                        INSERT OR REPLACE INTO yt_metadata (
                            youtube_id, description, duration_sec, channel, chapters_json, fetched_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        yt_to_write,
                    )
                if gem_to_write:
                    dst.executemany(
                        """
                        INSERT OR IGNORE INTO gemini_cache (
                            cache_key, clip_id, topic, rung, model, response_json, tokens_used, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        gem_to_write,
                    )
                for sp in live_writes:
                    dst.execute(
                        """
                        INSERT OR REPLACE INTO proposals (
                            proposal_key, clip_id, topic, scope_kind, tier, rung_used, confidence,
                            window_start_sec, window_end_sec, proposed_payload_json, signals_json,
                            decision, proposed_review_status, revised_payload_json, reason_code,
                            updated_at, applied_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sp["proposal_key"],
                            sp["clip_id"],
                            sp["topic"],
                            sp["scope_kind"],
                            sp["tier"],
                            sp["rung_used"],
                            sp["confidence"],
                            sp["window_start_sec"],
                            sp["window_end_sec"],
                            sp["proposed_payload_json"],
                            sp["signals_json"],
                            sp["decision"],
                            sp["proposed_review_status"],
                            sp["revised_payload_json"],
                            sp["reason_code"],
                            sp["updated_at"],
                            None,
                        ),
                    )
                for sp in staged_writes:
                    dst.execute(
                        """
                        INSERT OR REPLACE INTO staged_proposals (
                            proposal_key, clip_id, topic, scope_kind, tier, rung_used, confidence,
                            window_start_sec, window_end_sec, proposed_payload_json, signals_json,
                            decision, proposed_review_status, revised_payload_json, reason_code,
                            updated_at, applied_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sp["proposal_key"],
                            sp["clip_id"],
                            sp["topic"],
                            sp["scope_kind"],
                            sp["tier"],
                            sp["rung_used"],
                            sp["confidence"],
                            sp["window_start_sec"],
                            sp["window_end_sec"],
                            sp["proposed_payload_json"],
                            sp["signals_json"],
                            sp["decision"],
                            sp["proposed_review_status"],
                            sp["revised_payload_json"],
                            sp["reason_code"],
                            sp["updated_at"],
                            None,
                        ),
                    )
    finally:
        src.close()
        if dst is not None:
            dst.close()

    return stats
