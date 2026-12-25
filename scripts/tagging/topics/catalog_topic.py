"""Catalog-driven topic proposer for jazz, routines, historical_clips, and events."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from scripts.tagging import TOPIC_META
from scripts.tagging.db import resolve_backup_media_path
from scripts.tagging.gemini import GeminiValidator
from scripts.tagging.knowledge import KnowledgeStore, normalize_ascii, slugify_id
from scripts.tagging.topics import ProposalDraft, format_mmss


def propose_catalog_topic_for_clip(
    clip_row: dict[str, Any],
    ks: KnowledgeStore,
    *,
    topic: str,
    repo_root: Path,
    escalate: str = "none",
    gemini: GeminiValidator | None = None,
    model: str = "gemini-4-hydrogen",
) -> list[ProposalDraft]:
    """Match catalog entries in title/description (Rung 1) or escalate to topic-scoped Gemini video pass (Rung 3)."""
    clip_id = clip_row["clip_id"]
    title = clip_row["title"]
    desc = clip_row.get("yt_description") or ""
    catalog = ks.catalog.get(topic) or {}
    if not catalog:
        return []

    default_mode = TOPIC_META.get(topic, {}).get("default_mode", "whole_clip")
    norm_haystack = f" {normalize_ascii(title)} {normalize_ascii(desc[:400])} "

    matched_ids: list[str] = []
    for item_id, meta in sorted(catalog.items()):
        phrases = {
            normalize_ascii(meta["title"]),
            normalize_ascii(item_id.replace("_", " ").replace("-", " ")),
        }
        # Strip leading "the " for routines like "The Shim Sham" / "The Big Apple"
        for p in list(phrases):
            if p.startswith("the ") and len(p) > 8:
                phrases.add(p[4:])
        for ph in phrases:
            if len(ph) >= 4 and re.search(rf"\b{re.escape(ph)}\b", norm_haystack):
                matched_ids.append(item_id)
                break

    if escalate != "video":
        if not matched_ids:
            return []
        global_block = {"event": matched_ids[0]} if topic == "events" else {topic: matched_ids}
        return [
            ProposalDraft(
                proposal_key=f"{clip_id}:{topic}:whole",
                clip_id=clip_id,
                topic=topic,
                scope_kind="whole_clip",
                tier="high_confidence",
                rung_used=1,
                confidence=0.92,
                proposed_payload={
                    "global": global_block,
                    "review_status": {topic: "complete"},
                },
                signals={"resolution_method": "catalog_title_match", "matched_ids": matched_ids},
                proposed_review_status="complete",
            )
        ]

    if gemini is None:
        raise ValueError("GeminiValidator is required for --escalate video.")

    local_vid = resolve_backup_media_path(clip_row.get("local_backup_relpath"), repo_root=repo_root)
    cat_json = json.dumps(
        [{"id": k, "title": v["title"], "hint": v["body_excerpt"]} for k, v in sorted(catalog.items())],
        ensure_ascii=False,
    )
    rules = ks.topic_rules.get(topic) or {}
    rules_notes = "\n".join(
        f"- Avoid confusing `{c['confused_from']}` with `{c['corrected_to']}`"
        for c in (rules.get("confusion_pairs") or [])
        if c.get("confused_from") and c.get("corrected_to")
    )

    res = gemini.detect_catalog_topic_in_video(
        clip_id=clip_id,
        topic=topic,
        default_mode=default_mode,
        youtube_id=clip_row.get("youtube_id"),
        local_video_path=local_vid,
        title=title,
        description=desc,
        catalog_json=cat_json,
        rules_notes=rules_notes,
        model=model,
    )

    sep = ks.sep_for_topic(topic)
    whole_ids = [slugify_id(x, sep) for x in (res.get("whole_clip_ids") or []) if slugify_id(x, sep) in catalog]
    segs_raw = res.get("segments") or []

    drafts: list[ProposalDraft] = []
    for idx, seg in enumerate(segs_raw, 1):
        tid = slugify_id(str(seg.get("tag_id") or ""), sep)
        if tid not in catalog:
            continue
        st_s = max(0.0, float(seg.get("start_sec") or 0.0))
        et_s = max(st_s + 2.0, float(seg.get("end_sec") or (st_s + 4.0)))
        conf = float(seg.get("confidence") or 0.75)
        drafts.append(
            ProposalDraft(
                proposal_key=f"{clip_id}:{topic}:w{idx}",
                clip_id=clip_id,
                topic=topic,
                scope_kind="segment_window",
                tier="gemini_verified" if conf >= 0.80 else "needs_escalation",
                rung_used=3,
                confidence=conf,
                window_start_sec=round(st_s, 1),
                window_end_sec=round(et_s, 1),
                proposed_payload={
                    "segments": [
                        {
                            "id": slugify_id(f"{tid}_{idx}", "_"),
                            "start_time": format_mmss(st_s),
                            "end_time": format_mmss(et_s),
                            topic: [tid],
                        }
                    ],
                    "review_status": {topic: "complete"},
                },
                signals={"visual_cue": str(seg.get("visual_cue") or ""), "evidence": str(res.get("evidence") or "")},
                proposed_review_status="complete",
            )
        )

    if not drafts and whole_ids:
        global_block = {"event": whole_ids[0]} if topic == "events" else {topic: whole_ids}
        drafts.append(
            ProposalDraft(
                proposal_key=f"{clip_id}:{topic}:whole",
                clip_id=clip_id,
                topic=topic,
                scope_kind="whole_clip",
                tier="gemini_verified",
                rung_used=3,
                confidence=float(res.get("confidence") or 0.85),
                proposed_payload={"global": global_block, "review_status": {topic: "complete"}},
                signals={"evidence": str(res.get("evidence") or "")},
                proposed_review_status="complete",
            )
        )
    elif not drafts:
        drafts.append(
            ProposalDraft(
                proposal_key=f"{clip_id}:{topic}:empty",
                clip_id=clip_id,
                topic=topic,
                scope_kind="verify_empty",
                tier="gemini_verified",
                rung_used=3,
                confidence=0.88,
                proposed_payload={"review_status": {topic: "complete"}},
                signals={"evidence": str(res.get("evidence") or ""), "resolution_method": "video_scan_none"},
                proposed_review_status="complete",
            )
        )

    return drafts
