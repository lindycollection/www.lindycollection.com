"""People topic proposer (title/description parser, corpus partial-matcher, partnership graph, and Gemini escalation)."""

from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path
import re
from typing import Any

from scripts.tagging.db import resolve_backup_media_path
from scripts.tagging.gemini import GeminiValidator
from scripts.tagging.knowledge import KnowledgeStore, NICKNAME_EQUIV, normalize_ascii, slugify_id
from scripts.tagging.topics import ProposalDraft

COMPOUND_NON_PERSON_PHRASES = (
    r"mix\s*(?:&|and|'n'?)\s*match",
    r"jack\s*(?:&|and|'n'?)\s*jill",
    r"j\s*&\s*j",
    r"solo\s+jazz\s*(?:&|and)\s*charleston",
    r"jazz\s*(?:&|and)\s*charleston",
    r"lindy\s*(?:&|and)\s*charleston",
    r"showcase\s*(?:&|and)\s*pro/?am",
    r"showcase\s*(?:&|and)\s*am(?:ateur)?(?:\s+contests|\s+divisions)?",
    r"am(?:ateur)?(?:\s+contests)?\s*(?:&|and)\s*showcase(?:\s+divisions)?",
    r"teen\s*(?:&|and)\s*masters(?:\s+divisions)?",
    r"lead\s*(?:&|and)\s*follow",
    r"leaders?\s*(?:&|and)\s*followers?",
    r"everyone\s+leads\s*(?:&|and)?\s*everyone\s+follows",
    r"pro\s*(?:&|and)\s*am",
    r"rock\s*(?:&|and)\s*roll",
    r"rock\s*(?:&|and|'n'?)\s*swing",
    r"swing\s*(?:&|and)\s*blues",
    r"jazz\s*(?:&|and)\s*blues",
    r"balboa\s*(?:&|and)\s*shag",
    r"lindy\s*(?:&|and)\s*balboa",
    r"strictly\s*(?:&|and)\s*draw",
    r"prelims?\s*(?:&|and)\s*finals?",
    r"semi[- ]?finals?\s*(?:&|and)\s*finals?",
    r"rhythm\s*(?:&|and)\s*blues",
    r"round\s*\d+\s*(?:&|and)\s*\d+",
    r"\d+\s*(?:&|and)\s*(?:over|under)",
    r"q\s*&\s*a",
)

TEAM_KEYWORDS_RE = re.compile(
    r"\b(open\s+team|student\s+team|solo\s+team|solo\s+jazz\s+team|jazz\s+team|lindy\s+hop\s+team|"
    r"youth\s+team|juniors?\s+team|team\s+showcase|team\s+finals?|team\s+division|team\s+\d+|"
    r"chorus\s+line|troupe)\b"
    r"|(?:[-:]|\s{2,})\s*team\s*(?:[-:]|\s{2,})",
    re.IGNORECASE,
)

MULTI_COUPLE_KEYWORDS_RE = re.compile(
    r"\b(all[- ]?skates?|full\s+contest|complete\s+contest|prelims?|preliminaries|semi[- ]?finals?|"
    r"phrase\s+battle|top\s+\d+\s+battles?|spotlights?\b|jam\s+circle|awards)\b",
    re.IGNORECASE,
)

