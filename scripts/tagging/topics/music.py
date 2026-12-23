"""Combined Song + Band `music` topic proposer (clip-by-clip iteration across whole-clip & multi-segment detections)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from scripts.tagging import REPO_ROOT
from scripts.tagging.gemini import GeminiValidator
from scripts.tagging.knowledge import KnowledgeStore, load_frontmatter, normalize_ascii, slugify_id
from scripts.tagging.topics import ProposalDraft, format_mmss

_YT_MUSIC_HEADER_RE = re.compile(r"^\s*music\s+in\s+this\s+video\s*$", re.IGNORECASE)
_YT_MUSIC_SIMPLE_HEADER_RE = re.compile(r"^\s*music\s*$", re.IGNORECASE)
_YT_BOILERPLATE_RE = re.compile(
    r"^\s*(?:learn\s+more|listen\s+ad[- ]?free.*|show\s+more|show\s+less)\s*$",
    re.IGNORECASE,
)
_YT_FIELD_STOP_RE = re.compile(r"^\s*(?:album|writers?|licensed\s+to\s+youtube\s+by)\s*$", re.IGNORECASE)

_SONG_COLON_RE = re.compile(r"^\s*(?:song|tune|track)\s*:\s*(.+)$", re.IGNORECASE)
_ARTIST_COLON_RE = re.compile(r"^\s*(?:artist|band|orchestra)\s*:\s*(.+)$", re.IGNORECASE)
_MUSIC_COLON_RE = re.compile(r"^\s*music\s*:\s*(.+)$", re.IGNORECASE)
_MUSIC_BY_RE = re.compile(
    r"(?:^|[.!?;\n]\s*)(?:live\s+)?(?:music|performed|played)\s+by\s*:?\s*([^.!?\n;]+)",
    re.IGNORECASE,
)
_NOISE_VALUE_RE = re.compile(
    r"^(?:none|n/?a|unknown|tbd|various|na|-+)$",
    re.IGNORECASE,
)


def _clean_music_value(raw: str) -> str:
    val = str(raw or "").strip().strip("\"'“”‘’")
    val = re.sub(r"\s+", " ", val).strip()
    if not val or _NOISE_VALUE_RE.match(val):
        return ""
    if val.lower().startswith(("http://", "https://", "www.")):
        return ""
    return val


def _split_song_and_band(val: str) -> tuple[str, str]:
    """Split `<Song> by <Band>` or `<Song> - <Band>` credits cleanly."""
    m_by = re.match(r"^(.+?)\s+by\s+(.+)$", val, re.IGNORECASE)
    if m_by:
        return _clean_music_value(m_by.group(1)), _clean_music_value(m_by.group(2))
    for sep in (" — ", " – ", " - "):
        if sep in val:
            left, right = val.split(sep, 1)
            l_clean = _clean_music_value(left)
            r_clean = _clean_music_value(right)
            if l_clean and r_clean:
                return l_clean, r_clean
    return _clean_music_value(val), ""


def parse_yt_music_metadata(description: str) -> list[dict[str, str]]:
    """
    Deterministic, zero-token extraction of Song/Band pairs from cached YouTube descriptions.
    Handles YouTube auto-generated 'Music in this video' blocks as well as explicit credit lines.
    """
    if not description or not description.strip():
        return []

    lines = [ln.strip() for ln in description.splitlines()]
    entries: list[dict[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def _add_pair(song: str, band: str) -> None:
        s_clean = _clean_music_value(song)
        b_clean = _clean_music_value(band)
        if not s_clean and not b_clean:
            return
        key = (normalize_ascii(s_clean), normalize_ascii(b_clean))
        if key not in seen_pairs:
            seen_pairs.add(key)
            entries.append({"song_title": s_clean, "band_name": b_clean})

    # Pass 1: YouTube auto-generated "Music in this video" block
    in_yt_block = False
    expect_field: str | None = None
    cur_song = ""
    cur_band = ""

    def _flush_yt() -> None:
        nonlocal cur_song, cur_band
        if cur_song or cur_band:
            _add_pair(cur_song, cur_band)
            cur_song = ""
            cur_band = ""

    for idx, line in enumerate(lines):
        if not line:
            if expect_field == "skip":
                expect_field = None
            continue
        low = line.lower()

        if _YT_MUSIC_HEADER_RE.match(line):
            _flush_yt()
            in_yt_block = True
            expect_field = None
            continue
        if not in_yt_block and _YT_MUSIC_SIMPLE_HEADER_RE.match(line):
            lookahead = [l.lower() for l in lines[idx + 1 : idx + 5] if l]
            if any(la in ("song", "learn more") or la.startswith("song:") for la in lookahead):
                _flush_yt()
                in_yt_block = True
                expect_field = None
                continue

        if in_yt_block:
            if _YT_BOILERPLATE_RE.match(line):
                continue
            if low == "song":
                _flush_yt()
                expect_field = "song"
                continue
            if low == "artist":
                expect_field = "artist"
                continue
            if _YT_FIELD_STOP_RE.match(line):
                expect_field = "skip"
                continue
            m_sc = _SONG_COLON_RE.match(line)
            if m_sc:
                _flush_yt()
                s_val, b_val = _split_song_and_band(m_sc.group(1))
                cur_song = s_val
                if b_val:
                    cur_band = b_val
                expect_field = None
                continue
            m_ac = _ARTIST_COLON_RE.match(line)
            if m_ac:
                cur_band = _clean_music_value(m_ac.group(1))
                expect_field = None
                continue
            if expect_field == "song":
                cur_song = _clean_music_value(line)
                expect_field = None
                continue
            if expect_field == "artist":
                cur_band = _clean_music_value(line)
                expect_field = None
                continue
            if expect_field == "skip":
                continue

    _flush_yt()

    # Pass 2: Explicit credit lines outside / alongside auto blocks
    pending_song = ""
    pending_band = ""
    for line in lines:
        if not line:
            if pending_song or pending_band:
                _add_pair(pending_song, pending_band)
                pending_song = ""
                pending_band = ""
            continue

        m_song = _SONG_COLON_RE.match(line)
        if m_song:
            s_val, b_val = _split_song_and_band(m_song.group(1))
            if b_val:
                if pending_song or pending_band:
                    _add_pair(pending_song, pending_band)
                    pending_song = ""
                    pending_band = ""
                _add_pair(s_val, b_val)
            elif pending_band and not pending_song:
                _add_pair(s_val, pending_band)
                pending_band = ""
            else:
                if pending_song:
                    _add_pair(pending_song, "")
                pending_song = s_val
            continue

        m_art = _ARTIST_COLON_RE.match(line)
        if m_art:
            b_val = _clean_music_value(m_art.group(1))
            if pending_song:
                _add_pair(pending_song, b_val)
                pending_song = ""
            else:
                if pending_band:
                    _add_pair("", pending_band)
                pending_band = b_val
            continue

        m_mus = _MUSIC_COLON_RE.match(line)
        if m_mus:
            if pending_song or pending_band:
                _add_pair(pending_song, pending_band)
                pending_song = ""
                pending_band = ""
            s_val, b_val = _split_song_and_band(m_mus.group(1))
            _add_pair(s_val, b_val)
            continue

        m_by = _MUSIC_BY_RE.search(line)
        if m_by:
            b_val = _clean_music_value(m_by.group(1))
            if b_val:
                if pending_song:
                    _add_pair(pending_song, b_val)
                    pending_song = ""
                else:
                    if pending_band:
                        _add_pair("", pending_band)
                    pending_band = b_val
                continue

        if pending_song or pending_band:
            _add_pair(pending_song, pending_band)
            pending_song = ""
            pending_band = ""

    if pending_song or pending_band:
        _add_pair(pending_song, pending_band)

    return entries


def _parse_clip_time_sec(val: Any) -> float | None:
    """Parse frontmatter `start_time` / `end_time` (`'1:30'`, `'90s'`, or number) to float seconds."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        fval = float(val)
        return fval if fval >= 0 else None
    s = str(val).strip()
    if not s:
        return None
    if s.lower().endswith("s") and s[:-1].replace(".", "", 1).isdigit():
        fval = float(s[:-1])
        return fval if fval >= 0 else None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    if ":" in s:
        parts = s.split(":")
        if len(parts) not in (2, 3) or not all(re.fullmatch(r"\d+(?:\.\d+)?", p) for p in parts):
            return None
        if len(parts) == 2:
            return float(parts[0]) * 60.0 + float(parts[1])
        return float(parts[0]) * 3600.0 + float(parts[1]) * 60.0 + float(parts[2])
    return None


