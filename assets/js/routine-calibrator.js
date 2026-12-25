(function(root) {
  "use strict";

  var CONTRIBUTOR_STORAGE_KEY = "lindy_contributor_name";
  var DRAFT_KEY_PREFIX = "lc_routine_seq_draft_v1_";
  var DRAFT_INDEX_KEY = "lc_routine_seq_draft_index_v1";

  function serializeRoutineSyncYaml(syncObj, includeRootKey) {
    var s = syncObj || {};
    var pad = includeRootKey ? "  " : "";
    var lines = [];
    if (includeRootKey) {
      lines.push("routine_sync:");
    }
    lines.push(pad + "routine: " + String(s.routine || "").trim());
    lines.push(pad + "start_time: " + (Math.round((Number(s.start_time) || 0) * 100) / 100));
    lines.push(pad + "bpm: " + (Math.round((Number(s.bpm) || 160) * 10) / 10));
    if (s.lookahead_beats !== undefined && Number(s.lookahead_beats) !== 2) {
      lines.push(pad + "lookahead_beats: " + Number(s.lookahead_beats));
    }
    if (Array.isArray(s.sections) && s.sections.length > 0) {
      lines.push(pad + "sections:");
      for (var i = 0; i < s.sections.length; i++) {
        lines.push(pad + "  - " + String(s.sections[i]).trim());
      }
    }
    if (Array.isArray(s.anchors) && s.anchors.length > 0) {
      lines.push(pad + "anchors:");
      for (var k = 0; k < s.anchors.length; k++) {
        var a = s.anchors[k];
        lines.push(pad + "  - bar: " + parseInt(a.bar, 10));
        lines.push(pad + "    time: " + (Math.round(Number(a.time) * 100) / 100));
      }
    }
    return lines.join("\n") + "\n";
  }

  root.LindyRoutineSyncYAML = {
    serializeRoutineSyncYaml: serializeRoutineSyncYaml
  };

  if (typeof document === "undefined") {
    return;
  }

  var form = document.getElementById("routineSyncForm");
  if (!form) {
    return;
  }

  var siteEmail = form.getAttribute("data-site-email") || "lindycollectionsite@gmail.com";
  var githubRepo = form.getAttribute("data-github-repo") || "lindycollection/www.lindycollection.com";

  var catalogEl = document.getElementById("routineCalibratorCatalog");
  var catalog = { routines: [], routineData: {}, clips: [], moves: [] };
  if (catalogEl) {
    try {
      catalog = JSON.parse(catalogEl.textContent || "{}");
    } catch (e) {}
  }

  var catalogLookup = { jazz: {}, aerials: {}, byTitle: {} };
  if (Array.isArray(catalog.moves)) {
    for (var mi = 0; mi < catalog.moves.length; mi++) {
      var mv = catalog.moves[mi];
      if (mv.col === "jazz") { catalogLookup.jazz[mv.id] = mv.url; }
      if (mv.col === "aerials") { catalogLookup.aerials[mv.id] = mv.url; }
      var tl = String(mv.title || "").trim().toLowerCase();
      if (tl) { catalogLookup.byTitle[tl] = mv.url; }
    }
  }

  var contributorInput = document.getElementById("contributorName");
  if (contributorInput) {
    try {
      var savedName = root.localStorage.getItem(CONTRIBUTOR_STORAGE_KEY);
      if (savedName && !contributorInput.value.trim()) {
        contributorInput.value = savedName;
      }
      contributorInput.addEventListener("change", function() {
        if (contributorInput.value.trim()) {
          root.localStorage.setItem(CONTRIBUTOR_STORAGE_KEY, contributorInput.value.trim());
        }
      });
    } catch (e) {}
  }

  // Merge published routine sequences + any local browser drafts from /suggest-routine-sequence/
  var availableRoutines = {};
  var routineMetaById = {};
  var routineLinkedClips = {};
  var clipSuggestedRoutine = {};

  if (Array.isArray(catalog.routines)) {
    catalog.routines.forEach(function(r) {
      routineMetaById[r.id] = r;
      routineMetaById[r.stem] = r;
      if (!routineLinkedClips[r.id]) {
        routineLinkedClips[r.id] = {};
      }
      if (Array.isArray(r.clips)) {
        r.clips.forEach(function(cid) {
          var baseCid = String(cid || "").split("#")[0].trim();
          if (baseCid) {
            routineLinkedClips[r.id][baseCid.toLowerCase()] = true;
            if (!clipSuggestedRoutine[baseCid]) {
              clipSuggestedRoutine[baseCid] = r.id;
            }
            if (!clipSuggestedRoutine[baseCid.toLowerCase()]) {
              clipSuggestedRoutine[baseCid.toLowerCase()] = r.id;
            }
          }
        });
      }
      if (catalog.routineData && catalog.routineData[r.id]) {
        availableRoutines[r.id] = {
          id: r.id,
          title: r.title,
          isLocalDraft: false,
          data: catalog.routineData[r.id]
        };
      }
    });
  }

  try {
    var draftIdx = JSON.parse(root.localStorage.getItem(DRAFT_INDEX_KEY) || "{}");
    Object.keys(draftIdx).forEach(function(did) {
      if (!did || did === "_unsaved") { return; }
      var rawDraft = root.localStorage.getItem(DRAFT_KEY_PREFIX + did);
      if (!rawDraft) { return; }
      var parsedDraft = JSON.parse(rawDraft);
      if (parsedDraft && parsedDraft.routine) {
        var rMeta = routineMetaById[did];
        availableRoutines[did] = {
          id: did,
          title: (rMeta && rMeta.title) || parsedDraft.title || did,
          isLocalDraft: !(catalog.routineData && catalog.routineData[did]),
          data: parsedDraft.routine
        };
      }
    });
  } catch (e) {}

  var clipById = {};
  var clipByAlias = {};
  var sortedClips = (catalog.clips || []).slice().sort(function(a, b) {
    return String(a.title || "").localeCompare(String(b.title || ""));
  });
  sortedClips.forEach(function(c) {
    clipById[c.id] = c;
    clipByAlias[String(c.id).toLowerCase()] = c;
    if (c.routineSync && c.routineSync.routine) {
      clipSuggestedRoutine[c.id] = c.routineSync.routine;
    } else if (!clipSuggestedRoutine[c.id]) {
      var aliasRid =
        clipSuggestedRoutine[String(c.id).toLowerCase()] ||
        (Array.isArray(c.routines) && c.routines.length > 0 ? c.routines[0] : "");
      if (aliasRid) {
        clipSuggestedRoutine[c.id] = aliasRid;
      }
    }
  });

  function isClipLinkedToRoutine(c, rid) {
    if (!c || !rid) { return false; }
    if (c.routineSync && c.routineSync.routine === rid) { return true; }
    if (Array.isArray(c.routines) && c.routines.indexOf(rid) !== -1) { return true; }
    var linkedMap = routineLinkedClips[rid];
    return Boolean(linkedMap && linkedMap[String(c.id).toLowerCase()]);
  }

  var clipFilterEl = document.getElementById("syncClipFilter");
  var clipSelectEl = document.getElementById("syncClipSelect");
  var routineSelectEl = document.getElementById("syncRoutineSelect");
  var routineHintEl = document.getElementById("syncRoutineHint");
  var linkToRoutineEditor = document.getElementById("linkToRoutineEditor");
  var sectionsGroupEl = document.getElementById("rcSectionsGroup");
  var sectionsChecksEl = document.getElementById("rcSectionsChecks");
  var workspaceEl = document.getElementById("rcCalibrationWorkspace");

  var startTimeInput = document.getElementById("syncStartTime");
  var bpmInput = document.getElementById("syncBpm");
  var lookaheadSelect = document.getElementById("syncLookahead");
  var targetBarBadge = document.getElementById("rcTargetBarBadge");
  var nextBarPromptEl = document.getElementById("rcNextBarMovePrompt");
  var btnTapBarOne = document.getElementById("btnTapBarOne");
  var fitSummaryEl = document.getElementById("rcFitSummary");
  var tapsListEl = document.getElementById("rcTapsList");
  var previewMountEl = document.getElementById("rcKaraokePreviewMount");

  function buildClipOption(c) {
    var opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = c.title + " (" + c.id + ")" + (c.routineSync ? " \ud83c\udfb5" : "");
    return opt;
  }

  function populateClipDropdown(filterQuery) {
    if (!clipSelectEl) { return; }
    var curVal = clipSelectEl.value;
    var activeRid = routineSelectEl ? routineSelectEl.value : "";
    var activeRTitle = (activeRid && availableRoutines[activeRid]) ? availableRoutines[activeRid].title : activeRid;
    var q = String(filterQuery || "").trim().toLowerCase();
    clipSelectEl.innerHTML = '<option value="">-- Select a YouTube Clip --</option>';

    var linkedOpts = [];
    var otherOpts = [];
    sortedClips.forEach(function(c) {
      var hay = (c.title + " " + c.id + " " + c.yt).toLowerCase();
      if (q && hay.indexOf(q) === -1 && c.id !== curVal) {
        return;
      }
      if (activeRid && isClipLinkedToRoutine(c, activeRid)) {
        linkedOpts.push(buildClipOption(c));
      } else {
        otherOpts.push(buildClipOption(c));
      }
    });

    if (linkedOpts.length > 0) {
      var linkedGroup = document.createElement("optgroup");
      linkedGroup.label = "Clips Linked to " + activeRTitle + " (" + linkedOpts.length + ")";
      linkedOpts.forEach(function(o) { linkedGroup.appendChild(o); });
      clipSelectEl.appendChild(linkedGroup);

      if (otherOpts.length > 0) {
        var otherGroup = document.createElement("optgroup");
        otherGroup.label = "All Other YouTube Clips";
        otherOpts.forEach(function(o) { otherGroup.appendChild(o); });
        clipSelectEl.appendChild(otherGroup);
      }
    } else {
      otherOpts.forEach(function(o) { clipSelectEl.appendChild(o); });
    }

    if (curVal) {
      clipSelectEl.value = curVal;
    }
  }

  function populateRoutineDropdown() {
    if (!routineSelectEl) { return; }
    routineSelectEl.innerHTML = '<option value="">-- Select a Routine Sequence --</option>';
    var ids = Object.keys(availableRoutines).sort(function(a, b) {
      return String(availableRoutines[a].title).localeCompare(String(availableRoutines[b].title));
    });
    ids.forEach(function(id) {
      var info = availableRoutines[id];
      var opt = document.createElement("option");
      opt.value = id;
      opt.textContent = info.title + (info.isLocalDraft ? " (local browser draft)" : "");
      routineSelectEl.appendChild(opt);
    });
  }

  populateClipDropdown("");
  populateRoutineDropdown();

  if (clipFilterEl) {
    clipFilterEl.addEventListener("input", function() {
      populateClipDropdown(clipFilterEl.value);
    });
  }

  // State for calibration
  var ytPlayer = null;
  var ytApiRequested = false;
  var pendingVideoLoad = null;
  var loopIntervalTimer = null;
  var activeLoopBounds = null;
  var karaokeController = null;
  var currentNormalized = null;
  var selectedSectionIds = null; // null = all sections
  var recordedTaps = []; // [{ bar, time }]
  var tapHistoryOrder = []; // stack of bar numbers tapped for Undo
  var targetBarNum = 1;

  function ensureYouTubePlayer(videoId, startSec) {
    pendingVideoLoad = { videoId: videoId, startSec: Number(startSec) || 0 };
    if (ytPlayer && typeof ytPlayer.cueVideoById === "function") {
      ytPlayer.cueVideoById({ videoId: videoId, startSeconds: pendingVideoLoad.startSec });
      return;
    }
    if (root.YT && root.YT.Player) {
      createPlayerInstance();
      return;
    }
    if (!ytApiRequested) {
      ytApiRequested = true;
      var prevCb = root.onYouTubeIframeAPIReady;
      root.onYouTubeIframeAPIReady = function() {
        if (typeof prevCb === "function") { prevCb(); }
        createPlayerInstance();
      };
      var locHost = String((root.location && root.location.hostname) || "");
      var useLocal = (locHost === "localhost" || locHost === "127.0.0.1" || locHost === "[::1]");
      try {
        var ov = root.localStorage && root.localStorage.getItem("lc_local_backup_server");
        if (ov && !/^(0|off|false|none)$/i.test(ov)) useLocal = true;
        else if (ov && /^(0|off|false|none)$/i.test(ov)) useLocal = false;
      } catch (e) {}
      var tag = document.createElement("script");
      tag.src = useLocal ? "/assets/js/local-backup-player.js" : "https://www.youtube.com/iframe_api";
      document.head.appendChild(tag);
    }
  }

  function createPlayerInstance() {
    if (!pendingVideoLoad || ytPlayer) { return; }
    ytPlayer = new root.YT.Player("rcYoutubePlayer", {
      videoId: pendingVideoLoad.videoId,
      playerVars: {
        playsinline: 1,
        rel: 0,
        start: Math.floor(pendingVideoLoad.startSec || 0)
      }
    });
    if (loopIntervalTimer) { clearInterval(loopIntervalTimer); }
    loopIntervalTimer = setInterval(function() {
      if (activeLoopBounds && ytPlayer && typeof ytPlayer.getCurrentTime === "function" && typeof ytPlayer.getPlayerState === "function") {
        if (ytPlayer.getPlayerState() === 1 && ytPlayer.getCurrentTime() >= activeLoopBounds.end) {
          ytPlayer.seekTo(activeLoopBounds.start, true);
        }
      }
    }, 150);
  }

  form.querySelectorAll("[data-speed]").forEach(function(btn) {
    btn.addEventListener("click", function() {
      var spd = parseFloat(btn.getAttribute("data-speed")) || 1;
      if (ytPlayer && typeof ytPlayer.setPlaybackRate === "function") {
        ytPlayer.setPlaybackRate(spd);
      }
    });
  });

  var btnSeekPreRoll = document.getElementById("btnSeekPreRoll");
  if (btnSeekPreRoll) {
    btnSeekPreRoll.onclick = function() {
      if (!ytPlayer || typeof ytPlayer.seekTo !== "function") { return; }
      var st = parseFloat(startTimeInput.value) || 0;
      var bpm = parseFloat(bpmInput.value) || 160;
      var preSec = Math.max(0, st - 5 * (60 / bpm));
      ytPlayer.seekTo(preSec, true);
      if (typeof ytPlayer.playVideo === "function") {
        ytPlayer.playVideo();
      }
    };
  }

  function getFitMode() {
    var checked = form.querySelector('input[name="syncFitMode"]:checked');
    return checked ? checked.value : "steady";
  }

  function buildCurrentSyncObject() {
    var rid = routineSelectEl ? routineSelectEl.value : "";
    var st = Math.max(0, parseFloat(startTimeInput.value) || 0);
    var bpm = Math.max(40, Math.min(350, parseFloat(bpmInput.value) || 160));
    var look = parseInt(lookaheadSelect.value, 10);
    if (isNaN(look)) { look = 2; }
    var out = {
      routine: rid,
      start_time: Math.round(st * 100) / 100,
      bpm: Math.round(bpm * 10) / 10,
      lookahead_beats: look
    };
    if (Array.isArray(selectedSectionIds) && selectedSectionIds.length > 0) {
      out.sections = selectedSectionIds.slice();
    }
    if (getFitMode() === "anchors" && recordedTaps.length >= 2) {
      var sorted = recordedTaps.slice().sort(function(a, b) { return a.bar - b.bar; });
      var monotonic = [];
      for (var i = 0; i < sorted.length; i++) {
        if (monotonic.length === 0 || (sorted[i].bar > monotonic[monotonic.length - 1].bar && sorted[i].time > monotonic[monotonic.length - 1].time)) {
          monotonic.push({
            bar: sorted[i].bar,
            time: Math.round(sorted[i].time * 100) / 100
          });
        }
      }
      if (monotonic.length >= 2) {
        out.anchors = monotonic;
      }
    }
    return out;
  }

  function updateTargetBarUI() {
    var totalBars = currentNormalized ? currentNormalized.totalBars : 1;
    if (targetBarNum < 1) { targetBarNum = 1; }
    if (targetBarNum > totalBars) { targetBarNum = totalBars; }
    if (targetBarBadge) {
      targetBarBadge.textContent = "Bar " + targetBarNum + " / " + totalBars;
    }
    var barObj = currentNormalized && currentNormalized.bars[targetBarNum - 1];
    var mvSummary = barObj
      ? barObj.items.map(function(it) { return it.move; }).join(" / ")
      : "";
    if (nextBarPromptEl) {
      var fullPrompt = "Bar " + targetBarNum + (mvSummary ? " \u2014 " + mvSummary : "");
      nextBarPromptEl.title = "Next tap: " + fullPrompt;
      nextBarPromptEl.innerHTML = "";
      nextBarPromptEl.appendChild(document.createTextNode("Next tap: "));
      var stEl = document.createElement("strong");
      stEl.textContent = fullPrompt;
      nextBarPromptEl.appendChild(stEl);
    }
    if (btnTapBarOne) {
      btnTapBarOne.textContent = "\ud83e\udd41 Tap \"1\" of Bar " + targetBarNum + " (or press M)";
    }
  }

  function recomputeFitFromTaps() {
    if (!currentNormalized || !root.LindyRoutineVisualizer) {
      return;
    }
    if (recordedTaps.length === 0) {
      if (fitSummaryEl) {
        fitSummaryEl.textContent = "Play the video and tap the button (or press M) on beat 1 of each 8-count bar to auto-fit start time & BPM.";
      }
      renderTapsList();
      if (karaokeController) {
        karaokeController.updateSync(buildCurrentSyncObject());
      }
      return;
    }

    var fallbackBpm = parseFloat(bpmInput.value) || currentNormalized.defaultBpm || 160;
    var fit = root.LindyRoutineVisualizer.fitLinearBpmFromBarTaps(currentNormalized.bars, recordedTaps, fallbackBpm);
    startTimeInput.value = String(Math.max(0, fit.start_time));
    if (fit.count >= 2) {
      bpmInput.value = String(fit.bpm);
    }

    if (fitSummaryEl) {
      if (fit.count === 1) {
        fitSummaryEl.textContent = "Recorded Bar " + recordedTaps[0].bar + " at " + recordedTaps[0].time.toFixed(2) + "s. Tap at least one more bar to auto-calculate swing BPM!";
      } else {
        var driftNote = fit.maxAbsMs <= 120 ? "Steady tempo" : "Live-band drift detected (consider 'Keep bar anchors')";
        fitSummaryEl.textContent = "Recorded " + fit.count + " bars \u2192 " + fit.bpm.toFixed(1) + " BPM, start " + Math.max(0, fit.start_time).toFixed(2) + "s (RMS \u00b1" + fit.rmsMs + "ms, Max \u00b1" + fit.maxAbsMs + "ms \u2014 " + driftNote + ").";
      }
    }

    renderTapsList();
    if (karaokeController) {
      karaokeController.updateSync(buildCurrentSyncObject());
    }
  }

  function renderTapsList(scrollToLatest) {
    if (!tapsListEl) { return; }
    tapsListEl.innerHTML = "";
    if (recordedTaps.length === 0) {
      var emptyEl = document.createElement("div");
      emptyEl.className = "rc-taps-empty";
      emptyEl.textContent = "No bar taps recorded yet.";
      tapsListEl.appendChild(emptyEl);
      return;
    }
    var sorted = recordedTaps.slice().sort(function(a, b) { return a.bar - b.bar; });
    sorted.forEach(function(tap) {
      var row = document.createElement("div");
      row.className = "rc-tap-row";
      var bObj = currentNormalized && currentNormalized.bars[tap.bar - 1];
      var mvTxt = bObj ? bObj.items.map(function(i) { return i.move; }).join(" / ") : "";

      var lbl = document.createElement("span");
      lbl.className = "rc-tap-label";
      var fullLbl = "Bar " + tap.bar + " (" + tap.time.toFixed(2) + "s)" + (mvTxt ? " \u00b7 " + mvTxt : "");
      lbl.textContent = fullLbl;
      lbl.title = fullLbl;

      var acts = document.createElement("span");
      acts.style.display = "inline-flex";
      acts.style.gap = "4px";

      var mBtn = document.createElement("button");
      mBtn.type = "button";
      mBtn.className = "re-btn re-btn--sm";
      mBtn.textContent = "-.02";
      mBtn.onclick = function() {
        tap.time = Math.max(0, Math.round((tap.time - 0.02) * 100) / 100);
        recomputeFitFromTaps();
      };

      var pBtn = document.createElement("button");
      pBtn.type = "button";
      pBtn.className = "re-btn re-btn--sm";
      pBtn.textContent = "+.02";
      pBtn.onclick = function() {
        tap.time = Math.round((tap.time + 0.02) * 100) / 100;
        recomputeFitFromTaps();
      };

      var seekBtn = document.createElement("button");
      seekBtn.type = "button";
      seekBtn.className = "re-btn re-btn--sm";
      seekBtn.textContent = "\u25b6";
      seekBtn.title = "Seek player to this bar";
      seekBtn.onclick = function() {
        if (ytPlayer && typeof ytPlayer.seekTo === "function") {
          ytPlayer.seekTo(tap.time, true);
        }
      };

      var delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "re-btn re-btn--sm re-btn--danger";
      delBtn.textContent = "\u2715";
      delBtn.onclick = function() {
        recordedTaps = recordedTaps.filter(function(x) { return x.bar !== tap.bar; });
        recomputeFitFromTaps();
      };

      acts.appendChild(mBtn);
      acts.appendChild(pBtn);
      acts.appendChild(seekBtn);
      acts.appendChild(delBtn);
      row.appendChild(lbl);
      row.appendChild(acts);
      tapsListEl.appendChild(row);
    });
    if (scrollToLatest) {
      tapsListEl.scrollTop = tapsListEl.scrollHeight;
    }
  }

  function recordBarTapNow() {
    if (!ytPlayer || typeof ytPlayer.getCurrentTime !== "function" || !currentNormalized) {
      return;
    }
    var nowSec = Math.max(0, Math.round(ytPlayer.getCurrentTime() * 100) / 100);
    var existing = null;
    for (var i = 0; i < recordedTaps.length; i++) {
      if (recordedTaps[i].bar === targetBarNum) {
        existing = recordedTaps[i];
        break;
      }
    }
    if (existing) {
      existing.time = nowSec;
    } else {
      recordedTaps.push({ bar: targetBarNum, time: nowSec });
    }
    tapHistoryOrder.push(targetBarNum);
    if (targetBarNum < currentNormalized.totalBars) {
      targetBarNum += 1;
    }
    updateTargetBarUI();
    recomputeFitFromTaps();
    if (tapsListEl) {
      tapsListEl.scrollTop = tapsListEl.scrollHeight;
    }
  }

  if (btnTapBarOne) {
    btnTapBarOne.onclick = recordBarTapNow;
  }

  var btnPrevBar = document.getElementById("btnPrevTargetBar");
  var btnNextBar = document.getElementById("btnNextTargetBar");
  if (btnPrevBar) {
    btnPrevBar.onclick = function() {
      targetBarNum = Math.max(1, targetBarNum - 1);
      updateTargetBarUI();
    };
  }
  if (btnNextBar) {
    btnNextBar.onclick = function() {
      var maxB = currentNormalized ? currentNormalized.totalBars : 1;
      targetBarNum = Math.min(maxB, targetBarNum + 1);
      updateTargetBarUI();
    };
  }

  var btnUndoTap = document.getElementById("btnUndoLastTap");
  if (btnUndoTap) {
    btnUndoTap.onclick = function() {
      if (tapHistoryOrder.length === 0) { return; }
      var lastBar = tapHistoryOrder.pop();
      recordedTaps = recordedTaps.filter(function(t) { return t.bar !== lastBar; });
      targetBarNum = lastBar;
      updateTargetBarUI();
      recomputeFitFromTaps();
    };
  }

  var btnClearTaps = document.getElementById("btnClearAllTaps");
  if (btnClearTaps) {
    btnClearTaps.onclick = function() {
      recordedTaps = [];
      tapHistoryOrder = [];
      targetBarNum = 1;
      updateTargetBarUI();
      recomputeFitFromTaps();
    };
  }

  document.addEventListener("keydown", function(ev) {
    if (!workspaceEl || workspaceEl.style.display === "none") {
      return;
    }
    var tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select") {
      return;
    }
    if (ev.key === "m" || ev.key === "M") {
      ev.preventDefault();
      recordBarTapNow();
    } else if (ev.key === "Backspace" && tapHistoryOrder.length > 0) {
      ev.preventDefault();
      btnUndoTap.click();
    }
  });

  function renderSectionCheckboxes(rawRoutine, preselectedSecs) {
    if (!sectionsGroupEl || !sectionsChecksEl) { return; }
    var rawSecs = Array.isArray(rawRoutine && rawRoutine.sections) ? rawRoutine.sections : [];
    if (rawSecs.length <= 1) {
      sectionsGroupEl.style.display = "none";
      selectedSectionIds = null;
      return;
    }
    sectionsGroupEl.style.display = "block";
    sectionsChecksEl.innerHTML = "";
    var preSet = Array.isArray(preselectedSecs) && preselectedSecs.length > 0 ? preselectedSecs : null;

    var syncSelectedSecs = function() {
      var boxes = sectionsChecksEl.querySelectorAll("input[type=checkbox]");
      var chosen = [];
      for (var i = 0; i < boxes.length; i++) {
        if (boxes[i].checked) { chosen.push(boxes[i].value); }
      }
      if (chosen.length === 0 || chosen.length === boxes.length) {
        selectedSectionIds = null;
      } else {
        selectedSectionIds = chosen;
      }
      remountKaraokePreview();
    };

    rawSecs.forEach(function(sec, idx) {
      var sid = String(sec.id || root.LindyRoutineVisualizer.slugify(sec.title || ("section_" + (idx + 1)), "_"));
      var lbl = document.createElement("label");
      lbl.style.display = "inline-flex";
      lbl.style.alignItems = "center";
      lbl.style.gap = "5px";
      lbl.style.cursor = "pointer";
      var chk = document.createElement("input");
      chk.type = "checkbox";
      chk.value = sid;
      chk.checked = preSet ? (preSet.indexOf(sid) !== -1) : true;
      chk.onchange = syncSelectedSecs;
      lbl.appendChild(chk);
      lbl.appendChild(document.createTextNode(sec.title || sid));
      sectionsChecksEl.appendChild(lbl);
    });

    if (preSet) {
      selectedSectionIds = preSet.slice();
    } else {
      selectedSectionIds = null;
    }
  }

  function remountKaraokePreview() {
    if (karaokeController) {
      karaokeController.destroy();
      karaokeController = null;
    }
    var cid = clipSelectEl ? clipSelectEl.value : "";
    var rid = routineSelectEl ? routineSelectEl.value : "";
    var clipObj = clipById[cid];
    var rEntry = availableRoutines[rid];

    if (!clipObj || !rEntry) {
      if (workspaceEl) { workspaceEl.style.display = "none"; }
      return;
    }

    workspaceEl.style.display = "block";
    ensureYouTubePlayer(clipObj.yt, clipObj.st || 0);

    var syncOpts = selectedSectionIds ? { sections: selectedSectionIds } : null;
    currentNormalized = root.LindyRoutineVisualizer.normalizeRoutine(rEntry.data, catalogLookup, syncOpts);
    updateTargetBarUI();

    var syncCfg = buildCurrentSyncObject();
    previewMountEl.innerHTML = root.LindyRoutineVisualizer.renderChartHTML(currentNormalized, {
      mode: "karaoke",
      lookaheadBeats: syncCfg.lookahead_beats,
      heading: rEntry.title + " \u2014 Synced Preview"
    });
    karaokeController = root.LindyRoutineVisualizer.mountKaraokeController(previewMountEl, currentNormalized, syncCfg, {
      getPlayer: function() { return ytPlayer; },
      setLoopWindow: function(st, et, _label, autoPlay) {
        activeLoopBounds = { start: st, end: et };
        if (ytPlayer && typeof ytPlayer.seekTo === "function") {
          ytPlayer.seekTo(st, true);
          if (autoPlay && typeof ytPlayer.playVideo === "function") {
            ytPlayer.playVideo();
          }
        }
      },
      clearLoopWindow: function() {
        activeLoopBounds = null;
      }
    });
  }

  function handleClipOrRoutineChange(loadExistingClipSync) {
    var cid = clipSelectEl ? clipSelectEl.value : "";
    var clipObj = clipById[cid];

    if (loadExistingClipSync && clipObj) {
      var suggestedRid = clipSuggestedRoutine[cid] || "";
      if (suggestedRid && linkToRoutineEditor) {
        var base = linkToRoutineEditor.getAttribute("href").split("?")[0];
        linkToRoutineEditor.setAttribute("href", base + "?routine=" + encodeURIComponent(suggestedRid));
      }
      if (suggestedRid && availableRoutines[suggestedRid] && routineSelectEl) {
        routineSelectEl.value = suggestedRid;
      } else if (suggestedRid && !availableRoutines[suggestedRid] && routineHintEl) {
        var rMeta = routineMetaById[suggestedRid];
        var rName = rMeta ? rMeta.title : suggestedRid;
        routineHintEl.textContent = "Note: \"" + rName + "\" does not have a choreography sequence YAML yet—create one first in the Routine Sequence Editor above!";
      }
    }

    var rid = routineSelectEl ? routineSelectEl.value : "";
    var rEntry = availableRoutines[rid];
    recordedTaps = [];
    tapHistoryOrder = [];
    targetBarNum = 1;
    activeLoopBounds = null;

    if (rEntry) {
      var exSync = (clipObj && clipObj.routineSync && clipObj.routineSync.routine === rid) ? clipObj.routineSync : null;
      if (exSync) {
        startTimeInput.value = String(Number(exSync.start_time) || 0);
        bpmInput.value = String(Number(exSync.bpm) || rEntry.data.default_bpm || 160);
        lookaheadSelect.value = String(exSync.lookahead_beats !== undefined ? exSync.lookahead_beats : 2);
        if (Array.isArray(exSync.anchors) && exSync.anchors.length >= 2) {
          recordedTaps = exSync.anchors.map(function(a) { return { bar: parseInt(a.bar, 10), time: Number(a.time) }; });
          var anchorRadio = form.querySelector('input[name="syncFitMode"][value="anchors"]');
          if (anchorRadio) { anchorRadio.checked = true; }
        }
        renderSectionCheckboxes(rEntry.data, exSync.sections || null);
      } else {
        var initStart = (clipObj && clipObj.st) ? (root.LindyRoutineVisualizer.parseTimeSec(clipObj.st) || 0) : 0;
        startTimeInput.value = String(initStart);
        bpmInput.value = String(rEntry.data.default_bpm || 160);
        renderSectionCheckboxes(rEntry.data, null);
      }
    }

    populateClipDropdown(clipFilterEl ? clipFilterEl.value : "");
    remountKaraokePreview();
    renderTapsList();
  }

  if (clipSelectEl) {
    clipSelectEl.addEventListener("change", function() { handleClipOrRoutineChange(true); });
  }
  if (routineSelectEl) {
    routineSelectEl.addEventListener("change", function() { handleClipOrRoutineChange(false); });
  }

  [startTimeInput, bpmInput, lookaheadSelect].forEach(function(el) {
    if (!el) { return; }
    el.addEventListener("input", function() {
      if (karaokeController) {
        karaokeController.updateSync(buildCurrentSyncObject());
      }
    });
    el.addEventListener("change", function() {
      if (karaokeController) {
        karaokeController.updateSync(buildCurrentSyncObject());
      }
    });
  });

  form.querySelectorAll('input[name="syncFitMode"]').forEach(function(rad) {
    rad.addEventListener("change", function() {
      if (karaokeController) {
        karaokeController.updateSync(buildCurrentSyncObject());
      }
    });
  });

  form.querySelectorAll("[data-nudge]").forEach(function(btn) {
    btn.addEventListener("click", function() {
      var delta = parseFloat(btn.getAttribute("data-nudge")) || 0;
      var nextVal = Math.max(0, Math.round(((parseFloat(startTimeInput.value) || 0) + delta) * 100) / 100);
      startTimeInput.value = String(nextVal);
      if (karaokeController) {
        karaokeController.updateSync(buildCurrentSyncObject());
      }
    });
  });

  var btnSetBeat1Now = document.getElementById("btnSetBeat1Now");
  if (btnSetBeat1Now) {
    btnSetBeat1Now.onclick = function() {
      if (ytPlayer && typeof ytPlayer.getCurrentTime === "function") {
        startTimeInput.value = String(Math.max(0, Math.round(ytPlayer.getCurrentTime() * 100) / 100));
        if (karaokeController) {
          karaokeController.updateSync(buildCurrentSyncObject());
        }
      }
    };
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    return Promise.resolve();
  }

  var btnCopySyncYaml = document.getElementById("btnCopySyncYaml");
  if (btnCopySyncYaml) {
    btnCopySyncYaml.onclick = function() {
      var yamlText = serializeRoutineSyncYaml(buildCurrentSyncObject(), true);
      copyText(yamlText).then(function() {
        btnCopySyncYaml.textContent = "\u2713 Copied routine_sync YAML!";
        setTimeout(function() { btnCopySyncYaml.textContent = "\ud83d\udccb Copy routine_sync YAML"; }, 1800);
      });
    };
  }

  // URL Query Parameter Prefill (?clip=... & ?routine=...)
  var params = new URLSearchParams(root.location ? root.location.search : "");
  var qClip = (params.get("clip") || "").replace(/^\/+|\/+$/g, "").replace(/^clips\//, "").replace(/\.md$/i, "");
  var qRoutine = (params.get("routine") || "").replace(/^\/+|\/+$/g, "").replace(/^routines\//, "");
  if (qRoutine && availableRoutines[qRoutine] && routineSelectEl) {
    routineSelectEl.value = qRoutine;
  }
  var prefillClipObj = qClip ? (clipById[qClip] || clipByAlias[qClip.toLowerCase()] || null) : null;
  if (prefillClipObj && clipSelectEl) {
    clipSelectEl.value = prefillClipObj.id;
    handleClipOrRoutineChange(!qRoutine);
  } else if (qRoutine && routineSelectEl && routineSelectEl.value) {
    handleClipOrRoutineChange(false);
  }

  // Submission Actions (Tab 1 Email / Tab 2 GitHub Issue + CC-BY-NC-SA 4.0)
  var tabEmailBtn = document.getElementById("tabEmailBtn");
  var tabGithubBtn = document.getElementById("tabGithubBtn");
  var panelEmail = document.getElementById("panelEmail");
  var panelGithub = document.getElementById("panelGithub");
  if (tabEmailBtn && tabGithubBtn) {
    var setSubTab = function(isEmail) {
      tabEmailBtn.classList.toggle("active", isEmail);
      tabEmailBtn.setAttribute("aria-selected", String(isEmail));
      tabGithubBtn.classList.toggle("active", !isEmail);
      tabGithubBtn.setAttribute("aria-selected", String(!isEmail));
      panelEmail.classList.toggle("active", isEmail);
      panelGithub.classList.toggle("active", !isEmail);
    };
    tabEmailBtn.onclick = function() { setSubTab(true); };
    tabGithubBtn.onclick = function() { setSubTab(false); };
  }

  var ccLicense = document.getElementById("ccLicense");
  var licenseBox = document.getElementById("licenseBox");
  var licenseWarning = document.getElementById("licenseWarning");
  var statusAlert = document.getElementById("statusAlert");
  var subButtons = [
    document.getElementById("btnEmailClient"),
    document.getElementById("btnGmailWeb"),
    document.getElementById("btnCopyTemplate"),
    document.getElementById("btnGithubIssue")
  ].filter(Boolean);

  function syncLicenseUI() {
    var agreed = Boolean(ccLicense && ccLicense.checked);
    if (licenseBox) { licenseBox.classList.toggle("agreed", agreed); }
    if (licenseWarning && agreed) { licenseWarning.style.display = "none"; }
    subButtons.forEach(function(b) { b.disabled = !agreed; });
  }
  if (ccLicense) {
    ccLicense.onchange = syncLicenseUI;
    syncLicenseUI();
  }

  function showAlert(msg, type) {
    if (!statusAlert) { return; }
    statusAlert.className = "submission-alert submission-alert-" + type;
    statusAlert.textContent = msg;
    statusAlert.style.display = "block";
    statusAlert.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function validateAndBuildSubmission() {
    form.querySelectorAll(".submission-input, .submission-select").forEach(function(el) {
      el.classList.remove("has-error");
    });
    form.querySelectorAll(".field-error-msg").forEach(function(el) {
      el.style.display = "none";
    });

    var ok = true;
    var contrib = contributorInput ? contributorInput.value.trim() : "";
    if (!contrib) {
      contributorInput.classList.add("has-error");
      document.getElementById("err-contributorName").style.display = "block";
      ok = false;
    }

    var cid = clipSelectEl ? clipSelectEl.value.trim() : "";
    var clipObj = clipById[cid];
    if (!cid || !clipObj) {
      clipSelectEl.classList.add("has-error");
      document.getElementById("err-syncClipSelect").style.display = "block";
      ok = false;
    }

    var rid = routineSelectEl ? routineSelectEl.value.trim() : "";
    var rEntry = availableRoutines[rid];
    if (!rid || !rEntry) {
      routineSelectEl.classList.add("has-error");
      document.getElementById("err-syncRoutineSelect").style.display = "block";
      ok = false;
    }

    var syncData = buildCurrentSyncObject();
    if (syncData.bpm < 40 || syncData.bpm > 350) {
      bpmInput.classList.add("has-error");
      ok = false;
    }

    if (!ccLicense || !ccLicense.checked) {
      if (licenseWarning) { licenseWarning.style.display = "block"; }
      ok = false;
    }

    if (!ok) {
      showAlert("Please complete the highlighted required fields and accept the CC-BY-NC-SA 4.0 license agreement.", "warning");
      return null;
    }

    if (rEntry.isLocalDraft) {
      showAlert("Heads up: \"" + rEntry.title + "\" is currently a local browser draft. Please also submit the Routine Sequence from the Routine Sequence Editor so the repository has _data/routines/" + rid + ".yml!", "warning");
    } else if (statusAlert) {
      statusAlert.style.display = "none";
    }

    try { root.localStorage.setItem(CONTRIBUTOR_STORAGE_KEY, contrib); } catch (e) {}

    var syncYamlBody = serializeRoutineSyncYaml(syncData, false).trim();
    var summary = "Calibrate routine sync for " + clipObj.title + " (" + cid + ")";
    var notes = (document.getElementById("syncNotes") || {}).value || "";
    var metaLines = [
      "Submission-Type: routine-sync",
      "Contributor-Name: " + contrib,
      "Existing-Clip: " + cid,
      "Routine-ID: " + rid,
      "Summary: " + summary
    ];

    var payload = [
      "Please send this message as-is. Do not alter the section markers below.",
      "",
      "---LICENSE AGREEMENT---",
      "I hereby license my submission under the Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC-BY-NC-SA 4.0) license and confirm I have the legal right to submit this content.",
      "License-Identifier: CC-BY-NC-SA-4.0",
      "Agreed: YES",
      "Timestamp: " + new Date().toISOString(),
      "",
      "---METADATA---",
      metaLines.join("\n"),
      "",
      "---SUGGESTED CONTENT---",
      notes.trim() || "Calibrate Karaoke choreography sync (" + rid + ") for clip " + cid + ".",
      "",
      "---ROUTINE SYNC YAML---",
      syncYamlBody,
      "---END SUBMISSION---"
    ].join("\n");

    return {
      summary: summary,
      subject: "[Site Suggestion] " + summary,
      payload: payload,
      labels: "content-suggestion,routine-sync"
    };
  }

  function showManualFallback(subject, payload) {
    var subEl = document.getElementById("manualSubject");
    var prevEl = document.getElementById("payloadPreview");
    var instEl = document.getElementById("manualInstructions");
    if (subEl) { subEl.textContent = subject; }
    if (prevEl) { prevEl.textContent = payload; }
    if (instEl) {
      instEl.style.display = "block";
      instEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  var btnEmail = document.getElementById("btnEmailClient");
  if (btnEmail) {
    btnEmail.onclick = function(e) {
      e.preventDefault();
      var sub = validateAndBuildSubmission();
      if (!sub) { return; }
      var mailto = "mailto:" + encodeURIComponent(siteEmail) + "?subject=" + encodeURIComponent(sub.subject) + "&body=" + encodeURIComponent(sub.payload);
      if (mailto.length > 1950) {
        copyText(sub.payload).then(function() {
          showAlert("Copied submission payload to clipboard—paste into your email body!", "warning");
        });
        showManualFallback(sub.subject, sub.payload);
        root.location.href = "mailto:" + encodeURIComponent(siteEmail) + "?subject=" + encodeURIComponent(sub.subject);
      } else {
        root.location.href = mailto;
      }
    };
  }

  var btnGmail = document.getElementById("btnGmailWeb");
  if (btnGmail) {
    btnGmail.onclick = function(e) {
      e.preventDefault();
      var sub = validateAndBuildSubmission();
      if (!sub) { return; }
      var gUrl = "https://mail.google.com/mail/?view=cm&fs=1&to=" + encodeURIComponent(siteEmail) + "&su=" + encodeURIComponent(sub.subject) + "&body=" + encodeURIComponent(sub.payload);
      root.open(gUrl, "_blank", "noopener,noreferrer");
    };
  }

  var btnCopySub = document.getElementById("btnCopyTemplate");
  if (btnCopySub) {
    btnCopySub.onclick = function(e) {
      e.preventDefault();
      var sub = validateAndBuildSubmission();
      if (!sub) { return; }
      copyText(sub.payload).then(function() {
        showAlert("Submission template copied to your clipboard!", "success");
        showManualFallback(sub.subject, sub.payload);
      });
    };
  }

  var btnGithub = document.getElementById("btnGithubIssue");
  if (btnGithub) {
    btnGithub.onclick = function(e) {
      e.preventDefault();
      var sub = validateAndBuildSubmission();
      if (!sub) { return; }
      var ghUrl = "https://github.com/" + githubRepo + "/issues/new?title=" + encodeURIComponent(sub.subject) + "&body=" + encodeURIComponent(sub.payload) + "&labels=" + encodeURIComponent(sub.labels);
      if (ghUrl.length > 7500) {
        copyText(sub.payload).then(function() {
          showAlert("Payload copied to clipboard—paste into the GitHub Issue description!", "warning");
        });
        showManualFallback(sub.subject, sub.payload);
        root.open("https://github.com/" + githubRepo + "/issues/new?title=" + encodeURIComponent(sub.subject) + "&labels=" + encodeURIComponent(sub.labels), "_blank", "noopener,noreferrer");
      } else {
        root.open(ghUrl, "_blank", "noopener,noreferrer");
      }
    };
  }
})(typeof window !== "undefined" ? window : globalThis);
