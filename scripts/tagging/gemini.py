#!/usr/bin/env python3
"""SQLite-cached Gemini API v1beta validator (Decisions API + Interactions API + Files API)."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import sqlite3
import time
from typing import Any
import urllib.error
import urllib.request

import yaml

from scripts.tagging.db import now_utc_iso

GEMINI_API_BASE = "https://generativelanguage.googleapis.com"
INLINE_MAX_BYTES = 14 * 1024 * 1024  # Safely under 20 MB base64 inline request cap
FILE_TTL_SECONDS = 46 * 3600  # Refresh cached File API URIs before 48h TTL


def resolve_gemini_api_key(explicit_key: str | None = None) -> str | None:
    """Resolve Gemini API key from explicit arg, env vars, or ~/.config/gemini-api/config.yaml."""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    cfg_path = Path.home() / ".config" / "gemini-api" / "config.yaml"
    if cfg_path.is_file():
        try:
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            key = str(cfg.get("api_key") or cfg.get("apiKey") or "").strip()
            if key:
                return key
        except Exception:
            pass
    return None


def guess_video_mime_type(path: Path) -> str:
    mapping = {
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
        ".mov": "video/quicktime",
    }
    return mapping.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "video/mp4"


def parse_json_from_model_text(raw_text: str) -> dict[str, Any]:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    if not cleaned:
        raise ValueError("Empty text returned from Gemini model.")
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        fb, lb = cleaned.find("{"), cleaned.rfind("}")
        if fb != -1 and lb > fb:
            return json.loads(cleaned[fb : lb + 1])
        raise


def extract_interaction_text(resp_obj: dict[str, Any]) -> str:
    if isinstance(resp_obj.get("output_text"), str) and resp_obj["output_text"].strip():
        return resp_obj["output_text"].strip()
    chunks: list[str] = []
    for step in resp_obj.get("steps") or []:
        if isinstance(step, dict) and step.get("type") == "model_output":
            for part in step.get("content") or []:
                if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
                    chunks.append(str(part["text"]))
    return "".join(chunks).strip()


def extract_interaction_citations(resp_obj: dict[str, Any]) -> list[dict[str, str]]:
    """Extract deduplicated web grounding URL citations from Interactions API steps."""
    seen_urls: set[str] = set()
    citations: list[dict[str, str]] = []
    for step in resp_obj.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if step.get("type") == "model_output":
            for part in step.get("content") or []:
                if not isinstance(part, dict):
                    continue
                for ann in part.get("annotations") or []:
                    if not isinstance(ann, dict):
                        continue
                    url = str(ann.get("url") or ann.get("uri") or "").strip()
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        citations.append({"title": str(ann.get("title") or url).strip(), "url": url})
        elif step.get("type") == "google_search_result":
            for item in step.get("results") or step.get("content") or []:
                if isinstance(item, dict):
                    url = str(item.get("url") or item.get("uri") or "").strip()
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        citations.append({"title": str(item.get("title") or url).strip(), "url": url})
    return citations[:6]


EVENT_RESULTS_SEARCH_HINTS: tuple[tuple[str, str], ...] = (
    (
        "ilhc",
        "International Lindy Hop Championships (ILHC) — search official posted competition results on ilhc.com "
        "and swing dance results archives (swungover.wordpress.com, yehoodi.com).",
    ),
    (
        "camp_hollywood",
        "Camp Hollywood / National Jitterbug Championships (NJC) — search official posted contest results on "
        "camphollywood.net and swing dance results archives (swungover.wordpress.com, yehoodi.com).",
    ),
    ("alhc", "American Lindy Hop Championships (ALHC) — search posted competition results."),
    ("ulhs", "Ultimate Lindy Hop Showdown (ULHS) — search posted competition results."),
    ("beantown", "Beantown Lindy Hop Camp (beantowncamp.com) — search posted contest/performance listings."),
    ("winter_jump", "Winter Jump swing dance festival (winterjump.com) — search instructor/performer listings."),
    ("houston_lindyfest", "Houston Lindyfest / Lone Star Championships — search posted contest results."),
)


def get_event_results_search_hint(event_id: str | None, event_title: str | None = None) -> str:
    ev = str(event_id or "").strip().lower()
    for prefix, hint in EVENT_RESULTS_SEARCH_HINTS:
        if ev.startswith(prefix):
            return f"{event_title or event_id}: {hint}"
    if event_title or event_id:
        return (
            f"{event_title or event_id}: Search the official event website and posted swing dance competition "
            "results/finalist lists for full dancer names matching the division and placement."
        )
    return "Search posted swing dance event websites and competition results for full dancer names."


class GeminiValidator:
    """Resumable Gemini client storing all completed responses and 48h File URIs in SQLite."""

    def __init__(self, conn: sqlite3.Connection, api_key: str) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("Gemini API key required (export GEMINI_API_KEY or pass --api-key).")
        self.conn = conn
        self.api_key = api_key.strip()

    def _rest_json(self, method: str, url: str, payload: dict[str, Any] | None = None, timeout: int = 180) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"x-goog-api-key": self.api_key}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_txt = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Gemini API HTTP {exc.code}: {err_txt[:480]}") from exc

    def _lookup_cache(self, cache_key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT response_json FROM gemini_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        return json.loads(row["response_json"]) if row else None

    def _store_cache(
        self,
        *,
        cache_key: str,
        clip_id: str,
        topic: str,
        rung: int,
        model: str,
        response_obj: dict[str, Any],
        tokens_used: int,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO gemini_cache (
                    cache_key, clip_id, topic, rung, model, response_json, tokens_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cache_key,
                    clip_id,
                    topic,
                    rung,
                    model,
                    json.dumps(response_obj, ensure_ascii=False),
                    tokens_used,
                    now_utc_iso(),
                ),
            )

    def ensure_uploaded_file_uri(self, local_path: Path) -> tuple[str, str]:
        """Upload a local ./backup/ file to Gemini Files API with 46h SQLite URI reuse."""
        canon_key = str(local_path.resolve())
        mime_type = guess_video_mime_type(local_path)
        row = self.conn.execute(
            "SELECT file_uri, mime_type, uploaded_at FROM gemini_files WHERE local_abspath = ?",
            (canon_key,),
        ).fetchone()
        if row and (time.time() - float(row["uploaded_at"])) < FILE_TTL_SECONDS:
            return str(row["file_uri"]), str(row["mime_type"] or mime_type)

        size_bytes = local_path.stat().st_size
        start_req = urllib.request.Request(
            f"{GEMINI_API_BASE}/upload/v1beta/files",
            data=json.dumps({"file": {"display_name": local_path.name}}).encode("utf-8"),
            headers={
                "x-goog-api-key": self.api_key,
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(size_bytes),
                "X-Goog-Upload-Header-Content-Type": mime_type,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(start_req, timeout=60) as start_resp:
            upload_url = start_resp.headers.get("X-Goog-Upload-URL") or start_resp.headers.get("x-goog-upload-url")
        if not upload_url:
            raise RuntimeError(f"Gemini Files API missing X-Goog-Upload-URL for {local_path}")

        fin_req = urllib.request.Request(
            upload_url,
            data=local_path.read_bytes(),
            headers={
                "Content-Length": str(size_bytes),
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
            },
            method="POST",
        )
        with urllib.request.urlopen(fin_req, timeout=300) as fin_resp:
            fin_obj = json.loads(fin_resp.read().decode("utf-8"))

        info = fin_obj.get("file") or fin_obj
        file_name = str(info.get("name") or "")
        file_uri = str(info.get("uri") or "")
        state = str(info.get("state") or "ACTIVE")

        deadline = time.time() + 180
        while state == "PROCESSING" and time.time() < deadline:
            time.sleep(3)
            polled = self._rest_json("GET", f"{GEMINI_API_BASE}/v1beta/{file_name}", timeout=30)
            state = str(polled.get("state") or "ACTIVE")
            file_uri = str(polled.get("uri") or file_uri)
        if state != "ACTIVE":
            raise RuntimeError(f"Gemini file processing failed for {local_path} (state={state})")

        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO gemini_files (local_abspath, file_uri, file_name, mime_type, uploaded_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (canon_key, file_uri, file_name, mime_type, time.time()),
            )
        return file_uri, mime_type

    def has_cached_uploaded_file_uri(self, local_path: Path | None) -> bool:
        """Return True if `local_path` already has a fresh (<46h) Gemini Files API URI cached in SQLite."""
        if local_path is None or not local_path.is_file():
            return False
        canon_key = str(local_path.resolve())
        row = self.conn.execute(
            "SELECT uploaded_at FROM gemini_files WHERE local_abspath = ?",
            (canon_key,),
        ).fetchone()
        return bool(row and (time.time() - float(row["uploaded_at"])) < FILE_TTL_SECONDS)

    def _video_block(
        self,
        *,
        youtube_id: str | None,
        local_video_path: Path | None,
        require_files_api: bool = False,
        prefer_local: bool = False,
        processing: dict[str, Any] | str | None = None,
        resolution: str | None = None,
    ) -> dict[str, Any]:
        """
        Build a video input block:
        - Prioritizes passing public YouTube URLs directly (`https://www.youtube.com/watch?v=...`) so Google fetches
          and parses the video server-side with zero local upload bandwidth (including `processing` clip intervals/FPS).
        - Falls back to local `./backup/` via Files API (or inline <14MB) only when `youtube_id` is absent,
          `prefer_local=True` (e.g., fallback for unlisted/private/deleted YouTube videos), or `require_files_api=True`.
        """
        has_local = local_video_path is not None and local_video_path.is_file()
        yt_clean = (youtube_id or "").strip() or None
        block: dict[str, Any] = {"type": "video"}

        use_youtube = bool(yt_clean) and not require_files_api and not prefer_local
        if use_youtube:
            block["uri"] = f"https://www.youtube.com/watch?v={yt_clean}"
            if processing is not None:
                block["processing"] = processing
        elif has_local:
            assert local_video_path is not None
            mime_type = guess_video_mime_type(local_video_path)
            if (
                local_video_path.stat().st_size <= INLINE_MAX_BYTES
                and processing is None
                and local_video_path.suffix.lower() != ".mkv"
            ):
                block["data"] = base64.b64encode(local_video_path.read_bytes()).decode("ascii")
                block["mime_type"] = mime_type
            else:
                uri, resolved_mime = self.ensure_uploaded_file_uri(local_video_path)
                block["uri"] = uri
                block["mime_type"] = resolved_mime
            if processing is not None:
                block["processing"] = processing
        elif yt_clean:
            if require_files_api:
                raise ValueError("gemini-decision-1 requires a local ./backup/ file; use --escalate video for YouTube-URL-only clips.")
            block["uri"] = f"https://www.youtube.com/watch?v={yt_clean}"
            if processing is not None:
                block["processing"] = processing
        else:
            raise ValueError("Clip has neither a youtube_id nor a local ./backup/ file.")

        if resolution is not None:
            block["resolution"] = resolution
        return block

    def _post_video_interaction(
        self,
        *,
        model: str,
        prompt: str,
        youtube_id: str | None,
        local_video_path: Path | None,
        processing: dict[str, Any] | str | None = None,
        resolution: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        schema: dict[str, Any] | None = None,
        timeout: int = 180,
    ) -> dict[str, Any]:
        """
        Execute a video `interactions` request prioritizing YouTube URLs first with automatic resilient fallback:
        1. If `youtube_id` is set, try YouTube URL directly (with `processing` and `tools`).
        2. On HTTP 400/403/404 with a YouTube URL:
           - If `tools` were attached, retry YouTube URL without `tools` (or without `processing` if rejected).
           - If the YouTube video itself is private, unlisted, region-blocked, or deleted and a local `./backup/`
             file exists, automatically fall back to uploading `./backup/` via Files API.
        3. If `youtube_id` is absent, use local `./backup/` via Files API.
        """
        has_local = local_video_path is not None and local_video_path.is_file()
        yt_clean = (youtube_id or "").strip() or None

        def _call(*, prefer_local: bool, proc: dict[str, Any] | str | None, use_tools: bool) -> dict[str, Any]:
            v_blk = self._video_block(
                youtube_id=yt_clean,
                local_video_path=local_video_path,
                prefer_local=prefer_local,
                processing=proc,
                resolution=resolution,
            )
            payload: dict[str, Any] = {
                "model": model,
                "input": [v_blk, {"type": "text", "text": prompt}],
                "store": False,
            }
            if use_tools and tools:
                payload["tools"] = tools
            if schema is not None:
                payload["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
            return self._rest_json("POST", f"{GEMINI_API_BASE}/v1beta/interactions", payload=payload, timeout=timeout)

        def _is_recoverable_video_http_err(err: RuntimeError) -> bool:
            msg = str(err)
            return any(code in msg for code in ("HTTP 400", "HTTP 403", "HTTP 404"))

        if yt_clean:
            try:
                return _call(prefer_local=False, proc=processing, use_tools=bool(tools))
            except RuntimeError as exc:
                if not _is_recoverable_video_http_err(exc):
                    raise
                # Retry YouTube URL without `processing` if custom offsets/FPS were rejected on YouTube URI
                if processing is not None:
                    try:
                        return _call(prefer_local=False, proc=None, use_tools=bool(tools))
                    except RuntimeError as exc_no_proc:
                        if not _is_recoverable_video_http_err(exc_no_proc):
                            raise
                        exc = exc_no_proc
                # Retry YouTube URL without search tools if video + tools combination caused HTTP 400
                if tools and "HTTP 400" in str(exc):
                    try:
                        return _call(prefer_local=False, proc=None, use_tools=False)
                    except RuntimeError as exc_no_tools:
                        if not _is_recoverable_video_http_err(exc_no_tools):
                            raise
                        exc = exc_no_tools
                # Finally, if YouTube video is unlisted/private/deleted and ./backup/ exists, fall back to local file
                if not has_local:
                    raise exc

        try:
            return _call(prefer_local=True, proc=processing, use_tools=bool(tools))
        except RuntimeError as exc_local:
            if tools and "HTTP 400" in str(exc_local):
                return _call(prefer_local=True, proc=processing, use_tools=False)
            raise

    def check_clip_decisions(
        self,
        *,
        clip_id: str,
        local_video_path: Path,
        title: str,
        candidate_names: list[str],
    ) -> dict[str, Any]:
        """Zero-output-token calibrated check via gemini-decision-1 (caches p_has_aerials on clip)."""
        names_str = " and ".join(candidate_names) if candidate_names else "the titled dancers"
        ck = hashlib.sha256(f"{clip_id}|decisions|v1|{names_str}".encode("utf-8")).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        v_block = self._video_block(
            youtube_id=None,
            local_video_path=local_video_path,
            require_files_api=True,
            resolution="low",
        )
        payload = {
            "model": "gemini-decision-1",
            "input": [v_block, {"type": "text", "text": f"Video title: {title}"}],
            "questions": {
                "is_two_dancer_clip": {
                    "type": "noul",
                    "instructions": "Does a single dance couple (two featured partners) perform the main dance throughout this video?",
                    "criteria": {
                        "true_description": "Two featured partners perform the main competition spotlight, showcase, or social dance.",
                        "false_description": "Rotating couples in an all-skate/jam, a solo dancer alone, a 3+ person team, or a non-dance interview.",
                    },
                },
                "names_consistent": {
                    "type": "noul",
                    "instructions": f"Are any visible on-screen graphics or audible MC announcements consistent with {names_str}?",
                    "criteria": {
                        "true_description": f"On-screen text or MC audio confirms {names_str}, or no conflicting competitor names appear.",
                        "false_description": "On-screen text or MC audio announces different competitor names.",
                    },
                },
                "has_aerials": {
                    "type": "noul",
                    "instructions": "Do the dancers perform at least one Lindy Hop aerial (partner-assisted lift, flip, or throw off the floor)?",
                    "criteria": {
                        "true_description": "At least one partner lifts, flips, throws, or carries the other completely off the floor.",
                        "false_description": "Standard swingouts, kicks, solo jumps, slides, or low dips/drops without an airborne partner lift.",
                    },
                },
            },
        }
        resp = self._rest_json("POST", f"{GEMINI_API_BASE}/v1beta/decisions", payload=payload, timeout=180)
        ans = resp.get("answers") or {}
        out = {
            "p_two_dancer": float((ans.get("is_two_dancer_clip") or {}).get("noul", 0.5)),
            "p_names_consistent": float((ans.get("names_consistent") or {}).get("noul", 0.5)),
            "p_has_aerials": float((ans.get("has_aerials") or {}).get("noul", 0.5)),
            "tokens_used": int((resp.get("usage") or {}).get("total_tokens", 0)),
        }
        self._store_cache(
            cache_key=ck,
            clip_id=clip_id,
            topic="people",
            rung=2,
            model="gemini-decision-1",
            response_obj=out,
            tokens_used=out["tokens_used"],
        )
        with self.conn:
            self.conn.execute("UPDATE clips SET p_has_aerials = ? WHERE clip_id = ?", (out["p_has_aerials"], clip_id))
        return out

    def lookup_people_via_event_results(
        self,
        *,
        clip_id: str,
        title: str,
        description: str,
        event_id: str | None,
        event_title: str | None = None,
        raw_name_tokens: list[str] | None = None,
        candidate_hint: str = "",
        model: str = "gemini-4-hydrogen",
    ) -> dict[str, Any]:
        """Search official event websites & posted competition results via Google Search grounding for full dancer names."""
        toks_key = ",".join(raw_name_tokens or [])
        ck = hashlib.sha256(
            f"{clip_id}|people|web_results_v1|{model}|{event_id}|{toks_key}|{candidate_hint}".encode("utf-8")
        ).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        ev_hint = get_event_results_search_hint(event_id, event_title)
        schema = {
            "type": "object",
            "properties": {
                "matched_in_results": {"type": "boolean"},
                "identified_full_names": {"type": "array", "items": {"type": "string"}},
                "unresolved_first_names": {"type": "array", "items": {"type": "string"}},
                "matched_result_entry": {"type": "string"},
                "source_url": {"type": "string"},
                "evidence": {"type": "string"},
            },
            "required": [
                "matched_in_results",
                "identified_full_names",
                "unresolved_first_names",
                "matched_result_entry",
                "source_url",
                "evidence",
            ],
        }
        prompt = (
            "You are resolving full dancer names (First and Last name) for a Lindy Hop / swing dance competition clip "
            "whose title only lists first names or partial names.\n"
            "Use Google Search to look up the official posted competition results on the event website "
            "(or reputable swing dance competition result archives) for the exact event year, division, and placement "
            "(e.g. 1st Place, 2nd Place, 3rd Place, Finals) shown in the clip title.\n\n"
            "STRICT RULES:\n"
            "1. NEVER fabricate or guess a dancer's surname.\n"
            "2. Only include a full name in `identified_full_names` if it is explicitly confirmed by posted competition "
            "results for that event/division/placement, official event schedule/roster pages, or the YouTube description.\n"
            "3. Cross-check against the Existing Archive Corpus Partial Matches below—if a posted result matches an "
            "existing corpus person, use their canonical spelling.\n"
            "4. Quote the matching placement/result line in `matched_result_entry` and include the webpage URL in `source_url`.\n\n"
            f"Clip Title: {title}\n"
            f"Event ID: {event_id or '(unknown)'}\n"
            f"Event Search Guidance: {ev_hint}\n"
            f"Parsed Name Tokens from Title: {', '.join(raw_name_tokens or []) or '(none)'}\n"
            f"YouTube Description: {description[:700] or '(none)'}\n"
            f"Existing Archive Corpus Partial Matches:\n{candidate_hint or '(none)'}\n"
        )
        resp = self._rest_json(
            "POST",
            f"{GEMINI_API_BASE}/v1beta/interactions",
            payload={
                "model": model,
                "input": prompt,
                "tools": [{"type": "google_search"}, {"type": "url_context"}],
                "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
                "store": False,
            },
            timeout=120,
        )
        parsed = parse_json_from_model_text(extract_interaction_text(resp))
        citations = extract_interaction_citations(resp)
        if citations and not parsed.get("source_url"):
            parsed["source_url"] = citations[0]["url"]
        parsed["citations"] = citations
        tokens = int((resp.get("usage") or {}).get("total_tokens", 0))
        parsed["tokens_used"] = tokens
        self._store_cache(
            cache_key=ck,
            clip_id=clip_id,
            topic="people",
            rung=2,
            model=model,
            response_obj=parsed,
            tokens_used=tokens,
        )
        return parsed

    def inspect_people_intro_video(
        self,
        *,
        clip_id: str,
        youtube_id: str | None,
        local_video_path: Path | None,
        title: str,
        description: str,
        event_id: str | None,
        candidate_hint: str,
        event_title: str | None = None,
        model: str = "gemini-4-hydrogen",
    ) -> dict[str, Any]:
        """Inspect opening 0-35s (or YouTube URL) + Google Search posted competition results via gemini-4-hydrogen."""
        ck = hashlib.sha256(f"{clip_id}|people|r3_v2|{model}|{candidate_hint}".encode("utf-8")).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        ev_hint = get_event_results_search_hint(event_id, event_title)
        schema = {
            "type": "object",
            "properties": {
                "dancer_arrangement": {
                    "type": "string",
                    "enum": ["two_dancers", "solo_dancer", "multi_couple_rotating", "team_group", "non_dance"],
                },
                "on_screen_text": {"type": "string"},
                "mc_announced_names": {"type": "string"},
                "competition_results_match": {"type": "string"},
                "source_url": {"type": "string"},
                "visual_cue": {"type": "string"},
                "identified_full_names": {"type": "array", "items": {"type": "string"}},
                "unresolved_first_names": {"type": "array", "items": {"type": "string"}},
                "evidence": {"type": "string"},
            },
            "required": [
                "dancer_arrangement",
                "on_screen_text",
                "mc_announced_names",
                "competition_results_match",
                "source_url",
                "visual_cue",
                "identified_full_names",
                "unresolved_first_names",
                "evidence",
            ],
        }
        prompt = (
            "You are verifying dancer identities for a Lindy Hop archive video clip.\n"
            "STRICT RULE: NEVER guess a dancer's surname from facial appearance alone.\n"
            "Identify full dancer names using ANY of these verifiable sources:\n"
            "1. Visible on-screen lower-third graphics, title cards, or bib/placard text in the video.\n"
            "2. Clear MC audio announcements introducing the competitors.\n"
            "3. Posted competition results on the official event website (or swing dance competition result archives) "
            "matching this event year, division, placement (e.g. 1st/2nd/3rd Place, Finals), and first names—use Google Search "
            "when the title only gives first names and record any matching entry in `competition_results_match` + `source_url`.\n"
            "4. Video title/description or an unambiguous match in the Existing Archive Corpus Partial Matches below.\n\n"
            f"Title: {title}\n"
            f"Event: {event_id or '(unknown)'}\n"
            f"Event Competition Results Guidance: {ev_hint}\n"
            f"Description: {description[:700] or '(none)'}\n"
            f"Existing Archive Corpus Partial Matches:\n{candidate_hint or '(none)'}\n"
        )
        resp = self._post_video_interaction(
            model=model,
            prompt=prompt,
            youtube_id=youtube_id,
            local_video_path=local_video_path,
            processing={"type": "static", "start_offset": "0s", "end_offset": "35s", "fps": 1.0},
            tools=[{"type": "google_search"}, {"type": "url_context"}],
            schema=schema,
            timeout=180,
        )
        parsed = parse_json_from_model_text(extract_interaction_text(resp))
        citations = extract_interaction_citations(resp)
        if citations and not parsed.get("source_url"):
            parsed["source_url"] = citations[0]["url"]
        parsed["citations"] = citations
        tokens = int((resp.get("usage") or {}).get("total_tokens", 0))
        parsed["tokens_used"] = tokens
        self._store_cache(
            cache_key=ck,
            clip_id=clip_id,
            topic="people",
            rung=3,
            model=model,
            response_obj=parsed,
            tokens_used=tokens,
        )
        return parsed

    def locate_aerial_windows(
        self,
        *,
        clip_id: str,
        youtube_id: str | None,
        local_video_path: Path | None,
        title: str,
        exclusion_notes: str,
        model: str = "gemini-4-hydrogen",
    ) -> dict[str, Any]:
        """Step 2A: Coarse 2.0 FPS window localization for partner aerials."""
        ck = hashlib.sha256(f"{clip_id}|aerials|loc|{model}|{exclusion_notes}".encode("utf-8")).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        schema = {
            "type": "object",
            "properties": {
                "windows": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "start_sec": {"type": "number"},
                            "end_sec": {"type": "number"},
                            "kinematic_summary": {"type": "string"},
                        },
                        "required": ["start_sec", "end_sec", "kinematic_summary"],
                    },
                }
            },
            "required": ["windows"],
        }
        prompt = (
            "Locate every partner AERIAL (air step) in this Lindy Hop video where one dancer is lifted, flipped, "
            "thrown, or carried completely off the floor.\n"
            "Exclude standard kicks, solo jumps, slides, splits, or low floor dips/drops.\n"
            f"{exclusion_notes}\n"
            "Return tight `start_sec` and `end_sec` timestamps in seconds plus a brief `kinematic_summary`.\n"
            f"Clip title: {title}"
        )
        resp = self._post_video_interaction(
            model=model,
            prompt=prompt,
            youtube_id=youtube_id,
            local_video_path=local_video_path,
            processing={"type": "static", "fps": 2.0, "content_layers": ["frames", "audio"]},
            schema=schema,
            timeout=240,
        )
        parsed = parse_json_from_model_text(extract_interaction_text(resp))
        tokens = int((resp.get("usage") or {}).get("total_tokens", 0))
        parsed["tokens_used"] = tokens
        self._store_cache(
            cache_key=ck,
            clip_id=clip_id,
            topic="aerials",
            rung=3,
            model=model,
            response_obj=parsed,
            tokens_used=tokens,
        )
        return parsed

    def classify_aerial_window(
        self,
        *,
        clip_id: str,
        youtube_id: str | None,
        local_video_path: Path | None,
        start_sec: float,
        end_sec: float,
        kinematic_hint: str,
        aerial_catalog_json: str,
        confusion_notes: str,
        model: str = "gemini-4-hydrogen",
    ) -> dict[str, Any]:
        """Step 2B: Zoom into a single candidate aerial window at 6.0 FPS (YouTube URL first, ./backup/ fallback)."""
        pad_st = max(0.0, round(start_sec - 1.0, 1))
        pad_et = round(end_sec + 1.2, 1)
        ck = hashlib.sha256(
            f"{clip_id}|aerials|win|{pad_st}-{pad_et}|{model}|{confusion_notes}".encode("utf-8")
        ).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        schema = {
            "type": "object",
            "properties": {
                "is_valid_aerial": {"type": "boolean"},
                "primary_aerial_id": {"type": "string"},
                "refined_start_sec": {"type": "number"},
                "refined_end_sec": {"type": "number"},
                "confidence": {"type": "number"},
                "candidate_options": {"type": "array", "items": {"type": "string"}},
                "visual_cue": {"type": "string"},
            },
            "required": [
                "is_valid_aerial",
                "primary_aerial_id",
                "refined_start_sec",
                "refined_end_sec",
                "confidence",
                "candidate_options",
                "visual_cue",
            ],
        }
        prompt = (
            f"Classify the aerial between {pad_st}s and {pad_et}s.\n"
            f"Coarse pass observation: {kinematic_hint}\n\n"
            f"AERIALS CATALOG (choose strictly from these `id` slugs, or `unknown`):\n{aerial_catalog_json}\n\n"
            f"DISAMBIGUATION RULES:\n{confusion_notes or '(none)'}\n"
            "If slow-motion review shows this is a dip/drop rather than an airborne lift, set `is_valid_aerial: false`."
        )
        resp = self._post_video_interaction(
            model=model,
            prompt=prompt,
            youtube_id=youtube_id,
            local_video_path=local_video_path,
            processing={
                "type": "static",
                "start_offset": f"{pad_st}s",
                "end_offset": f"{pad_et}s",
                "fps": 6.0,
                "content_layers": ["frames"],
            },
            schema=schema,
            timeout=180,
        )
        parsed = parse_json_from_model_text(extract_interaction_text(resp))
        tokens = int((resp.get("usage") or {}).get("total_tokens", 0))
        parsed["tokens_used"] = tokens
        self._store_cache(
            cache_key=ck,
            clip_id=clip_id,
            topic="aerials",
            rung=4,
            model=model,
            response_obj=parsed,
            tokens_used=tokens,
        )
        return parsed

    def detect_catalog_topic_in_video(
        self,
        *,
        clip_id: str,
        topic: str,
        default_mode: str,
        youtube_id: str | None,
        local_video_path: Path | None,
        title: str,
        description: str,
        catalog_json: str,
        rules_notes: str,
        model: str = "gemini-4-hydrogen",
    ) -> dict[str, Any]:
        """Generic topic-scoped video detector for jazz, routines, historical_clips, or events."""
        ck = hashlib.sha256(f"{clip_id}|{topic}|r3|{model}|{rules_notes}".encode("utf-8")).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        schema = {
            "type": "object",
            "properties": {
                "whole_clip_ids": {"type": "array", "items": {"type": "string"}},
                "segments": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "tag_id": {"type": "string"},
                            "start_sec": {"type": "number"},
                            "end_sec": {"type": "number"},
                            "confidence": {"type": "number"},
                            "visual_cue": {"type": "string"},
                        },
                        "required": ["tag_id", "start_sec", "end_sec", "confidence", "visual_cue"],
                    },
                },
                "confidence": {"type": "number"},
                "evidence": {"type": "string"},
            },
            "required": ["whole_clip_ids", "segments", "confidence", "evidence"],
        }
        prompt = (
            f"Analyze this Lindy Hop / swing dance video specifically for topic `{topic}` (preferred mode: `{default_mode}`).\n"
            f"Match ONLY existing catalog `id` slugs below (do not invent slugs outside this catalog):\n{catalog_json}\n\n"
            f"Disambiguation rules:\n{rules_notes or '(none)'}\n"
            f"Title: {title}\nDescription: {description[:600] or '(none)'}"
        )
        resp = self._post_video_interaction(
            model=model,
            prompt=prompt,
            youtube_id=youtube_id,
            local_video_path=local_video_path,
            schema=schema,
            timeout=240,
        )
        parsed = parse_json_from_model_text(extract_interaction_text(resp))
        tokens = int((resp.get("usage") or {}).get("total_tokens", 0))
        parsed["tokens_used"] = tokens
        self._store_cache(
            cache_key=ck,
            clip_id=clip_id,
            topic=topic,
            rung=3,
            model=model,
            response_obj=parsed,
            tokens_used=tokens,
        )
        return parsed

    def recognize_music_in_video(
        self,
        *,
        clip_id: str,
        youtube_id: str | None,
        local_video_path: Path | None,
        title: str,
        description: str = "",
        event_id: str | None = None,
        songs_catalog_json: str = "[]",
        performers_catalog_json: str = "",
        bands_catalog_json: str = "",
        start_sec: float | None = None,
        end_sec: float | None = None,
        model: str = "gemini-4-hydrogen",
    ) -> dict[str, Any]:
        """Single-pass joint Song + Performers recognition via gemini-4-hydrogen (audio + 0.2 fps frames + Google Search)."""
        raw_ck = f"{clip_id}|music|v2|{model}"
        if start_sec is not None or end_sec is not None:
            raw_ck += f"|{start_sec}-{end_sec}"
        ck = hashlib.sha256(raw_ck.encode("utf-8")).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        eff_performers_json = performers_catalog_json or bands_catalog_json or "[]"

        schema = {
            "type": "object",
            "properties": {
                "has_music": {"type": "boolean"},
                "is_multi_song": {"type": "boolean"},
                "detections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "start_sec": {"type": "number"},
                            "end_sec": {"type": "number"},
                            "song_title": {"type": "string"},
                            "matched_song_id": {"type": "string"},
                            "song_confidence": {"type": "number"},
                            "song_alternatives": {"type": "array", "items": {"type": "string"}},
                            "performers": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string"},
                                        "kind": {"type": "string", "enum": ["band", "person"]},
                                        "matched_id": {"type": "string"},
                                    },
                                    "required": ["name", "kind", "matched_id"],
                                },
                            },
                            "performers_confidence": {"type": "number"},
                            "performer_alternatives": {"type": "array", "items": {"type": "string"}},
                            "performance_type": {"type": "string", "enum": ["recorded", "live", "unknown"]},
                            "heard_lyrics_or_mc": {"type": "string"},
                            "arrangement_cue": {"type": "string"},
                        },
                        "required": [
                            "start_sec",
                            "end_sec",
                            "song_title",
                            "matched_song_id",
                            "song_confidence",
                            "song_alternatives",
                            "performers",
                            "performers_confidence",
                            "performer_alternatives",
                            "performance_type",
                            "heard_lyrics_or_mc",
                            "arrangement_cue",
                        ],
                    },
                },
                "source_url": {"type": "string"},
                "evidence": {"type": "string"},
            },
            "required": ["has_music", "is_multi_song", "detections", "source_url", "evidence"],
        }

        processing: dict[str, Any] = {
            "type": "static",
            "fps": 0.2,
            "content_layers": ["frames", "audio"],
        }
        if start_sec is not None:
            processing["start_offset"] = f"{int(round(start_sec))}s"
        if end_sec is not None:
            processing["end_offset"] = f"{int(round(end_sec))}s"

        prompt = (
            "You are identifying the swing/jazz song(s) and performing artist/band/soloist(s) in a Lindy Hop archive video clip.\n"
            "STRICT ANTI-HALLUCINATION RULES:\n"
            "1. Report `song_confidence` and `performers_confidence` independently (0.0 to 1.0).\n"
            "2. Split duets, guest vocalists, and featured soloists into separate entries inside `performers` "
            "(e.g. 'Ella Fitzgerald & Louis Armstrong' -> two `kind: \"person\"` items; 'Count Basie & His Orchestra' -> "
            "one `kind: \"band\"` item; 'Ivie Anderson & The Crinoline Choir' -> one `kind: \"person\"` + one `kind: \"band\"`).\n"
            "   Use `kind: \"person\"` for individual musicians/vocalists/soloists and `kind: \"band\"` for orchestras/combos/ensembles/choirs.\n"
            "3. NEVER guess a specific cover band or performer when a common jazz standard is played and the recording or live performers "
            "cannot be distinguished—leave `performers: []` (or set `performers_confidence < 0.6`) and list plausible names in `performer_alternatives`.\n"
            "4. Check for live musicians on stage, stage banners/drumhead logos, MC announcements, opening title cards, "
            "and YouTube description credits (use Google Search to verify lyrics, recording credits, or festival live band lineups).\n"
            "5. Return a single whole-clip detection (`start_sec: 0, end_sec: 0`, `is_multi_song: false`) when one song "
            "plays throughout, or distinct `[start_sec, end_sec]` windows when multiple songs play in sequence.\n"
            "6. Set `has_music: false` and `detections: []` for pure spoken interviews / non-music clips.\n\n"
            "Prefer existing catalog `id` values in `matched_song_id` and `performers[*].matched_id` when matching an existing entry, "
            "otherwise leave `matched_song_id` / `matched_id` as `\"\"` and provide the canonical title/name.\n\n"
            f"Clip Title: {title}\n"
            f"Event ID: {event_id or '(unknown)'}\n"
            f"YouTube Description: {description[:900] or '(none)'}\n"
            f"Existing Songs Catalog: {songs_catalog_json}\n"
            f"Existing Performers Catalog (people + bands): {eff_performers_json}\n"
        )

        resp = self._post_video_interaction(
            model=model,
            prompt=prompt,
            youtube_id=youtube_id,
            local_video_path=local_video_path,
            processing=processing,
            tools=[{"type": "google_search"}],
            schema=schema,
            timeout=240,
        )
        parsed = parse_json_from_model_text(extract_interaction_text(resp))
        citations = extract_interaction_citations(resp)
        if citations and not parsed.get("source_url"):
            parsed["source_url"] = citations[0]["url"]
        parsed["citations"] = citations
        tokens = int((resp.get("usage") or {}).get("total_tokens", 0))
        parsed["tokens_used"] = tokens
        self._store_cache(
            cache_key=ck,
            clip_id=clip_id,
            topic="music",
            rung=3,
            model=model,
            response_obj=parsed,
            tokens_used=tokens,
        )
        return parsed
