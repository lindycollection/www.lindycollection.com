#!/usr/bin/env python3
"""Unit tests for site-wide precomputed data indices and SCSS compilation."""

from __future__ import annotations

import functools
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sys
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import precompute_data  # noqa: E402


@functools.lru_cache(maxsize=1)
def _get_real_archive() -> precompute_data.Archive:
    return precompute_data._load_archive(REPO_ROOT)


class TestPrecomputeEntityIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_arc = _get_real_archive()

    def test_synthetic_entity_index_published_filter_containment_and_frontmatter_edge_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_people" / "historical_figures").mkdir(parents=True)
            (root / "_aerials").mkdir()
            (root / "_events").mkdir()
            (root / "_routines").mkdir()
            (root / "_data" / "routines").mkdir(parents=True)
            (root / "_clips").mkdir()

            (root / "_people" / "alice.md").write_text(
                "---\ntitle: \"Alice --- Lindy Hopper\"\nclips:\n  - valid_clip\n  - typo_nonexistent\n  - unpub_clip\n---\nAlice bio.",
                encoding="utf-8",
            )
            (root / "_people" / "historical_figures" / "cab.md").write_text(
                "---\ntitle: Cab\ncategories: [musician]\n---\nBandleader.",
                encoding="utf-8",
            )
            (root / "_aerials" / "pancake.md").write_text("---\ntitle: Pancake\n---\n", encoding="utf-8")
            (root / "_events" / "ilhc.md").write_text(
                "---\ntitle: ILHC\ncrossref: event\ncrossref_id: ilhc_2024\n---\n",
                encoding="utf-8",
            )
            (root / "_routines" / "shim_sham.md").write_text("---\ntitle: Shim Sham\n---\n", encoding="utf-8")
            (root / "_data" / "routines" / "shim_sham.yml").write_text("bars:\n  - Tacky Annie\n", encoding="utf-8")

            (root / "_clips" / "valid_clip.md").write_text(
                "---\ntitle: Finals\nyoutube_id: YT111\nevent: ilhc_2024\n"
                "routine_sync:\n  routine: shim_sham\n"
                "subclips:\n"
                "  - id: untimed_note\n    people: [cab]\n"
                "  - id: spot1\n    start_time: '1:00'\n    end_time: '1:20'\n    people:\n      - name: Alice\n"
                "  - id: inner_move\n    start_time: '1:05'\n    end_time: '1:10'\n    aerials: [pancake]\n"
                "---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "unpub_clip.md").write_text(
                "---\ntitle: Unpublished\npublished: false\npeople: [alice]\n---\n",
                encoding="utf-8",
            )

            arc = precompute_data._load_archive(root)
            self.assertEqual(arc.entities["people/alice"].title, "Alice --- Lindy Hopper")

            idx = precompute_data.generate_entity_index(root, archive=arc)
            alice_ent = idx["people/alice"]
            self.assertEqual(alice_ent["clips"], ["valid_clip"])
            self.assertEqual(alice_ent["clip_count"], 1)
            self.assertEqual(alice_ent["media_count"], 2)
            # Alice inherits inner_move (strictly inside spot1), NOT untimed_note
            self.assertEqual([s["id"] for s in alice_ent["segments_by_clip"]["valid_clip"]], ["spot1", "inner_move"])
            self.assertEqual(alice_ent["thumb_youtube_id"], "YT111")

            # Untimed note segment must NOT act as an outer container for timed highlights
            self.assertEqual([s["id"] for s in idx["people/cab"]["segments_by_clip"]["valid_clip"]], ["untimed_note"])

            self.assertEqual(idx["events/ilhc"]["clips"], ["valid_clip"])
            self.assertTrue(idx["routines/shim_sham"]["has_choreography"])
            self.assertTrue(idx["routines/shim_sham"]["has_sync"])
            self.assertIn("people", idx["_category_filters"])
            self.assertEqual(len(idx["_category_filters"]["people"]["pills"]), 2)

            # Duplicate stem across subdirectories must raise ValueError
            (root / "_people" / "cab.md").write_text("---\ntitle: Duplicate Cab\n---\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                precompute_data._load_archive(root)

    def test_real_archive_entity_index_invariants(self):
        with tempfile.TemporaryDirectory() as tmp:
            ent_idx = precompute_data.generate_entity_index(REPO_ROOT, archive=self.real_arc, out_dir=Path(tmp))

        irina = ent_idx["people/irina_amzashvili"]
        seg_ids = [s["id"] for s in irina["segments_by_clip"]["ch_2024_olf"]]
        self.assertIn("irina_rafal_spot_1", seg_ids)
        self.assertIn("pancake", seg_ids)

        for rkey, exp_bars in (("routines/shim_sham", 40), ("routines/doin_the_jive", 46)):
            rent = ent_idx[rkey]
            self.assertTrue(rent["has_choreography"])
            self.assertTrue(rent["has_sync"])
            self.assertEqual(rent["choreography_bars"], exp_bars)
            self.assertGreater(len(rent["sync_clips"]), 0)
            for sc in rent["sync_clips"]:
                self.assertTrue(sc["slug"])
                self.assertTrue(sc["title"])
                self.assertTrue(sc["url"])
                self.assertIn(sc["slug"], self.real_arc.clips_by_slug)

        cab = ent_idx["people/cab_calloway"]
        self.assertTrue(cab["is_historical_figure"])
        self.assertEqual(cab["categories"], ["musician"])

        # All indexed clips on frankie_manning must exist in published archive clips
        frankie = ent_idx["people/frankie_manning"]
        for cslug in frankie["clips"]:
            self.assertIn(cslug, self.real_arc.clips_by_slug)

        # Card index sort_rank must rank by (-media_count, -clip_count, -segment_count, folded title, stem)
        for col in ("people", "aerials", "routines", "jazz", "historical_clips", "events"):
            recs = self.real_arc.by_col[col]
            by_rank = sorted(recs, key=lambda r: ent_idx[r.key]["sort_rank"])
            ranks = [ent_idx[r.key]["sort_rank"] for r in by_rank]
            self.assertEqual(ranks, [f"{i:06d}" for i in range(len(recs))])
            keys = [
                (
                    -int(ent_idx[r.key].get("media_count", 0)),
                    -int(ent_idx[r.key].get("clip_count", 0)),
                    -int(ent_idx[r.key].get("segment_count", 0)),
                    precompute_data._fold_sort_title(r.title),
                    r.title.casefold(),
                    r.title,
                    r.stem,
                )
                for r in by_rank
            ]
            self.assertEqual(keys, sorted(keys))

        # Card index name_sort_rank must rank by folded title then tiebreakers
        for col in ("people", "aerials", "routines", "jazz", "historical_clips", "events", "bands", "songs"):
            recs = self.real_arc.by_col[col]
            by_name_rank = sorted(recs, key=lambda r: ent_idx[r.key]["name_sort_rank"])
            name_ranks = [ent_idx[r.key]["name_sort_rank"] for r in by_name_rank]
            self.assertEqual(name_ranks, [f"{i:06d}" for i in range(len(recs))])
            name_keys = [precompute_data._entity_name_sort_key(r, ent_idx[r.key]) for r in by_name_rank]
            self.assertEqual(name_keys, sorted(name_keys))

    def test_entity_card_sort_rank_appearances_clip_tiebreakers_and_diacritics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_people").mkdir()
            (root / "_clips").mkdir()

            people_specs = [
                ("zoe_most_segs", "Zoe Segs"),       # 2 clips, 5 segs across 2 clips => 5 appearances
                ("bob_four_clips", "Bob Clips"),     # 4 whole clips => 4 appearances (clip_count=4)
                ("amy_mixed_four", "Amy Mixed"),     # 1 whole clip + 3 segs in 1 clip => 4 appearances (clip_count=2)
                ("aurelien", "Aurélien"),            # 0 clips => alphabetical before Azure
                ("azure", "Azure"),                  # 0 clips => alphabetical after Aurélien
            ]
            for stem, title in people_specs:
                (root / "_people" / f"{stem}.md").write_text(f"---\ntitle: {title}\n---\n", encoding="utf-8")

            for i in range(1, 5):
                people = ["bob_four_clips"] + (["amy_mixed_four"] if i == 1 else [])
                (root / "_clips" / f"whole_{i}.md").write_text(
                    f"---\ntitle: Whole {i}\npeople: [{', '.join(people)}]\n---\n",
                    encoding="utf-8",
                )
            (root / "_clips" / "jam_a.md").write_text(
                "---\ntitle: Jam A\nsegments:\n"
                "  - id: s1\n    start_time: 10\n    end_time: 20\n    people: [zoe_most_segs]\n"
                "  - id: s2\n    start_time: 30\n    end_time: 40\n    people: [zoe_most_segs]\n"
                "  - id: s3\n    start_time: 50\n    end_time: 60\n    people: [zoe_most_segs, amy_mixed_four]\n"
                "  - id: s4\n    start_time: 70\n    end_time: 80\n    people: [amy_mixed_four]\n"
                "  - id: s5\n    start_time: 90\n    end_time: 100\n    people: [amy_mixed_four]\n"
                "---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "jam_b.md").write_text(
                "---\ntitle: Jam B\nsegments:\n"
                "  - id: b1\n    start_time: 5\n    end_time: 15\n    people: [zoe_most_segs]\n"
                "  - id: b2\n    start_time: 25\n    end_time: 35\n    people: [zoe_most_segs]\n"
                "---\n",
                encoding="utf-8",
            )

            arc = precompute_data._load_archive(root)
            idx = precompute_data.generate_entity_index(root, archive=arc)
            self.assertEqual(idx["people/zoe_most_segs"]["media_count"], 5)
            self.assertEqual(idx["people/bob_four_clips"]["media_count"], 4)
            self.assertEqual(idx["people/amy_mixed_four"]["media_count"], 4)
            self.assertNotIn("media_count", idx["people/aurelien"])

            ordered_stems = [
                r.stem for r in sorted(arc.by_col["people"], key=lambda r: idx[r.key]["sort_rank"])
            ]
            self.assertEqual(
                ordered_stems,
                ["zoe_most_segs", "bob_four_clips", "amy_mixed_four", "aurelien", "azure"],
            )

            name_ordered_stems = [
                r.stem for r in sorted(arc.by_col["people"], key=lambda r: idx[r.key]["name_sort_rank"])
            ]
            self.assertEqual(
                name_ordered_stems,
                ["amy_mixed_four", "aurelien", "azure", "bob_four_clips", "zoe_most_segs"],
            )


class TestPrecomputeBacklinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_arc = _get_real_archive()

    def test_synthetic_backlinks_leaf_yaml_matching_solo_jazz_links_and_pruning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_jazz").mkdir()
            (root / "_routines").mkdir()
            (root / "_data" / "routines").mkdir(parents=True)
            (root / "_people").mkdir()
            (root / "_clips").mkdir()

            # Move named "note" must NOT false-match YAML dict key `note:` unless used as a leaf value
            (root / "_jazz" / "note.md").write_text("---\ntitle: Note\n---\n", encoding="utf-8")
            (root / "_jazz" / "boogie_back.md").write_text("---\ntitle: Boogie Back\n---\n", encoding="utf-8")
            (root / "_routines" / "shim_sham.md").write_text(
                "---\ntitle: Shim Sham\n---\nIncludes [Boogie](/solo_jazz/boogie_back/).",
                encoding="utf-8",
            )
            (root / "_data" / "routines" / "shim_sham.yml").write_text(
                "bars:\n  - move: Boogie Back\n    note: Clap on 8\n",
                encoding="utf-8",
            )
            (root / "_people" / "alice.md").write_text("---\ntitle: Alice\n---\n", encoding="utf-8")
            (root / "_clips" / "demo.md").write_text(
                "---\ntitle: Demo\npeople:\n  - id: alice\n    role: Leader\n  - guest_dancer\n---\n",
                encoding="utf-8",
            )

            bl = precompute_data.generate_backlinks(root)
            self.assertNotIn("jazz/note", bl)
            self.assertEqual(bl["jazz/boogie_back"]["refs"], [{"url": "/routines/shim_sham/", "title": "Shim Sham", "collection": "routines"}])
            self.assertNotIn("refs", bl["clips/demo"])
            self.assertEqual(
                bl["clips/demo"]["people"],
                [
                    {"title": "Alice", "url": "/people/alice/", "role": "Leader"},
                    {"title": "Guest Dancer"},
                ],
            )

    def test_real_archive_backlinks_invariants(self):
        with tempfile.TemporaryDirectory() as tmp:
            bl = precompute_data.generate_backlinks(REPO_ROOT, archive=self.real_arc, out_dir=Path(tmp))
        fc_people = [p["title"] for p in bl["clips/frankie_chazz_shim_sham"]["people"]]
        self.assertIn("Frankie Manning", fc_people)
        self.assertIn("Chazz Young", fc_people)
        shim_refs = {r["url"] for r in bl["routines/shim_sham"]["refs"]}
        self.assertIn("/historical_figures/leonard_reed/", shim_refs)
        boogie_refs = {r["url"] for r in bl["jazz/boogie_back"]["refs"]}
        self.assertIn("/routines/shim_sham/", boogie_refs)


class TestPrecomputeHomepageShowcase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_arc = _get_real_archive()

    def test_parenthesized_markdown_links_and_homepage_showcase_schema(self):
        excerpt = precompute_data._strip_markdown_excerpt(
            "[Leon James Wikipedia](https://en.wikipedia.org/wiki/Leon_James_(dancer)#Bio) A member of Whitey's Lindy Hoppers.",
            "Leon James",
        )
        self.assertEqual(excerpt, "Leon James Wikipedia A member of Whitey's Lindy Hoppers.")
        self.assertNotIn("Wikipedia)", excerpt)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            ent_idx = precompute_data.generate_entity_index(REPO_ROOT, archive=self.real_arc, out_dir=out)
            hs = precompute_data.generate_homepage_showcase(
                REPO_ROOT, archive=self.real_arc, entity_index=ent_idx, out_dir=out
            )

        self.assertEqual(set(hs["spotlights"].keys()), {"jazz", "historical_figures", "routines"})
        expected_cats = 7 + int(hs["has_bands"]) + int(hs["has_songs"])
        self.assertEqual(hs["total_categories"], expected_cats)
        self.assertGreater(hs["total_pages"], 500)
        self.assertGreater(hs["indexed_pages"], 150)
        self.assertLess(hs["indexed_pages"], hs["total_pages"])
        self.assertEqual(sum(hs["indexed_counts"].values()), hs["indexed_pages"])
        for cat in hs["categories"]:
            counted = sum(1 for tp in cat["topics"] if tp.get("indexed"))
            self.assertEqual(cat["indexed_topic_count"], counted)
            self.assertEqual(hs["indexed_counts"][cat["key"]], counted)
            if cat["key"] not in ("bands", "songs"):
                self.assertGreater(counted, 0, f"Expected at least one indexed page in {cat['key']}")
            else:
                self.assertGreaterEqual(counted, 0)
        for fig in hs["spotlights"]["historical_figures"]:
            self.assertNotIn("Wikipedia)", fig.get("excerpt", ""))
            self.assertNotIn("choreography", fig)

        inc_txt = (REPO_ROOT / "_includes" / "homepage_showcase.html").read_text(encoding="utf-8")
        self.assertIn("replace: '</', '<\\/'", inc_txt)
        self.assertIn('.showcase-tag[data-indexed="1"]', inc_txt)

    def test_homepage_showcase_indexed_filtering_thresholds_overrides_and_lucky_selector_js(self):
        prose_22 = " ".join(f"word{i}" for i in range(22))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_config.yml").write_text(
                "seo_min_prose_words: 20\nseo_min_clips_or_segments: 3\nseo_min_clip_refs_or_segments: 2\n",
                encoding="utf-8",
            )
            (root / "_people").mkdir()
            (root / "_aerials").mkdir()
            (root / "_jazz").mkdir()
            (root / "_clips").mkdir()

            (root / "_people" / "stub_one_clip.md").write_text("---\ntitle: Stub Dancer\n---\n", encoding="utf-8")
            (root / "_people" / "rich_prose.md").write_text(
                f"---\ntitle: Rich Prose Dancer\n---\n{prose_22}\n",
                encoding="utf-8",
            )
            (root / "_people" / "three_segs.md").write_text("---\ntitle: Three Segs Dancer\n---\n", encoding="utf-8")
            (root / "_people" / "forced_noindex.md").write_text(
                f"---\ntitle: Forced Noindex\nnoindex: true\n---\n{prose_22}\n",
                encoding="utf-8",
            )
            (root / "_people" / "forced_index.md").write_text(
                "---\ntitle: Forced Index\nnoindex: false\n---\n",
                encoding="utf-8",
            )
            (root / "_people" / "excluded_sitemap.md").write_text(
                f"---\ntitle: Excluded Sitemap\nsitemap: false\n---\n{prose_22}\n",
                encoding="utf-8",
            )
            (root / "_aerials" / "stub_aerial.md").write_text("---\ntitle: Stub Aerial\n---\n", encoding="utf-8")
            (root / "_jazz" / "boogie_back.md").write_text(
                f"---\ntitle: Boogie Back\n---\n{prose_22}\n",
                encoding="utf-8",
            )
            (root / "_clips" / "c1.md").write_text(
                "---\ntitle: Clip 1\nyoutube_id: YT1\npeople: [stub_one_clip, rich_prose, forced_noindex, forced_index, excluded_sitemap]\n"
                "aerials: [stub_aerial]\njazz: [boogie_back]\n"
                "segments:\n"
                "  - id: s1\n    start_time: 5\n    end_time: 10\n    people: [three_segs]\n"
                "  - id: s2\n    start_time: 15\n    end_time: 20\n    people: [three_segs]\n"
                "  - id: s3\n    start_time: 25\n    end_time: 30\n    people: [three_segs]\n"
                "---\n",
                encoding="utf-8",
            )

            out = root / "_out"
            arc = precompute_data._load_archive(root)
            ent_idx = precompute_data.generate_entity_index(root, archive=arc, out_dir=out)
            hs = precompute_data.generate_homepage_showcase(root, archive=arc, entity_index=ent_idx, out_dir=out)

        by_cat = {c["key"]: c for c in hs["categories"]}
        people_topics = {t["url"]: bool(t.get("indexed")) for t in by_cat["people"]["topics"]}
        self.assertEqual(
            people_topics,
            {
                "/people/excluded_sitemap/": False,
                "/people/forced_index/": True,
                "/people/forced_noindex/": False,
                "/people/rich_prose/": True,
                "/people/stub_one_clip/": False,
                "/people/three_segs/": True,
            },
        )
        self.assertEqual(hs["indexed_counts"]["people"], 3)
        self.assertEqual(hs["indexed_counts"]["aerials"], 0)
        self.assertEqual(hs["indexed_counts"]["jazz"], 1)
        self.assertEqual(hs["indexed_pages"], 4)

        node_bin = shutil.which("node") or shutil.which("nodejs")
        gjs_bin = shutil.which("gjs")
        if not node_bin and not gjs_bin:
            return

        inc_txt = (REPO_ROOT / "_includes" / "homepage_showcase.html").read_text(encoding="utf-8")
        lucky_script = inc_txt.rsplit("<script>", 1)[1].split("</script>", 1)[0]
        js_harness = f"""
        var listeners = {{}};
        var btns = ["people", "aerials", "jazz", "all"].map(function(cat) {{
          return {{
            getAttribute: function(n) {{ return n === "data-lucky" ? cat : null; }},
            addEventListener: function(ev, fn) {{ if (ev === "click") listeners[cat] = fn; }}
          }};
        }});
        var allTags = [
          {{ cat: "people", href: "/people/stub_one_clip/", indexed: false }},
          {{ cat: "people", href: "/people/rich_prose/", indexed: true }},
          {{ cat: "people", href: "/people/forced_noindex/", indexed: false }},
          {{ cat: "people", href: "/people/three_segs/", indexed: true }},
          {{ cat: "aerials", href: "/aerials/stub_aerial/", indexed: false }},
          {{ cat: "jazz", href: "/jazz/boogie_back/", indexed: true }}
        ].map(function(t) {{
          return {{
            cat: t.cat,
            indexed: t.indexed,
            getAttribute: function(n) {{ return n === "href" ? t.href : (n === "data-indexed" && t.indexed ? "1" : null); }}
          }};
        }});
        var document = {{
          querySelectorAll: function(sel) {{
            if (sel === "[data-lucky]") return btns;
            if (sel === '.showcase-tag[data-indexed="1"]') return allTags.filter(function(t) {{ return t.indexed; }});
            var m = sel.match(/^\\.showcase-section\\[data-category="([^"]+)"\\] \\.showcase-tag\\[data-indexed="1"\\]$/);
            if (m) return allTags.filter(function(t) {{ return t.cat === m[1] && t.indexed; }});
            throw new Error("Unexpected selector: " + sel);
          }}
        }};
        var window = {{ location: {{ href: "" }} }};
        {lucky_script}

        var allowedPeople = {{"/people/rich_prose/": true, "/people/three_segs/": true}};
        var allowedAll = {{"/people/rich_prose/": true, "/people/three_segs/": true, "/jazz/boogie_back/": true}};
        var samples = [0.0, 0.24, 0.49, 0.51, 0.74, 0.99];
        var origRandom = Math.random;
        for (var i = 0; i < samples.length; i++) {{
          Math.random = (function(v) {{ return function() {{ return v; }}; }})(samples[i]);
          window.location.href = "";
          listeners["people"].call(btns[0]);
          if (!allowedPeople[window.location.href]) throw new Error("Bad people pick: " + window.location.href);

          window.location.href = "";
          listeners["aerials"].call(btns[1]);
          if (window.location.href !== "") throw new Error("Expected no pick for unindexed aerials, got: " + window.location.href);

          window.location.href = "";
          listeners["all"].call(btns[3]);
          if (!allowedAll[window.location.href]) throw new Error("Bad all pick: " + window.location.href);
        }}
        Math.random = origRandom;
        """
        if node_bin:
            proc = subprocess.run([node_bin, "-e", js_harness + '\nconsole.log("LUCKY_OK");'], capture_output=True, text=True, check=True)
        else:
            proc = subprocess.run([gjs_bin, "-c", js_harness + '\nprint("LUCKY_OK");'], capture_output=True, text=True, check=True)
        self.assertEqual(proc.stdout.strip(), "LUCKY_OK")


