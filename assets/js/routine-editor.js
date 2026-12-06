(function(root) {
  "use strict";

  var CONTRIBUTOR_STORAGE_KEY = "lindy_contributor_name";
  var DRAFT_KEY_PREFIX = "lc_routine_seq_draft_v1_";
  var DRAFT_INDEX_KEY = "lc_routine_seq_draft_index_v1";

  function slugify(str, sep) {
    if (root.LindyRoutineVisualizer && root.LindyRoutineVisualizer.slugify) {
      return root.LindyRoutineVisualizer.slugify(str, sep);
    }
    var s = sep || "_";
    return String(str || "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, s)
      .replace(new RegExp("^\\" + s + "|\\" + s + "$", "g"), "");
  }

  function yamlQuote(str) {
    var s = String(str === null || str === undefined ? "" : str);
    return '"' + s.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n") + '"';
  }

  function serializeBarItem(bar, defaultBeatsPerBar, indentStr) {
    var lines = [];
    var isObj = typeof bar === "object" && bar !== null && !Array.isArray(bar);
    if (!isObj) {
      lines.push(indentStr + "- " + yamlQuote(String(bar || "").trim()));
      return lines;
    }

    var beats = Number(bar.beats) > 0 ? Number(bar.beats) : defaultBeatsPerBar;
    var hasCustomBeats = beats !== defaultBeatsPerBar;
    var hasSplits = Array.isArray(bar.splits) && bar.splits.length > 0;
    var phraseBreak = Boolean(bar.phrase_break);

    if (hasSplits) {
      lines.push(indentStr + "- beats: " + beats);
      if (phraseBreak) {
        lines.push(indentStr + "  phrase_break: true");
      }
      lines.push(indentStr + "  splits:");
      for (var i = 0; i < bar.splits.length; i++) {
        var sp = bar.splits[i] || {};
        var spMove = String(sp.move || "").trim();
        var spBeats = Number(sp.beats) > 0 ? Number(sp.beats) : 4;
        lines.push(indentStr + "    - move: " + yamlQuote(spMove));
        lines.push(indentStr + "      beats: " + spBeats);
        if (sp.jazz) {
          lines.push(indentStr + "      jazz: " + String(sp.jazz).trim());
        }
        if (sp.aerial) {
          lines.push(indentStr + "      aerial: " + String(sp.aerial).trim());
        }
        if (sp.link === false) {
          lines.push(indentStr + "      link: false");
        }
        if (sp.note && String(sp.note).trim()) {
          lines.push(indentStr + "      note: " + yamlQuote(String(sp.note).trim()));
        }
      }
      return lines;
    }

    var mv = String(bar.move || "").trim();
    var note = bar.note ? String(bar.note).trim() : "";
    var jazz = bar.jazz ? String(bar.jazz).trim() : "";
    var aerial = bar.aerial ? String(bar.aerial).trim() : "";
    var linkFalse = bar.link === false;

    if (!hasCustomBeats && !phraseBreak && !note && !jazz && !aerial && !linkFalse) {
      lines.push(indentStr + "- " + yamlQuote(mv));
      return lines;
    }

    lines.push(indentStr + "- move: " + yamlQuote(mv));
    if (hasCustomBeats) {
      lines.push(indentStr + "  beats: " + beats);
    }
    if (jazz) {
      lines.push(indentStr + "  jazz: " + jazz);
    }
    if (aerial) {
      lines.push(indentStr + "  aerial: " + aerial);
    }
    if (linkFalse) {
      lines.push(indentStr + "  link: false");
    }
    if (note) {
      lines.push(indentStr + "  note: " + yamlQuote(note));
    }
    if (phraseBreak) {
      lines.push(indentStr + "  phrase_break: true");
    }
    return lines;
  }

  function serializeRoutineYaml(routineObj) {
    var r = routineObj || {};
    var bpb = Number(r.beats_per_bar) > 0 ? Number(r.beats_per_bar) : 8;
    var bpp = Number(r.bars_per_phrase) > 0 ? parseInt(r.bars_per_phrase, 10) : 4;
    var lines = [];

    lines.push("beats_per_bar: " + bpb);
    lines.push("bars_per_phrase: " + bpp);
    if (r.default_bpm && Number(r.default_bpm) > 0) {
      lines.push("default_bpm: " + Number(r.default_bpm));
    }

    var secs = Array.isArray(r.sections) ? r.sections : [];
    if (secs.length === 0 && Array.isArray(r.bars)) {
      lines.push("bars:");
      for (var bi = 0; bi < r.bars.length; bi++) {
        lines = lines.concat(serializeBarItem(r.bars[bi], bpb, "  "));
      }
      return lines.join("\n") + "\n";
    }

    if (secs.length === 1 && !String(secs[0].title || "").trim() && (!secs[0].bars_per_phrase || Number(secs[0].bars_per_phrase) === bpp)) {
      lines.push("bars:");
      var flatBars = Array.isArray(secs[0].bars) ? secs[0].bars : [];
      for (var fb = 0; fb < flatBars.length; fb++) {
        lines = lines.concat(serializeBarItem(flatBars[fb], bpb, "  "));
      }
      return lines.join("\n") + "\n";
    }

    lines.push("sections:");
    for (var s = 0; s < secs.length; s++) {
      var sec = secs[s] || {};
      var sTitle = String(sec.title || ("Section " + (s + 1))).trim();
      var sId = String(sec.id || slugify(sTitle, "_"));
      lines.push("  - id: " + sId);
      lines.push("    title: " + yamlQuote(sTitle));
      if (sec.bars_per_phrase && parseInt(sec.bars_per_phrase, 10) !== bpp) {
        lines.push("    bars_per_phrase: " + parseInt(sec.bars_per_phrase, 10));
      }
      if (Array.isArray(sec.phrase_labels) && sec.phrase_labels.length > 0) {
        var plStr = sec.phrase_labels.map(function(x) { return yamlQuote(x); }).join(", ");
        lines.push("    phrase_labels: [" + plStr + "]");
      }
      lines.push("    bars:");
      var sBars = Array.isArray(sec.bars) ? sec.bars : [];
      for (var k = 0; k < sBars.length; k++) {
        lines = lines.concat(serializeBarItem(sBars[k], bpb, "      "));
      }
    }
    return lines.join("\n") + "\n";
  }

  function stripYamlComment(line) {
    var inSingle = false;
    var inDouble = false;
    for (var i = 0; i < line.length; i++) {
      var ch = line[i];
      if (ch === "\\" && inDouble) {
        i += 1;
        continue;
      }
      if (ch === "'" && !inDouble) {
        inSingle = !inSingle;
      } else if (ch === '"' && !inSingle) {
        inDouble = !inDouble;
      } else if (ch === "#" && !inSingle && !inDouble) {
        if (i === 0 || /\s/.test(line[i - 1])) {
          return line.slice(0, i);
        }
      }
    }
    return line;
  }

  function parseScalar(raw) {
    var s = String(raw || "").trim();
    if (!s) {
      return "";
    }
    if ((s[0] === '"' && s[s.length - 1] === '"') || (s[0] === "'" && s[s.length - 1] === "'")) {
      var quote = s[0];
      var inner = s.slice(1, -1);
      if (quote === '"') {
        return inner.replace(/\\n/g, "\n").replace(/\\"/g, '"').replace(/\\\\/g, "\\");
      }
      return inner.replace(/''/g, "'");
    }
    if (s === "true") { return true; }
    if (s === "false") { return false; }
    if (s === "null" || s === "~") { return null; }
    if (/^-?\d+(?:\.\d+)?$/.test(s)) {
      return Number(s);
    }
    if (s[0] === "[" && s[s.length - 1] === "]") {
      var body = s.slice(1, -1).trim();
      if (!body) {
        return [];
      }
      var items = [];
      var cur = "";
      var inQ = null;
      for (var i = 0; i < body.length; i++) {
        var c = body[i];
        if (c === "\\" && inQ === '"') {
          cur += c + (body[i + 1] || "");
          i += 1;
          continue;
        }
        if ((c === '"' || c === "'") && (!inQ || inQ === c)) {
          inQ = inQ ? null : c;
          cur += c;
        } else if (c === "," && !inQ) {
          items.push(parseScalar(cur));
          cur = "";
        } else {
          cur += c;
        }
      }
      items.push(parseScalar(cur));
      return items;
    }
    return s;
  }

  function splitKeyVal(str) {
    var inSingle = false;
    var inDouble = false;
    for (var i = 0; i < str.length; i++) {
      var c = str[i];
      if (c === "\\" && inDouble) {
        i += 1;
        continue;
      }
      if (c === "'" && !inDouble) {
        inSingle = !inSingle;
      } else if (c === '"' && !inSingle) {
        inDouble = !inDouble;
      } else if (c === ":" && !inSingle && !inDouble) {
        if (i === str.length - 1 || /\s/.test(str[i + 1])) {
          return {
            key: str.slice(0, i).trim(),
            val: str.slice(i + 1).trim()
          };
        }
      }
    }
    return null;
  }

  function parseRoutineYaml(yamlText) {
    var rawLines = String(yamlText || "").replace(/\r\n/g, "\n").split("\n");
    var tokens = [];
    for (var i = 0; i < rawLines.length; i++) {
      var cleaned = stripYamlComment(rawLines[i]).replace(/\s+$/, "");
      if (!cleaned.trim()) {
        continue;
      }
      var indentMatch = cleaned.match(/^( *)/);
      var indent = indentMatch ? indentMatch[1].length : 0;
      if (/^\t/.test(cleaned)) {
        throw new Error("Line " + (i + 1) + ": Please use spaces instead of tabs for YAML indentation.");
      }
      tokens.push({ lineNum: i + 1, indent: indent, text: cleaned.slice(indent) });
    }

    if (tokens.length === 0) {
      throw new Error("YAML content is empty.");
    }

    var idx = 0;

    function parseBlock(minIndent) {
      if (idx >= tokens.length || tokens[idx].indent < minIndent) {
        return null;
      }
      if (tokens[idx].text.indexOf("- ") === 0 || tokens[idx].text === "-") {
        return parseSeq(tokens[idx].indent);
      }
      return parseMap(tokens[idx].indent);
    }

    function parseMap(mapIndent) {
      var obj = {};
      while (idx < tokens.length && tokens[idx].indent === mapIndent) {
        var tok = tokens[idx];
        if (tok.text.indexOf("- ") === 0 || tok.text === "-") {
          break;
        }
        var kv = splitKeyVal(tok.text);
        if (!kv) {
          throw new Error("Line " + tok.lineNum + ": Expected 'key: value', got '" + tok.text + "'.");
        }
        idx += 1;
        if (kv.val === "") {
          if (idx < tokens.length && tokens[idx].indent > mapIndent) {
            obj[kv.key] = parseBlock(tokens[idx].indent);
          } else {
            obj[kv.key] = null;
          }
        } else {
          obj[kv.key] = parseScalar(kv.val);
        }
      }
      return obj;
    }

    function parseSeq(seqIndent) {
      var arr = [];
      while (idx < tokens.length && tokens[idx].indent === seqIndent) {
        var tok = tokens[idx];
        if (tok.text !== "-" && tok.text.indexOf("- ") !== 0) {
          break;
        }
        var rest = tok.text === "-" ? "" : tok.text.slice(2).trim();
        idx += 1;
        if (!rest) {
          if (idx < tokens.length && tokens[idx].indent > seqIndent) {
            arr.push(parseBlock(tokens[idx].indent));
          } else {
            arr.push(null);
          }
          continue;
        }
        var inlineKv = splitKeyVal(rest);
        if (inlineKv) {
          var itemObj = {};
          var itemIndent = seqIndent + 2;
          if (inlineKv.val === "") {
            if (idx < tokens.length && tokens[idx].indent > seqIndent) {
              itemObj[inlineKv.key] = parseBlock(tokens[idx].indent);
            } else {
              itemObj[inlineKv.key] = null;
            }
          } else {
            itemObj[inlineKv.key] = parseScalar(inlineKv.val);
          }
          while (idx < tokens.length && tokens[idx].indent >= itemIndent) {
            var subTok = tokens[idx];
            if (subTok.indent > itemIndent) {
              throw new Error("Line " + subTok.lineNum + ": Unexpected indentation inside list item.");
            }
            if (subTok.text === "-" || subTok.text.indexOf("- ") === 0) {
              break;
            }
            var subKv = splitKeyVal(subTok.text);
            if (!subKv) {
              throw new Error("Line " + subTok.lineNum + ": Invalid mapping property '" + subTok.text + "'.");
            }
            idx += 1;
            if (subKv.val === "") {
              if (idx < tokens.length && tokens[idx].indent > itemIndent) {
                itemObj[subKv.key] = parseBlock(tokens[idx].indent);
              } else {
                itemObj[subKv.key] = null;
              }
            } else {
              itemObj[subKv.key] = parseScalar(subKv.val);
            }
          }
          arr.push(itemObj);
        } else {
          arr.push(parseScalar(rest));
        }
      }
      return arr;
    }

    var parsed = parseBlock(tokens[0].indent);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("Routine YAML top level must be a mapping (with 'sections:' or 'bars:').");
    }
    return parsed;
  }

  function validateRoutineObject(obj) {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
      return { ok: false, error: "Routine data must be a YAML mapping." };
    }
    var bpb = Number(obj.beats_per_bar || 8);
    if (!isFinite(bpb) || bpb < 1 || bpb > 32) {
      return { ok: false, error: "beats_per_bar must be between 1 and 32." };
    }
    var bpp = Number(obj.bars_per_phrase || 4);
    if (!isFinite(bpp) || bpp < 1 || bpp > 32) {
      return { ok: false, error: "bars_per_phrase must be between 1 and 32." };
    }
    if (obj.phrases) {
      return { ok: false, error: "Nested 'phrases:' is not used; please list bars directly in a flat 'bars:' list." };
    }

    var sections = [];
    if (Array.isArray(obj.sections) && obj.sections.length > 0) {
      sections = obj.sections;
    } else if (Array.isArray(obj.bars) && obj.bars.length > 0) {
      sections = [{ title: "", bars: obj.bars }];
    } else {
      return { ok: false, error: "Please define at least one bar in 'bars:' or 'sections:'." };
    }

    var totalBars = 0;
    for (var s = 0; s < sections.length; s++) {
      var sec = sections[s];
      if (!sec || typeof sec !== "object") {
        return { ok: false, error: "Section #" + (s + 1) + " must be an object." };
      }
      if (sec.phrases) {
        return { ok: false, error: "Section #" + (s + 1) + ": use a flat 'bars:' list instead of nested 'phrases:'." };
      }
      var bars = sec.bars;
      if (!Array.isArray(bars) || bars.length === 0) {
        return { ok: false, error: "Section #" + (s + 1) + " must include a non-empty 'bars:' list." };
      }
      for (var b = 0; b < bars.length; b++) {
        totalBars += 1;
        var bar = bars[b];
        if (typeof bar === "string") {
          if (!bar.trim()) {
            return { ok: false, error: "Bar #" + totalBars + " move name cannot be empty." };
          }
          continue;
        }
        if (!bar || typeof bar !== "object" || Array.isArray(bar)) {
          return { ok: false, error: "Bar #" + totalBars + " must be a move string or bar object." };
        }
        var barBeats = bar.beats !== undefined ? Number(bar.beats) : bpb;
        if (!isFinite(barBeats) || barBeats <= 0 || barBeats > 64) {
          return { ok: false, error: "Bar #" + totalBars + " has invalid beats value." };
        }
        if (Array.isArray(bar.splits) && bar.splits.length > 0) {
          var splitSum = 0;
          for (var sp = 0; sp < bar.splits.length; sp++) {
            var spObj = bar.splits[sp];
            if (!spObj || typeof spObj !== "object" || !String(spObj.move || "").trim()) {
              return { ok: false, error: "Bar #" + totalBars + " split #" + (sp + 1) + " requires a move name." };
            }
            var spB = Number(spObj.beats);
            if (!isFinite(spB) || spB <= 0) {
              return { ok: false, error: "Bar #" + totalBars + " split #" + (sp + 1) + " requires positive beats." };
            }
            splitSum += spB;
          }
          if (Math.abs(splitSum - barBeats) > 0.01) {
            return {
              ok: false,
              error: "Bar #" + totalBars + " split beats sum to " + splitSum + ", which does not match bar beats (" + barBeats + ")."
            };
          }
        } else if (!String(bar.move || "").trim()) {
          return { ok: false, error: "Bar #" + totalBars + " requires a move name." };
        }
      }
    }

    return { ok: true };
  }

  root.LindyRoutineYAML = {
    serializeRoutineYaml: serializeRoutineYaml,
    parseRoutineYaml: parseRoutineYaml,
    validateRoutineObject: validateRoutineObject
  };

  if (typeof document === "undefined") {
    return;
  }

  var form = document.getElementById("routineSequenceForm");
  if (!form) {
    return;
  }

  var siteEmail = form.getAttribute("data-site-email") || "lindycollectionsite@gmail.com";
  var githubRepo = form.getAttribute("data-github-repo") || "lindycollection/www.lindycollection.com";

  var catalogEl = document.getElementById("routineEditorCatalog");
  var rawCatalog = { routines: [], routineData: {}, moves: [] };
  if (catalogEl) {
    try {
      rawCatalog = JSON.parse(catalogEl.textContent || "{}");
    } catch (e) {}
  }

  var catalogLookup = { jazz: {}, aerials: {}, byTitle: {} };
  var moveByTitleLower = {};
  var datalistEl = document.getElementById("reMovesDatalist");
  if (Array.isArray(rawCatalog.moves)) {
    rawCatalog.moves.sort(function(a, b) {
      return String(a.title || "").localeCompare(String(b.title || ""));
    });
    for (var mi = 0; mi < rawCatalog.moves.length; mi++) {
      var m = rawCatalog.moves[mi];
      if (m.col === "jazz") {
        catalogLookup.jazz[m.id] = m.url;
      } else if (m.col === "aerials") {
        catalogLookup.aerials[m.id] = m.url;
      }
      var tl = String(m.title || "").trim().toLowerCase();
      if (tl) {
        catalogLookup.byTitle[tl] = m.url;
        moveByTitleLower[tl] = m;
      }
      if (datalistEl && m.title) {
        var opt = document.createElement("option");
        opt.value = m.title;
        datalistEl.appendChild(opt);
      }
    }
  }

  var contributorInput = document.getElementById("contributorName");
  if (contributorInput) {
    try {
      var savedContributor = root.localStorage.getItem(CONTRIBUTOR_STORAGE_KEY);
      if (savedContributor && !contributorInput.value.trim()) {
        contributorInput.value = savedContributor;
      }
      contributorInput.addEventListener("change", function() {
        if (contributorInput.value.trim()) {
          root.localStorage.setItem(CONTRIBUTOR_STORAGE_KEY, contributorInput.value.trim());
        }
      });
    } catch (e) {}
  }

  function toEditableState(rawObj) {
    var r = rawObj || {};
    var bpb = Number(r.beats_per_bar) > 0 ? Number(r.beats_per_bar) : 8;
    var bpp = Number(r.bars_per_phrase) > 0 ? parseInt(r.bars_per_phrase, 10) : 4;
    var defBpm = r.default_bpm ? String(r.default_bpm) : "";
    var rawSecs = [];
    if (Array.isArray(r.sections) && r.sections.length > 0) {
      rawSecs = r.sections;
    } else if (Array.isArray(r.bars) && r.bars.length > 0) {
      rawSecs = [{ id: "section_1", title: "Chorus 1", bars: r.bars }];
    } else {
      rawSecs = [{
        id: "chorus_1",
        title: "Chorus 1",
        bars: [{ isSplit: false, beats: bpb, move: "", note: "", phrase_break: false, splits: [] }]
      }];
    }

    var sections = rawSecs.map(function(sec, sIdx) {
      var barsRaw = Array.isArray(sec.bars) ? sec.bars : [];
      var bars = barsRaw.map(function(b) {
        if (typeof b === "string") {
          return {
            isSplit: false,
            beats: bpb,
            move: b,
            note: "",
            jazz: "",
            aerial: "",
            phrase_break: false,
            splits: []
          };
        }
        var bo = b || {};
        var bBeats = Number(bo.beats) > 0 ? Number(bo.beats) : bpb;
        if (Array.isArray(bo.splits) && bo.splits.length > 0) {
          return {
            isSplit: true,
            beats: bBeats,
            move: "",
            note: "",
            jazz: "",
            aerial: "",
            phrase_break: Boolean(bo.phrase_break),
            splits: bo.splits.map(function(sp) {
              return {
                move: String((sp && sp.move) || ""),
                beats: Number(sp && sp.beats) > 0 ? Number(sp.beats) : 4,
                note: String((sp && sp.note) || ""),
                jazz: String((sp && sp.jazz) || ""),
                aerial: String((sp && sp.aerial) || "")
              };
            })
          };
        }
        return {
          isSplit: false,
          beats: bBeats,
          move: String(bo.move || ""),
          note: String(bo.note || ""),
          jazz: String(bo.jazz || ""),
          aerial: String(bo.aerial || ""),
          phrase_break: Boolean(bo.phrase_break),
          splits: []
        };
      });
      if (bars.length === 0) {
        bars.push({ isSplit: false, beats: bpb, move: "", note: "", jazz: "", aerial: "", phrase_break: false, splits: [] });
      }
      return {
        id: String(sec.id || ("section_" + (sIdx + 1))),
        title: String(sec.title !== undefined ? sec.title : ("Chorus " + (sIdx + 1))),
        bars_per_phrase: sec.bars_per_phrase ? String(sec.bars_per_phrase) : "",
        bars: bars
      };
    });

    return {
      beats_per_bar: bpb,
      bars_per_phrase: bpp,
      default_bpm: defBpm,
      sections: sections
    };
  }

  function stateToRoutineObject(st) {
    var bpb = Number(st.beats_per_bar) > 0 ? Number(st.beats_per_bar) : 8;
    var bpp = Number(st.bars_per_phrase) > 0 ? parseInt(st.bars_per_phrase, 10) : 4;
    var out = {
      beats_per_bar: bpb,
      bars_per_phrase: bpp
    };
    if (st.default_bpm && Number(st.default_bpm) > 0) {
      out.default_bpm = Number(st.default_bpm);
    }

    function matchExplicitSlug(moveText, explicitJazz, explicitAerial) {
      var res = { jazz: explicitJazz || "", aerial: explicitAerial || "" };
      if (!res.jazz && !res.aerial && moveText) {
        var mHit = moveByTitleLower[String(moveText).trim().toLowerCase()];
        if (mHit) {
          if (mHit.col === "jazz") { res.jazz = mHit.id; }
          if (mHit.col === "aerials") { res.aerial = mHit.id; }
        }
      }
      return res;
    }

    out.sections = st.sections.map(function(sec, sIdx) {
      var sTitle = String(sec.title || "").trim();
      var secObj = {
        id: slugify(sTitle || sec.id || ("section_" + (sIdx + 1)), "_"),
        title: sTitle
      };
      if (sec.bars_per_phrase && parseInt(sec.bars_per_phrase, 10) > 0 && parseInt(sec.bars_per_phrase, 10) !== bpp) {
        secObj.bars_per_phrase = parseInt(sec.bars_per_phrase, 10);
      }
      secObj.bars = sec.bars.map(function(bar) {
        var barBeats = Number(bar.beats) > 0 ? Number(bar.beats) : bpb;
        if (bar.isSplit) {
          var splitBar = {
            beats: barBeats,
            splits: bar.splits.map(function(sp) {
              var spMv = String(sp.move || "").trim();
              var spLinks = matchExplicitSlug(spMv, sp.jazz, sp.aerial);
              var spOut = {
                move: spMv,
                beats: Number(sp.beats) > 0 ? Number(sp.beats) : 4
              };
              if (spLinks.jazz) { spOut.jazz = spLinks.jazz; }
              if (spLinks.aerial) { spOut.aerial = spLinks.aerial; }
              if (sp.note && String(sp.note).trim()) {
                spOut.note = String(sp.note).trim();
              }
              return spOut;
            })
          };
          if (bar.phrase_break) {
            splitBar.phrase_break = true;
          }
          return splitBar;
        }
        var mv = String(bar.move || "").trim();
        var note = bar.note ? String(bar.note).trim() : "";
        var links = matchExplicitSlug(mv, bar.jazz, bar.aerial);
        var needsObj = barBeats !== bpb || Boolean(note) || Boolean(bar.phrase_break);
        if (!needsObj) {
          return mv;
        }
        var bOut = { move: mv };
        if (barBeats !== bpb) { bOut.beats = barBeats; }
        if (links.jazz) { bOut.jazz = links.jazz; }
        if (links.aerial) { bOut.aerial = links.aerial; }
        if (note) { bOut.note = note; }
        if (bar.phrase_break) { bOut.phrase_break = true; }
        return bOut;
      });
      return secObj;
    });

    return out;
  }

  var editorState = toEditableState(null);
  var activeTab = "builder"; // "builder" | "yaml"

  var routineSelect = document.getElementById("routineSelect");
  var newRoutineFields = document.getElementById("newRoutineFields");
  var newRoutineTitle = document.getElementById("newRoutineTitle");
  var newRoutineId = document.getElementById("newRoutineId");
  var beatsPerBarInput = document.getElementById("beatsPerBar");
  var barsPerPhraseInput = document.getElementById("barsPerPhrase");
  var defaultBpmInput = document.getElementById("defaultBpm");
  var sectionsListEl = document.getElementById("reSectionsList");
  var rawYamlEl = document.getElementById("reRawYaml");
  var yamlErrorEl = document.getElementById("reYamlError");
  var previewMountEl = document.getElementById("reLivePreviewMount");
  var draftBadgeEl = document.getElementById("reDraftBadge");
  var linkToCalibrator = document.getElementById("linkToCalibrator");

  var routineById = {};
  if (routineSelect && Array.isArray(rawCatalog.routines)) {
    rawCatalog.routines.slice().sort(function(a, b) {
      return String(a.title || "").localeCompare(String(b.title || ""));
    }).forEach(function(r) {
      routineById[r.id] = r;
      routineById[r.stem] = r;
      var opt = document.createElement("option");
      var hasExistingSeq = Boolean(rawCatalog.routineData && rawCatalog.routineData[r.id]);
      opt.value = r.id;
      opt.textContent = r.title + (hasExistingSeq ? " (has sequence)" : "");
      routineSelect.appendChild(opt);
    });
    var newOpt = document.createElement("option");
    newOpt.value = "__new__";
    newOpt.textContent = "+ Propose a New Routine Page…";
    routineSelect.appendChild(newOpt);
  }

  function getActiveRoutineId() {
    if (!routineSelect) { return ""; }
    if (routineSelect.value === "__new__") {
      return slugify((newRoutineId && newRoutineId.value) || (newRoutineTitle && newRoutineTitle.value) || "", "_");
    }
    return routineSelect.value.trim();
  }

  function getActiveRoutineTitle() {
    if (!routineSelect) { return ""; }
    if (routineSelect.value === "__new__") {
      return (newRoutineTitle && newRoutineTitle.value.trim()) || "";
    }
    var r = routineById[routineSelect.value];
    return r ? r.title : routineSelect.value;
  }

  function saveDraft() {
    var rid = getActiveRoutineId() || "_unsaved";
    try {
      var rObj = activeTab === "yaml" ? parseRoutineYaml(rawYamlEl.value) : stateToRoutineObject(editorState);
      var payload = {
        id: rid,
        title: getActiveRoutineTitle() || rid,
        updatedAt: new Date().toISOString(),
        routine: rObj
      };
      root.localStorage.setItem(DRAFT_KEY_PREFIX + rid, JSON.stringify(payload));
      var idxRaw = JSON.parse(root.localStorage.getItem(DRAFT_INDEX_KEY) || "{}");
      idxRaw[rid] = { id: rid, title: payload.title, updatedAt: payload.updatedAt };
      root.localStorage.setItem(DRAFT_INDEX_KEY, JSON.stringify(idxRaw));
      if (draftBadgeEl) {
        draftBadgeEl.textContent = "Draft saved locally (" + rid + ")";
      }
      if (linkToCalibrator && rid && rid !== "_unsaved") {
        var baseHref = linkToCalibrator.getAttribute("href").split("?")[0];
        linkToCalibrator.setAttribute("href", baseHref + "?routine=" + encodeURIComponent(rid));
      }
    } catch (e) {}
  }

  function loadRoutineSelection(rid) {
    if (!rid || rid === "__new__") {
      editorState = toEditableState(null);
      syncHeaderInputsFromState();
      renderBuilder();
      refreshPreviewAndSave(false);
      return;
    }
    var loaded = null;
    try {
      var draftStr = root.localStorage.getItem(DRAFT_KEY_PREFIX + rid);
      if (draftStr) {
        var parsedDraft = JSON.parse(draftStr);
        if (parsedDraft && parsedDraft.routine) {
          loaded = parsedDraft.routine;
          if (draftBadgeEl) {
            draftBadgeEl.textContent = "Loaded saved browser draft (" + rid + ")";
          }
        }
      }
    } catch (e) {}
    if (!loaded && rawCatalog.routineData && rawCatalog.routineData[rid]) {
      loaded = rawCatalog.routineData[rid];
      if (draftBadgeEl) {
        draftBadgeEl.textContent = "Loaded published sequence (" + rid + ")";
      }
    }
    editorState = toEditableState(loaded);
    syncHeaderInputsFromState();
    if (activeTab === "yaml" && rawYamlEl) {
      rawYamlEl.value = serializeRoutineYaml(stateToRoutineObject(editorState));
    } else {
      renderBuilder();
    }
    refreshPreviewAndSave(false);
  }

  function syncHeaderInputsFromState() {
    if (beatsPerBarInput) { beatsPerBarInput.value = String(editorState.beats_per_bar); }
    if (barsPerPhraseInput) { barsPerPhraseInput.value = String(editorState.bars_per_phrase); }
    if (defaultBpmInput) { defaultBpmInput.value = editorState.default_bpm || ""; }
  }

  function resolveHintText(moveName) {
    if (!moveName || !root.LindyRoutineVisualizer) {
      return "";
    }
    var norm = root.LindyRoutineVisualizer.normalizeRoutine({ bars: [moveName] }, catalogLookup);
    if (norm.items[0] && norm.items[0].url) {
      return "\u2197 Links to " + norm.items[0].url;
    }
    return "";
  }

  function refreshPreviewAndSave(shouldSave) {
    if (!previewMountEl || !root.LindyRoutineVisualizer) {
      return;
    }
    var rObj = null;
    if (activeTab === "yaml") {
      try {
        rObj = parseRoutineYaml(rawYamlEl.value);
        var vCheck = validateRoutineObject(rObj);
        if (!vCheck.ok) {
          yamlErrorEl.textContent = vCheck.error;
          yamlErrorEl.style.display = "block";
        } else {
          yamlErrorEl.style.display = "none";
        }
      } catch (err) {
        yamlErrorEl.textContent = err.message;
        yamlErrorEl.style.display = "block";
        return;
      }
    } else {
      rObj = stateToRoutineObject(editorState);
    }

    var norm = root.LindyRoutineVisualizer.normalizeRoutine(rObj, catalogLookup);
    previewMountEl.innerHTML = root.LindyRoutineVisualizer.renderChartHTML(norm, {
      mode: "reference",
      heading: "Choreography Sequence"
    });
    root.LindyRoutineVisualizer.mountReferenceInteractions(previewMountEl);
    if (shouldSave !== false) {
      saveDraft();
    }
  }

  function renderBuilder() {
    if (!sectionsListEl) {
      return;
    }
    sectionsListEl.innerHTML = "";
    var globalBarCounter = 0;

    editorState.sections.forEach(function(sec, sIdx) {
      var secBpp = parseInt(sec.bars_per_phrase, 10) || editorState.bars_per_phrase || 4;
      var card = document.createElement("div");
      card.className = "re-section-card";

      var head = document.createElement("div");
      head.className = "re-section-head";

      var fieldsWrap = document.createElement("div");
      fieldsWrap.className = "re-section-fields";

      var titleWrap = document.createElement("div");
      titleWrap.className = "re-mini-field";
      titleWrap.style.flex = "1 1 200px";
      var titleLbl = document.createElement("label");
      titleLbl.textContent = "Section Title";
      var titleInp = document.createElement("input");
      titleInp.type = "text";
      titleInp.className = "re-input";
      titleInp.placeholder = "e.g., Chorus 1 (leave blank for unnamed single section)";
      titleInp.value = sec.title;
      titleInp.addEventListener("input", function() {
        sec.title = titleInp.value;
        refreshPreviewAndSave(true);
      });
      titleWrap.appendChild(titleLbl);
      titleWrap.appendChild(titleInp);

      var bppWrap = document.createElement("div");
      bppWrap.className = "re-mini-field";
      bppWrap.style.width = "130px";
      var bppLbl = document.createElement("label");
      bppLbl.textContent = "Bars / Phrase";
      var bppInp = document.createElement("input");
      bppInp.type = "number";
      bppInp.min = "1";
      bppInp.max = "12";
      bppInp.className = "re-input";
      bppInp.placeholder = "Default (" + editorState.bars_per_phrase + ")";
      bppInp.value = sec.bars_per_phrase;
      bppInp.addEventListener("change", function() {
        sec.bars_per_phrase = bppInp.value.trim();
        renderBuilder();
        refreshPreviewAndSave(true);
      });
      bppWrap.appendChild(bppLbl);
      bppWrap.appendChild(bppInp);

      fieldsWrap.appendChild(titleWrap);
      fieldsWrap.appendChild(bppWrap);

      var secActions = document.createElement("div");
      secActions.style.display = "inline-flex";
      secActions.style.gap = "6px";
      if (sIdx > 0) {
        var upSecBtn = document.createElement("button");
        upSecBtn.type = "button";
        upSecBtn.className = "re-btn re-btn--sm";
        upSecBtn.textContent = "\u2191 Section";
        upSecBtn.onclick = function() {
          var tmp = editorState.sections[sIdx - 1];
          editorState.sections[sIdx - 1] = editorState.sections[sIdx];
          editorState.sections[sIdx] = tmp;
          renderBuilder();
          refreshPreviewAndSave(true);
        };
        secActions.appendChild(upSecBtn);
      }
      if (editorState.sections.length > 1) {
        var delSecBtn = document.createElement("button");
        delSecBtn.type = "button";
        delSecBtn.className = "re-btn re-btn--sm re-btn--danger";
        delSecBtn.textContent = "\u2715 Remove Section";
        delSecBtn.onclick = function() {
          editorState.sections.splice(sIdx, 1);
          renderBuilder();
          refreshPreviewAndSave(true);
        };
        secActions.appendChild(delSecBtn);
      }

      head.appendChild(fieldsWrap);
      head.appendChild(secActions);
      card.appendChild(head);

      var barsWrap = document.createElement("div");
      barsWrap.className = "re-bars-list";

      var phraseNum = 1;
      var barInPhrase = 0;

      sec.bars.forEach(function(bar, bIdx) {
        globalBarCounter += 1;
        barInPhrase += 1;
        var curGlobalBar = globalBarCounter;
        var curPhrase = phraseNum;
        var curBarInPhrase = barInPhrase;
        var isPhraseEnd = barInPhrase >= secBpp || Boolean(bar.phrase_break) || bIdx === sec.bars.length - 1;

        var barRow = document.createElement("div");
        barRow.className = "re-bar-row" + (isPhraseEnd ? " re-bar-row--phrase-end" : "");

        var barTop = document.createElement("div");
        barTop.className = "re-bar-top";

        var badge = document.createElement("span");
        badge.className = "re-bar-badge";
        badge.textContent = "Bar " + curGlobalBar + " (Phrase " + curPhrase + ", Bar " + curBarInPhrase + ")";

        var controls = document.createElement("div");
        controls.className = "re-bar-controls";

        var beatsLbl = document.createElement("label");
        beatsLbl.style.display = "inline-flex";
        beatsLbl.style.alignItems = "center";
        beatsLbl.style.gap = "4px";
        beatsLbl.textContent = "Beats:";
        var beatsInp = document.createElement("input");
        beatsInp.type = "number";
        beatsInp.min = "1";
        beatsInp.max = "32";
        beatsInp.className = "re-input";
        beatsInp.style.width = "56px";
        beatsInp.style.padding = "3px 6px";
        beatsInp.value = String(bar.beats);
        beatsInp.onchange = function() {
          bar.beats = Number(beatsInp.value) || editorState.beats_per_bar;
          renderBuilder();
          refreshPreviewAndSave(true);
        };
        beatsLbl.appendChild(beatsInp);
        controls.appendChild(beatsLbl);

        var splitToggleBtn = document.createElement("button");
        splitToggleBtn.type = "button";
        splitToggleBtn.className = "re-btn re-btn--sm" + (bar.isSplit ? " re-btn--teal" : "");
        splitToggleBtn.textContent = bar.isSplit ? "Split Bar (On)" : "Split Bar";
        splitToggleBtn.onclick = function() {
          bar.isSplit = !bar.isSplit;
          if (bar.isSplit && (!bar.splits || bar.splits.length === 0)) {
            var half = Math.max(1, Math.floor(bar.beats / 2));
            bar.splits = [
              { move: bar.move || "", beats: half, note: bar.note || "", jazz: "", aerial: "" },
              { move: "", beats: Math.max(1, bar.beats - half), note: "", jazz: "", aerial: "" }
            ];
          } else if (!bar.isSplit && bar.splits && bar.splits.length > 0) {
            bar.move = bar.splits[0].move || bar.move;
            bar.note = bar.splits[0].note || bar.note;
          }
          renderBuilder();
          refreshPreviewAndSave(true);
        };
        controls.appendChild(splitToggleBtn);

        var pbLbl = document.createElement("label");
        pbLbl.style.display = "inline-flex";
        pbLbl.style.alignItems = "center";
        pbLbl.style.gap = "3px";
        pbLbl.title = "End the current phrase row immediately after this bar";
        var pbChk = document.createElement("input");
        pbChk.type = "checkbox";
        pbChk.checked = Boolean(bar.phrase_break);
        pbChk.onchange = function() {
          bar.phrase_break = Boolean(pbChk.checked);
          renderBuilder();
          refreshPreviewAndSave(true);
        };
        pbLbl.appendChild(pbChk);
        pbLbl.appendChild(document.createTextNode("Row break"));
        controls.appendChild(pbLbl);

        var dupBtn = document.createElement("button");
        dupBtn.type = "button";
        dupBtn.className = "re-btn re-btn--sm";
        dupBtn.title = "Duplicate bar";
        dupBtn.textContent = "\u29c9";
        dupBtn.onclick = function() {
          var copy = JSON.parse(JSON.stringify(bar));
          sec.bars.splice(bIdx + 1, 0, copy);
          renderBuilder();
          refreshPreviewAndSave(true);
        };
        controls.appendChild(dupBtn);

        if (bIdx > 0) {
          var upBtn = document.createElement("button");
          upBtn.type = "button";
          upBtn.className = "re-btn re-btn--sm";
          upBtn.title = "Move bar up";
          upBtn.textContent = "\u2191";
          upBtn.onclick = function() {
            var t = sec.bars[bIdx - 1];
            sec.bars[bIdx - 1] = sec.bars[bIdx];
            sec.bars[bIdx] = t;
            renderBuilder();
            refreshPreviewAndSave(true);
          };
          controls.appendChild(upBtn);
        }
        if (bIdx < sec.bars.length - 1) {
          var dnBtn = document.createElement("button");
          dnBtn.type = "button";
          dnBtn.className = "re-btn re-btn--sm";
          dnBtn.title = "Move bar down";
          dnBtn.textContent = "\u2193";
          dnBtn.onclick = function() {
            var t = sec.bars[bIdx + 1];
            sec.bars[bIdx + 1] = sec.bars[bIdx];
            sec.bars[bIdx] = t;
            renderBuilder();
            refreshPreviewAndSave(true);
          };
          controls.appendChild(dnBtn);
        }
        if (sec.bars.length > 1) {
          var delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "re-btn re-btn--sm re-btn--danger";
          delBtn.title = "Delete bar";
          delBtn.textContent = "\u2715";
          delBtn.onclick = function() {
            sec.bars.splice(bIdx, 1);
            renderBuilder();
            refreshPreviewAndSave(true);
          };
          controls.appendChild(delBtn);
        }

        barTop.appendChild(badge);
        barTop.appendChild(controls);
        barRow.appendChild(barTop);

        if (!bar.isSplit) {
          var mvGrid = document.createElement("div");
          mvGrid.className = "re-move-grid";

          var mvCol = document.createElement("div");
          var mvInp = document.createElement("input");
          mvInp.type = "text";
          mvInp.className = "re-input";
          mvInp.style.width = "100%";
          mvInp.setAttribute("list", "reMovesDatalist");
          mvInp.placeholder = "Move name (e.g., Shim Sham Step, Tackie Annie, Freeze)";
          mvInp.value = bar.move;
          var linkHint = document.createElement("span");
          linkHint.className = "re-link-hint";
          linkHint.textContent = resolveHintText(bar.move);
          mvInp.addEventListener("input", function() {
            bar.move = mvInp.value;
            bar.jazz = "";
            bar.aerial = "";
            linkHint.textContent = resolveHintText(bar.move);
            refreshPreviewAndSave(true);
          });
          mvCol.appendChild(mvInp);
          mvCol.appendChild(linkHint);

          var noteCol = document.createElement("div");
          var noteInp = document.createElement("input");
          noteInp.type = "text";
          noteInp.className = "re-input";
          noteInp.style.width = "100%";
          noteInp.placeholder = "Optional note (shown in bottom Notes list)";
          noteInp.value = bar.note;
          noteInp.addEventListener("input", function() {
            bar.note = noteInp.value;
            refreshPreviewAndSave(true);
          });
          noteCol.appendChild(noteInp);

          mvGrid.appendChild(mvCol);
          mvGrid.appendChild(noteCol);
          barRow.appendChild(mvGrid);
        } else {
          var spStack = document.createElement("div");
          spStack.className = "re-splits-stack";
          var warnBox = document.createElement("div");
          warnBox.className = "re-warn-hint";

          var updateSplitWarning = function() {
            var sum = bar.splits.reduce(function(acc, s) { return acc + (Number(s.beats) || 0); }, 0);
            if (Math.abs(sum - bar.beats) > 0.01) {
              warnBox.textContent = "Split beats sum to " + sum + " (expected " + bar.beats + " beats for this bar).";
              warnBox.style.display = "block";
            } else {
              warnBox.style.display = "none";
            }
          };

          bar.splits.forEach(function(sp, spIdx) {
            var spRow = document.createElement("div");
            spRow.className = "re-split-row";

            var sbInp = document.createElement("input");
            sbInp.type = "number";
            sbInp.min = "1";
            sbInp.max = String(bar.beats);
            sbInp.className = "re-input";
            sbInp.title = "Beats for this split";
            sbInp.value = String(sp.beats);
            sbInp.addEventListener("input", function() {
              sp.beats = Number(sbInp.value) || 0;
              updateSplitWarning();
              refreshPreviewAndSave(true);
            });

            var smWrap = document.createElement("div");
            var smInp = document.createElement("input");
            smInp.type = "text";
            smInp.className = "re-input";
            smInp.style.width = "100%";
            smInp.setAttribute("list", "reMovesDatalist");
            smInp.placeholder = "Split move #" + (spIdx + 1);
            smInp.value = sp.move;
            var smHint = document.createElement("span");
            smHint.className = "re-link-hint";
            smHint.textContent = resolveHintText(sp.move);
            smInp.addEventListener("input", function() {
              sp.move = smInp.value;
              sp.jazz = "";
              sp.aerial = "";
              smHint.textContent = resolveHintText(sp.move);
              refreshPreviewAndSave(true);
            });
            smWrap.appendChild(smInp);
            smWrap.appendChild(smHint);

            var snInp = document.createElement("input");
            snInp.type = "text";
            snInp.className = "re-input";
            snInp.placeholder = "Optional split note";
            snInp.value = sp.note;
            snInp.addEventListener("input", function() {
              sp.note = snInp.value;
              refreshPreviewAndSave(true);
            });

            var rmSpBtn = document.createElement("button");
            rmSpBtn.type = "button";
            rmSpBtn.className = "re-btn re-btn--sm re-btn--danger";
            rmSpBtn.textContent = "\u2715";
            rmSpBtn.disabled = bar.splits.length <= 2;
            rmSpBtn.onclick = function() {
              bar.splits.splice(spIdx, 1);
              renderBuilder();
              refreshPreviewAndSave(true);
            };

            spRow.appendChild(sbInp);
            spRow.appendChild(smWrap);
            spRow.appendChild(snInp);
            spRow.appendChild(rmSpBtn);
            spStack.appendChild(spRow);
          });

          var addSpBtn = document.createElement("button");
          addSpBtn.type = "button";
          addSpBtn.className = "re-btn re-btn--sm";
          addSpBtn.style.alignSelf = "flex-start";
          addSpBtn.textContent = "+ Add Sub-Bar Split";
          addSpBtn.onclick = function() {
            bar.splits.push({ move: "", beats: 2, note: "", jazz: "", aerial: "" });
            renderBuilder();
            refreshPreviewAndSave(true);
          };
          spStack.appendChild(addSpBtn);
          updateSplitWarning();
          spStack.appendChild(warnBox);
          barRow.appendChild(spStack);
        }

        barsWrap.appendChild(barRow);

        if (isPhraseEnd) {
          phraseNum += 1;
          barInPhrase = 0;
        }
      });

      card.appendChild(barsWrap);

      var addBarRow = document.createElement("div");
      addBarRow.style.marginTop = "10px";
      addBarRow.style.display = "flex";
      addBarRow.style.gap = "8px";

      var addBarBtn = document.createElement("button");
      addBarBtn.type = "button";
      addBarBtn.className = "re-btn";
      addBarBtn.textContent = "+ Add Bar";
      addBarBtn.onclick = function() {
        sec.bars.push({
          isSplit: false,
          beats: editorState.beats_per_bar,
          move: "",
          note: "",
          jazz: "",
          aerial: "",
          phrase_break: false,
          splits: []
        });
        renderBuilder();
        refreshPreviewAndSave(true);
      };

      var addPhraseBtn = document.createElement("button");
      addPhraseBtn.type = "button";
      addPhraseBtn.className = "re-btn";
      addPhraseBtn.textContent = "+ Add " + secBpp + " Bars (1 Phrase)";
      addPhraseBtn.onclick = function() {
        for (var p = 0; p < secBpp; p++) {
          sec.bars.push({
            isSplit: false,
            beats: editorState.beats_per_bar,
            move: "",
            note: "",
            jazz: "",
            aerial: "",
            phrase_break: false,
            splits: []
          });
        }
        renderBuilder();
        refreshPreviewAndSave(true);
      };

      addBarRow.appendChild(addBarBtn);
      addBarRow.appendChild(addPhraseBtn);
      card.appendChild(addBarRow);
      sectionsListEl.appendChild(card);
    });
  }

  var btnAddSection = document.getElementById("btnAddSection");
  if (btnAddSection) {
    btnAddSection.onclick = function() {
      var n = editorState.sections.length + 1;
      editorState.sections.push({
        id: "chorus_" + n,
        title: "Chorus " + n,
        bars_per_phrase: "",
        bars: [{
          isSplit: false,
          beats: editorState.beats_per_bar,
          move: "",
          note: "",
          jazz: "",
          aerial: "",
          phrase_break: false,
          splits: []
        }]
      });
      renderBuilder();
      refreshPreviewAndSave(true);
    };
  }

  if (beatsPerBarInput) {
    beatsPerBarInput.addEventListener("change", function() {
      var oldBpb = editorState.beats_per_bar;
      var nextBpb = Math.max(2, Math.min(16, parseInt(beatsPerBarInput.value, 10) || 8));
      editorState.beats_per_bar = nextBpb;
      editorState.sections.forEach(function(sec) {
        sec.bars.forEach(function(b) {
          if (!b.isSplit && b.beats === oldBpb) {
            b.beats = nextBpb;
          }
        });
      });
      renderBuilder();
      refreshPreviewAndSave(true);
    });
  }

  if (barsPerPhraseInput) {
    barsPerPhraseInput.addEventListener("change", function() {
      editorState.bars_per_phrase = Math.max(1, Math.min(12, parseInt(barsPerPhraseInput.value, 10) || 4));
      renderBuilder();
      refreshPreviewAndSave(true);
    });
  }

  if (defaultBpmInput) {
    defaultBpmInput.addEventListener("input", function() {
      editorState.default_bpm = defaultBpmInput.value.trim();
      refreshPreviewAndSave(true);
    });
  }

  var tabBuilderBtn = document.getElementById("tabBuilderBtn");
  var tabYamlBtn = document.getElementById("tabYamlBtn");
  var panelVisualBuilder = document.getElementById("panelVisualBuilder");
  var panelRawYaml = document.getElementById("panelRawYaml");

  if (tabBuilderBtn && tabYamlBtn) {
    tabYamlBtn.onclick = function() {
      if (activeTab === "yaml") { return; }
      rawYamlEl.value = serializeRoutineYaml(stateToRoutineObject(editorState));
      yamlErrorEl.style.display = "none";
      activeTab = "yaml";
      tabYamlBtn.classList.add("is-active");
      tabYamlBtn.setAttribute("aria-selected", "true");
      tabBuilderBtn.classList.remove("is-active");
      tabBuilderBtn.setAttribute("aria-selected", "false");
      panelVisualBuilder.hidden = true;
      panelRawYaml.hidden = false;
    };

    tabBuilderBtn.onclick = function() {
      if (activeTab === "builder") { return; }
      try {
        var parsed = parseRoutineYaml(rawYamlEl.value);
        var check = validateRoutineObject(parsed);
        if (!check.ok) {
          yamlErrorEl.textContent = check.error;
          yamlErrorEl.style.display = "block";
          return;
        }
        yamlErrorEl.style.display = "none";
        editorState = toEditableState(parsed);
        syncHeaderInputsFromState();
      } catch (err) {
        yamlErrorEl.textContent = err.message;
        yamlErrorEl.style.display = "block";
        return;
      }
      activeTab = "builder";
      tabBuilderBtn.classList.add("is-active");
      tabBuilderBtn.setAttribute("aria-selected", "true");
      tabYamlBtn.classList.remove("is-active");
      tabYamlBtn.setAttribute("aria-selected", "false");
      panelRawYaml.hidden = true;
      panelVisualBuilder.hidden = false;
      renderBuilder();
      refreshPreviewAndSave(true);
    };
  }

  if (rawYamlEl) {
    rawYamlEl.addEventListener("input", function() {
      refreshPreviewAndSave(true);
    });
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

  var btnCopyYaml = document.getElementById("btnCopyRoutineYaml");
  if (btnCopyYaml) {
    btnCopyYaml.onclick = function() {
      var yamlOut = activeTab === "yaml" ? rawYamlEl.value : serializeRoutineYaml(stateToRoutineObject(editorState));
      copyText(yamlOut).then(function() {
        btnCopyYaml.textContent = "\u2713 Copied YAML!";
        setTimeout(function() { btnCopyYaml.textContent = "\ud83d\udccb Copy YAML"; }, 1800);
      });
    };
  }

  var btnResetDraft = document.getElementById("btnResetRoutineDraft");
  if (btnResetDraft) {
    btnResetDraft.onclick = function() {
      var rid = getActiveRoutineId() || "_unsaved";
      try {
        root.localStorage.removeItem(DRAFT_KEY_PREFIX + rid);
      } catch (e) {}
      loadRoutineSelection(routineSelect ? routineSelect.value : "");
    };
  }

  if (routineSelect) {
    routineSelect.addEventListener("change", function() {
      var isNew = routineSelect.value === "__new__";
      if (newRoutineFields) {
        newRoutineFields.style.display = isNew ? "" : "none";
      }
      loadRoutineSelection(routineSelect.value);
    });
  }

  if (newRoutineTitle && newRoutineId) {
    newRoutineTitle.addEventListener("input", function() {
      if (!newRoutineId.dataset.manual) {
        newRoutineId.value = slugify(newRoutineTitle.value, "_");
      }
      saveDraft();
    });
    newRoutineId.addEventListener("input", function() {
      newRoutineId.dataset.manual = newRoutineId.value.trim() ? "1" : "";
      saveDraft();
    });
  }

  // Prefill from ?routine= query param
  var params = new URLSearchParams(root.location ? root.location.search : "");
  var initRoutineParam = params.get("routine") || params.get("id") || "";
  if (initRoutineParam && routineSelect) {
    var cleanParam = initRoutineParam.replace(/^\/+|\/+$/g, "").replace(/^routines\//, "");
    var matchedR = routineById[cleanParam] || routineById[slugify(cleanParam, "_")];
    if (matchedR) {
      routineSelect.value = matchedR.id;
    }
  }
  loadRoutineSelection(routineSelect ? routineSelect.value : "");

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
      if (contributorInput) { contributorInput.classList.add("has-error"); }
      var eC = document.getElementById("err-contributorName");
      if (eC) { eC.style.display = "block"; }
      ok = false;
    }

    var isNew = routineSelect && routineSelect.value === "__new__";
    var rid = getActiveRoutineId();
    var rTitle = getActiveRoutineTitle();
    if (!routineSelect || !routineSelect.value) {
      if (routineSelect) { routineSelect.classList.add("has-error"); }
      var eR = document.getElementById("err-routineSelect");
      if (eR) { eR.style.display = "block"; }
      ok = false;
    } else if (isNew) {
      if (!rTitle) {
        newRoutineTitle.classList.add("has-error");
        document.getElementById("err-newRoutineTitle").style.display = "block";
        ok = false;
      }
      if (!rid || !/^[a-z0-9_]+$/.test(rid)) {
        newRoutineId.classList.add("has-error");
        document.getElementById("err-newRoutineId").style.display = "block";
        ok = false;
      }
    }

    var rObj = null;
    try {
      rObj = activeTab === "yaml" ? parseRoutineYaml(rawYamlEl.value) : stateToRoutineObject(editorState);
    } catch (err) {
      showAlert("YAML Error: " + err.message, "warning");
      return null;
    }

    var vRes = validateRoutineObject(rObj);
    if (!vRes.ok) {
      showAlert(vRes.error, "warning");
      return null;
    }

    if (!ccLicense || !ccLicense.checked) {
      if (licenseWarning) { licenseWarning.style.display = "block"; }
      ok = false;
    }

    if (!ok) {
      showAlert("Please complete the highlighted required fields and accept the CC-BY-NC-SA 4.0 license agreement.", "warning");
      return null;
    }

    if (statusAlert) { statusAlert.style.display = "none"; }
    try { root.localStorage.setItem(CONTRIBUTOR_STORAGE_KEY, contrib); } catch (e) {}

    var yamlStr = serializeRoutineYaml(rObj).trim();
    var summary = "Routine Sequence: " + rTitle + " (" + rid + ")";
    var notes = (document.getElementById("submissionNotes") || {}).value || "";
    var metaLines = [
      "Submission-Type: routine-sequence",
      "Contributor-Name: " + contrib,
      "Routine-ID: " + rid,
      "Routine-Title: " + rTitle,
      "Is-New-Routine: " + (isNew ? "true" : "false"),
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
      notes.trim() || "Propose choreography sequence YAML for " + rTitle + ".",
      "",
      "---ROUTINE YAML---",
      yamlStr,
      "---END SUBMISSION---"
    ].join("\n");

    return {
      summary: summary,
      subject: "[Site Suggestion] " + summary,
      payload: payload,
      labels: "content-suggestion,routine-sequence"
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
          showAlert("Your routine YAML exceeds mailto URL limits. The full submission has been copied to your clipboard—paste it into the email body!", "warning");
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
      if (gUrl.length > 7500) {
        copyText(sub.payload).then(function() {
          showAlert("Your routine YAML exceeds URL limits. The full submission has been copied to your clipboard—paste it into Gmail!", "warning");
        });
        showManualFallback(sub.subject, sub.payload);
        root.open("https://mail.google.com/mail/?view=cm&fs=1&to=" + encodeURIComponent(siteEmail) + "&su=" + encodeURIComponent(sub.subject), "_blank", "noopener,noreferrer");
      } else {
        root.open(gUrl, "_blank", "noopener,noreferrer");
      }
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
          showAlert("Your routine YAML exceeds browser URL limits. The full submission has been copied to your clipboard—paste it into the GitHub Issue body!", "warning");
        });
        showManualFallback(sub.subject, sub.payload);
        root.open("https://github.com/" + githubRepo + "/issues/new?title=" + encodeURIComponent(sub.subject) + "&labels=" + encodeURIComponent(sub.labels), "_blank", "noopener,noreferrer");
      } else {
        root.open(ghUrl, "_blank", "noopener,noreferrer");
      }
    };
  }
})(typeof window !== "undefined" ? window : globalThis);
