"""People topic proposer (title/description parser, cross-archive partnership graph, and Gemini escalation)."""

from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path
import re
from typing import Any

from scripts.tagging.gemini import GeminiValidator
from scripts.tagging.knowledge import KnowledgeStore, normalize_ascii, slugify_id
from scripts.tagging.topics import ProposalDraft

COMPOUND_NON_PERSON_PHRASES = (
    r"mix\s*&\s*match",
    r"jack\s*&\s*jill",
    r"j\s*&\s*j",
    r"solo\s+jazz\s*(?:&|and)\s*charleston",
    r"jazz\s*(?:&|and)\s*charleston",
    r"lindy\s*(?:&|and)\s*charleston",
    r"showcase\s*(?:&|and)\s*pro/?am",
    r"showcase\s*(?:&|and)\s*am(?:ateur)?(?:\s+contests|\s+divisions)?",
    r"am(?:ateur)?(?:\s+contests)?\s*(?:&|and)\s*showcase(?:\s+divisions)?",
    r"teen\s*(?:&|and)\s*masters(?:\s+divisions)?",
    r"lead\s*(?:&|and)\s*follow",
    r"pro\s*(?:&|and)\s*am",
    r"rock\s*(?:&|and)\s*roll",
    r"rhythm\s*(?:&|and)\s*blues",
    r"q\s*&\s*a",
)

TEAM_KEYWORDS_RE = re.compile(
    r"\b(open\s+team|student\s+team|solo\s+team|solo\s+jazz\s+team|jazz\s+team|lindy\s+hop\s+team|"
    r"team\s+finals?|team\s+division|chorus\s+line|troupe)\b"
    r"|(?:[-:]|\s{2,})\s*team\s*(?:[-:]|\s{2,})",
    re.IGNORECASE,
)

MULTI_COUPLE_KEYWORDS_RE = re.compile(
    r"\b(all[- ]?skates?|full\s+contest|complete\s+contest|prelims?|preliminaries|semi[- ]?finals?|"
    r"phrase\s+battle|spotlights?\b|jam\s+circle|awards)\b",
    re.IGNORECASE,
)

EVENT_AND_DIVISION_NOISE_RE = re.compile(
    r"\b(ilhc|alhc|ulhs|njc|camp\s+hollywood(?:\s+xxv)?|national\s+jitterbug\s+championships?|"
    r"winter\s+jump|beantown(?:\s+camp)?|spring\s+lindy\s+weekend|houston\s+lindyfest|"
    r"invitational|all[- ]?star|advanced|open|amateur|am|novice|pro[- ]?am|pro|masters|juniors|leaders?|followers?|"
    r"classic|showcase|strictly|draw|lindy\s+hop|lindy|balboa|bal|shag(?:\s+jam)?|solo\s+jazz|charleston|"
    r"world\s+finals?|finals?|final|division|contest|single\s+angle|no\s+edits|live(?:\s+stream)?)\b",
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
    "archive", "colorized", "scene", "party", "awards", "masters", "juniors", "teen",
    "band", "orchestra", "trio", "quartet", "quintet", "brothers", "sisters",
    "his", "her", "their", "the", "performing", "dancing", "teaching",
}


def _strip_compound_divisions(text: str) -> str:
    out = text
    for pat in COMPOUND_NON_PERSON_PHRASES:
        out = re.sub(pat, " | ", out, flags=re.IGNORECASE)
    return out


