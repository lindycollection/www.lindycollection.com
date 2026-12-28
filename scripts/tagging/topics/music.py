"""Combined Song + Performers `music` topic proposer (clip-by-clip iteration across whole-clip & multi-segment detections)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from scripts.tagging import REPO_ROOT
from scripts.tagging.db import resolve_backup_media_path
from scripts.tagging.gemini import GeminiValidator
from scripts.tagging.knowledge import KnowledgeStore, infer_performer_collection, load_frontmatter, normalize_ascii, slugify_id
from scripts.tagging.topics import ProposalDraft, format_mmss

_YT_MUSIC_HEADER_RE = re.compile(r"^\s*music\s+in\s+this\s+video\s*$", re.IGNORECASE)
_YT_MUSIC_SIMPLE_HEADER_RE = re.compile(r"^\s*music\s*$", re.IGNORECASE)
_YT_BOILERPLATE_RE = re.compile(
    r"^\s*(?:learn\s+more|listen\s+ad[- ]?free.*|show\s+more|show\s+less)\s*$",
    re.IGNORECASE,
)
_YT_FIELD_STOP_RE = re.compile(r"^\s*(?:album|writers?|licensed\s+to\s+youtube\s+by)\s*$", re.IGNORECASE)

_SONG_COLON_RE = re.compile(r"^\s*(?:song|tune|track)\s*:\s*(.+)$", re.IGNORECASE)
_ARTIST_COLON_RE = re.compile(r"^\s*(?:artist|band|orchestra|performers?)\s*:\s*(.+)$", re.IGNORECASE)
_MUSIC_COLON_RE = re.compile(r"^\s*music\s*:\s*(.+)$", re.IGNORECASE)
_MUSIC_BY_RE = re.compile(
    r"(?:^|[.!?;\n]\s*)(?:live\s+)?(?:music|performed|played)\s+by\s*:?\s*([^.!?\n;]+)",
    re.IGNORECASE,
)
_NOISE_VALUE_RE = re.compile(
    r"^(?:none|n/?a|unknown|tbd|various|na|-+)$",
    re.IGNORECASE,
)
_ENSEMBLE_SPLIT_RE = re.compile(
    r"\b(?:orchestra|band|combo|choir|chorus|quartet|quintet|sextet|septet|octet|trio|duo|ensemble|syndicate|"
    r"big\s+band|jazz\s+band|swing\s+band|rhythm\s+boys|campus\s+five|kiddies|all[- ]?stars|syncopators|"
    r"stompers|rhythmakers|savoy\s+sultans|messengers|collective|society|ramblers|serenaders|playboys)\b",
    re.IGNORECASE,
)
_GENRE_DESCRIPTOR_RE = re.compile(
    r"\b(?:blues|rhythm|swing|jazz|ragtime|gospel|soul|hot|original|new)\b",
    re.IGNORECASE,
)


def _clean_music_value(raw: str) -> str:
    val = re.sub(r"[\ufeff\u200b\u200c\u200d\u200e\u200f]", "", str(raw or ""))
    val = val.strip().strip("\"'“”‘’").strip(" ,;:")
    val = re.sub(r"\s+", " ", val).strip()
    if not val or _NOISE_VALUE_RE.match(val):
        return ""
    if val.lower().startswith(("http://", "https://", "www.")):
        return ""
    return val


def _split_song_and_performers(val: str) -> tuple[str, str]:
    """Split `<Song> by <Performer(s)>` or `<Song> - <Performer(s)>` credits cleanly."""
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


def _split_performer_credit(raw_credit: str) -> list[dict[str, str]]:
    """
    Split a raw performer credit into `[{name, kind, matched_id}]`, keeping ensemble titles like
    'Count Basie & His Orchestra' intact while splitting duets/features like 'Ella Fitzgerald & Louis Armstrong'.
    """
    clean = _clean_music_value(raw_credit)
    clean = re.sub(r"\s+from\s+the\s+(?:movie|film|album|show|musical)\b.*$", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\s*:?\s*https?://\S*.*$", "", clean, flags=re.IGNORECASE)
    clean = _clean_music_value(clean)
    if not clean:
        return []
    m_feat = re.split(r"\s+(?:feat\.?|featuring|with|w/)\s+", clean, flags=re.IGNORECASE)
    parts: list[str] = []
    for chunk in m_feat:
        c = _clean_music_value(chunk)
        if not c:
            continue
        if re.search(r"\s+(?:&|and)\s+", c, re.IGNORECASE):
            # Keep "<Name> & His/Her/The <Ensemble>" intact as a single band name
            if re.search(r"\s+(?:&|and)\s+(?:his|her|their)\s+", c, re.IGNORECASE):
                parts.append(c)
            else:
                sub = [_clean_music_value(x) for x in re.split(r"\s+(?:&|and)\s+", c, flags=re.IGNORECASE)]
                sub = [x for x in sub if x]
                if len(sub) == 2 and (_GENRE_DESCRIPTOR_RE.search(sub[0]) or _ENSEMBLE_SPLIT_RE.search(sub[0])):
                    # Keep ensemble names like "Harlem Blues and Jazz Band" intact
                    parts.append(c)
                elif len(sub) == 2 and _ENSEMBLE_SPLIT_RE.search(sub[1]) and len(sub[1].split()) <= 3:
                    # Handle "Ivie Anderson & The Crinoline Choir" -> split person + ensemble
                    parts.extend(sub)
                elif len(sub) >= 2 and all(len(x.split()) >= 2 for x in sub) and not any(
                    _GENRE_DESCRIPTOR_RE.search(x) or _ENSEMBLE_SPLIT_RE.search(x) for x in sub
                ):
                    parts.extend(sub)
                else:
                    parts.append(c)
        else:
            parts.append(c)
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for p in parts:
        key = normalize_ascii(p)
        if not key or key in seen:
            continue
        seen.add(key)
        kind = "band" if infer_performer_collection(p) == "bands" else "person"
        out.append({"name": p, "kind": kind, "matched_id": ""})
    return out


def parse_yt_music_metadata(description: str) -> list[dict[str, str]]:
    """
    Deterministic, zero-token extraction of Song/Performer pairs from cached YouTube descriptions.
    Handles YouTube auto-generated 'Music in this video' blocks as well as explicit credit lines.
    """
    if not description or not description.strip():
        return []

    lines = [ln.strip() for ln in description.splitlines()]
    entries: list[dict[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def _add_pair(song: str, performer: str) -> None:
        s_clean = _clean_music_value(song)
        b_clean = _clean_music_value(performer)
        if not s_clean and not b_clean:
            return
        key = (normalize_ascii(s_clean), normalize_ascii(b_clean))
        if key not in seen_pairs:
            seen_pairs.add(key)
            entries.append({"song_title": s_clean, "performer_name": b_clean, "band_name": b_clean})

    # Pass 1: YouTube auto-generated "Music in this video" block
    in_yt_block = False
    expect_field: str | None = None
    cur_song = ""
    cur_perf = ""

    def _flush_yt() -> None:
        nonlocal cur_song, cur_perf
        if cur_song or cur_perf:
            _add_pair(cur_song, cur_perf)
            cur_song = ""
            cur_perf = ""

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
                s_val, p_val = _split_song_and_performers(m_sc.group(1))
                cur_song = s_val
                if p_val:
                    cur_perf = p_val
                expect_field = None
                continue
            m_ac = _ARTIST_COLON_RE.match(line)
            if m_ac:
                cur_perf = _clean_music_value(m_ac.group(1))
                expect_field = None
                continue
            if expect_field == "song":
                cur_song = _clean_music_value(line)
                expect_field = None
                continue
            if expect_field == "artist":
                cur_perf = _clean_music_value(line)
                expect_field = None
                continue
            if expect_field == "skip":
                continue

    _flush_yt()

    # Pass 2: Explicit credit lines outside / alongside auto blocks
    pending_song = ""
    pending_perf = ""
    for line in lines:
        if not line:
            if pending_song or pending_perf:
                _add_pair(pending_song, pending_perf)
                pending_song = ""
                pending_perf = ""
            continue

        m_song = _SONG_COLON_RE.match(line)
        if m_song:
            s_val, p_val = _split_song_and_performers(m_song.group(1))
            if p_val:
                if pending_song or pending_perf:
                    _add_pair(pending_song, pending_perf)
                    pending_song = ""
                    pending_perf = ""
                _add_pair(s_val, p_val)
            elif pending_perf and not pending_song:
                _add_pair(s_val, pending_perf)
                pending_perf = ""
            else:
                if pending_song:
                    _add_pair(pending_song, "")
                pending_song = s_val
            continue

        m_art = _ARTIST_COLON_RE.match(line)
        if m_art:
            p_val = _clean_music_value(m_art.group(1))
            if pending_song:
                _add_pair(pending_song, p_val)
                pending_song = ""
            else:
                if pending_perf:
                    _add_pair("", pending_perf)
                pending_perf = p_val
            continue

        m_mus = _MUSIC_COLON_RE.match(line)
        if m_mus:
            if pending_song or pending_perf:
                _add_pair(pending_song, pending_perf)
                pending_song = ""
                pending_perf = ""
            s_val, p_val = _split_song_and_performers(m_mus.group(1))
            _add_pair(s_val, p_val)
            continue

        m_by = _MUSIC_BY_RE.search(line)
        if m_by:
            p_val = _clean_music_value(m_by.group(1))
            if p_val:
                if pending_song:
                    _add_pair(pending_song, p_val)
                    pending_song = ""
                else:
                    if pending_perf:
                        _add_pair("", pending_perf)
                    pending_perf = p_val
                continue

        if pending_song or pending_perf:
            _add_pair(pending_song, pending_perf)
            pending_song = ""
            pending_perf = ""

    if pending_song or pending_perf:
        _add_pair(pending_song, pending_perf)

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


def _resolve_song_entity(raw_name: str, matched_id: str, ks: KnowledgeStore) -> tuple[str, str, bool]:
    """Resolve a song to `(slug, display_title, in_catalog)`."""
    raw_clean = _clean_music_value(raw_name)
    m_slug = slugify_id(str(matched_id or "").strip(), "_")
    if m_slug and ks.is_in_catalog("songs", m_slug):
        return m_slug, ks.music_display_title("songs", m_slug, raw_clean), True
    if raw_clean:
        alias_slug = ks.resolve_music_alias("songs", raw_clean)
        if alias_slug:
            in_cat = ks.is_in_catalog("songs", alias_slug)
            return alias_slug, ks.music_display_title("songs", alias_slug, raw_clean), in_cat
        gen_slug = slugify_id(raw_clean, "_")
        if gen_slug:
            in_cat = ks.is_in_catalog("songs", gen_slug)
            disp = ks.music_display_title("songs", gen_slug, raw_clean) if in_cat else raw_clean
            return gen_slug, disp, in_cat
    return "", "", False


def _stub_for_performer(slug: str, disp: str, col: str) -> dict[str, Any]:
    if col == "people":
        return {"collection": "people", "id": slug, "title": disp or slug, "categories": ["musician"]}
    return {"collection": "bands", "id": slug, "title": disp or slug}


def _resolve_legacy_band_values(
    legacy_band: Any,
    legacy_bands: Any,
    stub_titles_by_id: dict[str, str],
    ks: KnowledgeStore,
) -> list[str]:
    raw_items: list[str] = []
    if isinstance(legacy_band, str) and legacy_band.strip():
        raw_items.append(legacy_band.strip())
    elif isinstance(legacy_band, list):
        raw_items.extend(str(x).strip() for x in legacy_band if str(x).strip())
    if isinstance(legacy_bands, list):
        raw_items.extend(str(x).strip() for x in legacy_bands if str(x).strip())
    elif isinstance(legacy_bands, str) and legacy_bands.strip():
        raw_items.append(legacy_bands.strip())

    out_slugs: list[str] = []
    for raw_v in raw_items:
        label = stub_titles_by_id.get(raw_v) or stub_titles_by_id.get(slugify_id(raw_v, "_")) or raw_v
        parts = _split_performer_credit(label) or [{"name": label, "kind": "", "matched_id": raw_v}]
        for pp in parts:
            matched_hint = raw_v if len(parts) == 1 else pp.get("matched_id", "")
            p_slug, _, _, _ = ks.resolve_performer(pp["name"], matched_hint, pp.get("kind", ""))
            if p_slug and p_slug not in out_slugs:
                out_slugs.append(p_slug)
    return out_slugs


def normalize_music_payload(payload: dict[str, Any], ks: KnowledgeStore) -> dict[str, Any]:
    """
    Normalize a `music` proposal payload from legacy `band`/`bands` keys to polymorphic `performers`
    and reconcile `new_stubs` against current `_people/`, `_bands/`, and `_songs/` catalogs.
    Non-mutating: returns a fresh dict copy.
    """
    if not isinstance(payload, dict) or not payload:
        return {}

    out: dict[str, Any] = dict(payload)
    raw_stubs = [st for st in (payload.get("new_stubs") or []) if isinstance(st, dict)]
    stub_titles_by_id: dict[str, str] = {}
    existing_stubs_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for st in raw_stubs:
        st_col = str(st.get("collection") or "").strip()
        st_id = slugify_id(str(st.get("id") or st.get("title") or ""), ks.sep_for_topic(st_col) if st_col else "_")
        st_title = str(st.get("title") or "").strip()
        if st_id and st_title:
            stub_titles_by_id.setdefault(st_id, st_title)
        if st_col and st_id:
            existing_stubs_by_key[(st_col, st_id)] = dict(st)

    had_legacy_band = False

    # 1. Normalize `global`
    if isinstance(payload.get("global"), dict):
        orig_g = payload["global"]
        g = dict(orig_g)
        had_band_key = "band" in g
        had_bands_key = "bands" in g
        legacy_band = g.pop("band", None)
        legacy_bands = g.pop("bands", None)
        if had_band_key or had_bands_key:
            had_legacy_band = True
        has_perf_key = "performers" in g
        cur_perfs = g.get("performers")
        if (not has_perf_key) or (isinstance(cur_perfs, list) and not cur_perfs and (legacy_band or legacy_bands)):
            if had_band_key and legacy_band is None and not legacy_bands and not has_perf_key:
                g["performers"] = None
            elif legacy_band or legacy_bands:
                p_slugs = _resolve_legacy_band_values(legacy_band, legacy_bands, stub_titles_by_id, ks)
                if p_slugs:
                    g["performers"] = p_slugs
        out["global"] = g

    # 2. Normalize `segments`
    if isinstance(payload.get("segments"), list):
        norm_segs: list[dict[str, Any]] = []
        for seg in payload["segments"]:
            if not isinstance(seg, dict):
                continue
            s = dict(seg)
            had_s_band = "band" in s or "bands" in s
            s_band = s.pop("band", None)
            s_bands = s.pop("bands", None)
            if had_s_band:
                had_legacy_band = True
            if not s.get("performers") and (s_band or s_bands):
                s_perfs = _resolve_legacy_band_values(s_band, s_bands, stub_titles_by_id, ks)
                if s_perfs:
                    s["performers"] = s_perfs
            norm_segs.append(s)
        out["segments"] = norm_segs

    # 3. Collect referenced songs & performers
    ref_songs: list[str] = []
    ref_perfs: list[str] = []
    g_out = out.get("global") if isinstance(out.get("global"), dict) else {}
    if isinstance(g_out.get("song"), str) and g_out["song"].strip():
        ref_songs.append(g_out["song"].strip())
    if isinstance(g_out.get("performers"), list):
        for p in g_out["performers"]:
            ps = str(p or "").strip()
            if ps and ps not in ref_perfs:
                ref_perfs.append(ps)
    for seg in out.get("segments") or []:
        if isinstance(seg, dict):
            if isinstance(seg.get("song"), str) and seg["song"].strip():
                sg_s = seg["song"].strip()
                if sg_s not in ref_songs:
                    ref_songs.append(sg_s)
            if isinstance(seg.get("performers"), list):
                for p in seg["performers"]:
                    ps = str(p or "").strip()
                    if ps and ps not in ref_perfs:
                        ref_perfs.append(ps)

    ref_perf_set = set(ref_perfs)

    # 4. Reconcile `new_stubs`
    clean_stubs: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    seen_perf_stub_ids: set[str] = set()

    for st in raw_stubs:
        st_col = str(st.get("collection") or "").strip()
        if not st_col:
            continue
        sep = ks.sep_for_topic(st_col)
        sid = slugify_id(str(st.get("id") or st.get("title") or ""), sep)
        if not sid:
            continue
        title = str(st.get("title") or "").strip() or stub_titles_by_id.get(sid) or sid

        if st_col == "songs":
            if ks.is_in_catalog("songs", sid):
                continue
            key = ("songs", sid)
            if key not in seen_keys:
                seen_keys.add(key)
                clean_stubs.append({"collection": "songs", "id": sid, "title": title})
            continue

        if st_col in ("people", "bands"):
            # Drop any stub whose ID already exists in `_people/` (prevents cross-collection collision)
            if ks.is_in_catalog("people", sid):
                continue
            if ks.is_in_catalog("bands", sid):
                if st_col == "bands" and isinstance(st.get("people"), list) and st["people"]:
                    key = ("bands", sid)
                    if key not in seen_keys:
                        seen_keys.add(key)
                        seen_perf_stub_ids.add(sid)
                        clean_stubs.append({"collection": "bands", "id": sid, "title": title, "people": list(st["people"])})
                continue

            target_col = st_col
            target_title = title
            if had_legacy_band and sid in ref_perf_set:
                _, r_disp, r_col, r_in_cat = ks.resolve_performer(title, sid)
                if r_in_cat:
                    continue
                target_col = r_col
                target_title = r_disp or title

            key = (target_col, sid)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            seen_perf_stub_ids.add(sid)
            if target_col == "people":
                cats = [str(c).strip() for c in (st.get("categories") or []) if str(c).strip()] if isinstance(st.get("categories"), list) else []
                if not cats:
                    cats = ["musician"]
                st_out: dict[str, Any] = {"collection": "people", "id": sid, "title": target_title, "categories": cats}
                if isinstance(st.get("historical_figure"), bool):
                    st_out["historical_figure"] = st["historical_figure"]
                clean_stubs.append(st_out)
            else:
                st_out = {"collection": "bands", "id": sid, "title": target_title}
                if isinstance(st.get("people"), list) and st["people"]:
                    st_out["people"] = list(st["people"])
                clean_stubs.append(st_out)
            continue

        key = (st_col, sid)
        if key not in seen_keys:
            seen_keys.add(key)
            clean_stubs.append(dict(st))

    # Ensure every uncataloged referenced song & performer has a stub
    for s_slug in ref_songs:
        if ks.is_in_catalog("songs", s_slug) or ("songs", s_slug) in seen_keys:
            continue
        seen_keys.add(("songs", s_slug))
        clean_stubs.append(
            {
                "collection": "songs",
                "id": s_slug,
                "title": ks.music_display_title("songs", s_slug, stub_titles_by_id.get(s_slug, s_slug)),
            }
        )

    for p_slug in ref_perfs:
        if ks.is_in_catalog("people", p_slug) or ks.is_in_catalog("bands", p_slug):
            continue
        if p_slug in seen_perf_stub_ids:
            continue
        hint_title = stub_titles_by_id.get(p_slug, "")
        _, p_disp, p_col, p_in_cat = ks.resolve_performer(hint_title, p_slug)
        if p_in_cat:
            continue
        seen_keys.add((p_col, p_slug))
        seen_perf_stub_ids.add(p_slug)
        clean_stubs.append(_stub_for_performer(p_slug, p_disp or hint_title or p_slug, p_col))

    if clean_stubs:
        out["new_stubs"] = clean_stubs
    else:
        out.pop("new_stubs", None)

    return out


def normalize_music_signals(signals: dict[str, Any], ks: KnowledgeStore) -> dict[str, Any]:
    """Normalize legacy `band_*` keys in `music` proposal `signals_json` to `performer*` keys."""
    if not isinstance(signals, dict) or not signals:
        return {}
    sig: dict[str, Any] = dict(signals)
    if "band_confidence" in sig:
        sig.setdefault("performers_confidence", sig["band_confidence"])
        sig.pop("band_confidence", None)
    if "band_alternatives" in sig:
        sig.setdefault("performer_alternatives", sig["band_alternatives"])
        sig.pop("band_alternatives", None)
    if "band_candidates" in sig:
        raw_cands = sig.pop("band_candidates")
        if not sig.get("performer_candidates") and isinstance(raw_cands, list):
            norm_cands: list[dict[str, Any]] = []
            for c in raw_cands:
                if not isinstance(c, dict):
                    continue
                c_title = str(c.get("title") or "").strip()
                c_id = str(c.get("id") or "").strip()
                p_slug, p_disp, p_col, p_in_cat = ks.resolve_performer(c_title, c_id)
                norm_cands.append(
                    {
                        **c,
                        "id": p_slug or c_id,
                        "title": p_disp or c_title or p_slug or c_id,
                        "collection": str(c.get("collection") or p_col),
                        "in_catalog": p_in_cat,
                    }
                )
            sig["performer_candidates"] = norm_cands
    if isinstance(sig.get("raw_name_tokens"), list):
        sig["raw_name_tokens"] = [
            ("performers:" + tok[6:]) if isinstance(tok, str) and tok.startswith("bands:") else tok
            for tok in sig["raw_name_tokens"]
        ]
    return sig


def _extract_detection_performers(det: dict[str, Any]) -> list[dict[str, str]]:
    """Extract normalized `[{name, kind, matched_id}]` from either new `performers` or legacy `band_name`."""
    raw_list = det.get("performers")
    out: list[dict[str, str]] = []
    if isinstance(raw_list, list) and raw_list:
        for item in raw_list:
            if isinstance(item, str):
                name = _clean_music_value(item)
                if name:
                    out.append({"name": name, "kind": "", "matched_id": ""})
            elif isinstance(item, dict):
                name = _clean_music_value(item.get("name") or item.get("title") or "")
                kind = str(item.get("kind") or "").strip().lower()
                mid = str(item.get("matched_id") or item.get("id") or "").strip()
                if name or mid:
                    out.append({"name": name, "kind": kind, "matched_id": mid})
        if out:
            return out
    legacy_band = _clean_music_value(det.get("band_name") or "")
    legacy_mid = str(det.get("matched_band_id") or "").strip()
    if legacy_band or legacy_mid:
        return [{"name": legacy_band, "kind": "", "matched_id": legacy_mid}]
    return []


def _build_performer_candidates(
    *,
    resolved_perfs: list[dict[str, Any]],
    perf_conf: float,
    perf_staged: bool,
    perf_alternatives: list[str],
    ks: KnowledgeStore,
) -> list[dict[str, Any]]:
    cands: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not perf_staged:
        for rp in resolved_perfs:
            if not rp["slug"] or rp["slug"] in seen or perf_conf <= 0.0:
                continue
            seen.add(rp["slug"])
            cands.append(
                {
                    "id": rp["slug"],
                    "title": rp["disp"] or rp["slug"],
                    "collection": rp["collection"],
                    "confidence": round(perf_conf, 3),
                    "in_catalog": rp["in_catalog"],
                }
            )
        for alt in perf_alternatives:
            a_slug, a_disp, a_col, a_in_cat = ks.resolve_performer(alt, alt)
            if not a_slug or a_slug in seen:
                continue
            seen.add(a_slug)
            cands.append(
                {
                    "id": a_slug,
                    "title": a_disp or alt,
                    "collection": a_col,
                    "confidence": 0.0,
                    "in_catalog": a_in_cat,
                }
            )
    return cands


def _build_performers_catalog_json(ks: KnowledgeStore) -> str:
    items: list[dict[str, str]] = []
    for k, v in sorted((ks.catalog.get("bands") or {}).items()):
        items.append({"id": k, "title": str(v.get("title") or k), "kind": "band"})
    for k, v in sorted((ks.catalog.get("people") or {}).items()):
        items.append({"id": k, "title": str(v.get("title") or k), "kind": "person"})
    return json.dumps(items, ensure_ascii=False)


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
    Generate a single combined Song + Performers (`topic='music'`) proposal per clip (`proposal_key = f'{clip_id}:music'`):
    - Rung 1 (`escalate == 'none'`): plans to iterate through all playable clips, auto-filling single-song
      YouTube description metadata (`whole_clip`) and queueing remaining clips (`needs_escalation`) for
      Gemini video detection or manual review.
    - Rung 3 (`escalate == 'video'`): single-pass `gemini-4-hydrogen` audio + 0.2 fps frames + Google Search,
      producing either `whole_clip` (`global.song` / `global.performers`), `multi_segment` (`segments[*].song` /
      `segments[*].performers` together on one clip card), or `verify_empty` (`review_status.music: complete`).
    """
    clip_id = clip_row["clip_id"]
    proposal_key = f"{clip_id}:music"
    title = clip_row["title"]
    desc = clip_row.get("yt_description") or ""

    yt_id = clip_row.get("youtube_id")
    local_vid = resolve_backup_media_path(clip_row.get("local_backup_relpath"), repo_root=repo_root)
    has_local = bool(local_vid and local_vid.is_file())

    # 1. Rung 1: deterministic YouTube description parsing + full-archive clip-by-clip queue seeding
    yt_entries = parse_yt_music_metadata(desc)
    if escalate != "video":
        raw_tokens: list[str] = []
        for ent in yt_entries:
            if ent.get("song_title"):
                raw_tokens.append(f"songs:{ent['song_title']}")
            p_raw = ent.get("performer_name") or ent.get("band_name") or ""
            if p_raw:
                raw_tokens.append(f"performers:{p_raw}")

        if len(yt_entries) == 1:
            s_raw = yt_entries[0].get("song_title") or ""
            p_raw = yt_entries[0].get("performer_name") or yt_entries[0].get("band_name") or ""
            s_slug, s_disp, s_cat = _resolve_song_entity(s_raw, "", ks) if s_raw else ("", "", False)
            raw_perf_parts = _split_performer_credit(p_raw) if p_raw else []

            global_blk: dict[str, Any] = {}
            new_stubs: list[dict[str, Any]] = []
            seen_stub_keys: set[tuple[str, str]] = set()
            if s_slug:
                global_blk["song"] = s_slug
                if not s_cat:
                    seen_stub_keys.add(("songs", s_slug))
                    new_stubs.append({"collection": "songs", "id": s_slug, "title": s_disp})

            perf_slugs: list[str] = []
            for pp in raw_perf_parts:
                p_slug, p_disp, p_col, p_cat = ks.resolve_performer(pp["name"], pp["matched_id"], pp["kind"])
                if not p_slug or p_slug in perf_slugs:
                    continue
                perf_slugs.append(p_slug)
                if not p_cat and (p_col, p_slug) not in seen_stub_keys:
                    seen_stub_keys.add((p_col, p_slug))
                    new_stubs.append(_stub_for_performer(p_slug, p_disp, p_col))
            if perf_slugs:
                global_blk["performers"] = perf_slugs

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
    performers_cat_json = _build_performers_catalog_json(ks)

    res = gemini.recognize_music_in_video(
        clip_id=clip_id,
        youtube_id=yt_id,
        local_video_path=local_vid,
        title=title,
        description=desc,
        event_id=clip_row.get("event_id"),
        songs_catalog_json=songs_cat_json,
        performers_catalog_json=performers_cat_json,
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

    # Filter detections that have at least one valid song/performer title or catalog slug
    valid_dets = []
    for d in detections:
        has_song = bool(
            _clean_music_value(d.get("song_title") or "")
            or slugify_id(str(d.get("matched_song_id") or ""), "_") in (ks.catalog.get("songs") or {})
        )
        has_perf = bool(_extract_detection_performers(d))
        if has_song or has_perf:
            valid_dets.append(d)

    if not valid_dets:
        first_det = detections[0] if detections else {}
        p_conf_fb = first_det.get("performers_confidence")
        if p_conf_fb is None:
            p_conf_fb = first_det.get("band_confidence")
        p_alts_fb = first_det.get("performer_alternatives")
        if p_alts_fb is None:
            p_alts_fb = first_det.get("band_alternatives")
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
                    "performers_confidence": float(p_conf_fb or 0.0),
                    "song_alternatives": list(first_det.get("song_alternatives") or []),
                    "performer_alternatives": list(p_alts_fb or []),
                    "performer_candidates": [],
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

    raw_perf_conf = det.get("performers_confidence")
    if raw_perf_conf is None:
        raw_perf_conf = det.get("band_confidence")
    perf_conf = float(raw_perf_conf or 0.0)

    raw_perf_alts = det.get("performer_alternatives")
    if raw_perf_alts is None:
        raw_perf_alts = det.get("band_alternatives")
    perf_alts = [str(x).strip() for x in (raw_perf_alts or []) if str(x).strip()]

    s_slug, s_disp, s_in_cat = _resolve_song_entity(song_title, matched_song_id, ks)

    raw_perf_items = _extract_detection_performers(det)
    resolved_perfs: list[dict[str, Any]] = []
    seen_p_slugs: set[str] = set()
    for p_item in raw_perf_items:
        p_slug, p_disp, p_col, p_in_cat = ks.resolve_performer(
            p_item["name"], p_item["matched_id"], p_item["kind"]
        )
        if not p_slug or p_slug in seen_p_slugs:
            continue
        seen_p_slugs.add(p_slug)
        resolved_perfs.append(
            {
                "name": p_item["name"],
                "slug": p_slug,
                "disp": p_disp,
                "collection": p_col,
                "in_catalog": p_in_cat,
            }
        )

    song_staged = bool(s_slug) and song_conf >= 0.55
    perf_staged = bool(resolved_perfs) and perf_conf >= 0.65

    perf_candidates = _build_performer_candidates(
        resolved_perfs=resolved_perfs,
        perf_conf=perf_conf,
        perf_staged=perf_staged,
        perf_alternatives=perf_alts,
        ks=ks,
    )

    stubs: list[dict[str, Any]] = []
    if song_staged and not s_in_cat:
        stubs.append({"collection": "songs", "id": s_slug, "title": s_disp or song_title or s_slug})
    if perf_staged:
        for rp in resolved_perfs:
            if not rp["in_catalog"]:
                stubs.append(_stub_for_performer(rp["slug"], rp["disp"] or rp["name"] or rp["slug"], rp["collection"]))

    raw_tokens: list[str] = []
    if song_title:
        raw_tokens.append(f"songs:{song_title}")
    for rp in resolved_perfs:
        if rp["name"]:
            raw_tokens.append(f"performers:{rp['name']}")

    is_high_conf = bool(song_staged and song_conf >= 0.82 and (not perf_staged or perf_conf >= 0.78))
    return {
        "song_title": song_title,
        "song_slug": s_slug,
        "song_disp": s_disp,
        "song_conf": song_conf,
        "song_alts": song_alts,
        "song_staged": song_staged,
        "resolved_perfs": resolved_perfs,
        "perf_slugs": [rp["slug"] for rp in resolved_perfs],
        "perf_names": [rp["disp"] or rp["name"] or rp["slug"] for rp in resolved_perfs],
        "perf_conf": perf_conf,
        "perf_alts": perf_alts,
        "perf_staged": perf_staged,
        "perf_candidates": perf_candidates,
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
    proposed_rs = "complete" if info["song_staged"] else ("partial" if info["perf_staged"] else "unreviewed")

    g_blk: dict[str, Any] = {}
    if info["song_staged"]:
        g_blk["song"] = info["song_slug"]
    if info["perf_staged"]:
        g_blk["performers"] = info["perf_slugs"]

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
        "performers_confidence": round(info["perf_conf"], 4),
        "song_alternatives": info["song_alts"],
        "performer_alternatives": info["perf_alts"],
        "performer_candidates": info["perf_candidates"],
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
        confidence=round(info["song_conf"] if info["song_staged"] else max(info["song_conf"], info["perf_conf"]), 4),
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
    new_stubs: list[dict[str, Any]] = []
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
        conf_scores.append(info["song_conf"] if info["song_staged"] else max(info["song_conf"], info["perf_conf"]))

        seg_signals.append(
            {
                "start_time": format_mmss(st_s),
                "end_time": format_mmss(et_s),
                "song_title": info["song_title"],
                "song_slug": info["song_slug"] if info["song_staged"] else "",
                "song_confidence": round(info["song_conf"], 4),
                "song_alternatives": info["song_alts"],
                "performer_names": info["perf_names"],
                "performers": info["perf_slugs"] if info["perf_staged"] else [],
                "performers_confidence": round(info["perf_conf"], 4),
                "performer_alternatives": info["perf_alts"],
                "performer_candidates": info["perf_candidates"],
                "performance_type": info["performance_type"],
                "heard_lyrics_or_mc": info["heard_lyrics_or_mc"],
                "arrangement_cue": info["arrangement_cue"],
            }
        )

        if not info["song_staged"] and not info["perf_staged"]:
            continue

        first_perf = info["perf_slugs"][0] if info["perf_slugs"] else ""
        base_sid = slugify_id(f"{info['song_slug'] or first_perf or 'music'}_{idx}", "_") or f"music_{idx}"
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
        if info["perf_staged"]:
            seg_obj["performers"] = list(info["perf_slugs"])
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
        "performers_confidence": round(max(info["perf_conf"] for info in resolved_list), 4),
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
