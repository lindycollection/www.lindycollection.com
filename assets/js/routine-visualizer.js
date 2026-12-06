(function(root) {
  "use strict";

  function escapeHtml(str) {
    return String(str === null || str === undefined ? "" : str)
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

  function posNumber(val, fallback) {
    var n = Number(val);
    return (isFinite(n) && n > 0) ? n : fallback;
  }

  function posInt(val, fallback) {
    var n = parseInt(val, 10);
    return (isFinite(n) && n > 0) ? n : fallback;
  }

  function parseTimeSec(val) {
    if (val === null || val === undefined || val === "" || typeof val === "boolean") {
      return null;
    }
    if (typeof val === "number") {
      return isFinite(val) ? val : null;
    }
    var s = String(val).trim().replace(/s$/i, "");
    if (!s) {
      return null;
    }
    if (/^\d+(?:\.\d+)?$/.test(s)) {
      return parseFloat(s);
    }
    if (s.indexOf(":") !== -1) {
      var parts = s.split(":");
      if (parts.length === 2) {
        return (parseInt(parts[0], 10) || 0) * 60 + (parseFloat(parts[1]) || 0);
      }
      if (parts.length === 3) {
        return (parseInt(parts[0], 10) || 0) * 3600 +
          (parseInt(parts[1], 10) || 0) * 60 +
          (parseFloat(parts[2]) || 0);
      }
    }
    return null;
  }

  function formatTimeSec(sec) {
    var s = Math.max(0, Number(sec) || 0);
    var whole = Math.floor(s);
    var hrs = Math.floor(whole / 3600);
    var mins = Math.floor((whole % 3600) / 60);
    var secs = whole % 60;
    var pad = function(n) { return n < 10 ? "0" + n : String(n); };
    if (hrs > 0) {
      return hrs + ":" + pad(mins) + ":" + pad(secs);
    }
    return mins + ":" + pad(secs);
  }

  function resolveMoveLink(entry, moveName, catalogLookup) {
    if (!catalogLookup) {
      return null;
    }
    if (entry && entry.link === false) {
      return null;
    }
    if (entry && entry.url) {
      return String(entry.url);
    }
    var jazzMap = catalogLookup.jazz || {};
    var aerialsMap = catalogLookup.aerials || {};
    var byTitle = catalogLookup.byTitle || {};

    if (entry && entry.jazz) {
      var jRaw = String(entry.jazz).trim();
      var jSlugU = slugify(jRaw, "_");
      var jSlugD = slugify(jRaw, "-");
      if (jazzMap[jRaw]) { return jazzMap[jRaw]; }
      if (jazzMap[jSlugU]) { return jazzMap[jSlugU]; }
      if (jazzMap[jSlugD]) { return jazzMap[jSlugD]; }
    }
    if (entry && entry.aerial) {
      var aRaw = String(entry.aerial).trim();
      var aSlugD = slugify(aRaw, "-");
      var aSlugU = slugify(aRaw, "_");
      if (aerialsMap[aRaw]) { return aerialsMap[aRaw]; }
      if (aerialsMap[aSlugD]) { return aerialsMap[aSlugD]; }
      if (aerialsMap[aSlugU]) { return aerialsMap[aSlugU]; }
    }
    if (moveName) {
      var normTitle = String(moveName).trim().toLowerCase();
      if (byTitle[normTitle]) { return byTitle[normTitle]; }
      var mU = slugify(moveName, "_");
      var mD = slugify(moveName, "-");
      if (jazzMap[mU]) { return jazzMap[mU]; }
      if (jazzMap[mD]) { return jazzMap[mD]; }
      if (aerialsMap[mD]) { return aerialsMap[mD]; }
      if (aerialsMap[mU]) { return aerialsMap[mU]; }
    }
    return null;
  }

  function normalizeRoutine(rawRoutine, catalogLookup, syncOpts) {
    var raw = rawRoutine || {};
    var beatsPerBar = posNumber(raw.beats_per_bar, 8);
    var defaultBarsPerPhrase = posInt(raw.bars_per_phrase, 4);
    var defaultBpm = raw.default_bpm ? posNumber(raw.default_bpm, null) : null;

    var rawSections = [];
    if (Array.isArray(raw.sections) && raw.sections.length > 0) {
      rawSections = raw.sections;
    } else if (Array.isArray(raw.bars) && raw.bars.length > 0) {
      rawSections = [{
        id: "main",
        title: "",
        bars_per_phrase: defaultBarsPerPhrase,
        phrase_labels: raw.phrase_labels || [],
        bars: raw.bars
      }];
    }

    var selectedRawSections = rawSections.slice();
    if (syncOpts && Array.isArray(syncOpts.sections) && syncOpts.sections.length > 0) {
      var secById = {};
      for (var si = 0; si < rawSections.length; si++) {
        var rs = rawSections[si] || {};
        var rsId = String(rs.id || slugify(rs.title || ("section_" + (si + 1)), "_"));
        secById[rsId] = rs;
      }
      var filtered = [];
      for (var fi = 0; fi < syncOpts.sections.length; fi++) {
        var reqId = String(syncOpts.sections[fi] || "").trim();
        var match = secById[reqId] || secById[slugify(reqId, "_")];
        if (match) {
          filtered.push(match);
        }
      }
      if (filtered.length > 0) {
        selectedRawSections = filtered;
      }
    }

    var hasMultipleNamedSections = selectedRawSections.length > 1 ||
      (selectedRawSections.length === 1 && Boolean(selectedRawSections[0] && selectedRawSections[0].title));

    var sections = [];
    var allBars = [];
    var allItems = [];
    var notes = [];
    var cumulativeBeat = 0;
    var globalBarNum = 0;
    var globalPhraseIdx = 0;

    for (var sIdx = 0; sIdx < selectedRawSections.length; sIdx++) {
      var secRaw = selectedRawSections[sIdx] || {};
      var secTitle = String(secRaw.title || "").trim();
      var secId = String(secRaw.id || slugify(secTitle || ("section_" + (sIdx + 1)), "_"));
      var secBpp = posInt(secRaw.bars_per_phrase, defaultBarsPerPhrase);
      var phraseLabels = Array.isArray(secRaw.phrase_labels) ? secRaw.phrase_labels : [];
      var secBarsRaw = Array.isArray(secRaw.bars) ? secRaw.bars : [];

      var secStartBeat = cumulativeBeat;
      var phrases = [];
      var curPhraseBars = [];

      var flushPhrase = function() {
        if (curPhraseBars.length === 0) {
          return;
        }
        var pNumInSec = phrases.length + 1;
        globalPhraseIdx += 1;
        var pLabel = phraseLabels[pNumInSec - 1] !== undefined && phraseLabels[pNumInSec - 1] !== null && String(phraseLabels[pNumInSec - 1]).trim() !== ""
          ? String(phraseLabels[pNumInSec - 1]).trim()
          : ("P" + pNumInSec);
        var pStart = curPhraseBars[0].startBeat;
        var pEnd = curPhraseBars[curPhraseBars.length - 1].endBeat;
        for (var bi = 0; bi < curPhraseBars.length; bi++) {
          curPhraseBars[bi].phraseNum = pNumInSec;
          curPhraseBars[bi].globalPhraseIdx = globalPhraseIdx;
          curPhraseBars[bi].barInPhrase = bi + 1;
          for (var ii = 0; ii < curPhraseBars[bi].items.length; ii++) {
            var it = curPhraseBars[bi].items[ii];
            it.phraseNum = pNumInSec;
            it.barInPhrase = bi + 1;
            if (it.note) {
              var locPrefix = hasMultipleNamedSections && secTitle ? (secTitle + " \u00b7 ") : "";
              var splitSuffix = it.countRange ? (", Beats " + it.countRange) : "";
              notes.push({
                barNum: curPhraseBars[bi].barNum,
                itemIdx: it.itemIdx,
                sectionTitle: secTitle,
                phraseNum: pNumInSec,
                barInPhrase: bi + 1,
                countRange: it.countRange || "",
                move: it.move,
                note: it.note,
                startBeat: it.startBeat,
                locationLabel: locPrefix + "Phrase " + pNumInSec + ", Bar " + (bi + 1) + splitSuffix + " (" + it.move + ")"
              });
            }
          }
        }
        phrases.push({
          phraseNum: pNumInSec,
          globalPhraseIdx: globalPhraseIdx,
          label: pLabel,
          barsPerPhrase: secBpp,
          phraseUnits: secBpp * 4,
          startBeat: pStart,
          endBeat: pEnd,
          bars: curPhraseBars
        });
        curPhraseBars = [];
      };

      for (var bIdx = 0; bIdx < secBarsRaw.length; bIdx++) {
        var bEntry = secBarsRaw[bIdx];
        if (bEntry === null || bEntry === undefined) {
          continue;
        }
        globalBarNum += 1;
        var isObj = typeof bEntry === "object" && !Array.isArray(bEntry);
        var barBeats = isObj ? posNumber(bEntry.beats, beatsPerBar) : beatsPerBar;
        var barSpan = Math.max(1, Math.round((barBeats / beatsPerBar) * 4));
        var barStartBeat = cumulativeBeat;
        var barEndBeat = barStartBeat + barBeats;
        var barItems = [];

        if (isObj && Array.isArray(bEntry.splits) && bEntry.splits.length > 0) {
          var offsetInBar = 0;
          for (var spIdx = 0; spIdx < bEntry.splits.length; spIdx++) {
            var sp = bEntry.splits[spIdx];
            var spIsObj = typeof sp === "object" && sp !== null;
            var spMove = spIsObj ? String(sp.move || sp.title || "").trim() : String(sp || "").trim();
            var spBeats = spIsObj ? posNumber(sp.beats, barBeats / bEntry.splits.length) : (barBeats / bEntry.splits.length);
            var spStartBeat = barStartBeat + offsetInBar;
            var spEndBeat = spStartBeat + spBeats;
            var cStart = Math.round(offsetInBar + 1);
            var cEnd = Math.round(offsetInBar + spBeats);
            var countRange = cStart === cEnd ? String(cStart) : (cStart + "\u2013" + cEnd);
            var spUrl = resolveMoveLink(spIsObj ? sp : null, spMove, catalogLookup);
            var spNote = spIsObj && sp.note ? String(sp.note).trim() : "";
            var itemObj = {
              itemIdx: allItems.length,
              barNum: globalBarNum,
              barIdx: allBars.length,
              sectionIdx: sIdx,
              sectionTitle: secTitle,
              phraseNum: 1,
              barInPhrase: 1,
              isSplit: true,
              countRange: countRange,
              move: spMove || "\u2014",
              url: spUrl,
              jazz: spIsObj && sp.jazz ? String(sp.jazz).trim() : "",
              aerial: spIsObj && sp.aerial ? String(sp.aerial).trim() : "",
              note: spNote,
              beats: spBeats,
              startBeat: spStartBeat,
              endBeat: spEndBeat
            };
            barItems.push(itemObj);
            allItems.push(itemObj);
            offsetInBar += spBeats;
          }
        } else {
          var mvName = isObj ? String(bEntry.move || bEntry.title || "").trim() : String(bEntry).trim();
          var mvUrl = resolveMoveLink(isObj ? bEntry : null, mvName, catalogLookup);
          var mvNote = isObj && bEntry.note ? String(bEntry.note).trim() : "";
          var singleItem = {
            itemIdx: allItems.length,
            barNum: globalBarNum,
            barIdx: allBars.length,
            sectionIdx: sIdx,
            sectionTitle: secTitle,
            phraseNum: 1,
            barInPhrase: 1,
            isSplit: false,
            countRange: "",
            move: mvName || "\u2014",
            url: mvUrl,
            jazz: isObj && bEntry.jazz ? String(bEntry.jazz).trim() : "",
            aerial: isObj && bEntry.aerial ? String(bEntry.aerial).trim() : "",
            note: mvNote,
            beats: barBeats,
            startBeat: barStartBeat,
            endBeat: barEndBeat
          };
          barItems.push(singleItem);
          allItems.push(singleItem);
        }

        cumulativeBeat = barEndBeat;
        var barObj = {
          barNum: globalBarNum,
          barIdx: allBars.length,
          sectionIdx: sIdx,
          sectionTitle: secTitle,
          phraseNum: 1,
          globalPhraseIdx: 1,
          barInPhrase: 1,
          beats: barBeats,
          barSpan: barSpan,
          phraseBreak: Boolean(isObj && bEntry.phrase_break),
          startBeat: barStartBeat,
          endBeat: barEndBeat,
          items: barItems
        };
        allBars.push(barObj);
        curPhraseBars.push(barObj);

        if (curPhraseBars.length >= secBpp || barObj.phraseBreak) {
          flushPhrase();
        }
      }

      flushPhrase();

      if (phrases.length > 0) {
        sections.push({
          sectionIdx: sIdx,
          id: secId,
          title: secTitle,
          barsPerPhrase: secBpp,
          startBeat: secStartBeat,
          endBeat: cumulativeBeat,
          barCount: phrases.reduce(function(acc, p) { return acc + p.bars.length; }, 0),
          phrases: phrases
        });
      }
    }

    return {
      title: String(raw.title || "").trim(),
      beatsPerBar: beatsPerBar,
      barsPerPhrase: defaultBarsPerPhrase,
      defaultBpm: defaultBpm,
      totalBars: allBars.length,
      totalBeats: cumulativeBeat,
      hasMultipleNamedSections: hasMultipleNamedSections,
      sections: sections,
      bars: allBars,
      items: allItems,
      notes: notes
    };
  }

  function buildTimeMap(normalized, sync) {
    var s = sync || {};
    var bars = (normalized && normalized.bars) || [];
    var totalBeats = (normalized && normalized.totalBeats) || 0;
    var explicitBpm = s.bpm ? posNumber(s.bpm, null) : null;
    var baseBpm = explicitBpm || (normalized && normalized.defaultBpm) || 160;
    var baseSecPerBeat = 60 / baseBpm;
    var startSec = parseTimeSec(s.start_time);
    if (startSec === null) {
      startSec = 0;
    }

    var rawAnchors = Array.isArray(s.anchors) ? s.anchors : [];
    var pts = [];
    for (var i = 0; i < rawAnchors.length; i++) {
      var a = rawAnchors[i];
      if (!a || typeof a !== "object") {
        continue;
      }
      var tVal = parseTimeSec(a.time);
      if (tVal === null) {
        continue;
      }
      var beatVal = null;
      if (a.beat !== undefined && a.beat !== null && isFinite(Number(a.beat))) {
        beatVal = Number(a.beat);
      } else if (a.bar !== undefined && a.bar !== null) {
        var bNum = parseInt(a.bar, 10);
        if (bNum >= 1 && bNum <= bars.length) {
          beatVal = bars[bNum - 1].startBeat;
        } else if (bNum === bars.length + 1) {
          beatVal = totalBeats;
        }
      }
      if (beatVal !== null) {
        pts.push({ beat: beatVal, time: tVal });
      }
    }

    pts.sort(function(p1, p2) { return p1.beat - p2.beat; });
    var cleanPts = [];
    for (var k = 0; k < pts.length; k++) {
      if (cleanPts.length === 0) {
        cleanPts.push(pts[k]);
      } else {
        var prev = cleanPts[cleanPts.length - 1];
        if (pts[k].beat > prev.beat && pts[k].time > prev.time) {
          cleanPts.push(pts[k]);
        }
      }
    }

    if (cleanPts.length === 0) {
      cleanPts.push({ beat: 0, time: startSec });
    }

    var preSlope = explicitBpm ? (60 / explicitBpm) : (
      cleanPts.length >= 2
        ? (cleanPts[1].time - cleanPts[0].time) / (cleanPts[1].beat - cleanPts[0].beat)
        : baseSecPerBeat
    );
    var postSlope = explicitBpm ? (60 / explicitBpm) : (
      cleanPts.length >= 2
        ? (cleanPts[cleanPts.length - 1].time - cleanPts[cleanPts.length - 2].time) /
          (cleanPts[cleanPts.length - 1].beat - cleanPts[cleanPts.length - 2].beat)
        : baseSecPerBeat
    );

    function beatAtTime(t) {
      var time = Number(t) || 0;
      var first = cleanPts[0];
      if (time <= first.time) {
        return first.beat + (time - first.time) / preSlope;
      }
      var last = cleanPts[cleanPts.length - 1];
      if (time >= last.time) {
        return last.beat + (time - last.time) / postSlope;
      }
      var lo = 0;
      var hi = cleanPts.length - 2;
      while (lo <= hi) {
        var mid = (lo + hi) >> 1;
        if (time < cleanPts[mid].time) {
          hi = mid - 1;
        } else if (time >= cleanPts[mid + 1].time) {
          lo = mid + 1;
        } else {
          lo = mid;
          break;
        }
      }
      var pA = cleanPts[lo];
      var pB = cleanPts[lo + 1];
      return pA.beat + ((time - pA.time) / (pB.time - pA.time)) * (pB.beat - pA.beat);
    }

    function timeAtBeat(b) {
      var beat = Number(b) || 0;
      var first = cleanPts[0];
      if (beat <= first.beat) {
        return first.time + (beat - first.beat) * preSlope;
      }
      var last = cleanPts[cleanPts.length - 1];
      if (beat >= last.beat) {
        return last.time + (beat - last.beat) * postSlope;
      }
      var lo = 0;
      var hi = cleanPts.length - 2;
      while (lo <= hi) {
        var mid = (lo + hi) >> 1;
        if (beat < cleanPts[mid].beat) {
          hi = mid - 1;
        } else if (beat >= cleanPts[mid + 1].beat) {
          lo = mid + 1;
        } else {
          lo = mid;
          break;
        }
      }
      var pA = cleanPts[lo];
      var pB = cleanPts[lo + 1];
      return pA.time + ((beat - pA.beat) / (pB.beat - pA.beat)) * (pB.time - pA.time);
    }

    return {
      beatAtTime: beatAtTime,
      timeAtBeat: timeAtBeat,
      anchors: cleanPts,
      bpm: baseBpm,
      startTime: timeAtBeat(0)
    };
  }

  function computeKaraokeState(normalized, timeMap, currentTimeSec, lookaheadBeats) {
    var items = (normalized && normalized.items) || [];
    var bars = (normalized && normalized.bars) || [];
    var totalBeats = (normalized && normalized.totalBeats) || 0;
    var lookahead = Math.max(0, Number(lookaheadBeats) || 0);
    var beat = timeMap.beatAtTime(currentTimeSec);

    if (items.length === 0 || totalBeats <= 0) {
      return {
        phase: "empty",
        beat: beat,
        activeItemIdx: -1,
        activeBarIdx: -1,
        beatInBar: null,
        countInNumber: null,
        itemProgressPct: 0,
        upcomingItemIdx: -1,
        upcomingIsChange: false
      };
    }

    if (beat < -4) {
      return {
        phase: "before",
        beat: beat,
        activeItemIdx: -1,
        activeBarIdx: -1,
        beatInBar: null,
        countInNumber: null,
        itemProgressPct: 0,
        upcomingItemIdx: -1,
        upcomingIsChange: false
      };
    }

    if (beat < 0) {
      var countInNum = Math.min(8, Math.max(5, Math.floor(beat) + 9));
      var preUpcoming = (lookahead > 0 && (beat + lookahead) >= 0) ? 0 : -1;
      return {
        phase: "countin",
        beat: beat,
        activeItemIdx: -1,
        activeBarIdx: -1,
        beatInBar: null,
        countInNumber: countInNum,
        itemProgressPct: 0,
        upcomingItemIdx: preUpcoming,
        upcomingIsChange: preUpcoming === 0
      };
    }

    if (beat >= totalBeats) {
      return {
        phase: "after",
        beat: beat,
        activeItemIdx: -1,
        activeBarIdx: -1,
        beatInBar: null,
        countInNumber: null,
        itemProgressPct: 100,
        upcomingItemIdx: -1,
        upcomingIsChange: false
      };
    }

    var lo = 0;
    var hi = items.length - 1;
    var activeIdx = 0;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      if (beat < items[mid].startBeat) {
        hi = mid - 1;
      } else if (beat >= items[mid].endBeat) {
        lo = mid + 1;
      } else {
        activeIdx = mid;
        break;
      }
    }

    var activeItem = items[activeIdx];
    var activeBar = bars[activeItem.barIdx];
    var beatInBar = Math.min(Math.round(activeBar.beats), Math.max(1, Math.floor(beat - activeBar.startBeat) + 1));
    var pct = Math.max(0, Math.min(100, ((beat - activeItem.startBeat) / activeItem.beats) * 100));

    var upcomingIdx = -1;
    var upcomingIsChange = false;
    if (lookahead > 0 && activeIdx + 1 < items.length) {
      var nextItem = items[activeIdx + 1];
      if ((beat + lookahead) >= nextItem.startBeat) {
        upcomingIdx = activeIdx + 1;
        upcomingIsChange = nextItem.move.toLowerCase() !== activeItem.move.toLowerCase();
      }
    }

    return {
      phase: "playing",
      beat: beat,
      activeItemIdx: activeIdx,
      activeBarIdx: activeItem.barIdx,
      beatInBar: beatInBar,
      countInNumber: null,
      itemProgressPct: pct,
      upcomingItemIdx: upcomingIdx,
      upcomingIsChange: upcomingIsChange
    };
  }

  function fitLinearBpmFromBarTaps(bars, barTaps, fallbackBpm) {
    var defBpm = posNumber(fallbackBpm, 160);
    var valid = [];
    if (Array.isArray(barTaps)) {
      for (var i = 0; i < barTaps.length; i++) {
        var tap = barTaps[i];
        if (!tap) {
          continue;
        }
        var bNum = parseInt(tap.bar, 10);
        var tSec = parseTimeSec(tap.time);
        if (bNum >= 1 && bNum <= bars.length && tSec !== null) {
          valid.push({ bar: bNum, beat: bars[bNum - 1].startBeat, time: tSec });
        }
      }
    }
    valid.sort(function(a, b) { return a.beat - b.beat; });
    if (valid.length === 0) {
      return { start_time: 0, bpm: defBpm, rmsMs: 0, maxAbsMs: 0, count: 0 };
    }
    if (valid.length === 1) {
      var s0 = valid[0].time - valid[0].beat * (60 / defBpm);
      return {
        start_time: Math.max(0, Math.round(s0 * 100) / 100),
        bpm: defBpm,
        rmsMs: 0,
        maxAbsMs: 0,
        count: 1
      };
    }

    var n = valid.length;
    var sumX = 0;
    var sumY = 0;
    for (var j = 0; j < n; j++) {
      sumX += valid[j].beat;
      sumY += valid[j].time;
    }
    var meanX = sumX / n;
    var meanY = sumY / n;
    var num = 0;
    var den = 0;
    for (var k = 0; k < n; k++) {
      var dx = valid[k].beat - meanX;
      var dy = valid[k].time - meanY;
      num += dx * dy;
      den += dx * dx;
    }
    var slope = den > 0 ? (num / den) : (60 / defBpm);
    if (slope <= 0.05) {
      slope = 60 / defBpm;
    }
    var intercept = meanY - slope * meanX;
    var bpm = 60 / slope;

    var sqErrSum = 0;
    var maxAbsMs = 0;
    for (var m = 0; m < n; m++) {
      var pred = intercept + slope * valid[m].beat;
      var errMs = Math.abs(valid[m].time - pred) * 1000;
      sqErrSum += errMs * errMs;
      if (errMs > maxAbsMs) {
        maxAbsMs = errMs;
      }
    }
    var rmsMs = Math.sqrt(sqErrSum / n);

    return {
      start_time: Math.round(intercept * 100) / 100,
      bpm: Math.round(bpm * 10) / 10,
      rmsMs: Math.round(rmsMs),
      maxAbsMs: Math.round(maxAbsMs),
      count: n
    };
  }

  function renderChartHTML(normalized, opts) {
    var options = opts || {};
    var isKaraoke = options.mode === "karaoke";
    var lookaheadDefault = options.lookaheadBeats !== undefined ? Number(options.lookaheadBeats) : 2;
    var heading = options.heading !== undefined ? options.heading : "Choreography Sequence";

    if (!normalized || !normalized.bars || normalized.bars.length === 0) {
      return '<div class="routine-viz routine-viz--empty"><p style="color:#64748b;margin:0;">No bars defined yet.</p></div>';
    }

    var html = [];
    html.push('<div class="routine-viz' + (isKaraoke ? " routine-viz--karaoke" : "") + '">');

    if (isKaraoke) {
      html.push('<div class="routine-teleprompter" role="status" aria-live="polite">');
      html.push('<div class="routine-teleprompter__main">');
      html.push('<span class="routine-teleprompter__beat" data-role="beat-badge">Ready</span>');
      html.push('<div class="routine-teleprompter__slot">');
      html.push('<span class="routine-teleprompter__kicker" data-role="now-kicker">Now</span>');
      html.push('<span class="routine-teleprompter__now" data-role="now-move">Press Play to start synced choreography</span>');
      html.push('</div>');
      html.push('<div class="routine-teleprompter__slot">');
      html.push('<span class="routine-teleprompter__kicker">Up Next</span>');
      html.push('<span class="routine-teleprompter__next" data-role="next-move">' + escapeHtml(normalized.items[0] ? normalized.items[0].move : "\u2014") + '</span>');
      html.push('</div>');
      html.push('</div>');
      html.push('<div class="routine-teleprompter__controls">');
      html.push('<label class="routine-teleprompter__label">Cue ');
      html.push('<select class="routine-teleprompter__select" data-role="lookahead-select" aria-label="Proactive next move lookahead">');
      var cueOpts = [
        { v: 0, l: "Off" },
        { v: 2, l: "2 beats" },
        { v: 4, l: "4 beats" }
      ];
      for (var ci = 0; ci < cueOpts.length; ci++) {
        var selAttr = cueOpts[ci].v === lookaheadDefault ? " selected" : "";
        html.push('<option value="' + cueOpts[ci].v + '"' + selAttr + '>' + cueOpts[ci].l + '</option>');
      }
      html.push('</select></label>');
      html.push('<label class="routine-teleprompter__label"><input type="checkbox" data-role="autoscroll-toggle" checked> Follow</label>');
      html.push('</div>');
      html.push('</div>');
    }

    if (heading !== false) {
      html.push('<div class="routine-viz__header">');
      html.push('<h2 class="routine-viz__heading">' + escapeHtml(heading) + '</h2>');
      html.push('<div class="routine-viz__meta">');
      html.push('<span class="routine-viz__badge">' + normalized.beatsPerBar + ' counts/bar</span>');
      html.push('<span>' + normalized.totalBars + (normalized.totalBars === 1 ? " bar" : " bars") + '</span>');
      if (isKaraoke) {
        html.push('<span>\u00b7 Click any bar to jump, or \ud83d\udd01 to loop</span>');
      }
      html.push('</div>');
      html.push('</div>');
    }

    html.push('<div class="routine-viz__scroll-area" data-role="karaoke-scroll">');

    for (var sIdx = 0; sIdx < normalized.sections.length; sIdx++) {
      var sec = normalized.sections[sIdx];
      html.push('<div class="routine-viz__section" data-section-idx="' + sIdx + '">');
      if (sec.title || isKaraoke) {
        html.push('<div class="routine-viz__section-head">');
        html.push('<h3 class="routine-viz__section-title">' + escapeHtml(sec.title || "Routine") + '</h3>');
        if (isKaraoke) {
          html.push('<button type="button" class="routine-viz__loop-btn" data-loop-kind="section" data-start-beat="' + sec.startBeat + '" data-end-beat="' + sec.endBeat + '" data-loop-label="' + escapeHtml(sec.title || "Section " + (sIdx + 1)) + '">\ud83d\udd01 Loop Section</button>');
        }
        html.push('</div>');
      }

      html.push('<div class="routine-viz__phrases">');
      for (var pIdx = 0; pIdx < sec.phrases.length; pIdx++) {
        var phr = sec.phrases[pIdx];
        var phraseDisplayLabel = (sec.title ? sec.title + " " : "") + "Phrase " + phr.phraseNum;
        html.push('<div class="routine-viz__phrase" data-global-phrase="' + phr.globalPhraseIdx + '">');
        html.push('<div class="routine-viz__phrase-side">');
        html.push('<span>' + escapeHtml(phr.label) + '</span>');
        if (isKaraoke) {
          html.push('<button type="button" class="routine-viz__loop-btn" title="Loop ' + escapeHtml(phraseDisplayLabel) + '" aria-label="Loop ' + escapeHtml(phraseDisplayLabel) + '" data-loop-kind="phrase" data-start-beat="' + phr.startBeat + '" data-end-beat="' + phr.endBeat + '" data-loop-label="' + escapeHtml(phraseDisplayLabel) + '">\ud83d\udd01</button>');
        }
        html.push('</div>');

        html.push('<div class="routine-viz__phrase-grid" style="--phrase-units:' + phr.phraseUnits + ';">');
        for (var bIdx = 0; bIdx < phr.bars.length; bIdx++) {
          var bar = phr.bars[bIdx];
          html.push('<div class="routine-viz__bar" id="routine-bar-' + bar.barNum + '" style="--bar-span:' + bar.barSpan + ';" data-bar-idx="' + bar.barIdx + '" data-bar-num="' + bar.barNum + '" data-start-beat="' + bar.startBeat + '" data-end-beat="' + bar.endBeat + '">');
          html.push('<div class="routine-viz__bar-top">');
          html.push('<span class="routine-viz__bar-label" data-role="bar-label">Bar ' + bar.barNum + '</span>');
          html.push('<span style="display:inline-flex;align-items:center;gap:4px;">');
          if (bar.beats !== normalized.beatsPerBar) {
            html.push('<span class="routine-viz__bar-beats">' + bar.beats + ' cts</span>');
          }
          if (isKaraoke) {
            html.push('<button type="button" class="routine-viz__loop-btn" title="Loop Bar ' + bar.barNum + '" aria-label="Loop Bar ' + bar.barNum + '" data-loop-kind="bar" data-start-beat="' + bar.startBeat + '" data-end-beat="' + bar.endBeat + '" data-loop-label="Bar ' + bar.barNum + '">\ud83d\udd01</button>');
          }
          html.push('</span>');
          html.push('</div>');

          html.push('<div class="routine-viz__bar-body">');
          for (var iIdx = 0; iIdx < bar.items.length; iIdx++) {
            var it = bar.items[iIdx];
            var splitCls = it.isSplit ? " routine-viz__item--split" : "";
            html.push('<div class="routine-viz__item' + splitCls + '" style="--split-beats:' + it.beats + ';" data-item-idx="' + it.itemIdx + '" data-start-beat="' + it.startBeat + '">');
            if (it.isSplit) {
              html.push('<span class="routine-viz__split-counts">' + escapeHtml(it.countRange) + '</span>');
            }
            html.push('<div class="routine-viz__move-row">');
            html.push('<span class="routine-viz__move-name">' + escapeHtml(it.move) + '</span>');
            if (it.url) {
              html.push('<a class="routine-viz__move-link" href="' + escapeHtml(it.url) + '" title="View ' + escapeHtml(it.move) + ' move page" aria-label="View ' + escapeHtml(it.move) + ' move page">\u2197</a>');
            }
            html.push('</div>');
            html.push('</div>');
          }
          html.push('</div>');
          html.push('</div>');
        }
        html.push('</div>');
        html.push('</div>');
      }
      html.push('</div>');
      html.push('</div>');
    }

    if (normalized.notes && normalized.notes.length > 0) {
      html.push('<div class="routine-viz__notes">');
      html.push('<h4 class="routine-viz__notes-title">Notes</h4>');
      html.push('<ul class="routine-viz__notes-list">');
      for (var ni = 0; ni < normalized.notes.length; ni++) {
        var nItem = normalized.notes[ni];
        html.push('<li class="routine-viz__note-item">');
        html.push('<button type="button" class="routine-viz__note-ref" data-note-bar="' + nItem.barNum + '" data-start-beat="' + nItem.startBeat + '">' + escapeHtml(nItem.locationLabel) + ':</button>');
        html.push('<span>' + escapeHtml(nItem.note) + '</span>');
        html.push('</li>');
      }
      html.push('</ul>');
      html.push('</div>');
    }

    html.push('</div>');
    html.push('</div>');
    return html.join("");
  }

  function scrollBarIntoContainer(scrollEl, targetEl) {
    if (!scrollEl || !targetEl || scrollEl.scrollHeight <= scrollEl.clientHeight + 2) {
      return;
    }
    var cRect = scrollEl.getBoundingClientRect();
    var tRect = targetEl.getBoundingClientRect();
    var relTop = tRect.top - cRect.top;
    var relBottom = tRect.bottom - cRect.top;
    var pad = 14;
    var nextScrollTop = null;
    if (relTop < pad) {
      nextScrollTop = Math.max(0, scrollEl.scrollTop + relTop - pad);
    } else if (relBottom > scrollEl.clientHeight - pad) {
      nextScrollTop = scrollEl.scrollTop + (relBottom - scrollEl.clientHeight) + pad;
    }
    if (nextScrollTop !== null) {
      if (typeof scrollEl.scrollTo === "function") {
        scrollEl.scrollTo({ top: nextScrollTop, behavior: "smooth" });
      } else {
        scrollEl.scrollTop = nextScrollTop;
      }
    }
  }

  function mountKaraokeController(containerEl, normalized, syncConfig, controllerOpts) {
    var opts = controllerOpts || {};
    var playerKey = opts.playerKey || "videoid_1";
    var getPlayer = opts.getPlayer || function() {
      return root.ytplayers && root.ytplayers[playerKey];
    };
    var setLoopWindow = opts.setLoopWindow || function(st, et, label, autoPlay) {
      var fnName = "setVideoSegmentWindow" + playerKey.replace(/^videoid_/, "");
      if (typeof root[fnName] === "function") {
        root[fnName](st, et, label, autoPlay);
      } else {
        var pl = getPlayer();
        if (pl && typeof pl.seekTo === "function") {
          pl.seekTo(st, true);
          if (autoPlay && typeof pl.playVideo === "function") {
            pl.playVideo();
          }
        }
      }
    };
    var clearLoopWindow = opts.clearLoopWindow || function() {
      var fnName = "clearVideoSegmentWindow" + playerKey.replace(/^videoid_/, "");
      if (typeof root[fnName] === "function") {
        root[fnName](false);
      }
    };

    var timeMap = buildTimeMap(normalized, syncConfig);
    var lookaheadBeats = (syncConfig && syncConfig.lookahead_beats !== undefined && syncConfig.lookahead_beats !== null)
      ? Number(syncConfig.lookahead_beats)
      : 2;
    var autoScroll = true;

    var beatBadgeEl = containerEl.querySelector('[data-role="beat-badge"]');
    var nowKickerEl = containerEl.querySelector('[data-role="now-kicker"]');
    var nowMoveEl = containerEl.querySelector('[data-role="now-move"]');
    var nextMoveEl = containerEl.querySelector('[data-role="next-move"]');
    var lookaheadSelect = containerEl.querySelector('[data-role="lookahead-select"]');
    var autoScrollToggle = containerEl.querySelector('[data-role="autoscroll-toggle"]');
    var scrollAreaEl = opts.scrollContainer || containerEl.querySelector('[data-role="karaoke-scroll"]');

    var barEls = Array.prototype.slice.call(containerEl.querySelectorAll(".routine-viz__bar"));
    var itemEls = Array.prototype.slice.call(containerEl.querySelectorAll(".routine-viz__item"));
    var loopBtns = Array.prototype.slice.call(containerEl.querySelectorAll(".routine-viz__loop-btn"));

    if (lookaheadSelect) {
      lookaheadSelect.value = String(lookaheadBeats);
      lookaheadSelect.addEventListener("change", function() {
        lookaheadBeats = Number(lookaheadSelect.value) || 0;
        tick(true);
      });
    }
    if (autoScrollToggle) {
      autoScrollToggle.addEventListener("change", function() {
        autoScroll = Boolean(autoScrollToggle.checked);
      });
    }

    var prevActiveItemIdx = -1;
    var prevActiveBarIdx = -1;
    var prevUpcomingItemIdx = -1;
    var activeLoopBtn = null;
    var destroyed = false;
    var rafId = null;
    var pollTimer = null;

    function clearLoopHighlights() {
      activeLoopBtn = null;
      for (var i = 0; i < loopBtns.length; i++) {
        loopBtns[i].classList.remove("routine-viz__loop-btn--active");
      }
      var loopedBars = containerEl.querySelectorAll(".routine-viz__bar--looped");
      for (var j = 0; j < loopedBars.length; j++) {
        loopedBars[j].classList.remove("routine-viz__bar--looped");
      }
      var loopedPhrases = containerEl.querySelectorAll(".routine-viz__phrase--looped");
      for (var k = 0; k < loopedPhrases.length; k++) {
        loopedPhrases[k].classList.remove("routine-viz__phrase--looped");
      }
    }

    if (typeof document !== "undefined") {
      document.addEventListener("lindy:segment-cleared", clearLoopHighlights);
    }

    containerEl.addEventListener("click", function(ev) {
      var target = ev.target;
      if (!target || !target.closest) {
        return;
      }
      if (target.closest(".routine-viz__move-link") || target.closest(".routine-teleprompter")) {
        return;
      }

      var noteBtn = target.closest(".routine-viz__note-ref");
      if (noteBtn) {
        var noteBarNum = noteBtn.getAttribute("data-note-bar");
        var targetBarEl = containerEl.querySelector('[data-bar-num="' + noteBarNum + '"]');
        if (targetBarEl) {
          scrollBarIntoContainer(scrollAreaEl, targetBarEl);
        }
        var noteBeat = parseFloat(noteBtn.getAttribute("data-start-beat"));
        var plNote = getPlayer();
        if (!isNaN(noteBeat) && plNote && typeof plNote.seekTo === "function") {
          plNote.seekTo(Math.max(0, timeMap.timeAtBeat(noteBeat)), true);
        }
        return;
      }

      var loopBtn = target.closest(".routine-viz__loop-btn");
      if (loopBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        if (activeLoopBtn === loopBtn) {
          clearLoopHighlights();
          clearLoopWindow();
          return;
        }
        clearLoopHighlights();
        activeLoopBtn = loopBtn;
        loopBtn.classList.add("routine-viz__loop-btn--active");
        var stBeat = parseFloat(loopBtn.getAttribute("data-start-beat")) || 0;
        var etBeat = parseFloat(loopBtn.getAttribute("data-end-beat")) || stBeat + 8;
        var loopLabel = loopBtn.getAttribute("data-loop-label") || "Loop";
        var phraseWrap = loopBtn.closest(".routine-viz__phrase");
        if (phraseWrap && loopBtn.getAttribute("data-loop-kind") === "phrase") {
          phraseWrap.classList.add("routine-viz__phrase--looped");
        }
        for (var bi = 0; bi < barEls.length; bi++) {
          var bSt = parseFloat(barEls[bi].getAttribute("data-start-beat"));
          var bEt = parseFloat(barEls[bi].getAttribute("data-end-beat"));
          if (bSt >= stBeat - 0.001 && bEt <= etBeat + 0.001) {
            barEls[bi].classList.add("routine-viz__bar--looped");
          }
        }
        setLoopWindow(
          Math.max(0, Math.round(timeMap.timeAtBeat(stBeat) * 100) / 100),
          Math.max(0, Math.round(timeMap.timeAtBeat(etBeat) * 100) / 100),
          loopLabel,
          true
        );
        return;
      }

      var itemEl = target.closest(".routine-viz__item");
      var barEl = target.closest(".routine-viz__bar");
      var seekBeatAttr = itemEl ? itemEl.getAttribute("data-start-beat") : (barEl ? barEl.getAttribute("data-start-beat") : null);
      if (seekBeatAttr !== null) {
        var seekBeat = parseFloat(seekBeatAttr) || 0;
        var seekSec = Math.max(0, timeMap.timeAtBeat(seekBeat));
        var pl = getPlayer();
        if (pl && typeof pl.seekTo === "function") {
          pl.seekTo(seekSec, true);
          if (typeof pl.playVideo === "function") {
            var pState = typeof pl.getPlayerState === "function" ? pl.getPlayerState() : -1;
            if (pState !== 1) {
              pl.playVideo();
            }
          }
          tick(true);
        }
      }
    });

    function resetActiveDOM() {
      if (prevActiveItemIdx >= 0 && itemEls[prevActiveItemIdx]) {
        itemEls[prevActiveItemIdx].style.removeProperty("--beat-progress");
      }
      if (prevActiveBarIdx >= 0 && barEls[prevActiveBarIdx]) {
        barEls[prevActiveBarIdx].classList.remove("routine-viz__bar--active");
        var lbl = barEls[prevActiveBarIdx].querySelector('[data-role="bar-label"]');
        if (lbl) {
          lbl.textContent = "Bar " + normalized.bars[prevActiveBarIdx].barNum;
        }
      }
      if (prevUpcomingItemIdx >= 0 && itemEls[prevUpcomingItemIdx]) {
        itemEls[prevUpcomingItemIdx].classList.remove("routine-viz__item--upcoming");
        itemEls[prevUpcomingItemIdx].classList.remove("routine-viz__item--upcoming-change");
      }
      prevActiveItemIdx = -1;
      prevActiveBarIdx = -1;
      prevUpcomingItemIdx = -1;
    }

    function applyStateToDOM(st) {
      if (st.activeItemIdx !== prevActiveItemIdx || st.activeBarIdx !== prevActiveBarIdx || st.upcomingItemIdx !== prevUpcomingItemIdx) {
        var barChanged = st.activeBarIdx !== prevActiveBarIdx;
        resetActiveDOM();

        if (st.activeBarIdx >= 0 && barEls[st.activeBarIdx]) {
          barEls[st.activeBarIdx].classList.add("routine-viz__bar--active");
          if (barChanged && autoScroll) {
            scrollBarIntoContainer(scrollAreaEl, barEls[st.activeBarIdx]);
          }
        }
        if (st.upcomingItemIdx >= 0 && itemEls[st.upcomingItemIdx]) {
          itemEls[st.upcomingItemIdx].classList.add("routine-viz__item--upcoming");
          if (st.upcomingIsChange) {
            itemEls[st.upcomingItemIdx].classList.add("routine-viz__item--upcoming-change");
          }
        }
        prevActiveItemIdx = st.activeItemIdx;
        prevActiveBarIdx = st.activeBarIdx;
        prevUpcomingItemIdx = st.upcomingItemIdx;
      }

      if (st.activeBarIdx >= 0 && barEls[st.activeBarIdx]) {
        var bLbl = barEls[st.activeBarIdx].querySelector('[data-role="bar-label"]');
        if (bLbl) {
          bLbl.textContent = "Bar " + normalized.bars[st.activeBarIdx].barNum + " \u00b7 Beat " + st.beatInBar;
        }
      }
      if (st.activeItemIdx >= 0 && itemEls[st.activeItemIdx]) {
        itemEls[st.activeItemIdx].style.setProperty("--beat-progress", st.itemProgressPct.toFixed(1) + "%");
      }

      if (!beatBadgeEl || !nowMoveEl || !nextMoveEl) {
        return;
      }

      beatBadgeEl.classList.remove("routine-teleprompter__beat--countin", "routine-teleprompter__beat--playing");
      nextMoveEl.classList.remove("routine-teleprompter__next--imminent");

      if (st.phase === "before") {
        beatBadgeEl.textContent = "Start " + formatTimeSec(timeMap.startTime);
        if (nowKickerEl) { nowKickerEl.textContent = "Waiting"; }
        nowMoveEl.textContent = "Routine starts at " + formatTimeSec(timeMap.startTime);
        nextMoveEl.textContent = normalized.items[0] ? normalized.items[0].move : "\u2014";
      } else if (st.phase === "countin") {
        beatBadgeEl.classList.add("routine-teleprompter__beat--countin");
        beatBadgeEl.textContent = "Count " + st.countInNumber;
        if (nowKickerEl) { nowKickerEl.textContent = "Count-In (5-6-7-8)"; }
        nowMoveEl.textContent = "5 \u2013 6 \u2013 7 \u2013 8\u2026 (" + st.countInNumber + ")";
        nextMoveEl.textContent = normalized.items[0] ? normalized.items[0].move : "\u2014";
        if (st.upcomingItemIdx === 0) {
          nextMoveEl.classList.add("routine-teleprompter__next--imminent");
        }
      } else if (st.phase === "playing") {
        var curIt = normalized.items[st.activeItemIdx];
        var nextIt = normalized.items[st.activeItemIdx + 1] || null;
        beatBadgeEl.classList.add("routine-teleprompter__beat--playing");
        beatBadgeEl.textContent = "Beat " + st.beatInBar;
        if (nowKickerEl) {
          nowKickerEl.textContent = (curIt.sectionTitle ? curIt.sectionTitle + " \u00b7 " : "") + "Bar " + curIt.barNum;
        }
        nowMoveEl.textContent = curIt.move;
        nextMoveEl.textContent = nextIt ? nextIt.move : "End of routine";
        if (st.upcomingItemIdx >= 0) {
          nextMoveEl.classList.add("routine-teleprompter__next--imminent");
        }
      } else if (st.phase === "after") {
        beatBadgeEl.textContent = "Done";
        if (nowKickerEl) { nowKickerEl.textContent = "Finished"; }
        nowMoveEl.textContent = "Routine complete";
        nextMoveEl.textContent = "\u2014";
      }
    }

    var lastTime = -999;
    function tick(force) {
      if (destroyed) {
        return;
      }
      var pl = getPlayer();
      if (pl && typeof pl.getCurrentTime === "function") {
        var t = pl.getCurrentTime();
        if (force || Math.abs(t - lastTime) >= 0.008) {
          lastTime = t;
          var st = computeKaraokeState(normalized, timeMap, t, lookaheadBeats);
          applyStateToDOM(st);
        }
      }
    }

    function loopFrame() {
      if (destroyed) {
        return;
      }
      var pl = getPlayer();
      var pState = (pl && typeof pl.getPlayerState === "function") ? pl.getPlayerState() : -1;
      tick(false);
      if (pState === 1 && typeof root.requestAnimationFrame === "function") {
        rafId = root.requestAnimationFrame(loopFrame);
      } else {
        rafId = null;
      }
    }

    pollTimer = setInterval(function() {
      if (destroyed) {
        return;
      }
      var pl = getPlayer();
      var pState = (pl && typeof pl.getPlayerState === "function") ? pl.getPlayerState() : -1;
      if (pState === 1 && !rafId && typeof root.requestAnimationFrame === "function") {
        rafId = root.requestAnimationFrame(loopFrame);
      } else if (pState !== 1) {
        tick(false);
      }
    }, 200);

    tick(true);

    return {
      updateSync: function(newSync) {
        timeMap = buildTimeMap(normalized, newSync);
        if (newSync && newSync.lookahead_beats !== undefined && newSync.lookahead_beats !== null) {
          lookaheadBeats = Number(newSync.lookahead_beats);
          if (lookaheadSelect) {
            lookaheadSelect.value = String(lookaheadBeats);
          }
        }
        tick(true);
      },
      destroy: function() {
        destroyed = true;
        if (rafId && typeof root.cancelAnimationFrame === "function") {
          root.cancelAnimationFrame(rafId);
        }
        if (pollTimer) {
          clearInterval(pollTimer);
        }
        if (typeof document !== "undefined") {
          document.removeEventListener("lindy:segment-cleared", clearLoopHighlights);
        }
      }
    };
  }

  function mountReferenceInteractions(containerEl) {
    containerEl.addEventListener("click", function(ev) {
      var target = ev.target;
      if (!target || !target.closest) {
        return;
      }
      var noteBtn = target.closest(".routine-viz__note-ref");
      if (noteBtn) {
        var barNum = noteBtn.getAttribute("data-note-bar");
        var barEl = containerEl.querySelector('[data-bar-num="' + barNum + '"]');
        if (barEl) {
          if (barEl.scrollIntoView) {
            barEl.scrollIntoView({ behavior: "smooth", block: "center" });
          }
          barEl.classList.add("routine-viz__bar--active");
          setTimeout(function() {
            barEl.classList.remove("routine-viz__bar--active");
          }, 1400);
        }
      }
    });
  }

  function autoHydratePageCharts() {
    if (typeof document === "undefined") {
      return;
    }
    var containers = document.querySelectorAll("[data-routine-viz-mount]");
    for (var i = 0; i < containers.length; i++) {
      var mountEl = containers[i];
      if (mountEl.getAttribute("data-hydrated") === "1") {
        continue;
      }
      mountEl.setAttribute("data-hydrated", "1");
      var cfgScript = mountEl.querySelector("script.routine-viz-config");
      if (!cfgScript) {
        continue;
      }
      try {
        var cfg = JSON.parse(cfgScript.textContent || "{}");
        var norm = normalizeRoutine(cfg.routine, cfg.catalog, cfg.sync);
        var mode = cfg.mode === "karaoke" ? "karaoke" : "reference";
        var lookaheadInit = (cfg.sync && cfg.sync.lookahead_beats !== undefined) ? Number(cfg.sync.lookahead_beats) : 2;
        var innerTarget = mountEl.querySelector("[data-routine-viz-ssr]") || mountEl;
        innerTarget.innerHTML = renderChartHTML(norm, {
          mode: mode,
          lookaheadBeats: lookaheadInit,
          heading: cfg.heading !== undefined ? cfg.heading : "Choreography Sequence"
        });
        if (mode === "karaoke") {
          mountKaraokeController(innerTarget, norm, cfg.sync || {}, {
            playerKey: cfg.playerKey || "videoid_1"
          });
        } else {
          mountReferenceInteractions(innerTarget);
        }
      } catch (e) {
        if (typeof console !== "undefined" && console.error) {
          console.error("Failed to initialize routine visualizer:", e);
        }
      }
    }
  }

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", autoHydratePageCharts);
    } else {
      autoHydratePageCharts();
    }
  }

  root.LindyRoutineVisualizer = {
    slugify: slugify,
    parseTimeSec: parseTimeSec,
    formatTimeSec: formatTimeSec,
    normalizeRoutine: normalizeRoutine,
    buildTimeMap: buildTimeMap,
    computeKaraokeState: computeKaraokeState,
    fitLinearBpmFromBarTaps: fitLinearBpmFromBarTaps,
    renderChartHTML: renderChartHTML,
    mountKaraokeController: mountKaraokeController,
    mountReferenceInteractions: mountReferenceInteractions,
    autoHydratePageCharts: autoHydratePageCharts
  };
})(typeof window !== "undefined" ? window : globalThis);
