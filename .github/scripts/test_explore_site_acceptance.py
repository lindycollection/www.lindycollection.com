#!/usr/bin/env python3
"""Black-box acceptance tests for the Option D Multi-Page Archive Exploration Suite."""

from __future__ import annotations

import fnmatch
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SITE_DIR = REPO_ROOT / "_site"

PUBLISHED_EXPLORE_VIEWS = {
    "network": {
        "source": "explore-network.html",
        "permalink": "/explore/network/",
        "root_attr": "data-explore-network",
        "script": "explore-network.js",
    },
    "timeline": {
        "source": "explore-timeline.html",
        "permalink": "/explore/timeline/",
        "root_attr": "data-explore-timeline",
        "script": "explore-timeline.js",
    },
    "pathfinder": {
        "source": "explore-pathfinder.html",
        "permalink": "/explore/pathfinder/",
        "root_attr": "data-explore-pathfinder",
        "script": "explore-pathfinder.js",
    },
}

EXPLORE_VIEWS = {
    **PUBLISHED_EXPLORE_VIEWS,
    "map": {
        "source": "explore-map.html",
        "permalink": "/explore/map/",
        "root_attr": "data-explore-map",
        "script": "explore-map.js",
    },
}


class _HtmlCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[dict[str, str | None]] = []
        self.scripts: list[str] = []
        self.inline_scripts: list[str] = []
        self.ids: set[str] = set()
        self.has_root_attr: set[str] = set()
        self.has_event_locations_script = False
        self._in_nav_explore = False
        self.subnav_links: list[dict[str, str | None]] = []
        self._in_script = False
        self._script_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        el_id = attr_map.get("id")
        if el_id:
            self.ids.add(el_id)
        for view_cfg in EXPLORE_VIEWS.values():
            if view_cfg["root_attr"] in attr_map:
                self.has_root_attr.add(view_cfg["root_attr"])

        if tag == "nav":
            cls = attr_map.get("class") or ""
            if "explore-subnav" in cls.split():
                self._in_nav_explore = True

        if tag == "a":
            href = attr_map.get("href")
            entry = {
                "href": href,
                "class": attr_map.get("class"),
                "aria_current": attr_map.get("aria-current"),
            }
            self.links.append(entry)
            if self._in_nav_explore:
                self.subnav_links.append(entry)

        if tag == "script":
            if "data-explore-event-locations" in attr_map:
                self.has_event_locations_script = True
            src = attr_map.get("src")
            if src:
                self.scripts.append(src)
            else:
                self._in_script = True
                self._script_buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "nav" and self._in_nav_explore:
            self._in_nav_explore = False
        if tag == "script" and self._in_script:
            self._in_script = False
            self.inline_scripts.append("".join(self._script_buf))
            self._script_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_buf.append(data)


def _parse_frontmatter(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.DOTALL)
    if not match:
        return {}, text
    data = yaml.safe_load(match.group(1)) or {}
    return data, match.group(2)


def _is_ignored_by_gitignore(gitignore_text: str, rel_path: str) -> bool:
    rel_path = rel_path.lstrip("/")
    parts = rel_path.split("/")
    ignored = False
    for raw_line in gitignore_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        pattern = line[1:] if negated else line
        anchored = pattern.startswith("/")
        pattern = pattern.lstrip("/")
        dir_only = pattern.endswith("/")
        pattern_clean = pattern.rstrip("/")
        if not pattern_clean:
            continue

        matched = False
        if dir_only:
            for idx in range(1, len(parts)):
                prefix = "/".join(parts[:idx])
                if fnmatch.fnmatch(prefix, pattern_clean) or (
                    "/" not in pattern_clean and fnmatch.fnmatch(parts[idx - 1], pattern_clean)
                ):
                    matched = True
                    break
        elif "/" in pattern_clean or anchored:
            if fnmatch.fnmatch(rel_path, pattern_clean):
                matched = True
            else:
                for idx in range(1, len(parts)):
                    prefix = "/".join(parts[:idx])
                    if fnmatch.fnmatch(prefix, pattern_clean):
                        matched = True
                        break
        else:
            if any(fnmatch.fnmatch(part, pattern_clean) for part in parts):
                matched = True

        if matched:
            ignored = not negated
    return ignored


