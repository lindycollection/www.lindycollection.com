(function(global) {
  "use strict";

  var MAX_INITIAL_ROWS = 8;
  var DIMS = ["partner", "event", "year", "type", "song"];
  var DIM_PREFIX = {
    partner: "with ",
    event: "at ",
    year: "in ",
    type: "",
    song: "performing "
  };
  var DIM_LABEL = {
    partner: "Partner",
    event: "Event",
    year: "Year",
    type: "Type",
    song: "Song"
  };

  function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  function splitSlugs(raw) {
    if (!raw || raw === "all") {
      return [];
    }
    var parts = String(raw).split(/\s+/);
    var out = [];
    for (var i = 0; i < parts.length; i++) {
      if (parts[i]) {
        out.push(parts[i]);
      }
    }
    return out;
  }

  function makeSet(list) {
    var s = {};
    if (!list) {
      return s;
    }
    for (var i = 0; i < list.length; i++) {
      if (list[i]) {
        s[list[i]] = true;
      }
    }
    return s;
  }

  function addToSet(setObj, list) {
    if (!list) {
      return;
    }
    for (var i = 0; i < list.length; i++) {
      if (list[i]) {
        setObj[list[i]] = true;
      }
    }
  }

  function setsIntersect(a, b) {
    for (var k in a) {
      if (hasOwn(a, k) && hasOwn(b, k)) {
        return true;
      }
    }
    return false;
  }

  function intersectTwo(a, b) {
    var out = {};
    for (var k in a) {
      if (hasOwn(a, k) && hasOwn(b, k)) {
        out[k] = true;
      }
    }
    return out;
  }

  function countOverlap(setObj, pool) {
    var count = 0;
    for (var k in setObj) {
      if (hasOwn(setObj, k) && (!pool || hasOwn(pool, k))) {
        count++;
      }
    }
    return count;
  }

  function setSize(setObj) {
    var count = 0;
    for (var k in setObj) {
      if (hasOwn(setObj, k)) {
        count++;
      }
    }
    return count;
  }

  function parseQuery(search) {
    var out = {};
    var clean = String(search || "").replace(/^\?/, "");
    if (!clean) {
      return out;
    }
    var parts = clean.split("&");
    for (var i = 0; i < parts.length; i++) {
      if (!parts[i]) {
        continue;
      }
      var eq = parts[i].indexOf("=");
      var rawK = eq === -1 ? parts[i] : parts[i].slice(0, eq);
      var rawV = eq === -1 ? "" : parts[i].slice(eq + 1);
      var k = decodeURIComponent(rawK.replace(/\+/g, " "));
      var v = decodeURIComponent(rawV.replace(/\+/g, " "));
      if (k && v) {
        out[k] = v;
      }
    }
    return out;
  }

  function buildQuery(search, updates) {
    var clean = String(search || "").replace(/^\?/, "");
    var parts = clean ? clean.split("&") : [];
    var kept = [];
    for (var i = 0; i < parts.length; i++) {
      if (!parts[i]) {
        continue;
      }
      var eq = parts[i].indexOf("=");
      var rawK = eq === -1 ? parts[i] : parts[i].slice(0, eq);
      var k = decodeURIComponent(rawK.replace(/\+/g, " "));
      if (!hasOwn(updates, k)) {
        kept.push(parts[i]);
      }
    }
    for (var uk in updates) {
      if (hasOwn(updates, uk) && updates[uk]) {
        kept.push(encodeURIComponent(uk) + "=" + encodeURIComponent(updates[uk]));
      }
    }
    return kept.length ? "?" + kept.join("&") : "";
  }

  function createEl(doc, tag, className, text) {
    var el = doc.createElement(tag);
    if (className) {
      el.className = className;
    }
    if (text !== undefined && text !== null) {
      el.textContent = String(text);
    }
    return el;
  }

  function clearChildren(el) {
    if (!el) {
      return;
    }
    while (el.firstChild) {
      el.removeChild(el.firstChild);
    }
  }

  function sortRows(rows, mode) {
    var copy = rows.slice();
    copy.sort(function(a, b) {
      var aSpecial = a.is_solo || a.is_other;
      var bSpecial = b.is_solo || b.is_other;
      if (aSpecial !== bSpecial) {
        return aSpecial ? 1 : -1;
      }
      if (mode === "chrono") {
        var ay = a.first_year !== null && a.first_year !== undefined ? a.first_year : 9999;
        var by = b.first_year !== null && b.first_year !== undefined ? b.first_year : 9999;
        if (ay !== by) {
          return ay - by;
        }
        if (a.count !== b.count) {
          return b.count - a.count;
        }
      } else {
        if (a.count !== b.count) {
          return b.count - a.count;
        }
      }
      var at = String(a.title || "").toLowerCase();
      var bt = String(b.title || "").toLowerCase();
      if (at < bt) {
        return -1;
      }
      if (at > bt) {
        return 1;
      }
      return String(a.id || "") < String(b.id || "") ? -1 : 1;
    });
    return copy;
  }

  function initPersonTimeline(opts) {
    var doc = (opts && opts.document) || (typeof document !== "undefined" ? document : null);
    var win = (opts && opts.window) || (typeof window !== "undefined" ? window : null);
    if (!doc) {
      return null;
    }

    var tlRoot = doc.querySelector("[data-person-timeline]");
    var partnerBar = doc.querySelector("[data-partner-xref]");
    var eventBar = doc.querySelector("[data-event-xref]");
    var typeBar = doc.querySelector("[data-cliptype-xref]");
    var entityBars = doc.querySelectorAll("[data-entity-xref]");
    var songBar = null;
    for (var ebi = 0; ebi < entityBars.length; ebi++) {
      if (entityBars[ebi].getAttribute("data-xref-param") === "song") {
        songBar = entityBars[ebi];
        break;
      }
    }

    if (!tlRoot && !partnerBar && !eventBar && !typeBar && !songBar) {
      return null;
    }

    var managedBars = [];
    if (partnerBar) {
      partnerBar.setAttribute("data-filter-managed", "1");
      managedBars.push(partnerBar);
    }
    if (eventBar) {
      eventBar.setAttribute("data-filter-managed", "1");
      managedBars.push(eventBar);
    }
    if (typeBar) {
      typeBar.setAttribute("data-filter-managed", "1");
      managedBars.push(typeBar);
    }
    if (songBar) {
      songBar.setAttribute("data-filter-managed", "1");
      managedBars.push(songBar);
    }

    var tlData = null;
    if (tlRoot) {
      var jsonScript = tlRoot.querySelector("[data-person-timeline-json]");
      if (jsonScript && jsonScript.textContent) {
        try {
          tlData = JSON.parse(jsonScript.textContent);
        } catch (err) {
          tlData = null;
        }
      }
    }

    var cards = doc.querySelectorAll(".clip-cards-grid .clip-preview-card[data-clip-slug]");
    var cardGrid = doc.querySelector(".clip-cards-grid");
    var subtitle = doc.querySelector("[data-clips-filter-subtitle]");

    var allClips = {};
    var i;
    for (i = 0; i < cards.length; i++) {
      var cslug = cards[i].getAttribute("data-clip-slug") || "";
      if (cslug) {
        allClips[cslug] = true;
      }
    }
    if (tlData && tlData.clips) {
      for (var tSlug in tlData.clips) {
        if (hasOwn(tlData.clips, tSlug)) {
          allClips[tSlug] = true;
        }
      }
    }
    var totalClipCount = setSize(allClips);

    var dimClips = { partner: {}, event: {}, year: {}, type: {}, song: {} };
    var dimNames = { partner: {}, event: {}, year: {}, type: {}, song: {} };
    var eventParentSeries = {};
    var seriesEditions = {};
    var chipRegistry = [];

    function ensureDimSet(dim, id, name) {
      if (!hasOwn(dimClips[dim], id)) {
        dimClips[dim][id] = {};
      }
      if (name && !hasOwn(dimNames[dim], id)) {
        dimNames[dim][id] = name;
      }
      return dimClips[dim][id];
    }

    function registerChip(dim, id, btn, pill, isSubAll) {
      var countEl = btn.querySelector ? btn.querySelector(".people-subcat-btn__count") : null;
      var origCount = countEl ? countEl.textContent : "";
      chipRegistry.push({
        dim: dim,
        id: id,
        btn: btn,
        pill: pill || null,
        countEl: countEl,
        origCount: origCount,
        isSubAll: Boolean(isSubAll)
      });
    }

    if (tlData) {
      var pr = tlData.partner_rows || [];
      for (i = 0; i < pr.length; i++) {
        var prow = pr[i];
        var pset = ensureDimSet("partner", prow.id, prow.title);
        for (var pcol in prow.cells) {
          if (hasOwn(prow.cells, pcol)) {
            addToSet(pset, prow.cells[pcol]);
          }
        }
      }

      var er = tlData.event_rows || [];
      for (i = 0; i < er.length; i++) {
        var erow = er[i];
        var eset = ensureDimSet("event", erow.id, erow.title);
        for (var ecol in erow.cells) {
          if (hasOwn(erow.cells, ecol)) {
            addToSet(eset, erow.cells[ecol]);
          }
        }
        if (erow.edition_id && erow.edition_id !== erow.id) {
          var singleEdSet = ensureDimSet("event", erow.edition_id, erow.title);
          for (var scol in erow.cells) {
            if (hasOwn(erow.cells, scol)) {
              addToSet(singleEdSet, erow.cells[scol]);
            }
          }
        }
      }

      var cols = tlData.columns || [];
      for (i = 0; i < cols.length; i++) {
        dimNames.year[cols[i].key] = cols[i].label;
        ensureDimSet("year", cols[i].key, cols[i].label);
      }
      if (tlData.has_undated) {
        dimNames.year.undated = "Undated";
        addToSet(ensureDimSet("year", "undated", "Undated"), tlData.undated_clips || []);
      }

      var ctypes = tlData.clip_types || [];
      for (i = 0; i < ctypes.length; i++) {
        ensureDimSet("type", ctypes[i].id, ctypes[i].label);
      }

      if (tlData.clips) {
        for (var cKey in tlData.clips) {
          if (!hasOwn(tlData.clips, cKey)) {
            continue;
          }
          var cd = tlData.clips[cKey];
          if (cd.y) {
            ensureDimSet("year", cd.y, cd.y === "undated" ? "Undated" : cd.y)[cKey] = true;
          }
          if (cd.ct) {
            ensureDimSet("type", cd.ct, cd.ct)[cKey] = true;
          }
          if (cd.ev && cd.evt) {
            for (var evi = 0; evi < cd.ev.length; evi++) {
              ensureDimSet("event", cd.ev[evi], cd.evt[evi] || cd.ev[evi])[cKey] = true;
            }
          }
          if (cd.es && cd.est) {
            for (var esi = 0; esi < cd.es.length; esi++) {
              ensureDimSet("event", cd.es[esi], cd.est[esi] || cd.es[esi])[cKey] = true;
            }
          }
        }
      }
    }

    function indexBarChips(bar, dim, idAttr, nameAttr, clipsAttr, pillAttr) {
      if (!bar) {
        return;
      }
      var btns = bar.querySelectorAll("[" + idAttr + "]");
      var pillMap = {};
      if (pillAttr) {
        var pillNodes = bar.querySelectorAll("[" + pillAttr + "]");
        for (var pni = 0; pni < pillNodes.length; pni++) {
          pillMap[pillNodes[pni].getAttribute(pillAttr)] = pillNodes[pni];
        }
      }
      for (var bi = 0; bi < btns.length; bi++) {
        var btn = btns[bi];
        var id = btn.getAttribute(idAttr) || "all";
        var isSubAll = btn.getAttribute("data-event-sub-all") === "1";
        var name = btn.getAttribute(nameAttr) || id;
        if (id !== "all") {
          var slugList = splitSlugs(btn.getAttribute(clipsAttr));
          var setObj = ensureDimSet(dim, id, name);
          addToSet(setObj, slugList);
          dimNames[dim][id] = name;
          if (dim === "event") {
            var parentSid = btn.getAttribute("data-event-parent-series");
            if (parentSid) {
              eventParentSeries[id] = parentSid;
              if (!hasOwn(seriesEditions, parentSid)) {
                seriesEditions[parentSid] = [];
              }
              if (seriesEditions[parentSid].indexOf(id) === -1) {
                seriesEditions[parentSid].push(id);
              }
            }
          }
        }
        registerChip(dim, id, btn, id !== "all" ? pillMap[id] : null, isSubAll);
      }
    }

    indexBarChips(partnerBar, "partner", "data-partner-id", "data-partner-name", "data-partner-clips", "data-partner-pill");
    indexBarChips(eventBar, "event", "data-event-id", "data-event-name", "data-event-clips", "data-event-pill");
    indexBarChips(typeBar, "type", "data-cliptype-id", "data-cliptype-name", "data-cliptype-clips", null);
    indexBarChips(songBar, "song", "data-xref-id", "data-xref-name", "data-xref-clips", "data-xref-pill");

    var eventSubrows = eventBar ? eventBar.querySelectorAll("[data-event-editions-for]") : [];

    var state = {
      partner: null,
      event: null,
      year: null,
      type: null,
      song: null
    };
    var currentView = (tlRoot && tlRoot.getAttribute("data-pt-default-view")) || "partners";
    var currentSort = "clips";
    var isExpanded = false;
    var hoverState = null;

    var clearSubtitleBtn = null;
    if (subtitle && subtitle.parentNode && doc.createElement) {
      clearSubtitleBtn = createEl(doc, "button", "clips-filter-clear", "Clear filters");
      clearSubtitleBtn.setAttribute("type", "button");
      clearSubtitleBtn.hidden = true;
      clearSubtitleBtn.addEventListener("click", function() {
        clearAllFilters(true);
      });
      subtitle.parentNode.appendChild(clearSubtitleBtn);
    }

    var emptyStateEl = null;
    if (cardGrid && doc.createElement) {
      emptyStateEl = createEl(doc, "div", "clips-empty-state");
      emptyStateEl.hidden = true;
      var emptyMsg = createEl(doc, "p", "clips-empty-state__msg", "No clips match the current combination of filters.");
      var emptyBtn = createEl(doc, "button", "clips-empty-state__btn", "Clear all filters");
      emptyBtn.setAttribute("type", "button");
      emptyBtn.addEventListener("click", function() {
        clearAllFilters(true);
      });
      emptyStateEl.appendChild(emptyMsg);
      emptyStateEl.appendChild(emptyBtn);
      cardGrid.appendChild(emptyStateEl);
    }

    var activeBar = tlRoot ? tlRoot.querySelector("[data-pt-active-bar]") : null;
    var activeTokensWrap = tlRoot ? tlRoot.querySelector("[data-pt-active-tokens]") : null;
    var clearAllBtn = tlRoot ? tlRoot.querySelector("[data-pt-clear-all]") : null;
    var viewBtns = tlRoot ? tlRoot.querySelectorAll("[data-pt-view]") : [];
    var sortBtns = tlRoot ? tlRoot.querySelectorAll("[data-pt-sort]") : [];
    var legendBtns = tlRoot ? tlRoot.querySelectorAll("[data-pt-legend-type]") : [];
    var matrixEl = tlRoot ? tlRoot.querySelector("[data-pt-matrix]") : null;
    var moreWrap = tlRoot ? tlRoot.querySelector("[data-pt-more-wrap]") : null;
    var tooltipEl = tlRoot ? tlRoot.querySelector("[data-pt-tooltip]") : null;

    var renderedRowEls = [];
    var renderedColEls = [];
    var renderedCellEls = [];

    function hasAnyActiveFilter() {
      for (var i = 0; i < DIMS.length; i++) {
        if (state[DIMS[i]]) {
          return true;
        }
      }
      return false;
    }

    function computePool(excludeDim) {
      var pool = null;
      for (var i = 0; i < DIMS.length; i++) {
        var d = DIMS[i];
        if (d === excludeDim || !state[d]) {
          continue;
        }
        var dSet = hasOwn(dimClips[d], state[d]) ? dimClips[d][state[d]] : {};
        pool = pool === null ? dSet : intersectTwo(pool, dSet);
      }
      return pool;
    }

    function hasOtherActiveFilter(excludeDim) {
      for (var i = 0; i < DIMS.length; i++) {
        var d = DIMS[i];
        if (d !== excludeDim && state[d]) {
          return true;
        }
      }
      return false;
    }

    function activeSeriesIdForEvent() {
      if (!state.event) {
        return null;
      }
      if (hasOwn(seriesEditions, state.event)) {
        return state.event;
      }
      if (hasOwn(eventParentSeries, state.event)) {
        return eventParentSeries[state.event];
      }
      return null;
    }

    function syncUrlState() {
      if (!win || !win.history || !win.history.replaceState || !win.location) {
        return;
      }
      var updates = {};
      for (var i = 0; i < DIMS.length; i++) {
        var d = DIMS[i];
        updates[d] = state[d] || "";
      }
      var qs = buildQuery(win.location.search, updates);
      win.history.replaceState(null, "", (win.location.pathname || "") + qs + (win.location.hash || ""));
    }

    function renderActiveBar() {
      if (!activeBar || !activeTokensWrap) {
        return;
      }
      var any = hasAnyActiveFilter();
      activeBar.hidden = !any;
      clearChildren(activeTokensWrap);
      if (!any) {
        return;
      }
      for (var i = 0; i < DIMS.length; i++) {
        (function(dim) {
          var val = state[dim];
          if (!val) {
            return;
          }
          var label = dimNames[dim][val] || val;
          var tok = createEl(doc, "button", "person-timeline__active-token");
          tok.setAttribute("type", "button");
          tok.setAttribute("aria-label", "Remove " + DIM_LABEL[dim] + " filter: " + label);
          tok.appendChild(createEl(doc, "span", "person-timeline__active-token-k", DIM_LABEL[dim] + ":"));
          tok.appendChild(createEl(doc, "span", "person-timeline__active-token-v", label));
          tok.appendChild(createEl(doc, "span", "person-timeline__active-token-x", "×"));
          tok.addEventListener("click", function() {
            state[dim] = null;
            applyState(true);
          });
          activeTokensWrap.appendChild(tok);
        })(DIMS[i]);
      }
    }

    function updateCardsAndSubtitle(activePool) {
      var shown = 0;
      for (var i = 0; i < cards.length; i++) {
        var slug = cards[i].getAttribute("data-clip-slug") || "";
        var vis = activePool === null || hasOwn(activePool, slug);
        cards[i].hidden = !vis;
        if (cards[i].style) {
          cards[i].style.display = vis ? "flex" : "none";
        }
        if (vis) {
          shown++;
        }
      }
      var any = hasAnyActiveFilter();
      if (subtitle) {
        if (!any) {
          subtitle.hidden = true;
          subtitle.textContent = "";
        } else {
          var parts = [];
          for (var d = 0; d < DIMS.length; d++) {
            var dim = DIMS[d];
            if (state[dim]) {
              var nm = dimNames[dim][state[dim]] || state[dim];
              parts.push(DIM_PREFIX[dim] + nm);
            }
          }
          subtitle.hidden = false;
          subtitle.textContent = parts.join(" · ") + " (" + shown + ")";
        }
      }
      if (clearSubtitleBtn) {
        clearSubtitleBtn.hidden = !any;
      }
      if (emptyStateEl) {
        emptyStateEl.hidden = !(any && shown === 0);
      }
    }

    function updateChipBars() {
      var poolsByDim = {};
      var otherActiveByDim = {};
      for (var d = 0; d < DIMS.length; d++) {
        var dm = DIMS[d];
        poolsByDim[dm] = computePool(dm);
        otherActiveByDim[dm] = hasOtherActiveFilter(dm);
      }
      var activeSeries = activeSeriesIdForEvent();

      for (var i = 0; i < chipRegistry.length; i++) {
        var ch = chipRegistry[i];
        var pool = poolsByDim[ch.dim];
        var otherOn = otherActiveByDim[ch.dim];
        var isAll = ch.id === "all";
        var isOn;
        if (isAll) {
          isOn = !state[ch.dim];
        } else if (ch.dim === "event" && ch.isSubAll) {
          isOn = state.event === ch.id;
        } else if (ch.dim === "event" && ch.btn.getAttribute("data-event-is-series") === "1") {
          isOn = state.event === ch.id || activeSeries === ch.id;
        } else {
          isOn = state[ch.dim] === ch.id;
        }

        ch.btn.classList.toggle("is-active", isOn);
        ch.btn.setAttribute("aria-pressed", isOn ? "true" : "false");
        if (ch.btn.getAttribute("data-event-is-series") === "1" && !ch.isSubAll) {
          ch.btn.setAttribute("aria-expanded", activeSeries === ch.id ? "true" : "false");
        }
        if (ch.pill) {
          ch.pill.classList.toggle("is-active", isOn);
        }

        if (isAll) {
          if (ch.countEl) {
            ch.countEl.textContent = otherOn && pool ? String(countOverlap(allClips, pool)) : ch.origCount;
          }
          ch.btn.classList.remove("is-dimmed");
          ch.btn.classList.remove("is-related");
          continue;
        }

        var cSet = hasOwn(dimClips[ch.dim], ch.id) ? dimClips[ch.dim][ch.id] : {};
        var matchCnt = otherOn && pool ? countOverlap(cSet, pool) : setSize(cSet);
        if (ch.countEl) {
          ch.countEl.textContent = otherOn && pool ? String(matchCnt) : ch.origCount;
        }
        var dimmed = !isOn && otherOn && matchCnt === 0;
        var related = !isOn && otherOn && matchCnt > 0;
        ch.btn.classList.toggle("is-dimmed", dimmed);
        ch.btn.classList.toggle("is-related", related);
        if (ch.pill) {
          ch.pill.classList.toggle("is-dimmed", dimmed);
          ch.pill.classList.toggle("is-related", related);
        }
      }

      for (var sr = 0; sr < eventSubrows.length; sr++) {
        var sid = eventSubrows[sr].getAttribute("data-event-editions-for");
        eventSubrows[sr].hidden = sid !== activeSeries;
      }

      var typePool = poolsByDim.type;
      var otherTypeOn = otherActiveByDim.type;
      for (var li = 0; li < legendBtns.length; li++) {
        var lbtn = legendBtns[li];
        var tid = lbtn.getAttribute("data-pt-legend-type");
        var tOn = state.type === tid;
        var tSet = hasOwn(dimClips.type, tid) ? dimClips.type[tid] : {};
        var tCnt = otherTypeOn && typePool ? countOverlap(tSet, typePool) : setSize(tSet);
        lbtn.classList.toggle("is-active", tOn);
        lbtn.setAttribute("aria-pressed", tOn ? "true" : "false");
        lbtn.classList.toggle("is-dimmed", !tOn && otherTypeOn && tCnt === 0);
        lbtn.classList.toggle("is-related", !tOn && otherTypeOn && tCnt > 0);
        var lcntEl = lbtn.querySelector ? lbtn.querySelector(".person-timeline__legend-count") : null;
        if (lcntEl) {
          lcntEl.textContent = String(tCnt);
        }
      }
    }

    function applyHoverClasses() {
      var hClips = hoverState ? hoverState.clips : null;
      var hActive = Boolean(hClips);
      if (tlRoot) {
        tlRoot.classList.toggle("is-hover-active", hActive);
      }

      var i;
      for (i = 0; i < renderedRowEls.length; i++) {
        var rInfo = renderedRowEls[i];
        var rHit = hActive && setsIntersect(rInfo.clips, hClips);
        rInfo.el.classList.toggle("is-hover-highlight", rHit);
      }
      for (i = 0; i < renderedColEls.length; i++) {
        var cInfo = renderedColEls[i];
        var cHit = hActive && setsIntersect(cInfo.clips, hClips);
        cInfo.el.classList.toggle("is-hover-highlight", cHit);
      }
      for (i = 0; i < renderedCellEls.length; i++) {
        var clInfo = renderedCellEls[i];
        var clHit = hActive && setsIntersect(clInfo.clips, hClips);
        clInfo.el.classList.toggle("is-hover-highlight", clHit);
      }

      for (i = 0; i < chipRegistry.length; i++) {
        var ch = chipRegistry[i];
        if (ch.id === "all") {
          continue;
        }
        var isSrc = hoverState && hoverState.sourceDim === ch.dim && hoverState.sourceId === ch.id;
        var chipClips = hasOwn(dimClips[ch.dim], ch.id) ? dimClips[ch.dim][ch.id] : {};
        var hit = hActive && !isSrc && setsIntersect(chipClips, hClips);
        ch.btn.classList.toggle("is-hover-highlight", hit);
        if (ch.pill) {
          ch.pill.classList.toggle("is-hover-highlight", hit);
        }
      }
    }

    function setHover(clipsObj, sourceDim, sourceId) {
      hoverState = {
        clips: clipsObj || {},
        sourceDim: sourceDim || null,
        sourceId: sourceId || null
      };
      applyHoverClasses();
    }

    function clearHover() {
      hoverState = null;
      applyHoverClasses();
      hideTooltip();
    }

    function hideTooltip() {
      if (tooltipEl) {
        tooltipEl.hidden = true;
      }
    }

    function showTooltip(targetEl, rowObj, colObj, cellSlugs) {
      if (!tooltipEl || !tlRoot || !tlData || !tlData.clips) {
        return;
      }
      clearChildren(tooltipEl);
      var colLabel = colObj.label || (colObj.key === "undated" ? "Undated" : colObj.key);
      var hdr = createEl(doc, "div", "person-timeline__tooltip-title", rowObj.title + " · " + colLabel);
      tooltipEl.appendChild(hdr);

      var maxShow = 5;
      for (var i = 0; i < cellSlugs.length && i < maxShow; i++) {
        var slug = cellSlugs[i];
        var cd = tlData.clips[slug];
        if (!cd) {
          continue;
        }
        var item = createEl(doc, "div", "person-timeline__tooltip-item");
        var dot = createEl(doc, "span", "person-timeline__marker person-timeline__marker--" + (cd.ct || "other"));
        item.appendChild(dot);
        var txtWrap = createEl(doc, "div", "person-timeline__tooltip-item-body");
        txtWrap.appendChild(createEl(doc, "div", "person-timeline__tooltip-clip", cd.t || slug));
        var metaParts = [];
        if (currentView === "partners" && cd.evt && cd.evt.length) {
          metaParts.push(cd.evt.join(", "));
        } else if (currentView === "events" && cd.pt && cd.pt.length) {
          metaParts.push("w/ " + cd.pt.join(", "));
        }
        if (cd.ct && cd.ct !== "other") {
          metaParts.push(cd.ct);
        }
        if (metaParts.length) {
          txtWrap.appendChild(createEl(doc, "div", "person-timeline__tooltip-sub", metaParts.join(" · ")));
        }
        item.appendChild(txtWrap);
        tooltipEl.appendChild(item);
      }
      if (cellSlugs.length > maxShow) {
        tooltipEl.appendChild(createEl(doc, "div", "person-timeline__tooltip-more", "+" + (cellSlugs.length - maxShow) + " more clip(s)"));
      }
      tooltipEl.hidden = false;

      if (targetEl.getBoundingClientRect && tlRoot.getBoundingClientRect) {
        var rootRect = tlRoot.getBoundingClientRect();
        var cellRect = targetEl.getBoundingClientRect();
        var left = (cellRect.left - rootRect.left) + (cellRect.width / 2);
        var top = cellRect.top - rootRect.top - 8;
        var tipW = tooltipEl.offsetWidth || 240;
        var rootW = rootRect.width || 600;
        var half = tipW / 2;
        var clamped = Math.max(half + 8, Math.min(rootW - half - 8, left));
        tooltipEl.style.left = Math.round(clamped) + "px";
        tooltipEl.style.top = Math.round(top) + "px";
      }
    }

    function renderMatrix(activePool) {
      if (!tlRoot || !matrixEl || !tlData) {
        return;
      }
      renderedRowEls = [];
      renderedColEls = [];
      renderedCellEls = [];
      clearChildren(matrixEl);
      if (moreWrap) {
        clearChildren(moreWrap);
      }

      var rawRows = currentView === "events" ? (tlData.event_rows || []) : (tlData.partner_rows || []);
      var sortedRows = sortRows(rawRows, currentSort);
      var anyActive = hasAnyActiveFilter();
      var activeDimForRow = currentView === "events" ? "event" : "partner";

      var visibleRows = [];
      var hiddenCount = 0;
      var activeSeries = currentView === "events" ? activeSeriesIdForEvent() : null;
      for (var ri = 0; ri < sortedRows.length; ri++) {
        var r = sortedRows[ri];
        var isRowActive = state[activeDimForRow] === r.id || (r.edition_id && state[activeDimForRow] === r.edition_id) || (activeSeries && r.id === activeSeries);
        if (isExpanded || ri < MAX_INITIAL_ROWS || isRowActive) {
          visibleRows.push(r);
        } else {
          hiddenCount++;
        }
      }

      var cols = (tlData.columns || []).slice();
      if (tlData.has_undated) {
        cols.push({
          key: "undated",
          label: "Undated",
          year: null,
          gap_before: false,
          gap_years: 0,
          count: (tlData.undated_clips || []).length,
          is_undated: true
        });
      }

      var maxColCount = 1;
      for (var ci = 0; ci < cols.length; ci++) {
        if (!cols[ci].is_undated && cols[ci].count > maxColCount) {
          maxColCount = cols[ci].count;
        }
      }

      var table = createEl(doc, "table", "person-timeline__table");
      var thead = createEl(doc, "thead");
      var headRow = createEl(doc, "tr");
      var corner = createEl(doc, "th", "person-timeline__corner", currentView === "events" ? "Event Series" : "Partner");
      corner.setAttribute("scope", "col");
      headRow.appendChild(corner);

      for (var hi = 0; hi < cols.length; hi++) {
        (function(col) {
          var th = createEl(doc, "th", "person-timeline__col-head");
          th.setAttribute("scope", "col");
          if (col.gap_before) {
            th.classList.add("person-timeline__col-head--gap");
            th.setAttribute("title", col.gap_years + "-year gap");
          }
          if (col.is_undated) {
            th.classList.add("person-timeline__col-head--undated");
          }
          var colSet = hasOwn(dimClips.year, col.key) ? dimClips.year[col.key] : {};
          var colActive = state.year === col.key;
          var colBtn = createEl(doc, "button", "person-timeline__col-btn");
          colBtn.setAttribute("type", "button");
          colBtn.setAttribute("data-pt-col-key", col.key);
          colBtn.setAttribute("aria-pressed", colActive ? "true" : "false");
          colBtn.setAttribute("title", "Filter clips in " + col.label + " (" + col.count + ")");
          if (col.gap_before) {
            colBtn.appendChild(createEl(doc, "span", "person-timeline__gap-mark", "⋯"));
          }
          var barWrap = createEl(doc, "span", "person-timeline__col-bar-wrap");
          var barFill = createEl(doc, "span", "person-timeline__col-bar");
          var pct = col.is_undated ? 25 : Math.max(18, Math.round((col.count / maxColCount) * 100));
          barFill.style.height = pct + "%";
          barWrap.appendChild(barFill);
          colBtn.appendChild(barWrap);
          colBtn.appendChild(createEl(doc, "span", "person-timeline__col-label", col.label));

          if (colActive) {
            th.classList.add("is-active");
            colBtn.classList.add("is-active");
          } else if (anyActive && activePool && !setsIntersect(colSet, activePool)) {
            th.classList.add("is-dimmed");
          }

          colBtn.addEventListener("click", function() {
            state.year = state.year === col.key ? null : col.key;
            hoverState = null;
            hideTooltip();
            applyState(true);
          });
          colBtn.addEventListener("mouseenter", function() {
            setHover(colSet, "year", col.key);
          });
          colBtn.addEventListener("focus", function() {
            setHover(colSet, "year", col.key);
          });
          colBtn.addEventListener("mouseleave", clearHover);
          colBtn.addEventListener("blur", clearHover);

          th.appendChild(colBtn);
          headRow.appendChild(th);
          renderedColEls.push({ el: th, key: col.key, clips: colSet });
        })(cols[hi]);
      }
      thead.appendChild(headRow);
      table.appendChild(thead);

      var tbody = createEl(doc, "tbody");
      for (var vi = 0; vi < visibleRows.length; vi++) {
        (function(row) {
          var tr = createEl(doc, "tr", "person-timeline__row");
          if (row.is_solo || row.is_other) {
            tr.classList.add("person-timeline__row--special");
          }
          var rowClips = {};
          for (var ck in row.cells) {
            if (hasOwn(row.cells, ck)) {
              addToSet(rowClips, row.cells[ck]);
            }
          }
          var rowFilterId = (currentView === "events" && row.edition_id) ? row.edition_id : row.id;
          var isRowActive = state[activeDimForRow] === rowFilterId || state[activeDimForRow] === row.id || (currentView === "events" && activeSeries && activeSeries === row.id);
          var rowMatches = !anyActive || (activePool && setsIntersect(rowClips, activePool));
          if (isRowActive) {
            tr.classList.add("is-active");
          } else if (anyActive && !rowMatches) {
            tr.classList.add("is-dimmed");
          }

          var rowHead = createEl(doc, "th", "person-timeline__row-head");
          rowHead.setAttribute("scope", "row");
          var labelWrap = createEl(doc, "div", "person-timeline__row-wrap");
          var rowBtn = createEl(doc, "button", "person-timeline__row-btn");
          rowBtn.setAttribute("type", "button");
          rowBtn.setAttribute("data-pt-row-id", rowFilterId);
          rowBtn.setAttribute("aria-pressed", isRowActive ? "true" : "false");
          rowBtn.setAttribute("title", "Filter by " + row.title + " (" + row.count + ")");
          rowBtn.appendChild(createEl(doc, "span", "person-timeline__row-name", row.title));
          rowBtn.appendChild(createEl(doc, "span", "person-timeline__row-count", String(row.count)));
          if (isRowActive) {
            rowBtn.classList.add("is-active");
          }
          rowBtn.addEventListener("click", function() {
            if (state[activeDimForRow] === rowFilterId || state[activeDimForRow] === row.id) {
              state[activeDimForRow] = null;
            } else {
              state[activeDimForRow] = rowFilterId;
            }
            hoverState = null;
            hideTooltip();
            applyState(true);
          });
          rowBtn.addEventListener("mouseenter", function() {
            setHover(rowClips, activeDimForRow, rowFilterId);
          });
          rowBtn.addEventListener("focus", function() {
            setHover(rowClips, activeDimForRow, rowFilterId);
          });
          rowBtn.addEventListener("mouseleave", clearHover);
          rowBtn.addEventListener("blur", clearHover);
          labelWrap.appendChild(rowBtn);

          if (row.url) {
            var extLink = createEl(doc, "a", "person-timeline__row-link", "↗");
            extLink.setAttribute("href", row.url);
            extLink.setAttribute("title", "Visit " + row.title);
            extLink.setAttribute("aria-label", "Visit " + row.title);
            labelWrap.appendChild(extLink);
          }

          rowHead.appendChild(labelWrap);
          tr.appendChild(rowHead);
          renderedRowEls.push({ el: tr, id: rowFilterId, clips: rowClips });

          for (var cIdx = 0; cIdx < cols.length; cIdx++) {
            (function(col) {
              var td = createEl(doc, "td", "person-timeline__cell");
              if (col.gap_before) {
                td.classList.add("person-timeline__cell--gap");
              }
              if (col.is_undated) {
                td.classList.add("person-timeline__cell--undated");
              }
              var cellSlugs = (row.cells && row.cells[col.key]) ? row.cells[col.key] : [];
              if (!cellSlugs.length) {
                tr.appendChild(td);
                return;
              }
              var cellSet = makeSet(cellSlugs);
              var cellMatches = !anyActive || (activePool && setsIntersect(cellSet, activePool));
              var cellBtn = createEl(doc, "button", "person-timeline__cell-btn");
              cellBtn.setAttribute("type", "button");
              cellBtn.setAttribute("data-pt-cell-row", rowFilterId);
              cellBtn.setAttribute("data-pt-cell-col", col.key);
              cellBtn.setAttribute("data-pt-cell-clips", cellSlugs.join(" "));
              cellBtn.setAttribute("aria-label", row.title + " in " + col.label + ": " + cellSlugs.length + (cellSlugs.length === 1 ? " clip" : " clips"));
              if (anyActive) {
                cellBtn.classList.add(cellMatches ? "is-matched" : "is-dimmed");
              }

              var markersWrap = createEl(doc, "span", "person-timeline__markers");
              var maxDots = 3;
              for (var mi = 0; mi < cellSlugs.length && mi < maxDots; mi++) {
                var mSlug = cellSlugs[mi];
                var mClip = tlData.clips && tlData.clips[mSlug];
                var mType = (mClip && mClip.ct) ? mClip.ct : "other";
                var mDot = createEl(doc, "span", "person-timeline__marker person-timeline__marker--" + mType);
                if (anyActive && activePool && !hasOwn(activePool, mSlug)) {
                  mDot.classList.add("is-dimmed");
                }
                markersWrap.appendChild(mDot);
              }
              if (cellSlugs.length > maxDots) {
                markersWrap.appendChild(createEl(doc, "span", "person-timeline__cell-more", "+" + (cellSlugs.length - maxDots)));
              }
              cellBtn.appendChild(markersWrap);

              var targetEventForCell = rowFilterId;
              if (currentView === "events" && !row.is_other && tlData.clips) {
                var uniqueEds = {};
                var edCount = 0;
                var lastEd = null;
                for (var uei = 0; uei < cellSlugs.length; uei++) {
                  var uc = tlData.clips[cellSlugs[uei]];
                  if (uc && uc.ev && uc.ev.length) {
                    for (var uej = 0; uej < uc.ev.length; uej++) {
                      var edId = uc.ev[uej];
                      if (!hasOwn(uniqueEds, edId)) {
                        uniqueEds[edId] = true;
                        edCount++;
                        lastEd = edId;
                      }
                    }
                  }
                }
                if (edCount === 1 && lastEd) {
                  targetEventForCell = lastEd;
                }
              }

              cellBtn.addEventListener("click", function() {
                var tgtId = currentView === "events" ? targetEventForCell : rowFilterId;
                var alreadyCell = state[activeDimForRow] === tgtId && state.year === col.key;
                if (alreadyCell) {
                  state[activeDimForRow] = null;
                  state.year = null;
                } else {
                  state[activeDimForRow] = tgtId;
                  state.year = col.key;
                }
                hoverState = null;
                hideTooltip();
                applyState(true);
              });
              cellBtn.addEventListener("mouseenter", function() {
                setHover(cellSet, "cell", rowFilterId + "|" + col.key);
                showTooltip(cellBtn, row, col, cellSlugs);
              });
              cellBtn.addEventListener("focus", function() {
                setHover(cellSet, "cell", rowFilterId + "|" + col.key);
                showTooltip(cellBtn, row, col, cellSlugs);
              });
              cellBtn.addEventListener("mouseleave", clearHover);
              cellBtn.addEventListener("blur", clearHover);

              td.appendChild(cellBtn);
              tr.appendChild(td);
              renderedCellEls.push({ el: cellBtn, row: rowFilterId, col: col.key, clips: cellSet });
            })(cols[cIdx]);
          }
          tbody.appendChild(tr);
        })(visibleRows[vi]);
      }

      table.appendChild(tbody);
      matrixEl.appendChild(table);

      if (moreWrap) {
        if (sortedRows.length > MAX_INITIAL_ROWS) {
          moreWrap.hidden = false;
          var noun = currentView === "events" ? "event series" : "partners";
          var moreBtn = createEl(
            doc,
            "button",
            "person-timeline__more-btn",
            isExpanded ? "Show fewer ▴" : "+ " + hiddenCount + " more " + noun + " ▾"
          );
          moreBtn.setAttribute("type", "button");
          moreBtn.setAttribute("aria-expanded", isExpanded ? "true" : "false");
          moreBtn.addEventListener("click", function() {
            isExpanded = !isExpanded;
            renderMatrix(computePool(null));
            applyHoverClasses();
          });
          moreWrap.appendChild(moreBtn);
        } else {
          moreWrap.hidden = true;
        }
      }
    }

    function applyState(syncUrl) {
      var activePool = computePool(null);
      updateCardsAndSubtitle(activePool);
      updateChipBars();
      renderActiveBar();
      if (tlRoot && tlData) {
        renderMatrix(activePool);
      }
      applyHoverClasses();
      if (syncUrl) {
        syncUrlState();
      }
    }

    function clearAllFilters(syncUrl) {
      for (var i = 0; i < DIMS.length; i++) {
        state[DIMS[i]] = null;
      }
      applyState(syncUrl);
    }

    for (var cri = 0; cri < chipRegistry.length; cri++) {
      (function(ch) {
        ch.btn.addEventListener("click", function() {
          if (ch.id === "all") {
            state[ch.dim] = null;
          } else if (ch.isSubAll) {
            state[ch.dim] = ch.id;
          } else if (state[ch.dim] === ch.id) {
            state[ch.dim] = null;
          } else {
            state[ch.dim] = ch.id;
          }
          applyState(true);
        });
        if (ch.id !== "all") {
          var cSet = hasOwn(dimClips[ch.dim], ch.id) ? dimClips[ch.dim][ch.id] : {};
          ch.btn.addEventListener("mouseenter", function() {
            setHover(cSet, ch.dim, ch.id);
          });
          ch.btn.addEventListener("focus", function() {
            setHover(cSet, ch.dim, ch.id);
          });
          ch.btn.addEventListener("mouseleave", clearHover);
          ch.btn.addEventListener("blur", clearHover);
        }
      })(chipRegistry[cri]);
    }

    for (var vbi = 0; vbi < viewBtns.length; vbi++) {
      (function(vb) {
        vb.addEventListener("click", function() {
          var nextView = vb.getAttribute("data-pt-view");
          if (!nextView || nextView === currentView) {
            return;
          }
          currentView = nextView;
          isExpanded = false;
          for (var j = 0; j < viewBtns.length; j++) {
            var on = viewBtns[j].getAttribute("data-pt-view") === currentView;
            viewBtns[j].classList.toggle("is-active", on);
            viewBtns[j].setAttribute("aria-pressed", on ? "true" : "false");
          }
          hideTooltip();
          renderMatrix(computePool(null));
          applyHoverClasses();
        });
      })(viewBtns[vbi]);
    }

    for (var sbi = 0; sbi < sortBtns.length; sbi++) {
      (function(sb) {
        sb.addEventListener("click", function() {
          var nextSort = sb.getAttribute("data-pt-sort");
          if (!nextSort || nextSort === currentSort) {
            return;
          }
          currentSort = nextSort;
          for (var j = 0; j < sortBtns.length; j++) {
            var on = sortBtns[j].getAttribute("data-pt-sort") === currentSort;
            sortBtns[j].classList.toggle("is-active", on);
            sortBtns[j].setAttribute("aria-pressed", on ? "true" : "false");
          }
          renderMatrix(computePool(null));
          applyHoverClasses();
        });
      })(sortBtns[sbi]);
    }

    for (var lbi = 0; lbi < legendBtns.length; lbi++) {
      (function(lb) {
        var tid = lb.getAttribute("data-pt-legend-type");
        var tSet = hasOwn(dimClips.type, tid) ? dimClips.type[tid] : {};
        lb.addEventListener("click", function() {
          state.type = state.type === tid ? null : tid;
          applyState(true);
        });
        lb.addEventListener("mouseenter", function() {
          setHover(tSet, "type", tid);
        });
        lb.addEventListener("focus", function() {
          setHover(tSet, "type", tid);
        });
        lb.addEventListener("mouseleave", clearHover);
        lb.addEventListener("blur", clearHover);
      })(legendBtns[lbi]);
    }

    if (clearAllBtn) {
      clearAllBtn.addEventListener("click", function() {
        clearAllFilters(true);
      });
    }

    var initParams = parseQuery(win && win.location ? win.location.search : "");
    for (var di = 0; di < DIMS.length; di++) {
      var dim = DIMS[di];
      var pv = initParams[dim];
      if (pv && hasOwn(dimClips[dim], pv)) {
        state[dim] = pv;
      }
    }

    applyState(false);

    return {
      getState: function() {
        return {
          partner: state.partner,
          event: state.event,
          year: state.year,
          type: state.type,
          song: state.song
        };
      },
      getView: function() {
        return currentView;
      },
      getSort: function() {
        return currentSort;
      },
      clearAll: function() {
        clearAllFilters(true);
      },
      totalClips: totalClipCount,
      managedBarCount: managedBars.length
    };
  }

  global.__lcInitPersonTimeline = initPersonTimeline;

  if (typeof document !== "undefined") {
    initPersonTimeline({ document: document, window: global });
  }
})(typeof window !== "undefined" ? window : globalThis);
