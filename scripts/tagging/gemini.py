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

    def _video_block(
        self,
        *,
        youtube_id: str | None,
        local_video_path: Path | None,
        require_files_api: bool = False,
        processing: dict[str, Any] | str | None = None,
        resolution: str | None = None,
    ) -> dict[str, Any]:
        """
        Build a video input block:
        - Uses public YouTube URL directly on Interactions API when ./backup/ is absent or custom processing isn't needed.
        - Uses local ./backup/ via Files API (or inline <14MB) when custom FPS/offset processing or Decisions API is used.
        """
        has_local = local_video_path is not None and local_video_path.is_file()
        block: dict[str, Any] = {"type": "video"}
        if has_local and (require_files_api or processing is not None or not youtube_id):
            assert local_video_path is not None
            mime_type = guess_video_mime_type(local_video_path)
            if local_video_path.stat().st_size <= INLINE_MAX_BYTES and processing is None:
                block["data"] = base64.b64encode(local_video_path.read_bytes()).decode("ascii")
                block["mime_type"] = mime_type
            else:
                uri, resolved_mime = self.ensure_uploaded_file_uri(local_video_path)
                block["uri"] = uri
                block["mime_type"] = resolved_mime
            if processing is not None:
                block["processing"] = processing
        elif youtube_id:
            if require_files_api:
                raise ValueError("gemini-decision-1 requires a local ./backup/ file; use --escalate video for YouTube-URL-only clips.")
            block["uri"] = f"https://www.youtube.com/watch?v={youtube_id}"
        else:
            raise ValueError("Clip has neither a youtube_id nor a local ./backup/ file.")

        if resolution is not None:
            block["resolution"] = resolution
        return block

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
        model: str = "gemini-4-hydrogen",
    ) -> dict[str, Any]:
        """Inspect opening 0-35s (when local backup present) or YouTube URL via gemini-4-hydrogen for MC/lower-thirds."""
        ck = hashlib.sha256(f"{clip_id}|people|r3|{model}|{candidate_hint}".encode("utf-8")).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        has_local = local_video_path is not None and local_video_path.is_file()
        v_block = self._video_block(
            youtube_id=youtube_id,
            local_video_path=local_video_path,
            processing={"type": "static", "start_offset": "0s", "end_offset": "35s", "fps": 1.0} if has_local else None,
        )
        schema = {
            "type": "object",
            "properties": {
                "dancer_arrangement": {
                    "type": "string",
                    "enum": ["two_dancers", "solo_dancer", "multi_couple_rotating", "team_group", "non_dance"],
                },
                "on_screen_text": {"type": "string"},
                "mc_announced_names": {"type": "string"},
                "visual_cue": {"type": "string"},
                "identified_full_names": {"type": "array", "items": {"type": "string"}},
                "unresolved_first_names": {"type": "array", "items": {"type": "string"}},
                "evidence": {"type": "string"},
            },
            "required": [
                "dancer_arrangement",
                "on_screen_text",
                "mc_announced_names",
                "visual_cue",
                "identified_full_names",
                "unresolved_first_names",
                "evidence",
            ],
        }
        prompt = (
            "You are verifying dancer identities for a Lindy Hop archive video clip.\n"
            "STRICT RULE: NEVER guess a dancer's surname from facial appearance alone.\n"
            "Only include a full name in `identified_full_names` when explicitly supported by visible on-screen text, "
            "clear MC audio announcement, video title/description, or exact match to the candidate roster below.\n\n"
            f"Title: {title}\n"
            f"Event: {event_id or '(unknown)'}\n"
            f"Description: {description[:700] or '(none)'}\n"
            f"Candidate Roster Hints:\n{candidate_hint or '(none)'}\n"
        )
        resp = self._rest_json(
            "POST",
            f"{GEMINI_API_BASE}/v1beta/interactions",
            payload={
                "model": model,
                "input": [v_block, {"type": "text", "text": prompt}],
                "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
                "store": False,
            },
            timeout=180,
        )
        parsed = parse_json_from_model_text(extract_interaction_text(resp))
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

        has_local = local_video_path is not None and local_video_path.is_file()
        v_block = self._video_block(
            youtube_id=youtube_id,
            local_video_path=local_video_path,
            processing={"type": "static", "fps": 2.0, "content_layers": ["frames", "audio"]} if has_local else None,
        )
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
        resp = self._rest_json(
            "POST",
            f"{GEMINI_API_BASE}/v1beta/interactions",
            payload={
                "model": model,
                "input": [v_block, {"type": "text", "text": prompt}],
                "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
                "store": False,
            },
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
        """Step 2B: Zoom into a single candidate aerial window (at 6.0 FPS when local file exists)."""
        pad_st = max(0.0, round(start_sec - 1.0, 1))
        pad_et = round(end_sec + 1.2, 1)
        ck = hashlib.sha256(
            f"{clip_id}|aerials|win|{pad_st}-{pad_et}|{model}|{confusion_notes}".encode("utf-8")
        ).hexdigest()
        cached = self._lookup_cache(ck)
        if cached is not None:
            return cached

        has_local = local_video_path is not None and local_video_path.is_file()
        v_block = self._video_block(
            youtube_id=youtube_id,
            local_video_path=local_video_path,
            processing={
                "type": "static",
                "start_offset": f"{pad_st}s",
                "end_offset": f"{pad_et}s",
                "fps": 6.0,
                "content_layers": ["frames"],
            }
            if has_local
            else None,
        )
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
        resp = self._rest_json(
            "POST",
            f"{GEMINI_API_BASE}/v1beta/interactions",
            payload={
                "model": model,
                "input": [v_block, {"type": "text", "text": prompt}],
                "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
                "store": False,
            },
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

        v_block = self._video_block(youtube_id=youtube_id, local_video_path=local_video_path)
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
        resp = self._rest_json(
            "POST",
            f"{GEMINI_API_BASE}/v1beta/interactions",
            payload={
                "model": model,
                "input": [v_block, {"type": "text", "text": prompt}],
                "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
                "store": False,
            },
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
