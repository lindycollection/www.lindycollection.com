#!/usr/bin/env python3
"""Unit and integration tests for clip_utils.py, add_clip.py, add_playlist.py, and backup_clips.py."""

from __future__ import annotations

from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

import frontmatter

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import add_clip  # noqa: E402
import add_playlist  # noqa: E402
import backup_clips  # noqa: E402
import clip_utils as cu  # noqa: E402
import youtube_api as yt_api  # noqa: E402
from yt_dlp.utils import DownloadError  # noqa: E402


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
            cu.generate_unique_clip_id(
                "ShortCase: Hong Wee & Alexandra",
                set(),
                prefix="singapore_lindy_revolution_2015",
            ),
            "singapore_lindy_revolution_2015_shortcase_hong_wee",
        )
        self.assertEqual(
            cu.generate_unique_clip_id(
                "Singapore Lindy Revolution 2015 Teachers Performance",
                set(),
                prefix="singapore_lindy_revolution_2015",
            ),
            "singapore_lindy_revolution_2015_teachers_performance",
        )
        self.assertEqual(
            cu.generate_unique_clip_id(
                "KLHC 2012 Showcase",
                set(),
                prefix="korean_lindy_hop_championships_2012",
            ),
            "korean_lindy_hop_championships_2012_klhc_2012_showcase",
        )
        self.assertEqual(cu._default_event_title("sea_jam_2005"), "SEA Jam 2005")
        self.assertEqual(
            cu.parse_meta_pairs(["published=false", "event=2024"]),
            {"published": False, "event": "2024"},
        )

    def test_cookies_temp_copy_does_not_mutate_original_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_cookie = Path(tmpdir) / "yt-cookies.txt"
            orig_content = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t9999999999\tTEST\t1\n"
            orig_cookie.write_text(orig_content, encoding="utf-8")

            resolved = cu.resolve_yt_cookies_path(orig_cookie)
            self.assertEqual(resolved, orig_cookie)
            self.assertIsNone(cu.resolve_yt_cookies_path(Path(tmpdir) / "missing.txt"))

            tmp_copy = cu._prepare_temp_cookiefile(resolved)
            self.assertIsNotNone(tmp_copy)
            self.assertNotEqual(Path(tmp_copy).resolve(), orig_cookie.resolve())
            Path(tmp_copy).write_text("mutated", encoding="utf-8")
            self.assertEqual(orig_cookie.read_text(encoding="utf-8"), orig_content)
            # Clean cache entry for isolated test hygiene
            cu._TEMP_COOKIE_CACHE.pop(orig_cookie.resolve(), None)
            Path(tmp_copy).unlink(missing_ok=True)

            # Unauthenticated fallback when extraction fails with cookies
            calls = []

            def fake_ydl_ctor(opts):
                calls.append("cookiefile" in opts)
                if "cookiefile" in opts:
                    return _mock_ydl_context(lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("stale cookie")))
                return _mock_ydl_context({"title": "Fallback Title", "upload_date": "20240102"})

            with mock.patch("clip_utils.yt_dlp.YoutubeDL", side_effect=fake_ydl_ctor):
                info = cu.fetch_clip_metadata("dQw4w9WgXcQ", cookies_file=orig_cookie, use_youtube_api=False)
            self.assertEqual(calls, [True, False])
            self.assertEqual(info["title"], "Fallback Title")
            cu._TEMP_COOKIE_CACHE.pop(orig_cookie.resolve(), None)

    def test_parse_person_specs(self):
        self.assertEqual(cu.parse_person_spec("frankie_manning"), "frankie_manning")
        self.assertEqual(cu.parse_person_spec("Chester Whitmore"), "chester_whitmore")
        self.assertEqual(
            cu.parse_person_specs(["frankie_manning", "frankie_manning", "norma_miller"]),
            ["frankie_manning", "norma_miller"],
        )
        for timed_spec in (
            "chester_whitmore:0:42-3:35",
            "chazz_young@-48",
            "chester_whitmore=42-",
            "norma_miller:10-40,180-225",
        ):
            with self.assertRaises(ValueError):
                cu.parse_person_spec(timed_spec)
        with self.assertRaises(ValueError):
            cu.parse_person_spec("")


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
        self.assertNotIn("clip_id", clip_meta)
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
            "---\nlayout: post\ntitle: Existing\nyoutube_id: vid00000001\n---\n",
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
                        {"id": "jj7kMw97ksA", "title": ""},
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
            if "jj7kMw97ksA" in url:
                raise DownloadError("ERROR: [youtube] jj7kMw97ksA: Private video. Sign in if granted access.")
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
                "chazz_young",
                "--person",
                "chester_whitmore",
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
                "chazz_young",
                "chester_whitmore",
                "frankie_manning",
            ],
        )
        person_doc = frontmatter.load(self.root / "_people" / "chester_whitmore.md")
        self.assertEqual(person_doc.metadata["title"], "Chester Whitmore")
        self.assertEqual(person_doc.content.strip(), "")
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

    @mock.patch("clip_utils.yt_dlp.YoutubeDL")
    def test_add_clip_with_create_event_id_prefix_and_unavailable_rejection(self, mock_ydl):
        mock_ydl.return_value = _mock_ydl_context({"title": "Frankie Shim Sham", "upload_date": "20050601"})
        rc = add_clip.main(
            [
                "https://www.youtube.com/watch?v=abc123XYZ89",
                "--event",
                "sea_jam_2005",
                "--create-event",
                "--id-prefix",
                "sea_jam_2005",
                "--clip-type",
                "routine",
                "--no-cookies",
                "--no-youtube-api",
                "--yes",
                "--root-dir",
                str(self.root),
            ]
        )
        self.assertEqual(rc, 0)
        self.assertTrue((self.root / "_events" / "sea_jam_2005.md").is_file())
        ev_meta = frontmatter.load(self.root / "_events" / "sea_jam_2005.md").metadata
        self.assertEqual(ev_meta["title"], "SEA Jam 2005")
        self.assertTrue((self.root / "_clips" / "sea_jam_2005_frankie_shim_sham.md").is_file())

        # Unavailable clip returns non-zero and writes nothing
        mock_ydl.return_value = _mock_ydl_context({"title": "[Private video]", "availability": "private"})
        rc_unavail = add_clip.main(
            [
                "https://www.youtube.com/watch?v=zzz999XXX00",
                "--no-cookies",
                "--no-youtube-api",
                "--yes",
                "--root-dir",
                str(self.root),
            ]
        )
        self.assertEqual(rc_unavail, 1)
        self.assertEqual(sorted(p.name for p in (self.root / "_clips").glob("*.md")), ["sea_jam_2005_frankie_shim_sham.md"])


