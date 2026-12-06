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


if __name__ == "__main__":
    unittest.main()