def _resolve_music_entity(
    col: str,
    raw_name: str,
    matched_id: str,
    ks: KnowledgeStore,
) -> tuple[str, str, bool]:
    """Resolve a song (`col='songs'`) or band (`col='bands'`) to `(slug, display_title, in_catalog)`."""
    raw_clean = _clean_music_value(raw_name)
    m_slug = slugify_id(str(matched_id or "").strip(), "_")
    if m_slug and ks.is_in_catalog(col, m_slug):
        return m_slug, ks.music_display_title(col, m_slug, raw_clean), True
    if raw_clean:
        alias_slug = ks.resolve_music_alias(col, raw_clean)
        if alias_slug:
            in_cat = ks.is_in_catalog(col, alias_slug)
            return alias_slug, ks.music_display_title(col, alias_slug, raw_clean), in_cat
        gen_slug = slugify_id(raw_clean, "_")
        if gen_slug:
            in_cat = ks.is_in_catalog(col, gen_slug)
            disp = ks.music_display_title(col, gen_slug, raw_clean) if in_cat else raw_clean
            return gen_slug, disp, in_cat
    return "", "", False


def _build_band_candidates(
    *,
    band_slug: str,
    band_disp: str,
    band_conf: float,
    band_in_cat: bool,
    band_staged: bool,
    band_alternatives: list[str],
    ks: KnowledgeStore,
) -> list[dict[str, Any]]:
    cands: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not band_staged and band_slug and band_conf > 0.0:
        seen.add(band_slug)
        cands.append(
            {
                "id": band_slug,
                "title": band_disp or band_slug,
                "confidence": round(band_conf, 3),
                "in_catalog": band_in_cat,
            }
        )
    if not band_staged:
        for alt in band_alternatives:
            a_slug, a_disp, a_in_cat = _resolve_music_entity("bands", alt, alt, ks)
            if not a_slug or a_slug in seen:
                continue
            seen.add(a_slug)
            cands.append(
                {
                    "id": a_slug,
                    "title": a_disp or alt,
                    "confidence": 0.0,
                    "in_catalog": a_in_cat,
                }
            )
    return cands


