"""Topic proposer registry and shared ProposalDraft container."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import sqlite3
from typing import Any

from scripts.tagging import REPO_ROOT, TOPICS
from scripts.tagging.db import upsert_proposal
from scripts.tagging.gemini import GeminiValidator
from scripts.tagging.knowledge import KnowledgeStore


@dataclass
class ProposalDraft:
    proposal_key: str
    clip_id: str
    topic: str
    scope_kind: str  # "whole_clip" | "segment_window" | "multi_segment" | "verify_empty"
    tier: str  # "high_confidence" | "partnership_inferred" | "gemini_verified" | "needs_escalation"
    rung_used: int
    confidence: float
    proposed_payload: dict[str, Any]
    signals: dict[str, Any] = field(default_factory=dict)
    window_start_sec: float | None = None
    window_end_sec: float | None = None
    proposed_review_status: str = "complete"


def format_mmss(seconds: float | int) -> str:
    sec_i = max(0, int(round(float(seconds))))
    hrs, rem = divmod(sec_i, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins}:{secs:02d}"


def run_proposer_for_topic(
    conn: sqlite3.Connection,
    ks: KnowledgeStore,
    *,
    topic: str,
    repo_root: Path = REPO_ROOT,
    event_id: str | None = None,
    scope_filter: str | None = None,
    include_partial: bool = False,
    escalate: str = "none",  # "none" | "web" | "decisions" | "video"
    gemini: GeminiValidator | None = None,
    model: str = "gemini-4-hydrogen",
    limit: int = 0,
    overwrite_reviewed: bool = False,
) -> dict[str, Any]:
    """Execute the topic-specific proposer idempotently across eligible clips in SQLite."""
    if topic not in TOPICS:
        raise ValueError(f"Unsupported topic {topic!r} (expected one of {', '.join(TOPICS)}).")

    from scripts.tagging.topics.aerials import propose_aerials_for_clip
    from scripts.tagging.topics.catalog_topic import propose_catalog_topic_for_clip
    from scripts.tagging.topics.music import propose_music_for_clip
    from scripts.tagging.topics.people import bootstrap_archive_people, propose_people_for_clip

    if topic == "people":
        # Prune any legacy pending `verify_empty` team proposals so team performances stay deferred/untagged
        with conn:
            conn.execute(
                "DELETE FROM proposals WHERE topic = 'people' AND decision = 'pending' AND scope_kind = 'verify_empty'"
            )
        all_rows = conn.execute("SELECT clip_id, title, event_id FROM clips").fetchall()
        bootstrap_archive_people([dict(r) for r in all_rows], ks)

    allowed_statuses = ("unreviewed", "partial") if include_partial else ("unreviewed",)
    placeholders = ",".join("?" for _ in allowed_statuses)
    sql = f"""
        SELECT c.*, cts.review_status, cts.whole_clip_tags_json, cts.segment_tag_count,
               COALESCE(ym.description, '') AS yt_description
        FROM clips c
        JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = ?
        LEFT JOIN yt_metadata ym ON ym.youtube_id = c.youtube_id
        WHERE cts.review_status IN ({placeholders})
    """
    params: list[Any] = [topic, *allowed_statuses]
    if event_id:
        sql += " AND c.event_id = ?"
        params.append(event_id)
    if scope_filter:
        sql += " AND c.structural_scope = ?"
        params.append(scope_filter)
    sql += " ORDER BY c.clip_id"

    candidates = [dict(r) for r in conn.execute(sql, params).fetchall()]
    written = 0
    skipped_existing_review = 0
    tier_counts: dict[str, int] = {}
    clips_processed = 0

    for clip_row in candidates:
        # Skip clips that already have existing tags in frontmatter when only scanning unreviewed clips
        has_existing_tags = (clip_row["whole_clip_tags_json"] != "[]") or (int(clip_row["segment_tag_count"]) > 0)
        if has_existing_tags and not include_partial:
            continue

        if topic == "people":
            drafts = propose_people_for_clip(
                clip_row,
                ks,
                repo_root=repo_root,
                escalate=escalate,
                gemini=gemini,
                model=model,
            )
        elif topic == "aerials":
            drafts = propose_aerials_for_clip(
                clip_row,
                ks,
                repo_root=repo_root,
                escalate=escalate,
                gemini=gemini,
                model=model,
            )
        elif topic == "music":
            drafts = propose_music_for_clip(
                clip_row,
                ks,
                repo_root=repo_root,
                escalate=escalate,
                gemini=gemini,
                model=model,
            )
        else:
            drafts = propose_catalog_topic_for_clip(
                clip_row,
                ks,
                topic=topic,
                repo_root=repo_root,
                escalate=escalate,
                gemini=gemini,
                model=model,
            )

        if not drafts:
            if topic == "people":
                with conn:
                    conn.execute(
                        """
                        DELETE FROM proposals
                        WHERE clip_id = ? AND topic = 'people'
                          AND decision = 'pending' AND revised_payload_json IS NULL
                        """,
                        (clip_row["clip_id"],),
                    )
            continue

        clips_processed += 1
        with conn:
            for d in drafts:
                did_write = upsert_proposal(
                    conn,
                    proposal_key=d.proposal_key,
                    clip_id=d.clip_id,
                    topic=d.topic,
                    scope_kind=d.scope_kind,
                    tier=d.tier,
                    rung_used=d.rung_used,
                    confidence=d.confidence,
                    proposed_payload=d.proposed_payload,
                    signals=d.signals,
                    window_start_sec=d.window_start_sec,
                    window_end_sec=d.window_end_sec,
                    proposed_review_status=d.proposed_review_status,
                    overwrite_reviewed=overwrite_reviewed,
                )
                if did_write:
                    written += 1
                    tier_counts[d.tier] = tier_counts.get(d.tier, 0) + 1
                else:
                    skipped_existing_review += 1

        if limit > 0 and clips_processed >= limit:
            break

    return {
        "topic": topic,
        "clips_processed": clips_processed,
        "proposals_written": written,
        "skipped_already_reviewed": skipped_existing_review,
        "tier_counts": tier_counts,
    }
