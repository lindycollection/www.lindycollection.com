#!/usr/bin/env python3
"""Unit tests for precomputed dance partner data, client filter script, and Pages deploy workflow."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import precompute_data  # noqa: E402

XREF_INC = REPO_ROOT / "_includes" / "person_partners_xref.html"
CLIP_VIEW_INC = REPO_ROOT / "_includes" / "clip_view.html"
POST_LAYOUT = REPO_ROOT / "_layouts" / "post.html"
BUILD_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "build_test.yaml"


def _run_filter_js(test_js: str, collapse_ws: bool = False) -> dict:
    m = re.search(r"<script>\s*(.*?)\s*</script>", XREF_INC.read_text(encoding="utf-8"), re.DOTALL)
    assert m, "Missing <script> in person_partners_xref.html"
    src = " ".join(m.group(1).split()) if collapse_ws else m.group(1)
    harness = f"""
function makeEl(attrs, children) {{
  const map = Object.assign({{}}, attrs || {{}});
  const cls = new Set((map.class || '').split(/\\s+/).filter(Boolean));
  const clicks = [];
  const el = {{
    hidden: Object.prototype.hasOwnProperty.call(map, 'hidden'),
    style: {{ display: 'flex' }},
    textContent: '',
    children: children || [],
    classList: {{
      contains(c) {{ return cls.has(c); }},
      toggle(c, on) {{ if (on) cls.add(c); else cls.delete(c); }}
    }},
    getAttribute(k) {{ return Object.prototype.hasOwnProperty.call(map, k) ? String(map[k]) : null; }},
    setAttribute(k, v) {{ map[k] = String(v); }},
    addEventListener(t, fn) {{ if (t === 'click') clicks.push(fn); }},
    click() {{ clicks.forEach(fn => fn.call(el)); }},
    querySelectorAll(sel) {{ return query(el, sel); }},
    querySelector(sel) {{ return query(el, sel)[0] || null; }}
  }};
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
    if (el.getAttribute(am.slice(1, -1)) === null) return false;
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
const SRC = {json.dumps(src)};
const out = (() => {{ {test_js} }})();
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


class TestPersonPartnersXref(unittest.TestCase):
    def test_precompute_data_handles_clip_wide_reverse_and_disjoint_segments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_people" / "historical_figures").mkdir(parents=True)
            (root / "_clips").mkdir()

            (root / "_people" / "alice.md").write_text("---\ntitle: Alice\nclips:\n  - shared_rev\n---\n", encoding="utf-8")
            (root / "_people" / "bob.md").write_text("---\ntitle: Bob\n---\n", encoding="utf-8")
            (root / "_people" / "carol.md").write_text("---\ntitle: Carol\n---\n", encoding="utf-8")
            (root / "_people" / "historical_figures" / "frankie.md").write_text(
                "---\ntitle: Frankie\nclips:\n  - shared_rev\n---\n", encoding="utf-8"
            )
            (root / "_clips" / "shared_rev.md").write_text("---\ntitle: Reverse Shared\n---\n", encoding="utf-8")
            (root / "_clips" / "jam.md").write_text(
                "---\ntitle: Finals Jam\nsegments:\n"
                "  - id: untimed_note\n    people: [carol]\n"
                "  - id: spot1\n    start_time: '1:00'\n    end_time: '1:20'\n    people: [alice, bob]\n"
                "  - id: inner_move\n    start_time: '1:05'\n    end_time: '1:10'\n    aerials: [pancake]\n"
                "  - id: spot2\n    start_time: '1:20'\n    end_time: '1:40'\n    people: [carol]\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "duet.md").write_text("---\ntitle: Duet\npeople: [alice, bob]\n---\n", encoding="utf-8")
            (root / "_clips" / "draft_unpub.md").write_text(
                "---\ntitle: Draft\npublished: false\npeople: [alice, carol]\n---\n",
                encoding="utf-8",
            )

            data = precompute_data.generate_person_partners(root)
            self.assertEqual(
                data["alice"],
                [
                    {"id": "bob", "title": "Bob", "url": "/people/bob/", "count": 2, "clips": ["duet", "jam"]},
                    {"id": "frankie", "title": "Frankie", "url": "/historical_figures/frankie/", "count": 1, "clips": ["shared_rev"]},
                ],
            )
            self.assertNotIn("carol", data)

        # Verify real archive invariants without mutating REPO_ROOT/_data
        with tempfile.TemporaryDirectory() as out_tmp:
            real = precompute_data.generate_person_partners(REPO_ROOT, out_dir=Path(out_tmp))
        nils_ids = {p["id"] for p in real["nils_andren"]}
        self.assertIn("bianca_locatelli", nils_ids)
        self.assertNotIn("anthony_chen", nils_ids)

        al_ids = {p["id"] for p in real["al_minns"]}
        self.assertIn("frankie_manning", al_ids)
        self.assertNotIn("catrine_ljunggren", al_ids)

        sing_partners = {p["id"]: p["count"] for p in real["sing_lim"]}
        self.assertGreaterEqual(sing_partners["frankie_manning"], 3)

    def test_templates_and_deploy_pages_workflow(self):
        xref_txt = XREF_INC.read_text(encoding="utf-8")
        for btn in re.finditer(r"<button\b.*?</button>", xref_txt, re.DOTALL):
            self.assertNotIn("<a ", btn.group(0))
        self.assertIn('data-clip-slug="{{ ci.slug | escape }}"', CLIP_VIEW_INC.read_text(encoding="utf-8"))
        self.assertIn("site.data.person_partners", POST_LAYOUT.read_text(encoding="utf-8"))

        wf = yaml.safe_load(BUILD_WORKFLOW.read_text(encoding="utf-8"))
        build_job = wf["jobs"]["build"]
        build_uses = [s.get("uses", "") for s in build_job["steps"]]
        self.assertIn("pages_artifact_name", build_job.get("outputs", {}))
        self.assertTrue(any(u.startswith("actions/configure-pages@") for u in build_uses))
        self.assertTrue(any(u.startswith("actions/upload-pages-artifact@") for u in build_uses))

        deploy_job = wf["jobs"]["deploy_pages"]
        self.assertEqual(
            set(deploy_job["needs"]),
            {"build", "check_image_and_css_generation", "check_links"},
        )
        self.assertEqual(deploy_job["permissions"]["pages"], "write")
        self.assertEqual(deploy_job["permissions"]["id-token"], "write")
        uses_list = [s.get("uses", "") for s in deploy_job["steps"]]
        # Pages artifact upload must live in `build`, not `deploy_pages`, so job
        # re-runs do not upload duplicate `github-pages` artifacts or hit same-job
        # REST eventual-consistency lag before `deploy-pages` runs.
        self.assertFalse(any(u.startswith("actions/upload-pages-artifact@") for u in uses_list))
        self.assertTrue(any(u.startswith("actions/deploy-pages@") for u in uses_list))

    def test_client_filter_toggle_and_compressed_js(self):
        for collapsed in (False, True):
            res = _run_filter_js(
                """
                const bAll = makeEl({ class: 'people-subcat-btn is-active', 'data-partner-id': 'all', 'data-partner-clips': 'all' });
                const bAnt = makeEl({ class: 'people-subcat-btn', 'data-partner-id': 'anthony_chen', 'data-partner-name': 'Anthony Chen', 'data-partner-clips': 'c1 c2' });
                const pillAnt = makeEl({ class: 'people-subcat-pill', 'data-partner-pill': 'anthony_chen' }, [bAnt]);
                const bar = makeEl({ 'data-partner-xref': '' }, [bAll, pillAnt]);
                const sub = makeEl({ 'data-clips-filter-subtitle': '', hidden: '' });
                const c1 = makeEl({ class: 'clip-preview-card', 'data-clip-slug': 'c1' });
                const c2 = makeEl({ class: 'clip-preview-card', 'data-clip-slug': 'c2' });
                const c3 = makeEl({ class: 'clip-preview-card', 'data-clip-slug': 'c3' });
                const grid = makeEl({ class: 'clip-cards-grid' }, [c1, c2, c3]);
                // Simulate real HTML top-to-bottom parsing: bar is parsed BEFORE clip_view.html (sub + grid)
                const body = makeEl({}, [bar]);
                const domReadyCbs = [];
                const urls = [];
                globalThis.document = {
                  readyState: 'loading',
                  addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') domReadyCbs.push(fn); },
                  querySelector: s => body.querySelector(s),
                  querySelectorAll: s => body.querySelectorAll(s)
                };
                if (!globalThis.window) globalThis.window = globalThis;
                window.location = { pathname: '/people/irina/', search: '?partner=anthony_chen', hash: '' };
                window.history = { replaceState(_a, _b, u) { urls.push(u); const q = u.indexOf('?'); window.location.search = q === -1 ? '' : u.slice(q); } };
                eval(SRC);
                // Now clip_view.html finishes parsing below person_partners_xref.html
                body.children.push(sub, grid);
                document.readyState = 'interactive';
                domReadyCbs.forEach(fn => fn());
                const initUrlState = {
                  vis: [!c1.hidden, !c2.hidden, !c3.hidden],
                  disp: [c1.style.display, c2.style.display, c3.style.display],
                  sub: sub.textContent
                };
                bAnt.click();
                const offState = {
                  vis: [!c1.hidden, !c2.hidden, !c3.hidden],
                  disp: [c1.style.display, c2.style.display, c3.style.display],
                  subHidden: sub.hidden,
                  url: urls[urls.length - 1]
                };
                bAnt.click();
                const onState = {
                  vis: [!c1.hidden, !c2.hidden, !c3.hidden],
                  disp: [c1.style.display, c2.style.display, c3.style.display],
                  sub: sub.textContent,
                  url: urls[urls.length - 1]
                };
                return { initUrlState, offState, onState };
                """,
                collapse_ws=collapsed,
            )
            self.assertEqual(
                res["initUrlState"],
                {"vis": [True, True, False], "disp": ["flex", "flex", "none"], "sub": "with Anthony Chen (2)"},
            )
            self.assertEqual(
                res["offState"],
                {"vis": [True, True, True], "disp": ["flex", "flex", "flex"], "subHidden": True, "url": "/people/irina/"},
            )
            self.assertEqual(
                res["onState"],
                {
                    "vis": [True, True, False],
                    "disp": ["flex", "flex", "none"],
                    "sub": "with Anthony Chen (2)",
                    "url": "/people/irina/?partner=anthony_chen",
                },
            )


if __name__ == "__main__":
    unittest.main()
