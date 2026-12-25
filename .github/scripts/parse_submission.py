#!/usr/bin/env python3
"""
parse_submission.py

Parses issue submissions for Lindy Collection, verifies CC-BY-NC-SA 4.0 license agreement,
sanitizes metadata (ensuring no raw emails are recorded), and executes content updates:
1. Page Body Content:
   - Locates existing target page markdown file from Target-Page metadata.
   - Proposes appending the suggested markdown content to the specified page's markdown.
2. Clip Submission:
   - Mode 'new': Creates _clips/<clip_id>.md, and optionally associates it with target page.
   - Mode 'link-existing': Associates existing clip with target page.
Sets GitHub Actions step outputs for branch, commit, and PR creation.
"""

import os
import re
import sys
import json
import glob
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml


VALID_CLIP_TYPES = {
    "tutorial",
    "interview",
    "competition",
    "performance",
    "routine",
    "social",
    "recap",
    "historical",
}
TOPIC_COLLECTIONS = ("people", "events", "routines", "aerials", "jazz", "historical_clips", "songs", "bands")
REVIEW_TOPICS = ("people", "music", "events", "routines", "aerials", "jazz", "historical_clips")
VALID_REVIEW_STATUS_VALUES = ("unreviewed", "partial", "complete")
GLOBAL_LIST_TAG_KEYS = ("people", "routines", "jazz", "aerials", "historical_clips", "events")
GLOBAL_SCALAR_MUSIC_KEYS = {"song": "songs"}
SEGMENT_TAG_KEYS = ("people", "aerials", "jazz", "routines", "historical_clips", "events")
SEGMENT_SCALAR_ENTITY_KEYS = {"song": "songs"}
COLLECTION_SLUG_SEPARATOR = {
    "aerials": "-",
    "people": "_",
    "events": "_",
    "routines": "_",
    "jazz": "_",
    "historical_clips": "_",
    "bands": "_",
    "songs": "_",
}
CLIP_STEM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
JEKYLL_DATE_PREFIX_RE = re.compile(r"^\d{2,4}-\d{1,2}-\d{1,2}-")


def is_compliant_clip_stem(stem: str) -> bool:
    """Return True if a `_clips/<stem>.md` filename stem is lowercase, safe, and matches Jekyll `doc.slug` 1:1."""
    return bool(stem) and bool(CLIP_STEM_RE.fullmatch(stem)) and not bool(JEKYLL_DATE_PREFIX_RE.match(stem))


def normalize_review_status_map(raw_map: Any, ctx_label: str = "review_status") -> dict[str, str]:
    """Validate a per-topic `review_status` mapping and omit `unreviewed` (canonical unset default)."""
    if raw_map is None:
        return {}
    if not isinstance(raw_map, dict):
        raise ValueError(f"`{ctx_label}` must be a mapping of topic -> status.")
    parsed: dict[str, str] = {}
    for raw_k, raw_v in raw_map.items():
        topic = str(raw_k or "").strip()
        if topic not in REVIEW_TOPICS:
            raise ValueError(
                f"Unknown topic `{topic}` in `{ctx_label}` (expected one of {', '.join(REVIEW_TOPICS)})."
            )
        if raw_v is None or str(raw_v).strip() == "":
            status = "unreviewed"
        else:
            status = str(raw_v).strip().lower()
        if status not in VALID_REVIEW_STATUS_VALUES:
            raise ValueError(
                f"Invalid status `{raw_v}` for `{ctx_label}.{topic}` "
                f"(expected one of {', '.join(VALID_REVIEW_STATUS_VALUES)})."
            )
        if status != "unreviewed":
            parsed[topic] = status
    return {t: parsed[t] for t in REVIEW_TOPICS if t in parsed}


class _QuotedTimestamp(str):
    """Marker subclass so PyYAML always emits MM:SS / H:MM:SS timestamps double-quoted."""


class _ClipSafeDumper(yaml.SafeDumper):
    pass


def _quoted_timestamp_representer(dumper: yaml.SafeDumper, data: _QuotedTimestamp) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", str(data), style='"')


_ClipSafeDumper.add_representer(_QuotedTimestamp, _quoted_timestamp_representer)


def slugify_collection_id(raw: str, sep: str = "_") -> str:
    norm = unicodedata.normalize("NFKD", str(raw or "")).encode("ascii", "ignore").decode("ascii")
    norm = norm.lower().replace("'", "").replace("\u2019", "").replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9]+", sep, norm).strip(sep)
    return re.sub(rf"{re.escape(sep)}+", sep, cleaned)