def propose_music_for_clip(
    clip_row: dict[str, Any],
    ks: KnowledgeStore,
    *,
    repo_root: Path = REPO_ROOT,
    escalate: str = "none",
    gemini: GeminiValidator | None = None,
    model: str = "gemini-4-hydrogen",
) -> list[ProposalDraft]:
    """
    Generate a single combined Song + Band (`topic='music'`) proposal per clip (`proposal_key = f'{clip_id}:music'`):
    - Rung 1 (`escalate == 'none'`): plans to iterate through all playable clips, auto-filling single-song
      YouTube description metadata (`whole_clip`) and queueing remaining clips (`needs_escalation`) for
      Gemini video detection or manual review.
    - Rung 3 (`escalate == 'video'`): single-pass `gemini-4-hydrogen` audio + 0.2 fps frames + Google Search,
      producing either `whole_clip` (`global.song` / `global.band`), `multi_segment` (`segments[*].song` /
      `segments[*].band` together on one clip card), or `verify_empty` (`review_status.music: complete`).
    """
    clip_id = clip_row["clip_id"]
    proposal_key = f"{clip_id}:music"
    title = clip_row["title"]
    desc = clip_row.get("yt_description") or ""

    yt_id = clip_row.get("youtube_id")
    local_vid = (repo_root / clip_row["local_backup_relpath"]) if clip_row.get("local_backup_relpath") else None
    has_local = bool(local_vid and local_vid.is_file())

    # 1. Rung 1: deterministic YouTube description parsing + full-archive clip-by-clip queue seeding
    yt_entries = parse_yt_music_metadata(desc)
    if escalate != "video":
        raw_tokens: list[str] = []
        for ent in yt_entries:
            if ent.get("song_title"):
                raw_tokens.append(f"songs:{ent['song_title']}")
            if ent.get("band_name"):
                raw_tokens.append(f"bands:{ent['band_name']}")

        if len(yt_entries) == 1:
            s_raw = yt_entries[0].get("song_title") or ""
            b_raw = yt_entries[0].get("band_name") or ""
            s_slug, s_disp, s_cat = _resolve_music_entity("songs", s_raw, "", ks) if s_raw else ("", "", False)
            b_slug, b_disp, b_cat = _resolve_music_entity("bands", b_raw, "", ks) if b_raw else ("", "", False)

            global_blk: dict[str, str] = {}
            new_stubs: list[dict[str, str]] = []
            if s_slug:
                global_blk["song"] = s_slug
                if not s_cat:
                    new_stubs.append({"collection": "songs", "id": s_slug, "title": s_disp})
            if b_slug:
                global_blk["band"] = b_slug
                if not b_cat:
                    new_stubs.append({"collection": "bands", "id": b_slug, "title": b_disp})

            if global_blk:
                has_song = bool(s_slug)
                proposed_rs = "complete" if has_song else "partial"
                payload: dict[str, Any] = {
                    "global": global_blk,
                    "review_status": {"music": proposed_rs},
                }
                if new_stubs:
                    payload["new_stubs"] = new_stubs
                return [
                    ProposalDraft(
                        proposal_key=proposal_key,
                        clip_id=clip_id,
                        topic="music",
                        scope_kind="whole_clip",
                        tier="high_confidence" if has_song else "needs_escalation",
                        rung_used=1,
                        confidence=0.90 if has_song else 0.55,
                        proposed_payload=payload,
                        signals={
                            "resolution_method": "yt_description_music",
                            "raw_name_tokens": raw_tokens,
                            "yt_music_hints": yt_entries,
                        },
                        proposed_review_status=proposed_rs,
                    )
                ]

        if len(yt_entries) >= 2:
            return [
                ProposalDraft(
                    proposal_key=proposal_key,
                    clip_id=clip_id,
                    topic="music",
                    scope_kind="whole_clip",
                    tier="needs_escalation",
                    rung_used=1,
                    confidence=0.45,
                    proposed_payload={},
                    signals={
                        "resolution_method": "yt_description_multi_song_hint",
                        "raw_name_tokens": raw_tokens,
                        "yt_music_hints": yt_entries,
                    },
                    proposed_review_status="unreviewed",
                )
            ]

        # No description hints: queue every playable video clip so the review workflow iterates across all clips
        if not yt_id and not has_local:
            return []
        return [
            ProposalDraft(
                proposal_key=proposal_key,
                clip_id=clip_id,
                topic="music",
                scope_kind="whole_clip",
                tier="needs_escalation",
                rung_used=1,
                confidence=0.0,
                proposed_payload={},
                signals={"resolution_method": "queued_for_music_detection"},
                proposed_review_status="unreviewed",
            )
        ]

    # 2. Rung 3: Instagram-only / No-Video Guard
    if not yt_id and not has_local:
        return []

    if gemini is None:
        raise ValueError("GeminiValidator is required for --escalate video.")

    # 3. Optional frontmatter start_time / end_time bounds
    start_sec: float | None = None
    end_sec: float | None = None
    rel_clip_path = clip_row.get("clip_path")
    if rel_clip_path:
        clip_md = repo_root / str(rel_clip_path)
        if clip_md.is_file():
            fm, _ = load_frontmatter(clip_md)
            start_sec = _parse_clip_time_sec(fm.get("start_time"))
            end_sec = _parse_clip_time_sec(fm.get("end_time"))
    if start_sec == 0 and end_sec is None:
        start_sec = None

    songs_cat_json = json.dumps(
        [{"id": k, "title": v["title"]} for k, v in sorted((ks.catalog.get("songs") or {}).items())],
        ensure_ascii=False,
    )
    bands_cat_json = json.dumps(
        [{"id": k, "title": v["title"]} for k, v in sorted((ks.catalog.get("bands") or {}).items())],
        ensure_ascii=False,
    )

    res = gemini.recognize_music_in_video(
        clip_id=clip_id,
        youtube_id=yt_id,
        local_video_path=local_vid,
        title=title,
        description=desc,
        event_id=clip_row.get("event_id"),
        songs_catalog_json=songs_cat_json,
        bands_catalog_json=bands_cat_json,
        start_sec=start_sec,
        end_sec=end_sec,
        model=model,
    )

    has_music = bool(res.get("has_music"))
    detections = [d for d in (res.get("detections") or []) if isinstance(d, dict)]
    source_url = str(res.get("source_url") or "")
    evidence = str(res.get("evidence") or "")

    # Pure non-music / spoken interview
    if not has_music and not detections:
        return [
            ProposalDraft(
                proposal_key=proposal_key,
                clip_id=clip_id,
                topic="music",
                scope_kind="verify_empty",
                tier="gemini_verified",
                rung_used=3,
                confidence=0.90,
                proposed_payload={"review_status": {"music": "complete"}},
                signals={
                    "resolution_method": "gemini_music_video",
                    "source_url": source_url,
                    "evidence": evidence,
                },
                proposed_review_status="complete",
            )
        ]

    # Filter detections that have at least one valid song/band title or catalog slug
    valid_dets = [
        d
        for d in detections
        if _clean_music_value(d.get("song_title") or "")
        or _clean_music_value(d.get("band_name") or "")
        or slugify_id(str(d.get("matched_song_id") or ""), "_") in (ks.catalog.get("songs") or {})
        or slugify_id(str(d.get("matched_band_id") or ""), "_") in (ks.catalog.get("bands") or {})
    ]

    if not valid_dets:
        first_det = detections[0] if detections else {}
        return [
            ProposalDraft(
                proposal_key=proposal_key,
                clip_id=clip_id,
                topic="music",
                scope_kind="whole_clip",
                tier="needs_escalation",
                rung_used=3,
                confidence=0.35,
                proposed_payload={},
                signals={
                    "resolution_method": "gemini_music_video",
                    "performance_type": str(first_det.get("performance_type") or "unknown"),
                    "song_confidence": float(first_det.get("song_confidence") or 0.0),
                    "band_confidence": float(first_det.get("band_confidence") or 0.0),
                    "song_alternatives": list(first_det.get("song_alternatives") or []),
                    "band_alternatives": list(first_det.get("band_alternatives") or []),
                    "band_candidates": [],
                    "heard_lyrics_or_mc": str(first_det.get("heard_lyrics_or_mc") or ""),
                    "arrangement_cue": str(first_det.get("arrangement_cue") or ""),
                    "source_url": source_url,
                    "evidence": evidence,
                    "raw_name_tokens": [],
                },
                proposed_review_status="unreviewed",
            )
        ]

    is_multi = len(valid_dets) > 1 or (bool(res.get("is_multi_song")) and float(valid_dets[0].get("end_sec") or 0.0) > 0.0)
    if len(valid_dets) == 1 and not is_multi:
        return [
            _build_whole_clip_music_draft(
                clip_id=clip_id,
                det=valid_dets[0],
                source_url=source_url,
                evidence=evidence,
                ks=ks,
            )
        ]

    return [
        _build_multi_segment_music_draft(
            clip_id=clip_id,
            valid_dets=valid_dets,
            source_url=source_url,
            evidence=evidence,
            ks=ks,
        )
    ]


