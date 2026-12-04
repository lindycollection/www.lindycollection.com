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
TOPIC_COLLECTIONS = ("people", "events", "routines", "aerials", "jazz", "historical_clips")
GLOBAL_LIST_TAG_KEYS = ("people", "routines", "jazz", "aerials", "historical_clips", "events")
SEGMENT_TAG_KEYS = ("people", "aerials", "jazz", "routines", "historical_clips", "events")
COLLECTION_SLUG_SEPARATOR = {
    "aerials": "-",
    "people": "_",
    "events": "_",
    "routines": "_",
    "jazz": "_",
    "historical_clips": "_",
}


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
                    has_non_people = any(out.get(k) for k in SEGMENT_TAG_KEYS if k != "people")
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
    if not orig_fm.get("youtube_id"):
        raise ValueError("Segment tagging is currently supported for YouTube clips only (`youtube_id` required).")

    catalog_ids = build_repo_catalog(root)

    # 1. Validate candidate new_stubs (strictly frontmatter-only, empty body per AGENTS.md)
    stub_defs_by_col_id: dict[tuple[str, str], dict[str, Any]] = {}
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
        if not sid or not title:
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

    # 2. Merge global metadata
    new_fm: dict[str, Any] = {}
    clip_id_val = str(orig_fm.get("clip_id") or clip_path.stem)
    new_fm["clip_id"] = clip_id_val
    new_fm["layout"] = orig_fm.get("layout", "post")
    new_fm["title"] = orig_fm.get("title", clip_id_val)
    new_fm["youtube_id"] = orig_fm["youtube_id"]

    g_prop = payload.get("global") or {}
    if not isinstance(g_prop, dict):
        raise ValueError("`global` must be an object when provided.")

    clip_type = g_prop.get("clip_type") if "clip_type" in g_prop else orig_fm.get("clip_type")
    if clip_type:
        ct_str = str(clip_type).strip().lower()
        if ct_str not in VALID_CLIP_TYPES:
            raise ValueError(f"Invalid `clip_type`: `{ct_str}`.")
        new_fm["clip_type"] = ct_str

    event_raw = g_prop.get("event") if "event" in g_prop else orig_fm.get("event")
    if event_raw:
        new_fm["event"] = resolve_id("events", event_raw, "global.event")

    for copy_k in ("start_time", "end_time", "upload_date", "featured-img"):
        if copy_k in orig_fm and orig_fm[copy_k] is not None:
            new_fm[copy_k] = orig_fm[copy_k]

    replace_global_lists = bool(payload.get("replace_global_tags"))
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

        if not resolved_tags and not is_existing:
            raise ValueError(f"Segment #{idx} (`{raw_seg.get('id')}`) must include at least one person or topic tag.")

        raw_sid = slugify_collection_id(str(raw_seg.get("id") or ""), sep="_")
        if not raw_sid:
            seed = (
                resolved_tags.get("aerials")
                or resolved_tags.get("jazz")
                or resolved_tags.get("routines")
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

    # Prune unreferenced stubs so rejected candidate tags never leave orphan pages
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

    created_stubs: list[str] = []
    for (col, sid), stub_info in stub_defs_by_col_id.items():
        if sid not in referenced_by_col.get(col, set()):
            continue
        stub_abs = root / stub_info["rel_path"]
        if not stub_abs.exists():
            stub_abs.parent.mkdir(parents=True, exist_ok=True)
            stub_abs.write_text(stub_info["markdown"], encoding="utf-8")
            created_stubs.append(stub_info["rel_path"])

    for tail_k, tail_v in orig_fm.items():
        if tail_k not in new_fm and tail_k not in GLOBAL_LIST_TAG_KEYS and tail_k != "segments":
            new_fm[tail_k] = tail_v

    updated_md = dump_yaml_frontmatter_and_body(new_fm, body=orig_body)
    clip_modified = updated_md != orig_text
    if clip_modified:
        clip_path.write_text(updated_md, encoding="utf-8")

    summary_md = f"- **Clip Segments Updated:** `{os.path.relpath(clip_path, root)}` ({len(ordered_segs)} total segment(s))\n"
    if created_stubs:
        summary_md += f"- **New Stub Pages Created:** {', '.join(f'`{s}`' for s in created_stubs)}\n"
    return created_stubs, clip_modified, summary_md


def validate_all_clips(repo_dir: str | Path = ".") -> list[str]:
    """Validate all `_clips/*.md` files for timestamp bounds, unique segment IDs, and catalog cross-references."""
    root = Path(repo_dir)
    catalog_ids = build_repo_catalog(root)
    errors: list[str] = []
    clips_dir = root / "_clips"
    if not clips_dir.is_dir():
        return errors

    for clip_path in sorted(clips_dir.glob("*.md")):
        meta, _ = load_yaml_frontmatter_and_body(clip_path)
        if not meta:
            errors.append(f"{clip_path}: missing or empty YAML frontmatter.")
            continue
        if meta.get("clip_type") and str(meta["clip_type"]) not in VALID_CLIP_TYPES:
            errors.append(f"{clip_path}: invalid clip_type {meta['clip_type']!r}.")
        if meta.get("event") and str(meta["event"]) not in catalog_ids["events"]:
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
                    errors.append(f"{clip_path}: top-level `{gk}` contains interval object {item!r}.")
                elif str(item) not in catalog_ids[gk]:
                    errors.append(f"{clip_path}: top-level `{gk}` slug {item!r} not found in _{gk}/.")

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


def parse_time_to_seconds(time_str: str):
    """Parse time string ('90', '1:30', '01:30') into seconds string."""
    s = (time_str or "").strip()
    if not s:
        return None
    if ':' in s:
        parts = s.split(':')
        try:
            if len(parts) == 2:
                return str(int(parts[0]) * 60 + int(parts[1]))
            elif len(parts) == 3:
                return str(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
        except ValueError:
            return s
    return s if s.isdigit() else s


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


def write_frontmatter_file(path: str, fm_dict: dict, body: str = ""):
    """Write a markdown file with YAML frontmatter."""
    lines = ["---"]
    for k, v in fm_dict.items():
        if v is not None and v != "":
            if isinstance(v, (int, float)):
                lines.append(f"{k}: {v}")
            elif isinstance(v, str) and (v.startswith("'") or v.startswith('"')):
                lines.append(f"{k}: {v}")
            else:
                escaped = str(v).replace('\\', '\\\\').replace('"', '\\"').replace('\n', ' ')
                lines.append(f'{k}: "{escaped}"')
    lines.append("---")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n\n" + (body.strip() if body else "") + "\n")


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
        "_people", "_historical_figures", "_events", "_clips", "_posts"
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

    # 4. Search frontmatter permalink: or redirect_from:
    target_slash = f"/{cleaned}/"
    target_no_slash = f"/{cleaned}"
    for root, dirs, files in os.walk(repo_dir):
        if any(p in root for p in [".git", "_site", "lcvenv", ".github"]):
            continue
        for f in files:
            if f.endswith(".md"):
                fpath = os.path.join(root, f)
                try:
                    with open(fpath, "r", encoding="utf-8") as fp:
                        header = fp.read(4096)
                    if "permalink:" in header or "redirect_from:" in header:
                        if (f"permalink: {target_slash}" in header or f'permalink: "{target_slash}"' in header or
                            f"permalink: {target_no_slash}" in header or f'permalink: "{target_no_slash}"' in header or
                            f"- {target_slash}" in header or f'- "{target_slash}"' in header or
                            f"- {target_no_slash}" in header or f'- "{target_no_slash}"' in header):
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


def associate_clip_with_file(file_path: str, clip_id: str) -> bool:
    """Add clip_id to clips list in a page markdown frontmatter. Returns True if modified."""
    if not (file_path and os.path.exists(file_path)):
        return False
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    parts = content.split("---", 2)
    if len(parts) < 3:
        return False
    fm_raw, body = parts[1], parts[2]
    if re.search(rf'(?<![\w-]){re.escape(clip_id)}(?![\w-])', fm_raw):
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
            clip_id = (meta.get("clip-id", "").lower().replace(' ', '_')) or f"clip_issue_{issue_number}"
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

            # Create _clips/<clip_id>.md
            clip_file = os.path.join("_clips", f"{clip_id}.md")
            clip_fm = {
                "layout": "post",
                "title": clip_title,
                "clip_id": f"'{clip_id}'"
            }
            if youtube_id:
                clip_fm["youtube_id"] = youtube_id
            elif instagram_id:
                clip_fm["instagram_id"] = instagram_id
                clip_fm["instagram_type"] = instagram_type or "p"

            if meta.get("clip-type"):
                clip_fm["clip_type"] = f"'{meta['clip-type']}'"
            if youtube_id:
                start_sec = parse_time_to_seconds(meta.get("start-time"))
                if start_sec:
                    clip_fm["start_time"] = int(start_sec) if start_sec.isdigit() else f"'{start_sec}'"
                end_sec = parse_time_to_seconds(meta.get("end-time"))
                if end_sec:
                    clip_fm["end_time"] = int(end_sec) if end_sec.isdigit() else f"'{end_sec}'"
            if event_val:
                clip_fm["event"] = event_val
            upload_date = meta.get("upload-date", "").strip()
            if not upload_date and youtube_id:
                upload_date = fetch_youtube_upload_date(youtube_id) or ""
            if upload_date:
                clip_fm["upload_date"] = upload_date

            clip_body = suggested_content if "No additional clip description" not in suggested_content else ""
            write_frontmatter_file(clip_file, clip_fm, clip_body)
            created_files.append(clip_file)

            # Apply optional verified segments & stubs when provided for a new YouTube clip
            segments_json_raw = sections.get("segments_json", "").strip()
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
            existing_clip = meta.get("existing-clip", "").strip().strip("/")
            if existing_clip.startswith("clips/"):
                existing_clip = existing_clip.split("/")[-1]
            if existing_clip.endswith(".md"):
                existing_clip = existing_clip[:-3]
            if not existing_clip or not re.fullmatch(r"[A-Za-z0-9_-]+", existing_clip):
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

            clip_file = os.path.join("_clips", f"{existing_clip}.md")
            if not os.path.isfile(clip_file):
                found = find_target_page_file(f"/clips/{existing_clip}/")
                if found and found.startswith("_clips/") and os.path.isfile(found):
                    clip_file = found
                else:
                    print(f"[ERROR] Clip file '{clip_file}' not found.")
                    abort_comment = (
                        f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                        f"⚠️ **Automated Pull Request Aborted: Clip Not Found**\n\n"
                        f"Could not find an existing clip matching `{existing_clip}` in `_clips/`."
                    )
                    post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                    set_github_output("status", "aborted")
                    set_github_output("abort_reason", f"Clip '{existing_clip}' not found")
                    sys.exit(0)

            segments_json_raw = sections.get("segments_json", "").strip() or suggested_content
            try:
                new_stubs_created, clip_mod, seg_summary_md = apply_segments_and_stubs_payload(
                    clip_file, segments_json_raw, repo_dir="."
                )
            except ValueError as exc:
                print(f"[ERROR] Invalid segments payload for '{existing_clip}': {exc}")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"⚠️ **Automated Pull Request Aborted: Invalid Segment Metadata**\n\n"
                    f"{exc}\n\n"
                    f"Please review your segment timestamps and tags in the [Segment Editor](https://www.lindycollection.com/suggest-new-clip/?mode=edit-segments&clip={existing_clip}) and re-submit."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", str(exc))
                sys.exit(0)

            if not clip_mod and not new_stubs_created:
                print(f"[INFO] No segment or stub changes produced for '{existing_clip}'.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"ℹ️ **Pull Request Not Needed: No Changes Detected**\n\n"
                    f"The submitted segments for `{existing_clip}` already match the current archive."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", f"No segment changes for '{existing_clip}'")
                sys.exit(0)

            if clip_mod:
                modified_files.append(clip_file)
            for st_path in new_stubs_created:
                created_files.append(st_path)
            associated_page_msg = seg_summary_md

            fm_now, _ = load_yaml_frontmatter_and_body(clip_file)
            clip_title_disp = str(fm_now.get("title") or existing_clip)
            summary = sanitize_no_email(meta.get("summary") or f"Update segments for {clip_title_disp} ({existing_clip})")
            pr_title = f"[Clip Segments] {clip_title_disp} ({existing_clip}) (Closes #{issue_number})"
            commit_msg = (
                f"Update segments for {clip_title_disp} ({existing_clip})\n\n"
                f"Contributor: {contributor}\n"
                f"Clip-ID: {existing_clip}\n\n"
                f"License: CC-BY-NC-SA-4.0"
            )

        else:  # link-existing
            existing_clip = meta.get("existing-clip", "").strip().strip('/')
            if existing_clip.startswith('clips/'):
                existing_clip = existing_clip.split('/')[-1]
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
                if associate_clip_with_file(page_file, existing_clip):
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
