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

    var runStart = 0;
    while (runStart < allItems.length) {
      var startIt = allItems[runStart];
      var runEnd = runStart;
      if (!startIt.isSplit) {
        var baseSig = String(startIt.move || "").trim().toLowerCase() + "||" + String(startIt.note || "").trim().toLowerCase();
        while (runEnd + 1 < allItems.length && !allItems[runEnd + 1].isSplit) {
          var candIt = allItems[runEnd + 1];
          var candSig = String(candIt.move || "").trim().toLowerCase() + "||" + String(candIt.note || "").trim().toLowerCase();
          if (candSig !== baseSig) {
            break;
          }
          runEnd += 1;
        }
      }
      var runLength = (runEnd - runStart) + 1;
      var nextChangeIdx = (runEnd + 1 < allItems.length) ? (runEnd + 1) : -1;
      for (var ri = runStart; ri <= runEnd; ri++) {
        allItems[ri].runPos = (ri - runStart) + 1;
        allItems[ri].runLen = runLength;
        allItems[ri].nextChangeItemIdx = nextChangeIdx;
      }
      runStart = runEnd + 1;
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

  function formatItemDetailText(item) {
    if (!item) {
      return "";
    }
    var parts = [];
    if (item.isSplit && item.countRange) {
      parts.push("Counts " + item.countRange);
    }
    if (item.note) {
      parts.push(String(item.note).trim());
    }
    return parts.join(" \u00b7 ");
  }

  function formatNextItemSummary(item) {
    if (!item) {
      return "\u2014";
    }
    var detail = formatItemDetailText(item);
    return detail ? (item.move + " \u00b7 " + detail) : item.move;
  }

  function getPracticePreRollSec(timeMap) {
    if (!timeMap || typeof timeMap.timeAtBeat !== "function") {
      return 0;
    }
    return Math.max(0, Math.round(timeMap.timeAtBeat(-4.25) * 100) / 100);
  }

  function computeRoutinePromptMetrics(normalized) {
    var items = (normalized && normalized.items) || [];
    var maxNowChars = "Press Play when ready".length;
    var maxNextChars = "End of routine".length;
    var maxHeadChars = "Count-In (5-6-7-8)".length;

    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      var mvLen = String(it.move || "").length;
      if (mvLen > maxNowChars) {
        maxNowChars = mvLen;
      }
      var nextSumLen = formatNextItemSummary(it).length;
      if (nextSumLen > maxNextChars) {
        maxNextChars = nextSumLen;
      }
      var kickerStr = (it.sectionTitle ? it.sectionTitle + " \u00b7 " : "") + "Bar " + it.barNum;
      var repStr = (it.runLen && it.runLen > 1) ? (" (" + it.runLen + " of " + it.runLen + ")") : "";
      var detStr = formatItemDetailText(it);
      var headLen = kickerStr.length + repStr.length + (detStr ? detStr.length + 3 : 0);
      if (headLen > maxHeadChars) {
        maxHeadChars = headLen;
      }
    }

    return {
      maxNowChars: maxNowChars,
      maxNextChars: maxNextChars,
      maxHeadChars: maxHeadChars
    };
  }

  function computeAdaptivePromptFontRem(text, kind) {
    var len = String(text || "").trim().length;
    var isNext = kind === "next";
    var baseRem = isNext ? 1.42 : 1.82;
    var minRem = isNext ? 0.94 : 1.05;
    var threshold = isNext ? 22 : 18;
    if (len <= threshold) {
      return baseRem;
    }
    var scaled = baseRem * Math.pow(threshold / len, 0.72);
    return Math.max(minRem, Math.round(scaled * 100) / 100);
  }

  function formatPromptDisplay(normalized, state, timeMap, opts) {
    var options = opts || {};
    var items = (normalized && normalized.items) || [];
    var bars = (normalized && normalized.bars) || [];
    var lookahead = options.lookaheadBeats !== undefined ? Math.max(0, Number(options.lookaheadBeats) || 0) : 2;
    var firstNext = items[0] ? formatNextItemSummary(items[0]) : "\u2014";

    if (options.cuedReady) {
      return {
        badge: "Ready",
        badgeKind: "ready",
        kicker: "Count-In Ready",
        nowMove: "Press Play when ready",
        nowRepeat: "",
        nowDetail: "Cued to 5\u20136\u20137\u20138 count-in",
        nextMove: firstNext,
        nextDistance: "",
        nextImminent: false,
        progressPct: 0,
        showReplay: false
      };
    }

    if (!state || state.phase === "empty") {
      return {
        badge: "Ready",
        badgeKind: "ready",
        kicker: "Now",
        nowMove: "Press Play to start synced choreography",
        nowRepeat: "",
        nowDetail: "",
        nextMove: firstNext,
        nextDistance: "",
        nextImminent: false,
        progressPct: 0,
        showReplay: false
      };
    }

    if (state.phase === "before") {
      var startLabel = formatTimeSec(timeMap ? timeMap.startTime : 0);
      return {
        badge: "Start " + startLabel,
        badgeKind: "ready",
        kicker: "Waiting",
        nowMove: "Routine starts at " + startLabel,
        nowRepeat: "",
        nowDetail: "",
        nextMove: firstNext,
        nextDistance: "",
        nextImminent: false,
        progressPct: 0,
        showReplay: false
      };
    }

    if (state.phase === "countin") {
      var countPct = Math.max(0, Math.min(100, ((state.beat + 4) / 4) * 100));
      return {
        badge: "Count " + state.countInNumber,
        badgeKind: "countin",
        kicker: "Count-In (5-6-7-8)",
        nowMove: "5 \u2013 6 \u2013 7 \u2013 8\u2026 (" + state.countInNumber + ")",
        nowRepeat: "",
        nowDetail: "",
        nextMove: firstNext,
        nextDistance: "",
        nextImminent: state.upcomingItemIdx === 0,
        progressPct: countPct,
        showReplay: false
      };
    }

    if (state.phase === "playing") {
      var curIt = items[state.activeItemIdx];
      var nowDetail = formatItemDetailText(curIt);
      var nowRepeat = (curIt.runLen && curIt.runLen > 1) ? ("(" + curIt.runPos + " of " + curIt.runLen + ")") : "";
      var nextChangeIdx = curIt.nextChangeItemIdx !== undefined ? curIt.nextChangeItemIdx : (state.activeItemIdx + 1 < items.length ? state.activeItemIdx + 1 : -1);
      var nextMoveText = "End of routine";
      var nextDistText = "";
      var nextImminent = false;

      if (nextChangeIdx >= 0 && items[nextChangeIdx]) {
        var nextChangeIt = items[nextChangeIdx];
        nextMoveText = formatNextItemSummary(nextChangeIt);
        var barDiff = nextChangeIt.barIdx - curIt.barIdx;
        if (barDiff > 1) {
          nextDistText = "in " + barDiff + " bars";
        }
        if (lookahead > 0 && (state.beat + lookahead) >= nextChangeIt.startBeat) {
          nextImminent = true;
        }
      } else {
        var barsToEnd = bars.length - curIt.barIdx;
        if (barsToEnd > 1) {
          nextDistText = "in " + barsToEnd + " bars";
        }
      }

      return {
        badge: "Beat " + state.beatInBar,
        badgeKind: "playing",
        kicker: (curIt.sectionTitle ? curIt.sectionTitle + " \u00b7 " : "") + "Bar " + curIt.barNum,
        nowMove: curIt.move,
        nowRepeat: nowRepeat,
        nowDetail: nowDetail,
        nextMove: nextMoveText,
        nextDistance: nextDistText,
        nextImminent: nextImminent,
        progressPct: state.itemProgressPct,
        showReplay: false
      };
    }

    return {
      badge: "Done",
      badgeKind: "done",
      kicker: "Finished",
      nowMove: "Routine complete",
      nowRepeat: "",
      nowDetail: "",
      nextMove: "\u2014",
      nextDistance: "",
      nextImminent: false,
      progressPct: 100,
      showReplay: Boolean(options.isPracticeMode && !options.loopRoutine)
    };
  }

  function renderChartHTML(normalized, opts) {
    var options = opts || {};
    var isKaraoke = options.mode === "karaoke";
    var enablePracticeMode = Boolean(isKaraoke && options.enablePracticeMode);
    var lookaheadDefault = options.lookaheadBeats !== undefined ? Number(options.lookaheadBeats) : 2;
    var heading = options.heading !== undefined ? options.heading : "Choreography Sequence";

    if (!normalized || !normalized.bars || normalized.bars.length === 0) {
      return '<div class="routine-viz routine-viz--empty"><p style="color:#64748b;margin:0;">No bars defined yet.</p></div>';
    }

    var html = [];
    html.push('<div class="routine-viz' + (isKaraoke ? " routine-viz--karaoke" : "") + '">');

    if (isKaraoke) {
      var firstSummary = normalized.items[0] ? formatNextItemSummary(normalized.items[0]) : "\u2014";
      html.push('<div class="routine-teleprompter" role="status" aria-live="polite">');
      html.push('<div class="routine-teleprompter__progress" aria-hidden="true"><div class="routine-teleprompter__progress-fill" data-role="teleprompter-progress"></div></div>');
      html.push('<div class="routine-teleprompter__main">');
      html.push('<span class="routine-teleprompter__beat" data-role="beat-badge">Ready</span>');
      html.push('<div class="routine-teleprompter__slot routine-teleprompter__slot--now" data-role="now-slot">');
      html.push('<div class="routine-teleprompter__slot-head">');
      html.push('<span class="routine-teleprompter__kicker" data-role="now-kicker">Now</span>');
      html.push('<span class="routine-teleprompter__repeat" data-role="now-repeat" hidden></span>');
      html.push('<span class="routine-teleprompter__detail" data-role="now-detail" hidden></span>');
      html.push('</div>');
      html.push('<div class="routine-teleprompter__now-line" data-role="now-line">');
      html.push('<span class="routine-teleprompter__now" data-role="now-move">Press Play to start synced choreography</span>');
      html.push('</div>');
      html.push('</div>');
      html.push('<div class="routine-teleprompter__slot routine-teleprompter__slot--next" data-role="next-slot">');
      html.push('<div class="routine-teleprompter__slot-head">');
      html.push('<span class="routine-teleprompter__kicker">Up Next</span>');
      html.push('<span class="routine-teleprompter__distance" data-role="next-distance" hidden></span>');
      html.push('</div>');
      html.push('<div class="routine-teleprompter__next-line" data-role="next-line">');
      html.push('<span class="routine-teleprompter__next" data-role="next-move">' + escapeHtml(firstSummary) + '</span>');
      html.push('</div>');
      html.push('</div>');
      html.push('</div>');
      html.push('<div class="routine-teleprompter__controls">');
      if (enablePracticeMode) {
        html.push('<button type="button" class="routine-practice-pill routine-practice-pill--loop-active" data-role="active-subloop-chip" title="Click to clear active bar or phrase loop" hidden></button>');
        html.push('<div class="routine-practice-controls" data-role="practice-controls">');
        html.push('<button type="button" class="routine-practice-btn routine-practice-btn--primary" data-role="practice-play-btn">\u25b6 Play</button>');
        html.push('<button type="button" class="routine-teleprompter__replay-btn" data-role="practice-replay-btn" hidden>\u21ba Replay Routine</button>');
        html.push('<button type="button" class="routine-practice-btn" data-role="practice-restart-btn" title="Restart from 5-6-7-8 count-in">\u21ba Count-In</button>');
        html.push('<label class="routine-teleprompter__label">Speed ');
        html.push('<select class="routine-teleprompter__select" data-role="practice-speed-select" aria-label="Playback speed">');
        html.push('<option value="1" selected>1x</option>');
        html.push('<option value="0.75">0.75x</option>');
        html.push('<option value="0.5">0.5x</option>');
        html.push('</select></label>');
        html.push('</div>');
      }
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
      html.push('<label class="routine-teleprompter__label" data-role="inline-follow-wrap"><input type="checkbox" data-role="autoscroll-toggle" checked> Follow</label>');
      if (enablePracticeMode) {
        html.push('<button type="button" class="routine-teleprompter__practice-btn" data-role="enter-practice-btn" title="Open full-screen Synchronized Practice mode"><span aria-hidden="true">\u26f6</span><span>Practice Mode</span></button>');
        html.push('<div class="routine-practice-controls routine-practice-controls--end" data-role="practice-controls-end">');
        html.push('<button type="button" class="routine-practice-btn" data-role="practice-loop-routine-btn" aria-pressed="false" title="Automatically loop entire routine from count-in">\ud83d\udd01 Loop Routine</button>');
        html.push('<button type="button" class="routine-practice-btn" data-role="practice-drawer-btn" aria-expanded="false" title="Show or hide phrase &amp; bar chart for jumping or looping">\u25a6 Bars</button>');
        html.push('<button type="button" class="routine-practice-btn routine-practice-btn--exit" data-role="practice-exit-btn" title="Exit Practice Mode (Esc)">\u2715 Exit</button>');
        html.push('</div>');
      }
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

    var seenSecAnchors = {};
    for (var sIdx = 0; sIdx < normalized.sections.length; sIdx++) {
      var sec = normalized.sections[sIdx];
      var secIdAttr = "";
      if (sec.title || normalized.sections.length > 1) {
        var rawSecSlug = slugify(sec.id || sec.title || ("section_" + (sIdx + 1)), "_") || ("section_" + (sIdx + 1));
        var uniqueSecSlug = rawSecSlug;
        var dupIdx = 2;
        while (Object.prototype.hasOwnProperty.call(seenSecAnchors, uniqueSecSlug)) {
          uniqueSecSlug = rawSecSlug + "_" + dupIdx;
          dupIdx += 1;
        }
        seenSecAnchors[uniqueSecSlug] = true;
        secIdAttr = ' id="choreography-' + escapeHtml(uniqueSecSlug) + '"';
      }
      html.push('<div class="routine-viz__section"' + secIdAttr + ' data-section-idx="' + sIdx + '">');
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
    var nowLineEl = containerEl.querySelector('[data-role="now-line"]');
    var nowMoveEl = containerEl.querySelector('[data-role="now-move"]');
    var nowRepeatEl = containerEl.querySelector('[data-role="now-repeat"]');
    var nowDetailEl = containerEl.querySelector('[data-role="now-detail"]');
    var nextLineEl = containerEl.querySelector('[data-role="next-line"]');
    var nextMoveEl = containerEl.querySelector('[data-role="next-move"]');
    var nextDistanceEl = containerEl.querySelector('[data-role="next-distance"]');
    var progressFillEl = containerEl.querySelector('[data-role="teleprompter-progress"]');
    var teleprompterEl = containerEl.querySelector(".routine-teleprompter");
    var lookaheadSelect = containerEl.querySelector('[data-role="lookahead-select"]');
    var autoScrollToggle = containerEl.querySelector('[data-role="autoscroll-toggle"]');
    var scrollAreaEl = opts.scrollContainer || containerEl.querySelector('[data-role="karaoke-scroll"]');

    var stageEl = opts.practiceStageEl || (containerEl.closest ? containerEl.closest("[data-practice-stage]") : null);
    var videoOverlayEl = (stageEl && stageEl.querySelector) ? stageEl.querySelector("[data-practice-video-overlay]") : null;
    var videoPosterEl = (stageEl && stageEl.querySelector) ? stageEl.querySelector("[data-practice-video-poster]") : null;
    var enterPracticeBtn = containerEl.querySelector('[data-role="enter-practice-btn"]');
    var practicePlayBtn = containerEl.querySelector('[data-role="practice-play-btn"]');
    var practiceRestartBtn = containerEl.querySelector('[data-role="practice-restart-btn"]');
    var practiceReplayBtn = containerEl.querySelector('[data-role="practice-replay-btn"]');
    var practiceSpeedSelect = containerEl.querySelector('[data-role="practice-speed-select"]');
    var practiceLoopRoutineBtn = containerEl.querySelector('[data-role="practice-loop-routine-btn"]');
    var practiceDrawerBtn = containerEl.querySelector('[data-role="practice-drawer-btn"]');
    var practiceExitBtn = containerEl.querySelector('[data-role="practice-exit-btn"]');
    var activeSubloopChipEl = containerEl.querySelector('[data-role="active-subloop-chip"]');

    var promptMetrics = computeRoutinePromptMetrics(normalized);
    if (teleprompterEl && teleprompterEl.style && teleprompterEl.style.setProperty) {
      teleprompterEl.style.setProperty("--routine-max-now-chars", String(promptMetrics.maxNowChars));
      teleprompterEl.style.setProperty("--routine-max-next-chars", String(promptMetrics.maxNextChars));
    }

    if (videoPosterEl && videoPosterEl.addEventListener) {
      var applyPosterFallback = function() {
        var fb = videoPosterEl.getAttribute("data-fallback-src");
        if (fb && videoPosterEl.getAttribute("src") !== fb) {
          videoPosterEl.setAttribute("src", fb);
        }
      };
      videoPosterEl.addEventListener("error", applyPosterFallback);
      videoPosterEl.addEventListener("load", function() {
        if (videoPosterEl.naturalWidth > 0 && videoPosterEl.naturalWidth <= 120) {
          applyPosterFallback();
        }
      });
      if (videoPosterEl.complete && videoPosterEl.naturalWidth > 0 && videoPosterEl.naturalWidth <= 120) {
        applyPosterFallback();
      }
    }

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
    var activeSubLoopRange = null;
    var destroyed = false;
    var rafId = null;
    var pollTimer = null;

    var isPracticeMode = false;
    var drawerOpen = false;
    var loopRoutine = false;
    var currentSpeed = 1;
    var isCuedAtPreRoll = false;
    var hasPlayedInSession = false;
    var pendingInitialCue = false;
    var pendingAutoPlayOnceReady = false;
    var endHandledForRun = false;
    var wasNativeFullscreen = false;
    var lastRawMediaTime = -999;
    var clockAnchorMedia = 0;
    var clockAnchorWallMs = 0;

    function nowWallMs() {
      if (typeof performance !== "undefined" && typeof performance.now === "function") {
        return performance.now();
      }
      return Date.now();
    }

    function resetClockAnchor(sec) {
      var s = Number(sec) || 0;
      lastRawMediaTime = s;
      clockAnchorMedia = s;
      clockAnchorWallMs = nowWallMs();
    }

    function fitPromptElementToLine(textEl, lineEl, targetRem, minPx) {
      if (!textEl || !textEl.style) {
        return;
      }
      if (!isPracticeMode) {
        textEl.style.fontSize = "";
        return;
      }
      textEl.style.fontSize = targetRem + "rem";
      if (lineEl && lineEl.clientWidth > 0 && textEl.scrollWidth > lineEl.clientWidth + 1) {
        var computedPx = targetRem * 16;
        if (typeof root.getComputedStyle === "function") {
          var parsed = parseFloat(root.getComputedStyle(textEl).fontSize);
          if (isFinite(parsed) && parsed > 0) {
            computedPx = parsed;
          }
        }
        var ratio = lineEl.clientWidth / textEl.scrollWidth;
        var nextPx = Math.max(minPx, Math.floor(computedPx * ratio * 10) / 10);
        textEl.style.fontSize = nextPx + "px";
      }
    }

    function refitActivePromptSizes() {
      if (!nowMoveEl || !nextMoveEl) {
        return;
      }
      var nowRem = computeAdaptivePromptFontRem(nowMoveEl.textContent, "now");
      var nextRem = computeAdaptivePromptFontRem(nextMoveEl.textContent, "next");
      fitPromptElementToLine(nowMoveEl, nowLineEl, nowRem, 14);
      fitPromptElementToLine(nextMoveEl, nextLineEl, nextRem, 13);
    }

    function getFullscreenElement() {
      if (typeof document === "undefined") {
        return null;
      }
      return document.fullscreenElement || document.webkitFullscreenElement || document.msFullscreenElement || null;
    }

    function requestStageFullscreen(el) {
      if (!el || getFullscreenElement()) {
        return;
      }
      var req = el.requestFullscreen || el.webkitRequestFullscreen || el.msRequestFullscreen;
      if (typeof req === "function") {
        try {
          var p = req.call(el);
          if (p && typeof p.catch === "function") {
            p.catch(function() {});
          }
        } catch (_err) {}
      }
    }

    function exitBrowserFullscreen() {
      if (typeof document === "undefined" || !getFullscreenElement()) {
        return;
      }
      var ex = document.exitFullscreen || document.webkitExitFullscreen || document.msExitFullscreen;
      if (typeof ex === "function") {
        try {
          var p = ex.call(document);
          if (p && typeof p.catch === "function") {
            p.catch(function() {});
          }
        } catch (_err) {}
      }
    }

    function cleanPracticeUrlParam() {
      if (!root.location || !root.history || typeof root.history.replaceState !== "function") {
        return;
      }
      var search = String(root.location.search || "");
      var hash = String(root.location.hash || "");
      var nextSearch = search
        .replace(/([?&])practice=(?:1|true)&?/gi, "$1")
        .replace(/[?&]$/, "");
      var nextHash = isPracticeHash(hash) ? "" : hash;
      if (nextSearch !== search || nextHash !== hash) {
        root.history.replaceState(null, "", root.location.pathname + nextSearch + nextHash);
      }
    }

    function updateSubLoopChip() {
      if (!activeSubloopChipEl) {
        return;
      }
      if (activeSubLoopRange && activeSubLoopRange.label) {
        activeSubloopChipEl.textContent = "\ud83d\udd01 " + activeSubLoopRange.label + " \u2715";
        activeSubloopChipEl.hidden = false;
      } else {
        activeSubloopChipEl.textContent = "";
        activeSubloopChipEl.hidden = true;
      }
    }

    function syncPracticeButtonsUI() {
      var pl = getPlayer();
      var pState = (pl && typeof pl.getPlayerState === "function") ? pl.getPlayerState() : -1;
      if (practicePlayBtn) {
        if (pState === 1) {
          practicePlayBtn.textContent = "\u23f8 Pause";
        } else if (endHandledForRun && !isCuedAtPreRoll) {
          practicePlayBtn.textContent = "\u21ba Replay";
        } else {
          practicePlayBtn.textContent = "\u25b6 Play";
        }
        practicePlayBtn.classList.toggle("routine-practice-btn--attention", Boolean(isPracticeMode && isCuedAtPreRoll && pState !== 1));
      }
      if (stageEl && stageEl.classList) {
        stageEl.classList.toggle("clip-practice-stage--video-active", Boolean(isPracticeMode && (hasPlayedInSession || pState === 1)));
      }
      if (practiceLoopRoutineBtn) {
        practiceLoopRoutineBtn.classList.toggle("routine-practice-btn--active", loopRoutine);
        practiceLoopRoutineBtn.setAttribute("aria-pressed", loopRoutine ? "true" : "false");
      }
      if (practiceDrawerBtn) {
        practiceDrawerBtn.classList.toggle("routine-practice-btn--active", drawerOpen);
        practiceDrawerBtn.setAttribute("aria-expanded", drawerOpen ? "true" : "false");
      }
      updateSubLoopChip();
    }

    function cuePlayerToPreRollPaused() {
      var preSec = getPracticePreRollSec(timeMap);
      var pl = getPlayer();
      var cfgEntry = root.players && root.players[playerKey];
      if (cfgEntry) {
        cfgEntry.startSeconds = Math.max(0, Math.floor(preSec));
      }
      if (pl && typeof pl.getPlayerState === "function") {
        var pState = pl.getPlayerState();
        if (pState === 1 || pState === 2 || pState === 3 || pState === 0) {
          if (typeof pl.pauseVideo === "function") {
            pl.pauseVideo();
          }
          if (typeof pl.seekTo === "function") {
            pl.seekTo(preSec, true);
          }
          if (typeof pl.pauseVideo === "function") {
            pl.pauseVideo();
          }
          pendingInitialCue = false;
          return;
        }
        if ((pState === -1 || pState === 5) && typeof pl.cueVideoById === "function" && cfgEntry && cfgEntry.video_id) {
          pl.cueVideoById({
            videoId: cfgEntry.video_id,
            startSeconds: preSec
          });
          pendingInitialCue = false;
          return;
        }
      }
      pendingInitialCue = true;
    }

    function clearLoopHighlights() {
      activeLoopBtn = null;
      activeSubLoopRange = null;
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
      updateSubLoopChip();
    }

    function enterPracticeMode(enterOpts) {
      if (!stageEl) {
        return;
      }
      var eOpts = enterOpts || {};
      isPracticeMode = true;
      drawerOpen = false;
      isCuedAtPreRoll = true;
      hasPlayedInSession = false;
      pendingAutoPlayOnceReady = false;
      endHandledForRun = false;
      resetClockAnchor(getPracticePreRollSec(timeMap));

      stageEl.classList.add("clip-practice-stage--active");
      stageEl.classList.remove("clip-practice-stage--drawer-open");
      stageEl.classList.remove("clip-practice-stage--video-active");
      if (typeof document !== "undefined" && document.body && document.body.classList) {
        document.body.classList.add("practice-mode-open");
      }

      clearLoopHighlights();
      clearLoopWindow();
      cuePlayerToPreRollPaused();

      if (eOpts.fromUserGesture) {
        requestStageFullscreen(stageEl);
      }

      syncPracticeButtonsUI();
      tick(true);
    }

    function exitPracticeMode() {
      if (!isPracticeMode) {
        return;
      }
      isPracticeMode = false;
      drawerOpen = false;
      isCuedAtPreRoll = false;
      hasPlayedInSession = false;
      pendingInitialCue = false;
      pendingAutoPlayOnceReady = false;
      wasNativeFullscreen = false;

      if (stageEl) {
        stageEl.classList.remove("clip-practice-stage--active");
        stageEl.classList.remove("clip-practice-stage--drawer-open");
        stageEl.classList.remove("clip-practice-stage--video-active");
      }
      refitActivePromptSizes();
      if (typeof document !== "undefined" && document.body && document.body.classList) {
        document.body.classList.remove("practice-mode-open");
      }
      exitBrowserFullscreen();
      cleanPracticeUrlParam();
      syncPracticeButtonsUI();
      tick(true);
    }

    function togglePracticePlay() {
      var pl = getPlayer();
      if (!pl || typeof pl.playVideo !== "function") {
        pendingAutoPlayOnceReady = true;
        isCuedAtPreRoll = false;
        if (isPracticeMode && stageEl && !getFullscreenElement()) {
          requestStageFullscreen(stageEl);
        }
        syncPracticeButtonsUI();
        return;
      }
      var pState = typeof pl.getPlayerState === "function" ? pl.getPlayerState() : -1;
      if (pState === 1) {
        if (typeof pl.pauseVideo === "function") {
          pl.pauseVideo();
        }
      } else {
        var preSec = getPracticePreRollSec(timeMap);
        var curT = typeof pl.getCurrentTime === "function" ? pl.getCurrentTime() : 0;
        var curBeat = timeMap.beatAtTime(curT);
        if (isCuedAtPreRoll || endHandledForRun || curBeat >= normalized.totalBeats) {
          isCuedAtPreRoll = false;
          pendingInitialCue = false;
          endHandledForRun = false;
          resetClockAnchor(preSec);
          if (typeof pl.seekTo === "function") {
            pl.seekTo(preSec, true);
          }
        }
        if (typeof pl.setPlaybackRate === "function") {
          pl.setPlaybackRate(currentSpeed);
        }
        hasPlayedInSession = true;
        pl.playVideo();
      }
      if (isPracticeMode && stageEl && !getFullscreenElement()) {
        requestStageFullscreen(stageEl);
      }
      syncPracticeButtonsUI();
      tick(true);
    }

    function restartPracticeFromCountIn() {
      isCuedAtPreRoll = false;
      pendingInitialCue = false;
      endHandledForRun = false;
      var targetSec = activeSubLoopRange ? activeSubLoopRange.startSec : getPracticePreRollSec(timeMap);
      resetClockAnchor(targetSec);
      var pl = getPlayer();
      if (pl && typeof pl.seekTo === "function") {
        if (typeof pl.setPlaybackRate === "function") {
          pl.setPlaybackRate(currentSpeed);
        }
        pl.seekTo(targetSec, true);
        if (typeof pl.playVideo === "function") {
          hasPlayedInSession = true;
          pl.playVideo();
        }
      } else {
        pendingAutoPlayOnceReady = true;
      }
      if (isPracticeMode && stageEl && !getFullscreenElement()) {
        requestStageFullscreen(stageEl);
      }
      syncPracticeButtonsUI();
      tick(true);
    }

    function togglePracticeDrawer() {
      if (!stageEl || !isPracticeMode) {
        return;
      }
      drawerOpen = !drawerOpen;
      stageEl.classList.toggle("clip-practice-stage--drawer-open", drawerOpen);
      syncPracticeButtonsUI();
      if (drawerOpen && prevActiveBarIdx >= 0 && barEls[prevActiveBarIdx]) {
        scrollBarIntoContainer(scrollAreaEl, barEls[prevActiveBarIdx]);
      }
    }

    if (enterPracticeBtn) {
      enterPracticeBtn.addEventListener("click", function(ev) {
        ev.preventDefault();
        enterPracticeMode({ fromUserGesture: true });
      });
    }
    if (practicePlayBtn) {
      practicePlayBtn.addEventListener("click", function(ev) {
        ev.preventDefault();
        togglePracticePlay();
      });
    }
    if (practiceRestartBtn) {
      practiceRestartBtn.addEventListener("click", function(ev) {
        ev.preventDefault();
        restartPracticeFromCountIn();
      });
    }
    if (practiceReplayBtn) {
      practiceReplayBtn.addEventListener("click", function(ev) {
        ev.preventDefault();
        clearLoopHighlights();
        clearLoopWindow();
        restartPracticeFromCountIn();
      });
    }
    if (practiceSpeedSelect) {
      practiceSpeedSelect.addEventListener("change", function() {
        currentSpeed = parseFloat(practiceSpeedSelect.value) || 1;
        var pl = getPlayer();
        if (pl && typeof pl.setPlaybackRate === "function") {
          pl.setPlaybackRate(currentSpeed);
        }
      });
    }
    if (practiceLoopRoutineBtn) {
      practiceLoopRoutineBtn.addEventListener("click", function(ev) {
        ev.preventDefault();
        loopRoutine = !loopRoutine;
        if (loopRoutine && endHandledForRun) {
          restartPracticeFromCountIn();
          return;
        }
        syncPracticeButtonsUI();
        tick(true);
      });
    }
    if (practiceDrawerBtn) {
      practiceDrawerBtn.addEventListener("click", function(ev) {
        ev.preventDefault();
        togglePracticeDrawer();
      });
    }
    if (practiceExitBtn) {
      practiceExitBtn.addEventListener("click", function(ev) {
        ev.preventDefault();
        exitPracticeMode();
      });
    }
    if (activeSubloopChipEl) {
      activeSubloopChipEl.addEventListener("click", function(ev) {
        ev.preventDefault();
        clearLoopHighlights();
        clearLoopWindow();
        syncPracticeButtonsUI();
      });
    }

    if (videoOverlayEl && videoOverlayEl.addEventListener) {
      videoOverlayEl.addEventListener("click", function(ev) {
        if (!isPracticeMode) {
          return;
        }
        ev.preventDefault();
        ev.stopPropagation();
        togglePracticePlay();
      });
    }

    function onWindowResize() {
      if (isPracticeMode) {
        refitActivePromptSizes();
      }
    }

    function onDocumentClick(ev) {
      if (!stageEl || !ev.target || !ev.target.closest) {
        return;
      }
      var trigger = ev.target.closest('[data-action="enter-practice-mode"]');
      if (trigger) {
        ev.preventDefault();
        enterPracticeMode({ fromUserGesture: true });
      }
    }

    function onDocumentKeyDown(ev) {
      if (!isPracticeMode) {
        return;
      }
      var key = ev.key || "";
      if (key === "Escape" || key === "Esc") {
        ev.preventDefault();
        exitPracticeMode();
        return;
      }
      if (key === " " || key === "Spacebar") {
        var tag = (ev.target && ev.target.tagName) ? String(ev.target.tagName).toUpperCase() : "";
        if (tag === "BUTTON" || tag === "SELECT" || tag === "INPUT" || tag === "TEXTAREA" || tag === "A") {
          return;
        }
        ev.preventDefault();
        togglePracticePlay();
      }
    }

    function onFullscreenChange() {
      var fsEl = getFullscreenElement();
      if (fsEl && stageEl && fsEl === stageEl) {
        wasNativeFullscreen = true;
      } else if (!fsEl && wasNativeFullscreen && isPracticeMode) {
        wasNativeFullscreen = false;
        exitPracticeMode();
      }
    }

    function onHashChange() {
      if (stageEl && !isPracticeMode && root.location && isPracticeHash(root.location.hash)) {
        enterPracticeMode({ fromUserGesture: false });
      }
    }

    if (typeof document !== "undefined") {
      document.addEventListener("lindy:segment-cleared", clearLoopHighlights);
      if (stageEl) {
        document.addEventListener("click", onDocumentClick);
        document.addEventListener("keydown", onDocumentKeyDown);
        document.addEventListener("fullscreenchange", onFullscreenChange);
        document.addEventListener("webkitfullscreenchange", onFullscreenChange);
        if (typeof root.addEventListener === "function") {
          root.addEventListener("resize", onWindowResize);
          root.addEventListener("hashchange", onHashChange);
        }
      }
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
        var loopStartSec = Math.max(0, Math.round(timeMap.timeAtBeat(stBeat) * 100) / 100);
        var loopEndSec = Math.max(0, Math.round(timeMap.timeAtBeat(etBeat) * 100) / 100);
        activeSubLoopRange = {
          startSec: loopStartSec,
          endSec: loopEndSec,
          label: loopLabel
        };
        isCuedAtPreRoll = false;
        pendingInitialCue = false;
        endHandledForRun = false;
        updateSubLoopChip();
        setLoopWindow(
          loopStartSec,
          loopEndSec,
          loopLabel,
          true
        );
        return;
      }

      var itemEl = target.closest(".routine-viz__item");
      var barEl = target.closest(".routine-viz__bar");
      var seekBeatAttr = itemEl ? itemEl.getAttribute("data-start-beat") : (barEl ? barEl.getAttribute("data-start-beat") : null);
      if (seekBeatAttr !== null) {
        isCuedAtPreRoll = false;
        pendingInitialCue = false;
        endHandledForRun = false;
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

      var prompt = formatPromptDisplay(normalized, st, timeMap, {
        lookaheadBeats: lookaheadBeats,
        cuedReady: isPracticeMode && isCuedAtPreRoll,
        isPracticeMode: isPracticeMode,
        loopRoutine: loopRoutine
      });

      beatBadgeEl.classList.remove("routine-teleprompter__beat--countin", "routine-teleprompter__beat--playing");
      nextMoveEl.classList.remove("routine-teleprompter__next--imminent");

      if (prompt.badgeKind === "countin") {
        beatBadgeEl.classList.add("routine-teleprompter__beat--countin");
      } else if (prompt.badgeKind === "playing") {
        beatBadgeEl.classList.add("routine-teleprompter__beat--playing");
      }

      beatBadgeEl.textContent = prompt.badge;
      if (nowKickerEl) {
        nowKickerEl.textContent = prompt.kicker;
      }
      nowMoveEl.textContent = prompt.nowMove;

      if (nowRepeatEl) {
        nowRepeatEl.textContent = prompt.nowRepeat;
        nowRepeatEl.hidden = !prompt.nowRepeat;
      }
      if (nowDetailEl) {
        nowDetailEl.textContent = prompt.nowDetail;
        nowDetailEl.hidden = !prompt.nowDetail;
      }

      nextMoveEl.textContent = prompt.nextMove;
      if (prompt.nextImminent) {
        nextMoveEl.classList.add("routine-teleprompter__next--imminent");
      }
      if (nextDistanceEl) {
        nextDistanceEl.textContent = prompt.nextDistance;
        nextDistanceEl.hidden = !prompt.nextDistance;
      }
      if (progressFillEl) {
        progressFillEl.style.width = prompt.progressPct.toFixed(1) + "%";
      }
      if (practiceReplayBtn) {
        practiceReplayBtn.hidden = !prompt.showReplay;
      }
      refitActivePromptSizes();
    }

    var lastTime = -999;
    var lastPlayerState = -999;
    function tick(force) {
      if (destroyed) {
        return;
      }
      var pl = getPlayer();
      var pState = (pl && typeof pl.getPlayerState === "function") ? pl.getPlayerState() : -1;

      if (pl && pendingAutoPlayOnceReady && typeof pl.playVideo === "function") {
        pendingAutoPlayOnceReady = false;
        pendingInitialCue = false;
        isCuedAtPreRoll = false;
        hasPlayedInSession = true;
        var autoPreSec = getPracticePreRollSec(timeMap);
        resetClockAnchor(autoPreSec);
        if (typeof pl.setPlaybackRate === "function") {
          pl.setPlaybackRate(currentSpeed);
        }
        if (typeof pl.seekTo === "function") {
          pl.seekTo(autoPreSec, true);
        }
        pl.playVideo();
      } else if (pl && pendingInitialCue && typeof pl.getPlayerState === "function") {
        cuePlayerToPreRollPaused();
      }

      if (pState === 1) {
        hasPlayedInSession = true;
        if (isCuedAtPreRoll) {
          isCuedAtPreRoll = false;
          var syncPreSec = getPracticePreRollSec(timeMap);
          if (typeof pl.setPlaybackRate === "function") {
            pl.setPlaybackRate(currentSpeed);
          }
          if (typeof pl.getCurrentTime === "function" && typeof pl.seekTo === "function") {
            var extStartT = pl.getCurrentTime();
            if (Math.abs(extStartT - syncPreSec) > 0.5) {
              pl.seekTo(syncPreSec, true);
              resetClockAnchor(syncPreSec);
            }
          }
        }
      }
      if (pState !== lastPlayerState) {
        lastPlayerState = pState;
        syncPracticeButtonsUI();
      }

      if (pl && typeof pl.getCurrentTime === "function") {
        var rawT = pl.getCurrentTime();
        var t = rawT;
        if (pState === 1 && !force) {
          if (Math.abs(rawT - lastRawMediaTime) >= 0.001) {
            resetClockAnchor(rawT);
          } else {
            var dtSec = Math.max(0, (nowWallMs() - clockAnchorWallMs) / 1000) * currentSpeed;
            t = clockAnchorMedia + Math.min(dtSec, 0.32 * currentSpeed);
          }
        } else {
          resetClockAnchor(rawT);
        }

        if (pState === 1 && activeSubLoopRange && t >= activeSubLoopRange.endSec - 0.08 && typeof pl.seekTo === "function") {
          pl.seekTo(activeSubLoopRange.startSec, true);
          resetClockAnchor(activeSubLoopRange.startSec);
          if (typeof pl.playVideo === "function") {
            pl.playVideo();
          }
          t = activeSubLoopRange.startSec;
        } else if (isPracticeMode && !activeSubLoopRange && normalized.totalBeats > 0) {
          var curBeatCheck = timeMap.beatAtTime(t);
          if (curBeatCheck < normalized.totalBeats - 0.5) {
            endHandledForRun = false;
          } else if (pState === 1 && curBeatCheck >= normalized.totalBeats + 0.15) {
            if (loopRoutine && typeof pl.seekTo === "function") {
              var loopPreSec = getPracticePreRollSec(timeMap);
              pl.seekTo(loopPreSec, true);
              resetClockAnchor(loopPreSec);
              if (typeof pl.playVideo === "function") {
                pl.playVideo();
              }
              t = loopPreSec;
            } else if (!endHandledForRun) {
              endHandledForRun = true;
              if (typeof pl.pauseVideo === "function") {
                pl.pauseVideo();
              }
              syncPracticeButtonsUI();
              force = true;
            }
          }
        }

        if (force || Math.abs(t - lastTime) >= 0.004) {
          lastTime = t;
          var st = computeKaraokeState(normalized, timeMap, t, lookaheadBeats);
          applyStateToDOM(st);
        }
      } else if (force && isPracticeMode && isCuedAtPreRoll) {
        applyStateToDOM(computeKaraokeState(normalized, timeMap, getPracticePreRollSec(timeMap), lookaheadBeats));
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

    if (opts.autoEnterPractice) {
      enterPracticeMode({ fromUserGesture: false });
    } else {
      tick(true);
    }

    return {
      enterPracticeMode: enterPracticeMode,
      exitPracticeMode: exitPracticeMode,
      isPracticeMode: function() { return isPracticeMode; },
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
        if (isPracticeMode) {
          exitPracticeMode();
        }
        if (rafId && typeof root.cancelAnimationFrame === "function") {
          root.cancelAnimationFrame(rafId);
        }
        if (pollTimer) {
          clearInterval(pollTimer);
        }
        if (typeof document !== "undefined") {
          document.removeEventListener("lindy:segment-cleared", clearLoopHighlights);
          if (stageEl) {
            document.removeEventListener("click", onDocumentClick);
            document.removeEventListener("keydown", onDocumentKeyDown);
            document.removeEventListener("fullscreenchange", onFullscreenChange);
            document.removeEventListener("webkitfullscreenchange", onFullscreenChange);
            if (typeof root.removeEventListener === "function") {
              root.removeEventListener("resize", onWindowResize);
              root.removeEventListener("hashchange", onHashChange);
            }
          }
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

  function isPracticeHash(hash) {
    return /^#(?:practice|practice-mode|synchronized-practice)$/i.test(String(hash || ""));
  }

  function hasPracticeUrlFlag() {
    if (!root.location) {
      return false;
    }
    var search = String(root.location.search || "");
    var hash = String(root.location.hash || "");
    return /[?&]practice=(?:1|true)\b/i.test(search) || isPracticeHash(hash);
  }

  function autoHydratePageCharts() {
    if (typeof document === "undefined") {
      return;
    }
    var containers = document.querySelectorAll("[data-routine-viz-mount]");
    var autoPracticeRequested = hasPracticeUrlFlag();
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
        var stageEl = mountEl.closest ? mountEl.closest("[data-practice-stage]") : null;
        var enablePractice = Boolean(mode === "karaoke" && stageEl);
        var innerTarget = mountEl.querySelector("[data-routine-viz-ssr]") || mountEl;
        innerTarget.innerHTML = renderChartHTML(norm, {
          mode: mode,
          enablePracticeMode: enablePractice,
          lookaheadBeats: lookaheadInit,
          heading: cfg.heading !== undefined ? cfg.heading : "Choreography Sequence"
        });
        if (mode === "karaoke") {
          mountKaraokeController(innerTarget, norm, cfg.sync || {}, {
            playerKey: cfg.playerKey || "videoid_1",
            practiceStageEl: stageEl,
            autoEnterPractice: Boolean(enablePractice && autoPracticeRequested)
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
    formatItemDetailText: formatItemDetailText,
    formatNextItemSummary: formatNextItemSummary,
    getPracticePreRollSec: getPracticePreRollSec,
    computeRoutinePromptMetrics: computeRoutinePromptMetrics,
    computeAdaptivePromptFontRem: computeAdaptivePromptFontRem,
    formatPromptDisplay: formatPromptDisplay,
    fitLinearBpmFromBarTaps: fitLinearBpmFromBarTaps,
    renderChartHTML: renderChartHTML,
    mountKaraokeController: mountKaraokeController,
    mountReferenceInteractions: mountReferenceInteractions,
    isPracticeHash: isPracticeHash,
    hasPracticeUrlFlag: hasPracticeUrlFlag,
    autoHydratePageCharts: autoHydratePageCharts
  };
})(typeof window !== "undefined" ? window : globalThis);
