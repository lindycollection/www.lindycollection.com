#!/usr/bin/env python3
"""Repository collection catalog and Git-tracked YAML knowledge store."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any
import unicodedata

import yaml

from scripts.tagging import CATALOG_COLLECTIONS, REPO_ROOT, SCHEMA_VERSION, TOPIC_META, TOPICS, TRACKED_DATA_DIR


def normalize_ascii(text: str) -> str:
    """Fold diacritics to lowercase ASCII words for deterministic matching."""
    folded = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    folded = folded.lower().replace("'", "").replace("\u2019", "").replace(".", " ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", folded)).strip()


def slugify_id(raw: str, sep: str = "_") -> str:
    """Match .github/scripts/parse_submission.py slugify_collection_id exactly."""
    norm = unicodedata.normalize("NFKD", str(raw or "")).encode("ascii", "ignore").decode("ascii")
    norm = norm.lower().replace("'", "").replace("\u2019", "").replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9]+", sep, norm).strip(sep)
    return re.sub(rf"{re.escape(sep)}+", sep, cleaned)


def extract_event_series(event_id: str | None) -> str:
    """Extract normalized event series prefix (e.g. 'ilhc_2022' -> 'ilhc', 'camp_hollywood_2018' -> 'camp_hollywood')."""
    if not event_id:
        return ""
    s = str(event_id).strip().lower()
    s = re.sub(r"_(?:19|20)\d{2}[a-z]*$", "", s)
    s = re.sub(r"_(?:xxv|xxvi|xxiv|\d+)$", "", s)
    return s


_NICKNAME_CLUSTERS: tuple[tuple[str, ...], ...] = (
    ("alex", "alexander", "alexandra", "alexis", "alejandro", "alejandra"),
    ("andy", "andrew"),
    ("ben", "benny", "benjamin"),
    ("chris", "christopher", "christian", "christina", "christine"),
    ("dan", "danny", "daniel", "dani", "daniella", "danielle"),
    ("dave", "david"),
    ("dom", "dominik", "dominic", "dominique"),
    ("gabby", "gabi", "gabrielle", "gabriela", "gabriel"),
    ("jen", "jenny", "jennifer"),
    ("jj", "james"),
    ("joe", "joey", "joseph"),
    ("jon", "jonny", "jonathan", "jonatan", "john"),
    ("josh", "joshua"),
    ("jp", "jean"),
    ("kate", "katie", "katherine", "catherine", "kat"),
    ("liz", "lizzy", "elizabeth"),
    ("matt", "matthew"),
    ("mike", "mikey", "michael"),
    ("nick", "nico", "nicholas", "nicolas"),
    ("rob", "robbie", "robert"),
    ("sam", "sammy", "samuel", "samantha"),
    ("sara", "sarah"),
    ("steve", "steven", "stephen"),
    ("suzie", "suzy", "susan", "suzanne"),
    ("tom", "tommy", "thomas"),
    ("tony", "anthony"),
    ("vik", "vic", "viktor", "victor"),
    ("will", "willie", "william"),
)

NICKNAME_EQUIV: dict[str, set[str]] = defaultdict(set)
for _cluster in _NICKNAME_CLUSTERS:
    for _n in _cluster:
        NICKNAME_EQUIV[_n].update(x for x in _cluster if x != _n)


_BAND_KEYWORD_RE = re.compile(
    r"\b(?:orchestra|band|combo|choir|chorus|quartet|quintet|sextet|septet|octet|trio|duo|ensemble|syndicate|"
    r"big\s+band|jazz\s+band|swing\s+band|rhythm\s+boys|campus\s+five|kiddies|all[- ]?stars|syncopators|"
    r"stompers|rhythmakers|savoy\s+sultans|messengers|collective|society|ramblers|serenaders|playboys|"
    r"brotherhood|brothers|sisters|gang|crew|company|corp|records|sound)\b",
    re.IGNORECASE,
)


def infer_performer_collection(raw_name: str, explicit_kind: str = "") -> str:
    """Classify an uncataloged performer as `'bands'` (ensembles) or `'people'` (individual musicians)."""
    ek = str(explicit_kind or "").strip().lower()
    if ek in ("band", "bands", "ensemble", "group"):
        return "bands"
    if ek in ("person", "people", "soloist", "musician", "vocalist"):
        return "people"
    txt = str(raw_name or "").strip()
    if txt and _BAND_KEYWORD_RE.search(txt):
        return "bands"
    return "people"


def is_valid_markdown_entry(md_path: Path) -> bool:
    """Ignore editor backup/autosave files such as #sing_lim.md# or sing_lim.md~."""
    name = md_path.name
    if name.startswith(".") or name.startswith("#") or name.endswith("~") or name.endswith("#"):
        return False
    return md_path.suffix.lower() == ".md"


