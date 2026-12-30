(function(global) {
  "use strict";

  var Core = global.LindyExploreCore;

  function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  function parseTokenList(raw) {
    if (Array.isArray(raw)) {
      var out = [];
      for (var i = 0; i < raw.length; i++) {
        var s = String(raw[i] || "").trim();
        if (s) {
          out.push(s);
        }
      }
      return out;
    }
    if (typeof raw === "string" && raw.trim()) {
      return raw.split(",").map(function(part) {
        return part.trim();
      }).filter(Boolean);
    }
    return [];
  }

  function countEdgeClipsMatching(index, edge, filters) {
    var f = filters || {};
    var hasClipFilter = (f.era && f.era !== "all") || Boolean(f.series) || Boolean(f.clipType);
    var clips = edge && Array.isArray(edge.clips) ? edge.clips : null;
    if (!hasClipFilter) {
      if (!clips || clips.length === 0) {
        return (edge && edge.weight) || 1;
      }
      return clips.length;
    }
    if (!clips || !clips.length) {
      return 0;
    }
    var count = 0;
    for (var i = 0; i < clips.length; i++) {
      var cl = index.clipsById[clips[i]];
      if (cl && Core.clipMatchesFilters(cl, f)) {
        count++;
      }
    }
    return count;
  }

  function resolvePathToken(index, token) {
    if (!token) {
      return null;
    }
    if (hasOwn(index.nodesById, token)) {
      return token;
    }
    if (hasOwn(index.peopleBySlug, token)) {
      return index.peopleBySlug[token].id;
    }
    if (hasOwn(index.editionsBySlug, token)) {
      return index.editionsBySlug[token].id;
    }
    if (hasOwn(index.seriesBySlug, token)) {
      return index.seriesBySlug[token].id;
    }
    return null;
  }

  function computeNetworkSubgraph(index, state) {
    var s = state || {};
    var showClusters = Boolean(s.showClusters);
    var showSeriesNodes = Boolean(s.showSeriesNodes);
    var showSparseNodes = Boolean(s.showSparseNodes);
    var historicalOnly = Boolean(s.historicalOnly);
    var era = s.era || "all";
    var series = s.series || "";
    var clipType = s.clipType || "";
    var minWeight = Math.max(1, parseInt(s.minWeight, 10) || 1);
    var focusSlug = s.focusSlug || null;
    var hops = (s.hops === 2 || s.hops === "2") ? 2 : 1;
    var pathMode = (s.pathMode || s.mode) === "event" ? "event" : "partner";
    var pathTokens = parseTokenList(s.pathTokens !== undefined ? s.pathTokens : (s.pathSlugs !== undefined ? s.pathSlugs : s.path));
    var viaTokens = parseTokenList(s.viaTokens !== undefined ? s.viaTokens : s.via);

    var filterOpts = {
      historicalOnly: historicalOnly,
      era: era,
      series: series,
      clipType: clipType,
      minWeight: minWeight
    };
    var hasClipFilter = (era !== "all") || Boolean(series) || Boolean(clipType);

    var forcedNodes = {};
    var forcedEdges = {};
    var highlightedNodeSet = {};
    var highlightedPathNodeIds = [];
    var highlightedEdgeSet = {};
    var highlightedPathEdgeKeys = [];

    function addHighlightedNode(nid) {
      if (!nid || !hasOwn(index.nodesById, nid)) {
        return;
      }
      forcedNodes[nid] = index.nodesById[nid];
      if (!hasOwn(highlightedNodeSet, nid)) {
        highlightedNodeSet[nid] = true;
        highlightedPathNodeIds.push(nid);
      }
    }

    function addHighlightedEdge(edge) {
      if (!edge) {
        return;
      }
      var ek = Core.edgeKey(edge);
      forcedEdges[ek] = edge;
      if (!hasOwn(highlightedEdgeSet, ek)) {
        highlightedEdgeSet[ek] = true;
        highlightedPathEdgeKeys.push(ek);
      }
    }

    var resolvedPathIds = [];
    var i;
    for (i = 0; i < pathTokens.length; i++) {
      var resolved = resolvePathToken(index, pathTokens[i]);
      if (resolved) {
        resolvedPathIds.push(resolved);
      }
    }

    if (resolvedPathIds.length === 1) {
      addHighlightedNode(resolvedPathIds[0]);
    } else if (resolvedPathIds.length > 1) {
      for (i = 0; i < resolvedPathIds.length - 1; i++) {
        var curId = resolvedPathIds[i];
        var nextId = resolvedPathIds[i + 1];
        var curNode = index.nodesById[curId];
        var nextNode = index.nodesById[nextId];
        addHighlightedNode(curId);

        if (curNode && nextNode && curNode.type === "person" && nextNode.type === "person") {
          var pk = curId < nextId ? curId + "|" + nextId : nextId + "|" + curId;
          var pEdge = index.partnerEdgeByPair[pk];
          if (pEdge) {
            addHighlightedEdge(pEdge);
          } else if (pathMode === "event") {
            var bridged = false;
            for (var vi = 0; vi < viaTokens.length; vi++) {
              var edId = viaTokens[vi].indexOf("event_edition:") === 0 ? viaTokens[vi] : "event_edition:" + viaTokens[vi];
              var e1 = index.eventAttendanceEdgeByPair[curId + "|" + edId];
              var e2 = index.eventAttendanceEdgeByPair[nextId + "|" + edId];
              if (e1 && e2) {
                addHighlightedNode(edId);
                addHighlightedEdge(e1);
                addHighlightedEdge(e2);
                bridged = true;
                break;
              }
            }
            if (!bridged) {
              var sp = Core.findShortestPath(index, curNode.slug, nextNode.slug, "event");
              if (sp && sp.found) {
                for (var si = 0; si < sp.steps.length; si++) {
                  var st = sp.steps[si];
                  var suId = "person:" + st.from;
                  var svId = "person:" + st.to;
                  addHighlightedNode(suId);
                  if (st.viaType === "partner") {
                    var spk = suId < svId ? suId + "|" + svId : svId + "|" + suId;
                    addHighlightedEdge(index.partnerEdgeByPair[spk]);
                  } else if (st.viaType === "event_edition") {
                    var sedId = "event_edition:" + st.viaId;
                    addHighlightedNode(sedId);
                    addHighlightedEdge(index.eventAttendanceEdgeByPair[suId + "|" + sedId]);
                    addHighlightedEdge(index.eventAttendanceEdgeByPair[svId + "|" + sedId]);
                  }
                  addHighlightedNode(svId);
                }
              }
            }
          }
        } else if (
          curNode && nextNode &&
          ((curNode.type === "person" && nextNode.type === "event_edition") ||
           (curNode.type === "event_edition" && nextNode.type === "person"))
        ) {
          var attEdge = index.eventAttendanceEdgeByPair[curId + "|" + nextId];
          addHighlightedEdge(attEdge);
        }

        addHighlightedNode(nextId);
      }
    }

    var nodeMap = {};
    var edgeMap = {};

    function addNode(node) {
      if (node && node.id) {
        nodeMap[node.id] = node;
      }
    }

    function addEdge(edge) {
      if (edge) {
        edgeMap[Core.edgeKey(edge)] = edge;
      }
    }

    if (focusSlug && hasOwn(index.peopleBySlug, focusSlug)) {
      var allowedTypes = ["partner"];
      if (showSeriesNodes) {
        allowedTypes.push("event_series_attendance");
      }
      if (showSparseNodes) {
        for (i = 0; i < Core.SPARSE_EDGE_TYPES.length; i++) {
          allowedTypes.push(Core.SPARSE_EDGE_TYPES[i]);
        }
      }
      var ego = Core.getEgoSubgraph(index, "person:" + focusSlug, hops, allowedTypes, filterOpts);
      for (i = 0; i < ego.nodes.length; i++) {
        addNode(ego.nodes[i]);
      }
      for (i = 0; i < ego.edges.length; i++) {
        addEdge(ego.edges[i]);
      }
    } else {
      var pg = Core.filterPartnerGraph(index, {
        lccOnly: !showClusters,
        includeIsolated: showClusters && (historicalOnly || hasClipFilter),
        historicalOnly: historicalOnly,
        era: era,
        series: series,
        clipType: clipType,
        minWeight: minWeight
      });
      for (i = 0; i < pg.nodes.length; i++) {
        addNode(pg.nodes[i]);
      }
      for (i = 0; i < pg.edges.length; i++) {
        addEdge(pg.edges[i]);
      }

      if (showSeriesNodes) {
        var saEdges = index.edgesByType.event_series_attendance || [];
        for (i = 0; i < saEdges.length; i++) {
          var se = saEdges[i];
          var personId = hasOwn(pg.nodeSet, se.source) ? se.source : (hasOwn(pg.nodeSet, se.target) ? se.target : null);
          if (!personId) {
            continue;
          }
          var seriesId = personId === se.source ? se.target : se.source;
          var seriesNode = index.nodesById[seriesId];
          if (!seriesNode || seriesNode.type !== "event_series") {
            continue;
          }
          if (series && seriesNode.slug !== series) {
            continue;
          }
          if (countEdgeClipsMatching(index, se, filterOpts) < 1) {
            continue;
          }
          addNode(seriesNode);
          addEdge(se);
        }
      }

      if (showSparseNodes) {
        var visibleSparseNodes = {};
        for (var sti = 0; sti < Core.SPARSE_EDGE_TYPES.length; sti++) {
          var setype = Core.SPARSE_EDGE_TYPES[sti];
          var spEdges = index.edgesByType[setype] || [];
          for (i = 0; i < spEdges.length; i++) {
            var spe = spEdges[i];
            if (!hasOwn(pg.nodeSet, spe.source) && !hasOwn(pg.nodeSet, spe.target)) {
              continue;
            }
            var visEndpoint = hasOwn(pg.nodeSet, spe.source) ? spe.source : spe.target;
            var otherEndpoint = visEndpoint === spe.source ? spe.target : spe.source;
            var otherNode = index.nodesById[otherEndpoint];
            if (!otherNode || Core.SPARSE_TYPES.indexOf(otherNode.type) === -1) {
              continue;
            }
            if (countEdgeClipsMatching(index, spe, filterOpts) < 1) {
              continue;
            }
            addNode(otherNode);
            visibleSparseNodes[otherNode.id] = true;
            addEdge(spe);
          }
        }
        var perfSongEdges = index.edgesByType.performed_song || [];
        for (i = 0; i < perfSongEdges.length; i++) {
          var pse = perfSongEdges[i];
          if (hasOwn(visibleSparseNodes, pse.source) && hasOwn(index.nodesById, pse.target)) {
            if (countEdgeClipsMatching(index, pse, filterOpts) >= 1) {
              addNode(index.nodesById[pse.target]);
              addEdge(pse);
            }
          }
        }
      }
    }

    for (var fnid in forcedNodes) {
      if (hasOwn(forcedNodes, fnid)) {
        addNode(forcedNodes[fnid]);
      }
    }
    for (var fek in forcedEdges) {
      if (hasOwn(forcedEdges, fek)) {
        addEdge(forcedEdges[fek]);
      }
    }

    var outNodes = Object.keys(nodeMap).sort().map(function(nid) {
      return nodeMap[nid];
    });
    var outEdges = Object.keys(edgeMap).sort().map(function(ek) {
      return edgeMap[ek];
    });

    return {
      nodes: outNodes,
      edges: outEdges,
      highlightedPathNodeIds: highlightedPathNodeIds,
      highlightedPathEdgeKeys: highlightedPathEdgeKeys
    };
  }

  function screenToWorld(transform, sx, sy) {
    var k = transform && typeof transform.k === "number" && transform.k > 0 ? transform.k : 1;
    var tx = transform && typeof transform.x === "number" ? transform.x : 0;
    var ty = transform && typeof transform.y === "number" ? transform.y : 0;
    return {
      x: (sx - tx) / k,
      y: (sy - ty) / k
    };
  }

  function worldToScreen(transform, wx, wy) {
    var k = transform && typeof transform.k === "number" && transform.k > 0 ? transform.k : 1;
    var tx = transform && typeof transform.x === "number" ? transform.x : 0;
    var ty = transform && typeof transform.y === "number" ? transform.y : 0;
    return {
      x: wx * k + tx,
      y: wy * k + ty
    };
  }

  function computeNodeRadius(node) {
    if (!node) {
      return 5;
    }
    if (node.type === "event_series") {
      return Math.max(7, Math.min(16, 6 + Math.sqrt(node.edition_count || node.clip_count || 1) * 1.4));
    }
    if (node.type === "event_edition") {
      return Math.max(7, Math.min(14, 6 + Math.sqrt(node.people_count || node.clip_count || 1) * 0.9));
    }
    if (node.type !== "person") {
      return 5.5;
    }
    var cc = node.clip_count || 1;
    return Math.max(4.5, Math.min(16, 3.8 + Math.sqrt(cc) * 1.05));
  }

  function hitTestNode(simNodes, worldX, worldY, hitRadiusPad) {
    if (!Array.isArray(simNodes) || !simNodes.length) {
      return null;
    }
    var pad = typeof hitRadiusPad === "number" ? hitRadiusPad : 4;
    var bestNode = null;
    var bestDistSq = Infinity;
    for (var i = 0; i < simNodes.length; i++) {
      var n = simNodes[i];
      if (!n || typeof n.x !== "number" || typeof n.y !== "number") {
        continue;
      }
      var r = (typeof n.radius === "number" ? n.radius : computeNodeRadius(n)) + pad;
      var dx = worldX - n.x;
      var dy = worldY - n.y;
      var d2 = dx * dx + dy * dy;
      if (d2 <= r * r && d2 <= bestDistSq) {
        bestDistSq = d2;
        bestNode = n;
      }
    }
    return bestNode;
  }

  function nodeColor(node) {
    if (!node) {
      return "#64748b";
    }
    if (node.type === "event_series") {
      return "#0d9488";
    }
    if (node.type === "event_edition") {
      return "#7c3aed";
    }
    if (node.type === "band") {
      return "#ec4899";
    }
    if (node.type === "song") {
      return "#8b5cf6";
    }
    if (node.type === "jazz") {
      return "#06b6d4";
    }
    if (node.type === "routine") {
      return "#4f46e5";
    }
    if (node.type === "aerial") {
      return "#f97316";
    }
    if (node.era === "vintage") {
      return "#b45309";
    }
    if (node.era === "revival") {
      return "#2563eb";
    }
    if (node.era === "modern") {
      return "#059669";
    }
    return "#64748b";
  }

  function typeLabel(type) {
    var map = {
      person: "Dancer",
      event_series: "Event Series",
      event_edition: "Event Edition",
      band: "Band",
      song: "Song",
      jazz: "Solo Jazz",
      routine: "Routine",
      aerial: "Aerial"
    };
    return map[type] || type;
  }

  function initExploreNetwork(opts) {
    var doc = (opts && opts.document) || (typeof document !== "undefined" ? document : null);
    var win = (opts && opts.window) || (typeof window !== "undefined" ? window : null);
    if (!doc) {
      return null;
    }
    var root = doc.querySelector("[data-explore-network]");
    if (!root) {
      return null;
    }

    var cfg = (opts && opts.config) || (win && win.LindyExploreConfig) || {};
    var baseUrl = cfg.baseUrl || "/";
    if (baseUrl.slice(-1) !== "/") {
      baseUrl += "/";
    }

    var statusEl = root.querySelector("[data-explore-status]") || doc.querySelector("[data-explore-status]");
    var searchInput = root.querySelector("[data-net-search]");
    var searchList = root.querySelector("[data-net-search-list]");
    var seriesSelect = root.querySelector("[data-net-series]");
    var eraSelect = root.querySelector("[data-net-era]");
    var clipTypeSelect = root.querySelector("[data-net-clip-type]");
    var minWeightInput = root.querySelector("[data-net-min-weight]");
    var minWeightVal = root.querySelector("[data-net-min-weight-val]");
    var histOnlyCheck = root.querySelector("[data-net-hist-only]");
    var showClustersCheck = root.querySelector("[data-net-show-clusters]");
    var showSeriesCheck = root.querySelector("[data-net-show-series]");
    var showSparseCheck = root.querySelector("[data-net-show-sparse]");
    var hop1Btn = root.querySelector('[data-net-hops="1"]');
    var hop2Btn = root.querySelector('[data-net-hops="2"]');
    var resetBtn = root.querySelector("[data-net-reset]");
    var stageEl = root.querySelector("[data-net-stage]");
    var canvas = root.querySelector("[data-net-canvas]");
    var tooltipEl = root.querySelector("[data-net-tooltip]");
    var zoomInBtn = root.querySelector("[data-net-zoom-in]");
    var zoomOutBtn = root.querySelector("[data-net-zoom-out]");
    var zoomFitBtn = root.querySelector("[data-net-zoom-fit]");
    var statsEl = root.querySelector("[data-net-stats]");
    var inspectorEl = root.querySelector("[data-net-inspector]");

    var q = Core.parseQuery(win && win.location ? win.location.search : "");
    var state = {
      focusSlug: q.focus || null,
      hops: q.hops === "2" ? 2 : 1,
      pathTokens: parseTokenList(q.path),
      viaTokens: parseTokenList(q.via),
      pathMode: q.mode === "event" ? "event" : "partner",
      era: q.era || "all",
      series: q.series || "",
      clipType: q.type || "",
      minWeight: Math.max(1, parseInt(q.min, 10) || 1),
      historicalOnly: q.hist === "1",
      showClusters: q.clusters === "1",
      showSeriesNodes: q.series_nodes === "1",
      showSparseNodes: q.sparse === "1"
    };

    var index = null;
    var sim = null;
    var simNodes = [];
    var simEdges = [];
    var simNodeMap = {};
    var highlightedNodes = {};
    var highlightedEdges = {};
    var neighborMap = {};
    var selectedNodeId = state.focusSlug ? "person:" + state.focusSlug : null;
    var hoveredNode = null;
    var dragNode = null;
    var isPanning = false;
    var pointerMoved = false;
    var panStart = { x: 0, y: 0 };
    var transform = { x: 300, y: 220, k: 1 };
    var stageSize = { width: 640, height: 480 };
    var rafPending = false;
    var needsFit = true;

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

    function syncControlsFromState() {
      if (eraSelect) {
        eraSelect.value = state.era;
      }
      if (seriesSelect) {
        seriesSelect.value = state.series;
      }
      if (clipTypeSelect) {
        clipTypeSelect.value = state.clipType;
      }
      if (minWeightInput) {
        minWeightInput.value = String(state.minWeight);
      }
      if (minWeightVal) {
        minWeightVal.textContent = String(state.minWeight);
      }
      if (histOnlyCheck) {
        histOnlyCheck.checked = state.historicalOnly;
      }
      if (showClustersCheck) {
        showClustersCheck.checked = state.showClusters;
      }
      if (showSeriesCheck) {
        showSeriesCheck.checked = state.showSeriesNodes;
      }
      if (showSparseCheck) {
        showSparseCheck.checked = state.showSparseNodes;
      }
      if (hop1Btn) {
        var h1 = Boolean(state.focusSlug) && state.hops === 1;
        hop1Btn.classList.toggle("is-active", h1);
        hop1Btn.setAttribute("aria-pressed", h1 ? "true" : "false");
      }
      if (hop2Btn) {
        var h2 = Boolean(state.focusSlug) && state.hops === 2;
        hop2Btn.classList.toggle("is-active", h2);
        hop2Btn.setAttribute("aria-pressed", h2 ? "true" : "false");
      }
    }

    function syncUrl() {
      if (!win || !win.history || !win.history.replaceState || !win.location) {
        return;
      }
      var qs = Core.buildQuery(win.location.search, {
        focus: state.focusSlug || "",
        hops: state.focusSlug ? String(state.hops) : "",
        path: state.pathTokens.length ? state.pathTokens.join(",") : "",
        via: state.viaTokens.length ? state.viaTokens.join(",") : "",
        mode: state.pathTokens.length ? state.pathMode : "",
        era: state.era !== "all" ? state.era : "",
        series: state.series || "",
        type: state.clipType || "",
        min: state.minWeight > 1 ? String(state.minWeight) : "",
        hist: state.historicalOnly ? "1" : "",
        clusters: state.showClusters ? "1" : "",
        series_nodes: state.showSeriesNodes ? "1" : "",
        sparse: state.showSparseNodes ? "1" : ""
      });
      win.history.replaceState(null, "", (win.location.pathname || "") + qs + (win.location.hash || ""));
    }

    function populateFilterSelects() {
      if (!index) {
        return;
      }
      if (seriesSelect) {
        while (seriesSelect.firstChild) {
          seriesSelect.removeChild(seriesSelect.firstChild);
        }
        var optAll = doc.createElement("option");
        optAll.value = "";
        optAll.textContent = "All event series";
        seriesSelect.appendChild(optAll);
        for (var i = 0; i < index.allSeries.length; i++) {
          var sr = index.allSeries[i];
          var opt = doc.createElement("option");
          opt.value = sr.slug;
          opt.textContent = sr.label || sr.slug;
          seriesSelect.appendChild(opt);
        }
      }
      if (clipTypeSelect) {
        while (clipTypeSelect.firstChild) {
          clipTypeSelect.removeChild(clipTypeSelect.firstChild);
        }
        var cAll = doc.createElement("option");
        cAll.value = "";
        cAll.textContent = "All clip types";
        clipTypeSelect.appendChild(cAll);
        for (var j = 0; j < index.allClipTypes.length; j++) {
          var ct = index.allClipTypes[j];
          var cOpt = doc.createElement("option");
          cOpt.value = ct;
          cOpt.textContent = ct.charAt(0).toUpperCase() + ct.slice(1);
          clipTypeSelect.appendChild(cOpt);
        }
      }
      syncControlsFromState();
    }

    function measureStage() {
      if (!stageEl || !canvas) {
        return;
      }
      var rect = stageEl.getBoundingClientRect ? stageEl.getBoundingClientRect() : null;
      var w = rect && rect.width ? Math.max(280, Math.round(rect.width)) : 640;
      var h = rect && rect.height ? Math.max(320, Math.round(rect.height)) : 480;
      stageSize.width = w;
      stageSize.height = h;
      var dpr = (win && win.devicePixelRatio) ? Math.min(2.5, win.devicePixelRatio) : 1;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      if (canvas.style) {
        canvas.style.width = w + "px";
        canvas.style.height = h + "px";
      }
    }

    function fitViewToNodes() {
      if (!simNodes.length) {
        transform = { x: stageSize.width / 2, y: stageSize.height / 2, k: 1 };
        return;
      }
      var minX = Infinity;
      var maxX = -Infinity;
      var minY = Infinity;
      var maxY = -Infinity;
      for (var i = 0; i < simNodes.length; i++) {
        var n = simNodes[i];
        if (typeof n.x !== "number" || typeof n.y !== "number") {
          continue;
        }
        if (n.x < minX) { minX = n.x; }
        if (n.x > maxX) { maxX = n.x; }
        if (n.y < minY) { minY = n.y; }
        if (n.y > maxY) { maxY = n.y; }
      }
      if (!Number.isFinite(minX)) {
        transform = { x: stageSize.width / 2, y: stageSize.height / 2, k: 1 };
        return;
      }
      var spanW = Math.max(60, maxX - minX + 60);
      var spanH = Math.max(60, maxY - minY + 60);
      var k = Math.max(0.2, Math.min(2.2, Math.min(stageSize.width / spanW, stageSize.height / spanH) * 0.88));
      var cx = (minX + maxX) / 2;
      var cy = (minY + maxY) / 2;
      transform = {
        x: stageSize.width / 2 - cx * k,
        y: stageSize.height / 2 - cy * k,
        k: k
      };
    }

    function requestDraw() {
      if (rafPending) {
        return;
      }
      rafPending = true;
      var sched = (win && win.requestAnimationFrame) || function(fn) { return setTimeout(fn, 16); };
      sched(function() {
        rafPending = false;
        drawCanvas();
      });
    }

    function drawCanvas() {
      if (!canvas || !canvas.getContext) {
        return;
      }
      var ctx = canvas.getContext("2d");
      if (!ctx) {
        return;
      }
      var dpr = (win && win.devicePixelRatio) ? Math.min(2.5, win.devicePixelRatio) : 1;
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, stageSize.width, stageSize.height);

      ctx.translate(transform.x, transform.y);
      ctx.scale(transform.k, transform.k);

      var activeId = hoveredNode ? hoveredNode.id : selectedNodeId;
      var activeNeighbors = activeId && neighborMap[activeId] ? neighborMap[activeId] : null;
      var hasHighlightPath = state.pathTokens.length > 0;

      var i;
      for (i = 0; i < simEdges.length; i++) {
        var e = simEdges[i];
        var sNode = typeof e.source === "object" ? e.source : simNodeMap[e.source];
        var tNode = typeof e.target === "object" ? e.target : simNodeMap[e.target];
        if (!sNode || !tNode) {
          continue;
        }
        var ek = e._edgeKey;
        var isPathEdge = hasOwn(highlightedEdges, ek);
        var isAdjEdge = activeId && (sNode.id === activeId || tNode.id === activeId);

        ctx.beginPath();
        ctx.moveTo(sNode.x, sNode.y);
        ctx.lineTo(tNode.x, tNode.y);
        if (isPathEdge) {
          ctx.strokeStyle = "#dc2626";
          ctx.lineWidth = Math.max(2.6 / transform.k, 2.2);
          ctx.globalAlpha = 0.95;
        } else if (isAdjEdge) {
          ctx.strokeStyle = "#1d4ed8";
          ctx.lineWidth = Math.min(3.5, 1 + Math.sqrt(e.weight || 1) * 0.45) / Math.max(0.7, Math.sqrt(transform.k));
          ctx.globalAlpha = 0.85;
        } else {
          ctx.strokeStyle = e.type === "event_series_attendance" ? "#0d9488" : (e.type === "event_attendance" ? "#7c3aed" : "#94a3b8");
          ctx.lineWidth = Math.min(2.8, 0.65 + Math.sqrt(e.weight || 1) * 0.3) / Math.max(0.7, Math.sqrt(transform.k));
          ctx.globalAlpha = (activeId || hasHighlightPath) ? 0.18 : 0.42;
        }
        ctx.stroke();
      }

      for (i = 0; i < simNodes.length; i++) {
        var n = simNodes[i];
        var isPathNode = hasOwn(highlightedNodes, n.id);
        var isSel = selectedNodeId === n.id;
        var isHov = hoveredNode && hoveredNode.id === n.id;
        var isNb = activeNeighbors && hasOwn(activeNeighbors, n.id);
        var dimmed = (activeId && !isSel && !isHov && !isNb && !isPathNode) || (hasHighlightPath && !isPathNode && !isSel && !isHov && !isNb);

        ctx.globalAlpha = dimmed ? 0.25 : 0.95;
        ctx.fillStyle = nodeColor(n);
        ctx.beginPath();
        if (n.type === "event_series" || n.type === "event_edition") {
          var r = n.radius;
          ctx.moveTo(n.x, n.y - r);
          ctx.lineTo(n.x + r, n.y);
          ctx.lineTo(n.x, n.y + r);
          ctx.lineTo(n.x - r, n.y);
          ctx.closePath();
        } else {
          ctx.arc(n.x, n.y, n.radius, 0, Math.PI * 2);
        }
        ctx.fill();

        if (isPathNode || isSel || isHov || n.historical_figure) {
          ctx.beginPath();
          ctx.arc(n.x, n.y, n.radius + (isPathNode || isSel ? 2.5 : 1.5), 0, Math.PI * 2);
          ctx.strokeStyle = isPathNode ? "#dc2626" : (isSel || isHov ? "#0f172a" : "#f59e0b");
          ctx.lineWidth = (isPathNode || isSel ? 2.2 : 1.3) / Math.max(0.8, Math.sqrt(transform.k));
          ctx.stroke();
        }
      }

      ctx.globalAlpha = 1;
      ctx.font = Math.max(9, Math.round(11 / Math.max(0.7, Math.sqrt(transform.k)))) + "px sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";

      for (i = 0; i < simNodes.length; i++) {
        var ln = simNodes[i];
        var showLbl =
          hasOwn(highlightedNodes, ln.id) ||
          selectedNodeId === ln.id ||
          (hoveredNode && hoveredNode.id === ln.id) ||
          (activeNeighbors && hasOwn(activeNeighbors, ln.id) && simNodes.length <= 120) ||
          (transform.k >= 1.5 && (ln.clip_count || 0) >= 8) ||
          (simNodes.length <= 45);
        if (!showLbl) {
          continue;
        }
        var labelText = ln.label || ln.slug;
        ctx.fillStyle = "rgba(255,255,255,0.82)";
        var tw = ctx.measureText(labelText).width;
        ctx.fillRect(ln.x - tw / 2 - 2, ln.y - ln.radius - 14, tw + 4, 12);
        ctx.fillStyle = "#0f172a";
        ctx.fillText(labelText, ln.x, ln.y - ln.radius - 3);
      }

      ctx.restore();
    }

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

    function renderInspector(nodeId) {
      if (!inspectorEl || !index) {
        return;
      }
      clearEl(inspectorEl);
      var node = nodeId ? index.nodesById[nodeId] : null;
      if (!node) {
        var emptyWrap = createEl("div", "explore-inspector__empty");
        emptyWrap.appendChild(createEl("h3", "explore-inspector__title", "Node Inspector"));
        emptyWrap.appendChild(createEl("p", "", "Click any dancer or event node to inspect their archive connections, proof clips, and cross-page links."));
        inspectorEl.appendChild(emptyWrap);
        return;
      }

      var adjPartners = (index.adjByType.partner && index.adjByType.partner[node.id]) || [];
      var partnerItems = adjPartners.slice().sort(function(a, b) {
        var wa = a.edge.weight || 0;
        var wb = b.edge.weight || 0;
        if (wb !== wa) {
          return wb - wa;
        }
        return a.neighborId < b.neighborId ? -1 : 1;
      });

      var body = createEl("div", "explore-inspector__body");
      var header = createEl("div", "explore-inspector__header");
      header.appendChild(createEl("span", "explore-badge explore-badge--" + String(node.type || "person").replace(/_/g, "-"), typeLabel(node.type)));
      if (node.historical_figure) {
        header.appendChild(createEl("span", "explore-badge explore-badge--historical", "Historical Figure"));
      }
      var titleEl = createEl("h3", "explore-inspector__title");
      if (node.url) {
        var titleLink = createEl("a", "", node.label || node.slug);
        titleLink.setAttribute("href", node.url);
        titleEl.appendChild(titleLink);
      } else {
        titleEl.textContent = node.label || node.slug;
      }
      header.appendChild(titleEl);
      body.appendChild(header);

      var dl = createEl("dl", "explore-inspector__meta");
      dl.appendChild(createEl("dt", "", "Clips"));
      dl.appendChild(createEl("dd", "", String(node.clip_count || 0)));
      if (node.type === "person") {
        dl.appendChild(createEl("dt", "", "Era"));
        dl.appendChild(createEl("dd", "", node.era || "undated"));
        if (node.min_year) {
          dl.appendChild(createEl("dt", "", "Years"));
          dl.appendChild(createEl("dd", "", String(node.min_year) + (node.max_year && node.max_year !== node.min_year ? "–" + node.max_year : "")));
        }
        dl.appendChild(createEl("dt", "", "Partners"));
        dl.appendChild(createEl("dd", "", String(node.partner_count || 0)));
        dl.appendChild(createEl("dt", "", "Events"));
        dl.appendChild(createEl("dd", "", String(node.event_count || 0) + " editions / " + String(node.event_series_count || 0) + " series"));
      } else if (node.type === "event_edition") {
        dl.appendChild(createEl("dt", "", "Year"));
        dl.appendChild(createEl("dd", "", node.year ? String(node.year) : "Unknown"));
        dl.appendChild(createEl("dt", "", "Dancers"));
        dl.appendChild(createEl("dd", "", String(node.people_count || 0)));
      } else if (node.type === "event_series") {
        dl.appendChild(createEl("dt", "", "Editions"));
        dl.appendChild(createEl("dd", "", String(node.edition_count || 0)));
      }
      body.appendChild(dl);

      if (node.type === "person") {
        var actions = createEl("div", "explore-inspector__actions");
        (function(slug) {
          var b1 = createEl("button", "explore-btn explore-btn--small", "1-hop Focus");
          b1.setAttribute("type", "button");
          b1.setAttribute("data-net-insp-focus", slug);
          b1.setAttribute("data-net-insp-hops", "1");
          b1.addEventListener("click", function() {
            state.focusSlug = slug;
            state.hops = 1;
            selectedNodeId = "person:" + slug;
            needsFit = true;
            syncControlsFromState();
            rebuildSimulation();
            syncUrl();
          });
          actions.appendChild(b1);

          var b2 = createEl("button", "explore-btn explore-btn--small", "2-hop Focus");
          b2.setAttribute("type", "button");
          b2.setAttribute("data-net-insp-focus", slug);
          b2.setAttribute("data-net-insp-hops", "2");
          b2.addEventListener("click", function() {
            state.focusSlug = slug;
            state.hops = 2;
            selectedNodeId = "person:" + slug;
            needsFit = true;
            syncControlsFromState();
            rebuildSimulation();
            syncUrl();
          });
          actions.appendChild(b2);

          var pfLink = createEl("a", "explore-btn explore-btn--small", "Find Path From Here");
          pfLink.setAttribute("href", baseUrl + "explore/pathfinder/?from=" + encodeURIComponent(slug));
          actions.appendChild(pfLink);

          var tlLink = createEl("a", "explore-btn explore-btn--small", "View on Timeline");
          tlLink.setAttribute("href", baseUrl + "explore/timeline/?pin=" + encodeURIComponent(slug) + "&compare=1");
          actions.appendChild(tlLink);
        })(node.slug);
        body.appendChild(actions);
      } else if (node.type === "event_series" && cfg.mapPublished) {
        var sActions = createEl("div", "explore-inspector__actions");
        var mapLink = createEl("a", "explore-btn explore-btn--small", "View on Map");
        mapLink.setAttribute("href", baseUrl + "explore/map/?series=" + encodeURIComponent(node.slug));
        sActions.appendChild(mapLink);
        body.appendChild(sActions);
      }

      if (partnerItems.length) {
        var pSec = createEl("div", "explore-inspector__section");
        pSec.appendChild(createEl("h4", "explore-inspector__subtitle", "Top Partners (" + partnerItems.length + ")"));
        var pUl = createEl("ul", "explore-inspector__list");
        for (var pi = 0; pi < partnerItems.length && pi < 12; pi++) {
          var pn = index.nodesById[partnerItems[pi].neighborId];
          if (!pn) {
            continue;
          }
          var pw = partnerItems[pi].edge.weight || 1;
          var pLi = createEl("li", "explore-inspector__item");
          (function(targetId, label) {
            var selBtn = createEl("button", "explore-link-btn", label);
            selBtn.setAttribute("type", "button");
            selBtn.setAttribute("data-net-insp-select", targetId);
            selBtn.addEventListener("click", function() {
              selectedNodeId = targetId;
              if (!hasOwn(simNodeMap, targetId) && index.nodesById[targetId] && index.nodesById[targetId].type === "person") {
                state.focusSlug = index.nodesById[targetId].slug;
                needsFit = true;
                rebuildSimulation();
                syncUrl();
              } else {
                renderInspector(selectedNodeId);
                requestDraw();
              }
            });
            pLi.appendChild(selBtn);
          })(pn.id, pn.label || pn.slug);
          pLi.appendChild(createEl("span", "explore-muted", " (" + pw + (pw === 1 ? " clip" : " clips") + ")"));
          pUl.appendChild(pLi);
        }
        pSec.appendChild(pUl);
        body.appendChild(pSec);
      }

      if (node.type === "person") {
        var pClips = index.clipsByPerson[node.slug] || [];
        if (pClips.length) {
          var cSec = createEl("div", "explore-inspector__section");
          cSec.appendChild(createEl("h4", "explore-inspector__subtitle", "Sample Clips (" + pClips.length + ")"));
          var cUl = createEl("ul", "explore-inspector__list");
          for (var ci = 0; ci < pClips.length && ci < 6; ci++) {
            var cl = index.clipsById[pClips[ci]];
            if (!cl) {
              continue;
            }
            var cLi = createEl("li", "explore-inspector__item");
            if (cl.url) {
              var clLink = createEl("a", "", cl.title || cl.id);
              clLink.setAttribute("href", cl.url);
              cLi.appendChild(clLink);
            } else {
              cLi.appendChild(createEl("span", "", cl.title || cl.id));
            }
            if (cl.year) {
              cLi.appendChild(createEl("span", "explore-muted", " (" + cl.year + ")"));
            }
            cUl.appendChild(cLi);
          }
          cSec.appendChild(cUl);
          body.appendChild(cSec);
        }
      }

      inspectorEl.appendChild(body);
    }

    function rebuildSimulation() {
      if (!index) {
        return;
      }
      var sub = computeNetworkSubgraph(index, state);
      highlightedNodes = {};
      for (var hi = 0; hi < sub.highlightedPathNodeIds.length; hi++) {
        highlightedNodes[sub.highlightedPathNodeIds[hi]] = true;
      }
      highlightedEdges = {};
      for (var hei = 0; hei < sub.highlightedPathEdgeKeys.length; hei++) {
        highlightedEdges[sub.highlightedPathEdgeKeys[hei]] = true;
      }

      var prevPos = {};
      var i;
      for (i = 0; i < simNodes.length; i++) {
        prevPos[simNodes[i].id] = { x: simNodes[i].x, y: simNodes[i].y };
      }

      simNodes = [];
      simNodeMap = {};
      var count = sub.nodes.length || 1;
      var golden = 2.399963229728653;
      for (i = 0; i < sub.nodes.length; i++) {
        var orig = sub.nodes[i];
        var old = prevPos[orig.id];
        var angle = i * golden;
        var rad = 18 * Math.sqrt(i + 1);
        var sn = {
          id: orig.id,
          slug: orig.slug,
          type: orig.type,
          label: orig.label,
          url: orig.url,
          era: orig.era,
          clip_count: orig.clip_count,
          partner_count: orig.partner_count,
          historical_figure: orig.historical_figure,
          radius: computeNodeRadius(orig),
          x: old ? old.x : Math.cos(angle) * rad,
          y: old ? old.y : Math.sin(angle) * rad
        };
        simNodes.push(sn);
        simNodeMap[sn.id] = sn;
      }

      neighborMap = {};
      simEdges = [];
      for (i = 0; i < sub.edges.length; i++) {
        var oe = sub.edges[i];
        if (!hasOwn(simNodeMap, oe.source) || !hasOwn(simNodeMap, oe.target)) {
          continue;
        }
        if (!hasOwn(neighborMap, oe.source)) { neighborMap[oe.source] = {}; }
        if (!hasOwn(neighborMap, oe.target)) { neighborMap[oe.target] = {}; }
        neighborMap[oe.source][oe.target] = true;
        neighborMap[oe.target][oe.source] = true;
        simEdges.push({
          source: oe.source,
          target: oe.target,
          type: oe.type,
          weight: oe.weight || 1,
          _edgeKey: Core.edgeKey(oe)
        });
      }

      if (statsEl) {
        var peopleCnt = 0;
        for (i = 0; i < simNodes.length; i++) {
          if (simNodes[i].type === "person") {
            peopleCnt++;
          }
        }
        statsEl.textContent = simNodes.length + " nodes (" + peopleCnt + " dancers) · " + simEdges.length + " edges";
      }

      renderInspector(selectedNodeId);

      if (sim && typeof sim.stop === "function") {
        sim.stop();
      }
      if (win && win.d3 && typeof win.d3.forceSimulation === "function") {
        var d3 = win.d3;
        var chargeStrength = simNodes.length > 300 ? -65 : (simNodes.length > 80 ? -110 : -180);
        sim = d3.forceSimulation(simNodes)
          .force("link", d3.forceLink(simEdges).id(function(d) { return d.id; }).distance(function(e) {
            return e.type === "partner" ? Math.max(28, 64 - Math.min(30, (e.weight || 1) * 4)) : 70;
          }))
          .force("charge", d3.forceManyBody().strength(chargeStrength))
          .force("center", d3.forceCenter(0, 0))
          .force("collide", d3.forceCollide().radius(function(d) { return d.radius + 3; }));

        var preTicks = simNodes.length > 250 ? 60 : 90;
        sim.stop();
        for (i = 0; i < preTicks; i++) {
          sim.tick();
        }
        if (needsFit) {
          fitViewToNodes();
          needsFit = false;
        }
        sim.on("tick", function() {
          requestDraw();
        });
        sim.alpha(0.25).restart();
      } else {
        if (needsFit) {
          fitViewToNodes();
          needsFit = false;
        }
      }

      requestDraw();
    }

    function updateTooltip(node, clientX, clientY) {
      if (!tooltipEl || !stageEl) {
        return;
      }
      if (!node) {
        tooltipEl.hidden = true;
        return;
      }
      var rect = stageEl.getBoundingClientRect ? stageEl.getBoundingClientRect() : { left: 0, top: 0, width: stageSize.width };
      var left = Math.max(12, Math.min((rect.width || 600) - 210, clientX - rect.left + 12));
      var top = Math.max(12, clientY - rect.top - 10);
      clearEl(tooltipEl);
      tooltipEl.appendChild(createEl("strong", "", node.label || node.slug));
      tooltipEl.appendChild(createEl(
        "div",
        "",
        typeLabel(node.type) +
        (node.era ? " · " + node.era : "") +
        " · " + String(node.clip_count || 0) + " clips"
      ));
      if (tooltipEl.style) {
        tooltipEl.style.left = Math.round(left) + "px";
        tooltipEl.style.top = Math.round(top) + "px";
      }
      tooltipEl.hidden = false;
    }

    function getCanvasPoint(evt) {
      var rect = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : { left: 0, top: 0 };
      return {
        x: (evt.clientX || 0) - rect.left,
        y: (evt.clientY || 0) - rect.top
      };
    }

    if (canvas && canvas.addEventListener) {
      canvas.addEventListener("pointerdown", function(evt) {
        var pt = getCanvasPoint(evt);
        var w = screenToWorld(transform, pt.x, pt.y);
        var hit = hitTestNode(simNodes, w.x, w.y, 5 / Math.max(0.5, transform.k));
        pointerMoved = false;
        panStart = { x: evt.clientX || 0, y: evt.clientY || 0 };
        if (hit) {
          dragNode = hit;
          dragNode.fx = hit.x;
          dragNode.fy = hit.y;
          if (sim) {
            sim.alphaTarget(0.2).restart();
          }
        } else {
          isPanning = true;
        }
      });

      canvas.addEventListener("pointermove", function(evt) {
        var pt = getCanvasPoint(evt);
        if (dragNode) {
          pointerMoved = true;
          var wDrag = screenToWorld(transform, pt.x, pt.y);
          dragNode.fx = wDrag.x;
          dragNode.fy = wDrag.y;
          requestDraw();
          return;
        }
        if (isPanning) {
          var dx = (evt.clientX || 0) - panStart.x;
          var dy = (evt.clientY || 0) - panStart.y;
          if (Math.abs(dx) > 2 || Math.abs(dy) > 2) {
            pointerMoved = true;
          }
          panStart = { x: evt.clientX || 0, y: evt.clientY || 0 };
          transform.x += dx;
          transform.y += dy;
          requestDraw();
          return;
        }
        var w = screenToWorld(transform, pt.x, pt.y);
        var hit = hitTestNode(simNodes, w.x, w.y, 5 / Math.max(0.5, transform.k));
        if (hit !== hoveredNode) {
          hoveredNode = hit;
          requestDraw();
        }
        updateTooltip(hit, evt.clientX || 0, evt.clientY || 0);
      });

      canvas.addEventListener("pointerup", function(evt) {
        if (dragNode) {
          if (!pointerMoved) {
            selectedNodeId = dragNode.id;
            renderInspector(selectedNodeId);
          }
          dragNode.fx = null;
          dragNode.fy = null;
          dragNode = null;
          if (sim) {
            sim.alphaTarget(0);
          }
          requestDraw();
        } else if (isPanning) {
          if (!pointerMoved) {
            var pt = getCanvasPoint(evt);
            var w = screenToWorld(transform, pt.x, pt.y);
            var hit = hitTestNode(simNodes, w.x, w.y, 5 / Math.max(0.5, transform.k));
            selectedNodeId = hit ? hit.id : null;
            renderInspector(selectedNodeId);
            requestDraw();
          }
          isPanning = false;
        }
      });

      canvas.addEventListener("pointerleave", function() {
        hoveredNode = null;
        isPanning = false;
        if (dragNode) {
          dragNode.fx = null;
          dragNode.fy = null;
          dragNode = null;
          if (sim) {
            sim.alphaTarget(0);
          }
        }
        updateTooltip(null, 0, 0);
        requestDraw();
      });

      canvas.addEventListener("wheel", function(evt) {
        if (evt.preventDefault) {
          evt.preventDefault();
        }
        var pt = getCanvasPoint(evt);
        var factor = (evt.deltaY || 0) < 0 ? 1.15 : 1 / 1.15;
        var nextK = Math.max(0.18, Math.min(6, transform.k * factor));
        var wBefore = screenToWorld(transform, pt.x, pt.y);
        transform.k = nextK;
        transform.x = pt.x - wBefore.x * nextK;
        transform.y = pt.y - wBefore.y * nextK;
        requestDraw();
      }, { passive: false });
    }

    function zoomBy(factor) {
      var cx = stageSize.width / 2;
      var cy = stageSize.height / 2;
      var w = screenToWorld(transform, cx, cy);
      var nextK = Math.max(0.18, Math.min(6, transform.k * factor));
      transform.k = nextK;
      transform.x = cx - w.x * nextK;
      transform.y = cy - w.y * nextK;
      requestDraw();
    }

    if (zoomInBtn) {
      zoomInBtn.addEventListener("click", function() { zoomBy(1.25); });
    }
    if (zoomOutBtn) {
      zoomOutBtn.addEventListener("click", function() { zoomBy(0.8); });
    }
    if (zoomFitBtn) {
      zoomFitBtn.addEventListener("click", function() {
        fitViewToNodes();
        requestDraw();
      });
    }

    if (seriesSelect) {
      seriesSelect.addEventListener("change", function() {
        state.series = seriesSelect.value || "";
        needsFit = true;
        rebuildSimulation();
        syncUrl();
      });
    }
    if (eraSelect) {
      eraSelect.addEventListener("change", function() {
        state.era = eraSelect.value || "all";
        needsFit = true;
        rebuildSimulation();
        syncUrl();
      });
    }
    if (clipTypeSelect) {
      clipTypeSelect.addEventListener("change", function() {
        state.clipType = clipTypeSelect.value || "";
        needsFit = true;
        rebuildSimulation();
        syncUrl();
      });
    }
    if (minWeightInput) {
      minWeightInput.addEventListener("input", function() {
        state.minWeight = Math.max(1, parseInt(minWeightInput.value, 10) || 1);
        if (minWeightVal) {
          minWeightVal.textContent = String(state.minWeight);
        }
        rebuildSimulation();
        syncUrl();
      });
    }
    if (histOnlyCheck) {
      histOnlyCheck.addEventListener("change", function() {
        state.historicalOnly = Boolean(histOnlyCheck.checked);
        needsFit = true;
        rebuildSimulation();
        syncUrl();
      });
    }
    if (showClustersCheck) {
      showClustersCheck.addEventListener("change", function() {
        state.showClusters = Boolean(showClustersCheck.checked);
        needsFit = true;
        rebuildSimulation();
        syncUrl();
      });
    }
    if (showSeriesCheck) {
      showSeriesCheck.addEventListener("change", function() {
        state.showSeriesNodes = Boolean(showSeriesCheck.checked);
        needsFit = true;
        rebuildSimulation();
        syncUrl();
      });
    }
    if (showSparseCheck) {
      showSparseCheck.addEventListener("change", function() {
        state.showSparseNodes = Boolean(showSparseCheck.checked);
        needsFit = true;
        rebuildSimulation();
        syncUrl();
      });
    }
    if (hop1Btn) {
      hop1Btn.addEventListener("click", function() {
        if (!selectedNodeId && !state.focusSlug) {
          return;
        }
        var targetNode = selectedNodeId ? index.nodesById[selectedNodeId] : null;
        if (targetNode && targetNode.type === "person") {
          state.focusSlug = targetNode.slug;
        }
        state.hops = 1;
        needsFit = true;
        syncControlsFromState();
        rebuildSimulation();
        syncUrl();
      });
    }
    if (hop2Btn) {
      hop2Btn.addEventListener("click", function() {
        if (!selectedNodeId && !state.focusSlug) {
          return;
        }
        var targetNode = selectedNodeId ? index.nodesById[selectedNodeId] : null;
        if (targetNode && targetNode.type === "person") {
          state.focusSlug = targetNode.slug;
        }
        state.hops = 2;
        needsFit = true;
        syncControlsFromState();
        rebuildSimulation();
        syncUrl();
      });
    }
    if (resetBtn) {
      resetBtn.addEventListener("click", function() {
        state = {
          focusSlug: null,
          hops: 1,
          pathTokens: [],
          viaTokens: [],
          pathMode: "partner",
          era: "all",
          series: "",
          clipType: "",
          minWeight: 1,
          historicalOnly: false,
          showClusters: false,
          showSeriesNodes: false,
          showSparseNodes: false
        };
        selectedNodeId = null;
        if (searchInput) {
          searchInput.value = "";
        }
        if (searchList) {
          searchList.hidden = true;
        }
        needsFit = true;
        syncControlsFromState();
        rebuildSimulation();
        syncUrl();
      });
    }

    function selectSearchPerson(personNode) {
      if (!personNode) {
        return;
      }
      if (searchInput) {
        searchInput.value = personNode.label || personNode.slug;
      }
      if (searchList) {
        searchList.hidden = true;
      }
      selectedNodeId = personNode.id;
      if (!hasOwn(simNodeMap, personNode.id)) {
        state.focusSlug = personNode.slug;
        needsFit = true;
        syncControlsFromState();
        rebuildSimulation();
        syncUrl();
      } else {
        var sn = simNodeMap[personNode.id];
        transform = {
          x: stageSize.width / 2 - sn.x * Math.max(1.2, transform.k),
          y: stageSize.height / 2 - sn.y * Math.max(1.2, transform.k),
          k: Math.max(1.2, transform.k)
        };
        renderInspector(selectedNodeId);
        requestDraw();
      }
    }

    if (searchInput && searchList) {
      searchInput.addEventListener("input", function() {
        if (!index) {
          return;
        }
        var results = Core.searchPeople(index, searchInput.value, 10);
        while (searchList.firstChild) {
          searchList.removeChild(searchList.firstChild);
        }
        if (!results.length) {
          searchList.hidden = true;
          return;
        }
        for (var ri = 0; ri < results.length; ri++) {
          (function(p) {
            var btn = doc.createElement("button");
            btn.setAttribute("type", "button");
            btn.className = "explore-typeahead__item";
            btn.textContent = p.label + " (" + (p.clip_count || 0) + " clips)";
            btn.addEventListener("click", function() {
              selectSearchPerson(p);
            });
            searchList.appendChild(btn);
          })(results[ri]);
        }
        searchList.hidden = false;
      });
    }

    if (win && win.addEventListener) {
      win.addEventListener("resize", function() {
        measureStage();
        requestDraw();
      });
    }

    function applyIndex(loadedIndex) {
      index = loadedIndex;
      setStatus("", false);
      populateFilterSelects();
      measureStage();
      rebuildSimulation();
    }

    setStatus("Loading archive graph…", false);
    if (opts && opts.index) {
      applyIndex(opts.index);
    } else {
      Core.loadGraphIndex(cfg).then(function(loadedIndex) {
        applyIndex(loadedIndex);
      }).catch(function(err) {
        setStatus("Unable to load archive graph: " + (err && err.message ? err.message : String(err)), true);
      });
    }

    return {
      getState: function() { return state; },
      rebuild: rebuildSimulation,
      applyIndex: applyIndex
    };
  }

  global.LindyExploreNetwork = {
    computeNetworkSubgraph: computeNetworkSubgraph,
    screenToWorld: screenToWorld,
    worldToScreen: worldToScreen,
    hitTestNode: hitTestNode,
    computeNodeRadius: computeNodeRadius,
    initExploreNetwork: initExploreNetwork
  };

  if (typeof document !== "undefined") {
    initExploreNetwork({ document: document, window: global });
  }
})(typeof window !== "undefined" ? window : globalThis);
