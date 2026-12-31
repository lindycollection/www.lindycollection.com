#!/usr/bin/env python3
"""Regression tests for Option D exploration suite (CSS/DOM parity & real-archive invariants)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPLORE_SCSS = REPO_ROOT / "_sass" / "components" / "_explore.scss"
COMPILED_CSS = REPO_ROOT / "assets" / "css" / "main.css"
GRAPH_JSON = REPO_ROOT / "assets" / "explore" / "graph.json"
WORLD_JSON = REPO_ROOT / "assets" / "explore" / "world-110m.json"

CORE_JS = REPO_ROOT / "assets" / "js" / "explore-core.js"
NETWORK_JS = REPO_ROOT / "assets" / "js" / "explore-network.js"
PATHFINDER_JS = REPO_ROOT / "assets" / "js" / "explore-pathfinder.js"
TIMELINE_JS = REPO_ROOT / "assets" / "js" / "explore-timeline.js"
MAP_JS = REPO_ROOT / "assets" / "js" / "explore-map.js"

# Structural SVG <g> layer names and container/data classes that do not require CSS rules.
NON_STYLED_CLASS_ALLOWLIST = {
    "explore-event-locations",
    "explore-map__pan-group",
    "explore-map__land-layer",
    "explore-map__arcs-layer",
    "explore-map__markers-layer",
    "explore-network",
    "explore-pathfinder",
    "explore-timeline",
    "explore-map",
    "explore-inspector__body",
    "explore-inspector__header",
    "explore-pathfinder__summary-main",
}


def _extract_scss_classes(scss_text: str) -> set[str]:
    return set(re.findall(r"\.(explore-[a-z0-9_-]+)", scss_text))


def _extract_css_classes(css_text: str) -> set[str]:
    return set(re.findall(r"\.(explore-[a-z0-9_-]+)\b", css_text))


_SVG_ID_ASSIGN_RE = re.compile(
    r"""(?:(?<!\w)["']?id["']?\s*:|\.id\s*=(?!=)|setAttribute\(\s*["']id["']\s*,)\s*["'](explore-[a-z0-9_-]+)["']"""
)
_SVG_URL_REF_RE = re.compile(r"""url\(\s*#(explore-[a-z0-9_-]+)\s*\)""")


def _extract_svg_ids(js_text: str) -> set[str]:
    ids = set(_SVG_ID_ASSIGN_RE.findall(js_text))
    ids.update(_SVG_URL_REF_RE.findall(js_text))
    return ids


def _extract_js_emitted_classes(js_text: str) -> set[str]:
    classes: set[str] = set()
    # Strip element id="..." / id: "..." / setAttribute("id", "...") assignments so SVG/DOM IDs
    # (such as <marker id="explore-map-arrow">) are not misclassified as CSS class names.
    cleaned = _SVG_ID_ASSIGN_RE.sub("", js_text)
    # Match quoted class lists passed to createEl/createHtmlEl/className/classList
    for lit in re.findall(r"""["']([^"'\n]*\bexplore-[^"'\n]*)["']""", cleaned):
        for tok in lit.split():
            if tok.startswith("explore-") and not tok.endswith("-") and not tok.endswith("_"):
                classes.add(tok)
    return classes


class TestExploreCssDomParity(unittest.TestCase):
    def test_svg_id_recognition_and_unstyled_class_detection(self) -> None:
        map_text = MAP_JS.read_text(encoding="utf-8")
        self.assertIn("explore-map-arrow", _extract_svg_ids(map_text))
        self.assertNotIn("explore-map-arrow", _extract_js_emitted_classes(map_text))

        sample = (
            'createSvgEl("marker", { id: "explore-map-arrow" });\n'
            'createSvgEl("path", { "marker-end": "url(#explore-map-arrow)" });\n'
            'createHtmlEl("div", "explore-genuinely-unstyled");\n'
        )
        self.assertEqual(_extract_svg_ids(sample), {"explore-map-arrow"})
        self.assertEqual(_extract_js_emitted_classes(sample), {"explore-genuinely-unstyled"})

    def test_js_rendered_classes_have_scss_and_compiled_css_definitions(self) -> None:
        scss_classes = _extract_scss_classes(EXPLORE_SCSS.read_text(encoding="utf-8"))
        css_classes = _extract_css_classes(COMPILED_CSS.read_text(encoding="utf-8"))

        missing_scss: dict[str, list[str]] = {}
        missing_css: dict[str, list[str]] = {}

        for js_path in (NETWORK_JS, PATHFINDER_JS, TIMELINE_JS, MAP_JS):
            emitted = _extract_js_emitted_classes(js_path.read_text(encoding="utf-8"))
            req = sorted(c for c in emitted if c not in NON_STYLED_CLASS_ALLOWLIST)
            ms = [c for c in req if c not in scss_classes]
            mc = [c for c in req if c not in css_classes]
            if ms:
                missing_scss[js_path.name] = ms
            if mc:
                missing_css[js_path.name] = mc

        self.assertEqual(
            missing_scss,
            {},
            f"JS emits explore-* CSS classes missing from _sass/components/_explore.scss: {missing_scss}",
        )
        self.assertEqual(
            missing_css,
            {},
            f"JS emits explore-* CSS classes missing from compiled assets/css/main.css: {missing_css}",
        )


class TestExploreRealArchiveEndToEnd(unittest.TestCase):
    def test_real_archive_pathfinder_event_bridge_and_map_equator(self) -> None:
        gjs_bin = shutil.which("gjs")
        if not gjs_bin:
            self.skipTest("gjs runtime is not installed")
        if not GRAPH_JSON.exists() or not WORLD_JSON.exists():
            self.skipTest("precomputed explore assets are not present")

        script = f"""
const GLib = imports.gi.GLib;
const ByteArray = imports.byteArray;
function readText(path) {{
  const [ok, bytes] = GLib.file_get_contents(path);
  if (!ok) throw new Error("Failed to read " + path);
  return ByteArray.toString(bytes);
}}
const window = globalThis;
const self = globalThis;
for (const s of {json.dumps([str(CORE_JS), str(NETWORK_JS), str(PATHFINDER_JS), str(TIMELINE_JS), str(MAP_JS)])}) {{
  (0, eval)(readText(s));
}}
const rawGraph = JSON.parse(readText({json.dumps(str(GRAPH_JSON))}));
const index = globalThis.LindyExploreCore.buildGraphIndex(rawGraph);
const Pf = globalThis.LindyExplorePathfinder;
const Net = globalThis.LindyExploreNetwork;
const Mp = globalThis.LindyExploreMap;

let disc = null;
let ev = null;
for (const p of rawGraph.nodes) {{
  if (p.type !== "person" || p.lcc || p.slug === "frankie_manning") continue;
  const candDisc = Pf.findConnectionPath(index, "frankie_manning", p.slug, "partner");
  if (candDisc.needsEventFallback && candDisc.eventFallbackAvailable) {{
    const candEv = Pf.findConnectionPath(index, "frankie_manning", p.slug, "event");
    if (candEv.found && candEv.pathNodeIds.some(id => id.startsWith("event_edition:"))) {{
      disc = candDisc;
      ev = candEv;
      break;
    }}
  }}
}}
if (!disc || !ev) {{
  throw new Error("Could not find an event-only bridge pair in real archive");
}}
const url = Pf.buildNetworkPathUrl("/", ev);
const qs = url.split("?")[1] || "";
const qObj = globalThis.LindyExploreCore.parseQuery(qs);
const sub = Net.computeNetworkSubgraph(index, {{ pathTokens: qObj.path, pathMode: qObj.mode }});

const mapZero = Mp.resolveEventLocations(index, {{ alhc: {{ location: "Null Island", lat: 0, lng: 0 }} }});
print(JSON.stringify({{
  discFallback: disc.needsEventFallback && disc.eventFallbackAvailable,
  evFound: ev.found,
  evHops: ev.hops,
  injectedEditions: sub.nodes.filter(n => n.type === "event_edition").length,
  injectedAttendanceEdges: sub.edges.filter(e => e.type === "event_attendance").length,
  equatorMarkerCount: mapZero.markers.filter(m => m.lat === 0 && m.lng === 0).length
}}));
"""
        proc = subprocess.run([gjs_bin, "-c", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"gjs failed:\n{proc.stderr}")
        res = json.loads(proc.stdout)
        self.assertTrue(res["discFallback"])
        self.assertTrue(res["evFound"])
        self.assertGreaterEqual(res["evHops"], 1)
        self.assertGreaterEqual(res["injectedEditions"], 1)
        self.assertGreaterEqual(res["injectedAttendanceEdges"], 2)
        self.assertEqual(res["equatorMarkerCount"], 1)


if __name__ == "__main__":
    unittest.main()