EVENT_AND_DIVISION_NOISE_RE = re.compile(
    r"\b(ilhc|alhc|ulhs|njc|camp\s+hollywood(?:\s+xxv)?|national\s+jitterbug\s+championships?|"
    r"american\s+lindy\s+hop\s+championships?|american\s+showcase|"
    r"winter\s+jump|beantown(?:\s+camp|\s+bounce)?|spring\s+lindy\s+weekend|houston\s+lindyfest|lindyfest|"
    r"lone\s+star(?:\s+championships?)?|lindy\s+focus(?:\s+[ivxlcdm]+)?|(?:the\s+)?snowball|"
    r"herr[aä]ng(?:\s+dance\s+camp)?|midwest\s+lindy\s*fest|mwlf|"
    r"stormy\s+weather(?:\s+jazz\s+festival)?|swing\s+out\s+(?:nh|new\s+hampshire)|sonh|"
    r"camp\s+swing\s*it|camp\s+jitterbug|savoy\s+cup|esdc|european\s+swing\s+dance\s+championships?|"
    r"rock\s+that\s+swing(?:\s+festival|\s+ball)?|rtsf|canadian\s+swing\s+championships?|"
    r"australian\s+swing\s+dance\s+championships?|lindy\s+bout|montreal\s+swing\s+riot|swing\s+riot|"
    r"nevermore\s+jazz\s+ball|lindy\s+shock|dragon\s+swing|"
    r"catalina\s+(?:swing(?:\s+dance)?(?:\s+festival)?|classic|island)|harvest\s+moon\s+ball|"
    r"frankie\s*(?:85|90|95|100)|uptown\s+swingout|pittstop(?:\s+lindy\s+hop)?|"
    r"hot\s+rhythm\s+holiday|stompology|harlem\s+vilnius|sea\s*jam|"
    r"singapore\s+lindy\s+revolution|hullzapoppin|"
    r"all\s+balboa\s+weekend|calbal|california\s+balboa\s+classic|eastern\s+balboa\s+championships?|"
    r"european\s+balboa\s+festival|great\s+lakes\s+balboa\s+escape|glbe|tinkerbal|gotta\s+bal|balboa\s+experiment|"
    r"virtual|invitational|all[- ]?star|advanced|open|amateur|am|novice|pro[- ]?am|pro|masters|juniors|youth|"
    r"leaders?|followers?|switch|fluid\s+role|"
    r"classic|showcase|strictly|draw|luck\s+of\s+the\s+draw|throwdown|champions?\s+cup|euro\s+bal'?\s+cup|"
    r"american\s+classic\s+balboa|wax\s+museum|hellzapoppin'?|featherweight|bare[- ]?knuckle|cabaret|"
    r"pure\s+bal|bal[- ]?swing|shuffles?|elef|fast\s+feet|fast\s+swing|slow\s+dance|triple\s+threat|"
    r"lindy\s+hop|lindy|balboa|bal|shag(?:\s+jam)?|solo\s+jazz|charleston|"
    r"world\s+finals?|finals?|final|division|contest|single\s+angle|no\s+edits|live(?:\s+stream)?|"
    r"performances?|shows?|instructor\s+jam|"
    r"jam\s+clip|clip|cs)\b",
    re.IGNORECASE,
)

_TRAILING_DIVISION_TAIL_RE = re.compile(
    r"(?:\s+(?:invitational|all[- ]?star|advanced|open|amateur|novice|pro[- ]?am|pro|masters|juniors|youth|"
    r"classic|showcase|strictly|draw|champions?\s+cup|euro\s+bal'?\s+cup|wax\s+museum|hellzapoppin'?|"
    r"featherweight|bare[- ]?knuckle|cabaret|pure\s+bal|bal[- ]?swing|shuffles?|elef|"
    r"fast\s+feet|fast\s+swing|slow\s+dance|triple\s+threat|beantown\s+bounce|lone\s+star|"
    r"lindy\s+hop|lindy|balboa|shag|solo\s+jazz|charleston|"
    r"world|finals?|division|contest|championships?|lindyfest|snowball|savoy\s+cup|esdc|rtsf|mwlf|sonh|"
    r"performances?|shows?|instructor\s+jam|"
    r"american|jam|clip|cs|"
    r"calbal|glbe|tinkerbal|stompology|lindy\s+bout|lindy\s+shock|dragon\s+swing|swing\s+riot))+\s*$",
    re.IGNORECASE,
)

PLACEMENT_PREFIX_RE = re.compile(
    r"^\s*(?:\[live\]|live(?:\s+stream)?\s*:)?\s*(?:\d+(?:st|nd|rd|th)(?:\s+place)?\s*[:\-]\s*)?",
    re.IGNORECASE,
)

PAREN_CLEAN_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
NAME_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii"}

NON_NAME_WORDS = {
    "final", "finals", "prelim", "prelims", "contest", "contests", "division", "divisions",
    "showcase", "classic", "strictly", "invitational", "amateur", "advanced", "novice", "open",
    "lindy", "balboa", "shag", "solo", "jazz", "team", "teams", "routine", "demo", "class",
    "lesson", "level", "week", "part", "tribute", "interview", "history", "documentary",
    "archive", "colorized", "scene", "party", "awards", "masters", "juniors", "teen", "youth",
    "virtual", "switch", "fluid", "role", "swing", "dance", "vernacular", "explanations",
    "band", "orchestra", "trio", "quartet", "quintet", "brothers", "sisters",
    "singer", "bandleader", "choreographer", "historian", "maestro", "movement",
    "his", "her", "their", "the", "a", "an", "for", "from", "with", "performing", "dancing", "teaching", "set", "stream",
    "clip", "clips", "jam", "american",
    "performance", "performances", "show", "shows", "shim", "sham", "tranky", "trickeration",
    "rhythm", "blues", "tap", "shoes", "buckets", "broken", "hearted", "handsome", "devils",
    "fundy", "choreo", "winner", "winners", "challenge", "highlights",
}


def _strip_compound_divisions(text: str) -> str:
    out = text
    for pat in COMPOUND_NON_PERSON_PHRASES:
        out = re.sub(pat, " | ", out, flags=re.IGNORECASE)
    return out


