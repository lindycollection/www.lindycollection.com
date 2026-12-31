(function(global) {
  "use strict";

  var Core = global.LindyExploreCore;

  function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  function cleanPersonSlug(raw) {
    return String(raw || "").trim().replace(/^person:/, "");
  }

  function findConnectionPath(index, fromSlug, toSlug, mode) {
    var resolvedMode = mode === "event" ? "event" : "partner";
    var from = cleanPersonSlug(fromSlug);
    var to = cleanPersonSlug(toSlug);

    if (!index || !index.peopleBySlug || !hasOwn(index.peopleBySlug, from) || !hasOwn(index.peopleBySlug, to)) {
      return {
        found: false,
        mode: resolvedMode,
        hops: -1,
        steps: [],
        pathNodeIds: [],
        pathPersonSlugs: [],
        needsEventFallback: false,
        eventFallbackAvailable: false
      };
    }

    if (from === to) {
      return {
        found: true,
        mode: resolvedMode,
        hops: 0,
        steps: [],
        pathNodeIds: [index.peopleBySlug[from].id],
        pathPersonSlugs: [from],
        needsEventFallback: false,
        eventFallbackAvailable: false
      };
    }

    var res = Core.findShortestPath(index, from, to, resolvedMode);
    var needsEventFallback = false;
    var eventFallbackAvailable = false;

    if (resolvedMode === "partner" && !res.found) {
      needsEventFallback = true;
      var fb = Core.findShortestPath(index, from, to, "event");
      eventFallbackAvailable = Boolean(fb && fb.found);
    }

    return {
      found: res.found,
      mode: resolvedMode,
      hops: res.hops,
      steps: res.steps,
      pathNodeIds: res.pathNodeIds,
      pathPersonSlugs: res.pathPersonSlugs,
      needsEventFallback: needsEventFallback,
      eventFallbackAvailable: eventFallbackAvailable
    };
  }

  function encodePathToken(token) {
    return encodeURIComponent(String(token || "")).replace(/%3A/gi, ":");
  }

  function buildNetworkPathUrl(baseUrl, pathResultOrSlugs, mode, pathNodeIds) {
    var base = baseUrl || "/";
    if (base.slice(-1) !== "/") {
      base += "/";
    }

    var resolvedMode = mode || "partner";
    var slugs = [];
    var nodeIds = [];

    if (pathResultOrSlugs && !Array.isArray(pathResultOrSlugs) && typeof pathResultOrSlugs === "object") {
      resolvedMode = mode || pathResultOrSlugs.mode || "partner";
      slugs = Array.isArray(pathResultOrSlugs.pathPersonSlugs) ? pathResultOrSlugs.pathPersonSlugs : [];
      nodeIds = Array.isArray(pathNodeIds) ? pathNodeIds : (Array.isArray(pathResultOrSlugs.pathNodeIds) ? pathResultOrSlugs.pathNodeIds : []);
    } else {
      slugs = Array.isArray(pathResultOrSlugs) ? pathResultOrSlugs : [];
      nodeIds = Array.isArray(pathNodeIds) ? pathNodeIds : [];
    }

    if (resolvedMode === "event") {
      var tokens = nodeIds.length ? nodeIds : slugs.map(function(s) {
        var str = String(s || "");
        return str.indexOf(":") !== -1 ? str : "person:" + str;
      });
      return base + "explore/network/?path=" + tokens.map(encodePathToken).join(",") + "&mode=event";
    }

    var cleanSlugs = slugs.map(cleanPersonSlug).filter(Boolean);
    return base + "explore/network/?path=" + cleanSlugs.map(encodePathToken).join(",") + "&mode=partner";
  }

  function initExplorePathfinder(opts) {
    var doc = (opts && opts.document) || (typeof document !== "undefined" ? document : null);
    var win = (opts && opts.window) || (typeof window !== "undefined" ? window : null);
    if (!doc) {
      return null;
    }
    var root = doc.querySelector("[data-explore-pathfinder]");
    if (!root) {
      return null;
    }

    var cfg = (opts && opts.config) || (win && win.LindyExploreConfig) || {};
    var baseUrl = cfg.baseUrl || "/";
    if (baseUrl.slice(-1) !== "/") {
      baseUrl += "/";
    }

    var statusEl = root.querySelector("[data-explore-status]") || doc.querySelector("[data-explore-status]");
    var fromInput = root.querySelector("[data-pf-from-input]");
    var fromList = root.querySelector("[data-pf-from-list]");
    var toInput = root.querySelector("[data-pf-to-input]");
    var toList = root.querySelector("[data-pf-to-list]");
    var swapBtn = root.querySelector("[data-pf-swap]");
    var modePartnerBtn = root.querySelector('[data-pf-mode="partner"]');
    var modeEventBtn = root.querySelector('[data-pf-mode="event"]');
    var submitBtn = root.querySelector("[data-pf-submit]");
    var exampleBtns = root.querySelectorAll("[data-pf-example-from][data-pf-example-to]");
    var resultsEl = root.querySelector("[data-pf-results]");

    var q = Core.parseQuery(win && win.location ? win.location.search : "");
    var state = {
      fromSlug: cleanPersonSlug(q.from || ""),
      toSlug: cleanPersonSlug(q.to || ""),
      mode: q.mode === "event" ? "event" : "partner"
    };

    var index = null;
    var lastResult = null;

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

    function syncModeButtons() {
      if (modePartnerBtn) {
        var pOn = state.mode === "partner";
        modePartnerBtn.classList.toggle("is-active", pOn);
        modePartnerBtn.setAttribute("aria-pressed", pOn ? "true" : "false");
      }
      if (modeEventBtn) {
        var eOn = state.mode === "event";
        modeEventBtn.classList.toggle("is-active", eOn);
        modeEventBtn.setAttribute("aria-pressed", eOn ? "true" : "false");
      }
    }

    function syncUrl() {
      if (!win || !win.history || !win.history.replaceState || !win.location) {
        return;
      }
      var qs = Core.buildQuery(win.location.search, {
        from: state.fromSlug || "",
        to: state.toSlug || "",
        mode: state.mode
      });
      win.history.replaceState(null, "", (win.location.pathname || "") + qs + (win.location.hash || ""));
    }

    function resolveInputToSlug(inputEl, currentSlug) {
      if (!index) {
        return currentSlug;
      }
      if (currentSlug && hasOwn(index.peopleBySlug, currentSlug)) {
        var curNode = index.peopleBySlug[currentSlug];
        if (!inputEl || Core.foldText(inputEl.value) === Core.foldText(curNode.label || curNode.slug)) {
          return currentSlug;
        }
      }
      var raw = inputEl ? String(inputEl.value || "").trim() : "";
      if (!raw) {
        return "";
      }
      var clean = cleanPersonSlug(raw);
      if (hasOwn(index.peopleBySlug, clean)) {
        return clean;
      }
      var hits = Core.searchPeople(index, raw, 1);
      if (hits.length) {
        return hits[0].slug;
      }
      return "";
    }

    function syncInputsFromSlugs() {
      if (!index) {
        return;
      }
      if (fromInput && state.fromSlug && hasOwn(index.peopleBySlug, state.fromSlug)) {
        fromInput.value = index.peopleBySlug[state.fromSlug].label || state.fromSlug;
      }
      if (toInput && state.toSlug && hasOwn(index.peopleBySlug, state.toSlug)) {
        toInput.value = index.peopleBySlug[state.toSlug].label || state.toSlug;
      }
    }

    function renderTypeahead(inputEl, listEl, onPick) {
      if (!inputEl || !listEl) {
        return;
      }
      inputEl.addEventListener("input", function() {
        onPick("");
        if (!index) {
          return;
        }
        var matches = Core.searchPeople(index, inputEl.value, 10);
        while (listEl.firstChild) {
          listEl.removeChild(listEl.firstChild);
        }
        if (!matches.length) {
          listEl.hidden = true;
          return;
        }
        for (var i = 0; i < matches.length; i++) {
          (function(p) {
            var btn = doc.createElement("button");
            btn.setAttribute("type", "button");
            btn.className = "explore-typeahead__item";
            btn.textContent = p.label + " (" + (p.clip_count || 0) + " clips)";
            btn.addEventListener("click", function() {
              inputEl.value = p.label || p.slug;
              listEl.hidden = true;
              onPick(p.slug);
            });
            listEl.appendChild(btn);
          })(matches[i]);
        }
        listEl.hidden = false;
      });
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

    function renderResults(res) {
      lastResult = res;
      if (!resultsEl || !index) {
        return;
      }
      clearEl(resultsEl);
      if (!state.fromSlug || !state.toSlug) {
        var emptyBox = createEl("div", "explore-empty");
        emptyBox.appendChild(createEl("p", "", "Select two dancers above or choose a quick example to trace their shortest archive connection."));
        resultsEl.appendChild(emptyBox);
        return;
      }

      var fromNode = index.peopleBySlug[state.fromSlug];
      var toNode = index.peopleBySlug[state.toSlug];
      var fromLabel = fromNode ? (fromNode.label || fromNode.slug) : state.fromSlug;
      var toLabel = toNode ? (toNode.label || toNode.slug) : state.toSlug;

      if (!res.found) {
        var nfBox = createEl("div", "explore-pathfinder__summary explore-pathfinder__summary--empty");
        nfBox.appendChild(createEl("h3", "", "No direct partner path found between " + fromLabel + " and " + toLabel));
        if (res.needsEventFallback && res.eventFallbackAvailable) {
          nfBox.appendChild(createEl("p", "", "These dancers are in separate dance-partner components, but they are connected through shared event editions."));
          var fbBtn = createEl("button", "explore-btn explore-btn--primary", "Try Shared Event Editions");
          fbBtn.setAttribute("type", "button");
          fbBtn.setAttribute("data-pf-fallback-event", "");
          fbBtn.addEventListener("click", function() {
            state.mode = "event";
            syncModeButtons();
            syncUrl();
            runSearch();
          });
          nfBox.appendChild(fbBtn);
        } else {
          nfBox.appendChild(createEl("p", "", "No connection exists between these two dancers in the current mode."));
        }
        resultsEl.appendChild(nfBox);
        return;
      }

      var summary = createEl("div", "explore-pathfinder__summary");
      var summaryMain = createEl("div", "explore-pathfinder__summary-main");
      if (res.hops === 0) {
        summaryMain.appendChild(createEl("h3", "", "0 hops — same dancer (" + fromLabel + ")"));
      } else {
        var hopNoun = res.hops === 1 ? "hop" : "hops";
        var modeLabel = res.mode === "partner"
          ? "partner " + hopNoun + " (Frankie Manning Number style)"
          : hopNoun + " via partners & shared events";
        summaryMain.appendChild(createEl("h3", "", String(res.hops) + " " + modeLabel));
        summaryMain.appendChild(createEl("p", "", fromLabel + " → " + toLabel));
      }
      summary.appendChild(summaryMain);

      var netUrl = buildNetworkPathUrl(baseUrl, res);
      var tlUrl = baseUrl + "explore/timeline/?pin=" + res.pathPersonSlugs.map(encodeURIComponent).join(",") + "&compare=1";
      var actions = createEl("div", "explore-pathfinder__actions");
      var netLink = createEl("a", "explore-btn explore-btn--primary", "Highlight Path on Network →");
      netLink.setAttribute("data-pf-network-link", "");
      netLink.setAttribute("href", netUrl);
      actions.appendChild(netLink);
      var tlLink = createEl("a", "explore-btn", "Compare on Timeline");
      tlLink.setAttribute("href", tlUrl);
      actions.appendChild(tlLink);
      summary.appendChild(actions);
      resultsEl.appendChild(summary);

      if (res.steps.length) {
        var ol = createEl("ol", "explore-pathfinder__steps");
        for (var si = 0; si < res.steps.length; si++) {
          var step = res.steps[si];
          var fN = index.peopleBySlug[step.from];
          var tN = index.peopleBySlug[step.to];
          var fName = fN ? (fN.label || fN.slug) : step.from;
          var tName = tN ? (tN.label || tN.slug) : step.to;

          var li = createEl("li", "explore-pathfinder__step");
          var head = createEl("div", "explore-pathfinder__step-head");
          head.appendChild(createEl("span", "explore-pathfinder__step-num", "Hop " + (si + 1)));
          if (fN && fN.url) {
            var fa = createEl("a", "explore-pathfinder__person", fName);
            fa.setAttribute("href", fN.url);
            head.appendChild(fa);
          } else {
            head.appendChild(createEl("span", "explore-pathfinder__person", fName));
          }
          head.appendChild(createEl("span", "explore-pathfinder__arrow", " ↔ "));
          if (tN && tN.url) {
            var ta = createEl("a", "explore-pathfinder__person", tName);
            ta.setAttribute("href", tN.url);
            head.appendChild(ta);
          } else {
            head.appendChild(createEl("span", "explore-pathfinder__person", tName));
          }
          li.appendChild(head);

          var meta = createEl("div", "explore-pathfinder__step-meta");
          if (step.viaType === "partner") {
            meta.appendChild(createEl("span", "explore-badge explore-badge--partner", "Dance Partners"));
            meta.appendChild(createEl("span", "", " " + String(step.weight) + (step.weight === 1 ? " shared clip" : " shared clips")));
          } else {
            meta.appendChild(createEl("span", "explore-badge explore-badge--event-edition", "Shared Event"));
            meta.appendChild(createEl("span", "", " "));
            if (step.viaUrl) {
              var ea = createEl("a", "", step.viaLabel);
              ea.setAttribute("href", step.viaUrl);
              meta.appendChild(ea);
            } else {
              meta.appendChild(createEl("span", "", step.viaLabel));
            }
          }
          if (step.earliestYear) {
            meta.appendChild(createEl("span", "", " · Earliest: " + String(step.earliestYear)));
          }
          li.appendChild(meta);

          if (step.proofClips && step.proofClips.length) {
            var ul = createEl("ul", "explore-pathfinder__clips");
            for (var ci = 0; ci < step.proofClips.length && ci < 5; ci++) {
              var pc = step.proofClips[ci];
              var cLi = createEl("li");
              if (pc.url) {
                var ca = createEl("a", "", pc.title || pc.id);
                ca.setAttribute("href", pc.url);
                cLi.appendChild(ca);
              } else {
                cLi.appendChild(createEl("span", "", pc.title || pc.id));
              }
              if (pc.year) {
                cLi.appendChild(createEl("span", "explore-muted", " (" + String(pc.year) + ")"));
              }
              ul.appendChild(cLi);
            }
            if (step.proofClips.length > 5) {
              ul.appendChild(createEl("li", "explore-muted", "+" + (step.proofClips.length - 5) + " more proof clip(s)"));
            }
            li.appendChild(ul);
          }

          ol.appendChild(li);
        }
        resultsEl.appendChild(ol);
      }
    }

    function runSearch() {
      if (!index) {
        return null;
      }
      state.fromSlug = resolveInputToSlug(fromInput, state.fromSlug);
      state.toSlug = resolveInputToSlug(toInput, state.toSlug);
      syncInputsFromSlugs();
      syncUrl();
      var res = findConnectionPath(index, state.fromSlug, state.toSlug, state.mode);
      renderResults(res);
      return res;
    }

    renderTypeahead(fromInput, fromList, function(slug) { state.fromSlug = slug; });
    renderTypeahead(toInput, toList, function(slug) { state.toSlug = slug; });

    if (modePartnerBtn) {
      modePartnerBtn.addEventListener("click", function() {
        state.mode = "partner";
        syncModeButtons();
        if (state.fromSlug && state.toSlug) {
          runSearch();
        } else {
          syncUrl();
        }
      });
    }
    if (modeEventBtn) {
      modeEventBtn.addEventListener("click", function() {
        state.mode = "event";
        syncModeButtons();
        if (state.fromSlug && state.toSlug) {
          runSearch();
        } else {
          syncUrl();
        }
      });
    }
    if (swapBtn) {
      swapBtn.addEventListener("click", function() {
        var tmpSlug = state.fromSlug;
        state.fromSlug = state.toSlug;
        state.toSlug = tmpSlug;
        if (fromInput && toInput) {
          var tmpVal = fromInput.value;
          fromInput.value = toInput.value;
          toInput.value = tmpVal;
        }
        if (state.fromSlug && state.toSlug) {
          runSearch();
        } else {
          syncUrl();
        }
      });
    }
    if (submitBtn) {
      submitBtn.addEventListener("click", function(evt) {
        if (evt && evt.preventDefault) {
          evt.preventDefault();
        }
        runSearch();
      });
    }

    for (var ei = 0; ei < exampleBtns.length; ei++) {
      (function(btn) {
        btn.addEventListener("click", function() {
          var fSlug = cleanPersonSlug(btn.getAttribute("data-pf-example-from"));
          var tSlug = cleanPersonSlug(btn.getAttribute("data-pf-example-to"));
          var exMode = btn.getAttribute("data-pf-example-mode");
          state.fromSlug = fSlug;
          state.toSlug = tSlug;
          if (exMode === "event" || exMode === "partner") {
            state.mode = exMode;
            syncModeButtons();
          }
          syncInputsFromSlugs();
          runSearch();
        });
      })(exampleBtns[ei]);
    }

    function applyIndex(loadedIndex) {
      index = loadedIndex;
      setStatus("", false);
      syncModeButtons();
      syncInputsFromSlugs();
      if (state.fromSlug && state.toSlug) {
        runSearch();
      } else {
        renderResults({ found: false, mode: state.mode, hops: -1, steps: [], pathNodeIds: [], pathPersonSlugs: [] });
      }
    }

    syncModeButtons();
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
      getLastResult: function() { return lastResult; },
      runSearch: runSearch,
      applyIndex: applyIndex
    };
  }

  global.LindyExplorePathfinder = {
    findConnectionPath: findConnectionPath,
    buildNetworkPathUrl: buildNetworkPathUrl,
    initExplorePathfinder: initExplorePathfinder
  };

  if (typeof document !== "undefined") {
    initExplorePathfinder({ document: document, window: global });
  }
})(typeof window !== "undefined" ? window : globalThis);