def clean_candidate_person_name(raw_chunk: str) -> str:
    s = PAREN_CLEAN_RE.sub(" ", raw_chunk)
    s = re.sub(r"^\s*(?:with|by|feat\.?|featuring)\s+", "", s, flags=re.IGNORECASE)
    s = re.split(
        r"\b(?:at|in\s+the|to\s+the|feat\.?|featuring|with\s+music|performing|dancing|social\s+dancing)\b",
        s,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    # Strip 3+ uppercase acronyms ("SEAJam", "ALHC", "WNH") while keeping 2-letter initials ("AJ", "PJ")
    s = re.sub(r"\b[A-Z]{3,}[A-Za-z0-9]*\b", " ", s)
    s = re.sub(r"\b(19|20)\d{2}\b", " ", s)
    s = s.replace(",", " ").strip(" -–—:|/•\t")
    s = re.sub(r"\s+", " ", s).strip()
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
    """Classify clip title into 'two_dancer', 'solo_dancer', 'multi_couple', 'team', or 'other'."""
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
            left = clean_candidate_person_name(pair_parts[0])
            right = clean_candidate_person_name(pair_parts[1])
            if left and right:
                shared = len(left.split()) == 1 and len(right.split()) == 2
                return {"bucket": "two_dancer", "raw_names": [left, right], "shared_surname_candidate": shared}

    if re.search(r"\b(solo|juniors)\b", raw_title, re.IGNORECASE):
        for seg in segments:
            cand = clean_candidate_person_name(seg)
            if cand and len(cand.split()) >= 2:
                return {"bucket": "solo_dancer", "raw_names": [cand], "shared_surname_candidate": False}

    if re.search(r"\b(finals?|jack\s*&\s*jill|j\s*&\s*j|mix\s*&\s*match|strictly\s+lindy)\b", raw_title, re.IGNORECASE):
        return {"bucket": "multi_couple", "raw_names": [], "shared_surname_candidate": False}

    return {"bucket": "other", "raw_names": [], "shared_surname_candidate": False}


def extract_full_names_from_description(description: str, first_names: list[str]) -> dict[str, str]:
    if not description or not first_names:
        return {}
    found: dict[str, str] = {}
    lines = [ln.strip() for ln in description.splitlines() if ln.strip()]
    for first_raw in first_names:
        fn_norm = normalize_ascii(first_raw)
        if not fn_norm:
            continue
        for ln in lines:
            for m in re.finditer(r"\b([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'.-]+(?:\s+[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'.-]+){1,2})\b", ln):
                cand = clean_candidate_person_name(m.group(1).strip())
                if not cand:
                    continue
                toks = normalize_ascii(cand).split()
                if toks and toks[0] == fn_norm and len(toks) >= 2:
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
        if parsed["bucket"] not in ("two_dancer", "solo_dancer"):
            continue
        slugs: list[str] = []
        for raw_nm in parsed["raw_names"]:
            words = [w for w in raw_nm.split() if normalize_ascii(w) not in NAME_SUFFIXES]
            if len(words) >= 2:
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


def resolve_couple_tokens(
    raw_names: list[str],
    description: str,
    event_id: str | None,
    shared_surname_candidate: bool,
    ks: KnowledgeStore,
) -> dict[str, Any]:
    single_firsts = [nm for nm in raw_names if len(nm.split()) == 1]
    desc_map = extract_full_names_from_description(description, single_firsts)

    effective_names: list[str] = []
    used_desc = False
    for nm in raw_names:
        if len(nm.split()) == 1 and normalize_ascii(nm) in desc_map:
            effective_names.append(desc_map[normalize_ascii(nm)])
            used_desc = True
        else:
            effective_names.append(nm)

    slot_cands: list[list[str]] = []
    slot_is_full: list[bool] = []
    for nm in effective_names:
        norm = normalize_ascii(nm)
        words = [w for w in norm.split() if w not in NAME_SUFFIXES]
        if len(words) >= 2:
            slot_is_full.append(True)
            slug = ks.aliases.get(norm) or slugify_id(nm, "_")
            ks.register_person(slug, nm, source="bootstrap")
            slot_cands.append([slug])
        else:
            slot_is_full.append(False)
            fn = words[0] if words else ""
            slot_cands.append(list(ks.by_first_name.get(fn, [])))

    if all(slot_is_full) and len(slot_cands) == 2:
        chosen = [slot_cands[0][0], slot_cands[1][0]]
        tier = "high_confidence"
        conf = 0.93 if used_desc else 0.96
        method = "full_names_in_description" if used_desc else "full_names_in_title"
    else:
        c0 = slot_cands[0] or [""]
        c1 = slot_cands[1] or [""]
        scored: list[tuple[int, str, str]] = []
        for s0 in c0:
            for s1 in c1:
                if s0 and s1 and s0 == s1:
                    continue
                p_score = ks.partnership_score(s0, s1) * 100
                ev_b = 0
                if event_id:
                    if s0 in ks.event_rosters.get(event_id, set()):
                        ev_b += 15
                    if s1 in ks.event_rosters.get(event_id, set()):
                        ev_b += 15
                cat_b = (10 if ks.is_in_catalog("people", s0) else 0) + (10 if ks.is_in_catalog("people", s1) else 0)
                scored.append((p_score + ev_b + cat_b, s0, s1))
        scored.sort(key=lambda x: x[0], reverse=True)
        best_sc, best_a, best_b = scored[0] if scored else (0, "", "")
        second_sc = scored[1][0] if len(scored) > 1 else -1

        if best_a and best_b and best_sc >= 100 and (best_sc - second_sc >= 50):
            chosen = [best_a, best_b]
            tier = "partnership_inferred"
            conf = 0.89
            method = "partnership_graph"
        elif best_a and best_b and len(slot_cands[0]) == 1 and len(slot_cands[1]) == 1:
            chosen = [best_a, best_b]
            tier = "partnership_inferred"
            conf = 0.78
            method = "unique_first_name_in_archive"
        elif shared_surname_candidate and len(effective_names[1].split()) == 2:
            surname = effective_names[1].split()[1]
            inferred = f"{effective_names[0]} {surname}"
            s_a = ks.aliases.get(normalize_ascii(inferred)) or slugify_id(inferred, "_")
            ks.register_person(s_a, inferred, source="bootstrap")
            chosen = [s_a, slot_cands[1][0]]
            tier = "needs_escalation"
            conf = 0.70
            method = "shared_surname_candidate"
        else:
            chosen = [s for s in (best_a, best_b) if s]
            tier = "needs_escalation"
            conf = 0.45
            method = "ambiguous_first_names"

    new_stubs: list[dict[str, str]] = []
    typo_warnings: list[dict[str, str]] = []
    for idx, slug in enumerate(chosen):
        if not slug:
            continue
        disp = ks.people[slug].title if slug in ks.people else effective_names[idx]
        if not ks.is_in_catalog("people", slug):
            new_stubs.append({"collection": "people", "id": slug, "title": disp})
            warn = find_fuzzy_typo_warning(slug, disp, ks)
            if warn:
                warn["proposed_slug"] = slug
                warn["proposed_title"] = disp
                typo_warnings.append(warn)

    slot_details = [
        {
            "raw_token": raw_names[idx],
            "options": [
                {
                    "id": s,
                    "title": ks.people[s].title if s in ks.people else s,
                    "in_catalog": ks.is_in_catalog("people", s),
                }
                for s in c_list[:8]
            ],
        }
        for idx, c_list in enumerate(slot_cands)
    ]

    prop_status = "complete" if len(chosen) == 2 else ("partial" if len(chosen) == 1 else "unreviewed")
    return {
        "chosen_people": chosen,
        "new_stubs": new_stubs,
        "tier": tier,
        "confidence": conf,
        "method": method,
        "slot_candidates": slot_details,
        "typo_warnings": typo_warnings,
        "proposed_review_status": prop_status,
    }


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
        return [
            ProposalDraft(
                proposal_key=f"{clip_id}:people:whole",
                clip_id=clip_id,
                topic="people",
                scope_kind="verify_empty",
                tier="high_confidence",
                rung_used=1,
                confidence=0.92,
                proposed_payload={"review_status": {"people": "complete"}},
                signals={"bucket": "team", "resolution_method": "team_division_no_individual_tags"},
                proposed_review_status="complete",
            )
        ]

    if bucket not in ("two_dancer", "solo_dancer"):
        return []

    rung_used = 1
    signals: dict[str, Any] = {"bucket": bucket, "raw_name_tokens": parsed["raw_names"]}

    if bucket == "two_dancer":
        res = resolve_couple_tokens(parsed["raw_names"], desc, ev_id, parsed["shared_surname_candidate"], ks)
        chosen = res["chosen_people"]
        new_stubs = res["new_stubs"]
        tier = res["tier"]
        conf = res["confidence"]
        prop_rs = res["proposed_review_status"]
        signals["resolution_method"] = res["method"]
        signals["slot_candidates"] = res["slot_candidates"]
        if res["typo_warnings"]:
            signals["typo_warnings"] = res["typo_warnings"]
    else:
        raw_solo = parsed["raw_names"][0]
        slug = ks.aliases.get(normalize_ascii(raw_solo)) or slugify_id(raw_solo, "_")
        ks.register_person(slug, raw_solo, source="bootstrap")
        chosen = [slug]
        new_stubs = (
            []
            if ks.is_in_catalog("people", slug)
            else [{"collection": "people", "id": slug, "title": ks.people[slug].title}]
        )
        tier = "high_confidence"
        conf = 0.94
        prop_rs = "complete"
        signals["resolution_method"] = "solo_full_name_in_title"
        signals["slot_candidates"] = [{"raw_token": raw_solo, "options": [{"id": slug, "title": raw_solo}]}]

    local_vid = (repo_root / clip_row["local_backup_relpath"]) if clip_row.get("local_backup_relpath") else None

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

        elif escalate == "video" and tier == "needs_escalation" and (clip_row.get("youtube_id") or local_vid):
            hint_lines = []
            for sc in signals.get("slot_candidates") or []:
                opts = ", ".join(f"{o['title']} ({o['id']})" for o in sc.get("options") or [])
                if opts:
                    hint_lines.append(f"- {sc['raw_token']}: {opts}")
            intro = gemini.inspect_people_intro_video(
                clip_id=clip_id,
                youtube_id=clip_row.get("youtube_id"),
                local_video_path=local_vid,
                title=title,
                description=desc,
                event_id=ev_id,
                candidate_hint="\n".join(hint_lines),
                model=model,
            )
            rung_used = 3
            signals["gemini_intro"] = intro
            full_v = [clean_candidate_person_name(n) for n in (intro.get("identified_full_names") or [])]
            full_v = [n for n in full_v if len(n.split()) >= 2]
            if intro.get("dancer_arrangement") == "two_dancers" and len(full_v) == 2:
                chosen, new_stubs = [], []
                for nm in full_v:
                    slug = ks.aliases.get(normalize_ascii(nm)) or slugify_id(nm, "_")
                    ks.register_person(slug, nm, source="bootstrap")
                    chosen.append(slug)
                    if not ks.is_in_catalog("people", slug):
                        new_stubs.append({"collection": "people", "id": slug, "title": ks.people[slug].title})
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
