#!/usr/bin/env python3
"""Unit tests for the Explore graph precomputation (`assets/explore/graph.json`)."""

from __future__ import annotations

import functools
import json
import math
import subprocess
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import precompute_data  # noqa: E402


@functools.lru_cache(maxsize=1)
def _get_real_archive() -> precompute_data.Archive:
    return precompute_data._load_archive(REPO_ROOT)


def _bfs_partner_hops(edges: list[dict[str, Any]], start_slug: str, goal_slug: str) -> int | None:
    adj: dict[str, set[str]] = {}
    for edge in edges:
        if edge["type"] != "partner":
            continue
        src = edge["source"].split(":", 1)[1]
        tgt = edge["target"].split(":", 1)[1]
        adj.setdefault(src, set()).add(tgt)
        adj.setdefault(tgt, set()).add(src)
    if start_slug == goal_slug:
        return 0
    if start_slug not in adj or goal_slug not in adj:
        return None
    q = deque([(start_slug, 0)])
    seen = {start_slug}
    while q:
        cur, dist = q.popleft()
        for nxt in sorted(adj.get(cur, ())):
            if nxt == goal_slug:
                return dist + 1
            if nxt not in seen:
                seen.add(nxt)
                q.append((nxt, dist + 1))
    return None


class TestExploreGraphSynthetic(unittest.TestCase):
    def _build_synthetic_archive(self, root: Path) -> None:
        (root / "_people" / "historical_figures").mkdir(parents=True)
        (root / "_events").mkdir()
        (root / "_bands").mkdir()
        (root / "_songs").mkdir()
        (root / "_jazz").mkdir()
        (root / "_routines").mkdir()
        (root / "_aerials").mkdir()
        (root / "_clips").mkdir()
        (root / "_data" / "routines").mkdir(parents=True)

        # People (including redirect + 4-source clip link + historical figure + undated)
        (root / "_people" / "historical_figures" / "frankie.md").write_text(
            "---\ntitle: Frankie Manning\n---\nPioneer.",
            encoding="utf-8",
        )
        (root / "_people" / "alice.md").write_text(
            "---\ntitle: \"Alice \\u2014 Hopper\"\nclips:\n  - rev_clip\n  - mod_clip#seg_alice\n---\n",
            encoding="utf-8",
        )
        (root / "_people" / "bob.md").write_text(
            "---\ntitle: Bob\nbands:\n  - swing_cats\n---\n",
            encoding="utf-8",
        )
        (root / "_people" / "carol.md").write_text("---\ntitle: Carol\n---\n", encoding="utf-8")
        (root / "_people" / "dave.md").write_text("---\ntitle: Dave\n---\n", encoding="utf-8")
        (root / "_people" / "eve.md").write_text("---\ntitle: Eve\n---\n", encoding="utf-8")
        (root / "_people" / "solo_undated.md").write_text("---\ntitle: Solo Undated\n---\n", encoding="utf-8")
        (root / "_people" / "old_alias.md").write_text(
            "---\ntitle: Old Alias\nlayout: redirect\n---\n",
            encoding="utf-8",
        )

        # Events (series with 2 editions + dedicated single edition + milestone + coord overrides)
        (root / "_events" / "ilhc_2014.md").write_text(
            "---\ntitle: ILHC 2014\ncrossref: event\ncrossref_id: ilhc_2014\n---\n",
            encoding="utf-8",
        )
        (root / "_events" / "ilhc_2022.md").write_text(
            "---\ntitle: ILHC 2022\nlocation: New York, USA\nlat: 40.7128\nlng: -74.006\ncrossref: event\ncrossref_id: ilhc_2022\n---\n",
            encoding="utf-8",
        )
        (root / "_events" / "null_island_2010.md").write_text(
            "---\ntitle: Null Island 2010\nlocation: Equator Prime\nlat: 0\nlng: 0.0\n---\n",
            encoding="utf-8",
        )
        (root / "_events" / "bad_coords_2015.md").write_text(
            "---\ntitle: Bad Coords 2015\nlocation: Invalid\nlat: true\nlng: 185.0\n---\n",
            encoding="utf-8",
        )
        (root / "_events" / "bool_lng_2016.md").write_text(
            "---\ntitle: Bool Lng 2016\nlat: 10.0\nlng: false\n---\n",
            encoding="utf-8",
        )
        (root / "_events" / "redirect_ev.md").write_text(
            "---\ntitle: Old Event\nlayout: redirect\n---\n",
            encoding="utf-8",
        )

        # Series locations YAML
        (root / "_data" / "event_locations.yml").write_text(
            "ilhc:\n  location: \"Los Angeles, USA\"\n  lat: 34.0522\n  lng: -118.2437\n"
            "bad_coords:\n  location: \"Bad Series\"\n  lat: 999.0\n  lng: 10.0\n",
            encoding="utf-8",
        )

        # Sparse collections
        (root / "_bands" / "swing_cats.md").write_text(
            "---\ntitle: Swing Cats\npeople:\n  - id: bob\n    role: Drums\n---\n",
            encoding="utf-8",
        )
        (root / "_bands" / "orphan_band.md").write_text(
            "---\ntitle: Orphan Band\nlayout: redirect\n---\n",
            encoding="utf-8",
        )
        (root / "_songs" / "stompin.md").write_text("---\ntitle: Stompin at the Savoy\n---\n", encoding="utf-8")
        (root / "_jazz" / "shorty_george.md").write_text("---\ntitle: Shorty George\n---\n", encoding="utf-8")
        (root / "_routines" / "shim_sham.md").write_text("---\ntitle: Shim Sham\n---\n", encoding="utf-8")
        (root / "_data" / "routines" / "shim_sham.yml").write_text("bars:\n  - Shorty George\n", encoding="utf-8")
        (root / "_aerials" / "pancake.md").write_text("---\ntitle: Pancake\n---\n", encoding="utf-8")

        # Clips:
        # 1. Vintage clip (1941): frankie + alice + custom guest (excluded from canonical people), song + band performers
        (root / "_clips" / "vintage_clip.md").write_text(
            "---\ntitle: Hellzapoppin 1941\nyear: 1941\nclip_type: performance\n"
            "people:\n  - frankie\n  - name: Custom Guest\nperformers:\n  - alice\n  - swing_cats\nsong: stompin\n"
            "routine_sync:\n  routine: shim_sham\n---\n",
            encoding="utf-8",
        )
        # 2. Revival clip (1995): alice (via prec.clips) + bob, at null_island_2010 -> wait year 2010 vs 1995
        (root / "_clips" / "rev_clip.md").write_text(
            "---\ntitle: Revival Jam 1995\nyear: 1995\nclip_type: social\n"
            "people: [bob]\njazz: [shorty_george]\n---\n",
            encoding="utf-8",
        )
        # 3. Modern clip (2014): segmented, disjoint segments!
        #    seg_alice (1:00-1:20) has alice (via prec.clips #seg_alice) + bob + pancake (inner_pancake 1:05-1:10)
        #    seg_carol (1:25-1:40) has carol + dave (so carol-dave is a smaller component, NOT paired with alice/bob)
        (root / "_clips" / "mod_clip.md").write_text(
            "---\ntitle: ILHC Finals\nevent: ilhc_2014\nclip_type: competition\n"
            "segments:\n"
            "  - id: seg_alice\n    start_time: '1:00'\n    end_time: '1:20'\n    people: [bob]\n"
            "  - id: inner_pancake\n    start_time: '1:05'\n    end_time: '1:10'\n    aerials: [pancake]\n"
            "  - id: seg_carol\n    start_time: '1:25'\n    end_time: '1:40'\n    people: [carol, dave]\n"
            "---\n",
            encoding="utf-8",
        )
        # 4. Modern clip 2022: eve + frankie at ilhc_2022
        (root / "_clips" / "ilhc22_clip.md").write_text(
            "---\ntitle: ILHC 2022 Showcase\nevent: ilhc_2022\nclip_type: performance\n"
            "people: [frankie, eve]\nperformers: [bob, swing_cats]\nsong: stompin\n---\n",
            encoding="utf-8",
        )
        # 5. Revival clip 1998: bob + eve (connects alice-bob-eve-frankie => LCC = 4)
        (root / "_clips" / "rev2_clip.md").write_text(
            "---\ntitle: Revival Duet 1998\nyear: 1998\nclip_type: social\n"
            "people: [bob, eve]\n---\n",
            encoding="utf-8",
        )
        # 6. Undated clip with solo_undated only
        (root / "_clips" / "undated_clip.md").write_text(
            "---\ntitle: Undated Practice\npeople: [solo_undated]\n---\n",
            encoding="utf-8",
        )
        # 7. Unpublished clip (must be excluded everywhere)
        (root / "_clips" / "draft_clip.md").write_text(
            "---\ntitle: Secret Draft\npublished: false\npeople: [carol, alice]\n---\n",
            encoding="utf-8",
        )

    def test_synthetic_schema_parity_locations_lcc_and_sparse_edges(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            out_dir = Path(tmp) / "explore_out"
            self._build_synthetic_archive(root)

            graph = precompute_data.generate_explore_graph(root, out_dir=out_dir)

            graph_path = out_dir / "graph.json"
            self.assertTrue(graph_path.is_file())
            raw_txt = graph_path.read_text(encoding="utf-8")
            parsed = json.loads(raw_txt)
            # SafeYAML / Psych compatibility check
            self.assertEqual(parsed, yaml.load(raw_txt, Loader=precompute_data._YAML_LOADER))
            # Isolated out_dir must never write to root/_data
            self.assertFalse((root / "_data" / "entity_index.json").exists())
            self.assertFalse((root / "_data" / "person_partners.json").exists())

            self.assertEqual(set(parsed.keys()), {"meta", "nodes", "edges", "clips"})
            meta = parsed["meta"]
            self.assertEqual(meta["version"], 1)
            self.assertEqual(meta["year_range"], {"min": 1941, "max": 2022})
            self.assertEqual(
                meta["era_bounds"],
                {"vintage_max": 1989, "revival_min": 1990, "revival_max": 2009, "modern_min": 2010},
            )
            self.assertEqual(meta["counts"]["people"], 7)  # old_alias redirect excluded
            self.assertEqual(meta["counts"]["clips"], 6)  # draft_clip excluded
            self.assertEqual(meta["counts"]["event_editions"], 5)
            self.assertEqual(meta["counts"]["event_series"], 4)  # ilhc, null_island, bad_coords, bool_lng
            self.assertEqual(meta["counts"]["lcc_size"], 4)  # alice, bob, eve, frankie
            self.assertEqual(meta["counts"]["components"], 2)  # LCC (4) + {carol, dave} (2)
            self.assertEqual(meta["counts"]["partner_edges"], 4)  # (alice,bob), (bob,eve), (eve,frankie), (carol,dave)

            nodes_by_id = {n["id"]: n for n in parsed["nodes"]}
            # Sorted deterministically by (type, id)
            self.assertEqual(
                [(n["type"], n["id"]) for n in parsed["nodes"]],
                sorted((n["type"], n["id"]) for n in parsed["nodes"]),
            )
            self.assertNotIn("person:old_alias", nodes_by_id)
            self.assertNotIn("band:orphan_band", nodes_by_id)
            self.assertNotIn("event_edition:redirect_ev", nodes_by_id)

            # Person fields: era, LCC, comp_id, has_timeline, 4-source clip parity
            alice = nodes_by_id["person:alice"]
            self.assertEqual(alice["clip_count"], 3)  # vintage_clip (performer), rev_clip (prec.clips), mod_clip (prec.clips#seg)
            self.assertEqual(alice["years"], [1941, 1995, 2014])
            self.assertEqual(alice["era"], "revival")  # median of [1941, 1995, 2014] is 1995
            self.assertTrue(alice["lcc"])
            self.assertEqual(alice["comp_id"], 0)
            self.assertTrue(alice["has_timeline"])
            self.assertEqual(alice["partner_count"], 1)
            self.assertEqual(alice["event_count"], 1)
            self.assertEqual(alice["event_series"], ["ilhc"])

            frankie = nodes_by_id["person:frankie"]
            self.assertTrue(frankie["historical_figure"])
            self.assertEqual(frankie["years"], [1941, 2022])
            # median of [1941, 2022] is 1981.5 <= 1989 -> vintage
            self.assertEqual(frankie["era"], "vintage")

            eve = nodes_by_id["person:eve"]
            self.assertEqual(eve["era"], "modern")
            self.assertTrue(eve["has_timeline"])  # 2 dated clips: 1998, 2022

            solo = nodes_by_id["person:solo_undated"]
            self.assertEqual(solo["era"], "undated")
            self.assertIsNone(solo["min_year"])
            self.assertIsNone(solo["max_year"])
            self.assertFalse(solo["lcc"])
            self.assertEqual(solo["comp_id"], -1)
            self.assertFalse(solo["has_timeline"])

            carol = nodes_by_id["person:carol"]
            self.assertFalse(carol["lcc"])
            self.assertEqual(carol["comp_id"], 1)  # smaller component

            # Location resolution precedence & validation
            ilhc_series = nodes_by_id["event_series:ilhc"]
            self.assertEqual(ilhc_series["location"], "Los Angeles, USA")
            self.assertAlmostEqual(ilhc_series["lat"], 34.0522)
            self.assertAlmostEqual(ilhc_series["lng"], -118.2437)
            self.assertEqual(ilhc_series["edition_ids"], ["ilhc_2014", "ilhc_2022"])
            self.assertEqual(ilhc_series["url"], "")

            ilhc_14 = nodes_by_id["event_edition:ilhc_2014"]
            self.assertEqual(ilhc_14["location"], "Los Angeles, USA")  # inherited from series
            self.assertAlmostEqual(ilhc_14["lat"], 34.0522)

            ilhc_22 = nodes_by_id["event_edition:ilhc_2022"]
            self.assertEqual(ilhc_22["location"], "New York, USA")  # frontmatter override
            self.assertAlmostEqual(ilhc_22["lat"], 40.7128)
            self.assertAlmostEqual(ilhc_22["lng"], -74.006)

            null_island = nodes_by_id["event_edition:null_island_2010"]
            self.assertEqual(null_island["lat"], 0.0)  # 0 / 0.0 valid
            self.assertEqual(null_island["lng"], 0.0)
            self.assertEqual(nodes_by_id["event_series:null_island"]["url"], "/events/null_island_2010/")

            bad_coords = nodes_by_id["event_edition:bad_coords_2015"]
            self.assertIsNone(bad_coords["lat"])  # bool/out-of-range rejected
            self.assertIsNone(bad_coords["lng"])

            bool_lng = nodes_by_id["event_edition:bool_lng_2016"]
            self.assertIsNone(bool_lng["lat"])  # partial/bool rejected -> both None
            self.assertIsNone(bool_lng["lng"])

            # Edges: deduplicated, sorted by (type, source, target), canonical partner ordering a < b
            edges = parsed["edges"]
            edge_keys = [(e["type"], e["source"], e["target"]) for e in edges]
            self.assertEqual(len(edge_keys), len(set(edge_keys)))
            self.assertEqual(edge_keys, sorted(edge_keys))

            edges_by_key = {(e["type"], e["source"], e["target"]): e for e in edges}
            # Disjoint segments in mod_clip must NOT pair alice with carol or bob with dave
            self.assertNotIn(("partner", "person:alice", "person:carol"), edges_by_key)
            self.assertNotIn(("partner", "person:bob", "person:dave"), edges_by_key)
            self.assertIn(("partner", "person:alice", "person:bob"), edges_by_key)
            self.assertEqual(edges_by_key[("partner", "person:alice", "person:bob")]["clips"], ["mod_clip", "rev_clip"])

            # Event edges
            self.assertIn(("event_attendance", "person:alice", "event_edition:ilhc_2014"), edges_by_key)
            self.assertIn(("event_series_attendance", "person:alice", "event_series:ilhc"), edges_by_key)
            self.assertEqual(edges_by_key[("edition_of", "event_edition:ilhc_2014", "event_series:ilhc")]["weight"], 1)

            # Sparse edges
            self.assertIn(("band_member", "person:bob", "band:swing_cats"), edges_by_key)
            self.assertIn(("performed_song", "person:alice", "song:stompin"), edges_by_key)
            self.assertIn(("performed_song", "band:swing_cats", "song:stompin"), edges_by_key)
            self.assertIn(("jazz_clip", "person:alice", "jazz:shorty_george"), edges_by_key)
            self.assertIn(("routine_clip", "person:alice", "routine:shim_sham"), edges_by_key)
            self.assertIn(("aerial_clip", "person:alice", "aerial:pancake"), edges_by_key)
            self.assertIn(("aerial_clip", "person:bob", "aerial:pancake"), edges_by_key)
            # Carol is in disjoint segment seg_carol -> must NOT link to pancake
            self.assertNotIn(("aerial_clip", "person:carol", "aerial:pancake"), edges_by_key)

            # Non-canonical custom name excluded from clip.people
            self.assertEqual(parsed["clips"]["vintage_clip"]["people"], ["alice", "frankie"])

    def test_main_cli_explore_out_dir_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            out_dir = Path(tmp) / "data_out"
            explore_dir = Path(tmp) / "custom_explore"
            self._build_synthetic_archive(root)

            precompute_data.main(
                [
                    "--project-dir",
                    str(root),
                    "--out-dir",
                    str(out_dir),
                    "--explore-out-dir",
                    str(explore_dir),
                    "--skip-css",
                ]
            )
            self.assertTrue((explore_dir / "graph.json").is_file())
            self.assertFalse((out_dir / "explore" / "graph.json").exists())
            self.assertFalse((root / "assets" / "explore" / "graph.json").exists())

            # Without --explore-out-dir, --out-dir redirects explore to <out_dir>/explore
            precompute_data.main(["--project-dir", str(root), "--out-dir", str(out_dir), "--skip-css"])
            self.assertTrue((out_dir / "explore" / "graph.json").is_file())
            self.assertFalse((root / "assets" / "explore" / "graph.json").exists())


class TestExploreGraphRealArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_arc = _get_real_archive()

    def test_real_archive_invariants_and_gitignore(self):
        gitignore_lines = {
            line.strip()
            for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        self.assertIn("assets/explore/graph.json", gitignore_lines)
        self.assertNotIn("assets/explore/world-110m.json", gitignore_lines)
        self.assertNotIn("assets/explore/", gitignore_lines)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "explore"
            graph = precompute_data.generate_explore_graph(REPO_ROOT, archive=self.real_arc, out_dir=out_dir)
            raw_txt = (out_dir / "graph.json").read_text(encoding="utf-8")
            self.assertEqual(json.loads(raw_txt), yaml.load(raw_txt, Loader=precompute_data._YAML_LOADER))

        counts = graph["meta"]["counts"]
        people_nodes = [n for n in graph["nodes"] if n["type"] == "person"]
        partner_edges = [e for e in graph["edges"] if e["type"] == "partner"]
        series_nodes = [n for n in graph["nodes"] if n["type"] == "event_series"]
        edition_nodes = [n for n in graph["nodes"] if n["type"] == "event_edition"]

        # Resilient lower bounds + exact internal consistency invariants (archive grows with new tagging batches)
        self.assertGreaterEqual(counts["people"], 1200)
        self.assertEqual(counts["people"], len(people_nodes))
        self.assertGreaterEqual(counts["partner_edges"], 1100)
        self.assertEqual(counts["partner_edges"], len(partner_edges))
        self.assertGreaterEqual(counts["lcc_size"], 450)
        self.assertEqual(counts["lcc_size"], sum(1 for n in people_nodes if n["lcc"]))
        self.assertGreaterEqual(counts["components"], 1)
        self.assertGreaterEqual(counts["event_series"], 40)
        self.assertEqual(counts["event_series"], len(series_nodes))
        self.assertGreaterEqual(counts["event_editions"], 280)
        self.assertEqual(counts["event_editions"], len(edition_nodes))
        self.assertGreaterEqual(counts["clips"], 9400)
        self.assertEqual(counts["clips"], len(graph["clips"]))
        self.assertLessEqual(graph["meta"]["year_range"]["min"], 1940)
        self.assertGreaterEqual(graph["meta"]["year_range"]["max"], 2026)

        self.assertGreaterEqual(sum(1 for n in people_nodes if n["partner_count"] > 0), 1100)
        self.assertGreaterEqual(sum(1 for n in people_nodes if n["has_timeline"]), 450)

        # Zero fabricated event coordinates until human-authored locations exist
        event_nodes = [n for n in graph["nodes"] if n["type"] in ("event_series", "event_edition")]
        for ev in event_nodes:
            if ev["lat"] is not None or ev["lng"] is not None:
                self.assertIsNotNone(ev["lat"])
                self.assertIsNotNone(ev["lng"])
                self.assertTrue(math.isfinite(ev["lat"]))
                self.assertTrue(math.isfinite(ev["lng"]))
        if not (REPO_ROOT / "_data" / "event_locations.yml").is_file():
            self.assertEqual(sum(1 for ev in event_nodes if ev["lat"] is not None), 0)

        # Verified partner pathfinder connectivity bounds
        fm_to_remy = _bfs_partner_hops(graph["edges"], "frankie_manning", "remy_kouame")
        self.assertIsNotNone(fm_to_remy)
        self.assertLessEqual(fm_to_remy, 2)
        al_to_skye = _bfs_partner_hops(graph["edges"], "al_minns", "skye_humphries")
        self.assertIsNotNone(al_to_skye)
        self.assertLessEqual(al_to_skye, 3)


if __name__ == "__main__":
    unittest.main()
