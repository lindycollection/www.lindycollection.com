#!/usr/bin/env python3
"""Unit tests for Option D explore-timeline.js, explore-map.js, and vendored world-110m.json."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WORLD_JSON = REPO_ROOT / "assets" / "explore" / "world-110m.json"
WORLD_LICENSE = REPO_ROOT / "assets" / "explore" / "world-110m.LICENSE"
CORE_JS = REPO_ROOT / "assets" / "js" / "explore-core.js"
TIMELINE_JS = REPO_ROOT / "assets" / "js" / "explore-timeline.js"
MAP_JS = REPO_ROOT / "assets" / "js" / "explore-map.js"


def _run_gjs(scripts: list[Path], test_js: str) -> dict:
    gjs_bin = shutil.which("gjs")
    if not gjs_bin:
        raise unittest.SkipTest("gjs runtime is not installed")

    loaded = "\n".join(p.read_text(encoding="utf-8") for p in scripts)
    harness = f"""
function makeEl(tag, attrs, children) {{
  const map = Object.assign({{}}, attrs || {{}});
  const cls = new Set((map.class || '').split(/\\s+/).filter(Boolean));
  const listeners = {{}};
  const el = {{
    tagName: String(tag || 'div').toUpperCase(),
    hidden: Object.prototype.hasOwnProperty.call(map, 'hidden'),
    checked: Object.prototype.hasOwnProperty.call(map, 'checked'),
    value: Object.prototype.hasOwnProperty.call(map, 'value') ? String(map.value) : '',
    style: {{}},
    textContent: '',
    children: [],
    parentNode: null,
    get firstChild() {{ return this.children[0] || null; }},
    get className() {{ return Array.from(cls).join(' '); }},
    set className(v) {{ cls.clear(); String(v || '').split(/\\s+/).filter(Boolean).forEach(c => cls.add(c)); }},
    classList: {{
      contains(c) {{ return cls.has(c); }},
      add(c) {{ cls.add(c); }},
      remove(c) {{ cls.delete(c); }},
      toggle(c, on) {{
        const next = on === undefined ? !cls.has(c) : Boolean(on);
        if (next) cls.add(c); else cls.delete(c);
        return next;
      }}
    }},
    appendChild(child) {{
      if (child.parentNode) child.parentNode.removeChild(child);
      child.parentNode = el;
      el.children.push(child);
      return child;
    }},
    removeChild(child) {{
      const idx = el.children.indexOf(child);
      if (idx !== -1) {{ el.children.splice(idx, 1); child.parentNode = null; }}
      return child;
    }},
    getAttribute(k) {{ return Object.prototype.hasOwnProperty.call(map, k) ? String(map[k]) : null; }},
    setAttribute(k, v) {{
      map[k] = String(v);
      if (k === 'class') el.className = v;
    }},
    addEventListener(t, fn) {{
      if (!listeners[t]) listeners[t] = [];
      listeners[t].push(fn);
    }},
    dispatch(t, extra) {{
      const evt = Object.assign({{ target: el, preventDefault() {{}} }}, extra || {{}});
      (listeners[t] || []).forEach(fn => fn.call(el, evt));
    }},
    click() {{ el.dispatch('click'); }},
    querySelectorAll(sel) {{ return query(el, sel); }},
    querySelector(sel) {{ return query(el, sel)[0] || null; }},
    getBoundingClientRect() {{ return {{ left: 0, top: 0, width: 960, height: 480 }}; }}
  }};
  (children || []).forEach(c => el.appendChild(c));
  return el;
}}
function allDesc(n) {{
  let out = [];
  for (const c of (n.children || [])) {{ out.push(c); out = out.concat(allDesc(c)); }}
  return out;
}}
function matchPart(el, p) {{
  for (const cm of (p.match(/\\.[a-zA-Z0-9_-]+/g) || [])) {{
    if (!el.classList.contains(cm.slice(1))) return false;
  }}
  for (const am of (p.match(/\\[[^\\]]+\\]/g) || [])) {{
    const inner = am.slice(1, -1);
    const eq = inner.indexOf('=');
    if (eq === -1) {{
      if (el.getAttribute(inner) === null) return false;
    }} else {{
      const k = inner.slice(0, eq);
      const v = inner.slice(eq + 1).replace(/^['"]|['"]$/g, '');
      if (el.getAttribute(k) !== v) return false;
    }}
  }}
  return true;
}}
function query(root, sel) {{
  const parts = sel.trim().split(/\\s+/);
  if (parts.length === 1) return allDesc(root).filter(e => matchPart(e, parts[0]));
  let res = [];
  for (const p of allDesc(root).filter(e => matchPart(e, parts[0]))) {{
    for (const d of allDesc(p)) {{
      if (matchPart(d, parts[1]) && res.indexOf(d) === -1) res.push(d);
    }}
  }}
  return res;
}}
const out = (() => {{
  const __global = {{}};
  const window = __global;
  const globalThis = __global;
  const self = __global;
  {loaded}
  {test_js}
}})();
print(JSON.stringify(out));
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_js = Path(tmpdir) / "test_harness.js"
        tmp_js.write_text(harness, encoding="utf-8")
        proc = subprocess.run([gjs_bin, str(tmp_js)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(f"gjs failed ({proc.returncode}):\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}")
    return json.loads(proc.stdout.strip())


SYNTHETIC_GRAPH_JS = """
const rawGraph = {
  meta: {
    version: 1,
    year_range: { min: 1938, max: 2018 },
    counts: { people: 5, event_series: 3, event_editions: 4 }
  },
  nodes: [
    {
      id: 'person:frankie_manning', slug: 'frankie_manning', type: 'person',
      label: 'Frankie Manning', url: '/people/frankie_manning/',
      clip_count: 3, historical_figure: true, era: 'vintage',
      years: [1938, 1995], min_year: 1938, max_year: 1995,
      partner_count: 4, event_count: 2, event_series_count: 2,
      event_series: ['harvest_moon', 'herrang'], clip_types: ['performance', 'social']
    },
    {
      id: 'person:remy_kouame', slug: 'remy_kouame', type: 'person',
      label: 'Rémy Kouamé', url: '/people/remy_kouame/',
      clip_count: 4, historical_figure: false, era: 'modern',
      years: [2010, 2011, 2014, 2018], min_year: 2010, max_year: 2018,
      partner_count: 2, event_count: 4, event_series_count: 2,
      event_series: ['ilhc', 'herrang'], clip_types: ['competition', 'performance']
    },
    {
      id: 'person:frida_segerdahl', slug: 'frida_segerdahl', type: 'person',
      label: 'Frida Segerdahl', url: '/people/frida_segerdahl/',
      clip_count: 2, historical_figure: false, era: 'revival',
      years: [1995, 2010], min_year: 1995, max_year: 2010,
      partner_count: 6, event_count: 2, event_series_count: 2,
      event_series: ['herrang', 'ilhc'], clip_types: ['performance', 'competition']
    },
    {
      id: 'person:undated_dancer', slug: 'undated_dancer', type: 'person',
      label: 'Archival Soloist', url: '/people/undated_dancer/',
      clip_count: 1, historical_figure: true, era: 'undated',
      years: [], min_year: null, max_year: null,
      partner_count: 0, event_count: 0, event_series_count: 0,
      event_series: [], clip_types: ['other']
    },
    {
      id: 'person:empty_dancer', slug: 'empty_dancer', type: 'person',
      label: 'Empty Profile', url: '/people/empty_dancer/',
      clip_count: 0, historical_figure: false, era: 'undated',
      years: [], min_year: null, max_year: null,
      partner_count: 0, event_count: 0, event_series_count: 0,
      event_series: [], clip_types: []
    },
    {
      id: 'event_series:ilhc', slug: 'ilhc', type: 'event_series',
      label: 'ILHC', url: '', clip_count: 20, series: 'ilhc',
      years: [2010, 2011, 2014], edition_ids: ['ilhc_2010', 'ilhc_2011', 'ilhc_2014'], edition_count: 3,
      location: null, lat: null, lng: null
    },
    {
      id: 'event_series:herrang', slug: 'herrang', type: 'event_series',
      label: 'Herräng Dance Camp', url: '/events/herrang/', clip_count: 15, series: 'herrang',
      years: [1995, 2018], edition_ids: ['herrang_1995', 'herrang_2018'], edition_count: 2,
      location: null, lat: null, lng: null
    },
    {
      id: 'event_series:harvest_moon', slug: 'harvest_moon', type: 'event_series',
      label: 'Harvest Moon Ball', url: '', clip_count: 5, series: 'harvest_moon',
      years: [1938], edition_ids: ['harvest_moon_1938'], edition_count: 1,
      location: null, lat: null, lng: null
    },
    {
      id: 'event_edition:ilhc_2010', slug: 'ilhc_2010', type: 'event_edition',
      label: 'ILHC 2010', url: '/events/ilhc_2010/', clip_count: 6,
      series: 'ilhc', series_title: 'ILHC', year: 2010, people_count: 2,
      location: null, lat: null, lng: null
    },
    {
      id: 'event_edition:ilhc_2011', slug: 'ilhc_2011', type: 'event_edition',
      label: 'ILHC 2011', url: '/events/ilhc_2011/', clip_count: 4,
      series: 'ilhc', series_title: 'ILHC', year: 2011, people_count: 1,
      location: null, lat: null, lng: null
    },
    {
      id: 'event_edition:ilhc_2014', slug: 'ilhc_2014', type: 'event_edition',
      label: 'ILHC 2014', url: '/events/ilhc_2014/', clip_count: 10,
      series: 'ilhc', series_title: 'ILHC', year: 2014, people_count: 1,
      location: null, lat: null, lng: null
    },
    {
      id: 'event_edition:herrang_1995', slug: 'herrang_1995', type: 'event_edition',
      label: 'Herräng 1995', url: '/events/herrang_1995/', clip_count: 5,
      series: 'herrang', series_title: 'Herräng Dance Camp', year: 1995, people_count: 2,
      location: null, lat: null, lng: null
    },
    {
      id: 'event_edition:herrang_2018', slug: 'herrang_2018', type: 'event_edition',
      label: 'Herräng 2018', url: '/events/herrang_2018/', clip_count: 10,
      series: 'herrang', series_title: 'Herräng Dance Camp', year: 2018, people_count: 1,
      location: null, lat: null, lng: null
    },
    {
      id: 'event_edition:harvest_moon_1938', slug: 'harvest_moon_1938', type: 'event_edition',
      label: 'Harvest Moon Ball 1938', url: '/events/harvest_moon_1938/', clip_count: 5,
      series: 'harvest_moon', series_title: 'Harvest Moon Ball', year: 1938, people_count: 1,
      location: null, lat: null, lng: null
    }
  ],
  edges: [],
  clips: {
    c_hm38: { id: 'c_hm38', title: 'HMB 1938', url: '/clips/c_hm38/', year: 1938, clip_type: 'performance', event_series: ['harvest_moon'], event_edition: ['harvest_moon_1938'], people: ['frankie_manning'] },
    c_her95: { id: 'c_her95', title: 'Herräng 1995', url: '/clips/c_her95/', year: 1995, clip_type: 'performance', event_series: ['herrang'], event_edition: ['herrang_1995'], people: ['frankie_manning', 'frida_segerdahl'] },
    c_fm_undated: { id: 'c_fm_undated', title: 'Frankie Social Undated', url: '/clips/c_fm_undated/', year: null, clip_type: 'social', event_series: [], event_edition: [], people: ['frankie_manning'] },
    c_ilhc10: { id: 'c_ilhc10', title: 'ILHC 2010 Finals', url: '/clips/c_ilhc10/', year: 2010, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2010'], people: ['frida_segerdahl', 'remy_kouame'] },
    c_ilhc11: { id: 'c_ilhc11', title: 'ILHC 2011', url: '/clips/c_ilhc11/', year: 2011, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2011'], people: ['remy_kouame'] },
    c_ilhc14: { id: 'c_ilhc14', title: 'ILHC 2014', url: '/clips/c_ilhc14/', year: 2014, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2014'], people: ['remy_kouame'] },
    c_her18: { id: 'c_her18', title: 'Herräng 2018', url: '/clips/c_her18/', year: 2018, clip_type: 'performance', event_series: ['herrang'], event_edition: ['herrang_2018'], people: ['remy_kouame'] },
    c_arch_undated: { id: 'c_arch_undated', title: 'Archival Solo', url: '/clips/c_arch_undated/', year: null, clip_type: 'other', event_series: [], event_edition: [], people: ['undated_dancer'] }
  }
};
"""


class TestWorldMapGeoJson(unittest.TestCase):
    def test_world_110m_geojson_and_license_valid(self):
        self.assertTrue(WORLD_JSON.is_file(), "assets/explore/world-110m.json missing")
        self.assertTrue(WORLD_LICENSE.is_file(), "assets/explore/world-110m.LICENSE missing")
        self.assertGreater(len(WORLD_LICENSE.read_text(encoding="utf-8").strip()), 50)

        data = json.loads(WORLD_JSON.read_text(encoding="utf-8"))
        self.assertEqual(data.get("type"), "FeatureCollection")
        features = data.get("features", [])
        self.assertGreaterEqual(len(features), 150)
        for feat in features[:15]:
            geom = feat.get("geometry", {})
            self.assertIn(geom.get("type"), ("Polygon", "MultiPolygon"))
            self.assertTrue(geom.get("coordinates"))


class TestExploreTimelineJS(unittest.TestCase):
    def test_dataset_axis_filtering_projection_and_sorting(self):
        res = _run_gjs(
            [CORE_JS, TIMELINE_JS],
            SYNTHETIC_GRAPH_JS
            + """
            const C = __global.LindyExploreCore;
            const T = __global.LindyExploreTimeline;
            const index = C.buildGraphIndex(rawGraph);
            const rows = T.buildTimelineDataset(index);

            const axisComp = T.buildTimelineAxis([1938, 1995, 2010, 2011], 'compressed');
            const axisLinear = T.buildTimelineAxis([2010, 2012], 'linear', { min: 2010, max: 2013 });

            const defaultClips = T.filterAndSortTimelineRows(rows, { sort: 'clips' }, index);
            const chronoSort = T.filterAndSortTimelineRows(rows, { sort: 'chrono' }, index);
            const partnerSort = T.filterAndSortTimelineRows(rows, { sort: 'partners' }, index);
            const eventSort = T.filterAndSortTimelineRows(rows, { sort: 'events' }, index);

            // Era preset 'modern' must project Frankie out and narrow Frida to 2010 only
            const modernRows = T.filterAndSortTimelineRows(rows, { era: 'modern', sort: 'clips' }, index);
            const modernYears = T.collectActiveYears(modernRows);

            // Era preset 'vintage' narrows Frankie to 1938 only (excludes 1995 and undated clip)
            const vintageRows = T.filterAndSortTimelineRows(rows, { era: 'vintage' }, index);

            // Series + clipType intersection: herrang + performance -> Frankie (1995), Frida (1995), Remy (2018)
            const herrangPerf = T.filterAndSortTimelineRows(rows, { series: 'herrang', clipType: 'performance' }, index);
            const herrangPerfYears = T.collectActiveYears(herrangPerf);

            // Search with diacritics folding + historicalOnly + pin/compareOnly
            const searchRemy = T.filterAndSortTimelineRows(rows, { search: 'remy' }, index);
            const histOnly = T.filterAndSortTimelineRows(rows, { historicalOnly: true }, index);
            const comparePinned = T.filterAndSortTimelineRows(rows, { pinned: ['frankie_manning', 'frida_segerdahl'], compareOnly: true }, index);

            return {
              rowCount: rows.length,
              axisComp,
              axisLinear,
              defaultOrder: defaultClips.map(r => r.slug),
              chronoOrder: chronoSort.map(r => ({ slug: r.slug, min_year: r.min_year })),
              partnerOrder: partnerSort.map(r => r.slug),
              eventOrder: eventSort.map(r => r.slug),
              modernRows: modernRows.map(r => ({ slug: r.slug, clip_count: r.clip_count, min_year: r.min_year, years: Object.keys(r.yearsMap) })),
              modernYears,
              vintageFrankie: vintageRows.map(r => ({ slug: r.slug, clip_count: r.clip_count, years: Object.keys(r.yearsMap) })),
              herrangPerf: herrangPerf.map(r => ({ slug: r.slug, clip_count: r.clip_count, years: Object.keys(r.yearsMap) })),
              herrangPerfYears,
              searchRemy: searchRemy.map(r => r.slug),
              histOnly: histOnly.map(r => r.slug),
              comparePinned: comparePinned.map(r => r.slug)
            };
            """,
        )

        self.assertEqual(res["rowCount"], 5)
        self.assertEqual(
            res["axisComp"],
            [
                {"year": 1938, "key": "1938", "label": "1938", "gap_before": False, "gap_years": 0, "is_empty": False},
                {"year": 1995, "key": "1995", "label": "1995", "gap_before": True, "gap_years": 56, "is_empty": False},
                {"year": 2010, "key": "2010", "label": "2010", "gap_before": True, "gap_years": 14, "is_empty": False},
                {"year": 2011, "key": "2011", "label": "2011", "gap_before": False, "gap_years": 0, "is_empty": False},
            ],
        )
        self.assertEqual(
            res["axisLinear"],
            [
                {"year": 2010, "key": "2010", "label": "2010", "gap_before": False, "gap_years": 0, "is_empty": False},
                {"year": 2011, "key": "2011", "label": "2011", "gap_before": False, "gap_years": 0, "is_empty": True},
                {"year": 2012, "key": "2012", "label": "2012", "gap_before": False, "gap_years": 0, "is_empty": False},
                {"year": 2013, "key": "2013", "label": "2013", "gap_before": False, "gap_years": 0, "is_empty": True},
            ],
        )

        # empty_dancer has 0 clips -> excluded; undated_dancer stays in 'all' and sorts last in chrono
        self.assertEqual(res["defaultOrder"], ["remy_kouame", "frankie_manning", "frida_segerdahl", "undated_dancer"])
        self.assertEqual(
            res["chronoOrder"],
            [
                {"slug": "frankie_manning", "min_year": 1938},
                {"slug": "frida_segerdahl", "min_year": 1995},
                {"slug": "remy_kouame", "min_year": 2010},
                {"slug": "undated_dancer", "min_year": None},
            ],
        )
        self.assertEqual(res["partnerOrder"], ["frida_segerdahl", "frankie_manning", "remy_kouame", "undated_dancer"])
        self.assertEqual(res["eventOrder"], ["remy_kouame", "frankie_manning", "frida_segerdahl", "undated_dancer"])

        # Era projection
        self.assertEqual(
            res["modernRows"],
            [
                {"slug": "remy_kouame", "clip_count": 4, "min_year": 2010, "years": ["2010", "2011", "2014", "2018"]},
                {"slug": "frida_segerdahl", "clip_count": 1, "min_year": 2010, "years": ["2010"]},
            ],
        )
        self.assertEqual(res["modernYears"], [2010, 2011, 2014, 2018])
        self.assertEqual(res["vintageFrankie"], [{"slug": "frankie_manning", "clip_count": 1, "years": ["1938"]}])

        # Series + clipType projection
        self.assertEqual(res["herrangPerfYears"], [1995, 2018])
        self.assertEqual(len(res["herrangPerf"]), 3)
        self.assertEqual(res["searchRemy"], ["remy_kouame"])
        self.assertEqual(res["histOnly"], ["frankie_manning", "undated_dancer"])
        self.assertEqual(res["comparePinned"], ["frankie_manning", "frida_segerdahl"])

    def test_timeline_ui_controller_pagination_pin_scale_and_tooltip(self):
        res = _run_gjs(
            [CORE_JS, TIMELINE_JS],
            """
            const C = __global.LindyExploreCore;
            const T = __global.LindyExploreTimeline;

            // Build 35 dancers to verify PAGE_SIZE = 30 pagination + UI controls
            const nodes = [];
            const clips = {};
            for (let i = 1; i <= 35; i++) {
              const slug = 'dancer_' + String(i).padStart(2, '0');
              const yr = i % 2 === 0 ? 2014 : 2010;
              nodes.push({
                id: 'person:' + slug, slug, type: 'person', label: 'Dancer ' + i,
                url: '/people/' + slug + '/', clip_count: 36 - i, historical_figure: i <= 2,
                era: 'modern', years: [yr], min_year: yr, max_year: yr,
                partner_count: 1, event_count: 1, event_series: ['ilhc'], clip_types: ['competition']
              });
              const cid = 'c_' + slug;
              clips[cid] = { id: cid, title: 'Clip ' + i, url: '/clips/' + cid + '/', year: yr, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_' + yr], people: [slug] };
            }
            nodes.push({ id: 'event_series:ilhc', slug: 'ilhc', type: 'event_series', label: 'ILHC', clip_count: 35, years: [2010, 2014] });
            const index = C.buildGraphIndex({ meta: { year_range: { min: 2010, max: 2014 } }, nodes, edges: [], clips });

            const statusEl = makeEl('div', { 'data-explore-status': '' });
            const searchIn = makeEl('input', { 'data-tl-search': '' });
            const eraAll = makeEl('button', { 'data-tl-era': 'all' });
            const eraMod = makeEl('button', { 'data-tl-era': 'modern' });
            const scaleComp = makeEl('button', { 'data-tl-scale': 'compressed' });
            const scaleLin = makeEl('button', { 'data-tl-scale': 'linear' });
            const sortClips = makeEl('button', { 'data-tl-sort': 'clips' });
            const sortChrono = makeEl('button', { 'data-tl-sort': 'chrono' });
            const seriesSel = makeEl('select', { 'data-tl-series': '' });
            const typeSel = makeEl('select', { 'data-tl-clip-type': '' });
            const histChk = makeEl('input', { 'data-tl-hist-only': '' });
            const pinChips = makeEl('div', { 'data-tl-pin-chips': '' });
            const compareChk = makeEl('input', { 'data-tl-compare-only': '' });
            const pinClear = makeEl('button', { 'data-tl-pin-clear': '' });
            const pinBar = makeEl('div', { 'data-tl-pin-bar': '', hidden: '' }, [pinChips, compareChk, pinClear]);
            const statsEl = makeEl('div', { 'data-tl-stats': '' });
            const matrixEl = makeEl('div', { 'data-tl-matrix': '' });
            const moreWrap = makeEl('div', { 'data-tl-more-wrap': '', hidden: '' });
            const tooltipEl = makeEl('div', { 'data-tl-tooltip': '', hidden: '' });
            const wrapEl = makeEl('div', { class: 'explore-timeline__wrap' }, [matrixEl, moreWrap, tooltipEl]);
            const root = makeEl('section', { 'data-explore-timeline': '' }, [
              statusEl, searchIn, eraAll, eraMod, scaleComp, scaleLin, sortClips, sortChrono,
              seriesSel, typeSel, histChk, pinBar, statsEl, wrapEl
            ]);

            const mockWin = {
              location: { pathname: '/explore/timeline/', search: '?pin=dancer_01&compare=1', hash: '' },
              history: { replaceState(_a, _b, u) { const qi = u.indexOf('?'); mockWin.location.search = qi === -1 ? '' : u.slice(qi); } }
            };
            const mockDoc = {
              createElement: t => makeEl(t, {}, []),
              querySelector: s => s === '[data-explore-timeline]' ? root : root.querySelector(s),
              querySelectorAll: s => root.querySelectorAll(s)
            };

            const ui = T.initExploreTimeline({ document: mockDoc, window: mockWin, index });
            const initialCompareRows = matrixEl.querySelectorAll('.explore-timeline__row').length;
            const pinBarVisible = !pinBar.hidden;

            // Disable compareOnly -> 30 paginated rows + Show More button for remaining 5
            compareChk.checked = false;
            compareChk.dispatch('change');
            const page1Rows = matrixEl.querySelectorAll('.explore-timeline__row').length;
            const moreBtn = moreWrap.querySelector('[data-tl-show-more]');
            const hasMoreBtn = Boolean(moreBtn);
            moreBtn.click();
            const page2Rows = matrixEl.querySelectorAll('.explore-timeline__row').length;

            // Compressed gap mark between 2010 and 2014
            const gapMarksCompressed = matrixEl.querySelectorAll('.explore-timeline__gap-mark').length;
            const colsCompressed = matrixEl.querySelectorAll('.explore-timeline__col-head').length;

            // Switch to linear scale -> 2010..2014 (5 columns, 0 gap marks, 3 empty columns)
            scaleLin.click();
            const colsLinear = matrixEl.querySelectorAll('.explore-timeline__col-head').length;
            const gapMarksLinear = matrixEl.querySelectorAll('.explore-timeline__gap-mark').length;
            const emptyColsLinear = matrixEl.querySelectorAll('.explore-timeline__col-head.is-empty').length;

            // Hover first cell -> tooltip becomes visible
            const firstCell = matrixEl.querySelector('.explore-timeline__cell-btn');
            firstCell.dispatch('mouseenter');
            const tooltipShown = !tooltipEl.hidden && tooltipEl.children.length >= 2;
            firstCell.dispatch('mouseleave');
            const tooltipHiddenAfterLeave = tooltipEl.hidden;

            return {
              initialCompareRows, pinBarVisible,
              page1Rows, hasMoreBtn, page2Rows,
              gapMarksCompressed, colsCompressed,
              colsLinear, gapMarksLinear, emptyColsLinear,
              tooltipShown, tooltipHiddenAfterLeave,
              finalSearch: mockWin.location.search
            };
            """,
        )

        self.assertEqual(res["initialCompareRows"], 1)
        self.assertTrue(res["pinBarVisible"])
        self.assertEqual(res["page1Rows"], 30)
        self.assertTrue(res["hasMoreBtn"])
        self.assertEqual(res["page2Rows"], 35)
        self.assertEqual(res["colsCompressed"], 2)
        self.assertEqual(res["gapMarksCompressed"], 1)
        self.assertEqual(res["colsLinear"], 5)
        self.assertEqual(res["gapMarksLinear"], 0)
        self.assertEqual(res["emptyColsLinear"], 3)
        self.assertTrue(res["tooltipShown"])
        self.assertTrue(res["tooltipHiddenAfterLeave"])
        self.assertIn("scale=linear", res["finalSearch"])


class TestExploreMapJS(unittest.TestCase):
    def test_location_resolution_validation_guards_arcs_projection_and_yaml(self):
        res = _run_gjs(
            [CORE_JS, MAP_JS],
            SYNTHETIC_GRAPH_JS
            + """
            const C = __global.LindyExploreCore;
            const M = __global.LindyExploreMap;
            const baseIndex = C.buildGraphIndex(rawGraph);

            // 1. Baseline empty state (no coords anywhere)
            const emptyLocs = M.resolveEventLocations(baseIndex, {});
            const yamlEmpty = M.generateYamlContributionSnippet(emptyLocs.unmappedSeries, 2);

            // 2. Non-object runtimeLocationsMap guard (array, string, null, boolean)
            const arrGuard = M.resolveEventLocations(baseIndex, ['bad']);
            const strGuard = M.resolveEventLocations(baseIndex, 'bad');
            const nullGuard = M.resolveEventLocations(baseIndex, null);

            // 3. Invalid coords rejection vs valid 0/0.0 acceptance
            const badRuntime = {
              ilhc: { location: 'Bool', lat: true, lng: -118.2 },
              herrang: { location: 'NaN', lat: NaN, lng: 18.6 },
              harvest_moon: { location: 'OutOfRange', lat: 91, lng: -74 }
            };
            const rejectedLocs = M.resolveEventLocations(baseIndex, badRuntime);

            const zeroRuntime = {
              ilhc: { location: 'Null Island', lat: 0.0, lng: 0 },
              herrang: { location: 'StringLng', lat: 60.1, lng: '18.6' },
              harvest_moon: { location: 'Inf', lat: Infinity, lng: -74 }
            };
            const zeroLocs = M.resolveEventLocations(baseIndex, zeroRuntime);

            // 4. Series defaults + per-edition frontmatter override + travel arcs
            const graphWithOverride = JSON.parse(JSON.stringify(rawGraph));
            for (const n of graphWithOverride.nodes) {
              if (n.id === 'event_series:ilhc') {
                n.location = 'Los Angeles, USA'; n.lat = 34.0522; n.lng = -118.2437;
              }
              if (n.id === 'event_edition:ilhc_2014') {
                n.location = 'New York, USA'; n.lat = 40.7128; n.lng = -74.0060;
              }
              if (n.id === 'event_series:herrang') {
                n.location = 'Herräng, Sweden'; n.lat = 60.1386; n.lng = 18.6347;
              }
            }
            const overrideIndex = C.buildGraphIndex(graphWithOverride);
            const resolvedOverride = M.resolveEventLocations(overrideIndex, {});

            // Remy attends: ilhc_2010 (LA, 2010) -> ilhc_2011 (LA, 2011) [same-city collapsed!] -> ilhc_2014 (NYC, 2014) -> herrang_2018 (Sweden, 2018)
            const remyArcs = M.resolveDancerTravelArcs(overrideIndex, 'remy_kouame', resolvedOverride.markersBySeries, resolvedOverride.markersByEdition);
            // Frida attends: herrang_1995 (Sweden, 1995) -> ilhc_2010 (LA, 2010)
            const fridaArcs = M.resolveDancerTravelArcs(overrideIndex, 'frida_segerdahl', resolvedOverride.markersBySeries, resolvedOverride.markersByEdition);
            // Single-location dancer -> 0 arcs
            const frankieArcs = M.resolveDancerTravelArcs(overrideIndex, 'frankie_manning', resolvedOverride.markersBySeries, resolvedOverride.markersByEdition);

            // 5. Equirectangular projection + GeoJSON SVG path + antimeridian jump prevention
            const pOrigin = M.projectEquirectangular(0, 0, 960, 480);
            const pCornerNW = M.projectEquirectangular(-180, 90, 960, 480);
            const pCornerSE = M.projectEquirectangular(180, -90, 960, 480);

            const polyPath = M.geoFeatureToSvgPath({
              type: 'Feature',
              geometry: { type: 'Polygon', coordinates: [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]] }
            }, 960, 480);

            const multiPath = M.geoFeatureToSvgPath({
              type: 'Feature',
              geometry: {
                type: 'MultiPolygon',
                coordinates: [
                  [[[0, 0], [5, 0], [5, 5], [0, 0]]],
                  [[[179, 10], [-179, 10], [-179, 20]]]
                ]
              }
            }, 960, 480);

            return {
              emptyHasAny: emptyLocs.hasAnyLocations,
              emptyUnmappedSlugs: emptyLocs.unmappedSeries.map(s => s.slug),
              yamlEmpty,
              guardEmptyCounts: [arrGuard.markers.length, strGuard.markers.length, nullGuard.markers.length],
              rejectedCount: rejectedLocs.markers.length,
              zeroMarkers: zeroLocs.markers.map(m => ({ series: m.series, lat: m.lat, lng: m.lng, url: m.url, editions: m.editionIds })),
              overrideMarkers: resolvedOverride.markers.map(m => ({ series: m.series, location: m.location, lat: m.lat, url: m.url, editions: m.editionIds })),
              overrideUnmapped: resolvedOverride.unmappedSeries.map(s => s.slug),
              remyArcs: remyArcs.map(a => ({ from: a.fromMarker.location, to: a.toMarker.location, fromYear: a.fromYear, toYear: a.toYear, editions: a.editionIds, clips: a.clips })),
              fridaArcCount: fridaArcs.length,
              frankieArcCount: frankieArcs.length,
              pOrigin, pCornerNW, pCornerSE,
              polyPath,
              multiPath
            };
            """,
        )

        self.assertFalse(res["emptyHasAny"])
        self.assertEqual(res["emptyUnmappedSlugs"], ["ilhc", "herrang", "harvest_moon"])
        self.assertIn("ilhc:", res["yamlEmpty"])
        self.assertIn("herrang:", res["yamlEmpty"])
        self.assertNotIn("harvest_moon:", res["yamlEmpty"])  # limit=2
        # Zero fabricated decimal coordinates in YAML snippet
        self.assertIsNone(re.search(r"lat:\s*-?\d", res["yamlEmpty"]))
        self.assertIsNone(re.search(r"lng:\s*-?\d", res["yamlEmpty"]))

        self.assertEqual(res["guardEmptyCounts"], [0, 0, 0])
        self.assertEqual(res["rejectedCount"], 0)

        # 0 / 0.0 valid while string/Infinity rejected
        self.assertEqual(len(res["zeroMarkers"]), 1)
        self.assertEqual(res["zeroMarkers"][0]["series"], "ilhc")
        self.assertEqual(res["zeroMarkers"][0]["lat"], 0)
        self.assertEqual(res["zeroMarkers"][0]["lng"], 0)
        self.assertEqual(res["zeroMarkers"][0]["url"], "")
        self.assertEqual(res["zeroMarkers"][0]["editions"], ["ilhc_2010", "ilhc_2011", "ilhc_2014"])

        # Per-edition override separated ilhc_2014 (NYC) from ilhc_2010/2011 (LA)
        self.assertEqual(len(res["overrideMarkers"]), 3)
        by_location = {m["location"]: m for m in res["overrideMarkers"]}
        self.assertEqual(by_location["Los Angeles, USA"]["url"], "")
        self.assertEqual(by_location["New York, USA"]["url"], "/events/ilhc_2014/")
        self.assertEqual(by_location["Herräng, Sweden"]["url"], "/events/herrang/")
        self.assertEqual(res["overrideUnmapped"], ["harvest_moon"])

        # Remy: LA(2010,2011 collapsed)->NYC(2014)->Herräng(2018) = 2 arcs
        self.assertEqual(len(res["remyArcs"]), 2)
        self.assertEqual(res["remyArcs"][0]["from"], "Los Angeles, USA")
        self.assertEqual(res["remyArcs"][0]["to"], "New York, USA")
        self.assertEqual(res["remyArcs"][0]["fromYear"], 2011)
        self.assertEqual(res["remyArcs"][0]["toYear"], 2014)
        self.assertEqual(res["remyArcs"][0]["editions"], ["ilhc_2010", "ilhc_2011", "ilhc_2014"])
        self.assertEqual(res["remyArcs"][1]["from"], "New York, USA")
        self.assertEqual(res["remyArcs"][1]["to"], "Herräng, Sweden")
        self.assertEqual(res["remyArcs"][1]["fromYear"], 2014)
        self.assertEqual(res["remyArcs"][1]["toYear"], 2018)

        self.assertEqual(res["fridaArcCount"], 1)
        self.assertEqual(res["frankieArcCount"], 0)

        self.assertEqual(res["pOrigin"], {"x": 480, "y": 240})
        self.assertEqual(res["pCornerNW"], {"x": 0, "y": 0})
        self.assertEqual(res["pCornerSE"], {"x": 960, "y": 480})
        self.assertTrue(res["polyPath"].startswith("M480 240"))
        self.assertTrue(res["polyPath"].endswith("Z"))
        # Antimeridian jump 179 -> -179 must start a fresh M jump (not L) and skip Z wrap
        self.assertIn("M957.33 213.33 M2.67 213.33", res["multiPath"])

    def test_map_ui_controller_empty_and_populated_states(self):
        world_sample = json.loads(WORLD_JSON.read_text(encoding="utf-8"))
        # Pass first 5 features to keep gjs smoke fast while using real Natural Earth geometry
        world_subset_js = json.dumps({"type": "FeatureCollection", "features": world_sample["features"][:5]})

        res = _run_gjs(
            [CORE_JS, MAP_JS],
            SYNTHETIC_GRAPH_JS
            + f"const worldGeo = {world_subset_js};\n"
            + """
            const C = __global.LindyExploreCore;
            const M = __global.LindyExploreMap;
            const index = C.buildGraphIndex(rawGraph);

            function buildMapDom(locJsonText) {
              const locScript = makeEl('script', { type: 'application/json', 'data-explore-event-locations': '' });
              locScript.textContent = locJsonText;
              const statusEl = makeEl('div', { 'data-explore-status': '' });
              const dancerIn = makeEl('input', { 'data-map-dancer-input': '' });
              const dancerList = makeEl('div', { 'data-map-dancer-list': '', hidden: '' });
              const dancerClear = makeEl('button', { 'data-map-dancer-clear': '', hidden: '' });
              const eraSel = makeEl('select', { 'data-map-era': '' });
              const seriesSel = makeEl('select', { 'data-map-series': '' });
              const zoomIn = makeEl('button', { 'data-map-zoom-in': '' });
              const zoomOut = makeEl('button', { 'data-map-zoom-out': '' });
              const zoomFit = makeEl('button', { 'data-map-zoom-fit': '' });
              const svg = makeEl('svg', { 'data-map-svg': '' });
              const tooltip = makeEl('div', { 'data-map-tooltip': '', hidden: '' });
              const viewport = makeEl('div', { 'data-map-viewport': '' }, [svg, tooltip]);
              const yamlCode = makeEl('code', { 'data-map-yaml-snippet': '' });
              const copyBtn = makeEl('button', { 'data-map-copy-yaml': '' });
              const emptyBox = makeEl('div', { 'data-map-empty': '', hidden: '' }, [yamlCode, copyBtn]);
              const details = makeEl('aside', { 'data-map-details': '' });
              const stats = makeEl('div', { 'data-map-stats': '' });
              const root = makeEl('section', { 'data-explore-map': '' }, [
                statusEl, dancerIn, dancerList, dancerClear, eraSel, seriesSel,
                zoomIn, zoomOut, zoomFit, viewport, emptyBox, details, stats
              ]);
              const body = makeEl('body', {}, [root, locScript]);
              const mockWin = {
                location: { pathname: '/explore/map/', search: '?dancer=remy_kouame', hash: '' },
                history: { replaceState(_a, _b, u) { const qi = u.indexOf('?'); mockWin.location.search = qi === -1 ? '' : u.slice(qi); } }
              };
              const mockDoc = {
                createElement: t => makeEl(t, {}, []),
                createElementNS: (_ns, t) => makeEl(t, {}, []),
                querySelector: s => body.querySelector(s),
                querySelectorAll: s => body.querySelectorAll(s)
              };
              return { root, svg, emptyBox, yamlCode, copyBtn, details, stats, zoomIn, zoomFit, eraSel, dancerClear, mockDoc, mockWin };
            }

            // Case 1: Empty state + invalid non-object JSON guard ('["not-an-object"]')
            const dEmpty = buildMapDom('["not-an-object"]');
            M.initExploreMap({ document: dEmpty.mockDoc, window: dEmpty.mockWin, index, worldGeoJson: worldGeo });
            const emptyLandCount = dEmpty.svg.querySelectorAll('.explore-map__land').length;
            const emptyShown = !dEmpty.emptyBox.hidden;
            const emptyYaml = dEmpty.yamlCode.textContent;
            const emptyStats = dEmpty.stats.textContent;

            // Case 2: Populated locations via embedded JSON + travel arcs + zoom + marker click
            const populatedLocJson = JSON.stringify({
              ilhc: { location: 'Los Angeles, USA', lat: 34.0522, lng: -118.2437 },
              herrang: { location: 'Herräng, Sweden', lat: 60.1386, lng: 18.6347 }
            });
            const dPop = buildMapDom(populatedLocJson);
            M.initExploreMap({ document: dPop.mockDoc, window: dPop.mockWin, index, worldGeoJson: worldGeo });
            const popEmptyHidden = dPop.emptyBox.hidden;
            const popMarkerCount = dPop.svg.querySelectorAll('.explore-map__marker').length;
            const popArcs = dPop.svg.querySelectorAll('.explore-map__arc');
            const popArcCount = popArcs.length;
            const popArcMarkerEnds = popArcs.map(a => a.getAttribute('marker-end'));
            const arrowMarker = allDesc(dPop.svg).find(el => el.tagName === 'MARKER' && el.getAttribute('id') === 'explore-map-arrow');
            const hasArrowDefs = Boolean(
              arrowMarker &&
              arrowMarker.parentNode &&
              arrowMarker.parentNode.tagName === 'DEFS' &&
              arrowMarker.getAttribute('orient') === 'auto-start-reverse' &&
              arrowMarker.children.some(c => c.tagName === 'PATH' && c.getAttribute('fill') === 'currentColor')
            );
            const popStats = dPop.stats.textContent;

            // Click first marker (ILHC: multi-edition without series URL) -> details updated with series title, no series CTA button, clickable editions
            dPop.svg.querySelector('.explore-map__marker').click();
            const detailsText = allDesc(dPop.details).map(c => c.textContent).join(' ');
            const ilhcSeriesActions = dPop.details.querySelectorAll('.explore-inspector__actions').length;
            const ilhcEditionLinks = allDesc(dPop.details).filter(el => el.tagName === 'A').length;

            // Zoom in updates transform
            dPop.zoomIn.click();
            const panTransformAfterZoom = dPop.svg.querySelector('.explore-map__pan-group').getAttribute('transform');
            dPop.zoomFit.click();
            const panTransformAfterFit = dPop.svg.querySelector('.explore-map__pan-group').getAttribute('transform');

            return {
              emptyLandCount, emptyShown, emptyYaml, emptyStats,
              popEmptyHidden, popMarkerCount, popArcCount, popArcMarkerEnds, hasArrowDefs,
              popStats, detailsText, ilhcSeriesActions, ilhcEditionLinks,
              panTransformAfterZoom, panTransformAfterFit
            };
            """,
        )

        self.assertEqual(res["emptyLandCount"], 5)
        self.assertTrue(res["emptyShown"])
        self.assertIn("ilhc:", res["emptyYaml"])
        self.assertIn("0 mapped locations", res["emptyStats"])

        self.assertTrue(res["popEmptyHidden"])
        self.assertEqual(res["popMarkerCount"], 2)
        self.assertEqual(res["popArcCount"], 1)
        self.assertEqual(res["popArcMarkerEnds"], ["url(#explore-map-arrow)"])
        self.assertTrue(res["hasArrowDefs"])
        self.assertIn("2 mapped locations", res["popStats"])
        self.assertIn("1 travel arcs", res["popStats"])
        self.assertIn("ILHC", res["detailsText"])
        self.assertEqual(res["ilhcSeriesActions"], 0)
        self.assertEqual(res["ilhcEditionLinks"], 3)
        self.assertIn("scale(1.35)", res["panTransformAfterZoom"])
        self.assertEqual(res["panTransformAfterFit"], "translate(0 0) scale(1)")

    def test_all_world_110m_features_render_valid_svg_paths(self):
        world_raw = WORLD_JSON.read_text(encoding="utf-8")
        res = _run_gjs(
            [CORE_JS, MAP_JS],
            f"const worldGeo = {world_raw};\n"
            + """
            const M = __global.LindyExploreMap;
            const paths = worldGeo.features.map(f => M.geoFeatureToSvgPath(f, 960, 480));
            return {
              count: paths.length,
              allNonEmpty: paths.every(p => typeof p === 'string' && p.length > 0 && p.indexOf('M') === 0),
              anyInvalidNum: paths.some(p => p.indexOf('NaN') !== -1 || p.indexOf('Infinity') !== -1)
            };
            """,
        )
        self.assertGreaterEqual(res["count"], 177)
        self.assertTrue(res["allNonEmpty"])
        self.assertFalse(res["anyInvalidNum"])


if __name__ == "__main__":
    unittest.main()