class TestBackupClips(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clips_dir = self.root / "_clips"
        self.clips_dir.mkdir()
        self.backup_dir = self.root / "backup"

    def tearDown(self):
        self.tmp.cleanup()

    def _write_clip(self, stem: str, content: str) -> Path:
        path = self.clips_dir / f"{stem}.md"
        path.write_text(content, encoding="utf-8")
        return path

    def test_extract_target_from_metadata(self):
        self.assertEqual(
            backup_clips.extract_target_from_metadata({"youtube_id": "-abc123XYZ8"}),
            ("youtube", "-abc123XYZ8", "https://www.youtube.com/watch?v=-abc123XYZ8"),
        )
        self.assertEqual(
            backup_clips.extract_target_from_metadata({"youtube_playlist": "PLPvg9PA35V8MoRY&index=2"}),
            ("youtube_playlist", "PLPvg9PA35V8MoRY", "https://www.youtube.com/playlist?list=PLPvg9PA35V8MoRY"),
        )
        self.assertEqual(
            backup_clips.extract_target_from_metadata({"instagram_id": "DgO63c6zZZ6", "instagram_type": "reels"}),
            ("instagram", "DgO63c6zZZ6", "https://www.instagram.com/reel/DgO63c6zZZ6/"),
        )
        self.assertEqual(
            backup_clips.extract_target_from_metadata({"instagram_id": "DYMwPIgBh1h"}),
            ("instagram", "DYMwPIgBh1h", "https://www.instagram.com/p/DYMwPIgBh1h/"),
        )
        with self.assertRaises(ValueError):
            backup_clips.extract_target_from_metadata({"youtube_id": "too_short"})
        with self.assertRaises(ValueError):
            backup_clips.extract_target_from_metadata({"title": "No Media Key"})

    def test_scan_existing_downloads_handles_complete_incomplete_and_archive(self):
        self.backup_dir.mkdir()
        (self.backup_dir / "doneVid0001.mp4").write_bytes(b"video-data")
        (self.backup_dir / "emptyVid002.mp4").write_bytes(b"")
        (self.backup_dir / "partVid0003.mp4").write_bytes(b"partial")
        (self.backup_dir / "partVid0003.mp4.part").write_bytes(b"in-progress")
        (self.backup_dir / "streamVid04.f137.mp4").write_bytes(b"video-only-stream")

        archive = self.backup_dir / ".yt-dlp-archive.txt"
        archive.write_text(
            "youtube archived005\ninstagram igArchived6\nyoutube partVid0003\n",
            encoding="utf-8",
        )

        existing = backup_clips.scan_existing_downloads(self.backup_dir, archive)
        self.assertIn(("youtube", "doneVid0001"), existing)
        self.assertIn(("youtube", "archived005"), existing)
        self.assertIn(("instagram", "igArchived6"), existing)
        self.assertNotIn(("youtube", "emptyVid002"), existing)
        self.assertNotIn(("youtube", "partVid0003"), existing)
        self.assertNotIn(("youtube", "streamVid04"), existing)

    @mock.patch("backup_clips.yt_dlp.YoutubeDL")
    def test_backup_deduplicates_skips_existing_and_unpublished_and_handles_playlists(self, mock_ydl_cls):
        # 1. Already backed up on disk -> pre-skipped without calling yt-dlp
        self.backup_dir.mkdir()
        (self.backup_dir / "already0001.webm").write_bytes(b"existing-video")
        self._write_clip(
            "clip_existing",
            "---\nlayout: post\ntitle: Existing\nyoutube_id: already0001\n---\n",
        )
        # 2. Duplicate youtube_id across two clips (and markdown body containing '---' rule)
        self._write_clip(
            "clip_dup_a",
            "---\nlayout: post\ntitle: Dup A\nyoutube_id: freshVid002\nstart_time: 10\n---\nBody\n---\nMore text: a: b\n",
        )
        self._write_clip(
            "clip_dup_b",
            "---\nlayout: post\ntitle: Dup B\nyoutube_id: freshVid002\nstart_time: 40\n---\n",
        )
        # 3. Instagram reel
        self._write_clip(
            "clip_ig",
            "---\nlayout: post\ntitle: IG Reel\ninstagram_id: DgO63c6zZZ6\ninstagram_type: reel\n---\n",
        )
        # 4. Two playlist clips sharing the same underlying playlist ID
        self._write_clip(
            "clip_pl_1",
            "---\nlayout: post\ntitle: Playlist 1\nyoutube_playlist: PLabc123\n---\n",
        )
        self._write_clip(
            "clip_pl_2",
            "---\nlayout: post\ntitle: Playlist 2\nyoutube_playlist: 'PLabc123&index=2'\n---\n",
        )
        # 5. Unpublished dead clip -> skipped by default
        self._write_clip(
            "clip_dead",
            "---\nlayout: post\ntitle: Dead\nyoutube_id: deadVid0009\npublished: false\n---\n",
        )

        downloaded_calls: list[tuple[bool, list[str]]] = []

        def make_ydl(opts):
            inst = mock.MagicMock()
            inst._download_retcode = 0

            def fake_download(urls):
                downloaded_calls.append((bool(opts.get("noplaylist")), list(urls)))
                return 0

            inst.download.side_effect = fake_download
            ctx = mock.MagicMock()
            ctx.__enter__.return_value = inst
            return ctx

        mock_ydl_cls.side_effect = make_ydl

        # Dry-run first: must not invoke YoutubeDL
        dry_out = self.root / "dry_backup"
        self.assertEqual(
            backup_clips.main(["--dry-run", "--output-dir", str(dry_out), "--root-dir", str(self.root)]),
            0,
        )
        self.assertFalse(dry_out.exists())
        mock_ydl_cls.assert_not_called()

        # Real run
        rc = backup_clips.main(["--root-dir", str(self.root), "--no-sleep", "--quiet"])
        self.assertEqual(rc, 0)
        self.assertEqual(
            downloaded_calls,
            [
                (True, ["https://www.youtube.com/watch?v=freshVid002"]),
                (True, ["https://www.instagram.com/reel/DgO63c6zZZ6/"]),
                (False, ["https://www.youtube.com/playlist?list=PLabc123"]),
            ],
        )

    @mock.patch("backup_clips.yt_dlp.YoutubeDL")
    def test_backup_continues_on_download_and_schema_errors_and_returns_nonzero(self, mock_ydl_cls):
        self._write_clip("bad_clip", "---\nlayout: post\ntitle: Missing Media\n---\n")
        self._write_clip("failing_clip", "---\nlayout: post\ntitle: Private\nyoutube_id: failVid0001\n---\n")
        self._write_clip("good_clip", "---\nlayout: post\ntitle: Good\nyoutube_id: goodVid0002\n---\n")

        seen_urls: list[str] = []
        inst = mock.MagicMock()
        inst._download_retcode = 0

        def fake_download(urls):
            seen_urls.extend(urls)
            if "failVid0001" in urls[0]:
                raise DownloadError("Video unavailable")
            return 0

        inst.download.side_effect = fake_download
        ctx = mock.MagicMock()
        ctx.__enter__.return_value = inst
        mock_ydl_cls.return_value = ctx

        rc = backup_clips.main(["--root-dir", str(self.root), "--no-sleep", "--quiet"])
        self.assertEqual(rc, 1)
        self.assertEqual(
            seen_urls,
            [
                "https://www.youtube.com/watch?v=failVid0001",
                "https://www.youtube.com/watch?v=goodVid0002",
            ],
        )

    @mock.patch("backup_clips.yt_dlp.YoutubeDL")
    def test_backup_rotates_session_and_retries_on_youtube_rate_limit(self, mock_ydl_cls):
        self._write_clip("rl_clip", "---\nlayout: post\ntitle: Rate Limited\nyoutube_id: rateLim0001\n---\n")

        sessions_created = 0

        def make_ydl(_opts):
            nonlocal sessions_created
            sessions_created += 1
            session_num = sessions_created
            inst = mock.MagicMock()
            inst._download_retcode = 0

            def fake_download(_urls):
                if session_num == 1:
                    raise DownloadError(
                        "ERROR: [youtube] rateLim0001: Video unavailable. "
                        "This content isn't available, try again later. "
                        "The current session has been rate-limited by YouTube for up to an hour."
                    )
                return 0

            inst.download.side_effect = fake_download
            ctx = mock.MagicMock()
            ctx.__enter__.return_value = inst
            return ctx

        mock_ydl_cls.side_effect = make_ydl
        rc = backup_clips.main(["--root-dir", str(self.root), "--no-sleep", "--quiet"])
        self.assertEqual(rc, 0)
        self.assertEqual(sessions_created, 2)
        self.assertTrue(backup_clips.is_rate_limit_error("ERROR: unable to download video data: HTTP Error 403: Forbidden"))

    def test_all_repository_clips_produce_valid_backup_targets(self):
        clip_paths, missing = backup_clips.resolve_clip_paths(cu.REPO_ROOT / "_clips")
        self.assertEqual(missing, [])
        self.assertGreater(len(clip_paths), 0)
        targets, _unpublished, _filtered, errors = backup_clips.collect_backup_targets(clip_paths)
        self.assertEqual(errors, {})
        self.assertGreater(len(targets), 0)

    def test_polite_defaults_preserve_original_stream_selection_and_rate_limit_parsing(self):
        self.assertGreaterEqual(backup_clips.DEFAULT_SLEEP_REQUESTS, 2.0)
        self.assertGreaterEqual(backup_clips.DEFAULT_SLEEP_INTERVAL, 10.0)
        self.assertGreaterEqual(backup_clips.DEFAULT_MAX_SLEEP_INTERVAL, 30.0)
        self.assertEqual(backup_clips.parse_rate_limit_bytes("3M"), 3 * 1024 * 1024)
        self.assertEqual(backup_clips.parse_rate_limit_bytes("500K"), 500 * 1024)
        self.assertIsNone(backup_clips.parse_rate_limit_bytes("0"))
        self.assertIsNone(backup_clips.parse_rate_limit_bytes("none"))
        with self.assertRaises(ValueError):
            backup_clips.parse_rate_limit_bytes("not_a_speed")

        opts = backup_clips.build_ydl_options(
            self.backup_dir,
            sleep_requests=2.0,
            ratelimit_bytes=backup_clips.parse_rate_limit_bytes("3M"),
        )
        self.assertNotIn("format_sort", opts)
        self.assertNotIn("format", opts)
        self.assertEqual(opts["ratelimit"], 3 * 1024 * 1024)
        self.assertEqual(opts["sleep_interval_requests"], 2.0)

    @mock.patch("backup_clips.yt_dlp.YoutubeDL")
    def test_steady_session_without_artificial_15_clip_rotation(self, mock_ydl_cls):
        for i in range(20):
            self._write_clip(
                f"clip_{i:02d}",
                f"---\nlayout: post\ntitle: Clip {i}\nyoutube_id: vidNum{i:05d}\n---\n",
            )
        sessions_created = 0

        def make_ydl(_opts):
            nonlocal sessions_created
            sessions_created += 1
            inst = mock.MagicMock()
            inst._download_retcode = 0
            inst.download.return_value = 0
            ctx = mock.MagicMock()
            ctx.__enter__.return_value = inst
            return ctx

        mock_ydl_cls.side_effect = make_ydl
        rc = backup_clips.main(["--root-dir", str(self.root), "--no-sleep", "--quiet"])
        self.assertEqual(rc, 0)
        # Must reuse 1 steady YoutubeDL session rather than minting new anonymous sessions every 15 videos
        self.assertEqual(sessions_created, 1)

    @mock.patch("backup_clips.yt_dlp.YoutubeDL")
    def test_circuit_breaker_stops_immediately_on_bot_wall_or_persistent_rate_limit(self, mock_ydl_cls):
        for i in range(1, 5):
            self._write_clip(
                f"bot_clip_{i}",
                f"---\nlayout: post\ntitle: Bot {i}\nyoutube_id: botWall000{i}\n---\n",
            )

        attempted_urls: list[str] = []
        sessions_created = 0

        def make_bot_ydl(_opts):
            nonlocal sessions_created
            sessions_created += 1
            inst = mock.MagicMock()
            inst._download_retcode = 0

            def fake_download(urls):
                attempted_urls.extend(urls)
                raise DownloadError(
                    "ERROR: [youtube] botWall0001: Sign in to confirm you\u2019re not a bot. "
                    "This helps protect our community."
                )

            inst.download.side_effect = fake_download
            ctx = mock.MagicMock()
            ctx.__enter__.return_value = inst
            return ctx

        mock_ydl_cls.side_effect = make_bot_ydl
        rc = backup_clips.main(["--root-dir", str(self.root), "--no-sleep", "--quiet"])
        self.assertEqual(rc, 1)
        # Zero retries and zero attempts on clips 2..4 when YouTube throws the bot wall!
        self.assertEqual(sessions_created, 1)
        self.assertEqual(attempted_urls, ["https://www.youtube.com/watch?v=botWall0001"])

        # Persistent session rate-limit (retries once, fails again, then circuit-breaks before clip 2!)
        attempted_urls.clear()
        sessions_created = 0

        def make_persistent_rl_ydl(_opts):
            nonlocal sessions_created
            sessions_created += 1
            inst = mock.MagicMock()
            inst._download_retcode = 0

            def fake_download(urls):
                attempted_urls.extend(urls)
                raise DownloadError("ERROR: unable to download video data: HTTP Error 403: Forbidden")

            inst.download.side_effect = fake_download
            ctx = mock.MagicMock()
            ctx.__enter__.return_value = inst
            return ctx

        mock_ydl_cls.side_effect = make_persistent_rl_ydl
        rc2 = backup_clips.main(["--root-dir", str(self.root), "--no-sleep", "--quiet"])
        self.assertEqual(rc2, 1)
        self.assertEqual(sessions_created, 2)
        self.assertEqual(
            attempted_urls,
            [
                "https://www.youtube.com/watch?v=botWall0001",
                "https://www.youtube.com/watch?v=botWall0001",
            ],
        )

    @mock.patch("backup_clips.yt_dlp.YoutubeDL")
    def test_worktree_auto_discovers_main_repo_backup_directory(self, mock_ydl_cls):
        # Simulate a main Git checkout with ./backup/ containing already0001.mp4, plus a linked Git worktree
        main_repo = self.root / "main_repo"
        (main_repo / ".git" / "worktrees" / "feature_wt").mkdir(parents=True)
        (main_repo / ".git" / "worktrees" / "feature_wt" / "commondir").write_text("../..\n", encoding="utf-8")
        (main_repo / "backup").mkdir()
        (main_repo / "backup" / "already0001.mp4").write_bytes(b"already-downloaded-in-main")

        wt_repo = self.root / "worktrees" / "feature_wt"
        (wt_repo / "_clips").mkdir(parents=True)
        (wt_repo / ".git").write_text(
            f"gitdir: {main_repo / '.git' / 'worktrees' / 'feature_wt'}\n",
            encoding="utf-8",
        )
        (wt_repo / "_clips" / "c1.md").write_text(
            "---\nlayout: post\ntitle: Already\nyoutube_id: already0001\n---\n",
            encoding="utf-8",
        )

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LINDY_BACKUP_DIR", None)
            self.assertEqual(yt_api.discover_git_main_worktree(wt_repo), main_repo.resolve())
            self.assertEqual(yt_api.resolve_backup_dir(wt_repo), (main_repo / "backup").resolve())
            rc = backup_clips.main(["--root-dir", str(wt_repo), "--no-sleep", "--quiet"])

        self.assertEqual(rc, 0)
        # Because already0001.mp4 exists in main_repo/backup, YoutubeDL is never called!
        mock_ydl_cls.assert_not_called()


class TestYouTubeDataApiAndLocalBackupPlayer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for folder in ("_clips", "_events"):
            (self.root / folder).mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_duration_chapters_and_backup_priority_helpers(self):
        self.assertEqual(yt_api.parse_iso8601_duration("PT3M42S"), 222)
        self.assertEqual(yt_api.parse_iso8601_duration("PT1H02M03S"), 3723)
        self.assertEqual(yt_api.parse_iso8601_duration("P1DT1H"), 90000)
        self.assertEqual(yt_api.parse_iso8601_duration("PT0S"), 0)
        self.assertIsNone(yt_api.parse_iso8601_duration(""))
        self.assertIsNone(yt_api.parse_iso8601_duration("invalid"))

        desc = "ILHC Finals\n0:00 Intro & Jam\n1:15 - Spotlights\n[3:30] All-Skate\n"
        chaps = yt_api.parse_chapters_from_description(desc, duration_sec=300)
        self.assertEqual(
            chaps,
            [
                {"start_time": 0, "end_time": 75, "title": "Intro & Jam"},
                {"start_time": 75, "end_time": 210, "title": "Spotlights"},
                {"start_time": 210, "end_time": 300, "title": "All-Skate"},
            ],
        )
        # Single timestamp without 0:00 start is not misread as chapters
        self.assertEqual(yt_api.parse_chapters_from_description("Jump to 1:20 for the flip!", 200), [])

        # MP4 container wins over MKV/WebM when multiple exist; incomplete/stream fragments ignored
        bdir = self.root / "backup"
        bdir.mkdir()
        (bdir / "vidMP4Wins1.mkv").write_bytes(b"mkv")
        (bdir / "vidMP4Wins1.mp4").write_bytes(b"mp4")
        (bdir / "vidPartOnly.mp4").write_bytes(b"partial")
        (bdir / "vidPartOnly.mp4.part").write_bytes(b"part")
        (bdir / "vidFragOnly.f137.mp4").write_bytes(b"frag")
        idx = yt_api.index_backup_files_by_id(bdir)
        self.assertEqual(idx["vidMP4Wins1"].name, "vidMP4Wins1.mp4")
        self.assertNotIn("vidPartOnly", idx)
        self.assertNotIn("vidFragOnly", idx)

    @mock.patch("clip_utils.yt_dlp.YoutubeDL")
    def test_add_clip_and_playlist_via_youtube_data_api_v3_and_fallback(self, mock_ydl_cls):
        # Ensure yt-dlp is NEVER invoked when YouTube Data API v3 succeeds!
        mock_ydl_cls.side_effect = AssertionError("yt-dlp must not be called when YouTube Data API v3 succeeds!")
        api_calls: list[tuple[str, str]] = []

        def fake_urlopen(req: urllib.request.Request, timeout: int = 30):
            # Verify API key is sent in X-Goog-Api-Key header and NOT leaked in URL query string
            self.assertNotIn("test-yt-key-123", req.full_url)
            self.assertEqual(req.get_header("X-goog-api-key"), "test-yt-key-123")
            api_calls.append((req.get_method(), req.full_url))

            if "/youtube/v3/videos" in req.full_url:
                body = {
                    "items": [
                        {
                            "id": "apiVid00001",
                            "snippet": {
                                "title": "ILHC 2024 Classic Finals",
                                "description": "0:00 Jam\n1:10 Spotlights",
                                "publishedAt": "2024-05-26T18:00:00Z",
                                "channelTitle": "ILHC Official",
                            },
                            "contentDetails": {"duration": "PT4M15S"},
                            "status": {"privacyStatus": "public"},
                        }
                    ]
                }
            elif "/youtube/v3/playlists" in req.full_url:
                body = {"items": [{"id": "PLapiTest1", "snippet": {"title": "API Event Playlist"}}]}
            elif "/youtube/v3/playlistItems" in req.full_url:
                if "pageToken=PAGE2" not in req.full_url:
                    body = {
                        "nextPageToken": "PAGE2",
                        "items": [
                            {
                                "snippet": {"title": "Heat 1", "resourceId": {"videoId": "plApiVid001"}},
                                "contentDetails": {"videoPublishedAt": "2024-06-01T12:00:00Z"},
                                "status": {"privacyStatus": "public"},
                            },
                            {
                                "snippet": {"title": "Private video", "resourceId": {"videoId": "plPrivVid02"}},
                                "contentDetails": {},
                                "status": {"privacyStatus": "private"},
                            },
                        ],
                    }
                else:
                    body = {
                        "items": [
                            {
                                "snippet": {"title": "Heat 2", "resourceId": {"videoId": "plApiVid003"}},
                                "contentDetails": {"videoPublishedAt": "2024-06-02T12:00:00Z"},
                                "status": {"privacyStatus": "unlisted"},
                            }
                        ]
                    }
            else:
                raise AssertionError(f"Unexpected URL: {req.full_url}")

            resp = mock.MagicMock()
            resp.read.return_value = json.dumps(body).encode("utf-8")
            resp.__enter__.return_value = resp
            return resp

        with mock.patch("youtube_api.urllib.request.urlopen", side_effect=fake_urlopen):
            # 1. Batch chunking >50 IDs sends 2 chunked requests
            many_ids = [f"vidChunk{i:03d}" for i in range(55)] + ["apiVid00001"]
            batch_res = yt_api.fetch_youtube_videos_batch(many_ids, "test-yt-key-123")
            self.assertEqual(len(api_calls), 2)
            self.assertEqual(batch_res["apiVid00001"]["duration_sec"], 255)
            self.assertEqual(len(batch_res["apiVid00001"]["chapters"]), 2)

            # 2. add_clip.py via --youtube-api-key (0 yt-dlp calls)
            rc_clip = add_clip.main(
                [
                    "https://www.youtube.com/watch?v=apiVid00001",
                    "--youtube-api-key",
                    "test-yt-key-123",
                    "--clip-type",
                    "competition",
                    "--yes",
                    "--root-dir",
                    str(self.root),
                ]
            )
            self.assertEqual(rc_clip, 0)
            c_meta = frontmatter.load(self.root / "_clips" / "ilhc_2024_classic_finals.md").metadata
            self.assertEqual(c_meta["youtube_id"], "apiVid00001")
            self.assertEqual(c_meta["upload_date"], "2024-05-26T18:00:00Z")

            # 3. add_playlist.py via YOUTUBE_API_KEY env var (paginates playlistItems, skips private, 0 per-video lookups!)
            api_calls.clear()
            with mock.patch.dict(os.environ, {"YOUTUBE_API_KEY": "test-yt-key-123"}):
                rc_pl = add_playlist.main(
                    [
                        "PLapiTest1",
                        "--event",
                        "api_ev_2024",
                        "--create-event",
                        "--yes",
                        "--root-dir",
                        str(self.root),
                    ]
                )
            self.assertEqual(rc_pl, 0)
            # Exactly 3 API calls: 1 playlists.list + 2 paginated playlistItems.list (0 per-video calls!)
            self.assertEqual(len(api_calls), 3)
            self.assertTrue((self.root / "_clips" / "heat_1.md").is_file())
            self.assertTrue((self.root / "_clips" / "heat_2.md").is_file())
            self.assertEqual(
                frontmatter.load(self.root / "_clips" / "heat_2.md").metadata["upload_date"],
                "2024-06-02T12:00:00Z",
            )

    def test_standalone_backup_media_server_cors_and_byte_range(self):
        bdir = self.root / "backup"
        bdir.mkdir()
        payload = b"0123456789abcdefMP4PAYLOAD"
        (bdir / "locVid00001.mp4").write_bytes(payload)

        # Test HTTP handler via serve_local_backup_media logic on ephemeral port
        class _MiniHandler(urllib.request.BaseHandler):
            pass

        del _MiniHandler
        # Spin up youtube_api's HTTP handler in a background thread by patching ThreadingHTTPServer port=0
        real_server_cls = ThreadingHTTPServer
        holder: dict[str, ThreadingHTTPServer] = {}

        def capture_server(addr, handler_cls):
            srv = real_server_cls((addr[0], 0), handler_cls)
            holder["srv"] = srv
            return srv

        with mock.patch("youtube_api.ThreadingHTTPServer", side_effect=capture_server):
            t = threading.Thread(
                target=yt_api.serve_local_backup_media,
                kwargs={"backup_dir": bdir, "host": "127.0.0.1", "port": 0},
                daemon=True,
            )
            t.start()
            while "srv" not in holder:
                pass
            srv = holder["srv"]
            port = srv.server_address[1]
            try:
                req_idx = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-index",
                    headers={"Origin": "http://localhost:4000"},
                )
                with urllib.request.urlopen(req_idx, timeout=5) as r_idx:
                    self.assertEqual(r_idx.headers.get("Access-Control-Allow-Origin"), "http://localhost:4000")
                    idx_data = json.loads(r_idx.read().decode("utf-8"))
                    self.assertEqual(idx_data["backups"], {"locVid00001": ".mp4"})

                # Untrusted non-localhost Origin must NOT receive Access-Control-Allow-Origin
                req_evil = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-index",
                    headers={"Origin": "https://evil.example"},
                )
                with urllib.request.urlopen(req_evil, timeout=5) as r_evil:
                    self.assertIsNone(r_evil.headers.get("Access-Control-Allow-Origin"))

                # Partial byte-range video stream
                req_vid = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-by-yt/locVid00001",
                    headers={"Range": "bytes=10-15", "Origin": "http://localhost:4000"},
                )
                with urllib.request.urlopen(req_vid, timeout=5) as r_vid:
                    self.assertEqual(r_vid.status, 206)
                    self.assertEqual(r_vid.headers.get("Access-Control-Allow-Origin"), "http://localhost:4000")
                    self.assertEqual(r_vid.read(), b"abcdef")
            finally:
                srv.shutdown()

    def test_local_backup_player_js_shim_and_fallback(self):
        node_bin = shutil.which("node") or shutil.which("nodejs")
        gjs_bin = shutil.which("gjs")
        if not node_bin and not gjs_bin:
            self.skipTest("Neither node nor gjs runtime available")

        js_path = cu.REPO_ROOT / "assets" / "js" / "local-backup-player.js"
        js_src = js_path.read_text(encoding="utf-8")

        harness = (
            "globalThis._LC_SKIP_LOCAL_BACKUP_AUTOBOOT = true;\n"
            "globalThis.setInterval = () => 1; globalThis.clearInterval = () => {};\n"
            "globalThis.setTimeout = () => 1; globalThis.clearTimeout = () => {};\n"
            "function makeEl(tag, id) {\n"
            "  return {\n"
            "    tagName: String(tag || 'DIV').toUpperCase(), id: id || '', innerHTML: '', textContent: '',\n"
            "    hidden: false, controls: false, playsInline: false, preload: '', src: '',\n"
            "    currentTime: 0, duration: 120, paused: true, ended: false, readyState: 4, playbackRate: 1,\n"
            "    muted: false, volume: 1, style: {}, children: [], parentElement: { style: { position: 'static' } },\n"
            "    appendChild(c) { this.children.push(c); c.parentElement = this; return c; },\n"
            "    setAttribute() {}, removeAttribute(k) { if (k === 'src') this.src = ''; },\n"
            "    load() { if (typeof this.onloadedmetadata === 'function') this.onloadedmetadata(); },\n"
            "    play() { this.paused = false; if (typeof this.onplay === 'function') this.onplay(); return { catch() {} }; },\n"
            "    pause() { this.paused = true; if (typeof this.onpause === 'function') this.onpause(); }\n"
            "  };\n"
            "}\n"
            "const els = { videoid_1: makeEl('DIV', 'videoid_1') };\n"
            "const store = {};\n"
            "globalThis.localStorage = { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; }, removeItem: k => { delete store[k]; } };\n"
            "globalThis.getComputedStyle = el => ({ position: (el && el.style && el.style.position) || 'static' });\n"
            "globalThis.document = {\n"
            "  head: makeEl('HEAD', ''), body: makeEl('BODY', ''),\n"
            "  getElementById: id => els[id] || null, createElement: t => makeEl(t, ''),\n"
            "  querySelector: () => null\n"
            "};\n"
            "globalThis.location = { hostname: 'www.lindycollection.com' };\n"
            "globalThis.window = globalThis;\n"
            + js_src
            + "\n"
            "const prodCfg = globalThis.LindyLocalBackupPlayer.resolveBackupServerConfig();\n"
            "globalThis.location.hostname = 'localhost';\n"
            "const devCfg = globalThis.LindyLocalBackupPlayer.resolveBackupServerConfig();\n"
            "store.lc_local_backup_server = 'off';\n"
            "const offCfg = globalThis.LindyLocalBackupPlayer.resolveBackupServerConfig();\n"
            "delete store.lc_local_backup_server;\n"
            "\n"
            "// Test HybridPlayer local playback, seek, rate, state events, and RealYT fallback on unbacked-up clip\n"
            "let readyCount = 0; const states = []; let realYtCalls = 0;\n"
            "const origAppend = globalThis.document.head.appendChild;\n"
            "globalThis.document.head.appendChild = function(el) {\n"
            "  origAppend.call(this, el);\n"
            "  if (el && String(el.tagName).toLowerCase() === 'script') {\n"
            "    // Simulate Google's https://www.youtube.com/iframe_api loading RealYT\n"
            "    globalThis.YT = {\n"
            "      PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 },\n"
            "      Player: function(target, opts) {\n"
            "        realYtCalls++;\n"
            "        this._vid = opts.videoId;\n"
            "        this.getVideoData = () => ({ video_id: this._vid, title: 'Real YT', author: 'Ch' });\n"
            "        this.getCurrentTime = () => 42;\n"
            "        this.getPlayerState = () => 2;\n"
            "        this.seekTo = () => {}; this.playVideo = () => {}; this.pauseVideo = () => {};\n"
            "        this.setPlaybackRate = () => {}; this.destroy = () => {};\n"
            "        if (opts.events && opts.events.onReady) opts.events.onReady({ target: this });\n"
            "      }\n"
            "    };\n"
            "    if (typeof globalThis.onYouTubeIframeAPIReady === 'function') globalThis.onYouTubeIframeAPIReady();\n"
            "  }\n"
            "  return el;\n"
            "};\n"
            "const env = globalThis.LindyLocalBackupPlayer.createHybridEnvironment(\n"
            "  { base: 'http://127.0.0.1:8765', query: '' },\n"
            "  { backedUp001: '.mp4' }\n"
            ");\n"
            "globalThis.YT = env;\n"
            "const pl = new globalThis.YT.Player('videoid_1', {\n"
            "  videoId: 'backedUp001',\n"
            "  playerVars: { start: 12 },\n"
            "  events: {\n"
            "    onReady: () => { readyCount++; },\n"
            "    onStateChange: ev => { states.push(ev.data); }\n"
            "  }\n"
            "});\n"
            "const initTime = pl.getCurrentTime();\n"
            "const initSrc = pl._videoEl ? pl._videoEl.src : '';\n"
            "pl.setPlaybackRate(0.5);\n"
            "pl.playVideo();\n"
            "const playState = pl.getPlayerState();\n"
            "pl.seekTo(33.5, true);\n"
            "const afterSeek = pl.getCurrentTime();\n"
            "pl.pauseVideo();\n"
            "// Switch to a video NOT in backupMap -> delegates cleanly to RealYT.Player!\n"
            "pl.cueVideoById({ videoId: 'remoteYt002', startSeconds: 5 });\n"
            "const emitOut = (typeof process !== 'undefined' && typeof console !== 'undefined') ? console.log : print;\n"
            "emitOut(JSON.stringify({\n"
            "  prodCfg, devBase: devCfg && devCfg.base, offCfg,\n"
            "  readyCount, initTime, initSrc, rate: pl.getPlaybackRate(),\n"
            "  playState, afterSeek, states,\n"
            "  realYtCalls, switchedVid: pl.getVideoData().video_id,\n"
            "  ytStillShim: Boolean(globalThis.YT && globalThis.YT._isLocalBackupShim)\n"
            "}));\n"
        )

        cmd = [node_bin, "-e", harness] if node_bin else [gjs_bin, "-c", harness]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        out = json.loads(proc.stdout.strip().splitlines()[-1])

        self.assertIsNone(out["prodCfg"])
        self.assertEqual(out["devBase"], "http://127.0.0.1:8765")
        self.assertIsNone(out["offCfg"])
        self.assertEqual(out["readyCount"], 1)
        self.assertEqual(out["initTime"], 12)
        self.assertEqual(out["initSrc"], "http://127.0.0.1:8765/api/backup-by-yt/backedUp001")
        self.assertEqual(out["rate"], 0.5)
        self.assertEqual(out["playState"], 1)
        self.assertEqual(out["afterSeek"], 33.5)
        self.assertIn(1, out["states"])
        self.assertIn(2, out["states"])
        self.assertEqual(out["realYtCalls"], 1)
        self.assertEqual(out["switchedVid"], "remoteYt002")
        self.assertTrue(out["ytStillShim"])