class TestExploreSourceAcceptance(unittest.TestCase):
    def test_header_has_exactly_nine_nav_links_and_no_explore_clutter(self) -> None:
        header = (REPO_ROOT / "_includes" / "header.html").read_text(encoding="utf-8")
        nav_links = re.findall(r'<a\s+class="header__link"\s+href="([^"]+)"', header)
        self.assertEqual(len(nav_links), 9, f"Expected 9 header nav links, got {nav_links}")
        self.assertNotIn("/explore/", header)
        self.assertNotIn("graph.json", header)
        self.assertNotIn("world-110m.json", header)

    def test_post_layout_and_head_do_not_reference_explore_payloads(self) -> None:
        for rel in ("_layouts/post.html", "_includes/head.html"):
            content = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("graph.json", content, f"{rel} must not reference graph.json")
            self.assertNotIn("world-110m.json", content, f"{rel} must not reference world-110m.json")

    def test_people_and_events_link_to_explore_views(self) -> None:
        people_text = (REPO_ROOT / "people.md").read_text(encoding="utf-8")
        for route in ("/explore/", "/explore/network/", "/explore/timeline/", "/explore/pathfinder/"):
            self.assertIn(route, people_text)

        events_text = (REPO_ROOT / "events.md").read_text(encoding="utf-8")
        for route in ("/explore/", "/explore/network/", "/explore/timeline/"):
            self.assertIn(route, events_text)

    def test_explore_index_hub_source(self) -> None:
        hub_path = REPO_ROOT / "explore.html"
        self.assertTrue(hub_path.is_file(), "Missing explore.html landing page")
        fm, body = _parse_frontmatter(hub_path)
        self.assertEqual(fm.get("layout"), "explore")
        self.assertEqual(fm.get("explore_view"), "index")
        self.assertEqual(fm.get("permalink"), "/explore/")
        for route in ("/explore/network/", "/explore/timeline/", "/explore/pathfinder/"):
            self.assertIn(route, body)
        self.assertIn("explore-hub__card", body)

    def test_map_is_unpublished_until_locations_populated(self) -> None:
        cfg = yaml.safe_load((REPO_ROOT / "_config.yml").read_text(encoding="utf-8")) or {}
        self.assertFalse(cfg.get("explore_map_published", False))
        self.assertIn("explore-map.html", cfg.get("exclude") or [])
        map_fm, _ = _parse_frontmatter(REPO_ROOT / "explore-map.html")
        self.assertIs(map_fm.get("published"), False)
        self.assertIs(map_fm.get("sitemap"), False)

    def test_network_layout_stacks_inspector_below_full_width_graph(self) -> None:
        scss = (REPO_ROOT / "_sass" / "components" / "_explore.scss").read_text(encoding="utf-8")
        m = re.search(r"\.explore-network__layout\s*\{([^}]*)\}", scss, re.DOTALL)
        self.assertIsNotNone(m, "Missing .explore-network__layout rule")
        self.assertIn("minmax(0, 1fr)", m.group(1))
        self.assertNotIn("320px", m.group(1))

    def test_four_independent_explore_pages_exist_without_tab_muxing(self) -> None:
        seen_permalinks: set[str] = set()
        seen_views: set[str] = set()
        for view, cfg in EXPLORE_VIEWS.items():
            page_path = REPO_ROOT / cfg["source"]
            self.assertTrue(page_path.is_file(), f"Missing {cfg['source']}")
            fm, body = _parse_frontmatter(page_path)
            self.assertEqual(fm.get("layout"), "explore")
            self.assertEqual(fm.get("explore_view"), view)
            self.assertEqual(fm.get("permalink"), cfg["permalink"])
            self.assertTrue(str(fm.get("title", "")).strip())
            self.assertIn(cfg["root_attr"], body)
            self.assertNotIn("?tab=", body)
            seen_permalinks.add(fm["permalink"])
            seen_views.add(fm["explore_view"])

        self.assertEqual(len(seen_permalinks), 4)
        self.assertEqual(len(seen_views), 4)

        for js_name in (
            "explore-core.js",
            "explore-network.js",
            "explore-timeline.js",
            "explore-pathfinder.js",
            "explore-map.js",
        ):
            js_text = (REPO_ROOT / "assets" / "js" / js_name).read_text(encoding="utf-8")
            self.assertNotIn("?tab=", js_text)
            self.assertNotIn('"tab"', js_text)

    def test_gitignore_rules_for_explore_assets(self) -> None:
        gitignore_text = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertTrue(
            _is_ignored_by_gitignore(gitignore_text, "assets/explore/graph.json"),
            "assets/explore/graph.json must be ignored by .gitignore",
        )
        self.assertFalse(
            _is_ignored_by_gitignore(gitignore_text, "assets/explore/world-110m.json"),
            "assets/explore/world-110m.json must NOT be ignored by .gitignore",
        )
        self.assertFalse(
            _is_ignored_by_gitignore(gitignore_text, "assets/js/vendor/d3-force.min.js"),
            "assets/js/vendor/d3-force.min.js must NOT be ignored by .gitignore",
        )
        self.assertTrue((REPO_ROOT / "assets" / "explore" / "world-110m.json").is_file())
        self.assertTrue((REPO_ROOT / "assets" / "js" / "vendor" / "d3-force.min.js").is_file())

    def test_zero_ai_generated_event_coordinates_and_no_event_locations_yml(self) -> None:
        self.assertFalse(
            (REPO_ROOT / "_data" / "event_locations.yml").exists(),
            "_data/event_locations.yml must not be populated by AI",
        )
        for event_file in sorted((REPO_ROOT / "_events").glob("*.md")):
            fm, _ = _parse_frontmatter(event_file)
            for forbidden_key in ("lat", "lng", "location"):
                self.assertNotIn(
                    forbidden_key,
                    fm,
                    f"Unexpected {forbidden_key!r} frontmatter in {event_file.name}",
                )


