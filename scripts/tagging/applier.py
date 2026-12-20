#!/usr/bin/env python3
"""Apply human-approved SQLite proposals and topic review_status updates to _clips/*.md and _people/*.md."""

from __future__ import annotations

from collections import OrderedDict
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
from typing import Any

from scripts.tagging import REPO_ROOT
from scripts.tagging.db import now_utc_iso, sync_workspace


def load_parse_submission_module(repo_root: Path = REPO_ROOT) -> Any:
    script_path = repo_root / ".github" / "scripts" / "parse_submission.py"
    if not script_path.is_file():
        raise FileNotFoundError(f"Cannot locate parse_submission.py at {script_path}")
    spec = importlib.util.spec_from_file_location("lindy_parse_submission", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec from {script_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sanitize_approved_payload(raw_payload: dict[str, Any]) -> dict[str, Any]:
    """Strip any non-human prose from segments and stubs to guarantee AGENTS.md compliance."""
    cleaned: dict[str, Any] = {}
    if isinstance(raw_payload.get("global"), dict) and raw_payload["global"]:
        cleaned["global"] = dict(raw_payload["global"])
    if isinstance(raw_payload.get("review_status"), dict) and raw_payload["review_status"]:
        cleaned["review_status"] = dict(raw_payload["review_status"])
    if isinstance(raw_payload.get("new_stubs"), list):
        stubs = [
            {
                "collection": st["collection"],
                "id": st.get("id") or st.get("title"),
                "title": st.get("title") or st.get("id"),
            }
            for st in raw_payload["new_stubs"]
            if isinstance(st, dict) and st.get("collection") and (st.get("id") or st.get("title"))
        ]
        if stubs:
            cleaned["new_stubs"] = stubs
    if isinstance(raw_payload.get("segments"), list):
        segs = []
        for seg in raw_payload["segments"]:
            if not isinstance(seg, dict):
                continue
            s_copy = {
                k: v
                for k, v in seg.items()
                if k in ("id", "start_time", "end_time", "people", "aerials", "jazz", "routines", "historical_clips", "events")
            }
            if seg.get("human_description"):
                s_copy["description"] = str(seg["human_description"]).strip()
            segs.append(s_copy)
        if segs:
            cleaned["segments"] = segs
    return cleaned


def apply_approved_proposals(
    conn: sqlite3.Connection,
    *,
    repo_root: Path = REPO_ROOT,
    topic_filter: str | None = None,
    event_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Merge all unapplied human-approved proposals per clip and apply via apply_segments_and_stubs_payload().
    Automatically caps review_status.<topic> to 'partial' if another proposal row for the same (clip_id, topic)
    is still 'pending'.
    """
    sql = """
        SELECT p.*, c.clip_path
        FROM proposals p
        JOIN clips c ON c.clip_id = p.clip_id
        WHERE p.decision IN ('accepted', 'revised') AND p.applied_at IS NULL
    """
    params: list[Any] = []
    if topic_filter:
        sql += " AND p.topic = ?"
        params.append(topic_filter)
    if event_id:
        sql += " AND c.event_id = ?"
        params.append(event_id)
    sql += " ORDER BY c.clip_path, p.window_start_sec IS NULL DESC, p.window_start_sec ASC, p.proposal_key ASC"

    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    if not rows:
        return {
            "dry_run": dry_run,
            "clips_processed": 0,
            "modified_clips": [],
            "created_stubs": [],
            "applied_proposal_keys": [],
            "errors": [],
        }

    # Check which (clip_id, topic) pairs still have unreviewed pending sibling rows
    pending_pairs = {
        (r["clip_id"], r["topic"])
        for r in conn.execute("SELECT DISTINCT clip_id, topic FROM proposals WHERE decision = 'pending'")
    }

    grouped: OrderedDict[str, tuple[dict[str, Any], list[str]]] = OrderedDict()
    for row in rows:
        clip_path = row["clip_path"]
        raw_p = (
            json.loads(row["revised_payload_json"])
            if row["decision"] == "revised" and row["revised_payload_json"]
            else json.loads(row["proposed_payload_json"])
        )
        eff = sanitize_approved_payload(raw_p)
        topic = row["topic"]
        target_rs = str(row["proposed_review_status"] or "complete").strip().lower()
        if (row["clip_id"], topic) in pending_pairs and target_rs == "complete":
            target_rs = "partial"

        if clip_path not in grouped:
            grouped[clip_path] = ({"global": {}, "segments": [], "new_stubs": [], "review_status": {}}, [])
        merged, p_keys = grouped[clip_path]
        p_keys.append(row["proposal_key"])

        for gk, gv in (eff.get("global") or {}).items():
            if isinstance(gv, list):
                cur = list(merged["global"].get(gk) or [])
                for item in gv:
                    if item not in cur:
                        cur.append(item)
                merged["global"][gk] = cur
            else:
                merged["global"][gk] = gv

        for seg in eff.get("segments") or []:
            merged["segments"].append(seg)

        seen_stubs = {(s["collection"], s["id"]) for s in merged["new_stubs"]}
        for st in eff.get("new_stubs") or []:
            key = (st["collection"], st["id"])
            if key not in seen_stubs:
                seen_stubs.add(key)
                merged["new_stubs"].append(st)

        # Merge explicit payload review_status and row's target review_status
        rs_incoming = dict(eff.get("review_status") or {})
        rs_incoming[topic] = target_rs
        for rk, rv in rs_incoming.items():
            prev_rv = merged["review_status"].get(rk)
            # If any window on this clip+topic downgraded to partial, preserve partial
            if prev_rv == "partial" and rv == "complete":
                continue
            merged["review_status"][rk] = rv

    parse_mod = load_parse_submission_module(repo_root)
    modified_clips: list[str] = []
    created_stubs: list[str] = []
    applied_keys: list[str] = []
    errors: list[dict[str, str]] = []

    if dry_run:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            for col in ("_people", "_aerials", "_events", "_routines", "_jazz", "_historical_clips"):
                src_col = repo_root / col
                if src_col.is_dir():
                    shutil.copytree(src_col, tmp_root / col)
            (tmp_root / "_clips").mkdir(parents=True, exist_ok=True)
            for clip_rel in grouped:
                src_clip = repo_root / clip_rel
                if src_clip.is_file():
                    dst_clip = tmp_root / clip_rel
                    dst_clip.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_clip, dst_clip)

            for clip_rel, (payload, p_keys) in grouped.items():
                try:
                    stubs, was_mod, _ = parse_mod.apply_segments_and_stubs_payload(
                        clip_rel,
                        json.dumps(payload, ensure_ascii=False),
                        repo_dir=tmp_root,
                    )
                    if was_mod:
                        modified_clips.append(clip_rel)
                    for st in stubs:
                        if st not in created_stubs:
                            created_stubs.append(st)
                    applied_keys.extend(p_keys)
                except Exception as exc:
                    errors.append({"clip_path": clip_rel, "error": str(exc)})
    else:
        now_iso = now_utc_iso()
        for clip_rel, (payload, p_keys) in grouped.items():
            try:
                stubs, was_mod, _ = parse_mod.apply_segments_and_stubs_payload(
                    clip_rel,
                    json.dumps(payload, ensure_ascii=False),
                    repo_dir=repo_root,
                )
                if was_mod:
                    modified_clips.append(clip_rel)
                for st in stubs:
                    if st not in created_stubs:
                        created_stubs.append(st)
                with conn:
                    for pk in p_keys:
                        conn.execute(
                            "UPDATE proposals SET decision = 'applied', applied_at = ?, updated_at = ? WHERE proposal_key = ?",
                            (now_iso, now_iso, pk),
                        )
                applied_keys.extend(p_keys)
            except Exception as exc:
                errors.append({"clip_path": clip_rel, "error": str(exc)})

        sync_workspace(conn, repo_root)

    return {
        "dry_run": dry_run,
        "clips_processed": len(grouped),
        "modified_clips": modified_clips,
        "created_stubs": created_stubs,
        "applied_proposal_keys": applied_keys,
        "errors": errors,
    }