def _resolve_single_detection(det: dict[str, Any], ks: KnowledgeStore) -> dict[str, Any]:
    song_title = _clean_music_value(det.get("song_title") or "")
    matched_song_id = str(det.get("matched_song_id") or "")
    song_conf = float(det.get("song_confidence") or 0.0)
    song_alts = [str(x).strip() for x in (det.get("song_alternatives") or []) if str(x).strip()]

    band_name = _clean_music_value(det.get("band_name") or "")
    matched_band_id = str(det.get("matched_band_id") or "")
    band_conf = float(det.get("band_confidence") or 0.0)
    band_alts = [str(x).strip() for x in (det.get("band_alternatives") or []) if str(x).strip()]

    s_slug, s_disp, s_in_cat = _resolve_music_entity("songs", song_title, matched_song_id, ks)
    b_slug, b_disp, b_in_cat = _resolve_music_entity("bands", band_name, matched_band_id, ks)

    song_staged = bool(s_slug) and song_conf >= 0.55
    band_staged = bool(b_slug) and band_conf >= 0.65

    band_candidates = _build_band_candidates(
        band_slug=b_slug,
        band_disp=b_disp,
        band_conf=band_conf,
        band_in_cat=b_in_cat,
        band_staged=band_staged,
        band_alternatives=band_alts,
        ks=ks,
    )

    stubs: list[dict[str, str]] = []
    if song_staged and not s_in_cat:
        stubs.append({"collection": "songs", "id": s_slug, "title": s_disp or song_title or s_slug})
    if band_staged and not b_in_cat:
        stubs.append({"collection": "bands", "id": b_slug, "title": b_disp or band_name or b_slug})

    raw_tokens: list[str] = []
    if song_title:
        raw_tokens.append(f"songs:{song_title}")
    if band_name:
        raw_tokens.append(f"bands:{band_name}")

    is_high_conf = bool(song_staged and song_conf >= 0.82 and (not band_staged or band_conf >= 0.78))
    return {
        "song_title": song_title,
        "song_slug": s_slug,
        "song_disp": s_disp,
        "song_conf": song_conf,
        "song_alts": song_alts,
        "song_staged": song_staged,
        "band_name": band_name,
        "band_slug": b_slug,
        "band_disp": b_disp,
        "band_conf": band_conf,
        "band_alts": band_alts,
        "band_staged": band_staged,
        "band_candidates": band_candidates,
        "stubs": stubs,
        "raw_tokens": raw_tokens,
        "is_high_conf": is_high_conf,
        "performance_type": str(det.get("performance_type") or "unknown"),
        "heard_lyrics_or_mc": str(det.get("heard_lyrics_or_mc") or ""),
        "arrangement_cue": str(det.get("arrangement_cue") or ""),
        "start_sec": max(0.0, float(det.get("start_sec") or 0.0)),
        "end_sec": float(det.get("end_sec") or 0.0),
    }