@unittest.skipUnless(SITE_DIR.is_dir(), "Built _site/ directory is required for built-site acceptance checks")
class TestExploreBuiltSiteAcceptance(unittest.TestCase):
    def _parse_site_html(self, rel_path: str) -> tuple[str, _HtmlCollector]:
        target = SITE_DIR / rel_path
        self.assertTrue(target.is_file(), f"Missing built file: {target}")
        html_text = target.read_text(encoding="utf-8")
        self.assertGreater(len(html_text.strip()), 0, f"Empty built file: {target}")
        parser = _HtmlCollector()
        parser.feed(html_text)
        parser.close()
        return html_text, parser

    def test_published_explore_pages_built_and_map_unpublished(self) -> None:
        expected_subnav_hrefs = ["/explore/"] + [cfg["permalink"] for cfg in PUBLISHED_EXPLORE_VIEWS.values()]

        # Geographic map must remain unpublished until event locations are added
        self.assertFalse((SITE_DIR / "explore" / "map" / "index.html").exists())
        sitemap_path = SITE_DIR / "sitemap.xml"
        if sitemap_path.is_file():
            self.assertNotIn("/explore/map/", sitemap_path.read_text(encoding="utf-8"))

        # Verify /explore/ overview hub page
        hub_html, hub_parsed = self._parse_site_html("explore/index.html")
        self.assertEqual([item["href"] for item in hub_parsed.subnav_links], expected_subnav_hrefs)
        self.assertEqual(
            [item["href"] for item in hub_parsed.subnav_links if item["aria_current"] == "page"],
            ["/explore/"],
        )
        hub_card_hrefs = [
            item["href"]
            for item in hub_parsed.links
            if item.get("class") and "explore-hub__card" in item["class"].split()
        ]
        self.assertEqual(hub_card_hrefs, [cfg["permalink"] for cfg in PUBLISHED_EXPLORE_VIEWS.values()])
        self.assertNotIn("/explore/map/", hub_html)
        self.assertNotIn("graph.json", hub_html)
        self.assertFalse(any("explore-core.js" in src for src in hub_parsed.scripts))

        for view, cfg in PUBLISHED_EXPLORE_VIEWS.items():
            rel = f"explore/{view}/index.html"
            html_text, parsed = self._parse_site_html(rel)
            self.assertIn(cfg["root_attr"], parsed.has_root_attr, f"{rel} missing {cfg['root_attr']}")

            subnav_hrefs = [item["href"] for item in parsed.subnav_links]
            self.assertEqual(subnav_hrefs, expected_subnav_hrefs, f"{rel} subnav links mismatch")
            active_links = [
                item["href"] for item in parsed.subnav_links if item["aria_current"] == "page"
            ]
            self.assertEqual(active_links, [cfg["permalink"]], f"{rel} active subnav mismatch")

            self.assertTrue(
                any("/assets/js/explore-core.js" in src for src in parsed.scripts),
                f"{rel} must load explore-core.js",
            )
            self.assertTrue(
                any(f"/assets/js/{cfg['script']}" in src for src in parsed.scripts),
                f"{rel} must load {cfg['script']}",
            )
            for other_view, other_cfg in EXPLORE_VIEWS.items():
                if other_view != view:
                    self.assertFalse(
                        any(other_cfg["script"] in src for src in parsed.scripts),
                        f"{rel} unexpectedly loads {other_cfg['script']}",
                    )

            has_d3 = any("d3-force.min.js" in src for src in parsed.scripts)
            self.assertEqual(has_d3, view == "network", f"{rel} d3-force load mismatch")
            self.assertFalse(
                parsed.has_event_locations_script,
                f"{rel} must not emit data-explore-event-locations script",
            )
            self.assertNotIn("/explore/map/", html_text)
            self.assertIn("/assets/explore/graph.json", html_text)

    def test_non_explore_pages_do_not_reference_graph_or_world_map_json(self) -> None:
        pages_to_check: list[Path] = [
            SITE_DIR / "index.html",
            SITE_DIR / "people" / "index.html",
            SITE_DIR / "events" / "index.html",
        ]
        people_pages = sorted((SITE_DIR / "people").glob("*/index.html"))[:15]
        clip_pages = sorted((SITE_DIR / "clips").glob("*/index.html"))[:15]
        self.assertGreater(len(people_pages), 0)
        self.assertGreater(len(clip_pages), 0)
        pages_to_check.extend(people_pages)
        pages_to_check.extend(clip_pages)

        for page_path in pages_to_check:
            self.assertTrue(page_path.is_file(), f"Missing built page {page_path}")
            content = page_path.read_text(encoding="utf-8")
            self.assertNotIn("graph.json", content, f"{page_path} must not reference graph.json")
            self.assertNotIn("world-110m.json", content, f"{page_path} must not reference world-110m.json")

    def test_zero_hash_placeholders_and_internal_explore_links_resolve(self) -> None:
        pages = [
            "explore/index.html",
            "explore/network/index.html",
            "explore/timeline/index.html",
            "explore/pathfinder/index.html",
            "people/index.html",
            "events/index.html",
        ]
        ids_by_route: dict[str, set[str]] = {}
        links_by_page: dict[str, list[str]] = {}

        for rel in pages:
            _, parsed = self._parse_site_html(rel)
            route = "/" + rel.removesuffix("index.html")
            ids_by_route[route] = parsed.ids
            hrefs: list[str] = []
            for link in parsed.links:
                href = link["href"]
                if href is None:
                    continue
                self.assertNotEqual(href.strip(), "#", f"{rel} contains placeholder href='#'")
                hrefs.append(href)
            links_by_page[rel] = hrefs

        for rel, hrefs in links_by_page.items():
            for href in hrefs:
                split = urlsplit(href)
                if split.scheme or split.netloc:
                    continue
                if not split.path.startswith("/explore/"):
                    continue
                rel_path = split.path.lstrip("/")
                target_file = SITE_DIR / rel_path
                if target_file.is_dir():
                    target_file = target_file / "index.html"
                elif not target_file.exists():
                    target_file = SITE_DIR / rel_path / "index.html"
                self.assertTrue(
                    target_file.is_file(),
                    f"Broken /explore/ link {href!r} on {rel} -> {target_file}",
                )
                if split.fragment and split.path in ids_by_route:
                    self.assertIn(
                        split.fragment,
                        ids_by_route[split.path],
                        f"Missing fragment #{split.fragment} for {href!r} on {rel}",
                    )

    def test_built_explore_assets_present(self) -> None:
        for rel in (
            "assets/explore/graph.json",
            "assets/explore/world-110m.json",
            "assets/js/vendor/d3-force.min.js",
            "assets/js/explore-core.js",
            "assets/js/explore-network.js",
            "assets/js/explore-timeline.js",
            "assets/js/explore-pathfinder.js",
            "assets/js/explore-map.js",
        ):
            target = SITE_DIR / rel
            self.assertTrue(target.is_file(), f"Missing built asset {target}")
            self.assertGreater(target.stat().st_size, 0, f"Empty built asset {target}")


if __name__ == "__main__":
    unittest.main()
