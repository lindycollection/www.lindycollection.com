#!/usr/bin/env python3
"""Precompute derived Jekyll `_data/*.json` indices and `assets/css/main.css` before `jekyll build`."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yaml

PROJECT_DIR = Path(__file__).resolve().parent.parent
TAG_COLLECTIONS = ("aerials", "routines", "jazz", "historical_clips", "events", "songs")
CLIP_FIELD_FOR_COL = {
    "aerials": "aerials",
    "routines": "routines",
    "jazz": "jazz",
    "historical_clips": "historical_clips",
    "events": "events",
    "songs": "song",
}
ENTITY_COLLECTIONS = ("people", "aerials", "routines", "jazz", "historical_clips", "events", "bands", "songs", "posts")
TIMELINE_PALETTE = ("#2563eb", "#059669", "#d97706", "#7c3aed", "#e11d48", "#0d9488", "#4f46e5", "#ea580c", "#0284c7", "#c026d3")
COL_CHIP_EMOJI = {
    "aerials": "🤸",
    "routines": "👯",
    "jazz": "🎷",
    "historical_clips": "📽️",
    "events": "📅",
    "bands": "🎺",
    "songs": "🎵",
}
GENERIC_CLIP_TITLES = frozenset({"", "YouTube", "YouTube Video", "Instagram", "Instagram Reel", "Instagram Post"})
LANE_STEP_PX = 12
LANE_TOP_PX = 8
TRACK_PAD_PX = 12
OPEN_SEGMENT_PAD_SEC = 15
FALLBACK_SPAN_SEC = 100
DEFAULT_SEO_MIN_PROSE_WORDS = 20
DEFAULT_SEO_MIN_CLIPS_OR_SEGMENTS = 3
DEFAULT_SEO_MIN_CLIP_REFS_OR_SEGMENTS = 2
EVENT_MILESTONE_YEARS = {
    "frankie_95": ("frankie_manning_birthday", "Frankie Manning Birthday", 2009),
    "frankie_100": ("frankie_manning_birthday", "Frankie Manning Birthday", 2014),
}
CLIP_TYPE_ORDER = (
    "competition",
    "performance",
    "social",
    "tutorial",
    "interview",
    "recap",
    "routine",
    "historical",
    "other",
)
_CLIP_TYPE_RANK = {ct: idx for idx, ct in enumerate(CLIP_TYPE_ORDER)}
EXPLORE_ERA_BOUNDS = {
    "vintage_max": 1989,
    "revival_min": 1990,
    "revival_max": 2009,
    "modern_min": 2010,
}
SPARSE_COL_TO_NODE_TYPE = {
    "bands": "band",
    "songs": "song",
    "jazz": "jazz",
    "routines": "routine",
    "aerials": "aerial",
}
_EVENT_STEM_YEAR_RE = re.compile(r"^(.+?)_((?:19|20)\d{2})$")
_YEAR_4DIGIT_RE = re.compile(r"\b(19[2-9]\d|20[0-2]\d)\b")
_YEAR_EXACT_RE = re.compile(r"^(19[2-9]\d|20\d{2})$")
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_FM_RE = re.compile(r"\A---[ \t]*\r?\n(?:(.*?)\r?\n)??---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
# Jekyll's DataReader parses `_data/*.json` via SafeYAML/Psych (libyaml), which rejects
# raw C1 control characters (U+007F..U+009F) and Unicode non-characters in input streams
# while also rejecting UTF-16 surrogate pairs (\ud83e\uddd1) from ensure_ascii=True.
_YAML_UNSAFE_BMP_RE = re.compile(r"[\x7f-\x9f\u2028\u2029\ufdd0-\ufdef\ufeff\ufffe\uffff]")


@dataclass(frozen=True)
class PersonRef:
    pid: str
    custom_name: str = ""
    role: str = ""


@dataclass(frozen=True)
class EntityRecord:
    key: str
    collection: str
    stem: str
    slug: str
    target_id: str
    title: str
    url: str
    rel_parts: tuple[str, ...]
    is_historical_figure: bool
    categories: tuple[str, ...]
    category_labels: tuple[str, ...]
    routine_data_key: str
    fm: dict[str, Any]
    body: str


@dataclass(frozen=True)
class ParsedSegment:
    idx: int
    sid: str
    seg: dict[str, Any]
    has_st: bool
    has_et: bool
    is_bounded: bool
    vst: int
    vet: int
    vet_cmp: float
    title: str
    time_str: str
    desc: str
    desc_plain_18: str
    direct_people: tuple[PersonRef, ...]
    direct_performers: tuple[str, ...]
    direct_tags: dict[str, tuple[str, ...]]
    col_tokens: dict[str, frozenset[str]]
    outer_indices: tuple[int, ...]


@dataclass(frozen=True)
class ClipRecord:
    stem: str
    slug: str
    url: str
    clip_st: int
    clip_et: Optional[int]
    fm: dict[str, Any]
    body: str
    segments: tuple[ParsedSegment, ...]


@dataclass(frozen=True)
class Archive:
    entities: dict[str, EntityRecord]
    by_col: dict[str, list[EntityRecord]]
    people_by_pid: dict[str, EntityRecord]
    person_alias: dict[str, str]
    performers_by_id: dict[str, EntityRecord]
    performer_alias: dict[str, str]
    col_lookup: dict[str, dict[str, EntityRecord]]
    clips: list[ClipRecord]
    clips_by_slug: dict[str, ClipRecord]
    root_pages: list[dict[str, Any]]
    routine_data_keys: set[str]
    routine_leaf_strings: dict[str, frozenset[str]]
    routine_bar_counts: dict[str, int]
    routine_data_objs: dict[str, dict[str, Any]]


def _load_doc(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    raw_yaml = m.group(1)
    if not raw_yaml:
        return {}, text[m.end() :]
    loaded = yaml.load(raw_yaml, Loader=_YAML_LOADER)
    if loaded is None:
        return {}, text[m.end() :]
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected YAML mapping frontmatter in {path}")
    return loaded, text[m.end() :]


def _as_list(val: Any) -> list[Any]:
    if val is None or isinstance(val, bool):
        return []
    return val if isinstance(val, list) else [val]


def _humanize_slug(val: str, *, split_hyphens: bool = True) -> str:
    s = val.replace("_", " ")
    if split_hyphens:
        s = s.replace("-", " ")
    return " ".join(w.capitalize() for w in s.split())


def _fold_search_ascii(val: str) -> str:
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", val or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[_/\-]+", " ", stripped).lower().split())


def _parse_seconds(val: Any, *, context: str = "") -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip().rstrip("s").strip()
    if not s:
        return None
    try:
        if ":" in s:
            parts = s.split(":")
            if len(parts) not in (2, 3):
                raise ValueError(s)
            nums = [int(float(p)) for p in parts]
            sec = (nums[0] * 3600 + nums[1] * 60 + nums[2]) if len(nums) == 3 else (nums[0] * 60 + nums[1])
        else:
            sec = int(float(s))
    except ValueError as exc:
        loc = f" in {context}" if context else ""
        raise ValueError(f"Invalid timestamp {val!r}{loc}") from exc
    return max(0, sec)


def _format_seconds(sec: int) -> str:
    s = max(0, int(sec))
    hrs, rem = divmod(s, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins}:{secs:02d}"


def _parse_person_ref(entry: Any) -> Optional[PersonRef]:
    if isinstance(entry, str):
        pid = entry.strip()
        return PersonRef(pid=pid) if pid else None
    if isinstance(entry, dict):
        cname = str(entry.get("name") or "").strip()
        role = str(entry.get("role") or "").strip()
        pid = str(entry.get("id") or entry.get("person") or "").strip()
        if not pid and cname:
            pid = re.sub(r"[^a-z0-9]+", "_", cname.lower()).strip("_")
        return PersonRef(pid=pid, custom_name=cname, role=role) if pid else None
    return None


def _strictly_contains(
    outer_bounded: bool,
    ost: int,
    oet: float,
    inner_bounded: bool,
    ist: int,
    iet: float,
) -> bool:
    return bool(outer_bounded and inner_bounded and ost <= ist and iet <= oet and (ost < ist or iet < oet))


def _strip_markdown_excerpt(raw: str, title: str = "", max_words: int = 22) -> str:
    text = re.sub(r"\{[%{].*?[%}]\}", " ", raw or "", flags=re.DOTALL)
    text = re.sub(r"\{:[^}]*\}", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"!\[[^\]]*\]\((?:[^()]+|\([^()]*\))*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\((?:[^()]+|\([^()]*\))*\)", r"\1", text)
    text = re.sub(r"[*_`#>~]+", " ", text)
    cleaned = " ".join(text.split()).strip()
    if title:
        low = cleaned.lower()
        low_t = title.strip().lower()
        if not cleaned or low == low_t or low == f"the {low_t}":
            return ""
    elif not cleaned:
        return ""
    words = cleaned.split()
    return (" ".join(words[:max_words]) + "...") if len(words) > max_words else cleaned


def _count_prose_words(raw: str) -> int:
    plain = _strip_markdown_excerpt(raw, "", max_words=999999)
    if not plain:
        return 0
    cleaned = re.sub(r"\bdirect link to (?:youtube|instagram)\b", " ", plain, flags=re.IGNORECASE)
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned or cleaned.lower() in ("youtube", "instagram"):
        return 0
    return sum(1 for tok in cleaned.split() if any(ch.isalnum() for ch in tok))


def _resolve_doc_url(collection: str, rel_parts: tuple[str, ...], stem: str, fm: dict[str, Any]) -> str:
    perm = str(fm.get("permalink") or "").strip()
    if perm:
        return ("/" + perm.strip("/")) + ("/" if not perm.endswith(".html") else "")
    if collection == "posts":
        slug = str(fm.get("slug") or re.sub(r"^\d{4}-\d{2}-\d{2}-", "", stem)).strip()
        return f"/{slug}/"
    if collection == "people" and len(rel_parts) >= 2 and rel_parts[0] == "historical_figures":
        return f"/historical_figures/{stem}/"
    subpath = "/".join([*rel_parts[:-1], stem])
    return f"/{collection}/{subpath}/"


def _resolve_performer_token(
    tok: str,
    performers_by_id: dict[str, EntityRecord],
    performer_alias: dict[str, str],
) -> tuple[str, Optional[EntityRecord]]:
    clean = str(tok or "").strip()
    if not clean:
        return "", None
    canon = performer_alias.get(clean, clean)
    return canon, performers_by_id.get(canon)


def _derive_segment_title(
    seg: dict[str, Any],
    sid: str,
    people_by_pid: dict[str, EntityRecord],
    person_alias: dict[str, str],
    col_lookup: dict[str, dict[str, EntityRecord]],
    performers_by_id: Optional[dict[str, EntityRecord]] = None,
    performer_alias: Optional[dict[str, str]] = None,
) -> str:
    title = str(seg.get("title") or "").strip()
    if title:
        return title
    topic_names: list[str] = []
    for col in TAG_COLLECTIONS:
        field_key = CLIP_FIELD_FOR_COL.get(col, col)
        for raw_tid in _as_list(seg.get(field_key)):
            tid = str(raw_tid).strip()
            if tid:
                tdoc = col_lookup[col].get(tid)
                topic_names.append(tdoc.title if tdoc else _humanize_slug(tid))
    perf_raw = [t for item in _as_list(seg.get("performers")) if (t := str(item).strip())]
    if perf_raw:
        perf_names: list[str] = []
        p_map = performers_by_id or {}
        p_al = performer_alias or {}
        for ptok in perf_raw:
            canon, pdoc = _resolve_performer_token(ptok, p_map, p_al)
            perf_names.append(pdoc.title if pdoc else _humanize_slug(canon or ptok, split_hyphens=False))
        if perf_names:
            topic_names.append(" & ".join(perf_names))
    if topic_names:
        return " + ".join(topic_names)
    if seg.get("people"):
        p_names: list[str] = []
        for pe in _as_list(seg.get("people")):
            pref = _parse_person_ref(pe)
            if pref:
                canon = person_alias.get(pref.pid, pref.pid)
                pdoc = people_by_pid.get(canon)
                p_names.append(pdoc.title if pdoc else (pref.custom_name or _humanize_slug(pref.pid, split_hyphens=False)))
        if p_names:
            return " & ".join(p_names)
    return _humanize_slug(sid, split_hyphens=False)


def _normalize_clip_segments(
    clip_name: str,
    raw_segs: list[dict[str, Any]],
    clip_st: int,
    clip_et: Optional[int],
    people_by_pid: dict[str, EntityRecord],
    person_alias: dict[str, str],
    col_lookup: dict[str, dict[str, EntityRecord]],
    performers_by_id: Optional[dict[str, EntityRecord]] = None,
    performer_alias: Optional[dict[str, str]] = None,
) -> tuple[ParsedSegment, ...]:
    if not raw_segs:
        return ()
    prelim: list[dict[str, Any]] = []
    for idx, seg in enumerate(raw_segs):
        sid = str(seg.get("id") or f"seg_{idx + 1}").strip()
        raw_st = _parse_seconds(seg.get("start_time", seg.get("start")), context=f"{clip_name}#{sid}")
        raw_et = _parse_seconds(seg.get("end_time", seg.get("end")), context=f"{clip_name}#{sid}")
        has_st = raw_st is not None
        has_et = raw_et is not None
        is_bounded = has_st or has_et
        vst = max(clip_st, raw_st if raw_st is not None else clip_st)
        vet = (min(raw_et, clip_et) if clip_et is not None else raw_et) if raw_et is not None else 0
        vet_cmp: float = float(vet) if has_et else (float(clip_et) if clip_et is not None else math.inf)

        time_str = ""
        if is_bounded:
            ef = _format_seconds(vet) if has_et else (_format_seconds(clip_et) if clip_et is not None else "End")
            time_str = f"{_format_seconds(vst)} – {ef}"

        direct_people = tuple(
            pref for pe in _as_list(seg.get("people")) if (pref := _parse_person_ref(pe)) is not None
        )
        direct_performers = tuple(
            t for item in _as_list(seg.get("performers")) if (t := str(item).strip())
        )
        direct_tags: dict[str, tuple[str, ...]] = {}
        col_tokens: dict[str, frozenset[str]] = {}
        people_toks: set[str] = {p.pid for p in direct_people}
        band_toks: set[str] = set()
        p_map = performers_by_id or {}
        p_al = performer_alias or {}
        for ptok in direct_performers:
            canon, pdoc = _resolve_performer_token(ptok, p_map, p_al)
            if pdoc is not None and pdoc.collection == "people":
                people_toks.add(canon)
            else:
                band_toks.add(canon or ptok)
        if people_toks:
            col_tokens["people"] = frozenset(people_toks)
        if band_toks:
            col_tokens["bands"] = frozenset(band_toks)
        for col in TAG_COLLECTIONS:
            field_key = CLIP_FIELD_FOR_COL.get(col, col)
            toks = tuple(t for item in _as_list(seg.get(field_key)) if (t := str(item).strip()))
            if toks:
                direct_tags[col] = toks
                col_tokens[col] = frozenset(toks)

        desc = str(seg.get("description") or seg.get("note") or "").strip()
        prelim.append(
            {
                "idx": idx,
                "sid": sid,
                "seg": seg,
                "has_st": has_st,
                "has_et": has_et,
                "is_bounded": is_bounded,
                "vst": vst,
                "vet": vet,
                "vet_cmp": vet_cmp,
                "title": _derive_segment_title(
                    seg, sid, people_by_pid, person_alias, col_lookup, p_map, p_al
                ),
                "time_str": time_str,
                "desc": desc,
                "desc_plain_18": _strip_markdown_excerpt(desc, "", max_words=18) if desc else "",
                "direct_people": direct_people,
                "direct_performers": direct_performers,
                "direct_tags": direct_tags,
                "col_tokens": col_tokens,
            }
        )

    out: list[ParsedSegment] = []
    for p in prelim:
        outer_idxs: list[int] = []
        if p["is_bounded"]:
            for o in prelim:
                if o["idx"] != p["idx"] and _strictly_contains(
                    o["is_bounded"], o["vst"], o["vet_cmp"], p["is_bounded"], p["vst"], p["vet_cmp"]
                ):
                    outer_idxs.append(o["idx"])
        out.append(ParsedSegment(**p, outer_indices=tuple(outer_idxs)))
    return tuple(out)


def _count_routine_bars(robj: Any) -> int:
    if not isinstance(robj, dict):
        return 0
    sections = robj.get("sections")
    if isinstance(sections, list) and len(sections) > 0:
        return sum(
            len(s["bars"])
            for s in sections
            if isinstance(s, dict) and isinstance(s.get("bars"), list)
        )
    bars = robj.get("bars")
    if isinstance(bars, list):
        return len(bars)
    return 0


def _load_archive(project_dir: Path) -> Archive:
    routine_data_keys: set[str] = set()
    routine_leaf_strings: dict[str, frozenset[str]] = {}
    routine_bar_counts: dict[str, int] = {}
    routine_data_objs: dict[str, dict[str, Any]] = {}
    routines_data_dir = project_dir / "_data" / "routines"
    if routines_data_dir.is_dir():
        for rp in sorted(routines_data_dir.glob("*.y*ml")):
            routine_data_keys.add(rp.stem)
            robj = yaml.load(rp.read_text(encoding="utf-8", errors="replace"), Loader=_YAML_LOADER)
            routine_bar_counts[rp.stem] = _count_routine_bars(robj)
            if isinstance(robj, dict):
                routine_data_objs[rp.stem] = robj
            leaves: set[str] = set()
            stack = [robj]
            while stack:
                cur = stack.pop()
                if isinstance(cur, str):
                    s_low = cur.strip().lower()
                    if s_low:
                        leaves.add(s_low)
                elif isinstance(cur, list):
                    stack.extend(cur)
                elif isinstance(cur, dict):
                    stack.extend(cur.values())
            routine_leaf_strings[rp.stem] = frozenset(leaves)

    entities: dict[str, EntityRecord] = {}
    by_col: dict[str, list[EntityRecord]] = {c: [] for c in ENTITY_COLLECTIONS}
    people_by_pid: dict[str, EntityRecord] = {}
    person_alias: dict[str, str] = {}
    col_lookup: dict[str, dict[str, EntityRecord]] = {c: {} for c in ("bands", *TAG_COLLECTIONS)}

    for col in ENTITY_COLLECTIONS:
        col_dir = project_dir / f"_{col}"
        if not col_dir.is_dir():
            continue
        for p in sorted(col_dir.rglob("*.md")):
            if "#" in p.name or "~" in p.name:
                continue
            fm, body = _load_doc(p)
            if fm.get("published") is False:
                continue
            stem = p.stem
            key = f"{col}/{stem}"
            if key in entities:
                raise ValueError(f"Duplicate entity stem '{key}' at {p}")

            default_slug = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", stem) if col == "posts" else stem
            slug = str(fm.get("slug") or default_slug).strip()
            rel_parts = p.relative_to(col_dir).parts
            url = _resolve_doc_url(col, rel_parts, stem, fm)
            title = str(fm.get("title") or _humanize_slug(stem)).strip()

            if col == "people":
                target_id = str(fm.get("person_id") or slug or stem).strip()
            elif col == "events":
                target_id = str(fm.get("crossref_id") or slug or stem).strip()
            else:
                target_id = stem

            is_hist = False
            cats: list[str] = []
            cat_labels: list[str] = []
            if col == "people":
                if "historical_figure" in fm and isinstance(fm["historical_figure"], bool):
                    is_hist = fm["historical_figure"]
                else:
                    is_hist = len(rel_parts) >= 2 and rel_parts[0] == "historical_figures"
                seen_cats: set[str] = set()
                for raw_cat in _as_list(fm.get("categories")):
                    cnorm = str(raw_cat).strip().lower().replace(" ", "_").replace("-", "_")
                    if cnorm in ("historical_figure", "historical_figures"):
                        is_hist = True
                    elif cnorm and cnorm not in seen_cats:
                        seen_cats.add(cnorm)
                        cats.append(cnorm)
                        cat_labels.append(_humanize_slug(cnorm))
                if not cats:
                    cats = ["dancer"]
                    cat_labels = ["Dancer"]

            r_dkey = ""
            if col == "routines":
                cand_key = str(fm.get("routine_data") or slug or stem).strip()
                r_dkey = cand_key if (cand_key in routine_data_keys or stem not in routine_data_keys) else stem

            rec = EntityRecord(
                key=key,
                collection=col,
                stem=stem,
                slug=slug,
                target_id=target_id,
                title=title,
                url=url,
                rel_parts=rel_parts,
                is_historical_figure=is_hist,
                categories=tuple(cats),
                category_labels=tuple(cat_labels),
                routine_data_key=r_dkey,
                fm=fm,
                body=body,
            )
            entities[key] = rec
            by_col[col].append(rec)

            if col == "people":
                if target_id in people_by_pid:
                    raise ValueError(f"Duplicate person_id '{target_id}' at {p}")
                people_by_pid[target_id] = rec
                for alias in (target_id, slug, stem):
                    if alias:
                        person_alias[alias] = target_id
            elif col in col_lookup:
                for alias in (stem, slug, str(fm.get("crossref_id") or "").strip()):
                    if alias and alias not in col_lookup[col]:
                        col_lookup[col][alias] = rec

    # Enforce strict cross-collection performer uniqueness between `_people` and `_bands`
    people_by_folded_title = {
        ft: prec for prec in by_col["people"] if (ft := _fold_search_ascii(prec.title))
    }
    performers_by_id: dict[str, EntityRecord] = {}
    performer_alias: dict[str, str] = {}
    for prec in by_col["people"]:
        performers_by_id[prec.target_id] = prec
        for alias in (prec.target_id, prec.slug, prec.stem):
            if alias:
                performer_alias[alias] = prec.target_id
    for brec in by_col["bands"]:
        for tok in (brec.target_id, brec.stem, brec.slug):
            if tok and (tok in people_by_pid or tok in person_alias):
                raise ValueError(f"Duplicate performer ID '{tok}' across _people and _bands ({brec.key})")
        ft_b = _fold_search_ascii(brec.title)
        if ft_b and ft_b in people_by_folded_title:
            raise ValueError(
                f"Duplicate performer title '{brec.title}' across _people and _bands ({brec.key})"
            )
        performers_by_id[brec.stem] = brec
        for alias in (brec.stem, brec.slug, str(brec.fm.get("crossref_id") or "").strip()):
            if alias:
                performer_alias[alias] = brec.stem

    clips: list[ClipRecord] = []
    clips_by_slug: dict[str, ClipRecord] = {}
    clips_dir = project_dir / "_clips"
    if clips_dir.is_dir():
        for cp in sorted(clips_dir.glob("*.md")):
            if "#" in cp.name or "~" in cp.name:
                continue
            fm, body = _load_doc(cp)
            if fm.get("published") is False:
                continue
            stem = cp.stem
            slug = str(fm.get("slug") or stem).strip()
            clip_st = _parse_seconds(fm.get("start_time"), context=cp.name) or 0
            clip_et = _parse_seconds(fm.get("end_time"), context=cp.name)
            raw_segs = [s for s in _as_list(fm.get("segments") or fm.get("subclips")) if isinstance(s, dict)]
            segments = _normalize_clip_segments(
                cp.name,
                raw_segs,
                clip_st,
                clip_et,
                people_by_pid,
                person_alias,
                col_lookup,
                performers_by_id,
                performer_alias,
            )
            crec = ClipRecord(
                stem=stem,
                slug=slug,
                url=f"/clips/{slug}/",
                clip_st=clip_st,
                clip_et=clip_et,
                fm=fm,
                body=body,
                segments=segments,
            )
            clips.append(crec)
            clips_by_slug[slug] = crec
            if stem not in clips_by_slug:
                clips_by_slug[stem] = crec

    root_pages: list[dict[str, Any]] = []
    for ext in ("*.md", "*.html"):
        for rp in sorted(project_dir.glob(ext)):
            if rp.name in ("README.md", "AGENTS.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "LICENSE.txt"):
                continue
            fm, _ = _load_doc(rp)
            if fm.get("published") is False or not fm.get("clips"):
                continue
            stem = rp.stem
            perm = str(fm.get("permalink") or "").strip()
            url = (
                (("/" + perm.strip("/")) + ("/" if not perm.endswith(".html") else ""))
                if perm
                else ("/" if stem == "index" else f"/{stem}/")
            )
            root_pages.append({"title": str(fm.get("title") or stem).strip(), "url": url, "fm": fm})

    return Archive(
        entities=entities,
        by_col=by_col,
        people_by_pid=people_by_pid,
        person_alias=person_alias,
        performers_by_id=performers_by_id,
        performer_alias=performer_alias,
        col_lookup=col_lookup,
        clips=clips,
        clips_by_slug=clips_by_slug,
        root_pages=root_pages,
        routine_data_keys=routine_data_keys,
        routine_leaf_strings=routine_leaf_strings,
        routine_bar_counts=routine_bar_counts,
        routine_data_objs=routine_data_objs,
    )


def _write_data_json(out_dir: Path, filename: str, payload: Any) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / filename
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    safe_json = _YAML_UNSAFE_BMP_RE.sub(lambda m: f"\\u{ord(m.group(0)):04x}", raw)
    dest.write_text(safe_json + "\n", encoding="utf-8")
    return dest


def generate_person_partners(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    out_dir: Optional[Path] = None,
) -> dict[str, list[dict[str, Any]]]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    people_by_pid = arc.people_by_pid
    alias_to_pid = arc.person_alias

    clip_wide: defaultdict[str, set[str]] = defaultdict(set)
    clip_seg_explicit: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for prec in arc.by_col["people"]:
        pid = prec.target_id
        for cref in _as_list(prec.fm.get("clips")):
            cs = str(cref).strip()
            if "#" in cs:
                base, sid = cs.split("#", 1)
                if base in arc.clips_by_slug and sid:
                    clip_seg_explicit[arc.clips_by_slug[base].slug][sid].add(pid)
            elif cs in arc.clips_by_slug:
                clip_wide[arc.clips_by_slug[cs].slug].add(pid)

    custom_names: dict[str, str] = {}
    seg_cooccur: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for crec in arc.clips:
        cid = crec.slug
        for entry in _as_list(crec.fm.get("people")):
            pref = _parse_person_ref(entry)
            if pref:
                pid = alias_to_pid.get(pref.pid, pref.pid)
                clip_wide[cid].add(pid)
                if pref.custom_name and pid not in people_by_pid:
                    custom_names.setdefault(pid, pref.custom_name)

        if not crec.segments:
            continue
        seg_pids: list[set[str]] = []
        for pseg in crec.segments:
            pids = set(clip_seg_explicit[cid].get(pseg.sid, ()))
            for pref in pseg.direct_people:
                pid = alias_to_pid.get(pref.pid, pref.pid)
                pids.add(pid)
                if pref.custom_name and pid not in people_by_pid:
                    custom_names.setdefault(pid, pref.custom_name)
            seg_pids.append(pids)

        for pseg in crec.segments:
            eff = set(seg_pids[pseg.idx])
            for oidx in pseg.outer_indices:
                eff |= seg_pids[oidx]
            for a in eff:
                for b in eff:
                    if a != b:
                        seg_cooccur[a][b].add(cid)

    partners: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for cid, pids in clip_wide.items():
        for a in pids:
            for b in pids:
                if a != b:
                    partners[a][b].add(cid)
    for a, b_map in seg_cooccur.items():
        for b, cids in b_map.items():
            partners[a][b] |= cids

    output: dict[str, list[dict[str, Any]]] = {}
    for pid in sorted(partners):
        items = []
        for partner_id, cids in partners[pid].items():
            pinfo = people_by_pid.get(partner_id)
            title = pinfo.title if pinfo else custom_names.get(partner_id, _humanize_slug(partner_id))
            items.append(
                {
                    "id": partner_id,
                    "title": title,
                    "url": pinfo.url if pinfo else "",
                    "count": len(cids),
                    "clips": sorted(cids),
                }
            )
        items.sort(key=lambda x: (-x["count"], x["title"].lower(), x["id"]))
        if items:
            output[pid] = items

    _write_data_json(data_dir, "person_partners.json", output)
    return output


def _slugify_routine_token(val: str, sep: str = "_") -> str:
    decomposed = unicodedata.normalize("NFKD", str(val or ""))
    s = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    s = s.replace("'", "").replace("\u2019", "").replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", sep, s)
    s = re.sub(rf"{re.escape(sep)}+", sep, s)
    return s.strip(sep)


def _extract_routine_choreography_moves(arc: Archive) -> dict[str, list[dict[str, Any]]]:
    jazz_by_id: dict[str, EntityRecord] = {}
    aerials_by_id: dict[str, EntityRecord] = {}
    by_title_jazz: dict[str, EntityRecord] = {}
    by_title_aerials: dict[str, EntityRecord] = {}
    by_url: dict[str, EntityRecord] = {}

    for rec in arc.by_col["jazz"]:
        if rec.fm.get("layout") == "redirect":
            continue
        for tok in (rec.stem, rec.slug, rec.stem.lower(), rec.slug.lower()):
            if tok and tok not in jazz_by_id:
                jazz_by_id[tok] = rec
        t_low = rec.title.strip().lower()
        if t_low and t_low not in by_title_jazz:
            by_title_jazz[t_low] = rec
        u_clean = rec.url.rstrip("/")
        if u_clean:
            by_url.setdefault(u_clean, rec)
        for alias in (rec.slug, rec.stem):
            if alias:
                by_url.setdefault(f"/solo_jazz/{alias}", rec)

    for rec in arc.by_col["aerials"]:
        if rec.fm.get("layout") == "redirect":
            continue
        for tok in (rec.stem, rec.slug, rec.stem.lower(), rec.slug.lower()):
            if tok and tok not in aerials_by_id:
                aerials_by_id[tok] = rec
        t_low = rec.title.strip().lower()
        if t_low and t_low not in by_title_aerials:
            by_title_aerials[t_low] = rec
        u_clean = rec.url.rstrip("/")
        if u_clean:
            by_url.setdefault(u_clean, rec)

    def _resolve_item(entry_dict: Optional[dict[str, Any]], move_name: str) -> Optional[EntityRecord]:
        if entry_dict is not None:
            raw_url = str(entry_dict.get("url") or "").strip()
            if raw_url:
                u_norm = raw_url.split("#", 1)[0].split("?", 1)[0].rstrip("/")
                if u_norm in by_url:
                    return by_url[u_norm]
            j_raw = str(entry_dict.get("jazz") or "").strip()
            if j_raw:
                for cand in (j_raw, j_raw.lower(), _slugify_routine_token(j_raw, "_"), _slugify_routine_token(j_raw, "-")):
                    if cand and cand in jazz_by_id:
                        return jazz_by_id[cand]
            a_raw = str(entry_dict.get("aerial") or "").strip()
            if a_raw:
                for cand in (a_raw, a_raw.lower(), _slugify_routine_token(a_raw, "-"), _slugify_routine_token(a_raw, "_")):
                    if cand and cand in aerials_by_id:
                        return aerials_by_id[cand]
        if move_name:
            has_explicit_jazz = bool(entry_dict and str(entry_dict.get("jazz") or "").strip())
            has_explicit_aerial = bool(entry_dict and str(entry_dict.get("aerial") or "").strip())
            norm_t = move_name.lower()
            m_u = _slugify_routine_token(move_name, "_")
            m_d = _slugify_routine_token(move_name, "-")
            if not has_explicit_aerial and norm_t in by_title_jazz:
                return by_title_jazz[norm_t]
            if not has_explicit_jazz and norm_t in by_title_aerials:
                return by_title_aerials[norm_t]
            if not has_explicit_aerial:
                hit = jazz_by_id.get(m_u) or jazz_by_id.get(m_d)
                if hit is not None:
                    return hit
            if not has_explicit_jazz:
                hit = aerials_by_id.get(m_d) or aerials_by_id.get(m_u)
                if hit is not None:
                    return hit
        return None

    agg: dict[tuple[str, str], list[int]] = {}
    routine_by_stem: dict[str, EntityRecord] = {}
    for r_rec in arc.by_col["routines"]:
        if r_rec.fm.get("layout") == "redirect":
            continue
        robj = arc.routine_data_objs.get(r_rec.routine_data_key)
        if not robj:
            continue
        routine_by_stem[r_rec.stem] = r_rec
        raw_sections = robj.get("sections")
        bar_lists: list[list[Any]] = []
        if isinstance(raw_sections, list) and len(raw_sections) > 0:
            for sec in raw_sections:
                if isinstance(sec, dict) and isinstance(sec.get("bars"), list):
                    bar_lists.append(sec["bars"])
        elif isinstance(robj.get("bars"), list):
            bar_lists.append(robj["bars"])

        global_bar_num = 0
        for bars in bar_lists:
            for bar_entry in bars:
                global_bar_num += 1
                if isinstance(bar_entry, dict) and isinstance(bar_entry.get("splits"), list) and len(bar_entry["splits"]) > 0:
                    items = bar_entry["splits"]
                else:
                    items = [bar_entry]
                for item in items:
                    if isinstance(item, str):
                        move_name = item.strip()
                        entry_dict: Optional[dict[str, Any]] = None
                    elif isinstance(item, dict):
                        if item.get("link") is False:
                            continue
                        raw_mv = item.get("move") if item.get("move") is not None else item.get("title")
                        move_name = str(raw_mv or "").strip()
                        entry_dict = item
                    else:
                        continue
                    target_rec = _resolve_item(entry_dict, move_name)
                    if target_rec is not None:
                        pkey = (target_rec.key, r_rec.stem)
                        if pkey not in agg:
                            agg[pkey] = [1, global_bar_num]
                        else:
                            agg[pkey][0] += 1
                            if global_bar_num < agg[pkey][1]:
                                agg[pkey][1] = global_bar_num

    out: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for (mv_key, r_stem), (occ, first_bar) in agg.items():
        r_rec = routine_by_stem[r_stem]
        out[mv_key].append(
            {
                "id": r_rec.stem,
                "title": r_rec.title,
                "url": r_rec.url,
                "occurrences": occ,
                "first_bar": first_bar,
            }
        )
    for mv_key in out:
        out[mv_key].sort(key=lambda item: (_fold_sort_title(item["title"]), item["title"].casefold(), item["id"]))
    return dict(out)


def _build_category_filters(
    arc: Archive,
    entity_entries: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    filters: dict[str, dict[str, Any]] = {}
    for gkey, docs in (
        ("people", [r for r in arc.by_col["people"] if r.fm.get("layout") != "redirect"]),
        ("historical_figures", [r for r in arc.by_col["people"] if r.is_historical_figure and r.fm.get("layout") != "redirect"]),
    ):
        cat_order: list[tuple[str, str]] = []
        counts: defaultdict[str, int] = defaultdict(int)
        for rec in docs:
            for slug, label in zip(rec.categories, rec.category_labels):
                if slug not in counts:
                    cat_order.append((slug, label))
                counts[slug] += 1
        if len(cat_order) > 1:
            filters[gkey] = {
                "attr": "data-person-categories",
                "total": len(docs),
                "pills": [{"slug": s, "label": lbl, "count": counts[s]} for s, lbl in cat_order],
            }

    r_docs = [r for r in arc.by_col["routines"] if r.fm.get("layout") != "redirect"]
    choreo_cnt = sum(1 for r in r_docs if entity_entries.get(r.key, {}).get("has_choreography"))
    sync_cnt = sum(1 for r in r_docs if entity_entries.get(r.key, {}).get("has_sync"))
    r_pills = []
    if choreo_cnt > 0:
        r_pills.append({"slug": "choreography", "label": "Choreography", "count": choreo_cnt})
    if sync_cnt > 0:
        r_pills.append({"slug": "synchronized_practice", "label": "Synchronized Practice", "count": sync_cnt})
    if r_pills:
        filters["routines"] = {"attr": "data-routine-features", "total": len(r_docs), "pills": r_pills}

    for move_col in ("jazz", "aerials"):
        m_docs = [r for r in arc.by_col[move_col] if r.fm.get("layout") != "redirect"]
        in_choreo_cnt = 0
        choreo_counts: defaultdict[str, int] = defaultdict(int)
        choreo_meta: dict[str, tuple[str, str]] = {}
        for r in m_docs:
            ent = entity_entries.get(r.key, {})
            choreos = ent.get("choreographies") or []
            if choreos:
                in_choreo_cnt += 1
                for c in choreos:
                    cid = str(c["id"])
                    choreo_counts[cid] += 1
                    choreo_meta.setdefault(cid, (str(c["title"]), str(c["url"])))
        if in_choreo_cnt > 0:
            m_pills: list[dict[str, Any]] = []
            if len(choreo_counts) > 1:
                m_pills.append({"slug": "in_choreography", "label": "In Choreography", "count": in_choreo_cnt})
            for cid, cnt in sorted(
                choreo_counts.items(),
                key=lambda kv: (-kv[1], _fold_sort_title(choreo_meta[kv[0]][0]), choreo_meta[kv[0]][0].casefold(), kv[0]),
            ):
                ctitle, curl = choreo_meta[cid]
                m_pills.append({"slug": cid, "label": ctitle, "count": cnt, "url": curl})
            filters[move_col] = {"attr": "data-move-choreographies", "total": len(m_docs), "pills": m_pills}
    return filters


def _fold_sort_title(title: str) -> str:
    decomposed = unicodedata.normalize("NFKD", title)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def _entity_card_sort_key(rec: EntityRecord, entry: dict[str, Any]) -> tuple[int, int, int, str, str, str, str]:
    clip_count = int(entry.get("clip_count") or 0)
    segment_count = int(entry.get("segment_count") or 0)
    segs_by_clip = entry.get("segments_by_clip") or {}
    media_count = int(entry.get("media_count") or ((clip_count - len(segs_by_clip)) + segment_count))
    return (
        -media_count,
        -clip_count,
        -segment_count,
        _fold_sort_title(rec.title),
        rec.title.casefold(),
        rec.title,
        rec.stem,
    )


def _entity_name_sort_key(rec: EntityRecord, entry: dict[str, Any]) -> tuple[str, str, str, int, int, int, str]:
    clip_count = int(entry.get("clip_count") or 0)
    segment_count = int(entry.get("segment_count") or 0)
    segs_by_clip = entry.get("segments_by_clip") or {}
    media_count = int(entry.get("media_count") or ((clip_count - len(segs_by_clip)) + segment_count))
    return (
        _fold_sort_title(rec.title),
        rec.title.casefold(),
        rec.title,
        -media_count,
        -clip_count,
        -segment_count,
        rec.stem,
    )


def _resolve_event_series_and_year(rec: EntityRecord) -> tuple[str, str, Optional[int]]:
    for tok in (rec.stem, rec.target_id):
        if tok in EVENT_MILESTONE_YEARS:
            return EVENT_MILESTONE_YEARS[tok]
    m = _EVENT_STEM_YEAR_RE.match(rec.stem)
    if m:
        series_id = m.group(1)
        year = int(m.group(2))
        stitle = re.sub(rf"\s+{year}$", "", rec.title).strip()
        stitle = re.sub(rf"^{year}\s+", "", stitle).strip()
        return series_id, (stitle or rec.title or _humanize_slug(series_id)), year
    tm = re.search(r"\b((?:19|20)\d{2})\b", rec.title)
    if tm:
        year = int(tm.group(1))
        stitle = re.sub(rf"\s*\b{year}\b\s*", " ", rec.title).strip()
        stitle = " ".join(stitle.split())
        return rec.stem, (stitle or rec.title), year
    return rec.stem, rec.title, None


def _collect_clip_events(arc: Archive) -> dict[str, list[EntityRecord]]:
    events_col = arc.col_lookup.get("events", {})
    xref_events: defaultdict[tuple[str, str], list[EntityRecord]] = defaultdict(list)
    active_ev_xref_fields: set[str] = set()
    explicit_by_clip: defaultdict[str, list[EntityRecord]] = defaultdict(list)

    for erec in arc.by_col.get("events", ()):
        if erec.fm.get("layout") == "redirect":
            continue
        xf = str(erec.fm.get("crossref") or "").strip()
        xid = str(erec.fm.get("crossref_id") or "").strip()
        if xf and xid:
            active_ev_xref_fields.add(xf)
            xref_events[(xf, xid)].append(erec)
        for raw_c in _as_list(erec.fm.get("clips")):
            base = str(raw_c).split("#", 1)[0].strip()
            cobj = arc.clips_by_slug.get(base)
            if cobj:
                explicit_by_clip[cobj.slug].append(erec)

    result: dict[str, list[EntityRecord]] = {}
    for crec in arc.clips:
        ev_list: list[EntityRecord] = []
        seen_keys: set[str] = set()

        def add_ev(erec: EntityRecord) -> None:
            if erec.key not in seen_keys and erec.fm.get("layout") != "redirect":
                seen_keys.add(erec.key)
                ev_list.append(erec)

        for field_name in ("event", "events"):
            for raw_tok in _as_list(crec.fm.get(field_name)):
                tok = str(raw_tok).strip()
                if not tok:
                    continue
                erec = events_col.get(tok)
                if erec:
                    add_ev(erec)
                for xrec in xref_events.get(("event", tok), ()):
                    add_ev(xrec)

        for xf in active_ev_xref_fields:
            if xf in ("event", "events"):
                continue
            for raw_tok in _as_list(crec.fm.get(xf)):
                tok = str(raw_tok).strip()
                if tok:
                    for xrec in xref_events.get((xf, tok), ()):
                        add_ev(xrec)

        for pseg in crec.segments:
            for tok in pseg.direct_tags.get("events", ()):
                erec = events_col.get(tok)
                if erec:
                    add_ev(erec)

        for erec in explicit_by_clip.get(crec.slug, ()):
            add_ev(erec)

        if ev_list:
            result[crec.slug] = ev_list

    return result


def _resolve_clip_dance_year(crec: ClipRecord, clip_events: list[EntityRecord]) -> Optional[int]:
    ev_years = [
        yr
        for erec in clip_events
        if (yr := _resolve_event_series_and_year(erec)[2]) is not None
    ]
    if ev_years:
        return min(ev_years)
    for yfield in ("year", "recorded_year"):
        raw_y = crec.fm.get(yfield)
        if raw_y is None or isinstance(raw_y, bool):
            continue
        ys = str(raw_y).strip()
        if _YEAR_EXACT_RE.match(ys):
            yi = int(ys)
            if 1920 <= yi <= 2099:
                return yi
    haystack = re.sub(r"[_-]+", " ", f"{crec.fm.get('title') or ''} {crec.slug}")
    m = _YEAR_4DIGIT_RE.search(haystack)
    if m:
        return int(m.group(1))
    return None


def _build_person_events_and_types_xref(
    ordered_clips: list[str],
    arc: Archive,
    clip_events_map: dict[str, list[EntityRecord]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    ev_clips: defaultdict[str, set[str]] = defaultdict(set)
    ev_meta: dict[str, tuple[EntityRecord, str, str, Optional[int]]] = {}
    ctype_clips: defaultdict[str, set[str]] = defaultdict(set)

    for cslug in ordered_clips:
        crec = arc.clips_by_slug.get(cslug)
        if crec is None:
            continue
        for erec in clip_events_map.get(cslug, ()):
            ev_id = erec.target_id or erec.stem
            ev_clips[ev_id].add(cslug)
            if ev_id not in ev_meta:
                sid, stitle, yr = _resolve_event_series_and_year(erec)
                ev_meta[ev_id] = (erec, sid, stitle, yr)
        raw_ct = str(crec.fm.get("clip_type") or "").strip().lower()
        if raw_ct:
            ctype_clips[raw_ct].add(cslug)

    events_xref: list[dict[str, Any]] = []
    series_clips: defaultdict[str, set[str]] = defaultdict(set)
    series_title_map: dict[str, str] = {}
    series_editions: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)

    for ev_id, cset in ev_clips.items():
        erec, sid, stitle, yr = ev_meta[ev_id]
        sorted_c = sorted(cset)
        item: dict[str, Any] = {
            "id": ev_id,
            "title": erec.title,
            "url": erec.url,
            "series_id": sid,
            "series_title": stitle,
            "count": len(sorted_c),
            "clips": sorted_c,
        }
        if yr is not None:
            item["year"] = yr
        events_xref.append(item)

        series_clips[sid].update(sorted_c)
        series_title_map.setdefault(sid, stitle)
        ed_item: dict[str, Any] = {
            "id": ev_id,
            "title": erec.title,
            "url": erec.url,
            "count": len(sorted_c),
            "clips": sorted_c,
        }
        if yr is not None:
            ed_item["year"] = yr
        series_editions[sid].append(ed_item)

    events_xref.sort(key=lambda x: (-x["count"], -(x.get("year") or 0), x["title"].lower(), x["id"]))

    event_series_xref: list[dict[str, Any]] = []
    for sid, cset in series_clips.items():
        editions = series_editions[sid]
        editions.sort(key=lambda x: (-(x.get("year") or 0), x["title"].lower(), x["id"]))
        sorted_c = sorted(cset)
        s_item: dict[str, Any] = {
            "id": sid,
            "title": series_title_map[sid],
            "count": len(sorted_c),
            "clips": sorted_c,
            "editions": editions,
            "url": editions[0]["url"] if len(editions) == 1 else "",
        }
        if len(editions) == 1:
            s_item["edition_id"] = editions[0]["id"]
            s_item["edition_title"] = editions[0]["title"]
        event_series_xref.append(s_item)
    event_series_xref.sort(key=lambda x: (-x["count"], x["title"].lower(), x["id"]))

    clip_types_xref: list[dict[str, Any]] = []
    if len(ctype_clips) >= 2:
        for ct, cset in ctype_clips.items():
            sorted_c = sorted(cset)
            clip_types_xref.append(
                {
                    "id": ct,
                    "label": _humanize_slug(ct),
                    "count": len(sorted_c),
                    "clips": sorted_c,
                }
            )
        clip_types_xref.sort(key=lambda x: (-x["count"], x["label"].lower()))

    return events_xref, event_series_xref, clip_types_xref


def generate_person_timelines(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    entity_index: Optional[dict[str, Any]] = None,
    person_partners: Optional[dict[str, list[dict[str, Any]]]] = None,
    out_dir: Optional[Path] = None,
) -> dict[str, dict[str, Any]]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    ent_idx = entity_index if entity_index is not None else generate_entity_index(project_dir, archive=arc, out_dir=data_dir)
    pp_idx = person_partners if person_partners is not None else generate_person_partners(project_dir, archive=arc, out_dir=data_dir)
    clip_events_map = _collect_clip_events(arc)

    output: dict[str, dict[str, Any]] = {}

    for prec in arc.by_col["people"]:
        if prec.fm.get("layout") == "redirect":
            continue
        ent = ent_idx.get(prec.key, {})
        ordered_clips = [cs for cs in ent.get("clips", ()) if cs in arc.clips_by_slug]
        if len(ordered_clips) < 2:
            continue

        # Precompute clip -> partners (consistent with person_partners.json segment logic)
        partners_list = pp_idx.get(prec.target_id, ())
        clip_to_partner_ids: defaultdict[str, list[str]] = defaultdict(list)
        clip_to_partner_titles: defaultdict[str, list[str]] = defaultdict(list)
        for pitem in partners_list:
            pid = str(pitem["id"])
            ptitle = str(pitem["title"])
            for cslug in pitem.get("clips", ()):
                clip_to_partner_ids[cslug].append(pid)
                clip_to_partner_titles[cslug].append(ptitle)

        # Precompute clip -> song titles
        clip_to_songs: defaultdict[str, list[str]] = defaultdict(list)
        for sitem in ent.get("songs_xref", ()):
            stitle = str(sitem["title"])
            for cslug in sitem.get("clips", ()):
                clip_to_songs[cslug].append(stitle)

        year_counts: defaultdict[int, int] = defaultdict(int)
        undated_clips: list[str] = []
        clips_payload: dict[str, dict[str, Any]] = {}
        ctype_counts: defaultdict[str, int] = defaultdict(int)

        partner_cells: defaultdict[str, defaultdict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        partner_years: defaultdict[str, list[int]] = defaultdict(list)
        solo_clips: list[str] = []
        solo_cells: defaultdict[str, list[str]] = defaultdict(list)
        solo_years: list[int] = []

        ev_series_cells: defaultdict[str, defaultdict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        ev_series_years: defaultdict[str, list[int]] = defaultdict(list)
        ev_series_clips: defaultdict[str, list[str]] = defaultdict(list)
        ev_series_title: dict[str, str] = {}
        ev_series_editions_by_id: defaultdict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        ev_series_editions_by_yr: defaultdict[str, dict[str, dict[str, str]]] = defaultdict(dict)
        no_ev_clips: list[str] = []
        no_ev_cells: defaultdict[str, list[str]] = defaultdict(list)
        no_ev_years: list[int] = []

        dated_count = 0

        for cslug in ordered_clips:
            crec = arc.clips_by_slug[cslug]
            cevs = clip_events_map.get(cslug, [])
            yr = _resolve_clip_dance_year(crec, cevs)
            if yr is not None:
                dated_count += 1
                col_key = str(yr)
                year_counts[yr] += 1
            else:
                col_key = "undated"
                undated_clips.append(cslug)

            raw_title = str(crec.fm.get("title") or "").strip()
            ctitle = _humanize_slug(cslug, split_hyphens=False) if raw_title in GENERIC_CLIP_TITLES else raw_title
            raw_ct = str(crec.fm.get("clip_type") or "").strip().lower()
            ctype = raw_ct if raw_ct else "other"
            ctype_counts[ctype] += 1

            c_obj: dict[str, Any] = {
                "t": ctitle,
                "u": crec.url,
                "y": col_key,
                "ct": ctype,
            }

            if cevs:
                ev_ids: list[str] = []
                ev_titles: list[str] = []
                ev_urls: list[str] = []
                es_ids: list[str] = []
                es_titles: list[str] = []
                seen_es: set[str] = set()
                for erec in cevs:
                    ev_id = erec.target_id or erec.stem
                    sid, stitle, eyr = _resolve_event_series_and_year(erec)
                    ev_ids.append(ev_id)
                    ev_titles.append(erec.title)
                    ev_urls.append(erec.url)
                    ev_series_title.setdefault(sid, stitle)
                    ev_series_editions_by_id[sid].setdefault(
                        ev_id,
                        {"id": ev_id, "title": erec.title, "url": erec.url, "year": eyr},
                    )
                    ed_yr_key = str(eyr) if eyr is not None else col_key
                    ev_series_editions_by_yr[sid].setdefault(
                        ed_yr_key,
                        {"id": ev_id, "title": erec.title, "url": erec.url},
                    )
                    if sid not in seen_es:
                        seen_es.add(sid)
                        es_ids.append(sid)
                        es_titles.append(stitle)
                        ev_series_clips[sid].append(cslug)
                        ev_series_cells[sid][col_key].append(cslug)
                        if yr is not None:
                            ev_series_years[sid].append(yr)
                c_obj["ev"] = ev_ids
                c_obj["evt"] = ev_titles
                c_obj["evu"] = ev_urls
                c_obj["es"] = es_ids
                c_obj["est"] = es_titles
            else:
                no_ev_clips.append(cslug)
                no_ev_cells[col_key].append(cslug)
                if yr is not None:
                    no_ev_years.append(yr)

            pids = clip_to_partner_ids.get(cslug)
            if pids:
                c_obj["p"] = pids
                c_obj["pt"] = clip_to_partner_titles[cslug]
                for pid in pids:
                    partner_cells[pid][col_key].append(cslug)
                    if yr is not None:
                        partner_years[pid].append(yr)
            else:
                solo_clips.append(cslug)
                solo_cells[col_key].append(cslug)
                if yr is not None:
                    solo_years.append(yr)

            songs = clip_to_songs.get(cslug)
            if songs:
                c_obj["s"] = songs

            clips_payload[cslug] = c_obj

        if dated_count < 2:
            continue

        sorted_years = sorted(year_counts)
        columns: list[dict[str, Any]] = []
        for idx, y in enumerate(sorted_years):
            gap_years = (y - sorted_years[idx - 1] - 1) if idx > 0 else 0
            columns.append(
                {
                    "key": str(y),
                    "label": str(y),
                    "year": y,
                    "gap_before": gap_years > 0,
                    "gap_years": max(0, gap_years),
                    "count": year_counts[y],
                }
            )

        partner_rows: list[dict[str, Any]] = []
        for pitem in partners_list:
            pid = str(pitem["id"])
            c_in_person = [cs for cs in pitem.get("clips", ()) if cs in clips_payload]
            if not c_in_person:
                continue
            pyrs = partner_years.get(pid, ())
            partner_rows.append(
                {
                    "id": pid,
                    "title": str(pitem["title"]),
                    "url": str(pitem.get("url") or ""),
                    "count": len(c_in_person),
                    "first_year": min(pyrs) if pyrs else None,
                    "last_year": max(pyrs) if pyrs else None,
                    "is_solo": False,
                    "cells": dict(partner_cells[pid]),
                }
            )
        partner_rows.sort(key=lambda x: (-x["count"], x["title"].lower(), x["id"]))
        if solo_clips:
            partner_rows.append(
                {
                    "id": "_solo",
                    "title": "Solo / Other",
                    "url": "",
                    "count": len(solo_clips),
                    "first_year": min(solo_years) if solo_years else None,
                    "last_year": max(solo_years) if solo_years else None,
                    "is_solo": True,
                    "cells": dict(solo_cells),
                }
            )

        event_rows: list[dict[str, Any]] = []
        for sid, sclips in ev_series_clips.items():
            eds = list(ev_series_editions_by_id[sid].values())
            single_ed = eds[0] if len(eds) == 1 else None
            eyrs = ev_series_years.get(sid, ())
            event_rows.append(
                {
                    "id": sid,
                    "title": single_ed["title"] if single_ed else ev_series_title[sid],
                    "url": single_ed["url"] if single_ed else "",
                    "edition_id": single_ed["id"] if single_ed else "",
                    "count": len(sclips),
                    "first_year": min(eyrs) if eyrs else None,
                    "last_year": max(eyrs) if eyrs else None,
                    "is_other": False,
                    "editions": dict(ev_series_editions_by_yr[sid]),
                    "cells": dict(ev_series_cells[sid]),
                }
            )
        event_rows.sort(key=lambda x: (-x["count"], x["title"].lower(), x["id"]))
        if no_ev_clips:
            event_rows.append(
                {
                    "id": "_no_event",
                    "title": "No Event Tagged",
                    "url": "",
                    "edition_id": "",
                    "count": len(no_ev_clips),
                    "first_year": min(no_ev_years) if no_ev_years else None,
                    "last_year": max(no_ev_years) if no_ev_years else None,
                    "is_other": True,
                    "editions": {},
                    "cells": dict(no_ev_cells),
                }
            )

        clip_types_out: list[dict[str, Any]] = [
            {
                "id": ct,
                "label": "Other / Unspecified" if ct == "other" else _humanize_slug(ct),
                "count": cnt,
            }
            for ct, cnt in ctype_counts.items()
        ]
        clip_types_out.sort(key=lambda x: (_CLIP_TYPE_RANK.get(x["id"], 99), -x["count"], x["label"].lower()))

        output[prec.target_id] = {
            "min_year": sorted_years[0],
            "max_year": sorted_years[-1],
            "clip_count": len(ordered_clips),
            "dated_count": dated_count,
            "partner_count": sum(1 for r in partner_rows if not r["is_solo"]),
            "event_series_count": sum(1 for r in event_rows if not r["is_other"]),
            "columns": columns,
            "has_undated": len(undated_clips) > 0,
            "undated_clips": undated_clips,
            "partner_rows": partner_rows,
            "event_rows": event_rows,
            "clip_types": clip_types_out,
            "clips": clips_payload,
        }

    _write_data_json(data_dir, "person_timelines.json", output)
    return output


def generate_entity_index(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    out_dir: Optional[Path] = None,
) -> dict[str, Any]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    clips_by_slug = arc.clips_by_slug
    routine_data_keys = arc.routine_data_keys
    move_choreos = _extract_routine_choreography_moves(arc)
    clip_events_map = _collect_clip_events(arc)

    active_xref_fields = {
        str(rec.fm["crossref"]).strip()
        for rec in arc.entities.values()
        if rec.fm.get("crossref") and rec.fm.get("crossref_id")
    }
    clips_by_xref: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    clips_by_col_token: dict[str, defaultdict[str, list[str]]] = {
        c: defaultdict(list) for c in ("people", "bands", *TAG_COLLECTIONS)
    }
    seg_clips_by_col_token: dict[str, defaultdict[str, list[ClipRecord]]] = {
        c: defaultdict(list) for c in ("people", "bands", *TAG_COLLECTIONS)
    }
    clips_by_routine_sync: defaultdict[str, list[str]] = defaultdict(list)
    valid_sync_clip_slugs: set[str] = set()
    explicit_music_wide: dict[str, defaultdict[str, set[str]]] = {
        "songs": defaultdict(set),
        "bands": defaultdict(set),
    }
    explicit_music_seg: dict[str, defaultdict[str, defaultdict[str, set[str]]]] = {
        "songs": defaultdict(lambda: defaultdict(set)),
        "bands": defaultdict(lambda: defaultdict(set)),
    }

    for mcol in ("songs", "bands"):
        for mrec in arc.by_col[mcol]:
            for raw_c in _as_list(mrec.fm.get("clips")):
                cs = str(raw_c).strip()
                if "#" in cs:
                    base, sid = cs.split("#", 1)
                    if base in clips_by_slug and sid:
                        explicit_music_seg[mcol][clips_by_slug[base].slug][sid].add(mrec.stem)
                elif cs in clips_by_slug:
                    explicit_music_wide[mcol][clips_by_slug[cs].slug].add(mrec.stem)

    def _canon_song_id(tok: str) -> str:
        mrec = arc.col_lookup["songs"].get(tok)
        return mrec.stem if mrec else tok

    def _canon_performer_id(tok: str) -> str:
        canon, pdoc = _resolve_performer_token(tok, arc.performers_by_id, arc.performer_alias)
        if pdoc is not None:
            return pdoc.target_id if pdoc.collection == "people" else pdoc.stem
        return canon

    song_to_performers: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    performer_to_songs: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for crec in arc.clips:
        fm = crec.fm
        cslug = crec.slug

        for xfield in active_xref_fields:
            for xval in _as_list(fm.get(xfield)):
                xtok = str(xval).strip()
                if xtok:
                    clips_by_xref[(xfield, xtok)].append(cslug)

        for pe in _as_list(fm.get("people")):
            pref = _parse_person_ref(pe)
            if pref:
                clips_by_col_token["people"][pref.pid].append(cslug)

        for raw_perf in _as_list(fm.get("performers")):
            ptok = str(raw_perf).strip()
            if not ptok:
                continue
            canon, pdoc = _resolve_performer_token(ptok, arc.performers_by_id, arc.performer_alias)
            if pdoc is not None and pdoc.collection == "people":
                clips_by_col_token["people"][canon].append(cslug)
            else:
                clips_by_col_token["bands"][canon or ptok].append(cslug)

        for col in TAG_COLLECTIONS:
            field_key = CLIP_FIELD_FOR_COL.get(col, col)
            for item in _as_list(fm.get(field_key)):
                tok = str(item).strip()
                if tok:
                    clips_by_col_token[col][tok].append(cslug)

        clip_whole_songs = {
            _canon_song_id(str(item).strip())
            for item in _as_list(fm.get("song"))
            if str(item).strip()
        } | explicit_music_wide["songs"].get(cslug, set())
        clip_whole_performers = {
            _canon_performer_id(str(item).strip())
            for item in _as_list(fm.get("performers"))
            if str(item).strip()
        } | explicit_music_wide["bands"].get(cslug, set())
        for s_id in clip_whole_songs:
            for p_id in clip_whole_performers:
                song_to_performers[s_id][p_id].add(cslug)
                performer_to_songs[p_id][s_id].add(cslug)

        rsync = fm.get("routine_sync")
        if isinstance(rsync, dict) and rsync.get("routine"):
            rid = str(rsync["routine"]).strip()
            if rid:
                clips_by_routine_sync[rid].append(cslug)
                if str(fm.get("youtube_id") or "").strip() and rid in routine_data_keys:
                    valid_sync_clip_slugs.add(cslug)

        if crec.segments:
            seen_seg_toks: defaultdict[str, set[str]] = defaultdict(set)
            seg_songs_direct: list[set[str]] = []
            seg_perfs_direct: list[set[str]] = []
            for pseg in crec.segments:
                for col, fset in pseg.col_tokens.items():
                    seen_seg_toks[col].update(fset)
                ss = {_canon_song_id(t) for t in pseg.direct_tags.get("songs", ())}
                ss |= explicit_music_seg["songs"][cslug].get(pseg.sid, set())
                sp = {_canon_performer_id(t) for t in pseg.direct_performers}
                sp |= explicit_music_seg["bands"][cslug].get(pseg.sid, set())
                seg_songs_direct.append(ss)
                seg_perfs_direct.append(sp)
            for col, toks in seen_seg_toks.items():
                for tok in toks:
                    seg_clips_by_col_token[col][tok].append(crec)
            for pseg in crec.segments:
                eff_s = set(seg_songs_direct[pseg.idx])
                eff_p = set(seg_perfs_direct[pseg.idx])
                for oidx in pseg.outer_indices:
                    eff_s |= seg_songs_direct[oidx]
                    eff_p |= seg_perfs_direct[oidx]
                if not eff_s:
                    eff_s = clip_whole_songs
                if not eff_p:
                    eff_p = clip_whole_performers
                for s_id in eff_s:
                    for p_id in eff_p:
                        song_to_performers[s_id][p_id].add(cslug)
                        performer_to_songs[p_id][s_id].add(cslug)

    output: dict[str, Any] = {}

    for key, rec in arc.entities.items():
        col = rec.collection
        fm = rec.fm
        ordered_clips: list[str] = []
        seen_clips: set[str] = set()
        explicit_segs: defaultdict[str, list[str]] = defaultdict(list)

        def add_clip(cid: str) -> None:
            if cid and cid not in seen_clips:
                seen_clips.add(cid)
                ordered_clips.append(cid)

        for raw_c in _as_list(fm.get("clips")):
            cs = str(raw_c).strip()
            if not cs:
                continue
            if "#" in cs:
                base_cid, ex_sid = cs.split("#", 1)
                cobj = clips_by_slug.get(base_cid)
                if cobj and ex_sid:
                    explicit_segs[cobj.slug].append(ex_sid)
                    add_clip(cobj.slug)
            else:
                cobj = clips_by_slug.get(cs)
                if cobj:
                    add_clip(cobj.slug)

        xref_field = str(fm.get("crossref") or "").strip()
        xref_id = str(fm.get("crossref_id") or "").strip()
        if xref_field and xref_id:
            for cslug in clips_by_xref.get((xref_field, xref_id), ()):
                add_clip(cslug)

        match_tokens = {t for t in (rec.target_id, rec.stem, rec.slug) if t}
        if col in clips_by_col_token:
            tok_map = clips_by_col_token[col]
            if len(match_tokens) == 1:
                for cslug in tok_map.get(next(iter(match_tokens)), ()):
                    add_clip(cslug)
            else:
                matched_set: set[str] = set()
                for t in match_tokens:
                    matched_set.update(tok_map.get(t, ()))
                for cslug in sorted(matched_set):
                    add_clip(cslug)

        if col == "routines":
            r_tokens = match_tokens | ({rec.routine_data_key} if rec.routine_data_key else set())
            matched_sync: set[str] = set()
            for t in r_tokens:
                matched_sync.update(clips_by_routine_sync.get(t, ()))
            for cslug in sorted(matched_sync):
                add_clip(cslug)

        segments_by_clip: dict[str, list[dict[str, str]]] = {}
        total_segs = 0
        if col in ("people", "bands", *TAG_COLLECTIONS) and (match_tokens or explicit_segs):
            cand_clips: dict[str, ClipRecord] = {}
            for t in match_tokens:
                for crec in seg_clips_by_col_token[col].get(t, ()):
                    cand_clips[crec.slug] = crec
            for ex_cslug in explicit_segs:
                cobj = clips_by_slug.get(ex_cslug)
                if cobj and cobj.segments:
                    cand_clips[cobj.slug] = cobj

            for scid in sorted(cand_clips):
                crec = cand_clips[scid]
                ex_list = explicit_segs.get(scid, [])
                direct_indices = {
                    ps.idx for ps in crec.segments if ps.col_tokens.get(col) and (ps.col_tokens[col] & match_tokens)
                }
                if not direct_indices and not ex_list:
                    continue

                matched_sids: list[str] = []
                seen_sids: set[str] = set()
                for esid in ex_list:
                    if esid not in seen_sids:
                        seen_sids.add(esid)
                        matched_sids.append(esid)
                if direct_indices:
                    for ps in crec.segments:
                        if (ps.idx in direct_indices or any(oi in direct_indices for oi in ps.outer_indices)) and ps.sid not in seen_sids:
                            seen_sids.add(ps.sid)
                            matched_sids.append(ps.sid)

                if matched_sids:
                    msid_set = set(matched_sids)
                    matched_objs = sorted(
                        (ps for ps in crec.segments if ps.sid in msid_set),
                        key=lambda ps: (1 if ps.is_bounded else 0, ps.vst, ps.idx),
                    )
                    if matched_objs:
                        add_clip(scid)
                        total_segs += len(matched_objs)
                        seg_items = []
                        for ps in matched_objs:
                            sitem = {"id": ps.sid, "label": ps.title}
                            if ps.time_str:
                                sitem["time_str"] = ps.time_str
                            if ps.desc_plain_18:
                                sitem["desc"] = ps.desc_plain_18
                            seg_items.append(sitem)
                        segments_by_clip[scid] = seg_items

        thumb_featured_img = str(fm.get("featured-img") or "").strip()
        thumb_youtube_id = ""
        thumb_ig_type = ""
        if not thumb_featured_img and ordered_clips:
            for cid in ordered_clips:
                cobj = clips_by_slug.get(cid)
                if not cobj:
                    continue
                cfm = cobj.fm
                c_fimg = str(cfm.get("featured-img") or "").strip()
                c_yt = str(cfm.get("youtube_id") or "").strip()
                c_ig = str(cfm.get("instagram_id") or "").strip()
                if c_fimg:
                    thumb_featured_img = c_fimg
                    break
                if c_yt:
                    thumb_youtube_id = c_yt
                    break
                if not thumb_ig_type and c_ig:
                    thumb_ig_type = str(cfm.get("instagram_type") or "p").strip() or "p"

        entry: dict[str, Any] = {}
        if ordered_clips:
            entry["clips"] = ordered_clips
            entry["clip_count"] = len(ordered_clips)
            entry["media_count"] = sum(max(1, len(segments_by_clip.get(cid, ()))) for cid in ordered_clips)
        if total_segs > 0:
            entry["segment_count"] = total_segs
            entry["segments_by_clip"] = segments_by_clip
        if thumb_featured_img:
            entry["thumb_featured_img"] = thumb_featured_img
        elif thumb_youtube_id:
            entry["thumb_youtube_id"] = thumb_youtube_id
        elif thumb_ig_type:
            entry["thumb_ig_clip"] = {"instagram_type": thumb_ig_type}

        excerpt = _strip_markdown_excerpt(str(fm.get("summary") or rec.body or ""), "", max_words=20)
        if excerpt:
            entry["excerpt"] = excerpt
        prose_words = _count_prose_words(f"{fm.get('summary') or ''} {rec.body}")
        if prose_words > 0:
            entry["prose_words"] = prose_words

        def _build_songs_xref_for_tokens() -> list[dict[str, Any]]:
            merged_songs: defaultdict[str, set[str]] = defaultdict(set)
            for tok in match_tokens:
                for sid, cset in performer_to_songs.get(tok, {}).items():
                    srec = arc.col_lookup["songs"].get(sid)
                    canon_sid = srec.stem if srec else sid
                    merged_songs[canon_sid].update(cset)
            if not merged_songs:
                return []
            xref_items = []
            for sid, cset in merged_songs.items():
                srec = arc.col_lookup["songs"].get(sid)
                xref_items.append(
                    {
                        "id": sid,
                        "title": srec.title if srec else _humanize_slug(sid),
                        "url": srec.url if srec else "",
                        "count": len(cset),
                        "clips": sorted(cset),
                    }
                )
            xref_items.sort(key=lambda x: (-x["count"], x["title"].lower(), x["id"]))
            return xref_items

        if col == "people":
            if rec.is_historical_figure:
                entry["is_historical_figure"] = True
            entry["categories"] = list(rec.categories)
            entry["category_labels"] = list(rec.category_labels)
            p_songs_xref = _build_songs_xref_for_tokens()
            if p_songs_xref:
                entry["songs_xref"] = p_songs_xref
            p_events_xref, p_series_xref, p_ctypes_xref = _build_person_events_and_types_xref(
                ordered_clips, arc, clip_events_map
            )
            if p_events_xref:
                entry["events_xref"] = p_events_xref
            if p_series_xref:
                entry["event_series_xref"] = p_series_xref
            if p_ctypes_xref:
                entry["clip_types_xref"] = p_ctypes_xref
        elif col == "routines":
            has_choreo = bool(rec.routine_data_key in routine_data_keys or rec.stem in routine_data_keys)
            sync_slugs: set[str] = set()
            for r_tok in {rec.routine_data_key, rec.stem, rec.slug}:
                if r_tok:
                    for cslug in clips_by_routine_sync.get(r_tok, ()):
                        if cslug in valid_sync_clip_slugs:
                            sync_slugs.add(cslug)
            for oc in ordered_clips:
                if oc in valid_sync_clip_slugs:
                    sync_slugs.add(oc)
            ftoks = []
            if has_choreo:
                entry["has_choreography"] = True
                r_data_k = rec.routine_data_key if rec.routine_data_key in routine_data_keys else rec.stem
                bar_cnt = arc.routine_bar_counts.get(r_data_k, 0)
                if bar_cnt:
                    entry["choreography_bars"] = bar_cnt
                ftoks.append("choreography")
            if sync_slugs:
                entry["has_sync"] = True
                entry["sync_count"] = len(sync_slugs)
                ordered_sync_slugs = [oc for oc in ordered_clips if oc in sync_slugs] + sorted(
                    sync_slugs - set(ordered_clips)
                )
                sync_clips_list: list[dict[str, Any]] = []
                for sc_slug in ordered_sync_slugs:
                    cobj = clips_by_slug.get(sc_slug)
                    if not cobj:
                        continue
                    sc_item: dict[str, Any] = {
                        "slug": cobj.slug,
                        "title": str(cobj.fm.get("title") or _humanize_slug(cobj.slug)).strip(),
                        "url": cobj.url,
                    }
                    sc_ctype = str(cobj.fm.get("clip_type") or "").strip()
                    if sc_ctype:
                        sc_item["clip_type"] = sc_ctype
                    sync_clips_list.append(sc_item)
                if sync_clips_list:
                    entry["sync_clips"] = sync_clips_list
                ftoks.append("synchronized_practice")
            if ftoks:
                entry["filter_tokens"] = " ".join(ftoks)
        elif col == "songs":
            merged_perfs: defaultdict[str, set[str]] = defaultdict(set)
            for tok in match_tokens:
                for pid, cset in song_to_performers.get(tok, {}).items():
                    canon_pid, prec = _resolve_performer_token(pid, arc.performers_by_id, arc.performer_alias)
                    key_pid = (prec.target_id if prec.collection == "people" else prec.stem) if prec else canon_pid
                    merged_perfs[key_pid].update(cset)
            if merged_perfs:
                xref_items = []
                for pid, cset in merged_perfs.items():
                    _, prec = _resolve_performer_token(pid, arc.performers_by_id, arc.performer_alias)
                    xref_items.append(
                        {
                            "id": pid,
                            "title": prec.title if prec else _humanize_slug(pid),
                            "url": prec.url if prec else "",
                            "collection": prec.collection if prec else "performers",
                            "count": len(cset),
                            "clips": sorted(cset),
                        }
                    )
                xref_items.sort(key=lambda x: (-x["count"], x["title"].lower(), x["id"]))
                entry["performers_xref"] = xref_items
        elif col == "bands":
            b_songs_xref = _build_songs_xref_for_tokens()
            if b_songs_xref:
                entry["songs_xref"] = b_songs_xref
        elif col in ("jazz", "aerials"):
            choreos = move_choreos.get(key)
            if choreos:
                entry["choreographies"] = choreos
                entry["choreography_count"] = len(choreos)
                entry["filter_tokens"] = " ".join(["in_choreography", *(c["id"] for c in choreos)])

        output[key] = entry

    for col_recs in arc.by_col.values():
        ranked = sorted(col_recs, key=lambda r: _entity_card_sort_key(r, output[r.key]))
        for rank, r in enumerate(ranked):
            output[r.key]["sort_rank"] = f"{rank:06d}"
        name_ranked = sorted(col_recs, key=lambda r: _entity_name_sort_key(r, output[r.key]))
        for rank, r in enumerate(name_ranked):
            output[r.key]["name_sort_rank"] = f"{rank:06d}"

    output["_category_filters"] = _build_category_filters(arc, output)
    _write_data_json(data_dir, "entity_index.json", output)
    return output


def _ref_obj(rec: EntityRecord) -> dict[str, Any]:
    obj: dict[str, Any] = {"url": rec.url, "title": rec.title, "collection": rec.collection}
    if rec.is_historical_figure:
        obj["historical_figure"] = True
    return obj


def generate_backlinks(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    out_dir: Optional[Path] = None,
) -> dict[str, dict[str, Any]]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")

    explicit_non_people_by_clip: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    explicit_people_by_clip: defaultdict[str, list[EntityRecord]] = defaultdict(list)
    explicit_music_by_clip: dict[str, defaultdict[str, list[EntityRecord]]] = {
        "songs": defaultdict(list),
        "bands": defaultdict(list),
    }
    xref_by_field_val: defaultdict[tuple[str, str], list[EntityRecord]] = defaultdict(list)
    active_xref_fields: set[str] = set()

    for rec in arc.entities.values():
        fm = rec.fm
        xfield = str(fm.get("crossref") or "").strip()
        xid = str(fm.get("crossref_id") or "").strip()
        if xfield and xid:
            active_xref_fields.add(xfield)
            xref_by_field_val[(xfield, xid)].append(rec)
        for raw_c in _as_list(fm.get("clips")):
            cbase = str(raw_c).split("#", 1)[0].strip()
            cobj = arc.clips_by_slug.get(cbase)
            if not cobj:
                continue
            if rec.collection == "people":
                explicit_people_by_clip[cobj.stem].append(rec)
            else:
                explicit_non_people_by_clip[cobj.stem].append(_ref_obj(rec))
                if rec.collection in ("songs", "bands"):
                    explicit_music_by_clip[rec.collection][cobj.stem].append(rec)

    for rpage in arc.root_pages:
        for raw_c in _as_list(rpage["fm"].get("clips")):
            cbase = str(raw_c).split("#", 1)[0].strip()
            cobj = arc.clips_by_slug.get(cbase)
            if cobj:
                explicit_non_people_by_clip[cobj.stem].append(
                    {"url": rpage["url"], "title": rpage["title"], "collection": ""}
                )

    routine_by_alias: dict[str, EntityRecord] = {}
    for r_rec in arc.by_col["routines"]:
        for alias in (r_rec.stem, r_rec.slug, r_rec.routine_data_key):
            if alias and alias not in routine_by_alias:
                routine_by_alias[alias] = r_rec

    output: dict[str, dict[str, Any]] = {}

    for crec in arc.clips:
        cstem = crec.stem
        cfm = crec.fm
        refs: list[dict[str, Any]] = []
        seen_urls: set[str] = {crec.url}

        def add_ref(robj: dict[str, Any]) -> None:
            u = robj["url"]
            if u and u not in seen_urls:
                seen_urls.add(u)
                refs.append(robj)

        for robj in explicit_non_people_by_clip.get(cstem, ()):
            add_ref(robj)

        for xfield in active_xref_fields:
            for xval in _as_list(cfm.get(xfield)):
                xtok = str(xval).strip()
                if xtok:
                    for xrec in xref_by_field_val.get((xfield, xtok), ()):
                        add_ref(_ref_obj(xrec))

        for ct_col in TAG_COLLECTIONS:
            field_key = CLIP_FIELD_FOR_COL.get(ct_col, ct_col)
            for raw_tid in _as_list(cfm.get(field_key)):
                target_rec = arc.col_lookup[ct_col].get(str(raw_tid).strip())
                if target_rec:
                    add_ref(_ref_obj(target_rec))

        for raw_perf in _as_list(cfm.get("performers")):
            _, perf_rec = _resolve_performer_token(str(raw_perf), arc.performers_by_id, arc.performer_alias)
            if perf_rec:
                add_ref(_ref_obj(perf_rec))

        rsync = cfm.get("routine_sync")
        if isinstance(rsync, dict) and rsync.get("routine"):
            r_rec = routine_by_alias.get(str(rsync["routine"]).strip())
            if r_rec:
                add_ref(_ref_obj(r_rec))

        clip_people: list[dict[str, Any]] = []
        seen_pids: set[str] = set()

        def add_clip_person(pref: PersonRef) -> None:
            canon = arc.person_alias.get(pref.pid, pref.pid)
            if canon in seen_pids:
                return
            seen_pids.add(canon)
            pdoc = arc.people_by_pid.get(canon)
            item: dict[str, Any] = {
                "title": pref.custom_name or (pdoc.title if pdoc else _humanize_slug(pref.pid, split_hyphens=False))
            }
            if pdoc:
                item["url"] = pdoc.url
                if pdoc.is_historical_figure:
                    item["historical_figure"] = True
            if pref.role:
                item["role"] = pref.role
            clip_people.append(item)

        for pe in _as_list(cfm.get("people")):
            pref = _parse_person_ref(pe)
            if pref:
                add_clip_person(pref)

        for pdoc in explicit_people_by_clip.get(cstem, ()):
            add_clip_person(PersonRef(pid=pdoc.target_id))

        clip_music: list[dict[str, Any]] = []
        seen_music_songs: set[str] = set()
        seen_music_perfs: set[str] = set()

        def add_song_token(tok: str) -> None:
            tid = str(tok).strip()
            if not tid:
                return
            mdoc = arc.col_lookup["songs"].get(tid)
            canon_id = mdoc.stem if mdoc else tid
            if canon_id in seen_music_songs:
                return
            seen_music_songs.add(canon_id)
            clip_music.append(
                {
                    "collection": "songs",
                    "id": canon_id,
                    "title": mdoc.title if mdoc else _humanize_slug(tid),
                    "url": mdoc.url if mdoc else "",
                    "emoji": COL_CHIP_EMOJI["songs"],
                }
            )

        def add_performer_token(tok: str) -> None:
            tid = str(tok).strip()
            if not tid:
                return
            canon_id, pdoc = _resolve_performer_token(tid, arc.performers_by_id, arc.performer_alias)
            key_id = (pdoc.target_id if pdoc.collection == "people" else pdoc.stem) if pdoc else canon_id
            if not key_id or key_id in seen_music_perfs:
                return
            seen_music_perfs.add(key_id)
            if pdoc is not None and pdoc.collection == "bands":
                pcol, pemoji = "bands", "🎺"
            elif pdoc is not None:
                pcol = "people"
                pemoji = "👤" if pdoc.is_historical_figure else "🎤"
            else:
                pcol, pemoji = "performers", "🎤"
            clip_music.append(
                {
                    "collection": pcol,
                    "id": key_id,
                    "title": pdoc.title if pdoc else _humanize_slug(tid, split_hyphens=False),
                    "url": pdoc.url if pdoc else "",
                    "emoji": pemoji,
                }
            )

        for raw_sid in _as_list(cfm.get("song")):
            add_song_token(str(raw_sid))
        for pseg in crec.segments:
            for raw_sid in pseg.direct_tags.get("songs", ()):
                add_song_token(raw_sid)
        for srec in explicit_music_by_clip["songs"].get(cstem, ()):
            add_song_token(srec.stem)

        for raw_pid in _as_list(cfm.get("performers")):
            add_performer_token(str(raw_pid))
        for pseg in crec.segments:
            for raw_pid in pseg.direct_performers:
                add_performer_token(raw_pid)
        for brec in explicit_music_by_clip["bands"].get(cstem, ()):
            add_performer_token(brec.stem)

        clip_entry: dict[str, Any] = {}
        if refs:
            clip_entry["refs"] = refs
        if clip_people:
            clip_entry["people"] = clip_people
        if clip_music:
            clip_entry["music"] = clip_music
        if clip_entry:
            output[f"clips/{cstem}"] = clip_entry

    link_re = re.compile(
        r"/(people|historical_figures|routines|solo_jazz|jazz|aerials|events|historical_clips|bands|songs)/([a-zA-Z0-9_-]+)"
    )
    url_prefix_to_entity: dict[str, EntityRecord] = {}
    for rec in arc.entities.values():
        u_no_slash = rec.url.rstrip("/")
        if u_no_slash:
            url_prefix_to_entity[u_no_slash] = rec
        if rec.collection == "people":
            url_prefix_to_entity[f"/people/{rec.slug}"] = rec
            url_prefix_to_entity[f"/historical_figures/{rec.slug}"] = rec
        elif rec.collection == "jazz":
            url_prefix_to_entity[f"/solo_jazz/{rec.slug}"] = rec

    entity_backlinks: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    entity_seen: defaultdict[str, set[str]] = defaultdict(set)

    def add_entity_bl(target_rec: EntityRecord, source_rec: EntityRecord) -> None:
        if source_rec.url == target_rec.url:
            return
        if source_rec.url not in entity_seen[target_rec.key]:
            entity_seen[target_rec.key].add(source_rec.url)
            entity_backlinks[target_rec.key].append(_ref_obj(source_rec))

    for source_rec in arc.entities.values():
        if "/" in source_rec.body:
            for m in link_re.finditer(source_rec.body):
                target_rec = url_prefix_to_entity.get(f"/{m.group(1)}/{m.group(2)}")
                if target_rec:
                    add_entity_bl(target_rec, source_rec)

    move_choreos = _extract_routine_choreography_moves(arc)
    routine_by_stem = {r.stem: r for r in arc.by_col["routines"]}
    for mv_key, choreos in move_choreos.items():
        mv_rec = arc.entities.get(mv_key)
        if mv_rec:
            for c in choreos:
                r_rec = routine_by_stem.get(c["id"])
                if r_rec:
                    add_entity_bl(mv_rec, r_rec)

    band_people_map: dict[str, list[dict[str, Any]]] = {}
    band_people_seen: dict[str, dict[str, int]] = {}
    person_bands_map: dict[str, list[dict[str, Any]]] = {}
    person_bands_seen: dict[str, dict[str, int]] = {}

    for brec in arc.by_col["bands"]:
        b_people: list[dict[str, Any]] = []
        b_seen: dict[str, int] = {}
        for pe in _as_list(brec.fm.get("people")):
            pref = _parse_person_ref(pe)
            if not pref:
                continue
            canon = arc.person_alias.get(pref.pid, pref.pid)
            pdoc = arc.people_by_pid.get(canon)
            if canon in b_seen:
                existing = b_people[b_seen[canon]]
                if pref.role and not existing.get("role"):
                    existing["role"] = pref.role
                if pdoc:
                    pb_list = person_bands_map.get(pdoc.key)
                    pb_idx_map = person_bands_seen.get(pdoc.key)
                    if pb_list is not None and pb_idx_map is not None and brec.stem in pb_idx_map:
                        pb_entry = pb_list[pb_idx_map[brec.stem]]
                        if pref.role and not pb_entry.get("role"):
                            pb_entry["role"] = pref.role
                continue
            item: dict[str, Any] = {
                "title": pref.custom_name or (pdoc.title if pdoc else _humanize_slug(pref.pid, split_hyphens=False))
            }
            if pdoc:
                item["url"] = pdoc.url
                if pdoc.is_historical_figure:
                    item["historical_figure"] = True
            if pref.role:
                item["role"] = pref.role
            b_seen[canon] = len(b_people)
            b_people.append(item)
            if pdoc:
                add_entity_bl(pdoc, brec)
                add_entity_bl(brec, pdoc)
                pb_list = person_bands_map.setdefault(pdoc.key, [])
                pb_idx_map = person_bands_seen.setdefault(pdoc.key, {})
                if brec.stem not in pb_idx_map:
                    pb_entry: dict[str, Any] = {
                        "id": brec.stem,
                        "title": brec.title,
                        "url": brec.url,
                    }
                    if pref.role:
                        pb_entry["role"] = pref.role
                    pb_idx_map[brec.stem] = len(pb_list)
                    pb_list.append(pb_entry)
        if b_people:
            band_people_map[brec.key] = b_people
            band_people_seen[brec.key] = b_seen

    for prec in arc.by_col["people"]:
        for raw_b in _as_list(prec.fm.get("bands")):
            b_role = ""
            if isinstance(raw_b, dict):
                bid = str(raw_b.get("id") or raw_b.get("band") or "").strip()
                b_role = str(raw_b.get("role") or "").strip()
            else:
                bid = str(raw_b).strip()
            if not bid:
                continue
            brec = arc.col_lookup["bands"].get(bid)
            canon_bid = brec.stem if brec else bid
            pb_list = person_bands_map.setdefault(prec.key, [])
            pb_idx_map = person_bands_seen.setdefault(prec.key, {})
            if canon_bid in pb_idx_map:
                if b_role and not pb_list[pb_idx_map[canon_bid]].get("role"):
                    pb_list[pb_idx_map[canon_bid]]["role"] = b_role
            else:
                pb_entry = {
                    "id": canon_bid,
                    "title": brec.title if brec else _humanize_slug(bid),
                    "url": brec.url if brec else "",
                }
                if b_role:
                    pb_entry["role"] = b_role
                pb_idx_map[canon_bid] = len(pb_list)
                pb_list.append(pb_entry)
            if brec:
                add_entity_bl(brec, prec)
                add_entity_bl(prec, brec)
                b_people = band_people_map.setdefault(brec.key, [])
                b_seen = band_people_seen.setdefault(brec.key, {})
                if prec.target_id in b_seen:
                    if b_role and not b_people[b_seen[prec.target_id]].get("role"):
                        b_people[b_seen[prec.target_id]]["role"] = b_role
                else:
                    p_item: dict[str, Any] = {
                        "title": prec.title,
                        "url": prec.url,
                    }
                    if prec.is_historical_figure:
                        p_item["historical_figure"] = True
                    if b_role:
                        p_item["role"] = b_role
                    b_seen[prec.target_id] = len(b_people)
                    b_people.append(p_item)

    all_ekeys = (
        set(entity_backlinks.keys())
        | set(band_people_map.keys())
        | set(person_bands_map.keys())
        | set(move_choreos.keys())
    )
    for ekey in sorted(all_ekeys):
        ent_out: dict[str, Any] = {}
        if entity_backlinks.get(ekey):
            ent_out["refs"] = entity_backlinks[ekey]
        if band_people_map.get(ekey):
            ent_out["people"] = band_people_map[ekey]
        if person_bands_map.get(ekey):
            ent_out["bands"] = person_bands_map[ekey]
        if move_choreos.get(ekey):
            ent_out["choreographies"] = move_choreos[ekey]
        if ent_out:
            output[ekey] = ent_out

    _write_data_json(data_dir, "backlinks.json", output)
    return output


@dataclass(frozen=True)
class SeoThresholds:
    min_prose_words: int = DEFAULT_SEO_MIN_PROSE_WORDS
    min_clips_or_segments: int = DEFAULT_SEO_MIN_CLIPS_OR_SEGMENTS
    min_clip_refs_or_segments: int = DEFAULT_SEO_MIN_CLIP_REFS_OR_SEGMENTS


def _coerce_seo_int(val: Any, default: int) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _load_seo_thresholds(project_dir: Path) -> SeoThresholds:
    cfg_path = project_dir / "_config.yml"
    if not cfg_path.is_file():
        return SeoThresholds()
    loaded = yaml.load(cfg_path.read_text(encoding="utf-8", errors="replace"), Loader=_YAML_LOADER)
    if not isinstance(loaded, dict):
        return SeoThresholds()
    return SeoThresholds(
        min_prose_words=_coerce_seo_int(loaded.get("seo_min_prose_words"), DEFAULT_SEO_MIN_PROSE_WORDS),
        min_clips_or_segments=_coerce_seo_int(
            loaded.get("seo_min_clips_or_segments"), DEFAULT_SEO_MIN_CLIPS_OR_SEGMENTS
        ),
        min_clip_refs_or_segments=_coerce_seo_int(
            loaded.get("seo_min_clip_refs_or_segments"), DEFAULT_SEO_MIN_CLIP_REFS_OR_SEGMENTS
        ),
    )


def is_entity_seo_indexable(
    rec: EntityRecord,
    ent: dict[str, Any],
    thresholds: SeoThresholds = SeoThresholds(),
) -> bool:
    fm = rec.fm
    if fm.get("published") is False:
        return False
    if fm.get("sitemap") is False:
        return False
    layout = str(fm.get("layout") or "").strip()
    if layout == "redirect":
        return False
    if rec.url in ("/404.html", "/404/"):
        return False
    noindex = fm.get("noindex")
    if noindex is True:
        return False
    if noindex is False:
        return True
    if layout in ("category_home", "page", "default"):
        return True
    prose_words = int(ent.get("prose_words") or 0)
    if ent.get("media_count") is not None:
        topic_items = int(ent["media_count"])
    elif ent.get("clip_count") is not None:
        topic_items = int(ent["clip_count"])
    else:
        topic_items = 0
    return prose_words >= thresholds.min_prose_words or topic_items >= thresholds.min_clips_or_segments


def _pick_rotating_index(period_num: int, count: int, salt: int) -> int:
    if count <= 1:
        return 0
    step = (int(math.floor(count * 0.6180339887)) + salt) % count
    if step < 1:
        step = 1
    while math.gcd(step, count) != 1:
        step = (step + 1) % count
        if step == 0:
            step = 1
    return ((period_num * step) + salt * 7) % count


def generate_homepage_showcase(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    entity_index: Optional[dict[str, Any]] = None,
    out_dir: Optional[Path] = None,
    now_utc: Optional[datetime] = None,
    seo_thresholds: Optional[SeoThresholds] = None,
) -> dict[str, Any]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    ent_idx = entity_index or generate_entity_index(project_dir, archive=arc, out_dir=data_dir)
    dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    day_num = (dt.date() - date(1970, 1, 1)).days
    week_num = (day_num + 3) // 7
    month_num = dt.year * 12 + (dt.month - 1)

    def _docs_for_group(gkey: str) -> list[EntityRecord]:
        if gkey in ("historical_figures", "people"):
            want_hist = gkey == "historical_figures"
            return [
                rec
                for rec in arc.by_col["people"]
                if rec.fm.get("layout") != "redirect" and rec.is_historical_figure == want_hist
            ]
        return [rec for rec in arc.by_col.get(gkey, ()) if rec.fm.get("layout") != "redirect"]

    spotlight_specs = [
        ("jazz", "Solo Jazz Move of the Day", "jazz", day_num, 3),
        ("historical_figures", "Historical Figure of the Week", "figures", week_num, 5),
        ("routines", "Routine of the Month", "routines", month_num, 11),
    ]
    spotlights: dict[str, list[dict[str, Any]]] = {}
    active_spotlight_specs: list[dict[str, Any]] = []

    for gkey, glabel, gtheme, period_num, salt in spotlight_specs:
        items: list[dict[str, Any]] = []
        for rec in _docs_for_group(gkey):
            ent = ent_idx.get(rec.key, {})
            fimg = ent.get("thumb_featured_img") or ""
            yt = ent.get("thumb_youtube_id") or ""
            thumb = f"/assets/img/posts/{fimg}_thumb.jpg" if fimg else (f"https://img.youtube.com/vi/{yt}/hqdefault.jpg" if yt else "")
            excerpt = _strip_markdown_excerpt(str(rec.fm.get("summary") or rec.body or ""), rec.title, max_words=22)
            item: dict[str, Any] = {"title": rec.title, "url": rec.url}
            if thumb:
                item["thumb"] = thumb
            cc = ent.get("clip_count", 0)
            sc = ent.get("segment_count", 0)
            chc = ent.get("choreography_count", 0)
            if cc > 0:
                item["clips"] = cc
            if sc > 0:
                item["segments"] = sc
            if chc > 0:
                item["choreographies"] = chc
            if excerpt:
                item["excerpt"] = excerpt
            if gkey == "routines":
                if ent.get("has_choreography"):
                    item["choreography"] = True
                if ent.get("has_sync"):
                    item["syncPractice"] = True
            items.append(item)
        if items:
            spotlights[gkey] = items
            active_spotlight_specs.append(
                {
                    "key": gkey,
                    "label": glabel,
                    "theme": gtheme,
                    "initial_idx": _pick_rotating_index(period_num, len(items), salt),
                }
            )

    showcase_specs = [
        ("jazz", "Solo Jazz", "/solo_jazz/", "jazz"),
        ("routines", "Routines", "/routines/", "routines"),
        ("historical_clips", "Historical Clips", "/historical_clips/", "historical-clips"),
        ("historical_figures", "Historical Figures", "/historical_figures/", "historical-figures"),
        ("people", "People", "/people/", "people"),
        ("aerials", "Aerials", "/aerials/", "aerials"),
        ("songs", "Songs", "/songs/", "songs"),
        ("bands", "Bands", "/bands/", "bands"),
        ("events", "Events", "/events/", "events"),
    ]
    thresholds = seo_thresholds if seo_thresholds is not None else _load_seo_thresholds(project_dir)
    categories: list[dict[str, Any]] = []
    indexed_counts: dict[str, int] = {ckey: 0 for ckey, _, _, _ in showcase_specs}
    total_pages = 0
    indexed_pages = 0
    for ckey, ctitle, curl, ctheme in showcase_specs:
        docs = _docs_for_group(ckey)
        if not docs:
            continue
        cat_clips = 0
        cat_segs = 0
        cat_indexed = 0
        topics: list[dict[str, Any]] = []
        for rec in docs:
            ent = ent_idx.get(rec.key, {})
            cc = ent.get("clip_count", 0)
            sc = ent.get("segment_count", 0)
            is_idx = is_entity_seo_indexable(rec, ent, thresholds)
            cat_clips += cc
            cat_segs += sc
            t_item: dict[str, Any] = {"title": rec.title, "url": rec.url}
            if cc > 0:
                t_item["clips"] = cc
            if sc > 0:
                t_item["segments"] = sc
            chc = ent.get("choreography_count", 0)
            if chc > 0:
                t_item["choreographies"] = chc
            if is_idx:
                t_item["indexed"] = True
                cat_indexed += 1
            topics.append(t_item)
        total_pages += len(topics)
        indexed_pages += cat_indexed
        indexed_counts[ckey] = cat_indexed
        categories.append(
            {
                "key": ckey,
                "title": ctitle,
                "url": curl,
                "theme": ctheme,
                "topic_count": len(topics),
                "indexed_topic_count": cat_indexed,
                "clip_count": cat_clips,
                "segment_count": cat_segs,
                "topics": topics,
            }
        )

    output = {
        "spotlight_specs": active_spotlight_specs,
        "spotlights": spotlights,
        "categories": categories,
        "total_categories": len(categories),
        "total_pages": total_pages,
        "indexed_pages": indexed_pages,
        "indexed_counts": indexed_counts,
        "has_non_hist_people": len(_docs_for_group("people")) > 0,
        "has_bands": len(_docs_for_group("bands")) > 0,
        "has_songs": len(_docs_for_group("songs")) > 0,
    }
    _write_data_json(data_dir, "homepage_showcase.json", output)
    return output


@dataclass(frozen=True)
class SwimlaneInput:
    sort_key: tuple[Any, ...]
    start_sec: int
    end_sec: Optional[int]
    payload: Any


@dataclass(frozen=True)
class PackedSwimlaneBar:
    payload: Any
    left_pct: float
    width_pct: float
    top_px: int
    range_fmt: str
    color: str
    end_attr: Any


def _pack_swimlanes(
    bars: list[SwimlaneInput],
    *,
    axis_start: int,
    axis_end: int,
) -> tuple[list[PackedSwimlaneBar], int]:
    axis_span = max(1, axis_end - axis_start)
    sorted_bars = sorted(bars, key=lambda b: b.sort_key)
    lane_ends: list[float] = []
    packed: list[PackedSwimlaneBar] = []

    for sidx, bar in enumerate(sorted_bars):
        st = max(axis_start, bar.start_sec)
        c_et: float = float(bar.end_sec) if bar.end_sec is not None else math.inf
        if c_et <= st:
            c_et = float(st + 1)

        assigned = -1
        for lidx, le in enumerate(lane_ends):
            if le <= st:
                assigned = lidx
                lane_ends[lidx] = c_et
                break
        if assigned == -1:
            assigned = len(lane_ends)
            lane_ends.append(c_et)

        et_bar = bar.end_sec if bar.end_sec is not None else axis_end
        left_pct = round(max(0, st - axis_start) * 100.0 / axis_span, 3)
        width_pct = round(max(0, et_bar - st) * 100.0 / axis_span, 3)
        range_fmt = f"{_format_seconds(st)} – {_format_seconds(bar.end_sec) if bar.end_sec is not None else 'End'}"
        packed.append(
            PackedSwimlaneBar(
                payload=bar.payload,
                left_pct=left_pct,
                width_pct=width_pct,
                top_px=assigned * LANE_STEP_PX + LANE_TOP_PX,
                range_fmt=range_fmt,
                color=TIMELINE_PALETTE[sidx % len(TIMELINE_PALETTE)],
                end_attr=bar.end_sec if bar.end_sec is not None else "",
            )
        )

    track_height = max(1, len(lane_ends)) * LANE_STEP_PX + TRACK_PAD_PX
    return packed, track_height


def generate_video_timelines(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    out_dir: Optional[Path] = None,
) -> dict[str, dict[str, Any]]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    by_yt: defaultdict[str, list[ClipRecord]] = defaultdict(list)
    for crec in arc.clips:
        yt = str(crec.fm.get("youtube_id") or "").strip()
        if yt:
            by_yt[yt].append(crec)

    output: dict[str, dict[str, Any]] = {}
    for yt, group in sorted(by_yt.items()):
        if len(group) < 2:
            continue
        max_sec = 0
        bars: list[SwimlaneInput] = []
        for idx, crec in enumerate(group):
            has_st = crec.fm.get("start_time") is not None and _parse_seconds(crec.fm.get("start_time")) is not None
            has_et = crec.clip_et is not None
            st_num = crec.clip_st if has_st else 0
            if has_st:
                max_sec = max(max_sec, st_num)
                if not has_et:
                    max_sec = max(max_sec, st_num + OPEN_SEGMENT_PAD_SEC)
            if has_et and crec.clip_et is not None:
                max_sec = max(max_sec, crec.clip_et)

            raw_title = str(crec.fm.get("title") or "").strip()
            title = _humanize_slug(crec.slug, split_hyphens=False) if raw_title in GENERIC_CLIP_TITLES else raw_title
            bars.append(
                SwimlaneInput(
                    sort_key=(1 if (has_st or has_et) else 0, st_num, title.lower(), crec.url, idx),
                    start_sec=st_num,
                    end_sec=crec.clip_et,
                    payload={"url": crec.url, "title": title, "has_st": has_st, "has_et": has_et, "st_num": st_num},
                )
            )

        init_dur = max_sec if max_sec > 0 else FALLBACK_SPAN_SEC
        packed, track_height = _pack_swimlanes(bars, axis_start=0, axis_end=init_dur)
        items = [
            {
                **p.payload,
                "et_num": p.end_attr,
                "left_pct": p.left_pct,
                "width_pct": p.width_pct,
                "top_px": p.top_px,
                "range_fmt": p.range_fmt,
                "color": p.color,
            }
            for p in packed
        ]
        output[yt] = {
            "other_count": len(items) - 1,
            "max_sec": max_sec,
            "track_height": track_height,
            "items": items,
        }

    _write_data_json(data_dir, "video_timelines.json", output)
    return output


def _collect_segment_chips(src_segs: tuple[ParsedSegment, ...], arc: Archive) -> list[dict[str, str]]:
    chips: list[dict[str, str]] = []
    seen_pids: set[str] = set()
    seen_urls: set[str] = set()
    for sseg in src_segs:
        for pref in sseg.direct_people:
            canon = arc.person_alias.get(pref.pid, pref.pid)
            if canon in seen_pids:
                continue
            seen_pids.add(canon)
            pdoc = arc.people_by_pid.get(canon)
            if pdoc:
                seen_urls.add(pdoc.url)
                chips.append(
                    {
                        "title": pdoc.title,
                        "url": pdoc.url,
                        "emoji": "👤" if pdoc.is_historical_figure else "🧑",
                    }
                )
            else:
                pname = pref.custom_name or _humanize_slug(pref.pid, split_hyphens=False)
                chips.append({"title": pname, "emoji": "🧑"})

    for col in TAG_COLLECTIONS:
        seen_rkeys: set[str] = set()
        for sseg in src_segs:
            for tid in sseg.direct_tags.get(col, ()):
                rdoc = arc.col_lookup[col].get(tid)
                if rdoc and rdoc.key not in seen_rkeys:
                    seen_rkeys.add(rdoc.key)
                    seen_urls.add(rdoc.url)
                    chips.append({"title": rdoc.title, "url": rdoc.url, "emoji": COL_CHIP_EMOJI[col]})

    seen_perf_ids: set[str] = set()
    for sseg in src_segs:
        for ptok in sseg.direct_performers:
            canon, pdoc = _resolve_performer_token(ptok, arc.performers_by_id, arc.performer_alias)
            if pdoc:
                if pdoc.url in seen_urls or pdoc.key in seen_perf_ids:
                    continue
                seen_urls.add(pdoc.url)
                seen_perf_ids.add(pdoc.key)
                emoji = "🎺" if pdoc.collection == "bands" else ("👤" if pdoc.is_historical_figure else "🎤")
                chips.append({"title": pdoc.title, "url": pdoc.url, "emoji": emoji})
            elif canon and canon not in seen_perf_ids:
                seen_perf_ids.add(canon)
                chips.append({"title": _humanize_slug(canon, split_hyphens=False), "emoji": "🎤"})
    return chips


def generate_clip_segments(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    out_dir: Optional[Path] = None,
) -> dict[str, dict[str, Any]]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    output: dict[str, dict[str, Any]] = {}

    for crec in arc.clips:
        if not crec.segments:
            continue
        axis_start = crec.clip_st
        clip_et = crec.clip_et
        clip_has_et = clip_et is not None
        max_sec = max(axis_start, clip_et) if (clip_has_et and clip_et is not None) else axis_start

        bars: list[SwimlaneInput] = []
        for pseg in crec.segments:
            max_sec = max(max_sec, pseg.vst)
            if pseg.has_et:
                max_sec = max(max_sec, pseg.vet)
            elif not clip_has_et:
                max_sec = max(max_sec, pseg.vst + OPEN_SEGMENT_PAD_SEC)

            end_sec: Optional[int] = pseg.vet if pseg.has_et else (clip_et if clip_has_et else None)
            bars.append(
                SwimlaneInput(
                    sort_key=(1 if pseg.is_bounded else 0, pseg.vst, pseg.title.lower(), pseg.idx),
                    start_sec=pseg.vst,
                    end_sec=end_sec,
                    payload=pseg,
                )
            )

        if clip_has_et and clip_et is not None and clip_et > axis_start:
            axis_end = clip_et
        elif max_sec > axis_start:
            axis_end = max_sec
        else:
            axis_end = axis_start + FALLBACK_SPAN_SEC

        packed, track_height = _pack_swimlanes(bars, axis_start=axis_start, axis_end=axis_end)
        items: list[dict[str, Any]] = []
        for pbar in packed:
            pseg = pbar.payload
            src_segs = (pseg, *(crec.segments[oi] for oi in pseg.outer_indices))
            chips = _collect_segment_chips(src_segs, arc)
            sitem: dict[str, Any] = {
                "id": pseg.sid,
                "title": pseg.title,
                "start": pseg.vst,
                "end_attr": pbar.end_attr,
                "has_known_et": pbar.end_attr != "",
                "range_fmt": pbar.range_fmt,
                "left_pct": pbar.left_pct,
                "width_pct": pbar.width_pct,
                "top_px": pbar.top_px,
                "color": pbar.color,
            }
            if chips:
                sitem["chips"] = chips
            if pseg.desc:
                sitem["desc"] = pseg.desc
            items.append(sitem)

        output[crec.stem] = {
            "count": len(items),
            "axis_start": axis_start,
            "fixed_end": clip_et if (clip_has_et and clip_et is not None) else "",
            "max_sec": max_sec,
            "track_height": track_height,
            "start_label": f"0% ({_format_seconds(axis_start)})",
            "end_label": f"100% ({_format_seconds(clip_et)})" if (clip_has_et and clip_et is not None) else "100%",
            "items": items,
        }

    _write_data_json(data_dir, "clip_segments.json", output)
    return output


def generate_clip_cards(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    out_dir: Optional[Path] = None,
) -> dict[str, dict[str, Any]]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    output: dict[str, dict[str, Any]] = {}

    for crec in arc.clips:
        cfm = crec.fm
        raw_title = str(cfm.get("title") or "").strip()
        title = _humanize_slug(crec.slug, split_hyphens=False) if raw_title in GENERIC_CLIP_TITLES else raw_title
        card: dict[str, Any] = {"slug": crec.slug, "url": crec.url, "title": title}

        fimg = str(cfm.get("featured-img") or "").strip()
        yt = str(cfm.get("youtube_id") or "").strip()
        ig = str(cfm.get("instagram_id") or "").strip()
        if fimg:
            card["featured_img"] = fimg
        elif yt:
            card["youtube_id"] = yt
        elif ig:
            card["instagram_type"] = str(cfm.get("instagram_type") or "p").strip() or "p"

        ctype = str(cfm.get("clip_type") or "").strip()
        if ctype:
            card["clip_type"] = ctype
        if crec.segments:
            card["total_segs"] = len(crec.segments)

        rsync = cfm.get("routine_sync")
        if yt and isinstance(rsync, dict) and str(rsync.get("routine") or "").strip() in arc.routine_data_keys:
            card["has_sync"] = True

        prose_words = _count_prose_words(crec.body)
        if prose_words > 0:
            card["prose_words"] = prose_words

        full_plain = _strip_markdown_excerpt(crec.body, "", max_words=9999)
        low_plain = full_plain.lower()
        if (
            full_plain
            and "direct link to youtube" not in low_plain
            and "direct link to instagram" not in low_plain
            and low_plain not in ("youtube", "instagram")
        ):
            words = full_plain.split()
            card["excerpt"] = (" ".join(words[:20]) + "...") if len(words) > 20 else full_plain

        output[crec.slug] = card
        if crec.stem not in output:
            output[crec.stem] = card

    _write_data_json(data_dir, "clip_cards.json", output)
    return output


SEARCH_COL_ORDER = {
    "routines": 0,
    "jazz": 1,
    "aerials": 2,
    "songs": 3,
    "bands": 4,
    "historical_figures": 5,
    "people": 6,
    "events": 7,
    "historical_clips": 8,
    "posts": 9,
}


def _thumb_token_from_card_or_ent(
    featured_img: str = "",
    youtube_id: str = "",
    has_ig: bool = False,
    *,
    bare_yt: bool = False,
) -> str:
    if featured_img:
        return f"f:{featured_img}"
    if youtube_id:
        return youtube_id if bare_yt else f"y:{youtube_id}"
    if has_ig:
        return "ig"
    return ""


def generate_search_catalog(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    entity_index: Optional[dict[str, Any]] = None,
    backlinks: Optional[dict[str, dict[str, Any]]] = None,
    person_partners: Optional[dict[str, list[dict[str, Any]]]] = None,
    clip_cards: Optional[dict[str, dict[str, Any]]] = None,
    out_dir: Optional[Path] = None,
    search_out_dir: Optional[Path] = None,
) -> dict[str, Any]:
    arc = archive or _load_archive(project_dir)
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    dest_dir = (
        search_out_dir
        if search_out_dir is not None
        else ((out_dir / "search") if out_dir is not None else (project_dir / "assets" / "search"))
    )

    ent_idx = entity_index if entity_index is not None else generate_entity_index(project_dir, archive=arc, out_dir=data_dir)
    bl_idx = backlinks if backlinks is not None else generate_backlinks(project_dir, archive=arc, out_dir=data_dir)
    pp_idx = (
        person_partners
        if person_partners is not None
        else generate_person_partners(project_dir, archive=arc, out_dir=data_dir)
    )
    cc_idx = clip_cards if clip_cards is not None else generate_clip_cards(project_dir, archive=arc, out_dir=data_dir)

    non_redirect_entities: list[tuple[str, EntityRecord]] = []
    for rec in arc.entities.values():
        if rec.fm.get("layout") == "redirect":
            continue
        cat_key = (
            "historical_figures"
            if (rec.collection == "people" and rec.is_historical_figure)
            else rec.collection
        )
        non_redirect_entities.append((cat_key, rec))

    non_redirect_entities.sort(
        key=lambda pair: (SEARCH_COL_ORDER.get(pair[0], 99), pair[1].title.lower(), pair[1].url)
    )

    entities_out: list[dict[str, Any]] = []
    eid_by_url: dict[str, int] = {}
    eid_by_key: dict[str, int] = {}

    for cat_key, rec in non_redirect_entities:
        eid = len(entities_out)
        eid_by_url[rec.url] = eid
        eid_by_key[rec.key] = eid
        ei = ent_idx.get(rec.key, {})

        title_folded = _fold_search_ascii(rec.title)
        alias_parts: list[str] = []
        seen_alias: set[str] = {title_folded}

        def add_alias(raw_val: str) -> None:
            folded = _fold_search_ascii(raw_val)
            if folded and folded not in seen_alias and folded not in title_folded:
                seen_alias.add(folded)
                alias_parts.append(raw_val.strip())

        for cand in (rec.stem, rec.slug, rec.target_id, str(rec.fm.get("crossref_id") or "")):
            if cand:
                add_alias(_humanize_slug(cand))

        for redir in _as_list(rec.fm.get("redirect_from")):
            r_tail = str(redir).strip().strip("/").split("/")[-1]
            if r_tail:
                add_alias(_humanize_slug(r_tail))

        if rec.collection == "routines" and rec.routine_data_key in arc.routine_leaf_strings:
            for leaf in sorted(arc.routine_leaf_strings[rec.routine_data_key]):
                if len(leaf) >= 3 and leaf not in ("free dance", "rlrr", "lrll"):
                    add_alias(leaf)

        flags = 0
        if ei.get("has_choreography"):
            flags |= 1
            add_alias("Choreography")
        if ei.get("has_sync"):
            flags |= 2
            add_alias("Synchronized Practice Karaoke")
        if int(ei.get("choreography_count") or 0) > 0:
            add_alias("Choreography")

        if rec.collection == "people":
            if rec.is_historical_figure:
                add_alias("Historical Figure")
            for clbl in rec.category_labels:
                add_alias(clbl)

        item: dict[str, Any] = {
            "k": cat_key,
            "t": rec.title,
            "u": rec.url,
        }
        if alias_parts:
            item["a"] = " ".join(alias_parts)

        if rec.collection == "people":
            partners = [p["title"] for p in pp_idx.get(rec.target_id, [])[:10] if p.get("title")]
            if partners:
                item["p"] = ", ".join(partners)
        elif rec.collection == "bands":
            members = [m["title"] for m in bl_idx.get(rec.key, {}).get("people", [])[:10] if m.get("title")]
            if members:
                item["p"] = ", ".join(members)

        b_refs = [r["title"] for r in bl_idx.get(rec.key, {}).get("refs", [])[:12] if r.get("title")]
        seen_g = {t.lower() for t in b_refs}
        if rec.collection == "songs":
            for px in ei.get("performers_xref", ()):
                pt = str(px.get("title") or "").strip()
                if pt and pt.lower() not in seen_g:
                    seen_g.add(pt.lower())
                    b_refs.append(pt)
        elif rec.collection == "bands":
            for sx in ei.get("songs_xref", ()):
                st = str(sx.get("title") or "").strip()
                if st and st.lower() not in seen_g:
                    seen_g.add(st.lower())
                    b_refs.append(st)
        elif rec.collection == "people":
            for pb in bl_idx.get(rec.key, {}).get("bands", ()):
                bt = str(pb.get("title") or "").strip()
                if bt and bt.lower() not in seen_g:
                    seen_g.add(bt.lower())
                    b_refs.append(bt)
            for sx in ei.get("songs_xref", ()):
                st = str(sx.get("title") or "").strip()
                if st and st.lower() not in seen_g:
                    seen_g.add(st.lower())
                    b_refs.append(st)
        if b_refs:
            item["g"] = ", ".join(b_refs)

        excerpt = str(ei.get("excerpt") or "").strip()
        if excerpt:
            item["x"] = excerpt

        cc = int(ei.get("clip_count") or 0)
        sc = int(ei.get("segment_count") or 0)
        chc = int(ei.get("choreography_count") or 0)
        if cc > 0:
            item["cc"] = cc
        if sc > 0:
            item["sc"] = sc
        if chc > 0:
            item["chc"] = chc
        if flags > 0:
            item["fl"] = flags
        if rec.collection == "people" and list(rec.categories) != ["dancer"]:
            item["cl"] = list(rec.category_labels)

        th = _thumb_token_from_card_or_ent(
            str(ei.get("thumb_featured_img") or ""),
            str(ei.get("thumb_youtube_id") or ""),
            bool(ei.get("thumb_ig_clip")),
            bare_yt=False,
        )
        if th:
            item["th"] = th

        entities_out.append(item)

    segments_out: list[dict[str, Any]] = []
    clip_types_vocab: list[str] = [""]
    clip_type_to_idx: dict[str, int] = {"": 0}
    clips_out: list[list[Any]] = []

    for crec in arc.clips:
        if crec.fm.get("layout") == "redirect":
            continue
        card = cc_idx.get(crec.slug, {})
        clip_title = str(card.get("title") or crec.slug)
        b_entry = bl_idx.get(f"clips/{crec.stem}", {})

        clip_people_eids: list[int] = []
        seen_cp_eids: set[int] = set()
        clip_extra_people: list[str] = []
        seen_extra_people: set[str] = set()
        clip_whole_people_titles: list[str] = []

        for p_obj in b_entry.get("people", ()):
            p_title = str(p_obj.get("title") or "").strip()
            if p_title:
                clip_whole_people_titles.append(p_title)
            p_url = str(p_obj.get("url") or "").strip()
            if p_url and p_url in eid_by_url:
                peid = eid_by_url[p_url]
                if peid not in seen_cp_eids:
                    seen_cp_eids.add(peid)
                    clip_people_eids.append(peid)
            elif p_title and p_title.lower() not in seen_extra_people:
                seen_extra_people.add(p_title.lower())
                clip_extra_people.append(p_title)

        clip_ref_eids: list[int] = []
        seen_cr_eids: set[int] = set()
        clip_whole_ref_titles: list[str] = []

        for r_obj in b_entry.get("refs", ()):
            r_title = str(r_obj.get("title") or "").strip()
            if r_title:
                clip_whole_ref_titles.append(r_title)
            r_url = str(r_obj.get("url") or "").strip()
            if r_url and r_url in eid_by_url:
                reid = eid_by_url[r_url]
                if reid not in seen_cr_eids:
                    seen_cr_eids.add(reid)
                    clip_ref_eids.append(reid)

        clip_th_tier1 = _thumb_token_from_card_or_ent(
            str(card.get("featured_img") or ""),
            str(card.get("youtube_id") or ""),
            bool(card.get("instagram_type")),
            bare_yt=False,
        )

        if crec.segments:
            ordered_segs = sorted(
                crec.segments,
                key=lambda ps: (1 if ps.is_bounded else 0, ps.vst, ps.idx),
            )
            for pseg in ordered_segs:
                src_segs = (pseg, *(crec.segments[oi] for oi in pseg.outer_indices))
                seg_pnames: list[str] = []
                seen_sp: set[str] = set()

                for sseg in src_segs:
                    for pref in sseg.direct_people:
                        canon = arc.person_alias.get(pref.pid, pref.pid)
                        pdoc = arc.people_by_pid.get(canon)
                        pname = pdoc.title if pdoc else (pref.custom_name or _humanize_slug(pref.pid, split_hyphens=False))
                        if pname and pname.lower() not in seen_sp:
                            seen_sp.add(pname.lower())
                            seg_pnames.append(pname)
                        if pdoc and pdoc.key in eid_by_key:
                            peid = eid_by_key[pdoc.key]
                            if peid not in seen_cp_eids:
                                seen_cp_eids.add(peid)
                                clip_people_eids.append(peid)
                        elif pname and pname.lower() not in seen_extra_people:
                            seen_extra_people.add(pname.lower())
                            clip_extra_people.append(pname)

                if not seg_pnames:
                    for wp in clip_whole_people_titles:
                        if wp.lower() not in seen_sp:
                            seen_sp.add(wp.lower())
                            seg_pnames.append(wp)

                seg_gnames: list[str] = []
                seen_sg: set[str] = set()
                for tc in TAG_COLLECTIONS:
                    for sseg in src_segs:
                        for tid in sseg.direct_tags.get(tc, ()):
                            tdoc = arc.col_lookup[tc].get(tid)
                            tname = tdoc.title if tdoc else _humanize_slug(tid)
                            if tname and tname.lower() not in seen_sg:
                                seen_sg.add(tname.lower())
                                seg_gnames.append(tname)
                            if tdoc and tdoc.key in eid_by_key:
                                reid = eid_by_key[tdoc.key]
                                if reid not in seen_cr_eids:
                                    seen_cr_eids.add(reid)
                                    clip_ref_eids.append(reid)

                for sseg in src_segs:
                    for ptok in sseg.direct_performers:
                        canon, pdoc = _resolve_performer_token(ptok, arc.performers_by_id, arc.performer_alias)
                        pname = pdoc.title if pdoc else _humanize_slug(canon or ptok, split_hyphens=False)
                        if pname and pname.lower() not in seen_sg:
                            seen_sg.add(pname.lower())
                            seg_gnames.append(pname)
                        if pdoc and pdoc.key in eid_by_key:
                            peid = eid_by_key[pdoc.key]
                            if pdoc.collection == "people":
                                if peid not in seen_cp_eids:
                                    seen_cp_eids.add(peid)
                                    clip_people_eids.append(peid)
                            else:
                                if peid not in seen_cr_eids:
                                    seen_cr_eids.add(peid)
                                    clip_ref_eids.append(peid)

                for wr in clip_whole_ref_titles:
                    if wr.lower() not in seen_sg:
                        seen_sg.add(wr.lower())
                        seg_gnames.append(wr)

                srec: dict[str, Any] = {
                    "t": pseg.title,
                    "u": f"{crec.url}#{pseg.sid}",
                    "ct": clip_title,
                }
                if pseg.time_str:
                    srec["tm"] = pseg.time_str
                if seg_pnames:
                    srec["p"] = ", ".join(seg_pnames)
                if seg_gnames:
                    srec["g"] = ", ".join(seg_gnames)
                if pseg.desc:
                    sdesc = _strip_markdown_excerpt(pseg.desc, "", max_words=24)
                    if sdesc:
                        srec["x"] = sdesc
                if clip_th_tier1:
                    srec["th"] = clip_th_tier1
                segments_out.append(srec)

        ctype = str(card.get("clip_type") or "").strip().lower()
        if ctype not in clip_type_to_idx:
            clip_type_to_idx[ctype] = len(clip_types_vocab)
            clip_types_vocab.append(ctype)
        ct_idx = clip_type_to_idx[ctype]

        raw_ud = str(crec.fm.get("upload_date") or "").strip()
        year = int(raw_ud[:4]) if len(raw_ud) >= 4 and raw_ud[:4].isdigit() else 0

        clip_flags = (len(crec.segments) << 1) | (1 if card.get("has_sync") else 0)
        clip_th_tier2 = _thumb_token_from_card_or_ent(
            str(card.get("featured_img") or ""),
            str(card.get("youtube_id") or ""),
            bool(card.get("instagram_type")),
            bare_yt=True,
        )

        clips_out.append(
            [
                crec.slug,
                clip_title,
                ct_idx,
                year,
                clip_people_eids,
                clip_ref_eids,
                clip_flags,
                clip_th_tier2,
                ", ".join(clip_extra_people),
                str(card.get("excerpt") or ""),
            ]
        )

    tier1_payload = {
        "entities": entities_out,
        "segments": segments_out,
    }
    tier2_payload = {
        "clipTypes": clip_types_vocab,
        "clips": clips_out,
    }
    _write_data_json(dest_dir, "tier1.json", tier1_payload)
    _write_data_json(dest_dir, "tier2.json", tier2_payload)
    return {"tier1": tier1_payload, "tier2": tier2_payload}


def _validate_explore_coords(raw_lat: Any, raw_lng: Any) -> tuple[Optional[float], Optional[float]]:
    if (
        raw_lat is not None
        and raw_lng is not None
        and not isinstance(raw_lat, bool)
        and not isinstance(raw_lng, bool)
        and isinstance(raw_lat, (int, float))
        and isinstance(raw_lng, (int, float))
        and math.isfinite(raw_lat)
        and math.isfinite(raw_lng)
        and -90 <= raw_lat <= 90
        and -180 <= raw_lng <= 180
    ):
        return float(raw_lat), float(raw_lng)
    return None, None


def _classify_explore_era(dated_years: list[int]) -> str:
    if not dated_years:
        return "undated"
    ordered = sorted(dated_years)
    n = len(ordered)
    median_year = float(ordered[n // 2]) if n % 2 == 1 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2.0
    if median_year <= EXPLORE_ERA_BOUNDS["vintage_max"]:
        return "vintage"
    if median_year <= EXPLORE_ERA_BOUNDS["revival_max"]:
        return "revival"
    return "modern"


def generate_explore_graph(
    project_dir: Path = PROJECT_DIR,
    *,
    archive: Optional[Archive] = None,
    entity_index: Optional[dict[str, Any]] = None,
    person_partners: Optional[dict[str, list[dict[str, Any]]]] = None,
    backlinks: Optional[dict[str, dict[str, Any]]] = None,
    out_dir: Optional[Path] = None,
) -> dict[str, Any]:
    arc = archive or _load_archive(project_dir)
    dest_dir = out_dir if out_dir is not None else (project_dir / "assets" / "explore")
    ent_idx = (
        entity_index
        if entity_index is not None
        else generate_entity_index(project_dir, archive=arc, out_dir=out_dir)
    )
    pp_idx = (
        person_partners
        if person_partners is not None
        else generate_person_partners(project_dir, archive=arc, out_dir=out_dir)
    )
    bl_idx = (
        backlinks
        if backlinks is not None
        else generate_backlinks(project_dir, archive=arc, out_dir=out_dir)
    )

    non_redir_people: dict[str, EntityRecord] = {
        rec.target_id: rec
        for rec in arc.by_col["people"]
        if rec.fm.get("layout") != "redirect"
    }
    non_redir_events: dict[str, EntityRecord] = {}
    for erec in arc.by_col["events"]:
        if erec.fm.get("layout") == "redirect":
            continue
        ev_id = erec.target_id or erec.stem
        non_redir_events[ev_id] = erec

    non_redir_sparse: dict[str, dict[str, EntityRecord]] = {
        col: {
            rec.stem: rec
            for rec in arc.by_col[col]
            if rec.fm.get("layout") != "redirect"
        }
        for col in SPARSE_COL_TO_NODE_TYPE
    }

    event_locations: dict[str, dict[str, Any]] = {}
    ev_loc_path = project_dir / "_data" / "event_locations.yml"
    if ev_loc_path.is_file():
        loaded_locs = yaml.load(ev_loc_path.read_text(encoding="utf-8", errors="replace"), Loader=_YAML_LOADER)
        if isinstance(loaded_locs, dict):
            for k, v in loaded_locs.items():
                if isinstance(v, dict):
                    event_locations[str(k).strip()] = v

    clip_events_map = _collect_clip_events(arc)

    # Collect canonical people per clip across all 4 archive sources, tracking whole-clip memberships
    clip_people: defaultdict[str, set[str]] = defaultdict(set)
    clip_wide_people: defaultdict[str, set[str]] = defaultdict(set)

    for pid, prec in non_redir_people.items():
        for raw_c in _as_list(prec.fm.get("clips")):
            cs = str(raw_c).strip()
            if not cs:
                continue
            if "#" in cs:
                base, sid = cs.split("#", 1)
                if base in arc.clips_by_slug and sid:
                    clip_people[arc.clips_by_slug[base].slug].add(pid)
            elif cs in arc.clips_by_slug:
                cslug = arc.clips_by_slug[cs].slug
                clip_people[cslug].add(pid)
                clip_wide_people[cslug].add(pid)

    for crec in arc.clips:
        if crec.fm.get("layout") == "redirect":
            continue
        cslug = crec.slug
        for entry in _as_list(crec.fm.get("people")):
            pref = _parse_person_ref(entry)
            if pref:
                canon = arc.person_alias.get(pref.pid, pref.pid)
                if canon in non_redir_people:
                    clip_people[cslug].add(canon)
                    clip_wide_people[cslug].add(canon)
        for raw_perf in _as_list(crec.fm.get("performers")):
            _, pdoc = _resolve_performer_token(str(raw_perf), arc.performers_by_id, arc.performer_alias)
            if pdoc is not None and pdoc.collection == "people" and pdoc.target_id in non_redir_people:
                clip_people[cslug].add(pdoc.target_id)
                clip_wide_people[cslug].add(pdoc.target_id)
        for pseg in crec.segments:
            for pref in pseg.direct_people:
                canon = arc.person_alias.get(pref.pid, pref.pid)
                if canon in non_redir_people:
                    clip_people[cslug].add(canon)
            for ptok in pseg.direct_performers:
                _, pdoc = _resolve_performer_token(ptok, arc.performers_by_id, arc.performer_alias)
                if pdoc is not None and pdoc.collection == "people" and pdoc.target_id in non_redir_people:
                    clip_people[cslug].add(pdoc.target_id)

    clips_out: dict[str, dict[str, Any]] = {}
    all_clip_years: list[int] = []
    person_clips: defaultdict[str, set[str]] = defaultdict(set)
    person_dated_years: defaultdict[str, list[int]] = defaultdict(list)

    for crec in sorted(arc.clips, key=lambda c: c.slug):
        if crec.fm.get("layout") == "redirect":
            continue
        cslug = crec.slug
        cevs = [erec for erec in clip_events_map.get(cslug, ()) if (erec.target_id or erec.stem) in non_redir_events]
        yr = _resolve_clip_dance_year(crec, cevs)
        if yr is not None:
            all_clip_years.append(yr)

        raw_title = str(crec.fm.get("title") or "").strip()
        ctitle = _humanize_slug(cslug, split_hyphens=False) if raw_title in GENERIC_CLIP_TITLES else raw_title
        raw_ct = str(crec.fm.get("clip_type") or "").strip().lower()
        ctype = raw_ct if raw_ct else "other"

        ev_ids = sorted({erec.target_id or erec.stem for erec in cevs})
        es_ids = sorted({_resolve_event_series_and_year(erec)[0] for erec in cevs})
        c_people = sorted(clip_people.get(cslug, ()))

        for pid in c_people:
            person_clips[pid].add(cslug)
            if yr is not None:
                person_dated_years[pid].append(yr)

        clips_out[cslug] = {
            "id": cslug,
            "title": ctitle,
            "url": crec.url,
            "year": yr,
            "clip_type": ctype,
            "event_series": es_ids,
            "event_edition": ev_ids,
            "people": c_people,
        }

    # Event series & edition metadata
    series_title_map: dict[str, str] = {}
    series_editions: defaultdict[str, set[str]] = defaultdict(set)
    edition_meta: dict[str, tuple[str, str, Optional[int]]] = {}

    for ev_id, erec in non_redir_events.items():
        sid, stitle, eyr = _resolve_event_series_and_year(erec)
        series_title_map.setdefault(sid, stitle)
        series_editions[sid].add(ev_id)
        edition_meta[ev_id] = (sid, stitle, eyr)

    edition_clips: defaultdict[str, set[str]] = defaultdict(set)
    edition_people: defaultdict[str, set[str]] = defaultdict(set)
    series_clips: defaultdict[str, set[str]] = defaultdict(set)
    person_ev_clips: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    person_series_clips: defaultdict[tuple[str, str], set[str]] = defaultdict(set)

    for cslug, c_obj in clips_out.items():
        for ev_id in c_obj["event_edition"]:
            edition_clips[ev_id].add(cslug)
            for pid in c_obj["people"]:
                person_ev_clips[(pid, ev_id)].add(cslug)
                edition_people[ev_id].add(pid)
        for sid in c_obj["event_series"]:
            series_clips[sid].add(cslug)
            for pid in c_obj["people"]:
                person_series_clips[(pid, sid)].add(cslug)

    # Partner edges & connected components (canonical people only)
    partner_edge_clips: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    for pid, plist in pp_idx.items():
        if pid not in non_redir_people:
            continue
        for pitem in plist:
            qid = str(pitem.get("id") or "")
            if qid not in non_redir_people or qid == pid:
                continue
            a, b = (pid, qid) if pid < qid else (qid, pid)
            for cslug in pitem.get("clips", ()):
                if cslug in clips_out:
                    partner_edge_clips[(a, b)].add(cslug)

    partner_adj: defaultdict[str, set[str]] = defaultdict(set)
    for (a, b), cset in partner_edge_clips.items():
        if cset:
            partner_adj[a].add(b)
            partner_adj[b].add(a)

    visited_p: set[str] = set()
    partner_components: list[list[str]] = []
    for pid in sorted(partner_adj):
        if pid in visited_p:
            continue
        q = deque([pid])
        visited_p.add(pid)
        comp: list[str] = []
        while q:
            u = q.popleft()
            comp.append(u)
            for v in partner_adj[u]:
                if v not in visited_p:
                    visited_p.add(v)
                    q.append(v)
        partner_components.append(sorted(comp))

    partner_components.sort(key=lambda comp: (-len(comp), comp[0]))
    lcc_size = len(partner_components[0]) if partner_components else 0
    person_comp_id: dict[str, int] = {}
    for cidx, comp in enumerate(partner_components):
        for pid in comp:
            person_comp_id[pid] = cidx

    # Nodes
    nodes_out: list[dict[str, Any]] = []

    person_event_counts: defaultdict[str, int] = defaultdict(int)
    for pid, _ev_id in person_ev_clips:
        person_event_counts[pid] += 1

    person_series_map: defaultdict[str, set[str]] = defaultdict(set)
    for pid, sid in person_series_clips:
        person_series_map[pid].add(sid)

    for pid, prec in non_redir_people.items():
        p_cset = person_clips.get(pid, set())
        d_years = person_dated_years.get(pid, [])
        distinct_years = sorted(set(d_years))
        p_series = sorted(person_series_map.get(pid, ()))
        p_ctypes = sorted({clips_out[c]["clip_type"] for c in p_cset})
        p_count = len(partner_adj.get(pid, ()))
        comp_id = person_comp_id.get(pid, -1)
        nodes_out.append(
            {
                "id": f"person:{pid}",
                "slug": pid,
                "type": "person",
                "label": prec.title,
                "url": prec.url,
                "clip_count": len(p_cset),
                "historical_figure": bool(prec.is_historical_figure),
                "categories": list(prec.categories),
                "era": _classify_explore_era(d_years),
                "years": distinct_years,
                "min_year": distinct_years[0] if distinct_years else None,
                "max_year": distinct_years[-1] if distinct_years else None,
                "partner_count": p_count,
                "event_count": person_event_counts.get(pid, 0),
                "event_series_count": len(p_series),
                "event_series": p_series,
                "clip_types": p_ctypes,
                "lcc": comp_id == 0,
                "comp_id": comp_id,
                "has_timeline": len(p_cset) >= 2 and len(d_years) >= 2,
            }
        )

    series_loc_cache: dict[str, tuple[Optional[str], Optional[float], Optional[float]]] = {}
    for sid in sorted(series_editions):
        s_loc_entry = event_locations.get(sid) or {}
        s_loc = str(s_loc_entry.get("location") or "").strip() or None
        s_lat, s_lng = _validate_explore_coords(s_loc_entry.get("lat"), s_loc_entry.get("lng"))
        series_loc_cache[sid] = (s_loc, s_lat, s_lng)

        ed_ids = sorted(series_editions[sid])
        ded_rec = arc.entities.get(f"events/{sid}")
        if ded_rec is not None and ded_rec.fm.get("layout") != "redirect":
            s_url = ded_rec.url
        elif len(ed_ids) == 1:
            s_url = non_redir_events[ed_ids[0]].url
        else:
            s_url = ""

        s_cset = series_clips.get(sid, set())
        s_years: set[int] = set()
        for ev_id in ed_ids:
            eyr = edition_meta[ev_id][2]
            if eyr is not None:
                s_years.add(eyr)
        for cslug in s_cset:
            cyr = clips_out[cslug]["year"]
            if cyr is not None:
                s_years.add(cyr)

        nodes_out.append(
            {
                "id": f"event_series:{sid}",
                "slug": sid,
                "type": "event_series",
                "label": series_title_map[sid],
                "url": s_url,
                "clip_count": len(s_cset),
                "series": sid,
                "years": sorted(s_years),
                "edition_ids": ed_ids,
                "edition_count": len(ed_ids),
                "location": s_loc,
                "lat": s_lat,
                "lng": s_lng,
            }
        )

    for ev_id, erec in non_redir_events.items():
        sid, stitle, eyr = edition_meta[ev_id]
        s_loc, s_lat, s_lng = series_loc_cache[sid]
        fm = erec.fm
        fm_loc = str(fm.get("location") or "").strip() or None
        ev_loc = fm_loc if fm_loc is not None else s_loc
        has_fm_coords = ("lat" in fm and fm.get("lat") is not None) or ("lng" in fm and fm.get("lng") is not None)
        if has_fm_coords:
            ev_lat, ev_lng = _validate_explore_coords(fm.get("lat"), fm.get("lng"))
        else:
            ev_lat, ev_lng = s_lat, s_lng

        nodes_out.append(
            {
                "id": f"event_edition:{ev_id}",
                "slug": ev_id,
                "type": "event_edition",
                "label": erec.title,
                "url": erec.url,
                "clip_count": len(edition_clips.get(ev_id, ())),
                "series": sid,
                "series_title": stitle,
                "year": eyr,
                "people_count": len(edition_people.get(ev_id, ())),
                "location": ev_loc,
                "lat": ev_lat,
                "lng": ev_lng,
            }
        )

    for col, ntype in SPARSE_COL_TO_NODE_TYPE.items():
        for stem, rec in non_redir_sparse[col].items():
            nodes_out.append(
                {
                    "id": f"{ntype}:{stem}",
                    "slug": stem,
                    "type": ntype,
                    "label": rec.title,
                    "url": rec.url,
                    "clip_count": int(ent_idx.get(rec.key, {}).get("clip_count") or 0),
                    "sparse": True,
                }
            )

    nodes_out.sort(key=lambda n: (n["type"], n["id"]))

    # Edges (deduplicated by (type, source, target))
    edges_map: dict[tuple[str, str, str], dict[str, Any]] = {}

    def _add_edge(
        etype: str,
        src: str,
        tgt: str,
        cset: set[str],
        *,
        override_weight: Optional[int] = None,
        override_years: Optional[list[int]] = None,
        override_series: Optional[list[str]] = None,
    ) -> None:
        sorted_c = sorted(c for c in cset if c in clips_out)
        yrs = (
            override_years
            if override_years is not None
            else sorted({clips_out[c]["year"] for c in sorted_c if clips_out[c]["year"] is not None})
        )
        es = (
            override_series
            if override_series is not None
            else sorted({s for c in sorted_c for s in clips_out[c]["event_series"]})
        )
        ctypes = sorted({clips_out[c]["clip_type"] for c in sorted_c})
        weight = override_weight if override_weight is not None else len(sorted_c)
        edges_map[(etype, src, tgt)] = {
            "source": src,
            "target": tgt,
            "type": etype,
            "weight": weight,
            "clips": sorted_c,
            "years": yrs,
            "event_series": es,
            "clip_types": ctypes,
        }

    for (a, b), cset in partner_edge_clips.items():
        if cset:
            _add_edge("partner", f"person:{a}", f"person:{b}", cset)

    for (pid, ev_id), cset in person_ev_clips.items():
        if cset:
            sid = edition_meta[ev_id][0]
            _add_edge("event_attendance", f"person:{pid}", f"event_edition:{ev_id}", cset, override_series=[sid])

    for (pid, sid), cset in person_series_clips.items():
        if cset:
            _add_edge("event_series_attendance", f"person:{pid}", f"event_series:{sid}", cset, override_series=[sid])

    for ev_id in non_redir_events:
        sid, _, eyr = edition_meta[ev_id]
        _add_edge(
            "edition_of",
            f"event_edition:{ev_id}",
            f"event_series:{sid}",
            set(),
            override_weight=1,
            override_years=[eyr] if eyr is not None else [],
            override_series=[sid],
        )

    # Sparse edges: band_member
    non_redir_bands = non_redir_sparse["bands"]
    non_redir_songs = non_redir_sparse["songs"]
    band_member_clips: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    backlink_band_pairs: set[tuple[str, str]] = set()

    for pid, prec in non_redir_people.items():
        for b_item in bl_idx.get(prec.key, {}).get("bands", ()):
            bid = str(b_item.get("id") or "").strip()
            if bid in non_redir_bands:
                backlink_band_pairs.add((pid, bid))

    explicit_band_wide: defaultdict[str, set[str]] = defaultdict(set)
    explicit_band_seg: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for bid, brec in non_redir_bands.items():
        for raw_c in _as_list(brec.fm.get("clips")):
            cs = str(raw_c).strip()
            if "#" in cs:
                base, sid = cs.split("#", 1)
                if base in arc.clips_by_slug and sid:
                    explicit_band_seg[arc.clips_by_slug[base].slug][sid].add(bid)
            elif cs in arc.clips_by_slug:
                explicit_band_wide[arc.clips_by_slug[cs].slug].add(bid)

    for crec in arc.clips:
        cslug = crec.slug
        if cslug not in clips_out:
            continue
        whole_bands = set(explicit_band_wide.get(cslug, ()))
        whole_perf_people: set[str] = set()
        for raw_perf in _as_list(crec.fm.get("performers")):
            _, pdoc = _resolve_performer_token(str(raw_perf), arc.performers_by_id, arc.performer_alias)
            if pdoc is not None:
                if pdoc.collection == "bands" and pdoc.stem in non_redir_bands:
                    whole_bands.add(pdoc.stem)
                elif pdoc.collection == "people" and pdoc.target_id in non_redir_people:
                    whole_perf_people.add(pdoc.target_id)
        for pid in whole_perf_people:
            for bid in whole_bands:
                band_member_clips[(pid, bid)].add(cslug)

        if crec.segments:
            seg_bands_direct: list[set[str]] = []
            seg_ppeople_direct: list[set[str]] = []
            for pseg in crec.segments:
                sb = set(explicit_band_seg[cslug].get(pseg.sid, ()))
                sp: set[str] = set()
                for ptok in pseg.direct_performers:
                    _, pdoc = _resolve_performer_token(ptok, arc.performers_by_id, arc.performer_alias)
                    if pdoc is not None:
                        if pdoc.collection == "bands" and pdoc.stem in non_redir_bands:
                            sb.add(pdoc.stem)
                        elif pdoc.collection == "people" and pdoc.target_id in non_redir_people:
                            sp.add(pdoc.target_id)
                seg_bands_direct.append(sb)
                seg_ppeople_direct.append(sp)
            for pseg in crec.segments:
                eb = set(seg_bands_direct[pseg.idx])
                ep = set(seg_ppeople_direct[pseg.idx])
                for oidx in pseg.outer_indices:
                    eb |= seg_bands_direct[oidx]
                    ep |= seg_ppeople_direct[oidx]
                if not eb:
                    eb = whole_bands
                if not ep:
                    ep = whole_perf_people
                for pid in ep:
                    for bid in eb:
                        band_member_clips[(pid, bid)].add(cslug)

    band_all_clips = {
        bid: set(ent_idx.get(brec.key, {}).get("clips", ()))
        for bid, brec in non_redir_bands.items()
    }
    for pid, bid in backlink_band_pairs:
        shared = (person_clips.get(pid, set()) & band_all_clips.get(bid, set())) & set(clips_out)
        band_member_clips[(pid, bid)].update(shared)

    for (pid, bid), cset in band_member_clips.items():
        _add_edge(
            "band_member",
            f"person:{pid}",
            f"band:{bid}",
            cset,
            override_weight=len(cset) if cset else 1,
        )

    # Sparse edges: performed_song (person -> song and band -> song)
    performed_song_clips: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    for song_id, srec in non_redir_songs.items():
        for px in ent_idx.get(srec.key, {}).get("performers_xref", ()):
            pcol = px.get("collection")
            perf_id = str(px.get("id") or "")
            c_list = [c for c in px.get("clips", ()) if c in clips_out]
            if not c_list:
                continue
            if pcol == "people" and perf_id in non_redir_people:
                performed_song_clips[(f"person:{perf_id}", f"song:{song_id}")].update(c_list)
            elif pcol == "bands" and perf_id in non_redir_bands:
                performed_song_clips[(f"band:{perf_id}", f"song:{song_id}")].update(c_list)

    for pid, prec in non_redir_people.items():
        for sx in ent_idx.get(prec.key, {}).get("songs_xref", ()):
            song_id = str(sx.get("id") or "")
            if song_id in non_redir_songs:
                c_list = [c for c in sx.get("clips", ()) if c in clips_out]
                if c_list:
                    performed_song_clips[(f"person:{pid}", f"song:{song_id}")].update(c_list)

    for bid, brec in non_redir_bands.items():
        for sx in ent_idx.get(brec.key, {}).get("songs_xref", ()):
            song_id = str(sx.get("id") or "")
            if song_id in non_redir_songs:
                c_list = [c for c in sx.get("clips", ()) if c in clips_out]
                if c_list:
                    performed_song_clips[(f"band:{bid}", f"song:{song_id}")].update(c_list)

    for (src, tgt), cset in performed_song_clips.items():
        if cset:
            _add_edge("performed_song", src, tgt, cset)

    # Sparse edges: jazz_clip, routine_clip, aerial_clip
    for col, etype, ntype in (
        ("jazz", "jazz_clip", "jazz"),
        ("routines", "routine_clip", "routine"),
        ("aerials", "aerial_clip", "aerial"),
    ):
        cooccur_clips: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
        for item_id, irec in non_redir_sparse[col].items():
            i_ent = ent_idx.get(irec.key, {})
            i_segs_by_clip = i_ent.get("segments_by_clip", {})
            for cslug in i_ent.get("clips", ()):
                if cslug not in clips_out:
                    continue
                crec = arc.clips_by_slug[cslug]
                i_sids = {s["id"] for s in i_segs_by_clip.get(cslug, ())}
                sid_to_idx = {ps.sid: ps.idx for ps in crec.segments} if crec.segments else {}
                for pid in clips_out[cslug]["people"]:
                    prec = non_redir_people[pid]
                    p_sids = {s["id"] for s in ent_idx.get(prec.key, {}).get("segments_by_clip", {}).get(cslug, ())}
                    if p_sids and crec.segments:
                        p_idxs = {sid_to_idx[s] for s in p_sids if s in sid_to_idx}
                        if p_idxs:
                            for ps in crec.segments:
                                if any(oi in p_idxs for oi in ps.outer_indices):
                                    p_sids.add(ps.sid)
                    if (
                        not crec.segments
                        or pid in clip_wide_people[cslug]
                        or not i_sids
                        or bool(p_sids & i_sids)
                    ):
                        cooccur_clips[(f"person:{pid}", f"{ntype}:{item_id}")].add(cslug)
        for (src, tgt), cset in cooccur_clips.items():
            if cset:
                _add_edge(etype, src, tgt, cset)

    edges_out = [edges_map[k] for k in sorted(edges_map)]
    partner_edge_count = sum(1 for e in edges_out if e["type"] == "partner")

    payload: dict[str, Any] = {
        "meta": {
            "version": 1,
            "counts": {
                "nodes": len(nodes_out),
                "edges": len(edges_out),
                "clips": len(clips_out),
                "people": len(non_redir_people),
                "partner_edges": partner_edge_count,
                "lcc_size": lcc_size,
                "components": len(partner_components),
                "event_series": len(series_editions),
                "event_editions": len(non_redir_events),
            },
            "year_range": {
                "min": min(all_clip_years) if all_clip_years else None,
                "max": max(all_clip_years) if all_clip_years else None,
            },
            "era_bounds": dict(EXPLORE_ERA_BOUNDS),
        },
        "nodes": nodes_out,
        "edges": edges_out,
        "clips": clips_out,
    }
    _write_data_json(dest_dir, "graph.json", payload)
    return payload


def compile_css(project_dir: Path = PROJECT_DIR, *, dest_css: Optional[Path] = None) -> None:
    src_scss = project_dir / "_sass" / "main.scss"
    if not src_scss.exists():
        return
    try:
        import sass
    except ImportError:
        print("Error: 'libsass' is not installed. Run 'pip install pyyaml libsass'.", file=sys.stderr)
        sys.exit(1)

    start = time.time()
    compiled_css = sass.compile(
        filename=str(src_scss),
        output_style="compressed",
        include_paths=[str(project_dir / "_sass")],
    )
    out_css = dest_css if dest_css is not None else (project_dir / "assets" / "css" / "main.css")
    out_css.parent.mkdir(parents=True, exist_ok=True)
    out_css.write_text(compiled_css, encoding="utf-8")
    rel = out_css.relative_to(project_dir) if out_css.is_relative_to(project_dir) else out_css
    print(f"[CSS] Compiled {src_scss.name} -> {rel} in {time.time() - start:.3f}s")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-css", action="store_true", help="Skip compiling _sass/main.scss -> assets/css/main.css")
    parser.add_argument("--project-dir", type=Path, default=PROJECT_DIR, help="Repository root directory")
    parser.add_argument("--out-dir", type=Path, default=None, help="Override _data output directory")
    parser.add_argument("--search-out-dir", type=Path, default=None, help="Override assets/search output directory")
    parser.add_argument("--explore-out-dir", type=Path, default=None, help="Override assets/explore output directory")
    return parser


def main(argv: Optional[list[str]] = None) -> None:
    opts = _build_arg_parser().parse_args(argv)
    project_dir = opts.project_dir.resolve()
    start = time.time()
    archive = _load_archive(project_dir)
    partners = generate_person_partners(project_dir, archive=archive, out_dir=opts.out_dir)
    entities = generate_entity_index(project_dir, archive=archive, out_dir=opts.out_dir)
    ptimelines = generate_person_timelines(
        project_dir,
        archive=archive,
        entity_index=entities,
        person_partners=partners,
        out_dir=opts.out_dir,
    )
    backlinks = generate_backlinks(project_dir, archive=archive, out_dir=opts.out_dir)
    showcase = generate_homepage_showcase(project_dir, archive=archive, entity_index=entities, out_dir=opts.out_dir)
    vtimelines = generate_video_timelines(project_dir, archive=archive, out_dir=opts.out_dir)
    csegments = generate_clip_segments(project_dir, archive=archive, out_dir=opts.out_dir)
    ccards = generate_clip_cards(project_dir, archive=archive, out_dir=opts.out_dir)
    scatalog = generate_search_catalog(
        project_dir,
        archive=archive,
        entity_index=entities,
        backlinks=backlinks,
        person_partners=partners,
        clip_cards=ccards,
        out_dir=opts.out_dir,
        search_out_dir=opts.search_out_dir,
    )
    explore_dir = (
        opts.explore_out_dir
        if opts.explore_out_dir is not None
        else ((opts.out_dir / "explore") if opts.out_dir is not None else None)
    )
    egraph = generate_explore_graph(
        project_dir,
        archive=archive,
        entity_index=entities,
        person_partners=partners,
        backlinks=backlinks,
        out_dir=explore_dir,
    )
    print(
        f"[DATA] Precomputed person_partners ({len(partners)}), person_timelines ({len(ptimelines)}), "
        f"entity_index ({len(entities) - 1}), "
        f"backlinks ({len(backlinks)}), homepage_showcase ({showcase['total_pages']} pages, {showcase['indexed_pages']} indexed), "
        f"video_timelines ({len(vtimelines)}), clip_segments ({len(csegments)}), "
        f"clip_cards ({len(ccards)}), search_catalog "
        f"({len(scatalog['tier1']['entities'])} entities, {len(scatalog['tier1']['segments'])} segments, "
        f"{len(scatalog['tier2']['clips'])} clips), and explore_graph "
        f"({egraph['meta']['counts']['nodes']} nodes, {egraph['meta']['counts']['edges']} edges, "
        f"{egraph['meta']['counts']['clips']} clips) in {time.time() - start:.3f}s."
    )
    if not opts.skip_css:
        compile_css(project_dir)


if __name__ == "__main__":
    main()