def _build_whole_clip_music_draft(
    *,
    clip_id: str,
    det: dict[str, Any],
    source_url: str,
    evidence: str,
    ks: KnowledgeStore,
) -> ProposalDraft:
    info = _resolve_single_detection(det, ks)
    tier = "gemini_verified" if info["is_high_conf"] else "needs_escalation"
    proposed_rs = "complete" if info["song_staged"] else ("partial" if info["band_staged"] else "unreviewed")

    g_blk: dict[str, str] = {}
    if info["song_staged"]:
        g_blk["song"] = info["song_slug"]
    if info["band_staged"]:
        g_blk["band"] = info["band_slug"]

    payload: dict[str, Any] = {}
    if g_blk:
        payload["global"] = g_blk
    if info["stubs"]:
        payload["new_stubs"] = info["stubs"]
    if proposed_rs != "unreviewed":
        payload["review_status"] = {"music": proposed_rs}

    signals = {
        "resolution_method": "gemini_music_video",
        "performance_type": info["performance_type"],
        "song_confidence": round(info["song_conf"], 4),
        "band_confidence": round(info["band_conf"], 4),
        "song_alternatives": info["song_alts"],
        "band_alternatives": info["band_alts"],
        "band_candidates": info["band_candidates"],
        "heard_lyrics_or_mc": info["heard_lyrics_or_mc"],
        "arrangement_cue": info["arrangement_cue"],
        "source_url": source_url,
        "evidence": evidence,
        "raw_name_tokens": info["raw_tokens"],
    }

    return ProposalDraft(
        proposal_key=f"{clip_id}:music",
        clip_id=clip_id,
        topic="music",
        scope_kind="whole_clip",
        tier=tier,
        rung_used=3,
        confidence=round(info["song_conf"] if info["song_staged"] else max(info["song_conf"], info["band_conf"]), 4),
        proposed_payload=payload,
        signals=signals,
        proposed_review_status=proposed_rs,
    )