def parse_timestamp_seconds(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        sec = int(round(float(val)))
        if sec < 0:
            raise ValueError(f"Negative timestamp not allowed: {val!r}")
        return sec
    s = str(val).strip()
    if not s:
        return None
    if s.lower().endswith("s") and s[:-1].replace(".", "", 1).isdigit():
        sec = int(round(float(s[:-1])))
        if sec < 0:
            raise ValueError(f"Negative timestamp not allowed: {val!r}")
        return sec
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return int(round(float(s)))
    if ":" in s:
        parts = s.split(":")
        if len(parts) not in (2, 3) or not all(re.fullmatch(r"\d+(?:\.\d+)?", p) for p in parts):
            raise ValueError(f"Invalid timestamp string: {val!r}")
        if len(parts) == 2:
            mins, secs = int(parts[0]), int(round(float(parts[1])))
            return mins * 60 + secs
        hrs, mins, secs = int(parts[0]), int(parts[1]), int(round(float(parts[2])))
        return hrs * 3600 + mins * 60 + secs
    raise ValueError(f"Unsupported timestamp format: {val!r}")


def format_timestamp_mmss(seconds: int) -> _QuotedTimestamp:
    if seconds < 0:
        raise ValueError(f"Timestamp must be >= 0, got {seconds}")
    hrs, rem = divmod(int(seconds), 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return _QuotedTimestamp(f"{hrs}:{mins:02d}:{secs:02d}")
    return _QuotedTimestamp(f"{mins}:{secs:02d}")


def load_yaml_frontmatter_and_body(md_path: str | Path) -> tuple[dict[str, Any], str]:
    text = Path(md_path).read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    meta = yaml.safe_load(parts[1]) or {}
    body = parts[2].lstrip("\r\n")
    return (meta if isinstance(meta, dict) else {}), body


def dump_yaml_frontmatter_and_body(meta: dict[str, Any], body: str = "") -> str:
    yaml_text = yaml.dump(
        meta,
        Dumper=_ClipSafeDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=1000,
    ).rstrip()
    clean_body = body.strip()
    if clean_body:
        return f"---\n{yaml_text}\n---\n\n{clean_body}\n"
    return f"---\n{yaml_text}\n---\n"


def build_repo_catalog(repo_dir: str | Path = ".") -> dict[str, set[str]]:
    """Return known canonical IDs/slugs per collection in repo_dir."""
    root = Path(repo_dir)
    cat: dict[str, set[str]] = {c: set() for c in TOPIC_COLLECTIONS}
    for col in TOPIC_COLLECTIONS:
        col_dir = root / f"_{col}"
        if not col_dir.is_dir():
            continue
        for md_file in col_dir.rglob("*.md"):
            stem = md_file.stem
            cat[col].add(stem)
            try:
                fm, _ = load_yaml_frontmatter_and_body(md_file)
                if fm.get("slug"):
                    cat[col].add(str(fm["slug"]).strip())
                if fm.get("crossref_id"):
                    cat[col].add(str(fm["crossref_id"]).strip())
            except Exception:
                pass
    return cat


def _strip_enclosed_inner_people(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip redundant inner `people` when strictly enclosed by an outer segment with the exact same `people` set."""
    parsed = []
    for seg in segments:
        st = parse_timestamp_seconds(seg.get("start_time")) or 0
        et = parse_timestamp_seconds(seg.get("end_time")) or st
        ppl = set(seg.get("people") or [])
        parsed.append((st, et, ppl))

    cleaned: list[dict[str, Any]] = []
    for i, seg in enumerate(segments):
        st_i, et_i, ppl_i = parsed[i]
        out = dict(seg)
        if ppl_i:
            for j, (st_j, et_j, ppl_j) in enumerate(parsed):
                if i == j or not ppl_j:
                    continue
                if st_j <= st_i and et_i <= et_j and (et_j - st_j) > (et_i - st_i) and ppl_i == ppl_j:
                    has_non_people = (
                        any(out.get(k) for k in SEGMENT_TAG_KEYS if k != "people")
                        or any(out.get(sk) for sk in SEGMENT_SCALAR_ENTITY_KEYS)
                        or bool(out.get("performers"))
                    )
                    if has_non_people:
                        out.pop("people", None)
                    break
        cleaned.append(out)
    return cleaned


def apply_segments_and_stubs_payload(
    clip_file: str | Path,
    raw_json_str: str,
    repo_dir: str | Path = ".",
) -> tuple[list[str], bool, str]:
    """
    Validate and apply a `---SEGMENTS JSON---` payload to an existing or newly created YouTube clip file.
    Returns (created_stub_relpaths, clip_was_modified, markdown_summary_bullets).
    Raises ValueError with a contributor-friendly message on any validation error.
    """
    cleaned_json = raw_json_str.strip()
    if cleaned_json.startswith("```"):
        cleaned_json = re.sub(r"^```(?:json)?\s*", "", cleaned_json)
        cleaned_json = re.sub(r"\s*```$", "", cleaned_json).strip()
    if not cleaned_json:
        raise ValueError("Missing JSON payload in `---SEGMENTS JSON---` section.")

    try:
        payload = json.loads(cleaned_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in `---SEGMENTS JSON---`: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("Segments payload must be a JSON object.")

    root = Path(repo_dir)
    clip_path = Path(clip_file)
    if not clip_path.is_absolute():
        clip_path = root / clip_path
    if not clip_path.is_file():
        raise ValueError(f"Target clip file `{clip_file}` does not exist.")

    orig_text = clip_path.read_text(encoding="utf-8")
    orig_fm, orig_body = load_yaml_frontmatter_and_body(clip_path)
    has_youtube = bool(orig_fm.get("youtube_id"))
    has_instagram = bool(orig_fm.get("instagram_id"))
    has_yt_playlist = bool(orig_fm.get("youtube_playlist"))
    if not has_youtube:
        if (payload.get("segments") or []) or not (has_instagram or has_yt_playlist):
            raise ValueError("Segment tagging is currently supported for YouTube clips only (`youtube_id` required).")

    catalog_ids = build_repo_catalog(root)

    # 1. Validate candidate new_stubs (strictly frontmatter-only, empty body per AGENTS.md)
    # Two-pass validation so `bands` stubs can reference newly proposed `people` stubs regardless of array order.
    stub_defs_by_col_id: dict[tuple[str, str], dict[str, Any]] = {}
    candidate_band_stubs: list[tuple[str, str, dict[str, Any]]] = []
    for raw_stub in payload.get("new_stubs") or []:
        if not isinstance(raw_stub, dict):
            raise ValueError("Invalid entry in `new_stubs` (expected object).")
        if raw_stub.get("body") or raw_stub.get("content") or raw_stub.get("markdown"):
            raise ValueError("Stub pages must contain frontmatter only (empty Markdown body).")
        col = str(raw_stub.get("collection") or "").strip()
        if col not in TOPIC_COLLECTIONS:
            raise ValueError(f"Unsupported stub collection `{col}`.")
        sep = COLLECTION_SLUG_SEPARATOR[col]
        sid = slugify_collection_id(str(raw_stub.get("id") or raw_stub.get("title") or ""), sep=sep)
        title = sanitize_no_email(str(raw_stub.get("title") or "").strip())
        if not sid:
            raise ValueError(f"Stub in `{col}` requires a valid `id` and `title`.")
        if col == "bands":
            if sid in catalog_ids["people"]:
                raise ValueError(
                    f"Performer `{sid}` already exists in `_people/`; reference `{sid}` in `performers` directly instead of creating a `bands` stub."
                )
            has_members_field = raw_stub.get("people") is not None or raw_stub.get("band_members") is not None
            if sid in catalog_ids["bands"]:
                if has_members_field:
                    candidate_band_stubs.append((sid, title, raw_stub))
                continue
            if not title:
                raise ValueError(f"Stub in `{col}` requires a valid `id` and `title`.")
            candidate_band_stubs.append((sid, title, raw_stub))
            continue

        if col == "people" and sid in catalog_ids["bands"]:
            raise ValueError(
                f"Performer `{sid}` already exists in `_bands/`; reference `{sid}` in `performers` directly instead of creating a `people` stub."
            )

        if not title:
            raise ValueError(f"Stub in `{col}` requires a valid `id` and `title`.")
        if sid in catalog_ids[col]:
            continue
        is_hist = bool(raw_stub.get("historical_figure")) if col == "people" else False
        rel_stub_path = (
            f"_people/historical_figures/{sid}.md" if (col == "people" and is_hist) else f"_{col}/{sid}.md"
        )
        stub_fm: dict[str, Any] = {"layout": "post", "title": title}
        if col == "people":
            cats = [
                slugify_collection_id(str(c), "_")
                for c in (raw_stub.get("categories") or [])
                if str(c).strip() and str(c).strip().lower() != "dancer"
            ]
            if cats:
                stub_fm["categories"] = cats
        elif col == "events":
            stub_fm["clips"] = []
            stub_fm["crossref"] = "event"
            stub_fm["crossref_id"] = sid
        else:
            stub_fm["clips"] = []
        stub_defs_by_col_id[(col, sid)] = {
            "collection": col,
            "id": sid,
            "title": title,
            "rel_path": rel_stub_path,
            "markdown": dump_yaml_frontmatter_and_body(stub_fm, body=""),
        }

    def _resolve_person_member_id(raw_pid: Any, ctx_label: str) -> str:
        raw_s = str(raw_pid or "").strip()
        if not raw_s:
            raise ValueError(f"Empty person ID in `{ctx_label}`.")
        if raw_s in catalog_ids["people"]:
            return raw_s
        cand = slugify_collection_id(raw_s, sep="_")
        if cand in catalog_ids["people"]:
            return cand
        if ("people", cand) in stub_defs_by_col_id:
            return cand
        raise ValueError(f"Unknown `people` ID `{raw_s}` in `{ctx_label}` (not found in catalog or `new_stubs`).")

    def _find_existing_band_file(band_sid: str) -> Path | None:
        direct = root / "_bands" / f"{band_sid}.md"
        if direct.is_file():
            return direct
        bands_dir = root / "_bands"
        if bands_dir.is_dir():
            for md_file in sorted(bands_dir.rglob("*.md")):
                if md_file.stem == band_sid:
                    return md_file
                try:
                    fm_b, _ = load_yaml_frontmatter_and_body(md_file)
                    if str(fm_b.get("slug") or "").strip() == band_sid:
                        return md_file
                except Exception:
                    pass
        return None

    band_member_updates: dict[str, dict[str, Any]] = {}
    for sid, title, raw_stub in candidate_band_stubs:
        raw_members_list: list[Any] = []
        for mk in ("people", "band_members"):
            if raw_stub.get(mk) is not None:
                mval = raw_stub[mk]
                if not isinstance(mval, list):
                    raise ValueError(f"Band stub `{sid}` `{mk}` must be a list of person IDs or `{{id, role}}` objects.")
                raw_members_list.extend(mval)

        resolved_entries: list[tuple[str, Any]] = []
        seen_mpids: set[str] = set()
        for m_idx, m_item in enumerate(raw_members_list, 1):
            ctx_m = f"new_stubs[bands:{sid}].people[{m_idx}]"
            if isinstance(m_item, str):
                mpid = _resolve_person_member_id(m_item, ctx_m)
                if mpid not in seen_mpids:
                    seen_mpids.add(mpid)
                    resolved_entries.append((mpid, mpid))
            elif isinstance(m_item, dict):
                raw_id = m_item.get("id") if m_item.get("id") is not None else m_item.get("person")
                mpid = _resolve_person_member_id(raw_id, ctx_m)
                role = sanitize_no_email(str(m_item.get("role") or "").replace("\n", " ").strip())
                if mpid not in seen_mpids:
                    seen_mpids.add(mpid)
                    resolved_entries.append((mpid, {"id": mpid, "role": role} if role else mpid))
            else:
                raise ValueError(f"Invalid member entry in `{ctx_m}` (expected string ID or `{{id, role}}` object).")

        member_pids = [mpid for mpid, _ in resolved_entries]
        if sid in catalog_ids["bands"]:
            if not resolved_entries:
                continue
            band_path = _find_existing_band_file(sid)
            if band_path is None:
                continue
            ex_fm, ex_body = load_yaml_frontmatter_and_body(band_path)
            orig_band_text = band_path.read_text(encoding="utf-8")
            ex_people_raw = ex_fm.get("people")
            if ex_people_raw is None:
                ex_people_list: list[Any] = []
            elif isinstance(ex_people_raw, list):
                ex_people_list = list(ex_people_raw)
            else:
                ex_people_list = [ex_people_raw]

            existing_pids: set[str] = set()
            for ep in ex_people_list:
                if isinstance(ep, str):
                    ep_id = ep.strip()
                    if ep_id:
                        existing_pids.add(ep_id)
                        existing_pids.add(slugify_collection_id(ep_id, sep="_"))
                elif isinstance(ep, dict):
                    ep_id = str(ep.get("id") or ep.get("person") or "").strip()
                    if ep_id:
                        existing_pids.add(ep_id)
                        existing_pids.add(slugify_collection_id(ep_id, sep="_"))

            if sid in band_member_updates:
                prev_upd = band_member_updates[sid]
                ex_people_list = prev_upd["people_list"]
                existing_pids.update(prev_upd["existing_pids"])
                added_pids_acc = prev_upd["member_pids"]
            else:
                added_pids_acc = []

            added_any = False
            for mpid, entry_obj in resolved_entries:
                if mpid not in existing_pids:
                    ex_people_list.append(entry_obj)
                    existing_pids.add(mpid)
                    added_pids_acc.append(mpid)
                    added_any = True

            if added_any or sid in band_member_updates:
                updated_fm = dict(ex_fm)
                updated_fm["people"] = ex_people_list
                updated_band_md = dump_yaml_frontmatter_and_body(updated_fm, body=ex_body)
                if updated_band_md != orig_band_text:
                    band_member_updates[sid] = {
                        "path": band_path,
                        "rel_path": os.path.relpath(band_path, root).replace(os.sep, "/"),
                        "markdown": updated_band_md,
                        "people_list": ex_people_list,
                        "existing_pids": existing_pids,
                        "member_pids": added_pids_acc,
                    }
        else:
            if ("bands", sid) not in stub_defs_by_col_id:
                if ("people", sid) in stub_defs_by_col_id:
                    raise ValueError(
                        f"Duplicate performer ID `{sid}` in `new_stubs` across `people` and `bands`."
                    )
                band_fm: dict[str, Any] = {"layout": "post", "title": title}
                if resolved_entries:
                    band_fm["people"] = [entry_obj for _, entry_obj in resolved_entries]
                band_fm["clips"] = []
                stub_defs_by_col_id[("bands", sid)] = {
                    "collection": "bands",
                    "id": sid,
                    "title": title,
                    "rel_path": f"_bands/{sid}.md",
                    "markdown": dump_yaml_frontmatter_and_body(band_fm, body=""),
                    "member_pids": member_pids,
                }

    stub_overlap = {s for (c, s) in stub_defs_by_col_id if c == "people"} & {
        s for (c, s) in stub_defs_by_col_id if c == "bands"
    }
    if stub_overlap:
        raise ValueError(
            f"Duplicate performer ID(s) in `new_stubs` across `people` and `bands`: {', '.join(sorted(stub_overlap))}."
        )

    def resolve_performer_id(raw_val: Any, ctx_label: str) -> tuple[str, str]:
        if isinstance(raw_val, dict):
            raise ValueError(f"`{ctx_label}` must contain string IDs only, not nested objects.")
        raw_s = str(raw_val or "").strip()
        if not raw_s:
            raise ValueError(f"Empty performer ID in `{ctx_label}`.")
        if raw_s in catalog_ids["people"] and raw_s in catalog_ids["bands"]:
            raise ValueError(f"Ambiguous performer ID `{raw_s}` exists in both `_people/` and `_bands/`.")
        if raw_s in catalog_ids["people"]:
            return "people", raw_s
        if raw_s in catalog_ids["bands"]:
            return "bands", raw_s
        cand = slugify_collection_id(raw_s, sep="_")
        in_p_cat = cand in catalog_ids["people"]
        in_b_cat = cand in catalog_ids["bands"]
        if in_p_cat and in_b_cat:
            raise ValueError(f"Ambiguous performer ID `{cand}` exists in both `_people/` and `_bands/`.")
        if in_p_cat:
            return "people", cand
        if in_b_cat:
            return "bands", cand
        in_p_stub = ("people", cand) in stub_defs_by_col_id
        in_b_stub = ("bands", cand) in stub_defs_by_col_id
        if in_p_stub and in_b_stub:
            raise ValueError(f"Ambiguous performer ID `{cand}` exists in both `people` and `bands` `new_stubs`.")
        if in_p_stub:
            return "people", cand
        if in_b_stub:
            return "bands", cand
        raise ValueError(
            f"Unknown performer ID `{raw_s}` in `{ctx_label}` (not found in `_people/`, `_bands/`, or `new_stubs`)."
        )

    def resolve_id(col: str, raw_val: Any, ctx_label: str) -> str:
        if isinstance(raw_val, dict):
            raise ValueError(f"`{ctx_label}` must contain string IDs only, not nested interval objects.")
        raw_s = str(raw_val or "").strip()
        if not raw_s:
            raise ValueError(f"Empty tag ID in `{ctx_label}`.")
        if raw_s in catalog_ids[col]:
            return raw_s
        sep = COLLECTION_SLUG_SEPARATOR[col]
        cand = slugify_collection_id(raw_s, sep=sep)
        if cand in catalog_ids[col]:
            return cand
        if (col, cand) in stub_defs_by_col_id:
            return cand
        raise ValueError(f"Unknown `{col}` ID `{raw_s}` in `{ctx_label}` (not found in catalog or `new_stubs`).")

    # 2. Merge global metadata (clip ID is encoded strictly in `_clips/<stem>.md` filename)
    new_fm: dict[str, Any] = {}
    new_fm["layout"] = orig_fm.get("layout", "post")
    new_fm["title"] = orig_fm.get("title", clip_path.stem)
    if has_youtube:
        new_fm["youtube_id"] = orig_fm["youtube_id"]
    elif has_instagram:
        new_fm["instagram_id"] = orig_fm["instagram_id"]
        if orig_fm.get("instagram_type"):
            new_fm["instagram_type"] = orig_fm["instagram_type"]

    g_prop = payload.get("global") or {}
    if not isinstance(g_prop, dict):
        raise ValueError("`global` must be an object when provided.")
    for legacy_mk, repl_mk in (("songs", "song"), ("band", "performers"), ("bands", "performers")):
        if legacy_mk in g_prop:
            raise ValueError(
                f"`global.{legacy_mk}` is not supported; use `global.{repl_mk}` instead."
            )

    clip_type = g_prop.get("clip_type") if "clip_type" in g_prop else orig_fm.get("clip_type")
    if clip_type:
        ct_str = str(clip_type).strip().lower()
        if ct_str not in VALID_CLIP_TYPES:
            raise ValueError(f"Invalid `clip_type`: `{ct_str}`.")
        new_fm["clip_type"] = ct_str

    event_raw = g_prop.get("event") if "event" in g_prop else orig_fm.get("event")
    if event_raw:
        new_fm["event"] = resolve_id("events", event_raw, "global.event")

    replace_global_lists = bool(payload.get("replace_global_tags"))
    for sk, scol in GLOBAL_SCALAR_MUSIC_KEYS.items():
        if sk in g_prop:
            sval = g_prop[sk]
            if isinstance(sval, (list, dict, bool)):
                raise ValueError(
                    f"`global.{sk}` must be a single string ID (or null/empty to clear), not {type(sval).__name__}."
                )
            if sval is not None and str(sval).strip() != "":
                new_fm[sk] = resolve_id(scol, sval, f"global.{sk}")
        elif not replace_global_lists and orig_fm.get(sk) is not None and str(orig_fm.get(sk)).strip() != "":
            new_fm[sk] = resolve_id(scol, orig_fm[sk], f"orig.{sk}")

    resolved_global_performers: list[tuple[str, str]] = []
    if "performers" in g_prop:
        raw_perfs = g_prop["performers"]
        if isinstance(raw_perfs, (dict, bool)):
            raise ValueError(
                f"`global.performers` must be a list of performer IDs (or null/empty to clear), not {type(raw_perfs).__name__}."
            )
        if raw_perfs is not None and raw_perfs != "" and raw_perfs != []:
            p_items = raw_perfs if isinstance(raw_perfs, list) else [raw_perfs]
            seen_gp: set[str] = set()
            for p_it in p_items:
                if p_it is None or str(p_it).strip() == "":
                    continue
                pcol, pid = resolve_performer_id(p_it, "global.performers")
                if pid not in seen_gp:
                    seen_gp.add(pid)
                    resolved_global_performers.append((pcol, pid))
    elif not replace_global_lists and orig_fm.get("performers"):
        orig_p = orig_fm["performers"]
        p_items = orig_p if isinstance(orig_p, list) else [orig_p]
        seen_gp = set()
        for p_it in p_items:
            if p_it is None or str(p_it).strip() == "":
                continue
            pcol, pid = resolve_performer_id(p_it, "orig.performers")
            if pid not in seen_gp:
                seen_gp.add(pid)
                resolved_global_performers.append((pcol, pid))
    if resolved_global_performers:
        new_fm["performers"] = [pid for _, pid in resolved_global_performers]

    for copy_k in ("start_time", "end_time", "upload_date", "featured-img"):
        if copy_k in orig_fm and orig_fm[copy_k] is not None:
            new_fm[copy_k] = orig_fm[copy_k]
    for gk in GLOBAL_LIST_TAG_KEYS:
        merged_g: list[str] = []
        base_g = [] if replace_global_lists else (orig_fm.get(gk) or [])
        if not isinstance(base_g, list):
            base_g = [base_g]
        for item in base_g:
            s_it = str(item).strip()
            if s_it and s_it not in merged_g:
                merged_g.append(s_it)
        if gk in g_prop and g_prop[gk] is not None:
            prop_items = g_prop[gk] if isinstance(g_prop[gk], list) else [g_prop[gk]]
            if replace_global_lists:
                merged_g = []
            for p_it in prop_items:
                rid = resolve_id(gk, p_it, f"global.{gk}")
                if rid not in merged_g:
                    merged_g.append(rid)
        if merged_g:
            new_fm[gk] = merged_g

    # 3. Merge and validate segments (keeping segment IDs permanently stable in the order found/identified)
    existing_segs = orig_fm.get("segments") or []
    existing_by_id = {
        str(s.get("id")): dict(s) for s in existing_segs if isinstance(s, dict) and s.get("id")
    }
    replace_existing = bool(payload.get("replace_existing_segments"))
    rejected_existing = {str(x) for x in (payload.get("rejected_existing_ids") or [])}

    combined_raw: list[tuple[dict[str, Any], bool]] = []
    if not replace_existing:
        combined_raw = [
            (dict(s), True)
            for s in existing_segs
            if isinstance(s, dict) and str(s.get("id") or "") not in rejected_existing
        ]
    existing_ids_ordered = {str(s.get("id")) for s, _ in combined_raw if s.get("id")}

    for prop_seg in payload.get("segments") or []:
        if not isinstance(prop_seg, dict):
            raise ValueError("Invalid segment entry (expected object).")
        for legacy_mk, repl_mk in (("songs", "song"), ("band", "performers"), ("bands", "performers")):
            if legacy_mk in prop_seg:
                raise ValueError(
                    f"Segment `{prop_seg.get('id') or ''}` uses `{legacy_mk}`; use `{repl_mk}` instead."
                )
        sid = str(prop_seg.get("id") or "").strip()
        is_known_existing = sid in existing_by_id and sid not in rejected_existing
        if replace_existing and is_known_existing:
            merged_ex = dict(existing_by_id[sid])
            for k in ("start_time", "end_time", "title"):
                if prop_seg.get(k) is not None:
                    merged_ex[k] = prop_seg[k]
            if "description" in prop_seg:
                desc_val = sanitize_no_email(str(prop_seg.get("description") or "").replace("\n", " ").strip())
                if desc_val:
                    merged_ex["description"] = desc_val
                else:
                    merged_ex.pop("description", None)
            for tk in SEGMENT_TAG_KEYS:
                if tk in prop_seg:
                    merged_ex[tk] = list(prop_seg[tk] or [])
                elif tk in merged_ex:
                    del merged_ex[tk]
            for sk in SEGMENT_SCALAR_ENTITY_KEYS:
                if sk in prop_seg and prop_seg[sk] is not None and str(prop_seg[sk]).strip() != "":
                    merged_ex[sk] = prop_seg[sk]
                elif sk in merged_ex:
                    del merged_ex[sk]
            if "performers" in prop_seg:
                p_in = prop_seg["performers"]
                if p_in is None or p_in == "" or p_in == []:
                    merged_ex.pop("performers", None)
                else:
                    merged_ex["performers"] = list(p_in) if isinstance(p_in, list) else [p_in]
            elif "performers" in merged_ex:
                del merged_ex["performers"]
            combined_raw.append((merged_ex, True))
        elif sid and sid in existing_ids_ordered:
            for idx, (ex_s, is_ex) in enumerate(combined_raw):
                if str(ex_s.get("id")) == sid:
                    merged_s = dict(ex_s)
                    for k in ("start_time", "end_time", "title"):
                        if prop_seg.get(k) is not None:
                            merged_s[k] = prop_seg[k]
                    if "description" in prop_seg:
                        desc_val = sanitize_no_email(str(prop_seg.get("description") or "").replace("\n", " ").strip())
                        if desc_val:
                            merged_s["description"] = desc_val
                        else:
                            merged_s.pop("description", None)
                    for tk in SEGMENT_TAG_KEYS:
                        if prop_seg.get(tk):
                            cur_l = list(merged_s.get(tk) or [])
                            for it in prop_seg[tk]:
                                if it not in cur_l:
                                    cur_l.append(it)
                            merged_s[tk] = cur_l
                    for sk in SEGMENT_SCALAR_ENTITY_KEYS:
                        if sk in prop_seg:
                            if prop_seg[sk] is None or str(prop_seg[sk]).strip() == "":
                                merged_s.pop(sk, None)
                            else:
                                merged_s[sk] = prop_seg[sk]
                    if "performers" in prop_seg:
                        p_in = prop_seg["performers"]
                        if p_in is None or p_in == "" or p_in == []:
                            merged_s.pop("performers", None)
                        else:
                            p_items = p_in if isinstance(p_in, list) else [p_in]
                            new_p: list[str] = []
                            for it in p_items:
                                if it not in new_p:
                                    new_p.append(it)
                            merged_s["performers"] = new_p
                    combined_raw[idx] = (merged_s, is_ex)
                    break
        else:
            combined_raw.append((dict(prop_seg), False))

    used_seg_ids: set[str] = set()
    normalized_with_bounds: list[tuple[int, int, dict[str, Any]]] = []
    for idx, (raw_seg, is_existing) in enumerate(combined_raw, 1):
        st_sec = parse_timestamp_seconds(raw_seg.get("start_time"))
        et_sec = parse_timestamp_seconds(raw_seg.get("end_time"))
        if st_sec is None or et_sec is None:
            raise ValueError(f"Segment #{idx} (`{raw_seg.get('id')}`) requires both `start_time` and `end_time`.")
        if et_sec <= st_sec:
            raise ValueError(
                f"Segment #{idx} (`{raw_seg.get('id')}`) has `end_time` ({et_sec}s) <= `start_time` ({st_sec}s)."
            )

        resolved_tags: dict[str, list[str]] = {}
        for tk in SEGMENT_TAG_KEYS:
            vals = raw_seg.get(tk) or []
            if not isinstance(vals, list):
                vals = [vals]
            clean_vals: list[str] = []
            for v in vals:
                rv = resolve_id(tk, v, f"segments[{raw_seg.get('id') or idx}].{tk}")
                if rv not in clean_vals:
                    clean_vals.append(rv)
            if clean_vals:
                resolved_tags[tk] = clean_vals

        resolved_scalars: dict[str, str] = {}
        for sk, scol in SEGMENT_SCALAR_ENTITY_KEYS.items():
            if sk in raw_seg and raw_seg[sk] is not None and str(raw_seg[sk]).strip() != "":
                sval = raw_seg[sk]
                if isinstance(sval, (list, dict, bool)):
                    raise ValueError(
                        f"`segments[{raw_seg.get('id') or idx}].{sk}` must be a single string ID, not {type(sval).__name__}."
                    )
                resolved_scalars[sk] = resolve_id(scol, sval, f"segments[{raw_seg.get('id') or idx}].{sk}")

        resolved_performers: list[tuple[str, str]] = []
        if "performers" in raw_seg and raw_seg["performers"] is not None:
            p_vals = raw_seg["performers"]
            if isinstance(p_vals, (dict, bool)):
                raise ValueError(
                    f"`segments[{raw_seg.get('id') or idx}].performers` must be a list of performer IDs."
                )
            p_list = p_vals if isinstance(p_vals, list) else [p_vals]
            seen_sp: set[str] = set()
            for pv in p_list:
                if pv is None or str(pv).strip() == "":
                    continue
                pcol, pid = resolve_performer_id(pv, f"segments[{raw_seg.get('id') or idx}].performers")
                if pid not in seen_sp:
                    seen_sp.add(pid)
                    resolved_performers.append((pcol, pid))

        if not resolved_tags and not resolved_scalars and not resolved_performers and not is_existing:
            raise ValueError(f"Segment #{idx} (`{raw_seg.get('id')}`) must include at least one person or topic tag.")

        raw_sid = slugify_collection_id(str(raw_seg.get("id") or ""), sep="_")
        if not raw_sid:
            seed = (
                resolved_tags.get("aerials")
                or resolved_tags.get("jazz")
                or resolved_tags.get("routines")
                or ([resolved_scalars["song"]] if "song" in resolved_scalars else None)
                or ([pid for _, pid in resolved_performers] if resolved_performers else None)
                or resolved_tags.get("people")
                or [f"seg_{idx}"]
            )
            raw_sid = slugify_collection_id("_".join(seed[:2]), sep="_") or f"seg_{idx}"
        unique_sid = raw_sid
        if unique_sid in used_seg_ids:
            base_sid = re.sub(r"_\d+$", "", unique_sid) or "seg"
            seq = 2
            while f"{base_sid}_{seq}" in used_seg_ids:
                seq += 1
            unique_sid = f"{base_sid}_{seq}"
        used_seg_ids.add(unique_sid)

        seg_out: dict[str, Any] = {
            "id": unique_sid,
            "start_time": format_timestamp_mmss(st_sec),
            "end_time": format_timestamp_mmss(et_sec),
        }
        if raw_seg.get("title"):
            seg_out["title"] = sanitize_no_email(str(raw_seg["title"]).strip())
        for sk in SEGMENT_SCALAR_ENTITY_KEYS:
            if sk in resolved_scalars:
                seg_out[sk] = resolved_scalars[sk]
        if resolved_performers:
            seg_out["performers"] = [pid for _, pid in resolved_performers]
        for tk in SEGMENT_TAG_KEYS:
            if tk in resolved_tags:
                seg_out[tk] = resolved_tags[tk]
        if raw_seg.get("description"):
            desc_clean = sanitize_no_email(str(raw_seg["description"]).replace("\n", " ").strip())
            if desc_clean:
                seg_out["description"] = desc_clean

        normalized_with_bounds.append((st_sec, et_sec, seg_out))

    normalized_with_bounds.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    ordered_segs = _strip_enclosed_inner_people([item[2] for item in normalized_with_bounds])
    if ordered_segs:
        new_fm["segments"] = ordered_segs

    # Merge per-topic `review_status` (`unreviewed` omits the topic key; empty mapping is omitted)
    merged_rs = normalize_review_status_map(orig_fm.get("review_status"), "orig.review_status")
    if "review_status" in payload and payload["review_status"] is not None:
        if not isinstance(payload["review_status"], dict):
            raise ValueError("`review_status` must be a mapping of topic -> status.")
        for raw_k, raw_v in payload["review_status"].items():
            topic = str(raw_k or "").strip()
            if topic not in REVIEW_TOPICS:
                raise ValueError(
                    f"Unknown topic `{topic}` in `review_status` (expected one of {', '.join(REVIEW_TOPICS)})."
                )
            status = "unreviewed" if (raw_v is None or str(raw_v).strip() == "") else str(raw_v).strip().lower()
            if status not in VALID_REVIEW_STATUS_VALUES:
                raise ValueError(
                    f"Invalid status `{raw_v}` for `review_status.{topic}` "
                    f"(expected one of {', '.join(VALID_REVIEW_STATUS_VALUES)})."
                )
            if status == "unreviewed":
                merged_rs.pop(topic, None)
            else:
                merged_rs[topic] = status
    ordered_rs = {t: merged_rs[t] for t in REVIEW_TOPICS if t in merged_rs}
    if ordered_rs:
        new_fm["review_status"] = ordered_rs

    # Prune unreferenced stubs so rejected candidate tags never leave orphan pages
    referenced_by_col: dict[str, set[str]] = {c: set() for c in TOPIC_COLLECTIONS}
    if new_fm.get("event"):
        referenced_by_col["events"].add(str(new_fm["event"]))
    for sk, scol in GLOBAL_SCALAR_MUSIC_KEYS.items():
        if new_fm.get(sk):
            referenced_by_col[scol].add(str(new_fm[sk]))
    for pcol, pid in resolved_global_performers:
        referenced_by_col[pcol].add(pid)
    for gk in GLOBAL_LIST_TAG_KEYS:
        for gv in new_fm.get(gk) or []:
            referenced_by_col[gk].add(str(gv))
    for seg in ordered_segs:
        for tk in SEGMENT_TAG_KEYS:
            for tv in seg.get(tk) or []:
                referenced_by_col[tk].add(str(tv))
        for sk, scol in SEGMENT_SCALAR_ENTITY_KEYS.items():
            if seg.get(sk):
                referenced_by_col[scol].add(str(seg[sk]))
        for pv in seg.get("performers") or []:
            pcol, pid = resolve_performer_id(pv, f"segments[{seg.get('id') or ''}].performers")
            referenced_by_col[pcol].add(pid)

    # Keep musician stubs referenced via kept band stubs (new or member-appended)
    for (col, sid), stub_info in stub_defs_by_col_id.items():
        if col == "bands" and sid in referenced_by_col["bands"]:
            for mpid in stub_info.get("member_pids") or []:
                referenced_by_col["people"].add(str(mpid))
    for sid, upd_info in band_member_updates.items():
        if sid in referenced_by_col["bands"]:
            for mpid in upd_info.get("member_pids") or []:
                referenced_by_col["people"].add(str(mpid))

    created_stubs: list[str] = []
    for (col, sid), stub_info in stub_defs_by_col_id.items():
        if sid not in referenced_by_col.get(col, set()):
            continue
        stub_abs = root / stub_info["rel_path"]
        if not stub_abs.exists():
            stub_abs.parent.mkdir(parents=True, exist_ok=True)
            stub_abs.write_text(stub_info["markdown"], encoding="utf-8")
            created_stubs.append(stub_info["rel_path"])

    updated_bands: list[str] = []
    for sid, upd_info in band_member_updates.items():
        if sid not in referenced_by_col.get("bands", set()):
            continue
        upd_info["path"].write_text(upd_info["markdown"], encoding="utf-8")
        updated_bands.append(upd_info["rel_path"])

    for tail_k, tail_v in orig_fm.items():
        if (
            tail_k not in new_fm
            and tail_k not in GLOBAL_LIST_TAG_KEYS
            and tail_k not in ("segments", "clip_id", "review_status", "song", "songs", "band", "bands", "performers")
        ):
            new_fm[tail_k] = tail_v

    updated_md = dump_yaml_frontmatter_and_body(new_fm, body=orig_body)
    clip_modified = updated_md != orig_text
    if clip_modified:
        clip_path.write_text(updated_md, encoding="utf-8")

    if ordered_segs:
        summary_md = f"- **Clip Segments Updated:** `{os.path.relpath(clip_path, root)}` ({len(ordered_segs)} total segment(s))\n"
    else:
        summary_md = f"- **Clip Tags Updated:** `{os.path.relpath(clip_path, root)}`\n"
    if created_stubs:
        summary_md += f"- **New Stub Pages Created:** {', '.join(f'`{s}`' for s in created_stubs)}\n"
    for b_rel in updated_bands:
        summary_md += f"- **Band Members Updated:** `{b_rel}`\n"
    return created_stubs, clip_modified, summary_md


def _clean_fenced_yaml(raw_str: str) -> str:
    cleaned = str(raw_str or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:ya?ml)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    return cleaned


def _validate_and_normalize_bar_list(
    raw_bars: Any,
    default_bpb: float | int,
    catalog_ids: dict[str, set[str]],
    ctx_prefix: str,
) -> tuple[list[Any], int]:
    if not isinstance(raw_bars, list) or not raw_bars:
        raise ValueError(f"{ctx_prefix} must include a non-empty `bars` list.")
    out_bars: list[Any] = []
    for idx, bar in enumerate(raw_bars, 1):
        b_ctx = f"{ctx_prefix}.bars[{idx}]"
        if isinstance(bar, str):
            mv = sanitize_no_email(bar.strip())
            if not mv:
                raise ValueError(f"{b_ctx}: move string cannot be empty.")
            out_bars.append(mv)
            continue
        if not isinstance(bar, dict):
            raise ValueError(f"{b_ctx}: expected a move string or mapping object.")
        if "phrases" in bar:
            raise ValueError(f"{b_ctx}: nested `phrases` is not supported; use a flat `bars` list.")

        raw_beats = bar.get("beats", default_bpb)
        if isinstance(raw_beats, bool) or not isinstance(raw_beats, (int, float)) or raw_beats <= 0 or raw_beats > 64:
            raise ValueError(f"{b_ctx}: `beats` must be a positive number <= 64.")
        bar_beats: int | float = int(raw_beats) if float(raw_beats).is_integer() else round(float(raw_beats), 2)
        phrase_break = bool(bar.get("phrase_break"))

        if "splits" in bar and bar["splits"] is not None:
            raw_splits = bar["splits"]
            if not isinstance(raw_splits, list) or not raw_splits:
                raise ValueError(f"{b_ctx}.splits must be a non-empty list.")
            norm_splits: list[dict[str, Any]] = []
            beat_sum = 0.0
            for s_idx, sp in enumerate(raw_splits, 1):
                s_ctx = f"{b_ctx}.splits[{s_idx}]"
                if not isinstance(sp, dict):
                    raise ValueError(f"{s_ctx}: split entry must be an object with `move` and `beats`.")
                sp_mv = sanitize_no_email(str(sp.get("move") or "").strip())
                if not sp_mv:
                    raise ValueError(f"{s_ctx}: `move` is required.")
                sp_b_raw = sp.get("beats")
                if isinstance(sp_b_raw, bool) or not isinstance(sp_b_raw, (int, float)) or sp_b_raw <= 0:
                    raise ValueError(f"{s_ctx}: `beats` must be a positive number.")
                sp_b: int | float = int(sp_b_raw) if float(sp_b_raw).is_integer() else round(float(sp_b_raw), 2)
                beat_sum += float(sp_b)
                sp_out: dict[str, Any] = {"move": sp_mv, "beats": sp_b}
                if sp.get("jazz"):
                    j_slug = slugify_collection_id(str(sp["jazz"]), sep="_")
                    j_dash = slugify_collection_id(str(sp["jazz"]), sep="-")
                    if str(sp["jazz"]) in catalog_ids["jazz"]:
                        sp_out["jazz"] = str(sp["jazz"])
                    elif j_slug in catalog_ids["jazz"]:
                        sp_out["jazz"] = j_slug
                    elif j_dash in catalog_ids["jazz"]:
                        sp_out["jazz"] = j_dash
                    else:
                        raise ValueError(f"{s_ctx}: unknown `jazz` move ID `{sp['jazz']}`.")
                if sp.get("aerial"):
                    a_dash = slugify_collection_id(str(sp["aerial"]), sep="-")
                    a_slug = slugify_collection_id(str(sp["aerial"]), sep="_")
                    if str(sp["aerial"]) in catalog_ids["aerials"]:
                        sp_out["aerial"] = str(sp["aerial"])
                    elif a_dash in catalog_ids["aerials"]:
                        sp_out["aerial"] = a_dash
                    elif a_slug in catalog_ids["aerials"]:
                        sp_out["aerial"] = a_slug
                    else:
                        raise ValueError(f"{s_ctx}: unknown `aerial` move ID `{sp['aerial']}`.")
                if sp.get("link") is False:
                    sp_out["link"] = False
                if sp.get("note"):
                    n_clean = sanitize_no_email(str(sp["note"]).replace("\n", " ").strip())
                    if n_clean:
                        sp_out["note"] = n_clean
                norm_splits.append(sp_out)

            if abs(beat_sum - float(bar_beats)) > 0.01:
                raise ValueError(
                    f"{b_ctx}: split beats sum to {beat_sum:g}, expected bar `beats` ({bar_beats})."
                )
            b_split_out: dict[str, Any] = {"beats": bar_beats}
            if phrase_break:
                b_split_out["phrase_break"] = True
            b_split_out["splits"] = norm_splits
            out_bars.append(b_split_out)
        else:
            mv = sanitize_no_email(str(bar.get("move") or "").strip())
            if not mv:
                raise ValueError(f"{b_ctx}: `move` is required.")
            note_clean = sanitize_no_email(str(bar.get("note") or "").replace("\n", " ").strip()) if bar.get("note") else ""
            j_val = ""
            if bar.get("jazz"):
                j_slug = slugify_collection_id(str(bar["jazz"]), sep="_")
                j_dash = slugify_collection_id(str(bar["jazz"]), sep="-")
                if str(bar["jazz"]) in catalog_ids["jazz"]:
                    j_val = str(bar["jazz"])
                elif j_slug in catalog_ids["jazz"]:
                    j_val = j_slug
                elif j_dash in catalog_ids["jazz"]:
                    j_val = j_dash
                else:
                    raise ValueError(f"{b_ctx}: unknown `jazz` move ID `{bar['jazz']}`.")
            a_val = ""
            if bar.get("aerial"):
                a_dash = slugify_collection_id(str(bar["aerial"]), sep="-")
                a_slug = slugify_collection_id(str(bar["aerial"]), sep="_")
                if str(bar["aerial"]) in catalog_ids["aerials"]:
                    a_val = str(bar["aerial"])
                elif a_dash in catalog_ids["aerials"]:
                    a_val = a_dash
                elif a_slug in catalog_ids["aerials"]:
                    a_val = a_slug
                else:
                    raise ValueError(f"{b_ctx}: unknown `aerial` move ID `{bar['aerial']}`.")
            link_false = bar.get("link") is False
            if bar_beats == default_bpb and not note_clean and not j_val and not a_val and not link_false and not phrase_break:
                out_bars.append(mv)
            else:
                b_out: dict[str, Any] = {"move": mv}
                if bar_beats != default_bpb:
                    b_out["beats"] = bar_beats
                if j_val:
                    b_out["jazz"] = j_val
                if a_val:
                    b_out["aerial"] = a_val
                if link_false:
                    b_out["link"] = False
                if note_clean:
                    b_out["note"] = note_clean
                if phrase_break:
                    b_out["phrase_break"] = True
                out_bars.append(b_out)

    return out_bars, len(out_bars)


def apply_routine_sequence_payload(
    routine_id: str,
    routine_title: str,
    is_new_routine: bool,
    raw_yaml_str: str,
    repo_dir: str | Path = ".",
) -> tuple[list[str], list[str], str]:
    """
    Validate and write `_data/routines/<routine_id>.yml` (plus optional frontmatter-only `_routines/<routine_id>.md` stub).
    Returns (created_relpaths, modified_relpaths, summary_markdown).
    """
    cleaned = _clean_fenced_yaml(raw_yaml_str)
    if not cleaned:
        raise ValueError("Missing routine choreography YAML in `---ROUTINE YAML---` section.")
    try:
        payload = yaml.safe_load(cleaned)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in `---ROUTINE YAML---`: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("Routine YAML must be a mapping object.")
    if "phrases" in payload:
        raise ValueError("Nested `phrases:` is not supported; use a flat `bars:` list.")

    root = Path(repo_dir)
    catalog_ids = build_repo_catalog(root)
    r_slug = slugify_collection_id(routine_id, sep="_")
    if not r_slug:
        raise ValueError("Valid `Routine-ID` is required.")

    created_rel: list[str] = []
    modified_rel: list[str] = []

    if r_slug not in catalog_ids["routines"]:
        if not is_new_routine:
            raise ValueError(
                f"Routine `{r_slug}` does not exist in `_routines/`. Enable new routine creation with a title to create a stub."
            )
        clean_title = sanitize_no_email(str(routine_title or "").strip())
        if not clean_title:
            raise ValueError("`Routine-Title` is required when proposing a new routine.")
        stub_rel = f"_routines/{r_slug}.md"
        stub_abs = root / stub_rel
        if not stub_abs.exists():
            stub_abs.parent.mkdir(parents=True, exist_ok=True)
            stub_md = dump_yaml_frontmatter_and_body({"layout": "post", "title": clean_title, "clips": []}, body="")
            stub_abs.write_text(stub_md, encoding="utf-8")
            created_rel.append(stub_rel)

    raw_bpb = payload.get("beats_per_bar", 8)
    if isinstance(raw_bpb, bool) or not isinstance(raw_bpb, (int, float)) or raw_bpb < 1 or raw_bpb > 32:
        raise ValueError("`beats_per_bar` must be between 1 and 32.")
    bpb: int | float = int(raw_bpb) if float(raw_bpb).is_integer() else round(float(raw_bpb), 2)

    raw_bpp = payload.get("bars_per_phrase", 4)
    if isinstance(raw_bpp, bool) or not isinstance(raw_bpp, int) or raw_bpp < 1 or raw_bpp > 32:
        raise ValueError("`bars_per_phrase` must be an integer between 1 and 32.")

    normalized: dict[str, Any] = {
        "beats_per_bar": bpb,
        "bars_per_phrase": raw_bpp,
    }
    if payload.get("default_bpm") is not None:
        raw_bpm = payload["default_bpm"]
        if isinstance(raw_bpm, bool) or not isinstance(raw_bpm, (int, float)) or raw_bpm < 40 or raw_bpm > 350:
            raise ValueError("`default_bpm` must be between 40 and 350.")
        normalized["default_bpm"] = int(raw_bpm) if float(raw_bpm).is_integer() else round(float(raw_bpm), 1)

    total_bars = 0
    if "sections" in payload and payload["sections"] is not None:
        raw_secs = payload["sections"]
        if not isinstance(raw_secs, list) or not raw_secs:
            raise ValueError("`sections` must be a non-empty list when provided.")
        norm_secs: list[dict[str, Any]] = []
        for s_idx, sec in enumerate(raw_secs, 1):
            s_ctx = f"sections[{s_idx}]"
            if not isinstance(sec, dict):
                raise ValueError(f"{s_ctx} must be an object.")
            if "phrases" in sec:
                raise ValueError(f"{s_ctx}: nested `phrases:` is not supported; use a flat `bars:` list.")
            s_title = sanitize_no_email(str(sec.get("title") or "").strip())
            s_id = slugify_collection_id(str(sec.get("id") or s_title or f"section_{s_idx}"), sep="_")
            sec_out: dict[str, Any] = {"id": s_id, "title": s_title}
            if sec.get("bars_per_phrase") is not None:
                sbpp = sec["bars_per_phrase"]
                if isinstance(sbpp, bool) or not isinstance(sbpp, int) or sbpp < 1 or sbpp > 32:
                    raise ValueError(f"{s_ctx}.bars_per_phrase must be an integer between 1 and 32.")
                if sbpp != raw_bpp:
                    sec_out["bars_per_phrase"] = sbpp
            if sec.get("phrase_labels") is not None:
                pls = sec["phrase_labels"]
                if not isinstance(pls, list):
                    raise ValueError(f"{s_ctx}.phrase_labels must be a list of strings.")
                sec_out["phrase_labels"] = [sanitize_no_email(str(x).strip()) for x in pls]
            bars_out, cnt = _validate_and_normalize_bar_list(sec.get("bars"), bpb, catalog_ids, s_ctx)
            sec_out["bars"] = bars_out
            total_bars += cnt
            norm_secs.append(sec_out)
        normalized["sections"] = norm_secs
    elif "bars" in payload and payload["bars"] is not None:
        if payload.get("phrase_labels") is not None:
            if not isinstance(payload["phrase_labels"], list):
                raise ValueError("`phrase_labels` must be a list of strings.")
            normalized["phrase_labels"] = [sanitize_no_email(str(x).strip()) for x in payload["phrase_labels"]]
        bars_out, total_bars = _validate_and_normalize_bar_list(payload["bars"], bpb, catalog_ids, "routine")
        normalized["bars"] = bars_out
    else:
        raise ValueError("Routine YAML must define either `sections:` or top-level `bars:`.")

    data_rel = f"_data/routines/{r_slug}.yml"
    data_abs = root / data_rel
    existed = data_abs.exists()
    orig_text = data_abs.read_text(encoding="utf-8") if existed else ""
    new_text = yaml.dump(
        normalized,
        Dumper=_ClipSafeDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=1000,
    )
    if new_text != orig_text:
        data_abs.parent.mkdir(parents=True, exist_ok=True)
        data_abs.write_text(new_text, encoding="utf-8")
        if existed:
            modified_rel.append(data_rel)
        else:
            created_rel.append(data_rel)

    summary_md = f"- **Routine Sequence:** `{data_rel}` ({total_bars} bar(s))\n"
    if f"_routines/{r_slug}.md" in created_rel:
        summary_md += f"- **New Routine Stub:** `_routines/{r_slug}.md`\n"
    return created_rel, modified_rel, summary_md


def apply_routine_sync_payload(
    clip_file: str | Path,
    raw_sync_yaml_str: str,
    routine_id_meta: str = "",
    repo_dir: str | Path = ".",
) -> tuple[list[str], bool, str]:
    """
    Validate and write `routine_sync:` into an existing YouTube clip markdown file.
    Returns (extra_modified_files, clip_modified, summary_markdown).
    """
    cleaned = _clean_fenced_yaml(raw_sync_yaml_str)
    if not cleaned:
        raise ValueError("Missing calibration YAML in `---ROUTINE SYNC YAML---` section.")
    try:
        parsed = yaml.safe_load(cleaned)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in `---ROUTINE SYNC YAML---`: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Routine sync payload must be a YAML mapping.")
    if isinstance(parsed.get("routine_sync"), dict):
        parsed = parsed["routine_sync"]

    root = Path(repo_dir)
    clip_path = Path(clip_file)
    if not clip_path.is_absolute():
        clip_path = root / clip_path
    if not clip_path.is_file():
        raise ValueError(f"Target clip file `{clip_file}` does not exist.")

    orig_text = clip_path.read_text(encoding="utf-8")
    orig_fm, orig_body = load_yaml_frontmatter_and_body(clip_path)
    if not orig_fm.get("youtube_id"):
        raise ValueError("Routine Karaoke sync is supported for YouTube clips only (`youtube_id` required).")

    catalog_ids = build_repo_catalog(root)
    r_slug = slugify_collection_id(str(parsed.get("routine") or routine_id_meta or ""), sep="_")
    if not r_slug:
        raise ValueError("`routine` identifier is required in `routine_sync`.")
    has_routine_doc = r_slug in catalog_ids["routines"]
    has_routine_data = (root / "_data" / "routines" / f"{r_slug}.yml").is_file()
    if not has_routine_doc and not has_routine_data:
        raise ValueError(f"Unknown routine `{r_slug}` (not found in `_routines/` or `_data/routines/`).")

    raw_st = parsed.get("start_time")
    if raw_st is None or isinstance(raw_st, bool):
        raise ValueError("`start_time` is required in `routine_sync`.")
    try:
        st_val = float(raw_st) if isinstance(raw_st, (int, float)) else float(str(raw_st).strip().rstrip("s"))
    except ValueError as exc:
        raise ValueError(f"Invalid `start_time`: {raw_st!r}") from exc
    if st_val < 0:
        raise ValueError("`start_time` must be >= 0.")

    raw_bpm = parsed.get("bpm")
    if raw_bpm is None or isinstance(raw_bpm, bool) or not isinstance(raw_bpm, (int, float)):
        raise ValueError("`bpm` is required and must be a number.")
    bpm_val = float(raw_bpm)
    if bpm_val < 40 or bpm_val > 350:
        raise ValueError("`bpm` must be between 40 and 350.")

    sync_out: dict[str, Any] = {
        "routine": r_slug,
        "start_time": int(st_val) if st_val.is_integer() else round(st_val, 2),
        "bpm": int(bpm_val) if bpm_val.is_integer() else round(bpm_val, 1),
    }

    if parsed.get("lookahead_beats") is not None:
        lb = parsed["lookahead_beats"]
        if isinstance(lb, bool) or not isinstance(lb, (int, float)) or lb < 0 or lb > 16:
            raise ValueError("`lookahead_beats` must be between 0 and 16.")
        lb_clean = int(lb) if float(lb).is_integer() else round(float(lb), 1)
        if lb_clean != 2:
            sync_out["lookahead_beats"] = lb_clean

    if parsed.get("sections") is not None:
        secs = parsed["sections"]
        if not isinstance(secs, list):
            raise ValueError("`sections` in `routine_sync` must be a list of section IDs.")
        clean_secs = [slugify_collection_id(str(s), sep="_") for s in secs if str(s).strip()]
        if clean_secs:
            sync_out["sections"] = clean_secs

    if parsed.get("anchors") is not None:
        raw_anchors = parsed["anchors"]
        if not isinstance(raw_anchors, list):
            raise ValueError("`anchors` in `routine_sync` must be a list.")
        clean_anchors: list[dict[str, Any]] = []
        prev_bar = 0
        prev_time = -1.0
        for a_idx, anc in enumerate(raw_anchors, 1):
            if not isinstance(anc, dict):
                raise ValueError(f"anchors[{a_idx}] must be an object with `bar` and `time`.")
            b_raw = anc.get("bar")
            t_raw = anc.get("time")
            if isinstance(b_raw, bool) or not isinstance(b_raw, int) or b_raw < 1:
                raise ValueError(f"anchors[{a_idx}].bar must be an integer >= 1.")
            if isinstance(t_raw, bool) or not isinstance(t_raw, (int, float)) or float(t_raw) < 0:
                raise ValueError(f"anchors[{a_idx}].time must be a number >= 0.")
            t_f = float(t_raw)
            if b_raw <= prev_bar:
                raise ValueError(f"anchors[{a_idx}].bar ({b_raw}) must be strictly greater than previous bar ({prev_bar}).")
            if t_f <= prev_time:
                raise ValueError(f"anchors[{a_idx}].time ({t_f}) must be strictly greater than previous time ({prev_time}).")
            prev_bar = b_raw
            prev_time = t_f
            clean_anchors.append({
                "bar": b_raw,
                "time": int(t_f) if t_f.is_integer() else round(t_f, 2),
            })
        if clean_anchors:
            sync_out["anchors"] = clean_anchors

    new_fm = {k: v for k, v in orig_fm.items() if k != "clip_id"}
    new_fm["routine_sync"] = sync_out
    updated_md = dump_yaml_frontmatter_and_body(new_fm, body=orig_body)
    clip_modified = updated_md != orig_text
    if clip_modified:
        clip_path.write_text(updated_md, encoding="utf-8")

    rel_clip = os.path.relpath(clip_path, root)
    anchor_info = f", {len(sync_out.get('anchors', []))} anchor(s)" if sync_out.get("anchors") else ""
    summary_md = (
        f"- **Clip Routine Sync Updated:** `{rel_clip}` "
        f"(routine `{r_slug}`, start `{sync_out['start_time']}s`, `{sync_out['bpm']} BPM`{anchor_info})\n"
    )
    return [], clip_modified, summary_md


def validate_all_clips(repo_dir: str | Path = ".") -> list[str]:
    """Validate all `_clips/*.md` files for filename compliance, forbidden `clip_id`/`slug` keys, timestamp bounds, and cross-references."""
    root = Path(repo_dir)
    catalog_ids = build_repo_catalog(root)
    errors: list[str] = []
    clips_dir = root / "_clips"
    if not clips_dir.is_dir():
        return errors

    for entry in sorted(clips_dir.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_dir() or entry.suffix != ".md":
            errors.append(f"{entry}: `_clips/` must contain flat `.md` clip files only.")

    for clip_path in sorted(clips_dir.glob("*.md")):
        if not is_compliant_clip_stem(clip_path.stem):
            errors.append(
                f"{clip_path}: non-compliant clip filename stem {clip_path.stem!r} "
                f"(must be lowercase `[a-z0-9_-]+` starting with `[a-z0-9]` and not `YYYY-MM-DD-` prefixed)."
            )
        meta, _ = load_yaml_frontmatter_and_body(clip_path)
        if not meta:
            errors.append(f"{clip_path}: missing or empty YAML frontmatter.")
            continue
        if "clip_id" in meta:
            errors.append(
                f"{clip_path}: frontmatter must not define `clip_id` (clip ID is derived from filename `{clip_path.stem}`)."
            )
        if "slug" in meta:
            errors.append(
                f"{clip_path}: frontmatter must not override `slug` (must match filename `{clip_path.stem}`)."
            )
        if meta.get("clip_type") and str(meta["clip_type"]) not in VALID_CLIP_TYPES:
            errors.append(f"{clip_path}: invalid clip_type {meta['clip_type']!r}.")
        if meta.get("event") and str(meta["event"]) not in catalog_ids["events"]:
            errors.append(f"{clip_path}: event {meta['event']!r} not found in _events/.")
        for legacy_mk, repl_mk in (("songs", "song"), ("band", "performers"), ("bands", "performers")):
            if legacy_mk in meta:
                errors.append(f"{clip_path}: top-level `{legacy_mk}` is not allowed; use `{repl_mk}`.")
        for sk, scol in GLOBAL_SCALAR_MUSIC_KEYS.items():
            if sk in meta and meta[sk] is not None:
                if not isinstance(meta[sk], str) or not meta[sk].strip():
                    errors.append(f"{clip_path}: top-level `{sk}` must be a non-empty string slug.")
                elif meta[sk].strip() not in catalog_ids[scol]:
                    errors.append(f"{clip_path}: top-level `{sk}` slug {meta[sk]!r} not found in _{scol}/.")
        all_performer_ids = catalog_ids["people"] | catalog_ids["bands"]
        if "performers" in meta and meta["performers"] is not None:
            if not isinstance(meta["performers"], list):
                errors.append(f"{clip_path}: top-level `performers` must be a list of performer slugs.")
            else:
                for pitem in meta["performers"]:
                    if not isinstance(pitem, str) or not pitem.strip():
                        errors.append(f"{clip_path}: top-level `performers` entry {pitem!r} must be a non-empty string slug.")
                    elif pitem.strip() not in all_performer_ids:
                        errors.append(
                            f"{clip_path}: top-level `performers` slug {pitem!r} not found in _people/ or _bands/."
                        )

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
                    errors.append(f"{clip_path}: top-level `{gk}` contains interval object {item!r}.")
                elif str(item) not in catalog_ids[gk]:
                    errors.append(f"{clip_path}: top-level `{gk}` slug {item!r} not found in _{gk}/.")

        if "review_status" in meta and meta["review_status"] is not None:
            try:
                normalize_review_status_map(meta["review_status"], "review_status")
            except ValueError as exc:
                errors.append(f"{clip_path}: {exc}")

        seen_sids: set[str] = set()
        for idx, seg in enumerate(meta.get("segments") or [], 1):
            if not isinstance(seg, dict):
                errors.append(f"{clip_path}: segment #{idx} is not a mapping.")
                continue
            sid = str(seg.get("id") or "").strip()
            if not sid:
                errors.append(f"{clip_path}: segment #{idx} missing `id`.")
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
                    if isinstance(tval, dict) or str(tval) not in catalog_ids[tk]:
                        errors.append(f"{clip_path}: segment {sid or idx} `{tk}` invalid/missing slug {tval!r}.")
            for legacy_mk, repl_mk in (("songs", "song"), ("band", "performers"), ("bands", "performers")):
                if legacy_mk in seg:
                    errors.append(
                        f"{clip_path}: segment {sid or idx} `{legacy_mk}` is not allowed; use `{repl_mk}`."
                    )
            for sk, scol in SEGMENT_SCALAR_ENTITY_KEYS.items():
                if sk in seg and seg[sk] is not None:
                    if not isinstance(seg[sk], str) or not seg[sk].strip():
                        errors.append(f"{clip_path}: segment {sid or idx} `{sk}` must be a non-empty string slug.")
                    elif seg[sk].strip() not in catalog_ids[scol]:
                        errors.append(f"{clip_path}: segment {sid or idx} `{sk}` invalid/missing slug {seg[sk]!r}.")
            if "performers" in seg and seg["performers"] is not None:
                if not isinstance(seg["performers"], list):
                    errors.append(f"{clip_path}: segment {sid or idx} `performers` must be a list of performer slugs.")
                else:
                    for pval in seg["performers"]:
                        if not isinstance(pval, str) or not pval.strip():
                            errors.append(
                                f"{clip_path}: segment {sid or idx} `performers` entry {pval!r} must be a non-empty string slug."
                            )
                        elif pval.strip() not in all_performer_ids:
                            errors.append(
                                f"{clip_path}: segment {sid or idx} `performers` invalid/missing slug {pval!r}."
                            )
    return errors


def validate_all_bands(repo_dir: str | Path = ".") -> list[str]:
    """Validate all `_bands/*.md` files for filename compliance, forbidden `slug` key, and `people:` member references."""
    root = Path(repo_dir)
    catalog_ids = build_repo_catalog(root)
    errors: list[str] = []
    bands_dir = root / "_bands"
    if not bands_dir.is_dir():
        return errors

    for entry in sorted(bands_dir.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_dir() or entry.suffix != ".md":
            errors.append(f"{entry}: `_bands/` must contain flat `.md` band files only.")

    people_ids: set[str] = set()
    people_titles: dict[str, Path] = {}
    people_dir = root / "_people"
    if people_dir.is_dir():
        for p_md in sorted(people_dir.rglob("*.md")):
            if p_md.name.startswith("."):
                continue
            people_ids.add(p_md.stem)
            p_fm, _ = load_yaml_frontmatter_and_body(p_md)
            if p_fm.get("slug"):
                people_ids.add(str(p_fm["slug"]).strip())
            if p_fm.get("person_id"):
                people_ids.add(str(p_fm["person_id"]).strip())
            p_title = str(p_fm.get("title") or "").strip()
            p_norm_t = slugify_collection_id(p_title, "_") if p_title else ""
            if p_norm_t:
                people_titles.setdefault(p_norm_t, p_md)

    for band_path in sorted(bands_dir.glob("*.md")):
        if band_path.name.startswith("."):
            continue
        if not is_compliant_clip_stem(band_path.stem):
            errors.append(
                f"{band_path}: non-compliant band filename stem {band_path.stem!r} "
                f"(must be lowercase `[a-z0-9_-]+` starting with `[a-z0-9]` and not `YYYY-MM-DD-` prefixed)."
            )
        if band_path.stem in people_ids:
            errors.append(
                f"{band_path}: duplicate performer ID `{band_path.stem}` already exists in `_people/`."
            )
        meta, _ = load_yaml_frontmatter_and_body(band_path)
        if not meta:
            errors.append(f"{band_path}: missing or empty YAML frontmatter.")
            continue
        if "slug" in meta:
            errors.append(
                f"{band_path}: frontmatter must not override `slug` (must match filename `{band_path.stem}`)."
            )
        b_title = str(meta.get("title") or "").strip()
        b_norm_t = slugify_collection_id(b_title, "_") if b_title else ""
        if b_norm_t and b_norm_t in people_titles:
            errors.append(
                f"{band_path}: duplicate performer title {b_title!r} collides with `{people_titles[b_norm_t]}`."
            )
        if "people" in meta and meta["people"] is not None:
            raw_people = meta["people"]
            if not isinstance(raw_people, list):
                errors.append(f"{band_path}: `people` must be a list.")
                continue
            for idx, entry in enumerate(raw_people, 1):
                if isinstance(entry, str):
                    pid = entry.strip()
                    if not pid or pid not in catalog_ids["people"]:
                        errors.append(f"{band_path}: `people[{idx}]` slug {entry!r} not found in _people/.")
                elif isinstance(entry, dict):
                    pid = str(entry.get("id") or entry.get("person") or "").strip()
                    cname = str(entry.get("name") or "").strip()
                    if pid:
                        if pid not in catalog_ids["people"]:
                            errors.append(f"{band_path}: `people[{idx}]` id {pid!r} not found in _people/.")
                    elif not cname:
                        errors.append(
                            f"{band_path}: `people[{idx}]` dict must define `id`/`person` or non-empty `name`."
                        )
                else:
                    errors.append(f"{band_path}: `people[{idx}]` must be a person slug string or mapping object.")
    return errors


def post_issue_comment(repo: str, issue_number: str, token: str, body: str) -> bool:
    """Post a comment to a GitHub issue via the GitHub REST API."""
    if not (token and repo and issue_number):
        print("[WARN] Missing repo, issue_number, or token; skipping issue comment.", file=sys.stderr)
        return False

    url = f"https://api.github.com/repos/{repo}/issues/{issue_number}/comments"
    data = json.dumps({"body": body}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "LindyCollection-Submission-Parser",
            "X-GitHub-Api-Version": "2022-11-28"
        },
        method="POST"
    )
    try:
        with urllib.request.urlopen(req) as resp:
            if resp.status in (200, 201):
                print(f"[INFO] Successfully posted comment to issue #{issue_number}.")
                return True
    except Exception as e:
        print(f"[WARN] Failed to post comment on issue #{issue_number}: {e}", file=sys.stderr)
    return False


def set_github_output(name: str, value: str):
    """Write output key-value pair to GITHUB_OUTPUT file supporting multiline values."""
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    with open(output_path, "a", encoding="utf-8") as f:
        if "\n" in value:
            delim = f"DELIM_{os.urandom(8).hex()}"
            f.write(f"{name}<<{delim}\n{value}\n{delim}\n")
        else:
            f.write(f"{name}={value}\n")


def sanitize_no_email(text: str) -> str:
    """Ensure no raw email addresses are present in text."""
    pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
    return re.sub(pattern, lambda m: m.group(0).split('@')[0] or "contributor", text)


def slugify(text: str, max_length: int = 40) -> str:
    """Convert text into a URL/filename-safe slug."""
    text = re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')
    return (text or "content-suggestion")[:max_length].rstrip('-')


def fetch_youtube_upload_date(youtube_id: str) -> str | None:
    """Best-effort fetch of uploadDate from YouTube watch page (matching scripts/add_clip.py)."""
    if not youtube_id or not re.match(r'^[A-Za-z0-9_-]{11}$', youtube_id):
        return None
    url = f"https://www.youtube.com/watch?v={youtube_id}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9"
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            html_str = resp.read().decode("utf-8", errors="ignore")
        match = (
            re.search(r'"uploadDate":"([^"]+)"', html_str)
            or re.search(r'itemprop="uploadDate" content="([^"]+)"', html_str)
            or re.search(r'"datePublished":"([^"]+)"', html_str)
        )
        if match:
            return match.group(1).strip()
    except Exception as e:
        print(f"[INFO] Could not auto-fetch upload_date for {youtube_id}: {e}")
    return None


def parse_instagram_input(raw_id_or_url: str, raw_type: str = "") -> tuple[str, str]:
    """
    Normalize Instagram shortcode and media type ('reel', 'p', 'tv') from either
    a bare shortcode or a full Instagram URL (stripping query params like ?igsh= or ?lqvp=).
    """
    s = (raw_id_or_url or "").strip()
    norm_type = (raw_type or "").strip().lower()
    if norm_type == "reels":
        norm_type = "reel"
    if norm_type not in ("reel", "p", "tv"):
        norm_type = ""

    if not s:
        return "", norm_type

    url_match = re.search(
        r'(?:instagram\.com|instagr\.am)/(?:(?!p/|reel/|reels/|tv/|stories/|share/|explore/)[A-Za-z0-9._]+/)?(p|reel|reels|tv)/([A-Za-z0-9_-]+)',
        s,
        re.IGNORECASE,
    )
    if url_match:
        extracted_type = url_match.group(1).lower()
        if extracted_type == "reels":
            extracted_type = "reel"
        shortcode = url_match.group(2)
        return shortcode, (norm_type or extracted_type or "p")

    if re.match(r'^[A-Za-z0-9_-]+$', s):
        return s, (norm_type or "p")

    return "", norm_type


def normalize_target_page(target_page: str) -> str:
    """Normalize target page URL or path to a clean relative path string."""
    if not target_page:
        return ""
    cleaned = target_page.strip()
    if "://" in cleaned:
        cleaned = cleaned.split("://", 1)[1]
        cleaned = cleaned.split("/", 1)[-1] if "/" in cleaned else ""
    cleaned = cleaned.split("?")[0].split("#")[0].strip("/")
    if cleaned.endswith(".html"):
        cleaned = cleaned[:-5]
    elif cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    return cleaned.strip("/")


def find_target_page_file(target_page: str, repo_dir: str = ".") -> str | None:
    """
    Attempt to locate the local markdown file corresponding to target_page URL or path.
    Supports:
    - Root pages (e.g. /historical_figures/ -> historical_figures.md, /about/ -> about.md)
    - Collection items (e.g. /routines/big_apple/ -> _routines/big_apple.md)
    - Aliases (e.g. /solo_jazz/apple_jacks/ -> _jazz/apple_jacks.md)
    - Stems across collections (e.g. big_apple -> _routines/big_apple.md)
    - Frontmatter permalinks and redirect_from lookups
    """
    cleaned = normalize_target_page(target_page)
    if not cleaned or cleaned.lower() == "none":
        return None

    # Path traversal and security sanity checks
    parts = [p for p in cleaned.split("/") if p]
    if any(p == ".." for p in parts):
        return None
    if parts and parts[0] in [".git", ".github", "_site", "lcvenv"]:
        return None

    # 1. Direct file check with or without .md extension
    for ext in ["", ".md"]:
        candidate = os.path.join(repo_dir, cleaned + ext)
        if os.path.isfile(candidate) and candidate.endswith(".md"):
            return os.path.relpath(candidate, repo_dir)

    collections = [
        "_routines", "_aerials", "_jazz", "_historical_clips",
        "_people", "_historical_figures", "_events", "_bands", "_songs", "_clips", "_posts"
    ]
    alias_map = {
        "solo_jazz": "_jazz",
        "jazz": "_jazz",
        "people": "_people",
        "historical_figures": "_people",
        "figures": "_people",
        "historical_clips": "_historical_clips",
        "clips": "_clips",
        "routines": "_routines",
        "aerials": "_aerials",
        "events": "_events",
        "bands": "_bands",
        "songs": "_songs",
        "posts": "_posts"
    }

    # 2. Check path with collection prefix (parts >= 2)
    if len(parts) >= 2:
        col_dir = alias_map.get(parts[0], f"_{parts[0]}")
        item_path = "/".join(parts[1:])
        candidate_paths = [
            os.path.join(repo_dir, "_people", *parts) + ".md",
            os.path.join(repo_dir, col_dir, f"{item_path}.md"),
            os.path.join(repo_dir, f"_{parts[0]}", f"{item_path}.md"),
        ]
        if col_dir == "_people":
            candidate_paths.append(os.path.join(repo_dir, "_people", "historical_figures", f"{item_path}.md"))
        for candidate in dict.fromkeys(candidate_paths):
            if os.path.isfile(candidate):
                return os.path.relpath(candidate, repo_dir)
        # Recursive stem fallback inside target collection directory
        col_root = os.path.join(repo_dir, col_dir)
        if os.path.isdir(col_root) and "/" not in item_path:
            for root, _dirs, files in os.walk(col_root):
                if f"{item_path}.md" in files:
                    return os.path.relpath(os.path.join(root, f"{item_path}.md"), repo_dir)

    # 3. Check single stem (parts == 1)
    elif len(parts) == 1:
        stem = parts[0]
        # Check root page first (e.g. historical_figures.md, solo_jazz.md, about.md)
        candidate = os.path.join(repo_dir, f"{stem}.md")
        if os.path.isfile(candidate):
            return os.path.relpath(candidate, repo_dir)
        # Check inside collections (including nested subdirectories like _people/historical_figures/)
        for col in collections:
            col_root = os.path.join(repo_dir, col)
            direct = os.path.join(col_root, f"{stem}.md")
            if os.path.isfile(direct):
                return os.path.relpath(direct, repo_dir)
            if os.path.isdir(col_root):
                for root, _dirs, files in sorted(os.walk(col_root)):
                    if f"{stem}.md" in files:
                        return os.path.relpath(os.path.join(root, f"{stem}.md"), repo_dir)
        # Check inside posts
        matches = glob.glob(os.path.join(repo_dir, "_posts", f"*-{stem}.md"))
        if matches:
            return os.path.relpath(matches[0], repo_dir)

    # 4. Search frontmatter permalink: or redirect_from: (exact path match, never prefix substring)
    target_slash = f"/{cleaned}/"
    target_no_slash = f"/{cleaned}"
    exact_route_re = re.compile(
        rf"^\s*(?:permalink:|-\s*)\s*['\"]?(?:{re.escape(target_slash)}|{re.escape(target_no_slash)})['\"]?\s*$",
        re.MULTILINE,
    )
    for root, dirs, files in os.walk(repo_dir):
        dirs.sort()
        if any(p in root for p in [".git", "_site", "lcvenv", ".github"]):
            continue
        for f in sorted(files):
            if f.endswith(".md"):
                fpath = os.path.join(root, f)
                try:
                    with open(fpath, "r", encoding="utf-8") as fp:
                        header = fp.read(4096)
                    if ("permalink:" in header or "redirect_from:" in header) and exact_route_re.search(header):
                        return os.path.relpath(fpath, repo_dir)
                except Exception:
                    pass

    return None


def append_content_to_file(file_path: str, content: str) -> bool:
    """Append suggested markdown content to the end of a page markdown file."""
    if not (file_path and os.path.exists(file_path)):
        return False
    with open(file_path, "r", encoding="utf-8") as f:
        existing = f.read()

    stripped_existing = existing.rstrip()
    stripped_content = content.strip()
    if not stripped_content:
        return False

    new_content = f"{stripped_existing}\n\n{stripped_content}\n"
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(new_content)
    print(f"[INFO] Successfully appended content to '{file_path}'.")
    return True


def extract_event_crossref_id(file_path: str) -> str | None:
    """If file_path is an event page using crossref: event, return its crossref_id."""
    if not (file_path and os.path.exists(file_path)):
        return None
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            parts = f.read().split("---", 2)
        if len(parts) >= 3 and re.search(r'^\s*crossref:\s*event\s*$', parts[1], re.MULTILINE):
            m = re.search(r'^\s*crossref_id:\s*([^\s#]+)', parts[1], re.MULTILINE)
            if m:
                return m.group(1).strip().strip("'\"")
    except Exception:
        pass
    return None


def normalize_existing_clip_identifier(raw_clip: str) -> str:
    """Strip URL/path prefixes and `.md` suffix from an `Existing-Clip` identifier."""
    s = (raw_clip or "").strip().strip("/")
    if s.startswith("_clips/"):
        s = s[len("_clips/"):]
    elif s.startswith("clips/"):
        s = s[len("clips/"):]
    if s.lower().endswith(".md"):
        s = s[:-3]
    return s.strip().strip("/")


def is_safe_clip_identifier(ident: str) -> bool:
    """Validate that a clip identifier contains no path traversal or illegal characters."""
    return bool(ident) and ".." not in ident and bool(re.fullmatch(r"[A-Za-z0-9_ -]+", ident))


def resolve_clip_markdown_file(
    clip_identifier: str,
    repo_dir: str | Path = ".",
    youtube_id_hint: str = "",
) -> str | None:
    """
    Resolve an existing clip identifier to a repository-relative `_clips/*.md` path.
    Supports:
      1. Exact filename stem (`_clips/frankie_erin_shim_sham.md`)
      2. Lowercase filename stem (`Frankie_Erin_Shim_Sham` -> `_clips/frankie_erin_shim_sham.md`)
      3. Permalink / `redirect_from` lookup (`FrankieErinShimSham` -> `_clips/frankie_erin_shim_sham.md`)
    """
    del youtube_id_hint
    ident = normalize_existing_clip_identifier(clip_identifier)
    if not is_safe_clip_identifier(ident):
        return None

    root = Path(repo_dir)
    clips_dir = root / "_clips"

    # 1. Exact or lowercase filename stem match
    for cand_stem in dict.fromkeys([ident, ident.lower()]):
        direct = clips_dir / f"{cand_stem}.md"
        if direct.is_file():
            return os.path.relpath(direct, root).replace(os.sep, "/")

    # 2. Permalink / redirect_from fallback (handles legacy PascalCase clip URLs)
    found = find_target_page_file(f"/clips/{ident}/", repo_dir=str(root))
    if found:
        found_abs = root / found
        if found.replace(os.sep, "/").startswith("_clips/") and found_abs.is_file():
            return os.path.relpath(found_abs, root).replace(os.sep, "/")

    if clips_dir.is_dir():
        ident_low = ident.lower()
        for p in sorted(clips_dir.glob("*.md")):
            if p.stem.lower() == ident_low:
                return os.path.relpath(p, root).replace(os.sep, "/")

    return None


def associate_clip_with_file(
    file_path: str,
    clip_id: str,
    aliases: list[str] | None = None,
) -> bool:
    """Add clip_id to clips list in a page markdown frontmatter. Returns True if modified."""
    if not (file_path and os.path.exists(file_path)):
        return False
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    parts = content.split("---", 2)
    if len(parts) < 3:
        return False
    fm_raw, body = parts[1], parts[2]
    check_ids = list(dict.fromkeys([clip_id, *(aliases or [])]))
    for cand_id in check_ids:
        if cand_id and re.search(rf'(?<![\w-]){re.escape(cand_id)}(?![\w-])', fm_raw):
            return False

    bracket_match = re.search(r'clips:\s*\[(.*?)\]', fm_raw, re.DOTALL)
    if bracket_match:
        items = bracket_match.group(1)
        stripped = items.strip().rstrip(',')
        if "\n" in items:
            new_items = f"\n    {stripped},\n    {clip_id},\n"
        else:
            new_items = f"{stripped}, {clip_id}" if stripped else f"{clip_id}"
        new_fm = fm_raw[:bracket_match.start(1)] + new_items + fm_raw[bracket_match.end(1):]
    else:
        dash_match = re.search(r'(clips:\s*\n(?:\s*-\s*[^\n]+\n)+)', fm_raw)
        if dash_match:
            indents = re.findall(r'^([ \t]*)-\s*', dash_match.group(1), re.MULTILINE)
            indent = indents[-1] if indents else "  "
            new_fm = fm_raw[:dash_match.end(1)] + f"{indent}- {clip_id}\n" + fm_raw[dash_match.end(1):]
        else:
            new_fm = fm_raw.rstrip() + f"\nclips:\n  - {clip_id}\n"

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(f"---{new_fm}---{body}")
    print(f"[INFO] Associated clip '{clip_id}' with '{file_path}'.")
    return True


def parse_submission_sections(body: str) -> dict:
    """Extract delimited submission sections."""
    sections = {}
    current_key = None
    buffer = []
    markers = {
        '---LICENSE AGREEMENT---': 'license',
        '---METADATA---': 'metadata',
        '---SUGGESTED CONTENT---': 'content',
        '---SEGMENTS JSON---': 'segments_json',
        '---ROUTINE YAML---': 'routine_yaml',
        '---ROUTINE SYNC YAML---': 'routine_sync_yaml',
        '---END SUBMISSION---': None
    }
    for line in body.split("\n"):
        stripped = line.strip()
        is_marker = False
        for m, k in markers.items():
            if m in stripped:
                if current_key:
                    sections[current_key] = "\n".join(buffer).strip()
                    buffer = []
                current_key = k
                is_marker = True
                break
        if not is_marker and current_key:
            buffer.append(line)
    if current_key and current_key not in sections:
        sections[current_key] = "\n".join(buffer).strip()
    return sections


def main():
    issue_number = os.environ.get("ISSUE_NUMBER", "").strip() or "0"
    issue_title = os.environ.get("ISSUE_TITLE", "").strip()
    issue_body = os.environ.get("ISSUE_BODY", "").replace("\r\n", "\n").replace("\r", "\n")
    github_repo = os.environ.get("GITHUB_REPOSITORY", "lindycollection/www.lindycollection.com").strip()
    github_token = os.environ.get("GITHUB_TOKEN", "").strip()

    print(f"[INFO] Processing submission for Issue #{issue_number}: {issue_title}")
    sections = parse_submission_sections(issue_body)
    license_text = sections.get("license", "")

    # 1. Verify CC-BY-NC-SA 4.0 License Agreement
    has_id = bool(re.search(r'License-Identifier:\s*CC-BY-NC(?:-SA)?-4\.0', license_text, re.IGNORECASE))
    has_agreed = bool(re.search(r'Agreed:\s*YES\b', license_text, re.IGNORECASE))
    if not (has_id and has_agreed):
        print(f"[ERROR] License verification failed (has_id={has_id}, has_agreed={has_agreed})")
        abort_comment = (
            f"👋 Thank you for your contribution to Lindy Collection!\n\n"
            f"⚠️ **Automated Pull Request Aborted: Missing CC-BY-NC-SA 4.0 Sign-off**\n\n"
            f"All submissions require an intact Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC-BY-NC-SA 4.0) agreement:\n"
            f"- `License-Identifier: CC-BY-NC-SA-4.0` (required)\n"
            f"- `Agreed: YES` (required)\n\n"
            f"Please re-submit your suggestion using the [Content Suggestion Form](https://www.lindycollection.com/suggest-changes/) "
            f"or [New Clip Form](https://www.lindycollection.com/suggest-new-clip/) with the license agreement intact."
        )
        post_issue_comment(github_repo, issue_number, github_token, abort_comment)
        set_github_output("status", "aborted")
        set_github_output("abort_reason", "Missing or invalid CC-BY-NC-SA 4.0 license agreement")
        sys.exit(0)

    # 2. Parse Metadata
    meta = {}
    for line in sections.get("metadata", "").split("\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()

    contributor = sanitize_no_email(meta.get("contributor-name") or meta.get("contributor") or "Anonymous Contributor")
    submission_type = meta.get("submission-type", "page-content").lower()
    email_trace_id = meta.get("email-trace-id", "").strip()
    suggested_content = sections.get("content", "").strip()

    branch_name = f"suggestion/issue-{issue_number}"
    created_files = []
    modified_files = []
    associated_page_msg = ""

    # 3. Process Submission by Type
    if submission_type == "clip":
        clip_mode = meta.get("clip-mode", "new").lower()
        if clip_mode == "new":
            clip_id = slugify_collection_id(meta.get("clip-id", ""), sep="_") or f"clip_issue_{issue_number}"
            clip_title = meta.get("title") or meta.get("clip-title") or f"Clip Submission #{issue_number}"
            raw_youtube = meta.get("youtube-id", "").strip()
            raw_instagram = (meta.get("instagram-id") or meta.get("instagram-url") or "").strip()
            raw_instagram_type = meta.get("instagram-type", "").strip()

            youtube_id = ""
            instagram_id = ""
            instagram_type = ""

            if raw_instagram:
                instagram_id, instagram_type = parse_instagram_input(raw_instagram, raw_instagram_type)
            elif raw_youtube and ("instagram.com" in raw_youtube.lower() or "instagr.am" in raw_youtube.lower()):
                instagram_id, instagram_type = parse_instagram_input(raw_youtube, raw_instagram_type)
            elif raw_youtube:
                yt_url_m = re.search(
                    r'(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:embed|shorts|live|v)/|[?&]v=)([A-Za-z0-9_-]{11})(?:[?&#/]|$)',
                    raw_youtube,
                )
                if yt_url_m:
                    youtube_id = yt_url_m.group(1)
                elif re.match(r'^[A-Za-z0-9_-]{11}$', raw_youtube):
                    youtube_id = raw_youtube

            if not youtube_id and not instagram_id:
                print("[ERROR] Missing valid YouTube-ID or Instagram-ID for new clip submission.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"⚠️ **Automated Pull Request Aborted: Invalid or Missing Video Identifier**\n\n"
                    f"New clip submissions must include either a valid 11-character `YouTube-ID` or a public `Instagram-ID` (Post/Reel shortcode).\n\n"
                    f"Please verify your video link and re-submit using the [New Clip Form](https://www.lindycollection.com/suggest-new-clip/)."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", "Missing valid YouTube-ID or Instagram-ID")
                sys.exit(0)

            target_page_raw = meta.get("target-page", "")
            target_pages = [
                p.strip() for p in target_page_raw.split(",")
                if p.strip() and p.strip().lower() != "none"
            ]

            event_val = meta.get("event", "").strip()
            assoc_msgs = []

            # Resolve target pages (and detect event crossref pages before writing clip frontmatter)
            resolved_targets = []
            for tp in target_pages:
                pf = find_target_page_file(tp)
                ev_crossref = extract_event_crossref_id(pf) if pf else None
                if ev_crossref and not event_val:
                    event_val = ev_crossref
                    assoc_msgs.append(f"- **Associated with Event:** `{ev_crossref}` (`{pf}`)\n")
                else:
                    resolved_targets.append((tp, pf))

            # Create _clips/<clip_id>.md (clip ID is encoded in filename, not frontmatter)
            clip_file = os.path.join("_clips", f"{clip_id}.md")
            clip_fm = {
                "layout": "post",
                "title": clip_title,
            }
            if youtube_id:
                clip_fm["youtube_id"] = youtube_id
            elif instagram_id:
                clip_fm["instagram_id"] = instagram_id
                clip_fm["instagram_type"] = instagram_type or "p"

            if meta.get("clip-type"):
                clip_fm["clip_type"] = meta["clip-type"].strip().lower()
            if youtube_id:
                for meta_k, fm_k in (("start-time", "start_time"), ("end-time", "end_time")):
                    raw_t = (meta.get(meta_k) or "").strip()
                    if raw_t:
                        try:
                            clip_fm[fm_k] = parse_timestamp_seconds(raw_t)
                        except ValueError:
                            clip_fm[fm_k] = raw_t
            segments_json_raw = sections.get("segments_json", "").strip()
            if event_val and not segments_json_raw:
                ev_slug = slugify_collection_id(event_val, sep="_")
                repo_events = build_repo_catalog(".")["events"]
                if event_val in repo_events or ev_slug in repo_events:
                    clip_fm["event"] = event_val if event_val in repo_events else ev_slug
                elif ev_slug:
                    ev_title = sanitize_no_email(event_val.strip())
                    if not any(ch.isupper() for ch in ev_title):
                        acronyms = {"ilhc", "alhc", "ulhs", "wnh", "dcss", "nyc", "uk", "us"}
                        ev_title = " ".join(
                            w.upper() if w.lower() in acronyms else w.capitalize()
                            for w in re.split(r"[\s_-]+", ev_title) if w
                        ) or ev_slug
                    segments_json_raw = json.dumps({
                        "global": {"event": ev_slug},
                        "new_stubs": [{"collection": "events", "id": ev_slug, "title": ev_title}],
                    })
            elif event_val:
                clip_fm["event"] = event_val
            upload_date = meta.get("upload-date", "").strip()
            if not upload_date and youtube_id:
                upload_date = fetch_youtube_upload_date(youtube_id) or ""
            if upload_date:
                clip_fm["upload_date"] = upload_date

            clip_body = suggested_content if "No additional clip description" not in suggested_content else ""
            Path(clip_file).parent.mkdir(parents=True, exist_ok=True)
            Path(clip_file).write_text(dump_yaml_frontmatter_and_body(clip_fm, body=clip_body), encoding="utf-8")
            created_files.append(clip_file)

            # Apply optional verified whole-clip tags, segments & stubs when provided for a new clip
            if segments_json_raw:
                try:
                    new_stubs_created, _clip_mod, seg_summary_md = apply_segments_and_stubs_payload(
                        clip_file, segments_json_raw, repo_dir="."
                    )
                except ValueError as exc:
                    print(f"[ERROR] Invalid segments payload on new clip '{clip_id}': {exc}")
                    abort_comment = (
                        f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                        f"⚠️ **Automated Pull Request Aborted: Invalid Segment Metadata**\n\n"
                        f"{exc}\n\n"
                        f"Please verify your segment timestamps and tags in the [Clip Form](https://www.lindycollection.com/suggest-new-clip/) and re-submit."
                    )
                    post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                    set_github_output("status", "aborted")
                    set_github_output("abort_reason", str(exc))
                    sys.exit(0)
                for st_path in new_stubs_created:
                    if st_path not in created_files:
                        created_files.append(st_path)
                for line in seg_summary_md.splitlines():
                    if "**Band Members Updated:**" in line:
                        for b_path in re.findall(r"`([^`]+)`", line):
                            if b_path not in modified_files:
                                modified_files.append(b_path)
                assoc_msgs.append(seg_summary_md)

            # Associate with target page(s) if provided
            for tp, page_file in resolved_targets:
                if page_file and associate_clip_with_file(page_file, clip_id):
                    if page_file not in modified_files:
                        modified_files.append(page_file)
                    assoc_msgs.append(f"- **Associated with Page:** `{page_file}`\n")
                elif page_file:
                    assoc_msgs.append(f"- **Target Page:** `{page_file}` (clip already present)\n")
                else:
                    assoc_msgs.append(f"- **Target Page:** `{tp}` (page file not found, clip created)\n")
            associated_page_msg = "".join(assoc_msgs)

            summary = f"New Clip: {clip_title} ({clip_id})"
            pr_title = f"[New Clip] {clip_title} ({clip_id}) (Closes #{issue_number})"
            source_id_line = (
                f"YouTube ID: {youtube_id}"
                if youtube_id
                else f"Instagram ID: {instagram_id} ({instagram_type or 'p'})"
            )
            commit_msg = (
                f"Add new clip: {clip_title} ({clip_id})\n\n"
                f"Contributor: {contributor}\n"
                f"{source_id_line}\n\n"
                f"License: CC-BY-NC-SA-4.0"
            )

        elif clip_mode == "edit-segments":
            existing_clip = normalize_existing_clip_identifier(meta.get("existing-clip", ""))
            if not is_safe_clip_identifier(existing_clip):
                print(f"[ERROR] Invalid Existing-Clip identifier: {existing_clip!r}")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"⚠️ **Automated Pull Request Aborted: Invalid Clip Identifier**\n\n"
                    f"Could not resolve `Existing-Clip: {existing_clip}`.\n\n"
                    f"Please select an existing YouTube clip in the [Clip & Segment Form](https://www.lindycollection.com/suggest-new-clip/?mode=edit-segments)."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", f"Invalid Existing-Clip identifier '{existing_clip}'")
                sys.exit(0)

            clip_file = resolve_clip_markdown_file(
                existing_clip,
                repo_dir=".",
                youtube_id_hint=meta.get("youtube-id", "").strip(),
            )
            if not clip_file:
                print(f"[ERROR] Clip matching '{existing_clip}' not found in _clips/.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"⚠️ **Automated Pull Request Aborted: Clip Not Found**\n\n"
                    f"Could not find an existing clip matching `{existing_clip}` in `_clips/`."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", f"Clip '{existing_clip}' not found")
                sys.exit(0)

            clip_stem = Path(clip_file).stem
            clip_url_param = urllib.parse.quote(clip_stem)
            segments_json_raw = sections.get("segments_json", "").strip() or suggested_content
            try:
                new_stubs_created, clip_mod, seg_summary_md = apply_segments_and_stubs_payload(
                    clip_file, segments_json_raw, repo_dir="."
                )
            except ValueError as exc:
                print(f"[ERROR] Invalid segments payload for '{clip_stem}': {exc}")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"⚠️ **Automated Pull Request Aborted: Invalid Segment Metadata**\n\n"
                    f"{exc}\n\n"
                    f"Please review your segment timestamps and tags in the [Segment Editor](https://www.lindycollection.com/suggest-new-clip/?mode=edit-segments&clip={clip_url_param}) and re-submit."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", str(exc))
                sys.exit(0)

            has_band_member_updates = "**Band Members Updated:**" in seg_summary_md
            if not clip_mod and not new_stubs_created and not has_band_member_updates:
                print(f"[INFO] No segment or stub changes produced for '{clip_stem}'.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"ℹ️ **Pull Request Not Needed: No Changes Detected**\n\n"
                    f"The submitted segments for `{clip_stem}` already match the current archive."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", f"No segment changes for '{clip_stem}'")
                sys.exit(0)

            if clip_mod:
                modified_files.append(clip_file)
            for line in seg_summary_md.splitlines():
                if "**Band Members Updated:**" in line:
                    for b_path in re.findall(r"`([^`]+)`", line):
                        if b_path not in modified_files:
                            modified_files.append(b_path)
            for st_path in new_stubs_created:
                created_files.append(st_path)
            associated_page_msg = seg_summary_md

            fm_now, _ = load_yaml_frontmatter_and_body(clip_file)
            clip_title_disp = str(fm_now.get("title") or clip_stem)
            summary = sanitize_no_email(meta.get("summary") or f"Update segments for {clip_title_disp} ({clip_stem})")
            pr_title = f"[Clip Segments] {clip_title_disp} ({clip_stem}) (Closes #{issue_number})"
            commit_msg = (
                f"Update segments for {clip_title_disp} ({clip_stem})\n\n"
                f"Contributor: {contributor}\n"
                f"Clip-ID: {clip_stem}\n\n"
                f"License: CC-BY-NC-SA-4.0"
            )

        else:  # link-existing
            existing_clip = normalize_existing_clip_identifier(meta.get("existing-clip", ""))
            resolved_clip_md = resolve_clip_markdown_file(existing_clip, repo_dir=".")
            clip_ref_to_link = Path(resolved_clip_md).stem if resolved_clip_md else existing_clip.lower()
            clip_aliases = list(dict.fromkeys([clip_ref_to_link, existing_clip]))

            target_page_raw = meta.get("target-page", "")
            target_pages = [
                p.strip() for p in target_page_raw.split(",")
                if p.strip() and p.strip().lower() != "none"
            ]

            resolved_files = []
            missing_targets = []
            for tp in target_pages:
                pf = find_target_page_file(tp)
                if pf:
                    if pf not in resolved_files:
                        resolved_files.append(pf)
                else:
                    missing_targets.append(tp)

            if not resolved_files:
                print(f"[ERROR] Target page '{target_page_raw}' not found for link-existing clip.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"⚠️ **Automated Pull Request Aborted: Target Page Not Found**\n\n"
                    f"Could not locate an existing site page matching `Target-Page: {target_page_raw}` to associate with clip `{existing_clip}`.\n\n"
                    f"Please verify the target page URL (e.g. `/routines/big_apple/`, `/historical_figures/frankie_manning/`, `/people/...`) "
                    f"and re-submit your suggestion using the [New Clip Form](https://www.lindycollection.com/suggest-new-clip/)."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", f"Target page '{target_page_raw}' not found")
                sys.exit(0)

            assoc_msgs = []
            for page_file in resolved_files:
                if associate_clip_with_file(page_file, clip_ref_to_link, aliases=clip_aliases):
                    modified_files.append(page_file)
                    assoc_msgs.append(f"- **Linked to Page:** `{page_file}`\n")
                else:
                    assoc_msgs.append(f"- **Target Page:** `{page_file}` (clip already present)\n")
            for tp in missing_targets:
                assoc_msgs.append(f"- **Target Page:** `{tp}` (page file not found)\n")

            if not modified_files:
                print(f"[ERROR] Clip '{existing_clip}' already associated with {resolved_files}.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"ℹ️ **Pull Request Not Needed: Clip Already Linked**\n\n"
                    f"The clip `{existing_clip}` is already associated with {', '.join(f'`{p}`' for p in resolved_files)}."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", f"Clip '{existing_clip}' already associated with target page(s)")
                sys.exit(0)

            associated_page_msg = "".join(assoc_msgs)
            pages_label = ", ".join(modified_files)
            summary = f"Link Clip {existing_clip} to {pages_label}"
            pr_title = f"[Link Clip] {existing_clip} to {pages_label} (Closes #{issue_number})"
            commit_msg = (
                f"Link existing clip {existing_clip} to {pages_label}\n\n"
                f"Contributor: {contributor}\n"
                f"Target-Page: {target_page_raw}\n\n"
                f"License: CC-BY-NC-SA-4.0"
            )

    elif submission_type == "routine-sequence":
        routine_id_raw = meta.get("routine-id", "").strip()
        routine_title_raw = sanitize_no_email(meta.get("routine-title", "")).strip()
        is_new_routine = meta.get("is-new-routine", "false").strip().lower() in ("true", "yes", "1")
        routine_yaml_raw = sections.get("routine_yaml", "").strip()
        try:
            seq_created, seq_modified, seq_summary_md = apply_routine_sequence_payload(
                routine_id=routine_id_raw,
                routine_title=routine_title_raw,
                is_new_routine=is_new_routine,
                raw_yaml_str=routine_yaml_raw,
                repo_dir=".",
            )
        except ValueError as exc:
            print(f"[ERROR] Invalid routine-sequence payload for '{routine_id_raw}': {exc}")
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"⚠️ **Automated Pull Request Aborted: Invalid Routine Sequence**\n\n"
                f"{exc}\n\n"
                f"Please review your choreography YAML in the [Routine Sequence Editor](https://www.lindycollection.com/suggest-routine-sequence/) and re-submit."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", str(exc))
            sys.exit(0)

        if not seq_created and not seq_modified:
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"ℹ️ **Pull Request Not Needed: No Changes Detected**\n\n"
                f"The submitted routine sequence for `{routine_id_raw}` already matches the archive."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", f"No routine sequence changes for '{routine_id_raw}'")
            sys.exit(0)

        created_files.extend(seq_created)
        modified_files.extend(seq_modified)
        associated_page_msg = seq_summary_md
        r_slug_clean = slugify_collection_id(routine_id_raw, sep="_")
        r_disp = routine_title_raw or r_slug_clean
        summary = sanitize_no_email(meta.get("summary") or f"Routine Sequence: {r_disp} ({r_slug_clean})")
        pr_title = f"[Routine Sequence] {r_disp} ({r_slug_clean}) (Closes #{issue_number})"
        commit_msg = (
            f"Update routine sequence for {r_disp} ({r_slug_clean})\n\n"
            f"Contributor: {contributor}\n"
            f"Routine-ID: {r_slug_clean}\n\n"
            f"License: CC-BY-NC-SA-4.0"
        )

    elif submission_type == "routine-sync":
        existing_clip = normalize_existing_clip_identifier(meta.get("existing-clip", ""))
        if not is_safe_clip_identifier(existing_clip):
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"⚠️ **Automated Pull Request Aborted: Invalid Clip Identifier**\n\n"
                f"Could not resolve `Existing-Clip: {existing_clip}`.\n\n"
                f"Please select an existing YouTube clip in the [Routine Sync Calibrator](https://www.lindycollection.com/calibrate-routine-sync/)."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", f"Invalid Existing-Clip '{existing_clip}'")
            sys.exit(0)

        clip_file = resolve_clip_markdown_file(existing_clip, repo_dir=".")
        if not clip_file:
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"⚠️ **Automated Pull Request Aborted: Clip Not Found**\n\n"
                f"Could not find clip `{existing_clip}` in `_clips/`."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", f"Clip '{existing_clip}' not found")
            sys.exit(0)

        clip_stem = Path(clip_file).stem
        clip_url_param = urllib.parse.quote(clip_stem)
        routine_id_meta = meta.get("routine-id", "").strip()
        sync_yaml_raw = sections.get("routine_sync_yaml", "").strip()
        try:
            extra_mods, clip_mod, sync_summary_md = apply_routine_sync_payload(
                clip_file=clip_file,
                raw_sync_yaml_str=sync_yaml_raw,
                routine_id_meta=routine_id_meta,
                repo_dir=".",
            )
        except ValueError as exc:
            print(f"[ERROR] Invalid routine-sync payload for '{clip_stem}': {exc}")
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"⚠️ **Automated Pull Request Aborted: Invalid Routine Sync Calibration**\n\n"
                f"{exc}\n\n"
                f"Please review your calibration in the [Routine Sync Calibrator](https://www.lindycollection.com/calibrate-routine-sync/?clip={clip_url_param}) and re-submit."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", str(exc))
            sys.exit(0)

        if not clip_mod and not extra_mods:
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"ℹ️ **Pull Request Not Needed: No Changes Detected**\n\n"
                f"The submitted routine sync calibration for `{clip_stem}` already matches the archive."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", f"No routine sync changes for '{clip_stem}'")
            sys.exit(0)

        if clip_mod:
            modified_files.append(clip_file)
        modified_files.extend(extra_mods)
        associated_page_msg = sync_summary_md
        fm_now, _ = load_yaml_frontmatter_and_body(clip_file)
        clip_title_disp = str(fm_now.get("title") or clip_stem)
        summary = sanitize_no_email(meta.get("summary") or f"Calibrate routine sync for {clip_title_disp} ({clip_stem})")
        pr_title = f"[Routine Sync] {clip_title_disp} ({clip_stem}) (Closes #{issue_number})"
        commit_msg = (
            f"Calibrate routine sync for {clip_title_disp} ({clip_stem})\n\n"
            f"Contributor: {contributor}\n"
            f"Clip-ID: {clip_stem}\n\n"
            f"License: CC-BY-NC-SA-4.0"
        )

    else:  # page-content
        target_page_raw = sanitize_no_email(meta.get("target-page", "")).strip()
        summary = meta.get("summary", "")
        if not summary:
            clean_title = re.sub(r'^\[Site Suggestion\]\s*', '', issue_title, flags=re.IGNORECASE).strip()
            summary = clean_title or "Page content suggestion"
        summary = sanitize_no_email(summary)

        page_file = find_target_page_file(target_page_raw)
        if not page_file:
            print(f"[ERROR] Target page '{target_page_raw}' not found.")
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"⚠️ **Automated Pull Request Aborted: Target Page Not Found**\n\n"
                f"Could not locate an existing site page matching `Target-Page: {target_page_raw}`.\n\n"
                f"Please verify the target page URL or path (e.g. `/historical_figures/`, `/routines/big_apple/`, `/about/`) "
                f"and re-submit your suggestion using the [Content Suggestion Form](https://www.lindycollection.com/suggest-changes/)."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", f"Target page '{target_page_raw}' not found")
            sys.exit(0)

        if not suggested_content:
            print("[ERROR] Suggested content is empty.")
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"⚠️ **Automated Pull Request Aborted: Empty Content**\n\n"
                f"The submission did not contain any proposed markdown content to append to `{page_file}`.\n\n"
                f"Please re-submit your suggestion using the [Content Suggestion Form](https://www.lindycollection.com/suggest-changes/)."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", "Empty suggested content")
            sys.exit(0)

        if not append_content_to_file(page_file, suggested_content):
            print(f"[ERROR] Failed to append content to '{page_file}'.")
            set_github_output("status", "aborted")
            set_github_output("abort_reason", f"Failed to append content to {page_file}")
            sys.exit(0)

        modified_files.append(page_file)
        associated_page_msg = f"- **Target Page:** `{target_page_raw}` (`{page_file}`)\n"
        pr_title = f"[Page Content] {summary} (Closes #{issue_number})"
        commit_msg = (
            f"Update {page_file}: {summary}\n\n"
            f"Contributor: {contributor}\n"
            f"Target-Page: {target_page_raw}\n\n"
            f"License: CC-BY-NC-SA-4.0"
        )

    # 4. Prepare PR Outputs
    all_changed_files = created_files + modified_files
    if not all_changed_files:
        print("[ERROR] No files were created or modified.")
        set_github_output("status", "aborted")
        set_github_output("abort_reason", "No files created or modified")
        sys.exit(0)

    email_trace_md = f"- **Email Trace ID:** `{email_trace_id}`\n" if email_trace_id else ""
    created_list = "\n".join([f"  - `{p}` (new)" for p in created_files])
    modified_list = "\n".join([f"  - `{p}` (modified)" for p in modified_files])
    file_changes_md = ""
    if created_list:
        file_changes_md += f"{created_list}\n"
    if modified_list:
        file_changes_md += f"{modified_list}\n"

    pr_body = (
        f"Automated submission received via Issue #{issue_number}.\n\n"
        f"### Submission Details\n"
        f"- **Submission Type:** `{submission_type}`\n"
        f"- **Contributor:** {contributor}\n"
        f"- **Summary:** {summary}\n"
        f"- **License:** CC-BY-NC-SA-4.0 (Agreed)\n"
        f"{email_trace_md}"
        f"{associated_page_msg}"
        f"- **Files Created / Modified:**\n{file_changes_md.rstrip()}\n\n"
        f"Closes #{issue_number}"
    )

    set_github_output("status", "success")
    set_github_output("branch_name", branch_name)
    set_github_output("commit_msg", commit_msg)
    set_github_output("pr_title", pr_title)
    set_github_output("pr_body", pr_body)
    set_github_output("issue_number", issue_number)
    print(f"[INFO] Successfully prepared PR for branch: {branch_name}")


if __name__ == "__main__":
    main()
