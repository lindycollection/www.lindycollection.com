(function(global) {
  "use strict";

  var hasOwn = function(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  };

  var SPARSE_TYPES = ["band", "song", "jazz", "routine", "aerial"];
  var SPARSE_EDGE_TYPES = ["band_member", "performed_song", "jazz_clip", "routine_clip", "aerial_clip"];

  function safeDecode(raw) {
    var s = String(raw || "").replace(/\+/g, " ");
    try {
      return decodeURIComponent(s);
    } catch (e) {
      return s;
    }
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
      var k = safeDecode(rawK);
      var v = safeDecode(rawV);
      if (k && v !== "") {
        out[k] = v;
      }
    }
    return out;
  }

  function buildQuery(search, updates) {
    var clean = String(search || "").replace(/^\?/, "");
    var parts = clean ? clean.split("&") : [];
    var kept = [];
    var upd = updates || {};
    for (var i = 0; i < parts.length; i++) {
      if (!parts[i]) {
        continue;
      }
      var eq = parts[i].indexOf("=");
      var rawK = eq === -1 ? parts[i] : parts[i].slice(0, eq);
      var k = safeDecode(rawK);
      if (!hasOwn(upd, k)) {
        kept.push(parts[i]);
      }
    }
    for (var uk in upd) {
      if (!hasOwn(upd, uk)) {
        continue;
      }
      var val = upd[uk];
      if (val !== "" && val !== null && val !== undefined && val !== false) {
        kept.push(encodeURIComponent(uk) + "=" + encodeURIComponent(String(val)));
      }
    }
    return kept.length ? "?" + kept.join("&") : "";
  }

  function escapeHtml(str) {
    return String(str === null || str === undefined ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function foldText(str) {
    var s = String(str === null || str === undefined ? "" : str);
    if (typeof s.normalize === "function") {
      s = s.normalize("NFKD").replace(/[\u0300-\u036f]/g, "");
    }
    return s.toLowerCase();
  }

  function toFiniteYear(val) {
    if (val === null || val === undefined || val === "" || typeof val === "boolean") {
      return null;
    }
    var n = Number(val);
    return Number.isFinite(n) ? n : null;
  }

  function classifyEra(yearOrMin, maxYear) {
    var y1 = toFiniteYear(yearOrMin);
    var y2 = toFiniteYear(maxYear);
    var y = null;
    if (y1 !== null && y2 !== null) {
      y = (y1 + y2) / 2;
    } else if (y1 !== null) {
      y = y1;
    } else if (y2 !== null) {
      y = y2;
    }
    if (y === null) {
      return "undated";
    }
    if (y <= 1989) {
      return "vintage";
    }
    if (y <= 2009) {
      return "revival";
    }
    return "modern";
  }

  function clipMatchesFilters(clip, filters) {
    if (!clip) {
      return false;
    }
    var f = filters || {};
    var era = f.era || "all";
    if (era && era !== "all") {
      var y = toFiniteYear(clip.year);
      if (y === null) {
        if (era !== "undated") {
          return false;
        }
      } else {
        if (era === "vintage" && !(y <= 1989)) {
          return false;
        }
        if (era === "revival" && !(y >= 1990 && y <= 2009)) {
          return false;
        }
        if (era === "modern" && !(y >= 2010)) {
          return false;
        }
        if (era === "undated") {
          return false;
        }
      }
    }
    if (f.series) {
      var es = clip.event_series;
      if (!Array.isArray(es) || es.indexOf(f.series) === -1) {
        return false;
      }
    }
    if (f.clipType) {
      var ct = clip.clip_type || "other";
      if (ct !== f.clipType) {
        return false;
      }
    }
    return true;
  }

  function matchesEraPreset(personNode, eraPreset, clipsById) {
    if (!eraPreset || eraPreset === "all") {
      return true;
    }
    if (!personNode) {
      return false;
    }
    if (personNode.era === eraPreset) {
      return true;
    }
    if (Array.isArray(personNode.years)) {
      for (var i = 0; i < personNode.years.length; i++) {
        if (classifyEra(personNode.years[i]) === eraPreset) {
          return true;
        }
      }
    }
    if (clipsById) {
      if (Array.isArray(personNode.clip_ids)) {
        for (var j = 0; j < personNode.clip_ids.length; j++) {
          var c = clipsById[personNode.clip_ids[j]];
          if (c && toFiniteYear(c.year) !== null && classifyEra(c.year) === eraPreset) {
            return true;
          }
        }
      } else if (!Array.isArray(personNode.years)) {
        for (var cid in clipsById) {
          if (!hasOwn(clipsById, cid)) {
            continue;
          }
          var cl = clipsById[cid];
          if (cl && Array.isArray(cl.people) && cl.people.indexOf(personNode.slug) !== -1) {
            if (toFiniteYear(cl.year) !== null && classifyEra(cl.year) === eraPreset) {
              return true;
            }
          }
        }
      }
    }
    return false;
  }

  function edgeKey(edge) {
    if (!edge) {
      return "";
    }
    if (edge.type === "partner") {
      return edge.source < edge.target
        ? "partner|" + edge.source + "|" + edge.target
        : "partner|" + edge.target + "|" + edge.source;
    }
    return edge.type + "|" + edge.source + "|" + edge.target;
  }

  function buildGraphIndex(rawGraph) {
    var g = rawGraph || {};
    var nodes = Array.isArray(g.nodes) ? g.nodes.slice() : [];
    var edges = Array.isArray(g.edges) ? g.edges.slice() : [];
    var rawClips = g.clips && typeof g.clips === "object" ? g.clips : {};

    var nodesById = {};
    var peopleBySlug = {};
    var peopleList = [];
    var seriesBySlug = {};
    var editionsBySlug = {};
    var edgesByType = {};
    var adjByType = {};
    var clipsById = {};
    var clipsByPerson = {};
    var clipsByEdition = {};
    var clipsBySeries = {};
    var partnerEdgeByPair = {};
    var eventAttendanceEdgeByPair = {};
    var clipTypeSet = {};

    var i;
    for (i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n || !n.id) {
        continue;
      }
      nodesById[n.id] = n;
      if (n.type === "person") {
        peopleBySlug[n.slug] = n;
        peopleList.push(n);
        if (Array.isArray(n.clip_types)) {
          for (var cti = 0; cti < n.clip_types.length; cti++) {
            clipTypeSet[n.clip_types[cti]] = true;
          }
        }
      } else if (n.type === "event_series") {
        seriesBySlug[n.slug] = n;
      } else if (n.type === "event_edition") {
        editionsBySlug[n.slug] = n;
      }
    }

    var clipKeys = Object.keys(rawClips).sort();
    for (i = 0; i < clipKeys.length; i++) {
      var cid = clipKeys[i];
      var clip = rawClips[cid];
      if (!clip) {
        continue;
      }
      clipsById[cid] = clip;
      clipTypeSet[clip.clip_type || "other"] = true;
      var cp = clip.people || [];
      for (var pi = 0; pi < cp.length; pi++) {
        var ps = cp[pi];
        if (!hasOwn(clipsByPerson, ps)) {
          clipsByPerson[ps] = [];
        }
        clipsByPerson[ps].push(cid);
      }
      var ce = clip.event_edition || [];
      for (var ei = 0; ei < ce.length; ei++) {
        var eslug = ce[ei];
        if (!hasOwn(clipsByEdition, eslug)) {
          clipsByEdition[eslug] = [];
        }
        clipsByEdition[eslug].push(cid);
      }
      var cs = clip.event_series || [];
      for (var si = 0; si < cs.length; si++) {
        var sslug = cs[si];
        if (!hasOwn(clipsBySeries, sslug)) {
          clipsBySeries[sslug] = [];
        }
        clipsBySeries[sslug].push(cid);
      }
    }

    for (i = 0; i < edges.length; i++) {
      var e = edges[i];
      if (!e || !e.type || !e.source || !e.target) {
        continue;
      }
      if (!hasOwn(edgesByType, e.type)) {
        edgesByType[e.type] = [];
        adjByType[e.type] = {};
      }
      edgesByType[e.type].push(e);

      if (!hasOwn(adjByType[e.type], e.source)) {
        adjByType[e.type][e.source] = [];
      }
      adjByType[e.type][e.source].push({ edge: e, neighborId: e.target });

      if (e.source !== e.target) {
        if (!hasOwn(adjByType[e.type], e.target)) {
          adjByType[e.type][e.target] = [];
        }
        adjByType[e.type][e.target].push({ edge: e, neighborId: e.source });
      }

      if (e.type === "partner") {
        var pk = e.source < e.target ? e.source + "|" + e.target : e.target + "|" + e.source;
        partnerEdgeByPair[pk] = e;
      } else if (e.type === "event_attendance") {
        eventAttendanceEdgeByPair[e.source + "|" + e.target] = e;
        eventAttendanceEdgeByPair[e.target + "|" + e.source] = e;
      }
    }

    var allClipTypes = Object.keys(clipTypeSet).sort();
    var allSeries = Object.keys(seriesBySlug).map(function(slug) {
      return seriesBySlug[slug];
    }).sort(function(a, b) {
      var al = foldText(a.label || a.slug);
      var bl = foldText(b.label || b.slug);
      if (al < bl) {
        return -1;
      }
      if (al > bl) {
        return 1;
      }
      return a.slug < b.slug ? -1 : a.slug > b.slug ? 1 : 0;
    });

    return {
      meta: g.meta || {},
      nodes: nodes,
      edges: edges,
      clips: rawClips,
      nodesById: nodesById,
      peopleBySlug: peopleBySlug,
      peopleList: peopleList,
      seriesBySlug: seriesBySlug,
      editionsBySlug: editionsBySlug,
      edgesByType: edgesByType,
      adjByType: adjByType,
      clipsById: clipsById,
      clipsByPerson: clipsByPerson,
      clipsByEdition: clipsByEdition,
      clipsBySeries: clipsBySeries,
      partnerEdgeByPair: partnerEdgeByPair,
      eventAttendanceEdgeByPair: eventAttendanceEdgeByPair,
      allClipTypes: allClipTypes,
      allSeries: allSeries
    };
  }

  function countEdgeMatchingClips(index, edge, filters, outClipSet) {
    var f = filters || {};
    var hasClipFilter = (f.era && f.era !== "all") || Boolean(f.series) || Boolean(f.clipType);
    var clips = edge && Array.isArray(edge.clips) ? edge.clips : null;
    if (!hasClipFilter) {
      if (!clips || clips.length === 0) {
        return (edge && edge.weight) || 1;
      }
      if (outClipSet) {
        for (var j = 0; j < clips.length; j++) {
          outClipSet[clips[j]] = true;
        }
      }
      return clips.length;
    }
    if (!clips || !clips.length) {
      return 0;
    }
    var count = 0;
    for (var i = 0; i < clips.length; i++) {
      var cid = clips[i];
      var cl = index.clipsById[cid];
      if (cl && clipMatchesFilters(cl, f)) {
        count++;
        if (outClipSet) {
          outClipSet[cid] = true;
        }
      }
    }
    return count;
  }

  function personHasMatchingClip(index, personNode, filters) {
    var f = filters || {};
    var hasClipFilter = (f.era && f.era !== "all") || Boolean(f.series) || Boolean(f.clipType);
    if (!hasClipFilter) {
      return true;
    }
    var pClips = index.clipsByPerson[personNode.slug];
    if (Array.isArray(pClips)) {
      for (var i = 0; i < pClips.length; i++) {
        var cl = index.clipsById[pClips[i]];
        if (cl && clipMatchesFilters(cl, f)) {
          return true;
        }
      }
      return false;
    }
    if (Object.keys(index.clipsById).length === 0) {
      if (f.series && (!Array.isArray(personNode.event_series) || personNode.event_series.indexOf(f.series) === -1)) {
        return false;
      }
      if (f.clipType && (!Array.isArray(personNode.clip_types) || personNode.clip_types.indexOf(f.clipType) === -1)) {
        return false;
      }
      if (f.era && f.era !== "all" && !matchesEraPreset(personNode, f.era, null)) {
        return false;
      }
      return true;
    }
    return false;
  }

  function filterPartnerGraph(index, filters) {
    var f = filters || {};
    var lccOnly = Boolean(f.lccOnly);
    var includeIsolated = Boolean(f.includeIsolated);
    var historicalOnly = Boolean(f.historicalOnly);
    var era = f.era || "all";
    var minWeight = Math.max(1, parseInt(f.minWeight, 10) || 1);
    var hasClipFilter = (era !== "all") || Boolean(f.series) || Boolean(f.clipType);

    var nodes = [];
    var nodeSet = {};
    var clipSet = {};
    var i;

    for (i = 0; i < index.peopleList.length; i++) {
      var p = index.peopleList[i];
      if (lccOnly && !p.lcc) {
        continue;
      }
      if (!lccOnly && !includeIsolated && !historicalOnly && !hasClipFilter && (p.partner_count || 0) <= 0) {
        continue;
      }
      if (historicalOnly && !p.historical_figure) {
        continue;
      }
      if (era !== "all" && !matchesEraPreset(p, era, index.clipsById)) {
        continue;
      }
      if (hasClipFilter && !personHasMatchingClip(index, p, f)) {
        continue;
      }
      nodes.push(p);
      nodeSet[p.id] = true;
    }

    var partnerEdges = index.edgesByType.partner || [];
    var edges = [];
    for (i = 0; i < partnerEdges.length; i++) {
      var e = partnerEdges[i];
      if (!hasOwn(nodeSet, e.source) || !hasOwn(nodeSet, e.target)) {
        continue;
      }
      var tmpSet = {};
      var cnt = countEdgeMatchingClips(index, e, f, tmpSet);
      if (cnt >= minWeight) {
        edges.push(e);
        for (var cid in tmpSet) {
          if (hasOwn(tmpSet, cid)) {
            clipSet[cid] = true;
          }
        }
      }
    }

    if (hasClipFilter) {
      for (i = 0; i < nodes.length; i++) {
        var pc = index.clipsByPerson[nodes[i].slug] || [];
        for (var j = 0; j < pc.length; j++) {
          var cl = index.clipsById[pc[j]];
          if (cl && clipMatchesFilters(cl, f)) {
            clipSet[pc[j]] = true;
          }
        }
      }
    }

    return {
      nodes: nodes,
      edges: edges,
      nodeSet: nodeSet,
      clipIds: Object.keys(clipSet).sort()
    };
  }

  function getEgoSubgraph(index, centerNodeId, hops, allowedEdgeTypes, filters) {
    var centerId = centerNodeId;
    if (!hasOwn(index.nodesById, centerId) && hasOwn(index.peopleBySlug, centerId)) {
      centerId = index.peopleBySlug[centerId].id;
    }
    if (!hasOwn(index.nodesById, centerId)) {
      return { nodes: [], edges: [], distances: {} };
    }

    var maxHops = Math.max(1, parseInt(hops, 10) || 1);
    var edgeTypes = Array.isArray(allowedEdgeTypes) && allowedEdgeTypes.length
      ? allowedEdgeTypes.slice()
      : ["partner"];
    var f = filters || {};
    var minWeight = Math.max(1, parseInt(f.minWeight, 10) || 1);
    var era = f.era || "all";
    var hasClipFilter = (era !== "all") || Boolean(f.series) || Boolean(f.clipType);

    function edgePasses(edge) {
      var cnt = countEdgeMatchingClips(index, edge, f, null);
      if (edge.type === "partner") {
        return cnt >= minWeight;
      }
      return cnt >= 1;
    }

    function neighborPasses(node) {
      if (!node) {
        return false;
      }
      if (node.type === "person") {
        if (f.historicalOnly && !node.historical_figure) {
          return false;
        }
        if (era !== "all" && !matchesEraPreset(node, era, index.clipsById)) {
          return false;
        }
        if (hasClipFilter && !personHasMatchingClip(index, node, f)) {
          return false;
        }
      } else if (node.type === "event_series") {
        if (f.series && node.slug !== f.series) {
          return false;
        }
      }
      return true;
    }

    var distances = {};
    distances[centerId] = 0;
    var queue = [centerId];
    var head = 0;

    while (head < queue.length) {
      var u = queue[head++];
      var d = distances[u];
      if (d >= maxHops) {
        continue;
      }
      for (var ti = 0; ti < edgeTypes.length; ti++) {
        var et = edgeTypes[ti];
        var adjMap = index.adjByType[et];
        var adjList = adjMap && adjMap[u] ? adjMap[u] : [];
        for (var ai = 0; ai < adjList.length; ai++) {
          var item = adjList[ai];
          if (!edgePasses(item.edge)) {
            continue;
          }
          var nb = index.nodesById[item.neighborId];
          if (!nb || !neighborPasses(nb)) {
            continue;
          }
          if (!hasOwn(distances, item.neighborId)) {
            distances[item.neighborId] = d + 1;
            queue.push(item.neighborId);
          }
        }
      }
    }

    var nodes = [];
    for (var nid in distances) {
      if (hasOwn(distances, nid) && index.nodesById[nid]) {
        nodes.push(index.nodesById[nid]);
      }
    }
    nodes.sort(function(a, b) {
      var da = distances[a.id];
      var db = distances[b.id];
      if (da !== db) {
        return da - db;
      }
      return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });

    var edges = [];
    var seenEdgeKeys = {};
    for (var eti = 0; eti < edgeTypes.length; eti++) {
      var list = index.edgesByType[edgeTypes[eti]] || [];
      for (var ei = 0; ei < list.length; ei++) {
        var edge = list[ei];
        if (!hasOwn(distances, edge.source) || !hasOwn(distances, edge.target)) {
          continue;
        }
        if (!edgePasses(edge)) {
          continue;
        }
        var ek = edgeKey(edge);
        if (!hasOwn(seenEdgeKeys, ek)) {
          seenEdgeKeys[ek] = true;
          edges.push(edge);
        }
      }
    }

    return {
      nodes: nodes,
      edges: edges,
      distances: distances
    };
  }

  function buildProofClips(index, clipIds, sideLookup) {
    var unique = {};
    var out = [];
    for (var i = 0; i < clipIds.length; i++) {
      var cid = clipIds[i];
      if (!cid || hasOwn(unique, cid)) {
        continue;
      }
      unique[cid] = true;
      var c = index.clipsById[cid];
      var item = {
        id: cid,
        title: c && c.title ? c.title : cid,
        url: c && c.url ? c.url : "",
        year: c ? toFiniteYear(c.year) : null,
        clip_type: c && c.clip_type ? c.clip_type : "other",
        people: c && Array.isArray(c.people) ? c.people.slice() : []
      };
      if (sideLookup && hasOwn(sideLookup, cid)) {
        item.side = sideLookup[cid];
      }
      out.push(item);
    }
    out.sort(function(a, b) {
      var ay = a.year !== null ? a.year : 999999;
      var by = b.year !== null ? b.year : 999999;
      if (ay !== by) {
        return ay - by;
      }
      return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });
    return out;
  }

  function minFiniteYear(years) {
    var best = null;
    if (!Array.isArray(years)) {
      return null;
    }
    for (var i = 0; i < years.length; i++) {
      var y = toFiniteYear(years[i]);
      if (y !== null && (best === null || y < best)) {
        best = y;
      }
    }
    return best;
  }

  function compareStepTieBreak(a, b) {
    var ta = a.viaType === "partner" ? 0 : 1;
    var tb = b.viaType === "partner" ? 0 : 1;
    if (ta !== tb) {
      return ta - tb;
    }
    if (a.weight !== b.weight) {
      return b.weight - a.weight;
    }
    if (a.totalWeight !== b.totalWeight) {
      return b.totalWeight - a.totalWeight;
    }
    var ya = a.earliestYear !== null ? a.earliestYear : 999999;
    var yb = b.earliestYear !== null ? b.earliestYear : 999999;
    if (ya !== yb) {
      return ya - yb;
    }
    if (a.to !== b.to) {
      return a.to < b.to ? -1 : 1;
    }
    if (a.viaId !== b.viaId) {
      return a.viaId < b.viaId ? -1 : 1;
    }
    return 0;
  }

  function countEventSteps(steps) {
    var cnt = 0;
    for (var i = 0; i < steps.length; i++) {
      if (steps[i].viaType !== "partner") {
        cnt++;
      }
    }
    return cnt;
  }

  function compareCandidatePaths(pathA, pathB) {
    var ea = countEventSteps(pathA);
    var eb = countEventSteps(pathB);
    if (ea !== eb) {
      return ea - eb;
    }
    for (var i = 0; i < pathA.length && i < pathB.length; i++) {
      var cmp = compareStepTieBreak(pathA[i], pathB[i]);
      if (cmp !== 0) {
        return cmp;
      }
    }
    return 0;
  }

  function stripPublicStep(step) {
    return {
      from: step.from,
      to: step.to,
      viaType: step.viaType,
      viaId: step.viaId,
      viaLabel: step.viaLabel,
      viaUrl: step.viaUrl,
      proofClips: step.proofClips,
      weight: step.weight,
      earliestYear: step.earliestYear
    };
  }

  function findShortestPath(index, fromSlug, toSlug, mode) {
    var resolvedMode = mode === "event" ? "event" : "partner";
    var from = String(fromSlug || "").replace(/^person:/, "");
    var to = String(toSlug || "").replace(/^person:/, "");
    var fromNode = index.peopleBySlug[from];
    var toNode = index.peopleBySlug[to];

    if (!fromNode || !toNode) {
      return {
        found: false,
        mode: resolvedMode,
        hops: -1,
        pathNodeIds: [],
        pathPersonSlugs: [],
        steps: []
      };
    }

    if (from === to) {
      return {
        found: true,
        mode: resolvedMode,
        hops: 0,
        pathNodeIds: [fromNode.id],
        pathPersonSlugs: [from],
        steps: []
      };
    }

    function makePartnerStep(uSlug, vSlug, edge) {
      var clipIds = Array.isArray(edge.clips) ? edge.clips : [];
      var w = typeof edge.weight === "number" ? edge.weight : clipIds.length || 1;
      var ey = minFiniteYear(edge.years);
      var proofClips = buildProofClips(index, clipIds, null);
      if (ey === null && proofClips.length && proofClips[0].year !== null) {
        ey = proofClips[0].year;
      }
      return {
        from: uSlug,
        to: vSlug,
        viaType: "partner",
        viaId: "partner",
        viaLabel: "Dance Partners",
        viaUrl: proofClips.length === 1 && proofClips[0].url ? proofClips[0].url : "",
        proofClips: proofClips,
        weight: w,
        totalWeight: w,
        earliestYear: ey
      };
    }

    function makeEditionStep(uSlug, vSlug, edNode, fromEdge, toEdge) {
      var fClips = Array.isArray(fromEdge.clips) ? fromEdge.clips : [];
      var tClips = Array.isArray(toEdge.clips) ? toEdge.clips : [];
      var fLen = fClips.length || (typeof fromEdge.weight === "number" ? fromEdge.weight : 0);
      var tLen = tClips.length || (typeof toEdge.weight === "number" ? toEdge.weight : 0);
      var sideLookup = {};
      var i;
      for (i = 0; i < fClips.length; i++) {
        sideLookup[fClips[i]] = "from";
      }
      for (i = 0; i < tClips.length; i++) {
        sideLookup[tClips[i]] = hasOwn(sideLookup, tClips[i]) ? "both" : "to";
      }
      var merged = fClips.concat(tClips);
      var proofClips = buildProofClips(index, merged, sideLookup);
      var ey = toFiniteYear(edNode.year);
      if (ey === null) {
        var fy = minFiniteYear(fromEdge.years);
        var ty = minFiniteYear(toEdge.years);
        ey = minFiniteYear([fy, ty]);
      }
      return {
        from: uSlug,
        to: vSlug,
        viaType: "event_edition",
        viaId: edNode.slug,
        viaLabel: edNode.label || edNode.slug,
        viaUrl: edNode.url || "",
        proofClips: proofClips,
        weight: Math.min(fLen, tLen),
        totalWeight: fLen + tLen,
        earliestYear: ey
      };
    }

    var visitedDepth = {};
    visitedDepth[from] = 0;
    var frontier = [{ slug: from, steps: [] }];
    var partnerAdj = index.adjByType.partner || {};
    var eventAdj = index.adjByType.event_attendance || {};
    var depth = 0;

    while (frontier.length > 0) {
      depth++;
      var nextCandidates = {};

      for (var fi = 0; fi < frontier.length; fi++) {
        var item = frontier[fi];
        var uSlug = item.slug;
        var uId = "person:" + uSlug;
        var directPartners = {};

        var pList = partnerAdj[uId] || [];
        for (var pi = 0; pi < pList.length; pi++) {
          var pItem = pList[pi];
          var vNode = index.nodesById[pItem.neighborId];
          if (!vNode || vNode.type !== "person") {
            continue;
          }
          var vSlug = vNode.slug;
          directPartners[vSlug] = true;
          if (hasOwn(visitedDepth, vSlug)) {
            continue;
          }
          var pStep = makePartnerStep(uSlug, vSlug, pItem.edge);
          var pCand = item.steps.concat([pStep]);
          if (!hasOwn(nextCandidates, vSlug) || compareCandidatePaths(pCand, nextCandidates[vSlug]) < 0) {
            nextCandidates[vSlug] = pCand;
          }
        }

        if (resolvedMode === "event") {
          var eList = eventAdj[uId] || [];
          for (var ei = 0; ei < eList.length; ei++) {
            var eItem = eList[ei];
            var edNode = index.nodesById[eItem.neighborId];
            if (!edNode || edNode.type !== "event_edition") {
              continue;
            }
            var attendees = eventAdj[edNode.id] || [];
            for (var ai = 0; ai < attendees.length; ai++) {
              var aItem = attendees[ai];
              if (aItem.neighborId === uId) {
                continue;
              }
              var avNode = index.nodesById[aItem.neighborId];
              if (!avNode || avNode.type !== "person") {
                continue;
              }
              var avSlug = avNode.slug;
              if (hasOwn(visitedDepth, avSlug) || hasOwn(directPartners, avSlug)) {
                continue;
              }
              var eStep = makeEditionStep(uSlug, avSlug, edNode, eItem.edge, aItem.edge);
              var eCand = item.steps.concat([eStep]);
              if (!hasOwn(nextCandidates, avSlug) || compareCandidatePaths(eCand, nextCandidates[avSlug]) < 0) {
                nextCandidates[avSlug] = eCand;
              }
            }
          }
        }
      }

      if (hasOwn(nextCandidates, to)) {
        var bestSteps = nextCandidates[to];
        var pathPersonSlugs = [from];
        var pathNodeIds = [fromNode.id];
        var publicSteps = [];
        for (var si = 0; si < bestSteps.length; si++) {
          var st = bestSteps[si];
          publicSteps.push(stripPublicStep(st));
          if (st.viaType === "event_edition") {
            pathNodeIds.push("event_edition:" + st.viaId);
          }
          pathNodeIds.push("person:" + st.to);
          pathPersonSlugs.push(st.to);
        }
        return {
          found: true,
          mode: resolvedMode,
          hops: publicSteps.length,
          pathNodeIds: pathNodeIds,
          pathPersonSlugs: pathPersonSlugs,
          steps: publicSteps
        };
      }

      var nextSlugs = Object.keys(nextCandidates).sort();
      if (!nextSlugs.length) {
        break;
      }
      var nextFrontier = [];
      for (var ni = 0; ni < nextSlugs.length; ni++) {
        var ns = nextSlugs[ni];
        visitedDepth[ns] = depth;
        nextFrontier.push({ slug: ns, steps: nextCandidates[ns] });
      }
      frontier = nextFrontier;
    }

    return {
      found: false,
      mode: resolvedMode,
      hops: -1,
      pathNodeIds: [],
      pathPersonSlugs: [],
      steps: []
    };
  }

  function searchPeople(index, query, limit) {
    var q = foldText(query || "").trim();
    if (!q) {
      return [];
    }
    var maxResults = limit && limit > 0 ? limit : 15;
    var matches = [];
    for (var i = 0; i < index.peopleList.length; i++) {
      var p = index.peopleList[i];
      var fl = foldText(p.label || "");
      var fs = foldText(p.slug || "");
      var fss = fs.replace(/_/g, " ");
      if (fl.indexOf(q) === -1 && fs.indexOf(q) === -1 && fss.indexOf(q) === -1) {
        continue;
      }
      var exactPrefix = fl.indexOf(q) === 0 || fs.indexOf(q) === 0 || fss.indexOf(q) === 0;
      matches.push({
        node: p,
        exactPrefix: exactPrefix,
        hist: Boolean(p.historical_figure),
        clips: p.clip_count || 0,
        foldedLabel: fl
      });
    }

    matches.sort(function(a, b) {
      if (a.exactPrefix !== b.exactPrefix) {
        return a.exactPrefix ? -1 : 1;
      }
      if (a.hist !== b.hist) {
        return a.hist ? -1 : 1;
      }
      if (a.clips !== b.clips) {
        return b.clips - a.clips;
      }
      if (a.foldedLabel !== b.foldedLabel) {
        return a.foldedLabel < b.foldedLabel ? -1 : 1;
      }
      return a.node.slug < b.node.slug ? -1 : a.node.slug > b.node.slug ? 1 : 0;
    });

    var out = [];
    for (var j = 0; j < matches.length && j < maxResults; j++) {
      out.push(matches[j].node);
    }
    return out;
  }

  var graphPromises = {};
  var indexPromises = {};

  function loadGraph(config) {
    var cfg = config || (typeof window !== "undefined" && window.LindyExploreConfig) || {};
    var url = cfg.graphUrl || "/assets/explore/graph.json";
    if (hasOwn(graphPromises, url)) {
      return graphPromises[url];
    }
    if (typeof fetch !== "function") {
      return Promise.reject(new Error("fetch API is not available"));
    }
    var p = fetch(url).then(function(resp) {
      if (!resp.ok) {
        throw new Error("Failed to load archive graph (" + resp.status + ")");
      }
      return resp.json();
    }).catch(function(err) {
      delete graphPromises[url];
      delete indexPromises[url];
      throw err;
    });
    graphPromises[url] = p;
    return p;
  }

  function loadGraphIndex(config) {
    var cfg = config || (typeof window !== "undefined" && window.LindyExploreConfig) || {};
    var url = cfg.graphUrl || "/assets/explore/graph.json";
    if (hasOwn(indexPromises, url)) {
      return indexPromises[url];
    }
    var p = loadGraph(cfg).then(function(raw) {
      return buildGraphIndex(raw);
    }).catch(function(err) {
      delete indexPromises[url];
      throw err;
    });
    indexPromises[url] = p;
    return p;
  }

  global.LindyExploreCore = {
    SPARSE_TYPES: SPARSE_TYPES,
    SPARSE_EDGE_TYPES: SPARSE_EDGE_TYPES,
    parseQuery: parseQuery,
    buildQuery: buildQuery,
    escapeHtml: escapeHtml,
    foldText: foldText,
    classifyEra: classifyEra,
    clipMatchesFilters: clipMatchesFilters,
    matchesEraPreset: matchesEraPreset,
    edgeKey: edgeKey,
    buildGraphIndex: buildGraphIndex,
    filterPartnerGraph: filterPartnerGraph,
    getEgoSubgraph: getEgoSubgraph,
    findShortestPath: findShortestPath,
    searchPeople: searchPeople,
    loadGraph: loadGraph,
    loadGraphIndex: loadGraphIndex
  };
})(typeof window !== "undefined" ? window : globalThis);
