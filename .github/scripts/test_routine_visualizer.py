#!/usr/bin/env python3
"""Unit tests for assets/js/routine-visualizer.js timing, phrase wrapping, notes, and BPM regression."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
VIZ_JS = REPO_ROOT / "assets" / "js" / "routine-visualizer.js"
EDITOR_JS = REPO_ROOT / "assets" / "js" / "routine-editor.js"
CALIB_JS = REPO_ROOT / "assets" / "js" / "routine-calibrator.js"


def _run_js_harness(expr_js: str) -> dict:
    node_bin = shutil.which("node") or shutil.which("nodejs")
    gjs_bin = shutil.which("gjs")
    js_paths = [str(VIZ_JS), str(EDITOR_JS), str(CALIB_JS)]
    if node_bin:
        code = (
            f"const fs = require('fs');\n"
            f"for (const p of {json.dumps(js_paths)}) {{ eval(fs.readFileSync(p, 'utf8')); }}\n"
            f"const V = globalThis.LindyRoutineVisualizer;\n"
            f"const Y = globalThis.LindyRoutineYAML;\n"
            f"const S = globalThis.LindyRoutineSyncYAML;\n"
            f"const out = (() => {{ {expr_js} }})();\n"
            f"console.log(JSON.stringify(out));\n"
            f"process.exit(0);\n"
        )
        proc = subprocess.run([node_bin, "-e", code], capture_output=True, text=True, check=True)
        return json.loads(proc.stdout.strip())
    if gjs_bin:
        code = (
            f"const GLib = imports.gi.GLib;\n"
            f"for (const p of {json.dumps(js_paths)}) {{ const [, b] = GLib.file_get_contents(p); eval(imports.byteArray.toString(b)); }}\n"
            f"const V = globalThis.LindyRoutineVisualizer;\n"
            f"const Y = globalThis.LindyRoutineYAML;\n"
            f"const S = globalThis.LindyRoutineSyncYAML;\n"
            f"const out = (() => {{ {expr_js} }})();\n"
            f"print(JSON.stringify(out));\n"
        )
        proc = subprocess.run([gjs_bin, "-c", code], capture_output=True, text=True, check=True)
        return json.loads(proc.stdout.strip())
    raise unittest.SkipTest("Neither node nor gjs runtime available")


MOCK_PRACTICE_DOM_JS = """
globalThis.setInterval = () => 1;
globalThis.clearInterval = () => {};
globalThis.requestAnimationFrame = () => 1;
globalThis.cancelAnimationFrame = () => {};

function makeMockNode(role) {
  const classes = new Set();
  const attrs = {};
  const listeners = {};
  return {
    role: role || '',
    textContent: '',
    hidden: false,
    value: '1',
    checked: true,
    clientWidth: 0,
    scrollWidth: 0,
    naturalWidth: 1280,
    complete: true,
    style: { fontSize: '', width: '', setProperty() {}, removeProperty() {} },
    classList: {
      add(...cs) { cs.forEach(c => classes.add(c)); },
      remove(...cs) { cs.forEach(c => classes.delete(c)); },
      toggle(c, force) {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c); return true;
        }
        if (force) classes.add(c); else classes.delete(c);
        return Boolean(force);
      },
      contains(c) { return classes.has(c); }
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k] || null; },
    addEventListener(ev, fn) { listeners[ev] = fn; },
    trigger(ev, payload) { if (listeners[ev]) listeners[ev](payload || { preventDefault() {}, stopPropagation() {} }); }
  };
}