def load_frontmatter(md_path: Path) -> tuple[dict[str, Any], str]:
    """Read YAML frontmatter and Markdown body using stdlib + PyYAML."""
    text = md_path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    meta = yaml.safe_load(parts[1]) or {}
    body = parts[2].lstrip("\r\n")
    return (meta if isinstance(meta, dict) else {}), body


@dataclass
class PersonEntry:
    slug: str
    title: str
    source: str  # "catalog" | "feedback" | "bootstrap"
    historical_figure: bool = False
    first_name_norm: str = ""
    full_name_norm: str = ""

    def __post_init__(self) -> None:
        self.full_name_norm = normalize_ascii(self.title)
        toks = self.full_name_norm.split()
        self.first_name_norm = toks[0] if toks else ""


@dataclass
class KnowledgeStore:
    """In-memory view of Jekyll collections + Git-tracked YAML learning tables."""

    repo_root: Path = REPO_ROOT
    data_dir: Path = TRACKED_DATA_DIR
    catalog: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    people: dict[str, PersonEntry] = field(default_factory=dict)
    by_first_name: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    aliases: dict[str, str] = field(default_factory=dict)
    partnerships: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int))
    event_rosters: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    event_series_rosters: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    clip_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    topic_rules: dict[str, dict[str, list[dict[str, Any]]]] = field(default_factory=dict)
    song_aliases: dict[str, str] = field(default_factory=dict)
    performer_aliases: dict[str, str] = field(default_factory=dict)
    performer_kinds: dict[str, str] = field(default_factory=dict)
    music_display_names: dict[str, str] = field(default_factory=dict)

    @property
    def band_aliases(self) -> dict[str, str]:
        return self.performer_aliases

    def resolve_music_alias(self, topic: str, raw_title: str) -> str | None:
        norm = normalize_ascii(raw_title)
        if not norm:
            return None
        if topic == "songs" and norm in self.song_aliases:
            return self.song_aliases[norm]
        if topic in ("bands", "performers"):
            if norm in self.performer_aliases:
                return self.performer_aliases[norm]
            if norm in self.aliases:
                return self.aliases[norm]
        cat = self.catalog.get(topic) or {}
        cand_slug = slugify_id(raw_title, self.sep_for_topic(topic))
        if cand_slug and cand_slug in cat:
            return cand_slug
        for slug, meta in cat.items():
            if normalize_ascii(meta.get("title") or "") == norm:
                return slug
        if topic in ("bands", "performers"):
            for other_col in ("people", "bands"):
                if other_col == topic:
                    continue
                other_cat = self.catalog.get(other_col) or {}
                if cand_slug and cand_slug in other_cat:
                    return cand_slug
                for slug, meta in other_cat.items():
                    if normalize_ascii(meta.get("title") or "") == norm:
                        return slug
        return None

    def resolve_performer(
        self,
        raw_name: str,
        matched_id: str = "",
        preferred_kind: str = "",
    ) -> tuple[str, str, str, bool]:
        """
        Resolve a performer against BOTH `_people` and `_bands` before generating any new slug,
        enforcing strict cross-collection uniqueness. Returns `(slug, display_title, collection, in_catalog)`.
        """
        raw_clean = " ".join(str(raw_name or "").strip().split())
        m_slug = slugify_id(str(matched_id or "").strip(), "_")
        p_cat = self.catalog.get("people") or {}
        b_cat = self.catalog.get("bands") or {}

        # 1. Exact ID lookup across both collections
        if m_slug:
            if m_slug in p_cat:
                return m_slug, str(p_cat[m_slug].get("title") or raw_clean or m_slug), "people", True
            if m_slug in b_cat:
                return m_slug, str(b_cat[m_slug].get("title") or raw_clean or m_slug), "bands", True

        # 2. Alias / normalized title lookup across both collections
        if raw_clean:
            norm = normalize_ascii(raw_clean)
            if norm:
                for alias_map in (self.performer_aliases, self.aliases):
                    a_slug = alias_map.get(norm)
                    if a_slug:
                        if a_slug in p_cat:
                            return a_slug, str(p_cat[a_slug].get("title") or raw_clean), "people", True
                        if a_slug in b_cat:
                            return a_slug, str(b_cat[a_slug].get("title") or raw_clean), "bands", True
                        a_col = self.performer_kinds.get(a_slug) or infer_performer_collection(raw_clean, preferred_kind)
                        return a_slug, self.music_display_title(a_col, a_slug, raw_clean), a_col, False

                for col_name, col_cat in (("people", p_cat), ("bands", b_cat)):
                    for slug, meta in col_cat.items():
                        if normalize_ascii(meta.get("title") or "") == norm:
                            return slug, str(meta.get("title") or raw_clean), col_name, True

            gen_slug = slugify_id(raw_clean, "_")
            if gen_slug:
                if gen_slug in p_cat:
                    return gen_slug, str(p_cat[gen_slug].get("title") or raw_clean), "people", True
                if gen_slug in b_cat:
                    return gen_slug, str(b_cat[gen_slug].get("title") or raw_clean), "bands", True
                target_col = infer_performer_collection(raw_clean, preferred_kind or self.performer_kinds.get(gen_slug, ""))
                return gen_slug, raw_clean, target_col, False

        if m_slug:
            target_col = infer_performer_collection(m_slug.replace("_", " "), preferred_kind or self.performer_kinds.get(m_slug, ""))
            return m_slug, self.music_display_title(target_col, m_slug, m_slug), target_col, False

        return "", "", "people", False

    def music_display_title(self, topic: str, slug: str, fallback: str = "") -> str:
        cols = ("people", "bands") if topic == "performers" else (topic,)
        for col in cols:
            cat_entry = (self.catalog.get(col) or {}).get(slug)
            if cat_entry and cat_entry.get("title"):
                return str(cat_entry["title"])
        disp = self.music_display_names.get(slug)
        if disp:
            return str(disp)
        if slug in self.people and self.people[slug].title:
            return self.people[slug].title
        return fallback or slug

    def register_person(
        self,
        slug: str,
        title: str,
        source: str,
        historical_figure: bool = False,
        overwrite_non_catalog: bool = False,
    ) -> str:
        clean_slug = slugify_id(slug, "_")
        if not clean_slug:
            return ""
        existing = self.people.get(clean_slug)
        if existing:
            if overwrite_non_catalog and existing.source != "catalog" and title.strip():
                existing.title = title.strip()
                existing.__post_init__()
            return clean_slug
        entry = PersonEntry(
            slug=clean_slug,
            title=title.strip() or clean_slug.replace("_", " ").title(),
            source=source,
            historical_figure=historical_figure,
        )
        self.people[clean_slug] = entry
        if entry.first_name_norm and clean_slug not in self.by_first_name[entry.first_name_norm]:
            self.by_first_name[entry.first_name_norm].append(clean_slug)
        if entry.full_name_norm:
            self.aliases.setdefault(entry.full_name_norm, clean_slug)
        return clean_slug

    def add_partnership(self, slug_a: str, slug_b: str, weight: int = 1, event_id: str | None = None) -> None:
        if not slug_a or not slug_b or slug_a == slug_b:
            return
        pair = (min(slug_a, slug_b), max(slug_a, slug_b))
        self.partnerships[pair] += weight
        if event_id:
            self.event_rosters[event_id].update(pair)
            ser = extract_event_series(event_id)
            if ser:
                self.event_series_rosters[ser].update(pair)

    def partnership_score(self, slug_a: str, slug_b: str) -> int:
        if not slug_a or not slug_b or slug_a == slug_b:
            return 0
        return self.partnerships.get((min(slug_a, slug_b), max(slug_a, slug_b)), 0)

    def is_in_catalog(self, topic: str, item_id: str) -> bool:
        return item_id in self.catalog.get(topic, {})

    def sep_for_topic(self, topic: str) -> str:
        if topic == "aerials":
            return "-"
        return TOPIC_META.get(topic, {}).get("sep", "_")

    def find_partial_person_matches(
        self,
        raw_token: str,
        *,
        event_id: str | None = None,
        include_bootstrap: bool = False,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """
        Rank existing `_people` corpus members matching a partial/first-name token
        (given name, hyphenated given-name prefix, middle/stage name, nickname, fuzzy prefix, or surname).
        """
        from difflib import SequenceMatcher

        q_norm = normalize_ascii(raw_token)
        q_words = [w for w in q_norm.split() if w]
        if not q_words:
            return []

        series = extract_event_series(event_id)
        ev_set = self.event_rosters.get(event_id, set()) if event_id else set()
        ser_set = self.event_series_rosters.get(series, set()) if series else set()

        # Check direct alias first if multi-word
        direct_slug = self.aliases.get(q_norm) if len(q_words) >= 2 else None

        def _scan(allow_bootstrap: bool) -> list[dict[str, Any]]:
            hits: list[dict[str, Any]] = []
            for slug, entry in self.people.items():
                if entry.source == "bootstrap" and not allow_bootstrap:
                    continue
                e_words = entry.full_name_norm.split()
                if not e_words:
                    continue

                base = 0
                kind = ""
                if direct_slug and slug == direct_slug:
                    base, kind = 115, "alias"
                elif len(q_words) >= 2:
                    if entry.full_name_norm == q_norm:
                        base, kind = 110, "exact_full"
                    elif len(e_words) > len(q_words) and e_words[: len(q_words)] == q_words:
                        base, kind = 102, "given_prefix"
                    elif all(w in e_words for w in q_words):
                        base, kind = 88, "token_subset"
                else:
                    q = q_words[0]
                    if e_words[0] == q:
                        base, kind = 96, "exact_first_name"
                    elif len(e_words) >= 3 and q in e_words[1:-1]:
                        base, kind = 86, "middle_or_stage_name"
                    elif e_words[0] in NICKNAME_EQUIV.get(q, set()):
                        base, kind = 82, "nickname"
                    elif len(q) >= 5 and len(e_words[0]) >= 5 and (
                        (abs(len(e_words[0]) - len(q)) >= 2 and (e_words[0].startswith(q) or q.startswith(e_words[0])))
                        or SequenceMatcher(None, q, e_words[0]).ratio() >= 0.88
                    ):
                        base, kind = 72, "fuzzy_first_name"
                    elif len(e_words) >= 2 and e_words[-1] == q and len(q) >= 5:
                        base, kind = 66, "surname"

                if base <= 0:
                    continue

                in_cat = self.is_in_catalog("people", slug)
                at_ev = slug in ev_set
                in_ser = (not at_ev) and (slug in ser_set)
                c_cnt = int(self.clip_counts.get(slug, 0))

                cat_bonus = 30 if in_cat else (15 if entry.source == "feedback" else 0)
                ev_bonus = 25 if at_ev else (12 if in_ser else 0)
                freq_bonus = min(16, c_cnt * 2)
                total = base + cat_bonus + ev_bonus + freq_bonus

                hits.append(
                    {
                        "id": slug,
                        "title": entry.title,
                        "score": total,
                        "base_score": base,
                        "match_kind": kind,
                        "in_catalog": in_cat,
                        "at_event": at_ev,
                        "in_series": in_ser,
                        "clip_count": c_cnt,
                    }
                )
            hits.sort(key=lambda h: (-int(h["score"]), str(h["title"])))
            return hits

        ranked = _scan(allow_bootstrap=False)
        if not ranked and include_bootstrap:
            ranked = _scan(allow_bootstrap=True)
        return ranked[: max(1, limit)]


def _read_yaml_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _write_yaml_file(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    dumped = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False, width=120)
    path.write_text(dumped, encoding="utf-8")


def load_knowledge_store(repo_root: Path = REPO_ROOT, data_dir: Path | None = None) -> KnowledgeStore:
    """Load site collections, persisted YAML learning tables, and existing verified clip tags."""
    d_dir = data_dir or (repo_root / "scripts" / "tagging" / "data")
    if not d_dir.is_dir() and TRACKED_DATA_DIR.is_dir() and data_dir is None:
        d_dir = TRACKED_DATA_DIR

    ks = KnowledgeStore(repo_root=repo_root, data_dir=d_dir)

    # 1. Load canonical site collections
    for col in CATALOG_COLLECTIONS:
        ks.catalog[col] = {}
        col_dir = repo_root / f"_{col}"
        if not col_dir.is_dir():
            continue
        for md_file in sorted(col_dir.rglob("*.md")):
            if not is_valid_markdown_entry(md_file):
                continue
            fm, body = load_frontmatter(md_file)
            stem = md_file.stem
            title = str(fm.get("title") or stem).strip()
            is_hist = "historical_figures" in md_file.parts or bool(fm.get("historical_figure"))
            ks.catalog[col][stem] = {
                "id": stem,
                "title": title,
                "path": str(md_file.relative_to(repo_root)),
                "historical_figure": is_hist,
                "categories": (
                    [str(c).strip() for c in (fm.get("categories") or []) if str(c).strip()]
                    if isinstance(fm.get("categories"), list)
                    else []
                ),
                "body_excerpt": " ".join(body.strip().split())[:240],
            }
            if col == "people":
                ks.register_person(stem, title, source="catalog", historical_figure=is_hist)

    # 2. Load people_aliases.yml
    aliases_doc = _read_yaml_file(d_dir / "people_aliases.yml")
    for slug, disp in (aliases_doc.get("display_names") or {}).items():
        ks.register_person(str(slug), str(disp), source="feedback", overwrite_non_catalog=True)
    for raw_alias, target_slug in (aliases_doc.get("aliases") or {}).items():
        norm_a = normalize_ascii(str(raw_alias))
        clean_s = slugify_id(str(target_slug), "_")
        if norm_a and clean_s:
            ks.aliases[norm_a] = clean_s

    # 2b. Load music_aliases.yml (optional in test repos; accepts performer_aliases + legacy band_aliases)
    music_aliases_doc = _read_yaml_file(d_dir / "music_aliases.yml")
    for raw_alias, target_slug in (music_aliases_doc.get("song_aliases") or {}).items():
        norm_a = normalize_ascii(str(raw_alias))
        clean_s = slugify_id(str(target_slug), "_")
        if norm_a and clean_s:
            ks.song_aliases[norm_a] = clean_s
    for p_key in ("band_aliases", "performer_aliases"):
        for raw_alias, target_slug in (music_aliases_doc.get(p_key) or {}).items():
            norm_a = normalize_ascii(str(raw_alias))
            clean_s = slugify_id(str(target_slug), "_")
            if norm_a and clean_s:
                ks.performer_aliases[norm_a] = clean_s
    for slug, kind in (music_aliases_doc.get("performer_kinds") or {}).items():
        clean_s = slugify_id(str(slug), "_")
        kind_s = str(kind or "").strip().lower()
        if clean_s and kind_s in ("people", "bands"):
            ks.performer_kinds[clean_s] = kind_s
    for slug, disp in (music_aliases_doc.get("display_names") or {}).items():
        clean_s = slugify_id(str(slug), "_")
        disp_s = str(disp).strip()
        if clean_s and disp_s:
            ks.music_display_names[clean_s] = disp_s

    # 3. Load partnerships.yml
    part_doc = _read_yaml_file(d_dir / "partnerships.yml")
    for pair_key, weight in (part_doc.get("partnerships") or {}).items():
        if "|" in str(pair_key):
            a, b = str(pair_key).split("|", 1)
            ks.add_partnership(a, b, weight=max(1, int(weight)))
    for ev_id, members in (part_doc.get("event_rosters") or {}).items():
        ev_str = str(ev_id)
        ser = extract_event_series(ev_str)
        for m in members or []:
            ks.event_rosters[ev_str].add(str(m))
            if ser:
                ks.event_series_rosters[ser].add(str(m))

    # 4. Harvest already-tagged clips in _clips/*.md
    clips_dir = repo_root / "_clips"
    if clips_dir.is_dir():
        for clip_md in sorted(clips_dir.glob("*.md")):
            if not is_valid_markdown_entry(clip_md):
                continue
            fm, _ = load_frontmatter(clip_md)
            ev_id = str(fm.get("event") or "").strip() or None
            ser = extract_event_series(ev_id)
            top_ppl = [str(p).strip() for p in (fm.get("people") or []) if str(p).strip()]
            for p_slug in top_ppl:
                ks.clip_counts[p_slug] += 1
            if ev_id and top_ppl:
                ks.event_rosters[ev_id].update(top_ppl)
                if ser:
                    ks.event_series_rosters[ser].update(top_ppl)
            if len(top_ppl) == 2:
                ks.add_partnership(top_ppl[0], top_ppl[1], weight=3, event_id=ev_id)
            s_val = str(fm.get("song") or "").strip()
            if s_val:
                ks.clip_counts[s_val] += 1
            for pf in fm.get("performers") or []:
                ps = str(pf).strip()
                if ps:
                    ks.clip_counts[ps] += 1
            for seg in fm.get("segments") or []:
                if not isinstance(seg, dict):
                    continue
                seg_ppl = [str(p).strip() for p in (seg.get("people") or []) if str(p).strip()]
                for p_slug in seg_ppl:
                    ks.clip_counts[p_slug] += 1
                if ev_id and seg_ppl:
                    ks.event_rosters[ev_id].update(seg_ppl)
                    if ser:
                        ks.event_series_rosters[ser].update(seg_ppl)
                if len(seg_ppl) == 2:
                    ks.add_partnership(seg_ppl[0], seg_ppl[1], weight=3, event_id=ev_id)
                seg_s = str(seg.get("song") or "").strip()
                if seg_s:
                    ks.clip_counts[seg_s] += 1
                for pf in seg.get("performers") or []:
                    ps = str(pf).strip()
                    if ps:
                        ks.clip_counts[ps] += 1

    # 5. Load topic_rules.yml
    rules_doc = _read_yaml_file(d_dir / "topic_rules.yml")
    raw_topics = rules_doc.get("topics") or {}
    for topic in TOPICS:
        t_entry = raw_topics.get(topic) or {}
        ks.topic_rules[topic] = {
            "confusion_pairs": list(t_entry.get("confusion_pairs") or []),
            "false_positive_exclusions": list(t_entry.get("false_positive_exclusions") or []),
        }

    return ks


def persist_feedback_learning(
    *,
    topic: str,
    action: str,  # "accepted" | "revised" | "rejected"
    proposed_payload: dict[str, Any],
    final_payload: dict[str, Any] | None,
    raw_name_tokens: list[str] | None = None,
    event_id: str | None = None,
    reason_code: str | None = None,
    notes: str | None = None,
    data_dir: Path = TRACKED_DATA_DIR,
) -> dict[str, list[str]]:
    """Update Git-tracked YAML knowledge files deterministically from a human review decision."""
    summary: dict[str, list[str]] = {"aliases": [], "partnerships": [], "topic_rules": []}
    effective = final_payload if final_payload is not None else (proposed_payload if action == "accepted" else None)

    if topic == "people" and action in ("accepted", "revised") and isinstance(effective, dict):
        aliases_path = data_dir / "people_aliases.yml"
        a_doc = _read_yaml_file(aliases_path)
        aliases_map: dict[str, str] = {str(k): str(v) for k, v in (a_doc.get("aliases") or {}).items()}
        disp_map: dict[str, str] = {str(k): str(v) for k, v in (a_doc.get("display_names") or {}).items()}

        part_path = data_dir / "partnerships.yml"
        p_doc = _read_yaml_file(part_path)
        part_map: dict[str, int] = {str(k): int(v) for k, v in (p_doc.get("partnerships") or {}).items()}
        roster_map: dict[str, list[str]] = {
            str(k): [str(x) for x in (v or [])] for k, v in (p_doc.get("event_rosters") or {}).items()
        }

        for stub in effective.get("new_stubs") or []:
            if isinstance(stub, dict) and stub.get("collection") == "people":
                sid = slugify_id(str(stub.get("id") or stub.get("title") or ""), "_")
                disp = str(stub.get("title") or "").strip()
                if sid and disp:
                    disp_map[sid] = disp
                    norm_disp = normalize_ascii(disp)
                    if norm_disp and aliases_map.get(norm_disp) != sid:
                        aliases_map[norm_disp] = sid
                        summary["aliases"].append(f"{norm_disp} -> {sid}")

        final_people = [
            slugify_id(str(p), "_")
            for p in ((effective.get("global") or {}).get("people") or [])
            if str(p).strip()
        ]
        if raw_name_tokens and len(raw_name_tokens) == len(final_people):
            for raw_tok, final_slug in zip(raw_name_tokens, final_people):
                norm_tok = normalize_ascii(raw_tok)
                if len(norm_tok.split()) >= 2 and final_slug and aliases_map.get(norm_tok) != final_slug:
                    aliases_map[norm_tok] = final_slug
                    summary["aliases"].append(f"{norm_tok} -> {final_slug}")

        if len(final_people) == 2 and final_people[0] != final_people[1]:
            a, b = sorted(final_people)
            pk = f"{a}|{b}"
            part_map[pk] = int(part_map.get(pk, 0)) + 1
            summary["partnerships"].append(pk)

        if event_id and final_people:
            cur_r = set(roster_map.get(event_id) or [])
            cur_r.update(final_people)
            roster_map[event_id] = sorted(cur_r)

        _write_yaml_file(
            aliases_path,
            {
                "schema_version": SCHEMA_VERSION,
                "aliases": dict(sorted(aliases_map.items())),
                "display_names": dict(sorted(disp_map.items())),
            },
        )
        _write_yaml_file(
            part_path,
            {
                "schema_version": SCHEMA_VERSION,
                "partnerships": dict(sorted(part_map.items())),
                "event_rosters": dict(sorted(roster_map.items())),
            },
        )

    elif topic == "music":
        if action in ("accepted", "revised") and isinstance(effective, dict):
            music_path = data_dir / "music_aliases.yml"
            m_doc = _read_yaml_file(music_path)
            song_aliases_map: dict[str, str] = {str(k): str(v) for k, v in (m_doc.get("song_aliases") or {}).items()}
            perf_aliases_map: dict[str, str] = {
                str(k): str(v)
                for p_k in ("band_aliases", "performer_aliases")
                for k, v in (m_doc.get(p_k) or {}).items()
            }
            perf_kinds_map: dict[str, str] = {
                str(k): str(v)
                for k, v in (m_doc.get("performer_kinds") or {}).items()
                if str(v) in ("people", "bands")
            }
            disp_map: dict[str, str] = {str(k): str(v) for k, v in (m_doc.get("display_names") or {}).items()}

            for stub in effective.get("new_stubs") or []:
                if not isinstance(stub, dict):
                    continue
                col = str(stub.get("collection") or "").strip()
                if col not in ("songs", "bands", "people"):
                    continue
                sid = slugify_id(str(stub.get("id") or stub.get("title") or ""), "_")
                disp = str(stub.get("title") or "").strip()
                if sid and disp:
                    disp_map[sid] = disp
                    if col in ("bands", "people"):
                        perf_kinds_map[sid] = col
                    norm_disp = normalize_ascii(disp)
                    if norm_disp:
                        target_map = song_aliases_map if col == "songs" else perf_aliases_map
                        if target_map.get(norm_disp) != sid:
                            target_map[norm_disp] = sid
                            summary["aliases"].append(f"{col}:{norm_disp} -> {sid}")

            eff_global = effective.get("global") or {}
            eff_segs = [s for s in (effective.get("segments") or []) if isinstance(s, dict)]
            raw_song = str(eff_global.get("song") or "").strip()
            if not raw_song and len(eff_segs) == 1:
                raw_song = str(eff_segs[0].get("song") or "").strip()
            raw_perfs = [str(p).strip() for p in (eff_global.get("performers") or []) if str(p).strip()]
            if not raw_perfs and len(eff_segs) == 1:
                raw_perfs = [str(p).strip() for p in (eff_segs[0].get("performers") or []) if str(p).strip()]

            final_song = slugify_id(raw_song, "_") if raw_song else ""
            final_perfs = [slugify_id(p, "_") for p in raw_perfs if slugify_id(p, "_")]

            for tok in raw_name_tokens or []:
                tok_s = str(tok or "").strip()
                if not tok_s:
                    continue
                if tok_s.startswith("songs:"):
                    t_col, raw_val = "songs", tok_s[len("songs:") :].strip()
                elif tok_s.startswith("performers:"):
                    t_col, raw_val = "performers", tok_s[len("performers:") :].strip()
                elif tok_s.startswith("bands:"):
                    t_col, raw_val = "performers", tok_s[len("bands:") :].strip()
                else:
                    continue
                norm_val = normalize_ascii(raw_val)
                if not norm_val:
                    continue
                if t_col == "songs" and final_song:
                    if (
                        slugify_id(raw_val, "_") != final_song or norm_val not in song_aliases_map
                    ) and song_aliases_map.get(norm_val) != final_song:
                        song_aliases_map[norm_val] = final_song
                        summary["aliases"].append(f"songs:{norm_val} -> {final_song}")
                elif t_col == "performers" and len(final_perfs) == 1:
                    fp = final_perfs[0]
                    if (
                        slugify_id(raw_val, "_") != fp or norm_val not in perf_aliases_map
                    ) and perf_aliases_map.get(norm_val) != fp:
                        perf_aliases_map[norm_val] = fp
                        summary["aliases"].append(f"performers:{norm_val} -> {fp}")

            _write_yaml_file(
                music_path,
                {
                    "schema_version": SCHEMA_VERSION,
                    "song_aliases": dict(sorted(song_aliases_map.items())),
                    "performer_aliases": dict(sorted(perf_aliases_map.items())),
                    "performer_kinds": dict(sorted(perf_kinds_map.items())),
                    "display_names": dict(sorted(disp_map.items())),
                },
            )
        elif action == "rejected" and reason_code:
            rules_path = data_dir / "topic_rules.yml"
            r_doc = _read_yaml_file(rules_path)
            topics_map = dict(r_doc.get("topics") or {})
            t_block = dict(topics_map.get("music") or {})
            fp_list = list(t_block.get("false_positive_exclusions") or [])
            existing_codes = {str(x.get("code")) for x in fp_list if isinstance(x, dict)}
            if reason_code not in existing_codes or notes:
                fp_list.append({"code": reason_code, "note": notes or ""})
                summary["topic_rules"].append(f"exclude:{reason_code}")
                t_block["confusion_pairs"] = list(t_block.get("confusion_pairs") or [])
                t_block["false_positive_exclusions"] = fp_list
                topics_map["music"] = t_block
                _write_yaml_file(
                    rules_path,
                    {
                        "schema_version": SCHEMA_VERSION,
                        "topics": topics_map,
                    },
                )

    elif topic in TOPICS and topic not in ("people", "music"):
        rules_path = data_dir / "topic_rules.yml"
        r_doc = _read_yaml_file(rules_path)
        topics_map: dict[str, Any] = dict(r_doc.get("topics") or {})
        t_block = dict(topics_map.get(topic) or {})
        conf_list: list[dict[str, Any]] = list(t_block.get("confusion_pairs") or [])
        fp_list: list[dict[str, Any]] = list(t_block.get("false_positive_exclusions") or [])
        changed = False

        if action == "rejected" and reason_code:
            existing_codes = {str(x.get("code")) for x in fp_list if isinstance(x, dict)}
            if reason_code not in existing_codes or notes:
                fp_list.append({"code": reason_code, "note": notes or ""})
                summary["topic_rules"].append(f"exclude:{reason_code}")
                changed = True

        if action == "revised" and isinstance(effective, dict):
            prop_segs = (proposed_payload or {}).get("segments") or []
            eff_segs = effective.get("segments") or []
            if len(prop_segs) == 1 and len(eff_segs) == 1:
                p_tag = (prop_segs[0].get(topic) or [None])[0]
                f_tag = (eff_segs[0].get(topic) or [None])[0]
                if p_tag and f_tag and p_tag != f_tag:
                    existing_pairs = {(x.get("confused_from"), x.get("corrected_to")) for x in conf_list}
                    if (p_tag, f_tag) not in existing_pairs or notes:
                        conf_list.append(
                            {
                                "confused_from": str(p_tag),
                                "corrected_to": str(f_tag),
                                "note": notes or "",
                            }
                        )
                        summary["topic_rules"].append(f"{p_tag} -> {f_tag}")
                        changed = True

        if changed:
            t_block["confusion_pairs"] = conf_list
            t_block["false_positive_exclusions"] = fp_list
            topics_map[topic] = t_block
            _write_yaml_file(
                rules_path,
                {
                    "schema_version": SCHEMA_VERSION,
                    "topics": topics_map,
                },
            )

    return summary