def is_full_person_name_token(raw_token: str) -> bool:
    """
    Return True when `raw_token` has at least two whitespace-separated name words (excluding Jr/Sr/II/III).
    Single hyphenated given names like 'Jean-Philippe' have 1 whitespace token and return False so they
    are matched as partial given-name prefixes against the `_people` corpus.
    """
    s = re.sub(r",\s*(jr\.?|sr\.?|ii|iii)\b", r" \1", str(raw_token or "").strip(), flags=re.IGNORECASE)
    ws_words = [w for w in s.split() if normalize_ascii(w) and normalize_ascii(w) not in NAME_SUFFIXES]
    return len(ws_words) >= 2


def clean_candidate_person_name(raw_chunk: str) -> str:
    s = PAREN_CLEAN_RE.sub(" ", str(raw_chunk or ""))
    s = re.sub(r",\s*(jr\.?|sr\.?|ii|iii)\b", r" \1", s, flags=re.IGNORECASE)
    # Never collapse arbitrary comma-separated lists into a single 4-word Frankenstein person name
    if "," in s:
        return ""
    s = re.sub(r"^\s*(?:with|by|feat\.?|featuring)\s+", "", s, flags=re.IGNORECASE)
    s = re.split(
        r"\b(?:at|in\s+the|in\s+(?:19|20)\d{2}|to\s+the|feat\.?|featuring|with\s+music|"
        r"perform(?:s|ed|ing)?|danc(?:e|es|ed|ing)|sing(?:s|ing)?|social\s+dancing|owning|demo|interview|lesson|class)\b",
        s,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    # Strip hashtags before person-name extraction (e.g. "#dancecompetition #lindyhop")
    s = re.sub(r"#[A-Za-z0-9_]+", " ", s)
    # Strip 3+ uppercase acronyms ("SEAJam", "ALHC", "WNH") while keeping 2-letter initials ("AJ", "PJ")
    s = re.sub(r"\b[A-Z]{3,}[A-Za-z0-9]*\b", " ", s)
    s = re.sub(r"\b(19|20)\d{2}\b", " ", s)
    s = s.strip(" -–—:|/•\t")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(
        r"^(?:(?:show|shows|performance|performances|instructor\s+jam)\s+)+",
        "",
        s,
        flags=re.IGNORECASE,
    ).strip(" -–—:|/•\t")
    # Strip trailing division words when missing a dash separator (e.g. "Jeremy Invitational Classic")
    trimmed = _TRAILING_DIVISION_TAIL_RE.sub("", s).strip(" -–—:|/•\t")
    if trimmed:
        s = trimmed
    elif EVENT_AND_DIVISION_NOISE_RE.fullmatch(s):
        return ""
    if not s:
        return ""
    words = s.split()
    if len(words) > 4:
        return ""
    norm_words = [normalize_ascii(w) for w in words]
    if any(not nw or any(ch.isdigit() for ch in nw) for nw in norm_words):
        return ""
    if any(nw in NON_NAME_WORDS for nw in norm_words):
        return ""
    if EVENT_AND_DIVISION_NOISE_RE.search(s):
        return ""
    if len(norm_words) == 1 and len(norm_words[0]) < 2:
        return ""
    return s


def parse_clip_title_structure(title: str) -> dict[str, Any]:
    """Classify clip title into 'two_dancer', 'solo_dancer', 'multi_dancer_named', 'multi_couple', 'team', or 'other'."""
    raw_title = str(title or "").strip()
    if not raw_title:
        return {"bucket": "other", "raw_names": [], "shared_surname_candidate": False}
    if TEAM_KEYWORDS_RE.search(raw_title):
        return {"bucket": "team", "raw_names": [], "shared_surname_candidate": False}
    if MULTI_COUPLE_KEYWORDS_RE.search(raw_title):
        return {"bucket": "multi_couple", "raw_names": [], "shared_surname_candidate": False}

    cleaned = PLACEMENT_PREFIX_RE.sub("", raw_title)
    cleaned = PAREN_CLEAN_RE.sub(" ", cleaned)
    cleaned = _strip_compound_divisions(cleaned)
    cleaned = re.sub(r"\b(St|Jr|Sr|De|Van|Von)\.?\s{2,}", r"\1 ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*([&+])\s*", r" \1 ", cleaned)

    segments = [
        seg.strip()
        for seg in re.split(r"\s+[-–—|]\s+|\s*:\s+|\s{2,}", cleaned)
        if seg and seg.strip()
    ]

    for seg in segments:
        if MULTI_COUPLE_KEYWORDS_RE.search(seg):
            continue
        pair_parts = re.split(r"\s*(?:&|\band\b|\+)\s*", seg, flags=re.IGNORECASE)
        if len(pair_parts) == 2:
            raw_left, raw_right = pair_parts[0], pair_parts[1]
            right = clean_candidate_person_name(raw_right)
            if not right:
                continue
            if "," in raw_left:
                comma_parts = [p.strip() for p in raw_left.split(",") if p.strip()]
                cleaned_comma = [clean_candidate_person_name(p) for p in comma_parts]
                # 3+ named dancers ("Joshua Welter, Kelly Porter & Mike Faltesek")
                if len(cleaned_comma) >= 2 and all(cleaned_comma):
                    return {
                        "bucket": "multi_dancer_named",
                        "raw_names": [*cleaned_comma, right],
                        "shared_surname_candidate": False,
                    }
                # Event/title prefix before comma ("1955 Harvest Moon Ball Jitterbug Champion, Ruth Sugar Sulivan & George Sullivan")
                left = clean_candidate_person_name(comma_parts[-1]) if comma_parts else ""
            else:
                left = clean_candidate_person_name(raw_left)

            if left and right:
                shared = (not is_full_person_name_token(left)) and is_full_person_name_token(right)
                return {"bucket": "two_dancer", "raw_names": [left, right], "shared_surname_candidate": shared}

    if re.search(r"\b(solo|juniors)\b", raw_title, re.IGNORECASE):
        for seg in segments:
            cand = clean_candidate_person_name(seg)
            if cand and (is_full_person_name_token(cand) or len(normalize_ascii(cand)) >= 3):
                return {"bucket": "solo_dancer", "raw_names": [cand], "shared_surname_candidate": False}

    if re.search(r"\b(finals?|jack\s*&\s*jill|j\s*&\s*j|mix\s*&\s*match|strictly\s+lindy)\b", raw_title, re.IGNORECASE):
        return {"bucket": "multi_couple", "raw_names": [], "shared_surname_candidate": False}

    return {"bucket": "other", "raw_names": [], "shared_surname_candidate": False}


_DESC_NAME_WORD = (
    r"(?:St\.|(?:Mc|Mac|De|Di|La|Le|Van|Fitz|O')[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+"
    r"|[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+(?:['-][A-ZÀ-ÖØ-Þ]?[a-zà-öø-ÿ]+)*)"
)
_DESC_FULL_NAME_RE = re.compile(rf"\b({_DESC_NAME_WORD}(?:\s+{_DESC_NAME_WORD}){{1,2}})(?=\b|\s|$|[.,;:!?)])")


def extract_full_names_from_description(description: str, partial_names: list[str]) -> dict[str, str]:
    if not description or not partial_names:
        return {}
    found: dict[str, str] = {}
    lines = [ln.strip() for ln in description.splitlines() if ln.strip()]
    for first_raw in partial_names:
        fn_norm = normalize_ascii(first_raw)
        fn_words = fn_norm.split()
        if not fn_words:
            continue
        for ln in lines:
            for m in _DESC_FULL_NAME_RE.finditer(ln):
                cand = clean_candidate_person_name(m.group(1).strip())
                if not cand or not is_full_person_name_token(cand):
                    continue
                toks = normalize_ascii(cand).split()
                if len(toks) > len(fn_words) and toks[: len(fn_words)] == fn_words:
                    found[fn_norm] = cand
                    break
            if fn_norm in found:
                break
    return found


def bootstrap_archive_people(all_clips: list[dict[str, Any]], ks: KnowledgeStore) -> dict[str, int]:
    """Harvest full-name dancer pairs across all clips to seed candidate people & partnerships."""
    added_people = 0
    added_pairs = 0
    for clip in all_clips:
        parsed = parse_clip_title_structure(clip.get("title") or "")
        if parsed["bucket"] not in ("two_dancer", "solo_dancer", "multi_dancer_named"):
            continue
        slugs: list[str] = []
        for raw_nm in parsed["raw_names"]:
            if is_full_person_name_token(raw_nm):
                slug = ks.aliases.get(normalize_ascii(raw_nm)) or slugify_id(raw_nm, "_")
                was_known = slug in ks.people
                ks.register_person(slug, raw_nm, source="bootstrap")
                if not was_known:
                    added_people += 1
                slugs.append(slug)
        if len(slugs) == 2:
            ks.add_partnership(slugs[0], slugs[1], weight=2, event_id=clip.get("event_id"))
            added_pairs += 1
    return {"bootstrapped_people": added_people, "bootstrapped_pairs": added_pairs}


def find_fuzzy_typo_warning(slug: str, full_name: str, ks: KnowledgeStore) -> dict[str, str] | None:
    if ks.is_in_catalog("people", slug):
        return None
    norm_target = normalize_ascii(full_name)
    if len(norm_target) < 6:
        return None
    best_ratio = 0.0
    best_entry = None
    for cand_slug, entry in ks.people.items():
        if cand_slug == slug or entry.source not in ("catalog", "feedback"):
            continue
        ratio = SequenceMatcher(None, norm_target, entry.full_name_norm).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_entry = entry
    if best_entry and best_ratio >= 0.86:
        return {
            "close_slug": best_entry.slug,
            "close_title": best_entry.title,
            "similarity": f"{best_ratio:.2f}",
        }
    return None


def _build_stubs_and_warnings(
    chosen: list[str],
    fallback_names: list[str],
    ks: KnowledgeStore,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    new_stubs: list[dict[str, str]] = []
    typo_warnings: list[dict[str, str]] = []
    seen_stubs: set[str] = set()
    for idx, slug in enumerate(chosen):
        if not slug or slug in seen_stubs:
            continue
        disp = ks.people[slug].title if slug in ks.people else (fallback_names[idx] if idx < len(fallback_names) else slug)
        if not ks.is_in_catalog("people", slug):
            seen_stubs.add(slug)
            new_stubs.append({"collection": "people", "id": slug, "title": disp})
            warn = find_fuzzy_typo_warning(slug, disp, ks)
            if warn:
                warn["proposed_slug"] = slug
                warn["proposed_title"] = disp
                typo_warnings.append(warn)
    return new_stubs, typo_warnings


def _name_matches_raw_token(full_name: str, raw_token: str, ks: KnowledgeStore) -> bool:
    """Verify a Gemini-returned full name is consistent with a raw first-name/partial token."""
    fn_words = normalize_ascii(full_name).split()
    rt_words = normalize_ascii(raw_token).split()
    if not fn_words or not rt_words:
        return False
    if len(rt_words) >= 2:
        return fn_words[: len(rt_words)] == rt_words or all(w in fn_words for w in rt_words)
    q = rt_words[0]
    if q in fn_words:
        return True
    if fn_words[0] in NICKNAME_EQUIV.get(q, set()):
        return True
    if len(q) >= 4 and (
        fn_words[0].startswith(q)
        or q.startswith(fn_words[0])
        or SequenceMatcher(None, q, fn_words[0]).ratio() >= 0.82
    ):
        return True
    # Also accept if `raw_token` maps via aliases to the same slug
    full_slug = ks.aliases.get(normalize_ascii(full_name)) or slugify_id(full_name, "_")
    return any(m["id"] == full_slug for m in ks.find_partial_person_matches(raw_token, limit=12))


def resolve_couple_tokens(
    raw_names: list[str],
    description: str,
    event_id: str | None,
    shared_surname_candidate: bool,
    ks: KnowledgeStore,
) -> dict[str, Any]:
    partial_tokens = [nm for nm in raw_names if not is_full_person_name_token(nm)]
    desc_map = extract_full_names_from_description(description, partial_tokens)

    effective_names: list[str] = []
    used_desc = False
    for nm in raw_names:
        norm_nm = normalize_ascii(nm)
        if not is_full_person_name_token(nm) and norm_nm in desc_map:
            effective_names.append(desc_map[norm_nm])
            used_desc = True
        else:
            effective_names.append(nm)

    slot_matches: list[list[dict[str, Any]]] = []
    slot_is_full: list[bool] = []
    unmatched_tokens: list[str] = []

    for idx, nm in enumerate(effective_names):
        norm = normalize_ascii(nm)
        if is_full_person_name_token(nm):
            slot_is_full.append(True)
            slug = ks.aliases.get(norm) or slugify_id(nm, "_")
            ks.register_person(slug, nm, source="bootstrap")
            slot_matches.append(
                [
                    {
                        "id": slug,
                        "title": ks.people[slug].title if slug in ks.people else nm,
                        "score": 220,
                        "match_kind": "full_name",
                        "in_catalog": ks.is_in_catalog("people", slug),
                        "at_event": bool(event_id and slug in ks.event_rosters.get(event_id, set())),
                        "in_series": False,
                        "clip_count": int(ks.clip_counts.get(slug, 0)),
                    }
                ]
            )
        else:
            slot_is_full.append(False)
            matches = ks.find_partial_person_matches(nm, event_id=event_id, include_bootstrap=True, limit=8)
            slot_matches.append(matches)
            if not matches:
                unmatched_tokens.append(raw_names[idx])

    if all(slot_is_full) and len(slot_matches) == 2:
        chosen = [slot_matches[0][0]["id"], slot_matches[1][0]["id"]]
        tier = "high_confidence"
        conf = 0.93 if used_desc else 0.96
        method = "full_names_in_description" if used_desc else "full_names_in_title"
    else:
        c0 = slot_matches[0] or [None]
        c1 = slot_matches[1] or [None]
        scored: list[tuple[int, int, str, str]] = []
        for m0 in c0:
            for m1 in c1:
                s0 = str(m0["id"]) if m0 else ""
                s1 = str(m1["id"]) if m1 else ""
                if s0 and s1 and s0 == s1:
                    continue
                p_weight = ks.partnership_score(s0, s1)
                p_bonus = p_weight * 120
                sc0 = int(m0["score"]) if m0 else 0
                sc1 = int(m1["score"]) if m1 else 0
                scored.append((sc0 + sc1 + p_bonus, p_weight, s0, s1))
        scored.sort(key=lambda x: x[0], reverse=True)
        best_sc, best_pw, best_a, best_b = scored[0] if scored else (0, 0, "", "")
        second_sc = scored[1][0] if len(scored) > 1 else -1

        cat_c0 = [m for m in slot_matches[0] if m.get("in_catalog")]
        cat_c1 = [m for m in slot_matches[1] if m.get("in_catalog")]
        strong_0 = bool(slot_matches[0]) and int(slot_matches[0][0].get("base_score", 0)) >= 80
        strong_1 = bool(slot_matches[1]) and int(slot_matches[1][0].get("base_score", 0)) >= 80

        right_words = effective_names[1].split() if len(effective_names) > 1 else []
        valid_shared_surname = (
            shared_surname_candidate
            and not slot_matches[0]
            and len(right_words) == 2
            and normalize_ascii(right_words[0]) != normalize_ascii(right_words[1])
        )

        if best_a and best_b and best_pw >= 1 and (best_sc - second_sc >= 50):
            chosen = [best_a, best_b]
            tier = "partnership_inferred"
            conf = 0.90
            method = "partnership_graph"
        elif (
            strong_0
            and strong_1
            and (
                (best_a and best_b and len(slot_matches[0]) == 1 and len(slot_matches[1]) == 1)
                or (
                    best_a
                    and best_b
                    and len(cat_c0) == 1
                    and len(cat_c1) == 1
                    and best_a == cat_c0[0]["id"]
                    and best_b == cat_c1[0]["id"]
                )
            )
        ):
            chosen = [best_a, best_b]
            tier = "partnership_inferred"
            conf = 0.80
            method = "unique_first_name_in_archive"
        elif valid_shared_surname:
            surname = right_words[1]
            inferred = f"{effective_names[0]} {surname}"
            s_a = ks.aliases.get(normalize_ascii(inferred)) or slugify_id(inferred, "_")
            ks.register_person(s_a, inferred, source="bootstrap")
            chosen = [s_a, slot_matches[1][0]["id"]]
            unmatched_tokens = []
            tier = "needs_escalation"
            conf = 0.70
            method = "shared_surname_candidate"
        elif best_a or best_b:
            chosen = [s for s in (best_a, best_b) if s]
            tier = "needs_escalation"
            conf = 0.66 if (best_a and best_b) else 0.48
            method = "corpus_partial_match"
        else:
            chosen = []
            tier = "needs_escalation"
            conf = 0.35
            method = "unmatched_first_names"

    new_stubs, typo_warnings = _build_stubs_and_warnings(chosen, effective_names, ks)

    slot_details = [
        {
            "raw_token": raw_names[idx],
            "matched": bool(m_list),
            "options": [
                {
                    "id": m["id"],
                    "title": m["title"],
                    "in_catalog": bool(m.get("in_catalog")),
                    "at_event": bool(m.get("at_event")),
                    "in_series": bool(m.get("in_series")),
                    "match_kind": str(m.get("match_kind") or ""),
                    "clip_count": int(m.get("clip_count") or 0),
                }
                for m in m_list[:8]
            ],
        }
        for idx, m_list in enumerate(slot_matches)
    ]

    prop_status = "complete" if len(chosen) == 2 else ("partial" if len(chosen) == 1 else "unreviewed")
    return {
        "chosen_people": chosen,
        "new_stubs": new_stubs,
        "tier": tier,
        "confidence": conf,
        "method": method,
        "slot_candidates": slot_details,
        "unmatched_tokens": unmatched_tokens,
        "typo_warnings": typo_warnings,
        "proposed_review_status": prop_status,
    }


def resolve_solo_or_multi_tokens(
    raw_names: list[str],
    description: str,
    event_id: str | None,
    ks: KnowledgeStore,
) -> dict[str, Any]:
    """Resolve 1-dancer solo or 3+-dancer named titles against descriptions and the `_people` corpus."""
    partial_tokens = [nm for nm in raw_names if not is_full_person_name_token(nm)]
    desc_map = extract_full_names_from_description(description, partial_tokens)

    effective_names = [
        desc_map[normalize_ascii(nm)] if (not is_full_person_name_token(nm) and normalize_ascii(nm) in desc_map) else nm
        for nm in raw_names
    ]
    used_desc = effective_names != raw_names

    chosen: list[str] = []
    slot_details: list[dict[str, Any]] = []
    unmatched_tokens: list[str] = []
    all_full = True
    all_unique_corpus = True

    for idx, nm in enumerate(effective_names):
        norm = normalize_ascii(nm)
        if is_full_person_name_token(nm):
            slug = ks.aliases.get(norm) or slugify_id(nm, "_")
            ks.register_person(slug, nm, source="bootstrap")
            chosen.append(slug)
            slot_details.append(
                {
                    "raw_token": raw_names[idx],
                    "matched": True,
                    "options": [
                        {
                            "id": slug,
                            "title": ks.people[slug].title if slug in ks.people else nm,
                            "in_catalog": ks.is_in_catalog("people", slug),
                            "at_event": bool(event_id and slug in ks.event_rosters.get(event_id, set())),
                            "in_series": False,
                            "match_kind": "full_name",
                            "clip_count": int(ks.clip_counts.get(slug, 0)),
                        }
                    ],
                }
            )
        else:
            all_full = False
            matches = ks.find_partial_person_matches(nm, event_id=event_id, include_bootstrap=True, limit=8)
            cat_matches = [m for m in matches if m.get("in_catalog")]
            if matches:
                chosen.append(str(matches[0]["id"]))
                if not (len(matches) == 1 or len(cat_matches) == 1):
                    all_unique_corpus = False
            else:
                all_unique_corpus = False
                unmatched_tokens.append(raw_names[idx])
            slot_details.append(
                {
                    "raw_token": raw_names[idx],
                    "matched": bool(matches),
                    "options": [
                        {
                            "id": m["id"],
                            "title": m["title"],
                            "in_catalog": bool(m.get("in_catalog")),
                            "at_event": bool(m.get("at_event")),
                            "in_series": bool(m.get("in_series")),
                            "match_kind": str(m.get("match_kind") or ""),
                            "clip_count": int(m.get("clip_count") or 0),
                        }
                        for m in matches[:8]
                    ],
                }
            )

    if all_full and len(chosen) == len(raw_names):
        tier = "high_confidence"
        conf = 0.92 if used_desc else 0.94
        method = "full_names_in_description" if used_desc else (
            "solo_full_name_in_title" if len(raw_names) == 1 else "multi_full_names_in_title"
        )
    elif len(chosen) == len(raw_names) and all_unique_corpus:
        tier = "partnership_inferred"
        conf = 0.79
        method = "unique_first_name_in_archive"
    elif chosen:
        tier = "needs_escalation"
        conf = 0.65 if len(chosen) == len(raw_names) else 0.48
        method = "corpus_partial_match"
    else:
        tier = "needs_escalation"
        conf = 0.35
        method = "unmatched_first_names"

    new_stubs, typo_warnings = _build_stubs_and_warnings(chosen, effective_names, ks)
    prop_status = (
        "complete"
        if len(chosen) == len(raw_names) and len(chosen) > 0
        else ("partial" if chosen else "unreviewed")
    )
    return {
        "chosen_people": chosen,
        "new_stubs": new_stubs,
        "tier": tier,
        "confidence": conf,
        "method": method,
        "slot_candidates": slot_details,
        "unmatched_tokens": unmatched_tokens,
        "typo_warnings": typo_warnings,
        "proposed_review_status": prop_status,
    }


def _format_candidate_hint(slot_candidates: list[dict[str, Any]]) -> str:
    hint_lines: list[str] = []
    for sc in slot_candidates:
        opts = ", ".join(
            f"{o['title']} ({o['id']}{', at event' if o.get('at_event') else ''})"
            for o in (sc.get("options") or [])[:6]
        )
        if opts:
            hint_lines.append(f"- {sc['raw_token']}: {opts}")
        else:
            hint_lines.append(f"- {sc['raw_token']}: (no existing match in _people corpus)")
    return "\n".join(hint_lines)


def propose_people_for_clip(
    clip_row: dict[str, Any],
    ks: KnowledgeStore,
    *,
    repo_root: Path,
    escalate: str = "none",
    gemini: GeminiValidator | None = None,
    model: str = "gemini-4-hydrogen",
) -> list[ProposalDraft]:
    """Generate People topic proposal(s) for a single clip row."""
    clip_id = clip_row["clip_id"]
    title = clip_row["title"]
    desc = clip_row.get("yt_description") or ""
    ev_id = clip_row.get("event_id")
    parsed = parse_clip_title_structure(title)
    bucket = parsed["bucket"]

    if bucket == "team":
        # Defer team performances (leave untagged & unreviewed rather than proposing None/complete)
        return []

    if bucket not in ("two_dancer", "solo_dancer", "multi_dancer_named"):
        return []

    rung_used = 1
    raw_tokens: list[str] = parsed["raw_names"]
    signals: dict[str, Any] = {"bucket": bucket, "raw_name_tokens": raw_tokens}

    if bucket == "two_dancer":
        res = resolve_couple_tokens(raw_tokens, desc, ev_id, parsed["shared_surname_candidate"], ks)
    else:
        res = resolve_solo_or_multi_tokens(raw_tokens, desc, ev_id, ks)

    chosen = res["chosen_people"]
    new_stubs = res["new_stubs"]
    tier = res["tier"]
    conf = res["confidence"]
    prop_rs = res["proposed_review_status"]
    signals["resolution_method"] = res["method"]
    signals["slot_candidates"] = res["slot_candidates"]
    if res.get("unmatched_tokens"):
        signals["unmatched_tokens"] = res["unmatched_tokens"]
    if res["typo_warnings"]:
        signals["typo_warnings"] = res["typo_warnings"]

    local_vid = resolve_backup_media_path(clip_row.get("local_backup_relpath"), repo_root=repo_root)
    ev_title = (ks.catalog.get("events", {}).get(ev_id or "") or {}).get("title") if ev_id else None

    if gemini is not None:
        if escalate == "decisions" and local_vid and local_vid.is_file() and chosen:
            names = [ks.people[s].title if s in ks.people else s for s in chosen]
            dec = gemini.check_clip_decisions(
                clip_id=clip_id,
                local_video_path=local_vid,
                title=title,
                candidate_names=names,
            )
            rung_used = 2
            signals.update(dec)
            if bucket == "two_dancer" and (dec["p_two_dancer"] < 0.70 or dec["p_names_consistent"] < 0.70):
                tier = "needs_escalation"
                conf = min(conf, 0.55)
            else:
                tier = "gemini_verified"
                conf = round(min(0.99, (conf + dec["p_names_consistent"]) / 2.0), 3)

        elif escalate == "web" and tier != "high_confidence":
            cand_hint = _format_candidate_hint(signals.get("slot_candidates") or [])
            web_res = gemini.lookup_people_via_event_results(
                clip_id=clip_id,
                title=title,
                description=desc,
                event_id=ev_id,
                event_title=ev_title,
                raw_name_tokens=raw_tokens,
                candidate_hint=cand_hint,
                model=model,
            )
            rung_used = 2
            signals["gemini_web_results"] = web_res
            full_w = [clean_candidate_person_name(n) for n in (web_res.get("identified_full_names") or [])]
            full_w = [n for n in full_w if is_full_person_name_token(n)]
            if (
                web_res.get("matched_in_results")
                and len(full_w) == len(raw_tokens)
                and all(_name_matches_raw_token(fn, rt, ks) for fn, rt in zip(full_w, raw_tokens))
            ):
                chosen = []
                for nm in full_w:
                    slug = ks.aliases.get(normalize_ascii(nm)) or slugify_id(nm, "_")
                    ks.register_person(slug, nm, source="bootstrap")
                    chosen.append(slug)
                new_stubs, typo_warnings = _build_stubs_and_warnings(chosen, full_w, ks)
                if typo_warnings:
                    signals["typo_warnings"] = typo_warnings
                signals.pop("unmatched_tokens", None)
                signals["resolution_method"] = "event_competition_results_web"
                tier = "gemini_verified"
                conf = 0.90
                prop_rs = "complete"

        elif escalate == "video" and tier != "high_confidence" and (clip_row.get("youtube_id") or local_vid):
            cand_hint = _format_candidate_hint(signals.get("slot_candidates") or [])
            intro = gemini.inspect_people_intro_video(
                clip_id=clip_id,
                youtube_id=clip_row.get("youtube_id"),
                local_video_path=local_vid,
                title=title,
                description=desc,
                event_id=ev_id,
                event_title=ev_title,
                candidate_hint=cand_hint,
                model=model,
            )
            rung_used = 3
            signals["gemini_intro"] = intro
            full_v = [clean_candidate_person_name(n) for n in (intro.get("identified_full_names") or [])]
            full_v = [n for n in full_v if is_full_person_name_token(n)]
            expected_arr = "solo_dancer" if bucket == "solo_dancer" else "two_dancers"
            if intro.get("dancer_arrangement") in (expected_arr, "two_dancers") and len(full_v) == len(raw_tokens):
                chosen = []
                for nm in full_v:
                    slug = ks.aliases.get(normalize_ascii(nm)) or slugify_id(nm, "_")
                    ks.register_person(slug, nm, source="bootstrap")
                    chosen.append(slug)
                new_stubs, typo_warnings = _build_stubs_and_warnings(chosen, full_v, ks)
                if typo_warnings:
                    signals["typo_warnings"] = typo_warnings
                signals.pop("unmatched_tokens", None)
                signals["resolution_method"] = "gemini_video_and_results"
                tier = "gemini_verified"
                conf = 0.91
                prop_rs = "complete"

    payload: dict[str, Any] = {}
    if chosen:
        payload["global"] = {"people": chosen}
    if new_stubs:
        payload["new_stubs"] = new_stubs
    if prop_rs != "unreviewed":
        payload["review_status"] = {"people": prop_rs}

    return [
        ProposalDraft(
            proposal_key=f"{clip_id}:people:whole",
            clip_id=clip_id,
            topic="people",
            scope_kind="whole_clip",
            tier=tier,
            rung_used=rung_used,
            confidence=conf,
            proposed_payload=payload,
            signals=signals,
            proposed_review_status=prop_rs,
        )
    ]
