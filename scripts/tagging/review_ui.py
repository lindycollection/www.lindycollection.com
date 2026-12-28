#!/usr/bin/env python3
"""Multi-topic browser Review Studio backed directly by SQLite and controlled YouTube IFrame API (YT.Player) embeds."""

from __future__ import annotations

from collections import deque
from difflib import SequenceMatcher
import hmac
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
import webbrowser

from scripts.tagging import (
    CATALOG_COLLECTIONS,
    DEFAULT_SQLITE_PATH,
    DEFAULT_WORKSPACE_DIR,
    REPO_ROOT,
    TOPIC_META,
    TOPICS,
)
from scripts.tagging.applier import apply_approved_proposals
from scripts.tagging.db import (
    fetch_yt_description,
    get_cached_local_backups,
    get_status_dashboard,
    load_frontmatter,
    now_utc_iso,
    open_workspace_db,
    resolve_backup_media_path,
    resolve_yt_cookies_path,
    scan_local_backups,
    sync_workspace,
    upsert_proposal,
)
from scripts.tagging.gemini import GeminiValidator, resolve_gemini_api_key
from scripts.tagging.knowledge import (
    KnowledgeStore,
    get_cached_knowledge_store,
    get_cached_knowledge_store_with_version,
    invalidate_knowledge_store_cache,
    load_knowledge_store,
    normalize_ascii,
    persist_feedback_learning,
    slugify_id,
    update_cached_knowledge_store_from_feedback,
)
from scripts.tagging.topics import format_mmss, run_proposer_for_topic
from scripts.tagging.topics.music import normalize_music_payload, normalize_music_signals
from scripts.tagging.topics.people import (
    bootstrap_archive_people,
    extract_full_names_from_description,
    is_full_person_name_token,
    parse_clip_title_structure,
    resolve_couple_tokens,
)
from scripts.youtube_api import (
    YouTubeApiError,
    fetch_youtube_videos_batch,
    get_cached_backup_files_by_id,
    index_backup_files_by_id,
    invalidate_backup_index_cache,
    is_allowed_local_cors_origin,
    is_youtube_rate_limit_error,
    resolve_backup_dir,
    resolve_youtube_api_key,
    stream_media_file_http,
)

_DEFAULT_FETCH_YT_DESCRIPTION = fetch_yt_description