class TestEventIndexingEnhancements(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="lindy_idx_test_"))
        (self.root / "_clips").mkdir()
        (self.root / "_events").mkdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_clip_type_auto_inference_and_acronyms(self):
        self.assertEqual(cu.infer_clip_type_from_title("ULHS 2007 Strictly Lindy Finals")[0], "competition")
        self.assertEqual(cu.infer_clip_type_from_title("Beantown 2013 - Norma Miller Interview")[0], "interview")
        self.assertEqual(cu.infer_clip_type_from_title("ILHC 2018 - LED Talk - Lana Turner")[0], "interview")
        self.assertEqual(cu.infer_clip_type_from_title("Week 1 Class Recap - Balboa")[0], "recap")
        self.assertEqual(cu.infer_clip_type_from_title("Dean Collins Shim Sham Breakdown")[0], "tutorial")
        self.assertEqual(cu.infer_clip_type_from_title("Herrang 2005 Teacher Demo")[0], "performance")
        self.assertEqual(cu.infer_clip_type_from_title("Friday Night Social Dancing")[0], "social")
        self.assertIsNone(cu.infer_clip_type_from_title("Savoy Ballroom Clip 1939")[0])

        self.assertEqual(cu._default_event_title("esdc_2012"), "ESDC 2012")
        self.assertEqual(cu._default_event_title("swing_out_nh_2024"), "Swing Out NH 2024")
        self.assertEqual(cu._default_event_title("glbe_2025"), "GLBE 2025")
        self.assertEqual(cu._default_event_title("mwlf_2023"), "MWLF 2023")

    def test_add_playlist_auto_clip_type_and_zero_extra_call_metadata_cache(self):
        import sqlite3

        api_calls: list[str] = []

        def fake_urlopen(req, timeout=30):
            api_calls.append(req.full_url)
            if "/youtube/v3/playlists" in req.full_url:
                body = {"items": [{"id": "PLmeta1", "snippet": {"title": "ULHS 2007 Archive"}}]}
            elif "/youtube/v3/playlistItems" in req.full_url:
                body = {
                    "items": [
                        {
                            "snippet": {
                                "title": "ULHS 2007 Strictly Finals - Alice Mei & Remy Kouame",
                                "description": "Music: Shiny Stockings\nArtist: Count Basie Orchestra",
                                "videoOwnerChannelTitle": "ULHS Archive",
                                "resourceId": {"videoId": "metaVid0001"},
                            },
                            "contentDetails": {"videoPublishedAt": "2008-01-10T00:00:00Z"},
                            "status": {"privacyStatus": "public"},
                        },
                        {
                            "snippet": {
                                "title": "ULHS 2007 Panel Discussion with Elders",
                                "description": "0:00 Intro\n2:15 Early Savoy stories",
                                "videoOwnerChannelTitle": "ULHS Archive",
                                "resourceId": {"videoId": "metaVid0002"},
                            },
                            "contentDetails": {"videoPublishedAt": "2008-01-11T00:00:00Z"},
                            "status": {"privacyStatus": "public"},
                        },
                        {
                            "snippet": {
                                "title": "ULHS 2007 Ballroom Moment",
                                "description": "",
                                "resourceId": {"videoId": "metaVid0003"},
                            },
                            "contentDetails": {"videoPublishedAt": "2008-01-12T00:00:00Z"},
                            "status": {"privacyStatus": "public"},
                        },
                    ]
                }
            else:
                raise AssertionError(f"Unexpected API call: {req.full_url}")

            resp = mock.MagicMock()
            resp.read.return_value = json.dumps(body).encode("utf-8")
            resp.__enter__.return_value = resp
            return resp

        with mock.patch("youtube_api.urllib.request.urlopen", side_effect=fake_urlopen):
            with mock.patch.dict(os.environ, {"YOUTUBE_API_KEY": "test-key"}):
                rc = add_playlist.main(
                    [
                        "PLmeta1",
                        "--event",
                        "ulhs_2007",
                        "--create-event",
                        "--id-prefix",
                        "ulhs_2007",
                        "--clip-type",
                        "auto",
                        "--yes",
                        "--root-dir",
                        str(self.root),
                    ]
                )

        self.assertEqual(rc, 0)
        # Exactly 1 playlists.list + 1 playlistItems.list (zero per-video lookups!)
        self.assertEqual(len(api_calls), 2)

        clips_by_yt = {}
        for p in (self.root / "_clips").glob("*.md"):
            m = frontmatter.load(p).metadata
            clips_by_yt[m["youtube_id"]] = m
        self.assertEqual(clips_by_yt["metaVid0001"]["clip_type"], "competition")
        self.assertEqual(clips_by_yt["metaVid0002"]["clip_type"], "interview")
        self.assertNotIn("clip_type", clips_by_yt["metaVid0003"])

        db_path = self.root / ".tagging" / "workspace.sqlite3"
        self.assertTrue(db_path.is_file())
        conn = sqlite3.connect(str(db_path))
        try:
            row1 = conn.execute("SELECT description, channel FROM yt_metadata WHERE youtube_id='metaVid0001'").fetchone()
            row2 = conn.execute("SELECT chapters_json FROM yt_metadata WHERE youtube_id='metaVid0002'").fetchone()
        finally:
            conn.close()
        self.assertEqual(row1[0], "Music: Shiny Stockings\nArtist: Count Basie Orchestra")
        self.assertEqual(row1[1], "ULHS Archive")
        self.assertEqual(len(json.loads(row2[0])), 2)

    def test_add_clip_auto_clip_type_and_metadata_cache(self):
        import sqlite3

        def fake_urlopen(req, timeout=30):
            body = {
                "items": [
                    {
                        "id": "singleVid01",
                        "snippet": {
                            "title": "Beantown 2013 - Norma Miller Interview",
                            "description": "Recorded at Beantown Camp.",
                            "publishedAt": "2013-07-04T00:00:00Z",
                            "channelTitle": "Beantown Official",
                        },
                        "contentDetails": {"duration": "PT5M00S"},
                        "status": {"privacyStatus": "public"},
                    }
                ]
            }
            resp = mock.MagicMock()
            resp.read.return_value = json.dumps(body).encode("utf-8")
            resp.__enter__.return_value = resp
            return resp

        with mock.patch("youtube_api.urllib.request.urlopen", side_effect=fake_urlopen):
            rc = add_clip.main(
                [
                    "singleVid01",
                    "--youtube-api-key",
                    "test-key",
                    "--clip-type",
                    "auto",
                    "--yes",
                    "--root-dir",
                    str(self.root),
                ]
            )
        self.assertEqual(rc, 0)
        cm = frontmatter.load(self.root / "_clips" / "beantown_2013_norma_miller_interview.md").metadata
        self.assertEqual(cm["clip_type"], "interview")

        conn = sqlite3.connect(str(self.root / ".tagging" / "workspace.sqlite3"))
        try:
            row = conn.execute(
                "SELECT description, duration_sec, channel FROM yt_metadata WHERE youtube_id='singleVid01'"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row, ("Recorded at Beantown Camp.", 300.0, "Beantown Official"))

    def test_discover_event_videos_channel_playlists_and_uploads(self):
        import discover_event_videos as dev

        # Seed one existing clip to verify upload deduplication
        (self.root / "_clips" / "existing_ulhs.md").write_text(
            "---\nlayout: post\ntitle: Existing ULHS\nyoutube_id: upVidExist1\n---\n",
            encoding="utf-8",
        )

        def fake_urlopen(req, timeout=30):
            url = req.full_url
            if "/youtube/v3/channels" in url:
                body = {
                    "items": [
                        {
                            "id": "UC1234567890123456789012",
                            "snippet": {"title": "Swing Archive Channel", "description": "Old clips"},
                            "contentDetails": {"relatedPlaylists": {"uploads": "UU1234567890123456789012"}},
                        }
                    ]
                }
            elif "/youtube/v3/playlists?" in url and "channelId=" in url:
                body = {
                    "items": [
                        {
                            "id": "PLulhs2007",
                            "snippet": {"title": "ULHS 2007 Finals", "description": "New Orleans", "publishedAt": "2008-01-01T00:00:00Z"},
                            "contentDetails": {"itemCount": 14},
                        },
                        {
                            "id": "PLulhs2015",
                            "snippet": {"title": "Random Practice 2015", "description": "No match", "publishedAt": "2015-05-01T00:00:00Z"},
                            "contentDetails": {"itemCount": 5},
                        },
                    ]
                }
            elif "/youtube/v3/playlists?" in url and "id=UU" in url:
                body = {"items": [{"id": "UU1234567890123456789012", "snippet": {"title": "Uploads"}}]}
            elif "/youtube/v3/playlistItems" in url:
                body = {
                    "items": [
                        {
                            "snippet": {"title": "ULHS 2007 Fast Swing", "description": "", "resourceId": {"videoId": "upVidExist1"}},
                            "contentDetails": {"videoPublishedAt": "2007-11-10T00:00:00Z"},
                            "status": {"privacyStatus": "public"},
                        },
                        {
                            "snippet": {"title": "ULHS 2008 Strictly Finals", "description": "", "resourceId": {"videoId": "upVidNew002"}},
                            "contentDetails": {"videoPublishedAt": "2008-11-10T00:00:00Z"},
                            "status": {"privacyStatus": "public"},
                        },
                        {
                            "snippet": {"title": "Cooking Demo 2008", "description": "", "resourceId": {"videoId": "upVidSkip03"}},
                            "contentDetails": {"videoPublishedAt": "2008-12-01T00:00:00Z"},
                            "status": {"privacyStatus": "public"},
                        },
                    ]
                }
            else:
                raise AssertionError(f"Unexpected URL: {url}")

            resp = mock.MagicMock()
            resp.read.return_value = json.dumps(body).encode("utf-8")
            resp.__enter__.return_value = resp
            return resp

        with mock.patch("youtube_api.urllib.request.urlopen", side_effect=fake_urlopen):
            res = dev.discover_channel_event_videos(
                "@SwingArchive",
                api_key="test-key",
                query="ulhs",
                year="2007-2009",
                event_series="ulhs",
                scan_uploads=True,
                root_dir=self.root,
            )

        self.assertEqual(len(res["playlists"]), 1)
        self.assertEqual(res["playlists"][0]["playlist_id"], "PLulhs2007")
        self.assertEqual(res["playlists"][0]["suggested_event_id"], "ulhs_2007")

        self.assertEqual(len(res["uploads"]), 2)
        by_id = {u["youtube_id"]: u for u in res["uploads"]}
        self.assertTrue(by_id["upVidExist1"]["already_indexed"])
        self.assertFalse(by_id["upVidNew002"]["already_indexed"])
        self.assertEqual(by_id["upVidNew002"]["suggested_event_id"], "ulhs_2008")

        cmd_txt = dev.format_discovery_output(res, "commands")
        self.assertIn("python3 scripts/add_playlist.py PLulhs2007 --event ulhs_2007 --create-event --id-prefix ulhs_2007 --clip-type auto --yes", cmd_txt)
        self.assertIn("python3 scripts/add_clip.py upVidNew002 --event ulhs_2008 --create-event --id-prefix ulhs_2008 --clip-type auto --yes", cmd_txt)
        self.assertIn("# Already indexed: upVidExist1", cmd_txt)


if __name__ == "__main__":
    unittest.main()
