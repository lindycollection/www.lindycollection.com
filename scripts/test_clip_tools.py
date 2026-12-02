#!/usr/bin/env python3
"""Unit and integration tests for clip_utils.py, add_clip.py, and add_playlist.py."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import frontmatter

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import add_clip  # noqa: E402
import add_playlist  # noqa: E402
import clip_utils as cu  # noqa: E402


def _mock_ydl_context(extract_return_value):
    ydl = mock.MagicMock()
    ydl.extract_info.side_effect = (
        extract_return_value if callable(extract_return_value) else lambda *a, **kw: extract_return_value
    )
    ctx = mock.MagicMock()
    ctx.__enter__.return_value = ydl
    return ctx


class TestClipUtils(unittest.TestCase):
    def test_parse_time_and_media_and_playlist_urls(self):
        self.assertIsNone(cu.parse_time_to_seconds(""))
        self.assertEqual(cu.parse_time_to_seconds("90"), 90)
        self.assertEqual(cu.parse_time_to_seconds("1:30"), 90)
        self.assertEqual(cu.parse_time_to_seconds("01:02:03"), 3723)
        with self.assertRaises(ValueError):
            cu.parse_time_to_seconds("bad")

        self.assertEqual(
            cu.parse_media_source("https://youtu.be/vnqnuNrgGps"),
            {"platform": "youtube", "youtube_id": "vnqnuNrgGps"},
        )
        self.assertEqual(
            cu.parse_media_source("https://www.instagram.com/user/reels/C9abc_123/"),
            {"platform": "instagram", "instagram_id": "C9abc_123", "instagram_type": "reel"},
        )
        self.assertEqual(
            cu.normalize_playlist_url(
                "https://www.youtube.com/watch?v=fA9Vyy21KZk&list=PL00oSiWZlEA04AZ05hTqjl_lYBQxpT-Yi"
            ),
            "https://www.youtube.com/playlist?list=PL00oSiWZlEA04AZ05hTqjl_lYBQxpT-Yi",
        )
        self.assertEqual(
            cu.normalize_playlist_url(
                r"https://www.youtube.com/watch\?v\=fA9Vyy21KZk\&list\=PL00oSiWZlEA04AZ05hTqjl_lYBQxpT-Yi"
            ),
            "https://www.youtube.com/playlist?list=PL00oSiWZlEA04AZ05hTqjl_lYBQxpT-Yi",
        )
        self.assertEqual(
            cu.normalize_playlist_url("https://www.youtube.com/watch?v=DzbAb70BinM&amp;list=PL123456&index=2"),
            "https://www.youtube.com/playlist?list=PL123456",
        )
        with self.assertRaises(ValueError):
            cu.normalize_playlist_url("https://www.youtube.com/watch?v=DzbAb70BinM")

    def test_unique_slug_and_meta_pairs(self):
        existing = {"ilhc_2024_open_lindy"}
        self.assertEqual(
            cu.generate_unique_clip_id("Herräng: Open Lindy!", existing),
            "herrang_open_lindy",
        )
        self.assertEqual(
            cu.generate_unique_clip_id("Open Lindy", existing, prefix="ilhc_2024"),
            "ilhc_2024_open_lindy_2",
        )
        self.assertEqual(
            cu.parse_meta_pairs(["published=false", "event=2024"]),
            {"published": False, "event": "2024"},
        )

    def test_parse_person_specs(self):
        self.assertEqual(cu.parse_person_spec("frankie_manning"), "frankie_manning")
        self.assertEqual(
            cu.parse_person_spec("chester_whitmore:0:42-3:35"),
            {"id": "chester_whitmore", "start_time": 42, "end_time": 215},
        )
        self.assertEqual(
            cu.parse_person_spec("chazz_young@-48"),
            {"id": "chazz_young", "end_time": 48},
        )
        self.assertEqual(
            cu.parse_person_spec("chester_whitmore=42-"),
            {"id": "chester_whitmore", "start_time": 42},
        )
        self.assertEqual(
            cu.parse_person_spec("norma_miller:10-40,180-225"),
            {
                "id": "norma_miller",
                "segments": [{"start_time": 10, "end_time": 40}, {"start_time": 180, "end_time": 225}],
            },
        )
        with self.assertRaises(ValueError):
            cu.parse_person_spec("bad_range:100-50")
        with self.assertRaises(ValueError):
            cu.parse_person_spec("missing_dash:42")


class TestAddClipAndPlaylist(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for folder in ("_clips", "_events", "_routines"):
            (self.root / folder).mkdir()
        (self.root / "_events" / "ilhc_2024.md").write_text(
            "---\nlayout: post\ntitle: ILHC 2024\nclips: []\ncrossref: event\ncrossref_id: ilhc_2024\n---\n",
            encoding="utf-8",
        )
        (self.root / "_routines" / "shim_sham.md").write_text(
            "---\nlayout: post\ntitle: Shim Sham\nclips:\n  - old_clip\n---\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    @mock.patch("clip_utils.yt_dlp.YoutubeDL")
    @mock.patch("builtins.input")
    def test_add_clip_interactive_and_page_association(self, mock_input, mock_ydl):
        mock_ydl.return_value = _mock_ydl_context({"title": "Al & Leon Shim Sham", "upload_date": "20230501"})
        # Inputs: URL, accept suggested clip_id, clip_type=tutorial, event=#1, start=y, 1:05, end=y, 2:10, assoc=y, routines, 1, assoc=n
        mock_input.side_effect = [
            "https://www.youtube.com/watch?v=abc123XYZ89",
            "",
            "tutorial",
            "1",
            "y",
            "1:05",
            "y",
            "2:10",
            "y",
            "routines",
            "1",
            "n",
        ]
        self.assertEqual(add_clip.main(["--root-dir", str(self.root)]), 0)

        clip_meta = frontmatter.load(self.root / "_clips" / "al_leon_shim_sham.md").metadata
        self.assertEqual(clip_meta["youtube_id"], "abc123XYZ89")
        self.assertEqual(clip_meta["event"], "ilhc_2024")
        self.assertEqual(clip_meta["clip_type"], "tutorial")
        self.assertEqual((clip_meta["start_time"], clip_meta["end_time"]), (65, 130))
        self.assertEqual(clip_meta["upload_date"], "2023-05-01")

        routine_clips = frontmatter.load(self.root / "_routines" / "shim_sham.md").metadata["clips"]
        self.assertEqual(routine_clips, ["old_clip", "al_leon_shim_sham"])

    @mock.patch("clip_utils.yt_dlp.YoutubeDL")
    def test_add_playlist_bulk_import_tags_event_and_skips_existing(self, mock_ydl):
        (self.root / "_clips" / "existing.md").write_text(
            "---\nclip_id: existing\nlayout: post\ntitle: Existing\nyoutube_id: vid00000001\n---\n",
            encoding="utf-8",
        )

        def fake_extract(url, download=False):
            if url == "https://www.youtube.com/playlist?list=PL00oSiWZlEA04AZ05hTqjl_lYBQxpT-Yi":
                return {
                    "title": "New Event 2025 Prelims",
                    "entries": [
                        {"id": "vid00000001", "title": "Existing"},
                        {"id": "vid00000002", "title": "[Private video]"},
                        {"id": "vid00000003", "title": "Open Lindy Prelims"},
                    ],
                }
            if url == "https://www.youtube.com/playlist?list=PLevent2025finals":
                return {
                    "title": "New Event 2025 Finals",
                    "entries": [
                        {"id": "vid00000003", "title": "Open Lindy Prelims"},
                        {"id": "vid00000004", "title": "Open Lindy Finals"},
                    ],
                }
            if "vid00000003" in url:
                return {"title": "Open Lindy Prelims", "timestamp": 1720706400}
            return {"title": "Open Lindy Finals", "timestamp": 1720706400}

        mock_ydl.side_effect = lambda *_a, **_kw: _mock_ydl_context(fake_extract)

        rc = add_playlist.main(
            [
                "https://www.youtube.com/watch?v=fA9Vyy21KZk&list=PL00oSiWZlEA04AZ05hTqjl_lYBQxpT-Yi",
                "PLevent2025finals",
                "--event",
                "new_event_2025",
                "--create-event",
                "--clip-type",
                "competition",
                "--id-prefix",
                "ne2025",
                "--meta",
                "published=true",
                "--yes",
                "--root-dir",
                str(self.root),
            ]
        )
        self.assertEqual(rc, 0)
        self.assertTrue((self.root / "_events" / "new_event_2025.md").is_file())

        created_files = sorted(p.name for p in (self.root / "_clips").glob("*.md"))
        self.assertEqual(
            created_files,
            ["existing.md", "ne2025_open_lindy_finals.md", "ne2025_open_lindy_prelims.md"],
        )

        meta = frontmatter.load(self.root / "_clips" / "ne2025_open_lindy_finals.md").metadata
        self.assertEqual(meta["event"], "new_event_2025")
        self.assertEqual(meta["clip_type"], "competition")
        self.assertEqual(meta["youtube_id"], "vid00000004")
        self.assertIs(meta["published"], True)
        self.assertIn("2024-07-11", meta["upload_date"])

    @mock.patch("clip_utils.yt_dlp.YoutubeDL")
    def test_empty_playlist_and_truncated_url_errors(self, mock_ydl):
        # Truncated watch URL without list= returns exit code 1 cleanly (no uncaught traceback)
        self.assertEqual(
            add_playlist.main(["https://www.youtube.com/watch?v=P2mVfKKiDgE", "--yes", "--root-dir", str(self.root)]),
            1,
        )

        # Playlist returning 0 playable entries raises RuntimeError (exit code 1) instead of silent 0
        mock_ydl.return_value = _mock_ydl_context({"title": "ILHC 2022 - Invitational Classic", "entries": []})
        self.assertEqual(
            add_playlist.main(
                [
                    "https://www.youtube.com/playlist?list=PL00oSiWZlEA0BjFxz289xV_nNJ4jYduVw",
                    "--yes",
                    "--root-dir",
                    str(self.root),
                ]
            ),
            1,
        )

        # Acronym event IDs get uppercase acronym titles (e.g. ilhc_2023 -> ILHC 2023)
        ev_path = cu.create_event_page("ilhc_2023", root_dir=self.root)
        self.assertEqual(frontmatter.load(ev_path).metadata["title"], "ILHC 2023")

    @mock.patch("clip_utils.yt_dlp.YoutubeDL")
    def test_add_clip_with_people_and_create_people(self, mock_ydl):
        mock_ydl.return_value = _mock_ydl_context({"title": "After Seben Recreation", "upload_date": "20131230"})
        rc = add_clip.main(
            [
                "https://www.youtube.com/watch?v=XxZ_GFF2ElE",
                "--person",
                "chazz_young:0-48",
                "--person",
                "chester_whitmore:0:42-3:35",
                "--person",
                "frankie_manning",
                "--create-people",
                "--yes",
                "--root-dir",
                str(self.root),
            ]
        )
        self.assertEqual(rc, 0)
        clip_meta = frontmatter.load(self.root / "_clips" / "after_seben_recreation.md").metadata
        self.assertEqual(
            clip_meta["people"],
            [
                {"id": "chazz_young", "start_time": 0, "end_time": 48},
                {"id": "chester_whitmore", "start_time": 42, "end_time": 215},
                "frankie_manning",
            ],
        )
        person_doc = frontmatter.load(self.root / "_people" / "chester_whitmore.md")
        self.assertEqual(person_doc.metadata["title"], "Chester Whitmore")
        self.assertNotIn("historical_figure", person_doc.metadata)

        hist_path = cu.create_person_page(
            "willa_mae_ricker",
            historical_figure=True,
            categories=["dancer", "instructor"],
            root_dir=self.root,
        )
        self.assertEqual(hist_path, self.root / "_people" / "historical_figures" / "willa_mae_ricker.md")
        hist_meta = frontmatter.load(hist_path).metadata
        self.assertNotIn("historical_figure", hist_meta)
        self.assertNotIn("permalink", hist_meta)
        self.assertEqual(hist_meta["categories"], ["dancer", "instructor"])

        # ensure_person_page detects existing person inside _people/historical_figures/ without duplicating
        cu.ensure_person_page("willa_mae_ricker", self.root, create_person=True)
        self.assertFalse((self.root / "_people" / "willa_mae_ricker.md").exists())


if __name__ == "__main__":
    unittest.main()