STUDIO_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lindy Collection — Multi-Topic Tagging Studio</title>
<style>
  :root {
    --bg: #0f172a; --panel: #1e293b; --border: #334155; --text: #f1f5f9; --muted: #94a3b8;
    --accent: #38bdf8; --green: #22c55e; --green-bg: rgba(34,197,94,0.14);
    --yellow: #eab308; --yellow-bg: rgba(234,179,8,0.14);
    --amber: #f97316; --amber-bg: rgba(249,115,22,0.15);
    --red: #ef4444; --red-bg: rgba(239,68,68,0.15);
  }
  * { box-sizing: border-box; }
  [hidden] { display: none !important; }
  body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); font-size: 13.5px; }
  header.topbar {
    position: sticky; top: 0; z-index: 40; background: #0b1120; border-bottom: 1px solid var(--border);
    padding: 10px 16px; display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
  }
  .row-flex { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
  select, input[type="text"], input[type="password"] {
    background: #0f172a; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 5px 9px; font-size: 13px;
  }
  button {
    background: #334155; color: var(--text); border: 1px solid #475569; border-radius: 6px;
    padding: 5px 10px; font-size: 12.5px; cursor: pointer; font-weight: 600;
  }
  button:hover { background: #475569; }
  button.active-topic { background: var(--accent); color: #0f172a; border-color: var(--accent); }
  button.btn-primary { background: #0284c7; border-color: #0369a1; }
  button.btn-accept { background: #15803d; border-color: #16a34a; }
  button.btn-partial { background: #a16207; border-color: #ca8a04; }
  button.btn-reject { background: #991b1b; border-color: #dc2626; }
  button.btn-gemini { background: #6d28d9; border-color: #7c3aed; }
  .subbar {
    background: #111827; border-bottom: 1px solid var(--border); padding: 8px 16px;
    display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between;
  }
  .tab-btn.active { background: #e2e8f0; color: #0f172a; border-color: #e2e8f0; }
  .tab-btn.tab-live { border-color: #a855f7; color: #e9d5ff; background: rgba(126,34,206,0.22); }
  .tab-btn.tab-live.active { background: #c084fc; color: #0f172a; border-color: #c084fc; }
  .job-panel {
    background: #111827; border: 1px solid #4c1d95; border-radius: 9px; padding: 10px 12px; margin-bottom: 11px;
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
  }
  .job-strip {
    display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
    margin-bottom: 6px; padding: 4px 8px; border-radius: 6px; font-size: 11.8px; font-weight: 600;
  }
  .job-strip-running { background: rgba(124,58,237,0.22); border: 1px solid #8b5cf6; color: #ddd6fe; }
  .job-strip-queued { background: rgba(56,189,248,0.14); border: 1px solid #0284c7; color: #bae6fd; }
  .job-strip-completed { background: var(--green-bg); border: 1px solid #15803d; color: #bbf7d0; }
  .job-strip-error { background: var(--red-bg); border: 1px solid #dc2626; color: #fecaca; }
  .kbd { background: #0f172a; border: 1px solid #475569; border-radius: 4px; padding: 1px 5px; font-size: 11px; font-family: monospace; }
  .workspace-grid {
    display: grid; grid-template-columns: 1fr 450px; gap: 16px;
    max-width: 1640px; margin: 0 auto; padding: 14px 16px 60px; align-items: start;
  }
  @media (max-width: 1180px) { .workspace-grid { grid-template-columns: 1fr; } }
  .banner { padding: 9px 12px; border-radius: 7px; margin-bottom: 10px; background: #1e3a8a; border: 1px solid #3b82f6; }
  .yt-api-reminder {
    padding: 9px 12px; border-radius: 8px; margin-bottom: 10px;
    background: rgba(234,179,8,0.12); border: 1px solid #ca8a04; color: #fef08a;
    display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; justify-content: space-between; font-size: 12.4px;
  }
  .yt-api-reminder a { color: #7dd3fc; text-decoration: underline; font-weight: 600; }
  .yt-api-reminder code { background: rgba(15,23,42,0.7); padding: 1px 5px; border-radius: 4px; color: #f8fafc; }
  .card-row {
    display: grid; grid-template-columns: 224px 1fr 270px; gap: 12px;
    background: var(--panel); border: 1px solid var(--border); border-radius: 9px;
    padding: 10px 12px; margin-bottom: 9px; align-items: center;
  }
  .card-row.focused { outline: 2px solid var(--accent); border-color: var(--accent); }
  .card-row.dec-accepted, .card-row.dec-revised, .card-row.dec-applied { border-left: 5px solid var(--green); }
  .card-row.dec-rejected { border-left: 5px solid var(--red); opacity: 0.72; }
  .thumbs { display: flex; gap: 3px; position: relative; cursor: pointer; }
  .thumbs img { width: 72px; height: 46px; object-fit: cover; border-radius: 4px; background: #0f172a; border: 1px solid #334155; }
  .thumbs .play-badge {
    position: absolute; bottom: 3px; right: 4px; background: rgba(15,23,42,0.9);
    border: 1px solid #475569; border-radius: 4px; padding: 1px 5px; font-size: 10.5px;
  }
  .title-line { font-weight: 700; font-size: 13.8px; margin-bottom: 3px; }
  .meta-line { color: var(--muted); font-size: 11.8px; margin-bottom: 6px; display: flex; gap: 7px; flex-wrap: wrap; }
  .pill { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: 999px; font-size: 11.8px; font-weight: 600; }
  .pill-cat { background: var(--green-bg); color: #86efac; border: 1px solid #166534; }
  .pill-queued { background: rgba(56,189,248,0.16); color: #7dd3fc; border: 1px solid #0284c7; }
  .pill-stub { background: var(--yellow-bg); color: #fde047; border: 1px solid #854d0e; }
  .pill-empty { background: rgba(148,163,184,0.16); color: #cbd5e1; border: 1px solid #475569; }
  .pill-tier-high_confidence, .pill-tier-gemini_verified { background: var(--green-bg); color: #86efac; }
  .pill-tier-partnership_inferred { background: var(--yellow-bg); color: #fde047; }
  .pill-tier-needs_escalation, .pill-tier-unreviewed { background: var(--amber-bg); color: #fdba74; }
  .warn-box { margin-top: 6px; padding: 5px 8px; border-radius: 6px; background: var(--amber-bg); border: 1px solid #c2410c; font-size: 12px; }
  .staged-box { margin-top: 6px; padding: 5px 8px; border-radius: 6px; background: var(--green-bg); border: 1px solid #15803d; font-size: 12px; color: #bbf7d0; }
  .pill-draft { background: rgba(56,189,248,0.16); color: #7dd3fc; border: 1px solid #0284c7; }
  .cand-chips { margin-top: 6px; display: flex; gap: 5px; flex-wrap: wrap; align-items: center; font-size: 11.8px; }
  .cand-chip { background: #0f172a; border: 1px solid #475569; border-radius: 5px; padding: 2px 7px; cursor: pointer; }
  .cand-chip:hover, .cand-chip.selected { border-color: var(--accent); color: var(--accent); background: rgba(56,189,248,0.14); }
  .edit-box { margin-top: 8px; padding: 10px 12px; background: #0f172a; border: 1px solid #475569; border-radius: 8px; }
  .card-row > .edit-box { grid-column: 1 / -1; margin-top: 4px; }
  .mode-pill-group { display: inline-flex; background: #1e293b; border: 1px solid #475569; border-radius: 7px; padding: 2px; gap: 2px; }
  .mode-pill-btn { background: transparent; border: none; color: var(--muted); padding: 4px 10px; border-radius: 5px; font-size: 12.3px; font-weight: 600; cursor: pointer; }
  .mode-pill-btn:hover { background: rgba(148,163,184,0.12); color: var(--text); }
  .mode-pill-btn.active { background: var(--accent); color: #0f172a; }
  .music-seg-card {
    background: #131c2e; border: 1px solid #334155; border-radius: 7px;
    padding: 7px 9px; margin-bottom: 6px; display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-start;
  }
  .music-seg-empty {
    padding: 10px 12px; border: 1px dashed #475569; border-radius: 7px;
    color: var(--muted); font-size: 12.5px; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  }
  .ac-stack { display: inline-flex; flex-direction: column; gap: 4px; vertical-align: top; max-width: 100%; }
  .ac-line { position: relative; display: flex; align-items: center; gap: 4px; width: 100%; }
  .ac-line.menu-open, .ac-line:focus-within { z-index: 90; }
  .ac-input { width: 100%; background: #0f172a; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 5px 9px; font-size: 13px; }
  .ac-input:focus { outline: none; border-color: var(--accent); }
  .ac-clear-btn, .ac-browse-btn { padding: 3px 6px; font-size: 11px; background: #1e293b; border: 1px solid #475569; color: var(--muted); flex-shrink: 0; }
  .ac-clear-btn:hover, .ac-browse-btn:hover { background: #334155; color: var(--text); }
  .ac-add-btn { align-self: flex-start; padding: 2px 8px; font-size: 11.5px; background: rgba(56,189,248,0.1); border: 1px dashed #475569; color: #93c5fd; border-radius: 5px; }
  .ac-add-btn:hover { border-color: var(--accent); color: #fff; background: rgba(56,189,248,0.2); }
  .ac-menu { position: absolute; left: 0; right: 0; top: calc(100% + 2px); z-index: 95; background: #0b1120; border: 1px solid var(--accent); border-radius: 6px; max-height: 215px; overflow-y: auto; box-shadow: 0 10px 24px rgba(0,0,0,0.6); }
  .ac-item { padding: 5px 8px; cursor: pointer; display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12.3px; border-bottom: 1px solid rgba(51,65,85,0.4); }
  .ac-item:last-child { border-bottom: none; }
  .ac-item.active, .ac-item:hover { background: rgba(56,189,248,0.2); color: #fff; }
  .ac-item-main { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ac-item-meta { display: inline-flex; align-items: center; flex-shrink: 0; }
  .ac-item-slug { color: var(--muted); font-family: monospace; font-size: 11px; white-space: nowrap; }
  .ac-kbd-hint { color: #7dd3fc; font-size: 10.5px; font-family: monospace; margin-left: 6px; flex-shrink: 0; }
  .music-seg-edit-row { align-items: flex-start; }
  .actions-col { display: flex; flex-direction: column; gap: 5px; align-items: flex-end; }
  aside.player-dock {
    position: sticky; top: 106px; background: #0b1120; border: 1px solid var(--border);
    border-radius: 10px; padding: 12px;
  }
  #ytPlayerWrap { width: 100%; height: 255px; background: #020617; border-radius: 7px; overflow: hidden; display: flex; align-items: center; justify-content: center; color: var(--muted); }
  #ytMountWrap { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; }
</style>
</head>
<body>
<header class="topbar">
  <div class="row-flex">
    <strong style="font-size:15px;">🎷 Multi-Topic Tagging Studio</strong>
    <div class="row-flex" id="topicSwitcher"></div>
    <span id="lblLocalBackups" style="color:var(--muted);font-size:12px;"></span>
  </div>
  <div class="row-flex">
    <select id="selEvent"></select>
    <select id="selScope">
      <option value="">All Scopes</option>
      <option value="couple">Couple (2-Dancer)</option>
      <option value="solo">Solo</option>
      <option value="team">Team</option>
      <option value="multi_spotlight">Multi-Spotlight</option>
      <option value="other">Other</option>
    </select>
    <button type="button" id="btnRunPropose" class="btn-primary">⚡ Propose Missing</button>
    <button type="button" id="btnFetchYtDesc" title="Fetch missing YouTube descriptions via server-side yt-dlp (uses ~/yt-cookies.txt when present)">📥 YT Desc (15)</button>
    <button type="button" id="btnWebPropose" class="btn-gemini" title="Queue 15 unique unresolved clips for official event website &amp; competition results search (click multiple times to queue more without overlap)">🌐 Web (+15)</button>
    <button type="button" id="btnVideoPropose" class="btn-gemini" title="Queue 15 unique unresolved clips for Gemini Hydrogen YouTube video inspection (click multiple times to queue more without overlap)">✨ Video (+15)</button>
    <input type="password" id="inpApiKey" placeholder="Optional GEMINI_API_KEY" style="width:165px;">
    <button type="button" id="btnBulkGreen" class="btn-accept">✓ Complete Visible Green</button>
    <button type="button" id="btnApply" class="btn-primary">💾 Apply Approved (0)</button>
  </div>
</header>

<div class="subbar">
  <div class="row-flex" id="viewTabs"></div>
  <div class="row-flex" style="color:var(--muted);font-size:11.8px;">
    Keys: <span class="kbd">J</span>/<span class="kbd">K</span> Move
    <span class="kbd">Space</span> Play/Loop
    <span class="kbd">A</span> Complete
    <span class="kbd">P</span> Partial
    <span class="kbd">N</span> None→Complete
    <span class="kbd">E</span> Edit
    <span class="kbd">R</span> Reject
  </div>
</div>

<div class="workspace-grid">
  <section>
    <div id="ytApiKeyReminder" class="yt-api-reminder" hidden>
      <div style="flex:1 1 520px;line-height:1.45;">
        <strong>🔑 Tip: Set <code>YOUTUBE_API_KEY</code> to avoid YouTube bot flags</strong> —
        <code>📥 YT Desc</code> is currently falling back to <code>yt-dlp</code>.
        Get a free key (10,000 units/day; 1 unit = 50 videos):
        <a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com" target="_blank" rel="noopener">1. Enable YouTube Data API v3 ↗</a> ·
        <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noopener">2. Create API Key ↗</a> ·
        <a href="https://developers.google.com/youtube/v3/getting-started" target="_blank" rel="noopener">Docs ↗</a>
        <span style="color:var(--muted);">— save permanently in <code>~/.config/lindycollection/config.yaml</code> (<code>youtube_api_key: "..."</code>) or export <code>YOUTUBE_API_KEY</code>.</span>
      </div>
      <div class="row-flex">
        <input type="password" id="inpYtApiKey" placeholder="Or paste YOUTUBE_API_KEY for this session…" style="width:235px;">
        <button type="button" id="btnDismissYtApiReminder" title="Dismiss reminder for this browser session" style="padding:3px 8px;">✕</button>
      </div>
    </div>
    <div id="statusBanner" class="banner" hidden></div>
    <datalist id="dlCurrentCatalog"></datalist>
    <datalist id="dlSongsCatalog"></datalist>
    <datalist id="dlBandsCatalog"></datalist>
    <datalist id="dlPerformersCatalog"></datalist>
    <datalist id="dlPeopleCatalog"></datalist>
    <div id="rowsList"></div>
  </section>

  <aside class="player-dock">
    <div class="row-flex" style="justify-content:space-between;margin-bottom:7px;">
      <strong id="dockTitle" style="font-size:12.8px;max-width:250px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">Select a clip or press Space</strong>
      <div class="row-flex">
        <button type="button" id="btnToggleSource" hidden style="font-size:11px;padding:2px 7px;"></button>
        <a id="dockYtLink" href="#" target="_blank" rel="noopener" hidden style="color:var(--accent);font-size:11.5px;">YouTube ↗</a>
      </div>
    </div>
    <div id="ytPlayerWrap">
      <video id="localVideoPlayer" controls playsinline style="width:100%;height:100%;background:#000;" hidden></video>
      <div id="ytMountWrap">
        <div id="ytPlayerTarget">Click any thumbnail or press Space to load player</div>
      </div>
    </div>
    <div class="row-flex" style="justify-content:space-between;margin-top:8px;">
      <div class="row-flex">
        <button type="button" id="btnPlayReplay">↺ Replay</button>
        <button type="button" data-rate="1">1x</button>
        <button type="button" data-rate="0.5">0.5x</button>
        <button type="button" data-rate="0.25">0.25x</button>
        <label style="font-size:12px;"><input type="checkbox" id="chkLoop" checked> Loop</label>
      </div>
      <span id="dockTimecode" style="font-family:monospace;font-size:12px;color:var(--muted);">0:00.0</span>
    </div>
    <div class="row-flex" style="margin-top:7px;justify-content:space-between;" id="dockSegmentTools">
      <div class="row-flex">
        <span style="font-size:11.5px;color:var(--muted);">Window:</span>
        <button type="button" id="btnSetStartNow" title="Set window start to current player time">[ Start=Now</button>
        <button type="button" id="btnSetEndNow" title="Set window end to current player time">] End=Now</button>
      </div>
      <button type="button" id="btnAddSegAtTime">+ New Window Here</button>
    </div>
  </aside>
</div>

<script>
let state = {
  topic: "people", event: "", scope: "", view: "pending",
  topicsMeta: {}, events: [], catalogByTopic: {}, queuedStubs: {}, queuedStubsByCol: {}, items: [], counts: {},
  approvedUnappliedTotal: 0, focusIdx: 0, editingKey: null,
  ytPlayer: null, ytReady: false, ytApiRequested: false, activeVideoId: "", activeClipItem: null,
  playerMode: "none", activeLocalClipId: "", unsupportedLocalClips: new Set(), localLoadSeq: 0,
  loopBounds: null, pollTimer: null, hasYoutubeDataApi: false, ytDescBatchLimit: 15,
  jobsSummary: { running: 0, running_web: 0, running_video: 0, queued: 0, queued_web: 0, queued_video: 0, in_process_total: 0, completed: 0, errors: 0, completed_seq: 0, version: 0 },
  activeByClip: {}, inProcessFilter: "all", inProcessModeFilter: "all",
  jobsPollTimer: null, lastSeenCompletedSeq: 0, pendingRefreshAfterEdit: false
};

async function enqueueEscalations(payload, openInProcessOnBatch = false) {
  const key = document.getElementById("inpApiKey").value.trim();
  const res = await api("/api/queue-escalations", "POST", { ...payload, api_key: key });
  applyJobsSnapshot(res.jobs_snapshot);
  ensureJobsPolling();
  return res;
}

function applyJobsSnapshot(snap) {
  if (!snap) return;
  state.jobsSummary = snap.summary || state.jobsSummary;
  state.activeByClip = snap.active_by_clip || {};
  state.counts.in_process = state.jobsSummary.in_process_total || 0;
  updateBatchButtonsState();
  renderViewTabs(state.counts);
}

function updateBatchButtonsState() {
  const bWeb = document.getElementById("btnWebPropose");
  const bVid = document.getElementById("btnVideoPropose");
  if (bWeb) {
    bWeb.hidden = (state.topic !== "people");
    const wActive = (state.jobsSummary.running_web || 0) + (state.jobsSummary.queued_web || 0);
    bWeb.textContent = wActive > 0 ? `🌐 Web (+15 · ${wActive} active)` : "🌐 Web (+15)";
  }
  if (bVid) {
    const vActive = (state.jobsSummary.running_video || 0) + (state.jobsSummary.queued_video || 0);
    bVid.textContent = vActive > 0 ? `✨ Video (+15 · ${vActive} active)` : "✨ Video (+15)";
  }
}

function ensureJobsPolling() {
  if (state.jobsPollTimer) return;
  state.jobsPollTimer = setInterval(async () => {
    try {
      const snap = await api("/api/jobs");
      const prevSeq = state.lastSeenCompletedSeq;
      const prevTotal = state.jobsSummary.in_process_total || 0;
      applyJobsSnapshot(snap);
      const newSeq = state.jobsSummary.completed_seq || 0;
      const nowTotal = state.jobsSummary.in_process_total || 0;

      if (newSeq !== prevSeq || state.view === "in_process") {
        state.lastSeenCompletedSeq = newSeq;
        if (state.editingKey !== null) {
          state.pendingRefreshAfterEdit = true;
        } else {
          await fetchItems();
        }
      } else if (state.editingKey === null) {
        renderRows();
      }

      if (nowTotal === 0 && prevTotal === 0 && state.view !== "in_process") {
        clearInterval(state.jobsPollTimer);
        state.jobsPollTimer = null;
      }
    } catch (_) {}
  }, 1200);
}

let _ytApiWaiters = [];
window.onYouTubeIframeAPIReady = function() {
  state.ytReady = true;
  const waiters = _ytApiWaiters.splice(0);
  waiters.forEach(fn => { try { fn(); } catch (_) {} });
};

function ensureYtIframeApiLoaded(onLoaded) {
  if (window.YT && window.YT.Player) {
    state.ytReady = true;
    onLoaded();
    return;
  }
  _ytApiWaiters.push(onLoaded);
  if (!state.ytApiRequested) {
    state.ytApiRequested = true;
    const tag = document.createElement("script");
    tag.src = "https://www.youtube.com/iframe_api";
    tag.onerror = () => {
      state.ytApiRequested = false;
      const waiters = _ytApiWaiters.splice(0);
      waiters.forEach(fn => { try { fn(); } catch (_) {} });
    };
    document.head.appendChild(tag);
  }
}

async function api(url, method = "GET", body = null) {
  const opts = { method, headers: {} };
  if (body !== null) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const r = await fetch(url, opts);
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
  return d;
}

function showBanner(msg) {
  const el = document.getElementById("statusBanner");
  el.textContent = msg; el.hidden = false;
}

function formatMMSS(sec) {
  const s = Math.max(0, Math.round(sec));
  const m = Math.floor(s / 60), r = s % 60;
  return `${m}:${r < 10 ? "0" + r : r}`;
}

function parseSec(str) {
  if (typeof str === "number") return str;
  const p = String(str || "0").trim().split(":").map(Number);
  if (p.length === 2) return p[0] * 60 + p[1];
  if (p.length === 3) return p[0] * 3600 + p[1] * 60 + p[2];
  return parseFloat(str) || 0;
}

function updateSourceToggleButton(it) {
  const btn = document.getElementById("btnToggleSource");
  if (!it || !it.has_local_backup || !it.youtube_id) {
    btn.hidden = true;
    return;
  }
  btn.hidden = false;
  if (state.playerMode === "local") {
    btn.textContent = "💾 Local ⇄ YT";
    btn.title = "Playing local ./backup/ file — click to switch to YouTube embed";
  } else {
    btn.textContent = "▶ YT ⇄ Local";
    btn.title = "Playing YouTube embed — click to switch to local ./backup/ file";
  }
}

document.getElementById("btnToggleSource").onclick = () => {
  if (!state.activeClipItem) return;
  const nextMode = state.playerMode === "local" ? "youtube" : "local";
  loadInYtDock(state.activeClipItem, nextMode);
};

function getCurrentPlayerTime() {
  if (state.playerMode === "local") {
    const v = document.getElementById("localVideoPlayer");
    return (v && !isNaN(v.currentTime)) ? v.currentTime : 0;
  }
  if (state.ytPlayer && state.ytPlayer.getCurrentTime) {
    return state.ytPlayer.getCurrentTime() || 0;
  }
  return 0;
}

function getCurrentPlayerRate() {
  if (state.playerMode === "local") {
    const v = document.getElementById("localVideoPlayer");
    return (v && v.playbackRate) ? v.playbackRate : 1;
  }
  return (state.ytPlayer && state.ytPlayer.getPlaybackRate && state.ytPlayer.getPlaybackRate()) || 1;
}

function setPlayerRate(rate) {
  if (state.playerMode === "local") {
    const v = document.getElementById("localVideoPlayer");
    if (v) v.playbackRate = rate;
    return;
  }
  if (state.ytPlayer && state.ytPlayer.setPlaybackRate) {
    state.ytPlayer.setPlaybackRate(rate);
  }
}

function seekAndPlayPlayer(sec) {
  if (state.playerMode === "local") {
    const v = document.getElementById("localVideoPlayer");
    if (v) {
      v.currentTime = sec;
      v.play().catch(() => {});
    }
    return;
  }
  if (state.ytPlayer && state.ytPlayer.seekTo) {
    state.ytPlayer.seekTo(sec, true);
    state.ytPlayer.playVideo();
  }
}

function loadInYtDock(it, forcedMode = null) {
  if (!it || (!it.youtube_id && !it.has_local_backup)) return;
  state.activeClipItem = it;
  document.getElementById("dockTitle").textContent = it.title;
  const lnk = document.getElementById("dockYtLink");
  if (it.youtube_id) {
    lnk.href = `https://www.youtube.com/watch?v=${encodeURIComponent(it.youtube_id)}`;
    lnk.hidden = false;
  } else {
    lnk.hidden = true;
  }

  const hasWin = it.window_start_sec !== null && it.window_start_sec !== undefined;
  state.loopBounds = hasWin ? [Math.max(0, it.window_start_sec - 0.5), (it.window_end_sec || (it.window_start_sec + 5)) + 0.5] : null;
  const startAt = state.loopBounds ? state.loopBounds[0] : 0;
  const defaultRate = (state.topic === "aerials" && hasWin) ? 0.5 : 1.0;

  const canUseLocal = Boolean(it.has_local_backup) && (
    forcedMode === "local" || !state.unsupportedLocalClips.has(it.clip_id)
  );
  const targetMode = forcedMode ? forcedMode : (canUseLocal ? "local" : "youtube");

  const localVid = document.getElementById("localVideoPlayer");
  const ytMount = document.getElementById("ytMountWrap");

  if (targetMode === "local" && it.has_local_backup) {
    state.playerMode = "local";
    if (state.ytPlayer && state.ytPlayer.pauseVideo) {
      try { state.ytPlayer.pauseVideo(); } catch (_) {}
    }
    ytMount.hidden = true;
    localVid.hidden = false;
    updateSourceToggleButton(it);

    const videoUrl = `/api/backup-video/${encodeURIComponent(it.clip_id)}`;
    if (state.activeLocalClipId !== it.clip_id || localVid.error || localVid.readyState === 0) {
      const seq = ++state.localLoadSeq;
      state.activeLocalClipId = it.clip_id;
      localVid.onerror = () => {
        if (seq !== state.localLoadSeq || !state.activeClipItem || state.activeClipItem.clip_id !== it.clip_id) return;
        const errCode = localVid.error ? localVid.error.code : 0;
        if (errCode === 1) return; // MEDIA_ERR_ABORTED (user switched clips quickly)
        state.activeLocalClipId = "";
        if (errCode === 3 || errCode === 4) {
          // Per-clip codec issue only — never blacklist the whole .mkv/.webm/.mp4 extension
          state.unsupportedLocalClips.add(it.clip_id);
        }
        if (it.youtube_id) {
          const reason = errCode === 2 ? "Local video stream interrupted" : `Browser could not decode local ${it.local_backup_ext || "backup"} codec`;
          showBanner(`${reason} — falling back to YouTube embed (click ▶ YT ⇄ Local to retry).`);
          loadInYtDock(it, "youtube");
        } else {
          showBanner(`Browser could not load local ${it.local_backup_ext || "backup"} file.`);
        }
      };
      localVid.onloadedmetadata = () => {
        if (seq !== state.localLoadSeq) return;
        state.unsupportedLocalClips.delete(it.clip_id);
        localVid.currentTime = startAt;
        localVid.playbackRate = defaultRate;
        localVid.play().catch(() => {});
        startDockPolling();
      };
      localVid.src = videoUrl;
      localVid.load();
    } else {
      localVid.currentTime = startAt;
      localVid.playbackRate = defaultRate;
      localVid.play().catch(() => {});
      startDockPolling();
    }
    return;
  }

  if (!it.youtube_id) return;
  state.playerMode = "youtube";
  localVid.onerror = null;
  localVid.onloadedmetadata = null;
  try { localVid.pause(); } catch (_) {}
  localVid.hidden = true;
  ytMount.hidden = false;
  updateSourceToggleButton(it);

  if (!state.ytPlayer) {
    const pageOrigin = window.location.origin;
    state.activeVideoId = it.youtube_id;
    ensureYtIframeApiLoaded(() => {
      if (state.playerMode !== "youtube" || !state.activeClipItem || state.activeClipItem.youtube_id !== it.youtube_id) return;
      if (!window.YT || !window.YT.Player) {
        ytMount.innerHTML =
          `<iframe width="100%" height="255" referrerpolicy="strict-origin-when-cross-origin" src="https://www.youtube.com/embed/${encodeURIComponent(it.youtube_id)}?autoplay=1&start=${Math.floor(startAt)}&origin=${encodeURIComponent(pageOrigin)}" frameborder="0" allow="autoplay; encrypted-media" allowfullscreen></iframe>`;
        return;
      }
      if (state.ytPlayer) {
        state.ytPlayer.loadVideoById({ videoId: it.youtube_id, startSeconds: startAt });
        return;
      }
      state.ytPlayer = new YT.Player("ytPlayerTarget", {
        width: "100%", height: "255", videoId: it.youtube_id,
        playerVars: { autoplay: 1, start: Math.floor(startAt), rel: 0, modestbranding: 1, origin: pageOrigin },
        events: {
          onReady: (ev) => {
            ev.target.seekTo(startAt, true);
            if (ev.target.setPlaybackRate) ev.target.setPlaybackRate(defaultRate);
            ev.target.playVideo();
            startDockPolling();
          },
          onError: (ev) => {
            showBanner(
              `YouTube embed error (${ev.data}) on ${it.youtube_id} — allow third-party cookies on this studio origin, click YouTube ↗, or add local ./backup/ videos.`
            );
          }
        }
      });
    });
  } else {
    if (state.activeVideoId !== it.youtube_id) {
      state.activeVideoId = it.youtube_id;
      state.ytPlayer.loadVideoById({ videoId: it.youtube_id, startSeconds: startAt });
    } else {
      state.ytPlayer.seekTo(startAt, true);
      state.ytPlayer.playVideo();
    }
    setTimeout(() => { if (state.ytPlayer && state.ytPlayer.setPlaybackRate) state.ytPlayer.setPlaybackRate(defaultRate); }, 250);
  }
}

function loadClipWindowInDock(it, stSec, etSec) {
  if (!it) return;
  loadInYtDock({ ...it, window_start_sec: stSec, window_end_sec: etSec });
}

function startDockPolling() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  state.pollTimer = setInterval(() => {
    if (state.playerMode === "none") return;
    if (state.playerMode === "youtube" && (!state.ytPlayer || !state.ytPlayer.getCurrentTime)) return;
    const t = getCurrentPlayerTime();
    const rate = getCurrentPlayerRate();
    const srcTag = state.playerMode === "local" ? "local" : "YT";
    document.getElementById("dockTimecode").textContent = `${formatMMSS(t)} (${t.toFixed(1)}s · ${rate}x · ${srcTag})`;
    if (state.loopBounds && document.getElementById("chkLoop").checked && t >= state.loopBounds[1]) {
      seekAndPlayPlayer(state.loopBounds[0]);
    }
  }, 150);
}

document.getElementById("btnPlayReplay").onclick = () => {
  if (state.playerMode === "none") return;
  seekAndPlayPlayer(state.loopBounds ? state.loopBounds[0] : 0);
};
document.querySelectorAll("[data-rate]").forEach(b => {
  b.onclick = () => setPlayerRate(parseFloat(b.dataset.rate));
});

document.getElementById("btnSetStartNow").onclick = () => nudgeFocusedInputTime("start");
document.getElementById("btnSetEndNow").onclick = () => nudgeFocusedInputTime("end");
document.getElementById("btnAddSegAtTime").onclick = () => {
  const vis = state.visibleItems || state.items;
  const cur = vis[state.focusIdx];
  if (!cur) return;
  const nowS = getCurrentPlayerTime();
  const rowTopic = cur.item_topic || state.topic;
  state.editingKey = cur.row_key;
  if (rowTopic === "music") {
    const eff = cur.effective_payload || {};
    if (!Array.isArray(cur._musicDraftSegs)) {
      cur._musicDraftSegs = ((eff.segments || []).map(sg => ({
        id: sg.id || "",
        start_time: sg.start_time || "0:00",
        end_time: sg.end_time || "0:30",
        song: sg.song ? tagTitle("songs", sg.song, eff) : "",
        performers: extractPerformersList(sg).map(p => performerTitle(p, eff))
      })));
    }
    cur._musicDraftSegs.push({
      id: "",
      start_time: formatMMSS(Math.max(0, nowS - 1)),
      end_time: formatMMSS(nowS + 25),
      song: "",
      performers: []
    });
    cur._activeMusicSegIdx = cur._musicDraftSegs.length - 1;
    cur._musicMultiMode = true;
  } else {
    cur._draftSeg = { start_time: formatMMSS(Math.max(0, nowS - 1)), end_time: formatMMSS(nowS + 3), tag: "" };
  }
  renderRows();
};

function nudgeFocusedInputTime(whichOrId) {
  const vis = state.visibleItems || state.items;
  const cur = vis[state.focusIdx];
  if (!cur || state.playerMode === "none") return;
  const isStart = (whichOrId === "start" || whichOrId === "edStart");
  const inputId = isStart ? "edStart" : "edEnd";
  const t = formatMMSS(getCurrentPlayerTime());
  const rowTopic = cur.item_topic || state.topic;
  if (rowTopic === "music") {
    const eff = cur.effective_payload || {};
    if (!Array.isArray(cur._musicDraftSegs) || cur._musicDraftSegs.length === 0) {
      const existingSegs = eff.segments || [];
      if (existingSegs.length > 0) {
        cur._musicDraftSegs = existingSegs.map(sg => ({
          id: sg.id || "",
          start_time: sg.start_time || "0:00",
          end_time: sg.end_time || "1:00",
          song: sg.song ? tagTitle("songs", sg.song, eff) : "",
          performers: extractPerformersList(sg).map(p => performerTitle(p, eff))
        }));
      } else {
        const wholeSong = (eff.global && eff.global.song) ? tagTitle("songs", String(eff.global.song), eff) : "";
        const wholePerfs = (eff.global ? extractPerformersList(eff.global) : []).map(p => performerTitle(p, eff));
        cur._musicDraftSegs = [{
          id: "",
          start_time: "0:00",
          end_time: "1:00",
          song: wholeSong,
          performers: wholePerfs
        }];
      }
    }
    const targetIdx = (typeof cur._activeMusicSegIdx === "number" && cur._activeMusicSegIdx >= 0 && cur._activeMusicSegIdx < cur._musicDraftSegs.length)
      ? cur._activeMusicSegIdx
      : (cur._musicDraftSegs.length - 1);
    cur._activeMusicSegIdx = targetIdx;
    if (isStart) cur._musicDraftSegs[targetIdx].start_time = t;
    else cur._musicDraftSegs[targetIdx].end_time = t;
    cur._musicMultiMode = true;
    state.editingKey = cur.row_key;
    renderRows();
    return;
  }
  if (state.editingKey !== cur.row_key) { state.editingKey = cur.row_key; renderRows(); }
  setTimeout(() => { const inp = document.getElementById(inputId); if (inp) inp.value = t; }, 20);
}

function renderTopicSwitcher() {
  const wrap = document.getElementById("topicSwitcher");
  wrap.innerHTML = "";
  Object.entries(state.topicsMeta).forEach(([tKey, meta]) => {
    const b = document.createElement("button");
    b.className = state.topic === tKey ? "active-topic" : "";
    b.textContent = `${meta.emoji} ${meta.label}`;
    b.onclick = () => { state.topic = tKey; state.focusIdx = 0; state.editingKey = null; updateBatchButtonsState(); refreshCatalogDatalist(); fetchItems(); };
    wrap.appendChild(b);
  });
  updateBatchButtonsState();
}

function fillCatalogDatalist(elId, col) {
  const dl = document.getElementById(elId);
  if (!dl) return;
  const baseList = state.catalogByTopic[col] || [];
  const seen = new Set(baseList.map(x => x.id));
  const merged = baseList.slice();
  const qMap = (state.queuedStubsByCol && state.queuedStubsByCol[col]) || (col === state.topic ? state.queuedStubs : {}) || {};
  Object.values(qMap).forEach(q => {
    if (!seen.has(q.id)) { seen.add(q.id); merged.push({ id: q.id, title: q.title, in_catalog: false, queued: true }); }
  });
  const useTitle = (col === "people" || col === "songs" || col === "bands");
  dl.innerHTML = merged.map(x => `<option value="${useTitle ? x.title : x.id}">${x.title} (${x.id})</option>`).join("");
}

function fillPerformersDatalist() {
  const dl = document.getElementById("dlPerformersCatalog");
  if (!dl) return;
  const seen = new Set();
  const merged = [];
  ["bands", "people"].forEach(col => {
    const baseList = state.catalogByTopic[col] || [];
    baseList.forEach(x => {
      if (!seen.has(x.id)) { seen.add(x.id); merged.push({ id: x.id, title: x.title, col }); }
    });
    const qMap = (state.queuedStubsByCol && state.queuedStubsByCol[col]) || {};
    Object.values(qMap).forEach(q => {
      if (!seen.has(q.id)) { seen.add(q.id); merged.push({ id: q.id, title: q.title, col }); }
    });
  });
  dl.innerHTML = merged.map(x => `<option value="${x.title}">${x.col === "bands" ? "🎺" : "🎤"} ${x.title} (${x.id})</option>`).join("");
}

function refreshCatalogDatalist() {
  fillCatalogDatalist("dlCurrentCatalog", state.topic);
  fillCatalogDatalist("dlSongsCatalog", "songs");
  fillCatalogDatalist("dlBandsCatalog", "bands");
  fillCatalogDatalist("dlPeopleCatalog", "people");
  fillPerformersDatalist();
}

function renderViewTabs(counts) {
  const wrap = document.getElementById("viewTabs");
  const s = state.jobsSummary || {};
  const activeCnt = s.in_process_total || 0;
  const inProcLabel = activeCnt > 0
    ? `⏳ In Process (${s.running || 0} run · ${s.queued || 0} queue)`
    : `⏳ In Process (${(s.completed || 0) + (s.errors || 0) > 0 ? "0 active · " + ((s.completed || 0) + (s.errors || 0)) + " done" : "0"})`;
  const defs = [
    ["pending", `Pending Proposals (${counts.pending || 0})`],
    ["green", `🟢 High Conf (${counts.green || 0})`],
    ["yellow", `🟡 Partnership/Rule (${counts.yellow || 0})`],
    ["amber", `🟠 Needs Review (${counts.amber || 0})`],
    ["in_process", inProcLabel],
    ["unreviewed_clips", `Unreviewed Clips (${counts.unreviewed_clips || 0})`],
    ["partial_clips", `◐ Partial Clips (${counts.partial_clips || 0})`],
    ["approved", `✓ Approved (${counts.approved || 0})`]
  ];
  wrap.innerHTML = "";
  defs.forEach(([vKey, lbl]) => {
    const b = document.createElement("button");
    const liveCls = (vKey === "in_process" && activeCnt > 0) ? " tab-live" : "";
    b.className = "tab-btn" + liveCls + (state.view === vKey ? " active" : "");
    b.textContent = lbl;
    b.onclick = () => {
      state.view = vKey; state.focusIdx = 0;
      if (vKey === "in_process") ensureJobsPolling();
      fetchItems();
    };
    wrap.appendChild(b);
  });
  document.getElementById("btnApply").textContent = `💾 Apply Approved (${state.approvedUnappliedTotal})`;
}

function tagTitle(topic, slug, eff) {
  const stub = ((eff && eff.new_stubs) || []).find(s => (!s.collection || s.collection === topic) && s.id === slug);
  if (stub && stub.title) return stub.title;
  const qInfo = queuedStubInfo(topic, slug);
  if (qInfo && qInfo.title) return qInfo.title;
  const found = (state.catalogByTopic[topic] || []).find(x => x.id === slug);
  return found ? found.title : slug;
}

function isInCatalog(topic, slug) {
  return (state.catalogByTopic[topic] || []).some(x => x.in_catalog && x.id === slug);
}

function queuedStubInfo(topic, slug) {
  if (slug === undefined) { slug = topic; topic = state.topic; }
  const byCol = (state.queuedStubsByCol && state.queuedStubsByCol[topic]) || null;
  if (byCol && byCol[slug]) return byCol[slug];
  if (topic === state.topic && state.queuedStubs && state.queuedStubs[slug]) return state.queuedStubs[slug];
  return null;
}

function performerCol(slug, eff) {
  if (isInCatalog("bands", slug)) return "bands";
  if (isInCatalog("people", slug)) return "people";
  const stub = ((eff && eff.new_stubs) || []).find(s => (s.collection === "bands" || s.collection === "people") && s.id === slug);
  if (stub && stub.collection) return stub.collection;
  if (queuedStubInfo("bands", slug)) return "bands";
  if (queuedStubInfo("people", slug)) return "people";
  return "people";
}

function performerIcon(col, slug) {
  if (col === "bands") return "🎺";
  const found = (state.catalogByTopic.people || []).find(x => x.id === slug);
  return (found && found.historical_figure) ? "👤" : "🎤";
}

function performerTitle(slug, eff) {
  return tagTitle(performerCol(slug, eff), slug, eff);
}

function performerKindsMap(eff) {
  const out = {};
  ((eff && eff.new_stubs) || []).forEach(st => {
    if (st && (st.collection === "bands" || st.collection === "people") && st.id) {
      out[st.id] = st.collection;
    }
  });
  return out;
}

function parsePerformersCsv(raw) {
  return String(raw || "").split(/\s*,\s*/).map(s => s.trim()).filter(Boolean);
}

function extractPerformersList(obj) {
  if (!obj) return [];
  if (Array.isArray(obj.performers)) return obj.performers.map(p => String(p)).filter(Boolean);
  if (typeof obj.band === "string" && obj.band.trim()) return [obj.band.trim()];
  if (Array.isArray(obj.band)) return obj.band.map(p => String(p)).filter(Boolean);
  if (Array.isArray(obj.bands)) return obj.bands.map(p => String(p)).filter(Boolean);
  return [];
}

const _ENSEMBLE_SPLIT_JS_RE = /\b(?:orchestra|band|combo|choir|chorus|quartet|quintet|sextet|septet|octet|trio|duo|ensemble|syndicate|big\s+band|jazz\s+band|swing\s+band|rhythm\s+boys|campus\s+five|kiddies|all[- ]?stars|syncopators|stompers|rhythmakers|savoy\s+sultans|messengers|collective|society|ramblers|serenaders|playboys)\b/i;
const _GENRE_DESC_JS_RE = /\b(?:blues|rhythm|swing|jazz|ragtime|gospel|soul|hot|original|new)\b/i;

function splitPerformerAltChip(raw) {
  const clean = String(raw || "").replace(/\s+/g, " ").trim();
  if (!clean) return [];
  const featChunks = clean.split(/\s+(?:feat\.?|featuring|with|w\/)\s+/i);
  const parts = [];
  featChunks.forEach(chunk => {
    const c = chunk.trim();
    if (!c) return;
    if (/\s+(?:&|and)\s+/i.test(c)) {
      if (/\s+(?:&|and)\s+(?:his|her|their)\s+/i.test(c)) {
        parts.push(c);
      } else {
        const sub = c.split(/\s+(?:&|and)\s+/i).map(x => x.trim()).filter(Boolean);
        if (sub.length === 2 && (_GENRE_DESC_JS_RE.test(sub[0]) || _ENSEMBLE_SPLIT_JS_RE.test(sub[0]))) {
          parts.push(c);
        } else if (sub.length === 2 && _ENSEMBLE_SPLIT_JS_RE.test(sub[1]) && sub[1].split(/\s+/).length <= 3) {
          parts.push(...sub);
        } else if (sub.length >= 2 && sub.every(x => x.split(/\s+/).length >= 2) && !sub.some(x => _GENRE_DESC_JS_RE.test(x) || _ENSEMBLE_SPLIT_JS_RE.test(x))) {
          parts.push(...sub);
        } else {
          parts.push(c);
        }
      }
    } else {
      parts.push(c);
    }
  });
  return [...new Set(parts.filter(Boolean))];
}

function normSearchText(s) {
  return String(s || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/['\u2019.]/g, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function getAutocompletePool(poolKind) {
  const seen = new Set();
  const out = [];
  const pushItem = (col, x, isQueued = false) => {
    const id = String(x.id || "").trim();
    const title = String(x.title || id).trim();
    if (!id) return;
    const key = `${col}:${id}`;
    if (seen.has(key)) return;
    seen.add(key);
    const useTitle = (col === "people" || col === "songs" || col === "bands");
    let icon = (state.topicsMeta[col] || {}).emoji || "🏷";
    if (col === "bands") icon = "🎺";
    else if (col === "songs") icon = "🎵";
    else if (col === "people") {
      if (poolKind === "performers") icon = performerIcon("people", id);
      else if (x.historical_figure) icon = "👤";
      else if (Array.isArray(x.categories) && x.categories.includes("musician")) icon = "🎤";
      else icon = "🧑";
    }
    const inCat = Boolean(x.in_catalog) && !isQueued;
    out.push({
      id,
      title,
      value: useTitle ? title : id,
      col,
      icon,
      in_catalog: inCat,
      statusIcon: inCat ? "🟢" : (isQueued ? "🔵" : ""),
      normTitle: normSearchText(title),
      normId: normSearchText(id)
    });
  };
  const cols = poolKind === "performers" ? ["bands", "people"] : [poolKind];
  cols.forEach(col => {
    (state.catalogByTopic[col] || []).forEach(x => pushItem(col, x, false));
    const qMap = (state.queuedStubsByCol && state.queuedStubsByCol[col]) || (col === state.topic ? state.queuedStubs : {}) || {};
    Object.values(qMap).forEach(q => pushItem(col, q, true));
  });
  return out;
}

function rankAutocompleteMatches(pool, query, excludedSet, limit = 10) {
  const qNorm = normSearchText(query);
  if (!qNorm) return [];
  const qWords = qNorm.split(" ").filter(Boolean);
  const hits = [];
  for (let i = 0; i < pool.length; i++) {
    const it = pool[i];
    if (excludedSet && (excludedSet.has(it.normTitle) || excludedSet.has(it.normId))) continue;
    let score = 0;
    if (it.normTitle === qNorm || it.normId === qNorm) score = 100;
    else if (it.normTitle.startsWith(qNorm) || it.normId.startsWith(qNorm)) score = 90;
    else {
      const tWords = it.normTitle.split(" ").filter(Boolean);
      const idWords = it.normId.split(" ").filter(Boolean);
      if (tWords.some(w => w.startsWith(qNorm)) || idWords.some(w => w.startsWith(qNorm))) score = 75;
      else if (qWords.length >= 2 && qWords.every(qw => tWords.some(tw => tw.startsWith(qw)))) score = 72;
      else if (it.normTitle.includes(qNorm) || it.normId.includes(qNorm)) score = 55;
    }
    if (score > 0) hits.push({ item: it, score });
  }
  hits.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    const catDiff = (b.item.in_catalog ? 1 : 0) - (a.item.in_catalog ? 1 : 0);
    if (catDiff !== 0) return catDiff;
    return a.item.title.localeCompare(b.item.title);
  });
  return hits.slice(0, limit).map(h => h.item);
}

function createAutocompleteInputStack(opts) {
  const o = opts || {};
  const poolKind = o.poolKind || state.topic;
  const initialValues = Array.isArray(o.initialValues) ? o.initialValues : [];
  const single = Boolean(o.single);
  const placeholder = o.placeholder || "";
  const width = o.width || "240px";
  const addLabel = o.addLabel || "+ Add another";
  const onSubmit = o.onSubmit || null;
  const onEscape = o.onEscape || null;
  const onChange = o.onChange || null;

  const stackEl = document.createElement("div");
  stackEl.className = "ac-stack";
  stackEl.style.width = width;

  const lines = [];
  let addBtn = null;

  const getExcludedForLine = (curLine) => {
    const s = new Set();
    if (single) return s;
    lines.forEach(ln => {
      if (ln === curLine) return;
      const n = normSearchText(ln.inp.value);
      if (n) s.add(n);
    });
    return s;
  };

  const closeMenu = (ln) => {
    ln.matches = [];
    ln.activeIndex = -1;
    ln.navigatedByArrows = false;
    ln.browseMode = "";
    ln.menu.hidden = true;
    ln.menu.innerHTML = "";
    if (ln.row && ln.row.classList) ln.row.classList.remove("menu-open");
  };

  const updateClearVisibility = (ln) => {
    if (!ln.clearBtn) return;
    if (single) {
      ln.clearBtn.hidden = (ln.inp.value.trim() === "");
    } else {
      const idx = lines.indexOf(ln);
      const isTrailingBlank = (ln.inp.value.trim() === "" && idx === lines.length - 1);
      ln.clearBtn.hidden = isTrailingBlank;
    }
  };

  const syncTrailingEmptyLine = (pruneExtra = false) => {
    if (single) {
      lines.forEach(updateClearVisibility);
      return null;
    }
    if (pruneExtra) {
      for (let i = lines.length - 1; i >= 0; i--) {
        if (lines.length <= 1) break;
        if (lines[i].inp.value.trim() === "" && i < lines.length - 1) {
          const removed = lines.splice(i, 1)[0];
          removed.row.remove();
        }
      }
    }
    if (lines.length === 0 || lines[lines.length - 1].inp.value.trim() !== "") {
      return addLine("");
    }
    lines.forEach(updateClearVisibility);
    return lines[lines.length - 1];
  };

  const renderMenu = (ln, modeOrEmptyBrowse = false) => {
    const browseAll = (modeOrEmptyBrowse === "browse_all");
    const allowEmptyBrowse = Boolean(modeOrEmptyBrowse);
    const pool = getAutocompletePool(poolKind);
    const excluded = getExcludedForLine(ln);
    const qTrim = ln.inp.value.trim();
    const qNorm = normSearchText(qTrim);
    let matches = [];
    if (browseAll) {
      matches = pool
        .filter(it => !(excluded && (excluded.has(it.normTitle) || excluded.has(it.normId))))
        .slice(0, 40);
      if (qNorm && !pool.some(it => it.normTitle === qNorm || it.normId === qNorm)) {
        matches.unshift({
          id: "new",
          title: `Keep "${qTrim}" (new)`,
          value: qTrim,
          icon: "🆕",
          statusIcon: "",
          isCustom: true
        });
      }
    } else if (qTrim) {
      matches = rankAutocompleteMatches(pool, qTrim, excluded, 12);
      const hasExact = pool.some(it => it.normTitle === qNorm || it.normId === qNorm);
      if (qNorm && !hasExact) {
        matches.push({
          id: "new",
          title: `Use "${qTrim}" (new)`,
          value: qTrim,
          icon: "🆕",
          statusIcon: "",
          isCustom: true
        });
      }
    } else if (allowEmptyBrowse) {
      matches = pool
        .filter(it => !(excluded && (excluded.has(it.normTitle) || excluded.has(it.normId))))
        .slice(0, 25);
    }
    ln.matches = matches;
    ln.browseMode = browseAll ? "browse_all" : "filter";
    if (!matches.length) {
      closeMenu(ln);
      return;
    }
    if (ln.activeIndex < 0 || ln.activeIndex >= matches.length) ln.activeIndex = 0;
    ln.menu.innerHTML = "";
    matches.forEach((m, mIdx) => {
      const isActive = (mIdx === ln.activeIndex);
      const isCurrentVal = Boolean(qNorm && !m.isCustom && (m.normTitle === qNorm || m.normId === qNorm));
      const itemEl = document.createElement("div");
      itemEl.className = "ac-item" + (isActive ? " active" : "");
      const mainSp = document.createElement("span");
      mainSp.className = "ac-item-main";
      const curMark = (browseAll && isCurrentVal) ? "✓ " : "";
      mainSp.textContent = `${curMark}${m.statusIcon ? m.statusIcon + " " : ""}${m.icon} ${m.title}`;
      const metaSp = document.createElement("span");
      metaSp.className = "ac-item-meta";
      if (!m.isCustom) {
        const slugSp = document.createElement("span");
        slugSp.className = "ac-item-slug";
        slugSp.textContent = m.id;
        metaSp.appendChild(slugSp);
        if (isActive) {
          const hintSp = document.createElement("span");
          hintSp.className = "ac-kbd-hint";
          hintSp.textContent = "Tab ↹";
          metaSp.appendChild(hintSp);
        }
      }
      itemEl.appendChild(mainSp);
      itemEl.appendChild(metaSp);
      itemEl.onmousedown = (ev) => {
        if (ev && ev.preventDefault) ev.preventDefault();
        acceptSuggestion(ln, m, true);
      };
      ln.menu.appendChild(itemEl);
    });
    ln.menu.hidden = false;
    if (ln.row && ln.row.classList) ln.row.classList.add("menu-open");
  };

  const highlightMenuItem = (ln) => {
    const items = ln.menu.querySelectorAll(".ac-item");
    items.forEach((el, idx) => {
      const isActive = (idx === ln.activeIndex);
      el.classList.toggle("active", isActive);
      const metaSp = el.querySelector(".ac-item-meta");
      const m = ln.matches[idx];
      if (metaSp && m && !m.isCustom) {
        const oldHint = metaSp.querySelector(".ac-kbd-hint");
        if (isActive && !oldHint) {
          const hintSp = document.createElement("span");
          hintSp.className = "ac-kbd-hint";
          hintSp.textContent = "Tab ↹";
          metaSp.appendChild(hintSp);
        } else if (!isActive && oldHint) {
          oldHint.remove();
        }
      }
      if (isActive && el.scrollIntoView) el.scrollIntoView({ block: "nearest" });
    });
  };

  const acceptSuggestion = (ln, chosen, advanceToNext) => {
    ln.inp.value = chosen.value;
    closeMenu(ln);
    updateClearVisibility(ln);
    if (onChange) onChange();
    if (!single && advanceToNext) {
      const idx = lines.indexOf(ln);
      if (idx === lines.length - 1) {
        const nextLn = addLine("");
        nextLn.inp.focus();
      } else {
        syncTrailingEmptyLine(false);
        const nextLn = lines[idx + 1];
        if (nextLn) nextLn.inp.focus();
      }
    }
  };

  function addLine(initVal) {
    const row = document.createElement("div");
    row.className = "ac-line";

    const inp = document.createElement("input");
    inp.type = "text";
    inp.className = "ac-input";
    inp.autocomplete = "off";
    inp.spellcheck = false;
    inp.placeholder = placeholder;
    inp.value = String(initVal || "");

    const menu = document.createElement("div");
    menu.className = "ac-menu";
    menu.hidden = true;

    const clearBtn = document.createElement("button");
    const browseBtn = single ? document.createElement("button") : null;
    const ln = { row, inp, menu, clearBtn, browseBtn, matches: [], activeIndex: -1, navigatedByArrows: false, browseMode: "" };

    clearBtn.type = "button";
    clearBtn.className = "ac-clear-btn";
    clearBtn.tabIndex = -1;
    clearBtn.title = single ? "Clear to pick or type a different entry" : "Remove entry";
    clearBtn.textContent = "✕";
    clearBtn.onmousedown = (ev) => {
      if (ev && ev.preventDefault) ev.preventDefault();
    };
    clearBtn.onclick = (ev) => {
      if (ev && ev.preventDefault) ev.preventDefault();
      if (ev && ev.stopPropagation) ev.stopPropagation();
      if (single) {
        inp.value = "";
        updateClearVisibility(ln);
        if (onChange) onChange();
        inp.focus();
        ln.activeIndex = 0;
        ln.navigatedByArrows = false;
        renderMenu(ln, "browse_all");
        return;
      }
      const idx = lines.indexOf(ln);
      if (lines.length <= 1) {
        inp.value = "";
        closeMenu(ln);
        updateClearVisibility(ln);
        inp.focus();
      } else if (idx >= 0) {
        lines.splice(idx, 1);
        row.remove();
        syncTrailingEmptyLine(false);
        const focusTarget = lines[Math.min(idx, lines.length - 1)];
        if (focusTarget) focusTarget.inp.focus();
      }
      if (onChange) onChange();
    };

    if (browseBtn) {
      browseBtn.type = "button";
      browseBtn.className = "ac-browse-btn";
      browseBtn.tabIndex = -1;
      browseBtn.title = "Browse catalog options";
      browseBtn.textContent = "▾";
      browseBtn.onmousedown = (ev) => {
        if (ev && ev.preventDefault) ev.preventDefault();
      };
      browseBtn.onclick = (ev) => {
        if (ev && ev.preventDefault) ev.preventDefault();
        if (ev && ev.stopPropagation) ev.stopPropagation();
        if (!ln.menu.hidden && ln.browseMode === "browse_all") {
          closeMenu(ln);
        } else {
          inp.focus();
          ln.activeIndex = 0;
          ln.navigatedByArrows = false;
          renderMenu(ln, "browse_all");
        }
      };
    }

    inp.addEventListener("input", () => {
      updateClearVisibility(ln);
      ln.activeIndex = 0;
      ln.navigatedByArrows = false;
      renderMenu(ln, false);
      if (onChange) onChange();
    });

    inp.addEventListener("click", () => {
      if (ln.menu.hidden) {
        ln.activeIndex = 0;
        ln.navigatedByArrows = false;
        if (inp.value.trim() !== "") {
          renderMenu(ln, single ? "browse_all" : false);
        } else if (single) {
          renderMenu(ln, "browse_all");
        }
      }
    });

    inp.addEventListener("keydown", (e) => {
      const menuOpen = !menu.hidden && ln.matches.length > 0;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        ln.navigatedByArrows = true;
        if (menuOpen) {
          ln.activeIndex = (ln.activeIndex + 1) % ln.matches.length;
          highlightMenuItem(ln);
        } else {
          ln.activeIndex = 0;
          renderMenu(ln, single ? "browse_all" : true);
        }
        return;
      }
      if (e.key === "ArrowUp" && menuOpen) {
        e.preventDefault();
        ln.navigatedByArrows = true;
        ln.activeIndex = (ln.activeIndex - 1 + ln.matches.length) % ln.matches.length;
        highlightMenuItem(ln);
        return;
      }
      if (e.key === "Tab" && !e.shiftKey) {
        if (menuOpen) {
          const chosen = ln.matches[ln.activeIndex >= 0 ? ln.activeIndex : 0];
          if (chosen && !chosen.isCustom) {
            if (single) {
              if (normSearchText(inp.value) !== normSearchText(chosen.value)) {
                e.preventDefault();
                acceptSuggestion(ln, chosen, false);
              } else {
                closeMenu(ln);
              }
            } else {
              e.preventDefault();
              acceptSuggestion(ln, chosen, true);
            }
            return;
          }
        }
        closeMenu(ln);
        if (!single && inp.value.trim() !== "") {
          e.preventDefault();
          const idx = lines.indexOf(ln);
          if (idx === lines.length - 1) {
            const nextLn = addLine("");
            nextLn.inp.focus();
          } else {
            syncTrailingEmptyLine(false);
            if (lines[idx + 1]) lines[idx + 1].inp.focus();
          }
        }
        return;
      }
      if (e.key === "Enter") {
        e.preventDefault();
        if (menuOpen && ln.navigatedByArrows) {
          const chosen = ln.matches[ln.activeIndex >= 0 ? ln.activeIndex : 0];
          if (chosen) {
            acceptSuggestion(ln, chosen, !single);
            return;
          }
        }
        closeMenu(ln);
        if (!single && inp.value.trim() !== "") {
          updateClearVisibility(ln);
          if (onChange) onChange();
          const idx = lines.indexOf(ln);
          if (idx === lines.length - 1) {
            const nextLn = addLine("");
            nextLn.inp.focus();
          } else {
            syncTrailingEmptyLine(false);
            if (lines[idx + 1]) lines[idx + 1].inp.focus();
          }
          return;
        }
        if (onSubmit) onSubmit();
        return;
      }
      if (e.key === "Escape") {
        if (menuOpen) {
          e.preventDefault();
          if (e.stopPropagation) e.stopPropagation();
          closeMenu(ln);
        } else if (onEscape) {
          e.preventDefault();
          onEscape();
        }
      }
    });

    inp.addEventListener("blur", () => {
      closeMenu(ln);
      setTimeout(() => {
        if (!single && !(stackEl.contains && stackEl.contains(document.activeElement))) {
          syncTrailingEmptyLine(true);
        }
      }, 0);
    });

    row.appendChild(inp);
    row.appendChild(clearBtn);
    if (browseBtn) row.appendChild(browseBtn);
    row.appendChild(menu);
    if (addBtn && stackEl.insertBefore) {
      stackEl.insertBefore(row, addBtn);
    } else {
      stackEl.appendChild(row);
    }
    lines.push(ln);
    lines.forEach(updateClearVisibility);
    return ln;
  }

  function populateLines(vals) {
    while (lines.length) {
      const removed = lines.pop();
      removed.row.remove();
    }
    const clean = (vals || []).map(v => String(v || "").trim()).filter(Boolean);
    if (single) {
      addLine(clean[0] || "");
    } else {
      clean.forEach(v => addLine(v));
      addLine("");
    }
  }

  if (!single) {
    addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "ac-add-btn";
    addBtn.tabIndex = -1;
    addBtn.textContent = addLabel;
    addBtn.onclick = (ev) => {
      if (ev && ev.preventDefault) ev.preventDefault();
      if (ev && ev.stopPropagation) ev.stopPropagation();
      const emptyLn = lines.find(ln => ln.inp.value.trim() === "");
      if (emptyLn) {
        emptyLn.inp.focus();
      } else {
        const nextLn = addLine("");
        nextLn.inp.focus();
      }
    };
    stackEl.appendChild(addBtn);
  }

  populateLines(initialValues);

  return {
    el: stackEl,
    getValues() {
      const seenVals = new Set();
      const outVals = [];
      lines.forEach(ln => {
        const v = ln.inp.value.trim();
        if (!v) return;
        const k = normSearchText(v) || v.toLowerCase();
        if (!seenVals.has(k)) {
          seenVals.add(k);
          outVals.push(v);
        }
      });
      return outVals;
    },
    getValue() {
      return lines[0] ? lines[0].inp.value.trim() : "";
    },
    setValues(newVals) {
      populateLines(newVals);
    },
    focusFirst() {
      if (lines[0]) lines[0].inp.focus();
    }
  };
}

function makeEntityPill(col, slug, eff, prefixIcon = "") {
  const inCat = isInCatalog(col, slug);
  const qInfo = !inCat ? queuedStubInfo(col, slug) : null;
  const sp = document.createElement("span");
  const title = tagTitle(col, slug, eff);
  const pfx = prefixIcon ? (prefixIcon + " ") : "";
  if (inCat) {
    sp.className = "pill pill-cat";
    sp.title = `Already in site (_${col}/${slug}.md)`;
    sp.textContent = `🟢 ${pfx}${title} (${slug})`;
  } else if (qInfo) {
    sp.className = "pill pill-queued";
    sp.title = `Already approved in Apply queue (${qInfo.clip_count} clip(s), e.g. ${qInfo.sample_clip}) — stub will be created once on Apply`;
    sp.textContent = `🔵 Queued: ${pfx}${title} (${slug})`;
  } else {
    sp.className = "pill pill-stub";
    sp.title = `New stub — will create _${col}/${slug}.md when approved and applied`;
    sp.textContent = `🆕 ${pfx}${title} (${slug})`;
  }
  return sp;
}

function renderInProcessPanel(cont) {
  const s = state.jobsSummary || {};
  const panel = document.createElement("div");
  panel.className = "job-panel";

  const statsDiv = document.createElement("div");
  statsDiv.className = "row-flex";
  statsDiv.innerHTML =
    `<strong>⏳ Queue Monitor</strong>` +
    `<span class="pill" style="background:rgba(124,58,237,0.25);color:#ddd6fe;border:1px solid #8b5cf6;">🔄 Running: ${s.running || 0} (${s.running_video || 0} ✨ Video · ${s.running_web || 0} 🌐 Web)</span>` +
    `<span class="pill pill-queued">⏳ Queued: ${s.queued || 0} (${s.queued_video || 0} ✨ Video · ${s.queued_web || 0} 🌐 Web)</span>` +
    `<span class="pill pill-cat">✓ Completed: ${s.completed || 0}</span>` +
    ((s.errors || 0) > 0 ? `<span class="pill" style="background:var(--red-bg);color:#fecaca;border:1px solid #dc2626;">⚠ Errors: ${s.errors}</span>` : "");
  panel.appendChild(statsDiv);

  const ctrls = document.createElement("div");
  ctrls.className = "row-flex";

  [["all", "All Modes"], ["video", "✨ Video"], ["web", "🌐 Web"]].forEach(([mKey, mLbl]) => {
    const mb = document.createElement("button");
    mb.style.fontSize = "11.5px"; mb.style.padding = "3px 8px";
    if (state.inProcessModeFilter === mKey) mb.className = "active-topic";
    mb.textContent = mLbl;
    mb.onclick = () => { state.inProcessModeFilter = mKey; renderRows(); };
    ctrls.appendChild(mb);
  });

  [["all", "Active + Done"], ["active", "Active Only"]].forEach(([fKey, fLbl]) => {
    const fb = document.createElement("button");
    fb.style.fontSize = "11.5px"; fb.style.padding = "3px 8px";
    if (state.inProcessFilter === fKey) fb.className = "active-topic";
    fb.textContent = fLbl;
    fb.onclick = () => { state.inProcessFilter = fKey; renderRows(); };
    ctrls.appendChild(fb);
  });

  if ((s.queued || 0) > 0) {
    const bCancelAll = document.createElement("button");
    bCancelAll.className = "btn-reject"; bCancelAll.style.fontSize = "11.5px";
    bCancelAll.textContent = `✕ Cancel Queued (${s.queued})`;
    bCancelAll.onclick = async () => {
      const res = await api("/api/jobs/cancel", "POST", { cancel_all_queued: true });
      applyJobsSnapshot(res.jobs_snapshot);
      showBanner(`Cancelled ${res.cancelled} queued item(s).`);
      await fetchItems();
    };
    ctrls.appendChild(bCancelAll);
  }
  if ((s.completed || 0) + (s.errors || 0) > 0) {
    const bClear = document.createElement("button");
    bClear.style.fontSize = "11.5px";
    bClear.textContent = "🧹 Clear Finished";
    bClear.onclick = async () => {
      const res = await api("/api/jobs/cancel", "POST", { clear_finished: true });
      applyJobsSnapshot(res.jobs_snapshot);
      await fetchItems();
    };
    ctrls.appendChild(bClear);
  }
  panel.appendChild(ctrls);
  cont.appendChild(panel);
}

function renderRows() {
  const cont = document.getElementById("rowsList");
  cont.innerHTML = "";
  if (state.view === "in_process") {
    renderInProcessPanel(cont);
  }
  let visibleItems = state.items;
  if (state.view === "in_process") {
    visibleItems = state.items.filter(it => {
      const ji = it.job_info || {};
      if (state.inProcessModeFilter !== "all" && ji.mode !== state.inProcessModeFilter) return false;
      if (state.inProcessFilter === "active" && ji.status !== "running" && ji.status !== "queued") return false;
      return true;
    });
  }
  state.visibleItems = visibleItems;
  if (!visibleItems.length) {
    const emptyMsg = state.view === "in_process"
      ? `No matching jobs in queue. Click <strong>🌐 Web (+15)</strong> or <strong>✨ Video (+15)</strong> in the top bar (multiple clicks queue additional non-overlapping batches).`
      : `No items in this view. Click <strong>⚡ Propose Missing</strong> above or switch filter tabs.`;
    const p = document.createElement("p");
    p.style.color = "var(--muted)";
    p.innerHTML = emptyMsg;
    cont.appendChild(p);
    return;
  }
  if (state.focusIdx >= visibleItems.length) state.focusIdx = Math.max(0, visibleItems.length - 1);

  visibleItems.forEach((it, idx) => {
    delete it._submitOpenEditor;
    const rowTopic = it.item_topic || state.topic;
    const defaultMode = (state.topicsMeta[rowTopic] || {}).default_mode || "whole_clip";
    const row = document.createElement("div");
    row.className = `card-row dec-${it.decision || 'pending'}` + (idx === state.focusIdx ? " focused" : "");
    row.onclick = () => { state.focusIdx = idx; highlightFocus(); };

    // Thumbnails
    const tDiv = document.createElement("div");
    tDiv.className = "thumbs";
    if (it.youtube_id) {
      [1, 2, 3].forEach(n => {
        const img = document.createElement("img");
        img.loading = "lazy";
        img.src = `https://i.ytimg.com/vi/${encodeURIComponent(it.youtube_id)}/${n}.jpg`;
        tDiv.appendChild(img);
      });
    }
    const badge = document.createElement("span");
    badge.className = "play-badge";
    badge.textContent = (it.window_start_sec !== null && it.window_start_sec !== undefined)
      ? `${it.has_local_backup ? "💾" : "▶"} ${formatMMSS(it.window_start_sec)}–${formatMMSS(it.window_end_sec)}`
      : (it.has_local_backup ? "▶ Local" : "▶ YouTube");
    tDiv.appendChild(badge);
    tDiv.onclick = (ev) => { ev.stopPropagation(); state.focusIdx = idx; highlightFocus(); loadInYtDock(it); };

    // Details
    const cDiv = document.createElement("div");
    const eff = it.effective_payload || {};
    const sig = it.signals || {};
    const liveJob = it.job_info || state.activeByClip[`${it.clip_id}:${rowTopic}`] || null;

    if (liveJob && (state.view === "in_process" || liveJob.status === "running" || liveJob.status === "queued")) {
      const jStrip = document.createElement("div");
      const mLabel = liveJob.mode === "web" ? "🌐 Web Results" : "✨ Gemini Video";
      const tBadge = rowTopic !== state.topic ? ` · ${state.topicsMeta[rowTopic]?.emoji || ""} ${rowTopic}` : "";
      jStrip.className = `job-strip job-strip-${liveJob.status}`;
      const leftSpan = document.createElement("span");
      if (liveJob.status === "running") {
        leftSpan.textContent = `🔄 Running ${mLabel}${tBadge} · ${Math.max(0, Math.round(liveJob.elapsed_sec || 0))}s elapsed`;
      } else if (liveJob.status === "queued") {
        leftSpan.textContent = `⏳ Queued #${liveJob.queue_pos || "?"} · ${mLabel}${tBadge}`;
      } else if (liveJob.status === "completed") {
        const summaryTxt = liveJob.result_note ? ` — ${liveJob.result_note}` : "";
        leftSpan.textContent = `✓ Finished ${mLabel}${tBadge} in ${(liveJob.duration_sec || 0).toFixed(1)}s${summaryTxt}`;
      } else if (liveJob.status === "error") {
        leftSpan.textContent = `⚠ Error (${mLabel}${tBadge}): ${liveJob.error || "failed"}`;
      }
      jStrip.appendChild(leftSpan);

      if (liveJob.status === "queued" && liveJob.job_id) {
        const bDeq = document.createElement("button");
        bDeq.textContent = "✕ Dequeue";
        bDeq.style.padding = "1px 7px"; bDeq.style.fontSize = "11px";
        bDeq.onclick = async (ev) => {
          ev.stopPropagation();
          const res = await api("/api/jobs/cancel", "POST", { job_id: liveJob.job_id });
          applyJobsSnapshot(res.jobs_snapshot);
          await fetchItems();
        };
        jStrip.appendChild(bDeq);
      }
      cDiv.appendChild(jStrip);
    }

    const tl = document.createElement("div");
    tl.className = "title-line"; tl.textContent = it.title;
    cDiv.appendChild(tl);

    const ml = document.createElement("div");
    ml.className = "meta-line";
    ml.innerHTML =
      `<span><code>${it.clip_id}</code></span>` +
      (it.event_id ? `<span>📅 ${it.event_id}</span>` : "") +
      `<span>[${it.structural_scope}]</span>` +
      (it.has_local_backup ? `<span title="Local ./backup/ video available — plays locally by default">💾 backup${it.local_backup_ext ? " (" + it.local_backup_ext + ")" : ""}</span>` : "") +
      `<span>frontmatter: <strong>${it.frontmatter_topic_status}</strong></span>` +
      `<span class="pill pill-tier-${it.tier}">${it.tier.replace(/_/g, " ")}${it.confidence ? " " + Math.round(it.confidence * 100) + "%" : ""}</span>` +
      (it.has_draft_edits && it.decision === "pending" ? `<span class="pill pill-draft">✎ Draft updated — click ✓ Complete to approve</span>` : "") +
      (sig.resolution_method ? `<span>via ${sig.resolution_method}</span>` : "");
    cDiv.appendChild(ml);

    const tagsDiv = document.createElement("div");
    tagsDiv.className = "row-flex";
    const segs = eff.segments || [];
    const globalTags = rowTopic === "events"
      ? (eff.global?.event ? [eff.global.event] : [])
      : ((eff.global && Array.isArray(eff.global[rowTopic])) ? eff.global[rowTopic] : []);
    const curWholeSong = rowTopic === "music" && eff.global && eff.global.song ? String(eff.global.song) : "";
    const curWholePerfs = (rowTopic === "music" && eff.global)
      ? extractPerformersList(eff.global)
      : [];

    const appendPerformerPills = (targetContainer, perfList, onToggleKind) => {
      perfList.forEach(pSlug => {
        const pCol = performerCol(pSlug, eff);
        targetContainer.appendChild(makeEntityPill(pCol, pSlug, eff, performerIcon(pCol, pSlug)));
        const inAnyCat = isInCatalog("bands", pSlug) || isInCatalog("people", pSlug);
        const inQueued = Boolean(queuedStubInfo("bands", pSlug) || queuedStubInfo("people", pSlug));
        if (!inAnyCat && !inQueued && onToggleKind) {
          const nextCol = pCol === "bands" ? "people" : "bands";
          const tog = document.createElement("button");
          tog.type = "button";
          tog.style.padding = "1px 6px";
          tog.style.fontSize = "11px";
          tog.textContent = nextCol === "bands" ? "⇄ Band" : "⇄ Musician";
          tog.title = `Switch stub collection for ${pSlug} from _${pCol}/ to _${nextCol}/`;
          tog.onclick = (ev) => {
            ev.stopPropagation();
            onToggleKind(pSlug, nextCol);
          };
          targetContainer.appendChild(tog);
        }
      });
    };

    const togglePerformerKind = (pSlug, nextCol) => {
      const nextKinds = { ...performerKindsMap(eff), [pSlug]: nextCol };
      if (segs.length > 0) {
        const nextSegs = segs.map(sg => ({
          id: sg.id || "",
          start_time: sg.start_time,
          end_time: sg.end_time,
          song: sg.song ? tagTitle("songs", sg.song, eff) : "",
          performers: extractPerformersList(sg).map(p => performerTitle(p, eff))
        }));
        saveMusicEdit(it, { mode: "multi_segment", segments: nextSegs, performer_kinds: nextKinds, review_status: "complete", approve_now: false });
      } else {
        saveMusicEdit(it, {
          mode: "whole_clip",
          song: curWholeSong ? tagTitle("songs", curWholeSong, eff) : "",
          performers: curWholePerfs.map(p => performerTitle(p, eff)),
          performer_kinds: nextKinds,
          review_status: "complete",
          approve_now: false
        });
      }
    };

    if (rowTopic === "music") {
      const openSegEditorAndAdd = () => {
        state.focusIdx = idx;
        state.editingKey = it.row_key;
        it._musicMultiMode = true;
        if (!Array.isArray(it._musicDraftSegs)) {
          if (segs.length > 0) {
            it._musicDraftSegs = segs.map(sg => ({
              id: sg.id || "",
              start_time: sg.start_time || "0:00",
              end_time: sg.end_time || "1:00",
              song: sg.song ? tagTitle("songs", sg.song, eff) : "",
              performers: extractPerformersList(sg).map(p => performerTitle(p, eff))
            }));
          } else if (curWholeSong || curWholePerfs.length > 0) {
            it._musicDraftSegs = [{
              id: "",
              start_time: "0:00",
              end_time: "1:00",
              song: curWholeSong ? tagTitle("songs", curWholeSong, eff) : "",
              performers: curWholePerfs.map(p => performerTitle(p, eff))
            }];
          } else {
            it._musicDraftSegs = [];
          }
        }
        const isLoadedInDock = state.activeClipItem && state.activeClipItem.clip_id === it.clip_id && state.playerMode !== "none";
        const lastSeg = it._musicDraftSegs[it._musicDraftSegs.length - 1];
        const stSec = isLoadedInDock ? Math.max(0, Math.floor(getCurrentPlayerTime())) : (lastSeg ? parseSec(lastSeg.end_time) : 0);
        it._musicDraftSegs.push({
          id: "",
          start_time: formatMMSS(stSec),
          end_time: formatMMSS(stSec + 60),
          song: "",
          performers: lastSeg && Array.isArray(lastSeg.performers) ? lastSeg.performers.slice() : []
        });
        it._focusSegIdxOnOpen = it._musicDraftSegs.length - 1;
        it._activeMusicSegIdx = it._focusSegIdxOnOpen;
        renderRows();
      };

      if (segs.length > 0) {
        tagsDiv.style.flexDirection = "column";
        tagsDiv.style.alignItems = "flex-start";
        tagsDiv.style.gap = "5px";
        const detList = sig.segment_detections || [];
        segs.forEach((sg, sIdx) => {
          const sLine = document.createElement("div");
          sLine.className = "row-flex";
          const idxSp = document.createElement("span");
          idxSp.style.cssText = "color:var(--muted);font-size:11.3px;min-width:20px;";
          idxSp.textContent = `#${sIdx + 1}`;
          sLine.appendChild(idxSp);
          const playSegBtn = document.createElement("button");
          playSegBtn.type = "button";
          playSegBtn.style.padding = "2px 7px";
          playSegBtn.style.fontSize = "11.5px";
          playSegBtn.textContent = `▶ ${sg.start_time} – ${sg.end_time}`;
          playSegBtn.title = "Play & loop this song segment in dock";
          playSegBtn.onclick = (ev) => {
            ev.stopPropagation();
            state.focusIdx = idx;
            highlightFocus();
            loadClipWindowInDock(it, parseSec(sg.start_time), parseSec(sg.end_time));
          };
          sLine.appendChild(playSegBtn);
          if (sg.song) {
            sLine.appendChild(makeEntityPill("songs", sg.song, eff, "🎵"));
          } else {
            const noSongSp = document.createElement("span");
            noSongSp.className = "pill pill-empty";
            noSongSp.textContent = "🎵 (song untagged)";
            sLine.appendChild(noSongSp);
          }
          appendPerformerPills(sLine, extractPerformersList(sg), togglePerformerKind);

          const editSegBtn = document.createElement("button");
          editSegBtn.type = "button";
          editSegBtn.className = "card-seg-edit-btn";
          editSegBtn.style.cssText = "padding:1px 6px;font-size:11px;";
          editSegBtn.textContent = "✎";
          editSegBtn.title = `Edit segment #${sIdx + 1}`;
          editSegBtn.onclick = (ev) => {
            ev.stopPropagation();
            state.focusIdx = idx;
            state.editingKey = it.row_key;
            it._musicMultiMode = true;
            it._focusSegIdxOnOpen = sIdx;
            it._activeMusicSegIdx = sIdx;
            renderRows();
          };
          sLine.appendChild(editSegBtn);

          const delSegBtn = document.createElement("button");
          delSegBtn.type = "button";
          delSegBtn.className = "card-seg-del-btn btn-reject";
          delSegBtn.style.cssText = "padding:1px 6px;font-size:11px;";
          delSegBtn.textContent = "✕";
          delSegBtn.title = `Remove segment #${sIdx + 1} from draft`;
          delSegBtn.onclick = (ev) => {
            ev.stopPropagation();
            const remaining = segs
              .filter((_, i) => i !== sIdx)
              .map(rem => ({
                id: rem.id || "",
                start_time: rem.start_time || "0:00",
                end_time: rem.end_time || "1:00",
                song: rem.song ? tagTitle("songs", rem.song, eff) : "",
                performers: extractPerformersList(rem).map(p => performerTitle(p, eff))
              }));
            saveMusicEdit(it, {
              mode: "multi_segment",
              segments: remaining,
              performer_kinds: performerKindsMap(eff),
              review_status: "complete",
              approve_now: false
            });
          };
          sLine.appendChild(delSegBtn);

          const detMeta = detList.find(d => d && d.start_time === sg.start_time) || (detList.length === segs.length ? detList[sIdx] : null);
          if (detMeta && (detMeta.arrangement_cue || detMeta.heard_lyrics_or_mc)) {
            const cueSp = document.createElement("span");
            cueSp.style.color = "#c4b5fd";
            cueSp.style.fontSize = "11.3px";
            cueSp.textContent = detMeta.arrangement_cue || `"${detMeta.heard_lyrics_or_mc}"`;
            sLine.appendChild(cueSp);
          }
          tagsDiv.appendChild(sLine);
        });
        const segBar = document.createElement("div");
        segBar.className = "row-flex";
        segBar.style.marginTop = "2px";
        const bCardAddSeg = document.createElement("button");
        bCardAddSeg.type = "button";
        bCardAddSeg.className = "ac-add-btn card-add-seg-btn";
        bCardAddSeg.textContent = "+ Add Segment";
        bCardAddSeg.onclick = (ev) => { ev.stopPropagation(); openSegEditorAndAdd(); };
        segBar.appendChild(bCardAddSeg);
        if (segs.length === 1) {
          const bToWhole = document.createElement("button");
          bToWhole.type = "button";
          bToWhole.style.cssText = "padding:2px 8px;font-size:11.5px;";
          bToWhole.textContent = "⇄ Use as Whole-Clip";
          bToWhole.title = "Convert this single segment into whole-clip song & performers";
          bToWhole.onclick = (ev) => {
            ev.stopPropagation();
            const only = segs[0];
            saveMusicEdit(it, {
              mode: "whole_clip",
              song: only.song ? tagTitle("songs", only.song, eff) : "",
              performers: extractPerformersList(only).map(p => performerTitle(p, eff)),
              performer_kinds: performerKindsMap(eff),
              review_status: "complete",
              approve_now: false
            });
          };
          segBar.appendChild(bToWhole);
        }
        tagsDiv.appendChild(segBar);
      } else if (curWholeSong || curWholePerfs.length > 0) {
        if (curWholeSong) tagsDiv.appendChild(makeEntityPill("songs", curWholeSong, eff, "🎵"));
        appendPerformerPills(tagsDiv, curWholePerfs, togglePerformerKind);
      } else if (it.scope_kind === "verify_empty") {
        tagsDiv.innerHTML = `<span class="pill pill-empty">∅ Verified 0 music tags → review_status.music: complete</span>`;
      } else if ((sig.yt_music_hints || []).length >= 2) {
        const hintSummary = sig.yt_music_hints
          .map(h => h.song_title ? ((h.performer_name || h.band_name) ? `${h.song_title} (${h.performer_name || h.band_name})` : h.song_title) : (h.performer_name || h.band_name))
          .filter(Boolean)
          .join(" · ");
        tagsDiv.innerHTML = `<span style="color:#fdba74;">🎵 YT description lists ${sig.yt_music_hints.length} tracks: <strong>${hintSummary}</strong> — click ✨ Gemini to detect segment timestamps or press E</span>`;
      } else {
        tagsDiv.innerHTML = `<span style="color:#fdba74;">Queued for music detection — click ✨ Gemini (or ✨ Video +15), press E to tag, or N for No Music</span>`;
      }
      it._openSegEditorAndAdd = openSegEditorAndAdd;
    } else if (segs.length > 0) {
      segs.forEach(sg => {
        const tg = (sg[rowTopic] || [])[0] || "untagged";
        tagsDiv.appendChild(makeEntityPill(rowTopic, tg, eff));
        const tm = document.createElement("span");
        tm.innerHTML = `⏱ <strong>${sg.start_time} – ${sg.end_time}</strong>`;
        tagsDiv.appendChild(tm);
      });
    } else if (globalTags.length > 0) {
      globalTags.forEach(slug => {
        tagsDiv.appendChild(makeEntityPill(rowTopic, slug, eff));
      });
    } else if (it.scope_kind === "verify_empty") {
      tagsDiv.innerHTML = `<span class="pill pill-empty">∅ Verified 0 ${rowTopic} tags → review_status.${rowTopic}: complete</span>`;
    } else {
      tagsDiv.innerHTML = `<span style="color:#fdba74;">No ${rowTopic} tags proposed yet — press E to tag, N for None→Complete, or ✨ Gemini</span>`;
    }
    cDiv.appendChild(tagsDiv);

    // Music recognition evidence strip
    if (rowTopic === "music" && (
      sig.performance_type || sig.song_confidence !== undefined || sig.performers_confidence !== undefined ||
      sig.band_confidence !== undefined || sig.arrangement_cue || sig.heard_lyrics_or_mc || sig.source_url || sig.evidence
    )) {
      const mStrip = document.createElement("div");
      mStrip.className = "cand-chips";
      mStrip.style.color = "#c4b5fd";
      const pType = sig.performance_type === "live"
        ? "🎤 Live Band"
        : (sig.performance_type === "recorded" ? "📀 Recorded" : "🎵 Music");
      const confParts = [];
      if (typeof sig.song_confidence === "number" && sig.song_confidence > 0) confParts.push(`Song ${Math.round(sig.song_confidence * 100)}%`);
      const pConf = typeof sig.performers_confidence === "number" ? sig.performers_confidence : sig.band_confidence;
      if (typeof pConf === "number" && pConf > 0) confParts.push(`Performers ${Math.round(pConf * 100)}%`);
      const cueParts = [];
      if (sig.arrangement_cue) cueParts.push(sig.arrangement_cue);
      if (sig.heard_lyrics_or_mc) cueParts.push(`"${sig.heard_lyrics_or_mc}"`);
      if (!cueParts.length && sig.evidence) cueParts.push(sig.evidence);
      const confTxt = confParts.length ? ` · ${confParts.join(" · ")}` : "";
      const cueTxt = cueParts.length ? ` · ${cueParts.join(" — ")}` : "";
      mStrip.textContent = `${pType}${confTxt}${cueTxt} `;
      if (sig.source_url) {
        const a = document.createElement("a");
        a.href = sig.source_url; a.target = "_blank"; a.rel = "noopener";
        a.style.color = "var(--accent)"; a.textContent = "Source ↗";
        a.onclick = (ev) => ev.stopPropagation();
        mStrip.appendChild(a);
      }
      cDiv.appendChild(mStrip);
    }

    // Typo / close-match suggestions (stage in draft without auto-approving overall)
    const warnings = sig.typo_warnings || [];
    const tagsForCol = (col) => {
      if (rowTopic === "music") {
        if (col === "songs") {
          if (segs.length > 0) return [...new Set(segs.map(s => s.song).filter(Boolean))];
          return (eff.global && eff.global.song) ? [eff.global.song] : [];
        }
        if (segs.length > 0) return [...new Set(segs.flatMap(s => extractPerformersList(s)))];
        return curWholePerfs;
      }
      if (segs.length > 0) return segs[0][col] || [];
      if (col === "events") return eff.global?.event ? [eff.global.event] : [];
      return (eff.global && eff.global[col]) || [];
    };
    const unresolvedWarnings = warnings.filter(w => {
      const srcCol = w.collection || rowTopic;
      const closeCol = w.close_collection || srcCol;
      return tagsForCol(srcCol).includes(w.proposed_slug) && !tagsForCol(closeCol).includes(w.close_slug);
    });
    const applyTypoSwaps = (swapByCol) => {
      if (rowTopic === "music") {
        const swapPerf = (pSlug) => {
          const hit = (swapByCol.performers && swapByCol.performers[pSlug]) ||
                      (swapByCol.bands && swapByCol.bands[pSlug]) ||
                      (swapByCol.people && swapByCol.people[pSlug]);
          return hit || pSlug;
        };
        if (segs.length > 0) {
          const nextSegs = segs.map(sg => {
            const sId = sg.song ? ((swapByCol.songs && swapByCol.songs[sg.song]) || sg.song) : "";
            const nextP = extractPerformersList(sg).map(swapPerf);
            return {
              id: sg.id || "",
              start_time: sg.start_time,
              end_time: sg.end_time,
              song: sId ? tagTitle("songs", sId, eff) : "",
              performers: nextP.map(pid => performerTitle(pid, eff))
            };
          });
          saveMusicEdit(it, { mode: "multi_segment", segments: nextSegs, performer_kinds: performerKindsMap(eff), review_status: "complete", approve_now: false });
        } else {
          const sId = curWholeSong ? ((swapByCol.songs && swapByCol.songs[curWholeSong]) || curWholeSong) : "";
          const nextP = curWholePerfs.map(swapPerf);
          saveMusicEdit(it, {
            mode: "whole_clip",
            song: sId ? tagTitle("songs", sId, eff) : "",
            performers: nextP.map(pid => performerTitle(pid, eff)),
            performer_kinds: performerKindsMap(eff),
            review_status: "complete",
            approve_now: false
          });
        }
        return;
      }
      const tgtCol = rowTopic;
      const updated = globalTags.map(s => (swapByCol[tgtCol] && swapByCol[tgtCol][s]) || s).map(s => tagTitle(tgtCol, s, eff));
      saveEditWholeClip(it, updated, "complete", false);
    };
    if (unresolvedWarnings.length >= 2) {
      const allBox = document.createElement("div");
      allBox.className = "cand-chips";
      const allBtn = document.createElement("button");
      allBtn.textContent = `Use All ${unresolvedWarnings.length} Name Suggestions in Draft`;
      allBtn.style.padding = "2px 8px";
      allBtn.onclick = (ev) => {
        ev.stopPropagation();
        const swapByCol = {};
        unresolvedWarnings.forEach(w => {
          const wc = w.collection || rowTopic;
          if (!swapByCol[wc]) swapByCol[wc] = {};
          swapByCol[wc][w.proposed_slug] = w.close_slug;
        });
        applyTypoSwaps(swapByCol);
      };
      allBox.appendChild(allBtn);
      cDiv.appendChild(allBox);
    }
    warnings.forEach(w => {
      const wCol = w.collection || rowTopic;
      const closeCol = w.close_collection || wCol;
      const curColTags = tagsForCol(wCol);
      const curCloseTags = tagsForCol(closeCol);
      const isAppliedInDraft = curCloseTags.includes(w.close_slug) && !curColTags.includes(w.proposed_slug);
      const wb = document.createElement("div");
      if (isAppliedInDraft) {
        wb.className = "staged-box";
        wb.innerHTML = `✓ Staged in draft: <strong>${w.proposed_title}</strong> → <strong>${w.close_title}</strong> (<code>${w.close_slug}</code>). `;
        const revB = document.createElement("button");
        revB.textContent = `↩ Revert to ${w.proposed_title}`; revB.style.padding = "2px 7px";
        revB.onclick = (ev) => {
          ev.stopPropagation();
          if (rowTopic === "music") {
            const revertPerf = p => (wCol !== "songs" && p === w.close_slug) ? w.proposed_title : performerTitle(p, eff);
            if (segs.length > 0) {
              const nextSegs = segs.map(sg => ({
                id: sg.id || "",
                start_time: sg.start_time,
                end_time: sg.end_time,
                song: sg.song ? (wCol === "songs" && sg.song === w.close_slug ? w.proposed_title : tagTitle("songs", sg.song, eff)) : "",
                performers: extractPerformersList(sg).map(revertPerf)
              }));
              saveMusicEdit(it, { mode: "multi_segment", segments: nextSegs, performer_kinds: performerKindsMap(eff), review_status: "complete", approve_now: false });
            } else {
              const nextSong = curWholeSong ? (wCol === "songs" && curWholeSong === w.close_slug ? w.proposed_title : tagTitle("songs", curWholeSong, eff)) : "";
              const nextPerfs = curWholePerfs.map(revertPerf);
              saveMusicEdit(it, { mode: "whole_clip", song: nextSong, performers: nextPerfs, performer_kinds: performerKindsMap(eff), review_status: "complete", approve_now: false });
            }
          } else {
            const reverted = curColTags.map(s => s === w.close_slug ? w.proposed_title : tagTitle(wCol, s, eff));
            if (segs.length > 0) saveEditSegment(it, reverted[0] || "", segs[0].start_time, segs[0].end_time, "complete", false);
            else saveEditWholeClip(it, reverted, "complete", false);
          }
        };
        wb.appendChild(revB);
      } else {
        wb.className = "warn-box";
        const srcLabel = w.close_source === "queued" ? `queued ${closeCol}` : `existing in _${closeCol}/`;
        wb.innerHTML = `⚠️ <strong>${w.proposed_title}</strong> is ${Math.round(parseFloat(w.similarity)*100)}% similar to ${srcLabel} <strong>${w.close_title}</strong> (<code>${w.close_slug}</code>). `;
        const fb = document.createElement("button");
        fb.textContent = `Use ${w.close_title}`; fb.style.padding = "2px 7px";
        fb.onclick = (ev) => {
          ev.stopPropagation();
          applyTypoSwaps({ [wCol]: { [w.proposed_slug]: w.close_slug } });
        };
        wb.appendChild(fb);
      }
      cDiv.appendChild(wb);
    });

    if (sig.gemini_web_results) {
      const gw = sig.gemini_web_results;
      const wb = document.createElement("div");
      wb.className = "cand-chips"; wb.style.color = "#93c5fd";
      const matchTxt = gw.matched_result_entry || gw.evidence || (gw.matched_in_results ? "Matched in event results" : "No exact event results match found");
      wb.textContent = `🌐 Web Results: ${matchTxt} `;
      if (gw.source_url) {
        const a = document.createElement("a");
        a.href = gw.source_url; a.target = "_blank"; a.rel = "noopener";
        a.style.color = "var(--accent)"; a.textContent = "Source ↗";
        a.onclick = (ev) => ev.stopPropagation();
        wb.appendChild(a);
      }
      cDiv.appendChild(wb);
    }

    if (sig.gemini_intro) {
      const gi = sig.gemini_intro;
      const gb = document.createElement("div");
      gb.className = "cand-chips"; gb.style.color = "#c4b5fd";
      const resPart = gi.competition_results_match ? ` | results="${gi.competition_results_match}"` : "";
      gb.textContent = `✨ Gemini (${gi.dancer_arrangement}): screen="${gi.on_screen_text || 'none'}" | MC="${gi.mc_announced_names || 'none'}"${resPart} | ${gi.visual_cue || ""} `;
      if (gi.source_url) {
        const a = document.createElement("a");
        a.href = gi.source_url; a.target = "_blank"; a.rel = "noopener";
        a.style.color = "var(--accent)"; a.textContent = "Results Source ↗";
        a.onclick = (ev) => ev.stopPropagation();
        gb.appendChild(a);
      }
      cDiv.appendChild(gb);
    }

    if (state.topic === "people" && (sig.unmatched_tokens || []).length) {
      const umDiv = document.createElement("div");
      umDiv.className = "cand-chips"; umDiv.style.color = "#fdba74";
      umDiv.textContent = `⚠️ No existing _people partial match for: ${sig.unmatched_tokens.join(", ")} — press E to type full name or click 🌐 Results`;
      cDiv.appendChild(umDiv);
    }

    // Candidate quick-swap chips (stage into draft without leaving pending list)
    const showPeopleChips = state.topic === "people" && (sig.slot_candidates || []).length && (
      it.tier === "needs_escalation" ||
      it.has_draft_edits ||
      sig.slot_candidates.some(sc => (sc.options || []).length > 1)
    );
    if (showPeopleChips) {
      const scRow = document.createElement("div"); scRow.className = "cand-chips";
      sig.slot_candidates.forEach((slot, sPos) => {
        if ((slot.options || []).length) {
          const sp = document.createElement("span"); sp.style.color = "var(--muted)"; sp.textContent = `${slot.raw_token}:`;
          scRow.appendChild(sp);
          const slotOptIds = new Set((slot.options || []).map(o => o.id));
          slot.options.slice(0, 6).forEach(opt => {
            const ch = document.createElement("span");
            const isSel = globalTags.includes(opt.id);
            ch.className = "cand-chip" + (isSel ? " selected" : "");
            const evBadge = opt.at_event ? " ★" : "";
            ch.textContent = (isSel ? "✓ " : "") + opt.title + evBadge;
            if (opt.at_event) ch.title = `${opt.title} (${opt.id}) — already tagged at this event`;
            else ch.title = `${opt.title} (${opt.id})`;
            ch.onclick = (ev) => {
              ev.stopPropagation();
              const curSlugs = [...globalTags];
              const existingIdx = curSlugs.findIndex(s => slotOptIds.has(s));
              if (existingIdx >= 0) {
                curSlugs[existingIdx] = opt.id;
              } else if (sPos <= curSlugs.length) {
                curSlugs.splice(sPos, 0, opt.id);
              } else {
                curSlugs.push(opt.id);
              }
              const cleaned = [...new Set(curSlugs.filter(Boolean))].map(s => tagTitle("people", s, eff));
              saveEditWholeClip(it, cleaned, cleaned.length >= (sig.slot_candidates.length) ? "complete" : "partial", false);
            };
            scRow.appendChild(ch);
          });
        }
      });
      cDiv.appendChild(scRow);
    } else if (rowTopic === "music" && segs.length === 0) {
      const songAlts = sig.song_alternatives || [];
      const perfAlts = sig.performer_alternatives || sig.band_alternatives || [];
      const perfCands = sig.performer_candidates || sig.band_candidates || [];
      const mcRow = document.createElement("div");
      mcRow.className = "cand-chips";
      if (songAlts.length > 0) {
        const sp = document.createElement("span"); sp.style.color = "var(--muted)"; sp.textContent = "Song alt:";
        mcRow.appendChild(sp);
        songAlts.slice(0, 5).forEach(sAlt => {
          const ch = document.createElement("span");
          ch.className = "cand-chip";
          ch.textContent = sAlt;
          ch.onclick = (ev) => {
            ev.stopPropagation();
            saveMusicEdit(it, {
              mode: "whole_clip",
              song: sAlt,
              performers: curWholePerfs.map(p => performerTitle(p, eff)),
              performer_kinds: performerKindsMap(eff),
              review_status: "complete",
              approve_now: false
            });
          };
          mcRow.appendChild(ch);
        });
      }
      if (perfAlts.length > 0) {
        const sp = document.createElement("span"); sp.style.color = "var(--muted)"; sp.textContent = "Performer alt:";
        mcRow.appendChild(sp);
        perfAlts.slice(0, 5).forEach(pAlt => {
          const ch = document.createElement("span");
          ch.className = "cand-chip";
          ch.textContent = pAlt;
          ch.onclick = (ev) => {
            ev.stopPropagation();
            saveMusicEdit(it, {
              mode: "whole_clip",
              song: curWholeSong ? tagTitle("songs", curWholeSong, eff) : "",
              performers: splitPerformerAltChip(pAlt),
              review_status: "complete",
              approve_now: false
            });
          };
          mcRow.appendChild(ch);
        });
      }
      perfCands.slice(0, 5).forEach(pc => {
        if (curWholePerfs.includes(pc.id)) return;
        const ch = document.createElement("span");
        ch.className = "cand-chip";
        const confNote = (typeof pc.confidence === "number" && pc.confidence > 0) ? ` (${Math.round(pc.confidence * 100)}%)` : "";
        ch.textContent = `+ Add ${pc.title}${confNote}`;
        ch.onclick = (ev) => {
          ev.stopPropagation();
          const nextPerfs = [...curWholePerfs.map(p => performerTitle(p, eff)), pc.title || pc.id];
          const nextKinds = { ...performerKindsMap(eff) };
          if (pc.collection === "bands" || pc.collection === "people") nextKinds[pc.id] = pc.collection;
          saveMusicEdit(it, {
            mode: "whole_clip",
            song: curWholeSong ? tagTitle("songs", curWholeSong, eff) : "",
            performers: nextPerfs,
            performer_kinds: nextKinds,
            review_status: "complete",
            approve_now: false
          });
        };
        mcRow.appendChild(ch);
      });
      if (curWholeSong && curWholePerfs.length > 0) {
        const clr = document.createElement("span");
        clr.className = "cand-chip";
        clr.style.borderColor = "#c2410c";
        clr.textContent = "✕ Clear Performers (keep Song)";
        clr.onclick = (ev) => {
          ev.stopPropagation();
          saveMusicEdit(it, {
            mode: "whole_clip",
            song: tagTitle("songs", curWholeSong, eff),
            performers: [],
            clear_performers: true,
            review_status: "complete",
            approve_now: false
          });
        };
        mcRow.appendChild(clr);
      }
      const addSegChip = document.createElement("span");
      addSegChip.className = "cand-chip card-add-seg-btn";
      addSegChip.textContent = "⏱ + Add Song Segment";
      addSegChip.title = "Switch to timed song segments and add a segment";
      addSegChip.onclick = (ev) => {
        ev.stopPropagation();
        if (it._openSegEditorAndAdd) it._openSegEditorAndAdd();
      };
      mcRow.appendChild(addSegChip);
      cDiv.appendChild(mcRow);
    } else if ((sig.candidate_options || []).length > 1 && segs.length === 1) {
      const acRow = document.createElement("div"); acRow.className = "cand-chips";
      acRow.innerHTML = `<span style="color:var(--muted);">Swap ${state.topic} in draft:</span>`;
      const curSegTag = (segs[0][state.topic] || [])[0] || "";
      sig.candidate_options.forEach(cid => {
        const ch = document.createElement("span");
        ch.className = "cand-chip" + (curSegTag === cid ? " selected" : "");
        ch.textContent = (curSegTag === cid ? "✓ " : "") + cid;
        ch.onclick = (ev) => {
          ev.stopPropagation();
          saveEditSegment(it, cid, segs[0].start_time, segs[0].end_time, "complete", false);
        };
        acRow.appendChild(ch);
      });
      cDiv.appendChild(acRow);
    }

    // Inline editor (spans full card width when open)
    let openEditBox = null;
    if (state.editingKey === it.row_key) {
      const eb = document.createElement("div");
      eb.className = "edit-box";
      eb.onclick = (ev) => ev.stopPropagation();
      const useSegmentEditor = (segs.length > 0) || Boolean(it._draftSeg) || (defaultMode === "segment_window" && globalTags.length === 0);

      if (rowTopic === "music") {
        const ytHints = sig.yt_music_hints || [];
        const initMulti = it._musicMultiMode !== undefined
          ? Boolean(it._musicMultiMode)
          : (segs.length > 0 || ytHints.length >= 2);
        const curSongVal = curWholeSong ? tagTitle("songs", curWholeSong, eff) : "";
        const curPerfsList = curWholePerfs.map(p => performerTitle(p, eff));

        if (!Array.isArray(it._musicDraftSegs)) {
          if (segs.length > 0) {
            it._musicDraftSegs = segs.map(sg => ({
              id: sg.id || "",
              start_time: sg.start_time || "0:00",
              end_time: sg.end_time || "1:00",
              song: sg.song ? tagTitle("songs", sg.song, eff) : "",
              performers: extractPerformersList(sg).map(p => performerTitle(p, eff))
            }));
          } else if (ytHints.length >= 2) {
            it._musicDraftSegs = ytHints.map((h, hIdx) => ({
              id: "",
              start_time: formatMMSS(hIdx * 60),
              end_time: formatMMSS((hIdx + 1) * 60),
              song: h.song_title || "",
              performers: (h.performer_name || h.band_name) ? splitPerformerAltChip(h.performer_name || h.band_name) : []
            }));
          } else {
            it._musicDraftSegs = [{
              id: "",
              start_time: "0:00",
              end_time: "1:00",
              song: curSongVal,
              performers: curPerfsList.slice()
            }];
          }
        }

        eb.innerHTML = `
          <div class="row-flex" style="justify-content:space-between;margin-bottom:9px;gap:10px;">
            <div class="row-flex" style="gap:8px;">
              <div class="mode-pill-group">
                <button type="button" id="btnMusicModeWhole" class="mode-pill-btn${initMulti ? "" : " active"}">🎵 Whole-Clip Music</button>
                <button type="button" id="btnMusicModeSegs" class="mode-pill-btn${initMulti ? " active" : ""}">⏱ Song Segments (${(it._musicDraftSegs || []).length})</button>
              </div>
              <input type="checkbox" id="edMusicMultiMode" ${initMulti ? "checked" : ""} hidden>
            </div>
            <div class="row-flex" id="edMusicSegToolbar" ${initMulti ? "" : "hidden"}>
              <button type="button" id="btnAddMusicSegRow" class="btn-primary">+ Add Segment</button>
              <button type="button" id="btnAddMusicSegAtPlayer" title="Insert a segment starting at the current docked player timestamp">+ Add at Player Time</button>
              <button type="button" id="btnSortMusicSegs" title="Sort segments chronologically by start time">⇅ Sort by Time</button>
            </div>
          </div>
          <div id="edMusicWholePane" ${initMulti ? "hidden" : ""}>
            <div class="row-flex" style="align-items:flex-start;margin-bottom:8px;gap:16px;">
              <div class="row-flex" style="align-items:flex-start;gap:6px;">
                <span style="padding-top:6px;font-weight:600;">🎵 Song:</span>
                <span id="edMusicSongHost"></span>
              </div>
              <div class="row-flex" style="align-items:flex-start;gap:6px;">
                <span style="padding-top:6px;font-weight:600;">🎤/🎺 Performers:</span>
                <span id="edMusicPerformersHost"></span>
              </div>
            </div>
          </div>
          <div id="edMusicSegsPane" ${initMulti ? "" : "hidden"} style="margin-bottom:8px;"></div>
          <div class="row-flex" style="justify-content:space-between;margin-top:8px;border-top:1px solid #1e293b;padding-top:8px;">
            <button type="button" id="btnMusicCancel">Cancel (Esc)</button>
            <div class="row-flex">
              <button type="button" class="btn-primary" id="btnMusicDraft">Update Draft</button>
              <button type="button" class="btn-accept" id="btnMusicComp">Save &amp; Complete</button>
              <button type="button" class="btn-partial" id="btnMusicPart">Save &amp; Partial</button>
            </div>
          </div>`;

        const chkMulti = eb.querySelector("#edMusicMultiMode");
        const btnModeWhole = eb.querySelector("#btnMusicModeWhole");
        const btnModeSegs = eb.querySelector("#btnMusicModeSegs");
        const segToolbar = eb.querySelector("#edMusicSegToolbar");
        const btnAddSeg = eb.querySelector("#btnAddMusicSegRow");
        const btnAddAtPlayer = eb.querySelector("#btnAddMusicSegAtPlayer");
        const btnSortSegs = eb.querySelector("#btnSortMusicSegs");
        const wholePane = eb.querySelector("#edMusicWholePane");
        const segsPane = eb.querySelector("#edMusicSegsPane");

        let songStack = null;
        let perfsStack = null;

        const updateSegCountLabel = () => {
          btnModeSegs.textContent = `⏱ Song Segments (${(it._musicDraftSegs || []).length})`;
        };

        const syncDomToDraftSegs = () => {
          const rowsDom = segsPane.querySelectorAll(".music-seg-edit-row");
          if (!rowsDom.length) {
            updateSegCountLabel();
            return;
          }
          it._musicDraftSegs = Array.from(rowsDom).map((rEl, rIdx) => ({
            id: (it._musicDraftSegs[rIdx] && it._musicDraftSegs[rIdx].id) || "",
            start_time: rEl.querySelector(".ms-st").value.trim() || "0:00",
            end_time: rEl.querySelector(".ms-et").value.trim() || "0:30",
            song: rEl._songStack ? rEl._songStack.getValue() : "",
            performers: rEl._perfsStack ? rEl._perfsStack.getValues() : []
          }));
          updateSegCountLabel();
        };

        const submitMusic = (rs, approveNow) => {
          const pKinds = performerKindsMap(eff);
          if (chkMulti.checked) {
            syncDomToDraftSegs();
            const cleanSegs = (it._musicDraftSegs || [])
              .map(s => ({ ...s, performers: Array.isArray(s.performers) ? s.performers.filter(Boolean) : parsePerformersCsv(s.performers) }))
              .filter(s => s.song || s.performers.length > 0);
            saveMusicEdit(it, {
              mode: "multi_segment",
              segments: cleanSegs,
              performer_kinds: pKinds,
              review_status: rs,
              approve_now: approveNow
            });
          } else {
            const sVal = songStack.getValue();
            const pList = perfsStack.getValues();
            saveMusicEdit(it, {
              mode: "whole_clip",
              song: sVal,
              performers: pList,
              performer_kinds: pKinds,
              clear_song: !sVal && Boolean(curWholeSong),
              clear_performers: pList.length === 0 && curWholePerfs.length > 0,
              review_status: rs,
              approve_now: approveNow
            });
          }
        };

        it._submitOpenEditor = (rs, approveNow) => submitMusic(rs, approveNow);

        const onMusicEnter = () => submitMusic("complete", false);
        const onMusicEsc = () => { state.editingKey = null; renderRows(); };

        songStack = createAutocompleteInputStack({
          poolKind: "songs",
          initialValues: curSongVal ? [curSongVal] : [],
          single: true,
          placeholder: "Select or type song (Tab completes)…",
          width: "265px",
          onSubmit: onMusicEnter,
          onEscape: onMusicEsc
        });
        perfsStack = createAutocompleteInputStack({
          poolKind: "performers",
          initialValues: curPerfsList,
          single: false,
          placeholder: "Type performer (Tab/Enter adds)…",
          addLabel: "+ Add performer",
          width: "300px",
          onSubmit: onMusicEnter,
          onEscape: onMusicEsc
        });
        eb.querySelector("#edMusicSongHost").appendChild(songStack.el);
        eb.querySelector("#edMusicPerformersHost").appendChild(perfsStack.el);

        const setMultiMode = (toMulti) => {
          chkMulti.checked = Boolean(toMulti);
          it._musicMultiMode = Boolean(toMulti);
          btnModeWhole.classList.toggle("active", !toMulti);
          btnModeSegs.classList.toggle("active", Boolean(toMulti));
          wholePane.hidden = Boolean(toMulti);
          segsPane.hidden = !toMulti;
          segToolbar.hidden = !toMulti;
          if (toMulti) {
            if (!Array.isArray(it._musicDraftSegs) || it._musicDraftSegs.length === 0) {
              it._musicDraftSegs = [{
                id: "",
                start_time: "0:00",
                end_time: "1:00",
                song: songStack.getValue(),
                performers: perfsStack.getValues()
              }];
            } else if (
              it._musicDraftSegs.length === 1 &&
              !it._musicDraftSegs[0].song &&
              (!Array.isArray(it._musicDraftSegs[0].performers) || it._musicDraftSegs[0].performers.length === 0) &&
              (songStack.getValue() || perfsStack.getValues().length > 0)
            ) {
              it._musicDraftSegs[0].song = songStack.getValue();
              it._musicDraftSegs[0].performers = perfsStack.getValues();
            }
            it._activeMusicSegIdx = 0;
            renderMusicSegRows(0);
          } else {
            syncDomToDraftSegs();
            const first = (it._musicDraftSegs || [])[0];
            if (first && !songStack.getValue() && perfsStack.getValues().length === 0) {
              if (first.song) songStack.setValues([first.song]);
              if (Array.isArray(first.performers) && first.performers.length > 0) {
                perfsStack.setValues(first.performers);
              }
            }
            songStack.focusFirst();
          }
        };

        const insertMusicSegmentAt = (insertIdx, stSec, etSec, inheritPerfs) => {
          syncDomToDraftSegs();
          const segRow = {
            id: "",
            start_time: formatMMSS(Math.max(0, stSec)),
            end_time: formatMMSS(Math.max(stSec + 5, etSec)),
            song: "",
            performers: Array.isArray(inheritPerfs) ? inheritPerfs.slice() : []
          };
          const clamped = Math.max(0, Math.min((it._musicDraftSegs || []).length, insertIdx));
          it._musicDraftSegs.splice(clamped, 0, segRow);
          it._activeMusicSegIdx = clamped;
          renderMusicSegRows(clamped);
        };

        const addMusicSegmentRow = (usePlayerTime = false) => {
          syncDomToDraftSegs();
          const list = it._musicDraftSegs || [];
          const last = list[list.length - 1];
          let stSec = last ? parseSec(last.end_time) : 0;
          if (usePlayerTime) {
            stSec = Math.max(0, Math.floor(getCurrentPlayerTime()));
          }
          insertMusicSegmentAt(
            list.length,
            stSec,
            stSec + 60,
            last && Array.isArray(last.performers) ? last.performers : []
          );
        };

        const renderMusicSegRows = (focusSegIdx = null) => {
          segsPane.innerHTML = "";
          updateSegCountLabel();
          const list = it._musicDraftSegs || [];
          if (list.length === 0) {
            const emp = document.createElement("div");
            emp.className = "music-seg-empty";
            emp.innerHTML = `<span>All song segments removed (saving now clears music segments on this clip).</span>`;
            const empBtns = document.createElement("div");
            empBtns.className = "row-flex";
            const bEmpAdd = document.createElement("button");
            bEmpAdd.type = "button";
            bEmpAdd.className = "ac-add-btn ms-add-inline";
            bEmpAdd.textContent = "+ Add Song Segment";
            bEmpAdd.onclick = () => addMusicSegmentRow(false);
            const bEmpWhole = document.createElement("button");
            bEmpWhole.type = "button";
            bEmpWhole.textContent = "⇄ Switch to Whole-Clip Music";
            bEmpWhole.onclick = () => setMultiMode(false);
            empBtns.appendChild(bEmpAdd);
            empBtns.appendChild(bEmpWhole);
            emp.appendChild(empBtns);
            segsPane.appendChild(emp);
            return;
          }

          let focusTarget = null;
          list.forEach((sRow, rIdx) => {
            const rDiv = document.createElement("div");
            rDiv.className = "music-seg-edit-row music-seg-card";
            rDiv.innerHTML = `
              <strong style="color:var(--accent);font-size:12px;min-width:24px;padding-top:6px;">#${rIdx + 1}</strong>
              <div class="row-flex" style="gap:4px;padding-top:1px;">
                <span style="font-size:11.5px;color:var(--muted);">Start</span>
                <input type="text" class="ms-st" style="width:62px;" placeholder="0:00" title="Segment start (M:SS)">
                <button type="button" class="ms-set-st" title="Set Start to current player time" style="padding:3px 6px;font-size:11px;">[</button>
                <span style="font-size:11.5px;color:var(--muted);margin-left:2px;">End</span>
                <input type="text" class="ms-et" style="width:62px;" placeholder="1:00" title="Segment end (M:SS)">
                <button type="button" class="ms-set-et" title="Set End to current player time" style="padding:3px 6px;font-size:11px;">]</button>
                <button type="button" class="ms-play" title="Play &amp; loop this segment in player" style="padding:3px 7px;font-size:11px;">▶</button>
              </div>
              <div class="row-flex" style="align-items:flex-start;gap:5px;">
                <span style="font-size:12px;color:var(--muted);padding-top:6px;">🎵</span>
                <span class="ms-song-host"></span>
              </div>
              <div class="row-flex" style="align-items:flex-start;gap:5px;">
                <span style="font-size:12px;color:var(--muted);padding-top:6px;">🎤/🎺</span>
                <span class="ms-perfs-host"></span>
              </div>
              <div class="row-flex" style="margin-left:auto;padding-top:2px;gap:5px;">
                <button type="button" class="ms-insert-below" title="Insert a new segment immediately after #${rIdx + 1}" style="padding:3px 7px;font-size:11.5px;">+ Below</button>
                <button type="button" class="ms-del btn-reject" title="Remove segment #${rIdx + 1}" style="padding:3px 8px;font-size:11.5px;">✕ Remove</button>
              </div>`;
            const stInp = rDiv.querySelector(".ms-st");
            const etInp = rDiv.querySelector(".ms-et");
            stInp.value = sRow.start_time || "0:00";
            etInp.value = sRow.end_time || "1:00";
            const markActiveSeg = () => { it._activeMusicSegIdx = rIdx; };
            stInp.oninput = () => { markActiveSeg(); syncDomToDraftSegs(); };
            etInp.oninput = () => { markActiveSeg(); syncDomToDraftSegs(); };
            stInp.addEventListener("focus", markActiveSeg);
            etInp.addEventListener("focus", markActiveSeg);
            rDiv.addEventListener("focusin", markActiveSeg);
            const sSongStack = createAutocompleteInputStack({
              poolKind: "songs",
              initialValues: sRow.song ? [sRow.song] : [],
              single: true,
              placeholder: "Select or type song…",
              width: "225px",
              onSubmit: onMusicEnter,
              onEscape: onMusicEsc,
              onChange: () => { markActiveSeg(); syncDomToDraftSegs(); }
            });
            const initSegPerfs = Array.isArray(sRow.performers)
              ? sRow.performers
              : parsePerformersCsv(sRow.performers);
            const sPerfsStack = createAutocompleteInputStack({
              poolKind: "performers",
              initialValues: initSegPerfs,
              single: false,
              placeholder: "Type performer…",
              addLabel: "+ Add performer",
              width: "255px",
              onSubmit: onMusicEnter,
              onEscape: onMusicEsc,
              onChange: () => { markActiveSeg(); syncDomToDraftSegs(); }
            });
            rDiv._songStack = sSongStack;
            rDiv._perfsStack = sPerfsStack;
            rDiv.querySelector(".ms-song-host").appendChild(sSongStack.el);
            rDiv.querySelector(".ms-perfs-host").appendChild(sPerfsStack.el);
            rDiv.querySelector(".ms-set-st").onclick = () => {
              markActiveSeg();
              stInp.value = formatMMSS(getCurrentPlayerTime());
              syncDomToDraftSegs();
            };
            rDiv.querySelector(".ms-set-et").onclick = () => {
              markActiveSeg();
              etInp.value = formatMMSS(getCurrentPlayerTime());
              syncDomToDraftSegs();
            };
            rDiv.querySelector(".ms-play").onclick = () => {
              markActiveSeg();
              syncDomToDraftSegs();
              loadClipWindowInDock(it, parseSec(stInp.value), parseSec(etInp.value));
            };
            rDiv.querySelector(".ms-insert-below").onclick = () => {
              syncDomToDraftSegs();
              const curRow = it._musicDraftSegs[rIdx];
              const nxtRow = it._musicDraftSegs[rIdx + 1];
              const stS = curRow ? parseSec(curRow.end_time) : 0;
              const etS = (nxtRow && parseSec(nxtRow.start_time) > stS) ? parseSec(nxtRow.start_time) : (stS + 60);
              insertMusicSegmentAt(rIdx + 1, stS, etS, curRow ? curRow.performers : []);
            };
            rDiv.querySelector(".ms-del").onclick = () => {
              syncDomToDraftSegs();
              it._musicDraftSegs.splice(rIdx, 1);
              it._activeMusicSegIdx = Math.max(0, Math.min(rIdx, it._musicDraftSegs.length - 1));
              renderMusicSegRows();
            };
            segsPane.appendChild(rDiv);
            if (focusSegIdx === rIdx) focusTarget = sSongStack;
          });
          const addInlineBtn = document.createElement("button");
          addInlineBtn.type = "button";
          addInlineBtn.className = "ac-add-btn ms-add-inline";
          addInlineBtn.style.marginTop = "4px";
          addInlineBtn.textContent = "+ Add Song Segment";
          addInlineBtn.onclick = () => addMusicSegmentRow(false);
          segsPane.appendChild(addInlineBtn);
          if (focusTarget) focusTarget.focusFirst();
        };

        const initFocusSeg = (typeof it._focusSegIdxOnOpen === "number") ? it._focusSegIdxOnOpen : null;
        delete it._focusSegIdxOnOpen;
        renderMusicSegRows(initMulti ? initFocusSeg : null);

        chkMulti.onchange = () => setMultiMode(Boolean(chkMulti.checked));
        btnModeWhole.onclick = () => { if (chkMulti.checked) setMultiMode(false); };
        btnModeSegs.onclick = () => { if (!chkMulti.checked) setMultiMode(true); };
        btnAddSeg.onclick = () => addMusicSegmentRow(false);
        btnAddAtPlayer.onclick = () => addMusicSegmentRow(true);
        btnSortSegs.onclick = () => {
          syncDomToDraftSegs();
          it._musicDraftSegs.sort((a, b) => parseSec(a.start_time) - parseSec(b.start_time));
          renderMusicSegRows();
        };

        eb.querySelector("#btnMusicCancel").onclick = onMusicEsc;
        eb.querySelector("#btnMusicDraft").onclick = () => submitMusic("complete", false);
        eb.querySelector("#btnMusicComp").onclick = () => submitMusic("complete", true);
        eb.querySelector("#btnMusicPart").onclick = () => submitMusic("partial", true);
        if (!initMulti) {
          setTimeout(() => songStack.focusFirst(), 0);
        } else if (initFocusSeg !== null) {
          setTimeout(() => {
            const rowsDom = segsPane.querySelectorAll(".music-seg-edit-row");
            const targetRow = rowsDom[initFocusSeg];
            if (targetRow && targetRow._songStack) targetRow._songStack.focusFirst();
          }, 0);
        }
      } else if (!useSegmentEditor) {
        const curValsList = globalTags.map(s => state.topic === "people" ? tagTitle("people", s, eff) : s);
        const isSingleTopic = (state.topic === "events");
        const hdr = document.createElement("div");
        hdr.style.cssText = "margin-bottom:6px;color:var(--muted);";
        hdr.innerHTML = isSingleTopic
          ? `Whole-clip <strong>${state.topic}</strong> tag (Tab completes · Enter updates draft):`
          : `Whole-clip <strong>${state.topic}</strong> tag(s) — Tab completes &amp; adds a new line (blank lines ignored):`;
        eb.appendChild(hdr);
        const wrap = document.createElement("div");
        wrap.className = "row-flex";
        wrap.style.alignItems = "flex-start";
        const bD = document.createElement("button"); bD.className = "btn-primary"; bD.textContent = "Update Draft";
        const bC = document.createElement("button"); bC.className = "btn-accept"; bC.textContent = "Save & Complete";
        const bP = document.createElement("button"); bP.className = "btn-partial"; bP.textContent = "Save & Partial";
        const tagStack = createAutocompleteInputStack({
          poolKind: state.topic,
          initialValues: curValsList,
          single: isSingleTopic,
          placeholder: isSingleTopic ? `Select ${state.topic} (Tab completes)` : `Add ${state.topic} entry (Tab completes)…`,
          addLabel: `+ Add ${state.topic}`,
          width: "310px",
          onSubmit: () => bD.click(),
          onEscape: () => { state.editingKey = null; renderRows(); }
        });
        it._submitOpenEditor = (rs, approveNow) => saveEditWholeClip(it, tagStack.getValues(), rs, approveNow);
        bD.onclick = () => saveEditWholeClip(it, tagStack.getValues(), "complete", false);
        bC.onclick = () => saveEditWholeClip(it, tagStack.getValues(), "complete", true);
        bP.onclick = () => saveEditWholeClip(it, tagStack.getValues(), "partial", true);
        const btnGrp = document.createElement("div");
        btnGrp.className = "row-flex";
        btnGrp.style.paddingTop = "3px";
        btnGrp.appendChild(bD); btnGrp.appendChild(bC); btnGrp.appendChild(bP);
        wrap.appendChild(tagStack.el); wrap.appendChild(btnGrp);
        eb.appendChild(wrap);
        setTimeout(() => tagStack.focusFirst(), 0);
      } else {
        const sg = it._draftSeg || {
          tag: (segs[0] && (segs[0][state.topic] || [])[0]) || "",
          start_time: (segs[0] && segs[0].start_time) || "0:10",
          end_time: (segs[0] && segs[0].end_time) || "0:15"
        };
        eb.innerHTML = `<div class="row-flex" style="align-items:flex-start;">
          <div class="row-flex" style="align-items:flex-start;gap:6px;"><span style="padding-top:5px;">${state.topic}:</span><span id="edTagHost"></span></div>
          <label style="padding-top:2px;">Start: <input type="text" id="edStart" value="${sg.start_time}" style="width:68px;"></label>
          <label style="padding-top:2px;">End: <input type="text" id="edEnd" value="${sg.end_time}" style="width:68px;"></label>
          <div class="row-flex" style="padding-top:3px;">
            <button type="button" class="btn-primary" id="btnSegDraft">Update Draft</button>
            <button type="button" class="btn-accept" id="btnSegComp">Save &amp; Complete</button>
            <button type="button" class="btn-partial" id="btnSegPart">Save &amp; Partial</button>
          </div>
        </div>`;
        const segTagStack = createAutocompleteInputStack({
          poolKind: state.topic,
          initialValues: sg.tag ? [sg.tag] : [],
          single: true,
          placeholder: `${state.topic} tag (Tab completes)`,
          width: "190px",
          onSubmit: () => saveEditSegment(it, segTagStack.getValue(), eb.querySelector("#edStart").value.trim(), eb.querySelector("#edEnd").value.trim(), "complete", false),
          onEscape: () => { state.editingKey = null; renderRows(); }
        });
        it._submitOpenEditor = (rs, approveNow) => saveEditSegment(it, segTagStack.getValue(), eb.querySelector("#edStart").value.trim(), eb.querySelector("#edEnd").value.trim(), rs, approveNow);
        eb.querySelector("#edTagHost").appendChild(segTagStack.el);
        eb.querySelector("#btnSegDraft").onclick = () => saveEditSegment(it, segTagStack.getValue(), eb.querySelector("#edStart").value.trim(), eb.querySelector("#edEnd").value.trim(), "complete", false);
        eb.querySelector("#btnSegComp").onclick = () => saveEditSegment(it, segTagStack.getValue(), eb.querySelector("#edStart").value.trim(), eb.querySelector("#edEnd").value.trim(), "complete", true);
        eb.querySelector("#btnSegPart").onclick = () => saveEditSegment(it, segTagStack.getValue(), eb.querySelector("#edStart").value.trim(), eb.querySelector("#edEnd").value.trim(), "partial", true);
        setTimeout(() => segTagStack.focusFirst(), 0);
      }
      openEditBox = eb;
    }

    // Action buttons
    const aDiv = document.createElement("div");
    aDiv.className = "actions-col";
    const r1 = document.createElement("div"); r1.className = "row-flex";

    const bComp = document.createElement("button");
    bComp.className = "btn-accept"; bComp.textContent = "✓ Complete (A)";
    bComp.onclick = (ev) => {
      ev.stopPropagation();
      if (state.editingKey === it.row_key && typeof it._submitOpenEditor === "function") {
        it._submitOpenEditor("complete", true);
      } else {
        decideRow(it, "accepted", "complete");
      }
    };

    const bPart = document.createElement("button");
    bPart.className = "btn-partial"; bPart.textContent = "◐ Partial (P)";
    bPart.onclick = (ev) => {
      ev.stopPropagation();
      if (state.editingKey === it.row_key && typeof it._submitOpenEditor === "function") {
        it._submitOpenEditor("partial", true);
      } else {
        decideRow(it, "accepted", "partial");
      }
    };

    const bNone = document.createElement("button");
    bNone.textContent = "∅ None (N)"; bNone.title = `Confirm 0 ${state.topic} tags and mark review_status.${state.topic}: complete`;
    bNone.onclick = (ev) => { ev.stopPropagation(); confirmEmptyComplete(it); };

    r1.appendChild(bComp); r1.appendChild(bPart); r1.appendChild(bNone);

    const r2 = document.createElement("div"); r2.className = "row-flex";
    const bEd = document.createElement("button");
    bEd.textContent = "✎ Edit (E)";
    bEd.onclick = (ev) => {
      ev.stopPropagation();
      const closing = (state.editingKey === it.row_key);
      state.editingKey = closing ? null : it.row_key;
      if (closing && state.pendingRefreshAfterEdit) {
        state.pendingRefreshAfterEdit = false;
        fetchItems();
      } else {
        renderRows();
      }
    };

    const bRej = document.createElement("button");
    bRej.className = "btn-reject"; bRej.textContent = "✕ Reject (R)";
    bRej.onclick = (ev) => { ev.stopPropagation(); decideRow(it, "rejected", "unreviewed", "false_positive_or_wrong"); };

    const activeJob = state.activeByClip[`${it.clip_id}:${rowTopic}`] || null;
    let bWeb = null;
    if (rowTopic === "people") {
      const webActive = activeJob && activeJob.mode === "web" ? activeJob : null;
      bWeb = document.createElement("button");
      bWeb.className = "btn-gemini"; bWeb.style.fontSize = "11.5px";
      bWeb.disabled = Boolean(activeJob);
      bWeb.textContent = webActive
        ? (webActive.status === "running" ? "🔄 Web…" : `⏳ #${webActive.queue_pos || ""}`)
        : "🌐 Results";
      bWeb.title = "Queue this clip for official event website & posted competition results search";
      bWeb.onclick = async (ev) => {
        ev.stopPropagation();
        try {
          const res = await enqueueEscalations({ clip_ids: [it.clip_id], topic: rowTopic, mode: "web" });
          if (res.queued_added > 0) showBanner(`Queued ${it.clip_id} for 🌐 Web Results.`);
          renderRows();
        } catch (err) {
          showBanner("Web results lookup error: " + err.message);
        }
      };
    }

    const vidActive = activeJob && activeJob.mode === "video" ? activeJob : null;
    const bGem = document.createElement("button");
    bGem.className = "btn-gemini"; bGem.style.fontSize = "11.5px";
    bGem.disabled = Boolean(activeJob);
    const defaultGemLbl = rowTopic === "people" ? "✨ Video" : "✨ Gemini";
    bGem.textContent = vidActive
      ? (vidActive.status === "running" ? "🔄 Video…" : `⏳ #${vidActive.queue_pos || ""}`)
      : defaultGemLbl;
    bGem.title = rowTopic === "people" ? "Queue this clip for Gemini Hydrogen YouTube video intro & web results check" : "Queue this clip for Gemini YouTube video inspection";
    bGem.onclick = async (ev) => {
      ev.stopPropagation();
      try {
        const res = await enqueueEscalations({ clip_ids: [it.clip_id], topic: rowTopic, mode: "video" });
        if (res.queued_added > 0) showBanner(`Queued ${it.clip_id} for ${defaultGemLbl}.`);
        renderRows();
      } catch (err) {
        showBanner("Gemini error: " + err.message);
      }
    };

    r2.appendChild(bEd);
    if (it.has_draft_edits && it.decision === "pending") {
      const bReset = document.createElement("button");
      bReset.textContent = "↺ Reset";
      bReset.title = "Discard staged draft edits and restore initial proposal";
      bReset.onclick = async (ev) => {
        ev.stopPropagation();
        await api("/api/edit", "POST", { proposal_key: it.proposal_key, clip_id: it.clip_id, topic: state.topic, mode: "reset_draft" });
        await fetchItems();
      };
      r2.appendChild(bReset);
    }
    if (it.decision === "accepted" || it.decision === "revised") {
      const bUndo = document.createElement("button");
      bUndo.textContent = "↩ Pending";
      bUndo.title = "Return this approved item back to Pending review";
      bUndo.onclick = (ev) => { ev.stopPropagation(); decideRow(it, "pending", "complete"); };
      r2.appendChild(bUndo);
    } else {
      r2.appendChild(bRej);
    }
    if (bWeb) r2.appendChild(bWeb);
    r2.appendChild(bGem);
    aDiv.appendChild(r1); aDiv.appendChild(r2);

    row.appendChild(tDiv); row.appendChild(cDiv); row.appendChild(aDiv);
    if (openEditBox) row.appendChild(openEditBox);
    cont.appendChild(row);
  });
}

function highlightFocus() {
  const rows = document.querySelectorAll(".card-row");
  rows.forEach((r, i) => r.classList.toggle("focused", i === state.focusIdx));
  if (rows[state.focusIdx]) rows[state.focusIdx].scrollIntoView({ block: "nearest", behavior: "smooth" });
}

async function decideRow(it, decision, reviewStatus, reasonCode = null) {
  const res = await api("/api/decide", "POST", {
    proposal_key: it.proposal_key, clip_id: it.clip_id, topic: it.item_topic || state.topic,
    decision, review_status: reviewStatus, reason_code: reasonCode
  });
  if (res.auto_upgraded > 0) showBanner(`Learned partnership & auto-upgraded ${res.auto_upgraded} pending sibling clip(s)!`);
  await fetchItems();
}

async function confirmEmptyComplete(it) {
  await api("/api/edit", "POST", {
    proposal_key: it.proposal_key, clip_id: it.clip_id, topic: it.item_topic || state.topic,
    mode: "verify_empty", values: [], review_status: "complete", approve_now: true
  });
  await fetchItems();
}

async function saveEditWholeClip(it, values, reviewStatus, approveNow = false) {
  const res = await api("/api/edit", "POST", {
    proposal_key: it.proposal_key, clip_id: it.clip_id, topic: it.item_topic || state.topic,
    mode: "whole_clip", values, review_status: reviewStatus, approve_now: approveNow
  });
  state.editingKey = null;
  state.pendingRefreshAfterEdit = false;
  if (res.auto_upgraded > 0) showBanner(`Learned partnership & auto-upgraded ${res.auto_upgraded} pending sibling clip(s)!`);
  await fetchItems();
}

async function saveEditSegment(it, tagVal, startStr, endStr, reviewStatus, approveNow = false) {
  await api("/api/edit", "POST", {
    proposal_key: it.proposal_key, clip_id: it.clip_id, topic: it.item_topic || state.topic,
    mode: "segment_window", tag: tagVal, start_time: startStr, end_time: endStr, review_status: reviewStatus, approve_now: approveNow
  });
  state.editingKey = null;
  state.pendingRefreshAfterEdit = false;
  await fetchItems();
}

async function saveMusicEdit(it, opts = {}) {
  const payload = {
    proposal_key: it.proposal_key,
    clip_id: it.clip_id,
    topic: "music",
    mode: opts.mode || "whole_clip",
    song: opts.song || "",
    performers: opts.performers || [],
    performer_kinds: opts.performer_kinds || {},
    segments: opts.segments || [],
    clear_song: Boolean(opts.clear_song),
    clear_performers: Boolean(opts.clear_performers),
    review_status: opts.review_status || "complete",
    approve_now: Boolean(opts.approve_now)
  };
  if (Array.isArray(opts.band_members) && opts.band_members.length) {
    payload.band_members = opts.band_members;
  }
  await api("/api/edit", "POST", payload);
  delete it._musicDraftSegs;
  delete it._musicMultiMode;
  state.editingKey = null;
  state.pendingRefreshAfterEdit = false;
  await fetchItems();
}

document.addEventListener("keydown", (e) => {
  const actEl = document.activeElement;
  if (["INPUT", "TEXTAREA", "SELECT"].includes(actEl?.tagName)) return;
  if (actEl && actEl.closest && actEl.closest(".edit-box")) {
    if (e.key === "Escape") { e.preventDefault(); state.editingKey = null; renderRows(); }
    return;
  }
  const vis = state.visibleItems || state.items;
  const cur = vis[state.focusIdx];
  if (!cur) return;
  if (e.key === "j" || e.key === "ArrowDown") { e.preventDefault(); state.focusIdx = Math.min(vis.length - 1, state.focusIdx + 1); highlightFocus(); }
  else if (e.key === "k" || e.key === "ArrowUp") { e.preventDefault(); state.focusIdx = Math.max(0, state.focusIdx - 1); highlightFocus(); }
  else if (e.key === " ") { e.preventDefault(); loadInYtDock(cur); }
  else if (e.key === "a" || e.key === "A") {
    e.preventDefault();
    if (state.editingKey === cur.row_key && typeof cur._submitOpenEditor === "function") cur._submitOpenEditor("complete", true);
    else decideRow(cur, "accepted", "complete");
  }
  else if (e.key === "p" || e.key === "P") {
    e.preventDefault();
    if (state.editingKey === cur.row_key && typeof cur._submitOpenEditor === "function") cur._submitOpenEditor("partial", true);
    else decideRow(cur, "accepted", "partial");
  }
  else if (e.key === "n" || e.key === "N") { e.preventDefault(); confirmEmptyComplete(cur); }
  else if (e.key === "e" || e.key === "E") {
    e.preventDefault();
    const closing = (state.editingKey === cur.row_key);
    state.editingKey = closing ? null : cur.row_key;
    if (closing && state.pendingRefreshAfterEdit) { state.pendingRefreshAfterEdit = false; fetchItems(); }
    else renderRows();
  }
  else if (e.key === "r" || e.key === "R") { e.preventDefault(); decideRow(cur, "rejected", "unreviewed", "manual_reject"); }
});

document.getElementById("selEvent").onchange = (e) => { state.event = e.target.value; state.focusIdx = 0; fetchItems(); };
document.getElementById("selScope").onchange = (e) => { state.scope = e.target.value; state.focusIdx = 0; fetchItems(); };

document.getElementById("btnRunPropose").onclick = async () => {
  const res = await api("/api/propose", "POST", { topic: state.topic, event_id: state.event || null, scope: state.scope || null });
  showBanner(`Proposed ${res.proposals_written} ${state.topic} item(s) across ${res.clips_processed} clip(s).`);
  state.view = "pending";
  await fetchItems();
};

function hasActiveYoutubeApiKey() {
  const inlineKey = (document.getElementById("inpYtApiKey")?.value || "").trim();
  return Boolean(state.hasYoutubeDataApi || inlineKey);
}

function syncYoutubeDescButtonState() {
  const btnYt = document.getElementById("btnFetchYtDesc");
  if (!btnYt) return;
  if (hasActiveYoutubeApiKey()) {
    state.ytDescBatchLimit = 50;
    btnYt.textContent = "📥 YT Desc (50 · API)";
    btnYt.title = "Fetch missing YouTube descriptions in 50-video batches via official YouTube Data API v3 (zero yt-dlp scraping)";
  } else {
    state.ytDescBatchLimit = 15;
    btnYt.textContent = "📥 YT Desc (15 · yt-dlp)";
    btnYt.title = "YOUTUBE_API_KEY is unset — falling back to yt-dlp (can trigger YouTube IP bot checks). Set YOUTUBE_API_KEY or ~/.config/lindycollection/config.yaml for 50-video official API batches.";
  }
}

document.getElementById("inpYtApiKey").addEventListener("input", (e) => {
  const val = e.target.value.trim();
  try {
    if (val) sessionStorage.setItem("lc_studio_yt_api_key", val);
    else sessionStorage.removeItem("lc_studio_yt_api_key");
  } catch (_) {}
  syncYoutubeDescButtonState();
});

document.getElementById("btnDismissYtApiReminder").onclick = () => {
  document.getElementById("ytApiKeyReminder").hidden = true;
  try { sessionStorage.setItem("lc_dismiss_yt_api_reminder", "1"); } catch (_) {}
};

document.getElementById("btnFetchYtDesc").onclick = async () => {
  const btn = document.getElementById("btnFetchYtDesc");
  const inlineYtKey = (document.getElementById("inpYtApiKey")?.value || "").trim();
  const useApi = hasActiveYoutubeApiKey();
  const lim = useApi ? 50 : 15;
  btn.disabled = true; btn.textContent = "⏳ Fetching YT…";
  try {
    const payload = { event_id: state.event || null, limit: lim };
    if (inlineYtKey) payload.youtube_api_key = inlineYtKey;
    const res = await api("/api/fetch-yt", "POST", payload);
    const srcNote = res.source === "youtube_data_api"
      ? " via YouTube Data API v3"
      : (res.cookies_used ? ` using ${res.cookies_used}` : "");
    if (res.source === "youtube_data_api" && inlineYtKey) {
      document.getElementById("ytApiKeyReminder").hidden = true;
    }
    if (res.rate_limited) {
      document.getElementById("ytApiKeyReminder").hidden = false;
      showBanner(
        `⚠ YouTube rate-limited yt-dlp after caching ${res.fetched} description(s). ` +
        `Circuit breaker stopped remaining checks — configure YOUTUBE_API_KEY above to fetch descriptions via official API without bot flags.`
      );
    } else {
      showBanner(`Cached ${res.fetched} YouTube description(s)${srcNote} (auto-upgraded ${res.auto_upgraded} clip(s)).`);
    }
    await fetchItems();
  } catch (err) {
    showBanner("YT description fetch error: " + err.message);
  } finally {
    btn.disabled = false;
    syncYoutubeDescButtonState();
  }
};

async function queueBatchMode(mode) {
  const mLabel = mode === "web" ? "🌐 Web Results" : "✨ Gemini Video";
  try {
    const res = await enqueueEscalations({
      topic: state.topic, mode, limit: 15,
      event_id: state.event || null, scope: state.scope || null
    });
    const s = res.jobs_snapshot?.summary || {};
    if (res.queued_added > 0) {
      showBanner(
        `Queued ${res.queued_added} unique ${state.topic} clip(s) for ${mLabel} ` +
        `(${s.running || 0} running, ${s.queued || 0} queued · ${res.remaining_eligible} more eligible). ` +
        `Click again to queue another batch or open ⏳ In Process.`
      );
    } else {
      showBanner(
        `No additional unqueued eligible ${state.topic} clips remaining for ${mLabel} in current filter ` +
        `(${s.running || 0} running, ${s.queued || 0} queued).`
      );
    }
    if (state.view === "in_process") await fetchItems();
    else renderRows();
  } catch (err) {
    showBanner(`${mLabel} batch error: ` + err.message);
  }
}

document.getElementById("btnWebPropose").onclick = () => queueBatchMode("web");
document.getElementById("btnVideoPropose").onclick = () => queueBatchMode("video");

document.getElementById("btnBulkGreen").onclick = async () => {
  const keys = state.items
    .filter(x => x.proposal_key && x.decision === "pending" && (x.tier === "high_confidence" || x.tier === "gemini_verified"))
    .map(x => x.proposal_key);
  if (!keys.length) { showBanner("No visible pending high-confidence proposals."); return; }
  const res = await api("/api/bulk-accept", "POST", { proposal_keys: keys, topic: state.topic });
  showBanner(`Marked ${keys.length} high-confidence item(s) Complete (auto-upgraded ${res.auto_upgraded} siblings).`);
  await fetchItems();
};

document.getElementById("btnApply").onclick = async () => {
  const res = await api("/api/apply", "POST", { event_id: state.event || null });
  showBanner(`Applied to repository: ${res.modified_clips.length} clip(s) updated, ${res.created_stubs.length} frontmatter-only stub(s) created.`);
  await fetchItems();
};

async function fetchItems() {
  const qs = new URLSearchParams({ topic: state.topic, view: state.view, event: state.event, scope: state.scope });
  const data = await api("/api/items?" + qs.toString());
  state.items = data.items;
  state.counts = data.counts || {};
  state.queuedStubs = data.queued_stubs || {};
  state.queuedStubsByCol = data.queued_stubs_by_col || {};
  state.approvedUnappliedTotal = data.approved_unapplied_total;
  if (data.jobs_snapshot) {
    state.jobsSummary = data.jobs_snapshot.summary || state.jobsSummary;
    state.activeByClip = data.jobs_snapshot.active_by_clip || {};
    state.lastSeenCompletedSeq = state.jobsSummary.completed_seq || 0;
    if ((state.jobsSummary.in_process_total || 0) > 0) ensureJobsPolling();
  }
  refreshCatalogDatalist();
  renderTopicSwitcher();
  renderViewTabs(state.counts);
  renderRows();
}

async function init() {
  const data = await api("/api/init");
  state.topicsMeta = data.topics_meta;
  state.catalogByTopic = data.catalog_by_topic;
  const bLbl = document.getElementById("lblLocalBackups");
  if (bLbl && typeof data.local_backups_count === "number") {
    bLbl.textContent = data.local_backups_count > 0
      ? `💾 ${data.local_backups_count} local videos`
      : "⚠ 0 local ./backup/ videos";
    if (data.backup_dir) {
      bLbl.title = data.local_backups_count > 0
        ? `Streaming local backups from ${data.backup_dir}`
        : `No videos found in ${data.backup_dir} (pass --backup-dir or set LINDY_BACKUP_DIR)`;
    }
  }
  state.hasYoutubeDataApi = Boolean(data.youtube_data_api_enabled);
  try {
    const savedSessionKey = sessionStorage.getItem("lc_studio_yt_api_key") || "";
    if (savedSessionKey && !state.hasYoutubeDataApi) {
      const inpYt = document.getElementById("inpYtApiKey");
      if (inpYt) inpYt.value = savedSessionKey;
    }
  } catch (_) {}
  syncYoutubeDescButtonState();
  const remEl = document.getElementById("ytApiKeyReminder");
  if (remEl) {
    let dismissed = false;
    try { dismissed = sessionStorage.getItem("lc_dismiss_yt_api_reminder") === "1"; } catch (_) {}
    remEl.hidden = Boolean(hasActiveYoutubeApiKey() || dismissed || data.youtube_data_api_disabled);
  }
  const selEv = document.getElementById("selEvent");
  selEv.innerHTML = `<option value="">All Events (${data.total_clips} clips)</option>` +
    data.events.map(e => `<option value="${e.event_id}">${e.event_id} (${e.count})</option>`).join("");
  if (data.initial_topic) state.topic = data.initial_topic;
  if (data.initial_event) { state.event = data.initial_event; selEv.value = data.initial_event; }
  refreshCatalogDatalist();
  await fetchItems();
}

init();
</script>
</body>
</html>
"""


def _collect_queued_stubs_by_col(
    conn: sqlite3.Connection,
    ks: Any,
) -> dict[str, dict[str, dict[str, Any]]]:
    """
    Return stubs across all collections that are already approved (`accepted` or `revised`) in SQLite
    but not yet applied to `_{col}/*.md` on disk, grouped by collection (`people`, `songs`, `bands`, ...).
    """
    by_col: dict[str, dict[str, dict[str, Any]]] = {"people": {}, "songs": {}, "bands": {}}
    rows = conn.execute(
        """
        SELECT clip_id, topic, decision, proposed_payload_json, revised_payload_json
        FROM proposals
        WHERE decision IN ('accepted', 'revised') AND applied_at IS NULL
        ORDER BY updated_at ASC
        """
    ).fetchall()
    for r in rows:
        payload = (
            json.loads(r["revised_payload_json"])
            if r["revised_payload_json"]
            else json.loads(r["proposed_payload_json"])
        )
        if r["topic"] == "music":
            payload = normalize_music_payload(payload, ks)
        for st in payload.get("new_stubs") or []:
            if not isinstance(st, dict):
                continue
            st_col = str(st.get("collection") or "").strip()
            if not st_col:
                continue
            sid = slugify_id(str(st.get("id") or st.get("title") or ""), ks.sep_for_topic(st_col))
            if not sid or ks.is_in_catalog(st_col, sid):
                continue
            col_map = by_col.setdefault(st_col, {})
            title = str(st.get("title") or sid).strip()
            if sid not in col_map:
                col_map[sid] = {
                    "id": sid,
                    "title": title,
                    "norm_title": normalize_ascii(title),
                    "clip_count": 1,
                    "sample_clip": r["clip_id"],
                }
            else:
                col_map[sid]["clip_count"] += 1
    return by_col


def _collect_queued_stubs(
    conn: sqlite3.Connection,
    ks: Any,
    topic: str,
) -> dict[str, dict[str, Any]]:
    """
    Return stubs for `topic` that are already approved (`accepted` or `revised`) in SQLite
    but not yet applied to `_{topic}/*.md` on disk.
    """
    return _collect_queued_stubs_by_col(conn, ks).get(topic, {})


def _augment_live_close_matches(
    eff: dict[str, Any],
    sig: dict[str, Any],
    ks: Any,
    queued_stubs_or_by_col: dict[str, Any],
    topic: str,
) -> dict[str, Any]:
    """
    Dynamically check proposed new stubs on a pending row against both on-disk catalog items
    and newly approved `queued_stubs` so near-spelling duplicates across a review batch are caught live.
    """
    if topic not in ("people", "music"):
        return sig
    if queued_stubs_or_by_col and all(
        isinstance(v, dict) and "norm_title" in v for v in queued_stubs_or_by_col.values()
    ):
        by_col: dict[str, dict[str, dict[str, Any]]] = {topic: queued_stubs_or_by_col}
    else:
        by_col = queued_stubs_or_by_col or {}

    warnings = list(sig.get("typo_warnings") or [])
    covered_keys = {
        (str(w.get("collection") or topic), str(w.get("proposed_slug")))
        for w in warnings
        if isinstance(w, dict)
    }

    for st in eff.get("new_stubs") or []:
        if not isinstance(st, dict):
            continue
        st_col = str(st.get("collection") or "").strip()
        if st_col not in ("people", "songs", "bands"):
            continue
        sep = ks.sep_for_topic(st_col)
        p_slug = slugify_id(str(st.get("id") or ""), sep)
        p_title = str(st.get("title") or "").strip()
        p_norm = normalize_ascii(p_title)
        min_len = 6 if st_col == "people" else 4
        col_queued = by_col.get(st_col) or {}
        if not p_slug or len(p_norm) < min_len or (st_col, p_slug) in covered_keys:
            continue
        if ks.is_in_catalog(st_col, p_slug) or p_slug in col_queued:
            continue

        best_ratio = 0.0
        best_match: dict[str, str] | None = None
        search_cols = ("people", "bands") if (topic == "music" and st_col in ("people", "bands")) else (st_col,)

        for cand_col in search_cols:
            for cat_slug, cat_meta in (ks.catalog.get(cand_col) or {}).items():
                if cand_col == st_col and cat_slug == p_slug:
                    continue
                ratio = SequenceMatcher(None, p_norm, normalize_ascii(cat_meta["title"])).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_match = {
                        "close_slug": cat_slug,
                        "close_title": cat_meta["title"],
                        "close_collection": cand_col,
                        "close_source": "catalog",
                    }

            for q_slug, q_info in (by_col.get(cand_col) or {}).items():
                if cand_col == st_col and q_slug == p_slug:
                    continue
                ratio = SequenceMatcher(None, p_norm, q_info["norm_title"]).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_match = {
                        "close_slug": q_slug,
                        "close_title": q_info["title"],
                        "close_collection": cand_col,
                        "close_source": "queued",
                    }

        if best_match and best_ratio >= 0.86:
            warnings.append(
                {
                    **best_match,
                    "collection": st_col,
                    "similarity": f"{best_ratio:.2f}",
                    "proposed_slug": p_slug,
                    "proposed_title": p_title,
                }
            )
            covered_keys.add((st_col, p_slug))

    if warnings != (sig.get("typo_warnings") or []):
        sig = dict(sig)
        sig["typo_warnings"] = warnings
    return sig


def _refresh_pending_music_from_yt(conn: sqlite3.Connection, repo_root: Path) -> int:
    """Re-evaluate Rung-1 YouTube description music credits for queued `music` rows after `/api/fetch-yt`."""
    from scripts.tagging.topics.music import propose_music_for_clip

    ks = get_cached_knowledge_store(repo_root)
    rows = conn.execute(
        """
        SELECT c.*, cts.review_status, cts.whole_clip_tags_json, cts.segment_tag_count,
               COALESCE(ym.description, '') AS yt_description, p.tier AS prev_tier
        FROM proposals p
        JOIN clips c ON c.clip_id = p.clip_id
        JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = 'music'
        JOIN yt_metadata ym ON ym.youtube_id = c.youtube_id
        WHERE p.topic = 'music' AND p.decision = 'pending'
          AND p.revised_payload_json IS NULL AND p.rung_used <= 1
          AND ym.description != ''
        """
    ).fetchall()
    upgraded = 0
    with conn:
        for r in rows:
            drafts = propose_music_for_clip(dict(r), ks, repo_root=repo_root, escalate="none")
            for d in drafts:
                if d.tier != r["prev_tier"] or d.proposed_payload:
                    if upsert_proposal(
                        conn,
                        proposal_key=d.proposal_key,
                        clip_id=d.clip_id,
                        topic=d.topic,
                        scope_kind=d.scope_kind,
                        tier=d.tier,
                        rung_used=d.rung_used,
                        confidence=d.confidence,
                        proposed_payload=d.proposed_payload,
                        signals=d.signals,
                        window_start_sec=d.window_start_sec,
                        window_end_sec=d.window_end_sec,
                        proposed_review_status=d.proposed_review_status,
                        overwrite_reviewed=False,
                    ) and d.tier == "high_confidence" and r["prev_tier"] != "high_confidence":
                        upgraded += 1
    return upgraded


def _whole_tags_to_global_block(topic: str, existing_tags: list[str]) -> dict[str, Any]:
    if not existing_tags:
        return {}
    if topic == "events":
        return {"event": existing_tags[0]}
    if topic == "music":
        out: dict[str, Any] = {}
        perfs: list[str] = []
        for tok in existing_tags:
            if tok.startswith("song:") and tok[5:]:
                out["song"] = tok[5:]
            elif tok.startswith("performer:") and tok[10:]:
                perfs.append(tok[10:])
            elif tok.startswith("band:") and tok[5:]:
                perfs.append(tok[5:])
        if perfs:
            out["performers"] = perfs
        return out
    return {topic: existing_tags}


_PEOPLE_BOOTSTRAP_LOCK = threading.RLock()
# Keyed by resolved repo_root -> (clips_sig, parsed_full_name_entries: list[tuple[list[str], str | None]])
_PARSED_CLIP_TITLES_CACHE: dict[Path, tuple[tuple[int, str], list[tuple[list[str], str | None]]]] = {}
# Keyed by resolved repo_root -> (base_ks_version, clips_sig, bootstrapped_ks)
_BOOTSTRAPPED_PEOPLE_KS_CACHE: dict[Path, tuple[int, tuple[int, str], KnowledgeStore]] = {}


def _clips_table_signature(conn: sqlite3.Connection) -> tuple[int, str]:
    row = conn.execute("SELECT COUNT(*) AS cnt, COALESCE(MAX(synced_at), '') AS max_ts FROM clips").fetchone()
    return (int(row["cnt"] or 0), str(row["max_ts"] or ""))


def _bootstrap_from_cached_titles(
    conn: sqlite3.Connection,
    repo_root: Path,
    clips_sig: tuple[int, str],
    ks: KnowledgeStore,
) -> None:
    root_res = repo_root.resolve()
    cached_titles = _PARSED_CLIP_TITLES_CACHE.get(root_res)
    if cached_titles is None or cached_titles[0] != clips_sig:
        parsed_entries: list[tuple[list[str], str | None]] = []
        for r in conn.execute("SELECT title, event_id FROM clips").fetchall():
            parsed = parse_clip_title_structure(r["title"] or "")
            if parsed["bucket"] not in ("two_dancer", "solo_dancer", "multi_dancer_named"):
                continue
            full_names = [nm for nm in parsed["raw_names"] if is_full_person_name_token(nm)]
            if full_names:
                parsed_entries.append((full_names, r["event_id"]))
        _PARSED_CLIP_TITLES_CACHE[root_res] = (clips_sig, parsed_entries)
    else:
        parsed_entries = cached_titles[1]

    for full_names, ev_id in parsed_entries:
        slugs: list[str] = []
        for raw_nm in full_names:
            slug = ks.aliases.get(normalize_ascii(raw_nm)) or slugify_id(raw_nm, "_")
            ks.register_person(slug, raw_nm, source="bootstrap")
            slugs.append(slug)
        if len(slugs) == 2:
            ks.add_partnership(slugs[0], slugs[1], weight=2, event_id=ev_id)


def _get_cached_bootstrapped_people_ks(
    conn: sqlite3.Connection,
    repo_root: Path,
    *,
    writable: bool = False,
) -> tuple[KnowledgeStore, int]:
    """Return `(bootstrapped_ks, clip_count)` reusing both cached `KnowledgeStore` and pre-parsed clip titles."""
    root_res = repo_root.resolve()
    with _PEOPLE_BOOTSTRAP_LOCK:
        base_ks, base_ver = get_cached_knowledge_store_with_version(repo_root, writable=False)
        clips_sig = _clips_table_signature(conn)
        cached = _BOOTSTRAPPED_PEOPLE_KS_CACHE.get(root_res)
        if cached is None or cached[0] != base_ver or cached[1] != clips_sig:
            b_ks = base_ks.clone()
            _bootstrap_from_cached_titles(conn, repo_root, clips_sig, b_ks)
            cached = (base_ver, clips_sig, b_ks)
            _BOOTSTRAPPED_PEOPLE_KS_CACHE[root_res] = cached
        out_ks = cached[2].clone() if writable else cached[2]
        return out_ks, clips_sig[0]


def _apply_feedback_delta_to_people_bootstrap_cache(
    repo_root: Path,
    delta: dict[str, Any] | None,
    version_pair: tuple[int, int] | None,
) -> None:
    if not delta or not version_pair:
        return
    prev_ver, new_ver = version_pair
    root_res = repo_root.resolve()
    with _PEOPLE_BOOTSTRAP_LOCK:
        cached = _BOOTSTRAPPED_PEOPLE_KS_CACHE.get(root_res)
        if cached is None:
            return
        if delta.get("has_remapping_people_alias") or cached[0] != prev_ver:
            # A typo/remapping alias can alter bootstrap slug resolution; rebuild in ~12ms from _PARSED_CLIP_TITLES_CACHE
            _BOOTSTRAPPED_PEOPLE_KS_CACHE.pop(root_res, None)
            return
        updated_b_ks = cached[2].clone()
        updated_b_ks.apply_learning_delta(delta)
        _BOOTSTRAPPED_PEOPLE_KS_CACHE[root_res] = (new_ver, cached[1], updated_b_ks)


def _row_could_match_touched_people(
    *,
    raw_tokens: list[str],
    old_people: list[str],
    yt_description: str,
    ks: KnowledgeStore,
    touched_slugs: set[str],
    relevant_alias_norms: set[str],
) -> bool:
    """
    Exact pre-filter for `_refresh_pending_people_siblings`: returns False only when none of
    `touched_slugs` / `relevant_alias_norms` can possibly participate in `resolve_couple_tokens()`.
    """
    if any(s in touched_slugs for s in old_people):
        return True

    candidate_names = list(raw_tokens)
    if yt_description:
        partial_tokens = [nm for nm in raw_tokens if not is_full_person_name_token(nm)]
        if partial_tokens:
            desc_map = extract_full_names_from_description(yt_description, partial_tokens)
            candidate_names.extend(desc_map.values())

    if len(raw_tokens) == 2 and not is_full_person_name_token(raw_tokens[0]):
        right_words = raw_tokens[1].split()
        if len(right_words) == 2:
            candidate_names.append(f"{raw_tokens[0]} {right_words[1]}")

    for nm in candidate_names:
        norm = normalize_ascii(nm)
        if not norm:
            continue
        if norm in relevant_alias_norms:
            return True
        if is_full_person_name_token(nm):
            resolved = ks.aliases.get(norm) or slugify_id(nm, "_")
            if resolved in touched_slugs:
                return True
        for t_slug in touched_slugs:
            if ks.person_entry_matches_query(t_slug, norm):
                return True
    return False


def _refresh_pending_people_siblings(
    conn: sqlite3.Connection,
    repo_root: Path,
    *,
    learning_delta: dict[str, Any] | None = None,
) -> int:
    """Re-resolve pending `people` rows in `needs_escalation` after human feedback adds a new alias or partnership."""
    if learning_delta is not None and not learning_delta.get("people_changed"):
        return 0

    ks, _ = _get_cached_bootstrapped_people_ks(conn, repo_root, writable=True)

    touched_slugs: set[str] | None = None
    relevant_alias_norms: set[str] = set()
    if learning_delta is not None:
        touched_slugs = {str(s) for s in (learning_delta.get("touched_people_slugs") or ()) if str(s)}
        if not touched_slugs:
            return 0
        relevant_alias_norms = {
            str(a) for a in (learning_delta.get("touched_people_alias_norms") or ()) if str(a)
        } | {a_norm for a_norm, t_slug in ks.aliases.items() if t_slug in touched_slugs}

    pending_rows = conn.execute(
        """
        SELECT p.proposal_key, p.clip_id, p.proposed_payload_json, p.signals_json, c.event_id,
               COALESCE(ym.description, '') AS yt_description
        FROM proposals p
        JOIN clips c ON c.clip_id = p.clip_id
        LEFT JOIN yt_metadata ym ON ym.youtube_id = c.youtube_id
        WHERE p.topic = 'people' AND p.decision = 'pending'
          AND p.revised_payload_json IS NULL AND p.tier = 'needs_escalation'
        """
    ).fetchall()

    upgraded = 0
    now_iso = now_utc_iso()
    with conn:
        for r in pending_rows:
            sig = json.loads(r["signals_json"])
            raw_tokens = sig.get("raw_name_tokens") or []
            if sig.get("bucket") != "two_dancer" or len(raw_tokens) != 2:
                continue
            old_payload = json.loads(r["proposed_payload_json"])
            old_people = (old_payload.get("global") or {}).get("people") or []
            if touched_slugs is not None and not _row_could_match_touched_people(
                raw_tokens=raw_tokens,
                old_people=old_people,
                yt_description=r["yt_description"],
                ks=ks,
                touched_slugs=touched_slugs,
                relevant_alias_norms=relevant_alias_norms,
            ):
                continue
            res = resolve_couple_tokens(raw_tokens, r["yt_description"], r["event_id"], False, ks)
            is_tier_upgrade = res["tier"] in ("high_confidence", "partnership_inferred") and len(res["chosen_people"]) == 2
            gained_partial_match = bool(res["chosen_people"]) and (res["chosen_people"] != old_people)
            if is_tier_upgrade or gained_partial_match:
                payload: dict[str, Any] = {}
                if res["chosen_people"]:
                    payload["global"] = {"people": res["chosen_people"]}
                if res["new_stubs"]:
                    payload["new_stubs"] = res["new_stubs"]
                if res["proposed_review_status"] != "unreviewed":
                    payload["review_status"] = {"people": res["proposed_review_status"]}
                sig["resolution_method"] = f"live_feedback_{res['method']}"
                sig["slot_candidates"] = res["slot_candidates"]
                if res.get("unmatched_tokens"):
                    sig["unmatched_tokens"] = res["unmatched_tokens"]
                else:
                    sig.pop("unmatched_tokens", None)
                conn.execute(
                    """
                    UPDATE proposals
                    SET tier = ?, confidence = ?, proposed_payload_json = ?, signals_json = ?,
                        proposed_review_status = ?, updated_at = ?
                    WHERE proposal_key = ?
                    """,
                    (
                        res["tier"],
                        res["confidence"],
                        json.dumps(payload, ensure_ascii=False),
                        json.dumps(sig, ensure_ascii=False),
                        res["proposed_review_status"],
                        now_iso,
                        r["proposal_key"],
                    ),
                )
                if is_tier_upgrade:
                    upgraded += 1
    return upgraded


def _record_decision_and_learn(
    conn: sqlite3.Connection,
    *,
    repo_root: Path,
    proposal_key: str,
    action: str,
    review_status: str,
    revised_payload: dict[str, Any] | None = None,
    reason_code: str | None = None,
    refresh_siblings: bool = True,
) -> int:
    row = conn.execute(
        """
        SELECT p.*, c.event_id
        FROM proposals p
        JOIN clips c ON c.clip_id = p.clip_id
        WHERE p.proposal_key = ?
        """,
        (proposal_key,),
    ).fetchone()
    if not row:
        raise ValueError(f"Proposal {proposal_key!r} not found.")

    now_iso = now_utc_iso()
    if action == "pending":
        with conn:
            conn.execute(
                "UPDATE proposals SET decision = 'pending', updated_at = ? WHERE proposal_key = ?",
                (now_iso, proposal_key),
            )
        return 0

    prop_payload = json.loads(row["proposed_payload_json"])
    sig = json.loads(row["signals_json"])

    # Preserve any staged in-place draft edits when the user clicks overall Complete / Partial (`accepted`)
    effective_rev = revised_payload
    effective_action = action
    if effective_rev is None and action == "accepted" and row["revised_payload_json"]:
        effective_rev = json.loads(row["revised_payload_json"])
        if review_status == "unreviewed":
            rs_map = dict(effective_rev.get("review_status") or {})
            rs_map.pop(row["topic"], None)
            if rs_map:
                effective_rev["review_status"] = rs_map
            else:
                effective_rev.pop("review_status", None)
        else:
            rs_map = dict(effective_rev.get("review_status") or {})
            rs_map[row["topic"]] = review_status
            effective_rev["review_status"] = rs_map
        effective_action = "revised"
    elif (
        effective_rev is None
        and action == "accepted"
        and review_status != str(row["proposed_review_status"] or "complete")
        and isinstance(prop_payload.get("review_status"), dict)
        and row["topic"] in prop_payload["review_status"]
    ):
        effective_rev = dict(prop_payload)
        rs_map = dict(effective_rev.get("review_status") or {})
        if review_status == "unreviewed":
            rs_map.pop(row["topic"], None)
        else:
            rs_map[row["topic"]] = review_status
        if rs_map:
            effective_rev["review_status"] = rs_map
        else:
            effective_rev.pop("review_status", None)
        effective_action = "revised"

    with conn:
        conn.execute(
            """
            UPDATE proposals
            SET decision = ?, proposed_review_status = ?, revised_payload_json = ?,
                reason_code = ?, updated_at = ?
            WHERE proposal_key = ?
            """,
            (
                effective_action,
                review_status,
                json.dumps(effective_rev, ensure_ascii=False) if effective_rev is not None else row["revised_payload_json"],
                reason_code,
                now_iso,
                proposal_key,
            ),
        )
        conn.execute(
            """
            INSERT INTO feedback_log (
                created_at, clip_id, topic, action, proposed_payload_json,
                final_payload_json, reason_code, signals_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_iso,
                row["clip_id"],
                row["topic"],
                effective_action,
                row["proposed_payload_json"],
                json.dumps(effective_rev, ensure_ascii=False) if effective_rev is not None else row["proposed_payload_json"],
                reason_code,
                row["signals_json"],
            ),
        )

    d_dir = repo_root / "scripts" / "tagging" / "data"
    learning_res = persist_feedback_learning(
        topic=row["topic"],
        action=effective_action,
        proposed_payload=prop_payload,
        final_payload=effective_rev if effective_action == "revised" else prop_payload,
        raw_name_tokens=sig.get("raw_name_tokens"),
        event_id=row["event_id"],
        reason_code=reason_code,
        data_dir=d_dir,
    )
    delta = learning_res.get("delta") if isinstance(learning_res, dict) else None
    ver_pair = update_cached_knowledge_store_from_feedback(repo_root, delta, data_dir=d_dir)
    _apply_feedback_delta_to_people_bootstrap_cache(repo_root, delta, ver_pair)

    if refresh_siblings and row["topic"] == "people" and effective_action in ("accepted", "revised"):
        return _refresh_pending_people_siblings(conn, repo_root, learning_delta=delta)
    return 0


AUTH_COOKIE_NAME = "lindy_studio_auth"

LOGIN_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lindy Collection Tagging Studio — Sign In</title>
<style>
  body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
         font-family: system-ui, sans-serif; background: #0f172a; color: #f1f5f9; }
  .box { background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 24px; width: 380px; }
  input { width: 100%; box-sizing: border-box; padding: 8px 10px; margin: 10px 0 14px;
          background: #0f172a; color: #f1f5f9; border: 1px solid #475569; border-radius: 6px; }
  button { width: 100%; padding: 8px 12px; background: #0284c7; color: #fff; border: 0;
           border-radius: 6px; font-weight: 600; cursor: pointer; }
</style>
</head>
<body>
  <form class="box" method="GET" action="/">
    <h3 style="margin:0 0 6px;">🎷 Tagging Studio (LAN Access)</h3>
    <p style="margin:0;color:#94a3b8;font-size:13px;">Paste the Studio access token printed by <code>scripts/tag_clips.py review --lan</code> (or open the full <code>?token=...</code> link once):</p>
    <input type="password" name="token" placeholder="Studio access token" autofocus required>
    <button type="submit">Unlock Studio</button>
  </form>
</body>
</html>
"""


def is_loopback_host(host: str) -> bool:
    return host.strip().lower() in ("127.0.0.1", "localhost", "::1")


def ensure_studio_token(workspace_dir: Path = DEFAULT_WORKSPACE_DIR, *, rotate: bool = False) -> str:
    """Load or generate a persistent 32-byte URL-safe studio token in .tagging/studio_token (0600)."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    token_path = workspace_dir / "studio_token"
    if not rotate and token_path.is_file():
        existing = token_path.read_text(encoding="utf-8").strip()
        if len(existing) >= 16:
            return existing
    token = secrets.token_urlsafe(24)
    fd = os.open(str(token_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token + "\n")
    return token


def detect_lan_addresses() -> list[str]:
    """Discover non-loopback, non-Docker IPv4 LAN/Tailscale addresses and .local hostname."""
    addrs: list[str] = []
    ip_bin = shutil.which("ip")
    if ip_bin:
        proc = subprocess.run(
            [ip_bin, "-4", "-o", "addr", "show", "scope", "global"],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in proc.stdout.splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            iface = parts[1]
            if iface.startswith(("docker", "br-", "veth", "virbr")):
                continue
            ip_cidr = parts[3]
            ip_only = ip_cidr.split("/", 1)[0]
            if ip_only and not ip_only.startswith("127.") and ip_only not in addrs:
                addrs.append(ip_only)

    if not addrs:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                cand = s.getsockname()[0]
                if cand and not cand.startswith("127."):
                    addrs.append(cand)
        except OSError:
            pass

    host_short = socket.gethostname().strip()
    if host_short and host_short not in ("localhost", "sandbox") and "." not in host_short:
        addrs.append(f"{host_short}.local")
    return addrs


def format_lan_access_urls(host: str, port: int, token: str | None) -> list[str]:
    suffix = f"/?token={token}" if token else "/"
    if host not in ("0.0.0.0", "::", ""):
        return [f"http://{host}:{port}{suffix}"]
    targets = detect_lan_addresses() or ["<YOUR-HOST-LAN-IP>"]
    return [f"http://{addr}:{port}{suffix}" for addr in targets]


def _execute_clip_escalation(
    conn: sqlite3.Connection,
    *,
    repo_root: Path,
    clip_id: str,
    topic: str,
    esc_mode: str,
    api_key: str,
    allow_overwrite_rejected: bool = False,
) -> dict[str, Any]:
    """Run a single clip escalation (`web`, `video`, or `decisions`) and persist non-clobbering proposals."""
    gem = GeminiValidator(conn, api_key)

    row = conn.execute(
        """
        SELECT c.*, cts.review_status, cts.whole_clip_tags_json, cts.segment_tag_count,
               COALESCE(ym.description, '') AS yt_description
        FROM clips c
        JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = ?
        LEFT JOIN yt_metadata ym ON ym.youtube_id = c.youtube_id
        WHERE c.clip_id = ?
        """,
        (topic, clip_id),
    ).fetchone()
    if not row:
        raise ValueError(f"Clip {clip_id!r} not found.")

    from scripts.tagging.topics.aerials import propose_aerials_for_clip
    from scripts.tagging.topics.catalog_topic import propose_catalog_topic_for_clip
    from scripts.tagging.topics.music import propose_music_for_clip
    from scripts.tagging.topics.people import propose_people_for_clip

    if topic == "people":
        ks, _ = _get_cached_bootstrapped_people_ks(conn, repo_root, writable=True)
        drafts = propose_people_for_clip(dict(row), ks, repo_root=repo_root, escalate=esc_mode, gemini=gem)
    else:
        ks = get_cached_knowledge_store(repo_root)
        if topic == "aerials":
            drafts = propose_aerials_for_clip(dict(row), ks, repo_root=repo_root, escalate="video", gemini=gem)
        elif topic == "music":
            drafts = propose_music_for_clip(dict(row), ks, repo_root=repo_root, escalate="video", gemini=gem)
        else:
            drafts = propose_catalog_topic_for_clip(
                dict(row), ks, topic=topic, repo_root=repo_root, escalate="video", gemini=gem
            )

    written = 0
    note_parts: list[str] = []
    with conn:
        for d in drafts:
            overwrite = False
            if allow_overwrite_rejected:
                cur_p = conn.execute(
                    "SELECT decision, revised_payload_json FROM proposals WHERE proposal_key = ?",
                    (d.proposal_key,),
                ).fetchone()
                # Never overwrite human-accepted/revised items or staged drafts; allow explicit single-row retry on rejected
                if cur_p and cur_p["decision"] == "rejected" and cur_p["revised_payload_json"] is None:
                    overwrite = True
            if upsert_proposal(
                conn,
                proposal_key=d.proposal_key,
                clip_id=d.clip_id,
                topic=d.topic,
                scope_kind=d.scope_kind,
                tier=d.tier,
                rung_used=d.rung_used,
                confidence=d.confidence,
                proposed_payload=d.proposed_payload,
                signals=d.signals,
                window_start_sec=d.window_start_sec,
                window_end_sec=d.window_end_sec,
                proposed_review_status=d.proposed_review_status,
                overwrite_reviewed=overwrite,
            ):
                written += 1
            g_obj = d.proposed_payload.get("global") or {}
            segs = d.proposed_payload.get("segments") or []
            if topic == "music":
                m_parts: list[str] = []
                if g_obj.get("song"):
                    m_parts.append(str(g_obj["song"]))
                if g_obj.get("performers"):
                    m_parts.append(", ".join(str(x) for x in g_obj["performers"]))
                if m_parts:
                    note_parts.append(f"{d.tier.replace('_', ' ')}: {' — '.join(m_parts)}")
                elif segs:
                    note_parts.append(f"{len(segs)} song segment(s)")
                elif d.scope_kind == "verify_empty":
                    note_parts.append("no music (complete)")
            else:
                g_tags = g_obj.get(topic) or []
                if g_tags:
                    note_parts.append(f"{d.tier.replace('_', ' ')}: {', '.join(str(x) for x in g_tags)}")
                elif segs:
                    note_parts.append(f"{len(segs)} segment(s)")
                elif d.scope_kind == "verify_empty":
                    note_parts.append("0 tags (complete)")

    return {
        "proposals_written": written,
        "drafts_count": len(drafts),
        "result_note": "; ".join(note_parts[:2]) if note_parts else ("no new tags" if drafts else "skipped"),
    }


class EscalationJobManager:
    """
    Bounded server-side background queue for `🌐 Web` and `✨ Gemini Video` escalations.
    Guarantees atomic non-overlapping clip selection across repeated `+15` batch clicks
    and keeps browser HTTP/1.x connections completely free during execution.
    """

    MAX_FINISHED_HISTORY = 200

    def __init__(self, db_path: Path, repo_root: Path, *, max_workers: int = 3) -> None:
        self.db_path = db_path
        self.repo_root = repo_root
        self.max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._queue: deque[str] = deque()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._active_clips: dict[tuple[str, str], str] = {}
        self._dispatched_by_mode: set[tuple[str, str, str]] = set()
        self._next_id = 1
        self._version = 0
        self._completed_seq = 0
        self._workers_started = False
        self._stopped = False

    def _ensure_workers_started(self) -> None:
        if self._workers_started:
            return
        self._workers_started = True
        for idx in range(self.max_workers):
            t = threading.Thread(
                target=self._worker_loop,
                name=f"tagging-gemini-worker-{idx + 1}",
                daemon=True,
            )
            t.start()

    def shutdown(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    def _prune_history_locked(self) -> None:
        finished = [
            j
            for j in self._jobs.values()
            if j["status"] in ("completed", "error", "cancelled")
        ]
        if len(finished) > self.MAX_FINISHED_HISTORY:
            finished.sort(key=lambda x: float(x.get("finished_at") or 0.0))
            for stale in finished[: len(finished) - self.MAX_FINISHED_HISTORY]:
                self._jobs.pop(stale["job_id"], None)

    def _enqueue_clips_locked(
        self,
        *,
        clip_ids: list[str],
        topic: str,
        mode: str,
        api_key: str,
        source: str,
    ) -> int:
        added = 0
        now_ts = time.time()
        for cid in clip_ids:
            active_key = (cid, topic)
            mode_key = (cid, topic, mode)
            if active_key in self._active_clips:
                continue
            if source == "batch" and mode_key in self._dispatched_by_mode:
                continue
            job_id = f"job-{self._next_id}"
            self._next_id += 1
            self._jobs[job_id] = {
                "job_id": job_id,
                "clip_id": cid,
                "topic": topic,
                "mode": mode,
                "source": source,
                "status": "queued",
                "queued_at": now_ts,
                "started_at": None,
                "finished_at": None,
                "duration_sec": None,
                "result_note": "",
                "error": None,
                "_api_key": api_key,
            }
            self._queue.append(job_id)
            self._active_clips[active_key] = job_id
            self._dispatched_by_mode.add(mode_key)
            added += 1
        if added > 0:
            self._version += 1
            self._ensure_workers_started()
            self._cond.notify_all()
        return added

    def enqueue_single(
        self,
        *,
        clip_id: str,
        topic: str,
        mode: str,
        api_key: str | None,
    ) -> dict[str, Any]:
        key = resolve_gemini_api_key(api_key)
        if not key:
            raise ValueError("Provide GEMINI_API_KEY in the top bar or environment.")
        if mode not in ("web", "video"):
            mode = "video"
        if mode == "web" and topic != "people":
            raise ValueError("Web competition results search is only supported for the People topic.")
        with self._cond:
            added = self._enqueue_clips_locked(
                clip_ids=[clip_id],
                topic=topic,
                mode=mode,
                api_key=key,
                source="single",
            )
            snap = self._snapshot_locked()
        return {"ok": True, "queued_added": added, "remaining_eligible": 0, "jobs_snapshot": snap}

    def enqueue_batch(
        self,
        conn: sqlite3.Connection,
        *,
        topic: str,
        mode: str,
        limit: int = 15,
        event_id: str | None = None,
        scope: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        key = resolve_gemini_api_key(api_key)
        if not key:
            raise ValueError("Provide GEMINI_API_KEY in the top bar or environment for Gemini batch escalation.")
        if topic not in TOPICS:
            raise ValueError(f"Unsupported topic {topic!r}.")
        if mode not in ("web", "video"):
            mode = "video"
        if mode == "web" and topic != "people":
            raise ValueError("Web competition results search is only supported for the People topic.")
        batch_lim = max(1, min(200, int(limit or 15)))

        # Auto-seed deterministic Rung-1 proposals for `people` or `music` (<0.2s, 0 tokens) when unseeded clips exist
        if topic == "people":
            unseeded = conn.execute(
                """
                SELECT 1
                FROM clips c
                JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = 'people'
                LEFT JOIN proposals p ON p.clip_id = c.clip_id AND p.topic = 'people'
                WHERE cts.review_status = 'unreviewed'
                  AND cts.whole_clip_tags_json = '[]'
                  AND c.structural_scope IN ('couple', 'solo', 'multi_spotlight')
                  AND p.proposal_key IS NULL
                LIMIT 1
                """
            ).fetchone()
            if unseeded is not None:
                ks = get_cached_knowledge_store(self.repo_root, writable=True)
                run_proposer_for_topic(
                    conn,
                    ks,
                    topic="people",
                    repo_root=self.repo_root,
                    event_id=event_id,
                    scope_filter=scope,
                    escalate="none",
                )
        elif topic == "music":
            unseeded_music = conn.execute(
                """
                SELECT 1
                FROM clips c
                JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = 'music'
                LEFT JOIN proposals p ON p.clip_id = c.clip_id AND p.topic = 'music'
                WHERE cts.review_status = 'unreviewed'
                  AND cts.whole_clip_tags_json = '[]'
                  AND cts.segment_tag_count = 0
                  AND (c.youtube_id IS NOT NULL OR (c.local_backup_relpath IS NOT NULL AND c.local_backup_relpath != ''))
                  AND p.proposal_key IS NULL
                LIMIT 1
                """
            ).fetchone()
            if unseeded_music is not None:
                ks = get_cached_knowledge_store(self.repo_root)
                run_proposer_for_topic(
                    conn,
                    ks,
                    topic="music",
                    repo_root=self.repo_root,
                    event_id=event_id,
                    scope_filter=scope,
                    escalate="none",
                )

        where_clip: list[str] = []
        params: list[Any] = [topic]
        if event_id:
            where_clip.append("c.event_id = ?")
            params.append(event_id)
        if scope:
            where_clip.append("c.structural_scope = ?")
            params.append(scope)
        if mode == "video":
            where_clip.append(
                "(c.youtube_id IS NOT NULL OR (c.local_backup_relpath IS NOT NULL AND c.local_backup_relpath != ''))"
            )
        clip_and = (" AND " + " AND ".join(where_clip)) if where_clip else ""

        candidate_ids: list[str] = []
        if topic == "people":
            rows = conn.execute(
                f"""
                SELECT p.clip_id, p.tier, p.confidence, p.signals_json
                FROM proposals p
                JOIN clips c ON c.clip_id = p.clip_id
                JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = p.topic
                WHERE p.topic = ?
                  AND p.decision = 'pending'
                  AND p.revised_payload_json IS NULL
                  AND cts.review_status = 'unreviewed'
                  AND cts.whole_clip_tags_json = '[]'
                  AND p.tier NOT IN ('high_confidence', 'gemini_verified')
                  {clip_and}
                ORDER BY CASE WHEN p.tier = 'needs_escalation' THEN 0 ELSE 1 END ASC,
                         p.confidence ASC,
                         c.clip_id ASC
                """,
                params,
            ).fetchall()
            for r in rows:
                sig = json.loads(r["signals_json"])
                if mode == "web" and ("gemini_web_results" in sig or "gemini_intro" in sig):
                    continue
                if mode == "video" and "gemini_intro" in sig:
                    continue
                candidate_ids.append(str(r["clip_id"]))
        elif topic == "music":
            rows = conn.execute(
                f"""
                SELECT p.clip_id
                FROM proposals p
                JOIN clips c ON c.clip_id = p.clip_id
                JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = p.topic
                WHERE p.topic = ?
                  AND p.decision = 'pending'
                  AND p.revised_payload_json IS NULL
                  AND cts.review_status = 'unreviewed'
                  AND cts.whole_clip_tags_json = '[]'
                  AND cts.segment_tag_count = 0
                  AND p.rung_used < 3
                  AND p.tier NOT IN ('high_confidence', 'gemini_verified')
                  {clip_and}
                ORDER BY p.confidence DESC, c.clip_id ASC
                """,
                params,
            ).fetchall()
            candidate_ids = [str(r["clip_id"]) for r in rows]
        else:
            from scripts.tagging.topics.aerials import STRICT_NO_AERIALS_DIV_RE

            blocked = {
                str(r["clip_id"])
                for r in conn.execute(
                    """
                    SELECT DISTINCT clip_id
                    FROM proposals
                    WHERE topic = ?
                      AND (decision != 'pending' OR revised_payload_json IS NOT NULL OR rung_used >= 3 OR tier IN ('high_confidence', 'gemini_verified'))
                    """,
                    (topic,),
                ).fetchall()
            }
            rows = conn.execute(
                f"""
                SELECT c.clip_id, c.title
                FROM clips c
                JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = ?
                WHERE cts.review_status = 'unreviewed'
                  AND cts.whole_clip_tags_json = '[]'
                  AND cts.segment_tag_count = 0
                  {clip_and}
                ORDER BY c.clip_id ASC
                """,
                params,
            ).fetchall()
            for r in rows:
                cid = str(r["clip_id"])
                if cid in blocked:
                    continue
                if topic == "aerials" and STRICT_NO_AERIALS_DIV_RE.search(str(r["title"] or "")):
                    continue
                candidate_ids.append(cid)

        with self._cond:
            available = [
                cid
                for cid in candidate_ids
                if (cid, topic) not in self._active_clips and (cid, topic, mode) not in self._dispatched_by_mode
            ]
            chosen = available[:batch_lim]
            added = self._enqueue_clips_locked(
                clip_ids=chosen,
                topic=topic,
                mode=mode,
                api_key=key,
                source="batch",
            )
            remaining = max(0, len(available) - added)
            snap = self._snapshot_locked()

        return {
            "ok": True,
            "queued_added": added,
            "queued_clip_ids": chosen[:added],
            "remaining_eligible": remaining,
            "jobs_snapshot": snap,
        }

    def cancel_or_clear(
        self,
        *,
        job_id: str | None = None,
        cancel_all_queued: bool = False,
        clear_finished: bool = False,
    ) -> dict[str, Any]:
        cancelled = 0
        cleared = 0
        now_ts = time.time()
        with self._cond:
            if job_id:
                j = self._jobs.get(job_id)
                if j and j["status"] == "queued":
                    j["status"] = "cancelled"
                    j["finished_at"] = now_ts
                    self._active_clips.pop((j["clip_id"], j["topic"]), None)
                    self._dispatched_by_mode.discard((j["clip_id"], j["topic"], j["mode"]))
                    try:
                        self._queue.remove(job_id)
                    except ValueError:
                        pass
                    self._jobs.pop(job_id, None)
                    cancelled += 1
            if cancel_all_queued:
                while self._queue:
                    jid = self._queue.popleft()
                    j = self._jobs.pop(jid, None)
                    if j and j["status"] == "queued":
                        self._active_clips.pop((j["clip_id"], j["topic"]), None)
                        self._dispatched_by_mode.discard((j["clip_id"], j["topic"], j["mode"]))
                        cancelled += 1
            if clear_finished:
                to_del = [
                    jid
                    for jid, j in self._jobs.items()
                    if j["status"] in ("completed", "error", "cancelled")
                ]
                for jid in to_del:
                    self._jobs.pop(jid, None)
                    cleared += 1
            if cancelled or cleared:
                self._version += 1
            snap = self._snapshot_locked()
        return {"ok": True, "cancelled": cancelled, "cleared": cleared, "jobs_snapshot": snap}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> dict[str, Any]:
        now_ts = time.time()
        q_order = {jid: idx + 1 for idx, jid in enumerate(self._queue)}

        running_list: list[dict[str, Any]] = []
        queued_list: list[dict[str, Any]] = []
        finished_list: list[dict[str, Any]] = []
        active_by_clip: dict[str, dict[str, Any]] = {}

        running_web = 0
        running_video = 0
        queued_web = 0
        queued_video = 0
        completed_cnt = 0
        errors_cnt = 0

        for jid, j in self._jobs.items():
            st = j["status"]
            if st == "cancelled":
                continue
            pub = {
                "job_id": jid,
                "clip_id": j["clip_id"],
                "topic": j["topic"],
                "mode": j["mode"],
                "source": j["source"],
                "status": st,
                "queue_pos": q_order.get(jid),
                "elapsed_sec": round(max(0.0, now_ts - float(j["started_at"])), 1) if (st == "running" and j["started_at"]) else 0.0,
                "duration_sec": j["duration_sec"],
                "result_note": j["result_note"],
                "error": j["error"],
                "queued_at": j["queued_at"],
                "finished_at": j["finished_at"],
            }
            if st == "running":
                running_list.append(pub)
                if j["mode"] == "web":
                    running_web += 1
                else:
                    running_video += 1
                active_by_clip[f"{j['clip_id']}:{j['topic']}"] = pub
            elif st == "queued":
                queued_list.append(pub)
                if j["mode"] == "web":
                    queued_web += 1
                else:
                    queued_video += 1
                active_by_clip[f"{j['clip_id']}:{j['topic']}"] = pub
            elif st == "completed":
                completed_cnt += 1
                finished_list.append(pub)
            elif st == "error":
                errors_cnt += 1
                finished_list.append(pub)

        running_list.sort(key=lambda x: float(x["queued_at"]))
        queued_list.sort(key=lambda x: int(x["queue_pos"] or 999999))
        finished_list.sort(key=lambda x: float(x["finished_at"] or 0.0), reverse=True)

        running_total = running_web + running_video
        queued_total = queued_web + queued_video
        return {
            "summary": {
                "running": running_total,
                "running_web": running_web,
                "running_video": running_video,
                "queued": queued_total,
                "queued_web": queued_web,
                "queued_video": queued_video,
                "in_process_total": running_total + queued_total,
                "completed": completed_cnt,
                "errors": errors_cnt,
                "completed_seq": self._completed_seq,
                "version": self._version,
            },
            "active_by_clip": active_by_clip,
            "jobs": running_list + queued_list + finished_list[:100],
        }

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._stopped and not self._queue:
                    self._cond.wait()
                if self._stopped:
                    return
                jid = self._queue.popleft()
                j = self._jobs.get(jid)
                if not j or j["status"] != "queued":
                    continue
                j["status"] = "running"
                j["started_at"] = time.time()
                self._version += 1
                clip_id = str(j["clip_id"])
                topic = str(j["topic"])
                mode = str(j["mode"])
                api_key = str(j["_api_key"])
                allow_overwrite = j["source"] == "single"

            err_msg: str | None = None
            res_note = ""
            conn = open_workspace_db(self.db_path)
            try:
                res = _execute_clip_escalation(
                    conn,
                    repo_root=self.repo_root,
                    clip_id=clip_id,
                    topic=topic,
                    esc_mode=mode,
                    api_key=api_key,
                    allow_overwrite_rejected=allow_overwrite,
                )
                res_note = str(res.get("result_note") or "")
            except Exception as exc:
                err_msg = str(exc)
            finally:
                conn.close()

            with self._cond:
                fin_ts = time.time()
                self._active_clips.pop((clip_id, topic), None)
                j_done = self._jobs.get(jid)
                if j_done:
                    j_done["finished_at"] = fin_ts
                    j_done["duration_sec"] = round(max(0.0, fin_ts - float(j_done["started_at"] or fin_ts)), 1)
                    j_done.pop("_api_key", None)
                    if err_msg is None:
                        j_done["status"] = "completed"
                        j_done["result_note"] = res_note
                    else:
                        j_done["status"] = "error"
                        j_done["error"] = err_msg
                        self._dispatched_by_mode.discard((clip_id, topic, mode))
                self._completed_seq += 1
                self._version += 1
                self._prune_history_locked()


_JOB_MANAGER_INIT_LOCK = threading.Lock()


class StudioHandler(BaseHTTPRequestHandler):
    db_path: Path = DEFAULT_SQLITE_PATH
    repo_root: Path = REPO_ROOT
    backup_dir: Path | None = None
    initial_topic: str = "people"
    initial_event: str = ""
    auth_token: str | None = None
    cookies_path: Path | None = None
    use_default_cookies: bool = True
    youtube_api_key: str | None = None
    use_youtube_api: bool = True
    yt_dlp_sleep_sec: float = 1.5
    job_manager: EscalationJobManager | None = None

    def _effective_backup_dir(self) -> Path:
        return resolve_backup_dir(self.repo_root, self.backup_dir)

    def _local_cors_origin(self) -> str | None:
        origin = (self.headers.get("Origin") or "").strip()
        return origin if is_allowed_local_cors_origin(origin) else None

    def _is_backup_media_authorized(self, qs: dict[str, list[str]]) -> bool:
        if self._is_authenticated():
            return True
        client_ip = (self.client_address[0] or "").strip()
        if client_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return True
        if self.auth_token and "token" in qs:
            provided = (qs["token"][0] or "").strip()
            if provided and hmac.compare_digest(provided, self.auth_token):
                return True
        return False

    @classmethod
    def _get_job_manager(cls) -> EscalationJobManager:
        with _JOB_MANAGER_INIT_LOCK:
            if "job_manager" not in cls.__dict__ or cls.job_manager is None:
                cls.job_manager = EscalationJobManager(cls.db_path, cls.repo_root, max_workers=3)
            return cls.job_manager

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _conn(self) -> sqlite3.Connection:
        return open_workspace_db(self.db_path)

    def _is_authenticated(self) -> bool:
        if not self.auth_token:
            return True
        hdr_tok = (self.headers.get("X-Studio-Token") or "").strip()
        if hdr_tok and hmac.compare_digest(hdr_tok, self.auth_token):
            return True
        raw_cookie = self.headers.get("Cookie") or ""
        if raw_cookie:
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
                morsel = jar.get(AUTH_COOKIE_NAME)
                if morsel and hmac.compare_digest(morsel.value, self.auth_token):
                    return True
            except Exception:
                pass
        return False

    def _verify_same_origin_post(self) -> bool:
        """Prevent cross-site POST CSRF and DNS-rebinding when bound to LAN."""
        if not self.auth_token:
            return True
        origin = (self.headers.get("Origin") or "").strip()
        host_hdr = (self.headers.get("Host") or "").strip()
        if origin:
            o_netloc = urlparse(origin).netloc
            if not host_hdr or o_netloc.lower() != host_hdr.lower():
                return False
        return True

    def _send_json(self, obj: Any, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n > 0 else {}

    def _serve_backup_video(self, conn: sqlite3.Connection, clip_id: str, *, head_only: bool = False) -> None:
        """Stream `./backup/<file>` (or configured/worktree backup dir) with HTTP 206 byte-range support."""
        row = conn.execute(
            "SELECT youtube_id, clip_path, local_backup_relpath FROM clips WHERE clip_id = ?",
            (clip_id,),
        ).fetchone()
        if not row:
            self._send_json({"error": f"Unknown clip {clip_id!r}."}, status=404)
            return

        eff_backup_dir = self._effective_backup_dir()
        root_resolved = self.repo_root.resolve()
        rel_path = str(row["local_backup_relpath"] or "").strip()
        abs_file = resolve_backup_media_path(rel_path, repo_root=self.repo_root, backup_dir=eff_backup_dir)
        if abs_file is None:
            live_backups = get_cached_local_backups(eff_backup_dir, repo_root=self.repo_root)
            media_key = str(row["youtube_id"] or "").strip()
            if not media_key and row["clip_path"]:
                md_file = (root_resolved / str(row["clip_path"])).resolve()
                if md_file.is_relative_to(root_resolved) and md_file.is_file():
                    fm_live, _ = load_frontmatter(md_file)
                    media_key = str(fm_live.get("instagram_id") or "").strip()
            rel_path = live_backups.get(media_key, "") if media_key else ""
            if not rel_path:
                self._send_json({"error": f"No local ./backup/ file found for clip {clip_id!r}."}, status=404)
                return
            abs_file = resolve_backup_media_path(rel_path, repo_root=self.repo_root, backup_dir=eff_backup_dir)
            if abs_file is None:
                self._send_json({"error": f"Backup file missing on disk for {clip_id!r}."}, status=404)
                return
            with conn:
                conn.execute(
                    "UPDATE clips SET local_backup_relpath = ?, synced_at = ? WHERE clip_id = ?",
                    (rel_path, now_utc_iso(), clip_id),
                )

        stream_media_file_http(self, abs_file, head_only=head_only, cors_origin=self._local_cors_origin())

    def _serve_backup_by_media_id(self, media_id: str, *, head_only: bool = False) -> None:
        """Stream a local backup file directly by YouTube/Instagram media ID (used by localhost:4000 preview)."""
        eff_backup_dir = self._effective_backup_dir()
        by_id = get_cached_backup_files_by_id(eff_backup_dir)
        target = by_id.get(media_id)
        cors = self._local_cors_origin()
        if target is None or not target.is_relative_to(eff_backup_dir) or not target.is_file():
            raw = json.dumps({"error": f"No local backup found for {media_id!r}."}).encode("utf-8")
            self.send_response(404)
            if cors:
                self.send_header("Access-Control-Allow-Origin", cors)
                self.send_header("Vary", "Origin")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if not head_only:
                self.wfile.write(raw)
            return
        stream_media_file_http(self, target, head_only=head_only, cors_origin=cors)

    def do_OPTIONS(self) -> None:
        cors = self._local_cors_origin()
        self.send_response(204)
        if cors:
            self.send_header("Access-Control-Allow-Origin", cors)
            self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Range, Content-Type, X-Studio-Token")
            self.send_header("Vary", "Origin")
        self.end_headers()

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path.startswith("/api/backup-by-yt/"):
            if not self._is_backup_media_authorized(qs):
                self.send_response(401)
                self.end_headers()
                return
            media_id = unquote(parsed.path[len("/api/backup-by-yt/") :].strip("/"))
            self._serve_backup_by_media_id(media_id, head_only=True)
            return
        if not self._is_authenticated():
            self.send_response(401)
            self.end_headers()
            return
        if parsed.path.startswith("/api/backup-video/"):
            clip_id = parsed.path[len("/api/backup-video/") :].strip("/")
            conn = self._conn()
            try:
                self._serve_backup_video(conn, clip_id, head_only=True)
            finally:
                conn.close()
            return
        self.send_response(404)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)

        # Exchange ?token=... into an HttpOnly cookie and 303 redirect to clean '/' (protecting YouTube Referer)
        if self.auth_token and parsed.path == "/" and "token" in qs:
            provided = (qs["token"][0] or "").strip()
            if hmac.compare_digest(provided, self.auth_token):
                self.send_response(303)
                self.send_header("Location", "/")
                self.send_header(
                    "Set-Cookie",
                    f"{AUTH_COOKIE_NAME}={self.auth_token}; HttpOnly; Path=/; Max-Age=2592000; SameSite=Lax",
                )
                self.end_headers()
                return

        if parsed.path == "/api/backup-index":
            if not self._is_backup_media_authorized(qs):
                self._send_json({"error": "Unauthorized"}, status=401)
                return
            eff_backup_dir = self._effective_backup_dir()
            by_id = get_cached_backup_files_by_id(eff_backup_dir)
            cors = self._local_cors_origin()
            raw = json.dumps(
                {
                    "ok": True,
                    "backup_dir": str(eff_backup_dir),
                    "count": len(by_id),
                    "backups": {k: v.suffix.lower() for k, v in sorted(by_id.items())},
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            if cors:
                self.send_header("Access-Control-Allow-Origin", cors)
                self.send_header("Vary", "Origin")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if parsed.path.startswith("/api/backup-by-yt/"):
            if not self._is_backup_media_authorized(qs):
                self._send_json({"error": "Unauthorized"}, status=401)
                return
            media_id = unquote(parsed.path[len("/api/backup-by-yt/") :].strip("/"))
            self._serve_backup_by_media_id(media_id, head_only=False)
            return

        if not self._is_authenticated():
            if parsed.path.startswith("/api/"):
                self._send_json(
                    {"error": "Unauthorized: open the ?token=... LAN URL printed on the headless machine."},
                    status=401,
                )
            else:
                raw_login = LOGIN_HTML.encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw_login)))
                self.end_headers()
                self.wfile.write(raw_login)
            return

        conn = self._conn()
        try:
            if parsed.path == "/":
                raw = STUDIO_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if parsed.path.startswith("/api/backup-video/"):
                clip_id = parsed.path[len("/api/backup-video/") :].strip("/")
                self._serve_backup_video(conn, clip_id, head_only=False)
                return

            if parsed.path == "/api/init":
                ks, total_clips = _get_cached_bootstrapped_people_ks(conn, self.repo_root, writable=False)

                cat_by_topic: dict[str, list[dict[str, Any]]] = {}
                for col in CATALOG_COLLECTIONS:
                    if col == "people":
                        p_cat = ks.catalog.get("people") or {}
                        cat_by_topic[col] = [
                            {
                                "id": s,
                                "title": p.title,
                                "in_catalog": ks.is_in_catalog("people", s),
                                "historical_figure": p.historical_figure,
                                "categories": (p_cat.get(s) or {}).get("categories", []),
                            }
                            for s, p in sorted(ks.people.items(), key=lambda kv: kv[1].title.lower())
                        ]
                    else:
                        cat_by_topic[col] = [
                            {"id": cid, "title": meta["title"], "in_catalog": True}
                            for cid, meta in sorted((ks.catalog.get(col) or {}).items())
                        ]

                eff_backup_dir = self._effective_backup_dir()
                has_yt_api = bool(
                    self.use_youtube_api and resolve_youtube_api_key(self.youtube_api_key)
                )
                ev_rows = conn.execute(
                    "SELECT event_id, COUNT(*) AS cnt FROM clips WHERE event_id IS NOT NULL GROUP BY event_id ORDER BY cnt DESC, event_id ASC"
                ).fetchall()
                self._send_json(
                    {
                        "topics_meta": TOPIC_META,
                        "catalog_by_topic": cat_by_topic,
                        "total_clips": total_clips,
                        "local_backups_count": len(get_cached_local_backups(eff_backup_dir, repo_root=self.repo_root)),
                        "backup_dir": str(eff_backup_dir),
                        "youtube_data_api_enabled": has_yt_api,
                        "youtube_data_api_disabled": not self.use_youtube_api,
                        "events": [{"event_id": r["event_id"], "count": r["cnt"]} for r in ev_rows],
                        "initial_topic": self.initial_topic,
                        "initial_event": self.initial_event,
                    }
                )
                return

            if parsed.path == "/api/jobs":
                self._send_json(self._get_job_manager().snapshot())
                return

            if parsed.path == "/api/items":
                topic = (qs.get("topic") or ["people"])[0]
                view = (qs.get("view") or ["pending"])[0]
                ev = (qs.get("event") or [""])[0].strip() or None
                scope = (qs.get("scope") or [""])[0].strip() or None
                jobs_snap = self._get_job_manager().snapshot()

                where_clip = []
                c_params: list[Any] = []
                if ev:
                    where_clip.append("c.event_id = ?")
                    c_params.append(ev)
                if scope:
                    where_clip.append("c.structural_scope = ?")
                    c_params.append(scope)
                clip_sql_and = (" AND " + " AND ".join(where_clip)) if where_clip else ""

                # Compute tab counts for active topic + event/scope filter
                counts: dict[str, int] = {
                    "pending": 0,
                    "green": 0,
                    "yellow": 0,
                    "amber": 0,
                    "approved": 0,
                    "in_process": int(jobs_snap["summary"]["in_process_total"]),
                }
                for r in conn.execute(
                    f"""
                    SELECT p.decision, p.tier, COUNT(*) AS cnt
                    FROM proposals p
                    JOIN clips c ON c.clip_id = p.clip_id
                    WHERE p.topic = ? {clip_sql_and}
                    GROUP BY p.decision, p.tier
                    """,
                    [topic, *c_params],
                ):
                    if r["decision"] == "pending":
                        counts["pending"] += r["cnt"]
                        if r["tier"] in ("high_confidence", "gemini_verified"):
                            counts["green"] += r["cnt"]
                        elif r["tier"] == "partnership_inferred":
                            counts["yellow"] += r["cnt"]
                        else:
                            counts["amber"] += r["cnt"]
                    elif r["decision"] in ("accepted", "revised"):
                        counts["approved"] += r["cnt"]

                for r in conn.execute(
                    f"""
                    SELECT cts.review_status, COUNT(*) AS cnt
                    FROM clips c
                    JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = ?
                    WHERE 1=1 {clip_sql_and}
                    GROUP BY cts.review_status
                    """,
                    [topic, *c_params],
                ):
                    if r["review_status"] == "unreviewed":
                        counts["unreviewed_clips"] = r["cnt"]
                    elif r["review_status"] == "partial":
                        counts["partial_clips"] = r["cnt"]

                approved_total = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM proposals WHERE decision IN ('accepted', 'revised') AND applied_at IS NULL"
                ).fetchone()["cnt"]
                ks = get_cached_knowledge_store(self.repo_root)
                queued_stubs_by_col = _collect_queued_stubs_by_col(conn, ks)
                queued_stubs = queued_stubs_by_col.get(topic, {})
                eff_backup_dir = self._effective_backup_dir()
                live_backups = get_cached_local_backups(eff_backup_dir, repo_root=self.repo_root)

                def _resolve_item_backup(raw_b_rel: str | None, yt_id: str | None) -> tuple[bool, str]:
                    b_rel_cand = str(raw_b_rel or "").strip()
                    abs_b = resolve_backup_media_path(b_rel_cand, repo_root=self.repo_root, backup_dir=eff_backup_dir)
                    if abs_b is None and yt_id:
                        b_rel_cand = live_backups.get(yt_id, "")
                        abs_b = resolve_backup_media_path(b_rel_cand, repo_root=self.repo_root, backup_dir=eff_backup_dir)
                    return (True, abs_b.suffix.lower()) if abs_b is not None else (False, "")

                items: list[dict[str, Any]] = []
                if view == "in_process":
                    seen_clip_topics: set[tuple[str, str]] = set()
                    for j in jobs_snap["jobs"]:
                        j_cid = str(j["clip_id"])
                        j_top = str(j["topic"])
                        if (j_cid, j_top) in seen_clip_topics:
                            continue
                        seen_clip_topics.add((j_cid, j_top))

                        p_rows = conn.execute(
                            """
                            SELECT p.*, c.youtube_id, c.title, c.event_id, c.structural_scope,
                                   c.local_backup_relpath, cts.review_status AS fm_status
                            FROM proposals p
                            JOIN clips c ON c.clip_id = p.clip_id
                            JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = p.topic
                            WHERE p.clip_id = ? AND p.topic = ?
                            ORDER BY p.confidence DESC, p.proposal_key ASC
                            """,
                            (j_cid, j_top),
                        ).fetchall()
                        if p_rows:
                            for r in p_rows:
                                eff = (
                                    json.loads(r["revised_payload_json"])
                                    if r["revised_payload_json"]
                                    else json.loads(r["proposed_payload_json"])
                                )
                                sig = json.loads(r["signals_json"])
                                if j_top == "music":
                                    eff = normalize_music_payload(eff, ks)
                                    sig = normalize_music_signals(sig, ks)
                                if r["decision"] == "pending":
                                    sig = _augment_live_close_matches(eff, sig, ks, queued_stubs_by_col, j_top)
                                b_ok, b_ext = _resolve_item_backup(r["local_backup_relpath"], r["youtube_id"])
                                items.append(
                                    {
                                        "row_key": f"job:{j['job_id']}:{r['proposal_key']}",
                                        "proposal_key": r["proposal_key"],
                                        "clip_id": r["clip_id"],
                                        "item_topic": j_top,
                                        "job_info": j,
                                        "youtube_id": r["youtube_id"],
                                        "has_local_backup": b_ok,
                                        "local_backup_ext": b_ext,
                                        "title": r["title"],
                                        "event_id": r["event_id"],
                                        "structural_scope": r["structural_scope"],
                                        "frontmatter_topic_status": r["fm_status"],
                                        "scope_kind": r["scope_kind"],
                                        "tier": r["tier"],
                                        "confidence": r["confidence"],
                                        "window_start_sec": r["window_start_sec"],
                                        "window_end_sec": r["window_end_sec"],
                                        "decision": r["decision"],
                                        "has_draft_edits": bool(r["revised_payload_json"]),
                                        "effective_payload": eff,
                                        "signals": sig,
                                    }
                                )
                        else:
                            c_row = conn.execute(
                                """
                                SELECT c.*, cts.review_status AS fm_status, cts.whole_clip_tags_json, cts.segment_tag_count
                                FROM clips c
                                JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = ?
                                WHERE c.clip_id = ?
                                """,
                                (j_top, j_cid),
                            ).fetchone()
                            if c_row:
                                existing_tags = json.loads(c_row["whole_clip_tags_json"])
                                g_block = _whole_tags_to_global_block(j_top, existing_tags)
                                direct_eff: dict[str, Any] = {"global": g_block} if g_block else {}
                                direct_scope = TOPIC_META.get(j_top, {}).get("default_mode", "whole_clip")
                                if j_top == "music" and int(c_row["segment_tag_count"] or 0) > 0 and c_row["clip_path"]:
                                    md_p = self.repo_root / str(c_row["clip_path"])
                                    if md_p.is_file():
                                        fm_d, _ = load_frontmatter(md_p)
                                        m_segs = [
                                            s for s in (fm_d.get("segments") or [])
                                            if isinstance(s, dict) and (s.get("song") or s.get("performers") or s.get("band") or s.get("bands"))
                                        ]
                                        if m_segs:
                                            direct_eff = normalize_music_payload({**direct_eff, "segments": m_segs}, ks)
                                            direct_scope = "multi_segment"
                                b_ok, b_ext = _resolve_item_backup(c_row["local_backup_relpath"], c_row["youtube_id"])
                                items.append(
                                    {
                                        "row_key": f"job:{j['job_id']}:direct:{j_cid}:{j_top}",
                                        "proposal_key": None,
                                        "clip_id": j_cid,
                                        "item_topic": j_top,
                                        "job_info": j,
                                        "youtube_id": c_row["youtube_id"],
                                        "has_local_backup": b_ok,
                                        "local_backup_ext": b_ext,
                                        "title": c_row["title"],
                                        "event_id": c_row["event_id"],
                                        "structural_scope": c_row["structural_scope"],
                                        "frontmatter_topic_status": c_row["fm_status"],
                                        "scope_kind": direct_scope,
                                        "tier": "unreviewed",
                                        "confidence": 0,
                                        "window_start_sec": None,
                                        "window_end_sec": None,
                                        "decision": "pending",
                                        "effective_payload": direct_eff,
                                        "signals": {},
                                    }
                                )
                elif view in ("unreviewed_clips", "partial_clips"):
                    target_rs = "unreviewed" if view == "unreviewed_clips" else "partial"
                    rows = conn.execute(
                        f"""
                        SELECT c.*, cts.review_status AS fm_status, cts.whole_clip_tags_json, cts.segment_tag_count
                        FROM clips c
                        JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = ?
                        WHERE cts.review_status = ? {clip_sql_and}
                        ORDER BY c.clip_id
                        LIMIT 250
                        """,
                        [topic, target_rs, *c_params],
                    ).fetchall()
                    for r in rows:
                        existing_tags = json.loads(r["whole_clip_tags_json"])
                        g_block = _whole_tags_to_global_block(topic, existing_tags)
                        direct_eff = {"global": g_block} if g_block else {}
                        direct_scope = TOPIC_META.get(topic, {}).get("default_mode", "whole_clip")
                        if topic == "music" and int(r["segment_tag_count"] or 0) > 0 and r["clip_path"]:
                            md_p = self.repo_root / str(r["clip_path"])
                            if md_p.is_file():
                                fm_d, _ = load_frontmatter(md_p)
                                m_segs = [
                                    s for s in (fm_d.get("segments") or [])
                                    if isinstance(s, dict) and (s.get("song") or s.get("performers") or s.get("band") or s.get("bands"))
                                ]
                                if m_segs:
                                    direct_eff = normalize_music_payload({**direct_eff, "segments": m_segs}, ks)
                                    direct_scope = "multi_segment"
                        b_ok, b_ext = _resolve_item_backup(r["local_backup_relpath"], r["youtube_id"])
                        items.append(
                            {
                                "row_key": f"direct:{r['clip_id']}:{topic}",
                                "proposal_key": None,
                                "clip_id": r["clip_id"],
                                "youtube_id": r["youtube_id"],
                                "has_local_backup": b_ok,
                                "local_backup_ext": b_ext,
                                "title": r["title"],
                                "event_id": r["event_id"],
                                "structural_scope": r["structural_scope"],
                                "frontmatter_topic_status": r["fm_status"],
                                "scope_kind": direct_scope,
                                "tier": "unreviewed",
                                "confidence": 0,
                                "window_start_sec": None,
                                "window_end_sec": None,
                                "decision": "pending",
                                "effective_payload": direct_eff,
                                "signals": {},
                            }
                        )
                else:
                    dec_clause = "p.decision = 'pending'"
                    if view == "green":
                        dec_clause = "p.decision = 'pending' AND p.tier IN ('high_confidence', 'gemini_verified')"
                    elif view == "yellow":
                        dec_clause = "p.decision = 'pending' AND p.tier = 'partnership_inferred'"
                    elif view == "amber":
                        dec_clause = "p.decision = 'pending' AND p.tier = 'needs_escalation'"
                    elif view == "approved":
                        dec_clause = "p.decision IN ('accepted', 'revised') AND p.applied_at IS NULL"

                    rows = conn.execute(
                        f"""
                        SELECT p.*, c.youtube_id, c.title, c.event_id, c.structural_scope,
                               c.local_backup_relpath, cts.review_status AS fm_status
                        FROM proposals p
                        JOIN clips c ON c.clip_id = p.clip_id
                        JOIN clip_topic_status cts ON cts.clip_id = c.clip_id AND cts.topic = p.topic
                        WHERE p.topic = ? AND {dec_clause} {clip_sql_and}
                        ORDER BY p.confidence DESC, c.clip_id ASC
                        LIMIT 300
                        """,
                        [topic, *c_params],
                    ).fetchall()
                    for r in rows:
                        eff = json.loads(r["revised_payload_json"]) if r["revised_payload_json"] else json.loads(r["proposed_payload_json"])
                        sig = json.loads(r["signals_json"])
                        if topic == "music":
                            eff = normalize_music_payload(eff, ks)
                            sig = normalize_music_signals(sig, ks)
                        if r["decision"] == "pending":
                            sig = _augment_live_close_matches(eff, sig, ks, queued_stubs_by_col, topic)
                        b_ok, b_ext = _resolve_item_backup(r["local_backup_relpath"], r["youtube_id"])
                        items.append(
                            {
                                "row_key": r["proposal_key"],
                                "proposal_key": r["proposal_key"],
                                "clip_id": r["clip_id"],
                                "youtube_id": r["youtube_id"],
                                "has_local_backup": b_ok,
                                "local_backup_ext": b_ext,
                                "title": r["title"],
                                "event_id": r["event_id"],
                                "structural_scope": r["structural_scope"],
                                "frontmatter_topic_status": r["fm_status"],
                                "scope_kind": r["scope_kind"],
                                "tier": r["tier"],
                                "confidence": r["confidence"],
                                "window_start_sec": r["window_start_sec"],
                                "window_end_sec": r["window_end_sec"],
                                "decision": r["decision"],
                                "has_draft_edits": bool(r["revised_payload_json"]),
                                "effective_payload": eff,
                                "signals": sig,
                            }
                        )

                self._send_json(
                    {
                        "items": items,
                        "counts": counts,
                        "queued_stubs": queued_stubs,
                        "queued_stubs_by_col": queued_stubs_by_col,
                        "approved_unapplied_total": approved_total,
                        "jobs_snapshot": jobs_snap,
                    }
                )
                return

            self.send_error(404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)
        finally:
            conn.close()

    def do_POST(self) -> None:
        if not self._is_authenticated():
            self._send_json({"error": "Unauthorized: valid studio token cookie or X-Studio-Token required."}, status=401)
            return
        if not self._verify_same_origin_post():
            self._send_json({"error": "Forbidden: cross-origin POST blocked."}, status=403)
            return

        parsed = urlparse(self.path)
        conn = self._conn()
        try:
            body = self._read_json()

            if parsed.path == "/api/fetch-yt":
                ev_id = body.get("event_id") or None
                eff_yt_api_key = (
                    resolve_youtube_api_key(body.get("youtube_api_key") or self.youtube_api_key)
                    if self.use_youtube_api
                    else None
                )
                default_lim = 50 if eff_yt_api_key else 15
                lim = max(1, int(body.get("limit") or default_lim))
                eff_cookies = resolve_yt_cookies_path(
                    self.cookies_path,
                    use_default=self.use_default_cookies,
                )

                sql = """
                    SELECT DISTINCT c.youtube_id, c.clip_id
                    FROM clips c
                    LEFT JOIN yt_metadata ym ON ym.youtube_id = c.youtube_id
                    WHERE c.youtube_id IS NOT NULL AND ym.youtube_id IS NULL
                """
                params_yt: list[Any] = []
                if ev_id:
                    sql += " AND c.event_id = ?"
                    params_yt.append(ev_id)
                targets = conn.execute(sql, params_yt).fetchall()[:lim]

                fetched = 0
                errors: list[str] = []
                source_used = "yt_dlp"
                rate_limited = False
                pending_rows = list(targets)

                if eff_yt_api_key and pending_rows:
                    try:
                        batch_map = fetch_youtube_videos_batch(
                            [row_yt["youtube_id"] for row_yt in pending_rows],
                            eff_yt_api_key,
                        )
                        source_used = "youtube_data_api"
                        with conn:
                            for row_yt in pending_rows:
                                info = batch_map.get(row_yt["youtube_id"])
                                if info is None:
                                    errors.append(
                                        f"{row_yt['clip_id']}: private or unavailable via YouTube Data API v3"
                                    )
                                    continue
                                conn.execute(
                                    """
                                    INSERT OR REPLACE INTO yt_metadata (
                                        youtube_id, description, duration_sec, channel, chapters_json, fetched_at
                                    ) VALUES (?, ?, ?, ?, ?, ?)
                                    """,
                                    (
                                        row_yt["youtube_id"],
                                        info["description"],
                                        info["duration_sec"],
                                        info["channel"],
                                        json.dumps(info["chapters"]),
                                        now_utc_iso(),
                                    ),
                                )
                                fetched += 1
                        pending_rows = []
                    except YouTubeApiError as api_exc:
                        errors.append(f"YouTube Data API v3 fallback: {api_exc}")

                if pending_rows:
                    is_live_yt_dlp = (fetch_yt_description is _DEFAULT_FETCH_YT_DESCRIPTION)
                    for idx_yt, row_yt in enumerate(pending_rows, 1):
                        if idx_yt > 1 and is_live_yt_dlp and self.yt_dlp_sleep_sec > 0:
                            time.sleep(self.yt_dlp_sleep_sec)
                        if is_live_yt_dlp:
                            info, err = fetch_yt_description(
                                row_yt["youtube_id"],
                                cookies_path=eff_cookies,
                                repo_root=self.repo_root,
                                use_youtube_api=False,
                            )
                        else:
                            info, err = fetch_yt_description(
                                row_yt["youtube_id"],
                                cookies_path=eff_cookies,
                                repo_root=self.repo_root,
                            )
                        if err == "missing_yt_dlp":
                            raise RuntimeError(
                                "yt-dlp not found on server (set YOUTUBE_API_KEY, activate lcvenv, or install yt-dlp)."
                            )
                        if info is None:
                            errors.append(f"{row_yt['clip_id']}: {err}")
                            if is_youtube_rate_limit_error(err or ""):
                                rate_limited = True
                                break
                            continue
                        with conn:
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO yt_metadata (
                                    youtube_id, description, duration_sec, channel, chapters_json, fetched_at
                                ) VALUES (?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    row_yt["youtube_id"],
                                    info["description"],
                                    info["duration_sec"],
                                    info["channel"],
                                    json.dumps(info["chapters"]),
                                    now_utc_iso(),
                                ),
                            )
                        fetched += 1

                upgraded = (
                    _refresh_pending_people_siblings(conn, self.repo_root)
                    + _refresh_pending_music_from_yt(conn, self.repo_root)
                ) if fetched > 0 else 0
                self._send_json(
                    {
                        "ok": True,
                        "fetched": fetched,
                        "remaining_checked": len(targets),
                        "source": source_used,
                        "rate_limited": rate_limited,
                        "cookies_used": str(eff_cookies) if (eff_cookies and source_used == "yt_dlp") else None,
                        "auto_upgraded": upgraded,
                        "errors": errors[:5],
                    }
                )
                return

            if parsed.path == "/api/propose":
                topic = str(body.get("topic") or "people")
                esc = str(body.get("escalate") or "none")
                if esc not in ("none", "web", "decisions", "video"):
                    esc = "none"
                gem: GeminiValidator | None = None
                if esc != "none":
                    key = resolve_gemini_api_key(body.get("api_key"))
                    if not key:
                        raise ValueError("Provide GEMINI_API_KEY in the top bar or environment for Gemini escalation.")
                    gem = GeminiValidator(conn, key)
                ks = get_cached_knowledge_store(self.repo_root, writable=True)
                res = run_proposer_for_topic(
                    conn,
                    ks,
                    topic=topic,
                    repo_root=self.repo_root,
                    event_id=body.get("event_id") or None,
                    scope_filter=body.get("scope") or None,
                    escalate=esc,
                    gemini=gem,
                    limit=int(body.get("limit") or 0),
                )
                self._send_json(res)
                return

            if parsed.path == "/api/decide":
                pk = body.get("proposal_key")
                clip_id = str(body["clip_id"])
                topic = str(body["topic"])
                decision = str(body["decision"])
                rs = str(body.get("review_status") or "complete")
                if not pk:
                    pk = f"{clip_id}:{topic}:manual"
                    with conn:
                        upsert_proposal(
                            conn,
                            proposal_key=pk,
                            clip_id=clip_id,
                            topic=topic,
                            scope_kind="verify_empty",
                            tier="high_confidence",
                            rung_used=1,
                            confidence=1.0,
                            proposed_payload={"review_status": {topic: rs}} if rs != "unreviewed" else {},
                            signals={"resolution_method": "manual_review"},
                            proposed_review_status=rs,
                            overwrite_reviewed=True,
                        )
                upgraded = _record_decision_and_learn(
                    conn,
                    repo_root=self.repo_root,
                    proposal_key=pk,
                    action=decision,
                    review_status=rs,
                    reason_code=body.get("reason_code"),
                )
                self._send_json({"ok": True, "auto_upgraded": upgraded})
                return

            if parsed.path == "/api/edit":
                clip_id = str(body["clip_id"])
                topic = str(body["topic"])
                mode = str(body["mode"])
                approve_now = bool(body.get("approve_now", False))
                rs = str(body.get("review_status") or "complete")
                pk = body.get("proposal_key") or f"{clip_id}:{topic}:manual"

                def _parse_sec(val: Any) -> float:
                    if isinstance(val, (int, float)):
                        return float(val)
                    s = str(val or "0").strip()
                    if s.lower().endswith("s") and s[:-1].replace(".", "", 1).isdigit():
                        return float(s[:-1])
                    parts = s.split(":")
                    try:
                        if len(parts) == 2:
                            return float(parts[0]) * 60.0 + float(parts[1])
                        if len(parts) == 3:
                            return float(parts[0]) * 3600.0 + float(parts[1]) * 60.0 + float(parts[2])
                        return float(s)
                    except ValueError:
                        return 0.0

                if mode == "reset_draft":
                    if body.get("proposal_key"):
                        p_orig = conn.execute(
                            "SELECT topic, proposed_payload_json FROM proposals WHERE proposal_key = ?",
                            (pk,),
                        ).fetchone()
                        if p_orig:
                            orig_p = json.loads(p_orig["proposed_payload_json"] or "{}")
                            orig_segs = orig_p.get("segments") if isinstance(orig_p.get("segments"), list) else []
                            if orig_segs:
                                orig_scope = "multi_segment" if p_orig["topic"] == "music" or len(orig_segs) > 1 else "segment_window"
                                orig_wst: float | None = _parse_sec(orig_segs[0].get("start_time"))
                                orig_wet: float | None = _parse_sec(orig_segs[0].get("end_time"))
                            elif orig_p.get("global") or not orig_p:
                                orig_scope = TOPIC_META.get(p_orig["topic"], {}).get("default_mode", "whole_clip")
                                orig_wst = None
                                orig_wet = None
                            else:
                                orig_scope = "verify_empty"
                                orig_wst = None
                                orig_wet = None
                            with conn:
                                conn.execute(
                                    """
                                    UPDATE proposals
                                    SET revised_payload_json = NULL, decision = 'pending',
                                        scope_kind = ?, window_start_sec = ?, window_end_sec = ?, updated_at = ?
                                    WHERE proposal_key = ?
                                    """,
                                    (orig_scope, orig_wst, orig_wet, now_utc_iso(), pk),
                                )
                    self._send_json({"ok": True, "auto_upgraded": 0})
                    return

                ks = get_cached_knowledge_store(self.repo_root)
                sep = ks.sep_for_topic(topic)

                def _resolve_edit_tags(raw_list: list[str], col: str) -> tuple[list[str], list[dict[str, Any]]]:
                    col_sep = ks.sep_for_topic(col)
                    out_slugs: list[str] = []
                    out_stubs: list[dict[str, Any]] = []
                    for raw_v in raw_list:
                        v = str(raw_v or "").strip()
                        if not v:
                            continue
                        norm_v = normalize_ascii(v)
                        if ks.is_in_catalog(col, v):
                            s_id = v
                        elif col == "people" and norm_v in ks.aliases:
                            s_id = ks.aliases[norm_v]
                        elif col in ("songs", "bands"):
                            s_id = ks.resolve_music_alias(col, v) or slugify_id(v, col_sep)
                        else:
                            s_id = slugify_id(v, col_sep)
                        if s_id and s_id not in out_slugs:
                            out_slugs.append(s_id)
                            if not ks.is_in_catalog(col, s_id):
                                if col == "people":
                                    disp = ks.people[s_id].title if s_id in ks.people else v
                                elif col in ("songs", "bands"):
                                    disp = ks.music_display_title(col, s_id, v)
                                else:
                                    disp = v
                                out_stubs.append({"collection": col, "id": s_id, "title": disp})
                    return out_slugs, out_stubs

                rev_payload: dict[str, Any] = {"review_status": {topic: rs}} if rs != "unreviewed" else {}
                w_st: float | None = None
                w_et: float | None = None

                disk_fm: dict[str, Any] = {}
                disk_seg_by_id: dict[str, dict[str, Any]] = {}
                if topic == "music":
                    clip_path_row = conn.execute("SELECT clip_path FROM clips WHERE clip_id = ?", (clip_id,)).fetchone()
                    if clip_path_row and clip_path_row["clip_path"]:
                        disk_md = self.repo_root / str(clip_path_row["clip_path"])
                        if disk_md.is_file():
                            disk_fm, _ = load_frontmatter(disk_md)
                            disk_seg_by_id = {
                                str(ds.get("id")).strip(): ds
                                for ds in (disk_fm.get("segments") or [])
                                if isinstance(ds, dict) and str(ds.get("id") or "").strip()
                            }

                def _reconcile_removed_disk_music_segments(
                    kept_ids: set[str],
                ) -> tuple[list[str], list[dict[str, Any]]]:
                    rej_ids: list[str] = []
                    shared_clears: list[dict[str, Any]] = []
                    non_music_keys = ("people", "aerials", "jazz", "routines", "historical_clips", "events", "description", "title")
                    for ds_id, ds in disk_seg_by_id.items():
                        if ds_id in kept_ids:
                            continue
                        has_music = bool(ds.get("song") or ds.get("songs") or ds.get("performers") or ds.get("band") or ds.get("bands"))
                        if not has_music:
                            continue
                        if any(bool(ds.get(nk)) for nk in non_music_keys):
                            shared_clears.append(
                                {
                                    "id": ds_id,
                                    "start_time": str(ds.get("start_time") or "0:00"),
                                    "end_time": str(ds.get("end_time") or "0:30"),
                                    "song": None,
                                    "performers": None,
                                }
                            )
                        else:
                            rej_ids.append(ds_id)
                    return rej_ids, shared_clears

                if mode == "verify_empty":
                    if topic == "music":
                        pk = body.get("proposal_key") or f"{clip_id}:music"
                        g_clr: dict[str, Any] = {}
                        if disk_fm.get("song") or disk_fm.get("songs"):
                            g_clr["song"] = None
                        if disk_fm.get("performers") or disk_fm.get("band") or disk_fm.get("bands"):
                            g_clr["performers"] = None
                        if g_clr:
                            rev_payload["global"] = g_clr
                        rej_ids, shared_clears = _reconcile_removed_disk_music_segments(set())
                        if rej_ids:
                            rev_payload["rejected_existing_ids"] = rej_ids
                        if shared_clears:
                            rev_payload["segments"] = shared_clears

                elif topic == "music" and mode in ("whole_clip", "multi_segment", "segment_window"):
                    pk = body.get("proposal_key") or f"{clip_id}:music"
                    raw_members = [str(x).strip() for x in (body.get("band_members") or []) if str(x).strip()]
                    member_slugs, member_stubs = _resolve_edit_tags(raw_members, "people")
                    for ms in member_stubs:
                        ms["categories"] = ["musician"]

                    raw_kinds_in = body.get("performer_kinds") if isinstance(body.get("performer_kinds"), dict) else {}
                    kind_overrides: dict[str, str] = {}
                    for rk, rv in raw_kinds_in.items():
                        ks_id = slugify_id(str(rk or ""), "_")
                        kv = str(rv or "").strip().lower()
                        if ks_id and kv in ("people", "bands"):
                            kind_overrides[ks_id] = kv

                    def _parse_raw_performers_field(raw_val: Any, legacy_band: Any = None, legacy_bands: Any = None) -> list[str]:
                        out_p: list[str] = []
                        if isinstance(raw_val, list):
                            for item in raw_val:
                                s_item = str(item or "").strip()
                                if s_item:
                                    out_p.append(s_item)
                        elif isinstance(raw_val, str) and raw_val.strip():
                            for part in raw_val.split(","):
                                if part.strip():
                                    out_p.append(part.strip())
                        if not out_p and legacy_band:
                            for part in str(legacy_band).split(","):
                                if part.strip():
                                    out_p.append(part.strip())
                        if not out_p and isinstance(legacy_bands, list):
                            for item in legacy_bands:
                                if str(item or "").strip():
                                    out_p.append(str(item).strip())
                        return out_p

                    def _resolve_performer_inputs(raw_list: list[str]) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
                        resolved_pairs: list[tuple[str, str]] = []
                        out_stubs: list[dict[str, Any]] = []
                        seen_ps: set[str] = set()
                        for raw_v in raw_list:
                            v = str(raw_v or "").strip()
                            if not v:
                                continue
                            cand_slug = slugify_id(v, "_")
                            pref_kind = kind_overrides.get(v) or kind_overrides.get(cand_slug) or ""
                            p_slug, p_disp, p_col, in_cat = ks.resolve_performer(v, "", pref_kind)
                            if not p_slug or p_slug in seen_ps:
                                continue
                            if not in_cat and p_slug in kind_overrides:
                                p_col = kind_overrides[p_slug]
                            seen_ps.add(p_slug)
                            resolved_pairs.append((p_col, p_slug))
                            if not in_cat:
                                if p_col == "people":
                                    out_stubs.append(
                                        {"collection": "people", "id": p_slug, "title": p_disp or v, "categories": ["musician"]}
                                    )
                                else:
                                    out_stubs.append({"collection": "bands", "id": p_slug, "title": p_disp or v})
                        return resolved_pairs, out_stubs

                    def _attach_members_to_bands(target_band_slugs: list[str], b_stubs: list[dict[str, Any]]) -> None:
                        if not member_slugs or not target_band_slugs:
                            return
                        by_id = {st["id"]: st for st in b_stubs if st.get("collection") == "bands"}
                        for b_slug in target_band_slugs:
                            if b_slug in by_id:
                                by_id[b_slug]["people"] = list(member_slugs)
                            else:
                                b_stubs.append(
                                    {
                                        "collection": "bands",
                                        "id": b_slug,
                                        "title": ks.music_display_title("bands", b_slug),
                                        "people": list(member_slugs),
                                    }
                                )

                    if mode == "whole_clip":
                        clear_song = bool(body.get("clear_song", False))
                        clear_perfs = bool(body.get("clear_performers", False) or body.get("clear_band", False))
                        raw_song_str = "" if clear_song else str(body.get("song") or "").strip()
                        if not raw_song_str and not clear_song and body.get("songs"):
                            raw_song_str = next((str(x).strip() for x in body["songs"] if str(x).strip()), "")
                        raw_perfs_list = (
                            []
                            if clear_perfs
                            else _parse_raw_performers_field(body.get("performers"), body.get("band"), body.get("bands"))
                        )

                        song_slugs, song_stubs = _resolve_edit_tags([raw_song_str] if raw_song_str else [], "songs")
                        perf_pairs, perf_stubs = _resolve_performer_inputs(raw_perfs_list)
                        band_targets = [pslug for pcol, pslug in perf_pairs if pcol == "bands"]
                        _attach_members_to_bands(band_targets[:1], perf_stubs)

                        g_obj: dict[str, Any] = {}
                        if song_slugs:
                            g_obj["song"] = song_slugs[0]
                        elif clear_song or disk_fm.get("song") or disk_fm.get("songs"):
                            g_obj["song"] = None
                        if perf_pairs:
                            g_obj["performers"] = [pslug for _, pslug in perf_pairs]
                        elif clear_perfs or disk_fm.get("performers") or disk_fm.get("band") or disk_fm.get("bands"):
                            g_obj["performers"] = None
                        if g_obj:
                            rev_payload["global"] = g_obj

                        rej_ids, shared_clears = _reconcile_removed_disk_music_segments(set())
                        if rej_ids:
                            rev_payload["rejected_existing_ids"] = rej_ids
                        if shared_clears:
                            rev_payload["segments"] = shared_clears

                        all_stubs_map: dict[tuple[str, str], dict[str, Any]] = {}
                        for st in [*song_stubs, *perf_stubs, *member_stubs]:
                            all_stubs_map.setdefault((st["collection"], st["id"]), st)
                        if all_stubs_map:
                            rev_payload["new_stubs"] = list(all_stubs_map.values())
                    else:
                        has_explicit_segments = "segments" in body and isinstance(body.get("segments"), list)
                        if has_explicit_segments:
                            raw_segs_in = list(body["segments"])
                        else:
                            s_fb = str(body.get("song") or "").strip()
                            if not s_fb and body.get("songs"):
                                s_fb = next((str(x).strip() for x in body["songs"] if str(x).strip()), "")
                            p_fb = _parse_raw_performers_field(body.get("performers"), body.get("band"), body.get("bands"))
                            raw_segs_in = [
                                {
                                    "start_time": body.get("start_time") or "0:00",
                                    "end_time": body.get("end_time") or "0:30",
                                    "song": s_fb,
                                    "performers": p_fb,
                                }
                            ]

                        seg_objs: list[dict[str, Any]] = []
                        seen_sids: set[str] = set()
                        stub_by_col_id: dict[tuple[str, str], dict[str, Any]] = {}
                        band_stubs_list: list[dict[str, Any]] = []
                        referenced_bands: list[str] = []

                        for s_idx, rs_item in enumerate(raw_segs_in, 1):
                            if not isinstance(rs_item, dict):
                                continue
                            st_str = str(rs_item.get("start_time") or "0:00").strip()
                            et_str = str(rs_item.get("end_time") or "0:30").strip()
                            st_f = _parse_sec(st_str)
                            et_f = _parse_sec(et_str)
                            if et_f <= st_f:
                                et_f = st_f + 2.0
                                et_str = format_mmss(et_f)

                            raw_s = str(rs_item.get("song") or "").strip()
                            raw_p = _parse_raw_performers_field(rs_item.get("performers"), rs_item.get("band"), rs_item.get("bands"))
                            s_slugs, s_stubs = _resolve_edit_tags([raw_s] if raw_s else [], "songs")
                            p_pairs, p_stubs = _resolve_performer_inputs(raw_p)
                            if not s_slugs and not p_pairs:
                                continue

                            if w_st is None:
                                w_st = st_f
                                w_et = et_f

                            for st in s_stubs:
                                stub_by_col_id.setdefault((st["collection"], st["id"]), st)
                            for st in p_stubs:
                                if (st["collection"], st["id"]) not in stub_by_col_id:
                                    stub_by_col_id[(st["collection"], st["id"])] = st
                                    if st["collection"] == "bands":
                                        band_stubs_list.append(st)
                            for pcol, pslug in p_pairs:
                                if pcol == "bands" and pslug not in referenced_bands:
                                    referenced_bands.append(pslug)

                            seed = s_slugs[0] if s_slugs else p_pairs[0][1]
                            raw_sid = slugify_id(str(rs_item.get("id") or f"{seed}_{s_idx}"), "_") or f"music_{s_idx}"
                            sid = raw_sid
                            seq = 2
                            while sid in seen_sids:
                                sid = f"{raw_sid}_{seq}"
                                seq += 1
                            seen_sids.add(sid)

                            seg_entry: dict[str, Any] = {
                                "id": sid,
                                "start_time": st_str,
                                "end_time": et_str,
                            }
                            ex_ds = disk_seg_by_id.get(sid)
                            if s_slugs:
                                seg_entry["song"] = s_slugs[0]
                            elif ex_ds and (ex_ds.get("song") or ex_ds.get("songs")):
                                seg_entry["song"] = None
                            if p_pairs:
                                seg_entry["performers"] = [pslug for _, pslug in p_pairs]
                            elif ex_ds and (ex_ds.get("performers") or ex_ds.get("band") or ex_ds.get("bands")):
                                seg_entry["performers"] = None
                            seg_objs.append(seg_entry)

                        rej_ids, shared_clears = _reconcile_removed_disk_music_segments({s["id"] for s in seg_objs})
                        if rej_ids:
                            rev_payload["rejected_existing_ids"] = rej_ids

                        _attach_members_to_bands(referenced_bands[:1], band_stubs_list)
                        for st in band_stubs_list:
                            stub_by_col_id[(st["collection"], st["id"])] = st
                        for ms in member_stubs:
                            stub_by_col_id.setdefault((ms["collection"], ms["id"]), ms)

                        rev_payload["global"] = {"song": None, "performers": None}
                        if seg_objs or shared_clears:
                            rev_payload["segments"] = [*seg_objs, *shared_clears]
                        if stub_by_col_id and seg_objs:
                            rev_payload["new_stubs"] = list(stub_by_col_id.values())
                        if not seg_objs:
                            mode = "verify_empty" if rs == "complete" else "whole_clip"
                            w_st = None
                            w_et = None
                        else:
                            mode = "multi_segment" if len(seg_objs) != 1 else "segment_window"

                elif mode == "whole_clip":
                    raw_vals = [str(x).strip() for x in (body.get("values") or []) if str(x).strip()]
                    slugs, stubs = _resolve_edit_tags(raw_vals, topic)
                    if slugs:
                        rev_payload["global"] = {"event": slugs[0]} if topic == "events" else {topic: slugs}
                    if stubs:
                        rev_payload["new_stubs"] = stubs

                elif mode == "segment_window":
                    raw_tag = str(body.get("tag") or "").strip()
                    s_id = raw_tag if ks.is_in_catalog(topic, raw_tag) else slugify_id(raw_tag, sep)
                    st_str = str(body.get("start_time") or "0:00").strip()
                    et_str = str(body.get("end_time") or "0:05").strip()
                    w_st = _parse_sec(st_str)
                    w_et = _parse_sec(et_str)
                    seg_obj = {
                        "id": slugify_id(f"{s_id or topic}_{st_str}", "_"),
                        "start_time": st_str,
                        "end_time": et_str,
                    }
                    if s_id:
                        seg_obj[topic] = [s_id]
                        if not ks.is_in_catalog(topic, s_id):
                            rev_payload["new_stubs"] = [{"collection": topic, "id": s_id, "title": raw_tag}]
                    rev_payload["segments"] = [seg_obj]
                    pk = body.get("proposal_key") or f"{clip_id}:{topic}:{seg_obj['id']}"

                exists = conn.execute("SELECT 1 FROM proposals WHERE proposal_key = ?", (pk,)).fetchone()
                if not exists:
                    with conn:
                        upsert_proposal(
                            conn,
                            proposal_key=pk,
                            clip_id=clip_id,
                            topic=topic,
                            scope_kind=mode,
                            tier="high_confidence",
                            rung_used=1,
                            confidence=1.0,
                            proposed_payload=rev_payload,
                            signals={"resolution_method": "manual_edit"},
                            window_start_sec=w_st,
                            window_end_sec=w_et,
                            proposed_review_status=rs,
                            overwrite_reviewed=True,
                        )
                elif mode in ("whole_clip", "segment_window", "multi_segment", "verify_empty"):
                    with conn:
                        conn.execute(
                            "UPDATE proposals SET scope_kind = ?, window_start_sec = ?, window_end_sec = ? WHERE proposal_key = ?",
                            (mode, w_st, w_et, pk),
                        )

                if not approve_now:
                    # Stage draft on the row and keep it in Pending review until overall Complete / Partial
                    with conn:
                        conn.execute(
                            """
                            UPDATE proposals
                            SET revised_payload_json = ?, proposed_review_status = ?, decision = 'pending', updated_at = ?
                            WHERE proposal_key = ?
                            """,
                            (json.dumps(rev_payload, ensure_ascii=False), rs, now_utc_iso(), pk),
                        )
                    self._send_json({"ok": True, "auto_upgraded": 0, "staged_only": True})
                    return

                upgraded = _record_decision_and_learn(
                    conn,
                    repo_root=self.repo_root,
                    proposal_key=pk,
                    action="revised",
                    review_status=rs,
                    revised_payload=rev_payload,
                )
                self._send_json({"ok": True, "auto_upgraded": upgraded})
                return

            if parsed.path == "/api/bulk-accept":
                bulk_topic = str(body.get("topic") or "")
                for pk in body.get("proposal_keys") or []:
                    _record_decision_and_learn(
                        conn,
                        repo_root=self.repo_root,
                        proposal_key=str(pk),
                        action="accepted",
                        review_status="complete",
                        refresh_siblings=False,
                    )
                upgraded = (
                    _refresh_pending_people_siblings(conn, self.repo_root)
                    if (not bulk_topic or bulk_topic == "people")
                    else 0
                )
                self._send_json({"ok": True, "auto_upgraded": upgraded})
                return

            if parsed.path == "/api/queue-escalations":
                topic = str(body.get("topic") or "people")
                mode = str(body.get("mode") or "video")
                api_key = body.get("api_key")
                jm = self._get_job_manager()
                explicit_ids = [str(c).strip() for c in (body.get("clip_ids") or []) if str(c).strip()]
                if explicit_ids:
                    res_q = jm.enqueue_single(clip_id=explicit_ids[0], topic=topic, mode=mode, api_key=api_key)
                else:
                    res_q = jm.enqueue_batch(
                        conn,
                        topic=topic,
                        mode=mode,
                        limit=int(body.get("limit") or 15),
                        event_id=body.get("event_id") or None,
                        scope=body.get("scope") or None,
                        api_key=api_key,
                    )
                self._send_json(res_q)
                return

            if parsed.path == "/api/jobs/cancel":
                jm = self._get_job_manager()
                res_c = jm.cancel_or_clear(
                    job_id=body.get("job_id") or None,
                    cancel_all_queued=bool(body.get("cancel_all_queued", False)),
                    clear_finished=bool(body.get("clear_finished", False)),
                )
                self._send_json(res_c)
                return

            if parsed.path == "/api/escalate-clip":
                clip_id = str(body["clip_id"])
                topic = str(body["topic"])
                esc_mode = str(body.get("escalate") or "video")
                if esc_mode not in ("web", "video", "decisions"):
                    esc_mode = "video"
                key = resolve_gemini_api_key(body.get("api_key"))
                if not key:
                    raise ValueError("Provide GEMINI_API_KEY in the top bar or environment.")
                res_esc = _execute_clip_escalation(
                    conn,
                    repo_root=self.repo_root,
                    clip_id=clip_id,
                    topic=topic,
                    esc_mode=esc_mode,
                    api_key=key,
                    allow_overwrite_rejected=True,
                )
                self._send_json({"ok": True, "proposals_written": res_esc["proposals_written"]})
                return

            if parsed.path == "/api/apply":
                res = apply_approved_proposals(
                    conn,
                    repo_root=self.repo_root,
                    event_id=body.get("event_id") or None,
                    dry_run=False,
                )
                if res["errors"]:
                    raise RuntimeError("; ".join(f"{e['clip_path']}: {e['error']}" for e in res["errors"]))
                self._send_json(res)
                return

            self.send_error(404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)
        finally:
            conn.close()


def serve_review_studio(
    *,
    db_path: Path = DEFAULT_SQLITE_PATH,
    repo_root: Path = REPO_ROOT,
    backup_dir: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    lan_mode: bool = False,
    rotate_token: bool = False,
    require_auth: bool | None = None,
    initial_topic: str = "people",
    initial_event: str | None = None,
    open_browser: bool = False,
    cookies_path: Path | None = None,
    use_default_cookies: bool = True,
    youtube_api_key: str | None = None,
    use_youtube_api: bool = True,
) -> int:
    bind_host = "0.0.0.0" if (lan_mode and is_loopback_host(host)) else host
    use_auth = (not is_loopback_host(bind_host)) if require_auth is None else require_auth
    token = ensure_studio_token(db_path.parent, rotate=rotate_token) if use_auth else None
    eff_cookies = cookies_path if cookies_path is not None else (
        resolve_yt_cookies_path(None, use_default=True) if use_default_cookies else None
    )
    eff_backup_dir = resolve_backup_dir(repo_root, backup_dir)
    eff_yt_api_key = resolve_youtube_api_key(youtube_api_key) if use_youtube_api else None

    conn = open_workspace_db(db_path)
    sync_workspace(conn, repo_root, backup_dir=eff_backup_dir)
    conn.close()

    class BoundHandler(StudioHandler):
        pass

    BoundHandler.db_path = db_path
    BoundHandler.repo_root = repo_root
    BoundHandler.backup_dir = eff_backup_dir
    BoundHandler.initial_topic = initial_topic if initial_topic in TOPICS else "people"
    BoundHandler.initial_event = initial_event or ""
    BoundHandler.auth_token = token
    BoundHandler.cookies_path = eff_cookies
    BoundHandler.use_default_cookies = use_default_cookies
    BoundHandler.youtube_api_key = youtube_api_key
    BoundHandler.use_youtube_api = use_youtube_api

    server = ThreadingHTTPServer((bind_host, port), BoundHandler)
    if use_auth:
        print(f"Lindy Collection Multi-Topic Tagging Studio (LAN Mode — listening on {bind_host}:{port})")
        print("Open any of these token-authenticated URLs from a browser on your local network:")
        for u in format_lan_access_urls(bind_host, port, token):
            print(f"  {u}")
        print("(Opening once sets a 30-day HttpOnly session cookie and redirects to clean '/' for bookmarking.)")
    else:
        url = f"http://{bind_host}:{port}/"
        print(f"Lindy Collection Multi-Topic Tagging Studio running at: {url}")
        if open_browser:
            webbrowser.open(url)
    local_backup_total = len(scan_local_backups(eff_backup_dir, repo_root=repo_root))
    print(f"Local backup videos indexed: {local_backup_total} ({eff_backup_dir})")
    if eff_yt_api_key:
        print("Server-side YouTube metadata source: official YouTube Data API v3 (50 videos/request)")
    else:
        if eff_cookies:
            print(f"Server-side yt-dlp metadata cookies: {eff_cookies}")
        if use_youtube_api:
            print(
                "Tip: YOUTUBE_API_KEY is not set — configure YOUTUBE_API_KEY or ~/.config/lindycollection/config.yaml "
                "(https://developers.google.com/youtube/v3/getting-started) to fetch YouTube descriptions via official API without yt-dlp bot flags."
            )
    print("Every decision saves immediately to .tagging/workspace.sqlite3. Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped cleanly. Run `python3 scripts/tag_clips.py status` or `review` anytime to resume.")
    finally:
        if BoundHandler.job_manager is not None:
            BoundHandler.job_manager.shutdown()
        server.server_close()
    return 0