def _build_multi_segment_music_draft(
    *,
    clip_id: str,
    valid_dets: list[dict[str, Any]],
    source_url: str,
    evidence: str,
    ks: KnowledgeStore,
) -> ProposalDraft:
    resolved_list = [_resolve_single_detection(det, ks) for det in valid_dets]
    resolved_list.sort(key=lambda item: item["start_sec"])

    segments: list[dict[str, Any]] = []
    seen_seg_ids: set[str] = set()
    new_stubs: list[dict[str, str]] = []
    seen_stubs: set[tuple[str, str]] = set()
    raw_tokens: list[str] = []
    seg_signals: list[dict[str, Any]] = []
    conf_scores: list[float] = []
    first_st: float | None = None
    first_et: float | None = None

    for idx, info in enumerate(resolved_list, 1):
        st_s = info["start_sec"]
        et_s = max(st_s + 2.0, info["end_sec"])
        if first_st is None:
            first_st = round(st_s, 1)
            first_et = round(et_s, 1)

        raw_tokens.extend(info["raw_tokens"])
        conf_scores.append(info["song_conf"] if info["song_staged"] else max(info["song_conf"], info["band_conf"]))

        seg_signals.append(
            {
                "start_time": format_mmss(st_s),
                "end_time": format_mmss(et_s),
                "song_title": info["song_title"],
                "song_slug": info["song_slug"] if info["song_staged"] else "",
                "song_confidence": round(info["song_conf"], 4),
                "song_alternatives": info["song_alts"],
                "band_name": info["band_name"],
                "band_slug": info["band_slug"] if info["band_staged"] else "",
                "band_confidence": round(info["band_conf"], 4),
                "band_alternatives": info["band_alts"],
                "band_candidates": info["band_candidates"],
                "performance_type": info["performance_type"],
                "heard_lyrics_or_mc": info["heard_lyrics_or_mc"],
                "arrangement_cue": info["arrangement_cue"],
            }
        )

        if not info["song_staged"] and not info["band_staged"]:
            continue

        base_sid = slugify_id(f"{info['song_slug'] or info['band_slug'] or 'music'}_{idx}", "_") or f"music_{idx}"
        sid = base_sid
        seq = 2
        while sid in seen_seg_ids:
            sid = f"{base_sid}_{seq}"
            seq += 1
        seen_seg_ids.add(sid)

        seg_obj: dict[str, Any] = {
            "id": sid,
            "start_time": format_mmss(st_s),
            "end_time": format_mmss(et_s),
        }
        if info["song_staged"]:
            seg_obj["song"] = info["song_slug"]
        if info["band_staged"]:
            seg_obj["band"] = info["band_slug"]
        segments.append(seg_obj)

        for st in info["stubs"]:
            s_key = (st["collection"], st["id"])
            if s_key not in seen_stubs:
                seen_stubs.add(s_key)
                new_stubs.append(st)

    all_staged_with_song = len(segments) == len(resolved_list) and all(bool(s.get("song")) for s in segments)
    all_high_conf = all_staged_with_song and all(info["is_high_conf"] for info in resolved_list)
    tier = "gemini_verified" if all_high_conf else "needs_escalation"
    proposed_rs = "complete" if all_staged_with_song else ("partial" if segments else "unreviewed")

    payload: dict[str, Any] = {}
    if segments:
        payload["segments"] = segments
    if new_stubs:
        payload["new_stubs"] = new_stubs
    if proposed_rs != "unreviewed":
        payload["review_status"] = {"music": proposed_rs}

    avg_conf = (sum(conf_scores) / len(conf_scores)) if conf_scores else 0.0
    first_info = resolved_list[0]
    signals = {
        "resolution_method": "gemini_music_video",
        "is_multi_song": True,
        "performance_type": first_info["performance_type"],
        "song_confidence": round(min(info["song_conf"] for info in resolved_list), 4),
        "band_confidence": round(max(info["band_conf"] for info in resolved_list), 4),
        "segment_detections": seg_signals,
        "source_url": source_url,
        "evidence": evidence,
        "raw_name_tokens": raw_tokens,
    }

    return ProposalDraft(
        proposal_key=f"{clip_id}:music",
        clip_id=clip_id,
        topic="music",
        scope_kind="multi_segment",
        tier=tier,
        rung_used=3,
        confidence=round(avg_conf, 4),
        window_start_sec=first_st,
        window_end_sec=first_et,
        proposed_payload=payload,
        signals=signals,
        proposed_review_status=proposed_rs,
    )
