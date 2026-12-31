(function(global) {
  "use strict";

  var Core = global.LindyExploreCore;
  var SVG_NS = "http://www.w3.org/2000/svg";
  var MAP_WIDTH = 960;
  var MAP_HEIGHT = 480;

  function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  function isPlainObject(val) {
    return Boolean(val && typeof val === "object" && !Array.isArray(val));
  }

  function isValidCoord(val, minVal, maxVal) {
    return typeof val === "number" && Number.isFinite(val) && val >= minVal && val <= maxVal;
  }

  function isValidLatLng(lat, lng) {
    return isValidCoord(lat, -90, 90) && isValidCoord(lng, -180, 180);
  }

  function toFiniteYear(val) {
    if (val === null || val === undefined || val === "" || typeof val === "boolean") {
      return null;
    }
    var n = Number(val);
    return Number.isFinite(n) ? Math.floor(n) : null;
  }

  function cleanPersonSlug(raw) {
    return String(raw || "").trim().replace(/^person:/, "");
  }

  function sameCoords(a, b) {
    if (!a || !b) {
      return false;
    }
    return Math.abs(a.lat - b.lat) < 1e-6 && Math.abs(a.lng - b.lng) < 1e-6;
  }

  function resolveEventLocations(index, runtimeLocationsMap) {
    var idx = index || {};
    var runtimeMap = isPlainObject(runtimeLocationsMap) ? runtimeLocationsMap : {};
    var seriesBySlug = idx.seriesBySlug || {};
    var editionsBySlug = idx.editionsBySlug || {};

    var allSeries = Array.isArray(idx.allSeries) && idx.allSeries.length
      ? idx.allSeries.slice()
      : Object.keys(seriesBySlug).map(function(k) { return seriesBySlug[k]; });

    var resolvedSeriesLoc = {};
    var i;
    for (i = 0; i < allSeries.length; i++) {
      var sNode = allSeries[i];
      if (!sNode || !sNode.slug) {
        continue;
      }
      var sSlug = sNode.slug;
      var rtS = isPlainObject(runtimeMap[sSlug]) ? runtimeMap[sSlug] : null;
      if (rtS && isValidLatLng(rtS.lat, rtS.lng)) {
        resolvedSeriesLoc[sSlug] = {
          location: (typeof rtS.location === "string" && rtS.location) ? rtS.location : (sNode.location || null),
          lat: rtS.lat,
          lng: rtS.lng
        };
      } else if (isValidLatLng(sNode.lat, sNode.lng)) {
        resolvedSeriesLoc[sSlug] = {
          location: sNode.location || null,
          lat: sNode.lat,
          lng: sNode.lng
        };
      } else {
        resolvedSeriesLoc[sSlug] = null;
      }
    }

    var markerMap = {};
    var markers = [];
    var markersBySeries = {};
    var markersByEdition = {};

    function ensureMarker(seriesSlug, seriesLabel, seriesUrl, locObj) {
      var coordKey = seriesSlug + "|" + locObj.lat.toFixed(5) + "|" + locObj.lng.toFixed(5);
      if (!hasOwn(markerMap, coordKey)) {
        var m = {
          id: coordKey,
          series: seriesSlug,
          seriesLabel: seriesLabel || seriesSlug,
          label: locObj.location ? (seriesLabel + " — " + locObj.location) : (seriesLabel || seriesSlug),
          location: locObj.location || seriesLabel || seriesSlug,
          lat: locObj.lat,
          lng: locObj.lng,
          url: seriesUrl || "",
          years: [],
          editionIds: [],
          editions: [],
          clipCount: 0,
          peopleCount: 0,
          _yearSet: {},
          _edSet: {}
        };
        markerMap[coordKey] = m;
        markers.push(m);
      }
      return markerMap[coordKey];
    }

    var editionKeys = Object.keys(editionsBySlug).sort();
    for (i = 0; i < editionKeys.length; i++) {
      var edSlug = editionKeys[i];
      var edNode = editionsBySlug[edSlug];
      if (!edNode) {
        continue;
      }
      var esSlug = edNode.series || "";
      var parentSeries = esSlug ? seriesBySlug[esSlug] : null;
      var sDefault = esSlug ? resolvedSeriesLoc[esSlug] : null;
      var rtEd = isPlainObject(runtimeMap[edSlug]) ? runtimeMap[edSlug] : null;

      var edLoc = null;
      if (isValidLatLng(edNode.lat, edNode.lng)) {
        var inheritedFromSeriesNode = parentSeries &&
          isValidLatLng(parentSeries.lat, parentSeries.lng) &&
          edNode.lat === parentSeries.lat &&
          edNode.lng === parentSeries.lng &&
          (edNode.location || null) === (parentSeries.location || null);

        if (inheritedFromSeriesNode && sDefault) {
          edLoc = sDefault;
        } else {
          edLoc = {
            location: (typeof edNode.location === "string" && edNode.location)
              ? edNode.location
              : (sDefault && sDefault.location) || null,
            lat: edNode.lat,
            lng: edNode.lng
          };
        }
      } else if (rtEd && isValidLatLng(rtEd.lat, rtEd.lng)) {
        edLoc = {
          location: (typeof rtEd.location === "string" && rtEd.location)
            ? rtEd.location
            : (sDefault && sDefault.location) || null,
          lat: rtEd.lat,
          lng: rtEd.lng
        };
      } else if (sDefault) {
        edLoc = {
          location: (typeof edNode.location === "string" && edNode.location)
            ? edNode.location
            : sDefault.location,
          lat: sDefault.lat,
          lng: sDefault.lng
        };
      }

      if (!edLoc) {
        continue;
      }

      var sLabel = (parentSeries && parentSeries.label) || edNode.series_title || esSlug || edNode.label || edSlug;
      var sUrl = (parentSeries && parentSeries.url) || "";
      var m = ensureMarker(esSlug || edSlug, sLabel, sUrl, edLoc);

      if (!hasOwn(m._edSet, edSlug)) {
        m._edSet[edSlug] = true;
        m.editionIds.push(edSlug);
        m.editions.push(edNode);
        m.clipCount += typeof edNode.clip_count === "number" ? edNode.clip_count : 0;
        m.peopleCount += typeof edNode.people_count === "number" ? edNode.people_count : 0;
      }
      var ey = toFiniteYear(edNode.year);
      if (ey !== null && !hasOwn(m._yearSet, String(ey))) {
        m._yearSet[String(ey)] = true;
        m.years.push(ey);
      }

      markersByEdition[edSlug] = m;
      if (esSlug && !hasOwn(markersBySeries, esSlug)) {
        markersBySeries[esSlug] = m;
      } else if (esSlug && sDefault && sameCoords(m, sDefault)) {
        markersBySeries[esSlug] = m;
      }
    }

    for (i = 0; i < allSeries.length; i++) {
      var sn = allSeries[i];
      if (!sn || !sn.slug) {
        continue;
      }
      var sDef = resolvedSeriesLoc[sn.slug];
      if (sDef && !hasOwn(markersBySeries, sn.slug)) {
        var sm = ensureMarker(sn.slug, sn.label || sn.slug, sn.url || "", sDef);
        sm.clipCount = typeof sn.clip_count === "number" ? sn.clip_count : sm.clipCount;
        if (Array.isArray(sn.years)) {
          for (var yi = 0; yi < sn.years.length; yi++) {
            var sy = toFiniteYear(sn.years[yi]);
            if (sy !== null && !hasOwn(sm._yearSet, String(sy))) {
              sm._yearSet[String(sy)] = true;
              sm.years.push(sy);
            }
          }
        }
        markersBySeries[sn.slug] = sm;
      }
    }

    for (i = 0; i < markers.length; i++) {
      var mk = markers[i];
      mk.years.sort(function(a, b) { return a - b; });
      mk.editionIds.sort();
      mk.url = mk.url || (mk.editions.length === 1 ? (mk.editions[0].url || "") : "");
      delete mk._yearSet;
      delete mk._edSet;
    }

    markers.sort(function(a, b) {
      if (a.clipCount !== b.clipCount) {
        return b.clipCount - a.clipCount;
      }
      return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });

    var unmappedSeries = [];
    for (i = 0; i < allSeries.length; i++) {
      var ser = allSeries[i];
      if (ser && ser.slug && !hasOwn(markersBySeries, ser.slug)) {
        unmappedSeries.push(ser);
      }
    }
    unmappedSeries.sort(function(a, b) {
      var ac = typeof a.clip_count === "number" ? a.clip_count : 0;
      var bc = typeof b.clip_count === "number" ? b.clip_count : 0;
      if (ac !== bc) {
        return bc - ac;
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

    return {
      markers: markers,
      markersBySeries: markersBySeries,
      markersByEdition: markersByEdition,
      unmappedSeries: unmappedSeries,
      hasAnyLocations: markers.length > 0
    };
  }

  function resolveDancerTravelArcs(index, dancerSlug, markersBySeries, markersByEdition) {
    var slug = cleanPersonSlug(dancerSlug);
    if (!index || !slug) {
      return [];
    }
    var mBySeries = markersBySeries || {};
    var mByEd = markersByEdition || {};
    var clipsByPerson = index.clipsByPerson || {};
    var clipsById = index.clipsById || {};
    var editionsBySlug = index.editionsBySlug || {};

    var stopsMap = {};
    var stops = [];

    function addStop(year, edId, edLabel, marker, clipId) {
      var key = String(year) + "|" + edId;
      if (!hasOwn(stopsMap, key)) {
        stopsMap[key] = {
          year: year,
          editionId: edId,
          editionLabel: edLabel || edId,
          marker: marker,
          clips: [],
          _clipSet: {}
        };
        stops.push(stopsMap[key]);
      }
      if (clipId && !hasOwn(stopsMap[key]._clipSet, clipId)) {
        stopsMap[key]._clipSet[clipId] = true;
        stopsMap[key].clips.push(clipId);
      }
    }

    var pClips = Array.isArray(clipsByPerson[slug]) ? clipsByPerson[slug] : [];
    var i;
    for (i = 0; i < pClips.length; i++) {
      var cid = pClips[i];
      var clip = clipsById[cid];
      if (!clip) {
        continue;
      }
      var clipYear = toFiniteYear(clip.year);
      var eds = Array.isArray(clip.event_edition) ? clip.event_edition : [];
      var matchedEd = false;

      for (var ei = 0; ei < eds.length; ei++) {
        var edSlug = eds[ei];
        var edNode = editionsBySlug[edSlug];
        var yr = clipYear !== null ? clipYear : (edNode ? toFiniteYear(edNode.year) : null);
        if (yr === null) {
          continue;
        }
        var edMarker = mByEd[edSlug] || (edNode && edNode.series ? mBySeries[edNode.series] : null);
        if (!edMarker) {
          continue;
        }
        matchedEd = true;
        addStop(yr, edSlug, (edNode && edNode.label) || edSlug, edMarker, cid);
      }

      if (!matchedEd && eds.length === 0 && clipYear !== null && Array.isArray(clip.event_series)) {
        for (var si = 0; si < clip.event_series.length; si++) {
          var sSlug = clip.event_series[si];
          var sMarker = mBySeries[sSlug];
          if (sMarker) {
            addStop(clipYear, sSlug, sMarker.seriesLabel || sSlug, sMarker, cid);
          }
        }
      }
    }

    var attAdj = (index.adjByType && index.adjByType.event_attendance) || {};
    var attList = attAdj["person:" + slug] || [];
    for (i = 0; i < attList.length; i++) {
      var item = attList[i];
      var eNode = index.nodesById && index.nodesById[item.neighborId];
      if (!eNode || eNode.type !== "event_edition") {
        continue;
      }
      var eYr = toFiniteYear(eNode.year);
      if (eYr === null && item.edge && Array.isArray(item.edge.years) && item.edge.years.length) {
        eYr = toFiniteYear(item.edge.years[0]);
      }
      if (eYr === null) {
        continue;
      }
      var eMarker = mByEd[eNode.slug] || (eNode.series ? mBySeries[eNode.series] : null);
      if (!eMarker) {
        continue;
      }
      var edgeClips = (item.edge && Array.isArray(item.edge.clips)) ? item.edge.clips : [];
      if (!hasOwn(stopsMap, String(eYr) + "|" + eNode.slug)) {
        if (edgeClips.length) {
          for (var eci = 0; eci < edgeClips.length; eci++) {
            addStop(eYr, eNode.slug, eNode.label || eNode.slug, eMarker, edgeClips[eci]);
          }
        } else {
          addStop(eYr, eNode.slug, eNode.label || eNode.slug, eMarker, null);
        }
      }
    }

    stops.sort(function(a, b) {
      if (a.year !== b.year) {
        return a.year - b.year;
      }
      var al = Core ? Core.foldText(a.editionLabel) : String(a.editionLabel).toLowerCase();
      var bl = Core ? Core.foldText(b.editionLabel) : String(b.editionLabel).toLowerCase();
      if (al < bl) {
        return -1;
      }
      if (al > bl) {
        return 1;
      }
      return a.editionId < b.editionId ? -1 : a.editionId > b.editionId ? 1 : 0;
    });

    var visits = [];
    for (i = 0; i < stops.length; i++) {
      var st = stops[i];
      var lastVisit = visits.length ? visits[visits.length - 1] : null;
      if (lastVisit && sameCoords(lastVisit.marker, st.marker)) {
        lastVisit.lastYear = st.year;
        if (lastVisit.editionIds.indexOf(st.editionId) === -1) {
          lastVisit.editionIds.push(st.editionId);
        }
        for (var ci = 0; ci < st.clips.length; ci++) {
          if (lastVisit.clips.indexOf(st.clips[ci]) === -1) {
            lastVisit.clips.push(st.clips[ci]);
          }
        }
      } else {
        visits.push({
          marker: st.marker,
          firstYear: st.year,
          lastYear: st.year,
          editionIds: [st.editionId],
          clips: st.clips.slice()
        });
      }
    }

    var arcs = [];
    for (i = 0; i < visits.length - 1; i++) {
      var fromV = visits[i];
      var toV = visits[i + 1];
      var mergedEds = fromV.editionIds.slice();
      for (var jei = 0; jei < toV.editionIds.length; jei++) {
        if (mergedEds.indexOf(toV.editionIds[jei]) === -1) {
          mergedEds.push(toV.editionIds[jei]);
        }
      }
      var mergedClips = fromV.clips.slice();
      for (var jci = 0; jci < toV.clips.length; jci++) {
        if (mergedClips.indexOf(toV.clips[jci]) === -1) {
          mergedClips.push(toV.clips[jci]);
        }
      }
      arcs.push({
        fromMarker: fromV.marker,
        toMarker: toV.marker,
        fromYear: fromV.lastYear,
        toYear: toV.firstYear,
        editionIds: mergedEds,
        clips: mergedClips
      });
    }

    return arcs;
  }

  function projectEquirectangular(lng, lat, width, height) {
    var w = (typeof width === "number" && width > 0) ? width : MAP_WIDTH;
    var h = (typeof height === "number" && height > 0) ? height : MAP_HEIGHT;
    return {
      x: ((lng + 180) / 360) * w,
      y: ((90 - lat) / 180) * h
    };
  }

  function round2(n) {
    return Math.round(n * 100) / 100;
  }

  function ringToSvgPath(ring, width, height) {
    if (!Array.isArray(ring) || ring.length < 2) {
      return "";
    }
    var parts = [];
    var prevLng = null;
    var hadAntimeridianJump = false;

    for (var i = 0; i < ring.length; i++) {
      var coord = ring[i];
      if (!Array.isArray(coord) || coord.length < 2) {
        continue;
      }
      var lng = Number(coord[0]);
      var lat = Number(coord[1]);
      if (!Number.isFinite(lng) || !Number.isFinite(lat)) {
        continue;
      }
      var pt = projectEquirectangular(lng, lat, width, height);
      var px = round2(pt.x);
      var py = round2(pt.y);

      if (prevLng === null || Math.abs(lng - prevLng) > 180) {
        if (prevLng !== null) {
          hadAntimeridianJump = true;
        }
        parts.push("M" + px + " " + py);
      } else {
        parts.push("L" + px + " " + py);
      }
      prevLng = lng;
    }

    if (parts.length >= 3 && !hadAntimeridianJump) {
      parts.push("Z");
    }
    return parts.join(" ");
  }

  function geoFeatureToSvgPath(feature, width, height) {
    if (!feature) {
      return "";
    }
    var geom = feature.type === "Feature" ? feature.geometry : feature;
    if (!geom || !geom.type || !Array.isArray(geom.coordinates)) {
      return "";
    }
    var w = (typeof width === "number" && width > 0) ? width : MAP_WIDTH;
    var h = (typeof height === "number" && height > 0) ? height : MAP_HEIGHT;
    var segments = [];
    var pi;
    var ri;

    if (geom.type === "Polygon") {
      for (ri = 0; ri < geom.coordinates.length; ri++) {
        var rPath = ringToSvgPath(geom.coordinates[ri], w, h);
        if (rPath) {
          segments.push(rPath);
        }
      }
    } else if (geom.type === "MultiPolygon") {
      for (pi = 0; pi < geom.coordinates.length; pi++) {
        var poly = geom.coordinates[pi];
        if (!Array.isArray(poly)) {
          continue;
        }
        for (ri = 0; ri < poly.length; ri++) {
          var mrPath = ringToSvgPath(poly[ri], w, h);
          if (mrPath) {
            segments.push(mrPath);
          }
        }
      }
    }
    return segments.join(" ");
  }

  function generateYamlContributionSnippet(unmappedSeries, limit) {
    var maxItems = (typeof limit === "number" && limit > 0) ? Math.floor(limit) : 10;
    var list = Array.isArray(unmappedSeries) ? unmappedSeries.slice(0, maxItems) : [];
    if (!list.length) {
      return "# All event series currently have mapped locations.\n";
    }
    var lines = [
      "# _data/event_locations.yml",
      "# Add human-verified city names and decimal coordinates (no guessed values):"
    ];
    for (var i = 0; i < list.length; i++) {
      var item = list[i];
      var slug = typeof item === "string" ? item : (item && item.slug ? item.slug : "");
      if (!slug) {
        continue;
      }
      var label = (item && item.label) ? item.label : slug;
      var clips = (item && typeof item.clip_count === "number") ? " (" + item.clip_count + " clips)" : "";
      lines.push(slug + ": # " + label + clips);
      lines.push("  location: \"<City, Country>\"");
      lines.push("  lat: <latitude>");
      lines.push("  lng: <longitude>");
    }
    return lines.join("\n") + "\n";
  }

  function readEmbeddedLocations(doc) {
    if (!doc || !doc.querySelector) {
      return {};
    }
    var scriptEl = doc.querySelector("[data-explore-event-locations]");
    if (!scriptEl || !scriptEl.textContent) {
      return {};
    }
    try {
      var parsed = JSON.parse(scriptEl.textContent);
      return isPlainObject(parsed) ? parsed : {};
    } catch (err) {
      return {};
    }
  }

  function initExploreMap(opts) {
    var doc = (opts && opts.document) || (typeof document !== "undefined" ? document : null);
    var win = (opts && opts.window) || (typeof window !== "undefined" ? window : null);
    if (!doc) {
      return null;
    }
    var root = doc.querySelector("[data-explore-map]");
    if (!root) {
      return null;
    }

    var cfg = (opts && opts.config) || (win && win.LindyExploreConfig) || {};
    var statusEl = root.querySelector("[data-explore-status]") || doc.querySelector("[data-explore-status]");
    var dancerInput = root.querySelector("[data-map-dancer-input]");
    var dancerList = root.querySelector("[data-map-dancer-list]");
    var dancerClearBtn = root.querySelector("[data-map-dancer-clear]");
    var eraSelect = root.querySelector("[data-map-era]");
    var seriesSelect = root.querySelector("[data-map-series]");
    var zoomInBtn = root.querySelector("[data-map-zoom-in]");
    var zoomOutBtn = root.querySelector("[data-map-zoom-out]");
    var zoomFitBtn = root.querySelector("[data-map-zoom-fit]");
    var viewportEl = root.querySelector("[data-map-viewport]");
    var svgEl = root.querySelector("[data-map-svg]");
    var tooltipEl = root.querySelector("[data-map-tooltip]");
    var emptyEl = root.querySelector("[data-map-empty]");
    var yamlSnippetEl = root.querySelector("[data-map-yaml-snippet]");
    var copyYamlBtn = root.querySelector("[data-map-copy-yaml]");
    var detailsEl = root.querySelector("[data-map-details]");
    var statsEl = root.querySelector("[data-map-stats]");

    var q = Core.parseQuery(win && win.location ? win.location.search : "");
    var state = {
      dancerSlug: cleanPersonSlug(q.dancer || ""),
      series: q.series || "",
      era: (q.era === "vintage" || q.era === "revival" || q.era === "modern") ? q.era : "all"
    };

    var transform = { x: 0, y: 0, k: 1 };
    var index = null;
    var worldGeo = null;
    var runtimeLocations = (opts && isPlainObject(opts.locationsMap)) ? opts.locationsMap : readEmbeddedLocations(doc);
    var resolvedLocations = null;
    var selectedMarkerId = null;

    var panGroup = null;
    var landLayer = null;
    var arcsLayer = null;
    var markersLayer = null;

    function createHtmlEl(tag, className, text) {
      var el = doc.createElement(tag);
      if (className) {
        el.className = className;
      }
      if (text !== undefined && text !== null) {
        el.textContent = String(text);
      }
      return el;
    }

    function createSvgEl(tag, attrs) {
      var el = doc.createElementNS ? doc.createElementNS(SVG_NS, tag) : doc.createElement(tag);
      if (attrs) {
        for (var k in attrs) {
          if (hasOwn(attrs, k)) {
            el.setAttribute(k, String(attrs[k]));
          }
        }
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
        dancer: state.dancerSlug || "",
        series: state.series || "",
        era: state.era !== "all" ? state.era : ""
      });
      win.history.replaceState(null, "", (win.location.pathname || "") + qs + (win.location.hash || ""));
    }

    function applyTransform() {
      if (panGroup) {
        panGroup.setAttribute(
          "transform",
          "translate(" + round2(transform.x) + " " + round2(transform.y) + ") scale(" + round2(transform.k) + ")"
        );
      }
    }

    function zoomBy(factor) {
      var cx = MAP_WIDTH / 2;
      var cy = MAP_HEIGHT / 2;
      var nextK = Math.max(1, Math.min(8, transform.k * factor));
      var wx = (cx - transform.x) / transform.k;
      var wy = (cy - transform.y) / transform.k;
      transform.k = nextK;
      transform.x = cx - wx * nextK;
      transform.y = cy - wy * nextK;
      applyTransform();
    }

    function resetZoom() {
      transform = { x: 0, y: 0, k: 1 };
      applyTransform();
    }

    function ensureSvgLayers() {
      if (!svgEl) {
        return;
      }
      if (panGroup) {
        return;
      }
      clearEl(svgEl);
      var defs = createSvgEl("defs");
      var arrowMarker = createSvgEl("marker", {
        id: "explore-map-arrow",
        viewBox: "0 0 10 10",
        refX: "8",
        refY: "5",
        markerWidth: "6",
        markerHeight: "6",
        orient: "auto-start-reverse"
      });
      arrowMarker.appendChild(createSvgEl("path", {
        d: "M 0 1.5 L 9 5 L 0 8.5 z",
        fill: "currentColor"
      }));
      defs.appendChild(arrowMarker);
      svgEl.appendChild(defs);
      panGroup = createSvgEl("g", { class: "explore-map__pan-group" });
      landLayer = createSvgEl("g", { class: "explore-map__land-layer" });
      arcsLayer = createSvgEl("g", { class: "explore-map__arcs-layer" });
      markersLayer = createSvgEl("g", { class: "explore-map__markers-layer" });
      panGroup.appendChild(landLayer);
      panGroup.appendChild(arcsLayer);
      panGroup.appendChild(markersLayer);
      svgEl.appendChild(panGroup);
      applyTransform();
    }

    function renderBasemap() {
      ensureSvgLayers();
      if (!landLayer || !worldGeo || !Array.isArray(worldGeo.features)) {
        return;
      }
      clearEl(landLayer);
      for (var i = 0; i < worldGeo.features.length; i++) {
        var f = worldGeo.features[i];
        var d = geoFeatureToSvgPath(f, MAP_WIDTH, MAP_HEIGHT);
        if (!d) {
          continue;
        }
        var p = createSvgEl("path", {
          class: "explore-map__land",
          d: d
        });
        if (f.properties && f.properties.name) {
          p.setAttribute("data-region", f.properties.name);
        }
        landLayer.appendChild(p);
      }
    }

    function populateSeriesSelect() {
      if (!seriesSelect || !index) {
        return;
      }
      clearEl(seriesSelect);
      var allOpt = createHtmlEl("option", "", "All event series");
      allOpt.setAttribute("value", "");
      allOpt.value = "";
      seriesSelect.appendChild(allOpt);
      var list = index.allSeries || [];
      for (var i = 0; i < list.length; i++) {
        var s = list[i];
        var opt = createHtmlEl("option", "", (s.label || s.slug) + " (" + (s.clip_count || 0) + ")");
        opt.setAttribute("value", s.slug);
        opt.value = s.slug;
        seriesSelect.appendChild(opt);
      }
      seriesSelect.value = state.series;
    }

    function syncControls() {
      if (eraSelect) {
        eraSelect.value = state.era;
      }
      if (seriesSelect) {
        seriesSelect.value = state.series;
      }
      if (dancerInput && index && state.dancerSlug && index.peopleBySlug[state.dancerSlug]) {
        dancerInput.value = index.peopleBySlug[state.dancerSlug].label || state.dancerSlug;
      }
      if (dancerClearBtn) {
        dancerClearBtn.hidden = !state.dancerSlug;
      }
    }

    function markerMatchesFilters(marker) {
      if (state.series && marker.series !== state.series) {
        return false;
      }
      if (state.era && state.era !== "all") {
        if (!marker.years || !marker.years.length) {
          return false;
        }
        var anyYear = false;
        for (var i = 0; i < marker.years.length; i++) {
          if (Core.classifyEra(marker.years[i]) === state.era) {
            anyYear = true;
            break;
          }
        }
        if (!anyYear) {
          return false;
        }
      }
      return true;
    }

    function arcMatchesFilters(arc) {
      if (state.series && arc.fromMarker.series !== state.series && arc.toMarker.series !== state.series) {
        return false;
      }
      if (state.era && state.era !== "all") {
        var fMatch = Core.classifyEra(arc.fromYear) === state.era;
        var tMatch = Core.classifyEra(arc.toYear) === state.era;
        if (!fMatch && !tMatch) {
          return false;
        }
      }
      return true;
    }

    function hideTooltip() {
      if (tooltipEl) {
        tooltipEl.hidden = true;
      }
    }

    function showTooltip(title, meta, pt) {
      if (!tooltipEl) {
        return;
      }
      clearEl(tooltipEl);
      tooltipEl.appendChild(createHtmlEl("div", "explore-tooltip__title", title));
      if (meta) {
        tooltipEl.appendChild(createHtmlEl("div", "explore-tooltip__meta", meta));
      }
      tooltipEl.hidden = false;
      if (pt) {
        var sx = pt.x * transform.k + transform.x;
        var sy = pt.y * transform.k + transform.y;
        var vpRect = viewportEl && viewportEl.getBoundingClientRect ? viewportEl.getBoundingClientRect() : null;
        var scaleX = vpRect && vpRect.width ? vpRect.width / MAP_WIDTH : 1;
        var scaleY = vpRect && vpRect.height ? vpRect.height / MAP_HEIGHT : 1;
        tooltipEl.style.left = Math.round(Math.max(8, sx * scaleX + 10)) + "px";
        tooltipEl.style.top = Math.round(Math.max(8, sy * scaleY - 10)) + "px";
      }
    }

    function renderDetails(visibleMarkers, arcs) {
      if (!detailsEl || !index) {
        return;
      }
      clearEl(detailsEl);
      detailsEl.appendChild(createHtmlEl("h2", "explore-inspector__title", "Event & Travel Details"));

      if (state.dancerSlug && index.peopleBySlug[state.dancerSlug]) {
        var pNode = index.peopleBySlug[state.dancerSlug];
        var dSec = createHtmlEl("div", "explore-inspector__section");
        dSec.appendChild(createHtmlEl("h3", "explore-inspector__subtitle", "Travel Arcs — " + (pNode.label || pNode.slug)));
        if (!arcs.length) {
          dSec.appendChild(createHtmlEl(
            "p",
            "explore-inspector__empty",
            resolvedLocations && resolvedLocations.hasAnyLocations
              ? "No multi-city mapped travel arcs found for this dancer under the active filters."
              : "Travel arcs will appear once human-authored event coordinates are added."
          ));
        } else {
          var ul = createHtmlEl("ul", "explore-inspector__list");
          for (var ai = 0; ai < arcs.length; ai++) {
            var arc = arcs[ai];
            var li = createHtmlEl("li", "explore-inspector__item");
            li.appendChild(createHtmlEl(
              "span",
              "",
              arc.fromMarker.location + " (" + arc.fromYear + ") → " + arc.toMarker.location + " (" + arc.toYear + ")"
            ));
            li.appendChild(createHtmlEl("span", "", arc.clips.length + (arc.clips.length === 1 ? " clip" : " clips")));
            ul.appendChild(li);
          }
          dSec.appendChild(ul);
        }
        detailsEl.appendChild(dSec);
      }

      if (selectedMarkerId) {
        var selected = null;
        for (var mi = 0; mi < visibleMarkers.length; mi++) {
          if (visibleMarkers[mi].id === selectedMarkerId) {
            selected = visibleMarkers[mi];
            break;
          }
        }
        if (selected) {
          var mSec = createHtmlEl("div", "explore-inspector__section");
          mSec.appendChild(createHtmlEl("h3", "explore-inspector__subtitle", selected.seriesLabel));
          mSec.appendChild(createHtmlEl(
            "p",
            "explore-inspector__meta",
            selected.location + " · " + selected.clipCount + " clips · " + selected.editionIds.length + " editions"
          ));
          if (selected.url) {
            var acts = createHtmlEl("div", "explore-inspector__actions");
            var link = createHtmlEl("a", "explore-btn explore-btn--small", "View Event Page");
            link.setAttribute("href", selected.url);
            acts.appendChild(link);
            mSec.appendChild(acts);
          }
          if (selected.editions.length) {
            var eUl = createHtmlEl("ul", "explore-inspector__list");
            for (var ei = 0; ei < selected.editions.length && ei < 12; ei++) {
              var ed = selected.editions[ei];
              var eLi = createHtmlEl("li", "explore-inspector__item");
              if (ed.url) {
                var ea = createHtmlEl("a", "", ed.label || ed.slug);
                ea.setAttribute("href", ed.url);
                eLi.appendChild(ea);
              } else {
                eLi.appendChild(createHtmlEl("span", "", ed.label || ed.slug));
              }
              eLi.appendChild(createHtmlEl("span", "", (ed.clip_count || 0) + " clips"));
              eUl.appendChild(eLi);
            }
            mSec.appendChild(eUl);
          }
          detailsEl.appendChild(mSec);
          return;
        }
      }

      if (!state.dancerSlug) {
        detailsEl.appendChild(createHtmlEl(
          "p",
          "explore-inspector__empty",
          resolvedLocations && resolvedLocations.hasAnyLocations
            ? "Click a mapped event marker or choose a dancer above to inspect event editions, clips, and chronological travel arcs."
            : "Once human-authored event coordinates are added to _data/event_locations.yml or _events/*.md, mapped markers and travel arcs will be inspectable here."
        ));
      }
    }

    function renderOverlays() {
      if (!index || !resolvedLocations) {
        return;
      }
      ensureSvgLayers();
      hideTooltip();

      var hasLocations = resolvedLocations.hasAnyLocations;
      if (emptyEl) {
        emptyEl.hidden = hasLocations;
      }
      if (yamlSnippetEl && !hasLocations) {
        yamlSnippetEl.textContent = generateYamlContributionSnippet(resolvedLocations.unmappedSeries, 10);
      }

      var visibleMarkers = [];
      for (var i = 0; i < resolvedLocations.markers.length; i++) {
        if (markerMatchesFilters(resolvedLocations.markers[i])) {
          visibleMarkers.push(resolvedLocations.markers[i]);
        }
      }

      var arcs = state.dancerSlug
        ? resolveDancerTravelArcs(index, state.dancerSlug, resolvedLocations.markersBySeries, resolvedLocations.markersByEdition)
            .filter(arcMatchesFilters)
        : [];

      if (arcsLayer) {
        clearEl(arcsLayer);
        for (var ai = 0; ai < arcs.length; ai++) {
          var arc = arcs[ai];
          var p1 = projectEquirectangular(arc.fromMarker.lng, arc.fromMarker.lat, MAP_WIDTH, MAP_HEIGHT);
          var p2 = projectEquirectangular(arc.toMarker.lng, arc.toMarker.lat, MAP_WIDTH, MAP_HEIGHT);
          var mx = (p1.x + p2.x) / 2;
          var my = (p1.y + p2.y) / 2;
          var dx = p2.x - p1.x;
          var dy = p2.y - p1.y;
          var dist = Math.sqrt(dx * dx + dy * dy);
          var lift = Math.min(80, Math.max(18, dist * 0.28));
          var cx = round2(mx);
          var cy = round2(Math.max(8, my - lift));
          var pathD = "M" + round2(p1.x) + " " + round2(p1.y) + " Q" + cx + " " + cy + " " + round2(p2.x) + " " + round2(p2.y);
          var arcPath = createSvgEl("path", {
            class: "explore-map__arc",
            d: pathD,
            "marker-end": "url(#explore-map-arrow)",
            "data-arc-years": arc.fromYear + "-" + arc.toYear
          });
          arcsLayer.appendChild(arcPath);
        }
      }

      if (markersLayer) {
        clearEl(markersLayer);
        for (var mi = 0; mi < visibleMarkers.length; mi++) {
          (function(marker) {
            var pt = projectEquirectangular(marker.lng, marker.lat, MAP_WIDTH, MAP_HEIGHT);
            var r = Math.min(13, Math.max(4.5, 4 + Math.sqrt(marker.clipCount || 1) * 0.45));
            var circle = createSvgEl("circle", {
              class: "explore-map__marker" + (selectedMarkerId === marker.id ? " is-active" : ""),
              cx: round2(pt.x),
              cy: round2(pt.y),
              r: round2(r),
              "data-marker-series": marker.series
            });
            circle.addEventListener("mouseenter", function() {
              showTooltip(marker.seriesLabel, marker.location + " · " + marker.clipCount + " clips", pt);
            });
            circle.addEventListener("mouseleave", hideTooltip);
            circle.addEventListener("click", function() {
              selectedMarkerId = marker.id;
              renderOverlays();
            });
            markersLayer.appendChild(circle);
          })(visibleMarkers[mi]);
        }
      }

      if (statsEl) {
        var totalSeries = (index.allSeries || []).length;
        if (!hasLocations) {
          statsEl.textContent = "0 mapped locations across " + totalSeries + " event series (awaiting human-authored coordinates)";
        } else {
          var arcPart = state.dancerSlug ? " · " + arcs.length + " travel arcs" : "";
          statsEl.textContent = visibleMarkers.length + " mapped locations (" + resolvedLocations.unmappedSeries.length + " unmapped series)" + arcPart;
        }
      }

      renderDetails(visibleMarkers, arcs);
    }

    if (dancerInput && dancerList) {
      dancerInput.addEventListener("input", function() {
        if (!index) {
          return;
        }
        var matches = Core.searchPeople(index, dancerInput.value, 10);
        clearEl(dancerList);
        if (!matches.length) {
          dancerList.hidden = true;
          return;
        }
        for (var i = 0; i < matches.length; i++) {
          (function(p) {
            var btn = createHtmlEl("button", "explore-typeahead__item", p.label + " (" + (p.clip_count || 0) + " clips)");
            btn.setAttribute("type", "button");
            btn.addEventListener("click", function() {
              state.dancerSlug = p.slug;
              dancerInput.value = p.label || p.slug;
              dancerList.hidden = true;
              syncControls();
              renderOverlays();
              syncUrl();
            });
            dancerList.appendChild(btn);
          })(matches[i]);
        }
        dancerList.hidden = false;
      });
    }

    if (dancerClearBtn) {
      dancerClearBtn.addEventListener("click", function() {
        state.dancerSlug = "";
        if (dancerInput) {
          dancerInput.value = "";
        }
        if (dancerList) {
          dancerList.hidden = true;
        }
        syncControls();
        renderOverlays();
        syncUrl();
      });
    }

    if (eraSelect) {
      eraSelect.addEventListener("change", function() {
        state.era = eraSelect.value || "all";
        renderOverlays();
        syncUrl();
      });
    }

    if (seriesSelect) {
      seriesSelect.addEventListener("change", function() {
        state.series = seriesSelect.value || "";
        renderOverlays();
        syncUrl();
      });
    }

    if (zoomInBtn) {
      zoomInBtn.addEventListener("click", function() { zoomBy(1.35); });
    }
    if (zoomOutBtn) {
      zoomOutBtn.addEventListener("click", function() { zoomBy(1 / 1.35); });
    }
    if (zoomFitBtn) {
      zoomFitBtn.addEventListener("click", resetZoom);
    }

    if (svgEl) {
      var panning = false;
      var panOrigin = null;
      svgEl.addEventListener("pointerdown", function(evt) {
        if (evt.target && evt.target.classList && evt.target.classList.contains("explore-map__marker")) {
          return;
        }
        panning = true;
        panOrigin = { x: evt.clientX || 0, y: evt.clientY || 0 };
      });
      svgEl.addEventListener("pointermove", function(evt) {
        if (!panning || !panOrigin) {
          return;
        }
        var dx = (evt.clientX || 0) - panOrigin.x;
        var dy = (evt.clientY || 0) - panOrigin.y;
        panOrigin = { x: evt.clientX || 0, y: evt.clientY || 0 };
        var vpRect = viewportEl && viewportEl.getBoundingClientRect ? viewportEl.getBoundingClientRect() : null;
        var scaleX = vpRect && vpRect.width ? MAP_WIDTH / vpRect.width : 1;
        var scaleY = vpRect && vpRect.height ? MAP_HEIGHT / vpRect.height : 1;
        transform.x += dx * scaleX;
        transform.y += dy * scaleY;
        applyTransform();
      });
      svgEl.addEventListener("pointerup", function() {
        panning = false;
        panOrigin = null;
      });
      svgEl.addEventListener("pointerleave", function() {
        panning = false;
        panOrigin = null;
      });
      svgEl.addEventListener("wheel", function(evt) {
        if (evt.preventDefault) {
          evt.preventDefault();
        }
        var factor = (evt.deltaY || 0) < 0 ? 1.2 : 1 / 1.2;
        zoomBy(factor);
      }, { passive: false });
    }

    if (copyYamlBtn && yamlSnippetEl) {
      copyYamlBtn.addEventListener("click", function() {
        var text = yamlSnippetEl.textContent || "";
        if (win && win.navigator && win.navigator.clipboard && win.navigator.clipboard.writeText) {
          win.navigator.clipboard.writeText(text).then(function() {
            copyYamlBtn.textContent = "Copied!";
          }, function() {
            copyYamlBtn.textContent = "Copy YAML snippet";
          });
        } else {
          copyYamlBtn.textContent = "Copied!";
        }
      });
    }

    function applyData(loadedIndex, loadedGeo) {
      index = loadedIndex;
      worldGeo = loadedGeo;
      setStatus("", false);
      resolvedLocations = resolveEventLocations(index, runtimeLocations);
      populateSeriesSelect();
      syncControls();
      renderBasemap();
      renderOverlays();
    }

    setStatus("Loading map geometry and event index…", false);
    if (opts && opts.index && opts.worldGeoJson) {
      applyData(opts.index, opts.worldGeoJson);
    } else {
      var indexPromise = (opts && opts.index)
        ? Promise.resolve(opts.index)
        : Core.loadGraphIndex(cfg);
      var worldUrl = cfg.worldMapUrl || "/assets/explore/world-110m.json";
      var geoPromise = (opts && opts.worldGeoJson)
        ? Promise.resolve(opts.worldGeoJson)
        : (typeof fetch === "function"
            ? fetch(worldUrl).then(function(r) {
                if (!r.ok) {
                  throw new Error("Failed to load world map (" + r.status + ")");
                }
                return r.json();
              })
            : Promise.reject(new Error("fetch API is not available")));

      Promise.all([indexPromise, geoPromise]).then(function(pair) {
        applyData(pair[0], pair[1]);
      }).catch(function(err) {
        setStatus("Unable to load map data: " + (err && err.message ? err.message : String(err)), true);
      });
    }

    return {
      getState: function() { return state; },
      getLocations: function() { return resolvedLocations; },
      render: renderOverlays,
      applyData: applyData
    };
  }

  global.LindyExploreMap = {
    resolveEventLocations: resolveEventLocations,
    resolveDancerTravelArcs: resolveDancerTravelArcs,
    projectEquirectangular: projectEquirectangular,
    geoFeatureToSvgPath: geoFeatureToSvgPath,
    generateYamlContributionSnippet: generateYamlContributionSnippet,
    initExploreMap: initExploreMap
  };

  if (typeof document !== "undefined") {
    initExploreMap({ document: document, window: global });
  }
})(typeof window !== "undefined" ? window : globalThis);
