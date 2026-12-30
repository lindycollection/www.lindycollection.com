#!/usr/bin/env python3
"""Unit tests for per-dancer timeline precomputation, event/type filter chips, and unified cross-highlighting JS."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import precompute_data  # noqa: E402

TIMELINE_JS = REPO_ROOT / "assets" / "js" / "person-timeline.js"
TIMELINE_INC = REPO_ROOT / "_includes" / "person_timeline.html"
EVENTS_INC = REPO_ROOT / "_includes" / "person_events_xref.html"
PARTNERS_INC = REPO_ROOT / "_includes" / "person_partners_xref.html"
ENTITY_XREF_INC = REPO_ROOT / "_includes" / "entity_clip_filter_xref.html"
POST_LAYOUT = REPO_ROOT / "_layouts" / "post.html"


def _run_timeline_js(test_js: str) -> dict:
    src = TIMELINE_JS.read_text(encoding="utf-8")
    harness = f"""
function makeEl(tag, attrs, children) {{
  const map = Object.assign({{}}, attrs || {{}});
  const cls = new Set((map.class || '').split(/\\s+/).filter(Boolean));
  const listeners = {{}};
  const el = {{
    tagName: String(tag || 'div').toUpperCase(),
    hidden: Object.prototype.hasOwnProperty.call(map, 'hidden'),
    style: {{ display: '' }},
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
    dispatch(t) {{
      (listeners[t] || []).forEach(fn => fn.call(el, {{ target: el }}));
    }},
    click() {{ el.dispatch('click'); }},
    querySelectorAll(sel) {{ return query(el, sel); }},
    querySelector(sel) {{ return query(el, sel)[0] || null; }},
    getBoundingClientRect() {{ return {{ left: 0, top: 0, width: 600, height: 300 }}; }}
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
  {src}
  const initFn = __global.__lcInitPersonTimeline;
  {test_js}
}})();
"""
    node_bin = shutil.which("node") or shutil.which("nodejs")
    gjs_bin = shutil.which("gjs")
    if node_bin:
        proc = subprocess.run([node_bin, "-e", harness + "\nconsole.log(JSON.stringify(out));"], capture_output=True, text=True, check=True)
        return json.loads(proc.stdout.strip())
    if gjs_bin:
        proc = subprocess.run([gjs_bin, "-c", harness + "\nprint(JSON.stringify(out));"], capture_output=True, text=True, check=True)
        return json.loads(proc.stdout.strip())
    raise unittest.SkipTest("Neither node nor gjs runtime available")


class TestPersonTimelinePrecompute(unittest.TestCase):
    def test_synthetic_event_years_threshold_gaps_solo_and_segments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_people").mkdir()
            (root / "_events").mkdir()
            (root / "_clips").mkdir()

            (root / "_people" / "alice.md").write_text("---\ntitle: Alice\n---\n", encoding="utf-8")
            (root / "_people" / "bob.md").write_text("---\ntitle: Bob\n---\n", encoding="utf-8")
            (root / "_people" / "carol.md").write_text("---\ntitle: Carol\n---\n", encoding="utf-8")
            (root / "_people" / "single_stub.md").write_text("---\ntitle: Single Stub\n---\n", encoding="utf-8")

            (root / "_events" / "ilhc_2010.md").write_text(
                "---\ntitle: ILHC 2010\ncrossref: event\ncrossref_id: ilhc_2010\n---\n", encoding="utf-8"
            )
            (root / "_events" / "ilhc_2014.md").write_text(
                "---\ntitle: ILHC 2014\ncrossref: event\ncrossref_id: ilhc_2014\n---\n", encoding="utf-8"
            )
            (root / "_events" / "frankie_95.md").write_text(
                "---\ntitle: Frankie 95\ncrossref: event\ncrossref_id: frankie_95\n---\n", encoding="utf-8"
            )
            (root / "_events" / "frankie_100.md").write_text(
                "---\ntitle: Frankie 100\ncrossref: event\ncrossref_id: frankie_100\n---\n", encoding="utf-8"
            )

            # Clip 1: event year 2010 despite 2018 upload_date
            (root / "_clips" / "c_ilhc_10.md").write_text(
                "---\ntitle: ILHC Finals\nevent: ilhc_2010\nupload_date: '2018-08-01'\nclip_type: competition\npeople: [alice, bob]\n---\n",
                encoding="utf-8",
            )
            # Clip 2: event year 2014 (gap of 3 years: 2011, 2012, 2013), solo for alice
            (root / "_clips" / "c_ilhc_14.md").write_text(
                "---\ntitle: ILHC Solo\nevent: ilhc_2014\nclip_type: performance\npeople: [alice]\n---\n",
                encoding="utf-8",
            )
            # Clip 3: frankie_95 milestone -> 2009
            (root / "_clips" / "c_f95.md").write_text(
                "---\ntitle: Birthday Jam\nevent: frankie_95\npeople: [alice, bob]\n---\n",
                encoding="utf-8",
            )
            # Clip 4: frankie_100 milestone -> 2014
            (root / "_clips" / "c_f100.md").write_text(
                "---\ntitle: Centennial Tribute\nevent: frankie_100\nclip_type: performance\npeople: [alice, single_stub]\n---\n",
                encoding="utf-8",
            )
            # Clip 5: NO event, NO year in title/slug, only YouTube upload_date 2021 -> MUST be undated
            (root / "_clips" / "c_archival_undated.md").write_text(
                "---\ntitle: Archival Practice Tape\nupload_date: '2021-05-01'\npeople: [alice]\n---\n",
                encoding="utf-8",
            )
            # Clip 6: year in slug (venice_beach_1938 style)
            (root / "_clips" / "alice_berlin_1998.md").write_text(
                "---\ntitle: Berlin Clip\nupload_date: '2019-01-01'\npeople: [alice]\n---\n",
                encoding="utf-8",
            )
            # Clip 7: disjoint segments -> bob and carol must NOT become partners
            (root / "_clips" / "c_disjoint.md").write_text(
                "---\ntitle: Jam\nevent: ilhc_2014\nsegments:\n"
                "  - id: s1\n    start_time: '0:10'\n    end_time: '0:30'\n    people: [alice, bob]\n"
                "  - id: s2\n    start_time: '0:30'\n    end_time: '0:50'\n    people: [carol]\n---\n",
                encoding="utf-8",
            )

            arc = precompute_data._load_archive(root)
            pp = precompute_data.generate_person_partners(root, archive=arc, out_dir=root / "_data")
            ent = precompute_data.generate_entity_index(root, archive=arc, out_dir=root / "_data")
            tl = precompute_data.generate_person_timelines(
                root, archive=arc, entity_index=ent, person_partners=pp, out_dir=root / "_data"
            )

            # Single-clip stub must NOT get a timeline, but MUST get events_xref
            self.assertNotIn("single_stub", tl)
            self.assertEqual([e["id"] for e in ent["people/single_stub"]["events_xref"]], ["frankie_100"])
            self.assertEqual(ent["people/single_stub"]["events_xref"][0]["year"], 2014)

            # Carol has only 1 clip -> omitted from timeline
            self.assertNotIn("carol", tl)

            # Alice timeline checks
            a_tl = tl["alice"]
            self.assertEqual([c["year"] for c in a_tl["columns"]], [1998, 2009, 2010, 2014])
            # 2021 upload_date must NEVER appear!
            self.assertNotIn(2021, [c["year"] for c in a_tl["columns"]])
            self.assertTrue(a_tl["has_undated"])
            self.assertEqual(a_tl["undated_clips"], ["c_archival_undated"])
            self.assertEqual(a_tl["clips"]["c_archival_undated"]["y"], "undated")
            self.assertEqual(a_tl["clips"]["c_ilhc_10"]["y"], "2010")
            self.assertEqual(a_tl["clips"]["c_f95"]["y"], "2009")
            self.assertEqual(a_tl["clips"]["c_f100"]["y"], "2014")
            self.assertEqual(a_tl["clips"]["alice_berlin_1998"]["y"], "1998")

            # Gap metadata
            col_by_yr = {c["year"]: c for c in a_tl["columns"]}
            self.assertFalse(col_by_yr[1998]["gap_before"])
            self.assertTrue(col_by_yr[2009]["gap_before"])
            self.assertEqual(col_by_yr[2009]["gap_years"], 10)
            self.assertFalse(col_by_yr[2010]["gap_before"])
            self.assertTrue(col_by_yr[2014]["gap_before"])
            self.assertEqual(col_by_yr[2014]["gap_years"], 3)

            # Partner rows include bob (3 incl segment), single_stub (1), and _solo (3)
            pr_by_id = {r["id"]: r for r in a_tl["partner_rows"]}
            self.assertEqual(pr_by_id["bob"]["count"], 3)
            self.assertIn("c_disjoint", pr_by_id["bob"]["cells"]["2014"])
            self.assertNotIn("carol", pr_by_id)
            self.assertTrue(pr_by_id["_solo"]["is_solo"])
            self.assertEqual(pr_by_id["_solo"]["count"], 3)

            # Event series collapse frankie_95 + frankie_100 and ilhc_2010 + ilhc_2014
            er_by_id = {r["id"]: r for r in a_tl["event_rows"]}
            self.assertEqual(er_by_id["ilhc"]["count"], 3)
            self.assertEqual(er_by_id["frankie_manning_birthday"]["count"], 2)
            self.assertEqual(er_by_id["_no_event"]["count"], 2)

            # Alice events_xref, event_series_xref, clip_types_xref
            a_ent = ent["people/alice"]
            self.assertEqual(len(a_ent["events_xref"]), 4)
            self.assertEqual({s["id"] for s in a_ent["event_series_xref"]}, {"ilhc", "frankie_manning_birthday"})
            self.assertEqual({ct["id"] for ct in a_ent["clip_types_xref"]}, {"competition", "performance"})

    def test_real_archive_person_timelines_invariants(self):
        arc = precompute_data._load_archive(REPO_ROOT)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pp = precompute_data.generate_person_partners(REPO_ROOT, archive=arc, out_dir=tmp_path)
            ent = precompute_data.generate_entity_index(REPO_ROOT, archive=arc, out_dir=tmp_path)
            tl = precompute_data.generate_person_timelines(
                REPO_ROOT, archive=arc, entity_index=ent, person_partners=pp, out_dir=tmp_path
            )

        self.assertGreaterEqual(len(tl), 400)
        for pid in ("jo_hoffberg", "skye_humphries", "remy_kouame"):
            self.assertIn(pid, tl)
            entry = tl[pid]
            self.assertGreaterEqual(len(entry["columns"]), 10)
            self.assertGreaterEqual(entry["partner_count"], 10)
            self.assertGreaterEqual(entry["event_series_count"], 3)
            self.assertGreaterEqual(len(ent[f"people/{pid}"]["events_xref"]), 10)

        # Frankie Manning undated archival clips must NOT receive YouTube upload_date years
        fm_tl = tl["frankie_manning"]
        self.assertTrue(fm_tl["has_undated"])
        self.assertGreaterEqual(len(fm_tl["undated_clips"]), 20)
        for slug, cobj in fm_tl["clips"].items():
            if cobj["y"] != "undated" and int(cobj["y"]) > 2009:
                # Any year > 2009 must come from an explicit event tag (e.g. ILHC 2017/2018 legacy panels), never upload_date
                self.assertTrue(
                    cobj.get("ev"),
                    f"Frankie Manning clip {slug} got year {cobj['y']} without an explicit event tag",
                )

        # Verify generated JSON is valid SafeYAML/Psych-safe (no raw surrogates)
        with tempfile.TemporaryDirectory() as tmp:
            out_file = precompute_data._write_data_json(Path(tmp), "person_timelines.json", tl)
            raw = out_file.read_text(encoding="utf-8")
            self.assertNotIn("\\ud", raw.lower())


class TestPersonTimelineTemplatesAndStyles(unittest.TestCase):
    def test_template_structure_and_guards(self):
        tl_txt = TIMELINE_INC.read_text(encoding="utf-8")
        ev_txt = EVENTS_INC.read_text(encoding="utf-8")
        pp_txt = PARTNERS_INC.read_text(encoding="utf-8")
        ex_txt = ENTITY_XREF_INC.read_text(encoding="utf-8")
        post_txt = POST_LAYOUT.read_text(encoding="utf-8")

        for txt in (tl_txt, ev_txt):
            for btn in re.finditer(r"<button\b.*?</button>", txt, re.DOTALL):
                self.assertNotIn("<a ", btn.group(0))

        self.assertIn('data-filter-managed', pp_txt)
        self.assertIn('data-filter-managed', ex_txt)
        self.assertIn("site.data.person_timelines", post_txt)
        self.assertIn("person_timeline.html", post_txt)
        self.assertIn("person_events_xref.html", post_txt)
        self.assertIn("assets/js/person-timeline.js", post_txt)

    def test_scss_compiles_with_timeline_and_cross_highlight_classes(self):
        try:
            import sass  # noqa: F401
        except ImportError:
            self.skipTest("libsass not installed")
        with tempfile.TemporaryDirectory() as tmp:
            dest_css = Path(tmp) / "main.css"
            precompute_data.compile_css(REPO_ROOT, dest_css=dest_css)
            css = dest_css.read_text(encoding="utf-8")
            self.assertIn(".person-timeline", css)
            self.assertIn(".is-hover-highlight", css)
            self.assertIn(".person-events-subrow", css)
            self.assertIn(".clips-empty-state", css)


class TestPersonTimelineClientJS(unittest.TestCase):
    def test_composable_filters_cross_highlighting_hover_pivot_and_url(self):
        res = _run_timeline_js(
            """
            const tlData = {
              min_year: 2010,
              max_year: 2014,
              clip_count: 4,
              dated_count: 4,
              partner_count: 2,
              event_series_count: 2,
              columns: [
                { key: '2010', label: '2010', year: 2010, gap_before: false, gap_years: 0, count: 2 },
                { key: '2014', label: '2014', year: 2014, gap_before: true, gap_years: 3, count: 2 }
              ],
              has_undated: false,
              undated_clips: [],
              partner_rows: [
                { id: 'bob', title: 'Bob', url: '/people/bob/', count: 2, first_year: 2010, last_year: 2014, is_solo: false, cells: { '2010': ['c1'], '2014': ['c3'] } },
                { id: 'carol', title: 'Carol', url: '/people/carol/', count: 2, first_year: 2010, last_year: 2014, is_solo: false, cells: { '2010': ['c2'], '2014': ['c4'] } }
              ],
              event_rows: [
                { id: 'ilhc', title: 'ILHC', url: '', edition_id: '', count: 3, first_year: 2010, last_year: 2014, is_other: false, editions: { '2010': { id: 'ilhc_2010', title: 'ILHC 2010', url: '/events/ilhc_2010/' }, '2014': { id: 'ilhc_2014', title: 'ILHC 2014', url: '/events/ilhc_2014/' } }, cells: { '2010': ['c1', 'c2'], '2014': ['c3'] } },
                { id: 'camp_h', title: 'Camp Hollywood 2014', url: '/events/ch_2014/', edition_id: 'ch_2014', count: 1, first_year: 2014, last_year: 2014, is_other: false, editions: { '2014': { id: 'ch_2014', title: 'Camp Hollywood 2014', url: '/events/ch_2014/' } }, cells: { '2014': ['c4'] } }
              ],
              clip_types: [
                { id: 'competition', label: 'Competition', count: 3 },
                { id: 'performance', label: 'Performance', count: 1 }
              ],
              clips: {
                c1: { t: 'Clip 1', u: '/clips/c1/', y: '2010', ct: 'competition', ev: ['ilhc_2010'], evt: ['ILHC 2010'], es: ['ilhc'], est: ['ILHC'], p: ['bob'], pt: ['Bob'] },
                c2: { t: 'Clip 2', u: '/clips/c2/', y: '2010', ct: 'competition', ev: ['ilhc_2010'], evt: ['ILHC 2010'], es: ['ilhc'], est: ['ILHC'], p: ['carol'], pt: ['Carol'] },
                c3: { t: 'Clip 3', u: '/clips/c3/', y: '2014', ct: 'performance', ev: ['ilhc_2014'], evt: ['ILHC 2014'], es: ['ilhc'], est: ['ILHC'], p: ['bob'], pt: ['Bob'] },
                c4: { t: 'Clip 4', u: '/clips/c4/', y: '2014', ct: 'competition', ev: ['ch_2014'], evt: ['Camp Hollywood 2014'], es: ['camp_h'], est: ['Camp Hollywood'], p: ['carol'], pt: ['Carol'] }
              }
            };

            const jsonScript = makeEl('script', { type: 'application/json', 'data-person-timeline-json': '' });
            jsonScript.textContent = JSON.stringify(tlData);
            const activeTokens = makeEl('div', { 'data-pt-active-tokens': '' });
            const clearAllBtn = makeEl('button', { 'data-pt-clear-all': '' });
            const activeBar = makeEl('div', { 'data-pt-active-bar': '', hidden: '' }, [activeTokens, clearAllBtn]);
            const viewPartners = makeEl('button', { 'data-pt-view': 'partners', class: 'is-active' });
            const viewEvents = makeEl('button', { 'data-pt-view': 'events' });
            const sortClips = makeEl('button', { 'data-pt-sort': 'clips', class: 'is-active' });
            const sortChrono = makeEl('button', { 'data-pt-sort': 'chrono' });
            const legendComp = makeEl('button', { 'data-pt-legend-type': 'competition' }, [makeEl('span', { class: 'person-timeline__legend-count' })]);
            const matrixEl = makeEl('div', { 'data-pt-matrix': '' });
            const moreWrap = makeEl('div', { 'data-pt-more-wrap': '', hidden: '' });
            const tooltipEl = makeEl('div', { 'data-pt-tooltip': '', hidden: '' });
            const tlRoot = makeEl('section', { class: 'person-timeline', 'data-person-timeline': '', 'data-pt-default-view': 'partners' }, [
              viewPartners, viewEvents, sortClips, sortChrono, activeBar, legendComp, matrixEl, moreWrap, tooltipEl, jsonScript
            ]);

            function cntSpan(n) { const s = makeEl('span', { class: 'people-subcat-btn__count' }); s.textContent = String(n); return s; }
            const pAllCnt = cntSpan(4);
            const pBobCnt = cntSpan(2);
            const pCarolCnt = cntSpan(2);
            const pAll = makeEl('button', { class: 'people-subcat-btn is-active', 'data-partner-id': 'all', 'data-partner-clips': 'all' }, [pAllCnt]);
            const pBob = makeEl('button', { class: 'people-subcat-btn', 'data-partner-id': 'bob', 'data-partner-name': 'Bob', 'data-partner-clips': 'c1 c3' }, [pBobCnt]);
            const pCarol = makeEl('button', { class: 'people-subcat-btn', 'data-partner-id': 'carol', 'data-partner-name': 'Carol', 'data-partner-clips': 'c2 c4' }, [pCarolCnt]);
            const partnerBar = makeEl('div', { 'data-partner-xref': '' }, [
              pAll,
              makeEl('span', { class: 'people-subcat-pill', 'data-partner-pill': 'bob' }, [pBob]),
              makeEl('span', { class: 'people-subcat-pill', 'data-partner-pill': 'carol' }, [pCarol])
            ]);

            const eAll = makeEl('button', { class: 'people-subcat-btn is-active', 'data-event-id': 'all', 'data-event-clips': 'all' }, [cntSpan(4)]);
            const eIlhc = makeEl('button', { class: 'people-subcat-btn', 'data-event-id': 'ilhc', 'data-event-is-series': '1', 'data-event-name': 'ILHC', 'data-event-clips': 'c1 c2 c3' }, [cntSpan(3)]);
            const eChCnt = cntSpan(1);
            const eCh = makeEl('button', { class: 'people-subcat-btn', 'data-event-id': 'ch_2014', 'data-event-name': 'Camp Hollywood 2014', 'data-event-clips': 'c4' }, [eChCnt]);
            const eIlhc10 = makeEl('button', { class: 'people-subcat-btn', 'data-event-id': 'ilhc_2010', 'data-event-parent-series': 'ilhc', 'data-event-name': 'ILHC 2010', 'data-event-clips': 'c1 c2' }, [cntSpan(2)]);
            const eIlhc14 = makeEl('button', { class: 'people-subcat-btn', 'data-event-id': 'ilhc_2014', 'data-event-parent-series': 'ilhc', 'data-event-name': 'ILHC 2014', 'data-event-clips': 'c3' }, [cntSpan(1)]);
            const subIlhc = makeEl('div', { class: 'person-events-subrow', 'data-event-editions-for': 'ilhc', hidden: '' }, [eIlhc10, eIlhc14]);
            const eventBar = makeEl('div', { 'data-event-xref': '', 'data-event-series-mode': '1' }, [
              eAll,
              makeEl('span', { class: 'people-subcat-pill', 'data-event-pill': 'ilhc' }, [eIlhc]),
              makeEl('span', { class: 'people-subcat-pill', 'data-event-pill': 'ch_2014' }, [eCh]),
              subIlhc
            ]);

            const tAll = makeEl('button', { class: 'people-subcat-btn is-active', 'data-cliptype-id': 'all', 'data-cliptype-clips': 'all' }, [cntSpan(4)]);
            const tComp = makeEl('button', { class: 'people-subcat-btn', 'data-cliptype-id': 'competition', 'data-cliptype-name': 'Competition', 'data-cliptype-clips': 'c1 c2 c4' }, [cntSpan(3)]);
            const tPerfCnt = cntSpan(1);
            const tPerf = makeEl('button', { class: 'people-subcat-btn', 'data-cliptype-id': 'performance', 'data-cliptype-name': 'Performance', 'data-cliptype-clips': 'c3' }, [tPerfCnt]);
            const typeBar = makeEl('div', { 'data-cliptype-xref': '' }, [tAll, tComp, tPerf]);

            const sub = makeEl('span', { 'data-clips-filter-subtitle': '', hidden: '' });
            const hdr = makeEl('div', {}, [sub]);
            const c1 = makeEl('div', { class: 'clip-preview-card', 'data-clip-slug': 'c1' });
            const c2 = makeEl('div', { class: 'clip-preview-card', 'data-clip-slug': 'c2' });
            const c3 = makeEl('div', { class: 'clip-preview-card', 'data-clip-slug': 'c3' });
            const c4 = makeEl('div', { class: 'clip-preview-card', 'data-clip-slug': 'c4' });
            const grid = makeEl('div', { class: 'clip-cards-grid' }, [c1, c2, c3, c4]);
            const body = makeEl('body', {}, [tlRoot, partnerBar, eventBar, typeBar, hdr, grid]);

            const urls = [];
            const mockWin = {
              location: { pathname: '/people/alice/', search: '?partner=bob', hash: '' },
              history: { replaceState(_a, _b, u) { urls.push(u); const q = u.indexOf('?'); mockWin.location.search = q === -1 ? '' : u.slice(q); } }
            };
            const mockDoc = {
              createElement: t => makeEl(t, {}, []),
              querySelector: s => body.querySelector(s),
              querySelectorAll: s => body.querySelectorAll(s)
            };

            const api = initFn({ document: mockDoc, window: mockWin });
            const initVis = [!c1.hidden, !c2.hidden, !c3.hidden, !c4.hidden];
            const initChDimmed = eCh.classList.contains('is-dimmed');
            const initChCount = eChCnt.textContent;
            const initIlhcRel = eIlhc.classList.contains('is-related');

            // Select ILHC 2010 edition -> should open subrow and narrow to c1 only (AND with partner=bob)
            eIlhc10.click();
            const afterEventVis = [!c1.hidden, !c2.hidden, !c3.hidden, !c4.hidden];
            const afterEventSubrowOpen = !subIlhc.hidden;
            const afterEventPerfDimmed = tPerf.classList.contains('is-dimmed');
            const afterEventUrl = urls[urls.length - 1];

            // Clear all -> back to 4 visible clips
            clearAllBtn.click();
            const afterClearVis = [!c1.hidden, !c2.hidden, !c3.hidden, !c4.hidden];

            // Hover Bob chip -> should highlight matching timeline cells and Camp Hollywood must NOT highlight
            pBob.dispatch('mouseenter');
            const hoverActive = tlRoot.classList.contains('is-hover-active');
            const hoverCh = eCh.classList.contains('is-hover-highlight');
            const hoverIlhc = eIlhc.classList.contains('is-hover-highlight');
            pBob.dispatch('mouseleave');
            const hoverCleared = !tlRoot.classList.contains('is-hover-active');

            // Pivot to Event Series view and switch sort to chronological
            viewEvents.click();
            const pivotedView = api.getView();
            sortChrono.click();
            const sortedMode = api.getSort();
            const rowCount = matrixEl.querySelectorAll('.person-timeline__row').length;

            // Click performance legend type -> only c3 visible
            legendComp.click();
            const afterLegendVis = [!c1.hidden, !c2.hidden, !c3.hidden, !c4.hidden];

            return {
              managedBarCount: api.managedBarCount,
              partnerManaged: partnerBar.getAttribute('data-filter-managed'),
              initVis, initChDimmed, initChCount, initIlhcRel,
              afterEventVis, afterEventSubrowOpen, afterEventPerfDimmed, afterEventUrl,
              afterClearVis,
              hoverActive, hoverCh, hoverIlhc, hoverCleared,
              pivotedView, sortedMode, rowCount,
              afterLegendVis
            };
            """
        )
        self.assertEqual(res["managedBarCount"], 3)
        self.assertEqual(res["partnerManaged"], "1")
        self.assertEqual(res["initVis"], [True, False, True, False])
        self.assertTrue(res["initChDimmed"])
        self.assertEqual(res["initChCount"], "0")
        self.assertTrue(res["initIlhcRel"])
        self.assertEqual(res["afterEventVis"], [True, False, False, False])
        self.assertTrue(res["afterEventSubrowOpen"])
        self.assertTrue(res["afterEventPerfDimmed"])
        self.assertIn("partner=bob", res["afterEventUrl"])
        self.assertIn("event=ilhc_2010", res["afterEventUrl"])
        self.assertEqual(res["afterClearVis"], [True, True, True, True])
        self.assertTrue(res["hoverActive"])
        self.assertFalse(res["hoverCh"])
        self.assertTrue(res["hoverIlhc"])
        self.assertTrue(res["hoverCleared"])
        self.assertEqual(res["pivotedView"], "events")
        self.assertEqual(res["sortedMode"], "chrono")
        self.assertEqual(res["rowCount"], 2)
        self.assertEqual(res["afterLegendVis"], [True, True, False, True])


if __name__ == "__main__":
    unittest.main()
