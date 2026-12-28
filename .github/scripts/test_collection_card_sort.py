#!/usr/bin/env python3
"""Unit tests for shared collection card sort toggle template, SCSS, and client script."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import test_liquid_compat  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
CARD_INC = REPO_ROOT / "_includes" / "card.html"
COLLECTION_CARDS_INC = REPO_ROOT / "_includes" / "collection_cards.html"
CATEGORY_LAYOUT = REPO_ROOT / "_layouts" / "category_home.html"
MAIN_SCSS = REPO_ROOT / "_sass" / "main.scss"


def _extract_script() -> str:
    text = COLLECTION_CARDS_INC.read_text(encoding="utf-8")
    m = re.search(r"<script>\s*(.*?)\s*</script>", text, re.DOTALL)
    assert m, "Missing <script> in _includes/collection_cards.html"
    return m.group(1)


def _run_sort_js(test_js: str, collapse_ws: bool = False) -> dict:
    raw = _extract_script()
    src = " ".join(raw.split()) if collapse_ws else raw
    harness = f"""
if (!globalThis.window) {{ globalThis.window = globalThis; }}
function makeEl(tag, attrs, children) {{
  const map = Object.assign({{}}, attrs || {{}});
  const cls = new Set((map.class || '').split(/\\s+/).filter(Boolean));
  const clicks = [];
  const el = {{
    tagName: String(tag || 'div').toUpperCase(),
    hidden: Object.prototype.hasOwnProperty.call(map, 'hidden'),
    textContent: map._text || '',
    parentNode: null,
    children: [],
    classList: {{
      contains(c) {{ return cls.has(c); }},
      toggle(c, on) {{ if (on) cls.add(c); else cls.delete(c); }}
    }},
    getAttribute(k) {{ return Object.prototype.hasOwnProperty.call(map, k) ? String(map[k]) : null; }},
    setAttribute(k, v) {{ map[k] = String(v); }},
    addEventListener(t, fn) {{ if (t === 'click') clicks.push(fn); }},
    click() {{ clicks.forEach(fn => fn.call(el)); }},
    appendChild(child) {{
      if (child && child._isFragment) {{
        const moved = child.children.slice();
        child.children.length = 0;
        moved.forEach(ch => el.appendChild(ch));
        return child;
      }}
      if (child.parentNode) {{
        const idx = child.parentNode.children.indexOf(child);
        if (idx !== -1) child.parentNode.children.splice(idx, 1);
      }}
      child.parentNode = el;
      el.children.push(child);
      return child;
    }},
    querySelectorAll(sel) {{ return query(el, sel); }},
    querySelector(sel) {{ return query(el, sel)[0] || null; }}
  }};
  (children || []).forEach(ch => el.appendChild(ch));
  return el;
}}
function makeFragment() {{
  return {{
    _isFragment: true,
    children: [],
    appendChild(child) {{
      if (child.parentNode) {{
        const idx = child.parentNode.children.indexOf(child);
        if (idx !== -1) child.parentNode.children.splice(idx, 1);
      }}
      child.parentNode = this;
      this.children.push(child);
      return child;
    }}
  }};
}}
function allDesc(n) {{
  let out = [];
  for (const c of (n.children || [])) {{ out.push(c); out = out.concat(allDesc(c)); }}
  return out;
}}
function matchPart(el, p) {{
  const tm = p.match(/^([a-zA-Z0-9]+)/);
  if (tm && el.tagName !== tm[1].toUpperCase()) return false;
  for (const cm of (p.match(/\\.[a-zA-Z0-9_-]+/g) || [])) {{
    if (!el.classList.contains(cm.slice(1))) return false;
  }}
  for (const am of (p.match(/\\[([^\\]=]+)(?:="([^"]*)")?\\]/g) || [])) {{
    const m = am.match(/\\[([^\\]=]+)(?:="([^"]*)")?\\]/);
    const v = el.getAttribute(m[1]);
    if (v === null) return false;
    if (m[2] !== undefined && v !== m[2]) return false;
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
        proc = subprocess.run(
            [node_bin, "-e", harness + "\nconsole.log(JSON.stringify(out));"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"JS harness failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}")
        return json.loads(proc.stdout.strip())
    if gjs_bin:
        proc = subprocess.run(
            [gjs_bin, "-c", harness + "\nprint(JSON.stringify(out));"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"JS harness failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}")
        return json.loads(proc.stdout.strip())
    raise unittest.SkipTest("Neither node nor gjs runtime available")


class TestCollectionCardSort(unittest.TestCase):
    def test_shared_template_wiring_and_compress_safety(self):
        layout_text = CATEGORY_LAYOUT.read_text(encoding="utf-8")
        self.assertIn(
            "{% include collection_cards.html sorted_rows=sorted_rows collection_posts=collection_posts filter_meta=cf_meta %}",
            layout_text,
        )
        self.assertNotIn('class="post-list"', layout_text)
        self.assertNotIn('class="people-subcat-bar"', layout_text)

        card_text = CARD_INC.read_text(encoding="utf-8")
        self.assertIn('data-clips-rank="{{ card_clips_rank }}"', card_text)
        self.assertIn('data-clip-count="{{ clip_count }}"', card_text)
        self.assertIn('data-name-rank="{{ card_name_rank }}"', card_text)
        self.assertIn('data-sort-name="{{ card_fallback_name | escape }}"', card_text)

        cc_text = COLLECTION_CARDS_INC.read_text(encoding="utf-8")
        self.assertEqual(test_liquid_compat.check_liquid_text(cc_text, "_includes/collection_cards.html"), [])
        self.assertEqual(test_liquid_compat.check_liquid_text(card_text, "_includes/card.html"), [])
        self.assertEqual(test_liquid_compat.check_liquid_text(layout_text, "_layouts/category_home.html"), [])

        script_src = _extract_script()
        self.assertNotIn("//", script_src, "Inline script must not use // comments due to compress.html")

    def test_compiled_css_contains_sort_toolbar_rules(self):
        try:
            import sass
        except ImportError:
            self.skipTest("libsass not installed")

        compiled = sass.compile(
            filename=str(MAIN_SCSS),
            output_style="compressed",
            include_paths=[str(REPO_ROOT / "_sass")],
        )
        for token in (".collection-toolbar{", ".collection-sort__toggle{", ".collection-sort__btn{"):
            self.assertIn(token, compiled)

    def test_js_sort_ranks_url_sync_and_filter_composition(self):
        test_js = """
const replaceCalls = [];
let lazyChecks = 0;
const bClips = makeEl('button', { class: 'collection-sort__btn is-active', 'data-sort-mode': 'clips', 'aria-pressed': 'true' });
const bName = makeEl('button', { class: 'collection-sort__btn', 'data-sort-mode': 'name', 'aria-pressed': 'false' });
const fAll = makeEl('button', { class: 'people-subcat-btn is-active', 'data-subcat-filter': 'all', 'aria-pressed': 'true' });
const fMus = makeEl('button', { class: 'people-subcat-btn', 'data-subcat-filter': 'musician', 'aria-pressed': 'false' });
const pillMus = makeEl('span', { class: 'people-subcat-pill', 'data-subcat-pill': 'musician' }, [fMus]);
const cZoe = makeEl('a', { class: 'post-card', id: 'zoe', 'data-clips-rank': '0', 'data-name-rank': '2', 'data-person-categories': 'dancer' });
const cAmy = makeEl('a', { class: 'post-card', id: 'amy', 'data-clips-rank': '1', 'data-name-rank': '0', 'data-person-categories': 'musician' });
const cBob = makeEl('a', { class: 'post-card', id: 'bob', 'data-clips-rank': '2', 'data-name-rank': '1', 'data-person-categories': 'musician dancer' });
const list = makeEl('div', { class: 'post-list', 'data-card-list': '' }, [cZoe, cAmy, cBob]);
const root = makeEl('div', { class: 'collection-cards', 'data-collection-cards': '', 'data-filter-attr': 'data-person-categories' }, [fAll, pillMus, bClips, bName, list]);
const doc = makeEl('div', {}, [root]);
doc.createDocumentFragment = makeFragment;
globalThis.document = doc;
globalThis.location = { pathname: '/people/', search: '?foo=bar', hash: '#top' };
globalThis.history = {
  replaceState(_s, _t, url) {
    replaceCalls.push(url);
    const qIdx = url.indexOf('?');
    const hIdx = url.indexOf('#');
    globalThis.location.search = qIdx === -1 ? '' : url.slice(qIdx, hIdx === -1 ? url.length : hIdx);
    globalThis.location.hash = hIdx === -1 ? '' : url.slice(hIdx);
  }
};
globalThis.lazySizes = { loader: { checkElems() { lazyChecks++; } } };
eval(SRC);
eval(SRC); /* idempotency check */

const snap = () => ({
  order: list.children.map(c => c.getAttribute('id')),
  visible: list.children.filter(c => !c.hidden).map(c => c.getAttribute('id')),
  clipsActive: bClips.classList.contains('is-active'),
  clipsPressed: bClips.getAttribute('aria-pressed'),
  nameActive: bName.classList.contains('is-active'),
  namePressed: bName.getAttribute('aria-pressed'),
  musActive: fMus.classList.contains('is-active'),
  pillMusActive: pillMus.classList.contains('is-active'),
  allActive: fAll.classList.contains('is-active')
});

const initial = snap();
bName.click();
const afterName = snap();
fMus.click();
const afterFilterThenName = snap();
bClips.click();
const afterClipsWhileFiltered = snap();
fMus.click();
const afterFilterToggleReset = snap();
return { initial, afterName, afterFilterThenName, afterClipsWhileFiltered, afterFilterToggleReset, replaceCalls, lazyChecks };
"""
        for collapse in (False, True):
            res = _run_sort_js(test_js, collapse_ws=collapse)
            self.assertEqual(res["initial"]["order"], ["zoe", "amy", "bob"])
            self.assertTrue(res["initial"]["clipsActive"])
            self.assertEqual(res["initial"]["clipsPressed"], "true")
            self.assertFalse(res["initial"]["nameActive"])
            self.assertEqual(res["initial"]["namePressed"], "false")

            self.assertEqual(res["afterName"]["order"], ["amy", "bob", "zoe"])
            self.assertTrue(res["afterName"]["nameActive"])
            self.assertEqual(res["afterName"]["namePressed"], "true")
            self.assertEqual(res["afterName"]["clipsPressed"], "false")

            self.assertEqual(res["afterFilterThenName"]["order"], ["amy", "bob", "zoe"])
            self.assertEqual(res["afterFilterThenName"]["visible"], ["amy", "bob"])
            self.assertTrue(res["afterFilterThenName"]["musActive"])
            self.assertTrue(res["afterFilterThenName"]["pillMusActive"])

            self.assertEqual(res["afterClipsWhileFiltered"]["order"], ["zoe", "amy", "bob"])
            self.assertEqual(res["afterClipsWhileFiltered"]["visible"], ["amy", "bob"])

            self.assertEqual(res["afterFilterToggleReset"]["visible"], ["zoe", "amy", "bob"])
            self.assertTrue(res["afterFilterToggleReset"]["allActive"])
            self.assertFalse(res["afterFilterToggleReset"]["pillMusActive"])

            self.assertEqual(
                res["replaceCalls"],
                ["/people/?foo=bar&sort=name#top", "/people/?foo=bar#top"],
            )
            self.assertGreaterEqual(res["lazyChecks"], 3)

    def test_js_initial_url_param_fallback_diacritics_and_independent_instances(self):
        test_js = """
const replaceCalls = [];
/* Instance 1: fallback attributes + h2 text + diacritics + initial ?sort=name */
const bClips1 = makeEl('button', { class: 'collection-sort__btn is-active', 'data-sort-mode': 'clips', 'aria-pressed': 'true' });
const bName1 = makeEl('button', { class: 'collection-sort__btn', 'data-sort-mode': 'name', 'aria-pressed': 'false' });
const cAz = makeEl('a', { class: 'post-card', id: 'azure', 'data-clip-count': '5' }, [makeEl('h2', { _text: 'Azure' })]);
const cAu = makeEl('a', { class: 'post-card', id: 'aurelien', 'data-clip-count': '2' }, [makeEl('h2', { _text: 'Aurélien' })]);
const cZ = makeEl('a', { class: 'post-card', id: 'zoe', 'data-clip-count': '9', 'data-sort-name': 'Zoe Full Title' }, [makeEl('h2', { _text: 'AAA Truncated' })]);
const list1 = makeEl('div', { class: 'post-list', 'data-card-list': '' }, [cZ, cAz, cAu]);
const root1 = makeEl('div', { class: 'collection-cards', 'data-collection-cards': '' }, [bClips1, bName1, list1]);

/* Instance 2: ranked cards; toggling root1 back to clips must not reorder root2 */
const bClips2 = makeEl('button', { class: 'collection-sort__btn is-active', 'data-sort-mode': 'clips', 'aria-pressed': 'true' });
const bName2 = makeEl('button', { class: 'collection-sort__btn', 'data-sort-mode': 'name', 'aria-pressed': 'false' });
const c2a = makeEl('a', { class: 'post-card', id: 'r1', 'data-clips-rank': '0', 'data-name-rank': '1' });
const c2b = makeEl('a', { class: 'post-card', id: 'r2', 'data-clips-rank': '1', 'data-name-rank': '0' });
const list2 = makeEl('div', { class: 'post-list', 'data-card-list': '' }, [c2a, c2b]);
const root2 = makeEl('div', { class: 'collection-cards', 'data-collection-cards': '' }, [bClips2, bName2, list2]);

globalThis.document = makeEl('div', {}, [root1, root2]);
globalThis.location = { pathname: '/aerials/', search: '?sort=name', hash: '' };
globalThis.history = { replaceState(_s, _t, url) { replaceCalls.push(url); } };
eval(SRC);

const init1 = list1.children.map(c => c.getAttribute('id'));
const init2 = list2.children.map(c => c.getAttribute('id'));
const initReplaceCount = replaceCalls.length;
bClips1.click();
const after1Clips = list1.children.map(c => c.getAttribute('id'));
const after2Untouched = list2.children.map(c => c.getAttribute('id'));
return { init1, init2, initReplaceCount, after1Clips, after2Untouched, replaceCalls };
"""
        for collapse in (False, True):
            res = _run_sort_js(test_js, collapse_ws=collapse)
            self.assertEqual(res["init1"], ["aurelien", "azure", "zoe"])
            self.assertEqual(res["init2"], ["r2", "r1"])
            self.assertEqual(res["initReplaceCount"], 0)
            self.assertEqual(res["after1Clips"], ["zoe", "azure", "aurelien"])
            self.assertEqual(res["after2Untouched"], ["r2", "r1"])
            self.assertEqual(res["replaceCalls"], ["/aerials/"])


if __name__ == "__main__":
    unittest.main()
