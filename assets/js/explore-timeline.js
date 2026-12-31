(function(global) {
  "use strict";

  var Core = global.LindyExploreCore;
  var PAGE_SIZE = 30;

  function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  function toFiniteYear(val) {
    if (val === null || val === undefined || val === "" || typeof val === "boolean") {
      return null;
    }
    var n = Number(val);
    return Number.isFinite(n) ? Math.floor(n) : null;
  }

  function buildTimelineDataset(index) {
    var idx = index || {};
    var peopleList = Array.isArray(idx.peopleList) ? idx.peopleList : [];
    var clipsByPerson = idx.clipsByPerson || {};
    var clipsById = idx.clipsById || {};
    var rows = [];

    for (var i = 0; i < peopleList.length; i++) {
      var p = peopleList[i];
      if (!p || !p.slug) {
        continue;
      }
      var clipIds = Array.isArray(clipsByPerson[p.slug])
        ? clipsByPerson[p.slug].slice()
        : (Array.isArray(p.clip_ids) ? p.clip_ids.slice() : []);

      var yearsMap = {};
      var minYear = null;
      var maxYear = null;

      for (var ci = 0; ci < clipIds.length; ci++) {
        var cid = clipIds[ci];
        var clip = clipsById[cid];
        if (!clip) {
          continue;
        }
        var y = toFiniteYear(clip.year);
        if (y !== null) {
          var yKey = String(y);
          if (!hasOwn(yearsMap, yKey)) {
            yearsMap[yKey] = [];
          }
          yearsMap[yKey].push(cid);
          if (minYear === null || y < minYear) {
            minYear = y;
          }
          if (maxYear === null || y > maxYear) {
            maxYear = y;
          }
        }
      }

      if (minYear === null && clipIds.length === 0) {
        minYear = toFiniteYear(p.min_year);
        maxYear = toFiniteYear(p.max_year);
      }

      var clipCount = typeof p.clip_count === "number" ? p.clip_count : clipIds.length;

      rows.push({
        slug: p.slug,
        label: p.label || p.slug,
        url: p.url || "",
        historical_figure: Boolean(p.historical_figure),
        era: p.era || (Core ? Core.classifyEra(minYear, maxYear) : "undated"),
        min_year: minYear,
        max_year: maxYear,
        clip_count: clipCount,
        partner_count: typeof p.partner_count === "number" ? p.partner_count : 0,
        event_count: typeof p.event_count === "number" ? p.event_count : 0,
        event_series: Array.isArray(p.event_series) ? p.event_series.slice() : [],
        clip_types: Array.isArray(p.clip_types) ? p.clip_types.slice() : [],
        clip_ids: clipIds,
        yearsMap: yearsMap
      });
    }

    return rows;
  }

  function buildTimelineAxis(activeYears, scaleMode, fullRange) {
    var mode = scaleMode === "linear" ? "linear" : "compressed";
    var uniqueMap = {};
    var sortedYears = [];
    var raw = Array.isArray(activeYears) ? activeYears : [];

    for (var i = 0; i < raw.length; i++) {
      var y = toFiniteYear(raw[i]);
      if (y !== null && !hasOwn(uniqueMap, String(y))) {
        uniqueMap[String(y)] = true;
        sortedYears.push(y);
      }
    }
    sortedYears.sort(function(a, b) {
      return a - b;
    });

    var columns = [];
    if (mode === "linear") {
      var rangeMin = fullRange && toFiniteYear(fullRange.min);
      var rangeMax = fullRange && toFiniteYear(fullRange.max);
      if (rangeMin === null || rangeMax === null) {
        if (!sortedYears.length) {
          return [];
        }
        rangeMin = sortedYears[0];
        rangeMax = sortedYears[sortedYears.length - 1];
      }
      if (rangeMin > rangeMax) {
        return [];
      }
      for (var yr = rangeMin; yr <= rangeMax; yr++) {
        var hasClips = hasOwn(uniqueMap, String(yr));
        columns.push({
          year: yr,
          key: String(yr),
          label: String(yr),
          gap_before: false,
          gap_years: 0,
          is_empty: !hasClips
        });
      }
      return columns;
    }

    var prevYear = null;
    for (var j = 0; j < sortedYears.length; j++) {
      var cy = sortedYears[j];
      var diff = prevYear !== null ? cy - prevYear - 1 : 0;
      columns.push({
        year: cy,
        key: String(cy),
        label: String(cy),
        gap_before: prevYear !== null && diff > 0,
        gap_years: prevYear !== null && diff > 0 ? diff : 0,
        is_empty: false
      });
      prevYear = cy;
    }
    return columns;
  }

  function collectActiveYears(rows) {
    var set = {};
    var out = [];
    var list = Array.isArray(rows) ? rows : [];
    for (var i = 0; i < list.length; i++) {
      var ym = list[i] && list[i].yearsMap;
      if (!ym) {
        continue;
      }
      for (var yKey in ym) {
        if (hasOwn(ym, yKey) && Array.isArray(ym[yKey]) && ym[yKey].length > 0) {
          var y = toFiniteYear(yKey);
          if (y !== null && !hasOwn(set, String(y))) {
            set[String(y)] = true;
            out.push(y);
          }
        }
      }
    }
    out.sort(function(a, b) {
      return a - b;
    });
    return out;
  }

  function filterAndSortTimelineRows(rows, state, index) {
    var list = Array.isArray(rows) ? rows : [];
    var s = state || {};
    var idx = index || {};
    var clipsById = idx.clipsById || {};
    var hasClipsIndex = Object.keys(clipsById).length > 0;

    var searchQ = Core ? Core.foldText(s.search || "").trim() : String(s.search || "").toLowerCase().trim();
    var era = s.era || "all";
    var series = s.series || "";
    var clipType = s.clipType || "";
    var historicalOnly = Boolean(s.historicalOnly);
    var pinnedArr = Array.isArray(s.pinned) ? s.pinned : [];
    var pinnedSet = {};
    for (var pi = 0; pi < pinnedArr.length; pi++) {
      if (pinnedArr[pi]) {
        pinnedSet[pinnedArr[pi]] = true;
      }
    }
    var compareOnly = Boolean(s.compareOnly) && pinnedArr.length >= 1;
    var sortMode = s.sort || "clips";
    var hasClipFilter = (era !== "all") || Boolean(series) || Boolean(clipType);
    var clipFilters = { era: era, series: series, clipType: clipType };

    var out = [];

    for (var i = 0; i < list.length; i++) {
      var r = list[i];
      if (!r || !r.slug) {
        continue;
      }
      if (compareOnly && !hasOwn(pinnedSet, r.slug)) {
        continue;
      }
      if (historicalOnly && !r.historical_figure) {
        continue;
      }
      if (searchQ) {
        var fl = Core ? Core.foldText(r.label || "") : String(r.label || "").toLowerCase();
        var fs = Core ? Core.foldText(r.slug || "") : String(r.slug || "").toLowerCase();
        var fss = fs.replace(/_/g, " ");
        if (fl.indexOf(searchQ) === -1 && fs.indexOf(searchQ) === -1 && fss.indexOf(searchQ) === -1) {
          continue;
        }
      }
      if (era !== "all" && Core && !Core.matchesEraPreset(r, era, clipsById)) {
        continue;
      }

      var projYearsMap = {};
      var projClipIds = [];
      var projClipCount = 0;
      var projMinYear = null;
      var projMaxYear = null;

      if (hasClipsIndex && Array.isArray(r.clip_ids)) {
        for (var ci = 0; ci < r.clip_ids.length; ci++) {
          var cid = r.clip_ids[ci];
          var clip = clipsById[cid];
          if (!clip) {
            continue;
          }
          if (Core && !Core.clipMatchesFilters(clip, clipFilters)) {
            continue;
          }
          projClipIds.push(cid);
          projClipCount++;
          var cy = toFiniteYear(clip.year);
          if (cy !== null) {
            var yKey = String(cy);
            if (!hasOwn(projYearsMap, yKey)) {
              projYearsMap[yKey] = [];
            }
            projYearsMap[yKey].push(cid);
            if (projMinYear === null || cy < projMinYear) {
              projMinYear = cy;
            }
            if (projMaxYear === null || cy > projMaxYear) {
              projMaxYear = cy;
            }
          }
        }
      } else {
        if (series && (!Array.isArray(r.event_series) || r.event_series.indexOf(series) === -1)) {
          continue;
        }
        if (clipType && (!Array.isArray(r.clip_types) || r.clip_types.indexOf(clipType) === -1)) {
          continue;
        }
        var srcYearsMap = r.yearsMap || {};
        for (var syKey in srcYearsMap) {
          if (!hasOwn(srcYearsMap, syKey)) {
            continue;
          }
          var sy = toFiniteYear(syKey);
          if (era !== "all" && sy !== null && Core && Core.classifyEra(sy) !== era) {
            continue;
          }
          var cList = Array.isArray(srcYearsMap[syKey]) ? srcYearsMap[syKey].slice() : [];
          if (!cList.length) {
            continue;
          }
          projYearsMap[syKey] = cList;
          projClipCount += cList.length;
          for (var cli = 0; cli < cList.length; cli++) {
            projClipIds.push(cList[cli]);
          }
          if (sy !== null) {
            if (projMinYear === null || sy < projMinYear) {
              projMinYear = sy;
            }
            if (projMaxYear === null || sy > projMaxYear) {
              projMaxYear = sy;
            }
          }
        }
        if (!hasClipFilter && typeof r.clip_count === "number" && r.clip_count > projClipCount) {
          projClipCount = r.clip_count;
          if (projMinYear === null) {
            projMinYear = toFiniteYear(r.min_year);
            projMaxYear = toFiniteYear(r.max_year);
          }
        }
      }

      if (projClipCount === 0) {
        continue;
      }
      if (era !== "all" && projMinYear === null) {
        continue;
      }

      out.push({
        slug: r.slug,
        label: r.label,
        url: r.url,
        historical_figure: r.historical_figure,
        era: r.era,
        min_year: projMinYear,
        max_year: projMaxYear,
        clip_count: projClipCount,
        partner_count: r.partner_count,
        event_count: r.event_count,
        event_series: r.event_series,
        clip_types: r.clip_types,
        clip_ids: projClipIds,
        yearsMap: projYearsMap
      });
    }

    out.sort(function(a, b) {
      if (sortMode === "chrono") {
        var ay = a.min_year !== null && a.min_year !== undefined ? a.min_year : 999999;
        var by = b.min_year !== null && b.min_year !== undefined ? b.min_year : 999999;
        if (ay !== by) {
          return ay - by;
        }
        if (a.clip_count !== b.clip_count) {
          return b.clip_count - a.clip_count;
        }
      } else if (sortMode === "partners") {
        if (a.partner_count !== b.partner_count) {
          return b.partner_count - a.partner_count;
        }
        if (a.clip_count !== b.clip_count) {
          return b.clip_count - a.clip_count;
        }
      } else if (sortMode === "events") {
        if (a.event_count !== b.event_count) {
          return b.event_count - a.event_count;
        }
        if (a.clip_count !== b.clip_count) {
          return b.clip_count - a.clip_count;
        }
      } else {
        if (a.clip_count !== b.clip_count) {
          return b.clip_count - a.clip_count;
        }
      }
      var al = Core ? Core.foldText(a.label || a.slug) : String(a.label || a.slug).toLowerCase();
      var bl = Core ? Core.foldText(b.label || b.slug) : String(b.label || b.slug).toLowerCase();
      if (al < bl) {
        return -1;
      }
      if (al > bl) {
        return 1;
      }
      return a.slug < b.slug ? -1 : a.slug > b.slug ? 1 : 0;
    });

    return out;
  }

  function initExploreTimeline(opts) {
    var doc = (opts && opts.document) || (typeof document !== "undefined" ? document : null);
    var win = (opts && opts.window) || (typeof window !== "undefined" ? window : null);
    if (!doc) {
      return null;
    }
    var root = doc.querySelector("[data-explore-timeline]");
    if (!root) {
      return null;
    }

    var cfg = (opts && opts.config) || (win && win.LindyExploreConfig) || {};
    var statusEl = root.querySelector("[data-explore-status]") || doc.querySelector("[data-explore-status]");
    var searchInput = root.querySelector("[data-tl-search]");
    var eraBtns = root.querySelectorAll("[data-tl-era]");
    var scaleBtns = root.querySelectorAll("[data-tl-scale]");
    var sortBtns = root.querySelectorAll("[data-tl-sort]");
    var seriesSelect = root.querySelector("[data-tl-series]");
    var clipTypeSelect = root.querySelector("[data-tl-clip-type]");
    var histOnlyCheck = root.querySelector("[data-tl-hist-only]");
    var pinBar = root.querySelector("[data-tl-pin-bar]");
    var pinChipsWrap = root.querySelector("[data-tl-pin-chips]");
    var compareOnlyCheck = root.querySelector("[data-tl-compare-only]");
    var pinClearBtn = root.querySelector("[data-tl-pin-clear]");
    var statsEl = root.querySelector("[data-tl-stats]");
    var matrixEl = root.querySelector("[data-tl-matrix]");
    var moreWrap = root.querySelector("[data-tl-more-wrap]");
    var tooltipEl = root.querySelector("[data-tl-tooltip]");
    var wrapEl = root.querySelector(".explore-timeline__wrap") || root;

    var q = Core.parseQuery(win && win.location ? win.location.search : "");
    var initialPins = [];
    if (q.pin) {
      var rawPins = String(q.pin).split(",");
      for (var pi = 0; pi < rawPins.length; pi++) {
        var ps = rawPins[pi].trim().replace(/^person:/, "");
        if (ps && initialPins.indexOf(ps) === -1) {
          initialPins.push(ps);
        }
      }
    }

    var state = {
      search: q.q || "",
      era: (q.era === "vintage" || q.era === "revival" || q.era === "modern") ? q.era : "all",
      scale: q.scale === "linear" ? "linear" : "compressed",
      sort: (q.sort === "chrono" || q.sort === "partners" || q.sort === "events") ? q.sort : "clips",
      series: q.series || "",
      clipType: q.type || "",
      historicalOnly: q.hist === "1" || q.hist === "true",
      pinned: initialPins,
      compareOnly: (q.compare === "1" || q.compare === "true") && initialPins.length > 0
    };

    var index = null;
    var allRows = [];
    var fullRange = { min: 1929, max: 2026 };
    var visibleLimit = PAGE_SIZE;

    function createEl(tag, className, text) {
      var el = doc.createElement(tag);
      if (className) {
        el.className = className;
      }
      if (text !== undefined && text !== null) {
        el.textContent = String(text);
      }
      return el;
    }

    function clearEl(el) {
      if (!el) {
        return;
      }
      while (el.firstChild) {
        el.removeChild(el.firstChild);
      }
    }

    function setStatus(msg, isError) {
      if (!statusEl) {
        return;
      }
      if (!msg) {
        statusEl.hidden = true;
        statusEl.textContent = "";
        statusEl.classList.remove("is-error");
        return;
      }
      statusEl.hidden = false;
      statusEl.textContent = msg;
      statusEl.classList.toggle("is-error", Boolean(isError));
    }

    function syncUrl() {
      if (!win || !win.history || !win.history.replaceState || !win.location) {
        return;
      }
      var qs = Core.buildQuery(win.location.search, {
        pin: state.pinned.length ? state.pinned.join(",") : "",
        compare: state.compareOnly && state.pinned.length ? "1" : "",
        era: state.era !== "all" ? state.era : "",
        scale: state.scale !== "compressed" ? state.scale : "",
        sort: state.sort !== "clips" ? state.sort : "",
        q: state.search ? state.search : "",
        series: state.series || "",
        type: state.clipType || "",
        hist: state.historicalOnly ? "1" : ""
      });
      win.history.replaceState(null, "", (win.location.pathname || "") + qs + (win.location.hash || ""));
    }

    function syncControls() {
      var i;
      if (searchInput && searchInput.value !== state.search) {
        searchInput.value = state.search;
      }
      for (i = 0; i < eraBtns.length; i++) {
        var eOn = eraBtns[i].getAttribute("data-tl-era") === state.era;
        eraBtns[i].classList.toggle("is-active", eOn);
        eraBtns[i].setAttribute("aria-pressed", eOn ? "true" : "false");
      }
      for (i = 0; i < scaleBtns.length; i++) {
        var sOn = scaleBtns[i].getAttribute("data-tl-scale") === state.scale;
        scaleBtns[i].classList.toggle("is-active", sOn);
        scaleBtns[i].setAttribute("aria-pressed", sOn ? "true" : "false");
      }
      for (i = 0; i < sortBtns.length; i++) {
        var oOn = sortBtns[i].getAttribute("data-tl-sort") === state.sort;
        sortBtns[i].classList.toggle("is-active", oOn);
        sortBtns[i].setAttribute("aria-pressed", oOn ? "true" : "false");
      }
      if (seriesSelect) {
        seriesSelect.value = state.series;
      }
      if (clipTypeSelect) {
        clipTypeSelect.value = state.clipType;
      }
      if (histOnlyCheck) {
        histOnlyCheck.checked = Boolean(state.historicalOnly);
      }
      if (compareOnlyCheck) {
        compareOnlyCheck.checked = Boolean(state.compareOnly && state.pinned.length >= 1);
      }
    }

    function populateFilterSelects() {
      if (!index) {
        return;
      }
      if (seriesSelect) {
        clearEl(seriesSelect);
        var allOpt = createEl("option", "", "All event series");
        allOpt.setAttribute("value", "");
        allOpt.value = "";
        seriesSelect.appendChild(allOpt);
        var list = index.allSeries || [];
        for (var i = 0; i < list.length; i++) {
          var s = list[i];
          var opt = createEl("option", "", (s.label || s.slug) + " (" + (s.clip_count || 0) + ")");
          opt.setAttribute("value", s.slug);
          opt.value = s.slug;
          seriesSelect.appendChild(opt);
        }
        seriesSelect.value = state.series;
      }
      if (clipTypeSelect) {
        clearEl(clipTypeSelect);
        var allTypeOpt = createEl("option", "", "All clip types");
        allTypeOpt.setAttribute("value", "");
        allTypeOpt.value = "";
        clipTypeSelect.appendChild(allTypeOpt);
        var types = index.allClipTypes || [];
        for (var ti = 0; ti < types.length; ti++) {
          var t = types[ti];
          var tOpt = createEl("option", "", t.charAt(0).toUpperCase() + t.slice(1));
          tOpt.setAttribute("value", t);
          tOpt.value = t;
          clipTypeSelect.appendChild(tOpt);
        }
        clipTypeSelect.value = state.clipType;
      }
    }

    function togglePin(slug) {
      var idx = state.pinned.indexOf(slug);
      if (idx === -1) {
        state.pinned.push(slug);
      } else {
        state.pinned.splice(idx, 1);
        if (state.pinned.length === 0) {
          state.compareOnly = false;
        }
      }
      syncControls();
      render();
      syncUrl();
    }

    function renderPinBar() {
      if (!pinBar || !pinChipsWrap) {
        return;
      }
      clearEl(pinChipsWrap);
      if (!state.pinned.length) {
        pinBar.hidden = true;
        return;
      }
      pinBar.hidden = false;
      for (var i = 0; i < state.pinned.length; i++) {
        (function(slug) {
          var pNode = index && index.peopleBySlug ? index.peopleBySlug[slug] : null;
          var label = pNode ? (pNode.label || pNode.slug) : slug;
          var chip = createEl("button", "explore-pin-chip", label + " ×");
          chip.setAttribute("type", "button");
          chip.setAttribute("aria-label", "Unpin " + label);
          chip.setAttribute("data-tl-unpin", slug);
          chip.addEventListener("click", function() {
            togglePin(slug);
          });
          pinChipsWrap.appendChild(chip);
        })(state.pinned[i]);
      }
    }

    function hideTooltip() {
      if (tooltipEl) {
        tooltipEl.hidden = true;
      }
    }

    function showTooltip(targetEl, row, col, cellClipIds) {
      if (!tooltipEl || !index) {
        return;
      }
      clearEl(tooltipEl);
      tooltipEl.appendChild(createEl("div", "explore-tooltip__title", row.label + " · " + col.label));
      tooltipEl.appendChild(createEl("div", "explore-tooltip__meta", String(cellClipIds.length) + (cellClipIds.length === 1 ? " clip" : " clips")));

      var maxShow = 5;
      for (var i = 0; i < cellClipIds.length && i < maxShow; i++) {
        var c = index.clipsById[cellClipIds[i]];
        if (!c) {
          continue;
        }
        var line = c.title || c.id;
        if (c.clip_type && c.clip_type !== "other") {
          line += " [" + c.clip_type + "]";
        }
        tooltipEl.appendChild(createEl("div", "explore-tooltip__meta", "• " + line));
      }
      if (cellClipIds.length > maxShow) {
        tooltipEl.appendChild(createEl("div", "explore-tooltip__meta", "+" + (cellClipIds.length - maxShow) + " more"));
      }
      tooltipEl.hidden = false;

      if (targetEl && targetEl.getBoundingClientRect && wrapEl && wrapEl.getBoundingClientRect) {
        var wRect = wrapEl.getBoundingClientRect();
        var tRect = targetEl.getBoundingClientRect();
        var left = (tRect.left - wRect.left) + (tRect.width / 2);
        var top = tRect.top - wRect.top + tRect.height + 6;
        var maxLeft = Math.max(20, (wRect.width || 600) - 200);
        tooltipEl.style.left = Math.round(Math.max(8, Math.min(maxLeft, left - 85))) + "px";
        tooltipEl.style.top = Math.round(Math.max(8, top)) + "px";
      }
    }

    function render() {
      if (!index || !matrixEl) {
        return;
      }
      hideTooltip();
      renderPinBar();

      var filteredRows = filterAndSortTimelineRows(allRows, state, index);
      var activeYears = collectActiveYears(filteredRows);
      var columns = buildTimelineAxis(activeYears, state.scale, fullRange);

      var visibleRows = filteredRows.slice(0, visibleLimit);
      var remaining = Math.max(0, filteredRows.length - visibleRows.length);

      if (statsEl) {
        var yrSummary = activeYears.length
          ? activeYears[0] + "–" + activeYears[activeYears.length - 1] + " (" + activeYears.length + " active years)"
          : "0 active years";
        statsEl.textContent = "Showing " + visibleRows.length + " of " + filteredRows.length + " dancers · " + yrSummary;
      }

      clearEl(matrixEl);
      if (moreWrap) {
        clearEl(moreWrap);
      }

      if (!filteredRows.length) {
        var emptyEl = createEl("div", "explore-empty");
        emptyEl.appendChild(createEl("p", "explore-empty__text", "No dancers match the active timeline filters."));
        matrixEl.appendChild(emptyEl);
        if (moreWrap) {
          moreWrap.hidden = true;
        }
        return;
      }

      var pinnedLookup = {};
      for (var pi = 0; pi < state.pinned.length; pi++) {
        pinnedLookup[state.pinned[pi]] = true;
      }

      var table = createEl("table", "explore-timeline__table");
      var thead = createEl("thead");
      var headRow = createEl("tr");
      var corner = createEl("th", "explore-timeline__corner", "Dancer");
      corner.setAttribute("scope", "col");
      headRow.appendChild(corner);

      for (var ci = 0; ci < columns.length; ci++) {
        var col = columns[ci];
        var th = createEl("th", "explore-timeline__col-head");
        th.setAttribute("scope", "col");
        th.setAttribute("data-tl-year", col.key);
        if (col.gap_before) {
          th.classList.add("is-gap");
          th.setAttribute("title", col.gap_years + "-year gap");
          th.appendChild(createEl("span", "explore-timeline__gap-mark", "⋯"));
        }
        if (col.is_empty) {
          th.classList.add("is-empty");
        }
        th.appendChild(createEl("span", "", col.label));
        headRow.appendChild(th);
      }
      thead.appendChild(headRow);
      table.appendChild(thead);

      var tbody = createEl("tbody");
      for (var ri = 0; ri < visibleRows.length; ri++) {
        (function(row) {
          var isPinned = hasOwn(pinnedLookup, row.slug);
          var tr = createEl("tr", "explore-timeline__row");
          tr.setAttribute("data-tl-row-slug", row.slug);
          if (isPinned) {
            tr.classList.add("is-pinned");
          }

          var rowHead = createEl("th", "explore-timeline__row-head");
          rowHead.setAttribute("scope", "row");
          var inner = createEl("div", "explore-timeline__row-inner");

          if (row.url) {
            var link = createEl("a", "explore-timeline__dancer-link", row.label);
            link.setAttribute("href", row.url);
            link.setAttribute("title", row.label + " (" + row.clip_count + " clips)");
            inner.appendChild(link);
          } else {
            inner.appendChild(createEl("span", "explore-timeline__dancer-link", row.label));
          }

          var pinBtn = createEl("button", "explore-timeline__pin-btn", isPinned ? "Pinned" : "Pin");
          pinBtn.setAttribute("type", "button");
          pinBtn.setAttribute("data-tl-pin-btn", row.slug);
          pinBtn.setAttribute("aria-pressed", isPinned ? "true" : "false");
          pinBtn.setAttribute("aria-label", (isPinned ? "Unpin " : "Pin ") + row.label);
          if (isPinned) {
            pinBtn.classList.add("is-active");
          }
          pinBtn.addEventListener("click", function() {
            togglePin(row.slug);
          });
          inner.appendChild(pinBtn);
          rowHead.appendChild(inner);
          tr.appendChild(rowHead);

          for (var cIdx = 0; cIdx < columns.length; cIdx++) {
            (function(col) {
              var td = createEl("td", "explore-timeline__cell");
              if (col.gap_before) {
                td.classList.add("is-gap");
              }
              var cellClipIds = row.yearsMap && row.yearsMap[col.key] ? row.yearsMap[col.key] : [];
              if (cellClipIds.length) {
                var cellBtn = createEl("button", "explore-timeline__cell-btn", String(cellClipIds.length));
                cellBtn.setAttribute("type", "button");
                cellBtn.setAttribute("data-tl-cell", row.slug + "|" + col.key);
                cellBtn.setAttribute("aria-label", row.label + " in " + col.label + ": " + cellClipIds.length + (cellClipIds.length === 1 ? " clip" : " clips"));
                cellBtn.addEventListener("mouseenter", function() {
                  showTooltip(cellBtn, row, col, cellClipIds);
                });
                cellBtn.addEventListener("focus", function() {
                  showTooltip(cellBtn, row, col, cellClipIds);
                });
                cellBtn.addEventListener("click", function() {
                  showTooltip(cellBtn, row, col, cellClipIds);
                });
                cellBtn.addEventListener("mouseleave", hideTooltip);
                cellBtn.addEventListener("blur", hideTooltip);
                td.appendChild(cellBtn);
              }
              tr.appendChild(td);
            })(columns[cIdx]);
          }

          tbody.appendChild(tr);
        })(visibleRows[ri]);
      }

      table.appendChild(tbody);
      matrixEl.appendChild(table);

      if (moreWrap) {
        if (remaining > 0) {
          moreWrap.hidden = false;
          var nextChunk = Math.min(PAGE_SIZE, remaining);
          var moreBtn = createEl("button", "explore-btn explore-btn--secondary", "Show " + nextChunk + " more (" + remaining + " remaining)");
          moreBtn.setAttribute("type", "button");
          moreBtn.setAttribute("data-tl-show-more", "");
          moreBtn.addEventListener("click", function() {
            visibleLimit += PAGE_SIZE;
            render();
          });
          moreWrap.appendChild(moreBtn);
        } else {
          moreWrap.hidden = true;
        }
      }
    }

    if (searchInput) {
      searchInput.addEventListener("input", function() {
        state.search = searchInput.value || "";
        visibleLimit = PAGE_SIZE;
        render();
        syncUrl();
      });
    }

    for (var ei = 0; ei < eraBtns.length; ei++) {
      (function(btn) {
        btn.addEventListener("click", function() {
          var nextEra = btn.getAttribute("data-tl-era") || "all";
          if (state.era === nextEra) {
            return;
          }
          state.era = nextEra;
          visibleLimit = PAGE_SIZE;
          syncControls();
          render();
          syncUrl();
        });
      })(eraBtns[ei]);
    }

    for (var si = 0; si < scaleBtns.length; si++) {
      (function(btn) {
        btn.addEventListener("click", function() {
          var nextScale = btn.getAttribute("data-tl-scale") || "compressed";
          if (state.scale === nextScale) {
            return;
          }
          state.scale = nextScale;
          syncControls();
          render();
          syncUrl();
        });
      })(scaleBtns[si]);
    }

    for (var oi = 0; oi < sortBtns.length; oi++) {
      (function(btn) {
        btn.addEventListener("click", function() {
          var nextSort = btn.getAttribute("data-tl-sort") || "clips";
          if (state.sort === nextSort) {
            return;
          }
          state.sort = nextSort;
          visibleLimit = PAGE_SIZE;
          syncControls();
          render();
          syncUrl();
        });
      })(sortBtns[oi]);
    }

    if (seriesSelect) {
      seriesSelect.addEventListener("change", function() {
        state.series = seriesSelect.value || "";
        visibleLimit = PAGE_SIZE;
        render();
        syncUrl();
      });
    }

    if (clipTypeSelect) {
      clipTypeSelect.addEventListener("change", function() {
        state.clipType = clipTypeSelect.value || "";
        visibleLimit = PAGE_SIZE;
        render();
        syncUrl();
      });
    }

    if (histOnlyCheck) {
      histOnlyCheck.addEventListener("change", function() {
        state.historicalOnly = Boolean(histOnlyCheck.checked);
        visibleLimit = PAGE_SIZE;
        render();
        syncUrl();
      });
    }

    if (compareOnlyCheck) {
      compareOnlyCheck.addEventListener("change", function() {
        state.compareOnly = Boolean(compareOnlyCheck.checked) && state.pinned.length >= 1;
        visibleLimit = PAGE_SIZE;
        render();
        syncUrl();
      });
    }

    if (pinClearBtn) {
      pinClearBtn.addEventListener("click", function() {
        state.pinned = [];
        state.compareOnly = false;
        syncControls();
        render();
        syncUrl();
      });
    }

    function applyIndex(loadedIndex) {
      index = loadedIndex;
      setStatus("", false);
      if (index.meta && index.meta.year_range) {
        var rMin = toFiniteYear(index.meta.year_range.min);
        var rMax = toFiniteYear(index.meta.year_range.max);
        if (rMin !== null && rMax !== null && rMin <= rMax) {
          fullRange = { min: rMin, max: rMax };
        }
      }
      if (state.pinned.length && index.peopleBySlug) {
        var validPins = [];
        for (var k = 0; k < state.pinned.length; k++) {
          if (hasOwn(index.peopleBySlug, state.pinned[k])) {
            validPins.push(state.pinned[k]);
          }
        }
        state.pinned = validPins;
        if (!state.pinned.length) {
          state.compareOnly = false;
        }
      }
      allRows = buildTimelineDataset(index);
      populateFilterSelects();
      syncControls();
      render();
    }

    syncControls();
    setStatus("Loading archive timeline data…", false);
    if (opts && opts.index) {
      applyIndex(opts.index);
    } else {
      Core.loadGraphIndex(cfg).then(function(loadedIndex) {
        applyIndex(loadedIndex);
      }).catch(function(err) {
        setStatus("Unable to load archive timeline: " + (err && err.message ? err.message : String(err)), true);
      });
    }

    return {
      getState: function() { return state; },
      render: render,
      applyIndex: applyIndex
    };
  }

  global.LindyExploreTimeline = {
    buildTimelineDataset: buildTimelineDataset,
    buildTimelineAxis: buildTimelineAxis,
    collectActiveYears: collectActiveYears,
    filterAndSortTimelineRows: filterAndSortTimelineRows,
    initExploreTimeline: initExploreTimeline
  };

  if (typeof document !== "undefined") {
    initExploreTimeline({ document: document, window: global });
  }
})(typeof window !== "undefined" ? window : globalThis);