class TestPrecomputeVideoTimelines(unittest.TestCase):
    def test_multi_clip_swimlane_packing_and_unpublished_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_clips").mkdir()
            (root / "_clips" / "part1.md").write_text(
                "---\ntitle: Part 1\nyoutube_id: VID123\nstart_time: 10\nend_time: 30\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "part2.md").write_text(
                "---\ntitle: YouTube Video\nyoutube_id: VID123\nstart_time: 20\nend_time: 45\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "solo_plus_unpub_a.md").write_text(
                "---\ntitle: Published Only\nyoutube_id: VID999\nstart_time: 0\nend_time: 20\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "solo_plus_unpub_b.md").write_text(
                "---\ntitle: Draft Sibling\npublished: false\nyoutube_id: VID999\nstart_time: 20\nend_time: 40\n---\n",
                encoding="utf-8",
            )

            vtl = precompute_data.generate_video_timelines(root)
            self.assertNotIn("VID999", vtl)
            self.assertIn("VID123", vtl)
            self.assertEqual(vtl["VID123"]["other_count"], 1)
            self.assertEqual(vtl["VID123"]["track_height"], 36)
            self.assertEqual([it["top_px"] for it in vtl["VID123"]["items"]], [8, 20])
            self.assertEqual(vtl["VID123"]["items"][1]["title"], "Part2")