function createPracticeHarness() {
  const roles = {};
  [
    'beat-badge', 'now-kicker', 'now-line', 'now-move', 'now-repeat', 'now-detail',
    'next-line', 'next-move', 'next-distance', 'teleprompter-progress', 'lookahead-select',
    'autoscroll-toggle', 'karaoke-scroll', 'enter-practice-btn', 'practice-play-btn',
    'practice-restart-btn', 'practice-replay-btn', 'practice-speed-select',
    'practice-loop-routine-btn', 'practice-drawer-btn', 'practice-exit-btn',
    'active-subloop-chip'
  ].forEach(r => { roles[r] = makeMockNode(r); });
  roles['lookahead-select'].value = '2';

  const stageEl = makeMockNode('stage');
  const bodyEl = makeMockNode('body');
  const teleprompterNode = makeMockNode('teleprompter');
  const containerEl = {
    querySelector(sel) {
      if (sel === '.routine-teleprompter') return teleprompterNode;
      const m = sel.match(/data-role="([^"]+)"/);
      return m ? (roles[m[1]] || null) : null;
    },
    querySelectorAll() { return []; },
    addEventListener() {},
    closest(sel) { return sel === '[data-practice-stage]' ? stageEl : null; }
  };
  return { roles, stageEl, bodyEl, containerEl, teleprompterNode };
}
"""


class TestRoutineVisualizerJS(unittest.TestCase):
    def test_flat_bars_phrase_wrapping_splits_and_footnotes(self):
        res = _run_js_harness(
            """
            const raw = {
              beats_per_bar: 8,
              bars_per_phrase: 4,
              sections: [
                {
                  id: 'chorus_1',
                  title: 'Chorus 1',
                  bars: [
                    'Shim Sham Step',
                    'Shim Sham Step',
                    'Shim Sham Step',
                    { move: 'Half Break', jazz: 'half_break', note: 'Freeze on 8' },
                    {
                      beats: 8,
                      splits: [
                        { move: 'Boogie Back', beats: 4, note: 'Clap 1 & 3' },
                        { move: 'Shorty George', beats: 4, jazz: 'shorty_george' }
                      ]
                    },
                    { move: 'Tag', beats: 4, phrase_break: true, note: 'Quick 4-count tag' },
                    'Tackie Annie'
                  ]
                }
              ]
            };
            const catalog = {
              jazz: {
                shim_sham_step: '/jazz/shim_sham_step/',
                half_break: '/jazz/half_break/',
                shorty_george: '/jazz/shorty_george/'
              },
              aerials: {},
              byTitle: {
                'boogie back': '/jazz/boogie_back/'
              }
            };
            const norm = V.normalizeRoutine(raw, catalog);
            const html = V.renderChartHTML(norm, { mode: 'reference' });
            const karaokeHtml = V.renderChartHTML(norm, { mode: 'karaoke' });
            return {
              totalBars: norm.totalBars,
              totalBeats: norm.totalBeats,
              phraseCounts: norm.sections[0].phrases.map(p => p.bars.length),
              itemUrls: norm.items.map(i => i.url),
              notes: norm.notes.map(n => ({ loc: n.locationLabel, note: n.note })),
              hasNotesHtml: html.includes('routine-viz__notes') && html.includes('Freeze on 8'),
              hasKaraokeScroller: karaokeHtml.includes('data-role="karaoke-scroll"')
            };
            """
        )
        self.assertEqual(res["totalBars"], 7)
        self.assertEqual(res["totalBeats"], 52)  # 6*8 + 4
        # 4 bars in Phrase 1, 2 bars in Phrase 2 (due to phrase_break on Tag), 1 bar in Phrase 3
        self.assertEqual(res["phraseCounts"], [4, 2, 1])
        self.assertEqual(res["itemUrls"][0], "/jazz/shim_sham_step/")
        self.assertEqual(res["itemUrls"][3], "/jazz/half_break/")
        self.assertEqual(res["itemUrls"][4], "/jazz/boogie_back/")
        self.assertEqual(res["itemUrls"][5], "/jazz/shorty_george/")
        self.assertEqual(
            res["notes"],
            [
                {"loc": "Chorus 1 · Phrase 1, Bar 4 (Half Break)", "note": "Freeze on 8"},
                {"loc": "Chorus 1 · Phrase 2, Bar 1, Beats 1–4 (Boogie Back)", "note": "Clap 1 & 3"},
                {"loc": "Chorus 1 · Phrase 2, Bar 2 (Tag)", "note": "Quick 4-count tag"},
            ],
        )
        self.assertTrue(res["hasNotesHtml"])
        self.assertTrue(res["hasKaraokeScroller"])

    def test_karaoke_countin_proactive_lookahead_and_drift_anchors(self):
        res = _run_js_harness(
            """
            const norm = V.normalizeRoutine({
              beats_per_bar: 8,
              bars: [
                'Move One',
                {
                  beats: 8,
                  splits: [
                    { move: 'Split A', beats: 4 },
                    { move: 'Split B', beats: 4 }
                  ]
                }
              ]
            });
            // 120 BPM => 0.5s per beat, 4.0s per 8-beat bar; start_time = 10.0s
            const tm = V.buildTimeMap(norm, { start_time: 10.0, bpm: 120 });
            const preBefore = V.computeKaraokeState(norm, tm, 7.5, 2);   // beat -5
            const countIn5 = V.computeKaraokeState(norm, tm, 8.1, 2);    // beat -3.8 -> count 5
            const countIn7 = V.computeKaraokeState(norm, tm, 9.1, 2);    // beat -1.8 -> count 7 + pre-highlight item 0!
            const bar1Beat3 = V.computeKaraokeState(norm, tm, 11.1, 2);  // beat 2.2 -> Bar 1 Beat 3, no upcoming yet
            const bar1Beat7 = V.computeKaraokeState(norm, tm, 13.2, 2);  // beat 6.4 -> Bar 1 Beat 7, upcoming Split A!
            const bar2SplitA = V.computeKaraokeState(norm, tm, 15.2, 2); // beat 10.4 -> Split A, upcoming Split B!

            // Piecewise-linear anchors: Bar 1 at 10.0s (beat 0), Bar 2 at 14.0s (beat 8), End (Bar 3) at 20.0s (beat 16)
            const tmDrift = V.buildTimeMap(norm, {
              anchors: [
                { bar: 1, time: 10.0 },
                { bar: 2, time: 14.0 },
                { bar: 3, time: 20.0 }
              ]
            });
            return {
              preBeforePhase: preBefore.phase,
              countIn5: { phase: countIn5.phase, num: countIn5.countInNumber, up: countIn5.upcomingItemIdx },
              countIn7: { phase: countIn7.phase, num: countIn7.countInNumber, up: countIn7.upcomingItemIdx },
              bar1Beat3: { beatInBar: bar1Beat3.beatInBar, active: bar1Beat3.activeItemIdx, up: bar1Beat3.upcomingItemIdx },
              bar1Beat7: { beatInBar: bar1Beat7.beatInBar, active: bar1Beat7.activeItemIdx, up: bar1Beat7.upcomingItemIdx, change: bar1Beat7.upcomingIsChange },
              bar2SplitA: { beatInBar: bar2SplitA.beatInBar, active: bar2SplitA.activeItemIdx, up: bar2SplitA.upcomingItemIdx },
              driftMidBar2Beat: tmDrift.beatAtTime(17.0),
              driftMidBar2Time: tmDrift.timeAtBeat(12.0)
            };
            """
        )
        self.assertEqual(res["preBeforePhase"], "before")
        self.assertEqual(res["countIn5"], {"phase": "countin", "num": 5, "up": -1})
        self.assertEqual(res["countIn7"], {"phase": "countin", "num": 7, "up": 0})
        self.assertEqual(res["bar1Beat3"], {"beatInBar": 3, "active": 0, "up": -1})
        self.assertEqual(res["bar1Beat7"], {"beatInBar": 7, "active": 0, "up": 1, "change": True})
        self.assertEqual(res["bar2SplitA"], {"beatInBar": 3, "active": 1, "up": 2})
        self.assertAlmostEqual(res["driftMidBar2Beat"], 12.0, places=4)
        self.assertAlmostEqual(res["driftMidBar2Time"], 17.0, places=4)

    def test_fit_linear_bpm_from_bar_taps(self):
        res = _run_js_harness(
            """
            const norm = V.normalizeRoutine({ bars: ['A', 'B', 'C', 'D'] });
            // 160 BPM => 60/160 = 0.375s/beat => 3.0s per 8-count bar, starting at 5.25s
            return V.fitLinearBpmFromBarTaps(norm.bars, [
              { bar: 1, time: 5.25 },
              { bar: 2, time: 8.25 },
              { bar: 3, time: 11.25 },
              { bar: 4, time: 14.25 }
            ], 120);
            """
        )
        self.assertAlmostEqual(res["start_time"], 5.25, places=2)
        self.assertAlmostEqual(res["bpm"], 160.0, places=1)
        self.assertEqual(res["maxAbsMs"], 0)
        self.assertEqual(res["count"], 4)

    def test_editor_and_calibrator_yaml_roundtrip_and_validation(self):
        res = _run_js_harness(
            """
            const orig = {
              beats_per_bar: 8,
              bars_per_phrase: 4,
              default_bpm: 170,
              sections: [
                {
                  id: 'chorus_1',
                  title: 'Chorus 1',
                  bars: [
                    'Move A',
                    { move: 'Half Break', jazz: 'half_break', note: 'Hold 8' },
                    { beats: 8, splits: [{ move: 'Split 1', beats: 4, note: '1-4' }, { move: 'Split 2', beats: 4 }] }
                  ]
                }
              ]
            };
            const yamlText = Y.serializeRoutineYaml(orig);
            const parsed = Y.parseRoutineYaml(yamlText);
            const validCheck = Y.validateRoutineObject(parsed);
            const badPhrases = Y.validateRoutineObject({ sections: [{ title: 'X', phrases: [] }] });
            const badSplitSum = Y.validateRoutineObject({ bars: [{ beats: 8, splits: [{ move: 'A', beats: 3 }] }] });
            const syncYaml = S.serializeRoutineSyncYaml({
              routine: 'test_routine',
              start_time: 12.34,
              bpm: 168.5,
              lookahead_beats: 4,
              anchors: [{ bar: 1, time: 12.34 }, { bar: 5, time: 23.75 }]
            }, true);
            return {
              validOk: validCheck.ok,
              parsedBpm: parsed.default_bpm,
              parsedNote: parsed.sections[0].bars[1].note,
              badPhrasesOk: badPhrases.ok,
              badSplitOk: badSplitSum.ok,
              hasSyncKey: syncYaml.startsWith('routine_sync:\\n  routine: test_routine')
            };
            """
        )
        self.assertTrue(res["validOk"])
        self.assertEqual(res["parsedBpm"], 170)
        self.assertEqual(res["parsedNote"], "Hold 8")
        self.assertFalse(res["badPhrasesOk"])
        self.assertFalse(res["badSplitOk"])
        self.assertTrue(res["hasSyncKey"])

    def test_calibrator_dropdown_uses_clip_stem_and_groups_routine_clips(self):
        res = _run_js_harness(
            """
            function makeEl(tag, id) {
              let _html = '';
              return {
                tagName: (tag || 'DIV').toUpperCase(),
                id: id || '',
                value: '',
                checked: true,
                disabled: false,
                textContent: '',
                get innerHTML() { return _html; },
                set innerHTML(v) { _html = String(v); this.children = []; },
                className: '',
                style: { display: '' },
                children: [],
                attrs: {},
                listeners: {},
                appendChild(ch) { this.children.push(ch); return ch; },
                removeChild() {},
                select() {},
                setAttribute(k, v) { this.attrs[k] = String(v); },
                getAttribute(k) { return this.attrs[k] || ''; },
                addEventListener(ev, fn) { this.listeners[ev] = fn; },
                querySelectorAll() { return []; },
                querySelector() { const m = makeEl('INPUT', ''); m.value = 'steady'; m.checked = true; return m; },
                scrollIntoView() {},
                classList: { add() {}, remove() {}, toggle() {} }
              };
            }
            if (typeof globalThis.URLSearchParams === 'undefined') {
              globalThis.URLSearchParams = class {
                constructor(s) {
                  this.map = {};
                  String(s || '').replace(/^\\?/, '').split('&').forEach(p => {
                    if (!p) return;
                    const [k, v] = p.split('=');
                    this.map[decodeURIComponent(k)] = decodeURIComponent(v || '');
                  });
                }
                get(k) { return Object.prototype.hasOwnProperty.call(this.map, k) ? this.map[k] : null; }
              };
            }
            globalThis.setInterval = () => 1;
            globalThis.clearInterval = () => {};
            globalThis.setTimeout = () => 1;
            globalThis.requestAnimationFrame = () => 1;
            globalThis.cancelAnimationFrame = () => {};
            const els = {};
            function reg(tag, id) { const e = makeEl(tag, id); els[id] = e; return e; }
            const form = reg('FORM', 'routineSyncForm');
            form.setAttribute('data-site-email', 'test@example.com');
            form.setAttribute('data-github-repo', 'lindycollection/www.lindycollection.com');
            const catEl = reg('SCRIPT', 'routineCalibratorCatalog');
            catEl.textContent = JSON.stringify({
              routines: [
                { id: 'shim_sham', stem: 'shim_sham', title: 'The Shim Sham', url: '/routines/shim_sham/', clips: ['frankie_erin_shim_sham'] }
              ],
              routineData: {
                shim_sham: { beats_per_bar: 8, bars_per_phrase: 4, default_bpm: 162, bars: ['Shim Sham Step', 'Half Break'] }
              },
              clips: [
                { id: 'frankie_erin_shim_sham', title: 'Frankie and Erin Demonstrate the Shim Sham', url: '/clips/frankie_erin_shim_sham/', yt: 'bjfM4Wrj9UI' },
                { id: 'unrelated_clip', title: 'Unrelated Clip', url: '/clips/unrelated_clip/', yt: 'aaaaaaaaaaa' }
              ],
              moves: []
            });
            reg('INPUT', 'contributorName').value = 'Tester';
            reg('INPUT', 'syncClipFilter');
            reg('SELECT', 'syncClipSelect');
            reg('SELECT', 'syncRoutineSelect');
            reg('SPAN', 'syncRoutineHint');
            const linkEd = reg('A', 'linkToRoutineEditor');
            linkEd.setAttribute('href', '/suggest-routine-sequence/');
            reg('DIV', 'rcSectionsGroup');
            reg('DIV', 'rcSectionsChecks');
            reg('DIV', 'rcCalibrationWorkspace');
            reg('INPUT', 'syncStartTime').value = '12.5';
            reg('INPUT', 'syncBpm').value = '162';
            reg('SELECT', 'syncLookahead').value = '2';
            reg('SPAN', 'rcTargetBarBadge');
            reg('DIV', 'rcNextBarMovePrompt');
            reg('BUTTON', 'btnTapBarOne');
            reg('DIV', 'rcFitSummary');
            reg('DIV', 'rcTapsList');
            reg('DIV', 'rcKaraokePreviewMount');
            reg('INPUT', 'ccLicense').checked = true;
            reg('DIV', 'licenseBox');
            reg('DIV', 'licenseWarning');
            reg('DIV', 'statusAlert');
            reg('PRE', 'payloadPreview');
            reg('SPAN', 'manualSubject');
            reg('DIV', 'manualInstructions');
            const btnEmail = reg('BUTTON', 'btnEmailClient');

            globalThis.document = {
              getElementById(id) { return els[id] || null; },
              createElement(tag) { return makeEl(tag, ''); },
              createTextNode(t) { return { textContent: t }; },
              addEventListener() {},
              head: makeEl('HEAD', ''),
              body: makeEl('BODY', ''),
              execCommand() { return true; }
            };
            globalThis.navigator = {};
            globalThis.location = { search: '?routine=shim_sham&clip=frankie_erin_shim_sham', href: '' };
            globalThis.localStorage = { getItem() { return null; }, setItem() {} };

            const GLib = typeof imports !== 'undefined' ? imports.gi.GLib : null;
            if (GLib) {
              const [, b] = GLib.file_get_contents('assets/js/routine-calibrator.js');
              eval(imports.byteArray.toString(b));
            } else {
              const fs = require('fs');
              eval(fs.readFileSync('assets/js/routine-calibrator.js', 'utf8'));
            }

            btnEmail.onclick({ preventDefault() {} });
            const decodedHref = decodeURIComponent(globalThis.location.href);
            const firstGroup = els.syncClipSelect.children[0];
            return {
              selectedClip: els.syncClipSelect.value,
              selectedRoutine: els.syncRoutineSelect.value,
              firstGroupTag: firstGroup ? firstGroup.tagName : '',
              firstGroupLabel: firstGroup ? firstGroup.label : '',
              firstOptVal: (firstGroup && firstGroup.children[0]) ? firstGroup.children[0].value : '',
              payload: decodedHref
            };
            """
        )
        self.assertEqual(res["selectedClip"], "frankie_erin_shim_sham")
        self.assertEqual(res["selectedRoutine"], "shim_sham")
        self.assertEqual(res["firstGroupTag"], "OPTGROUP")
        self.assertIn("Clips Linked to The Shim Sham", res["firstGroupLabel"])
        self.assertEqual(res["firstOptVal"], "frankie_erin_shim_sham")
        self.assertIn("Existing-Clip: frankie_erin_shim_sham", res["payload"])

    def test_practice_prompt_details_repetition_runs_notes_and_splits(self):
        res = _run_js_harness(
            """
            const norm = V.normalizeRoutine({
              beats_per_bar: 8,
              sections: [
                {
                  id: 'main',
                  title: 'Main',
                  bars: [
                    { move: 'Shim Sham Step', note: 'RLRR' },
                    { move: 'Shim Sham Step', note: 'LRLL' },
                    'Shim Sham Pushes',
                    'Shim Sham Pushes',
                    'Shim Sham Pushes',
                    { move: 'Shim Sham Pushes', note: 'Double Time' },
                    {
                      beats: 8,
                      splits: [
                        { move: 'Suzie Q', beats: 4 },
                        { move: 'Half Break', beats: 4, note: 'Freeze 8' }
                      ]
                    },
                    'Free Dance',
                    'Free Dance',
                    'Free Dance',
                    'Free Dance',
                    'Pivots'
                  ]
                }
              ]
            });
            // 120 BPM => 0.5s/beat, 4.0s/bar, start_time = 10.0s
            const tm = V.buildTimeMap(norm, { start_time: 10.0, bpm: 120 });

            const cued = V.formatPromptDisplay(norm, V.computeKaraokeState(norm, tm, 7.88, 2), tm, {
              cuedReady: true,
              isPracticeMode: true
            });
            // Bar 1 (beat 1 -> t=10.5s): Shim Sham Step RLRR -> next: Shim Sham Step · LRLL
            const bar1 = V.formatPromptDisplay(norm, V.computeKaraokeState(norm, tm, 10.5, 2), tm, { lookaheadBeats: 2 });
            // Bar 3 (beat 16 -> t=18.5s): Shim Sham Pushes (1 of 3) -> next: Shim Sham Pushes · Double Time (in 3 bars)
            const push1 = V.formatPromptDisplay(norm, V.computeKaraokeState(norm, tm, 18.5, 2), tm, { lookaheadBeats: 2 });
            // Bar 5 beat 7 (beat 38.4 -> t=29.2s): Shim Sham Pushes (3 of 3) -> next: Shim Sham Pushes · Double Time (imminent!)
            const push3End = V.formatPromptDisplay(norm, V.computeKaraokeState(norm, tm, 29.2, 2), tm, { lookaheadBeats: 2 });
            // Bar 7 split 1 (beat 49 -> t=34.5s): Suzie Q Counts 1–4 -> next: Half Break · Counts 5–8 · Freeze 8
            const split1 = V.formatPromptDisplay(norm, V.computeKaraokeState(norm, tm, 34.5, 2), tm, { lookaheadBeats: 2 });
            // Bar 9 (2nd Free Dance, beat 65 -> t=42.5s): Free Dance (2 of 4) -> next: Pivots (in 3 bars)
            const free2 = V.formatPromptDisplay(norm, V.computeKaraokeState(norm, tm, 42.5, 2), tm, { lookaheadBeats: 2 });
            // After end (beat 100 -> t=60.0s)
            const doneNoLoop = V.formatPromptDisplay(norm, V.computeKaraokeState(norm, tm, 60.0, 2), tm, {
              isPracticeMode: true,
              loopRoutine: false
            });
            const doneWithLoop = V.formatPromptDisplay(norm, V.computeKaraokeState(norm, tm, 60.0, 2), tm, {
              isPracticeMode: true,
              loopRoutine: true
            });

            const practiceHtml = V.renderChartHTML(norm, { mode: 'karaoke', enablePracticeMode: true });
            const calibHtml = V.renderChartHTML(norm, { mode: 'karaoke', enablePracticeMode: false });
            const refHtml = V.renderChartHTML(norm, { mode: 'reference' });

            return {
              preRollSec: V.getPracticePreRollSec(tm),
              cued,
              bar1,
              push1,
              push3End,
              split1,
              free2,
              doneNoLoopShowReplay: doneNoLoop.showReplay,
              doneWithLoopShowReplay: doneWithLoop.showReplay,
              hasPracticeControls: practiceHtml.includes('data-role="practice-controls"') && practiceHtml.includes('data-role="enter-practice-btn"'),
              calibOmitsPracticeControls: !calibHtml.includes('data-role="practice-controls"') && !calibHtml.includes('data-role="enter-practice-btn"'),
              refOmitsPracticeCta: !refHtml.includes('Practice Mode')
            };
            """
        )
        # 10.0 - 4.25 * 0.5 = 7.875 -> rounded 7.88
        self.assertAlmostEqual(res["preRollSec"], 7.88, places=2)
        self.assertEqual(res["cued"]["badge"], "Ready")
        self.assertEqual(res["cued"]["nextMove"], "Shim Sham Step · RLRR")
        self.assertEqual(res["bar1"]["nowMove"], "Shim Sham Step")
        self.assertEqual(res["bar1"]["nowDetail"], "RLRR")
        self.assertEqual(res["bar1"]["nowRepeat"], "")
        self.assertEqual(res["bar1"]["nextMove"], "Shim Sham Step · LRLL")
        self.assertEqual(res["bar1"]["nextDistance"], "")
        self.assertEqual(res["push1"]["nowRepeat"], "(1 of 3)")
        self.assertEqual(res["push1"]["nextMove"], "Shim Sham Pushes · Double Time")
        self.assertEqual(res["push1"]["nextDistance"], "in 3 bars")
        self.assertFalse(res["push1"]["nextImminent"])
        self.assertEqual(res["push3End"]["nowRepeat"], "(3 of 3)")
        self.assertEqual(res["push3End"]["nextDistance"], "")
        self.assertTrue(res["push3End"]["nextImminent"])
        self.assertEqual(res["split1"]["nowDetail"], "Counts 1–4")
        self.assertEqual(res["split1"]["nextMove"], "Half Break · Counts 5–8 · Freeze 8")
        self.assertEqual(res["free2"]["nowRepeat"], "(2 of 4)")
        self.assertEqual(res["free2"]["nextMove"], "Pivots")
        self.assertEqual(res["free2"]["nextDistance"], "in 3 bars")
        self.assertTrue(res["doneNoLoopShowReplay"])
        self.assertFalse(res["doneWithLoopShowReplay"])
        self.assertTrue(res["hasPracticeControls"])
        self.assertTrue(res["calibOmitsPracticeControls"])
        self.assertTrue(res["refOmitsPracticeCta"])

    def test_practice_mode_controller_paused_cue_end_pause_loop_and_exit(self):
        res = _run_js_harness(
            MOCK_PRACTICE_DOM_JS
            + """
            const { roles, stageEl, bodyEl, containerEl } = createPracticeHarness();
            let replacedUrl = null;
            globalThis.location = { pathname: '/clips/demo/', search: '?practice=1', hash: '' };
            globalThis.history = { replaceState(_s, _t, url) { replacedUrl = url; } };
            globalThis.document = {
              body: bodyEl,
              fullscreenElement: null,
              addEventListener() {},
              removeEventListener() {}
            };
            globalThis.players = { videoid_1: { video_id: 'yt123' } };

            let playerState = 5; // CUED
            let currentTime = 0;
            let cuedArgs = null;
            let playbackRate = 1;
            let pauseCount = 0;
            let playCount = 0;
            const fakePlayer = {
              getPlayerState() { return playerState; },
              getCurrentTime() { return currentTime; },
              cueVideoById(args) { cuedArgs = args; currentTime = args.startSeconds; playerState = 5; },
              seekTo(sec) { currentTime = sec; },
              playVideo() { playerState = 1; playCount += 1; },
              pauseVideo() { playerState = 2; pauseCount += 1; },
              setPlaybackRate(r) { playbackRate = r; }
            };

            const norm = V.normalizeRoutine({ beats_per_bar: 8, bars: ['Shim Sham Step', 'Half Break'] });
            // 120 BPM => 16 beats = 8.0s duration; start_time = 10.0s => ends at 18.0s; preRoll = 7.88s
            const ctrl = V.mountKaraokeController(containerEl, norm, { start_time: 10.0, bpm: 120 }, {
              getPlayer: () => fakePlayer,
              practiceStageEl: stageEl,
              autoEnterPractice: true
            });

            const afterAutoEnter = {
              isPractice: ctrl.isPracticeMode(),
              stageActive: stageEl.classList.contains('clip-practice-stage--active'),
              playerStateAfterCue: playerState,
              cuedStart: cuedArgs ? cuedArgs.startSeconds : null,
              nowMove: roles['now-move'].textContent
            };

            // Change speed to 0.75x and press Play
            roles['practice-speed-select'].value = '0.75';
            roles['practice-speed-select'].trigger('change');
            roles['practice-play-btn'].trigger('click');
            const afterPlay = {
              playerState,
              currentTime,
              playbackRate,
              playBtnLabel: roles['practice-play-btn'].textContent
            };

            // Advance past end of routine (t = 18.2s -> beat 16.4 >= 16.15) with Loop Routine OFF -> should auto-pause & show Replay
            currentTime = 18.2;
            ctrl.updateSync({ start_time: 10.0, bpm: 120 });
            const afterEndNoLoop = {
              playerState,
              replayHidden: roles['practice-replay-btn'].hidden,
              playBtnLabel: roles['practice-play-btn'].textContent
            };

            // Enable Loop Routine (auto-restarts from count-in), then advance past end again -> should loop back to 7.88s & keep playing!
            roles['practice-loop-routine-btn'].trigger('click');
            currentTime = 18.2;
            ctrl.updateSync({ start_time: 10.0, bpm: 120 });
            const afterEndWithLoop = {
              playerState,
              currentTime
            };

            // Toggle drawer open and then exit Practice Mode
            roles['practice-drawer-btn'].trigger('click');
            const drawerWasOpen = stageEl.classList.contains('clip-practice-stage--drawer-open');
            roles['practice-exit-btn'].trigger('click');

            return {
              afterAutoEnter,
              afterPlay,
              afterEndNoLoop,
              afterEndWithLoop,
              drawerWasOpen,
              afterExitActive: stageEl.classList.contains('clip-practice-stage--active'),
              replacedUrl
            };
            """
        )
        self.assertTrue(res["afterAutoEnter"]["isPractice"])
        self.assertTrue(res["afterAutoEnter"]["stageActive"])
        self.assertEqual(res["afterAutoEnter"]["playerStateAfterCue"], 5)  # Stays paused/cued!
        self.assertAlmostEqual(res["afterAutoEnter"]["cuedStart"], 7.88, places=2)
        self.assertEqual(res["afterAutoEnter"]["nowMove"], "Press Play when ready")

        self.assertEqual(res["afterPlay"]["playerState"], 1)
        self.assertAlmostEqual(res["afterPlay"]["currentTime"], 7.88, places=2)
        self.assertAlmostEqual(res["afterPlay"]["playbackRate"], 0.75, places=2)
        self.assertIn("Pause", res["afterPlay"]["playBtnLabel"])

        self.assertEqual(res["afterEndNoLoop"]["playerState"], 2)  # Auto-paused cleanly after final bar!
        self.assertFalse(res["afterEndNoLoop"]["replayHidden"])
        self.assertIn("Replay", res["afterEndNoLoop"]["playBtnLabel"])

        self.assertEqual(res["afterEndWithLoop"]["playerState"], 1)  # Kept playing & looped back!
        self.assertAlmostEqual(res["afterEndWithLoop"]["currentTime"], 7.88, places=2)

        self.assertTrue(res["drawerWasOpen"])
        self.assertFalse(res["afterExitActive"])
        self.assertEqual(res["replacedUrl"], "/clips/demo/")

    def test_routine_visualizer_compiled_css_rules(self):
        try:
            import sass
        except ImportError:
            self.skipTest("libsass not installed")

        compiled_css = sass.compile(
            filename=str(REPO_ROOT / "_sass" / "main.scss"),
            output_style="compressed",
            include_paths=[str(REPO_ROOT / "_sass")],
        )
        # Progress fill must not have a width transition so bar-to-bar wrap is instantaneous
        self.assertIn(".routine-teleprompter__progress-fill{height:100%;width:0;background-color:#38bdf8}", compiled_css)
        # Practice Mode HUD must enforce fixed height
        self.assertIn(".clip-practice-stage--active .routine-teleprompter{", compiled_css)
        self.assertIn("height:122px", compiled_css)
        self.assertIn("height:132px", compiled_css)
        # [hidden] attribute must override flex/inline-flex on chips, spotlight chip rows, and HUD badges
        normalized_css = compiled_css.replace("none!important", "none !important")
        self.assertIn(".lc-chip[hidden]{display:none !important}", normalized_css)
        self.assertIn(".spotlight-card__chips[hidden]{display:none !important}", normalized_css)
        self.assertIn(".routine-callout{", compiled_css)
        self.assertIn(".routine-highlights{", compiled_css)
        self.assertIn(".post-card--highlighted{", compiled_css)

    def test_fixed_hud_adaptive_font_sizing_poster_curtain_and_no_progress_slideback(self):

        res = _run_js_harness(
            MOCK_PRACTICE_DOM_JS
            + """
            const norm = V.normalizeRoutine({
              beats_per_bar: 8,
              bars: [
                'Freeze',
                { move: 'Extraordinarily Long Choreography Move Variation Name', note: 'Double Time With Big Stomp Off' }
              ]
            });
            const metrics = V.computeRoutinePromptMetrics(norm);
            const shortNowRem = V.computeAdaptivePromptFontRem('Freeze', 'now');
            const longNowRem = V.computeAdaptivePromptFontRem('Extraordinarily Long Choreography Move Variation Name', 'now');
            const shortNextRem = V.computeAdaptivePromptFontRem('Freeze', 'next');
            const longNextRem = V.computeAdaptivePromptFontRem(
              'Extraordinarily Long Choreography Move Variation Name · Double Time With Big Stomp Off',
              'next'
            );

            const { roles, stageEl, bodyEl, containerEl } = createPracticeHarness();
            const overlayEl = makeMockNode('overlay');
            const posterEl = makeMockNode('poster');
            posterEl.setAttribute('src', 'https://img.youtube.com/vi/yt123/maxresdefault.jpg');
            posterEl.setAttribute('data-fallback-src', 'https://img.youtube.com/vi/yt123/hqdefault.jpg');

            stageEl.querySelector = (sel) => {
              if (sel === '[data-practice-video-overlay]') return overlayEl;
              if (sel === '[data-practice-video-poster]') return posterEl;
              return null;
            };

            globalThis.location = { pathname: '/clips/demo/', search: '?practice=1', hash: '' };
            globalThis.history = { replaceState() {} };
            globalThis.document = { body: bodyEl, fullscreenElement: null, addEventListener() {}, removeEventListener() {} };
            globalThis.players = { videoid_1: { video_id: 'yt123' } };

            let playerState = 5;
            let currentTime = 0;
            let playbackRate = 1;
            const fakePlayer = {
              getPlayerState() { return playerState; },
              getCurrentTime() { return currentTime; },
              cueVideoById(args) { currentTime = args.startSeconds; playerState = 5; },
              seekTo(sec) { currentTime = sec; },
              playVideo() { playerState = 1; },
              pauseVideo() { playerState = 2; },
              setPlaybackRate(r) { playbackRate = r; }
            };

            const ctrl = V.mountKaraokeController(containerEl, norm, { start_time: 30.0, bpm: 120 }, {
              getPlayer: () => fakePlayer,
              practiceStageEl: stageEl,
              autoEnterPractice: true
            });

            // Simulate missing maxresdefault (120px placeholder) -> falls back to hqdefault.jpg
            posterEl.naturalWidth = 120;
            posterEl.trigger('load');
            const posterSrcAfterFallback = posterEl.getAttribute('src');

            const beforePlayVideoActive = stageEl.classList.contains('clip-practice-stage--video-active');
            const playBtnAttentionBefore = roles['practice-play-btn'].classList.contains('routine-practice-btn--attention');

            // Clicking video overlay routes through synchronized togglePracticePlay() -> seeks to 27.88s & hides poster
            currentTime = 0; // even if iframe reset currentTime to 0!
            roles['practice-speed-select'].value = '0.5';
            roles['practice-speed-select'].trigger('change');
            overlayEl.trigger('click');

            const afterOverlayClick = {
              playerState,
              currentTime,
              playbackRate,
              videoActive: stageEl.classList.contains('clip-practice-stage--video-active'),
              playBtnAttention: roles['practice-play-btn'].classList.contains('routine-practice-btn--attention')
            };

            // Advance into Bar 2 (long move name) -> font size scales down
            currentTime = 34.5;
            ctrl.updateSync({ start_time: 30.0, bpm: 120 });
            const bar2FontSize = roles['now-move'].style.fontSize;

            // Exit resets inline fontSize override
            ctrl.exitPracticeMode();
            const exitedFontSize = roles['now-move'].style.fontSize;

            return {
              metrics,
              shortNowRem,
              longNowRem,
              shortNextRem,
              longNextRem,
              posterSrcAfterFallback,
              beforePlayVideoActive,
              playBtnAttentionBefore,
              afterOverlayClick,
              bar2FontSize,
              exitedFontSize
            };
            """
        )
        self.assertGreater(res["metrics"]["maxNowChars"], 45)
        self.assertGreater(res["shortNowRem"], res["longNowRem"])
        self.assertGreater(res["shortNextRem"], res["longNextRem"])
        self.assertEqual(res["posterSrcAfterFallback"], "https://img.youtube.com/vi/yt123/hqdefault.jpg")
        self.assertFalse(res["beforePlayVideoActive"])
        self.assertTrue(res["playBtnAttentionBefore"])
        self.assertEqual(res["afterOverlayClick"]["playerState"], 1)
        self.assertAlmostEqual(res["afterOverlayClick"]["currentTime"], 27.88, places=2)
        self.assertAlmostEqual(res["afterOverlayClick"]["playbackRate"], 0.5, places=2)
        self.assertTrue(res["afterOverlayClick"]["videoActive"])
        self.assertFalse(res["afterOverlayClick"]["playBtnAttention"])
        self.assertTrue(res["bar2FontSize"].endswith("rem"))
        self.assertLess(float(res["bar2FontSize"].replace("rem", "")), res["shortNowRem"])
        self.assertEqual(res["exitedFontSize"], "")

    def test_practice_hash_anchor_entry_hashchange_and_section_ids(self):
        res = _run_js_harness(
            MOCK_PRACTICE_DOM_JS
            + """
            const hashChecks = {
              practice: V.isPracticeHash('#practice'),
              practiceMode: V.isPracticeHash('#practice-mode'),
              syncPractice: V.isPracticeHash('#synchronized-practice'),
              practiceUpper: V.isPracticeHash('#PRACTICE'),
              other: V.isPracticeHash('#choreography'),
              empty: V.isPracticeHash('')
            };

            globalThis.location = { pathname: '/clips/demo/', search: '', hash: '#practice' };
            const flagHash = V.hasPracticeUrlFlag();
            globalThis.location = { pathname: '/clips/demo/', search: '', hash: '#practice-mode' };
            const flagHashMode = V.hasPracticeUrlFlag();
            globalThis.location = { pathname: '/clips/demo/', search: '?practice=1', hash: '' };
            const flagQuery = V.hasPracticeUrlFlag();
            globalThis.location = { pathname: '/clips/demo/', search: '', hash: '#choreography' };
            const flagOther = V.hasPracticeUrlFlag();

            const multiSecNorm = V.normalizeRoutine({
              beats_per_bar: 8,
              sections: [
                { id: 'intro', title: 'Intro', bars: ['Move A'] },
                { id: 'intro', title: 'Intro', bars: ['Move B'] }
              ]
            });
            const multiSecHtml = V.renderChartHTML(multiSecNorm, { mode: 'reference' });

            const flatNorm = V.normalizeRoutine({
              beats_per_bar: 8,
              bars: ['Move A', 'Move B']
            });
            const flatHtml = V.renderChartHTML(flatNorm, { mode: 'reference' });

            const { stageEl, bodyEl, containerEl } = createPracticeHarness();
            let replacedUrl = null;
            const winListeners = {};
            globalThis.location = { pathname: '/clips/demo/', search: '', hash: '#practice' };
            globalThis.history = { replaceState(_s, _t, url) { replacedUrl = url; } };
            globalThis.addEventListener = (ev, fn) => { winListeners[ev] = fn; };
            globalThis.removeEventListener = (ev, fn) => { if (winListeners[ev] === fn) delete winListeners[ev]; };
            globalThis.document = { body: bodyEl, fullscreenElement: null, addEventListener() {}, removeEventListener() {} };
            globalThis.players = { videoid_1: { video_id: 'yt123' } };

            const ctrl = V.mountKaraokeController(containerEl, flatNorm, { start_time: 10.0, bpm: 120 }, {
              getPlayer: () => ({ getPlayerState() { return 5; }, getCurrentTime() { return 0; }, cueVideoById() {} }),
              practiceStageEl: stageEl,
              autoEnterPractice: V.hasPracticeUrlFlag()
            });
            const enteredFromHash = ctrl.isPracticeMode();

            ctrl.exitPracticeMode();
            const afterExitHashMode = ctrl.isPracticeMode();
            const urlAfterExit = replacedUrl;

            globalThis.location.hash = '#practice-mode';
            if (winListeners.hashchange) winListeners.hashchange();
            const enteredOnHashChange = ctrl.isPracticeMode();

            ctrl.destroy();
            const listenerRemoved = !winListeners.hashchange;

            return {
              hashChecks,
              flagHash,
              flagHashMode,
              flagQuery,
              flagOther,
              hasFirstSecId: multiSecHtml.includes('id="choreography-intro"'),
              hasDedupSecId: multiSecHtml.includes('id="choreography-intro_2"'),
              flatOmitsSecId: !flatHtml.includes('id="choreography-'),
              enteredFromHash,
              afterExitHashMode,
              urlAfterExit,
              enteredOnHashChange,
              listenerRemoved
            };
            """
        )
        self.assertTrue(res["hashChecks"]["practice"])
        self.assertTrue(res["hashChecks"]["practiceMode"])
        self.assertTrue(res["hashChecks"]["syncPractice"])
        self.assertTrue(res["hashChecks"]["practiceUpper"])
        self.assertFalse(res["hashChecks"]["other"])
        self.assertFalse(res["hashChecks"]["empty"])
        self.assertTrue(res["flagHash"])
        self.assertTrue(res["flagHashMode"])
        self.assertTrue(res["flagQuery"])
        self.assertFalse(res["flagOther"])
        self.assertTrue(res["hasFirstSecId"])
        self.assertTrue(res["hasDedupSecId"])
        self.assertTrue(res["flatOmitsSecId"])
        self.assertTrue(res["enteredFromHash"])
        self.assertFalse(res["afterExitHashMode"])
        self.assertEqual(res["urlAfterExit"], "/clips/demo/")
        self.assertTrue(res["enteredOnHashChange"])
        self.assertTrue(res["listenerRemoved"])


if __name__ == "__main__":
    unittest.main()
