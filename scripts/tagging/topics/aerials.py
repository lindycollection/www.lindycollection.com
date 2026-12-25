"""Aerials topic proposer (metadata/division heuristic -> gemini-decision-1 -> 2 FPS locator -> 6 FPS classifier)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from scripts.tagging.db import resolve_backup_media_path
from scripts.tagging.gemini import GeminiValidator
from scripts.tagging.knowledge import KnowledgeStore, slugify_id
from scripts.tagging.topics import ProposalDraft, format_mmss

STRICT_NO_AERIALS_DIV_RE = re.compile(
    r"\b(novice|pro[- ]?am\s+strictly|jack\s*&\s*jill|j\s*&\s*j|mix\s*&\s*match\s+prelim)\b",
    re.IGNORECASE,
)


def _aerial_prompt_rules(ks: KnowledgeStore) -> tuple[str, str, str]:
    cat_list = [
        {"id": aid, "title": meta["title"], "hint": meta["body_excerpt"]}
        for aid, meta in sorted((ks.catalog.get("aerials") or {}).items())
    ]
    rules = ks.topic_rules.get("aerials") or {}
    conf_lines = [
        f"- Avoid confusing `{c['confused_from']}` with `{c['corrected_to']}`"
        + (f" ({c['note']})" if c.get("note") else "")
        for c in (rules.get("confusion_pairs") or [])[-20:]
        if c.get("confused_from") and c.get("corrected_to")
    ]
    fp_lines = [
        f"- Exclude false positive `{f['code']}`" + (f": {f['note']}" if f.get("note") else "")
        for f in (rules.get("false_positive_exclusions") or [])[-20:]
        if f.get("code")
    ]
    return json.dumps(cat_list, ensure_ascii=False), "\n".join(conf_lines), "\n".join(fp_lines)


def propose_aerials_for_clip(
    clip_row: dict[str, Any],
    ks: KnowledgeStore,
    *,
    repo_root: Path,
    escalate: str = "none",
    gemini: GeminiValidator | None = None,
    model: str = "gemini-4-hydrogen",
) -> list[ProposalDraft]:
    """Generate Aerials proposals (either verified-0-aerials or timestamped aerial segment windows)."""
    clip_id = clip_row["clip_id"]
    title = clip_row["title"]
    yt_id = clip_row.get("youtube_id")
    local_vid = resolve_backup_media_path(clip_row.get("local_backup_relpath"), repo_root=repo_root)
    has_local = bool(local_vid and local_vid.is_file())
    if not yt_id and not has_local:
        return []

    # 1. Explicit catalog aerial name mentioned in clip title (Rung 1 deterministic check)
    title_slug_dash = slugify_id(title, "-")
    known_aerials = ks.catalog.get("aerials") or {}
    mentioned_in_title = [aid for aid in sorted(known_aerials) if len(aid) >= 5 and aid in title_slug_dash]

    if escalate == "none":
        if STRICT_NO_AERIALS_DIV_RE.search(title) and not mentioned_in_title:
            return [
                ProposalDraft(
                    proposal_key=f"{clip_id}:aerials:empty",
                    clip_id=clip_id,
                    topic="aerials",
                    scope_kind="verify_empty",
                    tier="partnership_inferred",
                    rung_used=1,
                    confidence=0.80,
                    proposed_payload={"review_status": {"aerials": "complete"}},
                    signals={"resolution_method": "no_aerials_division_rule"},
                    proposed_review_status="complete",
                )
            ]
        if mentioned_in_title:
            return [
                ProposalDraft(
                    proposal_key=f"{clip_id}:aerials:title_hint",
                    clip_id=clip_id,
                    topic="aerials",
                    scope_kind="whole_clip",
                    tier="needs_escalation",
                    rung_used=1,
                    confidence=0.72,
                    proposed_payload={"global": {"aerials": mentioned_in_title}, "review_status": {"aerials": "partial"}},
                    signals={"resolution_method": "aerial_named_in_title", "candidate_options": mentioned_in_title},
                    proposed_review_status="partial",
                )
            ]
        return []

    if gemini is None:
        raise ValueError("GeminiValidator is required when --escalate is 'decisions' or 'video'.")

    p_aerial = clip_row.get("p_has_aerials")

    # Only run `gemini-decision-1` (which requires a Files API URI) when explicitly requested via `--escalate decisions`,
    # when no YouTube URL exists, or when `./backup/` already has a fresh (<46h) uploaded Files API URI cached in SQLite—
    # avoiding multi-hundred-MB local uploads when `--escalate video` can pass the public YouTube URL directly.
    should_run_decisions = has_local and (
        escalate == "decisions" or not yt_id or gemini.has_cached_uploaded_file_uri(local_vid)
    )
    if p_aerial is None and should_run_decisions:
        assert local_vid is not None
        dec = gemini.check_clip_decisions(
            clip_id=clip_id,
            local_video_path=local_vid,
            title=title,
            candidate_names=[],
        )
        p_aerial = dec["p_has_aerials"]

    if escalate == "decisions":
        if p_aerial is not None and p_aerial < 0.18:
            return [
                ProposalDraft(
                    proposal_key=f"{clip_id}:aerials:empty",
                    clip_id=clip_id,
                    topic="aerials",
                    scope_kind="verify_empty",
                    tier="gemini_verified",
                    rung_used=2,
                    confidence=round(1.0 - float(p_aerial), 3),
                    proposed_payload={"review_status": {"aerials": "complete"}},
                    signals={"p_has_aerials": p_aerial, "resolution_method": "decisions_zero_aerials"},
                    proposed_review_status="complete",
                )
            ]
        return []

    # Full Stage 2 coarse-to-fine video pass (--escalate video)
    if p_aerial is not None and p_aerial < 0.12:
        return [
            ProposalDraft(
                proposal_key=f"{clip_id}:aerials:empty",
                clip_id=clip_id,
                topic="aerials",
                scope_kind="verify_empty",
                tier="gemini_verified",
                rung_used=2,
                confidence=round(1.0 - float(p_aerial), 3),
                proposed_payload={"review_status": {"aerials": "complete"}},
                signals={"p_has_aerials": p_aerial, "resolution_method": "decisions_zero_aerials"},
                proposed_review_status="complete",
            )
        ]

    cat_json, conf_notes, fp_notes = _aerial_prompt_rules(ks)
    loc = gemini.locate_aerial_windows(
        clip_id=clip_id,
        youtube_id=yt_id,
        local_video_path=local_vid,
        title=title,
        exclusion_notes=fp_notes,
        model=model,
    )
    windows = loc.get("windows") or []
    if not windows:
        return [
            ProposalDraft(
                proposal_key=f"{clip_id}:aerials:empty",
                clip_id=clip_id,
                topic="aerials",
                scope_kind="verify_empty",
                tier="gemini_verified",
                rung_used=3,
                confidence=0.90,
                proposed_payload={"review_status": {"aerials": "complete"}},
                signals={"p_has_aerials": p_aerial, "windows_found": 0, "resolution_method": "video_scan_zero_aerials"},
                proposed_review_status="complete",
            )
        ]

    drafts: list[ProposalDraft] = []
    for idx, win in enumerate(windows, 1):
        st_s = max(0.0, float(win.get("start_sec") or 0.0))
        et_s = max(st_s + 2.0, float(win.get("end_sec") or (st_s + 4.0)))
        kin_hint = str(win.get("kinematic_summary") or "")

        zoom = gemini.classify_aerial_window(
            clip_id=clip_id,
            youtube_id=yt_id,
            local_video_path=local_vid,
            start_sec=st_s,
            end_sec=et_s,
            kinematic_hint=kin_hint,
            aerial_catalog_json=cat_json,
            confusion_notes=conf_notes,
            model=model,
        )
        if not zoom.get("is_valid_aerial", True):
            continue

        prim = slugify_id(str(zoom.get("primary_aerial_id") or ""), "-")
        in_cat = prim in known_aerials
        ref_st = max(0.0, float(zoom.get("refined_start_sec") or st_s))
        ref_et = max(ref_st + 2.0, float(zoom.get("refined_end_sec") or et_s))
        conf = float(zoom.get("confidence") or 0.5)
        cands = [
            slugify_id(str(c), "-")
            for c in (zoom.get("candidate_options") or [])
            if slugify_id(str(c), "-") in known_aerials
        ]
        if in_cat and prim not in cands:
            cands.insert(0, prim)

        seg_obj: dict[str, Any] = {
            "id": slugify_id(f"{prim if in_cat else 'aerial'}_{idx}", "_"),
            "start_time": format_mmss(ref_st),
            "end_time": format_mmss(ref_et),
        }
        if in_cat:
            seg_obj["aerials"] = [prim]

        tier = "gemini_verified" if (in_cat and conf >= 0.80) else "needs_escalation"
        prop_rs = "complete" if in_cat else "partial"
        drafts.append(
            ProposalDraft(
                proposal_key=f"{clip_id}:aerials:w{idx}",
                clip_id=clip_id,
                topic="aerials",
                scope_kind="segment_window",
                tier=tier,
                rung_used=4,
                confidence=conf,
                window_start_sec=round(ref_st, 1),
                window_end_sec=round(ref_et, 1),
                proposed_payload={
                    "segments": [seg_obj] if in_cat else [],
                    "review_status": {"aerials": prop_rs},
                },
                signals={
                    "p_has_aerials": p_aerial,
                    "kinematic_summary": kin_hint,
                    "visual_cue": str(zoom.get("visual_cue") or ""),
                    "candidate_options": cands,
                },
                proposed_review_status=prop_rs,
            )
        )

    return drafts