class TestPrecomputeClipSegments(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_arc = _get_real_archive()

    def test_clip_segments_swimlanes_inheritance_and_untimed_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_people").mkdir()
            (root / "_aerials").mkdir()
            (root / "_clips").mkdir()
            (root / "_people" / "alice.md").write_text("---\ntitle: Alice\n---\n", encoding="utf-8")
            (root / "_people" / "bob.md").write_text("---\ntitle: Bob\n---\n", encoding="utf-8")
            (root / "_people" / "carol.md").write_text("---\ntitle: Carol\n---\n", encoding="utf-8")
            (root / "_aerials" / "pancake.md").write_text("---\ntitle: Pancake\n---\n", encoding="utf-8")
            (root / "_clips" / "jam.md").write_text(
                "---\ntitle: Finals Jam\nstart_time: 50\nend_time: 120\nsegments:\n"
                "  - id: untimed_note\n    people: [carol]\n"
                "  - id: spot1\n    start_time: '1:00'\n    end_time: '1:20'\n    people: [alice, bob]\n"
                "  - id: inner_move\n    start_time: '1:05'\n    end_time: '1:10'\n    aerials: [pancake]\n"
                "---\n",
                encoding="utf-8",
            )

            cseg = precompute_data.generate_clip_segments(root)
            jam = cseg["jam"]
            self.assertEqual(jam["count"], 3)
            self.assertEqual(jam["fixed_end"], 120)
            self.assertEqual(jam["start_label"], "0% (0:50)")
            self.assertEqual(jam["end_label"], "100% (2:00)")
            inner = next(it for it in jam["items"] if it["id"] == "inner_move")
            self.assertEqual(inner["title"], "Pancake")
            self.assertNotIn("desc", inner)
            # Inherits Alice & Bob from bounded spot1, NOT Carol from untimed_note
            self.assertEqual(
                inner["chips"],
                [
                    {"title": "Alice", "url": "/people/alice/", "emoji": "🧑"},
                    {"title": "Bob", "url": "/people/bob/", "emoji": "🧑"},
                    {"title": "Pancake", "url": "/aerials/pancake/", "emoji": "🤸"},
                ],
            )

        with tempfile.TemporaryDirectory() as tmp:
            real_cseg = precompute_data.generate_clip_segments(REPO_ROOT, archive=self.real_arc, out_dir=Path(tmp))
        self.assertIn("ch_2024_olf", real_cseg)
        olf_pancake = next(it for it in real_cseg["ch_2024_olf"]["items"] if it["id"] == "pancake")
        olf_urls = {c.get("url") for c in olf_pancake["chips"]}
        self.assertIn("/people/irina_amzashvili/", olf_urls)
        self.assertIn("/aerials/pancake/", olf_urls)


class TestPhase6ClipCardsAndSpotlightSSR(unittest.TestCase):
    def test_cli_main_and_empty_frontmatter_and_compile_css(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            out_dir = Path(tmp) / "out_data"
            (root / "_people").mkdir(parents=True)
            (root / "_clips").mkdir()
            (root / "_people" / "empty_fm.md").write_text(
                "---\n---\nSome prose\n---\nMore prose\n",
                encoding="utf-8",
            )
            (root / "_clips" / "demo.md").write_text(
                "---\ntitle: \"WNH \\xE2\\x80\\x93 Demo\"\npeople: [empty_fm]\nsegments:\n"
                "  - id: s1\n    start_time: 5\n    end_time: 10\n    people: [empty_fm]\n"
                "---\nClip prose.\n",
                encoding="utf-8",
            )
            precompute_data.main(["--project-dir", str(root), "--out-dir", str(out_dir), "--skip-css"])
            all_fnames = (
                "person_partners.json",
                "entity_index.json",
                "backlinks.json",
                "homepage_showcase.json",
                "video_timelines.json",
                "clip_segments.json",
                "clip_cards.json",
            )
            for fname in all_fnames:
                fpath = out_dir / fname
                self.assertTrue(fpath.is_file(), f"Missing {fname}")
                raw_txt = fpath.read_text(encoding="utf-8")
                self.assertEqual(json.loads(raw_txt), yaml.load(raw_txt, Loader=precompute_data._YAML_LOADER))
            ent_idx = json.loads((out_dir / "entity_index.json").read_text(encoding="utf-8"))
            self.assertIn("Some prose --- More prose", ent_idx["people/empty_fm"]["excerpt"])

            real_out = Path(tmp) / "real_out_data"
            precompute_data.main(["--project-dir", str(REPO_ROOT), "--out-dir", str(real_out), "--skip-css"])
            for fname in all_fnames:
                raw_txt = (real_out / fname).read_text(encoding="utf-8")
                self.assertEqual(
                    json.loads(raw_txt),
                    yaml.load(raw_txt, Loader=precompute_data._YAML_LOADER),
                    f"SafeYAML/Psych compatibility failed for {fname}",
                )

            try:
                import sass  # noqa: F401
            except ImportError:
                pass
            else:
                dest_css = Path(tmp) / "compiled_main.css"
                precompute_data.compile_css(REPO_ROOT, dest_css=dest_css)
                css_text = dest_css.read_text(encoding="utf-8")
                self.assertIn(".clip-cards-grid", css_text)

    def test_clip_cards_boilerplate_filtering_and_zero_inline_styles_in_clip_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_data" / "routines").mkdir(parents=True)
            (root / "_data" / "routines" / "shim_sham.yml").write_text("bars:\n  - Tacky Annie\n", encoding="utf-8")
            (root / "_clips").mkdir()
            (root / "_clips" / "yt_boilerplate.md").write_text(
                "---\ntitle: YouTube\nyoutube_id: abc123\nclip_type: competition\nroutine_sync:\n  routine: shim_sham\n---\n"
                "[Direct link to YouTube](https://youtu.be/abc123)\n",
                encoding="utf-8",
            )
            (root / "_clips" / "ig_prose.md").write_text(
                "---\ntitle: Cool Demo\ninstagram_id: IG999\ninstagram_type: reel\n---\n"
                "Amazing swingout variations performed live with a big band!\n",
                encoding="utf-8",
            )

            cards = precompute_data.generate_clip_cards(root)
            self.assertEqual(cards["yt_boilerplate"]["title"], "Yt Boilerplate")
            self.assertTrue(cards["yt_boilerplate"]["has_sync"])
            self.assertNotIn("excerpt", cards["yt_boilerplate"])
            self.assertNotIn("prose_words", cards["yt_boilerplate"])

            self.assertEqual(cards["ig_prose"]["instagram_type"], "reel")
            self.assertEqual(cards["ig_prose"]["excerpt"], "Amazing swingout variations performed live with a big band!")
            self.assertEqual(cards["ig_prose"]["prose_words"], 9)

        clip_view_txt = (REPO_ROOT / "_includes" / "clip_view.html").read_text(encoding="utf-8")
        self.assertNotIn("site.clips | where:", clip_view_txt.split("{% else %}")[0])
        self.assertNotIn("style=", clip_view_txt)

    def test_spotlight_ssr_matches_client_js_across_all_365_days(self):
        node_bin = shutil.which("node") or shutil.which("nodejs")
        gjs_bin = shutil.which("gjs")
        if not node_bin and not gjs_bin:
            self.skipTest("Neither node nor gjs runtime available")

        inc_txt = (REPO_ROOT / "_includes" / "homepage_showcase.html").read_text(encoding="utf-8")
        m = re.search(r"var gcd = function.*?var pickRotatingIndex = function.*?};", inc_txt, re.DOTALL)
        self.assertIsNotNone(m, "Missing pickRotatingIndex in homepage_showcase.html")

        counts = {"jazz": 75, "historical_figures": 14, "routines": 15}
        salts = {"jazz": 3, "historical_figures": 5, "routines": 11}
        base_dt = datetime(2026, 1, 1, 15, 30, tzinfo=timezone.utc)
        py_rows = []
        for offset in range(365):
            dt = base_dt + timedelta(days=offset)
            day_num = (dt.date() - datetime(1970, 1, 1, tzinfo=timezone.utc).date()).days
            week_num = (day_num + 3) // 7
            month_num = dt.year * 12 + (dt.month - 1)
            py_rows.append(
                {
                    "iso": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "jazz": precompute_data._pick_rotating_index(day_num, counts["jazz"], salts["jazz"]),
                    "historical_figures": precompute_data._pick_rotating_index(
                        week_num, counts["historical_figures"], salts["historical_figures"]
                    ),
                    "routines": precompute_data._pick_rotating_index(month_num, counts["routines"], salts["routines"]),
                }
            )

        js_check = f"""
        {m.group(0)}
        const rows = {json.dumps(py_rows)};
        let mismatches = 0;
        for (const r of rows) {{
          const now = new Date(r.iso);
          const dayNum = Math.floor(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()) / 86400000);
          const weekNum = Math.floor((dayNum + 3) / 7);
          const monthNum = now.getUTCFullYear() * 12 + now.getUTCMonth();
          if (pickRotatingIndex(dayNum, 75, 3) !== r.jazz) mismatches++;
          if (pickRotatingIndex(weekNum, 14, 5) !== r.historical_figures) mismatches++;
          if (pickRotatingIndex(monthNum, 15, 11) !== r.routines) mismatches++;
        }}
        """
        if node_bin:
            proc = subprocess.run([node_bin, "-e", js_check + "\nconsole.log(mismatches);"], capture_output=True, text=True, check=True)
        else:
            proc = subprocess.run([gjs_bin, "-c", js_check + "\nprint(mismatches);"], capture_output=True, text=True, check=True)
        self.assertEqual(int(proc.stdout.strip()), 0)

    def test_seo_indexing_config_thresholds_prose_words_and_utility_page_exclusions(self):
        self.assertEqual(precompute_data._count_prose_words(""), 0)
        self.assertEqual(precompute_data._count_prose_words("[Direct link to YouTube](https://youtu.be/abc)"), 0)
        self.assertEqual(precompute_data._count_prose_words("[Direct link to Instagram](https://instagram.com/p/abc)"), 0)
        self.assertEqual(
            precompute_data._count_prose_words("Historical **clip** from *1955*. [Direct link to YouTube](https://youtu.be/abc)"),
            4,
        )

        cfg = yaml.safe_load((REPO_ROOT / "_config.yml").read_text(encoding="utf-8"))
        for required_key in (
            "seo_min_prose_words",
            "seo_min_clips_or_segments",
            "seo_min_clip_refs_or_segments",
        ):
            self.assertIn(required_key, cfg, f"Missing top-level SEO threshold `{required_key}` in _config.yml")
        for removed_key in (
            "seo_min_clip_segments",
            "seo_index_routine_sync_clips",
            "seo_index_historical_figures",
            "seo_min_people_clips",
            "seo_min_event_clips",
            "seo_min_topic_clips",
        ):
            self.assertNotIn(removed_key, cfg)

        for util_page in (
            "404.md",
            "search.html",
            "suggest-changes.html",
            "suggest-new-clip.html",
            "suggest-routine-sequence.html",
            "calibrate-routine-sync.html",
        ):
            fm, _ = precompute_data._load_doc(REPO_ROOT / util_page)
            self.assertIs(fm.get("noindex"), True, f"{util_page} should set `noindex: true`")
            self.assertIs(fm.get("sitemap"), False, f"{util_page} should set `sitemap: false`")


class TestSearchCatalogAndLazyClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_arc = _get_real_archive()

    def test_synthetic_two_tier_search_catalog_aliases_inheritance_and_exclusions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_people" / "historical_figures").mkdir(parents=True)
            (root / "_aerials").mkdir()
            (root / "_routines").mkdir()
            (root / "_events").mkdir()
            (root / "_data" / "routines").mkdir(parents=True)
            (root / "_clips").mkdir()

            (root / "_people" / "alice.md").write_text("---\ntitle: Alice\n---\n", encoding="utf-8")
            (root / "_people" / "bob.md").write_text("---\ntitle: Bob\n---\n", encoding="utf-8")
            (root / "_people" / "redir_person.md").write_text(
                "---\ntitle: Old Alias\nlayout: redirect\n---\n",
                encoding="utf-8",
            )
            (root / "_people" / "historical_figures" / "frankie.md").write_text(
                "---\ntitle: Frankie Manning\nredirect_from:\n  - /people/frankie_m/\n---\nAmbassador of Lindy Hop.\n",
                encoding="utf-8",
            )
            (root / "_aerials" / "pancake.md").write_text(
                "---\ntitle: Pancake\nredirect_from:\n  - /aerials/flip_pancake/\n---\n",
                encoding="utf-8",
            )
            (root / "_events" / "ilhc_2024.md").write_text(
                "---\ntitle: International Lindy Hop Championships 2024\ncrossref: event\ncrossref_id: ilhc_2024\n---\n",
                encoding="utf-8",
            )
            (root / "_routines" / "shim_sham.md").write_text("---\ntitle: The Shim Sham\n---\n", encoding="utf-8")
            (root / "_data" / "routines" / "shim_sham.yml").write_text(
                "sections:\n  - id: s1\n    bars:\n      - Tackie Annie\n      - T.O.B.A Break\n",
                encoding="utf-8",
            )
            (root / "_clips" / "finals_clip.md").write_text(
                "---\ntitle: \"Mari\\u0301a & Bob Finals\"\nyoutube_id: YTFIN123456\nclip_type: competition\n"
                "upload_date: '2024-08-15'\nevent: ilhc_2024\npeople: [frankie]\n"
                "routine_sync:\n  routine: shim_sham\n"
                "segments:\n"
                "  - id: spot_alice\n    start_time: '1:00'\n    end_time: '1:30'\n    people: [alice]\n"
                "  - id: inner_pancake\n    start_time: '1:10'\n    end_time: '1:15'\n    aerials: [pancake]\n"
                "  - id: spot_bob\n    start_time: '2:00'\n    end_time: '2:20'\n    people: [bob]\n"
                "---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "draft_clip.md").write_text(
                "---\ntitle: Secret Draft\npublished: false\npeople: [alice]\n---\n",
                encoding="utf-8",
            )

            out_dir = root / "_out"
            catalog = precompute_data.generate_search_catalog(root, out_dir=out_dir)
            self.assertTrue((out_dir / "search" / "tier1.json").is_file())
            self.assertTrue((out_dir / "search" / "tier2.json").is_file())

            t1 = catalog["tier1"]
            t2 = catalog["tier2"]
            ent_urls = {e["u"] for e in t1["entities"]}
            self.assertNotIn("/people/redir_person/", ent_urls)
            self.assertIn("/historical_figures/frankie/", ent_urls)

            shim_ent = next(e for e in t1["entities"] if e["u"] == "/routines/shim_sham/")
            self.assertIn("tackie annie", shim_ent["a"].lower())
            self.assertEqual(shim_ent["fl"], 3)

            pancake_ent = next(e for e in t1["entities"] if e["u"] == "/aerials/pancake/")
            self.assertIn("flip pancake", pancake_ent["a"].lower())

            # Inner segment inherits Alice from outer spot_alice, NOT whole-clip Frankie or sibling Bob
            inner_seg = next(s for s in t1["segments"] if s["u"].endswith("#inner_pancake"))
            self.assertEqual(inner_seg["p"], "Alice")
            self.assertIn("Pancake", inner_seg["g"])
            self.assertEqual(inner_seg["tm"], "1:10 – 1:15")

            # Sibling spot_bob only has Bob
            bob_seg = next(s for s in t1["segments"] if s["u"].endswith("#spot_bob"))
            self.assertEqual(bob_seg["p"], "Bob")

            # Unpublished clip excluded from Tier 2; published clip includes segment-level people & tags
            self.assertEqual(len(t2["clips"]), 1)
            crow = t2["clips"][0]
            self.assertEqual(crow[0], "finals_clip")
            self.assertEqual(crow[3], 2024)
            self.assertEqual(crow[6] & 1, 1)  # has_sync
            self.assertEqual(crow[6] >> 1, 3)  # 3 segments
            resolved_clip_people = {t1["entities"][eid]["t"] for eid in crow[4]}
            self.assertEqual(resolved_clip_people, {"Frankie Manning", "Alice", "Bob"})

    def test_template_strict_lazy_loading_and_three_entry_points(self):
        for rel in (
            "_includes/head.html",
            "_includes/header.html",
            "_includes/footer.html",
            "_includes/homepage_showcase.html",
            "search.html",
        ):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("minisearch.min.js", txt, f"{rel} must not eagerly load minisearch.min.js")
            self.assertNotIn("/assets/js/search.js", txt, f"{rel} must not eagerly load search.js")

        modal_txt = (REPO_ROOT / "_includes" / "search_modal.html").read_text(encoding="utf-8")
        self.assertNotRegex(modal_txt, r"<script[^>]+src=", "search_modal.html must not contain eager external <script src>")
        # Ensure inline script is safe for _layouts/compress.html (no single-line // comments)
        script_body = modal_txt.split("<script>", 1)[1].split("</script>", 1)[0]
        for line in script_body.splitlines():
            stripped = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', line)
            self.assertNotIn("//", stripped, f"Inline script line unsafe under compress.html: {line}")

        header_txt = (REPO_ROOT / "_includes" / "header.html").read_text(encoding="utf-8")
        home_txt = (REPO_ROOT / "_includes" / "homepage_showcase.html").read_text(encoding="utf-8")
        page_txt = (REPO_ROOT / "search.html").read_text(encoding="utf-8")
        self.assertIn("data-lc-search-open", header_txt)
        self.assertIn('data-lc-search-widget="modal"', modal_txt)
        self.assertIn('data-lc-search-widget="inline"', home_txt)
        self.assertIn('data-lc-search-widget="page"', page_txt)

    def test_end_to_end_minisearch_two_tier_queries_and_category_filters(self):
        node_bin = shutil.which("node") or shutil.which("nodejs")
        gjs_bin = shutil.which("gjs")
        if not node_bin and not gjs_bin:
            self.skipTest("Neither node nor gjs runtime available")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            precompute_data.main(["--project-dir", str(REPO_ROOT), "--out-dir", str(out_dir), "--skip-css"])
            t1_json = (out_dir / "search" / "tier1.json").read_text(encoding="utf-8")
            t2_json = (out_dir / "search" / "tier2.json").read_text(encoding="utf-8")

            # Verify valid entity pointer bounds across all 2,243 real clips
            t1_obj = json.loads(t1_json)
            t2_obj = json.loads(t2_json)
            ent_count = len(t1_obj["entities"])
            self.assertGreater(ent_count, 600)
            self.assertGreater(len(t1_obj["segments"]), 150)
            self.assertGreater(len(t2_obj["clips"]), 2200)
            for crow in t2_obj["clips"]:
                for peid in crow[4]:
                    self.assertTrue(0 <= peid < ent_count)
                for reid in crow[5]:
                    self.assertTrue(0 <= reid < ent_count)

            ms_code = (REPO_ROOT / "assets" / "js" / "vendor" / "minisearch.min.js").read_text(encoding="utf-8")
            search_code = (REPO_ROOT / "assets" / "js" / "search.js").read_text(encoding="utf-8")

            harness_path = out_dir / "run_search_test.js"
            harness_code = f"""
            var globalObj = typeof globalThis !== "undefined" ? globalThis : this;
            globalObj.window = globalObj;
            var origSetTimeout = globalObj.setTimeout;
            globalObj.setTimeout = function(fn, ms) {{
              if (!ms) {{
                globalObj.__deferredTier2 = fn;
                return 1;
              }}
              return origSetTimeout ? origSetTimeout.apply(this, arguments) : 1;
            }};
            var tier1Calls = 0;
            var tier2Calls = 0;
            var TIER1_DATA = {t1_json};
            var TIER2_DATA = {t2_json};

            var mockInput = {{
              value: "",
              addEventListener: function() {{}},
              setAttribute: function() {{}},
              removeAttribute: function() {{}},
              focus: function() {{}},
              blur: function() {{}}
            }};
            var mockFilters = {{ innerHTML: "" }};
            var mockSubFilters = {{ innerHTML: "", hidden: true }};
            var mockMeta = {{ textContent: "" }};
            var mockResults = {{ innerHTML: "", querySelectorAll: function() {{ return []; }} }};
            var clickHandler = null;
            var mockWidget = {{
              dataset: {{}},
              getAttribute: function(n) {{ return n === "data-lc-search-widget" ? "modal" : ""; }},
              querySelector: function(sel) {{
                if (sel === "[data-lc-search-input]") return mockInput;
                if (sel === "[data-lc-search-filters]") return mockFilters;
                if (sel === "[data-lc-search-subfilters]") return mockSubFilters;
                if (sel === "[data-lc-search-meta]") return mockMeta;
                if (sel === "[data-lc-search-results]") return mockResults;
                return null;
              }},
              addEventListener: function(ev, fn) {{ if (ev === "click") clickHandler = fn; }},
              contains: function() {{ return true; }}
            }};

            globalObj.document = {{
              activeElement: mockInput,
              querySelectorAll: function(sel) {{
                return sel === "[data-lc-search-widget]" ? [mockWidget] : [];
              }},
              addEventListener: function() {{}}
            }};

            Object.defineProperty(globalObj, "fetch", {{
              configurable: true,
              writable: true,
              value: function(url) {{
                if (url.indexOf("tier1.json") !== -1) {{
                  tier1Calls += 1;
                  return Promise.resolve({{ ok: true, json: function() {{ return Promise.resolve(TIER1_DATA); }} }});
                }}
                if (url.indexOf("tier2.json") !== -1) {{
                  tier2Calls += 1;
                  return Promise.resolve({{ ok: true, json: function() {{ return Promise.resolve(TIER2_DATA); }} }});
                }}
                throw new Error("Unexpected fetch: " + url);
              }}
            }});

            var cjsModule = {{ exports: {{}} }};
            (new Function("module", "exports", "define", {json.dumps(ms_code)}))(cjsModule, cjsModule.exports, undefined);
            globalObj.MiniSearch = cjsModule.exports.default || cjsModule.exports || globalObj.MiniSearch;
            (new Function({json.dumps(search_code)}))();

            async function runAssertions() {{
              await window.LindySearch.activate();
              if (tier1Calls !== 1 || tier2Calls !== 0) {{
                throw new Error("Expected Tier 1 loaded first before Tier 2: " + tier1Calls + "/" + tier2Calls);
              }}
              if (!window.LindySearch.store.tier1Ready || window.LindySearch.store.tier2Ready) {{
                throw new Error("Unexpected tier state after Tier 1");
              }}

              var w = window.LindySearch.store.widgets[0];

              // Query 1 (Tier 1 only): Routine bar move alias "tackie annie" -> The Shim Sham
              mockInput.value = "tackie annie";
              w.render();
              if (mockResults.innerHTML.indexOf("/routines/shim_sham/") === -1) {{
                throw new Error("Expected Shim Sham from YAML bar move alias in Tier 1");
              }}

              // Query 2 (Tier 1 only): Multi-entity segment intersection "Irina pancake"
              mockInput.value = "Irina pancake";
              w.render();
              if (mockResults.innerHTML.indexOf("/clips/ch_2024_olf/#pancake") === -1) {{
                throw new Error("Expected ch_2024_olf#pancake segment for 'Irina pancake'");
              }}

              // Query 3 (Tier 1 only): Fuzzy typo "Susie Q" -> Suzie Q
              mockInput.value = "Susie Q";
              w.render();
              if (mockResults.innerHTML.toLowerCase().indexOf("suzie") === -1) {{
                throw new Error("Expected fuzzy match for 'Susie Q' -> 'Suzie Q'");
              }}

              // Now trigger progressive Tier 2 fetch
              await globalObj.__deferredTier2();
              if (tier2Calls !== 1 || !window.LindySearch.store.tier2Ready) {{
                throw new Error("Expected Tier 2 to finish loading");
              }}

              // Query 4 (Tier 1 + Tier 2): NFD combining accent query "Maria Aurelien"
              mockInput.value = "Maria Aurelien";
              w.render();
              if (mockResults.innerHTML.indexOf("3_maria_aurelien_invitational_classic_ilhc_2022") === -1) {{
                throw new Error("Expected NFD-accented clip match for plain ASCII 'Maria Aurelien'");
              }}
              if (mockResults.innerHTML.indexOf("lc-search-mark") === -1) {{
                throw new Error("Expected highlighted <mark> in NFD match");
              }}

              // Query 5: "Shim Sham" ranks canonical routine #1 in 'all', then filters cleanly to 'clips'
              mockInput.value = "Shim Sham";
              w.state.cat = "all";
              w.render();
              var firstHrefIdx = mockResults.innerHTML.indexOf('href="/routines/shim_sham/"');
              var firstClipIdx = mockResults.innerHTML.indexOf('href="/clips/');
              if (firstHrefIdx === -1 || (firstClipIdx !== -1 && firstClipIdx < firstHrefIdx)) {{
                throw new Error("Expected canonical /routines/shim_sham/ ranked ahead of individual clips");
              }}

              w.state.cat = "clips";
              w.render();
              if (mockResults.innerHTML.indexOf('href="/routines/shim_sham/"') !== -1 || mockResults.innerHTML.indexOf('href="/clips/') === -1) {{
                throw new Error("Expected category filter 'clips' to show only clip results");
              }}

              return "ALL_SEARCH_ASSERTIONS_PASSED";
            }}
            """
            if node_bin:
                harness_path.write_text(
                    harness_code + "\nrunAssertions().then(r => { console.log(r); process.exit(0); }).catch(e => { console.error(e); process.exit(1); });\n",
                    encoding="utf-8",
                )
                proc = subprocess.run([node_bin, str(harness_path)], capture_output=True, text=True, check=False)
            else:
                harness_path.write_text(
                    harness_code
                    + "\nimports.mainloop;\nvar loopError = null;\nvar done = false;\n"
                    + "runAssertions().then(function(r) { print(r); done = true; }).catch(function(e) { loopError = e; done = true; });\n"
                    + "const GLib = imports.gi.GLib;\nconst ctx = GLib.MainContext.default();\n"
                    + "while (!done) { ctx.iteration(true); }\n"
                    + "if (loopError) { throw loopError; }\n",
                    encoding="utf-8",
                )
                proc = subprocess.run([gjs_bin, str(harness_path)], capture_output=True, text=True, check=False)

            self.assertEqual(
                proc.returncode,
                0,
                f"JS search harness failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("ALL_SEARCH_ASSERTIONS_PASSED", proc.stdout)


class TestBandsAndSongsCollections(unittest.TestCase):
    def test_bands_and_songs_homepage_safety_and_template_guardrails(self):
        # `_bands/` and `_songs/` must exist and match `homepage_showcase` flags cleanly
        has_bands = False
        has_songs = False
        for col_dir in ("_bands", "_songs"):
            dpath = REPO_ROOT / col_dir
            self.assertTrue(dpath.is_dir(), f"Missing {col_dir}/ directory")
            md_files = sorted(p.name for p in dpath.glob("*.md"))
            if col_dir == "_bands":
                has_bands = bool(md_files)
            else:
                has_songs = bool(md_files)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            real_arc = _get_real_archive()
            ent_idx = precompute_data.generate_entity_index(REPO_ROOT, archive=real_arc, out_dir=out)
            hs = precompute_data.generate_homepage_showcase(
                REPO_ROOT, archive=real_arc, entity_index=ent_idx, out_dir=out
            )
        self.assertIs(hs["has_bands"], has_bands)
        self.assertIs(hs["has_songs"], has_songs)
        self.assertEqual(hs["total_categories"], 7 + int(has_bands) + int(has_songs))
        cat_keys = {c["key"] for c in hs["categories"]}
        self.assertEqual("bands" in cat_keys, has_bands)
        self.assertEqual("songs" in cat_keys, has_songs)

        # Synthetic empty archive: `_bands` and `_songs` stay hidden when empty
        with tempfile.TemporaryDirectory() as tmp:
            empty_root = Path(tmp)
            (empty_root / "_bands").mkdir()
            (empty_root / "_songs").mkdir()
            (empty_root / "_clips").mkdir()
            empty_arc = precompute_data._load_archive(empty_root)
            empty_ent = precompute_data.generate_entity_index(empty_root, archive=empty_arc, out_dir=empty_root)
            empty_hs = precompute_data.generate_homepage_showcase(
                empty_root, archive=empty_arc, entity_index=empty_ent, out_dir=empty_root
            )
        self.assertIs(empty_hs["has_bands"], False)
        self.assertIs(empty_hs["has_songs"], False)
        self.assertEqual(empty_hs["indexed_counts"]["bands"], 0)
        self.assertEqual(empty_hs["indexed_counts"]["songs"], 0)
        empty_cat_keys = {c["key"] for c in empty_hs["categories"]}
        self.assertNotIn("bands", empty_cat_keys)
        self.assertNotIn("songs", empty_cat_keys)

        # Verify Liquid/compress safety of new & updated templates
        home_txt = (REPO_ROOT / "_includes" / "homepage_showcase.html").read_text(encoding="utf-8")
        self.assertIn("hs.indexed_counts.songs > 0", home_txt)
        self.assertIn('data-lucky="songs"', home_txt)
        self.assertIn("hs.indexed_counts.bands > 0", home_txt)
        self.assertIn('data-lucky="bands"', home_txt)
        self.assertIn("songs, bands", home_txt)

        clip_music_txt = (REPO_ROOT / "_includes" / "clip_music.html").read_text(encoding="utf-8")
        self.assertIn("Music in this clip", clip_music_txt)
        self.assertIn("Band members", clip_music_txt)

        xref_txt = (REPO_ROOT / "_includes" / "entity_clip_filter_xref.html").read_text(encoding="utf-8")
        self.assertIn("data-xref-param", xref_txt)
        self.assertIn("DOMContentLoaded", xref_txt)
        xref_script = xref_txt.split("<script>", 1)[1].split("</script>", 1)[0]
        for line in xref_script.splitlines():
            stripped = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', line)
            self.assertNotIn("//", stripped, f"entity_clip_filter_xref.html inline script unsafe under compress.html: {line}")

        # Verify SCSS compilation includes bands and songs showcase + search styles
        try:
            import sass  # noqa: F401
        except ImportError:
            pass
        else:
            with tempfile.TemporaryDirectory() as tmp:
                dest_css = Path(tmp) / "compiled_main.css"
                precompute_data.compile_css(REPO_ROOT, dest_css=dest_css)
                css_text = dest_css.read_text(encoding="utf-8")
                self.assertIn(".showcase-section--bands", css_text)
                self.assertIn(".showcase-section--songs", css_text)
                self.assertIn(".lc-res__cat--bands", css_text)
                self.assertIn(".lc-res__cat--songs", css_text)

    def test_synthetic_people_bands_songs_xref_backlinks_and_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_people" / "historical_figures").mkdir(parents=True)
            (root / "_bands").mkdir()
            (root / "_songs").mkdir()
            (root / "_clips").mkdir()
            (root / "_routines").mkdir()

            # Historical figure + contemporary musician + inverse `bands:` link
            (root / "_people" / "historical_figures" / "count_basie.md").write_text(
                "---\nlayout: post\ntitle: Count Basie\ncategories: [musician]\nbands:\n  - count_basie_orchestra\n---\n",
                encoding="utf-8",
            )
            (root / "_people" / "jo_jones.md").write_text(
                "---\nlayout: post\ntitle: Jo Jones\ncategories: [musician]\n---\n",
                encoding="utf-8",
            )
            (root / "_people" / "gordon_webster.md").write_text(
                "---\nlayout: post\ntitle: Gordon Webster\ncategories: [musician]\n---\n",
                encoding="utf-8",
            )
            (root / "_people" / "naomi_uyeda.md").write_text(
                "---\nlayout: post\ntitle: Naomi Uyeda\ncategories: [dancer, musician]\nbands:\n  - gordon_webster_band\n---\n",
                encoding="utf-8",
            )

            # Bands: mix of bare ID, {id, role}, {name, role}, and inverse-only member
            (root / "_bands" / "count_basie_orchestra.md").write_text(
                "---\nlayout: post\ntitle: Count Basie Orchestra\npeople:\n"
                "  - id: count_basie\n    role: Piano / Bandleader\n"
                "  - jo_jones\n"
                "  - name: Freddie Green\n    role: Guitar\n---\n",
                encoding="utf-8",
            )
            (root / "_bands" / "gordon_webster_band.md").write_text(
                "---\nlayout: post\ntitle: Gordon Webster Band\npeople:\n  - gordon_webster\n---\n",
                encoding="utf-8",
            )

            # Songs
            (root / "_songs" / "shiny_stockings.md").write_text(
                "---\nlayout: post\ntitle: Shiny Stockings\n---\n",
                encoding="utf-8",
            )
            (root / "_songs" / "one_oclock_jump.md").write_text(
                "---\nlayout: post\ntitle: One O'Clock Jump\n---\n",
                encoding="utf-8",
            )

            # Routine prose referencing /bands/ and /songs/ links
            (root / "_routines" / "shim_sham.md").write_text(
                "---\nlayout: post\ntitle: The Shim Sham\n---\n"
                "Often danced to [Shiny Stockings](/songs/shiny_stockings/) by [Count Basie Orchestra](/bands/count_basie_orchestra/).\n",
                encoding="utf-8",
            )

            # Clips:
            # 1) Whole-clip singular song + polymorphic performers (band + soloist), plus an uncataloged song segment
            (root / "_clips" / "basie_shiny.md").write_text(
                "---\nlayout: post\ntitle: Basie Shiny Clip\nyoutube_id: YT_BASIE_1\n"
                "people: [naomi_uyeda]\n"
                "song: shiny_stockings\n"
                "performers: [count_basie_orchestra, jo_jones]\n"
                "segments:\n"
                "  - id: encore_blues\n    start_time: '2:10'\n    end_time: '3:00'\n    song: uncataloged_blues\n"
                "---\n",
                encoding="utf-8",
            )
            # 2) Multi-song segment containment: outer band performer segment contains inner song segments
            (root / "_clips" / "festival_finals.md").write_text(
                "---\nlayout: post\ntitle: Festival Finals\nyoutube_id: YT_FEST_2\n"
                "segments:\n"
                "  - id: set_one\n    start_time: '0:00'\n    end_time: '3:00'\n    performers: [gordon_webster_band]\n"
                "  - id: song_shiny\n    start_time: '0:10'\n    end_time: '1:20'\n    song: shiny_stockings\n"
                "  - id: song_jump\n    start_time: '1:30'\n    end_time: '2:45'\n    song: one_oclock_jump\n"
                "---\n",
                encoding="utf-8",
            )
            # 3) Second clip with Gordon Webster Band + Shiny Stockings + uncataloged performer segment
            (root / "_clips" / "webster_shiny_2.md").write_text(
                "---\nlayout: post\ntitle: Webster Shiny 2\nyoutube_id: YT_WEB_3\n"
                "song: shiny_stockings\n"
                "performers: [gordon_webster_band]\n"
                "segments:\n"
                "  - id: guest_set\n    start_time: '1:00'\n    end_time: '2:00'\n    performers: [mystery_combo]\n"
                "---\n",
                encoding="utf-8",
            )
            # 4) Unpublished clip must be excluded from all indices
            (root / "_clips" / "unpub_music.md").write_text(
                "---\nlayout: post\ntitle: Unpublished Music\npublished: false\n"
                "song: one_oclock_jump\nperformers: [count_basie_orchestra]\n---\n",
                encoding="utf-8",
            )

            out_dir = root / "_out"
            precompute_data.main(["--project-dir", str(root), "--out-dir", str(out_dir), "--skip-css"])

            ent_idx = json.loads((out_dir / "entity_index.json").read_text(encoding="utf-8"))
            bl = json.loads((out_dir / "backlinks.json").read_text(encoding="utf-8"))
            hs = json.loads((out_dir / "homepage_showcase.json").read_text(encoding="utf-8"))
            pp = json.loads((out_dir / "person_partners.json").read_text(encoding="utf-8"))
            t1 = json.loads((out_dir / "search" / "tier1.json").read_text(encoding="utf-8"))
            t2 = json.loads((out_dir / "search" / "tier2.json").read_text(encoding="utf-8"))

            # 1. Homepage showcase flags & sections populated
            self.assertIs(hs["has_bands"], True)
            self.assertIs(hs["has_songs"], True)
            hs_keys = [c["key"] for c in hs["categories"]]
            self.assertIn("songs", hs_keys)
            self.assertIn("bands", hs_keys)

            # 2. Bidirectional people <-> bands backlinks without duplicates
            basie_ppl = bl["bands/count_basie_orchestra"]["people"]
            self.assertEqual(
                basie_ppl,
                [
                    {
                        "title": "Count Basie",
                        "url": "/historical_figures/count_basie/",
                        "historical_figure": True,
                        "role": "Piano / Bandleader",
                    },
                    {"title": "Jo Jones", "url": "/people/jo_jones/"},
                    {"title": "Freddie Green", "role": "Guitar"},
                ],
            )
            self.assertEqual(
                bl["people/count_basie"]["bands"],
                [
                    {
                        "id": "count_basie_orchestra",
                        "title": "Count Basie Orchestra",
                        "url": "/bands/count_basie_orchestra/",
                        "role": "Piano / Bandleader",
                    }
                ],
            )
            # Inverse-only member Naomi Uyeda appears on Gordon Webster Band and vice versa
            gwb_ppl_titles = [p["title"] for p in bl["bands/gordon_webster_band"]["people"]]
            self.assertEqual(gwb_ppl_titles, ["Gordon Webster", "Naomi Uyeda"])
            self.assertEqual(
                bl["people/naomi_uyeda"]["bands"],
                [
                    {
                        "id": "gordon_webster_band",
                        "title": "Gordon Webster Band",
                        "url": "/bands/gordon_webster_band/",
                    }
                ],
            )
            # Cross-reference refs preserved alongside people/bands + markdown links in routine body
            self.assertIn("/bands/count_basie_orchestra/", {r["url"] for r in bl["people/count_basie"]["refs"]})
            self.assertIn("/historical_figures/count_basie/", {r["url"] for r in bl["bands/count_basie_orchestra"]["refs"]})
            self.assertIn("/routines/shim_sham/", {r["url"] for r in bl["songs/shiny_stockings"]["refs"]})
            self.assertIn("/routines/shim_sham/", {r["url"] for r in bl["bands/count_basie_orchestra"]["refs"]})

            # 3. Clip music chips (songs first, then polymorphic performers, deduplicated, uncataloged fallback)
            #    AND Dance Partners isolation: performer `jo_jones` must NOT appear in `people` or `person_partners`!
            self.assertEqual([p["title"] for p in bl["clips/basie_shiny"]["people"]], ["Naomi Uyeda"])
            self.assertNotIn("jo_jones", pp)
            self.assertNotIn("naomi_uyeda", pp)
            self.assertIn("basie_shiny", ent_idx["people/jo_jones"]["clips"])
            self.assertEqual(
                bl["clips/basie_shiny"]["music"],
                [
                    {"collection": "songs", "id": "shiny_stockings", "title": "Shiny Stockings", "url": "/songs/shiny_stockings/", "emoji": "🎵"},
                    {"collection": "songs", "id": "uncataloged_blues", "title": "Uncataloged Blues", "url": "", "emoji": "🎵"},
                    {"collection": "bands", "id": "count_basie_orchestra", "title": "Count Basie Orchestra", "url": "/bands/count_basie_orchestra/", "emoji": "🎺"},
                    {"collection": "people", "id": "jo_jones", "title": "Jo Jones", "url": "/people/jo_jones/", "emoji": "🎤"},
                ],
            )
            fest_music_ids = [(m["collection"], m["id"]) for m in bl["clips/festival_finals"]["music"]]
            self.assertEqual(
                fest_music_ids,
                [("songs", "shiny_stockings"), ("songs", "one_oclock_jump"), ("bands", "gordon_webster_band")],
            )

            # 4. Song <-> Performers co-occurrence (whole-clip, segment containment, uncataloged fallback, unpublished excluded)
            shiny_perfs = ent_idx["songs/shiny_stockings"]["performers_xref"]
            self.assertEqual(
                shiny_perfs,
                [
                    {
                        "id": "gordon_webster_band",
                        "title": "Gordon Webster Band",
                        "url": "/bands/gordon_webster_band/",
                        "collection": "bands",
                        "count": 2,
                        "clips": ["festival_finals", "webster_shiny_2"],
                    },
                    {
                        "id": "count_basie_orchestra",
                        "title": "Count Basie Orchestra",
                        "url": "/bands/count_basie_orchestra/",
                        "collection": "bands",
                        "count": 1,
                        "clips": ["basie_shiny"],
                    },
                    {
                        "id": "jo_jones",
                        "title": "Jo Jones",
                        "url": "/people/jo_jones/",
                        "collection": "people",
                        "count": 1,
                        "clips": ["basie_shiny"],
                    },
                    {
                        "id": "mystery_combo",
                        "title": "Mystery Combo",
                        "url": "",
                        "collection": "performers",
                        "count": 1,
                        "clips": ["webster_shiny_2"],
                    },
                ],
            )
            basie_songs = ent_idx["bands/count_basie_orchestra"]["songs_xref"]
            self.assertEqual(
                basie_songs,
                [
                    {
                        "id": "shiny_stockings",
                        "title": "Shiny Stockings",
                        "url": "/songs/shiny_stockings/",
                        "count": 1,
                        "clips": ["basie_shiny"],
                    },
                    {
                        "id": "uncataloged_blues",
                        "title": "Uncataloged Blues",
                        "url": "",
                        "count": 1,
                        "clips": ["basie_shiny"],
                    },
                ],
            )
            # Individual performer `jo_jones` also receives `songs_xref`!
            self.assertEqual(
                ent_idx["people/jo_jones"]["songs_xref"],
                basie_songs,
            )
            # Unpublished clip must not leak into one_oclock_jump's performers_xref
            self.assertEqual(
                ent_idx["songs/one_oclock_jump"]["performers_xref"],
                [
                    {
                        "id": "gordon_webster_band",
                        "title": "Gordon Webster Band",
                        "url": "/bands/gordon_webster_band/",
                        "collection": "bands",
                        "count": 1,
                        "clips": ["festival_finals"],
                    }
                ],
            )

            # 5. Cross-collection uniqueness enforcement (`_people` vs `_bands` ID or title collision raises ValueError)
            with tempfile.TemporaryDirectory() as col_tmp:
                col_root = Path(col_tmp)
                (col_root / "_people").mkdir()
                (col_root / "_bands").mkdir()
                (col_root / "_people" / "ella_fitzgerald.md").write_text("---\ntitle: Ella Fitzgerald\n---\n", encoding="utf-8")
                (col_root / "_bands" / "ella_fitzgerald.md").write_text("---\ntitle: Ella Fitzgerald Band\n---\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Duplicate performer ID"):
                    precompute_data._load_archive(col_root)

            with tempfile.TemporaryDirectory() as title_tmp:
                t_root = Path(title_tmp)
                (t_root / "_people").mkdir()
                (t_root / "_bands").mkdir()
                (t_root / "_people" / "ella_fitzgerald.md").write_text("---\ntitle: Ella Fitzgerald\n---\n", encoding="utf-8")
                (t_root / "_bands" / "ella_fitzgerald_alias.md").write_text("---\ntitle: Ella Fitzgerald\n---\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Duplicate performer title"):
                    precompute_data._load_archive(t_root)

            # 5. Tier 1 & Tier 2 search catalog integration
            basie_band_ent = next(e for e in t1["entities"] if e["u"] == "/bands/count_basie_orchestra/")
            self.assertEqual(basie_band_ent["k"], "bands")
            self.assertIn("Count Basie", basie_band_ent["p"])
            self.assertIn("Jo Jones", basie_band_ent["p"])
            self.assertIn("Shiny Stockings", basie_band_ent["g"])

            shiny_song_ent = next(e for e in t1["entities"] if e["u"] == "/songs/shiny_stockings/")
            self.assertEqual(shiny_song_ent["k"], "songs")
            self.assertIn("Gordon Webster Band", shiny_song_ent["g"])

            # Tier 2 clip references include songs & bands
            basie_clip_row = next(c for c in t2["clips"] if c[0] == "basie_shiny")
            basie_ref_urls = {t1["entities"][eid]["u"] for eid in basie_clip_row[5]}
            self.assertIn("/songs/shiny_stockings/", basie_ref_urls)
            self.assertIn("/bands/count_basie_orchestra/", basie_ref_urls)

            # End-to-end JS search harness on synthetic catalog if node/gjs available
            node_bin = shutil.which("node") or shutil.which("nodejs")
            gjs_bin = shutil.which("gjs")
            if node_bin or gjs_bin:
                ms_code = (REPO_ROOT / "assets" / "js" / "vendor" / "minisearch.min.js").read_text(encoding="utf-8")
                search_code = (REPO_ROOT / "assets" / "js" / "search.js").read_text(encoding="utf-8")
                t1_json = json.dumps(t1)
                t2_json = json.dumps(t2)
                harness_code = f"""
                var globalObj = typeof globalThis !== "undefined" ? globalThis : this;
                globalObj.window = globalObj;
                globalObj.setTimeout = function(fn, ms) {{
                  if (!ms) {{ globalObj.__deferredTier2 = fn; return 1; }}
                  return 1;
                }};
                var TIER1_DATA = {t1_json};
                var TIER2_DATA = {t2_json};
                var mockInput = {{ value: "", addEventListener: function() {{}}, setAttribute: function() {{}}, removeAttribute: function() {{}}, focus: function() {{}}, blur: function() {{}} }};
                var mockFilters = {{ innerHTML: "" }};
                var mockSubFilters = {{ innerHTML: "", hidden: true }};
                var mockMeta = {{ textContent: "" }};
                var mockResults = {{ innerHTML: "", querySelectorAll: function() {{ return []; }} }};
                var mockWidget = {{
                  dataset: {{}},
                  getAttribute: function(n) {{ return n === "data-lc-search-widget" ? "modal" : ""; }},
                  querySelector: function(sel) {{
                    if (sel === "[data-lc-search-input]") return mockInput;
                    if (sel === "[data-lc-search-filters]") return mockFilters;
                    if (sel === "[data-lc-search-subfilters]") return mockSubFilters;
                    if (sel === "[data-lc-search-meta]") return mockMeta;
                    if (sel === "[data-lc-search-results]") return mockResults;
                    return null;
                  }},
                  addEventListener: function() {{}},
                  contains: function() {{ return true; }}
                }};
                globalObj.document = {{
                  activeElement: mockInput,
                  querySelectorAll: function(sel) {{ return sel === "[data-lc-search-widget]" ? [mockWidget] : []; }},
                  addEventListener: function() {{}}
                }};
                globalObj.fetch = function(url) {{
                  if (url.indexOf("tier1.json") !== -1) return Promise.resolve({{ ok: true, json: function() {{ return Promise.resolve(TIER1_DATA); }} }});
                  if (url.indexOf("tier2.json") !== -1) return Promise.resolve({{ ok: true, json: function() {{ return Promise.resolve(TIER2_DATA); }} }});
                  throw new Error("Unexpected fetch: " + url);
                }};
                var cjsModule = {{ exports: {{}} }};
                (new Function("module", "exports", "define", {json.dumps(ms_code)}))(cjsModule, cjsModule.exports, undefined);
                globalObj.MiniSearch = cjsModule.exports.default || cjsModule.exports || globalObj.MiniSearch;
                (new Function({json.dumps(search_code)}))();
                async function runMusicSearchChecks() {{
                  await window.LindySearch.activate();
                  await globalObj.__deferredTier2();
                  var w = window.LindySearch.store.widgets[0];

                  // Searching musician name finds their band and uses "Members: " label (not "Partners: ")
                  mockInput.value = "Jo Jones";
                  w.state.cat = "bands";
                  w.render();
                  if (mockResults.innerHTML.indexOf("/bands/count_basie_orchestra/") === -1) {{
                    throw new Error("Expected Count Basie Orchestra when searching member Jo Jones");
                  }}
                  if (mockResults.innerHTML.indexOf("Members:") === -1 || mockResults.innerHTML.indexOf("Partners:") !== -1) {{
                    throw new Error("Expected 'Members:' prefix (not 'Partners:') on band card: " + mockResults.innerHTML);
                  }}

                  // Searching song title with 'songs' category filter finds Shiny Stockings
                  mockInput.value = "Shiny Stockings";
                  w.state.cat = "songs";
                  w.render();
                  if (mockResults.innerHTML.indexOf("/songs/shiny_stockings/") === -1) {{
                    throw new Error("Expected Shiny Stockings under songs category");
                  }}
                  return "MUSIC_SEARCH_OK";
                }}
                """
                harness_path = out_dir / "run_music_search_test.js"
                if node_bin:
                    harness_path.write_text(
                        harness_code + "\nrunMusicSearchChecks().then(r => { console.log(r); process.exit(0); }).catch(e => { console.error(e); process.exit(1); });\n",
                        encoding="utf-8",
                    )
                    proc = subprocess.run([node_bin, str(harness_path)], capture_output=True, text=True, check=False)
                else:
                    harness_path.write_text(
                        harness_code
                        + "\nimports.mainloop;\nvar loopError = null;\nvar done = false;\n"
                        + "runMusicSearchChecks().then(function(r) { print(r); done = true; }).catch(function(e) { loopError = e; done = true; });\n"
                        + "const GLib = imports.gi.GLib;\nconst ctx = GLib.MainContext.default();\n"
                        + "while (!done) { ctx.iteration(true); }\n"
                        + "if (loopError) { throw loopError; }\n",
                        encoding="utf-8",
                    )
                    proc = subprocess.run([gjs_bin, str(harness_path)], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, f"Music JS search harness failed:\n{proc.stdout}\n{proc.stderr}")
                self.assertIn("MUSIC_SEARCH_OK", proc.stdout)


class TestMoveChoreographyBackReferences(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_arc = _get_real_archive()

    def test_synthetic_choreography_back_references_resolution_and_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_jazz").mkdir()
            (root / "_aerials").mkdir()
            (root / "_routines").mkdir()
            (root / "_data" / "routines").mkdir(parents=True)
            (root / "_clips").mkdir()

            (root / "_jazz" / "suzie-q.md").write_text("---\ntitle: Suzie Q\n---\n", encoding="utf-8")
            (root / "_jazz" / "boogie_back.md").write_text("---\ntitle: Boogie Back\n---\n", encoding="utf-8")
            (root / "_jazz" / "half_break.md").write_text("---\ntitle: Half Break\n---\n", encoding="utf-8")
            (root / "_jazz" / "note.md").write_text("---\ntitle: Note\n---\n", encoding="utf-8")
            (root / "_jazz" / "ignored_move.md").write_text("---\ntitle: Ignored Move\n---\n", encoding="utf-8")
            (root / "_jazz" / "url_move.md").write_text("---\ntitle: Url Move\n---\n", encoding="utf-8")
            (root / "_aerials" / "pancake.md").write_text("---\ntitle: Pancake\n---\n", encoding="utf-8")

            (root / "_routines" / "routine_a.md").write_text("---\ntitle: Routine A\n---\n", encoding="utf-8")
            (root / "_routines" / "routine_b.md").write_text("---\ntitle: Routine B\n---\n", encoding="utf-8")

            (root / "_data" / "routines" / "routine_a.yml").write_text(
                "beats_per_bar: 8\n"
                "sections:\n"
                "  - id: s1\n"
                "    title: Note\n"
                "    bars:\n"
                "      - Boogie Back\n"
                "      - move: Custom Suzie\n"
                "        jazz: suzie_q\n"
                "        note: note this is ignored\n"
                "      - beats: 8\n"
                "        splits:\n"
                "          - move: Half Break\n"
                "            beats: 4\n"
                "          - move: Pancake\n"
                "            aerial: pancake\n"
                "            beats: 4\n"
                "      - move: Ignored Move\n"
                "        link: false\n"
                "      - move: Direct Link\n"
                "        url: /solo_jazz/url_move/?ref=1#top\n",
                encoding="utf-8",
            )
            (root / "_data" / "routines" / "routine_b.yml").write_text(
                "beats_per_bar: 8\n"
                "bars:\n"
                "  - Boogie Back\n"
                "  - move: Boogie Back\n"
                "    jazz: boogie_back\n"
                "  - move: Half Break\n"
                "    jazz: half_break\n",
                encoding="utf-8",
            )

            out_dir = root / "_out"
            precompute_data.main(["--project-dir", str(root), "--out-dir", str(out_dir), "--skip-css"])

            ent_idx = json.loads((out_dir / "entity_index.json").read_text(encoding="utf-8"))
            bl = json.loads((out_dir / "backlinks.json").read_text(encoding="utf-8"))
            hs = json.loads((out_dir / "homepage_showcase.json").read_text(encoding="utf-8"))
            t1 = json.loads((out_dir / "search" / "tier1.json").read_text(encoding="utf-8"))
            t2 = json.loads((out_dir / "search" / "tier2.json").read_text(encoding="utf-8"))

            boogie_ent = ent_idx["jazz/boogie_back"]
            self.assertEqual(boogie_ent["choreography_count"], 2)
            self.assertEqual(boogie_ent["filter_tokens"], "in_choreography routine_a routine_b")
            self.assertEqual(
                boogie_ent["choreographies"],
                [
                    {"id": "routine_a", "title": "Routine A", "url": "/routines/routine_a/", "occurrences": 1, "first_bar": 1},
                    {"id": "routine_b", "title": "Routine B", "url": "/routines/routine_b/", "occurrences": 2, "first_bar": 1},
                ],
            )
            self.assertEqual(ent_idx["jazz/suzie-q"]["choreography_count"], 1)
            self.assertEqual(ent_idx["jazz/suzie-q"]["choreographies"][0]["first_bar"], 2)
            self.assertEqual(ent_idx["jazz/half_break"]["choreography_count"], 2)
            self.assertEqual(ent_idx["jazz/url_move"]["choreography_count"], 1)
            self.assertEqual(ent_idx["aerials/pancake"]["choreography_count"], 1)
            self.assertNotIn("choreographies", ent_idx["jazz/note"])
            self.assertNotIn("choreographies", ent_idx["jazz/ignored_move"])

            jazz_filter = ent_idx["_category_filters"]["jazz"]
            self.assertEqual(jazz_filter["attr"], "data-move-choreographies")
            self.assertEqual(jazz_filter["total"], 6)
            self.assertEqual(
                jazz_filter["pills"],
                [
                    {"slug": "in_choreography", "label": "In Choreography", "count": 4},
                    {"slug": "routine_a", "label": "Routine A", "count": 4, "url": "/routines/routine_a/"},
                    {"slug": "routine_b", "label": "Routine B", "count": 2, "url": "/routines/routine_b/"},
                ],
            )

            self.assertNotIn("jazz/note", bl)
            self.assertNotIn("jazz/ignored_move", bl)
            self.assertEqual(bl["jazz/boogie_back"]["choreographies"], boogie_ent["choreographies"])
            self.assertEqual(
                {r["url"] for r in bl["jazz/boogie_back"]["refs"]},
                {"/routines/routine_a/", "/routines/routine_b/"},
            )

            hs_jazz_spot = {x["url"]: x for x in hs["spotlights"]["jazz"]}
            self.assertEqual(hs_jazz_spot["/jazz/boogie_back/"]["choreographies"], 2)
            self.assertEqual(hs_jazz_spot["/jazz/suzie-q/"]["choreographies"], 1)
            self.assertNotIn("choreographies", hs_jazz_spot["/jazz/note/"])

            hs_jazz_cat = next(c for c in hs["categories"] if c["key"] == "jazz")
            hs_jazz_topics = {x["url"]: x for x in hs_jazz_cat["topics"]}
            self.assertEqual(hs_jazz_topics["/jazz/boogie_back/"]["choreographies"], 2)
            self.assertNotIn("choreographies", hs_jazz_topics["/jazz/note/"])

            boogie_t1 = next(e for e in t1["entities"] if e["u"] == "/jazz/boogie_back/")
            self.assertEqual(boogie_t1["chc"], 2)
            self.assertIn("choreography", boogie_t1["a"].lower())
            suzie_t1 = next(e for e in t1["entities"] if e["u"] == "/jazz/suzie-q/")
            self.assertEqual(suzie_t1["chc"], 1)
            self.assertIn("choreography", suzie_t1["a"].lower())

            node_bin = shutil.which("node") or shutil.which("nodejs")
            gjs_bin = shutil.which("gjs")
            if node_bin or gjs_bin:
                ms_code = (REPO_ROOT / "assets" / "js" / "vendor" / "minisearch.min.js").read_text(encoding="utf-8")
                search_code = (REPO_ROOT / "assets" / "js" / "search.js").read_text(encoding="utf-8")
                harness_code = f"""
                var globalObj = typeof globalThis !== "undefined" ? globalThis : this;
                globalObj.window = globalObj;
                globalObj.setTimeout = function(fn, ms) {{
                  if (!ms) {{ globalObj.__deferredTier2 = fn; return 1; }}
                  return 1;
                }};
                var TIER1_DATA = {json.dumps(t1)};
                var TIER2_DATA = {json.dumps(t2)};
                var mockInput = {{ value: "", addEventListener: function() {{}}, setAttribute: function() {{}}, removeAttribute: function() {{}}, focus: function() {{}}, blur: function() {{}} }};
                var mockFilters = {{ innerHTML: "" }};
                var mockSubFilters = {{ innerHTML: "", hidden: true }};
                var mockMeta = {{ textContent: "" }};
                var mockResults = {{ innerHTML: "", querySelectorAll: function() {{ return []; }} }};
                var mockWidget = {{
                  dataset: {{}},
                  getAttribute: function(n) {{ return n === "data-lc-search-widget" ? "modal" : ""; }},
                  querySelector: function(sel) {{
                    if (sel === "[data-lc-search-input]") return mockInput;
                    if (sel === "[data-lc-search-filters]") return mockFilters;
                    if (sel === "[data-lc-search-subfilters]") return mockSubFilters;
                    if (sel === "[data-lc-search-meta]") return mockMeta;
                    if (sel === "[data-lc-search-results]") return mockResults;
                    return null;
                  }},
                  addEventListener: function() {{}},
                  contains: function() {{ return true; }}
                }};
                globalObj.document = {{
                  activeElement: mockInput,
                  querySelectorAll: function(sel) {{ return sel === "[data-lc-search-widget]" ? [mockWidget] : []; }},
                  addEventListener: function() {{}}
                }};
                globalObj.fetch = function(url) {{
                  if (url.indexOf("tier1.json") !== -1) return Promise.resolve({{ ok: true, json: function() {{ return Promise.resolve(TIER1_DATA); }} }});
                  if (url.indexOf("tier2.json") !== -1) return Promise.resolve({{ ok: true, json: function() {{ return Promise.resolve(TIER2_DATA); }} }});
                  throw new Error("Unexpected fetch: " + url);
                }};
                var cjsModule = {{ exports: {{}} }};
                (new Function("module", "exports", "define", {json.dumps(ms_code)}))(cjsModule, cjsModule.exports, undefined);
                globalObj.MiniSearch = cjsModule.exports.default || cjsModule.exports || globalObj.MiniSearch;
                (new Function({json.dumps(search_code)}))();
                async function runChoreoSearchChecks() {{
                  await window.LindySearch.activate();
                  var w = window.LindySearch.store.widgets[0];
                  mockInput.value = "Boogie Back";
                  w.state.cat = "jazz";
                  w.render();
                  if (mockResults.innerHTML.indexOf("2 Choreographies") === -1) {{
                    throw new Error("Expected '2 Choreographies' stat on Boogie Back: " + mockResults.innerHTML);
                  }}
                  mockInput.value = "Suzie Q";
                  w.state.cat = "jazz";
                  w.render();
                  if (mockResults.innerHTML.indexOf("1 Choreography") === -1) {{
                    throw new Error("Expected '1 Choreography' stat on Suzie Q: " + mockResults.innerHTML);
                  }}
                  return "CHOREO_SEARCH_OK";
                }}
                """
                harness_path = out_dir / "run_choreo_search_test.js"
                if node_bin:
                    harness_path.write_text(
                        harness_code + "\nrunChoreoSearchChecks().then(r => { console.log(r); process.exit(0); }).catch(e => { console.error(e); process.exit(1); });\n",
                        encoding="utf-8",
                    )
                    proc = subprocess.run([node_bin, str(harness_path)], capture_output=True, text=True, check=False)
                else:
                    harness_path.write_text(
                        harness_code
                        + "\nimports.mainloop;\nvar loopError = null;\nvar done = false;\n"
                        + "runChoreoSearchChecks().then(function(r) { print(r); done = true; }).catch(function(e) { loopError = e; done = true; });\n"
                        + "const GLib = imports.gi.GLib;\nconst ctx = GLib.MainContext.default();\n"
                        + "while (!done) { ctx.iteration(true); }\n"
                        + "if (loopError) { throw loopError; }\n",
                        encoding="utf-8",
                    )
                    proc = subprocess.run([gjs_bin, str(harness_path)], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, f"Choreo JS search harness failed:\n{proc.stdout}\n{proc.stderr}")
                self.assertIn("CHOREO_SEARCH_OK", proc.stdout)

    def test_real_archive_choreography_back_references_and_templates(self):
        with tempfile.TemporaryDirectory() as tmp:
            ent_idx = precompute_data.generate_entity_index(REPO_ROOT, archive=self.real_arc, out_dir=Path(tmp))

        shim_moves = {
            "boogie_back",
            "boogie_forward",
            "shim_sham_half_break",
            "shim_sham_pushes",
            "shim_sham_step",
            "shorty_george",
            "tackie_annie",
            "toba_break",
        }
        jive_moves = {
            "half_break",
            "mess_around",
            "suzie-q",
        }
        for stem in shim_moves:
            ent = ent_idx[f"jazz/{stem}"]
            self.assertIn("shim_sham", {c["id"] for c in ent["choreographies"]}, stem)
        for stem in jive_moves:
            ent = ent_idx[f"jazz/{stem}"]
            self.assertIn("doin_the_jive", {c["id"] for c in ent["choreographies"]}, stem)

        self.assertTrue({"mamas_stew", "shim_sham", "tranky_doo"} <= {c["id"] for c in ent_idx["jazz/boogie_back"]["choreographies"]})
        self.assertGreaterEqual(ent_idx["jazz/boogie_back"]["choreography_count"], 3)
        self.assertTrue({"doin_the_jive", "tranky_doo"} <= {c["id"] for c in ent_idx["jazz/suzie-q"]["choreographies"]})
        self.assertGreaterEqual(ent_idx["jazz/suzie-q"]["choreography_count"], 2)
        self.assertTrue({"mamas_stew", "tranky_doo"} <= {c["id"] for c in ent_idx["jazz/fall-off-the-log"]["choreographies"]})
        self.assertGreaterEqual(ent_idx["jazz/fall-off-the-log"]["choreography_count"], 2)

        jazz_filter = ent_idx["_category_filters"]["jazz"]
        self.assertEqual(jazz_filter["attr"], "data-move-choreographies")
        pill_counts = {p["slug"]: p["count"] for p in jazz_filter["pills"]}
        self.assertEqual(pill_counts["shim_sham"], 8)
        self.assertEqual(pill_counts["doin_the_jive"], 3)
        self.assertEqual(pill_counts["mamas_stew"], 7)
        self.assertEqual(pill_counts["tranky_doo"], 21)
        self.assertGreaterEqual(pill_counts["in_choreography"], 25)

        # Inline script compress.html safety checks
        for rel in ("_layouts/category_home.html", "_includes/homepage_showcase.html"):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for idx, m in enumerate(re.finditer(r"<script(?![^>]*type=['\"]application/json['\"])[^>]*>(.*?)</script>", txt, re.DOTALL)):
                for line in m.group(1).splitlines():
                    stripped = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', line)
                    stripped = stripped.replace("\\/", "")
                    self.assertNotIn("//", stripped, f"{rel} inline script #{idx} unsafe under compress.html: {line}")

        card_txt = (REPO_ROOT / "_includes" / "card.html").read_text(encoding="utf-8")
        self.assertIn('<article class="post-card', card_txt)
        self.assertIn('class="post-card__title-link"', card_txt)
        self.assertIn("post-card__sublink", card_txt)
        self.assertIn("post-card__stat--choreography", card_txt)
        self.assertIn("data-move-choreographies=", card_txt)
        self.assertNotIn('<a class="post-card"', card_txt)

        try:
            import sass  # noqa: F401
        except ImportError:
            pass
        else:
            with tempfile.TemporaryDirectory() as tmp:
                dest_css = Path(tmp) / "compiled_main.css"
                precompute_data.compile_css(REPO_ROOT, dest_css=dest_css)
                css_text = dest_css.read_text(encoding="utf-8")
                self.assertIn(".post-card__title-link", css_text)
                self.assertIn(".post-card__sublink", css_text)
                self.assertIn(".post-card__stat--choreography", css_text)
                self.assertIn(".post-card__choreos", css_text)
                self.assertIn(".showcase-tag__choreo-count", css_text)


if __name__ == "__main__":
    unittest.main()
