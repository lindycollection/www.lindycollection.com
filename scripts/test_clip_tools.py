#!/usr/bin/env python3
"""Unit and integration tests for clip_utils.py, add_clip.py, add_playlist.py, and backup_clips.py."""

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
import backup_clips  # noqa: E402
import clip_utils as cu  # noqa: E402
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
            cu.parse_meta_pairs(["published=false", "event=2024"]),
            {"published": False, "event": "2024"},
        )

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


if __name__ == "__main__":
    unittest.main()
