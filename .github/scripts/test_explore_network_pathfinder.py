#!/usr/bin/env python3
"""Unit tests for Option D explore-core.js, explore-network.js, explore-pathfinder.js, and vendored d3-force."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
D3_FORCE_JS = REPO_ROOT / "assets" / "js" / "vendor" / "d3-force.min.js"
D3_FORCE_LICENSE = REPO_ROOT / "assets" / "js" / "vendor" / "d3-force.LICENSE"
CORE_JS = REPO_ROOT / "assets" / "js" / "explore-core.js"
NETWORK_JS = REPO_ROOT / "assets" / "js" / "explore-network.js"
PATHFINDER_JS = REPO_ROOT / "assets" / "js" / "explore-pathfinder.js"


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
    getBoundingClientRect() {{ return {{ left: 0, top: 0, width: 640, height: 480 }}; }}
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
    proc = subprocess.run([gjs_bin, "-c", harness], capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(f"gjs failed ({proc.returncode}):\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}")
    return json.loads(proc.stdout.strip())


SYNTHETIC_GRAPH_JS = """
const rawGraph = {
  meta: { version: 1, counts: { people: 8 } },
  nodes: [
    // LCC dancers: al_minns - frankie_manning - frida_segerdahl - remy_kouame & skye_humphries
    { id: 'person:al_minns', slug: 'al_minns', type: 'person', label: 'Al Minns', url: '/people/al_minns/', clip_count: 5, historical_figure: true, era: 'vintage', years: [1954], min_year: 1954, max_year: 1954, partner_count: 1, event_count: 0, event_series_count: 0, event_series: [], clip_types: ['performance'], lcc: true, comp_id: 0, has_timeline: false },
    { id: 'person:frankie_manning', slug: 'frankie_manning', type: 'person', label: 'Frankie Manning', url: '/people/frankie_manning/', clip_count: 20, historical_figure: true, era: 'vintage', years: [1954, 1995], min_year: 1954, max_year: 1995, partner_count: 2, event_count: 1, event_series_count: 1, event_series: ['wild_week'], clip_types: ['performance'], lcc: true, comp_id: 0, has_timeline: true },
    { id: 'person:frida_segerdahl', slug: 'frida_segerdahl', type: 'person', label: 'Frida Segerdahl', url: '/people/frida_segerdahl/', clip_count: 12, historical_figure: false, era: 'revival', years: [1995, 2012], min_year: 1995, max_year: 2012, partner_count: 3, event_count: 1, event_series_count: 1, event_series: ['ilhc'], clip_types: ['competition', 'performance'], lcc: true, comp_id: 0, has_timeline: true },
    { id: 'person:remy_kouame', slug: 'remy_kouame', type: 'person', label: 'Rémy Kouamé', url: '/people/remy_kouame/', clip_count: 18, historical_figure: false, era: 'modern', years: [2012, 2018], min_year: 2012, max_year: 2018, partner_count: 1, event_count: 2, event_series_count: 1, event_series: ['ilhc'], clip_types: ['competition'], lcc: true, comp_id: 0, has_timeline: true },
    { id: 'person:skye_humphries', slug: 'skye_humphries', type: 'person', label: 'Skye Humphries', url: '/people/skye_humphries/', clip_count: 25, historical_figure: false, era: 'modern', years: [2012, 2014], min_year: 2012, max_year: 2014, partner_count: 1, event_count: 1, event_series_count: 1, event_series: ['ilhc'], clip_types: ['competition'], lcc: true, comp_id: 0, has_timeline: true },
    // Separate component (non-LCC) connected via event_edition:ilhc_2014 to skye_humphries
    { id: 'person:claire_a', slug: 'claire_a', type: 'person', label: 'Claire A', url: '/people/claire_a/', clip_count: 4, historical_figure: false, era: 'modern', years: [2014], min_year: 2014, max_year: 2014, partner_count: 1, event_count: 2, event_series_count: 1, event_series: ['ilhc'], clip_types: ['competition'], lcc: false, comp_id: 1, has_timeline: true },
    { id: 'person:claire_b', slug: 'claire_b', type: 'person', label: 'Claire B', url: '/people/claire_b/', clip_count: 3, historical_figure: false, era: 'modern', years: [2014], min_year: 2014, max_year: 2014, partner_count: 1, event_count: 1, event_series_count: 1, event_series: ['ilhc'], clip_types: ['competition'], lcc: false, comp_id: 1, has_timeline: true },
    // Completely isolated dancer (neither partner nor event)
    { id: 'person:hermit', slug: 'hermit', type: 'person', label: 'Hermit Dancer', url: '/people/hermit/', clip_count: 1, historical_figure: true, era: 'undated', years: [], min_year: null, max_year: null, partner_count: 0, event_count: 0, event_series_count: 0, event_series: [], clip_types: ['other'], lcc: false, comp_id: -1, has_timeline: false },
    // Events
    { id: 'event_series:ilhc', slug: 'ilhc', type: 'event_series', label: 'ILHC', url: '', clip_count: 6, series: 'ilhc', years: [2012, 2014], edition_ids: ['ilhc_2012', 'ilhc_2014'], edition_count: 2 },
    { id: 'event_series:wild_week', slug: 'wild_week', type: 'event_series', label: 'Wild Week', url: '', clip_count: 1, series: 'wild_week', years: [1995], edition_ids: ['wild_week_1995'], edition_count: 1 },
    { id: 'event_edition:ilhc_2012', slug: 'ilhc_2012', type: 'event_edition', label: 'ILHC 2012', url: '/events/ilhc_2012/', clip_count: 3, series: 'ilhc', series_title: 'ILHC', year: 2012, people_count: 3 },
    { id: 'event_edition:ilhc_2014', slug: 'ilhc_2014', type: 'event_edition', label: 'ILHC 2014', url: '/events/ilhc_2014/', clip_count: 3, series: 'ilhc', series_title: 'ILHC', year: 2014, people_count: 2 },
    { id: 'event_edition:wild_week_1995', slug: 'wild_week_1995', type: 'event_edition', label: 'Wild Week 1995', url: '/events/wild_week_1995/', clip_count: 1, series: 'wild_week', series_title: 'Wild Week', year: 1995, people_count: 2 },
    // Sparse nodes
    { id: 'band:count_basie', slug: 'count_basie', type: 'band', label: 'Count Basie Orchestra', url: '/bands/count_basie/', clip_count: 1, sparse: true },
    { id: 'song:one_oclock_jump', slug: 'one_oclock_jump', type: 'song', label: "One O'Clock Jump", url: '/songs/one_oclock_jump/', clip_count: 1, sparse: true }
  ],
  edges: [
    { source: 'person:al_minns', target: 'person:frankie_manning', type: 'partner', weight: 1, clips: ['c_al_frankie'], years: [1954], event_series: [], clip_types: ['performance'] },
    { source: 'person:frankie_manning', target: 'person:frida_segerdahl', type: 'partner', weight: 1, clips: ['c_frankie_frida'], years: [1995], event_series: ['wild_week'], clip_types: ['performance'] },
    { source: 'person:frida_segerdahl', target: 'person:remy_kouame', type: 'partner', weight: 2, clips: ['c_frida_remy_1', 'c_frida_remy_2'], years: [2012], event_series: ['ilhc'], clip_types: ['competition'] },
    { source: 'person:frida_segerdahl', target: 'person:skye_humphries', type: 'partner', weight: 1, clips: ['c_frida_skye'], years: [2012], event_series: ['ilhc'], clip_types: ['competition'] },
    { source: 'person:claire_a', target: 'person:claire_b', type: 'partner', weight: 1, clips: ['c_claires'], years: [2014], event_series: ['ilhc'], clip_types: ['competition'] },
    // Event attendance
    { source: 'person:skye_humphries', target: 'event_edition:ilhc_2014', type: 'event_attendance', weight: 2, clips: ['c_skye_14_a', 'c_skye_14_b'], years: [2014], event_series: ['ilhc'], clip_types: ['competition'] },
    { source: 'person:claire_a', target: 'event_edition:ilhc_2014', type: 'event_attendance', weight: 1, clips: ['c_claires'], years: [2014], event_series: ['ilhc'], clip_types: ['competition'] },
    { source: 'person:remy_kouame', target: 'event_edition:ilhc_2014', type: 'event_attendance', weight: 1, clips: ['c_remy_14'], years: [2014], event_series: ['ilhc'], clip_types: ['competition'] },
    // Event series attendance
    { source: 'person:remy_kouame', target: 'event_series:ilhc', type: 'event_series_attendance', weight: 3, clips: ['c_frida_remy_1', 'c_frida_remy_2', 'c_remy_14'], years: [2012, 2014], event_series: ['ilhc'], clip_types: ['competition'] },
    // Sparse edges
    { source: 'person:frankie_manning', target: 'band:count_basie', type: 'band_member', weight: 1, clips: ['c_al_frankie'], years: [1954], event_series: [], clip_types: ['performance'] },
    { source: 'band:count_basie', target: 'song:one_oclock_jump', type: 'performed_song', weight: 1, clips: ['c_al_frankie'], years: [1954], event_series: [], clip_types: ['performance'] }
  ],
  clips: {
    c_al_frankie: { id: 'c_al_frankie', title: 'Al & Frankie 1954', url: '/clips/c_al_frankie/', year: 1954, clip_type: 'performance', event_series: [], event_edition: [], people: ['al_minns', 'frankie_manning'] },
    c_frankie_frida: { id: 'c_frankie_frida', title: 'Frankie & Frida 1995', url: '/clips/c_frankie_frida/', year: 1995, clip_type: 'performance', event_series: ['wild_week'], event_edition: ['wild_week_1995'], people: ['frankie_manning', 'frida_segerdahl'] },
    c_frida_remy_1: { id: 'c_frida_remy_1', title: 'Frida & Remy 1', url: '/clips/c_frida_remy_1/', year: 2012, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2012'], people: ['frida_segerdahl', 'remy_kouame'] },
    c_frida_remy_2: { id: 'c_frida_remy_2', title: 'Frida & Remy 2', url: '/clips/c_frida_remy_2/', year: 2012, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2012'], people: ['frida_segerdahl', 'remy_kouame'] },
    c_frida_skye: { id: 'c_frida_skye', title: 'Frida & Skye', url: '/clips/c_frida_skye/', year: 2012, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2012'], people: ['frida_segerdahl', 'skye_humphries'] },
    c_claires: { id: 'c_claires', title: 'Claires at ILHC 2014', url: '/clips/c_claires/', year: 2014, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2014'], people: ['claire_a', 'claire_b'] },
    c_skye_14_a: { id: 'c_skye_14_a', title: 'Skye ILHC 2014 A', url: '/clips/c_skye_14_a/', year: 2014, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2014'], people: ['skye_humphries'] },
    c_skye_14_b: { id: 'c_skye_14_b', title: 'Skye ILHC 2014 B', url: '/clips/c_skye_14_b/', year: 2014, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2014'], people: ['skye_humphries'] },
    c_remy_14: { id: 'c_remy_14', title: 'Remy ILHC 2014', url: '/clips/c_remy_14/', year: 2014, clip_type: 'competition', event_series: ['ilhc'], event_edition: ['ilhc_2014'], people: ['remy_kouame'] },
    c_hermit: { id: 'c_hermit', title: 'Hermit Undated', url: '/clips/c_hermit/', year: null, clip_type: 'other', event_series: [], event_edition: [], people: ['hermit'] }
  }
};
"""


class TestD3ForceVendored(unittest.TestCase):
    def test_d3_force_files_and_simulation_in_gjs(self):
        self.assertTrue(D3_FORCE_JS.is_file(), "Vendored d3-force.min.js missing")
        self.assertTrue(D3_FORCE_LICENSE.is_file(), "Vendored d3-force.LICENSE missing")
        res = _run_gjs(
            [D3_FORCE_JS],
            """
            const d3 = __global.d3;
            const nodes = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
            const links = [{ source: 'a', target: 'b' }, { source: 'b', target: 'c' }];
            const sim = d3.forceSimulation(nodes)
              .force('link', d3.forceLink(links).id(d => d.id).distance(40))
              .force('charge', d3.forceManyBody().strength(-60))
              .force('center', d3.forceCenter(0, 0))
              .force('collide', d3.forceCollide().radius(8))
              .stop();
            for (let i = 0; i < 30; i++) sim.tick();
            return {
              hasApi: Boolean(d3 && d3.forceSimulation && d3.forceLink && d3.forceManyBody && d3.forceCenter && d3.forceCollide),
              coordsValid: nodes.every(n => Number.isFinite(n.x) && Number.isFinite(n.y)),
              moved: nodes.some(n => n.x !== 0 || n.y !== 0)
            };
            """,
        )
        self.assertTrue(res["hasApi"])
        self.assertTrue(res["coordsValid"])
        self.assertTrue(res["moved"])


class TestExploreCoreJS(unittest.TestCase):
    def test_query_folding_era_clip_filters_and_search(self):
        res = _run_gjs(
            [CORE_JS],
            SYNTHETIC_GRAPH_JS
            + """
            const C = __global.LindyExploreCore;
            const parsed = C.parseQuery('?from=frankie_manning&q=R%C3%A9my+Kouam%C3%A9&empty=');
            const built = C.buildQuery('?from=a&keep=1', { from: 'b', empty: '', drop: null, added: 'x y' });
            const index = C.buildGraphIndex(rawGraph);
            const remyHits = C.searchPeople(index, 'remy', 5).map(p => p.slug);
            const frHits = C.searchPeople(index, 'fr', 5).map(p => p.slug);
            const vintageClipOk = C.clipMatchesFilters(rawGraph.clips.c_al_frankie, { era: 'vintage' });
            const undatedInVintage = C.clipMatchesFilters(rawGraph.clips.c_hermit, { era: 'vintage' });
            const undatedInAll = C.clipMatchesFilters(rawGraph.clips.c_hermit, { era: 'all' });
            const ilhcCompOk = C.clipMatchesFilters(rawGraph.clips.c_frida_remy_1, { era: 'modern', series: 'ilhc', clipType: 'competition' });
            return {
              parsed,
              built,
              escaped: C.escapeHtml('<a href="x">&\\''),
              folded: C.foldText('Rémy Kouamé'),
              eras: [C.classifyEra(1989), C.classifyEra(1990), C.classifyEra(2009), C.classifyEra(2010), C.classifyEra(null), C.classifyEra(false)],
              vintageClipOk,
              undatedInVintage,
              undatedInAll,
              ilhcCompOk,
              remyHits,
              frHits,
              rawGraphNodeCountUnmutated: rawGraph.nodes.length,
              rawEdgeSourceString: typeof rawGraph.edges[0].source === 'string'
            };
            """,
        )
        self.assertEqual(res["parsed"], {"from": "frankie_manning", "q": "Rémy Kouamé"})
        self.assertIn("keep=1", res["built"])
        self.assertIn("from=b", res["built"])
        self.assertIn("added=x%20y", res["built"])
        self.assertNotIn("empty", res["built"])
        self.assertEqual(res["escaped"], "&lt;a href=&quot;x&quot;&gt;&amp;&#39;")
        self.assertEqual(res["folded"], "remy kouame")
        self.assertEqual(res["eras"], ["vintage", "revival", "revival", "modern", "undated", "undated"])
        self.assertTrue(res["vintageClipOk"])
        self.assertFalse(res["undatedInVintage"])
        self.assertTrue(res["undatedInAll"])
        self.assertTrue(res["ilhcCompOk"])
        self.assertEqual(res["remyHits"], ["remy_kouame"])
        # 'frankie_manning' has historical_figure: true and higher clip_count than 'frida_segerdahl'
        self.assertEqual(res["frHits"], ["frankie_manning", "frida_segerdahl"])
        self.assertTrue(res["rawEdgeSourceString"])


class TestExploreNetworkJS(unittest.TestCase):
    def test_subgraph_filters_ego_path_injection_and_coordinates(self):
        res = _run_gjs(
            [CORE_JS, NETWORK_JS],
            SYNTHETIC_GRAPH_JS
            + """
            const C = __global.LindyExploreCore;
            const N = __global.LindyExploreNetwork;
            const index = C.buildGraphIndex(rawGraph);

            const lccDefault = N.computeNetworkSubgraph(index, {});
            const withClusters = N.computeNetworkSubgraph(index, { showClusters: true });
            const withSeries = N.computeNetworkSubgraph(index, { showSeriesNodes: true });
            const withSparse = N.computeNetworkSubgraph(index, { showSparseNodes: true });
            const histOnly = N.computeNetworkSubgraph(index, { historicalOnly: true, showClusters: true });
            const modernIlhc = N.computeNetworkSubgraph(index, { era: 'modern', series: 'ilhc', clipType: 'competition' });
            const minWeight2 = N.computeNetworkSubgraph(index, { minWeight: 2 });
            const ego1 = N.computeNetworkSubgraph(index, { focusSlug: 'frankie_manning', hops: 1 });
            const ego2 = N.computeNetworkSubgraph(index, { focusSlug: 'frankie_manning', hops: 2 });

            // Event path bridging skye_humphries -> claire_a across disconnected clusters via ilhc_2014
            // even when showSeriesNodes=false, showClusters=false, and era='vintage' filter would exclude them
            const eventBridge = N.computeNetworkSubgraph(index, {
              showSeriesNodes: false,
              showClusters: false,
              era: 'vintage',
              pathTokens: ['person:skye_humphries', 'person:claire_a'],
              mode: 'event'
            });

            // Explicit typed tokens path
            const explicitEventBridge = N.computeNetworkSubgraph(index, {
              showSeriesNodes: false,
              showClusters: false,
              pathTokens: ['person:skye_humphries', 'event_edition:ilhc_2014', 'person:claire_a'],
              mode: 'event'
            });

            const tf = { x: 100, y: 50, k: 2 };
            const wPt = N.screenToWorld(tf, 140, 90);
            const sPt = N.worldToScreen(tf, wPt.x, wPt.y);
            const simNodes = [
              { id: 'a', x: 10, y: 10, radius: 6 },
              { id: 'b', x: 50, y: 50, radius: 6 }
            ];
            const hitA = N.hitTestNode(simNodes, 15, 10, 4);
            const hitMiss = N.hitTestNode(simNodes, 30, 30, 4);

            return {
              lccNodes: lccDefault.nodes.map(n => n.slug),
              lccEdges: lccDefault.edges.length,
              clusterNodes: withClusters.nodes.map(n => n.slug),
              seriesNodeIds: withSeries.nodes.filter(n => n.type === 'event_series').map(n => n.slug),
              sparseNodeIds: withSparse.nodes.filter(n => n.type === 'band' || n.type === 'song').map(n => n.slug),
              histNodes: histOnly.nodes.map(n => n.slug),
              modernIlhcNodes: modernIlhc.nodes.map(n => n.slug),
              modernIlhcEdges: modernIlhc.edges.length,
              minWeight2Edges: minWeight2.edges.map(e => e.source + '-' + e.target),
              ego1Nodes: ego1.nodes.map(n => n.slug),
              ego2Nodes: ego2.nodes.map(n => n.slug),
              eventBridgeNodes: eventBridge.nodes.map(n => n.id),
              eventBridgeEdges: eventBridge.edges.map(e => e.type + ':' + e.source + '->' + e.target),
              eventBridgeHighlightNodes: eventBridge.highlightedPathNodeIds,
              eventBridgeHighlightEdges: eventBridge.highlightedPathEdgeKeys,
              explicitBridgeHighlightNodes: explicitEventBridge.highlightedPathNodeIds,
              wPt, sPt,
              hitAId: hitA ? hitA.id : null,
              hitMiss
            };
            """,
        )
        self.assertEqual(sorted(res["lccNodes"]), ["al_minns", "frankie_manning", "frida_segerdahl", "remy_kouame", "skye_humphries"])
        self.assertEqual(res["lccEdges"], 4)
        self.assertIn("claire_a", res["clusterNodes"])
        self.assertIn("claire_b", res["clusterNodes"])
        self.assertNotIn("hermit", res["clusterNodes"])
        self.assertEqual(sorted(res["seriesNodeIds"]), ["ilhc"])
        self.assertEqual(sorted(res["sparseNodeIds"]), ["count_basie", "one_oclock_jump"])
        self.assertEqual(sorted(res["histNodes"]), ["al_minns", "frankie_manning", "hermit"])
        self.assertEqual(sorted(res["modernIlhcNodes"]), ["frida_segerdahl", "remy_kouame", "skye_humphries"])
        self.assertEqual(res["modernIlhcEdges"], 2)
        self.assertEqual(res["minWeight2Edges"], ["person:frida_segerdahl-person:remy_kouame"])
        self.assertEqual(sorted(res["ego1Nodes"]), ["al_minns", "frankie_manning", "frida_segerdahl"])
        self.assertEqual(sorted(res["ego2Nodes"]), ["al_minns", "frankie_manning", "frida_segerdahl", "remy_kouame", "skye_humphries"])

        # Event bridge injected regardless of showSeriesNodes=false and vintage filter
        self.assertIn("event_edition:ilhc_2014", res["eventBridgeNodes"])
        self.assertIn("person:claire_a", res["eventBridgeNodes"])
        self.assertIn("person:skye_humphries", res["eventBridgeNodes"])
        self.assertIn("event_attendance:person:skye_humphries->event_edition:ilhc_2014", res["eventBridgeEdges"])
        self.assertIn("event_attendance:person:claire_a->event_edition:ilhc_2014", res["eventBridgeEdges"])
        self.assertIn("event_edition:ilhc_2014", res["eventBridgeHighlightNodes"])
        self.assertEqual(len(res["eventBridgeHighlightEdges"]), 2)
        self.assertEqual(res["explicitBridgeHighlightNodes"], ["person:skye_humphries", "event_edition:ilhc_2014", "person:claire_a"])

        self.assertEqual(res["wPt"], {"x": 20, "y": 20})
        self.assertEqual(res["sPt"], {"x": 140, "y": 90})
        self.assertEqual(res["hitAId"], "a")
        self.assertIsNone(res["hitMiss"])

    def test_network_ui_controller_in_gjs(self):
        res = _run_gjs(
            [D3_FORCE_JS, CORE_JS, NETWORK_JS],
            SYNTHETIC_GRAPH_JS
            + """
            const C = __global.LindyExploreCore;
            const N = __global.LindyExploreNetwork;
            const index = C.buildGraphIndex(rawGraph);

            const statusEl = makeEl('div', { 'data-explore-status': '' });
            const searchIn = makeEl('input', { 'data-net-search': '' });
            const searchList = makeEl('div', { 'data-net-search-list': '', hidden: '' });
            const seriesSel = makeEl('select', { 'data-net-series': '' });
            const eraSel = makeEl('select', { 'data-net-era': '' });
            const typeSel = makeEl('select', { 'data-net-clip-type': '' });
            const minIn = makeEl('input', { 'data-net-min-weight': '', value: '1' });
            const minVal = makeEl('span', { 'data-net-min-weight-val': '' });
            const histChk = makeEl('input', { 'data-net-hist-only': '' });
            const clustersChk = makeEl('input', { 'data-net-show-clusters': '' });
            const seriesChk = makeEl('input', { 'data-net-show-series': '' });
            const sparseChk = makeEl('input', { 'data-net-show-sparse': '' });
            const hop1 = makeEl('button', { 'data-net-hops': '1' });
            const hop2 = makeEl('button', { 'data-net-hops': '2' });
            const resetBtn = makeEl('button', { 'data-net-reset': '' });
            const canvas = makeEl('canvas', { 'data-net-canvas': '' });
            const tooltip = makeEl('div', { 'data-net-tooltip': '', hidden: '' });
            const stage = makeEl('div', { 'data-net-stage': '' }, [canvas, tooltip]);
            const statsEl = makeEl('div', { 'data-net-stats': '' });
            const inspectorEl = makeEl('aside', { 'data-net-inspector': '' });
            const netRoot = makeEl('section', { 'data-explore-network': '' }, [
              statusEl, searchIn, searchList, seriesSel, eraSel, typeSel, minIn, minVal,
              histChk, clustersChk, seriesChk, sparseChk, hop1, hop2, resetBtn, stage, statsEl, inspectorEl
            ]);
            const mockWin = {
              d3: __global.d3,
              location: { pathname: '/explore/network/', search: '?focus=frankie_manning&hops=1', hash: '' },
              history: { replaceState(_a, _b, u) { const qi = u.indexOf('?'); mockWin.location.search = qi === -1 ? '' : u.slice(qi); } },
              LindyExploreConfig: { baseUrl: '/' }
            };
            const mockDoc = {
              createElement: t => makeEl(t, {}, []),
              querySelector: s => s === '[data-explore-network]' ? netRoot : netRoot.querySelector(s),
              querySelectorAll: s => netRoot.querySelectorAll(s)
            };

            const ui = N.initExploreNetwork({ document: mockDoc, window: mockWin, index });
            const focusStats = statsEl.textContent;
            const inspTitle = inspectorEl.querySelector('.explore-inspector__title');
            const inspText = inspTitle ? (inspTitle.textContent || allDesc(inspTitle).map(c => c.textContent).join('')) : '';
            const smallBtns = inspectorEl.querySelectorAll('.explore-btn--small').length;
            const smBtns = inspectorEl.querySelectorAll('.explore-btn--sm').length;
            const inspSubtitles = allDesc(inspectorEl).filter(e => e.tagName === 'H4' && e.classList.contains('explore-inspector__subtitle')).length;
            const inspItems = allDesc(inspectorEl).filter(e => e.tagName === 'LI' && e.classList.contains('explore-inspector__item')).length;

            resetBtn.click();
            const resetStats = statsEl.textContent;

            clustersChk.checked = true;
            clustersChk.dispatch('change');
            const clusterStats = statsEl.textContent;

            return { focusStats, inspText, smallBtns, smBtns, inspSubtitles, inspItems, resetStats, clusterStats, stateAfterCluster: ui.getState() };
            """,
        )
        self.assertIn("3 nodes (3 dancers)", res["focusStats"])
        self.assertIn("Frankie Manning", res["inspText"])
        self.assertEqual(res["smallBtns"], 4)
        self.assertEqual(res["smBtns"], 0)
        self.assertEqual(res["inspSubtitles"], 2)
        self.assertGreaterEqual(res["inspItems"], 2)
        self.assertIn("5 nodes (5 dancers)", res["resetStats"])
        self.assertIn("7 nodes (7 dancers)", res["clusterStats"])
        self.assertTrue(res["stateAfterCluster"]["showClusters"])

    def test_empty_clips_band_member_sparse_edges_and_badge_and_pointerleave(self):
        res = _run_gjs(
            [D3_FORCE_JS, CORE_JS, NETWORK_JS],
            SYNTHETIC_GRAPH_JS
            + """
            const C = __global.LindyExploreCore;
            const N = __global.LindyExploreNetwork;

            const sparseRaw = JSON.parse(JSON.stringify(rawGraph));
            sparseRaw.nodes.push(
              { id: 'band:amanda_lee', slug: 'amanda_lee', type: 'band', label: 'Amanda Lee', url: '/bands/amanda_lee/', clip_count: 0, sparse: true },
              { id: 'band:charlie_barnet', slug: 'charlie_barnet', type: 'band', label: 'Charlie Barnet', url: '/bands/charlie_barnet/', clip_count: 0, sparse: true }
            );
            sparseRaw.edges.push(
              { source: 'person:frankie_manning', target: 'band:amanda_lee', type: 'band_member', weight: 1, clips: [], years: [], event_series: [], clip_types: [] },
              { source: 'person:frida_segerdahl', target: 'band:charlie_barnet', type: 'band_member', weight: 1, clips: [], years: [], event_series: [], clip_types: [] }
            );
            const index = C.buildGraphIndex(sparseRaw);

            const unfiltered = N.computeNetworkSubgraph(index, { showSparseNodes: true });
            const egoUnfiltered = N.computeNetworkSubgraph(index, { focusSlug: 'frankie_manning', hops: 1, showSparseNodes: true });
            const filteredByClipType = N.computeNetworkSubgraph(index, { showSparseNodes: true, clipType: 'competition' });
            const egoFilteredByClipType = N.computeNetworkSubgraph(index, { focusSlug: 'frankie_manning', hops: 1, showSparseNodes: true, clipType: 'competition' });

            // Also verify event_series badge hyphenation & pointerleave alphaTarget(0)
            const statusEl = makeEl('div', { 'data-explore-status': '' });
            const canvas = makeEl('canvas', { 'data-net-canvas': '' });
            const tooltip = makeEl('div', { 'data-net-tooltip': '', hidden: '' });
            const stage = makeEl('div', { 'data-net-stage': '' }, [canvas, tooltip]);
            const inspectorEl = makeEl('aside', { 'data-net-inspector': '' });
            const netRoot = makeEl('section', { 'data-explore-network': '' }, [statusEl, stage, inspectorEl]);

            const alphaCalls = [];
            let simNodesRef = [];
            const mockD3 = {
              forceSimulation(nodes) {
                simNodesRef = nodes;
                const s = {
                  force() { return s; },
                  stop() { return s; },
                  tick() { return s; },
                  on() { return s; },
                  alpha() { return s; },
                  restart() { return s; },
                  alphaTarget(v) { alphaCalls.push(v); return s; }
                };
                return s;
              },
              forceLink() { const f = () => f; f.id = () => f; f.distance = () => f; return f; },
              forceManyBody() { const f = () => f; f.strength = () => f; return f; },
              forceCenter() { return () => {}; },
              forceCollide() { const f = () => f; f.radius = () => f; return f; }
            };

            const mockWin = {
              d3: mockD3,
              location: { pathname: '/explore/network/', search: '?path=event_series:ilhc&series_nodes=1', hash: '' },
              history: { replaceState() {} },
              LindyExploreConfig: { baseUrl: '/' }
            };
            const mockDoc = {
              createElement: t => makeEl(t, {}, []),
              querySelector: s => s === '[data-explore-network]' ? netRoot : netRoot.querySelector(s),
              querySelectorAll: s => netRoot.querySelectorAll(s)
            };

            N.initExploreNetwork({ document: mockDoc, window: mockWin, index });
            // Simulate clicking canvas on first simNode, then dragging off canvas (pointerleave)
            const targetNode = simNodesRef[0];
            // Default fit transform maps world (targetNode.x, targetNode.y) to some screen point; compute exact screen coords:
            // Or click with pointerdown directly after testing hit by checking canvas click or using world=screen when k=1,
            // Easier: set simNodesRef[0] coords to match transform via hitTestNode, or compute from stage center?
            // Actually, fitViewToNodes ran on initial build; let's dispatch pointerdown at the screen coords of targetNode
            // by using worldToScreen? Instead, reset transform with wheel/pan? No, let's check all nodes in a tiny loop or compute bbox:
            let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
            simNodesRef.forEach(n => {
              if (n.x < minX) minX = n.x;
              if (n.x > maxX) maxX = n.x;
              if (n.y < minY) minY = n.y;
              if (n.y > maxY) maxY = n.y;
            });
            const k = Math.max(0.2, Math.min(2.2, Math.min(640 / Math.max(60, maxX - minX + 60), 480 / Math.max(60, maxY - minY + 60)) * 0.88));
            const tx = 320 - ((minX + maxX) / 2) * k;
            const ty = 240 - ((minY + maxY) / 2) * k;
            const sx = targetNode.x * k + tx;
            const sy = targetNode.y * k + ty;

            canvas.dispatch('pointerdown', { clientX: sx, clientY: sy });
            canvas.dispatch('pointerleave', {});
            // Click node to select & inspect event_series node if present
            const esNode = simNodesRef.find(n => n.type === 'event_series');
            let hasEventSeriesBadge = false;
            let hasSmallMapBtn = false;
            if (esNode) {
              const esx = esNode.x * k + tx;
              const esy = esNode.y * k + ty;
              canvas.dispatch('pointerdown', { clientX: esx, clientY: esy });
              canvas.dispatch('pointerup', { clientX: esx, clientY: esy });
              hasEventSeriesBadge = Boolean(inspectorEl.querySelector('.explore-badge--event-series'));
              hasSmallMapBtn = Boolean(inspectorEl.querySelector('.explore-btn--small'));
              // Also verify map link appears when mapPublished is enabled
              mockWin.LindyExploreConfig.mapPublished = true;
              canvas.dispatch('pointerdown', { clientX: esx, clientY: esy });
              canvas.dispatch('pointerup', { clientX: esx, clientY: esy });
              var hasSmallMapBtnWhenPublished = Boolean(inspectorEl.querySelector('.explore-btn--small'));
            }

            return {
              unfilteredBands: unfiltered.nodes.filter(n => n.type === 'band').map(n => n.slug),
              unfilteredBandEdges: unfiltered.edges.filter(e => e.type === 'band_member').map(e => e.target),
              egoUnfilteredBands: egoUnfiltered.nodes.filter(n => n.type === 'band').map(n => n.slug),
              filteredBands: filteredByClipType.nodes.filter(n => n.type === 'band').map(n => n.slug),
              egoFilteredBands: egoFilteredByClipType.nodes.filter(n => n.type === 'band').map(n => n.slug),
              alphaCalls,
              dragCleared: targetNode.fx === null && targetNode.fy === null,
              hasEventSeriesBadge,
              hasSmallMapBtn,
              hasSmallMapBtnWhenPublished: Boolean(hasSmallMapBtnWhenPublished)
            };
            """,
        )
        self.assertEqual(sorted(res["unfilteredBands"]), ["amanda_lee", "charlie_barnet", "count_basie"])
        self.assertEqual(sorted(res["unfilteredBandEdges"]), ["band:amanda_lee", "band:charlie_barnet", "band:count_basie"])
        self.assertEqual(sorted(res["egoUnfilteredBands"]), ["amanda_lee", "count_basie"])
        self.assertEqual(res["filteredBands"], [])
        self.assertEqual(res["egoFilteredBands"], [])
        self.assertEqual(res["alphaCalls"], [0.2, 0, 0.2, 0, 0.2, 0])
        self.assertTrue(res["dragCleared"])
        self.assertTrue(res["hasEventSeriesBadge"])
        self.assertFalse(res["hasSmallMapBtn"])
        self.assertTrue(res["hasSmallMapBtnWhenPublished"])


class TestExplorePathfinderJS(unittest.TestCase):
    def test_paths_fallback_tiebreak_urls_and_ui_controller(self):
        res = _run_gjs(
            [CORE_JS, PATHFINDER_JS],
            SYNTHETIC_GRAPH_JS
            + """
            const C = __global.LindyExploreCore;
            const P = __global.LindyExplorePathfinder;
            const index = C.buildGraphIndex(rawGraph);

            const selfPath = P.findConnectionPath(index, 'frankie_manning', 'frankie_manning', 'partner');
            const twoHop = P.findConnectionPath(index, 'frankie_manning', 'remy_kouame', 'partner');
            const threeHop = P.findConnectionPath(index, 'al_minns', 'skye_humphries', 'partner');
            const partnerDisconn = P.findConnectionPath(index, 'al_minns', 'claire_a', 'partner');
            const eventBridge = P.findConnectionPath(index, 'skye_humphries', 'claire_a', 'event');
            const totallyDisconn = P.findConnectionPath(index, 'al_minns', 'hermit', 'partner');

            // Tie-breaking test graph for event mode:
            // Two shared event editions between u and v:
            // - ed_weak: year 2010, minWeight 1 (1 + 2 = 3)
            // - ed_strong_late: year 2018, minWeight 2 (2 + 2 = 4)
            // - ed_strong_early_b: year 2015, minWeight 2 (2 + 2 = 4)
            // - ed_strong_early_a: year 2015, minWeight 2 (2 + 2 = 4) -> should win by lexicographical slug!
            const tieRaw = {
              nodes: [
                { id: 'person:u', slug: 'u', type: 'person', label: 'U' },
                { id: 'person:v', slug: 'v', type: 'person', label: 'V' },
                { id: 'event_edition:ed_weak', slug: 'ed_weak', type: 'event_edition', label: 'Weak', year: 2010 },
                { id: 'event_edition:ed_strong_late', slug: 'ed_strong_late', type: 'event_edition', label: 'Strong Late', year: 2018 },
                { id: 'event_edition:ed_strong_early_b', slug: 'ed_strong_early_b', type: 'event_edition', label: 'Strong B', year: 2015 },
                { id: 'event_edition:ed_strong_early_a', slug: 'ed_strong_early_a', type: 'event_edition', label: 'Strong A', year: 2015 }
              ],
              edges: [
                { source: 'person:u', target: 'event_edition:ed_weak', type: 'event_attendance', weight: 1, clips: ['c1'] },
                { source: 'person:v', target: 'event_edition:ed_weak', type: 'event_attendance', weight: 2, clips: ['c2', 'c3'] },
                { source: 'person:u', target: 'event_edition:ed_strong_late', type: 'event_attendance', weight: 2, clips: ['c4', 'c5'] },
                { source: 'person:v', target: 'event_edition:ed_strong_late', type: 'event_attendance', weight: 2, clips: ['c6', 'c7'] },
                { source: 'person:u', target: 'event_edition:ed_strong_early_b', type: 'event_attendance', weight: 2, clips: ['c8', 'c9'] },
                { source: 'person:v', target: 'event_edition:ed_strong_early_b', type: 'event_attendance', weight: 2, clips: ['c10', 'c11'] },
                { source: 'person:u', target: 'event_edition:ed_strong_early_a', type: 'event_attendance', weight: 2, clips: ['c12', 'c13'] },
                { source: 'person:v', target: 'event_edition:ed_strong_early_a', type: 'event_attendance', weight: 2, clips: ['c14', 'c15'] }
              ],
              clips: {}
            };
            const tieIndex = C.buildGraphIndex(tieRaw);
            const tiePath = P.findConnectionPath(tieIndex, 'u', 'v', 'event');

            const partnerUrl = P.buildNetworkPathUrl('/base/', twoHop);
            const eventUrl = P.buildNetworkPathUrl('/', eventBridge);

            // Mock DOM UI test
            const statusEl = makeEl('div', { 'data-explore-status': '' });
            const fromInput = makeEl('input', { 'data-pf-from-input': '' });
            const fromList = makeEl('div', { 'data-pf-from-list': '', hidden: '' });
            const toInput = makeEl('input', { 'data-pf-to-input': '' });
            const toList = makeEl('div', { 'data-pf-to-list': '', hidden: '' });
            const swapBtn = makeEl('button', { 'data-pf-swap': '' });
            const modeP = makeEl('button', { 'data-pf-mode': 'partner' });
            const modeE = makeEl('button', { 'data-pf-mode': 'event' });
            const submitBtn = makeEl('button', { 'data-pf-submit': '' });
            const exDisconn = makeEl('button', { 'data-pf-example-from': 'skye_humphries', 'data-pf-example-to': 'claire_a' });
            const resultsEl = makeEl('div', { 'data-pf-results': '' });
            const pfRoot = makeEl('section', { 'data-explore-pathfinder': '' }, [
              statusEl, fromInput, fromList, toInput, toList, swapBtn, modeP, modeE, submitBtn, exDisconn, resultsEl
            ]);
            const mockWin = {
              location: { pathname: '/explore/pathfinder/', search: '', hash: '' },
              history: { replaceState(_a, _b, u) { const qi = u.indexOf('?'); mockWin.location.search = qi === -1 ? '' : u.slice(qi); } },
              LindyExploreConfig: { baseUrl: '/' }
            };
            const mockDoc = {
              createElement: t => makeEl(t, {}, []),
              querySelector: s => s === '[data-explore-pathfinder]' ? pfRoot : pfRoot.querySelector(s),
              querySelectorAll: s => pfRoot.querySelectorAll(s)
            };
            const ui = P.initExplorePathfinder({ document: mockDoc, window: mockWin, index });
            exDisconn.click();
            const fallbackBtn = resultsEl.querySelector('[data-pf-fallback-event]');
            const sawFallbackBtn = Boolean(fallbackBtn);
            fallbackBtn.click();
            const netLink = resultsEl.querySelector('[data-pf-network-link]');
            const netLinkHref = netLink ? netLink.getAttribute('href') : null;
            const hasHyphenEditionBadge = Boolean(resultsEl.querySelector('.explore-badge--event-edition'));
            const hasUnderscoreEditionBadge = Boolean(resultsEl.querySelector('.explore-badge--event_edition'));

            return {
              selfPath,
              twoHopSlugs: twoHop.pathPersonSlugs,
              twoHopHops: twoHop.hops,
              threeHopSlugs: threeHop.pathPersonSlugs,
              threeHopHops: threeHop.hops,
              partnerDisconn,
              eventBridgeHops: eventBridge.hops,
              eventBridgeNodeIds: eventBridge.pathNodeIds,
              eventBridgeVia: eventBridge.steps[0].viaId,
              eventBridgeProofCount: eventBridge.steps[0].proofClips.length,
              totallyDisconn,
              tieWinner: tiePath.steps[0].viaId,
              partnerUrl,
              eventUrl,
              sawFallbackBtn,
              uiModeAfterFallback: ui.getState().mode,
              netLinkHref,
              hasHyphenEditionBadge,
              hasUnderscoreEditionBadge
            };
            """,
        )
        self.assertTrue(res["selfPath"]["found"])
        self.assertEqual(res["selfPath"]["hops"], 0)
        self.assertEqual(res["twoHopHops"], 2)
        self.assertEqual(res["twoHopSlugs"], ["frankie_manning", "frida_segerdahl", "remy_kouame"])
        self.assertEqual(res["threeHopHops"], 3)
        self.assertEqual(res["threeHopSlugs"], ["al_minns", "frankie_manning", "frida_segerdahl", "skye_humphries"])

        self.assertFalse(res["partnerDisconn"]["found"])
        self.assertTrue(res["partnerDisconn"]["needsEventFallback"])
        self.assertTrue(res["partnerDisconn"]["eventFallbackAvailable"])

        self.assertEqual(res["eventBridgeHops"], 1)
        self.assertEqual(res["eventBridgeNodeIds"], ["person:skye_humphries", "event_edition:ilhc_2014", "person:claire_a"])
        self.assertEqual(res["eventBridgeVia"], "ilhc_2014")
        self.assertEqual(res["eventBridgeProofCount"], 3)

        self.assertFalse(res["totallyDisconn"]["found"])
        self.assertTrue(res["totallyDisconn"]["needsEventFallback"])
        self.assertFalse(res["totallyDisconn"]["eventFallbackAvailable"])

        self.assertEqual(res["tieWinner"], "ed_strong_early_a")
        self.assertEqual(res["partnerUrl"], "/base/explore/network/?path=frankie_manning,frida_segerdahl,remy_kouame&mode=partner")
        self.assertEqual(res["eventUrl"], "/explore/network/?path=person:skye_humphries,event_edition:ilhc_2014,person:claire_a&mode=event")

        self.assertTrue(res["sawFallbackBtn"])
        self.assertEqual(res["uiModeAfterFallback"], "event")
        self.assertEqual(res["netLinkHref"], "/explore/network/?path=person:skye_humphries,event_edition:ilhc_2014,person:claire_a&mode=event")
        self.assertTrue(res["hasHyphenEditionBadge"])
        self.assertFalse(res["hasUnderscoreEditionBadge"])


if __name__ == "__main__":
    unittest.main()
