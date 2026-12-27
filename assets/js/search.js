/* global MiniSearch */
(function() {
  "use strict";

  if (window.LindySearch && window.LindySearch.initialized) {
    return;
  }

  const CATEGORY_ORDER = [
    "all",
    "jazz",
    "routines",
    "historical_figures",
    "people",
    "aerials",
    "songs",
    "bands",
    "events",
    "historical_clips",
    "segments",
    "clips",
    "posts"
  ];

  const CATEGORY_META = {
    all: { label: "All", singular: "All", emoji: "🔎", theme: "all" },
    jazz: { label: "Solo Jazz", singular: "Solo Jazz", emoji: "🎷", theme: "jazz" },
    routines: { label: "Routines", singular: "Routine", emoji: "👯", theme: "routines" },
    historical_figures: { label: "Historical Figures", singular: "Historical Figure", emoji: "👤", theme: "historical-figures" },
    people: { label: "People", singular: "Person", emoji: "🧑", theme: "people" },
    aerials: { label: "Aerials", singular: "Aerial", emoji: "🤸", theme: "aerials" },
    songs: { label: "Songs", singular: "Song", emoji: "🎵", theme: "songs" },
    bands: { label: "Bands", singular: "Band", emoji: "🎺", theme: "bands" },
    events: { label: "Events", singular: "Event", emoji: "📅", theme: "events" },
    historical_clips: { label: "Historical Clips", singular: "Historical Clip", emoji: "📽️", theme: "historical-clips" },
    segments: { label: "Video Segments", singular: "Segment", emoji: "⏱️", theme: "segments" },
    clips: { label: "Clips", singular: "Clip", emoji: "🎬", theme: "clips" },
    posts: { label: "Articles", singular: "Article", emoji: "📝", theme: "posts" }
  };

  const CLIP_TYPE_LABELS = {
    tutorial: "Tutorials",
    competition: "Competitions",
    social: "Social",
    performance: "Performances",
    interview: "Interviews",
    recap: "Recaps",
    routine: "Routines",
    historical: "Historical"
  };

  const ENTITY_KINDS = new Set([
    "jazz",
    "routines",
    "historical_figures",
    "people",
    "aerials",
    "songs",
    "bands",
    "events",
    "historical_clips",
    "posts"
  ]);

  const YT_URL_RE = /(?:youtube\.com\/(?:watch\?.*?v=|embed\/|shorts\/)|youtu\.be\/)([A-Za-z0-9_-]{11})/i;

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function foldSearchText(raw) {
    let s = String(raw || "");
    if (s.normalize) {
      s = s.normalize("NFKD").replace(/[\u0300-\u036f]/g, "");
    }
    s = s.toLowerCase();
    // Collapse dotted acronyms such as "t.o.b.a" -> "toba"
    s = s.replace(/\b([a-z])\.(?=[a-z](?:\.|\b))/g, "$1").replace(/\.([a-z])\b/g, "$1");
    // Strip apostrophes inside contractions/possessives ("doin'", "whitey's")
    s = s.replace(/['’`]/g, "");
    return s;
  }

  function tokenizeSearch(raw) {
    const folded = foldSearchText(raw);
    return folded.split(/[^a-z0-9]+/).filter(Boolean);
  }

  function preprocessUserQuery(rawQuery) {
    const trimmed = String(rawQuery || "").trim();
    if (!trimmed) {
      return "";
    }
    const ytMatch = trimmed.match(YT_URL_RE);
    if (ytMatch && ytMatch[1]) {
      return ytMatch[1].toLowerCase().replace(/[-_]/g, "");
    }
    if (/^[A-Za-z0-9_-]{11}$/.test(trimmed) && /[0-9_-]/.test(trimmed) && /[A-Z]/.test(trimmed)) {
      return trimmed.toLowerCase().replace(/[-_]/g, "");
    }
    return trimmed;
  }

  function highlightMatches(text, rawQuery) {
    const safeText = String(text || "");
    if (!safeText) {
      return "";
    }
    const terms = tokenizeSearch(preprocessUserQuery(rawQuery)).filter(function(t) {
      return t.length >= 2;
    });
    if (!terms.length) {
      return escapeHtml(safeText);
    }

    // Build character-index map from folded ASCII back to original UTF-16 code units
    const origChars = Array.from(safeText);
    let foldedStr = "";
    const foldedToOrigStart = [];
    const foldedToOrigEnd = [];

    let charOffset = 0;
    for (let i = 0; i < origChars.length; i++) {
      const ch = origChars[i];
      const nextOffset = charOffset + ch.length;
      let piece = ch.normalize ? ch.normalize("NFKD").replace(/[\u0300-\u036f]/g, "") : ch;
      piece = piece.toLowerCase();
      for (let p = 0; p < piece.length; p++) {
        foldedStr += piece[p];
        foldedToOrigStart.push(charOffset);
        foldedToOrigEnd.push(nextOffset);
      }
      charOffset = nextOffset;
    }

    const ranges = [];
    for (let t = 0; t < terms.length; t++) {
      const term = terms[t];
      let pos = 0;
      while (pos < foldedStr.length) {
        const idx = foldedStr.indexOf(term, pos);
        if (idx === -1) {
          break;
        }
        const oStart = foldedToOrigStart[idx];
        const oEnd = foldedToOrigEnd[idx + term.length - 1];
        ranges.push([oStart, oEnd]);
        pos = idx + term.length;
      }
    }

    if (!ranges.length) {
      return escapeHtml(safeText);
    }

    ranges.sort(function(a, b) {
      return a[0] - b[0] || b[1] - a[1];
    });

    const merged = [ranges[0].slice()];
    for (let r = 1; r < ranges.length; r++) {
      const prev = merged[merged.length - 1];
      const cur = ranges[r];
      if (cur[0] <= prev[1]) {
        if (cur[1] > prev[1]) {
          prev[1] = cur[1];
        }
      } else {
        merged.push(cur.slice());
      }
    }

    let html = "";
    let cursor = 0;
    for (let m = 0; m < merged.length; m++) {
      const st = merged[m][0];
      const et = merged[m][1];
      if (st > cursor) {
        html += escapeHtml(safeText.slice(cursor, st));
      }
      html += "<mark class=\"lc-search-mark\">" + escapeHtml(safeText.slice(st, et)) + "</mark>";
      cursor = et;
    }
    if (cursor < safeText.length) {
      html += escapeHtml(safeText.slice(cursor));
    }
    return html;
  }

  const cfg = window.LindySearchConfig || {};
  const basePrefix = String(cfg.baseUrl || "/").replace(/\/$/, "");
  const tier1Url = cfg.tier1Url || (basePrefix + "/assets/search/tier1.json");
  const tier2Url = cfg.tier2Url || (basePrefix + "/assets/search/tier2.json");

  function resolveUrl(u) {
    if (!u || /^https?:\/\//i.test(u) || !basePrefix) {
      return u || "";
    }
    return u.charAt(0) === "/" ? (basePrefix + u) : (basePrefix + "/" + u);
  }

  function resolveThumbUrl(th) {
    if (!th || th === "ig") {
      return "";
    }
    if (th.indexOf("f:") === 0) {
      return resolveUrl("/assets/img/posts/" + th.slice(2) + "_placehold.jpg");
    }
    if (th.indexOf("y:") === 0) {
      return "https://img.youtube.com/vi/" + th.slice(2) + "/mqdefault.jpg";
    }
    return "https://img.youtube.com/vi/" + th + "/mqdefault.jpg";
  }

  const store = {
    miniSearch: null,
    docsById: [],
    entitiesRaw: [],
    categoryTotals: {},
    clipTypeTotals: {},
    tier1Ready: false,
    tier2Ready: false,
    tier2Loading: false,
    tier2Promise: null,
    error: null,
    widgets: []
  };

  for (let c = 0; c < CATEGORY_ORDER.length; c++) {
    store.categoryTotals[CATEGORY_ORDER[c]] = 0;
  }

  function createMiniSearch() {
    return new MiniSearch({
      idField: "id",
      fields: ["t", "a", "ct", "p", "g", "x"],
      storeFields: ["id", "k", "cc", "sc", "sy", "tp"],
      tokenize: tokenizeSearch,
      processTerm: function(term) {
        return term;
      },
      searchOptions: {
        tokenize: tokenizeSearch,
        processTerm: function(term) {
          return term;
        },
        boost: {
          t: 5.0,
          a: 3.4,
          p: 3.0,
          g: 2.5,
          ct: 2.0,
          x: 1.2
        }
      }
    });
  }

  function ingestTier1(payload) {
    if (store.tier1Ready) {
      return;
    }
    if (!store.miniSearch) {
      store.miniSearch = createMiniSearch();
    }

    const entities = (payload && payload.entities) || [];
    const segments = (payload && payload.segments) || [];
    store.entitiesRaw = entities;

    const batch = [];
    for (let i = 0; i < entities.length; i++) {
      const e = entities[i];
      const id = store.docsById.length;
      const doc = {
        id: id,
        k: e.k || "people",
        t: e.t || "",
        u: e.u || "",
        a: e.a || "",
        ct: "",
        tm: "",
        p: e.p || "",
        g: e.g || "",
        x: e.x || "",
        cc: e.cc || 0,
        sc: e.sc || 0,
        chc: e.chc || 0,
        fl: e.fl || 0,
        cl: e.cl || null,
        th: e.th || "",
        tp: "",
        yr: 0,
        sy: ((e.fl || 0) & 2) !== 0 ? 1 : 0
      };
      store.docsById.push(doc);
      batch.push(doc);
      store.categoryTotals[doc.k] = (store.categoryTotals[doc.k] || 0) + 1;
      store.categoryTotals.all += 1;
    }

    for (let s = 0; s < segments.length; s++) {
      const seg = segments[s];
      const id = store.docsById.length;
      const doc = {
        id: id,
        k: "segments",
        t: seg.t || "",
        u: seg.u || "",
        a: "segment highlight video timestamp",
        ct: seg.ct || "",
        tm: seg.tm || "",
        p: seg.p || "",
        g: seg.g || "",
        x: seg.x || "",
        cc: 0,
        sc: 0,
        chc: 0,
        fl: 0,
        cl: null,
        th: seg.th || "",
        tp: "",
        yr: 0,
        sy: 0
      };
      store.docsById.push(doc);
      batch.push(doc);
      store.categoryTotals.segments = (store.categoryTotals.segments || 0) + 1;
      store.categoryTotals.all += 1;
    }

    store.miniSearch.addAll(batch);
    store.tier1Ready = true;
    notifyWidgets();
  }

  function ingestTier2(payload) {
    if (store.tier2Ready) {
      return;
    }
    if (!store.miniSearch) {
      store.miniSearch = createMiniSearch();
    }

    const clipTypes = (payload && payload.clipTypes) || [""];
    const rows = (payload && payload.clips) || [];
    const entities = store.entitiesRaw;
    const batch = [];

    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      const slug = r[0] || "";
      const title = r[1] || slug;
      const ctName = clipTypes[r[2] || 0] || "";
      const year = r[3] || 0;
      const pEids = r[4] || [];
      const gEids = r[5] || [];
      const flags = r[6] || 0;
      const thTok = r[7] || "";
      const extraPeople = r[8] || "";
      const excerpt = r[9] || "";

      const hasSync = (flags & 1) === 1;
      const segCount = flags >> 1;

      const pList = [];
      for (let pi = 0; pi < pEids.length; pi++) {
        const pe = entities[pEids[pi]];
        if (pe && pe.t) {
          pList.push(pe.t);
        }
      }
      if (extraPeople) {
        pList.push(extraPeople);
      }

      const gList = [];
      const gAliasParts = [];
      for (let gi = 0; gi < gEids.length; gi++) {
        const ge = entities[gEids[gi]];
        if (ge && ge.t) {
          gList.push(ge.t);
          if (ge.a && ge.k === "events") {
            gAliasParts.push(ge.a);
          }
        }
      }

      const aliasTokens = [slug.replace(/_/g, " ")];
      if (ctName) {
        aliasTokens.push(ctName);
        if (CLIP_TYPE_LABELS[ctName]) {
          aliasTokens.push(CLIP_TYPE_LABELS[ctName]);
        }
      }
      if (year) {
        aliasTokens.push(String(year));
      }
      if (hasSync) {
        aliasTokens.push("synchronized practice karaoke");
      }
      if (thTok && thTok !== "ig" && thTok.indexOf("f:") !== 0) {
        const rawYt = thTok.indexOf("y:") === 0 ? thTok.slice(2) : thTok;
        aliasTokens.push(rawYt.toLowerCase().replace(/[-_]/g, ""));
      }
      if (gAliasParts.length) {
        aliasTokens.push(gAliasParts.join(" "));
      }

      const id = store.docsById.length;
      const doc = {
        id: id,
        k: "clips",
        t: title,
        u: "/clips/" + slug + "/",
        a: aliasTokens.join(" "),
        ct: "",
        tm: "",
        p: pList.join(", "),
        g: gList.join(", "),
        x: excerpt,
        cc: 0,
        sc: segCount,
        chc: 0,
        fl: hasSync ? 2 : 0,
        cl: null,
        th: (thTok && thTok !== "ig" && thTok.indexOf("f:") !== 0 && thTok.indexOf("y:") !== 0) ? ("y:" + thTok) : thTok,
        tp: ctName,
        yr: year,
        sy: hasSync ? 1 : 0
      };
      store.docsById.push(doc);
      batch.push(doc);
      store.categoryTotals.clips = (store.categoryTotals.clips || 0) + 1;
      store.categoryTotals.all += 1;
      if (ctName) {
        store.clipTypeTotals[ctName] = (store.clipTypeTotals[ctName] || 0) + 1;
      }
    }

    store.miniSearch.addAll(batch);
    store.tier2Ready = true;
    store.tier2Loading = false;
    notifyWidgets();
  }

  function startTier2Fetch() {
    if (store.tier2Ready) {
      return Promise.resolve();
    }
    if (store.tier2Promise) {
      return store.tier2Promise;
    }
    store.tier2Loading = true;
    notifyWidgets();

    store.tier2Promise = fetch(tier2Url)
      .then(function(res) {
        if (!res.ok) {
          throw new Error("HTTP " + res.status);
        }
        return res.json();
      })
      .then(function(json) {
        ingestTier2(json);
      })
      .catch(function() {
        store.tier2Loading = false;
        store.tier2Promise = null;
        notifyWidgets();
      });
    return store.tier2Promise;
  }

  function boostDocScore(id, term, stored) {
    const k = stored.k;
    if (ENTITY_KINDS.has(k)) {
      const cc = stored.cc || 0;
      const sc = stored.sc || 0;
      return 2.35 + Math.min(0.65, Math.log1p(cc + sc * 2) * 0.12);
    }
    if (k === "segments") {
      return 1.55;
    }
    let clipBoost = 1.0;
    if (stored.sy) {
      clipBoost += 0.18;
    }
    if (stored.tp === "tutorial" || stored.tp === "performance") {
      clipBoost += 0.08;
    }
    return clipBoost;
  }

  function runQuery(rawQuery, filterState) {
    const cat = filterState.cat || "all";
    const syncOnly = Boolean(filterState.sync);
    const clipType = filterState.clipType || "";
    const q = preprocessUserQuery(rawQuery);

    const countsByCat = {};
    for (let i = 0; i < CATEGORY_ORDER.length; i++) {
      countsByCat[CATEGORY_ORDER[i]] = 0;
    }
    const countsByClipType = {};
    let syncMatchTotal = 0;
    let usedPartialFallback = false;

    if (!store.miniSearch || !store.tier1Ready) {
      return {
        items: [],
        countsByCat: countsByCat,
        countsByClipType: countsByClipType,
        syncMatchTotal: 0,
        isEmptyQuery: !q,
        usedPartialFallback: false
      };
    }

    let candidateDocs = [];

    if (!q) {
      // Empty query: browse mode
      for (let d = 0; d < store.docsById.length; d++) {
        candidateDocs.push(store.docsById[d]);
      }
      candidateDocs.sort(function(a, b) {
        const aIsEnt = ENTITY_KINDS.has(a.k) ? 0 : (a.k === "segments" ? 1 : 2);
        const bIsEnt = ENTITY_KINDS.has(b.k) ? 0 : (b.k === "segments" ? 1 : 2);
        if (aIsEnt !== bIsEnt) {
          return aIsEnt - bIsEnt;
        }
        const aScore = (a.cc || 0) + (a.sc || 0) * 3 + (a.sy ? 5 : 0);
        const bScore = (b.cc || 0) + (b.sc || 0) * 3 + (b.sy ? 5 : 0);
        if (bScore !== aScore) {
          return bScore - aScore;
        }
        return a.t.localeCompare(b.t);
      });
    } else {
      const searchOpts = {
        combineWith: "AND",
        prefix: function(term) {
          return term.length >= 2;
        },
        fuzzy: function(term) {
          return term.length >= 4 ? 0.2 : false;
        },
        boostDocument: boostDocScore
      };

      let rawHits = store.miniSearch.search(q, searchOpts);
      if (!rawHits.length && tokenizeSearch(q).length >= 2) {
        rawHits = store.miniSearch.search(q, {
          combineWith: "OR",
          prefix: searchOpts.prefix,
          fuzzy: searchOpts.fuzzy,
          boostDocument: boostDocScore
        });
        if (rawHits.length) {
          usedPartialFallback = true;
        }
      }

      for (let h = 0; h < rawHits.length; h++) {
        const doc = store.docsById[rawHits[h].id];
        if (doc) {
          candidateDocs.push(doc);
        }
      }
    }

    const filtered = [];
    for (let i = 0; i < candidateDocs.length; i++) {
      const doc = candidateDocs[i];
      if (doc.sy) {
        syncMatchTotal += 1;
      }
      if (syncOnly && !doc.sy) {
        continue;
      }
      if (doc.k === "clips" && doc.tp) {
        countsByClipType[doc.tp] = (countsByClipType[doc.tp] || 0) + 1;
      }
      if (clipType && (doc.k !== "clips" || doc.tp !== clipType)) {
        continue;
      }

      countsByCat[doc.k] = (countsByCat[doc.k] || 0) + 1;
      countsByCat.all += 1;

      if (cat === "all" || doc.k === cat) {
        filtered.push(doc);
      }
    }

    // When browsing empty query on "all", curate a diverse starter slice across top categories
    if (!q && cat === "all" && !syncOnly && !clipType) {
      const starters = [];
      const perCatCap = { routines: 4, jazz: 5, songs: 3, bands: 3, historical_figures: 4, aerials: 3, events: 3, segments: 4, people: 3 };
      const seenPerCat = {};
      for (let s = 0; s < filtered.length; s++) {
        const item = filtered[s];
        const cap = perCatCap[item.k] || 0;
        if (!cap) {
          continue;
        }
        const cur = seenPerCat[item.k] || 0;
        if (cur < cap) {
          seenPerCat[item.k] = cur + 1;
          starters.push(item);
        }
      }
      return {
        items: starters,
        totalMatchingInCat: countsByCat.all,
        countsByCat: countsByCat,
        countsByClipType: countsByClipType,
        syncMatchTotal: syncMatchTotal,
        isEmptyQuery: true,
        isStarterSlice: true,
        usedPartialFallback: false
      };
    }

    return {
      items: filtered,
      totalMatchingInCat: filtered.length,
      countsByCat: countsByCat,
      countsByClipType: countsByClipType,
      syncMatchTotal: syncMatchTotal,
      isEmptyQuery: !q,
      isStarterSlice: false,
      usedPartialFallback: usedPartialFallback
    };
  }

  function renderResultCard(doc, rawQuery, idx, activeIdx, showThumbs) {
    const meta = CATEGORY_META[doc.k] || CATEGORY_META.clips;
    const href = escapeHtml(resolveUrl(doc.u));
    const isActive = idx === activeIdx;
    const titleHtml = highlightMatches(doc.t, rawQuery);

    let badgesHtml = "<span class=\"lc-res__cat lc-res__cat--" + meta.theme + "\">" +
      "<span aria-hidden=\"true\">" + meta.emoji + "</span>" +
      "<span>" + escapeHtml(meta.singular) + "</span></span>";

    if (doc.k === "segments" && doc.tm) {
      badgesHtml += "<span class=\"lc-res__time\">▶ " + escapeHtml(doc.tm) + "</span>";
    }
    if (doc.k === "clips" && doc.tp) {
      badgesHtml += "<span class=\"lc-res__clip-type\">" + escapeHtml(doc.tp) + "</span>";
    }
    if (doc.cl && doc.cl.length) {
      for (let c = 0; c < doc.cl.length; c++) {
        badgesHtml += "<span class=\"lc-res__chip\">" + escapeHtml(doc.cl[c]) + "</span>";
      }
    }
    if ((doc.fl & 1) !== 0) {
      badgesHtml += "<span class=\"lc-res__chip lc-res__chip--choreo\">Choreography</span>";
    }
    if (doc.sy) {
      badgesHtml += "<span class=\"lc-res__chip lc-res__chip--sync\">⛶ Sync Practice</span>";
    }

    const statsParts = [];
    if (doc.cc > 0) {
      statsParts.push(doc.cc + (doc.cc === 1 ? " Clip" : " Clips"));
    }
    if (doc.sc > 0) {
      statsParts.push(doc.sc + (doc.sc === 1 ? " Segment" : " Segments"));
    }
    if (doc.chc > 0) {
      statsParts.push(doc.chc + (doc.chc === 1 ? " Choreography" : " Choreographies"));
    }
    if (doc.yr > 0) {
      statsParts.push(String(doc.yr));
    }
    if (statsParts.length) {
      badgesHtml += "<span class=\"lc-res__stats\">" + escapeHtml(statsParts.join(" · ")) + "</span>";
    }

    const subParts = [];
    if (doc.k === "segments" && doc.ct) {
      subParts.push("In: " + highlightMatches(doc.ct, rawQuery));
    }
    if (doc.p) {
      const pPrefix = doc.k === "bands" ? "Members: " : (ENTITY_KINDS.has(doc.k) ? "Partners: " : "");
      const pTrunc = doc.p.length > 96 ? (doc.p.slice(0, 93) + "...") : doc.p;
      subParts.push(pPrefix + highlightMatches(pTrunc, rawQuery));
    }
    if (doc.g && doc.k !== "routines") {
      const gTrunc = doc.g.length > 84 ? (doc.g.slice(0, 81) + "...") : doc.g;
      subParts.push(highlightMatches(gTrunc, rawQuery));
    }

    let subHtml = "";
    if (subParts.length) {
      subHtml = "<div class=\"lc-res__sub\">" + subParts.join(" <span class=\"lc-res__dot\">&middot;</span> ") + "</div>";
    }

    let excerptHtml = "";
    if (doc.x) {
      excerptHtml = "<div class=\"lc-res__excerpt\">" + highlightMatches(doc.x, rawQuery) + "</div>";
    }

    let thumbHtml = "";
    if (showThumbs) {
      const thumbUrl = resolveThumbUrl(doc.th);
      if (thumbUrl) {
        thumbHtml = "<div class=\"lc-res__thumb-wrap\">" +
          "<img class=\"lc-res__thumb\" src=\"" + escapeHtml(thumbUrl) + "\" alt=\"\" width=\"120\" height=\"68\" loading=\"lazy\" decoding=\"async\">" +
          "</div>";
      } else {
        thumbHtml = "<div class=\"lc-res__thumb-wrap lc-res__thumb-wrap--placeholder\" aria-hidden=\"true\">" +
          meta.emoji + "</div>";
      }
    }

    return "<a class=\"lc-res" + (isActive ? " is-active" : "") + (showThumbs ? " lc-res--with-thumb" : "") + "\"" +
      " href=\"" + href + "\"" +
      " role=\"option\"" +
      " id=\"lc-res-opt-" + idx + "\"" +
      " aria-selected=\"" + (isActive ? "true" : "false") + "\"" +
      " data-lc-res-idx=\"" + idx + "\">" +
      thumbHtml +
      "<div class=\"lc-res__body\">" +
      "<div class=\"lc-res__top\">" + badgesHtml + "</div>" +
      "<div class=\"lc-res__title\">" + titleHtml + "</div>" +
      subHtml +
      excerptHtml +
      "</div>" +
      "<span class=\"lc-res__arrow\" aria-hidden=\"true\">&rarr;</span>" +
      "</a>";
  }

  function mountWidget(rootEl) {
    if (!rootEl || rootEl.dataset.lcMounted === "1") {
      return null;
    }
    rootEl.dataset.lcMounted = "1";

    const mode = rootEl.getAttribute("data-lc-search-widget") || "inline";
    const inputEl = rootEl.querySelector("[data-lc-search-input]");
    const clearBtn = rootEl.querySelector("[data-lc-search-clear]");
    const panelEl = rootEl.querySelector("[data-lc-search-panel]");
    const filtersEl = rootEl.querySelector("[data-lc-search-filters]");
    const subFiltersEl = rootEl.querySelector("[data-lc-search-subfilters]");
    const metaEl = rootEl.querySelector("[data-lc-search-meta]");
    const resultsEl = rootEl.querySelector("[data-lc-search-results]");
    const fullLinkEl = rootEl.querySelector("[data-lc-search-full-link]");

    const defaultLimit = mode === "page" ? 40 : (mode === "modal" ? 25 : 15);

    const state = {
      mode: mode,
      rootEl: rootEl,
      inputEl: inputEl,
      cat: "all",
      clipType: "",
      sync: false,
      limit: defaultLimit,
      activeIdx: -1,
      panelOpen: mode !== "inline" || Boolean(inputEl && (document.activeElement === inputEl || inputEl.value.trim()))
    };

    if (mode === "page" && window.URLSearchParams) {
      const params = new URLSearchParams(window.location.search);
      const urlQ = params.get("q") || "";
      const urlCat = params.get("cat") || "all";
      const urlType = params.get("type") || "";
      const urlSync = params.get("sync") === "1";
      if (inputEl && urlQ && !inputEl.value) {
        inputEl.value = urlQ;
      }
      if (CATEGORY_META[urlCat]) {
        state.cat = urlCat;
      }
      if (CLIP_TYPE_LABELS[urlType]) {
        state.clipType = urlType;
      }
      state.sync = urlSync;
    }

    function syncUrlAndLinks() {
      const q = inputEl ? inputEl.value.trim() : "";
      const params = [];
      if (q) {
        params.push("q=" + encodeURIComponent(q));
      }
      if (state.cat && state.cat !== "all") {
        params.push("cat=" + encodeURIComponent(state.cat));
      }
      if (state.clipType) {
        params.push("type=" + encodeURIComponent(state.clipType));
      }
      if (state.sync) {
        params.push("sync=1");
      }
      const qs = params.length ? ("?" + params.join("&")) : "";
      const fullSearchHref = resolveUrl("/search/") + qs;

      if (fullLinkEl) {
        fullLinkEl.setAttribute("href", fullSearchHref);
      }

      if (mode === "page" && window.history && window.history.replaceState) {
        const nextUrl = window.location.pathname + qs + window.location.hash;
        if (nextUrl !== window.location.pathname + window.location.search + window.location.hash) {
          window.history.replaceState(null, "", nextUrl);
        }
      }
    }

    function renderFilters(resultObj) {
      if (!filtersEl) {
        return;
      }
      let html = "";
      for (let i = 0; i < CATEGORY_ORDER.length; i++) {
        const cKey = CATEGORY_ORDER[i];
        const totalInArchive = store.categoryTotals[cKey] || 0;
        const isClipsLoading = cKey === "clips" && !store.tier2Ready;
        if (cKey !== "all" && totalInArchive === 0 && !isClipsLoading && state.cat !== cKey) {
          continue;
        }
        const meta = CATEGORY_META[cKey];
        const count = resultObj.countsByCat[cKey] || 0;
        const isActive = state.cat === cKey;
        const isMuted = !isClipsLoading && !resultObj.isEmptyQuery && count === 0 && !isActive;
        const countLabel = isClipsLoading ? "…" : String(count);

        html += "<button type=\"button\"" +
          " class=\"lc-filter-pill" + (isActive ? " is-active" : "") + (isMuted ? " is-zero" : "") + "\"" +
          " data-lc-cat=\"" + cKey + "\"" +
          " aria-pressed=\"" + (isActive ? "true" : "false") + "\">" +
          "<span aria-hidden=\"true\">" + meta.emoji + "</span>" +
          "<span>" + escapeHtml(meta.label) + "</span>" +
          "<span class=\"lc-filter-pill__count\">" + countLabel + "</span>" +
          "</button>";
      }

      // Quick Synchronized Practice toggle chip
      if (resultObj.syncMatchTotal > 0 || state.sync) {
        html += "<button type=\"button\"" +
          " class=\"lc-filter-pill lc-filter-pill--sync" + (state.sync ? " is-active" : "") + "\"" +
          " data-lc-toggle-sync=\"1\"" +
          " aria-pressed=\"" + (state.sync ? "true" : "false") + "\">" +
          "<span aria-hidden=\"true\">⛶</span>" +
          "<span>Sync Practice</span>" +
          "<span class=\"lc-filter-pill__count\">" + resultObj.syncMatchTotal + "</span>" +
          "</button>";
      }

      filtersEl.innerHTML = html;

      if (subFiltersEl) {
        const showClipTypes = store.tier2Ready && (state.cat === "clips" || state.cat === "all" || Boolean(state.clipType));
        if (!showClipTypes) {
          subFiltersEl.hidden = true;
          subFiltersEl.innerHTML = "";
        } else {
          const typeKeys = ["tutorial", "competition", "social", "performance", "interview", "recap"];
          let subHtml = "<span class=\"lc-subfilters__label\">Clip Type:</span>";
          const allTypesActive = !state.clipType;
          subHtml += "<button type=\"button\" class=\"lc-subfilter-btn" + (allTypesActive ? " is-active" : "") + "\" data-lc-clip-type=\"\" aria-pressed=\"" + (allTypesActive ? "true" : "false") + "\">All Types</button>";

          let anyTypeShown = false;
          for (let t = 0; t < typeKeys.length; t++) {
            const tk = typeKeys[t];
            const cnt = resultObj.countsByClipType[tk] || 0;
            if (cnt === 0 && state.clipType !== tk) {
              continue;
            }
            anyTypeShown = true;
            const tActive = state.clipType === tk;
            subHtml += "<button type=\"button\" class=\"lc-subfilter-btn" + (tActive ? " is-active" : "") + "\" data-lc-clip-type=\"" + tk + "\" aria-pressed=\"" + (tActive ? "true" : "false") + "\">" +
              escapeHtml(CLIP_TYPE_LABELS[tk]) + " <span class=\"lc-filter-pill__count\">" + cnt + "</span></button>";
          }
          subFiltersEl.hidden = !anyTypeShown && !state.clipType;
          subFiltersEl.innerHTML = subHtml;
        }
      }
    }

    function updateActiveHighlight() {
      if (!resultsEl) {
        return;
      }
      const cards = resultsEl.querySelectorAll(".lc-res[data-lc-res-idx]");
      for (let i = 0; i < cards.length; i++) {
        const isAct = i === state.activeIdx;
        cards[i].classList.toggle("is-active", isAct);
        cards[i].setAttribute("aria-selected", isAct ? "true" : "false");
        if (isAct && cards[i].scrollIntoView) {
          cards[i].scrollIntoView({ block: "nearest" });
        }
      }
      if (inputEl) {
        if (state.activeIdx >= 0 && cards[state.activeIdx]) {
          inputEl.setAttribute("aria-activedescendant", cards[state.activeIdx].id);
        } else {
          inputEl.removeAttribute("aria-activedescendant");
        }
      }
    }

    function render() {
      const rawQ = inputEl ? inputEl.value : "";
      const hasText = rawQ.trim().length > 0;
      if (clearBtn) {
        clearBtn.hidden = !hasText;
      }
      syncUrlAndLinks();

      if (panelEl) {
        panelEl.hidden = !state.panelOpen;
      }
      if (!state.panelOpen) {
        return;
      }

      if (store.error) {
        if (metaEl) {
          metaEl.textContent = "Unable to load search index. Please try refreshing the page.";
        }
        return;
      }

      if (!store.tier1Ready) {
        if (metaEl) {
          metaEl.textContent = "Loading search index…";
        }
        return;
      }

      const res = runQuery(rawQ, state);
      renderFilters(res);

      const tierStatus = store.tier2Ready
        ? ""
        : (store.tier2Loading ? " · Loading 2,200+ clips…" : "");

      if (metaEl) {
        if (res.isStarterSlice) {
          if (mode === "inline") {
            metaEl.textContent = "Type to search across all categories, or select a category filter above" + tierStatus;
          } else {
            metaEl.textContent = "Popular topics & highlights across " + store.categoryTotals.all + " indexed items" + tierStatus;
          }
        } else if (res.isEmptyQuery) {
          const catTitle = CATEGORY_META[state.cat] ? CATEGORY_META[state.cat].label : "Items";
          metaEl.textContent = "Browsing " + res.totalMatchingInCat + " " + catTitle + tierStatus;
        } else {
          const matchWord = res.totalMatchingInCat === 1 ? "result" : "results";
          const catSuffix = state.cat !== "all" ? (" in " + CATEGORY_META[state.cat].label) : "";
          const partialNote = res.usedPartialFallback ? " (showing partial matches)" : "";
          metaEl.textContent = res.totalMatchingInCat + " " + matchWord + catSuffix + partialNote + tierStatus;
        }
      }

      if (!resultsEl) {
        return;
      }

      // On the homepage inline bar, keep the results list collapsed when query is empty & filter is "all"
      if (mode === "inline" && res.isStarterSlice) {
        resultsEl.innerHTML = "";
        state.activeIdx = -1;
        return;
      }

      if (!res.items.length) {
        const allCount = res.countsByCat.all || 0;
        if (state.cat !== "all" && allCount > 0) {
          resultsEl.innerHTML = "<div class=\"lc-search-empty\">" +
            "<p>No matches in <strong>" + escapeHtml(CATEGORY_META[state.cat].label) + "</strong>.</p>" +
            "<button type=\"button\" class=\"lc-reset-cat-btn\" data-lc-reset-cat=\"1\">Show " +
            allCount + " " + (allCount === 1 ? "match" : "matches") + " across All Categories</button>" +
            "</div>";
        } else if (state.cat === "clips" && store.tier2Loading) {
          resultsEl.innerHTML = "<div class=\"lc-search-empty\"><p>Loading clip archive…</p></div>";
        } else {
          resultsEl.innerHTML = "<div class=\"lc-search-empty\">" +
            "<p>No matches found for <strong>" + escapeHtml(rawQ.trim()) + "</strong>.</p>" +
            "<p class=\"lc-search-empty__hint\">Try searching a dancer name, solo jazz move, aerial, routine, or event (e.g. <em>Shim Sham</em>, <em>Pancake</em>, <em>Frankie Manning</em>, <em>ILHC</em>).</p>" +
            "</div>";
        }
        state.activeIdx = -1;
        return;
      }

      const slice = res.items.slice(0, state.limit);
      if (state.activeIdx >= slice.length) {
        state.activeIdx = slice.length - 1;
      }

      const showThumbs = mode === "page" || mode === "modal";
      let listHtml = "";
      for (let i = 0; i < slice.length; i++) {
        listHtml += renderResultCard(slice[i], rawQ, i, state.activeIdx, showThumbs);
      }

      const remaining = res.items.length - slice.length;
      if (remaining > 0) {
        const step = mode === "page" ? 40 : 25;
        listHtml += "<div class=\"lc-search-more-wrap\">" +
          "<button type=\"button\" class=\"lc-search-more-btn\" data-lc-load-more=\"" + step + "\">" +
          "Show more results (" + remaining + " remaining)" +
          "</button></div>";
      }

      resultsEl.innerHTML = listHtml;
    }

    if (inputEl) {
      inputEl.addEventListener("focus", function() {
        state.panelOpen = true;
        render();
      });

      inputEl.addEventListener("click", function() {
        state.panelOpen = true;
        render();
      });

      inputEl.addEventListener("input", function() {
        state.panelOpen = true;
        state.limit = defaultLimit;
        state.activeIdx = mode === "modal" && inputEl.value.trim() ? 0 : -1;
        render();
      });

      inputEl.addEventListener("keydown", function(e) {
        if (!resultsEl) {
          return;
        }
        const cards = resultsEl.querySelectorAll(".lc-res[data-lc-res-idx]");
        if (e.key === "ArrowDown") {
          if (cards.length) {
            e.preventDefault();
            state.activeIdx = (state.activeIdx + 1) % cards.length;
            updateActiveHighlight();
          }
        } else if (e.key === "ArrowUp") {
          if (cards.length) {
            e.preventDefault();
            state.activeIdx = state.activeIdx <= 0 ? (cards.length - 1) : (state.activeIdx - 1);
            updateActiveHighlight();
          }
        } else if (e.key === "Enter") {
          if (state.activeIdx >= 0 && cards[state.activeIdx]) {
            e.preventDefault();
            const targetHref = cards[state.activeIdx].getAttribute("href");
            if (targetHref) {
              window.location.href = targetHref;
            }
          } else if (mode === "modal" && cards.length === 1) {
            e.preventDefault();
            window.location.href = cards[0].getAttribute("href");
          }
        } else if (e.key === "Escape") {
          if (mode === "inline" && state.panelOpen) {
            e.preventDefault();
            state.panelOpen = false;
            inputEl.blur();
            render();
          }
        }
      });
    }

    if (clearBtn) {
      clearBtn.addEventListener("click", function() {
        if (inputEl) {
          inputEl.value = "";
          inputEl.focus();
        }
        state.limit = defaultLimit;
        state.activeIdx = -1;
        render();
      });
    }

    rootEl.addEventListener("click", function(e) {
      const catBtn = e.target.closest("[data-lc-cat]");
      if (catBtn) {
        e.preventDefault();
        state.cat = catBtn.getAttribute("data-lc-cat") || "all";
        if (state.cat !== "clips" && state.cat !== "all") {
          state.clipType = "";
        }
        state.panelOpen = true;
        state.limit = defaultLimit;
        state.activeIdx = -1;
        render();
        return;
      }

      const syncBtn = e.target.closest("[data-lc-toggle-sync]");
      if (syncBtn) {
        e.preventDefault();
        state.sync = !state.sync;
        state.panelOpen = true;
        state.limit = defaultLimit;
        state.activeIdx = -1;
        render();
        return;
      }

      const typeBtn = e.target.closest("[data-lc-clip-type]");
      if (typeBtn) {
        e.preventDefault();
        state.clipType = typeBtn.getAttribute("data-lc-clip-type") || "";
        state.panelOpen = true;
        state.limit = defaultLimit;
        state.activeIdx = -1;
        render();
        return;
      }

      const resetBtn = e.target.closest("[data-lc-reset-cat]");
      if (resetBtn) {
        e.preventDefault();
        state.cat = "all";
        state.clipType = "";
        state.sync = false;
        state.limit = defaultLimit;
        state.activeIdx = -1;
        render();
        return;
      }

      const moreBtn = e.target.closest("[data-lc-load-more]");
      if (moreBtn) {
        e.preventDefault();
        const inc = parseInt(moreBtn.getAttribute("data-lc-load-more"), 10) || 25;
        state.limit += inc;
        render();
      }
    });

    if (mode === "inline") {
      document.addEventListener("click", function(e) {
        if (state.panelOpen && !rootEl.contains(e.target)) {
          state.panelOpen = false;
          render();
        }
      });
    }

    const widgetApi = {
      state: state,
      render: render,
      openPanel: function() {
        state.panelOpen = true;
        render();
      }
    };
    store.widgets.push(widgetApi);
    render();
    return widgetApi;
  }

  function notifyWidgets() {
    for (let i = 0; i < store.widgets.length; i++) {
      store.widgets[i].render();
    }
  }

  function mountAllWidgets() {
    const roots = document.querySelectorAll("[data-lc-search-widget]");
    for (let i = 0; i < roots.length; i++) {
      mountWidget(roots[i]);
    }
  }

  let initPromise = null;

  function loadCatalogAndActivate() {
    mountAllWidgets();
    if (initPromise) {
      return initPromise;
    }

    const preFetchedTier1 = window.LindySearchTier1Promise || fetch(tier1Url).then(function(res) {
      if (!res.ok) {
        throw new Error("HTTP " + res.status);
      }
      return res.json();
    });

    initPromise = preFetchedTier1
      .then(function(tier1Data) {
        ingestTier1(tier1Data);
        // Yield a frame so Tier-1 entities & segments paint immediately before fetching Tier-2 clips
        window.setTimeout(startTier2Fetch, 0);
      })
      .catch(function(err) {
        store.error = err || new Error("Failed to load search index");
        notifyWidgets();
      });

    return initPromise;
  }

  window.LindySearch = {
    initialized: true,
    activate: loadCatalogAndActivate,
    mountAll: mountAllWidgets,
    store: store
  };

  loadCatalogAndActivate();
})();
