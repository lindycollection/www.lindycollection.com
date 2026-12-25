(function() {
  "use strict";

  var COLLECTIONS = [
    { key: "aerials", label: "Aerial", emoji: "🤸", sep: "-" },
    { key: "people", label: "Person", emoji: "🧑", sep: "_" },
    { key: "jazz", label: "Solo Jazz", emoji: "🎷", sep: "_" },
    { key: "routines", label: "Routine", emoji: "👯", sep: "_" },
    { key: "historical_clips", label: "Historical Clip", emoji: "📽️", sep: "_" },
    { key: "songs", label: "Song", emoji: "🎵", sep: "_" },
    { key: "performers", label: "Performer", emoji: "🎺", sep: "_" },
    { key: "events", label: "Event", emoji: "📅", sep: "_" }
  ];
  var ALL_TAG_KEYS = ["people", "aerials", "jazz", "routines", "historical_clips", "songs", "performers", "events"];
  var TOPIC_TAG_KEYS = ["people", "routines", "jazz", "aerials", "historical_clips", "songs", "performers"];
  var LIST_TOPIC_TAG_KEYS = ["people", "routines", "jazz", "aerials", "historical_clips", "performers"];
  var LIST_SEGMENT_TAG_KEYS = ["people", "aerials", "jazz", "routines", "historical_clips", "performers", "events"];
  var BAND_KEYWORD_RE = /\b(?:orchestra|band|combo|choir|chorus|quartet|quintet|sextet|septet|octet|trio|duo|ensemble|syndicate|big\s+band|jazz\s+band|swing\s+band|rhythm\s+boys|campus\s+five|kiddies|all[- ]?stars|syncopators|stompers|rhythmakers|savoy\s+sultans|messengers|collective|society|ramblers|serenaders|playboys)\b/i;

  function inferPerformerCollection(rawName) {
    return BAND_KEYWORD_RE.test(String(rawName || "")) ? "bands" : "people";
  }

  var KEY_SESSION_GEMINI = "lc_gemini_api_key_session";
  var KEY_LOCAL_GEMINI = "lc_gemini_api_key_saved";
  var KEY_QUOTA_CACHE = "lindy_gemini_quota_v1";
  var DRAFT_PREFIX = "lc_seg_draft_v1_";
  var UPPER_ACRONYMS = { ilhc: 1, alhc: 1, ulhs: 1, wnh: 1, dcss: 1, nyc: 1, uk: 1, us: 1 };

  var wsEl = document.getElementById("ytSegmentsWorkspace");
  if (!wsEl) return;

  function emptyGlobalMeta() {
    return { clip_type: "", people: [], routines: [], jazz: [], aerials: [], historical_clips: [], songs: [], performers: [], events: [] };
  }

  function normalizeGlobalMeta(src) {
    var s = src || {};
    var evs = Array.isArray(s.events) ? s.events.filter(Boolean).slice(0, 1) : (s.event ? [s.event] : []);
    var sng = s.song ? [String(s.song)] : (Array.isArray(s.songs) ? s.songs.filter(Boolean).slice(0, 1) : []);
    var perfs = Array.isArray(s.performers)
      ? s.performers.filter(Boolean).map(String)
      : (s.band ? [String(s.band)] : (Array.isArray(s.bands) ? s.bands.filter(Boolean).map(String) : []));
    return {
      clip_type: s.clip_type || "",
      people: (s.people || []).slice(),
      routines: (s.routines || []).slice(),
      jazz: (s.jazz || []).slice(),
      aerials: (s.aerials || []).slice(),
      historical_clips: (s.historical_clips || []).slice(),
      songs: sng,
      performers: perfs,
      events: evs
    };
  }

  var state = {
    mode: "new", // "new" | "existing"
    mediaPlatform: "", // "" | "youtube" | "instagram"
    currentClipObj: null,
    clipId: "",
    youtubeId: "",
    instagramId: "",
    instagramType: "p",
    clipStartTime: "",
    clipEndTime: "",
    clipTitle: "",
    channelName: "",
    clipUrl: "",
    uploadDate: "",
    pastedDescription: "",
    defaultTagCollection: "people",
    autoClipType: false,
    autoEvent: false,
    contextRefPage: null,
    catalog: { people: [], aerials: [], jazz: [], routines: [], historical_clips: [], songs: [], bands: [], performers: [], events: [] },
    catalogByColId: {},
    pageBacklinksByClipId: {},
    pageByNormPath: {},
    clips: [],
    clipById: {},
    clipByNormPath: {},
    clipsByMediaKey: {},
    newStubs: [],
    origSnapshotJson: "",
    globalMeta: emptyGlobalMeta(),
    segments: [],
    selectedIdx: 0,
    activeFilter: "all",
    playbackRate: 1,
    decisionHistory: [],
    ytPlayer: null,
    ytReady: false,
    ytApiRequested: false,
    igEmbedScriptRequested: false,
    pendingVideoId: null,
    pendingStartSec: 0,
    wholeClipPreviewStopSec: null,
    geminiAbortCtrl: null,
    promptPreset: "",
    promptManuallyEdited: false
  };

  var hideFormAlert = function() {};
  var fetchReqCounter = 0;
  var lastProcessedSignature = "";

  // ---------------- Shared String, Slug & Time Utilities ----------------
  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function slugify(str, sep, maxLen) {
    var s = sep || "_";
    var out = String(str || "")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/['\u2019]/g, "")
      .replace(/&/g, maxLen ? " " : " and ")
      .replace(/[^a-z0-9]+/g, s)
      .replace(new RegExp("\\" + s + "+", "g"), s)
      .replace(new RegExp("^\\" + s + "|\\" + s + "$", "g"), "");
    if (maxLen && out.length > maxLen) {
      var cut = out.slice(0, maxLen);
      var lastSep = cut.lastIndexOf(s);
      out = (lastSep >= Math.floor(maxLen * 0.55) ? cut.slice(0, lastSep) : cut)
        .replace(new RegExp("\\" + s + "+$", "g"), "");
    }
    return out;
  }

  function normalizeLookupPath(raw) {
    if (!raw) return "";
    var s = String(raw).trim();
    try {
      if (s.indexOf("://") !== -1) s = new URL(s).pathname;
    } catch (e) {}
    s = s.split("?")[0].split("#")[0].trim().replace(/^\/+|\/+$/g, "");
    if (s.slice(-5) === ".html") s = s.slice(0, -5);
    else if (s.slice(-3) === ".md") s = s.slice(0, -3);
    return s.replace(/^\/+|\/+$/g, "").toLowerCase();
  }

  function formatDisplayTitle(rawTitle, col) {
    var title = String(rawTitle || "").trim();
    if (!title) return "";
    if (!/[A-Z]/.test(title)) {
      var minorWords = { of: 1, the: 1, and: 1, in: 1, at: 1, to: 1, a: 1, an: 1 };
      title = title.split(/[\s_-]+/).filter(Boolean).map(function(w, idx) {
        var low = w.toLowerCase();
        if (col === "events" && UPPER_ACRONYMS[low]) return low.toUpperCase();
        if (idx > 0 && minorWords[low] && col !== "people") return low;
        return low.charAt(0).toUpperCase() + low.slice(1);
      }).join(" ");
    }
    return title;
  }

  function parseTimeStrict(raw) {
    if (raw === null || raw === undefined) return null;
    if (typeof raw === "number") return isNaN(raw) ? NaN : Math.max(0, raw);
    var s = String(raw).trim().toLowerCase();
    if (!s) return null;
    if (/^\d+(\.\d+)?s?$/.test(s)) return parseFloat(s);
    if (s.indexOf(":") !== -1) {
      var parts = s.split(":");
      if ((parts.length !== 2 && parts.length !== 3) || parts.some(function(p, i) {
        return i < parts.length - 1 ? !/^\d+$/.test(p) : !/^\d+(\.\d+)?$/.test(p);
      })) return NaN;
      return parts.length === 2
        ? parseInt(parts[0], 10) * 60 + parseFloat(parts[1])
        : parseInt(parts[0], 10) * 3600 + parseInt(parts[1], 10) * 60 + parseFloat(parts[2]);
    }
    var hms = s.match(/^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?$/);
    if (hms && (hms[1] || hms[2] || hms[3])) {
      return (parseInt(hms[1] || "0", 10) * 3600) +
             (parseInt(hms[2] || "0", 10) * 60) +
             parseInt(hms[3] || "0", 10);
    }
    return NaN;
  }

  function parseSec(val) {
    var n = parseTimeStrict(val);
    return (n !== null && !isNaN(n)) ? Math.max(0, n) : 0;
  }

  function formatMMSS(sec) {
    var total = Math.max(0, Math.round(Number(sec) || 0));
    var hrs = Math.floor(total / 3600);
    var mins = Math.floor((total % 3600) / 60);
    var secs = total % 60;
    var ss = secs < 10 ? "0" + secs : "" + secs;
    if (hrs > 0) return hrs + ":" + (mins < 10 ? "0" + mins : mins) + ":" + ss;
    return mins + ":" + ss;
  }

  function parseMediaInput(raw) {
    var trimmed = String(raw || "").trim();
    var empty = { platform: null, videoId: null, instagramId: null, instagramType: null, authorHint: "", startSec: null, endSec: null, unsupportedReason: "" };
    if (!trimmed) return empty;

    if (/(?:^|\/\/|(?:www\.|m\.))(?:instagram\.com|instagr\.am)\//i.test(trimmed)) {
      var pathname = "";
      try {
        pathname = new URL(/^[a-z]+:\/\//i.test(trimmed) ? trimmed : "https://" + trimmed).pathname || "";
      } catch (e) {
        pathname = trimmed.split("?")[0].split("#")[0].replace(/^(?:[a-z]+:\/\/)?[^/]+/i, "");
      }
      if (/\/stories\//i.test(pathname)) {
        return Object.assign({}, empty, { unsupportedReason: "Instagram Stories expire after 24 hours and cannot be embedded. Please provide a public Instagram Post or Reel URL." });
      }
      if (/\/share\//i.test(pathname)) {
        return Object.assign({}, empty, { unsupportedReason: "This is an Instagram /share/ redirect link. Please open it in your browser and copy the resolved instagram.com/reel/... or /p/... URL." });
      }
      var igMatch = pathname.match(/^\/(?:([A-Za-z0-9._]+)\/)?(p|reel|reels|tv)\/([A-Za-z0-9_-]+)(?:\/|$)/i);
      if (!igMatch) return empty;
      var rawUser = igMatch[1] || "";
      var reserved = { p: 1, reel: 1, reels: 1, tv: 1, explore: 1, stories: 1, share: 1 };
      var igType = igMatch[2].toLowerCase() === "reels" ? "reel" : igMatch[2].toLowerCase();
      return Object.assign({}, empty, {
        platform: "instagram",
        instagramId: igMatch[3],
        instagramType: igType,
        authorHint: (rawUser && !reserved[rawUser.toLowerCase()]) ? rawUser : ""
      });
    }

    if (/^[A-Za-z0-9_-]{11}$/.test(trimmed)) {
      return Object.assign({}, empty, { platform: "youtube", videoId: trimmed });
    }

    var idPatterns = [
      /(?:youtu\.be\/)([A-Za-z0-9_-]{11})(?:[?&#/]|$)/,
      /(?:youtube(?:-nocookie)?\.com\/(?:embed|shorts|live|v)\/)([A-Za-z0-9_-]{11})(?:[?&#/]|$)/,
      /[?&]v=([A-Za-z0-9_-]{11})(?:[&#]|$)/
    ];
    var videoId = null;
    for (var i = 0; i < idPatterns.length; i++) {
      var m = trimmed.match(idPatterns[i]);
      if (m) { videoId = m[1]; break; }
    }
    if (!videoId) return empty;

    var startSec = null, endSec = null;
    try {
      var u = new URL(/^[a-z]+:\/\//i.test(trimmed) ? trimmed : "https://" + trimmed);
      var tVal = u.searchParams.get("t") || u.searchParams.get("start") || u.searchParams.get("time_continue");
      var eVal = u.searchParams.get("end");
      if (tVal) { var pt = parseTimeStrict(tVal); if (!isNaN(pt) && pt > 0) startSec = Math.floor(pt); }
      if (eVal) { var pe = parseTimeStrict(eVal); if (!isNaN(pe) && pe > 0) endSec = Math.floor(pe); }
      if (startSec === null && u.hash) {
        var hm = u.hash.match(/(?:^|[?&#])t=([0-9hms:]+)/i);
        if (hm) { var ph = parseTimeStrict(hm[1]); if (!isNaN(ph) && ph > 0) startSec = Math.floor(ph); }
      }
    } catch (e) {
      var fb = trimmed.match(/[?&#](?:t|start)=([0-9hms:]+)/i);
      if (fb) { var pf = parseTimeStrict(fb[1]); if (!isNaN(pf) && pf > 0) startSec = Math.floor(pf); }
    }
    return Object.assign({}, empty, { platform: "youtube", videoId: videoId, startSec: startSec, endSec: endSec });
  }

  // ---------------- Single Site Catalog & Lookup Index ----------------
  function initSiteCatalog() {
    var el = document.getElementById("siteCatalogData");
    if (!el) return;
    try {
      var raw = JSON.parse(el.textContent || "{}");
      COLLECTIONS.forEach(function(c) { state.catalog[c.key] = []; });
      state.catalog.bands = [];
      state.pageBacklinksByClipId = {};
      state.pageByNormPath = {};
      state.clipById = {};
      state.clipByNormPath = {};
      state.clipsByMediaKey = {};

      var cmpTitle = function(a, b) {
        return String(a.t || a.title || "").localeCompare(String(b.t || b.title || ""), undefined, { sensitivity: "base", numeric: true });
      };

      (raw.pages || []).forEach(function(p) {
        var colKey = p.c === "historical_figures" ? "people" : p.c;
        if (!state.catalog[colKey]) return;
        var idVal = p.c === "events" && p.eid ? p.eid : p.s;
        var isHist = p.c === "historical_figures";
        state.catalog[colKey].push({ id: idVal, title: p.t || idVal, url: p.u || "", historical_figure: isHist });

        var norm = normalizeLookupPath(p.u);
        if (norm) state.pageByNormPath[norm] = p;
        if (p.s) {
          var stemLow = String(p.s).toLowerCase();
          if (!state.pageByNormPath[stemLow]) state.pageByNormPath[stemLow] = p;
          if (p.c === "jazz") state.pageByNormPath["solo_jazz/" + stemLow] = p;
          if (p.c === "historical_figures" || p.c === "people") {
            state.pageByNormPath["figures/" + stemLow] = p;
            state.pageByNormPath["historical_figures/" + stemLow] = p;
            state.pageByNormPath["people/" + stemLow] = p;
          }
        }

        if (Array.isArray(p.clips) && p.clips.length > 0) {
          var colDef = COLLECTIONS.find(function(c) { return c.key === colKey; });
          var emoji = isHist ? "👤" : (colDef ? colDef.emoji : "📄");
          p.clips.forEach(function(rawCid) {
            var baseCid = String(rawCid || "").split("#")[0].trim().toLowerCase();
            if (!baseCid) return;
            if (!state.pageBacklinksByClipId[baseCid]) state.pageBacklinksByClipId[baseCid] = [];
            state.pageBacklinksByClipId[baseCid].push({ col: colKey, id: idVal, title: p.t || idVal, emoji: emoji, url: p.u || "" });
          });
        }
      });

      state.catalog.events.sort(function(a, b) {
        var yrA = parseInt((String(a.id || "").match(/(19\d\d|20\d\d)/) || [])[1] || "0", 10);
        var yrB = parseInt((String(b.id || "").match(/(19\d\d|20\d\d)/) || [])[1] || "0", 10);
        return yrB !== yrA ? yrB - yrA : cmpTitle(a, b);
      });

      state.clips = (raw.clips || []).slice().sort(cmpTitle);
      state.clips.forEach(function(c) {
        var idLow = String(c.id || "").toLowerCase();
        if (idLow) state.clipById[idLow] = c;
        var norm = normalizeLookupPath(c.u);
        if (norm) state.clipByNormPath[norm] = c;
        var mKey = c.yt ? ("youtube:" + c.yt) : (c.ig ? ("instagram:" + c.ig) : "");
        if (mKey) {
          if (!state.clipsByMediaKey[mKey]) state.clipsByMediaKey[mKey] = [];
          state.clipsByMediaKey[mKey].push(c);
        }
      });
    } catch (err) {
      console.warn("Could not parse siteCatalogData:", err);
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
    state.catalogByColId.bands = {};
    (state.catalog.bands || []).forEach(function(item) {
      state.catalogByColId.bands[item.id] = item;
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
    // Populate unified performers index from union of bands + people
    state.catalogByColId.performers = {};
    ["bands", "people"].forEach(function(pCol) {
      var cmap = state.catalogByColId[pCol] || {};
      Object.keys(cmap).forEach(function(pid) {
        var base = cmap[pid];
        state.catalogByColId.performers[pid] = {
          id: base.id,
          title: base.title,
          url: base.url || "",
          isNewStub: !!base.isNewStub,
          historical_figure: !!base.historical_figure,
          performerCol: pCol
        };
      });
    });
  }

  function getItemTitle(col, id) {
    var info = (state.catalogByColId[col] || {})[id];
    return (info && info.title) ? info.title : id;
  }

  function ensureTagExistsOrStub(col, rawIdOrTitle, explicitTitle) {
    var normCol = col;
    if (normCol === "performers" || normCol === "bands") {
      var pMap = state.catalogByColId.performers || {};
      if (pMap[rawIdOrTitle]) return rawIdOrTitle;
      var pNorm = String(rawIdOrTitle || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
      if (!pNorm) return "";
      for (var pk in pMap) {
        if (pk.toLowerCase().replace(/[^a-z0-9]+/g, "") === pNorm) return pk;
        if (String(pMap[pk].title || "").toLowerCase().replace(/[^a-z0-9]+/g, "") === pNorm) return pk;
      }
      var pCleanId = slugify(rawIdOrTitle, "_");
      if (!pCleanId) return "";
      if (pMap[pCleanId]) return pCleanId;
      var targetStubCol = normCol === "bands" ? "bands" : inferPerformerCollection(explicitTitle || rawIdOrTitle);
      var pTitle = formatDisplayTitle(explicitTitle || rawIdOrTitle, targetStubCol);
      if (!state.newStubs.some(function(st) { return (st.collection === "bands" || st.collection === "people") && st.id === pCleanId; })) {
        state.newStubs.push({
          collection: targetStubCol,
          id: pCleanId,
          title: pTitle,
          historical_figure: false,
          categories: targetStubCol === "people" ? ["musician"] : []
        });
      }
      rebuildCatalogIndex();
      return pCleanId;
    }
    var map = state.catalogByColId[normCol] || {};
    if (map[rawIdOrTitle]) return rawIdOrTitle;
    var norm = String(rawIdOrTitle || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
    if (!norm) return "";
    for (var k in map) {
      if (k.toLowerCase().replace(/[^a-z0-9]+/g, "") === norm) return k;
      if (String(map[k].title || "").toLowerCase().replace(/[^a-z0-9]+/g, "") === norm) return k;
    }
    var colMeta = COLLECTIONS.find(function(c) { return c.key === normCol; }) || { sep: "_" };
    var cleanId = slugify(rawIdOrTitle, colMeta.sep);
    if (!cleanId) return "";
    if (map[cleanId]) return cleanId;
    var title = formatDisplayTitle(explicitTitle || rawIdOrTitle, normCol);
    if (!state.newStubs.some(function(st) { return st.collection === normCol && st.id === cleanId; })) {
      state.newStubs.push({ collection: normCol, id: cleanId, title: title, historical_figure: false, categories: [] });
    }
    rebuildCatalogIndex();
    return cleanId;
  }

  // ---------------- Source Form Autofill & Clip ID Helpers ----------------
  function isEligibleForAutofill(el) {
    return !!el && (!el.value.trim() || el.dataset.autofilled === "true");
  }

  function setAutofilledValue(el, value, badgeEl) {
    if (!el) return;
    el.value = value;
    el.dataset.autofilled = value !== "" ? "true" : "false";
    el.classList.toggle("is-autofilled", value !== "");
    el.classList.remove("has-error");
    var err = document.getElementById("err-" + el.id);
    if (err) err.style.display = "none";
    if (badgeEl) badgeEl.style.display = value !== "" ? "inline-block" : "none";
  }

  function markManualEdit(el, badgeEl) {
    if (!el) return;
    el.dataset.autofilled = "false";
    el.classList.remove("is-autofilled");
    if (badgeEl) badgeEl.style.display = "none";
  }

  function syncAutofillBadges() {
    var tType = document.getElementById("tagAutoType");
    var tEv = document.getElementById("tagAutoEvent");
    if (tType) tType.style.display = (state.mode === "new" && state.autoClipType && state.globalMeta.clip_type) ? "inline-block" : "none";
    if (tEv) tEv.style.display = (state.mode === "new" && state.autoEvent && state.globalMeta.events.length > 0) ? "inline-block" : "none";
  }

  function getPrimaryTagSlug() {
    var order = ["aerials", "jazz", "routines", "songs", "performers", "people", "historical_clips"];
    for (var i = 0; i < order.length; i++) {
      var list = state.globalMeta[order[i]] || [];
      if (list.length > 0) return list[0];
    }
    for (var j = 0; j < state.segments.length; j++) {
      var seg = state.segments[j];
      if (seg.decision !== "approved") continue;
      for (var k = 0; k < order.length; k++) {
        var slist = seg[order[k]] || [];
        if (slist.length > 0) return slist[0];
      }
    }
    return "";
  }

  function generateUniqueClipId() {
    var titleEl = document.getElementById("clipTitle");
    var startEl = document.getElementById("clipStartTime");
    var rawTitle = (titleEl ? titleEl.value.trim() : "") || state.clipTitle;
    if (!rawTitle) return "";

    var mKey = state.mediaPlatform === "youtube" ? ("youtube:" + state.youtubeId) : (state.mediaPlatform === "instagram" ? ("instagram:" + state.instagramId) : "");
    var videoHasClips = !!(mKey && state.clipsByMediaKey[mKey]);
    var assocSlug = slugify(getPrimaryTagSlug(), "_", 20);
    var base = slugify(rawTitle, "_", 36) || "clip";
    var candidate = base;

    if ((videoHasClips || state.clipById[candidate]) && assocSlug && candidate.indexOf(assocSlug) === -1) {
      candidate = slugify(base, "_", 26) + "_" + assocSlug;
    }
    if (state.mediaPlatform === "youtube" && state.clipById[candidate] && startEl && startEl.value.trim()) {
      var stSec = parseTimeStrict(startEl.value);
      if (stSec !== null && !isNaN(stSec) && stSec > 0) {
        candidate = slugify(candidate, "_", 32) + "_" + Math.floor(stSec) + "s";
      }
    }
    var suffix = 2, root = candidate;
    while (state.clipById[candidate]) {
      candidate = slugify(root, "_", 35) + "_" + suffix++;
    }
    return candidate;
  }

  function updateClipIdCollisionHint() {
    var cidEl = document.getElementById("clipId");
    var hintEl = document.getElementById("clipIdHint");
    if (!cidEl || !hintEl) return;
    var val = cidEl.value.trim().toLowerCase();
    var match = val && state.clipById[val];
    if (match) {
      hintEl.textContent = '⚠️ A clip with ID "' + val + '" already exists (' + (match.t || "in archive") + '). Choose a unique ID or switch to "Tag / Edit an Existing Clip".';
      hintEl.style.color = "#b45309";
    } else {
      hintEl.textContent = "Lowercase alphanumeric and underscores only. Auto-generated from title.";
      hintEl.style.color = "";
    }
  }

  function maybeRefreshAutoClipId(force) {
    if (state.mode !== "new") return;
    var cidEl = document.getElementById("clipId");
    if (cidEl && (force || isEligibleForAutofill(cidEl))) {
      setAutofilledValue(cidEl, generateUniqueClipId(), document.getElementById("tagAutoId"));
    }
    if (cidEl) state.clipId = cidEl.value.trim().toLowerCase();
    updateClipIdCollisionHint();
    renderInfoPane();
  }

  function inferClipTypeFromTitle(title) {
    var t = String(title || "").toLowerCase();
    if (!t) return "";
    if (/\b(tutorial|how to|lesson|instruction|instructional|walkthrough|walk-through|breakdown|counts|teach|teaching)\b/.test(t)) return "tutorial";
    if (/\b(class recap|workshop recap)\b/.test(t)) return "recap";
    if (/\b(interview|oral history|conversation with|q\s*&\s*a)\b/.test(t)) return "interview";
    if (/\b(finals?|prelims?|semi-?finals?|strictly|jack\s*(?:&|and|\+)\s*jill|contest|championships?|competition|invitational|open lindy)\b/.test(t)) return "competition";
    return "";
  }

  function inferEventFromTitle(title) {
    var t = String(title || "").toLowerCase();
    if (!t) return "";
    var events = state.catalog.events || [];
    for (var i = 0; i < events.length; i++) {
      var ev = events[i];
      var evTitle = String(ev.title || "").toLowerCase();
      if (evTitle && t.indexOf(evTitle) !== -1) return ev.id;
      var ym = ev.id.match(/(19\d\d|20\d\d)/);
      if (ym) {
        var yr = ym[1];
        if (ev.id.indexOf("camp_hollywood_") === 0 && (t.indexOf("camp hollywood " + yr) !== -1 || new RegExp("\\bch\\s*" + yr + "\\b").test(t))) return ev.id;
        if (ev.id.indexOf("ilhc_") === 0 && (t.indexOf("ilhc " + yr) !== -1 || t.indexOf("international lindy hop championships " + yr) !== -1)) return ev.id;
      }
    }
    return "";
  }

  function applyInferredClipMeta(inferredType, inferredEvent, forceReset) {
    if (inferredType !== undefined) {
      if (inferredType && (!state.globalMeta.clip_type || state.autoClipType || forceReset)) {
        state.globalMeta.clip_type = inferredType;
        state.autoClipType = true;
      } else if (!inferredType && forceReset && state.autoClipType) {
        state.globalMeta.clip_type = "";
        state.autoClipType = false;
      }
    }
    if (inferredEvent !== undefined) {
      if (inferredEvent && (state.globalMeta.events.length === 0 || state.autoEvent || forceReset)) {
        var resolvedEv = ensureTagExistsOrStub("events", inferredEvent, inferredEvent);
        if (resolvedEv) {
          state.globalMeta.events = [resolvedEv];
          state.autoEvent = true;
        }
      } else if (!inferredEvent && forceReset && state.autoEvent) {
        state.globalMeta.events = [];
        state.autoEvent = false;
      }
    }
  }

  // ---------------- Tagging & Segment Helpers ----------------
  function suggestSegmentId(seg) {
    var parts = [];
    ["aerials", "jazz", "routines", "historical_clips", "songs", "performers"].forEach(function(k) {
      (seg[k] || []).forEach(function(v) { parts.push(v); });
    });
    if (parts.length === 0 && (seg.people || []).length > 0) {
      parts = seg.people.slice(0, 2).map(function(p) { return p.split("_")[0]; });
      parts.push("spot");
    }
    var base = (slugify(parts.join("_"), "_") || "segment").replace(/^the_/, "");

    var taken = {};
    state.segments.forEach(function(other) {
      if (other !== seg && other.decision !== "rejected" && other.id) taken[other.id] = true;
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
    ALL_TAG_KEYS.forEach(function(col) {
      (state.globalMeta[col] || []).forEach(function(id) { usedSetByCol[col][id] = true; });
    });

    var couples = [], coupleSeen = {};
    state.segments.forEach(function(seg) {
      if (seg.decision === "rejected") return;
      ALL_TAG_KEYS.forEach(function(col) {
        (seg[col] || []).forEach(function(id) { usedSetByCol[col][id] = true; });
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

    return { usedSetByCol: usedSetByCol, peopleIds: Object.keys(usedSetByCol.people), couples: couples };
  }

  // ---------------- Draft Persistence (localStorage) ----------------
  function getDraftStorageKey() {
    if (state.mode === "existing" && state.clipId) return DRAFT_PREFIX + "clip_" + state.clipId;
    if (state.mediaPlatform === "youtube" && state.youtubeId) return DRAFT_PREFIX + "new_" + state.youtubeId;
    if (state.mediaPlatform === "instagram" && state.instagramId) return DRAFT_PREFIX + "new_ig_" + state.instagramId;
    return "";
  }

  function saveLocalDraft() {
    var k = getDraftStorageKey();
    if (!k) return;
    try {
      window.localStorage.setItem(k, JSON.stringify({
        globalMeta: state.globalMeta,
        segments: state.segments,
        newStubs: state.newStubs,
        pastedDescription: state.pastedDescription
      }));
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

  // ---------------- Unified oEmbed Fetcher (YouTube & Instagram) ----------------
  function cleanYoutubeTitle(rawTitle) {
    var t = String(rawTitle || "").trim();
    return t.slice(-10) === " - YouTube" ? t.slice(0, -10).trim() : t;
  }

  function extractTitleFromInstagramCaption(rawCaption) {
    if (!rawCaption) return "";
    var lines = String(rawCaption).split(/\r?\n/).map(function(l) {
      return l.replace(/#[A-Za-z0-9_]+/g, "").trim();
    }).filter(Boolean);
    if (!lines.length) return "";
    var first = lines[0].replace(/\s+/g, " ").trim();
    if (first.length > 72) {
      var cut = first.slice(0, 72);
      var sp = cut.lastIndexOf(" ");
      first = (sp > 35 ? cut.slice(0, sp) : cut).trim();
    }
    return /[A-Za-z0-9]{2,}/.test(first) ? first : "";
  }

  async function fetchMediaOembed(platform, mediaId, instagramType) {
    if (!mediaId) return null;
    var isIg = platform === "instagram";
    var targetUrl = isIg
      ? "https://www.instagram.com/" + encodeURIComponent(instagramType || "p") + "/" + encodeURIComponent(mediaId) + "/"
      : "https://www.youtube.com/watch?v=" + encodeURIComponent(mediaId);
    var endpoints = isIg
      ? [
          "https://graph.facebook.com/v25.0/instagram_oembed?url=" + encodeURIComponent(targetUrl) + "&omitscript=true",
          "https://noembed.com/embed?url=" + encodeURIComponent(targetUrl)
        ]
      : [
          "https://www.youtube.com/oembed?url=" + encodeURIComponent(targetUrl) + "&format=json",
          "https://noembed.com/embed?url=" + encodeURIComponent(targetUrl)
        ];
    for (var i = 0; i < endpoints.length; i++) {
      try {
        var resp = await fetch(endpoints[i], { method: "GET", mode: "cors" });
        if (!resp.ok) continue;
        var data = await resp.json();
        if (data && !data.error) {
          var title = isIg ? extractTitleFromInstagramCaption(data.title || "") : cleanYoutubeTitle(data.title || "");
          var author = String(data.author_name || "").trim();
          if (title || (isIg && author)) return { title: title, author: author };
        }
      } catch (e) {}
    }
    return null;
  }

  // ---------------- Unified Video Stage (Empty / YouTube / Instagram) ----------------
  function setTrimButtonsEnabled(enabled) {
    ["btnInlineSetStart", "btnInlineSetEnd", "btnPreviewRange"].forEach(function(id) {
      var b = document.getElementById(id);
      if (b) b.disabled = !enabled;
    });
  }

  function syncVideoStageUi() {
    var emptyEl = document.getElementById("segVideoEmptyState");
    var ytWrap = document.getElementById("segYtVideoWrap");
    var igWrap = document.getElementById("segIgVideoWrap");
    var ytControls = document.getElementById("segYtControlsRow");
    var timeRo = document.getElementById("segTimeReadout");
    var rangeBadge = document.getElementById("segActiveRangeBadge");
    var btnGemini = document.getElementById("segBtnOpenGemini");
    var btnAddHere = document.getElementById("segBtnAddHere");
    var btnSkipSpots = document.getElementById("segBtnSkipSpotlights");

    var isYt = state.mediaPlatform === "youtube" && !!state.youtubeId;
    var isIg = state.mediaPlatform === "instagram" && !!state.instagramId;

    if (emptyEl) {
      emptyEl.hidden = isYt || isIg;
      if (!isYt && !isIg) {
        emptyEl.textContent = state.mode === "existing"
          ? "🎬 Select an existing clip from the dropdown above to preview and edit tags"
          : "🎬 Paste a YouTube or Instagram URL above to preview the video";
      }
    }
    if (ytWrap) ytWrap.hidden = !isYt;
    if (igWrap) {
      igWrap.hidden = !isIg;
      if (!isIg) igWrap.innerHTML = "";
    }
    if (ytControls) {
      ytControls.hidden = isIg;
      ytControls.querySelectorAll("button, input").forEach(function(ctrl) { ctrl.disabled = !isYt; });
    }
    if (timeRo) {
      timeRo.hidden = isIg;
      if (!isYt) timeRo.textContent = "0:00.0 (0s)";
    }
    if (rangeBadge) {
      if (isIg) {
        var igKind = state.instagramType === "reel" ? "Instagram Reel" : (state.instagramType === "tv" ? "Instagram Video" : "Instagram Post");
        rangeBadge.textContent = "📸 " + igKind + " (" + state.instagramId + ")";
      } else if (!isYt) {
        rangeBadge.textContent = state.mode === "existing" ? "Select an existing clip above" : "Paste a video URL above";
      } else if (state.segments.length === 0) {
        rangeBadge.textContent = "Select or add a segment (optional)";
      }
    }
    if (btnGemini) {
      btnGemini.disabled = !isYt;
      btnGemini.title = isYt
        ? "Analyze YouTube video with Gemini to propose spotlights and moves"
        : "Load a YouTube video to run Gemini segment detection";
    }
    if (btnAddHere) { btnAddHere.disabled = !isYt; btnAddHere.hidden = isIg; }
    if (btnSkipSpots) { btnSkipSpots.disabled = !isYt; btnSkipSpots.hidden = isIg; }
    setTrimButtonsEnabled(isYt && state.ytReady && state.mode === "new");
  }

  function renderInstagramStage(instagramId, instagramType) {
    var igWrap = document.getElementById("segIgVideoWrap");
    if (!igWrap || !instagramId) return;
    if (state.ytPlayer && state.ytReady && typeof state.ytPlayer.pauseVideo === "function") {
      try { state.ytPlayer.pauseVideo(); } catch (e) {}
    }
    var permalink = "https://www.instagram.com/" + encodeURIComponent(instagramType || "p") + "/" + encodeURIComponent(instagramId) + "/";
    igWrap.innerHTML =
      '<blockquote class="instagram-media" data-instgrm-captioned data-instgrm-permalink="' + escapeHtml(permalink) + '?utm_source=ig_embed&amp;utm_campaign=loading" data-instgrm-version="14" style="background:#FFF; border:0; border-radius:6px; margin:0 auto; max-width:360px; min-width:220px; padding:0; width:100%;">' +
      '<div style="padding:18px; text-align:center;"><a href="' + escapeHtml(permalink) + '" target="_blank" rel="noopener noreferrer" style="color:#2563eb; font-weight:600; text-decoration:none;">View on Instagram ↗</a></div>' +
      "</blockquote>";

    if (window.instgrm && window.instgrm.Embeds && typeof window.instgrm.Embeds.process === "function") {
      window.instgrm.Embeds.process();
    } else if (!state.igEmbedScriptRequested) {
      state.igEmbedScriptRequested = true;
      var script = document.createElement("script");
      script.async = true;
      script.src = "https://www.instagram.com/embed.js";
      script.onload = function() {
        if (window.instgrm && window.instgrm.Embeds && typeof window.instgrm.Embeds.process === "function") {
          window.instgrm.Embeds.process();
        }
      };
      document.body.appendChild(script);
    }
  }

  function reportYtPlayerMetadata() {
    if (!state.ytPlayer || !state.ytReady || state.mediaPlatform !== "youtube") return;
    var data = (typeof state.ytPlayer.getVideoData === "function" && state.ytPlayer.getVideoData()) || {};
    if (data.author && !state.channelName) {
      state.channelName = data.author;
      renderInfoPane();
    }
    if (data.title) {
      var cleaned = cleanYoutubeTitle(data.title);
      if (!state.clipTitle && cleaned) {
        state.clipTitle = cleaned;
        renderInfoPane();
      }
      var titleInput = document.getElementById("clipTitle");
      if (state.mode === "new" && cleaned && titleInput && isEligibleForAutofill(titleInput) && !titleInput.value.trim()) {
        applyFetchedVideoTitle(cleaned, false);
        setYtStatus("✓ Auto-filled from YouTube player" + (state.channelName ? " · " + state.channelName : ""), "success");
      }
    }
  }

  function ensureYtPlayer(videoId, startSec) {
    if (!videoId) return;
    state.pendingVideoId = videoId;
    state.pendingStartSec = Math.max(0, Number(startSec) || 0);
    state.wholeClipPreviewStopSec = null;

    if (state.ytPlayer && state.ytReady && typeof state.ytPlayer.cueVideoById === "function") {
      var curData = (typeof state.ytPlayer.getVideoData === "function" && state.ytPlayer.getVideoData()) || {};
      if (curData.video_id !== videoId) {
        state.ytPlayer.cueVideoById({ videoId: videoId, startSeconds: state.pendingStartSec });
        setTimeout(reportYtPlayerMetadata, 600);
      } else if (state.pendingStartSec > 0 && state.ytPlayer.getPlayerState && state.ytPlayer.getPlayerState() !== 1) {
        state.ytPlayer.seekTo(state.pendingStartSec, true);
      }
      return;
    }

    if (window.YT && window.YT.Player && !state.ytPlayer) {
      instantiateSegYtPlayer(videoId, state.pendingStartSec);
      return;
    }

    if (!state.ytApiRequested) {
      state.ytApiRequested = true;
      var prevReady = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = function() {
        if (typeof prevReady === "function") prevReady();
        if (state.pendingVideoId && !state.ytPlayer) instantiateSegYtPlayer(state.pendingVideoId, state.pendingStartSec);
      };
      if (!document.querySelector('script[src*="youtube.com/iframe_api"]') && !document.querySelector('script[src*="local-backup-player.js"]')) {
        var locHost = String((typeof window !== "undefined" && window.location && window.location.hostname) || "");
        var useLocal = (locHost === "localhost" || locHost === "127.0.0.1" || locHost === "[::1]");
        try {
          var ov = typeof window !== "undefined" && window.localStorage && window.localStorage.getItem("lc_local_backup_server");
          if (ov && !/^(0|off|false|none)$/i.test(ov)) useLocal = true;
          else if (ov && /^(0|off|false|none)$/i.test(ov)) useLocal = false;
        } catch (e) {}
        var tag = document.createElement("script");
        tag.src = useLocal ? "/assets/js/local-backup-player.js" : "https://www.youtube.com/iframe_api";
        document.head.appendChild(tag);
      }
    }
  }

  function instantiateSegYtPlayer(videoId, startSec) {
    state.ytPlayer = new window.YT.Player("segYtPlayer", {
      videoId: videoId,
      playerVars: { playsinline: 1, rel: 0, modestbranding: 1, start: Math.floor(startSec || 0) },
      events: {
        onReady: function() {
          state.ytReady = true;
          if (state.pendingVideoId && state.pendingVideoId !== videoId) {
            state.ytPlayer.cueVideoById({ videoId: state.pendingVideoId, startSeconds: state.pendingStartSec || 0 });
          }
          syncVideoStageUi();
          reportYtPlayerMetadata();
        },
        onStateChange: reportYtPlayerMetadata
      }
    });
  }

  function getCurrentPlayerTime() {
    return (state.ytPlayer && state.ytReady && typeof state.ytPlayer.getCurrentTime === "function")
      ? (state.ytPlayer.getCurrentTime() || 0)
      : 0;
  }

  function seekAndPlay(sec, autoPlay) {
    if (!state.ytPlayer || !state.ytReady) return;
    state.wholeClipPreviewStopSec = null;
    state.ytPlayer.seekTo(Math.max(0, sec), true);
    if (typeof state.ytPlayer.setPlaybackRate === "function") state.ytPlayer.setPlaybackRate(state.playbackRate);
    if (autoPlay && typeof state.ytPlayer.playVideo === "function") state.ytPlayer.playVideo();
  }

  function previewWholeClipRange(startSec, endSec) {
    if (!state.ytPlayer || !state.ytReady || state.mediaPlatform !== "youtube") return;
    var st = Math.max(0, Number(startSec) || 0);
    var et = (endSec !== null && endSec !== undefined && Number(endSec) > st) ? Number(endSec) : null;
    state.selectedIdx = -1;
    state.wholeClipPreviewStopSec = et;
    var badge = document.getElementById("segActiveRangeBadge");
    if (badge) badge.textContent = "Whole-clip trim (" + formatMMSS(st) + " – " + (et !== null ? formatMMSS(et) : "End") + ")";
    state.ytPlayer.seekTo(st, true);
    if (typeof state.ytPlayer.playVideo === "function") state.ytPlayer.playVideo();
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
    if (state.mediaPlatform !== "youtube") return;
    var cur = getCurrentPlayerTime();
    var ro = document.getElementById("segTimeReadout");
    if (ro) ro.textContent = formatMMSS(Math.floor(cur)) + "." + Math.floor((cur % 1) * 10) + " (" + Math.round(cur) + "s)";
    if (!state.ytPlayer || !state.ytReady) return;
    if (state.wholeClipPreviewStopSec !== null && cur >= state.wholeClipPreviewStopSec && state.ytPlayer.getPlayerState() === 1) {
      state.ytPlayer.pauseVideo();
      state.wholeClipPreviewStopSec = null;
      return;
    }
    var seg = state.segments[state.selectedIdx];
    if (!seg) return;
    var st = parseSec(seg.start_time), et = parseSec(seg.end_time);
    if (et > st && cur >= et && state.ytPlayer.getPlayerState() === 1) {
      var loopChk = document.getElementById("segChkLoop");
      if (loopChk && loopChk.checked) state.ytPlayer.seekTo(st, true);
      else state.ytPlayer.pauseVideo();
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
    state.decisionHistory.push({ changes: [{ idx: idx, prev: seg.decision }], selectIdx: idx, label: seg.id || ("#" + (idx + 1)) });
    seg.decision = nextDecision;
    updateUndoBtn();
    saveLocalDraft();
    maybeRefreshAutoClipId(false);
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
    maybeRefreshAutoClipId(false);
    renderAll();
    if (entry.selectIdx !== undefined) selectSegment(entry.selectIdx, false, true);
  }

  // ---------------- Selection & Workspace Rendering ----------------
  function selectSegment(idx, autoPlay, scrollIntoView) {
    if (idx < 0 || idx >= state.segments.length) return;
    state.selectedIdx = idx;
    var seg = state.segments[idx];
    var badge = document.getElementById("segActiveRangeBadge");
    if (badge) badge.textContent = seg.id + " (" + seg.start_time + " – " + seg.end_time + ")";
    var selectedEl = null;
    wsEl.querySelectorAll(".seg-card").forEach(function(el) {
      var match = parseInt(el.getAttribute("data-idx"), 10) === idx;
      el.classList.toggle("is-selected", match);
      if (match) selectedEl = el;
    });
    if (scrollIntoView && selectedEl) selectedEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
    if (autoPlay) seekAndPlay(parseSec(seg.start_time), true);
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
      if (state.mode === "existing") clipBadge.textContent = state.clipId || "select clip";
      else clipBadge.textContent = (state.clipId || state.youtubeId || state.instagramId) ? ("new:" + (state.clipId || state.youtubeId || state.instagramId)) : "new clip";
    }
    if (titleEl) {
      titleEl.textContent = state.clipTitle || state.clipId ||
        (state.youtubeId ? "YouTube " + state.youtubeId : "") ||
        (state.instagramId ? "Instagram " + state.instagramId : "") ||
        (state.mode === "existing" ? "Select an existing clip above" : "Paste a YouTube or Instagram URL above");
    }
    if (subEl) {
      var bits = [];
      if (state.channelName) bits.push("📺 " + state.channelName);
      if (state.mediaPlatform === "youtube" && state.youtubeId) bits.push("YouTube ID: " + state.youtubeId);
      if (state.mediaPlatform === "instagram" && state.instagramId) bits.push("Instagram: " + state.instagramId);
      if (state.clipUrl) bits.push(state.clipUrl);
      subEl.textContent = bits.join("  ·  ");
    }
    if (extLink) {
      if (state.mediaPlatform === "youtube" && state.youtubeId) {
        extLink.href = "https://www.youtube.com/watch?v=" + encodeURIComponent(state.youtubeId);
        extLink.textContent = "YouTube ↗";
        extLink.hidden = false;
      } else if (state.mediaPlatform === "instagram" && state.instagramId) {
        extLink.href = "https://www.instagram.com/" + encodeURIComponent(state.instagramType || "p") + "/" + encodeURIComponent(state.instagramId) + "/";
        extLink.textContent = "Instagram ↗";
        extLink.hidden = false;
      } else {
        extLink.hidden = true;
      }
    }

    var notesArea = document.getElementById("segPastedDescInput");
    if (notesArea && document.activeElement !== notesArea) notesArea.value = state.pastedDescription || "";
    renderClickableTimestampsFromNotes();
  }

  function renderClickableTimestampsFromNotes() {
    var out = document.getElementById("segParsedTimestamps");
    if (!out) return;
    out.innerHTML = "";
    var matches = (state.pastedDescription || "").match(/\b\d{1,2}:\d{2}(?::\d{2})?\b/g) || [];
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

  // ---------------- Unified Tag Adder & Chip Renderer (All Collections + Event) ----------------
  function createTagAdderWidget(targetObj, onChanged, opts) {
    var options = opts || {};
    var isGlobal = !!options.isGlobal;
    var fixedCol = options.fixedCol || "";
    var singleValue = !!options.singleValue;
    var wrap = document.createElement("div");
    wrap.className = "seg-tag-adder";

    var colSelect = null;
    if (!fixedCol) {
      colSelect = document.createElement("select");
      colSelect.style.width = "135px";
      colSelect.style.flexShrink = "0";
      COLLECTIONS.forEach(function(c) {
        var opt = document.createElement("option");
        opt.value = c.key;
        opt.textContent = c.emoji + " " + c.label;
        colSelect.appendChild(opt);
      });
      if (isGlobal) colSelect.value = state.defaultTagCollection || "people";
      else if (targetObj.category === "spotlight") colSelect.value = "people";
    }

    function activeCol() {
      return fixedCol || (colSelect ? colSelect.value : "people");
    }

    var input = document.createElement("input");
    input.type = "text";
    if (options.inputId) input.id = options.inputId;
    input.placeholder = options.placeholder || (isGlobal
      ? "Search or type new person, event, routine, or move + Enter…"
      : "Search catalog / people in clip, or type new name + Enter…");

    var menu = document.createElement("div");
    menu.className = "seg-autocomplete";
    menu.hidden = true;

    function addTag(col, rawVal, explicitTitle) {
      if (!rawVal || !String(rawVal).trim()) return;
      var resolvedId = ensureTagExistsOrStub(col, rawVal, explicitTitle);
      if (!resolvedId) return;
      if ((isGlobal && col === "events") || col === "songs" || singleValue) {
        targetObj[col] = [resolvedId];
        if (col === "events" && targetObj === state.globalMeta) {
          state.autoEvent = false;
          syncAutofillBadges();
        }
        if (targetObj._idAuto && targetObj.start_time !== undefined) targetObj.id = suggestSegmentId(targetObj);
      } else {
        if (!targetObj[col]) targetObj[col] = [];
        if (targetObj[col].indexOf(resolvedId) === -1) targetObj[col].push(resolvedId);
        if (targetObj._idAuto && targetObj.start_time !== undefined) targetObj.id = suggestSegmentId(targetObj);
      }
      input.value = "";
      menu.hidden = true;
      saveLocalDraft();
      maybeRefreshAutoClipId(false);
      onChanged();
    }

    function addCouplePeople(rawText) {
      String(rawText || "").split(/\s+(?:&|and)\s+/i).map(function(p) { return p.trim(); }).filter(Boolean).forEach(function(part) {
        var rid = ensureTagExistsOrStub("people", part, part);
        if (!rid) return;
        if (!targetObj.people) targetObj.people = [];
        if (targetObj.people.indexOf(rid) === -1) targetObj.people.push(rid);
      });
      if (targetObj._idAuto && targetObj.start_time !== undefined) targetObj.id = suggestSegmentId(targetObj);
      input.value = "";
      menu.hidden = true;
      saveLocalDraft();
      maybeRefreshAutoClipId(false);
      onChanged();
    }

    function refreshMenu() {
      var rawTrim = input.value.trim();
      var q = rawTrim.toLowerCase();
      var col = activeCol();
      var usedInfo = collectUsedInClip();
      var matches = [];
      var searchCols = fixedCol ? COLLECTIONS.filter(function(c) { return c.key === fixedCol; }) : COLLECTIONS;

      searchCols.forEach(function(cDef) {
        var idMap = state.catalogByColId[cDef.key] || {};
        var orderedIds = cDef.key === "events"
          ? state.newStubs.filter(function(s) { return s.collection === "events"; }).map(function(s) { return s.id; })
              .concat((state.catalog.events || []).map(function(e) { return e.id; }))
          : Object.keys(idMap);
        var seen = {};
        orderedIds.forEach(function(id) {
          if (seen[id] || !idMap[id]) return;
          seen[id] = true;
          var it = idMap[id];
          var titleStr = String(it.title || id);
          if (!q || titleStr.toLowerCase().indexOf(q) !== -1 || id.toLowerCase().indexOf(q) !== -1) {
            var inClip = !!(usedInfo.usedSetByCol[cDef.key] && usedInfo.usedSetByCol[cDef.key][id]);
            var sameCol = cDef.key === col;
            var prio = inClip ? (sameCol ? 0 : 1) : (it.isNewStub ? 2 : (sameCol ? 3 : 4));
            var emoji = (cDef.key === "people" && it.historical_figure) ? "👤" : cDef.emoji;
            matches.push({ col: cDef.key, emoji: emoji, id: id, title: titleStr, inClip: inClip, isNewStub: !!it.isNewStub, prio: prio });
          }
        });
      });

      if (!fixedCol) {
        matches.sort(function(a, b) { return a.prio - b.prio || a.title.localeCompare(b.title); });
      }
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
          '<span style="font-size:10.5px;color:#64748b;font-family:ui-monospace,monospace;">' + (fixedCol ? "" : m.col + ":") + escapeHtml(m.id) + "</span>";
        row.onmousedown = function(ev) {
          ev.preventDefault();
          addTag(m.col, m.id, m.title);
        };
        menu.appendChild(row);
      });

      if (col === "people" && /\s+(?:&|and)\s+/i.test(rawTrim)) {
        var coupleParts = rawTrim.split(/\s+(?:&|and)\s+/i).map(function(p) {
          return formatDisplayTitle(p.trim(), "people");
        }).filter(Boolean);
        if (coupleParts.length >= 2) {
          var coupleRow = document.createElement("div");
          coupleRow.className = "seg-autocomplete-item seg-autocomplete-item--create";
          coupleRow.innerHTML = "<span>+ Tag couple (creating new <strong>Person</strong> stubs as needed): <strong>" + coupleParts.map(escapeHtml).join(" &amp; ") + "</strong></span>";
          coupleRow.onmousedown = function(ev) {
            ev.preventDefault();
            addCouplePeople(rawTrim);
          };
          menu.appendChild(coupleRow);
        }
      } else if (q.length >= 2) {
        var colDef = COLLECTIONS.find(function(c) { return c.key === col; });
        var newSlug = slugify(rawTrim, colDef.sep);
        if (newSlug && !(state.catalogByColId[col] && state.catalogByColId[col][newSlug])) {
          var dispTitle = formatDisplayTitle(rawTrim, col);
          var createRow = document.createElement("div");
          createRow.className = "seg-autocomplete-item seg-autocomplete-item--create";
          createRow.innerHTML =
            '<span>+ Create new <strong>' + colDef.label + '</strong> stub: "' + escapeHtml(dispTitle) + '"</span>' +
            '<span style="font-size:10.5px;color:#64748b;font-family:ui-monospace,monospace;">_' + col + "/" + newSlug + ".md</span>";
          createRow.onmousedown = function(ev) {
            ev.preventDefault();
            addTag(col, newSlug, dispTitle);
          };
          menu.appendChild(createRow);
        }
      }
      menu.hidden = menu.children.length === 0;
      if (!menu.hidden && (isGlobal || fixedCol)) {
        setTimeout(function() { try { menu.scrollIntoView({ block: "nearest" }); } catch (e) {} }, 0);
      }
    }

    if (colSelect) {
      colSelect.addEventListener("change", function() {
        if (isGlobal) state.defaultTagCollection = colSelect.value;
        if (document.activeElement === input) refreshMenu();
      });
      wrap.appendChild(colSelect);
    }
    input.addEventListener("focus", refreshMenu);
    input.addEventListener("input", refreshMenu);
    input.addEventListener("blur", function() { setTimeout(function() { menu.hidden = true; }, 160); });
    input.addEventListener("keydown", function(ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        var q = input.value.trim();
        if (!q) return;
        if (activeCol() === "people" && /\s+(?:&|and)\s+/i.test(q)) addCouplePeople(q);
        else addTag(activeCol(), q, q);
      }
    });

    wrap.appendChild(input);
    wrap.appendChild(menu);
    return wrap;
  }

  function renderTagChips(targetObj, keysList, onChanged, hideEmptyPlaceholder) {
    var row = document.createElement("div");
    row.className = "seg-chips-row";
    var any = false;
    keysList.forEach(function(col) {
      var colDef = COLLECTIONS.find(function(c) { return c.key === col; });
      (targetObj[col] || []).forEach(function(id) {
        any = true;
        var info = (state.catalogByColId[col] || {})[id] || { id: id, title: id, isNewStub: true };
        var emoji = (col === "people" && info.historical_figure) ? "👤" : colDef.emoji;
        var chip = document.createElement("span");
        chip.className = "seg-tag-chip" + (info.isNewStub ? " seg-tag-chip--new" : "");
        chip.innerHTML = emoji + " " + escapeHtml(info.title) + (info.isNewStub ? " (new stub)" : "");
        var rm = document.createElement("button");
        rm.type = "button";
        rm.textContent = "×";
        rm.title = "Remove tag";
        rm.onclick = function() {
          targetObj[col] = (targetObj[col] || []).filter(function(x) { return x !== id; });
          if (col === "events" && targetObj === state.globalMeta) {
            state.autoEvent = false;
            syncAutofillBadges();
          }
          if (targetObj._idAuto && targetObj.start_time !== undefined) targetObj.id = suggestSegmentId(targetObj);
          saveLocalDraft();
          maybeRefreshAutoClipId(false);
          onChanged();
        };
        chip.appendChild(rm);
        row.appendChild(chip);
      });
    });
    if (!any && !hideEmptyPlaceholder) {
      var empty = document.createElement("span");
      empty.style.fontSize = "11.5px";
      empty.style.color = "#94a3b8";
      empty.textContent = "No whole-clip or segment tags selected yet";
      row.appendChild(empty);
    }
    return row;
  }

  function renderReusableClipPeopleBar(seg, idx, usedInfo) {
    var segPeople = seg.people || [];
    var availCouples = usedInfo.couples.filter(function(pair) {
      return segPeople.indexOf(pair[0]) === -1 || segPeople.indexOf(pair[1]) === -1;
    });
    var availPeople = usedInfo.peopleIds.filter(function(pid) { return segPeople.indexOf(pid) === -1; });
    if (availCouples.length === 0 && availPeople.length === 0) return null;

    var bar = document.createElement("div");
    bar.className = "seg-quick-row";
    bar.innerHTML = "<span>People in clip:</span>";

    function appendQuickBtn(label, pids) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seg-reuse-btn";
      btn.textContent = label;
      btn.onclick = function() {
        if (!seg.people) seg.people = [];
        pids.forEach(function(pid) { if (seg.people.indexOf(pid) === -1) seg.people.push(pid); });
        if (seg._idAuto) seg.id = suggestSegmentId(seg);
        saveLocalDraft();
        maybeRefreshAutoClipId(false);
        renderAll();
        selectSegment(idx, false, false);
      };
      bar.appendChild(btn);
    }

    availCouples.forEach(function(pair) {
      appendQuickBtn("+ 👫 " + getItemTitle("people", pair[0]) + " & " + getItemTitle("people", pair[1]), pair);
    });
    availPeople.forEach(function(pid) {
      appendQuickBtn("+ 🧑 " + getItemTitle("people", pid), [pid]);
    });
    return bar;
  }

  function renderGlobalPanel(focusEventInput) {
    var ctEl = document.getElementById("segGlobalClipType");
    if (ctEl) {
      ctEl.value = state.globalMeta.clip_type || "";
      ctEl.onchange = function() {
        state.globalMeta.clip_type = ctEl.value.trim();
        state.autoClipType = false;
        syncAutofillBadges();
        saveLocalDraft();
        renderStatsAndTabs();
      };
    }

    var evArea = document.getElementById("segGlobalEventArea");
    if (evArea) {
      evArea.innerHTML = "";
      if (state.globalMeta.events.length > 0) {
        evArea.appendChild(renderTagChips(state.globalMeta, ["events"], function() {
          renderGlobalPanel(true);
          renderAll();
        }, true));
      } else {
        evArea.appendChild(createTagAdderWidget(state.globalMeta, function() {
          renderGlobalPanel(false);
          renderAll();
        }, {
          fixedCol: "events",
          singleValue: true,
          inputId: "segGlobalEventInput",
          placeholder: "Search events or type new event + Enter…"
        }));
        if (focusEventInput) {
          var inp = document.getElementById("segGlobalEventInput");
          if (inp) inp.focus();
        }
      }
    }

    var exRefsEl = document.getElementById("segGlobalExistingRefs");
    if (exRefsEl) {
      var bls = (state.mode === "existing" && state.clipId && state.pageBacklinksByClipId[state.clipId.toLowerCase()]) || [];
      exRefsEl.hidden = bls.length === 0;
      exRefsEl.innerHTML = bls.length > 0
        ? "<strong>Already linked on page(s):</strong> " + bls.map(function(b) { return b.emoji + " " + escapeHtml(b.title); }).join(" · ")
        : "";
    }

    var gArea = document.getElementById("segGlobalTagsArea");
    if (gArea) {
      gArea.innerHTML = "";
      var refreshGlobal = function() { renderGlobalPanel(false); renderAll(); };
      gArea.appendChild(renderTagChips(state.globalMeta, TOPIC_TAG_KEYS, refreshGlobal));
      gArea.appendChild(createTagAdderWidget(state.globalMeta, refreshGlobal, { isGlobal: true }));
    }

    syncAutofillBadges();
  }

  function renderStatsAndTabs() {
    var counts = { all: state.segments.length, pending: 0, moves: 0, spotlights: 0, approved: 0, rejected: 0 };
    state.segments.forEach(function(s) {
      if (s.decision === "pending") counts.pending++;
      if (s.decision === "approved") counts.approved++;
      if (s.decision === "rejected") counts.rejected++;
      if (s.category === "spotlight") counts.spotlights++;
      else counts.moves++;
    });

    var gCount = state.globalMeta.clip_type ? 1 : 0;
    ALL_TAG_KEYS.forEach(function(k) { gCount += (state.globalMeta[k] || []).length; });

    var statsEl = document.getElementById("segStatsBar");
    if (statsEl) {
      statsEl.innerHTML = state.mediaPlatform === "instagram"
        ? '<span class="seg-stat-pill seg-stat-pill--ok">🌐 ' + gCount + " Whole-Clip Tag" + (gCount === 1 ? "" : "s") + "</span>"
        : '<span class="seg-stat-pill seg-stat-pill--ok">🌐 ' + gCount + " Clip Tag" + (gCount === 1 ? "" : "s") + "</span>" +
          '<span class="seg-stat-pill seg-stat-pill--ok">✓ ' + counts.approved + " Seg</span>" +
          (counts.pending > 0 ? '<span class="seg-stat-pill seg-stat-pill--warn">? ' + counts.pending + " Pending</span>" : "") +
          (counts.rejected > 0 ? '<span class="seg-stat-pill">✕ ' + counts.rejected + " Rejected</span>" : "");
    }

    var gTab = document.getElementById("segTabBtnGlobal");
    if (gTab) gTab.textContent = "🌐 Whole-Clip Tags (" + gCount + ")";

    var tabsEl = document.getElementById("segFilterTabs");
    if (!tabsEl) return;
    tabsEl.innerHTML = "";
    if (state.mediaPlatform === "instagram") {
      var igSpan = document.createElement("span");
      igSpan.style.cssText = "font-size:12px;font-weight:600;color:#475569;";
      igSpan.textContent = "📸 Whole-Clip Tagging Mode (Instagram)";
      tabsEl.appendChild(igSpan);
      return;
    }

    [
      { id: "all", label: "All Segments (" + counts.all + ")" },
      { id: "moves", label: "Moves & Topics (" + counts.moves + ")" },
      { id: "spotlights", label: "Spotlights (" + counts.spotlights + ")" },
      { id: "pending", label: "Pending (" + counts.pending + ")" },
      { id: "approved", label: "Approved (" + counts.approved + ")" },
      { id: "rejected", label: "Rejected (" + counts.rejected + ")" }
    ].forEach(function(t) {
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

  function renderCards() {
    var scrollPane = document.getElementById("segScrollPane");
    var savedTop = scrollPane ? scrollPane.scrollTop : 0;
    var container = document.getElementById("segCardsContainer");
    if (!container) return;
    container.innerHTML = "";

    var emptyCardStyle = 'style="background:#fff;border:1px dashed #cbd5e1;border-radius:9px;padding:16px 18px;text-align:center;color:#475569;"';
    if (state.mediaPlatform === "instagram") {
      container.innerHTML = "<div " + emptyCardStyle + ">📸 <strong>Instagram Post / Reel loaded.</strong> Timestamped sub-segments apply to YouTube videos only — use <strong>🌐 Whole-Clip Tags</strong> above right to tag dancers, events, routines, or moves (including creating new person or event stubs).</div>";
      return;
    }
    if (state.mediaPlatform !== "youtube" || !state.youtubeId) {
      var noVidMsg = state.mode === "existing"
        ? "Select an existing clip from the dropdown above to view and edit its tags and YouTube segments."
        : "Paste a YouTube URL above to add optional timestamped spotlights or move segments (or tag whole-clip people, events, routines, and moves in <strong>🌐 Whole-Clip Tags</strong> right away).";
      container.innerHTML = "<div " + emptyCardStyle + ">" + noVidMsg + "</div>";
      return;
    }

    var indices = visibleIndices();
    if (indices.length === 0) {
      var emptyMsg = state.segments.length === 0
        ? "No timestamped sub-segments yet (optional for single-topic clips) — use <strong>🌐 Whole-Clip Tags</strong> above for whole-video dancers, events, or moves, or click <strong>+ Add Segment at Current Time</strong> / <strong>✨ Propose Matches with Gemini</strong> to tag specific timestamps."
        : "No segments match this filter.";
      container.innerHTML = "<div " + emptyCardStyle + ">" + emptyMsg + "</div>";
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
        if (t !== "button" && t !== "input" && t !== "select" && t !== "option" && t !== "textarea") selectSegment(idx, false, false);
      });

      var top = document.createElement("div");
      top.className = "seg-card__top";

      var leftGroup = document.createElement("div");
      leftGroup.style.cssText = "display:flex;align-items:center;gap:7px;flex-wrap:wrap;";

      var playBtn = document.createElement("button");
      playBtn.type = "button";
      playBtn.className = "seg-card__play";
      playBtn.textContent = "▶ " + seg.start_time + " – " + seg.end_time;
      playBtn.onclick = function() { selectSegment(idx, true, false); };
      leftGroup.appendChild(playBtn);

      var originBadge = seg.origin === "existing" ? ["seg-badge--existing", "Existing"]
        : (seg.origin === "manual" ? ["seg-badge--existing", "Manual"]
        : (seg.category === "spotlight" ? ["seg-badge--spotlight", "Spotlight"] : null));
      if (originBadge) {
        var bOrig = document.createElement("span");
        bOrig.className = "seg-badge " + originBadge[0];
        bOrig.textContent = originBadge[1];
        leftGroup.appendChild(bOrig);
      }

      var bDec = document.createElement("span");
      bDec.className = "seg-badge seg-badge--" + seg.decision;
      bDec.textContent = seg.decision === "pending" ? "Needs Verification" : seg.decision;
      leftGroup.appendChild(bDec);

      var decBtns = document.createElement("div");
      decBtns.className = "seg-decision-btns";

      function makeDecBtn(cls, txt, title, nextState) {
        var btn = document.createElement("button");
        btn.type = "button";
        if (cls) btn.className = cls;
        btn.textContent = txt;
        btn.title = title;
        btn.onclick = function() {
          selectSegment(idx, false, false);
          setSegmentDecision(idx, nextState);
        };
        return btn;
      }

      decBtns.appendChild(makeDecBtn(
        "seg-btn-approve" + (seg.decision === "approved" ? " is-on" : ""),
        seg.decision === "approved" ? "✓ Approved" : "✓ Approve",
        seg.decision === "approved" ? "Click to return to Needs Verification" : "Approve segment",
        seg.decision === "approved" ? "pending" : "approved"
      ));
      decBtns.appendChild(makeDecBtn(
        "seg-btn-reject" + (seg.decision === "rejected" ? " is-on" : ""),
        seg.decision === "rejected" ? "✕ Rejected" : "✕ Reject",
        seg.decision === "rejected" ? "Click to unreject (return to Needs Verification)" : "Reject segment",
        seg.decision === "rejected" ? "pending" : "rejected"
      ));
      if (seg.decision !== "pending") {
        decBtns.appendChild(makeDecBtn("", "↺ Reset", "Return segment to Needs Verification", "pending"));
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
      descInp.oninput = function() { seg.description = descInp.value; saveLocalDraft(); };
      descInp.onchange = function() { seg.description = descInp.value.trim(); descInp.value = seg.description; saveLocalDraft(); };
      descWrap.appendChild(descLbl);
      descWrap.appendChild(descInp);
      card.appendChild(descWrap);

      var tagsWrap = document.createElement("div");
      tagsWrap.className = "seg-tags-area";
      tagsWrap.appendChild(renderTagChips(seg, ALL_TAG_KEYS, renderAll));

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
              var col = it.collection || "people";
              var rid = ensureTagExistsOrStub(col, it.id || it.title, it.title);
              if (rid) {
                if (!seg[col]) seg[col] = [];
                if (seg[col].indexOf(rid) === -1) seg[col].push(rid);
              }
            });
            if (seg._idAuto) seg.id = suggestSegmentId(seg);
            saveLocalDraft();
            maybeRefreshAutoClipId(false);
            renderAll();
            selectSegment(idx, false, false);
          };
          qc.appendChild(qb);
        });
        tagsWrap.appendChild(qc);
      }

      tagsWrap.appendChild(createTagAdderWidget(seg, renderAll, { isGlobal: false }));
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
    if (ctEl) state.globalMeta.clip_type = ctEl.value.trim() || "";
    var evInp = document.getElementById("segGlobalEventInput");
    if (evInp && evInp.value.trim() && state.globalMeta.events.length === 0) {
      var evResolved = ensureTagExistsOrStub("events", evInp.value.trim(), evInp.value.trim());
      if (evResolved) state.globalMeta.events = [evResolved];
    }

    var allowSubSegments = state.mediaPlatform !== "instagram";
    var approvedExisting = allowSubSegments
      ? state.segments.filter(function(s) { return s.decision === "approved" && s.origin === "existing"; })
      : [];
    var approvedNew = allowSubSegments
      ? state.segments.filter(function(s) { return s.decision === "approved" && s.origin !== "existing"; })
      : [];
    var rejectedExistingIds = allowSubSegments
      ? state.segments.filter(function(s) { return s.origin === "existing" && s.decision === "rejected"; }).map(function(s) { return s.orig_id || s.id; })
      : [];

    var assignedIds = {};
    var serializedSegments = approvedExisting.concat(approvedNew).map(function(s) {
      var finalId = s.id || "segment";
      if (assignedIds[finalId]) {
        var base = finalId.replace(/_\d+$/, "") || "segment";
        var seq = 2;
        while (assignedIds[base + "_" + seq]) seq++;
        finalId = base + "_" + seq;
      }
      assignedIds[finalId] = true;
      var out = { id: finalId, start_time: s.start_time, end_time: s.end_time };
      var descTrimmed = String(s.description || "").trim();
      if (descTrimmed) out.description = descTrimmed;
      else if (s.origin === "existing" && s.description !== undefined) out.description = "";
      if (s.songs && s.songs.length > 0) out.song = s.songs[0];
      LIST_SEGMENT_TAG_KEYS.forEach(function(k) {
        if (s[k] && s[k].length > 0) out[k] = s[k].slice();
      });
      return out;
    });

    var referenced = { bands: {}, people: {} };
    COLLECTIONS.forEach(function(c) { if (!referenced[c.key]) referenced[c.key] = {}; });
    function markPerfRef(pid) {
      var info = (state.catalogByColId.performers || {})[pid];
      var pCol = (info && info.performerCol) || "";
      if (pCol && referenced[pCol]) referenced[pCol][pid] = true;
      else { referenced.bands[pid] = true; referenced.people[pid] = true; }
    }
    ALL_TAG_KEYS.forEach(function(k) {
      (state.globalMeta[k] || []).forEach(function(v) {
        referenced[k][v] = true;
        if (k === "performers") markPerfRef(v);
      });
    });
    serializedSegments.forEach(function(seg) {
      if (seg.song) referenced.songs[seg.song] = true;
      LIST_SEGMENT_TAG_KEYS.forEach(function(k) {
        (seg[k] || []).forEach(function(v) {
          referenced[k][v] = true;
          if (k === "performers") markPerfRef(v);
        });
      });
    });

    var usedStubs = state.newStubs.filter(function(st) {
      return !!(referenced[st.collection] && referenced[st.collection][st.id]);
    });

    var globalOut = {};
    if (state.globalMeta.clip_type) globalOut.clip_type = state.globalMeta.clip_type;
    if (state.globalMeta.events.length > 0) globalOut.event = state.globalMeta.events[0];
    if (state.globalMeta.songs.length > 0) globalOut.song = state.globalMeta.songs[0];
    LIST_TOPIC_TAG_KEYS.forEach(function(k) {
      if (state.globalMeta[k] && state.globalMeta[k].length > 0) globalOut[k] = state.globalMeta[k].slice();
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
    var lines = ["# Proposed Clip Tags, Segments & Cross-References"];
    if (state.clipId) lines.push("# File: _clips/" + state.clipId + ".md");
    if (state.clipTitle) lines.push("title: " + JSON.stringify(state.clipTitle));
    if (state.mediaPlatform === "instagram" && state.instagramId) {
      lines.push("instagram_id: " + state.instagramId);
      lines.push("instagram_type: " + (state.instagramType || "p"));
    } else if (state.youtubeId) {
      lines.push("youtube_id: " + state.youtubeId);
      if (state.mode === "new" && state.clipStartTime) lines.push("start_time: " + state.clipStartTime);
      if (state.mode === "new" && state.clipEndTime) lines.push("end_time: " + state.clipEndTime);
    }
    if (payload.global.clip_type) lines.push("clip_type: " + payload.global.clip_type);
    if (payload.global.event) lines.push("event: " + payload.global.event);
    if (payload.global.song) lines.push("song: " + payload.global.song);
    LIST_TOPIC_TAG_KEYS.forEach(function(k) {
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
        if (s.song) lines.push("    song: " + s.song);
        LIST_SEGMENT_TAG_KEYS.forEach(function(k) {
          if (s[k] && s[k].length > 0) {
            lines.push("    " + k + ":");
            s[k].forEach(function(v) { lines.push("      - " + v); });
          }
        });
        if (s.description) lines.push("    description: " + JSON.stringify(s.description));
      });
    }
    if (payload.new_stubs && payload.new_stubs.length > 0) {
      lines.push("", "# New Frontmatter-Only Stub Pages (" + payload.new_stubs.length + "):");
      payload.new_stubs.forEach(function(st) {
        lines.push("#   _" + st.collection + "/" + st.id + '.md  (title: "' + st.title + '")');
      });
    }
    return lines.join("\n");
  }

  // ---------------- Google AI Studio Gemini Integration ----------------
  function getStoredGeminiKey() {
    try { return window.sessionStorage.getItem(KEY_SESSION_GEMINI) || window.localStorage.getItem(KEY_LOCAL_GEMINI) || ""; }
    catch (e) { return ""; }
  }

  function storeGeminiKey(keyVal, rememberLocal) {
    try {
      if (keyVal) window.sessionStorage.setItem(KEY_SESSION_GEMINI, keyVal);
      if (rememberLocal && keyVal) window.localStorage.setItem(KEY_LOCAL_GEMINI, keyVal);
      else window.localStorage.removeItem(KEY_LOCAL_GEMINI);
    } catch (e) {}
  }

  function forgetGeminiKey() {
    try {
      window.sessionStorage.removeItem(KEY_SESSION_GEMINI);
      window.localStorage.removeItem(KEY_LOCAL_GEMINI);
    } catch (e) {}
  }

  var MODEL_PROFILES = {
    "gemini-4-hydrogen": {
      freeTier: true, tierLabel: "Free + Paid Tier",
      strengths: "Best overall balance of visual/audio timing accuracy and speed (~20–40s); handles spotlights, MC audio, and common aerials reliably.",
      weaknesses: "Can occasionally confuse visually similar fast flips (e.g., Frankie vs. Kaye Flip) without slow-mo check."
    },
    "gemini-3.8-flash": {
      freeTier: true, tierLabel: "Free + Paid Tier",
      strengths: "Generous Free-tier quota and fast turnaround; strong backup if Hydrogen hits rate limits; solid on showcases and clear spotlight cuts.",
      weaknesses: "Slightly less nuanced than Gemini 4 on crowded jam circles or subtle solo jazz footwork transitions."
    },
    "gemini-3.5-flash-lite": {
      freeTier: true, tierLabel: "Free + Paid Tier",
      strengths: "Highest RPM/RPD quota headroom and fastest response (~10–20s); good for quick first-pass spotlight boundaries or tutorials.",
      weaknesses: "Lower visual detail recall — more likely to miss brief 2–3s aerials or misalign rapid phrase-battle switches."
    },
    "gemini-4-argon": {
      freeTier: false, tierLabel: "Paid Tier Only",
      strengths: "Stronger visual-temporal reasoning than Hydrogen for matching returning couples by attire across multi-round finals.",
      weaknesses: "0 Free-tier quota (requires Paid billing); slower and higher token cost than Hydrogen."
    },
    "gemini-4-neon": {
      freeTier: false, tierLabel: "Paid Tier Only",
      strengths: "Frontier accuracy on dense choreographed showcases, rapid aerial combinations, and MC name synthesis with fast completion.",
      weaknesses: "0 Free-tier quota (requires Paid billing); higher per-clip token cost."
    },
    "gemini-4-carbon": {
      freeTier: false, tierLabel: "Paid Tier Only",
      strengths: "Maximum visual & analytical precision for difficult historical footage, complex team routines, and ambiguous multi-couple tracking.",
      weaknesses: "0 Free-tier quota (requires Paid billing); slowest latency (deep thinking tokens) and highest cost."
    }
  };
  var DEFAULT_MODEL_ORDER = Object.keys(MODEL_PROFILES);
  var availableModelIds = DEFAULT_MODEL_ORDER.slice();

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
      "3. Identify unmistakable aerials, solo jazz steps, routines, or historical clip references with tight `start_time`–`end_time` timestamps.",
    music_recognition:
      "VIDEO TYPE — MUSIC RECOGNITION (SONG & PERFORMERS):\n" +
      "1. Listen carefully to the audio track and inspect on-stage musicians, stage banners/drumheads, MC announcements, opening title cards, and any pasted video description.\n" +
      '2. Identify the singular song title ("song") and list of performing artists/bands/soloists ("performers", drawing from both `people` and `bands`).\n' +
      "3. When one song plays for the whole clip, set `global.song` and `global.performers` (plus `new_stubs` using `collection: \"bands\"` for ensembles and `collection: \"people\"` for individual musicians/vocalists), leaving `segments` empty unless multi-song transitions occur.\n" +
      "4. When multiple songs play in sequence, create timestamped `segments` (`start_time`–`end_time`) with singular `segments[*].song` and `segments[*].performers`.\n" +
      "5. Split duets/features into separate performer entries and NEVER guess a specific cover band or performer when uncertain — leave `performers` empty if only the song title is confident, and record uncertain music/performer options in `ambiguous_candidates` with `evidence`."
  };

  function inferPromptPresetForClip() {
    var ct = String(state.globalMeta.clip_type || inferClipTypeFromTitle(state.clipTitle)).toLowerCase();
    var title = String(state.clipTitle || "").toLowerCase();
    if (ct === "tutorial" || ct === "recap") return "tutorial_recap";
    if (ct === "routine" || /\b(shim sham|big apple|tranky doo|california routine|jitterbug stroll|mama'?s stew|al\s*&\s*leon|dean collins shim sham|first stops)\b/.test(title)) return "classic_routine";
    if (ct === "performance" || /\b(showcase|classic|cabaret|choreography|exhibition|demo|performance|feather|team)\b/.test(title)) return "showcase_rehearsed";
    if (ct === "competition" || /\b(jam|battle|all[\s-]?skate|mix\s*&?\s*match|j&j)\b/.test(title)) return "competition_spotlights";
    return "social_general";
  }

  function buildEditablePromptText(presetKey, notesOverride) {
    var pKey = PROMPT_PRESET_RULES[presetKey] ? presetKey : "competition_spotlights";
    var notesVal = notesOverride !== undefined ? notesOverride : (state.pastedDescription || "");
    var existingApproved = state.segments.filter(function(s) { return s.origin === "existing" && s.decision !== "rejected"; });
    var existingSegSummary = existingApproved.length > 0
      ? "\nExisting Verified Segments Already Tagged on Clip (avoid duplicating exact ranges unless adding missing people/moves):\n" +
        existingApproved.map(function(s) { return "- " + s.id + " (" + s.start_time + "–" + s.end_time + ")"; }).join("\n") + "\n"
      : "";
    var evId = state.globalMeta.events[0] || "";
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
      (evId ? "Known Event: " + evId + "\n" : "") +
      "Reviewer Notes / Pasted Description:\n" + (notesVal.trim() || "(none)") +
      existingSegSummary
    );
  }

  function buildPromptSchemaFooter() {
    var compactCatalog = {};
    COLLECTIONS.forEach(function(c) {
      var map = state.catalogByColId[c.key] || {};
      compactCatalog[c.key] = Object.keys(map).map(function(id) { return { id: id, title: map[id].title }; });
    });
    return (
      "EXISTING SITE CATALOG (prefer exact `id` when matching existing topics/people):\n" +
      JSON.stringify(compactCatalog) + "\n\n" +
      "Return ONLY valid JSON with this exact top-level structure:\n" +
      '{\n' +
      '  "video_structure_summary": "Brief structural overview",\n' +
      '  "global": {"clip_type": "competition|performance|routine|social|tutorial|interview|recap|historical|null", "event": "event_id_or_null", "song": "song_id_or_null", "performers": [], "people": [], "routines": [], "jazz": [], "aerials": [], "historical_clips": [], "evidence": ""},\n' +
      '  "segments": [{"id": "descriptive_snake_case_id", "start_time": "2:20", "end_time": "2:40", "song": "song_id_or_null", "performers": [], "people": [], "aerials": [], "jazz": [], "routines": [], "historical_clips": [], "events": [], "evidence": ""}],\n' +
      '  "new_stubs": [{"collection": "people|events|aerials|jazz|routines|historical_clips|songs|bands", "id": "slug", "title": "Display Name"}],\n' +
      '  "ambiguous_candidates": [{"start_time": "2:40", "end_time": "3:01", "kind": "spotlight_people|move|music", "visual_cue": "", "candidate_options": [], "evidence": ""}]\n' +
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
    if (footerPre) footerPre.textContent = buildPromptSchemaFooter();
    if (!presetSel || !promptArea) return;

    if (forceReset || !state.promptPreset) {
      if (forceReset) state.promptManuallyEdited = false;
      state.promptPreset = inferPromptPresetForClip();
      presetSel.value = state.promptPreset;
    }
    if (!state.promptManuallyEdited) {
      promptArea.value = buildEditablePromptText(presetSel.value, hintsInp ? hintsInp.value : (state.pastedDescription || ""));
    }
    if (editedBadge) editedBadge.hidden = !state.promptManuallyEdited;
  }

  function getKeyFingerprint(apiKey) {
    if (!apiKey) return "";
    var h = 5381;
    for (var i = 0; i < apiKey.length; i++) h = ((h << 5) + h) ^ apiKey.charCodeAt(i);
    return "k_" + (h >>> 0).toString(16) + "_" + apiKey.length;
  }

  function loadQuotaCacheForKey(apiKey) {
    var fp = getKeyFingerprint(apiKey);
    if (!fp) return { checkedAt: 0, models: {} };
    try { return (JSON.parse(window.sessionStorage.getItem(KEY_QUOTA_CACHE) || "{}"))[fp] || { checkedAt: 0, models: {} }; }
    catch (e) { return { checkedAt: 0, models: {} }; }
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
    var now = new Date();
    var target = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 8, 0, 0));
    return target.getTime() <= now.getTime() ? target.getTime() + 86400000 : target.getTime();
  }

  function classifyQuotaFailure(httpStatus, errTxt, retryAfterHeader) {
    var combined = String(errTxt || "");
    var retrySec = (retryAfterHeader && /^\d+$/.test(String(retryAfterHeader).trim())) ? parseInt(String(retryAfterHeader).trim(), 10) : 0;
    try {
      var parsed = JSON.parse(combined);
      var errObj = Array.isArray(parsed) ? (parsed[0] && parsed[0].error) : parsed.error;
      if (errObj) {
        combined = (errObj.message || "") + " " + JSON.stringify(errObj.details || []);
        (errObj.details || []).forEach(function(d) {
          var m = d && d.retryDelay && String(d.retryDelay).match(/^(\d+(?:\.\d+)?)s$/);
          if (m) retrySec = Math.max(retrySec, Math.ceil(parseFloat(m[1])));
        });
      }
    } catch (e) {}

    if (httpStatus === 403 || httpStatus === 404) {
      return { status: "no_quota", badge: httpStatus === 404 ? "⊘ Not Available on API" : "⊘ Not Permitted on Key", permanentZero: true, cooldownUntil: 0 };
    }
    if (/limit:\s*0\b|"quota_limit_value"\s*:\s*"0"/i.test(combined)) {
      return { status: "no_quota", badge: "⊘ 0 Quota (Paid Tier Only)", permanentZero: true, cooldownUntil: 0 };
    }
    if (/PerDay|RequestsPerDay|TokensPerDay|RPD|8 hours of YouTube|daily/i.test(combined)) {
      return { status: "no_quota", badge: "⊘ No Daily Quota Left (resets midnight PT)", permanentZero: false, cooldownUntil: nextMidnightPacificMs() };
    }
    var waitS = retrySec > 0 ? retrySec : 60;
    return { status: "no_quota", badge: "⊘ Rate Limit Reached (retry ~" + waitS + "s)", permanentZero: false, cooldownUntil: Date.now() + waitS * 1000 };
  }

  function isModelQuotaBlocked(qInfo) {
    return !!(qInfo && qInfo.status === "no_quota" && (qInfo.permanentZero || !qInfo.cooldownUntil || qInfo.cooldownUntil > Date.now()));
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

  function renderGeminiModelCards(checkingMap) {
    var container = document.getElementById("segGeminiModelCards");
    var modelSel = document.getElementById("segGeminiModel");
    var keyInp = document.getElementById("segGeminiApiKey");
    var btnRun = document.getElementById("segBtnRunGemini");
    if (!container || !modelSel) return;

    var apiKey = (keyInp ? keyInp.value : "").trim();
    var cache = loadQuotaCacheForKey(apiKey);
    var currentVal = modelSel.value || "gemini-4-hydrogen";
    if (isModelQuotaBlocked(cache.models[currentVal])) {
      var fallback = availableModelIds.find(function(nm) { return !isModelQuotaBlocked(cache.models[nm]); });
      if (fallback) currentVal = fallback;
    }

    modelSel.innerHTML = "";
    availableModelIds.forEach(function(nm) {
      var o = document.createElement("option");
      o.value = nm;
      o.textContent = nm;
      modelSel.appendChild(o);
    });
    if (availableModelIds.indexOf(currentVal) !== -1) modelSel.value = currentVal;

    container.innerHTML = "";
    var anySelectable = false;

    availableModelIds.forEach(function(nm) {
      var prof = MODEL_PROFILES[nm] || {
        freeTier: true, tierLabel: "Gemini Multimodal",
        strengths: "Supports multimodal video + audio understanding on the Interactions API.",
        weaknesses: "Unprofiled model variant; verify timestamp precision during review."
      };
      var qInfo = cache.models[nm];
      var isChecking = !!(checkingMap && checkingMap[nm]);
      var blocked = !isChecking && isModelQuotaBlocked(qInfo);
      if (!blocked) anySelectable = true;

      var card = document.createElement("label");
      card.className = "seg-model-card" + (blocked ? " is-no-quota" : "") + (!blocked && nm === currentVal ? " is-selected" : "");

      var radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "segGeminiModelChoice";
      radio.value = nm;
      radio.disabled = blocked;
      radio.checked = !blocked && nm === currentVal;
      radio.onchange = function() {
        if (!blocked) { modelSel.value = nm; renderGeminiModelCards(); }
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
        var remWait = qInfo.cooldownUntil && !qInfo.permanentZero ? Math.max(1, Math.round((qInfo.cooldownUntil - Date.now()) / 1000)) : 0;
        qPill.textContent = (remWait > 0 && remWait < 3600) ? ("⊘ Rate Limit (retry ~" + remWait + "s)") : (qInfo.badge || "⊘ No Quota Left");
      } else if (qInfo && qInfo.status === "ok") {
        qPill.className = "seg-quota-pill seg-quota-pill--ok";
        var tokFmt = qInfo.tokens >= 1000 ? (qInfo.tokens / 1000).toFixed(1) + "k tok" : qInfo.tokens + " tok";
        qPill.textContent = "● Quota Available" + (qInfo.runs > 0 ? " · " + qInfo.runs + " run" + (qInfo.runs === 1 ? "" : "s") + " (" + tokFmt + " used)" : "");
      } else {
        qPill.className = "seg-quota-pill seg-quota-pill--unknown";
        qPill.textContent = apiKey ? "Click Check Quota" : "Enter API key to check";
      }
      badges.appendChild(qPill);
      top.appendChild(nameSpan);
      top.appendChild(badges);

      var notes = document.createElement("div");
      notes.className = "seg-model-card__notes";
      notes.innerHTML = "<strong>Strengths:</strong> " + escapeHtml(prof.strengths) + "<br><strong>Weaknesses:</strong> " + escapeHtml(prof.weaknesses);

      main.appendChild(top);
      main.appendChild(notes);
      card.appendChild(radio);
      card.appendChild(main);
      container.appendChild(card);
    });

    if (btnRun && !state.geminiAbortCtrl) btnRun.disabled = !anySelectable;
  }

  function extractInteractionText(interaction) {
    if (typeof interaction.output_text === "string" && interaction.output_text.trim()) return interaction.output_text.trim();
    var chunks = [];
    (interaction.steps || []).forEach(function(step) {
      if (step.type === "model_output") {
        (step.content || []).forEach(function(c) { if (c.type === "text" && c.text) chunks.push(String(c.text)); });
      }
    });
    if (chunks.length === 0 && Array.isArray(interaction.outputs)) {
      interaction.outputs.forEach(function(out) {
        if (out && out.type === "text" && out.text) chunks.push(String(out.text));
        else if (out && Array.isArray(out.content)) {
          out.content.forEach(function(c) { if (c && c.type === "text" && c.text) chunks.push(String(c.text)); });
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
      if (errObj && errObj.message) msg = errObj.message;
    } catch (e) {}
    return "Gemini API HTTP " + status + ": " + (msg || String(errTxt || "").trim().slice(0, 320));
  }

  function mergeGeminiAnalysisIntoState(analysis) {
    if (!analysis || typeof analysis !== "object") return 0;

    (analysis.new_stubs || []).forEach(function(st) {
      if (st && st.collection && (st.id || st.title)) ensureTagExistsOrStub(st.collection, st.id || st.title, st.title || st.id);
    });

    var g = analysis.global || {};
    if (g.clip_type && !state.globalMeta.clip_type) state.globalMeta.clip_type = g.clip_type;
    if (g.event && state.globalMeta.events.length === 0) {
      var evId = ensureTagExistsOrStub("events", g.event, g.event);
      if (evId) state.globalMeta.events = [evId];
    }
    var gSongRaw = g.song || (Array.isArray(g.songs) ? g.songs[0] : "");
    if (gSongRaw && String(gSongRaw).toLowerCase() !== "null" && state.globalMeta.songs.length === 0) {
      var sId = ensureTagExistsOrStub("songs", gSongRaw, gSongRaw);
      if (sId) state.globalMeta.songs = [sId];
    }
    var gLegacyBand = g.band || (Array.isArray(g.bands) ? g.bands[0] : "");
    if (gLegacyBand && String(gLegacyBand).toLowerCase() !== "null") {
      var lbId = ensureTagExistsOrStub("performers", gLegacyBand, gLegacyBand);
      if (lbId && state.globalMeta.performers.indexOf(lbId) === -1) state.globalMeta.performers.push(lbId);
    }
    LIST_TOPIC_TAG_KEYS.forEach(function(k) {
      (g[k] || []).forEach(function(v) {
        var rid = ensureTagExistsOrStub(k, v, v);
        if (rid && state.globalMeta[k].indexOf(rid) === -1) state.globalMeta[k].push(rid);
      });
    });

    var addedCount = 0;
    (analysis.segments || []).forEach(function(cand, i) {
      if (!cand || cand.start_time === undefined || cand.end_time === undefined) return;
      var stSec = parseSec(cand.start_time), etSec = parseSec(cand.end_time);
      if (etSec <= stSec) etSec = stSec + 3;
      var candSong = cand.song || (Array.isArray(cand.songs) ? cand.songs[0] : "");
      var candPerfs = Array.isArray(cand.performers) ? cand.performers.slice() : [];
      var candBand = cand.band || (Array.isArray(cand.bands) ? cand.bands[0] : "");
      if (candSong && String(candSong).toLowerCase() === "null") candSong = "";
      if (candBand && String(candBand).toLowerCase() !== "null") candPerfs.push(candBand);
      var cat = (cand.people && cand.people.length > 0 && !cand.aerials && !cand.jazz && !cand.routines && !candSong && candPerfs.length === 0) ? "spotlight" : "move";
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
      if (candSong) {
        var rsId = ensureTagExistsOrStub("songs", candSong, candSong);
        if (rsId) segItem.songs = [rsId];
      }
      LIST_SEGMENT_TAG_KEYS.forEach(function(k) {
        if (Array.isArray(cand[k]) && cand[k].length > 0) {
          segItem[k] = cand[k].map(function(v) { return ensureTagExistsOrStub(k, v, v); }).filter(Boolean);
        }
      });
      if (candPerfs.length > 0 && (!segItem.performers || segItem.performers.length === 0)) {
        segItem.performers = candPerfs.map(function(v) { return ensureTagExistsOrStub("performers", v, v); }).filter(Boolean);
      }
      segItem.id = suggestSegmentId(segItem);
      state.segments.push(segItem);
      addedCount++;
    });

    (analysis.ambiguous_candidates || []).forEach(function(amb, j) {
      if (!amb || amb.start_time === undefined || amb.end_time === undefined) return;
      var stSec = parseSec(amb.start_time), etSec = parseSec(amb.end_time);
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
    maybeRefreshAutoClipId(false);
    renderGlobalPanel(false);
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
          clip_type: { type: "string" }, event: { type: "string" },
          people: { type: "array", items: { type: "string" } },
          routines: { type: "array", items: { type: "string" } },
          jazz: { type: "array", items: { type: "string" } },
          aerials: { type: "array", items: { type: "string" } },
          historical_clips: { type: "array", items: { type: "string" } },
          song: { type: "string" },
          performers: { type: "array", items: { type: "string" } },
          evidence: { type: "string" }
        }
      },
      segments: {
        type: "array",
        items: {
          type: "object",
          properties: {
            id: { type: "string" }, start_time: { type: "string" }, end_time: { type: "string" },
            people: { type: "array", items: { type: "string" } },
            aerials: { type: "array", items: { type: "string" } },
            jazz: { type: "array", items: { type: "string" } },
            routines: { type: "array", items: { type: "string" } },
            historical_clips: { type: "array", items: { type: "string" } },
            song: { type: "string" },
            performers: { type: "array", items: { type: "string" } },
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
          properties: { collection: { type: "string" }, id: { type: "string" }, title: { type: "string" } },
          required: ["collection", "id", "title"]
        }
      },
      ambiguous_candidates: {
        type: "array",
        items: {
          type: "object",
          properties: {
            start_time: { type: "string" }, end_time: { type: "string" }, kind: { type: "string" },
            visual_cue: { type: "string" }, candidate_options: { type: "array", items: { type: "string" } }, evidence: { type: "string" }
          },
          required: ["start_time", "end_time"]
        }
      }
    },
    required: ["segments"]
  };

  function parseJsonFromModelText(rawText) {
    var cleaned = String(rawText || "").replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/i, "").trim();
    if (!cleaned) throw new Error("Gemini returned an empty output.");
    try { return JSON.parse(cleaned); }
    catch (firstErr) {
      var fb = cleaned.indexOf("{"), lb = cleaned.lastIndexOf("}");
      if (fb !== -1 && lb > fb) return JSON.parse(cleaned.slice(fb, lb + 1));
      throw firstErr;
    }
  }

  async function readGeminiInteractionStream(resp, onStageChange, onUsageReport) {
    var contentType = String(resp.headers.get("content-type") || "").toLowerCase();
    if (contentType.indexOf("event-stream") === -1 || !resp.body || !resp.body.getReader) {
      var fullObj = await resp.json();
      if (fullObj && fullObj.usage && fullObj.usage.total_tokens && onUsageReport) onUsageReport(fullObj.usage.total_tokens);
      if (fullObj && (fullObj.status === "failed" || fullObj.status === "cancelled" || fullObj.status === "incomplete" || fullObj.status === "budget_exceeded")) {
        var failDetail = (fullObj.error && fullObj.error.message) || (Array.isArray(fullObj.errors) && fullObj.errors[0] && fullObj.errors[0].message) || fullObj.status;
        throw new Error("Gemini interaction ended with status " + fullObj.status + ": " + failDetail);
      }
      return extractInteractionText(fullObj);
    }

    var reader = resp.body.getReader();
    var decoder = new TextDecoder("utf-8");
    var buffer = "", textChunks = [], totalChars = 0, completedInteraction = null;

    function processSseBlock(block) {
      if (!block.trim()) return;
      var eventName = "", dataLines = [];
      block.split(/\r?\n/).forEach(function(line) {
        if (line.indexOf("event:") === 0) eventName = line.slice(6).trim();
        else if (line.indexOf("data:") === 0) dataLines.push(line.slice(5).trimStart());
      });
      var dataStr = dataLines.join("\n").trim();
      if (!dataStr || dataStr === "[DONE]") return;
      var evt;
      try { evt = JSON.parse(dataStr); } catch (e) { return; }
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
      if (et === "step.start" && evt.step && onStageChange) {
        if (evt.step.type === "thought") onStageChange("Gemini is watching video & reasoning");
        else if (evt.step.type === "model_output") onStageChange("Generating segment proposals");
      } else if (et === "step.delta" && evt.delta) {
        if (evt.delta.type === "text" && evt.delta.text) {
          var chunkStr = String(evt.delta.text);
          textChunks.push(chunkStr);
          totalChars += chunkStr.length;
          if (onStageChange) onStageChange("Receiving segment proposals (" + totalChars + " chars)");
        } else if (evt.delta.type === "thought_summary" && onStageChange) {
          onStageChange("Gemini is analyzing video timeline");
        }
      } else if (et === "content.delta" && evt.delta && evt.delta.text) {
        var legacyChunk = String(evt.delta.text);
        textChunks.push(legacyChunk);
        totalChars += legacyChunk.length;
      } else if (et === "interaction.completed" && evt.interaction) {
        completedInteraction = evt.interaction;
        if (evt.interaction.usage && evt.interaction.usage.total_tokens && onUsageReport) onUsageReport(evt.interaction.usage.total_tokens);
        if (evt.interaction.status === "failed") throw new Error("Gemini interaction ended with status failed: " + ((evt.interaction.error && evt.interaction.error.message) || "failed"));
      } else if (et === "interaction.status_update" && evt.status === "failed") {
        throw new Error("Gemini interaction ended with status failed: " + ((evt.error && evt.error.message) || "failed"));
      }
    }

    while (true) {
      var step = await reader.read();
      if (step.done) break;
      buffer += decoder.decode(step.value, { stream: true });
      var parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() || "";
      parts.forEach(processSseBlock);
    }
    buffer += decoder.decode();
    if (buffer.trim()) processSseBlock(buffer);

    return textChunks.join("").trim() || (completedInteraction ? extractInteractionText(completedInteraction) : "");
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
    if (!apiKey || !state.youtubeId) {
      statusEl.hidden = false;
      statusEl.className = "seg-banner seg-banner--err";
      statusEl.textContent = !apiKey ? "Please paste your Google AI Studio API key." : "No YouTube video selected.";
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

    var startedAt = Date.now(), reportedTokens = 0;
    var currentStageMsg = "Connecting & loading YouTube video in Gemini (" + model + ")";
    function renderProgressNow() {
      statusEl.hidden = false;
      statusEl.className = "seg-banner seg-banner--info";
      statusEl.textContent = currentStageMsg + " (" + Math.round((Date.now() - startedAt) / 1000) + "s)…";
    }
    function setStage(msg) { currentStageMsg = msg; renderProgressNow(); }
    var progressInterval = setInterval(renderProgressNow, 1000);

    async function executeYoutubeInteraction(useStructuredFormat) {
      var reqBody = {
        model: model,
        input: [
          { type: "video", uri: "https://www.youtube.com/watch?v=" + state.youtubeId },
          { type: "text", text: buildBrowserGeminiPrompt() }
        ],
        stream: true
      };
      if (useStructuredFormat) reqBody.response_format = { type: "text", mime_type: "application/json", schema: GEMINI_RESPONSE_SCHEMA };

      var resp = await fetch("https://generativelanguage.googleapis.com/v1beta/interactions", {
        method: "POST",
        headers: { "x-goog-api-key": apiKey, "Content-Type": "application/json" },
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
      return await readGeminiInteractionStream(resp, setStage, function(toks) { reportedTokens = toks; });
    }

    try {
      renderProgressNow();
      var rawText = "";
      try {
        rawText = await executeYoutubeInteraction(true);
      } catch (firstErr) {
        var firstMsg = String(firstErr && firstErr.message ? firstErr.message : firstErr);
        if (firstErr && firstErr.isQuotaError) {
          recordModelQuotaFailure(apiKey, model, 429, firstErr.rawQuotaPayload || firstMsg, "");
          throw firstErr;
        }
        if (!ctrl.signal.aborted && /problem processing your request|response_format|schema|INVALID_ARGUMENT/i.test(firstMsg) && !/API key|API_KEY|PERMISSION_DENIED|UNAUTHENTICATED|429|quota/i.test(firstMsg)) {
          setStage("Retrying YouTube video analysis in standard JSON mode");
          rawText = await executeYoutubeInteraction(false);
        } else {
          throw firstErr;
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
      var fp = state.segments.findIndex(function(s) { return s.decision === "pending"; });
      if (fp >= 0) selectSegment(fp, false, true);
    } catch (err) {
      if (err && err.isQuotaError) recordModelQuotaFailure(apiKey, model, 429, err.rawQuotaPayload || err.message, "");
      var errMsg = String(err && err.message ? err.message : err);
      if (ctrl.signal.aborted || err.name === "AbortError") errMsg = "Cancelled by reviewer.";
      else if (/NetworkError|Failed to fetch|Load failed/i.test(errMsg)) {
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
        headers: { "x-goog-api-key": apiKey, "Content-Type": "application/json" },
        body: JSON.stringify({ model: modelName, input: "ok", generation_config: { max_output_tokens: 16 }, store: false })
      });
      if (resp.ok) return { status: "ok", badge: "● Quota Available", permanentZero: false, cooldownUntil: 0 };
      return classifyQuotaFailure(resp.status, await resp.text(), resp.headers.get("retry-after"));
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
      if (forceRefresh && statusEl) {
        statusEl.hidden = false;
        statusEl.className = "seg-banner seg-banner--err";
        statusEl.textContent = "Enter your Google AI Studio API key first to check available models & quota.";
      }
      return;
    }

    var existingCache = loadQuotaCacheForKey(apiKey);
    if (!forceRefresh && existingCache.checkedAt && (Date.now() - existingCache.checkedAt) < 600000) {
      renderGeminiModelCards();
      return;
    }

    if (btnFetch) btnFetch.disabled = true;
    try {
      var resp = await fetch("https://generativelanguage.googleapis.com/v1beta/models", { headers: { "x-goog-api-key": apiKey } });
      if (!resp.ok) throw new Error(formatGeminiHttpError(resp.status, await resp.text()));
      var data = await resp.json();
      var discovered = DEFAULT_MODEL_ORDER.slice();
      (data.models || []).forEach(function(m) {
        var nm = String(m.name || "").replace(/^models\//, "");
        if (/^gemini-(4|3\.8|3\.6|3\.5)/i.test(nm) && !/embedding|tts|imagen|veo|live|transcribe|image|audio|customtools/i.test(nm) && discovered.indexOf(nm) === -1) {
          discovered.push(nm);
        }
      });
      availableModelIds = discovered;

      var checkingMap = {};
      availableModelIds.forEach(function(nm) { checkingMap[nm] = true; });
      renderGeminiModelCards(checkingMap);

      var probeResults = await Promise.all(availableModelIds.map(function(nm) {
        return probeSingleModelQuota(apiKey, nm).then(function(res) { return { model: nm, result: res }; });
      }));

      var updatedCache = loadQuotaCacheForKey(apiKey);
      updatedCache.checkedAt = Date.now();
      var okCount = 0;
      probeResults.forEach(function(item) {
        var prevInfo = updatedCache.models[item.model] || {};
        item.result.runs = prevInfo.runs || 0;
        item.result.tokens = prevInfo.tokens || 0;
        updatedCache.models[item.model] = item.result;
        if (!isModelQuotaBlocked(item.result) && item.result.status === "ok") okCount++;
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

  // ---------------- Unified Source Lifecycle (Empty / Existing / New) ----------------
  function mergeGlobalMetaTags(base, incoming) {
    var out = normalizeGlobalMeta(base);
    if (!incoming) return out;
    var inc = normalizeGlobalMeta(incoming);
    if (inc.clip_type && !out.clip_type) out.clip_type = inc.clip_type;
    if (inc.events.length > 0 && out.events.length === 0) out.events = inc.events.slice(0, 1);
    TOPIC_TAG_KEYS.forEach(function(k) {
      inc[k].forEach(function(id) { if (out[k].indexOf(id) === -1) out[k].push(id); });
    });
    return out;
  }

  function finishSourceRender(ytStartSec) {
    var banner = document.getElementById("segStatusBanner");
    if (banner) banner.hidden = true;
    syncVideoStageUi();
    if (state.mediaPlatform === "youtube" && state.youtubeId) {
      ensureYtPlayer(state.youtubeId, ytStartSec || 0);
    } else if (state.mediaPlatform === "instagram" && state.instagramId) {
      renderInstagramStage(state.instagramId, state.instagramType);
    } else if (state.ytPlayer && state.ytReady && typeof state.ytPlayer.pauseVideo === "function") {
      try { state.ytPlayer.pauseVideo(); } catch (e) {}
    }
    renderInfoPane();
    renderGlobalPanel(false);
    renderAll();
    if (state.segments.length > 0) selectSegment(0, false, false);
  }

  function setEmptyMode(nextMode) {
    var wasExisting = state.mode === "existing";
    state.mode = nextMode === "existing" ? "existing" : "new";
    state.currentClipObj = null;
    state.mediaPlatform = "";
    state.youtubeId = "";
    state.instagramId = "";
    state.instagramType = "p";
    state.clipId = "";
    state.clipTitle = "";
    state.clipUrl = "";
    state.channelName = "";
    state.clipStartTime = "";
    state.clipEndTime = "";
    state.uploadDate = "";
    state.wholeClipPreviewStopSec = null;
    state.segments = [];
    state.decisionHistory = [];
    state.activeFilter = "all";
    updateUndoBtn();

    if (state.mode === "existing" || wasExisting) {
      state.newStubs = [];
      state.globalMeta = emptyGlobalMeta();
      state.autoClipType = false;
      state.autoEvent = false;
      rebuildCatalogIndex();
    }
    state.origSnapshotJson = JSON.stringify(buildSegmentsPayload());
    var ind = document.getElementById("segSaveIndicator");
    if (ind) ind.textContent = "";
    finishSourceRender(0);
  }

  function loadExistingClip(clipObj, skipSavedDraft) {
    if (!clipObj || (!clipObj.yt && !clipObj.ig)) return;
    state.currentClipObj = clipObj;
    state.mode = "existing";
    state.mediaPlatform = clipObj.yt ? "youtube" : "instagram";
    state.clipId = clipObj.id;
    state.youtubeId = clipObj.yt || "";
    state.instagramId = clipObj.ig || "";
    state.instagramType = clipObj.igt || "p";
    state.clipStartTime = "";
    state.clipEndTime = "";
    state.clipTitle = clipObj.t || clipObj.id;
    state.clipUrl = clipObj.u || "";
    state.channelName = "";
    state.pastedDescription = "";
    state.promptPreset = "";
    state.promptManuallyEdited = false;
    state.autoClipType = false;
    state.autoEvent = false;
    state.newStubs = [];
    state.decisionHistory = [];
    state.activeFilter = "all";
    updateUndoBtn();

    state.globalMeta = normalizeGlobalMeta({
      clip_type: clipObj.ct || "",
      events: clipObj.ev ? [clipObj.ev] : [],
      people: clipObj.people,
      routines: clipObj.routines,
      jazz: clipObj.jazz,
      aerials: clipObj.aerials,
      historical_clips: clipObj.historical_clips,
      song: clipObj.song,
      performers: clipObj.performers,
      band: clipObj.band,
      songs: clipObj.songs,
      bands: clipObj.bands
    });

    state.segments = state.mediaPlatform === "youtube"
      ? (clipObj.segments || []).map(function(ex, idx) {
          var stSec = parseSec(ex.start_time), etSec = parseSec(ex.end_time);
          var sid = String(ex.id || ("existing_" + (idx + 1)));
          var exSong = ex.song || (Array.isArray(ex.songs) ? ex.songs[0] : "");
          var exPerfs = Array.isArray(ex.performers) ? ex.performers.map(String) : [];
          var exBand = ex.band || (Array.isArray(ex.bands) ? ex.bands[0] : "");
          if (exPerfs.length === 0 && exBand) exPerfs = [String(exBand)];
          var item = {
            id: sid, orig_id: sid, _idAuto: false,
            start_time: formatMMSS(stSec),
            end_time: formatMMSS(etSec > stSec ? etSec : stSec + 3),
            origin: "existing",
            category: (ex.people && ex.people.length > 0 && !ex.aerials && !ex.jazz && !ex.routines && !exSong && exPerfs.length === 0) ? "spotlight" : "move",
            decision: "approved",
            description: String(ex.description || ex.note || ""),
            evidence: "Existing segment in archive"
          };
          if (exSong) item.songs = [String(exSong)];
          LIST_SEGMENT_TAG_KEYS.forEach(function(k) {
            if (ex[k]) item[k] = Array.isArray(ex[k]) ? ex[k].slice() : [String(ex[k])];
          });
          if (exPerfs.length > 0 && (!item.performers || item.performers.length === 0)) item.performers = exPerfs;
          return item;
        })
      : [];

    rebuildCatalogIndex();
    state.origSnapshotJson = JSON.stringify(buildSegmentsPayload());

    var ind = document.getElementById("segSaveIndicator");
    if (ind) ind.textContent = "";
    if (!skipSavedDraft) {
      var draft = loadLocalDraftIfAny();
      if (draft && (Array.isArray(draft.segments) || draft.globalMeta)) {
        state.globalMeta = draft.globalMeta ? normalizeGlobalMeta(draft.globalMeta) : state.globalMeta;
        state.segments = state.mediaPlatform === "youtube" && Array.isArray(draft.segments) ? draft.segments : [];
        state.newStubs = draft.newStubs || [];
        state.pastedDescription = draft.pastedDescription || "";
        rebuildCatalogIndex();
        if (ind) ind.textContent = "Restored local draft";
      }
    }

    finishSourceRender(0);
    if (state.mediaPlatform === "youtube") {
      var ytId = state.youtubeId;
      fetchMediaOembed("youtube", ytId).then(function(d) {
        if (d && state.mode === "existing" && state.youtubeId === ytId) {
          if (d.author) state.channelName = d.author;
          renderInfoPane();
          if (!state.promptManuallyEdited) syncGeminiPromptUi(false);
        }
      });
    }
  }

  function setNewMediaSource(opts) {
    var o = opts || {};
    var nextPlatform = o.platform === "instagram" ? "instagram" : (o.platform === "youtube" ? "youtube" : "");
    if (!nextPlatform) { setEmptyMode("new"); return; }

    var wasNewMode = state.mode === "new";
    var prevKey = state.mediaPlatform === "youtube" ? ("yt:" + state.youtubeId) : (state.mediaPlatform === "instagram" ? ("ig:" + state.instagramId) : "");
    var nextKey = nextPlatform === "youtube" ? ("yt:" + (o.youtubeId || "")) : ("ig:" + (o.instagramId || ""));
    var isDifferentVideo = prevKey !== nextKey;

    var preservedGlobal = (wasNewMode && !o.forceReset) ? normalizeGlobalMeta(state.globalMeta) : emptyGlobalMeta();
    var preservedStubs = (wasNewMode && !o.forceReset) ? state.newStubs.slice() : [];

    state.currentClipObj = null;
    state.mode = "new";
    state.mediaPlatform = nextPlatform;
    state.youtubeId = nextPlatform === "youtube" ? (o.youtubeId || "") : "";
    state.instagramId = nextPlatform === "instagram" ? (o.instagramId || "") : "";
    state.instagramType = nextPlatform === "instagram" ? (o.instagramType || "p") : "p";
    if (o.clipId !== undefined) state.clipId = o.clipId;
    if (o.title !== undefined) state.clipTitle = o.title;
    if (o.startTime !== undefined) state.clipStartTime = o.startTime;
    if (o.endTime !== undefined) state.clipEndTime = o.endTime;
    if (o.authorName) state.channelName = o.authorName;
    else if (isDifferentVideo) state.channelName = "";
    state.clipUrl = "";

    if (isDifferentVideo || o.forceReset || !wasNewMode) {
      state.segments = [];
      state.decisionHistory = [];
      state.activeFilter = "all";
      state.promptPreset = "";
      state.promptManuallyEdited = false;
      updateUndoBtn();
    }

    state.newStubs = preservedStubs;
    state.globalMeta = preservedGlobal;
    rebuildCatalogIndex();

    if ((isDifferentVideo || !wasNewMode) && !o.forceReset) {
      var draft = loadLocalDraftIfAny();
      if (draft && (Array.isArray(draft.segments) || draft.globalMeta)) {
        (draft.newStubs || []).forEach(function(st) {
          if (!state.newStubs.some(function(x) { return x.collection === st.collection && x.id === st.id; })) {
            state.newStubs.push(st);
          }
        });
        rebuildCatalogIndex();
        state.globalMeta = mergeGlobalMetaTags(draft.globalMeta, preservedGlobal);
        state.segments = nextPlatform === "youtube" && Array.isArray(draft.segments) ? draft.segments : [];
        state.pastedDescription = draft.pastedDescription || state.pastedDescription || "";
      }
    }

    applyInferredClipMeta(o.inferredClipType, o.inferredEvent, !!o.forceReset);
    state.origSnapshotJson = "";
    finishSourceRender(isDifferentVideo && state.clipStartTime ? parseSec(state.clipStartTime) : 0);
  }

  function addGlobalTag(col, rawIdOrTitle, explicitTitle, isAuto) {
    var normCol = col === "historical_figures" ? "people" : col;
    if (normCol === "bands") {
      var bResolved = ensureTagExistsOrStub("bands", rawIdOrTitle, explicitTitle);
      if (!bResolved) return "";
      if (state.globalMeta.performers.indexOf(bResolved) === -1) state.globalMeta.performers.push(bResolved);
      saveLocalDraft();
      maybeRefreshAutoClipId(false);
      renderGlobalPanel(false);
      renderAll();
      return bResolved;
    }
    if (!COLLECTIONS.some(function(c) { return c.key === normCol; })) return "";
    var resolved = ensureTagExistsOrStub(normCol, rawIdOrTitle, explicitTitle);
    if (!resolved) return "";
    if (normCol === "events") {
      state.globalMeta.events = [resolved];
      state.autoEvent = !!isAuto;
    } else if (normCol === "songs") {
      state.globalMeta[normCol] = [resolved];
    } else {
      if (!state.globalMeta[normCol]) state.globalMeta[normCol] = [];
      if (state.globalMeta[normCol].indexOf(resolved) === -1) state.globalMeta[normCol].push(resolved);
    }
    saveLocalDraft();
    maybeRefreshAutoClipId(false);
    renderGlobalPanel(false);
    renderAll();
    return resolved;
  }

  function setPreferredCollection(col) {
    var normCol = col === "historical_figures" ? "people" : col;
    if (COLLECTIONS.some(function(c) { return c.key === normCol; })) {
      state.defaultTagCollection = normCol;
      renderGlobalPanel(false);
    }
  }

  function hasAnyPayloadData() {
    var payload = buildSegmentsPayload();
    return payload.segments.length > 0 || payload.new_stubs.length > 0 || Object.keys(payload.global).length > 0;
  }

  function hasApprovedChanges() {
    return JSON.stringify(buildSegmentsPayload()) !== state.origSnapshotJson;
  }

  function validateBeforeSubmit(isEditSegmentsMode) {
    if (isEditSegmentsMode && !state.currentClipObj) {
      return { ok: false, message: "Please select an existing clip from the dropdown above." };
    }
    if (state.mediaPlatform === "youtube") {
      for (var i = 0; i < state.segments.length; i++) {
        var s = state.segments[i];
        if (s.decision !== "approved") continue;
        if (parseSec(s.end_time) <= parseSec(s.start_time)) {
          return { ok: false, message: 'Segment "' + s.id + '" has End Time (' + s.end_time + ") <= Start Time (" + s.start_time + ")." };
        }
        if (s.origin !== "existing") {
          var hasTag = ALL_TAG_KEYS.some(function(k) { return Array.isArray(s[k]) && s[k].length > 0; });
          if (!hasTag) return { ok: false, message: 'Approved segment "' + s.id + '" (' + s.start_time + "–" + s.end_time + ") needs at least one person or topic tag." };
        }
      }
    }
    if (isEditSegmentsMode && !hasApprovedChanges()) {
      return { ok: false, message: "No tag or segment changes yet. Add or update a whole-clip tag (such as a person or event) or segment before submitting." };
    }
    if (state.mediaPlatform === "youtube") {
      var pendingCount = state.segments.filter(function(s) { return s.category !== "spotlight" && s.decision === "pending"; }).length;
      if (pendingCount > 0) {
        var ok = window.confirm(pendingCount + " candidate move detection(s) are still marked 'Needs Verification' and will NOT be included.\n\nProceed with only the ✓ Approved items?");
        if (!ok) return { ok: false, message: "Review remaining pending detections or mark them ✓ Approve / ✕ Reject." };
      }
    }
    return { ok: true };
  }

  // ---------------- Source Card Controls (URL Input, Existing Clip Selector & Prefill) ----------------
  function getCurrentFormMode() {
    var checked = document.querySelector('input[name="clipMode"]:checked');
    return (checked && checked.value) || "new";
  }

  function getSelectedExistingClipId() {
    var sel = document.getElementById("existingClipSelect");
    return (sel && sel.value) ? sel.value.trim() : "";
  }

  function setYtStatus(text, statusState) {
    var el = document.getElementById("ytFetchStatus");
    if (!el) return;
    el.className = "yt-fetch-status" + (statusState ? " yt-fetch-status--" + statusState : "");
    if (statusState === "loading") {
      el.innerHTML = '<span class="yt-spinner" aria-hidden="true"></span><span>' + escapeHtml(text) + "</span>";
    } else {
      el.textContent = text;
    }
  }

  function renderExistingClipOptions(filterText, preserveVal) {
    var sel = document.getElementById("existingClipSelect");
    if (!sel) return;
    var pool = state.clips;
    var q = String(filterText || "").trim().toLowerCase();
    var currentVal = preserveVal !== undefined ? preserveVal : sel.value;

    sel.innerHTML = "";
    var defaultOpt = document.createElement("option");
    defaultOpt.value = "";
    defaultOpt.textContent = "-- Select an Existing Clip (" + pool.length + " in archive) --";
    sel.appendChild(defaultOpt);

    var matchCount = 0, singleMatchId = "";
    pool.forEach(function(c) {
      if (q && ((c.t || "") + " " + (c.id || "") + " " + (c.yt || "") + " " + (c.ig || "")).toLowerCase().indexOf(q) === -1) return;
      var opt = document.createElement("option");
      opt.value = c.id;
      var badges = (c.ig && !c.yt ? " · Instagram" : "") + (Array.isArray(c.segments) && c.segments.length ? " · " + c.segments.length + " seg" : "");
      opt.textContent = c.t + " (" + c.id + badges + ")";
      sel.appendChild(opt);
      matchCount++;
      singleMatchId = c.id;
    });

    if (q) {
      defaultOpt.textContent = matchCount === 0
        ? "-- No matching clips found --"
        : "-- Select from " + matchCount + " matching clip" + (matchCount === 1 ? "" : "s") + " --";
    }
    if (currentVal && Array.from(sel.options).some(function(o) { return o.value === currentVal; })) {
      sel.value = currentVal;
    } else if (q && matchCount === 1) {
      sel.value = singleMatchId;
    }
  }

  function switchToMode(modeVal) {
    var targetVal = modeVal === "link-existing" ? "edit-segments" : modeVal;
    var radio = document.querySelector('input[name="clipMode"][value="' + targetVal + '"]');
    if (radio) {
      radio.checked = true;
      radio.dispatchEvent(new Event("change"));
    }
  }

  function syncEditSegmentsSelection(applyPendingContextTag) {
    if (getCurrentFormMode() !== "edit-segments") return;
    var val = getSelectedExistingClipId();
    var clipObj = val ? state.clipById[val.toLowerCase()] : null;
    if (clipObj && (clipObj.yt || clipObj.ig)) {
      loadExistingClip(clipObj, false);
      if (applyPendingContextTag && state.contextRefPage) {
        var rp = state.contextRefPage;
        addGlobalTag(rp.c, rp.c === "events" && rp.eid ? rp.eid : rp.s, rp.t, false);
      }
    } else {
      setEmptyMode("existing");
    }
  }

  function renderExistingClipsForMedia(platform, mediaId) {
    var notice = document.getElementById("existingVideoClipsNotice");
    var heading = document.getElementById("existingVideoClipsHeading");
    var list = document.getElementById("existingVideoClipsList");
    if (!notice || !heading || !list) return;
    var matches = state.clipsByMediaKey[platform + ":" + mediaId] || [];
    if (!matches.length) {
      notice.style.display = "none";
      list.innerHTML = "";
      return;
    }

    var sourceLabel = platform === "instagram" ? "Instagram post/Reel" : "YouTube video";
    heading.textContent = "ℹ️ This " + sourceLabel + " already has " + matches.length + " clip" + (matches.length === 1 ? "" : "s") + " in the Lindy Collection archive:";
    list.innerHTML = "";

    matches.forEach(function(c) {
      var chip = document.createElement("span");
      chip.className = "yt-existing-chip";

      var link = document.createElement("a");
      link.href = c.u;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = c.t || c.id;
      chip.appendChild(link);

      if (platform !== "instagram" && (c.st !== undefined || c.et !== undefined)) {
        var timeSpan = document.createElement("span");
        timeSpan.className = "yt-existing-chip-time";
        var stFmt = c.st !== undefined && c.st !== "" ? formatMMSS(c.st) : "0:00";
        var etFmt = c.et !== undefined && c.et !== "" ? formatMMSS(c.et) : "End";
        timeSpan.textContent = "(" + stFmt + "–" + etFmt + ")";
        chip.appendChild(timeSpan);
      }

      var editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "yt-existing-link-btn";
      editBtn.textContent = "Tag / edit this clip →";
      editBtn.onclick = function() {
        var filterInp = document.getElementById("existingClipFilter");
        if (filterInp) filterInp.value = "";
        renderExistingClipOptions("", c.id);
        switchToMode("edit-segments");
      };
      chip.appendChild(editBtn);
      list.appendChild(chip);
    });
    notice.style.display = "block";
  }

  function applyFetchedVideoTitle(cleanedTitle, forceReset) {
    if (!cleanedTitle) return;
    var titleInput = document.getElementById("clipTitle");
    if (titleInput && (forceReset || isEligibleForAutofill(titleInput))) {
      setAutofilledValue(titleInput, cleanedTitle, document.getElementById("tagAutoTitle"));
    }
    state.clipTitle = titleInput ? titleInput.value.trim() : cleanedTitle;

    var mKey = state.mediaPlatform + ":" + (state.mediaPlatform === "instagram" ? state.instagramId : state.youtubeId);
    var archiveEvent = ((state.clipsByMediaKey[mKey] || []).find(function(c) { return c.ev; }) || {}).ev || "";
    applyInferredClipMeta(inferClipTypeFromTitle(cleanedTitle), archiveEvent || inferEventFromTitle(cleanedTitle), !!forceReset);
    maybeRefreshAutoClipId(!!forceReset);
    renderGlobalPanel(false);
    renderAll();
  }

  async function handleMediaUrlChange(forceReset) {
    var ytInput = document.getElementById("clipYoutubeUrl");
    if (!ytInput) return;
    var raw = ytInput.value.trim();
    var btnRefetch = document.getElementById("btnRefetchYt");
    var notice = document.getElementById("existingVideoClipsNotice");
    var tsRow = document.getElementById("ytTimestampFieldsRow");
    var titleInput = document.getElementById("clipTitle");
    var clipIdInput = document.getElementById("clipId");
    var startInput = document.getElementById("clipStartTime");
    var endInput = document.getElementById("clipEndTime");

    if (!raw) {
      lastProcessedSignature = "";
      if (btnRefetch) btnRefetch.style.display = "none";
      if (notice) notice.style.display = "none";
      if (tsRow) tsRow.style.display = "";
      if (getCurrentFormMode() === "new") setEmptyMode("new");
      setYtStatus("Paste a YouTube or Instagram link to load the preview player and fill metadata.", "");
      return;
    }

    var parsed = parseMediaInput(raw);
    if (parsed.unsupportedReason || !parsed.platform) {
      setYtStatus(parsed.unsupportedReason || "Enter a valid YouTube URL/ID (youtube.com/watch?v=…, youtu.be/…, shorts/…) or public Instagram URL (instagram.com/reel/… or /p/…).", "warn");
      return;
    }

    var isIg = parsed.platform === "instagram";
    var mediaId = isIg ? parsed.instagramId : parsed.videoId;
    var sig = isIg ? ("ig|" + parsed.instagramType + "|" + mediaId) : ("yt|" + mediaId + "|" + (parsed.startSec || "") + "|" + (parsed.endSec || ""));
    if (!forceReset && sig === lastProcessedSignature) return;
    lastProcessedSignature = sig;

    if (btnRefetch) btnRefetch.style.display = "inline-block";
    if (tsRow) tsRow.style.display = isIg ? "none" : "";
    ytInput.classList.remove("has-error");
    var errYt = document.getElementById("err-clipYoutubeUrl");
    if (errYt) errYt.style.display = "none";

    var nextStart = (!isIg && parsed.startSec !== null) ? formatMMSS(parsed.startSec) : "";
    var nextEnd = (!isIg && parsed.endSec !== null) ? formatMMSS(parsed.endSec) : "";
    if (startInput && (isIg ? isEligibleForAutofill(startInput) : ( parsed.startSec !== null ? (forceReset || isEligibleForAutofill(startInput)) : (forceReset && isEligibleForAutofill(startInput)) ))) {
      setAutofilledValue(startInput, nextStart, document.getElementById("tagAutoStart"));
    }
    if (endInput && (isIg ? isEligibleForAutofill(endInput) : ( parsed.endSec !== null ? (forceReset || isEligibleForAutofill(endInput)) : (forceReset && isEligibleForAutofill(endInput)) ))) {
      setAutofilledValue(endInput, nextEnd, document.getElementById("tagAutoEnd"));
    }

    var archiveClips = state.clipsByMediaKey[parsed.platform + ":" + mediaId] || [];
    renderExistingClipsForMedia(parsed.platform, mediaId);
    state.uploadDate = ((archiveClips.find(function(c) { return c.ud; })) || {}).ud || "";
    var archiveEv = ((archiveClips.find(function(c) { return c.ev; })) || {}).ev;

    setNewMediaSource({
      platform: parsed.platform,
      youtubeId: isIg ? "" : mediaId,
      instagramId: isIg ? mediaId : "",
      instagramType: parsed.instagramType || "p",
      title: titleInput ? titleInput.value.trim() : "",
      clipId: clipIdInput ? clipIdInput.value.trim().toLowerCase() : "",
      startTime: startInput ? startInput.value.trim() : "",
      endTime: endInput ? endInput.value.trim() : "",
      authorName: parsed.authorHint ? ("@" + parsed.authorHint) : "",
      inferredEvent: archiveEv,
      forceReset: !!forceReset
    });

    var reqId = ++fetchReqCounter;
    setYtStatus(isIg ? "Loading Instagram preview…" : "Fetching video details from YouTube…", "loading");

    var meta = await fetchMediaOembed(parsed.platform, mediaId, parsed.instagramType);
    if (reqId !== fetchReqCounter) return;

    if (meta && meta.author && !state.channelName) {
      state.channelName = isIg && meta.author.charAt(0) !== "@" ? ("@" + meta.author) : meta.author;
    }
    if (meta && meta.title) {
      applyFetchedVideoTitle(meta.title, forceReset);
      setYtStatus(
        isIg
          ? "✓ Instagram preview loaded & title suggested" + (state.channelName ? " · " + state.channelName : "") + " — verify title & add whole-clip tags below."
          : "✓ Auto-filled from YouTube" + (state.channelName ? " · " + state.channelName : ""),
        "success"
      );
    } else if (archiveClips.length > 0 && archiveClips[0].t) {
      applyFetchedVideoTitle(archiveClips[0].t, forceReset);
      setYtStatus("✓ Auto-filled from existing archive metadata for this video.", "success");
    } else {
      if (isIg && forceReset && titleInput && isEligibleForAutofill(titleInput)) {
        setAutofilledValue(titleInput, "", document.getElementById("tagAutoTitle"));
        maybeRefreshAutoClipId(true);
      }
      renderInfoPane();
      setYtStatus(
        isIg
          ? "✓ Instagram preview loaded" + (state.channelName ? " (" + state.channelName + ")" : "") + " — enter a Clip Title and add whole-clip tags below."
          : "Preview loaded. Could not reach YouTube oEmbed — enter or verify the title below.",
        isIg ? "success" : "warn"
      );
    }
  }

  function wireSourceFormControls() {
    var ytInput = document.getElementById("clipYoutubeUrl");
    var btnRefetch = document.getElementById("btnRefetchYt");
    var titleInput = document.getElementById("clipTitle");
    var clipIdInput = document.getElementById("clipId");
    var startInput = document.getElementById("clipStartTime");
    var endInput = document.getElementById("clipEndTime");
    var btnSetStart = document.getElementById("btnInlineSetStart");
    var btnSetEnd = document.getElementById("btnInlineSetEnd");
    var btnPreview = document.getElementById("btnPreviewRange");
    var existingFilter = document.getElementById("existingClipFilter");
    var existingSelect = document.getElementById("existingClipSelect");

    renderExistingClipOptions("", "");

    if (existingFilter) {
      existingFilter.addEventListener("input", function() {
        renderExistingClipOptions(this.value);
        syncEditSegmentsSelection(false);
      });
    }
    if (existingSelect) {
      existingSelect.addEventListener("change", function() {
        this.classList.remove("has-error");
        var err = document.getElementById("err-existingClipName");
        if (err) err.style.display = "none";
        syncEditSegmentsSelection(false);
      });
    }

    document.querySelectorAll('input[name="clipMode"]').forEach(function(radio) {
      radio.addEventListener("change", function() {
        var isNew = this.value === "new";
        var subNew = document.getElementById("subSectionNewClip");
        var subLink = document.getElementById("subSectionLinkExisting");
        var notesGrp = document.getElementById("newClipBodyNotesGroup");
        if (subNew) subNew.style.display = isNew ? "block" : "none";
        if (notesGrp) notesGrp.style.display = isNew ? "block" : "none";
        if (subLink) subLink.style.display = isNew ? "none" : "block";

        renderExistingClipOptions(existingFilter ? existingFilter.value : "", existingSelect ? existingSelect.value : "");
        if (!isNew) {
          setTrimButtonsEnabled(false);
          syncEditSegmentsSelection(false);
        } else {
          lastProcessedSignature = "";
          if (ytInput && ytInput.value.trim()) {
            handleMediaUrlChange(false);
          } else {
            setEmptyMode("new");
            if (state.contextRefPage) {
              var rp = state.contextRefPage;
              addGlobalTag(rp.c, rp.c === "events" && rp.eid ? rp.eid : rp.s, rp.t, false);
            }
          }
        }
        hideFormAlert();
      });
    });

    function capturePlayerTimeInto(inputEl, badgeId) {
      if (!inputEl) return;
      inputEl.value = formatMMSS(Math.floor(getCurrentPlayerTime()));
      markManualEdit(inputEl, document.getElementById(badgeId));
      inputEl.classList.remove("has-error");
      var err = document.getElementById("err-" + inputEl.id);
      if (err) err.style.display = "none";
      state.clipStartTime = startInput ? startInput.value.trim() : "";
      state.clipEndTime = endInput ? endInput.value.trim() : "";
      if (inputEl === startInput) maybeRefreshAutoClipId(false);
    }

    if (btnSetStart) btnSetStart.addEventListener("click", function() { capturePlayerTimeInto(startInput, "tagAutoStart"); });
    if (btnSetEnd) btnSetEnd.addEventListener("click", function() { capturePlayerTimeInto(endInput, "tagAutoEnd"); });
    if (btnPreview) {
      btnPreview.addEventListener("click", function() {
        var st = startInput ? parseTimeStrict(startInput.value) : null;
        var et = endInput ? parseTimeStrict(endInput.value) : null;
        var stSec = (st !== null && !isNaN(st)) ? st : 0;
        previewWholeClipRange(stSec, (et !== null && !isNaN(et) && et > stSec) ? et : null);
      });
    }

    if (titleInput) {
      titleInput.addEventListener("input", function() {
        markManualEdit(this, document.getElementById("tagAutoTitle"));
        state.clipTitle = this.value.trim();
        maybeRefreshAutoClipId(false);
      });
    }
    if (clipIdInput) {
      clipIdInput.addEventListener("input", function() {
        markManualEdit(this, document.getElementById("tagAutoId"));
        state.clipId = this.value.trim().toLowerCase();
        updateClipIdCollisionHint();
        renderInfoPane();
      });
    }
    if (startInput) {
      startInput.addEventListener("input", function() {
        markManualEdit(this, document.getElementById("tagAutoStart"));
        state.clipStartTime = this.value.trim();
        maybeRefreshAutoClipId(false);
      });
    }
    if (endInput) {
      endInput.addEventListener("input", function() {
        markManualEdit(this, document.getElementById("tagAutoEnd"));
        state.clipEndTime = this.value.trim();
      });
    }

    var ytDebounceTimer = null;
    if (ytInput) {
      ytInput.addEventListener("paste", function() {
        clearTimeout(ytDebounceTimer);
        ytDebounceTimer = setTimeout(function() { handleMediaUrlChange(false); }, 120);
      });
      ytInput.addEventListener("input", function() {
        clearTimeout(ytDebounceTimer);
        ytDebounceTimer = setTimeout(function() { handleMediaUrlChange(false); }, 380);
      });
      ytInput.addEventListener("change", function() {
        clearTimeout(ytDebounceTimer);
        handleMediaUrlChange(false);
      });
    }
    if (btnRefetch) btnRefetch.addEventListener("click", function() { handleMediaUrlChange(true); });
  }

  function initClipPrefill() {
    var params = new URLSearchParams(window.location.search);
    var clipParam = (params.get("clip") || "").trim();
    var directClip = clipParam ? (state.clipById[clipParam.toLowerCase()] || null) : null;
    var modeParam = (params.get("mode") || "").trim().toLowerCase();
    var rawPage = params.get("page") || params.get("targetPage") || params.get("target_page") || params.get("ref") || "";
    if (!rawPage && !directClip && document.referrer) {
      try {
        var ref = new URL(document.referrer);
        if (ref.origin === window.location.origin && ref.pathname.indexOf("/suggest-") === -1) {
          rawPage = ref.searchParams.get("page") || ref.pathname;
        }
      } catch (e) {}
    }
    var rawMediaParam = params.get("url") || params.get("youtube") || params.get("instagram") || params.get("v") || "";

    if (directClip) renderExistingClipOptions("", directClip.id);

    var categoryLandingMap = {
      solo_jazz: "jazz", jazz: "jazz", aerials: "aerials", routines: "routines",
      people: "people", historical_figures: "people", events: "events", historical_clips: "historical_clips",
      songs: "songs", bands: "performers", performers: "performers"
    };
    var refClipBanner = document.getElementById("refClipBanner");
    var ytInput = document.getElementById("clipYoutubeUrl");

    if (rawPage) {
      var norm = normalizeLookupPath(decodeURIComponent(rawPage).trim());
      var refClip = state.clipByNormPath[norm] || (norm.indexOf("clips/") === 0 ? state.clipById[norm.slice(6)] : null);
      var refPage = state.pageByNormPath[norm];

      if (refClip) {
        renderExistingClipOptions("", refClip.id);
        if (refClipBanner) {
          refClipBanner.innerHTML = "";
          var icon = document.createElement("span");
          icon.textContent = "🎬";
          var textWrap = document.createElement("span");
          textWrap.appendChild(document.createTextNode('Came from clip "' + refClip.t + '": '));

          var btnTagSegs = document.createElement("button");
          btnTagSegs.type = "button";
          btnTagSegs.className = "inline-action-btn";
          btnTagSegs.style.marginRight = "6px";
          btnTagSegs.textContent = "Tag / edit this clip";
          btnTagSegs.onclick = function() {
            renderExistingClipOptions("", refClip.id);
            switchToMode("edit-segments");
          };
          textWrap.appendChild(btnTagSegs);

          if (refClip.yt) {
            var btnSameVid = document.createElement("button");
            btnSameVid.type = "button";
            btnSameVid.className = "inline-action-btn";
            btnSameVid.textContent = "Add another clip from same YouTube video";
            btnSameVid.onclick = function() {
              switchToMode("new");
              if (ytInput) {
                ytInput.value = "https://www.youtube.com/watch?v=" + refClip.yt;
                handleMediaUrlChange(true);
              }
            };
            textWrap.appendChild(btnSameVid);
          }
          refClipBanner.appendChild(icon);
          refClipBanner.appendChild(textWrap);
          refClipBanner.style.display = "flex";
        }
      } else if (refPage) {
        state.contextRefPage = refPage;
        var tagId = refPage.c === "events" && refPage.eid ? refPage.eid : refPage.s;
        setPreferredCollection(refPage.c);
        addGlobalTag(refPage.c, tagId, refPage.t, false);

        var switchLink = document.getElementById("linkSwitchToChange");
        if (switchLink) {
          switchLink.setAttribute("href", switchLink.getAttribute("href").split("?")[0] + "?page=" + encodeURIComponent(refPage.u));
        }
        if (refClipBanner) {
          refClipBanner.innerHTML = "";
          var pIcon = document.createElement("span");
          pIcon.textContent = "🏷️";
          var pWrap = document.createElement("span");
          pWrap.appendChild(document.createTextNode('Came from "' + refPage.t + '" — pre-selected in Whole-Clip Tags below. '));
          var btnApply = document.createElement("button");
          btnApply.type = "button";
          btnApply.className = "inline-action-btn";
          btnApply.textContent = '+ Tag "' + refPage.t + '" on current clip';
          btnApply.onclick = function() { addGlobalTag(refPage.c, tagId, refPage.t, false); };
          pWrap.appendChild(btnApply);
          refClipBanner.appendChild(pIcon);
          refClipBanner.appendChild(pWrap);
          refClipBanner.style.display = "flex";
        }
      } else if (categoryLandingMap[norm]) {
        setPreferredCollection(categoryLandingMap[norm]);
      }
    }

    if (modeParam === "edit-segments" || modeParam === "link-existing" || (directClip && modeParam !== "new")) {
      if (directClip) renderExistingClipOptions("", directClip.id);
      switchToMode("edit-segments");
      if (modeParam === "link-existing" && state.contextRefPage) syncEditSegmentsSelection(true);
    }

    if (getCurrentFormMode() === "new") {
      if (rawMediaParam && ytInput && !ytInput.value.trim()) ytInput.value = rawMediaParam.trim();
      if (ytInput && ytInput.value.trim()) handleMediaUrlChange(false);
    }
  }

  // ---------------- Clip Form Validation & Payload Adapter (for submission.js) ----------------
  function validateClipForm(failField) {
    var ok = true, alertMessage = "";
    var isNew = getCurrentFormMode() === "new";

    if (isNew) {
      var ytEl = document.getElementById("clipYoutubeUrl");
      var parsedMedia = parseMediaInput(ytEl ? ytEl.value : "");
      if (parsedMedia.unsupportedReason || !parsedMedia.platform) {
        failField(ytEl, "err-clipYoutubeUrl", parsedMedia.unsupportedReason || "Please provide a valid YouTube URL/ID or public Instagram Post/Reel URL.");
        ok = false;
      }

      var cidEl = document.getElementById("clipId");
      var cidVal = cidEl ? cidEl.value.trim() : "";
      if (!cidVal || !/^[a-z0-9_]+$/i.test(cidVal)) {
        failField(cidEl, "err-clipId", "Please enter a valid clip identifier using letters, numbers, and underscores.");
        ok = false;
      } else if (state.clipById[cidVal.toLowerCase()]) {
        failField(cidEl, "err-clipId", 'Clip ID "' + cidVal.toLowerCase() + '" already exists in the archive. Pick a unique ID or switch to "Tag / Edit an Existing Clip".');
        ok = false;
      }

      var titleEl = document.getElementById("clipTitle");
      if (titleEl && !titleEl.value.trim()) {
        failField(titleEl, "err-clipTitle");
        ok = false;
      }

      if (parsedMedia.platform !== "instagram") {
        var stEl = document.getElementById("clipStartTime");
        var etEl = document.getElementById("clipEndTime");
        var stSec = stEl && stEl.value.trim() ? parseTimeStrict(stEl.value) : null;
        var etSec = etEl && etEl.value.trim() ? parseTimeStrict(etEl.value) : null;
        if (stSec !== null && isNaN(stSec)) {
          failField(stEl, "err-clipStartTime", "Invalid start time. Use seconds (e.g. 90) or mm:ss (e.g. 1:30).");
          ok = false;
        }
        if (etSec !== null && isNaN(etSec)) {
          failField(etEl, "err-clipEndTime", "Invalid end time. Use seconds (e.g. 120) or mm:ss (e.g. 2:00).");
          ok = false;
        } else if (stSec !== null && etSec !== null && !isNaN(stSec) && etSec <= stSec) {
          failField(etEl, "err-clipEndTime", "End Time must be greater than Start Time.");
          ok = false;
        }
      }

      var segCheckNew = validateBeforeSubmit(false);
      if (!segCheckNew.ok) { ok = false; alertMessage = segCheckNew.message; }
    } else {
      var existingVal = getSelectedExistingClipId();
      var clipObj = existingVal ? state.clipById[existingVal.toLowerCase()] : null;
      if (!existingVal || !clipObj || (!clipObj.yt && !clipObj.ig)) {
        failField(document.getElementById("existingClipSelect"), "err-existingClipName", "Please select an existing clip from the archive.");
        ok = false;
      } else {
        var segCheckEx = validateBeforeSubmit(true);
        if (!segCheckEx.ok) { ok = false; alertMessage = segCheckEx.message; }
      }
    }
    return { ok: ok, alertMessage: alertMessage };
  }

  function buildClipSubmission(contributor) {
    var segPayload = buildSegmentsPayload();
    if (getCurrentFormMode() === "new") {
      var rawMedia = (document.getElementById("clipYoutubeUrl") || {}).value || "";
      var parsedMedia = parseMediaInput(rawMedia);
      var cid = ((document.getElementById("clipId") || {}).value || "").trim().toLowerCase().replace(/[^a-z0-9_]/g, "_");
      var title = ((document.getElementById("clipTitle") || {}).value || "").trim();
      var rawStart = ((document.getElementById("clipStartTime") || {}).value || "").trim();
      var rawEnd = ((document.getElementById("clipEndTime") || {}).value || "").trim();
      var stSec = rawStart ? parseTimeStrict(rawStart) : null;
      var etSec = rawEnd ? parseTimeStrict(rawEnd) : null;
      var startFormatted = (stSec !== null && !isNaN(stSec)) ? String(Math.floor(stSec)) : rawStart;
      var endFormatted = (etSec !== null && !isNaN(etSec)) ? String(Math.floor(etSec)) : rawEnd;
      var notes = ((document.getElementById("clipNotes") || {}).value || "").trim();

      var summary = "New Clip: " + title + " (" + cid + ")";
      var metaLines = [
        "Submission-Type: clip",
        "Clip-Mode: new",
        "Contributor-Name: " + contributor,
        "Clip-ID: " + cid
      ];
      if (parsedMedia.platform === "instagram") {
        metaLines.push("Instagram-ID: " + parsedMedia.instagramId, "Instagram-Type: " + (parsedMedia.instagramType || "p"));
      } else {
        metaLines.push("YouTube-ID: " + (parsedMedia.videoId || rawMedia.trim()));
      }
      metaLines.push("Title: " + title, "Target-Page: None", "Summary: " + summary);
      if (segPayload.global.clip_type) metaLines.push("Clip-Type: " + segPayload.global.clip_type);
      if (parsedMedia.platform !== "instagram") {
        if (startFormatted) metaLines.push("Start-Time: " + startFormatted);
        if (endFormatted) metaLines.push("End-Time: " + endFormatted);
      }
      if (segPayload.global.event) metaLines.push("Event: " + segPayload.global.event);
      if (state.uploadDate) metaLines.push("Upload-Date: " + state.uploadDate);

      return {
        summary: summary,
        labels: "content-suggestion,new-clip",
        metaLines: metaLines,
        content: notes || "No additional clip description provided.",
        segmentsJsonStr: hasAnyPayloadData() ? JSON.stringify(segPayload) : ""
      };
    }

    var existing = getSelectedExistingClipId();
    var clipObj = existing ? state.clipById[existing.toLowerCase()] : null;
    var exSummary = "Update tags & segments for " + ((clipObj && clipObj.t) || existing) + " (" + existing + ")";
    var exMeta = [
      "Submission-Type: clip",
      "Clip-Mode: edit-segments",
      "Contributor-Name: " + contributor,
      "Existing-Clip: " + existing
    ];
    if (clipObj && clipObj.yt) exMeta.push("YouTube-ID: " + clipObj.yt);
    else if (clipObj && clipObj.ig) exMeta.push("Instagram-ID: " + clipObj.ig);
    exMeta.push("Summary: " + exSummary);

    return {
      summary: exSummary,
      labels: "content-suggestion,clip-segments",
      metaLines: exMeta,
      content: "Verified clip tag, spotlight, and segment updates.",
      segmentsJsonStr: JSON.stringify(segPayload)
    };
  }

  // ---------------- Wire Workspace DOM Controls ----------------
  function wireWorkspaceControls() {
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
      window.addEventListener("mousemove", function(ev) { if (dragging) setPlayerHeight(startH + (ev.clientY - startY)); });
      window.addEventListener("mouseup", function() { dragging = false; });
    }

    var playerBox = document.getElementById("segPlayerBox");
    if (playerBox) {
      playerBox.addEventListener("wheel", function(ev) {
        var sp = document.getElementById("segScrollPane");
        if (sp && ev.deltaY) { sp.scrollTop += ev.deltaY; ev.preventDefault(); }
      }, { passive: false });
    }

    document.getElementById("segBtnToggleInfo").onclick = function() {
      var collapsed = document.getElementById("segDockGrid").classList.toggle("is-info-collapsed");
      document.getElementById("segBtnToggleInfo").textContent = collapsed ? "Show Tags" : "Hide Tags";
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
        wsEl.querySelectorAll(".seg-ctx-tab").forEach(function(x) { x.classList.toggle("is-active", x.getAttribute("data-ctx-tab") === t); });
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

    document.getElementById("segBtnReplay").onclick = function() {
      var seg = state.segments[state.selectedIdx];
      seekAndPlay(seg ? parseSec(seg.start_time) : 0, true);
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
        seg[field] = formatMMSS(Math.round(Math.max(0, parseSec(seg[field]) + parseFloat(parts[1]))));
        saveLocalDraft();
        renderAll();
        selectSegment(state.selectedIdx, parts[0] === "start", false);
      };
    });

    document.getElementById("segBtnAddHere").onclick = function() {
      if (state.mediaPlatform !== "youtube" || !state.youtubeId) return;
      var cur = Math.floor(getCurrentPlayerTime());
      var newSeg = {
        id: "new_segment_" + (state.segments.length + 1),
        _idAuto: true,
        start_time: formatMMSS(Math.max(0, cur - 1)),
        end_time: formatMMSS(cur + 3),
        origin: "manual",
        category: "move",
        decision: "approved",
        description: "",
        evidence: ""
      };
      state.segments.push(newSeg);
      state.segments.sort(function(a, b) { return parseSec(a.start_time) - parseSec(b.start_time); });
      if (state.activeFilter === "pending" || state.activeFilter === "rejected" || state.activeFilter === "spotlights") {
        state.activeFilter = "all";
      }
      saveLocalDraft();
      maybeRefreshAutoClipId(false);
      renderAll();
      selectSegment(state.segments.indexOf(newSeg), false, true);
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
        state.decisionHistory.push({ changes: changes, selectIdx: changes[0].idx, label: changes.length + " spotlights" });
        updateUndoBtn();
      }
      saveLocalDraft();
      renderAll();
    };

    document.getElementById("segBtnResetDraft").onclick = function() {
      var msg = state.mode === "existing"
        ? "Discard unsaved local tag and segment edits for this clip and reload archive state?"
        : "Clear local tag and segment draft for this new clip?";
      if (!window.confirm(msg)) return;
      clearSavedDraft();
      var ind = document.getElementById("segSaveIndicator");
      if (ind) ind.textContent = "";
      if (state.mode === "existing" && state.currentClipObj) {
        loadExistingClip(state.currentClipObj, true);
      } else {
        state.newStubs = [];
        state.decisionHistory = [];
        state.segments = [];
        state.globalMeta = emptyGlobalMeta();
        state.autoClipType = false;
        state.autoEvent = false;
        rebuildCatalogIndex();
        updateUndoBtn();
        maybeRefreshAutoClipId(false);
        renderGlobalPanel(false);
        renderAll();
      }
    };

    document.getElementById("segBtnPreviewYaml").onclick = function() {
      document.getElementById("segYamlContent").textContent = renderYamlPreviewString(buildSegmentsPayload());
      document.getElementById("segYamlModal").hidden = false;
    };
    document.getElementById("segBtnCloseYaml").onclick = function() {
      document.getElementById("segYamlModal").hidden = true;
    };

    // Gemini Modal Controls
    var keyInputEl = document.getElementById("segGeminiApiKey");
    var presetSelEl = document.getElementById("segGeminiPromptPreset");
    var hintsInpEl = document.getElementById("segGeminiHints");
    var promptTextEl = document.getElementById("segGeminiPromptText");
    var resetPromptBtn = document.getElementById("segBtnResetPrompt");

    if (keyInputEl) {
      keyInputEl.addEventListener("change", function() {
        if (keyInputEl.value.trim()) probeModelsAndQuota(false);
        else renderGeminiModelCards();
      });
    }
    if (presetSelEl) {
      presetSelEl.addEventListener("change", function() {
        if (state.promptManuallyEdited) {
          if (!window.confirm("Replace your custom prompt edits with the selected preset?")) {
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
        if (!state.promptManuallyEdited) syncGeminiPromptUi(false);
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
      if (state.mediaPlatform !== "youtube" || !state.youtubeId) return;
      var savedKey = getStoredGeminiKey();
      if (keyInputEl && savedKey && !keyInputEl.value) keyInputEl.value = savedKey;
      var remChk = document.getElementById("segGeminiRememberKey");
      try { if (remChk) remChk.checked = !!window.localStorage.getItem(KEY_LOCAL_GEMINI); } catch (e) {}
      if (hintsInpEl) hintsInpEl.value = state.pastedDescription || "";
      syncGeminiPromptUi(false);
      renderGeminiModelCards();
      document.getElementById("segGeminiStatus").hidden = true;
      document.getElementById("segGeminiModal").hidden = false;
      if (keyInputEl && keyInputEl.value.trim()) probeModelsAndQuota(false);
    };
    document.getElementById("segBtnCloseGemini").onclick = function() {
      if (state.geminiAbortCtrl) state.geminiAbortCtrl.abort();
      document.getElementById("segGeminiModal").hidden = true;
    };
    document.getElementById("segBtnToggleKeyVis").onclick = function() {
      keyInputEl.type = keyInputEl.type === "password" ? "text" : "password";
    };
    document.getElementById("segBtnForgetKey").onclick = function() {
      forgetGeminiKey();
      if (keyInputEl) keyInputEl.value = "";
      document.getElementById("segGeminiRememberKey").checked = false;
      renderGeminiModelCards();
      var st = document.getElementById("segGeminiStatus");
      st.hidden = false;
      st.className = "seg-banner seg-banner--info";
      st.textContent = "Cleared saved API key from browser storage.";
    };
    document.getElementById("segBtnFetchModels").onclick = function() { return probeModelsAndQuota(true); };
    document.getElementById("segBtnRunGemini").onclick = runGeminiAnalysisFromModal;
    document.getElementById("segBtnCancelGemini").onclick = function() { if (state.geminiAbortCtrl) state.geminiAbortCtrl.abort(); };

    document.addEventListener("keydown", function(ev) {
      if (state.mediaPlatform !== "youtube") return;
      var tag = (ev.target && ev.target.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (!document.getElementById("segGeminiModal").hidden || !document.getElementById("segYamlModal").hidden) return;
      var vis = visibleIndices();
      var pos = vis.indexOf(state.selectedIdx);
      if (ev.key === "r" || ev.key === "R") { ev.preventDefault(); document.getElementById("segBtnReplay").click(); }
      else if (ev.key === "[") { ev.preventDefault(); document.getElementById("segBtnSetStartNow").click(); }
      else if (ev.key === "]") { ev.preventDefault(); document.getElementById("segBtnSetEndNow").click(); }
      else if (((ev.ctrlKey || ev.metaKey) && (ev.key === "z" || ev.key === "Z")) || ev.key === "u" || ev.key === "U") { ev.preventDefault(); undoLastDecision(); }
      else if (ev.key === "j" || ev.key === "J") { ev.preventDefault(); if (pos + 1 < vis.length) selectSegment(vis[pos + 1], true, true); }
      else if (ev.key === "k" || ev.key === "K") { ev.preventDefault(); if (pos > 0) selectSegment(vis[pos - 1], true, true); }
      else if (ev.key === "a" || ev.key === "A") {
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

  initSiteCatalog();
  wireWorkspaceControls();
  wireSourceFormControls();
  syncVideoStageUi();
  renderInfoPane();
  renderGlobalPanel(false);
  renderAll();
  initClipPrefill();

  window.LindyClipFormAdapter = {
    validate: validateClipForm,
    buildSubmission: buildClipSubmission,
    onHideAlert: function(fn) { if (typeof fn === "function") hideFormAlert = fn; }
  };

  window.LindySegmentEditor = {
    setEmptyMode: setEmptyMode,
    setNewMediaSource: setNewMediaSource,
    loadExistingClip: loadExistingClip,
    addGlobalTag: addGlobalTag,
    setPreferredCollection: setPreferredCollection,
    getPrimaryTagSlug: getPrimaryTagSlug,
    hasAnyPayloadData: hasAnyPayloadData,
    getCurrentPlayerTime: getCurrentPlayerTime,
    previewWholeClipRange: previewWholeClipRange,
    hasApprovedChanges: hasApprovedChanges,
    validateBeforeSubmit: validateBeforeSubmit,
    buildSegmentsPayload: buildSegmentsPayload,
    clearSavedDraft: clearSavedDraft
  };
})();
