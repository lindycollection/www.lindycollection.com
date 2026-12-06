(function() {
  "use strict";

  var COLLECTIONS = [
    { key: "aerials", label: "Aerial", emoji: "🤸", sep: "-" },
    { key: "people", label: "Person", emoji: "🧑", sep: "_" },
    { key: "jazz", label: "Solo Jazz", emoji: "🎷", sep: "_" },
    { key: "routines", label: "Routine", emoji: "👯", sep: "_" },
    { key: "historical_clips", label: "Historical Clip", emoji: "📽️", sep: "_" },
    { key: "events", label: "Event", emoji: "📅", sep: "_" }
  ];

  var KEY_SESSION_GEMINI = "lc_gemini_api_key_session";
  var KEY_LOCAL_GEMINI = "lc_gemini_api_key_saved";
  var DRAFT_PREFIX = "lc_seg_draft_v1_";

  var wsEl = document.getElementById("ytSegmentsWorkspace");
  if (!wsEl) return;

  var state = {
    isOpen: false,
    mode: "existing", // "existing" | "new"
    clipId: "",
    youtubeId: "",
    clipTitle: "",
    channelName: "",
    clipUrl: "",
    pastedDescription: "",
    catalog: { people: [], aerials: [], jazz: [], routines: [], historical_clips: [], events: [] },
    catalogByColId: {},
    newStubs: [],
    origSnapshotJson: "",
    globalMeta: { clip_type: "", event: "", people: [], routines: [], jazz: [], aerials: [], historical_clips: [] },
    segments: [],
    selectedIdx: 0,
    activeFilter: "all",
    activeCtxTab: "info",
    playbackRate: 1,
    decisionHistory: [],
    ytPlayer: null,
    ytReady: false,
    ytApiRequested: false,
    pendingVideoId: null,
    geminiAbortCtrl: null
  };

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function slugify(str, sep) {
    var s = sep || "_";
    return String(str || "")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/['\u2019]/g, "")
      .replace(/&/g, " and ")
      .replace(/[^a-z0-9]+/g, s)
      .replace(new RegExp("\\" + s + "+", "g"), s)
      .replace(new RegExp("^\\" + s + "|\\" + s + "$", "g"), "");
  }

  function parseSec(val) {
    if (val === null || val === undefined || val === "") return 0;
    if (typeof val === "number") return Math.max(0, val);
    var s = String(val).trim().replace(/s$/i, "");
    if (/^\d+(\.\d+)?$/.test(s)) return Math.max(0, parseFloat(s));
    var parts = s.split(":");
    if (parts.length === 2) return Math.max(0, (parseInt(parts[0], 10) || 0) * 60 + (parseFloat(parts[1]) || 0));
    if (parts.length === 3) {
      return Math.max(
        0,
        (parseInt(parts[0], 10) || 0) * 3600 +
        (parseInt(parts[1], 10) || 0) * 60 +
        (parseFloat(parts[2]) || 0)
      );
    }
    return 0;
  }

  function formatMMSS(sec) {
    var total = Math.max(0, Math.round(Number(sec) || 0));
    var hrs = Math.floor(total / 3600);
    var rem = total % 3600;
    var mins = Math.floor(rem / 60);
    var secs = rem % 60;
    var ss = secs < 10 ? "0" + secs : "" + secs;
    if (hrs > 0) {
      var mm = mins < 10 ? "0" + mins : "" + mins;
      return hrs + ":" + mm + ":" + ss;
    }
    return mins + ":" + ss;
  }

  // ---------------- Parse Embedded Site Catalog ----------------
  function initSiteCatalog() {
    var el = document.getElementById("siteCatalogData");
    if (!el) return;
    try {
      var raw = JSON.parse(el.textContent || "{}");
      COLLECTIONS.forEach(function(c) { state.catalog[c.key] = []; });
      (raw.pages || []).forEach(function(p) {
        var colKey = p.c === "historical_figures" ? "people" : p.c;
        if (!state.catalog[colKey]) return;
        var idVal = p.c === "events" && p.eid ? p.eid : p.s;
        state.catalog[colKey].push({
          id: idVal,
          title: p.t || idVal,
          historical_figure: p.c === "historical_figures"
        });
      });
      (raw.events || []).forEach(function(ev) {
        var exists = state.catalog.events.some(function(x) { return x.id === ev.id; });
        if (!exists) {
          state.catalog.events.push({ id: ev.id, title: ev.t || ev.id });
        }
      });
    } catch (err) {
      console.warn("Could not parse siteCatalogData in segment-editor:", err);
    }
    rebuildCatalogIndex();
  }

  function rebuildCatalogIndex() {
    state.catalogByColId = {};
    COLLECTIONS.forEach(function(c) {
      state.catalogByColId[c.key] = {};
      (state.catalog[c.key] || []).forEach(function(item) {
        state.catalogByColId[c.key][item.id] = item;
      });
    });
    state.newStubs.forEach(function(st) {
      if (state.catalogByColId[st.collection] && !state.catalogByColId[st.collection][st.id]) {
        state.catalogByColId[st.collection][st.id] = {
          id: st.id,
          title: st.title,
          isNewStub: true,
          historical_figure: !!st.historical_figure
        };
      }
    });
  }

  function getItemTitle(col, id) {
    var info = (state.catalogByColId[col] || {})[id];
    return (info && info.title) ? info.title : id;
  }

  function ensureTagExistsOrStub(col, rawIdOrTitle, explicitTitle) {
    var map = state.catalogByColId[col] || {};
    if (map[rawIdOrTitle]) return rawIdOrTitle;
    var norm = String(rawIdOrTitle || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
    for (var k in map) {
      if (k.toLowerCase().replace(/[^a-z0-9]+/g, "") === norm) return k;
      if (String(map[k].title || "").toLowerCase().replace(/[^a-z0-9]+/g, "") === norm) return k;
    }
    var colMeta = COLLECTIONS.find(function(c) { return c.key === col; }) || { sep: "_" };
    var cleanId = slugify(rawIdOrTitle, colMeta.sep);
    if (!cleanId) return "";
    var title = String(explicitTitle || rawIdOrTitle || "").trim();
    if (!/[A-Z]/.test(title) && /[_-]/.test(title)) {
      title = title.split(/[-_]+/).map(function(w) { return w ? w[0].toUpperCase() + w.slice(1) : ""; }).join(" ");
    }
    state.newStubs.push({ collection: col, id: cleanId, title: title, historical_figure: false, categories: [] });
    rebuildCatalogIndex();
    return cleanId;
  }

  function suggestSegmentId(seg) {
    var parts = [];
    ["aerials", "jazz", "routines", "historical_clips"].forEach(function(k) {
      (seg[k] || []).forEach(function(v) { parts.push(v); });
    });
    if (parts.length === 0 && (seg.people || []).length > 0) {
      parts = seg.people.slice(0, 2).map(function(p) { return p.split("_")[0]; });
      parts.push("spot");
    }
    var base = (slugify(parts.join("_"), "_") || "segment").replace(/^the_/, "");

    var taken = {};
    state.segments.forEach(function(other) {
      if (other !== seg && other.decision !== "rejected" && other.id) {
        taken[other.id] = true;
      }
    });
    if (!taken[base]) return base;
    var n = 2;
    while (taken[base + "_" + n]) n++;
    return base + "_" + n;
  }

  function collectUsedInClip() {
    var usedSetByCol = {};
    COLLECTIONS.forEach(function(c) { usedSetByCol[c.key] = {}; });

    state.newStubs.forEach(function(st) {
      if (usedSetByCol[st.collection]) usedSetByCol[st.collection][st.id] = true;
    });
    ["people", "routines", "jazz", "aerials", "historical_clips"].forEach(function(col) {
      (state.globalMeta[col] || []).forEach(function(id) {
        usedSetByCol[col][id] = true;
      });
    });

    var couples = [];
    var coupleSeen = {};
    state.segments.forEach(function(seg) {
      if (seg.decision === "rejected") return;
      ["people", "aerials", "jazz", "routines", "historical_clips", "events"].forEach(function(col) {
        (seg[col] || []).forEach(function(id) {
          if (usedSetByCol[col]) usedSetByCol[col][id] = true;
        });
      });
      var ppl = seg.people || [];
      if (ppl.length === 2) {
        var key = ppl.slice().sort().join("|");
        if (!coupleSeen[key]) {
          coupleSeen[key] = true;
          couples.push([ppl[0], ppl[1]]);
        }
      }
    });

    return {
      usedSetByCol: usedSetByCol,
      peopleIds: Object.keys(usedSetByCol.people),
      couples: couples
    };
  }

  // ---------------- Draft Persistence (localStorage) ----------------
  function getDraftStorageKey() {
    if (state.mode === "existing" && state.clipId) return DRAFT_PREFIX + "clip_" + state.clipId;
    if (state.youtubeId) return DRAFT_PREFIX + "new_" + state.youtubeId;
    return "";
  }

  function saveLocalDraft() {
    var k = getDraftStorageKey();
    if (!k) return;
    try {
      var snap = {
        globalMeta: state.globalMeta,
        segments: state.segments,
        newStubs: state.newStubs,
        pastedDescription: state.pastedDescription
      };
      window.localStorage.setItem(k, JSON.stringify(snap));
      var ind = document.getElementById("segSaveIndicator");
      if (ind) ind.textContent = "✓ Draft saved locally";
    } catch (e) {}
  }

  function loadLocalDraftIfAny() {
    var k = getDraftStorageKey();
    if (!k) return null;
    try {
      var raw = window.localStorage.getItem(k);
      return raw ? JSON.parse(raw) : null;
    } catch (e) {
      return null;
    }
  }

  function clearSavedDraft() {
    var k = getDraftStorageKey();
    if (!k) return;
    try { window.localStorage.removeItem(k); } catch (e) {}
  }

  // ---------------- YouTube Player Management ----------------
  function ensureYtPlayer(videoId) {
    if (!videoId) return;
    state.pendingVideoId = videoId;

    if (state.ytPlayer && state.ytReady && typeof state.ytPlayer.cueVideoById === "function") {
      var curData = (typeof state.ytPlayer.getVideoData === "function" && state.ytPlayer.getVideoData()) || {};
      if (curData.video_id !== videoId) {
        state.ytPlayer.cueVideoById({ videoId: videoId, startSeconds: 0 });
      }
      return;
    }

    if (window.YT && window.YT.Player && !state.ytPlayer) {
      instantiateSegYtPlayer(videoId);
      return;
    }

    if (!state.ytApiRequested) {
      state.ytApiRequested = true;
      var prevReady = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = function() {
        if (typeof prevReady === "function") prevReady();
        if (state.pendingVideoId && !state.ytPlayer) {
          instantiateSegYtPlayer(state.pendingVideoId);
        }
      };
      if (!document.querySelector('script[src*="youtube.com/iframe_api"]')) {
        var tag = document.createElement("script");
        tag.src = "https://www.youtube.com/iframe_api";
        document.head.appendChild(tag);
      }
    }
  }

  function instantiateSegYtPlayer(videoId) {
    state.ytPlayer = new window.YT.Player("segYtPlayer", {
      videoId: videoId,
      playerVars: { playsinline: 1, rel: 0, modestbranding: 1 },
      events: {
        onReady: function() {
          state.ytReady = true;
          if (state.pendingVideoId && state.pendingVideoId !== videoId) {
            state.ytPlayer.cueVideoById({ videoId: state.pendingVideoId, startSeconds: 0 });
          }
        }
      }
    });
  }

  function getCurrentPlayerTime() {
    if (state.ytPlayer && state.ytReady && typeof state.ytPlayer.getCurrentTime === "function") {
      return state.ytPlayer.getCurrentTime() || 0;
    }
    return 0;
  }

  function seekAndPlay(sec, autoPlay) {
    if (!state.ytPlayer || !state.ytReady) return;
    state.ytPlayer.seekTo(Math.max(0, sec), true);
    if (typeof state.ytPlayer.setPlaybackRate === "function") {
      state.ytPlayer.setPlaybackRate(state.playbackRate);
    }
    if (autoPlay && typeof state.ytPlayer.playVideo === "function") {
      state.ytPlayer.playVideo();
    }
  }

  function togglePlayPause() {
    if (!state.ytPlayer || !state.ytReady) return;
    var st = typeof state.ytPlayer.getPlayerState === "function" ? state.ytPlayer.getPlayerState() : -1;
    if (st === 1) state.ytPlayer.pauseVideo();
    else state.ytPlayer.playVideo();
  }

  function setRate(rate) {
    state.playbackRate = rate;
    wsEl.querySelectorAll(".seg-speed-btn[data-rate]").forEach(function(b) {
      b.classList.toggle("is-active", parseFloat(b.getAttribute("data-rate")) === rate);
    });
    if (state.ytPlayer && state.ytReady && typeof state.ytPlayer.setPlaybackRate === "function") {
      state.ytPlayer.setPlaybackRate(rate);
    }
  }

  function setPlayerHeight(px) {
    var clamped = Math.max(130, Math.min(420, Math.round(px)));
    wsEl.style.setProperty("--seg-player-h", clamped + "px");
    wsEl.querySelectorAll(".seg-size-btn[data-player-h]").forEach(function(b) {
      b.classList.toggle("is-active", parseInt(b.getAttribute("data-player-h"), 10) === clamped);
    });
  }

  setInterval(function() {
    if (!state.isOpen) return;
    var cur = getCurrentPlayerTime();
    var ro = document.getElementById("segTimeReadout");
    if (ro) {
      ro.textContent = formatMMSS(Math.floor(cur)) + "." + Math.floor((cur % 1) * 10) + " (" + Math.round(cur) + "s)";
    }
    var seg = state.segments[state.selectedIdx];
    if (!seg || !state.ytPlayer || !state.ytReady) return;
    var st = parseSec(seg.start_time);
    var et = parseSec(seg.end_time);
    if (et > st && cur >= et && state.ytPlayer.getPlayerState() === 1) {
      var loopChk = document.getElementById("segChkLoop");
      if (loopChk && loopChk.checked) {
        state.ytPlayer.seekTo(st, true);
      } else {
        state.ytPlayer.pauseVideo();
      }
    }
  }, 140);

  // ---------------- Undo / Decision Helpers ----------------
  function updateUndoBtn() {
    var btn = document.getElementById("segBtnUndo");
    if (!btn) return;
    if (state.decisionHistory.length === 0) {
      btn.hidden = true;
    } else {
      var top = state.decisionHistory[state.decisionHistory.length - 1];
      btn.hidden = false;
      btn.textContent = "↺ Undo (" + top.label + ")";
    }
  }

  function setSegmentDecision(idx, nextDecision) {
    var seg = state.segments[idx];
    if (!seg || seg.decision === nextDecision) return;
    state.decisionHistory.push({
      changes: [{ idx: idx, prev: seg.decision }],
      selectIdx: idx,
      label: seg.id || ("#" + (idx + 1))
    });
    seg.decision = nextDecision;
    updateUndoBtn();
    saveLocalDraft();
    renderAll();
  }

  function undoLastDecision() {
    if (state.decisionHistory.length === 0) return;
    var entry = state.decisionHistory.pop();
    (entry.changes || []).forEach(function(ch) {
      if (state.segments[ch.idx]) state.segments[ch.idx].decision = ch.prev;
    });
    updateUndoBtn();
    saveLocalDraft();
    renderAll();
    if (entry.selectIdx !== undefined) {
      selectSegment(entry.selectIdx, false, true);
    }
  }

  // ---------------- Selection & Rendering ----------------
  function selectSegment(idx, autoPlay, scrollIntoView) {
    if (idx < 0 || idx >= state.segments.length) return;
    state.selectedIdx = idx;
    var seg = state.segments[idx];
    var badge = document.getElementById("segActiveRangeBadge");
    if (badge) {
      badge.textContent = seg.id + " (" + seg.start_time + " – " + seg.end_time + ")";
    }
    var selectedEl = null;
    wsEl.querySelectorAll(".seg-card").forEach(function(el) {
      var match = parseInt(el.getAttribute("data-idx"), 10) === idx;
      el.classList.toggle("is-selected", match);
      if (match) selectedEl = el;
    });
    if (scrollIntoView && selectedEl) {
      selectedEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    if (autoPlay) {
      seekAndPlay(parseSec(seg.start_time), true);
    }
  }

  function visibleIndices() {
    var res = [];
    state.segments.forEach(function(s, idx) {
      var f = state.activeFilter;
      if (f === "pending" && s.decision !== "pending") return;
      if (f === "moves" && s.category === "spotlight") return;
      if (f === "spotlights" && s.category !== "spotlight") return;
      if (f === "approved" && s.decision !== "approved") return;
      if (f === "rejected" && s.decision !== "rejected") return;
      res.push(idx);
    });
    return res;
  }

  function renderInfoPane() {
    var titleEl = document.getElementById("segInfoTitle");
    var subEl = document.getElementById("segInfoSub");
    var extLink = document.getElementById("segYtExtLink");
    var clipBadge = document.getElementById("segClipBadge");

    if (clipBadge) {
      clipBadge.textContent = state.mode === "existing" ? state.clipId : ("new:" + state.youtubeId);
    }
    if (titleEl) {
      titleEl.textContent = state.clipTitle || state.clipId || ("YouTube " + state.youtubeId);
    }
    if (subEl) {
      var bits = [];
      if (state.channelName) bits.push("📺 " + state.channelName);
      if (state.youtubeId) bits.push("ID: " + state.youtubeId);
      if (state.clipUrl) bits.push(state.clipUrl);
      subEl.textContent = bits.join("  ·  ");
    }
    if (extLink && state.youtubeId) {
      extLink.href = "https://www.youtube.com/watch?v=" + encodeURIComponent(state.youtubeId);
    }

    var notesArea = document.getElementById("segPastedDescInput");
    if (notesArea && document.activeElement !== notesArea) {
      notesArea.value = state.pastedDescription || "";
    }
    renderClickableTimestampsFromNotes();
  }

  function renderClickableTimestampsFromNotes() {
    var out = document.getElementById("segParsedTimestamps");
    if (!out) return;
    out.innerHTML = "";
    var txt = state.pastedDescription || "";
    var matches = txt.match(/\b\d{1,2}:\d{2}(?::\d{2})?\b/g) || [];
    var seen = {};
    matches.slice(0, 24).forEach(function(ts) {
      if (seen[ts]) return;
      seen[ts] = true;
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = "▶ " + ts;
      b.onclick = function() { seekAndPlay(parseSec(ts), true); };
      out.appendChild(b);
    });
    out.hidden = out.children.length === 0;
  }

  function createTagAdderWidget(targetObj, onChanged) {
    var wrap = document.createElement("div");
    wrap.className = "seg-tag-adder";

    var colSelect = document.createElement("select");
    colSelect.style.width = "135px";
    colSelect.style.flexShrink = "0";
    COLLECTIONS.forEach(function(c) {
      var opt = document.createElement("option");
      opt.value = c.key;
      opt.textContent = c.emoji + " " + c.label;
      colSelect.appendChild(opt);
    });
    if (targetObj.category === "spotlight") colSelect.value = "people";

    var input = document.createElement("input");
    input.type = "text";
    input.placeholder = "Search catalog / people in clip, or type new name + Enter…";

    var menu = document.createElement("div");
    menu.className = "seg-autocomplete";
    menu.hidden = true;

    function addTag(col, rawVal, explicitTitle) {
      if (!rawVal || !String(rawVal).trim()) return;
      var resolvedId = ensureTagExistsOrStub(col, rawVal, explicitTitle);
      if (!resolvedId) return;
      if (!targetObj[col]) targetObj[col] = [];
      if (targetObj[col].indexOf(resolvedId) === -1) {
        targetObj[col].push(resolvedId);
      }
      if (targetObj._idAuto && targetObj.start_time !== undefined) {
        targetObj.id = suggestSegmentId(targetObj);
      }
      input.value = "";
      menu.hidden = true;
      saveLocalDraft();
      onChanged();
    }

    function refreshMenu() {
      var q = input.value.trim().toLowerCase();
      var col = colSelect.value;
      var usedInfo = collectUsedInClip();
      var matches = [];

      COLLECTIONS.forEach(function(cDef) {
        var idMap = state.catalogByColId[cDef.key] || {};
        Object.keys(idMap).forEach(function(id) {
          var it = idMap[id];
          var titleStr = String(it.title || id);
          if (!q || titleStr.toLowerCase().indexOf(q) !== -1 || id.toLowerCase().indexOf(q) !== -1) {
            var inClip = !!(usedInfo.usedSetByCol[cDef.key] && usedInfo.usedSetByCol[cDef.key][id]);
            var sameCol = cDef.key === col;
            var prio = inClip ? (sameCol ? 0 : 1) : (it.isNewStub ? 2 : (sameCol ? 3 : 4));
            matches.push({
              col: cDef.key,
              emoji: cDef.emoji,
              id: id,
              title: titleStr,
              inClip: inClip,
              isNewStub: !!it.isNewStub,
              prio: prio
            });
          }
        });
      });
      matches.sort(function(a, b) { return a.prio - b.prio || a.title.localeCompare(b.title); });
      matches = matches.slice(0, 14);

      menu.innerHTML = "";
      matches.forEach(function(m) {
        var row = document.createElement("div");
        row.className = "seg-autocomplete-item" + (m.inClip ? " seg-autocomplete-item--in-clip" : "");
        var badgeHtml = m.inClip
          ? '<span style="color:#059669;font-weight:700;margin-left:6px;font-size:11px;">★ in clip</span>'
          : (m.isNewStub ? '<span style="color:#b45309;margin-left:6px;font-size:11px;">(new stub)</span>' : "");
        row.innerHTML =
          "<span>" + m.emoji + " <strong>" + escapeHtml(m.title) + "</strong>" + badgeHtml + "</span>" +
          '<span style="font-size:10.5px;color:#64748b;font-family:ui-monospace,monospace;">' + m.col + ":" + escapeHtml(m.id) + "</span>";
        row.onmousedown = function(ev) {
          ev.preventDefault();
          addTag(m.col, m.id, m.title);
        };
        menu.appendChild(row);
      });

      if (q.length >= 2) {
        var colDef = COLLECTIONS.find(function(c) { return c.key === col; });
        var newSlug = slugify(input.value.trim(), colDef.sep);
        if (newSlug && !(state.catalogByColId[col] && state.catalogByColId[col][newSlug])) {
          var createRow = document.createElement("div");
          createRow.className = "seg-autocomplete-item";
          createRow.style.background = "#fffbeb";
          createRow.innerHTML =
            '<span>+ Create new <strong>' + colDef.label + '</strong> stub: "' + escapeHtml(input.value.trim()) + '"</span>' +
            '<span style="font-size:10.5px;color:#64748b;font-family:ui-monospace,monospace;">_' + col + "/" + newSlug + ".md</span>";
          createRow.onmousedown = function(ev) {
            ev.preventDefault();
            addTag(col, newSlug, input.value.trim());
          };
          menu.appendChild(createRow);
        }
      }
      menu.hidden = menu.children.length === 0;
    }

    colSelect.addEventListener("change", function() {
      if (document.activeElement === input) refreshMenu();
    });
    input.addEventListener("focus", refreshMenu);
    input.addEventListener("input", refreshMenu);
    input.addEventListener("blur", function() { setTimeout(function() { menu.hidden = true; }, 160); });
    input.addEventListener("keydown", function(ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        var q = input.value.trim();
        if (!q) return;
        if (colSelect.value === "people" && /\s+(?:&|and)\s+/i.test(q)) {
          q.split(/\s+(?:&|and)\s+/i).forEach(function(part) {
            if (part.trim()) addTag("people", part.trim(), part.trim());
          });
        } else {
          addTag(colSelect.value, q, q);
        }
      }
    });

    wrap.appendChild(colSelect);
    wrap.appendChild(input);
    wrap.appendChild(menu);
    return wrap;
  }

  function renderTagChips(targetObj, keysList, onChanged) {
    var row = document.createElement("div");
    row.className = "seg-chips-row";
    var any = false;
    keysList.forEach(function(col) {
      var colDef = COLLECTIONS.find(function(c) { return c.key === col; });
      (targetObj[col] || []).forEach(function(id) {
        any = true;
        var info = (state.catalogByColId[col] || {})[id] || { id: id, title: id, isNewStub: true };
        var chip = document.createElement("span");
        chip.className = "seg-tag-chip" + (info.isNewStub ? " seg-tag-chip--new" : "");
        chip.innerHTML = colDef.emoji + " " + escapeHtml(info.title) + (info.isNewStub ? " (new stub)" : "");
        var rm = document.createElement("button");
        rm.type = "button";
        rm.textContent = "×";
        rm.title = "Remove tag";
        rm.onclick = function() {
          targetObj[col] = (targetObj[col] || []).filter(function(x) { return x !== id; });
          if (targetObj._idAuto && targetObj.start_time !== undefined) {
            targetObj.id = suggestSegmentId(targetObj);
          }
          saveLocalDraft();
          onChanged();
        };
        chip.appendChild(rm);
        row.appendChild(chip);
      });
    });
    if (!any) {
      var empty = document.createElement("span");
      empty.style.fontSize = "11.5px";
      empty.style.color = "#94a3b8";
      empty.textContent = "No tags selected yet";
      row.appendChild(empty);
    }
    return row;
  }

  function renderReusableClipPeopleBar(seg, idx, usedInfo) {
    var segPeople = seg.people || [];
    var availCouples = usedInfo.couples.filter(function(pair) {
      return segPeople.indexOf(pair[0]) === -1 || segPeople.indexOf(pair[1]) === -1;
    });
    var availPeople = usedInfo.peopleIds.filter(function(pid) {
      return segPeople.indexOf(pid) === -1;
    });
    if (availCouples.length === 0 && availPeople.length === 0) return null;

    var bar = document.createElement("div");
    bar.className = "seg-quick-row";
    bar.innerHTML = "<span>People in clip:</span>";

    availCouples.forEach(function(pair) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seg-reuse-btn";
      btn.textContent = "+ 👫 " + getItemTitle("people", pair[0]) + " & " + getItemTitle("people", pair[1]);
      btn.onclick = function() {
        if (!seg.people) seg.people = [];
        pair.forEach(function(pid) {
          if (seg.people.indexOf(pid) === -1) seg.people.push(pid);
        });
        if (seg._idAuto) seg.id = suggestSegmentId(seg);
        saveLocalDraft();
        renderAll();
        selectSegment(idx, false, false);
      };
      bar.appendChild(btn);
    });

    availPeople.forEach(function(pid) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seg-reuse-btn";
      btn.textContent = "+ 🧑 " + getItemTitle("people", pid);
      btn.onclick = function() {
        if (!seg.people) seg.people = [];
        if (seg.people.indexOf(pid) === -1) seg.people.push(pid);
        if (seg._idAuto) seg.id = suggestSegmentId(seg);
        saveLocalDraft();
        renderAll();
        selectSegment(idx, false, false);
      };
      bar.appendChild(btn);
    });
    return bar;
  }

  function renderGlobalPanel() {
    var ctEl = document.getElementById("segGlobalClipType");
    var evEl = document.getElementById("segGlobalEvent");
    var evDl = document.getElementById("segEventsDatalist");
    if (ctEl) {
      ctEl.value = state.globalMeta.clip_type || "";
      ctEl.onchange = function() {
        state.globalMeta.clip_type = ctEl.value.trim();
        saveLocalDraft();
        renderStatsAndTabs();
      };
    }
    if (evEl) {
      evEl.value = state.globalMeta.event || "";
      evEl.onchange = function() {
        state.globalMeta.event = evEl.value.trim();
        saveLocalDraft();
        renderStatsAndTabs();
      };
    }
    if (evDl) {
      evDl.innerHTML = "";
      (state.catalog.events || []).forEach(function(ev) {
        var o = document.createElement("option");
        o.value = ev.id;
        o.label = ev.title;
        evDl.appendChild(o);
      });
    }
    var gArea = document.getElementById("segGlobalTagsArea");
    if (gArea) {
      gArea.innerHTML = "";
      var gKeys = ["people", "routines", "jazz", "aerials", "historical_clips"];
      gArea.appendChild(renderTagChips(state.globalMeta, gKeys, function() {
        renderGlobalPanel();
        renderAll();
      }));
      gArea.appendChild(createTagAdderWidget(state.globalMeta, function() {
        renderGlobalPanel();
        renderAll();
      }));
    }
  }

  function renderStatsAndTabs() {
    var counts = { all: state.segments.length, pending: 0, moves: 0, movesPending: 0, spotlights: 0, approved: 0, rejected: 0 };
    state.segments.forEach(function(s) {
      if (s.decision === "pending") counts.pending++;
      if (s.decision === "approved") counts.approved++;
      if (s.decision === "rejected") counts.rejected++;
      if (s.category === "spotlight") counts.spotlights++;
      else {
        counts.moves++;
        if (s.decision === "pending") counts.movesPending++;
      }
    });

    var statsEl = document.getElementById("segStatsBar");
    if (statsEl) {
      statsEl.innerHTML =
        '<span class="seg-stat-pill seg-stat-pill--ok">✓ ' + counts.approved + " Approved</span>" +
        '<span class="seg-stat-pill seg-stat-pill--warn">? ' + counts.pending + " Pending</span>" +
        '<span class="seg-stat-pill">✕ ' + counts.rejected + " Rejected</span>";
    }

    var gCount = 0;
    ["people", "routines", "jazz", "aerials", "historical_clips"].forEach(function(k) {
      gCount += (state.globalMeta[k] || []).length;
    });
    if (state.globalMeta.event) gCount++;
    var gTab = document.getElementById("segTabBtnGlobal");
    if (gTab) gTab.textContent = "🌐 Whole-Clip Tags (" + gCount + ")";

    var tabDefs = [
      { id: "all", label: "All (" + counts.all + ")" },
      { id: "moves", label: "Moves & Topics (" + counts.moves + ")" },
      { id: "spotlights", label: "Spotlights (" + counts.spotlights + ")" },
      { id: "pending", label: "Pending (" + counts.pending + ")" },
      { id: "approved", label: "Approved (" + counts.approved + ")" },
      { id: "rejected", label: "Rejected (" + counts.rejected + ")" }
    ];
    var tabsEl = document.getElementById("segFilterTabs");
    if (tabsEl) {
      tabsEl.innerHTML = "";
      tabDefs.forEach(function(t) {
        var b = document.createElement("button");
        b.type = "button";
        b.className = "seg-tab-pill" + (state.activeFilter === t.id ? " is-active" : "");
        b.textContent = t.label;
        b.onclick = function() {
          state.activeFilter = t.id;
          var sp = document.getElementById("segScrollPane");
          if (sp) sp.scrollTop = 0;
          renderAll();
        };
        tabsEl.appendChild(b);
      });
    }
  }

  function renderCards() {
    var scrollPane = document.getElementById("segScrollPane");
    var savedTop = scrollPane ? scrollPane.scrollTop : 0;

    var container = document.getElementById("segCardsContainer");
    if (!container) return;
    container.innerHTML = "";

    var indices = visibleIndices();
    if (indices.length === 0) {
      var emptyMsg = state.segments.length === 0
        ? 'No segments yet — click <strong>+ Add Segment at Current Time</strong> while playing the video above, or click <strong>✨ Propose Matches with Gemini</strong> to generate candidate detections.'
        : "No segments match this filter.";
      container.innerHTML = '<div style="background:#fff;border:1px dashed #cbd5e1;border-radius:9px;padding:18px;text-align:center;color:#475569;">' + emptyMsg + "</div>";
      return;
    }

    var usedInfo = collectUsedInClip();

    indices.forEach(function(idx) {
      var seg = state.segments[idx];
      var card = document.createElement("div");
      card.className = "seg-card" + (state.selectedIdx === idx ? " is-selected" : "");
      card.setAttribute("data-idx", idx);
      card.setAttribute("data-decision", seg.decision);
      card.addEventListener("click", function(ev) {
        var t = (ev.target && ev.target.tagName || "").toLowerCase();
        if (t === "button" || t === "input" || t === "select" || t === "option" || t === "textarea") return;
        selectSegment(idx, false, false);
      });

      var top = document.createElement("div");
      top.className = "seg-card__top";

      var leftGroup = document.createElement("div");
      leftGroup.style.display = "flex";
      leftGroup.style.alignItems = "center";
      leftGroup.style.gap = "7px";
      leftGroup.style.flexWrap = "wrap";

      var playBtn = document.createElement("button");
      playBtn.type = "button";
      playBtn.className = "seg-card__play";
      playBtn.textContent = "▶ " + seg.start_time + " – " + seg.end_time;
      playBtn.onclick = function() { selectSegment(idx, true, false); };
      leftGroup.appendChild(playBtn);

      if (seg.origin === "existing") {
        var bEx = document.createElement("span");
        bEx.className = "seg-badge seg-badge--existing";
        bEx.textContent = "Existing";
        leftGroup.appendChild(bEx);
      } else if (seg.category === "spotlight") {
        var bSp = document.createElement("span");
        bSp.className = "seg-badge seg-badge--spotlight";
        bSp.textContent = "Spotlight";
        leftGroup.appendChild(bSp);
      }

      var bDec = document.createElement("span");
      bDec.className = "seg-badge seg-badge--" + seg.decision;
      bDec.textContent = seg.decision === "pending" ? "Needs Verification" : seg.decision;
      leftGroup.appendChild(bDec);

      var decBtns = document.createElement("div");
      decBtns.className = "seg-decision-btns";

      var btnApp = document.createElement("button");
      btnApp.type = "button";
      btnApp.className = "seg-btn-approve" + (seg.decision === "approved" ? " is-on" : "");
      btnApp.textContent = seg.decision === "approved" ? "✓ Approved" : "✓ Approve";
      btnApp.title = seg.decision === "approved" ? "Click to return to Needs Verification" : "Approve segment";
      btnApp.onclick = function() {
        var next = seg.decision === "approved" ? "pending" : "approved";
        selectSegment(idx, false, false);
        setSegmentDecision(idx, next);
      };

      var btnRej = document.createElement("button");
      btnRej.type = "button";
      btnRej.className = "seg-btn-reject" + (seg.decision === "rejected" ? " is-on" : "");
      btnRej.textContent = seg.decision === "rejected" ? "✕ Rejected" : "✕ Reject";
      btnRej.title = seg.decision === "rejected" ? "Click to unreject (return to Needs Verification)" : "Reject segment";
      btnRej.onclick = function() {
        var next = seg.decision === "rejected" ? "pending" : "rejected";
        selectSegment(idx, false, false);
        setSegmentDecision(idx, next);
      };

      decBtns.appendChild(btnApp);
      decBtns.appendChild(btnRej);
      if (seg.decision !== "pending") {
        var btnReset = document.createElement("button");
        btnReset.type = "button";
        btnReset.textContent = "↺ Reset";
        btnReset.title = "Return segment to Needs Verification";
        btnReset.onclick = function() {
          selectSegment(idx, false, false);
          setSegmentDecision(idx, "pending");
        };
        decBtns.appendChild(btnReset);
      }

      top.appendChild(leftGroup);
      top.appendChild(decBtns);
      card.appendChild(top);

      if (seg.evidence || seg.visual_cue) {
        var evDiv = document.createElement("div");
        evDiv.className = "seg-card__evidence";
        evDiv.textContent = (seg.visual_cue ? seg.visual_cue + " — " : "") + (seg.evidence || "");
        card.appendChild(evDiv);
      }

      var inputsRow = document.createElement("div");
      inputsRow.className = "seg-card__inputs";

      function makeInputCol(lbl, val, onChangeVal) {
        var w = document.createElement("div");
        var l = document.createElement("label");
        l.className = "seg-field-label";
        l.textContent = lbl;
        var inp = document.createElement("input");
        inp.type = "text";
        inp.value = val || "";
        inp.onfocus = function() { selectSegment(idx, false, false); };
        inp.onchange = function() { onChangeVal(inp.value.trim()); };
        w.appendChild(l);
        w.appendChild(inp);
        return w;
      }

      inputsRow.appendChild(makeInputCol("Segment ID (#deep-link)", seg.id, function(v) {
        seg.id = slugify(v, "_") || seg.id;
        seg._idAuto = false;
        saveLocalDraft();
        renderAll();
        selectSegment(idx, false, false);
      }));
      inputsRow.appendChild(makeInputCol("Start (M:SS)", seg.start_time, function(v) {
        seg.start_time = formatMMSS(parseSec(v));
        saveLocalDraft();
        renderAll();
        selectSegment(idx, true, false);
      }));
      inputsRow.appendChild(makeInputCol("End (M:SS)", seg.end_time, function(v) {
        seg.end_time = formatMMSS(parseSec(v));
        saveLocalDraft();
        renderAll();
        selectSegment(idx, false, false);
      }));
      card.appendChild(inputsRow);

      var descWrap = document.createElement("div");
      descWrap.style.marginTop = "6px";
      var descLbl = document.createElement("label");
      descLbl.className = "seg-field-label";
      descLbl.textContent = "Description (optional)";
      var descInp = document.createElement("input");
      descInp.type = "text";
      descInp.placeholder = "Optional note for this segment…";
      descInp.value = seg.description || "";
      descInp.onfocus = function() { selectSegment(idx, false, false); };
      descInp.oninput = function() {
        seg.description = descInp.value;
        saveLocalDraft();
      };
      descInp.onchange = function() {
        seg.description = descInp.value.trim();
        descInp.value = seg.description;
        saveLocalDraft();
      };
      descWrap.appendChild(descLbl);
      descWrap.appendChild(descInp);
      card.appendChild(descWrap);

      var tagsWrap = document.createElement("div");
      tagsWrap.className = "seg-tags-area";
      var segKeys = ["people", "aerials", "jazz", "routines", "historical_clips", "events"];
      tagsWrap.appendChild(renderTagChips(seg, segKeys, renderAll));

      var reuseBar = renderReusableClipPeopleBar(seg, idx, usedInfo);
      if (reuseBar) tagsWrap.appendChild(reuseBar);

      if (seg.candidate_options && seg.candidate_options.length > 0) {
        var qc = document.createElement("div");
        qc.className = "seg-quick-row";
        qc.innerHTML = "<span>Quick assign:</span>";
        seg.candidate_options.forEach(function(opt) {
          var optObj = typeof opt === "string"
            ? { label: opt, items: opt.split(/\s*(?:&|and)\s*/i).filter(Boolean).map(function(nm) { return { collection: seg.category === "spotlight" ? "people" : "aerials", title: nm.trim() }; }) }
            : opt;
          if (!optObj || !optObj.label) return;
          var qb = document.createElement("button");
          qb.type = "button";
          qb.className = "seg-quick-cand-btn";
          qb.textContent = "+ " + optObj.label;
          qb.onclick = function() {
            (optObj.items || []).forEach(function(it) {
              var rid = ensureTagExistsOrStub(it.collection || "people", it.id || it.title, it.title);
              if (rid) {
                if (!seg[it.collection || "people"]) seg[it.collection || "people"] = [];
                if (seg[it.collection || "people"].indexOf(rid) === -1) seg[it.collection || "people"].push(rid);
              }
            });
            if (seg._idAuto) seg.id = suggestSegmentId(seg);
            saveLocalDraft();
            renderAll();
            selectSegment(idx, false, false);
          };
          qc.appendChild(qb);
        });
        tagsWrap.appendChild(qc);
      }

      tagsWrap.appendChild(createTagAdderWidget(seg, renderAll));
      card.appendChild(tagsWrap);
      container.appendChild(card);
    });

    if (scrollPane) scrollPane.scrollTop = savedTop;
  }

  function renderAll() {
    renderStatsAndTabs();
    renderCards();
  }

  function showSegBanner(msg, kind) {
    var b = document.getElementById("segStatusBanner");
    if (!b) return;
    b.hidden = false;
    b.className = "seg-banner seg-banner--" + (kind || "info");
    b.textContent = msg;
  }

  // ---------------- Payload Construction & YAML Preview ----------------
  function buildSegmentsPayload() {
    var ctEl = document.getElementById("segGlobalClipType");
    var evEl = document.getElementById("segGlobalEvent");
    if (ctEl) state.globalMeta.clip_type = ctEl.value.trim() || "";
    if (evEl) {
      var evVal = evEl.value.trim();
      state.globalMeta.event = evVal ? ensureTagExistsOrStub("events", evVal, evVal) : "";
    }

    var approvedNew = state.segments.filter(function(s) {
      return s.decision === "approved" && s.origin !== "existing";
    });
    var approvedExisting = state.segments.filter(function(s) {
      return s.decision === "approved" && s.origin === "existing";
    });
    var rejectedExistingIds = state.segments
      .filter(function(s) { return s.origin === "existing" && s.decision === "rejected"; })
      .map(function(s) { return s.orig_id || s.id; });

    // Keep segment IDs permanently stable in the order found/identified
    var allApproved = approvedExisting.concat(approvedNew);
    var assignedIds = {};
    var serializedSegments = allApproved.map(function(s) {
      var finalId = s.id || "segment";
      if (assignedIds[finalId]) {
        var base = finalId.replace(/_\d+$/, "") || "segment";
        var seq = 2;
        while (assignedIds[base + "_" + seq]) seq++;
        finalId = base + "_" + seq;
      }
      assignedIds[finalId] = true;
      var out = {
        id: finalId,
        start_time: s.start_time,
        end_time: s.end_time
      };
      var descTrimmed = String(s.description || "").trim();
      if (descTrimmed) {
        out.description = descTrimmed;
      } else if (s.origin === "existing" && s.description !== undefined) {
        out.description = "";
      }
      ["people", "aerials", "jazz", "routines", "historical_clips", "events"].forEach(function(k) {
        if (s[k] && s[k].length > 0) out[k] = s[k].slice();
      });
      return out;
    });

    // Prune unreferenced newStubs
    var referenced = {};
    COLLECTIONS.forEach(function(c) { referenced[c.key] = {}; });
    if (state.globalMeta.event) referenced.events[state.globalMeta.event] = true;
    ["people", "routines", "jazz", "aerials", "historical_clips"].forEach(function(k) {
      (state.globalMeta[k] || []).forEach(function(v) { referenced[k][v] = true; });
    });
    serializedSegments.forEach(function(seg) {
      ["people", "aerials", "jazz", "routines", "historical_clips", "events"].forEach(function(k) {
        (seg[k] || []).forEach(function(v) { referenced[k][v] = true; });
      });
    });

    var usedStubs = state.newStubs.filter(function(st) {
      return !!(referenced[st.collection] && referenced[st.collection][st.id]);
    });

    var globalOut = {};
    if (state.globalMeta.clip_type) globalOut.clip_type = state.globalMeta.clip_type;
    if (state.globalMeta.event) globalOut.event = state.globalMeta.event;
    ["people", "routines", "jazz", "aerials", "historical_clips"].forEach(function(k) {
      if (state.globalMeta[k] && state.globalMeta[k].length > 0) {
        globalOut[k] = state.globalMeta[k].slice();
      }
    });

    return {
      global: globalOut,
      replace_global_tags: state.mode === "existing",
      replace_existing_segments: true,
      rejected_existing_ids: rejectedExistingIds,
      segments: serializedSegments,
      new_stubs: usedStubs
    };
  }

  function renderYamlPreviewString(payload) {
    var lines = ["# Proposed Clip Segments & Cross-References"];
    if (state.clipId) lines.push("# File: _clips/" + state.clipId + ".md");
    if (state.youtubeId) lines.push("youtube_id: " + state.youtubeId);
    if (payload.global.clip_type) lines.push("clip_type: " + payload.global.clip_type);
    if (payload.global.event) lines.push("event: " + payload.global.event);
    ["people", "routines", "jazz", "aerials", "historical_clips"].forEach(function(k) {
      if (payload.global[k] && payload.global[k].length > 0) {
        lines.push(k + ":");
        payload.global[k].forEach(function(v) { lines.push("  - " + v); });
      }
    });
    var sortedSegs = payload.segments.slice().sort(function(a, b) {
      return parseSec(a.start_time) - parseSec(b.start_time);
    });
    if (sortedSegs.length > 0) {
      lines.push("segments:");
      sortedSegs.forEach(function(s) {
        lines.push("  - id: " + s.id);
        lines.push('    start_time: "' + s.start_time + '"');
        lines.push('    end_time: "' + s.end_time + '"');
        ["people", "aerials", "jazz", "routines", "historical_clips", "events"].forEach(function(k) {
          if (s[k] && s[k].length > 0) {
            lines.push("    " + k + ":");
            s[k].forEach(function(v) { lines.push("      - " + v); });
          }
        });
        if (s.description) {
          lines.push("    description: " + JSON.stringify(s.description));
        }
      });
    }
    if (payload.new_stubs && payload.new_stubs.length > 0) {
      lines.push("");
      lines.push("# New Frontmatter-Only Stub Pages (" + payload.new_stubs.length + "):");
      payload.new_stubs.forEach(function(st) {
        lines.push("#   _" + st.collection + "/" + st.id + '.md  (title: "' + st.title + '")');
      });
    }
    return lines.join("\n");
  }

  // ---------------- Google AI Studio Gemini Integration ----------------
  function getStoredGeminiKey() {
    try {
      return window.sessionStorage.getItem(KEY_SESSION_GEMINI) || window.localStorage.getItem(KEY_LOCAL_GEMINI) || "";
    } catch (e) {
      return "";
    }
  }

  function storeGeminiKey(keyVal, rememberLocal) {
    try {
      if (keyVal) window.sessionStorage.setItem(KEY_SESSION_GEMINI, keyVal);
      if (rememberLocal && keyVal) {
        window.localStorage.setItem(KEY_LOCAL_GEMINI, keyVal);
      } else {
        window.localStorage.removeItem(KEY_LOCAL_GEMINI);
      }
    } catch (e) {}
  }

  function forgetGeminiKey() {
    try {
      window.sessionStorage.removeItem(KEY_SESSION_GEMINI);
      window.localStorage.removeItem(KEY_LOCAL_GEMINI);
    } catch (e) {}
  }

  var KEY_QUOTA_CACHE = "lindy_gemini_quota_v1";

  var MODEL_PROFILES = {
    "gemini-4-hydrogen": {
      freeTier: true,
      tierLabel: "Free + Paid Tier",
      strengths: "Best overall balance of visual/audio timing accuracy and speed (~20–40s); handles spotlights, MC audio, and common aerials reliably.",
      weaknesses: "Can occasionally confuse visually similar fast flips (e.g., Frankie vs. Kaye Flip) without slow-mo check."
    },
    "gemini-3.8-flash": {
      freeTier: true,
      tierLabel: "Free + Paid Tier",
      strengths: "Generous Free-tier quota and fast turnaround; strong backup if Hydrogen hits rate limits; solid on showcases and clear spotlight cuts.",
      weaknesses: "Slightly less nuanced than Gemini 4 on crowded jam circles or subtle solo jazz footwork transitions."
    },
    "gemini-3.5-flash-lite": {
      freeTier: true,
      tierLabel: "Free + Paid Tier",
      strengths: "Highest RPM/RPD quota headroom and fastest response (~10–20s); good for quick first-pass spotlight boundaries or tutorials.",
      weaknesses: "Lower visual detail recall — more likely to miss brief 2–3s aerials or misalign rapid phrase-battle switches."
    },
    "gemini-4-argon": {
      freeTier: false,
      tierLabel: "Paid Tier Only",
      strengths: "Stronger visual-temporal reasoning than Hydrogen for matching returning couples by attire across multi-round finals.",
      weaknesses: "0 Free-tier quota (requires Paid billing); slower and higher token cost than Hydrogen."
    },
    "gemini-4-neon": {
      freeTier: false,
      tierLabel: "Paid Tier Only",
      strengths: "Frontier accuracy on dense choreographed showcases, rapid aerial combinations, and MC name synthesis with fast completion.",
      weaknesses: "0 Free-tier quota (requires Paid billing); higher per-clip token cost."
    },
    "gemini-4-carbon": {
      freeTier: false,
      tierLabel: "Paid Tier Only",
      strengths: "Maximum visual & analytical precision for difficult historical footage, complex team routines, and ambiguous multi-couple tracking.",
      weaknesses: "0 Free-tier quota (requires Paid billing); slowest latency (deep thinking tokens) and highest cost."
    }
  };

  var DEFAULT_MODEL_ORDER = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-4-argon",
    "gemini-4-neon",
    "gemini-4-carbon"
  ];

  var PROMPT_PRESET_RULES = {
    competition_spotlights:
      "VIDEO TYPE — GROUP COMPETITION / JAM CIRCLE (SPOTLIGHTS + MOVES):\n" +
      "1. Structure typically includes group warm-ups / all-skates plus individual couple or dancer spotlight rounds.\n" +
      "2. DO NOT tag individual competitors during group warm-ups or all-skates; leave `global.people` empty unless a single person/couple is featured across the entire video.\n" +
      "3. Tag each couple/dancer specifically on their individual spotlight segment(s) (`start_time` to `end_time`).\n" +
      "4. If dancers are named in the title, notes, on-screen text, or MC audio, place them in `segments` (and `new_stubs` if not yet in the catalog). Never guess identities by face alone — record unnamed spotlights in `ambiguous_candidates` (`kind: \"spotlight_people\"`) with a clear `visual_cue` (attire, lead/follow side, bib number, couple order) and `candidate_options` if a finalists list is provided.\n" +
      "5. Also detect unmistakable aerials, solo jazz steps, or signature moves as tight `segments` (even when nested inside a spotlight).",

    showcase_rehearsed:
      "VIDEO TYPE — SHOWCASE / REHEARSED ROUTINE (WHOLE-VIDEO DANCERS + SPECIFIC AERIALS/MOVES):\n" +
      "1. This is a rehearsed showcase, classic/cabaret routine, or performance by the SAME couple, soloist, or team across the entire video.\n" +
      "2. Tag the performing dancer(s) in top-level `global.people` for the whole video (adding `new_stubs` if named in the title/notes/audio and not yet in the catalog), plus `global.clip_type` (`\"performance\"` or `\"routine\"`), `global.event`, and `global.routines` if performing a named routine.\n" +
      "3. DO NOT split the video into redundant dancer-spotlight segments for the main performers since they dance throughout the clip.\n" +
      "4. Focus `segments` on SPECIFIC aerials / air steps, signature solo jazz vernacular steps, or distinct choreography highlights with tight `start_time`–`end_time` windows (typically 3–10s per aerial).\n" +
      "5. If an aerial or move appears at a clear timestamp but its exact catalog name is uncertain, record it in `ambiguous_candidates` (`kind: \"move\"`) with a descriptive `visual_cue` (entry, rotation, landing) and `candidate_options` from the aerials/jazz catalog.",

    classic_routine:
      "VIDEO TYPE — CLASSIC JAZZ / LINDY ROUTINE (SHIM SHAM, BIG APPLE, TRANKY DOO, CALIFORNIA ROUTINE, ETC.):\n" +
      "1. Tag the routine slug in `global.routines`, `global.clip_type: \"routine\"`, `global.event` (if known), and whole-video performer(s) in `global.people` if the same soloist/couple/group performs throughout.\n" +
      "2. Segment distinct vernacular jazz steps, chorus sections, or aerials (such as the aerial sequence in the California Routine) with accurate `start_time`–`end_time` timestamps.\n" +
      "3. Place high-confidence cataloged steps/aerials in `segments`, and uncertain move identifications in `ambiguous_candidates` (`kind: \"move\"`).",

    tutorial_recap:
      "VIDEO TYPE — TUTORIAL / CLASS RECAP (WHOLE-VIDEO INSTRUCTORS + MOVE BREAKDOWNS):\n" +
      "1. Tag the instructor(s) in top-level `global.people` for the whole video, set `global.clip_type` (`\"tutorial\"` or `\"recap\"`), and set `global.event` if applicable.\n" +
      "2. Do not create per-instructor spotlight segments if the same teachers lead the entire clip.\n" +
      "3. Create `segments` for each distinct taught move, variation, technique drill, or full-speed demonstration with music.",

    social_general:
      "VIDEO TYPE — SOCIAL DANCE / HISTORICAL / GENERAL CLIP:\n" +
      "1. Determine whether a single couple/dancer is featured throughout the entire clip (tag in `global.people`) or multiple couples rotate into the frame/jam (tag individual `segments` spotlights).\n" +
      "2. Never guess dancer identities without title, notes, or audio evidence; use `ambiguous_candidates` with attire/position cues when unnamed.\n" +
      "3. Identify unmistakable aerials, solo jazz steps, routines, or historical clip references with tight `start_time`–`end_time` timestamps."
  };

  function inferPromptPresetForClip() {
    var ct = String((state.globalMeta && state.globalMeta.clip_type) || "").toLowerCase();
    var title = String(state.clipTitle || "").toLowerCase();
    if (ct === "tutorial" || ct === "recap" || /\b(tutorial|recap|lesson|workshop|class|breakdown|how to)\b/.test(title)) {
      return "tutorial_recap";
    }
    if (/\b(shim sham|big apple|tranky doo|california routine|jitterbug stroll|mama'?s stew|al\s*&\s*leon|dean collins shim sham|first stops)\b/.test(title) || ct === "routine") {
      return "classic_routine";
    }
    if (ct === "performance" || /\b(showcase|classic|cabaret|choreography|exhibition|demo|performance|feather|team)\b/.test(title)) {
      return "showcase_rehearsed";
    }
    if (ct === "competition" || /\b(prelim|prelims|final|finals|semi|strictly|jack\s*&?\s*jill|j&j|mix\s*&?\s*match|all[\s-]?skate|jam|battle|invitational|open lindy)\b/.test(title)) {
      return "competition_spotlights";
    }
    return "social_general";
  }

  function buildEditablePromptText(presetKey, notesOverride) {
    var pKey = PROMPT_PRESET_RULES[presetKey] ? presetKey : "competition_spotlights";
    var notesVal = notesOverride !== undefined ? notesOverride : (state.pastedDescription || "");
    var existingSegSummary = "";
    var existingApproved = (state.segments || []).filter(function(s) { return s.origin === "existing" && s.decision !== "rejected"; });
    if (existingApproved.length > 0) {
      existingSegSummary = "\nExisting Verified Segments Already Tagged on Clip (avoid duplicating exact ranges unless adding missing people/moves):\n" +
        existingApproved.map(function(s) {
          return "- " + s.id + " (" + s.start_time + "–" + s.end_time + ")";
        }).join("\n") + "\n";
    }

    return (
      "You are analyzing a Lindy Hop / swing dance YouTube video clip for www.lindycollection.com.\n" +
      "Carefully watch the visual frames and listen to the audio track (MC announcements, musical phrases, applause).\n\n" +
      PROMPT_PRESET_RULES[pKey] + "\n\n" +
      "FORMATTING RULES:\n" +
      "- Format every segment `start_time` and `end_time` as 'M:SS' or 'H:MM:SS' with `end_time` strictly greater than `start_time`.\n" +
      "- Match existing site catalog slugs (`id`) whenever a person, aerial, solo jazz move, routine, or event already exists in the catalog; propose `new_stubs` only for clearly named entities missing from the catalog.\n\n" +
      "CLIP CONTEXT:\n" +
      "Title: " + (state.clipTitle || "(untitled)") + "\n" +
      "Channel: " + (state.channelName || "(unknown)") + "\n" +
      (state.globalMeta && state.globalMeta.event ? "Known Event: " + state.globalMeta.event + "\n" : "") +
      "Reviewer Notes / Pasted Description:\n" + (notesVal.trim() || "(none)") +
      existingSegSummary
    );
  }

  function buildPromptSchemaFooter() {
    var compactCatalog = {};
    COLLECTIONS.forEach(function(c) {
      var map = state.catalogByColId[c.key] || {};
      compactCatalog[c.key] = Object.keys(map).map(function(id) {
        return { id: id, title: map[id].title };
      });
    });

    return (
      "EXISTING SITE CATALOG (prefer exact `id` when matching existing topics/people):\n" +
      JSON.stringify(compactCatalog) + "\n\n" +
      "Return ONLY valid JSON with this exact top-level structure:\n" +
      '{\n' +
      '  "video_structure_summary": "Brief structural overview",\n' +
      '  "global": {"clip_type": "competition|performance|routine|social|tutorial|interview|recap|historical|null", "event": "event_id_or_null", "people": [], "routines": [], "jazz": [], "aerials": [], "historical_clips": [], "evidence": ""},\n' +
      '  "segments": [{"id": "descriptive_snake_case_id", "start_time": "2:20", "end_time": "2:40", "people": [], "aerials": [], "jazz": [], "routines": [], "historical_clips": [], "events": [], "evidence": ""}],\n' +
      '  "new_stubs": [{"collection": "people|events|aerials|jazz|routines|historical_clips", "id": "slug", "title": "Display Name"}],\n' +
      '  "ambiguous_candidates": [{"start_time": "2:40", "end_time": "3:01", "kind": "spotlight_people|move", "visual_cue": "", "candidate_options": [], "evidence": ""}]\n' +
      '}'
    );
  }

  function buildBrowserGeminiPrompt() {
    var promptArea = document.getElementById("segGeminiPromptText");
    var userPart = (promptArea && promptArea.value.trim())
      ? promptArea.value.trim()
      : buildEditablePromptText(inferPromptPresetForClip(), state.pastedDescription || "");
    return userPart + "\n\n" + buildPromptSchemaFooter();
  }

  function syncGeminiPromptUi(forceReset) {
    var presetSel = document.getElementById("segGeminiPromptPreset");
    var hintsInp = document.getElementById("segGeminiHints");
    var promptArea = document.getElementById("segGeminiPromptText");
    var editedBadge = document.getElementById("segPromptEditedBadge");
    var footerPre = document.getElementById("segPromptFooterPreview");

    if (footerPre) {
      footerPre.textContent = buildPromptSchemaFooter();
    }
    if (!presetSel || !promptArea) return;

    if (forceReset) {
      state.promptManuallyEdited = false;
      var inferred = inferPromptPresetForClip();
      presetSel.value = inferred;
      state.promptPreset = inferred;
    } else if (!state.promptPreset) {
      var autoPreset = inferPromptPresetForClip();
      presetSel.value = autoPreset;
      state.promptPreset = autoPreset;
    }

    if (!state.promptManuallyEdited) {
      var notes = hintsInp ? hintsInp.value : (state.pastedDescription || "");
      promptArea.value = buildEditablePromptText(presetSel.value, notes);
    }
    if (editedBadge) {
      editedBadge.hidden = !state.promptManuallyEdited;
    }
  }

  // ---------------- Quota Probing & Model Card Selector ----------------
  var availableModelIds = DEFAULT_MODEL_ORDER.slice();

  function getKeyFingerprint(apiKey) {
    if (!apiKey) return "";
    var h = 5381;
    for (var i = 0; i < apiKey.length; i++) {
      h = ((h << 5) + h) ^ apiKey.charCodeAt(i);
    }
    return "k_" + (h >>> 0).toString(16) + "_" + apiKey.length;
  }

  function loadQuotaCacheForKey(apiKey) {
    var fp = getKeyFingerprint(apiKey);
    if (!fp) return { checkedAt: 0, models: {} };
    try {
      var raw = JSON.parse(window.sessionStorage.getItem(KEY_QUOTA_CACHE) || "{}");
      return raw[fp] || { checkedAt: 0, models: {} };
    } catch (e) {
      return { checkedAt: 0, models: {} };
    }
  }

  function saveQuotaCacheForKey(apiKey, entry) {
    var fp = getKeyFingerprint(apiKey);
    if (!fp) return;
    try {
      var raw = JSON.parse(window.sessionStorage.getItem(KEY_QUOTA_CACHE) || "{}");
      raw[fp] = entry;
      window.sessionStorage.setItem(KEY_QUOTA_CACHE, JSON.stringify(raw));
    } catch (e) {}
  }

  function nextMidnightPacificMs() {
    // Approximate next midnight America/Los_Angeles (UTC-8 / UTC-7) -> 08:00 UTC next boundary
    var now = new Date();
    var target = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 8, 0, 0));
    if (target.getTime() <= now.getTime()) {
      target = new Date(target.getTime() + 24 * 3600 * 1000);
    }
    return target.getTime();
  }

  function classifyQuotaFailure(httpStatus, errTxt, retryAfterHeader) {
    var combined = String(errTxt || "");
    var retrySec = 0;
    if (retryAfterHeader && /^\d+$/.test(String(retryAfterHeader).trim())) {
      retrySec = parseInt(String(retryAfterHeader).trim(), 10);
    }
    try {
      var parsed = JSON.parse(combined);
      var errObj = Array.isArray(parsed) ? (parsed[0] && parsed[0].error) : parsed.error;
      if (errObj) {
        combined = (errObj.message || "") + " " + JSON.stringify(errObj.details || []);
        (errObj.details || []).forEach(function(d) {
          if (d && d.retryDelay) {
            var m = String(d.retryDelay).match(/^(\d+(?:\.\d+)?)s$/);
            if (m) retrySec = Math.max(retrySec, Math.ceil(parseFloat(m[1])));
          }
        });
      }
    } catch (e) {}

    if (httpStatus === 403 || httpStatus === 404) {
      return {
        status: "no_quota",
        badge: httpStatus === 404 ? "⊘ Not Available on API" : "⊘ Not Permitted on Key",
        permanentZero: true,
        cooldownUntil: 0
      };
    }
    if (/limit:\s*0\b|"quota_limit_value"\s*:\s*"0"/i.test(combined)) {
      return {
        status: "no_quota",
        badge: "⊘ 0 Quota (Paid Tier Only)",
        permanentZero: true,
        cooldownUntil: 0
      };
    }
    if (/PerDay|RequestsPerDay|TokensPerDay|RPD|8 hours of YouTube|daily/i.test(combined)) {
      return {
        status: "no_quota",
        badge: "⊘ No Daily Quota Left (resets midnight PT)",
        permanentZero: false,
        cooldownUntil: nextMidnightPacificMs()
      };
    }
    var waitS = retrySec > 0 ? retrySec : 60;
    return {
      status: "no_quota",
      badge: "⊘ Rate Limit Reached (retry ~" + waitS + "s)",
      permanentZero: false,
      cooldownUntil: Date.now() + waitS * 1000
    };
  }

  function isModelQuotaBlocked(qInfo) {
    if (!qInfo || qInfo.status !== "no_quota") return false;
    if (qInfo.permanentZero) return true;
    if (qInfo.cooldownUntil && qInfo.cooldownUntil <= Date.now()) return false;
    return true;
  }

  function recordModelUsageTokens(apiKey, modelId, tokensUsed) {
    if (!apiKey || !modelId) return;
    var cache = loadQuotaCacheForKey(apiKey);
    var m = cache.models[modelId] || { status: "ok", badge: "● Quota Available", runs: 0, tokens: 0 };
    m.status = "ok";
    m.runs = (m.runs || 0) + 1;
    m.tokens = (m.tokens || 0) + (Number(tokensUsed) || 0);
    m.badge = "● Quota Available";
    cache.models[modelId] = m;
    saveQuotaCacheForKey(apiKey, cache);
  }

  function recordModelQuotaFailure(apiKey, modelId, httpStatus, errTxt, retryAfterHeader) {
    if (!apiKey || !modelId) return;
    var cache = loadQuotaCacheForKey(apiKey);
    var prev = cache.models[modelId] || {};
    var classified = classifyQuotaFailure(httpStatus, errTxt, retryAfterHeader);
    classified.runs = prev.runs || 0;
    classified.tokens = prev.tokens || 0;
    cache.models[modelId] = classified;
    saveQuotaCacheForKey(apiKey, cache);
    renderGeminiModelCards();
  }

  function syncHiddenModelSelect(selectedModel) {
    var modelSel = document.getElementById("segGeminiModel");
    if (!modelSel) return;
    modelSel.innerHTML = "";
    availableModelIds.forEach(function(nm) {
      var o = document.createElement("option");
      o.value = nm;
      o.textContent = nm;
      modelSel.appendChild(o);
    });
    if (selectedModel && availableModelIds.indexOf(selectedModel) !== -1) {
      modelSel.value = selectedModel;
    }
  }

  function renderGeminiModelCards(checkingMap) {
    var container = document.getElementById("segGeminiModelCards");
    var modelSel = document.getElementById("segGeminiModel");
    var keyInp = document.getElementById("segGeminiApiKey");
    var btnRun = document.getElementById("segBtnRunGemini");
    if (!container || !modelSel) return;

    var apiKey = (keyInp ? keyInp.value : "").trim();
    var cache = loadQuotaCacheForKey(apiKey);
    var currentVal = modelSel.value || "gemini-4-hydrogen";

    // Auto-advance selection if currentVal is blocked by 0/exhausted quota
    if (isModelQuotaBlocked(cache.models[currentVal])) {
      var fallback = availableModelIds.find(function(nm) {
        return !isModelQuotaBlocked(cache.models[nm]);
      });
      if (fallback) {
        currentVal = fallback;
      }
    }
    syncHiddenModelSelect(currentVal);

    container.innerHTML = "";
    var anySelectable = false;

    availableModelIds.forEach(function(nm) {
      var prof = MODEL_PROFILES[nm] || {
        freeTier: true,
        tierLabel: "Gemini Multimodal",
        strengths: "Supports multimodal video + audio understanding on the Interactions API.",
        weaknesses: "Unprofiled model variant; verify timestamp precision during review."
      };
      var qInfo = cache.models[nm];
      var isChecking = !!(checkingMap && checkingMap[nm]);
      var blocked = !isChecking && isModelQuotaBlocked(qInfo);
      if (!blocked) anySelectable = true;

      var card = document.createElement("label");
      card.className = "seg-model-card" +
        (blocked ? " is-no-quota" : "") +
        (!blocked && nm === currentVal ? " is-selected" : "");

      var radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "segGeminiModelChoice";
      radio.value = nm;
      radio.disabled = blocked;
      radio.checked = !blocked && nm === currentVal;
      radio.onchange = function() {
        if (blocked) return;
        modelSel.value = nm;
        renderGeminiModelCards();
      };

      var main = document.createElement("div");
      main.className = "seg-model-card__main";

      var top = document.createElement("div");
      top.className = "seg-model-card__top";

      var nameSpan = document.createElement("span");
      nameSpan.className = "seg-model-card__name";
      nameSpan.textContent = nm + (nm === "gemini-4-hydrogen" ? " ★" : "");

      var badges = document.createElement("span");
      badges.className = "seg-model-card__badges";

      var tierPill = document.createElement("span");
      tierPill.className = "seg-tier-pill " + (prof.freeTier ? "seg-tier-pill--free" : "seg-tier-pill--paid");
      tierPill.textContent = prof.tierLabel;
      badges.appendChild(tierPill);

      var qPill = document.createElement("span");
      if (isChecking) {
        qPill.className = "seg-quota-pill seg-quota-pill--checking";
        qPill.textContent = "Checking quota…";
      } else if (blocked) {
        qPill.className = "seg-quota-pill seg-quota-pill--none";
        var remWait = qInfo.cooldownUntil && !qInfo.permanentZero
          ? Math.max(1, Math.round((qInfo.cooldownUntil - Date.now()) / 1000))
          : 0;
        if (remWait > 0 && remWait < 3600) {
          qPill.textContent = "⊘ Rate Limit (retry ~" + remWait + "s)";
        } else {
          qPill.textContent = qInfo.badge || "⊘ No Quota Left";
        }
      } else if (qInfo && qInfo.status === "ok") {
        qPill.className = "seg-quota-pill seg-quota-pill--ok";
        var usageSuffix = "";
        if (qInfo.runs > 0) {
          var tokFmt = qInfo.tokens >= 1000 ? (qInfo.tokens / 1000).toFixed(1) + "k tok" : qInfo.tokens + " tok";
          usageSuffix = " · " + qInfo.runs + " run" + (qInfo.runs === 1 ? "" : "s") + " (" + tokFmt + " used)";
        }
        qPill.textContent = "● Quota Available" + usageSuffix;
      } else {
        qPill.className = "seg-quota-pill seg-quota-pill--unknown";
        qPill.textContent = apiKey ? "Click Check Quota" : "Enter API key to check";
      }
      badges.appendChild(qPill);

      top.appendChild(nameSpan);
      top.appendChild(badges);

      var notes = document.createElement("div");
      notes.className = "seg-model-card__notes";
      notes.innerHTML =
        "<strong>Strengths:</strong> " + escapeText(prof.strengths) +
        "<br><strong>Weaknesses:</strong> " + escapeText(prof.weaknesses);

      main.appendChild(top);
      main.appendChild(notes);
      card.appendChild(radio);
      card.appendChild(main);
      container.appendChild(card);
    });

    if (btnRun && !state.geminiAbortCtrl) {
      btnRun.disabled = !anySelectable;
    }
  }

  function escapeText(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function extractInteractionText(interaction) {
    if (typeof interaction.output_text === "string" && interaction.output_text.trim()) {
      return interaction.output_text.trim();
    }
    var chunks = [];
    (interaction.steps || []).forEach(function(step) {
      if (step.type === "model_output") {
        (step.content || []).forEach(function(c) {
          if (c.type === "text" && c.text) chunks.push(String(c.text));
        });
      }
    });
    if (chunks.length === 0 && Array.isArray(interaction.outputs)) {
      interaction.outputs.forEach(function(out) {
        if (out && out.type === "text" && out.text) {
          chunks.push(String(out.text));
        } else if (out && Array.isArray(out.content)) {
          out.content.forEach(function(c) {
            if (c && c.type === "text" && c.text) chunks.push(String(c.text));
          });
        }
      });
    }
    return chunks.join("").trim();
  }

  function formatGeminiHttpError(status, errTxt) {
    var msg = "";
    try {
      var parsedErr = JSON.parse(errTxt);
      var errObj = Array.isArray(parsedErr) ? (parsedErr[0] && parsedErr[0].error) : parsedErr.error;
      if (errObj && errObj.message) {
        msg = errObj.message;
      }
    } catch (e) {}
    if (!msg) {
      msg = String(errTxt || "").trim().slice(0, 320);
    }
    return "Gemini API HTTP " + status + (msg ? ": " + msg : "");
  }

  function mergeGeminiAnalysisIntoState(analysis) {
    if (!analysis || typeof analysis !== "object") return 0;

    (analysis.new_stubs || []).forEach(function(st) {
      if (st && st.collection && (st.id || st.title)) {
        ensureTagExistsOrStub(st.collection, st.id || st.title, st.title || st.id);
      }
    });

    var g = analysis.global || {};
    if (g.clip_type && !state.globalMeta.clip_type) state.globalMeta.clip_type = g.clip_type;
    if (g.event && !state.globalMeta.event) {
      state.globalMeta.event = ensureTagExistsOrStub("events", g.event, g.event);
    }
    ["people", "routines", "jazz", "aerials", "historical_clips"].forEach(function(k) {
      (g[k] || []).forEach(function(v) {
        var rid = ensureTagExistsOrStub(k, v, v);
        if (rid && state.globalMeta[k].indexOf(rid) === -1) state.globalMeta[k].push(rid);
      });
    });

    var addedCount = 0;
    (analysis.segments || []).forEach(function(cand, i) {
      if (!cand || cand.start_time === undefined || cand.end_time === undefined) return;
      var stSec = parseSec(cand.start_time);
      var etSec = parseSec(cand.end_time);
      if (etSec <= stSec) etSec = stSec + 3;
      var cat = (cand.people && cand.people.length > 0 && !cand.aerials && !cand.jazz && !cand.routines) ? "spotlight" : "move";
      var segItem = {
        id: slugify(cand.id || ("candidate_" + (i + 1)), "_"),
        _idAuto: true,
        start_time: formatMMSS(stSec),
        end_time: formatMMSS(etSec),
        origin: "candidate",
        category: cat,
        decision: "pending",
        description: "",
        evidence: String(cand.evidence || ""),
        visual_cue: String(cand.visual_cue || ""),
        candidate_options: cand.candidate_options || []
      };
      ["people", "aerials", "jazz", "routines", "historical_clips", "events"].forEach(function(k) {
        if (Array.isArray(cand[k]) && cand[k].length > 0) {
          segItem[k] = cand[k].map(function(v) { return ensureTagExistsOrStub(k, v, v); }).filter(Boolean);
        }
      });
      segItem.id = suggestSegmentId(segItem);
      state.segments.push(segItem);
      addedCount++;
    });

    (analysis.ambiguous_candidates || []).forEach(function(amb, j) {
      if (!amb || amb.start_time === undefined || amb.end_time === undefined) return;
      var stSec = parseSec(amb.start_time);
      var etSec = parseSec(amb.end_time);
      if (etSec <= stSec) etSec = stSec + 5;
      var cat = String(amb.kind || "").indexOf("spotlight") !== -1 ? "spotlight" : "move";
      state.segments.push({
        id: cat + "_" + (state.segments.length + j + 1),
        _idAuto: true,
        start_time: formatMMSS(stSec),
        end_time: formatMMSS(etSec),
        origin: "ambiguous",
        category: cat,
        decision: "pending",
        description: "",
        evidence: String(amb.evidence || amb.question || ""),
        visual_cue: String(amb.visual_cue || ""),
        candidate_options: amb.candidate_options || []
      });
      addedCount++;
    });

    state.segments.sort(function(a, b) { return parseSec(a.start_time) - parseSec(b.start_time); });
    saveLocalDraft();
    renderGlobalPanel();
    renderAll();
    return addedCount;
  }

  var GEMINI_RESPONSE_SCHEMA = {
    type: "object",
    properties: {
      video_structure_summary: { type: "string" },
      global: {
        type: "object",
        properties: {
          clip_type: { type: "string" },
          event: { type: "string" },
          people: { type: "array", items: { type: "string" } },
          routines: { type: "array", items: { type: "string" } },
          jazz: { type: "array", items: { type: "string" } },
          aerials: { type: "array", items: { type: "string" } },
          historical_clips: { type: "array", items: { type: "string" } },
          evidence: { type: "string" }
        }
      },
      segments: {
        type: "array",
        items: {
          type: "object",
          properties: {
            id: { type: "string" },
            start_time: { type: "string" },
            end_time: { type: "string" },
            people: { type: "array", items: { type: "string" } },
            aerials: { type: "array", items: { type: "string" } },
            jazz: { type: "array", items: { type: "string" } },
            routines: { type: "array", items: { type: "string" } },
            historical_clips: { type: "array", items: { type: "string" } },
            events: { type: "array", items: { type: "string" } },
            evidence: { type: "string" }
          },
          required: ["start_time", "end_time"]
        }
      },
      new_stubs: {
        type: "array",
        items: {
          type: "object",
          properties: {
            collection: { type: "string" },
            id: { type: "string" },
            title: { type: "string" }
          },
          required: ["collection", "id", "title"]
        }
      },
      ambiguous_candidates: {
        type: "array",
        items: {
          type: "object",
          properties: {
            start_time: { type: "string" },
            end_time: { type: "string" },
            kind: { type: "string" },
            visual_cue: { type: "string" },
            candidate_options: { type: "array", items: { type: "string" } },
            evidence: { type: "string" }
          },
          required: ["start_time", "end_time"]
        }
      }
    },
    required: ["segments"]
  };

  function parseJsonFromModelText(rawText) {
    var cleaned = String(rawText || "")
      .replace(/^```(?:json)?\s*/i, "")
      .replace(/\s*```$/i, "")
      .trim();
    if (!cleaned) throw new Error("Gemini returned an empty output.");
    try {
      return JSON.parse(cleaned);
    } catch (firstErr) {
      var firstBrace = cleaned.indexOf("{");
      var lastBrace = cleaned.lastIndexOf("}");
      if (firstBrace !== -1 && lastBrace > firstBrace) {
        return JSON.parse(cleaned.slice(firstBrace, lastBrace + 1));
      }
      throw firstErr;
    }
  }

  async function readGeminiInteractionStream(resp, onStageChange, onUsageReport) {
    var contentType = String(resp.headers.get("content-type") || "").toLowerCase();
    if (contentType.indexOf("event-stream") === -1 || !resp.body || !resp.body.getReader) {
      var fullObj = await resp.json();
      if (fullObj && fullObj.usage && fullObj.usage.total_tokens && onUsageReport) {
        onUsageReport(fullObj.usage.total_tokens);
      }
      if (fullObj && (fullObj.status === "failed" || fullObj.status === "cancelled" || fullObj.status === "incomplete" || fullObj.status === "budget_exceeded")) {
        var failDetail = (fullObj.error && fullObj.error.message) ||
          (Array.isArray(fullObj.errors) && fullObj.errors[0] && fullObj.errors[0].message) ||
          fullObj.status;
        throw new Error("Gemini interaction ended with status " + fullObj.status + ": " + failDetail);
      }
      return extractInteractionText(fullObj);
    }

    var reader = resp.body.getReader();
    var decoder = new TextDecoder("utf-8");
    var buffer = "";
    var textChunks = [];
    var totalChars = 0;
    var completedInteraction = null;

    function processSseBlock(block) {
      if (!block.trim()) return;
      var lines = block.split(/\r?\n/);
      var eventName = "";
      var dataLines = [];
      for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (line.indexOf("event:") === 0) {
          eventName = line.slice(6).trim();
        } else if (line.indexOf("data:") === 0) {
          dataLines.push(line.slice(5).trimStart());
        }
      }
      if (!dataLines.length) return;
      var dataStr = dataLines.join("\n").trim();
      if (!dataStr || dataStr === "[DONE]") return;
      var evt;
      try {
        evt = JSON.parse(dataStr);
      } catch (e) {
        return;
      }
      var et = evt.event_type || eventName;
      if (et === "error" || evt.error) {
        var eMsg = (evt.error && evt.error.message) || JSON.stringify(evt.error || evt);
        var eCode = (evt.error && evt.error.code) || "";
        var streamErr = new Error("Gemini stream error: " + eMsg);
        if (eCode === "resource_exhausted" || /quota|RESOURCE_EXHAUSTED|rate.?limit/i.test(eMsg)) {
          streamErr.isQuotaError = true;
          streamErr.rawQuotaPayload = JSON.stringify({ error: evt.error || { message: eMsg } });
        }
        throw streamErr;
      }
      if (et === "step.start" && evt.step) {
        if (evt.step.type === "thought" && onStageChange) {
          onStageChange("Gemini is watching video & reasoning");
        } else if (evt.step.type === "model_output" && onStageChange) {
          onStageChange("Generating segment proposals");
        }
      } else if (et === "step.delta" && evt.delta) {
        if (evt.delta.type === "text" && evt.delta.text) {
          var chunkStr = String(evt.delta.text);
          textChunks.push(chunkStr);
          totalChars += chunkStr.length;
          if (onStageChange) {
            onStageChange("Receiving segment proposals (" + totalChars + " chars)");
          }
        } else if (evt.delta.type === "thought_summary" && onStageChange) {
          onStageChange("Gemini is analyzing video timeline");
        }
      } else if (et === "content.delta" && evt.delta && evt.delta.text) {
        var legacyChunk = String(evt.delta.text);
        textChunks.push(legacyChunk);
        totalChars += legacyChunk.length;
      } else if (et === "interaction.completed" && evt.interaction) {
        completedInteraction = evt.interaction;
        if (evt.interaction.usage && evt.interaction.usage.total_tokens && onUsageReport) {
          onUsageReport(evt.interaction.usage.total_tokens);
        }
        if (evt.interaction.status === "failed") {
          var cErr = (evt.interaction.error && evt.interaction.error.message) || "failed";
          throw new Error("Gemini interaction ended with status failed: " + cErr);
        }
      } else if (et === "interaction.status_update" && evt.status === "failed") {
        var sErr = (evt.error && evt.error.message) || "failed";
        throw new Error("Gemini interaction ended with status failed: " + sErr);
      }
    }

    while (true) {
      var step = await reader.read();
      if (step.done) break;
      buffer += decoder.decode(step.value, { stream: true });
      var parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() || "";
      for (var p = 0; p < parts.length; p++) {
        processSseBlock(parts[p]);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) {
      processSseBlock(buffer);
    }

    var combined = textChunks.join("").trim();
    if (!combined && completedInteraction) {
      combined = extractInteractionText(completedInteraction);
    }
    return combined;
  }

  async function runGeminiAnalysisFromModal() {
    var keyInp = document.getElementById("segGeminiApiKey");
    var remChk = document.getElementById("segGeminiRememberKey");
    var modelSel = document.getElementById("segGeminiModel");
    var hintsInp = document.getElementById("segGeminiHints");
    var statusEl = document.getElementById("segGeminiStatus");
    var btnRun = document.getElementById("segBtnRunGemini");
    var btnCancel = document.getElementById("segBtnCancelGemini");

    var apiKey = (keyInp ? keyInp.value : "").trim();
    if (!apiKey) {
      statusEl.hidden = false;
      statusEl.className = "seg-banner seg-banner--err";
      statusEl.textContent = "Please paste your Google AI Studio API key.";
      return;
    }
    if (!state.youtubeId) {
      statusEl.hidden = false;
      statusEl.className = "seg-banner seg-banner--err";
      statusEl.textContent = "No YouTube video selected.";
      return;
    }

    storeGeminiKey(apiKey, !!(remChk && remChk.checked));
    if (hintsInp && hintsInp.value.trim()) {
      state.pastedDescription = hintsInp.value.trim();
      renderInfoPane();
    }

    var model = (modelSel && modelSel.value) || "gemini-4-hydrogen";
    var ctrl = new AbortController();
    state.geminiAbortCtrl = ctrl;
    btnRun.disabled = true;
    btnCancel.hidden = false;

    var startedAt = Date.now();
    var reportedTokens = 0;
    var currentStageMsg = "Connecting & loading YouTube video in Gemini (" + model + ")";
    function renderProgressNow() {
      var secs = Math.round((Date.now() - startedAt) / 1000);
      statusEl.hidden = false;
      statusEl.className = "seg-banner seg-banner--info";
      statusEl.textContent = currentStageMsg + " (" + secs + "s)…";
    }
    function setStage(msg) {
      currentStageMsg = msg;
      renderProgressNow();
    }
    var progressInterval = setInterval(renderProgressNow, 1000);

    async function executeYoutubeInteraction(useStructuredFormat) {
      var baseUrl = "https://generativelanguage.googleapis.com/v1beta/interactions";
      var reqBody = {
        model: model,
        input: [
          {
            type: "video",
            uri: "https://www.youtube.com/watch?v=" + state.youtubeId
          },
          {
            type: "text",
            text: buildBrowserGeminiPrompt()
          }
        ],
        stream: true
      };
      if (useStructuredFormat) {
        reqBody.response_format = {
          type: "text",
          mime_type: "application/json",
          schema: GEMINI_RESPONSE_SCHEMA
        };
      }

      var resp = await fetch(baseUrl, {
        method: "POST",
        headers: {
          "x-goog-api-key": apiKey,
          "Content-Type": "application/json"
        },
        body: JSON.stringify(reqBody),
        signal: ctrl.signal
      });

      if (!resp.ok) {
        var errTxt = await resp.text();
        if (resp.status === 429 || resp.status === 403 || resp.status === 404) {
          recordModelQuotaFailure(apiKey, model, resp.status, errTxt, resp.headers.get("retry-after"));
        }
        throw new Error(formatGeminiHttpError(resp.status, errTxt));
      }

      return await readGeminiInteractionStream(resp, setStage, function(toks) {
        reportedTokens = toks;
      });
    }

    try {
      renderProgressNow();
      var rawText = "";
      try {
        rawText = await executeYoutubeInteraction(true);
      } catch (firstAttemptErr) {
        var firstMsg = String(firstAttemptErr && firstAttemptErr.message ? firstAttemptErr.message : firstAttemptErr);
        if (firstAttemptErr && firstAttemptErr.isQuotaError) {
          recordModelQuotaFailure(apiKey, model, 429, firstAttemptErr.rawQuotaPayload || firstMsg, "");
          throw firstAttemptErr;
        }
        if (!ctrl.signal.aborted && /problem processing your request|response_format|schema|INVALID_ARGUMENT/i.test(firstMsg) && !/API key|API_KEY|PERMISSION_DENIED|UNAUTHENTICATED|429|quota/i.test(firstMsg)) {
          setStage("Retrying YouTube video analysis in standard JSON mode");
          rawText = await executeYoutubeInteraction(false);
        } else {
          throw firstAttemptErr;
        }
      }

      recordModelUsageTokens(apiKey, model, reportedTokens);
      var parsed = parseJsonFromModelText(rawText);
      var count = mergeGeminiAnalysisIntoState(parsed);

      document.getElementById("segGeminiModal").hidden = true;
      showSegBanner(
        "✨ Gemini (" + model + ") proposed " + count + " candidate segment(s)" +
        (parsed.video_structure_summary ? " (" + parsed.video_structure_summary + ")" : "") +
        " — play each item and click ✓ Approve on verified matches.",
        "ok"
      );
      if (state.segments.length > 0) {
        var fp = state.segments.findIndex(function(s) { return s.decision === "pending"; });
        if (fp >= 0) selectSegment(fp, false, true);
      }
    } catch (err) {
      if (err && err.isQuotaError) {
        recordModelQuotaFailure(apiKey, model, 429, err.rawQuotaPayload || err.message, "");
      }
      var errMsg = String(err && err.message ? err.message : err);
      if (ctrl.signal.aborted || err.name === "AbortError") {
        errMsg = "Cancelled by reviewer.";
      } else if (/NetworkError|Failed to fetch|Load failed/i.test(errMsg)) {
        errMsg += " — Ensure you have hard-refreshed the page (Ctrl+Shift+R) and that no browser privacy/ad-blocker extension is blocking generativelanguage.googleapis.com.";
      }
      statusEl.hidden = false;
      statusEl.className = "seg-banner seg-banner--err";
      statusEl.textContent = errMsg;
    } finally {
      clearInterval(progressInterval);
      state.geminiAbortCtrl = null;
      btnCancel.hidden = true;
      renderGeminiModelCards();
    }
  }

  async function probeSingleModelQuota(apiKey, modelName) {
    try {
      var resp = await fetch("https://generativelanguage.googleapis.com/v1beta/interactions", {
        method: "POST",
        headers: {
          "x-goog-api-key": apiKey,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          model: modelName,
          input: "ok",
          generation_config: { max_output_tokens: 16 },
          store: false
        })
      });
      if (resp.ok) {
        return { status: "ok", badge: "● Quota Available", permanentZero: false, cooldownUntil: 0 };
      }
      var errTxt = await resp.text();
      return classifyQuotaFailure(resp.status, errTxt, resp.headers.get("retry-after"));
    } catch (e) {
      return { status: "unknown", badge: "Check failed", permanentZero: false, cooldownUntil: 0 };
    }
  }

  async function probeModelsAndQuota(forceRefresh) {
    var keyInp = document.getElementById("segGeminiApiKey");
    var statusEl = document.getElementById("segGeminiStatus");
    var btnFetch = document.getElementById("segBtnFetchModels");
    var apiKey = (keyInp ? keyInp.value : "").trim();

    if (!apiKey) {
      renderGeminiModelCards();
      if (forceRefresh) {
        statusEl.hidden = false;
        statusEl.className = "seg-banner seg-banner--err";
        statusEl.textContent = "Enter your Google AI Studio API key first to check available models & quota.";
      }
      return;
    }

    var existingCache = loadQuotaCacheForKey(apiKey);
    var isFresh = existingCache.checkedAt && (Date.now() - existingCache.checkedAt) < 10 * 60 * 1000;
    if (!forceRefresh && isFresh) {
      renderGeminiModelCards();
      return;
    }

    if (btnFetch) btnFetch.disabled = true;
    try {
      var resp = await fetch("https://generativelanguage.googleapis.com/v1beta/models", {
        headers: { "x-goog-api-key": apiKey }
      });
      if (!resp.ok) {
        var listErr = await resp.text();
        throw new Error(formatGeminiHttpError(resp.status, listErr));
      }
      var data = await resp.json();
      var listedSet = {};
      var discovered = DEFAULT_MODEL_ORDER.slice();
      (data.models || []).forEach(function(m) {
        var nm = String(m.name || "").replace(/^models\//, "");
        listedSet[nm] = true;
        if (
          /^gemini-(4|3\.8|3\.6|3\.5)/i.test(nm) &&
          !/embedding|tts|imagen|veo|live|transcribe|image|audio|customtools/i.test(nm) &&
          discovered.indexOf(nm) === -1
        ) {
          discovered.push(nm);
        }
      });
      availableModelIds = discovered;

      var checkingMap = {};
      availableModelIds.forEach(function(nm) { checkingMap[nm] = true; });
      renderGeminiModelCards(checkingMap);

      var probeResults = await Promise.all(
        availableModelIds.map(function(nm) {
          return probeSingleModelQuota(apiKey, nm).then(function(res) {
            return { model: nm, result: res };
          });
        })
      );

      var updatedCache = loadQuotaCacheForKey(apiKey);
      updatedCache.checkedAt = Date.now();
      var okCount = 0;
      probeResults.forEach(function(item) {
        var prevInfo = updatedCache.models[item.model] || {};
        item.result.runs = prevInfo.runs || 0;
        item.result.tokens = prevInfo.tokens || 0;
        updatedCache.models[item.model] = item.result;
        if (!isModelQuotaBlocked(item.result) && item.result.status === "ok") {
          okCount++;
        }
      });
      saveQuotaCacheForKey(apiKey, updatedCache);
      renderGeminiModelCards();

      if (statusEl && (forceRefresh || okCount === 0)) {
        statusEl.hidden = false;
        statusEl.className = okCount > 0 ? "seg-banner seg-banner--ok" : "seg-banner seg-banner--err";
        statusEl.textContent = okCount > 0
          ? "✓ Quota checked: " + okCount + " of " + availableModelIds.length + " models have active quota on this API key (exhausted/paid-only models grayed out)."
          : "⚠️ None of the checked Gemini models have remaining quota on this API key right now.";
      }
    } catch (err) {
      renderGeminiModelCards();
      if (statusEl) {
        statusEl.hidden = false;
        statusEl.className = "seg-banner seg-banner--err";
        statusEl.textContent = "Could not check models/quota (" + (err.message || err) + ").";
      }
    } finally {
      if (btnFetch) btnFetch.disabled = false;
    }
  }

  function refreshAvailableGeminiModels() {
    return probeModelsAndQuota(true);
  }

  // ---------------- Wire Workspace DOM Controls ----------------
  function wireControls() {
    // Player height buttons & drag resize
    wsEl.querySelectorAll(".seg-size-btn[data-player-h]").forEach(function(b) {
      b.onclick = function() { setPlayerHeight(parseInt(b.getAttribute("data-player-h"), 10)); };
    });

    var resizeHandle = document.getElementById("segDockResizeHandle");
    if (resizeHandle) {
      var dragging = false, startY = 0, startH = 215;
      resizeHandle.addEventListener("mousedown", function(ev) {
        ev.preventDefault();
        dragging = true;
        startY = ev.clientY;
        startH = parseFloat(getComputedStyle(wsEl).getPropertyValue("--seg-player-h")) || 215;
      });
      window.addEventListener("mousemove", function(ev) {
        if (dragging) setPlayerHeight(startH + (ev.clientY - startY));
      });
      window.addEventListener("mouseup", function() { dragging = false; });
    }

    var playerBox = document.getElementById("segPlayerBox");
    if (playerBox) {
      playerBox.addEventListener("wheel", function(ev) {
        var sp = document.getElementById("segScrollPane");
        if (sp && ev.deltaY) {
          sp.scrollTop += ev.deltaY;
          ev.preventDefault();
        }
      }, { passive: false });
    }

    document.getElementById("segBtnToggleInfo").onclick = function() {
      var grid = document.getElementById("segDockGrid");
      var collapsed = grid.classList.toggle("is-info-collapsed");
      document.getElementById("segBtnToggleInfo").textContent = collapsed ? "Show Info" : "Hide Info";
    };

    document.getElementById("segBtnFullscreen").onclick = function() {
      var fs = wsEl.classList.toggle("is-fullscreen");
      document.getElementById("segBtnFullscreen").textContent = fs ? "✕ Exit Fullscreen" : "⛶ Fullscreen";
    };

    document.getElementById("segBtnJumpSubmit").onclick = function() {
      wsEl.classList.remove("is-fullscreen");
      document.getElementById("segBtnFullscreen").textContent = "⛶ Fullscreen";
      var target = document.getElementById("contributorName") || document.getElementById("licenseBox");
      if (target) target.scrollIntoView({ behavior: "smooth", block: "center" });
    };

    wsEl.querySelectorAll(".seg-ctx-tab").forEach(function(b) {
      b.onclick = function() {
        var t = b.getAttribute("data-ctx-tab");
        state.activeCtxTab = t;
        wsEl.querySelectorAll(".seg-ctx-tab").forEach(function(x) {
          x.classList.toggle("is-active", x.getAttribute("data-ctx-tab") === t);
        });
        document.getElementById("segCtxPaneInfo").hidden = t !== "info";
        document.getElementById("segCtxPaneGlobal").hidden = t !== "global";
      };
    });

    var descArea = document.getElementById("segPastedDescInput");
    if (descArea) {
      descArea.addEventListener("input", function() {
        state.pastedDescription = descArea.value;
        renderClickableTimestampsFromNotes();
        saveLocalDraft();
      });
    }

    // Transport & Nudge buttons
    document.getElementById("segBtnReplay").onclick = function() {
      var seg = state.segments[state.selectedIdx];
      if (seg) seekAndPlay(parseSec(seg.start_time), true);
    };
    document.getElementById("segBtnPlayPause").onclick = togglePlayPause;
    wsEl.querySelectorAll(".seg-speed-btn[data-rate]").forEach(function(b) {
      b.onclick = function() { setRate(parseFloat(b.getAttribute("data-rate"))); };
    });

    document.getElementById("segBtnSetStartNow").onclick = function() {
      var seg = state.segments[state.selectedIdx];
      if (!seg) return;
      seg.start_time = formatMMSS(Math.floor(getCurrentPlayerTime()));
      saveLocalDraft();
      renderAll();
      selectSegment(state.selectedIdx, false, false);
    };
    document.getElementById("segBtnSetEndNow").onclick = function() {
      var seg = state.segments[state.selectedIdx];
      if (!seg) return;
      seg.end_time = formatMMSS(Math.ceil(getCurrentPlayerTime()));
      saveLocalDraft();
      renderAll();
      selectSegment(state.selectedIdx, false, false);
    };
    wsEl.querySelectorAll("[data-seg-nudge]").forEach(function(btn) {
      btn.onclick = function() {
        var seg = state.segments[state.selectedIdx];
        if (!seg) return;
        var parts = btn.getAttribute("data-seg-nudge").split(":");
        var field = parts[0] === "start" ? "start_time" : "end_time";
        var delta = parseFloat(parts[1]);
        seg[field] = formatMMSS(Math.round(Math.max(0, parseSec(seg[field]) + delta)));
        saveLocalDraft();
        renderAll();
        selectSegment(state.selectedIdx, parts[0] === "start", false);
      };
    });

    document.getElementById("segBtnAddHere").onclick = function() {
      var cur = Math.floor(getCurrentPlayerTime());
      var newSeg = {
        id: "new_segment_" + (state.segments.length + 1),
        _idAuto: true,
        start_time: formatMMSS(Math.max(0, cur - 1)),
        end_time: formatMMSS(cur + 3),
        origin: "candidate",
        category: "move",
        decision: "pending",
        description: "",
        evidence: "Added manually"
      };
      state.segments.push(newSeg);
      state.segments.sort(function(a, b) { return parseSec(a.start_time) - parseSec(b.start_time); });
      var newIdx = state.segments.indexOf(newSeg);
      if (state.activeFilter === "approved" || state.activeFilter === "rejected" || state.activeFilter === "spotlights") {
        state.activeFilter = "all";
      }
      saveLocalDraft();
      renderAll();
      selectSegment(newIdx, false, true);
    };

    document.getElementById("segBtnUndo").onclick = undoLastDecision;

    document.getElementById("segBtnSkipSpotlights").onclick = function() {
      var changes = [];
      state.segments.forEach(function(s, i) {
        if (s.category === "spotlight" && s.decision === "pending") {
          changes.push({ idx: i, prev: s.decision });
          s.decision = "rejected";
        }
      });
      if (changes.length > 0) {
        state.decisionHistory.push({
          changes: changes,
          selectIdx: changes[0].idx,
          label: changes.length + " spotlights"
        });
        updateUndoBtn();
      }
      saveLocalDraft();
      renderAll();
    };

    document.getElementById("segBtnResetDraft").onclick = function() {
      if (!window.confirm("Discard unsaved local segment edits for this clip and reload archive state?")) return;
      clearSavedDraft();
      if (state.mode === "existing" && state.currentClipObj) {
        loadExistingClip(state.currentClipObj, true);
      } else {
        loadNewYoutubeClip(state.youtubeId, state.clipTitle, "", "", true);
      }
    };

    // YAML Preview Modal
    document.getElementById("segBtnPreviewYaml").onclick = function() {
      var payload = buildSegmentsPayload();
      document.getElementById("segYamlContent").textContent = renderYamlPreviewString(payload);
      document.getElementById("segYamlModal").hidden = false;
    };
    document.getElementById("segBtnCloseYaml").onclick = function() {
      document.getElementById("segYamlModal").hidden = true;
    };

    // Gemini Modal
    var keyInputEl = document.getElementById("segGeminiApiKey");
    var presetSelEl = document.getElementById("segGeminiPromptPreset");
    var hintsInpEl = document.getElementById("segGeminiHints");
    var promptTextEl = document.getElementById("segGeminiPromptText");
    var resetPromptBtn = document.getElementById("segBtnResetPrompt");

    if (keyInputEl) {
      keyInputEl.addEventListener("change", function() {
        var val = keyInputEl.value.trim();
        if (val) {
          probeModelsAndQuota(false);
        } else {
          renderGeminiModelCards();
        }
      });
    }

    if (presetSelEl) {
      presetSelEl.addEventListener("change", function() {
        if (state.promptManuallyEdited) {
          var ok = window.confirm("Replace your custom prompt edits with the selected preset?");
          if (!ok) {
            presetSelEl.value = state.promptPreset || inferPromptPresetForClip();
            return;
          }
          state.promptManuallyEdited = false;
        }
        state.promptPreset = presetSelEl.value;
        syncGeminiPromptUi(false);
      });
    }

    if (hintsInpEl) {
      hintsInpEl.addEventListener("input", function() {
        state.pastedDescription = hintsInpEl.value;
        renderInfoPane();
        saveLocalDraft();
        if (!state.promptManuallyEdited) {
          syncGeminiPromptUi(false);
        }
      });
    }

    if (promptTextEl) {
      promptTextEl.addEventListener("input", function() {
        state.promptManuallyEdited = true;
        var badge = document.getElementById("segPromptEditedBadge");
        if (badge) badge.hidden = false;
      });
    }

    if (resetPromptBtn) {
      resetPromptBtn.onclick = function() {
        state.promptManuallyEdited = false;
        if (presetSelEl) state.promptPreset = presetSelEl.value;
        syncGeminiPromptUi(false);
      };
    }

    document.getElementById("segBtnOpenGemini").onclick = function() {
      var keyInp = document.getElementById("segGeminiApiKey");
      var savedKey = getStoredGeminiKey();
      if (keyInp && savedKey && !keyInp.value) keyInp.value = savedKey;
      var remChk = document.getElementById("segGeminiRememberKey");
      try {
        if (remChk) remChk.checked = !!window.localStorage.getItem(KEY_LOCAL_GEMINI);
      } catch (e) {}
      var hintsInp = document.getElementById("segGeminiHints");
      if (hintsInp) {
        hintsInp.value = state.pastedDescription || "";
      }
      syncGeminiPromptUi(false);
      renderGeminiModelCards();
      document.getElementById("segGeminiStatus").hidden = true;
      document.getElementById("segGeminiModal").hidden = false;
      if (keyInp && keyInp.value.trim()) {
        probeModelsAndQuota(false);
      }
    };
    document.getElementById("segBtnCloseGemini").onclick = function() {
      if (state.geminiAbortCtrl) state.geminiAbortCtrl.abort();
      document.getElementById("segGeminiModal").hidden = true;
    };
    document.getElementById("segBtnToggleKeyVis").onclick = function() {
      var inp = document.getElementById("segGeminiApiKey");
      inp.type = inp.type === "password" ? "text" : "password";
    };
    document.getElementById("segBtnForgetKey").onclick = function() {
      forgetGeminiKey();
      document.getElementById("segGeminiApiKey").value = "";
      document.getElementById("segGeminiRememberKey").checked = false;
      renderGeminiModelCards();
      var st = document.getElementById("segGeminiStatus");
      st.hidden = false;
      st.className = "seg-banner seg-banner--info";
      st.textContent = "Cleared saved API key from browser storage.";
    };
    document.getElementById("segBtnFetchModels").onclick = refreshAvailableGeminiModels;
    document.getElementById("segBtnRunGemini").onclick = runGeminiAnalysisFromModal;
    document.getElementById("segBtnCancelGemini").onclick = function() {
      if (state.geminiAbortCtrl) state.geminiAbortCtrl.abort();
    };

    // Keyboard shortcuts when segment workspace is open & focus isn't inside an input
    document.addEventListener("keydown", function(ev) {
      if (!state.isOpen) return;
      var tag = (ev.target && ev.target.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (!document.getElementById("segGeminiModal").hidden || !document.getElementById("segYamlModal").hidden) return;
      var vis = visibleIndices();
      var pos = vis.indexOf(state.selectedIdx);
      if (ev.key === "r" || ev.key === "R") {
        ev.preventDefault();
        document.getElementById("segBtnReplay").click();
      } else if (ev.key === "[") {
        ev.preventDefault();
        document.getElementById("segBtnSetStartNow").click();
      } else if (ev.key === "]") {
        ev.preventDefault();
        document.getElementById("segBtnSetEndNow").click();
      } else if ((ev.ctrlKey || ev.metaKey) && (ev.key === "z" || ev.key === "Z")) {
        ev.preventDefault();
        undoLastDecision();
      } else if (ev.key === "u" || ev.key === "U") {
        ev.preventDefault();
        undoLastDecision();
      } else if (ev.key === "j" || ev.key === "J") {
        ev.preventDefault();
        if (pos + 1 < vis.length) selectSegment(vis[pos + 1], true, true);
      } else if (ev.key === "k" || ev.key === "K") {
        ev.preventDefault();
        if (pos > 0) selectSegment(vis[pos - 1], true, true);
      } else if (ev.key === "a" || ev.key === "A") {
        ev.preventDefault();
        var curA = state.segments[state.selectedIdx];
        if (curA) {
          setSegmentDecision(state.selectedIdx, curA.decision === "approved" ? "pending" : "approved");
          if (curA.decision === "approved" && pos + 1 < vis.length) selectSegment(vis[pos + 1], true, true);
        }
      } else if (ev.key === "x" || ev.key === "X") {
        ev.preventDefault();
        var curX = state.segments[state.selectedIdx];
        if (curX) {
          setSegmentDecision(state.selectedIdx, curX.decision === "rejected" ? "pending" : "rejected");
          if (curX.decision === "rejected" && pos + 1 < vis.length) selectSegment(vis[pos + 1], true, true);
        }
      }
    });
  }

  // ---------------- Public Controller Methods ----------------
  function fetchOembedMetaForWorkspace(ytId) {
    if (!ytId) return;
    var watchUrl = "https://www.youtube.com/watch?v=" + encodeURIComponent(ytId);
    fetch("https://www.youtube.com/oembed?url=" + encodeURIComponent(watchUrl) + "&format=json", { mode: "cors" })
      .then(function(r) { return r.ok ? r.json() : null; })
      .then(function(d) {
        if (d && state.youtubeId === ytId) {
          if (d.author_name) state.channelName = d.author_name;
          if (!state.clipTitle && d.title) state.clipTitle = d.title;
          renderInfoPane();
          if (!state.promptManuallyEdited) syncGeminiPromptUi(false);
        }
      })
      .catch(function() {});
  }

  function setContainerWide(wide) {
    var cont = document.querySelector(".submission-container");
    if (cont) cont.classList.toggle("is-wide-segments", !!wide);
  }

  function loadExistingClip(clipObj, skipSavedDraft) {
    if (!clipObj || !clipObj.yt) return;
    state.currentClipObj = clipObj;
    state.mode = "existing";
    state.clipId = clipObj.id;
    state.youtubeId = clipObj.yt;
    state.clipTitle = clipObj.t || clipObj.id;
    state.clipUrl = clipObj.u || "";
    state.channelName = "";
    state.pastedDescription = "";
    state.promptPreset = "";
    state.promptManuallyEdited = false;
    state.newStubs = [];
    state.decisionHistory = [];
    state.activeFilter = "all";
    updateUndoBtn();

    state.globalMeta = {
      clip_type: clipObj.ct || "",
      event: clipObj.ev || "",
      people: (clipObj.people || []).slice(),
      routines: (clipObj.routines || []).slice(),
      jazz: (clipObj.jazz || []).slice(),
      aerials: (clipObj.aerials || []).slice(),
      historical_clips: (clipObj.historical_clips || []).slice()
    };

    state.segments = (clipObj.segments || []).map(function(ex, idx) {
      var stSec = parseSec(ex.start_time);
      var etSec = parseSec(ex.end_time);
      var sid = String(ex.id || ("existing_" + (idx + 1)));
      var item = {
        id: sid,
        orig_id: sid,
        _idAuto: false,
        start_time: formatMMSS(stSec),
        end_time: formatMMSS(etSec > stSec ? etSec : stSec + 3),
        origin: "existing",
        category: (ex.people && ex.people.length > 0 && !ex.aerials && !ex.jazz && !ex.routines) ? "spotlight" : "move",
        decision: "approved",
        description: String(ex.description || ex.note || ""),
        evidence: "Existing segment in archive"
      };
      ["people", "aerials", "jazz", "routines", "historical_clips", "events"].forEach(function(k) {
        if (ex[k]) item[k] = Array.isArray(ex[k]) ? ex[k].slice() : [String(ex[k])];
      });
      return item;
    });

    rebuildCatalogIndex();
    state.origSnapshotJson = JSON.stringify(buildSegmentsPayload());

    if (!skipSavedDraft) {
      var draft = loadLocalDraftIfAny();
      if (draft && Array.isArray(draft.segments)) {
        state.globalMeta = draft.globalMeta || state.globalMeta;
        state.segments = draft.segments;
        state.newStubs = draft.newStubs || [];
        state.pastedDescription = draft.pastedDescription || "";
        rebuildCatalogIndex();
        var ind = document.getElementById("segSaveIndicator");
        if (ind) ind.textContent = "Restored local draft";
      } else {
        var ind2 = document.getElementById("segSaveIndicator");
        if (ind2) ind2.textContent = "";
      }
    }

    state.isOpen = true;
    wsEl.hidden = false;
    document.getElementById("segStatusBanner").hidden = true;
    setContainerWide(true);
    ensureYtPlayer(state.youtubeId);
    fetchOembedMetaForWorkspace(state.youtubeId);
    renderInfoPane();
    renderGlobalPanel();
    renderAll();
    if (state.segments.length > 0) selectSegment(0, false, false);
  }

  function loadNewYoutubeClip(youtubeId, titleHint, clipTypeHint, eventHint, skipSavedDraft) {
    if (!youtubeId) return;
    state.currentClipObj = null;
    state.mode = "new";
    state.clipId = "";
    state.youtubeId = youtubeId;
    state.clipTitle = titleHint || "";
    state.clipUrl = "";
    state.channelName = "";
    state.pastedDescription = "";
    state.promptPreset = "";
    state.promptManuallyEdited = false;
    state.newStubs = [];
    state.decisionHistory = [];
    state.activeFilter = "all";
    updateUndoBtn();

    state.globalMeta = {
      clip_type: clipTypeHint || "",
      event: eventHint || "",
      people: [],
      routines: [],
      jazz: [],
      aerials: [],
      historical_clips: []
    };
    state.segments = [];
    rebuildCatalogIndex();
    state.origSnapshotJson = JSON.stringify(buildSegmentsPayload());

    if (!skipSavedDraft) {
      var draft = loadLocalDraftIfAny();
      if (draft && Array.isArray(draft.segments)) {
        state.globalMeta = draft.globalMeta || state.globalMeta;
        state.segments = draft.segments;
        state.newStubs = draft.newStubs || [];
        state.pastedDescription = draft.pastedDescription || "";
        rebuildCatalogIndex();
      }
    }

    state.isOpen = true;
    wsEl.hidden = false;
    document.getElementById("segStatusBanner").hidden = true;
    setContainerWide(true);
    ensureYtPlayer(state.youtubeId);
    fetchOembedMetaForWorkspace(state.youtubeId);
    renderInfoPane();
    renderGlobalPanel();
    renderAll();
  }

  function closeWorkspace() {
    state.isOpen = false;
    wsEl.classList.remove("is-fullscreen");
    wsEl.hidden = true;
    setContainerWide(false);
    if (state.ytPlayer && state.ytReady && typeof state.ytPlayer.pauseVideo === "function") {
      try { state.ytPlayer.pauseVideo(); } catch (e) {}
    }
  }

  function hasApprovedChanges() {
    if (!state.isOpen) return false;
    var curJson = JSON.stringify(buildSegmentsPayload());
    return curJson !== state.origSnapshotJson;
  }

  function validateBeforeSubmit(isEditSegmentsMode) {
    if (!state.isOpen) {
      return isEditSegmentsMode
        ? { ok: false, message: "Please select an existing YouTube clip to tag segments on." }
        : { ok: true };
    }
    for (var i = 0; i < state.segments.length; i++) {
      var s = state.segments[i];
      if (s.decision !== "approved") continue;
      var st = parseSec(s.start_time);
      var et = parseSec(s.end_time);
      if (et <= st) {
        return { ok: false, message: 'Segment "' + s.id + '" has End Time (' + s.end_time + ') <= Start Time (' + s.start_time + ').' };
      }
      if (s.origin !== "existing") {
        var hasTag = ["people", "aerials", "jazz", "routines", "historical_clips", "events"].some(function(k) {
          return Array.isArray(s[k]) && s[k].length > 0;
        });
        if (!hasTag) {
          return { ok: false, message: 'Approved segment "' + s.id + '" (' + s.start_time + '–' + s.end_time + ') needs at least one person or topic tag.' };
        }
      }
    }
    if (isEditSegmentsMode && !hasApprovedChanges()) {
      return { ok: false, message: "No approved segment or whole-clip tag changes yet. Add or edit a segment and click ✓ Approve before submitting." };
    }
    var pendingCount = state.segments.filter(function(s) {
      return s.category !== "spotlight" && s.decision === "pending";
    }).length;
    if (pendingCount > 0) {
      var proceed = window.confirm(
        pendingCount + " candidate move detection(s) are still marked 'Needs Verification' and will NOT be included.\n\nProceed with only the ✓ Approved items?"
      );
      if (!proceed) return { ok: false, message: "Review remaining pending detections or mark them ✓ Approve / ✕ Reject." };
    }
    return { ok: true };
  }

  initSiteCatalog();
  wireControls();

  window.LindySegmentEditor = {
    loadExistingClip: loadExistingClip,
    loadNewYoutubeClip: loadNewYoutubeClip,
    closeWorkspace: closeWorkspace,
    isWorkspaceOpen: function() { return state.isOpen; },
    hasApprovedChanges: hasApprovedChanges,
    validateBeforeSubmit: validateBeforeSubmit,
    buildSegmentsPayload: buildSegmentsPayload,
    clearSavedDraft: clearSavedDraft
  };
})();
