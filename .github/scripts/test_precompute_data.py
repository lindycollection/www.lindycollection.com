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

        shim_sham = ent_idx["routines/shim_sham"]
        self.assertTrue(shim_sham["has_choreography"])
        self.assertTrue(shim_sham["has_sync"])

        cab = ent_idx["people/cab_calloway"]
        self.assertTrue(cab["is_historical_figure"])
        self.assertEqual(cab["categories"], ["musician"])

        # All indexed clips on frankie_manning must exist in published archive clips
        frankie = ent_idx["people/frankie_manning"]
        for cslug in frankie["clips"]:
            self.assertIn(cslug, self.real_arc.clips_by_slug)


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
        self.assertEqual(hs["total_categories"], 7)
        self.assertGreater(hs["total_pages"], 500)
        for fig in hs["spotlights"]["historical_figures"]:
            self.assertNotIn("Wikipedia)", fig.get("excerpt", ""))
            self.assertNotIn("choreography", fig)

        inc_txt = (REPO_ROOT / "_includes" / "homepage_showcase.html").read_text(encoding="utf-8")
        self.assertIn("replace: '</', '<\\/'", inc_txt)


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

            self.assertEqual(cards["ig_prose"]["instagram_type"], "reel")
            self.assertEqual(cards["ig_prose"]["excerpt"], "Amazing swingout variations performed live with a big band!")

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


if __name__ == "__main__":
    unittest.main()
