#!/usr/bin/env python3
"""Multi-topic browser Review Studio backed directly by SQLite and controlled YouTube IFrame API (YT.Player) embeds."""

from __future__ import annotations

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
from typing import Any
from urllib.parse import parse_qs, urlparse
import webbrowser

from scripts.tagging import DEFAULT_SQLITE_PATH, DEFAULT_WORKSPACE_DIR, REPO_ROOT, TOPIC_META, TOPICS
from scripts.tagging.applier import apply_approved_proposals
from scripts.tagging.db import (
    fetch_yt_description,
    get_status_dashboard,
    load_frontmatter,
    now_utc_iso,
    open_workspace_db,
    resolve_yt_cookies_path,
    scan_local_backups,
    sync_workspace,
    upsert_proposal,
)
from scripts.tagging.gemini import GeminiValidator, guess_video_mime_type, resolve_gemini_api_key
from scripts.tagging.knowledge import load_knowledge_store, normalize_ascii, persist_feedback_learning, slugify_id
from scripts.tagging.topics import format_mmss, run_proposer_for_topic
from scripts.tagging.topics.people import bootstrap_archive_people, resolve_couple_tokens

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
  .kbd { background: #0f172a; border: 1px solid #475569; border-radius: 4px; padding: 1px 5px; font-size: 11px; font-family: monospace; }
  .workspace-grid {
    display: grid; grid-template-columns: 1fr 450px; gap: 16px;
    max-width: 1640px; margin: 0 auto; padding: 14px 16px 60px; align-items: start;
  }
  @media (max-width: 1180px) { .workspace-grid { grid-template-columns: 1fr; } }
  .banner { padding: 9px 12px; border-radius: 7px; margin-bottom: 10px; background: #1e3a8a; border: 1px solid #3b82f6; }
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
  .edit-box { margin-top: 8px; padding: 8px; background: #0f172a; border: 1px solid #475569; border-radius: 7px; }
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
    <button type="button" id="btnWebPropose" class="btn-gemini" title="Search official event websites &amp; posted competition results for up to 15 unresolved clips">🌐 Web Results (15)</button>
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
    <div id="statusBanner" class="banner" hidden></div>
    <datalist id="dlCurrentCatalog"></datalist>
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

<script src="https://www.youtube.com/iframe_api"></script>
<script>
const MAX_CONCURRENT_GEMINI = 3;
let state = {
  topic: "people", event: "", scope: "", view: "pending",
  topicsMeta: {}, events: [], catalogByTopic: {}, queuedStubs: {}, items: [],
  approvedUnappliedTotal: 0, focusIdx: 0, editingKey: null,
  ytPlayer: null, ytReady: false, activeVideoId: "", activeClipItem: null,
  playerMode: "none", activeLocalClipId: "", unsupportedLocalClips: new Set(), localLoadSeq: 0,
  loopBounds: null, pollTimer: null,
  geminiActiveCount: 0, geminiQueue: [], inflightEscalations: new Map()
};

function runEscalationTask(jobKey, taskFn) {
  if (state.inflightEscalations.has(jobKey)) return;
  state.inflightEscalations.set(jobKey, state.geminiActiveCount >= MAX_CONCURRENT_GEMINI ? "queued" : "running");
  renderRows();
  const pump = () => {
    while (state.geminiActiveCount < MAX_CONCURRENT_GEMINI && state.geminiQueue.length > 0) {
      const next = state.geminiQueue.shift();
      state.geminiActiveCount += 1;
      state.inflightEscalations.set(next.jobKey, "running");
      renderRows();
      Promise.resolve().then(next.taskFn).finally(() => {
        state.geminiActiveCount -= 1;
        state.inflightEscalations.delete(next.jobKey);
        renderRows();
        pump();
      });
    }
  };
  state.geminiQueue.push({ jobKey, taskFn });
  pump();
}

window.onYouTubeIframeAPIReady = function() { state.ytReady = true; };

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
    if (!window.YT || !window.YT.Player) {
      ytMount.innerHTML =
        `<iframe width="100%" height="255" referrerpolicy="strict-origin-when-cross-origin" src="https://www.youtube.com/embed/${encodeURIComponent(it.youtube_id)}?autoplay=1&start=${Math.floor(startAt)}&origin=${encodeURIComponent(pageOrigin)}" frameborder="0" allow="autoplay; encrypted-media" allowfullscreen></iframe>`;
      return;
    }
    state.activeVideoId = it.youtube_id;
    state.ytPlayer = new YT.Player("ytPlayerTarget", {
      width: "100%", height: "255", videoId: it.youtube_id,
      playerVars: { autoplay: 1, start: Math.floor(startAt), rel: 0, modestbranding: 1, origin: pageOrigin },
      events: {
        onReady: (ev) => {
          ev.target.seekTo(startAt, true);
          if (ev.target.setPlaybackRate) ev.target.setPlaybackRate(defaultRate);
          ev.target.playVideo();
          startDockPolling();
        }
      }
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

document.getElementById("btnSetStartNow").onclick = () => nudgeFocusedInputTime("edStart");
document.getElementById("btnSetEndNow").onclick = () => nudgeFocusedInputTime("edEnd");
document.getElementById("btnAddSegAtTime").onclick = () => {
  const cur = state.items[state.focusIdx];
  if (!cur) return;
  const nowS = getCurrentPlayerTime();
  state.editingKey = cur.row_key;
  cur._draftSeg = { start_time: formatMMSS(Math.max(0, nowS - 1)), end_time: formatMMSS(nowS + 3), tag: "" };
  renderRows();
};

function nudgeFocusedInputTime(inputId) {
  const cur = state.items[state.focusIdx];
  if (!cur || state.playerMode === "none") return;
  const t = formatMMSS(getCurrentPlayerTime());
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
    b.onclick = () => { state.topic = tKey; state.focusIdx = 0; state.editingKey = null; refreshCatalogDatalist(); fetchItems(); };
    wrap.appendChild(b);
  });
}

function refreshCatalogDatalist() {
  const dl = document.getElementById("dlCurrentCatalog");
  const baseList = state.catalogByTopic[state.topic] || [];
  const seen = new Set(baseList.map(x => x.id));
  const merged = baseList.slice();
  Object.values(state.queuedStubs || {}).forEach(q => {
    if (!seen.has(q.id)) { seen.add(q.id); merged.push({ id: q.id, title: q.title, in_catalog: false, queued: true }); }
  });
  dl.innerHTML = merged.map(x => `<option value="${state.topic === 'people' ? x.title : x.id}">${x.title} (${x.id})</option>`).join("");
}

function renderViewTabs(counts) {
  const wrap = document.getElementById("viewTabs");
  const defs = [
    ["pending", `Pending Proposals (${counts.pending || 0})`],
    ["green", `🟢 High Conf (${counts.green || 0})`],
    ["yellow", `🟡 Partnership/Rule (${counts.yellow || 0})`],
    ["amber", `🟠 Needs Review (${counts.amber || 0})`],
    ["unreviewed_clips", `Unreviewed Clips (${counts.unreviewed_clips || 0})`],
    ["partial_clips", `◐ Partial Clips (${counts.partial_clips || 0})`],
    ["approved", `✓ Approved (${counts.approved || 0})`]
  ];
  wrap.innerHTML = "";
  defs.forEach(([vKey, lbl]) => {
    const b = document.createElement("button");
    b.className = "tab-btn" + (state.view === vKey ? " active" : "");
    b.textContent = lbl;
    b.onclick = () => { state.view = vKey; state.focusIdx = 0; fetchItems(); };
    wrap.appendChild(b);
  });
  document.getElementById("btnApply").textContent = `💾 Apply Approved (${state.approvedUnappliedTotal})`;
}

function tagTitle(topic, slug, eff) {
  const stub = (eff.new_stubs || []).find(s => s.id === slug);
  if (stub && stub.title) return stub.title;
  if (state.queuedStubs && state.queuedStubs[slug]) return state.queuedStubs[slug].title;
  const found = (state.catalogByTopic[topic] || []).find(x => x.id === slug);
  return found ? found.title : slug;
}

function isInCatalog(topic, slug) {
  return (state.catalogByTopic[topic] || []).some(x => x.in_catalog && x.id === slug);
}

function queuedStubInfo(slug) {
  return (state.queuedStubs && state.queuedStubs[slug]) || null;
}

function renderRows() {
  const cont = document.getElementById("rowsList");
  cont.innerHTML = "";
  if (!state.items.length) {
    cont.innerHTML = `<p style="color:var(--muted);">No items in this view. Click <strong>⚡ Propose Missing</strong> above or switch filter tabs.</p>`;
    return;
  }
  if (state.focusIdx >= state.items.length) state.focusIdx = Math.max(0, state.items.length - 1);

  const defaultMode = (state.topicsMeta[state.topic] || {}).default_mode || "whole_clip";

  state.items.forEach((it, idx) => {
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
    const globalTags = state.topic === "events"
      ? (eff.global?.event ? [eff.global.event] : [])
      : ((eff.global && eff.global[state.topic]) || []);

    if (segs.length > 0) {
      segs.forEach(sg => {
        const tg = (sg[state.topic] || [])[0] || "untagged";
        const inCat = isInCatalog(state.topic, tg);
        const qInfo = !inCat ? queuedStubInfo(tg) : null;
        const cls = inCat ? "pill-cat" : (qInfo ? "pill-queued" : "pill-stub");
        const icon = inCat ? (state.topicsMeta[state.topic]?.emoji || "🟢") : (qInfo ? "🔵 Queued:" : "🆕");
        tagsDiv.innerHTML += `<span class="pill ${cls}">${icon} ${tg}</span>` +
          `<span>⏱ <strong>${sg.start_time} – ${sg.end_time}</strong></span>`;
      });
    } else if (globalTags.length > 0) {
      globalTags.forEach(slug => {
        const inCat = isInCatalog(state.topic, slug);
        const qInfo = !inCat ? queuedStubInfo(slug) : null;
        const sp = document.createElement("span");
        if (inCat) {
          sp.className = "pill pill-cat";
          sp.title = `Already in site (_${state.topic}/${slug}.md)`;
          sp.textContent = `🟢 ${tagTitle(state.topic, slug, eff)} (${slug})`;
        } else if (qInfo) {
          sp.className = "pill pill-queued";
          sp.title = `Already approved in Apply queue (${qInfo.clip_count} clip(s), e.g. ${qInfo.sample_clip}) — stub will be created once on Apply`;
          sp.textContent = `🔵 Queued: ${tagTitle(state.topic, slug, eff)} (${slug})`;
        } else {
          sp.className = "pill pill-stub";
          sp.title = `New stub — will create _${state.topic}/${slug}.md when approved and applied`;
          sp.textContent = `🆕 ${tagTitle(state.topic, slug, eff)} (${slug})`;
        }
        tagsDiv.appendChild(sp);
      });
    } else if (it.scope_kind === "verify_empty") {
      tagsDiv.innerHTML = `<span class="pill pill-empty">∅ Verified 0 ${state.topic} tags → review_status.${state.topic}: complete</span>`;
    } else {
      tagsDiv.innerHTML = `<span style="color:#fdba74;">No ${state.topic} tags proposed yet — press E to tag, N for None→Complete, or ✨ Gemini</span>`;
    }
    cDiv.appendChild(tagsDiv);

    // Typo / close-match suggestions (stage in draft without auto-approving overall)
    const warnings = sig.typo_warnings || [];
    const unresolvedWarnings = warnings.filter(w => globalTags.includes(w.proposed_slug));
    if (unresolvedWarnings.length >= 2) {
      const allBox = document.createElement("div");
      allBox.className = "cand-chips";
      const allBtn = document.createElement("button");
      allBtn.textContent = `Use All ${unresolvedWarnings.length} Name Suggestions in Draft`;
      allBtn.style.padding = "2px 8px";
      allBtn.onclick = (ev) => {
        ev.stopPropagation();
        const swapMap = Object.fromEntries(unresolvedWarnings.map(w => [w.proposed_slug, w.close_slug]));
        const updated = globalTags.map(s => swapMap[s] || s).map(s => tagTitle("people", s, eff));
        saveEditWholeClip(it, updated, "complete", false);
      };
      allBox.appendChild(allBtn);
      cDiv.appendChild(allBox);
    }
    warnings.forEach(w => {
      const isAppliedInDraft = globalTags.includes(w.close_slug) && !globalTags.includes(w.proposed_slug);
      const wb = document.createElement("div");
      if (isAppliedInDraft) {
        wb.className = "staged-box";
        wb.innerHTML = `✓ Staged in draft: <strong>${w.proposed_title}</strong> → <strong>${w.close_title}</strong> (<code>${w.close_slug}</code>). `;
        const revB = document.createElement("button");
        revB.textContent = `↩ Revert to ${w.proposed_title}`; revB.style.padding = "2px 7px";
        revB.onclick = (ev) => {
          ev.stopPropagation();
          const reverted = globalTags.map(s => s === w.close_slug ? w.proposed_title : tagTitle("people", s, eff));
          saveEditWholeClip(it, reverted, "complete", false);
        };
        wb.appendChild(revB);
      } else {
        wb.className = "warn-box";
        const srcLabel = w.close_source === "queued" ? "queued approval" : "existing in site";
        wb.innerHTML = `⚠️ <strong>${w.proposed_title}</strong> is ${Math.round(parseFloat(w.similarity)*100)}% similar to ${srcLabel} <strong>${w.close_title}</strong> (<code>${w.close_slug}</code>). `;
        const fb = document.createElement("button");
        fb.textContent = `Use ${w.close_title}`; fb.style.padding = "2px 7px";
        fb.onclick = (ev) => {
          ev.stopPropagation();
          const updated = globalTags.map(s => s === w.proposed_slug ? w.close_slug : s).map(s => tagTitle("people", s, eff));
          saveEditWholeClip(it, updated, "complete", false);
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

    // Inline editor
    if (state.editingKey === it.row_key) {
      const eb = document.createElement("div");
      eb.className = "edit-box";
      eb.onclick = (ev) => ev.stopPropagation();
      const useSegmentEditor = (segs.length > 0) || Boolean(it._draftSeg) || (defaultMode === "segment_window" && globalTags.length === 0);

      if (!useSegmentEditor) {
        const curVal = globalTags.map(s => state.topic === "people" ? tagTitle("people", s, eff) : s).join(", ");
        eb.innerHTML = `<div style="margin-bottom:5px;color:var(--muted);">Whole-clip <strong>${state.topic}</strong> tag(s), comma-separated (Enter updates draft without auto-approving):</div>`;
        const inp = document.createElement("input");
        inp.type = "text"; inp.style.width = "54%"; inp.value = curVal; inp.setAttribute("list", "dlCurrentCatalog");
        const bD = document.createElement("button"); bD.className = "btn-primary"; bD.textContent = "Update Draft"; bD.style.marginLeft = "5px";
        const bC = document.createElement("button"); bC.className = "btn-accept"; bC.textContent = "Save & Complete"; bC.style.marginLeft = "5px";
        const bP = document.createElement("button"); bP.className = "btn-partial"; bP.textContent = "Save & Partial"; bP.style.marginLeft = "5px";
        const parseVals = () => inp.value.split(/,|&/).map(s => s.trim()).filter(Boolean);
        bD.onclick = () => saveEditWholeClip(it, parseVals(), "complete", false);
        bC.onclick = () => saveEditWholeClip(it, parseVals(), "complete", true);
        bP.onclick = () => saveEditWholeClip(it, parseVals(), "partial", true);
        inp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); bD.click(); } if (e.key === "Escape") { state.editingKey = null; renderRows(); } };
        eb.appendChild(inp); eb.appendChild(bD); eb.appendChild(bC); eb.appendChild(bP);
        setTimeout(() => inp.focus(), 15);
      } else {
        const sg = it._draftSeg || {
          tag: (segs[0] && (segs[0][state.topic] || [])[0]) || "",
          start_time: (segs[0] && segs[0].start_time) || "0:10",
          end_time: (segs[0] && segs[0].end_time) || "0:15"
        };
        eb.innerHTML = `<div class="row-flex">
          <label>${state.topic}: <input type="text" id="edTag" list="dlCurrentCatalog" value="${sg.tag}"></label>
          <label>Start: <input type="text" id="edStart" value="${sg.start_time}" style="width:68px;"></label>
          <label>End: <input type="text" id="edEnd" value="${sg.end_time}" style="width:68px;"></label>
          <button type="button" class="btn-primary" id="btnSegDraft">Update Draft</button>
          <button type="button" class="btn-accept" id="btnSegComp">Save &amp; Complete</button>
          <button type="button" class="btn-partial" id="btnSegPart">Save &amp; Partial</button>
        </div>`;
        setTimeout(() => {
          eb.querySelector("#btnSegDraft").onclick = () => saveEditSegment(it, eb.querySelector("#edTag").value.trim(), eb.querySelector("#edStart").value.trim(), eb.querySelector("#edEnd").value.trim(), "complete", false);
          eb.querySelector("#btnSegComp").onclick = () => saveEditSegment(it, eb.querySelector("#edTag").value.trim(), eb.querySelector("#edStart").value.trim(), eb.querySelector("#edEnd").value.trim(), "complete", true);
          eb.querySelector("#btnSegPart").onclick = () => saveEditSegment(it, eb.querySelector("#edTag").value.trim(), eb.querySelector("#edStart").value.trim(), eb.querySelector("#edEnd").value.trim(), "partial", true);
        }, 15);
      }
      cDiv.appendChild(eb);
    }

    // Action buttons
    const aDiv = document.createElement("div");
    aDiv.className = "actions-col";
    const r1 = document.createElement("div"); r1.className = "row-flex";

    const bComp = document.createElement("button");
    bComp.className = "btn-accept"; bComp.textContent = "✓ Complete (A)";
    bComp.onclick = (ev) => { ev.stopPropagation(); decideRow(it, "accepted", "complete"); };

    const bPart = document.createElement("button");
    bPart.className = "btn-partial"; bPart.textContent = "◐ Partial (P)";
    bPart.onclick = (ev) => { ev.stopPropagation(); decideRow(it, "accepted", "partial"); };

    const bNone = document.createElement("button");
    bNone.textContent = "∅ None (N)"; bNone.title = `Confirm 0 ${state.topic} tags and mark review_status.${state.topic}: complete`;
    bNone.onclick = (ev) => { ev.stopPropagation(); confirmEmptyComplete(it); };

    r1.appendChild(bComp); r1.appendChild(bPart); r1.appendChild(bNone);

    const r2 = document.createElement("div"); r2.className = "row-flex";
    const bEd = document.createElement("button");
    bEd.textContent = "✎ Edit (E)";
    bEd.onclick = (ev) => { ev.stopPropagation(); state.editingKey = (state.editingKey === it.row_key ? null : it.row_key); renderRows(); };

    const bRej = document.createElement("button");
    bRej.className = "btn-reject"; bRej.textContent = "✕ Reject (R)";
    bRej.onclick = (ev) => { ev.stopPropagation(); decideRow(it, "rejected", "unreviewed", "false_positive_or_wrong"); };

    let bWeb = null;
    if (state.topic === "people") {
      const webJobKey = `${it.clip_id}:${state.topic}:web`;
      const webStatus = state.inflightEscalations.get(webJobKey);
      bWeb = document.createElement("button");
      bWeb.className = "btn-gemini"; bWeb.style.fontSize = "11.5px";
      bWeb.disabled = Boolean(webStatus);
      bWeb.textContent = webStatus === "queued" ? "⏳ Queued…" : (webStatus === "running" ? "⏳…" : "🌐 Results");
      bWeb.title = "Search official event website & posted competition results via Gemini Google Search";
      bWeb.onclick = (ev) => {
        ev.stopPropagation();
        const topicSnap = state.topic;
        runEscalationTask(webJobKey, async () => {
          try {
            const key = document.getElementById("inpApiKey").value.trim();
            const res = await api("/api/escalate-clip", "POST", { clip_id: it.clip_id, topic: topicSnap, escalate: "web", api_key: key });
            showBanner(`Checked web competition results for ${it.clip_id} (${res.proposals_written} proposal updated).`);
            await fetchItems();
          } catch (err) {
            showBanner("Web results lookup error: " + err.message);
          }
        });
      };
    }

    const gemJobKey = `${it.clip_id}:${state.topic}:video`;
    const gemStatus = state.inflightEscalations.get(gemJobKey);
    const bGem = document.createElement("button");
    bGem.className = "btn-gemini"; bGem.style.fontSize = "11.5px";
    bGem.disabled = Boolean(gemStatus);
    const defaultGemLbl = state.topic === "people" ? "✨ Video" : "✨ Gemini";
    bGem.textContent = gemStatus === "queued" ? "⏳ Queued…" : (gemStatus === "running" ? "⏳…" : defaultGemLbl);
    bGem.title = state.topic === "people" ? "Inspect YouTube video intro (MC audio + lower-thirds) & web competition results via Gemini" : "Inspect YouTube video via Gemini";
    bGem.onclick = (ev) => {
      ev.stopPropagation();
      const topicSnap = state.topic;
      runEscalationTask(gemJobKey, async () => {
        try {
          const key = document.getElementById("inpApiKey").value.trim();
          const res = await api("/api/escalate-clip", "POST", { clip_id: it.clip_id, topic: topicSnap, escalate: "video", api_key: key });
          showBanner(`Gemini updated ${res.proposals_written} ${topicSnap} proposal(s) on ${it.clip_id}.`);
          await fetchItems();
        } catch (err) {
          showBanner("Gemini error: " + err.message);
        }
      });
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
    proposal_key: it.proposal_key, clip_id: it.clip_id, topic: state.topic,
    decision, review_status: reviewStatus, reason_code: reasonCode
  });
  if (res.auto_upgraded > 0) showBanner(`Learned partnership & auto-upgraded ${res.auto_upgraded} pending sibling clip(s)!`);
  await fetchItems();
}

async function confirmEmptyComplete(it) {
  await api("/api/edit", "POST", {
    proposal_key: it.proposal_key, clip_id: it.clip_id, topic: state.topic,
    mode: "verify_empty", values: [], review_status: "complete", approve_now: true
  });
  await fetchItems();
}

async function saveEditWholeClip(it, values, reviewStatus, approveNow = false) {
  const res = await api("/api/edit", "POST", {
    proposal_key: it.proposal_key, clip_id: it.clip_id, topic: state.topic,
    mode: "whole_clip", values, review_status: reviewStatus, approve_now: approveNow
  });
  state.editingKey = null;
  if (res.auto_upgraded > 0) showBanner(`Learned partnership & auto-upgraded ${res.auto_upgraded} pending sibling clip(s)!`);
  await fetchItems();
}

async function saveEditSegment(it, tagVal, startStr, endStr, reviewStatus, approveNow = false) {
  await api("/api/edit", "POST", {
    proposal_key: it.proposal_key, clip_id: it.clip_id, topic: state.topic,
    mode: "segment_window", tag: tagVal, start_time: startStr, end_time: endStr, review_status: reviewStatus, approve_now: approveNow
  });
  state.editingKey = null;
  await fetchItems();
}

document.addEventListener("keydown", (e) => {
  if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
  const cur = state.items[state.focusIdx];
  if (!cur) return;
  if (e.key === "j" || e.key === "ArrowDown") { e.preventDefault(); state.focusIdx = Math.min(state.items.length - 1, state.focusIdx + 1); highlightFocus(); }
  else if (e.key === "k" || e.key === "ArrowUp") { e.preventDefault(); state.focusIdx = Math.max(0, state.focusIdx - 1); highlightFocus(); }
  else if (e.key === " ") { e.preventDefault(); loadInYtDock(cur); }
  else if (e.key === "a" || e.key === "A") { e.preventDefault(); decideRow(cur, "accepted", "complete"); }
  else if (e.key === "p" || e.key === "P") { e.preventDefault(); decideRow(cur, "accepted", "partial"); }
  else if (e.key === "n" || e.key === "N") { e.preventDefault(); confirmEmptyComplete(cur); }
  else if (e.key === "e" || e.key === "E") { e.preventDefault(); state.editingKey = (state.editingKey === cur.row_key ? null : cur.row_key); renderRows(); }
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

document.getElementById("btnFetchYtDesc").onclick = async () => {
  const btn = document.getElementById("btnFetchYtDesc");
  btn.disabled = true; btn.textContent = "⏳ Fetching YT…";
  try {
    const res = await api("/api/fetch-yt", "POST", { event_id: state.event || null, limit: 15 });
    const ckNote = res.cookies_used ? ` using ${res.cookies_used}` : "";
    showBanner(`Cached ${res.fetched} YouTube description(s)${ckNote} (auto-upgraded ${res.auto_upgraded} clip(s)).`);
    await fetchItems();
  } catch (err) {
    showBanner("YT description fetch error: " + err.message);
  } finally {
    btn.disabled = false; btn.textContent = "📥 YT Desc (15)";
  }
};

document.getElementById("btnWebPropose").onclick = async () => {
  const btn = document.getElementById("btnWebPropose");
  btn.disabled = true; btn.textContent = "⏳ Searching Results…";
  try {
    const key = document.getElementById("inpApiKey").value.trim();
    const res = await api("/api/propose", "POST", {
      topic: state.topic, event_id: state.event || null, scope: state.scope || null,
      escalate: "web", limit: 15, api_key: key
    });
    showBanner(`Checked event competition results across ${res.clips_processed} clip(s) (${res.proposals_written} updated).`);
    state.view = "pending";
    await fetchItems();
  } catch (err) {
    showBanner("Web results batch error: " + err.message);
  } finally {
    btn.disabled = false; btn.textContent = "🌐 Web Results (15)";
  }
};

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
  state.queuedStubs = data.queued_stubs || {};
  state.approvedUnappliedTotal = data.approved_unapplied_total;
  refreshCatalogDatalist();
  renderTopicSwitcher();
  renderViewTabs(data.counts);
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


def _collect_queued_stubs(
    conn: sqlite3.Connection,
    ks: Any,
    topic: str,
) -> dict[str, dict[str, Any]]:
    """
    Return stubs for `topic` that are already approved (`accepted` or `revised`) in SQLite
    but not yet applied to `_{topic}/*.md` on disk.
    """
    queued: dict[str, dict[str, Any]] = {}
    rows = conn.execute(
        """
        SELECT clip_id, decision, proposed_payload_json, revised_payload_json
        FROM proposals
        WHERE topic = ? AND decision IN ('accepted', 'revised') AND applied_at IS NULL
        ORDER BY updated_at ASC
        """,
        (topic,),
    ).fetchall()
    for r in rows:
        payload = (
            json.loads(r["revised_payload_json"])
            if r["revised_payload_json"]
            else json.loads(r["proposed_payload_json"])
        )
        for st in payload.get("new_stubs") or []:
            if not isinstance(st, dict) or st.get("collection") != topic:
                continue
            sid = slugify_id(str(st.get("id") or st.get("title") or ""), ks.sep_for_topic(topic))
            if not sid or ks.is_in_catalog(topic, sid):
                continue
            title = str(st.get("title") or sid).strip()
            if sid not in queued:
                queued[sid] = {
                    "id": sid,
                    "title": title,
                    "norm_title": normalize_ascii(title),
                    "clip_count": 1,
                    "sample_clip": r["clip_id"],
                }
            else:
                queued[sid]["clip_count"] += 1
    return queued


def _augment_live_close_matches(
    eff: dict[str, Any],
    sig: dict[str, Any],
    ks: Any,
    queued_stubs: dict[str, dict[str, Any]],
    topic: str,
) -> dict[str, Any]:
    """
    Dynamically check proposed new stubs on a pending row against both on-disk catalog items
    and newly approved `queued_stubs` so near-spelling duplicates across a review batch are caught live.
    """
    if topic != "people":
        return sig
    warnings = list(sig.get("typo_warnings") or [])
    covered_slugs = {str(w.get("proposed_slug")) for w in warnings if isinstance(w, dict)}

    for st in eff.get("new_stubs") or []:
        if not isinstance(st, dict) or st.get("collection") != "people":
            continue
        p_slug = slugify_id(str(st.get("id") or ""), "_")
        p_title = str(st.get("title") or "").strip()
        p_norm = normalize_ascii(p_title)
        if not p_slug or len(p_norm) < 6 or p_slug in covered_slugs:
            continue
        if ks.is_in_catalog("people", p_slug) or p_slug in queued_stubs:
            continue

        best_ratio = 0.0
        best_match: dict[str, str] | None = None

        for cat_slug, cat_meta in (ks.catalog.get("people") or {}).items():
            if cat_slug == p_slug:
                continue
            ratio = SequenceMatcher(None, p_norm, normalize_ascii(cat_meta["title"])).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_match = {
                    "close_slug": cat_slug,
                    "close_title": cat_meta["title"],
                    "close_source": "catalog",
                }

        for q_slug, q_info in queued_stubs.items():
            if q_slug == p_slug:
                continue
            ratio = SequenceMatcher(None, p_norm, q_info["norm_title"]).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_match = {
                    "close_slug": q_slug,
                    "close_title": q_info["title"],
                    "close_source": "queued",
                }

        if best_match and best_ratio >= 0.86:
            warnings.append(
                {
                    **best_match,
                    "similarity": f"{best_ratio:.2f}",
                    "proposed_slug": p_slug,
                    "proposed_title": p_title,
                }
            )
            covered_slugs.add(p_slug)

    if warnings != (sig.get("typo_warnings") or []):
        sig = dict(sig)
        sig["typo_warnings"] = warnings
    return sig


def _refresh_pending_people_siblings(conn: sqlite3.Connection, repo_root: Path) -> int:
    """Re-resolve pending `people` rows in `needs_escalation` after human feedback adds a new alias or partnership."""
    ks = load_knowledge_store(repo_root)
    all_clips = [dict(r) for r in conn.execute("SELECT clip_id, title, event_id FROM clips").fetchall()]
    bootstrap_archive_people(all_clips, ks)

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
            old_payload = json.loads(r["proposed_payload_json"])
            old_people = (old_payload.get("global") or {}).get("people") or []
            raw_tokens = sig.get("raw_name_tokens") or []
            if sig.get("bucket") == "two_dancer" and len(raw_tokens) == 2:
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
            effective_rev.pop("review_status", None)
        else:
            effective_rev["review_status"] = {row["topic"]: review_status}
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

    persist_feedback_learning(
        topic=row["topic"],
        action=effective_action,
        proposed_payload=prop_payload,
        final_payload=effective_rev if effective_action == "revised" else prop_payload,
        raw_name_tokens=sig.get("raw_name_tokens"),
        event_id=row["event_id"],
        reason_code=reason_code,
        data_dir=repo_root / "scripts" / "tagging" / "data",
    )

    if row["topic"] == "people" and effective_action in ("accepted", "revised"):
        return _refresh_pending_people_siblings(conn, repo_root)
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


class StudioHandler(BaseHTTPRequestHandler):
    db_path: Path = DEFAULT_SQLITE_PATH
    repo_root: Path = REPO_ROOT
    initial_topic: str = "people"
    initial_event: str = ""
    auth_token: str | None = None
    cookies_path: Path | None = None
    use_default_cookies: bool = True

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
        """Stream `./backup/<file>` with HTTP 206 Partial Content byte-range support."""
        row = conn.execute(
            "SELECT youtube_id, clip_path, local_backup_relpath FROM clips WHERE clip_id = ?",
            (clip_id,),
        ).fetchone()
        if not row:
            self._send_json({"error": f"Unknown clip {clip_id!r}."}, status=404)
            return

        root_resolved = self.repo_root.resolve()
        rel_path = str(row["local_backup_relpath"] or "").strip()
        abs_file = (root_resolved / rel_path).resolve() if rel_path else None
        if abs_file is None or not abs_file.is_relative_to(root_resolved) or not abs_file.is_file():
            live_backups = scan_local_backups(root_resolved / "backup")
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
            abs_file = (root_resolved / rel_path).resolve()
            if not abs_file.is_relative_to(root_resolved) or not abs_file.is_file():
                self._send_json({"error": f"Backup file missing on disk for {clip_id!r}."}, status=404)
                return
            with conn:
                conn.execute(
                    "UPDATE clips SET local_backup_relpath = ?, synced_at = ? WHERE clip_id = ?",
                    (rel_path, now_utc_iso(), clip_id),
                )

        total_size = abs_file.stat().st_size
        mime_type = guess_video_mime_type(abs_file)
        range_hdr = (self.headers.get("Range") or "").strip()

        start = 0
        end = total_size - 1
        is_partial = False

        if range_hdr.startswith("bytes=") and total_size > 0:
            spec = range_hdr[len("bytes=") :].split(",", 1)[0].strip()
            if "-" in spec:
                raw_s, raw_e = spec.split("-", 1)
                try:
                    if raw_s == "":
                        suffix_len = int(raw_e)
                        start = max(0, total_size - suffix_len)
                        end = total_size - 1
                    else:
                        start = int(raw_s)
                        end = int(raw_e) if raw_e else (total_size - 1)
                        end = min(end, total_size - 1)
                    is_partial = True
                except ValueError:
                    is_partial = False

        if total_size > 0 and (start < 0 or start >= total_size or start > end):
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{total_size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        chunk_len = (end - start + 1) if total_size > 0 else 0
        self.send_response(206 if is_partial else 200)
        self.send_header("Content-Type", mime_type)
        self.send_header("Accept-Ranges", "bytes")
        if is_partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
        self.send_header("Content-Length", str(chunk_len))
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()

        if head_only or chunk_len <= 0:
            return

        remaining = chunk_len
        buf_size = 64 * 1024
        try:
            with abs_file.open("rb") as fh:
                fh.seek(start)
                while remaining > 0:
                    data = fh.read(min(buf_size, remaining))
                    if not data:
                        break
                    self.wfile.write(data)
                    remaining -= len(data)
        except (BrokenPipeError, ConnectionResetError):
            # Normal when HTML5 <video> aborts an open byte-range request while scrubbing
            return

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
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
                ks = load_knowledge_store(self.repo_root)
                all_clips = [dict(r) for r in conn.execute("SELECT clip_id, title, event_id FROM clips").fetchall()]
                bootstrap_archive_people(all_clips, ks)

                cat_by_topic: dict[str, list[dict[str, Any]]] = {}
                for t in TOPICS:
                    if t == "people":
                        cat_by_topic[t] = [
                            {"id": s, "title": p.title, "in_catalog": ks.is_in_catalog("people", s)}
                            for s, p in sorted(ks.people.items(), key=lambda kv: kv[1].title.lower())
                        ]
                    else:
                        cat_by_topic[t] = [
                            {"id": cid, "title": meta["title"], "in_catalog": True}
                            for cid, meta in sorted((ks.catalog.get(t) or {}).items())
                        ]

                ev_rows = conn.execute(
                    "SELECT event_id, COUNT(*) AS cnt FROM clips WHERE event_id IS NOT NULL GROUP BY event_id ORDER BY cnt DESC, event_id ASC"
                ).fetchall()
                self._send_json(
                    {
                        "topics_meta": TOPIC_META,
                        "catalog_by_topic": cat_by_topic,
                        "total_clips": len(all_clips),
                        "local_backups_count": len(scan_local_backups(self.repo_root / "backup")),
                        "events": [{"event_id": r["event_id"], "count": r["cnt"]} for r in ev_rows],
                        "initial_topic": self.initial_topic,
                        "initial_event": self.initial_event,
                    }
                )
                return

            if parsed.path == "/api/items":
                topic = (qs.get("topic") or ["people"])[0]
                view = (qs.get("view") or ["pending"])[0]
                ev = (qs.get("event") or [""])[0].strip() or None
                scope = (qs.get("scope") or [""])[0].strip() or None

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
                counts: dict[str, int] = {"pending": 0, "green": 0, "yellow": 0, "amber": 0, "approved": 0}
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
                ks = load_knowledge_store(self.repo_root)
                queued_stubs = _collect_queued_stubs(conn, ks, topic)
                live_backups = scan_local_backups(self.repo_root / "backup")

                items: list[dict[str, Any]] = []
                if view in ("unreviewed_clips", "partial_clips"):
                    target_rs = "unreviewed" if view == "unreviewed_clips" else "partial"
                    rows = conn.execute(
                        f"""
                        SELECT c.*, cts.review_status AS fm_status, cts.whole_clip_tags_json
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
                        g_block = ({"event": existing_tags[0]} if (topic == "events" and existing_tags) else ({topic: existing_tags} if existing_tags else {}))
                        b_rel = str(r["local_backup_relpath"] or "").strip()
                        if (not b_rel or not (self.repo_root / b_rel).is_file()) and r["youtube_id"]:
                            b_rel = live_backups.get(r["youtube_id"], "")
                        b_ok = bool(b_rel) and (self.repo_root / b_rel).is_file()
                        items.append(
                            {
                                "row_key": f"direct:{r['clip_id']}:{topic}",
                                "proposal_key": None,
                                "clip_id": r["clip_id"],
                                "youtube_id": r["youtube_id"],
                                "has_local_backup": b_ok,
                                "local_backup_ext": Path(b_rel).suffix.lower() if b_ok else "",
                                "title": r["title"],
                                "event_id": r["event_id"],
                                "structural_scope": r["structural_scope"],
                                "frontmatter_topic_status": r["fm_status"],
                                "scope_kind": TOPIC_META.get(topic, {}).get("default_mode", "whole_clip"),
                                "tier": "unreviewed",
                                "confidence": 0,
                                "window_start_sec": None,
                                "window_end_sec": None,
                                "decision": "pending",
                                "effective_payload": {"global": g_block} if g_block else {},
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
                        if r["decision"] == "pending":
                            sig = _augment_live_close_matches(eff, sig, ks, queued_stubs, topic)
                        b_rel = str(r["local_backup_relpath"] or "").strip()
                        if (not b_rel or not (self.repo_root / b_rel).is_file()) and r["youtube_id"]:
                            b_rel = live_backups.get(r["youtube_id"], "")
                        b_ok = bool(b_rel) and (self.repo_root / b_rel).is_file()
                        items.append(
                            {
                                "row_key": r["proposal_key"],
                                "proposal_key": r["proposal_key"],
                                "clip_id": r["clip_id"],
                                "youtube_id": r["youtube_id"],
                                "has_local_backup": b_ok,
                                "local_backup_ext": Path(b_rel).suffix.lower() if b_ok else "",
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
                        "approved_unapplied_total": approved_total,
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
                lim = max(1, int(body.get("limit") or 15))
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
                for row_yt in targets:
                    info, err = fetch_yt_description(
                        row_yt["youtube_id"],
                        cookies_path=eff_cookies,
                        repo_root=self.repo_root,
                    )
                    if err == "missing_yt_dlp":
                        raise RuntimeError("yt-dlp not found on server (activate lcvenv or install yt-dlp).")
                    if info is None:
                        errors.append(f"{row_yt['clip_id']}: {err}")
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

                upgraded = _refresh_pending_people_siblings(conn, self.repo_root) if fetched > 0 else 0
                self._send_json(
                    {
                        "ok": True,
                        "fetched": fetched,
                        "remaining_checked": len(targets),
                        "cookies_used": str(eff_cookies) if eff_cookies else None,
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
                ks = load_knowledge_store(self.repo_root)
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

                if mode == "reset_draft":
                    if body.get("proposal_key"):
                        with conn:
                            conn.execute(
                                "UPDATE proposals SET revised_payload_json = NULL, decision = 'pending', updated_at = ? WHERE proposal_key = ?",
                                (now_utc_iso(), pk),
                            )
                    self._send_json({"ok": True, "auto_upgraded": 0})
                    return

                ks = load_knowledge_store(self.repo_root)
                sep = ks.sep_for_topic(topic)

                rev_payload: dict[str, Any] = {"review_status": {topic: rs}} if rs != "unreviewed" else {}
                w_st: float | None = None
                w_et: float | None = None

                if mode == "whole_clip":
                    raw_vals = [str(x).strip() for x in (body.get("values") or []) if str(x).strip()]
                    slugs: list[str] = []
                    stubs: list[dict[str, str]] = []
                    for v in raw_vals:
                        norm_v = normalize_ascii(v)
                        if ks.is_in_catalog(topic, v):
                            s_id = v
                        elif topic == "people" and norm_v in ks.aliases:
                            s_id = ks.aliases[norm_v]
                        else:
                            s_id = slugify_id(v, sep)
                        if s_id and s_id not in slugs:
                            slugs.append(s_id)
                            if not ks.is_in_catalog(topic, s_id):
                                disp = ks.people[s_id].title if (topic == "people" and s_id in ks.people) else v
                                stubs.append({"collection": topic, "id": s_id, "title": disp})
                    if slugs:
                        rev_payload["global"] = {"event": slugs[0]} if topic == "events" else {topic: slugs}
                    if stubs:
                        rev_payload["new_stubs"] = stubs

                elif mode == "segment_window":
                    raw_tag = str(body.get("tag") or "").strip()
                    s_id = raw_tag if ks.is_in_catalog(topic, raw_tag) else slugify_id(raw_tag, sep)
                    st_str = str(body.get("start_time") or "0:00").strip()
                    et_str = str(body.get("end_time") or "0:05").strip()
                    seg_obj: dict[str, Any] = {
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
                upgraded = 0
                for pk in body.get("proposal_keys") or []:
                    upgraded += _record_decision_and_learn(
                        conn,
                        repo_root=self.repo_root,
                        proposal_key=str(pk),
                        action="accepted",
                        review_status="complete",
                    )
                self._send_json({"ok": True, "auto_upgraded": upgraded})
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
                gem = GeminiValidator(conn, key)
                ks = load_knowledge_store(self.repo_root)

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
                from scripts.tagging.topics.people import propose_people_for_clip

                if topic == "people":
                    all_c = [dict(r) for r in conn.execute("SELECT clip_id, title, event_id FROM clips").fetchall()]
                    bootstrap_archive_people(all_c, ks)
                    drafts = propose_people_for_clip(dict(row), ks, repo_root=self.repo_root, escalate=esc_mode, gemini=gem)
                elif topic == "aerials":
                    drafts = propose_aerials_for_clip(dict(row), ks, repo_root=self.repo_root, escalate="video", gemini=gem)
                else:
                    drafts = propose_catalog_topic_for_clip(
                        dict(row), ks, topic=topic, repo_root=self.repo_root, escalate="video", gemini=gem
                    )

                with conn:
                    for d in drafts:
                        upsert_proposal(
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
                            overwrite_reviewed=True,
                        )
                self._send_json({"ok": True, "proposals_written": len(drafts)})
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
) -> int:
    bind_host = "0.0.0.0" if (lan_mode and is_loopback_host(host)) else host
    use_auth = (not is_loopback_host(bind_host)) if require_auth is None else require_auth
    token = ensure_studio_token(db_path.parent, rotate=rotate_token) if use_auth else None
    eff_cookies = cookies_path if cookies_path is not None else (
        resolve_yt_cookies_path(None, use_default=True) if use_default_cookies else None
    )

    conn = open_workspace_db(db_path)
    sync_workspace(conn, repo_root)
    conn.close()

    class BoundHandler(StudioHandler):
        pass

    BoundHandler.db_path = db_path
    BoundHandler.repo_root = repo_root
    BoundHandler.initial_topic = initial_topic if initial_topic in TOPICS else "people"
    BoundHandler.initial_event = initial_event or ""
    BoundHandler.auth_token = token
    BoundHandler.cookies_path = eff_cookies
    BoundHandler.use_default_cookies = use_default_cookies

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
    local_backup_total = len(scan_local_backups(repo_root / "backup"))
    print(f"Local ./backup/ videos indexed: {local_backup_total} ({repo_root / 'backup'})")
    if eff_cookies:
        print(f"Server-side yt-dlp metadata cookies: {eff_cookies}")
    print("Every decision saves immediately to .tagging/workspace.sqlite3. Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped cleanly. Run `python3 scripts/tag_clips.py status` or `review` anytime to resume.")
    finally:
        server.server_close()
    return 0
