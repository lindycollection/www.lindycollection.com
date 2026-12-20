#!/usr/bin/env python3
"""Unit tests for parse_submission.py (page content, clip submission, segment editing, and repo clip validation)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import parse_submission as ps  # noqa: E402


class TestParseSubmissionPeopleAndAssociation(unittest.TestCase):
    def test_find_target_page_resolves_people_and_historical_figure_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "_people" / "historical_figures").mkdir(parents=True)
            (repo / "_people" / "historical_figures" / "frankie_manning.md").write_text(
                "---\nlayout: post\ntitle: Frankie Manning\n---\n",
                encoding="utf-8",
            )
            (repo / "_people" / "remy_kouakou_kouame.md").write_text(
                "---\nlayout: post\ntitle: Remy Kouakou Kouame\n---\n",
                encoding="utf-8",
            )
            (repo / "historical_figures.md").write_text(
                "---\nlayout: category_home\ntitle: Historical Figures\ncollection: people\n---\n",
                encoding="utf-8",
            )
            (repo / "people.md").write_text(
                "---\nlayout: category_home\ntitle: People\ncollection: people\n---\n",
                encoding="utf-8",
            )

            self.assertEqual(
                ps.find_target_page_file("/historical_figures/frankie_manning/", str(repo)),
                "_people/historical_figures/frankie_manning.md",
            )
            self.assertEqual(
                ps.find_target_page_file("/people/frankie_manning/", str(repo)),
                "_people/historical_figures/frankie_manning.md",
            )
            self.assertEqual(
                ps.find_target_page_file("frankie_manning", str(repo)),
                "_people/historical_figures/frankie_manning.md",
            )
            self.assertEqual(
                ps.find_target_page_file("/people/remy_kouakou_kouame/", str(repo)),
                "_people/remy_kouakou_kouame.md",
            )
            self.assertEqual(
                ps.find_target_page_file("/historical_figures/", str(repo)),
                "historical_figures.md",
            )
            self.assertEqual(
                ps.find_target_page_file("/people/", str(repo)),
                "people.md",
            )

    def test_associate_clip_preserves_unindented_and_indented_yaml_lists(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_zero = Path(tmp) / "zero_indent.md"
            p_zero.write_text(
                "---\nclips:\n- first_clip\n- second_clip\nlayout: post\ntitle: Test\n---\nBody\n",
                encoding="utf-8",
            )
            self.assertTrue(ps.associate_clip_with_file(str(p_zero), "third_clip"))
            parts = p_zero.read_text(encoding="utf-8").split("---", 2)
            parsed = yaml.safe_load(parts[1])
            self.assertEqual(parsed["clips"], ["first_clip", "second_clip", "third_clip"])

    def _seed_mini_repo(self, repo: Path) -> None:
        for col in ("_clips", "_people", "_aerials", "_events", "_jazz", "_routines", "_historical_clips"):
            (repo / col).mkdir(parents=True, exist_ok=True)
        (repo / "_events" / "camp_hollywood_2017.md").write_text(
            "---\nlayout: post\ntitle: Camp Hollywood 2017\ncrossref: event\ncrossref_id: camp_hollywood_2017\nclips: []\n---\n",
            encoding="utf-8",
        )
        (repo / "_aerials" / "pancake.md").write_text(
            "---\nlayout: post\ntitle: Pancake\nclips: []\n---\n",
            encoding="utf-8",
        )
        (repo / "_aerials" / "the-frankie.md").write_text(
            "---\nlayout: post\ntitle: The Frankie\nclips: []\n---\n",
            encoding="utf-8",
        )
        (repo / "_people" / "irina_amzashvili.md").write_text(
            "---\nlayout: post\ntitle: Irina Amzashvili\n---\n",
            encoding="utf-8",
        )
        (repo / "_clips" / "sample_olf.md").write_text(
            "---\n"
            "layout: post\n"
            "title: Sample Open Lindy Final\n"
            "youtube_id: P4daXwKm3TU\n"
            "segments:\n"
            "  - id: pancake_2\n"
            '    start_time: "6:30"\n'
            '    end_time: "6:33"\n'
            "    aerials:\n"
            "      - pancake\n"
            "redirect_from:\n"
            "  - /clips/old_sample/\n"
            "---\n\n"
            "## Results\n\n"
            "| # | Lead | Follow |\n"
            "| :-: | :--- | :--- |\n"
            "| 1 | Stephen Sayer | Delilah Williams |\n",
            encoding="utf-8",
        )

    def _run_issue(self, repo: Path, issue_num: str, issue_body: str, title: str = "[Site Suggestion] Test") -> str:
        gh_out = repo / f"gh_out_{issue_num}.txt"
        prev_cwd = Path.cwd()
        try:
            os.chdir(repo)
            with mock.patch.dict(
                os.environ,
                {"ISSUE_NUMBER": issue_num, "ISSUE_TITLE": title, "ISSUE_BODY": issue_body, "GITHUB_OUTPUT": str(gh_out)},
                clear=False,
            ):
                ps.main()
        finally:
            os.chdir(prev_cwd)
        return gh_out.read_text(encoding="utf-8")

    def test_edit_segments_main_flow_preserves_body_stable_ids_and_prunes_orphan_stubs(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            gh_out = repo / "gh_out.txt"

            seg_payload = {
                "global": {"clip_type": "competition", "event": "camp_hollywood_2017"},
                "replace_existing_segments": True,
                "rejected_existing_ids": [],
                "segments": [
                    {
                        "id": "pancake_2",
                        "start_time": "6:30",
                        "end_time": "6:33",
                        "aerials": ["pancake"],
                    },
                    {
                        "id": "pancake_3",
                        "start_time": "3:19",
                        "end_time": "3:22",
                        "aerials": ["pancake"],
                        "description": "Modified catch submitted by dancer@example.com",
                    },
                    {
                        "id": "nils_irina_spot",
                        "start_time": "2:38",
                        "end_time": "2:54",
                        "people": ["nils_andren", "irina_amzashvili"],
                    },
                    {
                        "id": "inner_frankie",
                        "start_time": "2:44",
                        "end_time": "2:47",
                        "people": ["nils_andren", "irina_amzashvili"],
                        "aerials": ["the-frankie", "kaye-flip"],
                    },
                ],
                "new_stubs": [
                    {"collection": "people", "id": "nils_andren", "title": "Nils Andren"},
                    {"collection": "aerials", "id": "kaye-flip", "title": "Kaye Flip"},
                    {"collection": "aerials", "id": "unused-rejected-stub", "title": "Unused Stub"},
                ],
            }
            issue_body = (
                "---LICENSE AGREEMENT---\n"
                "License-Identifier: CC-BY-NC-SA-4.0\n"
                "Agreed: YES\n\n"
                "---METADATA---\n"
                "Submission-Type: clip\n"
                "Clip-Mode: edit-segments\n"
                "Contributor-Name: Test Reviewer\n"
                "Existing-Clip: sample_olf\n"
                "Summary: Update segments for Sample Open Lindy Final\n\n"
                "---SUGGESTED CONTENT---\n"
                "Verified spotlights and aerials.\n\n"
                "---SEGMENTS JSON---\n"
                f"{json.dumps(seg_payload)}\n"
                "---END SUBMISSION---\n"
            )

            prev_cwd = Path.cwd()
            try:
                os.chdir(repo)
                with mock.patch.dict(
                    os.environ,
                    {
                        "ISSUE_NUMBER": "42",
                        "ISSUE_TITLE": "[Site Suggestion] Update segments",
                        "ISSUE_BODY": issue_body,
                        "GITHUB_OUTPUT": str(gh_out),
                    },
                    clear=False,
                ):
                    ps.main()
            finally:
                os.chdir(prev_cwd)

            out_text = gh_out.read_text(encoding="utf-8")
            self.assertIn("status=success", out_text)
            self.assertIn("[Clip Segments] Sample Open Lindy Final (sample_olf)", out_text)

            raw_clip = (repo / "_clips" / "sample_olf.md").read_text(encoding="utf-8")
            self.assertIn('start_time: "2:38"', raw_clip)
            self.assertIn("## Results", raw_clip)
            self.assertNotIn("@example.com", raw_clip)

            fm, body = ps.load_yaml_frontmatter_and_body(repo / "_clips" / "sample_olf.md")
            self.assertEqual(fm["redirect_from"], ["/clips/old_sample/"])
            self.assertIn("Stephen Sayer", body)
            by_id = {s["id"]: s for s in fm["segments"]}
            # Stable IDs preserved on insertion (`pancake_2` stays at 6:30, `pancake_3` inserted at 3:19)
            self.assertEqual(by_id["pancake_2"]["start_time"], "6:30")
            self.assertEqual(by_id["pancake_3"]["start_time"], "3:19")
            # Enclosed inner segment strips redundant `people` matching enclosing spotlight
            self.assertNotIn("people", by_id["inner_frankie"])
            self.assertEqual(by_id["inner_frankie"]["aerials"], ["the-frankie", "kaye-flip"])

            # Referenced stubs created with strictly empty bodies; orphan stub pruned
            nils_stub = (repo / "_people" / "nils_andren.md").read_text(encoding="utf-8")
            self.assertTrue(nils_stub.endswith("---\n"))
            self.assertTrue((repo / "_aerials" / "kaye-flip.md").is_file())
            self.assertFalse((repo / "_aerials" / "unused-rejected-stub.md").exists())
            self.assertEqual(ps.validate_all_clips(repo), [])

    def test_new_youtube_clip_with_segments_json_creates_clip_and_stubs(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            gh_out = repo / "gh_out.txt"

            seg_payload = {
                "segments": [
                    {
                        "id": "opening_pancake",
                        "start_time": "0:45",
                        "end_time": "0:49",
                        "aerials": ["pancake"],
                        "people": ["new_lead"],
                    }
                ],
                "new_stubs": [{"collection": "people", "id": "new_lead", "title": "New Lead"}],
            }
            issue_body = (
                "---LICENSE AGREEMENT---\n"
                "License-Identifier: CC-BY-NC-SA-4.0\n"
                "Agreed: YES\n\n"
                "---METADATA---\n"
                "Submission-Type: clip\n"
                "Clip-Mode: new\n"
                "Contributor-Name: Jane Doe\n"
                "Clip-ID: brand_new_yt_clip\n"
                "YouTube-ID: dQw4w9WgXcQ\n"
                "Title: Brand New YT Clip\n"
                "Clip-Type: competition\n"
                "Event: camp_hollywood_2017\n"
                "Upload-Date: 2024-01-02\n\n"
                "---SUGGESTED CONTENT---\n"
                "Optional body notes.\n\n"
                "---SEGMENTS JSON---\n"
                f"{json.dumps(seg_payload)}\n"
                "---END SUBMISSION---\n"
            )

            prev_cwd = Path.cwd()
            try:
                os.chdir(repo)
                with mock.patch.dict(
                    os.environ,
                    {
                        "ISSUE_NUMBER": "99",
                        "ISSUE_TITLE": "[Site Suggestion] New Clip",
                        "ISSUE_BODY": issue_body,
                        "GITHUB_OUTPUT": str(gh_out),
                    },
                    clear=False,
                ):
                    ps.main()
            finally:
                os.chdir(prev_cwd)

            self.assertIn("status=success", gh_out.read_text(encoding="utf-8"))
            fm, body = ps.load_yaml_frontmatter_and_body(repo / "_clips" / "brand_new_yt_clip.md")
            self.assertEqual(fm["segments"][0]["id"], "opening_pancake")
            self.assertEqual(fm["segments"][0]["start_time"], "0:45")
            self.assertIn("Optional body notes.", body)
            self.assertTrue((repo / "_people" / "new_lead.md").is_file())
            self.assertEqual(ps.validate_all_clips(repo), [])

    def test_unified_whole_clip_new_person_and_event_stubs_for_youtube_and_instagram(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            hdr = "---LICENSE AGREEMENT---\nLicense-Identifier: CC-BY-NC-SA-4.0\nAgreed: YES\n\n"

            # 1. Single-range YouTube clip (no sub-segments) tagging a new Person and a new Event
            yt_payload = {
                "global": {"clip_type": "social", "event": "swing_out_nh_2025", "people": ["new_dancer_one", "irina_amzashvili"], "aerials": ["pancake"]},
                "segments": [],
                "new_stubs": [
                    {"collection": "people", "id": "new_dancer_one", "title": "New Dancer One"},
                    {"collection": "events", "id": "swing_out_nh_2025", "title": "Swing Out NH 2025"},
                ],
            }
            yt_out = self._run_issue(
                repo, "101",
                f"{hdr}---METADATA---\nSubmission-Type: clip\nClip-Mode: new\nContributor-Name: Jane Doe\n"
                f"Clip-ID: sonh_2025_jam\nYouTube-ID: dQw4w9WgXcQ\nTitle: Swing Out NH Jam\nClip-Type: social\n"
                f"Start-Time: 30\nEnd-Time: 75\nEvent: swing_out_nh_2025\nUpload-Date: 2025-08-25\n\n"
                f"---SUGGESTED CONTENT---\nNo additional clip description provided.\n\n"
                f"---SEGMENTS JSON---\n{json.dumps(yt_payload)}\n---END SUBMISSION---\n",
            )
            self.assertIn("status=success", yt_out)
            yt_fm, _ = ps.load_yaml_frontmatter_and_body(repo / "_clips" / "sonh_2025_jam.md")
            self.assertEqual((yt_fm["event"], yt_fm["start_time"], yt_fm["end_time"]), ("swing_out_nh_2025", 30, 75))
            self.assertEqual(yt_fm["people"], ["new_dancer_one", "irina_amzashvili"])
            self.assertNotIn("segments", yt_fm)
            ev_fm, ev_body = ps.load_yaml_frontmatter_and_body(repo / "_events" / "swing_out_nh_2025.md")
            self.assertEqual((ev_fm["title"], ev_fm["crossref"], ev_fm["crossref_id"], ev_body), ("Swing Out NH 2025", "event", "swing_out_nh_2025", ""))
            p_fm, p_body = ps.load_yaml_frontmatter_and_body(repo / "_people" / "new_dancer_one.md")
            self.assertEqual((p_fm["title"], p_body), ("New Dancer One", ""))

            # 2. New Instagram clip + subsequent edit-segments tag update on existing Instagram clip
            ig_payload = {
                "global": {"clip_type": "tutorial", "event": "ilhc_2025", "people": ["ig_instructor"]},
                "segments": [],
                "new_stubs": [
                    {"collection": "people", "id": "ig_instructor", "title": "IG Instructor"},
                    {"collection": "events", "id": "ilhc_2025", "title": "ILHC 2025"},
                ],
            }
            self.assertIn("status=success", self._run_issue(
                repo, "102",
                f"{hdr}---METADATA---\nSubmission-Type: clip\nClip-Mode: new\nContributor-Name: Jane Doe\n"
                f"Clip-ID: ig_apple_jacks_2025\nInstagram-ID: DYMwPIgBh1h\nInstagram-Type: reel\nTitle: IG Apple Jacks Breakdown\n\n"
                f"---SUGGESTED CONTENT---\nShort reel breakdown.\n\n---SEGMENTS JSON---\n{json.dumps(ig_payload)}\n---END SUBMISSION---\n",
            ))
            ig_fm, ig_body = ps.load_yaml_frontmatter_and_body(repo / "_clips" / "ig_apple_jacks_2025.md")
            self.assertEqual((ig_fm["instagram_id"], ig_fm["instagram_type"], ig_fm["event"]), ("DYMwPIgBh1h", "reel", "ilhc_2025"))
            self.assertIn("Short reel breakdown.", ig_body)

            ig_edit_payload = {
                "global": {"clip_type": "tutorial", "event": "ilhc_2025", "people": ["ig_instructor", "second_ig_dancer"], "aerials": ["pancake"]},
                "replace_global_tags": True,
                "segments": [],
                "new_stubs": [{"collection": "people", "id": "second_ig_dancer", "title": "Second IG Dancer"}],
            }
            self.assertIn("status=success", self._run_issue(
                repo, "103",
                f"{hdr}---METADATA---\nSubmission-Type: clip\nClip-Mode: edit-segments\nContributor-Name: Jane Doe\n"
                f"Existing-Clip: ig_apple_jacks_2025\nInstagram-ID: DYMwPIgBh1h\n\n"
                f"---SUGGESTED CONTENT---\nVerified clip tag updates.\n\n---SEGMENTS JSON---\n{json.dumps(ig_edit_payload)}\n---END SUBMISSION---\n",
            ))
            ig_fm2, _ = ps.load_yaml_frontmatter_and_body(repo / "_clips" / "ig_apple_jacks_2025.md")
            self.assertEqual(ig_fm2["people"], ["ig_instructor", "second_ig_dancer"])
            self.assertEqual(ig_fm2["aerials"], ["pancake"])

            # 3. Metadata-only Event header (no SEGMENTS JSON) also routes through unified stub writer
            self.assertIn("status=success", self._run_issue(
                repo, "104",
                f"{hdr}---METADATA---\nSubmission-Type: clip\nClip-Mode: new\nContributor-Name: Jane Doe\n"
                f"Clip-ID: wnh_2026_finals\nYouTube-ID: dQw4w9WgXcQ\nTitle: WNH Finals\nEvent: wnh 2026\nUpload-Date: 2026-02-01\n\n"
                f"---SUGGESTED CONTENT---\nNo additional clip description provided.\n---END SUBMISSION---\n",
            ))
            wnh_fm, _ = ps.load_yaml_frontmatter_and_body(repo / "_events" / "wnh_2026.md")
            self.assertEqual(wnh_fm["title"], "WNH 2026")
            self.assertEqual(ps.validate_all_clips(repo), [])

    def test_segments_payload_guardrails_reject_instagram_invalid_bounds_and_stub_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            ig_clip = repo / "_clips" / "ig_only.md"
            ig_clip.write_text(
                "---\nlayout: post\ntitle: IG Clip\ninstagram_id: C12345\ninstagram_type: reel\n---\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "YouTube clips only"):
                ps.apply_segments_and_stubs_payload(
                    ig_clip,
                    json.dumps({"segments": [{"id": "s1", "start_time": "0:05", "end_time": "0:10", "aerials": ["pancake"]}]}),
                    repo_dir=repo,
                )
            with self.assertRaisesRegex(ValueError, "end_time.*<=.*start_time"):
                ps.apply_segments_and_stubs_payload(
                    repo / "_clips" / "sample_olf.md",
                    json.dumps({"segments": [{"id": "bad", "start_time": "1:10", "end_time": "1:05", "aerials": ["pancake"]}]}),
                    repo_dir=repo,
                )
            with self.assertRaisesRegex(ValueError, "frontmatter only"):
                ps.apply_segments_and_stubs_payload(
                    repo / "_clips" / "sample_olf.md",
                    json.dumps(
                        {
                            "segments": [{"id": "s1", "start_time": "0:05", "end_time": "0:10", "people": ["bad_stub"]}],
                            "new_stubs": [{"collection": "people", "id": "bad_stub", "title": "Bad", "body": "Prose!"}],
                        }
                    ),
                    repo_dir=repo,
                )

    def test_validate_all_repository_clips(self):
        errors = ps.validate_all_clips(REPO_ROOT)
        self.assertEqual(errors, [], f"Clip validation errors:\n" + "\n".join(errors[:20]))

    def test_routine_sequence_submission_and_guardrails(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            (repo / "_jazz").mkdir(exist_ok=True)
            (repo / "_jazz" / "half_break.md").write_text(
                "---\nlayout: post\ntitle: Half Break\nclips: []\n---\n",
                encoding="utf-8",
            )
            gh_out = repo / "gh_out_seq.txt"

            routine_yaml = (
                "beats_per_bar: 8\n"
                "bars_per_phrase: 4\n"
                "default_bpm: 165\n"
                "sections:\n"
                "  - id: chorus_1\n"
                '    title: "Chorus 1"\n'
                "    bars:\n"
                '      - "Move One"\n'
                "      - move: \"Half Break\"\n"
                "        jazz: half_break\n"
                '        note: "Submitted by user@example.com on count 8"\n'
                "      - beats: 8\n"
                "        splits:\n"
                '          - move: "First Half"\n'
                "            beats: 4\n"
                '          - move: "Second Half"\n'
                "            beats: 4\n"
            )
            issue_body = (
                "---LICENSE AGREEMENT---\n"
                "License-Identifier: CC-BY-NC-SA-4.0\n"
                "Agreed: YES\n\n"
                "---METADATA---\n"
                "Submission-Type: routine-sequence\n"
                "Contributor-Name: Test Choreo\n"
                "Routine-ID: new_test_routine\n"
                "Routine-Title: New Test Routine\n"
                "Is-New-Routine: true\n\n"
                "---SUGGESTED CONTENT---\n"
                "Add test routine sequence.\n\n"
                "---ROUTINE YAML---\n"
                f"{routine_yaml}"
                "---END SUBMISSION---\n"
            )

            prev_cwd = Path.cwd()
            try:
                os.chdir(repo)
                with mock.patch.dict(
                    os.environ,
                    {
                        "ISSUE_NUMBER": "105",
                        "ISSUE_TITLE": "[Site Suggestion] Routine Sequence",
                        "ISSUE_BODY": issue_body,
                        "GITHUB_OUTPUT": str(gh_out),
                    },
                    clear=False,
                ):
                    ps.main()
            finally:
                os.chdir(prev_cwd)

            self.assertIn("status=success", gh_out.read_text(encoding="utf-8"))
            written_yaml = (repo / "_data" / "routines" / "new_test_routine.yml").read_text(encoding="utf-8")
            self.assertNotIn("@example.com", written_yaml)
            self.assertIn("half_break", written_yaml)
            stub_md = (repo / "_routines" / "new_test_routine.md").read_text(encoding="utf-8")
            self.assertTrue(stub_md.endswith("---\n"))

            # Reject nested phrases:
            with self.assertRaisesRegex(ValueError, "flat `bars:` list"):
                ps.apply_routine_sequence_payload(
                    "new_test_routine",
                    "New Test Routine",
                    False,
                    "sections:\n  - title: C1\n    phrases:\n      - bars: ['A']\n",
                    repo_dir=repo,
                )
            # Reject mismatched split beat sum
            with self.assertRaisesRegex(ValueError, "split beats sum"):
                ps.apply_routine_sequence_payload(
                    "new_test_routine",
                    "New Test Routine",
                    False,
                    "bars:\n  - beats: 8\n    splits:\n      - move: A\n        beats: 4\n      - move: B\n        beats: 2\n",
                    repo_dir=repo,
                )

    def test_routine_sync_submission_and_guardrails(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            (repo / "_routines").mkdir(exist_ok=True)
            (repo / "_routines" / "test_routine.md").write_text(
                "---\nlayout: post\ntitle: Test Routine\nclips: []\n---\n",
                encoding="utf-8",
            )
            gh_out = repo / "gh_out_sync.txt"

            sync_yaml = (
                "routine: test_routine\n"
                "start_time: 12.42\n"
                "bpm: 168.5\n"
                "lookahead_beats: 4\n"
                "anchors:\n"
                "  - bar: 1\n"
                "    time: 12.42\n"
                "  - bar: 5\n"
                "    time: 23.81\n"
            )
            issue_body = (
                "---LICENSE AGREEMENT---\n"
                "License-Identifier: CC-BY-NC-SA-4.0\n"
                "Agreed: YES\n\n"
                "---METADATA---\n"
                "Submission-Type: routine-sync\n"
                "Contributor-Name: Sync Tester\n"
                "Existing-Clip: sample_olf\n"
                "Routine-ID: test_routine\n\n"
                "---SUGGESTED CONTENT---\n"
                "Calibrated bar anchors.\n\n"
                "---ROUTINE SYNC YAML---\n"
                f"{sync_yaml}"
                "---END SUBMISSION---\n"
            )

            prev_cwd = Path.cwd()
            try:
                os.chdir(repo)
                with mock.patch.dict(
                    os.environ,
                    {
                        "ISSUE_NUMBER": "106",
                        "ISSUE_TITLE": "[Site Suggestion] Routine Sync",
                        "ISSUE_BODY": issue_body,
                        "GITHUB_OUTPUT": str(gh_out),
                    },
                    clear=False,
                ):
                    ps.main()
            finally:
                os.chdir(prev_cwd)

            self.assertIn("status=success", gh_out.read_text(encoding="utf-8"))
            fm, body = ps.load_yaml_frontmatter_and_body(repo / "_clips" / "sample_olf.md")
            self.assertEqual(fm["routine_sync"]["routine"], "test_routine")
            self.assertAlmostEqual(fm["routine_sync"]["start_time"], 12.42)
            self.assertAlmostEqual(fm["routine_sync"]["bpm"], 168.5)
            self.assertEqual(fm["routine_sync"]["lookahead_beats"], 4)
            self.assertEqual(len(fm["routine_sync"]["anchors"]), 2)
            self.assertIn("Stephen Sayer", body)

            # Reject non-monotonic anchor timestamps
            with self.assertRaisesRegex(ValueError, "strictly greater"):
                ps.apply_routine_sync_payload(
                    repo / "_clips" / "sample_olf.md",
                    "routine: test_routine\nstart_time: 10\nbpm: 160\nanchors:\n  - bar: 1\n    time: 10\n  - bar: 2\n    time: 9.5\n",
                    repo_dir=repo,
                )

    def test_clip_filename_linter_and_redirect_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            (repo / "_routines").mkdir(exist_ok=True)
            (repo / "_routines" / "shim_sham.md").write_text(
                "---\nlayout: post\ntitle: The Shim Sham\nclips: [frankie_erin_shim_sham]\n---\n",
                encoding="utf-8",
            )
            (repo / "_clips" / "frankie_erin_shim_sham.md").write_text(
                (
                    "---\n"
                    "layout: post\n"
                    'title: "Frankie and Erin Demonstrate the Shim Sham"\n'
                    'youtube_id: "bjfM4Wrj9UI"\n'
                    "clip_type: tutorial\n"
                    "redirect_from:\n"
                    "  - /clips/FrankieErinShimSham/\n"
                    "  - /clips/FrankieErinShimSham\n"
                    "---\n"
                ),
                encoding="utf-8",
            )

            self.assertEqual(ps.validate_all_clips(repo), [])
            self.assertEqual(
                ps.resolve_clip_markdown_file("frankie_erin_shim_sham", repo_dir=repo),
                "_clips/frankie_erin_shim_sham.md",
            )
            self.assertEqual(
                ps.resolve_clip_markdown_file("FrankieErinShimSham", repo_dir=repo),
                "_clips/frankie_erin_shim_sham.md",
            )

            # End-to-end routine-sync submission writes no `clip_id:` key
            gh_out = repo / "gh_out_345.txt"
            issue_body = (
                "---LICENSE AGREEMENT---\n"
                "License-Identifier: CC-BY-NC-SA-4.0\n"
                "Agreed: YES\n\n"
                "---METADATA---\n"
                "Submission-Type: routine-sync\n"
                "Contributor-Name: tfoote\n"
                "Existing-Clip: frankie_erin_shim_sham\n"
                "Routine-ID: shim_sham\n\n"
                "---SUGGESTED CONTENT---\n"
                "Calibrate Shim Sham.\n\n"
                "---ROUTINE SYNC YAML---\n"
                "routine: shim_sham\n"
                "start_time: 14.25\n"
                "bpm: 162.0\n"
                "---END SUBMISSION---\n"
            )
            prev_cwd = Path.cwd()
            try:
                os.chdir(repo)
                with mock.patch.dict(
                    os.environ,
                    {
                        "ISSUE_NUMBER": "345",
                        "ISSUE_TITLE": "[Site Suggestion] Calibrate routine sync",
                        "ISSUE_BODY": issue_body,
                        "GITHUB_OUTPUT": str(gh_out),
                    },
                    clear=False,
                ):
                    ps.main()
            finally:
                os.chdir(prev_cwd)

            self.assertIn("status=success", gh_out.read_text(encoding="utf-8"))
            fm_after, _ = ps.load_yaml_frontmatter_and_body(repo / "_clips" / "frankie_erin_shim_sham.md")
            self.assertNotIn("clip_id", fm_after)
            self.assertEqual(fm_after["routine_sync"]["routine"], "shim_sham")
            self.assertAlmostEqual(fm_after["routine_sync"]["start_time"], 14.25)

            # Linter catches PascalCase filenames, spaces, date prefixes, and forbidden `clip_id` / `slug` keys
            (repo / "_clips" / "BadPascalName.md").write_text(
                "---\nlayout: post\ntitle: Bad\nyoutube_id: bjfM4Wrj9UI\n---\n", encoding="utf-8"
            )
            (repo / "_clips" / "2024-05-01-dated_clip.md").write_text(
                "---\nlayout: post\ntitle: Dated\nyoutube_id: bjfM4Wrj9UI\n---\n", encoding="utf-8"
            )
            (repo / "_clips" / "has_legacy_key.md").write_text(
                "---\nclip_id: has_legacy_key\nlayout: post\ntitle: Legacy\nyoutube_id: bjfM4Wrj9UI\n---\n",
                encoding="utf-8",
            )
            lint_errors = "\n".join(ps.validate_all_clips(repo))
            self.assertIn("BadPascalName", lint_errors)
            self.assertIn("2024-05-01-dated_clip", lint_errors)
            self.assertIn("must not define `clip_id`", lint_errors)

    def test_real_archive_clips_have_compliant_filenames_and_redirects(self):
        clips_dir = REPO_ROOT / "_clips"
        for clip_path in sorted(clips_dir.glob("*.md")):
            self.assertTrue(ps.is_compliant_clip_stem(clip_path.stem), clip_path.name)
            resolved = ps.resolve_clip_markdown_file(clip_path.stem, repo_dir=REPO_ROOT)
            self.assertEqual(resolved, f"_clips/{clip_path.name}")
        # Legacy PascalCase URLs resolve via redirect_from to the canonical snake_case file
        self.assertEqual(
            ps.resolve_clip_markdown_file("FrankieErinShimSham", repo_dir=REPO_ROOT),
            "_clips/frankie_erin_shim_sham.md",
        )
        self.assertEqual(
            ps.resolve_clip_markdown_file("WNH2019TrankyDoo", repo_dir=REPO_ROOT),
            "_clips/wnh_2019_tranky_doo.md",
        )

    def test_suggest_new_clip_html_deduplicated_and_js_end_to_end(self):
        html_text = (REPO_ROOT / "suggest-new-clip.html").read_text(encoding="utf-8")
        actions_html = (REPO_ROOT / "_includes" / "submission_actions.html").read_text(encoding="utf-8")
        changes_html = (REPO_ROOT / "suggest-changes.html").read_text(encoding="utf-8")

        for removed_id in ("ytPreviewCard", "ytPreviewPlayer", "pageAssociationSection", "clipEventSelect", "clipType", "newClipSegmentsLaunchBar", "modeLinkExisting"):
            self.assertNotIn(f'id="{removed_id}"', html_text)
        for expected_id in ("modeNewClip", "modeEditSegments", "clipYoutubeUrl", "existingClipSelect", "ytSegmentsWorkspace", "segGlobalClipType", "segGlobalEventArea", "segGlobalTagsArea", "segCardsContainer"):
            self.assertIn(f'id="{expected_id}"', html_text)
        self.assertNotIn('id="ytSegmentsWorkspace" class="seg-ws" hidden', html_text)

        node_bin = shutil.which("node") or shutil.which("nodejs")
        gjs_bin = shutil.which("gjs")
        if not node_bin and not gjs_bin:
            self.skipTest("Neither node nor gjs runtime available")

        seg_js_path = str(REPO_ROOT / "assets" / "js" / "segment-editor.js")
        sub_js_path = str(REPO_ROOT / "assets" / "js" / "submission.js")
        clip_dom_ids = sorted(set(re.findall(r'id="([^"{]+)"', html_text + "\n" + actions_html) + [
            "err-contributorName", "err-clipYoutubeUrl", "err-clipId", "err-clipTitle",
            "err-clipStartTime", "err-clipEndTime", "err-existingClipName",
        ]))
        change_dom_ids = sorted(set(re.findall(r'id="([^"{]+)"', changes_html + "\n" + actions_html)))

        harness_body = f"const CLIP_DOM_IDS = {json.dumps(clip_dom_ids)};\nconst CHANGE_DOM_IDS = {json.dumps(change_dom_ids)};\n" + r"""
        function runDomScenario(idsList, isClipForm) {
          const byId = {}, radiosByName = {};
          function makeEl(tag, initId) {
            let _id = initId || '';
            const s = new Set(), _l = {};
            const el = {
              tagName: String(tag || 'DIV').toUpperCase(),
              get id() { return _id; },
              set id(v) { _id = String(v || ''); if (_id) byId[_id] = this; },
              value: '', textContent: '', innerHTML: '',
              hidden: false, checked: false, disabled: false, type: 'text', name: '', dataset: {}, attributes: {},
              style: { setProperty() {} }, children: [], options: [],
              classList: {
                add: (...xs) => xs.forEach(x => s.add(x)), remove: (...xs) => xs.forEach(x => s.delete(x)),
                contains: x => s.has(x), toggle: (x, f) => { const n = f !== undefined ? !!f : !s.has(x); n ? s.add(x) : s.delete(x); return n; }
              },
              appendChild(ch) {
                this.children.push(ch);
                if (this.tagName === 'SELECT' && ch && ch.tagName === 'OPTION') {
                  this.options.push(ch);
                  if (!this.value && this.options.length === 1) this.value = ch.value || '';
                }
                return ch;
              },
              setAttribute(k, v) { this.attributes[k] = String(v); },
              getAttribute(k) { return this.attributes[k] || null; },
              removeChild() {}, remove() {},
              addEventListener(ev, fn) { (_l[ev] = _l[ev] || []).push(fn); },
              dispatchEvent(evObj) { (_l[evObj && evObj.type] || []).forEach(fn => fn.call(this, evObj)); },
              click() { if (typeof this.onclick === 'function') this.onclick({ preventDefault() {} }); this.dispatchEvent({ type: 'click', preventDefault() {} }); },
              focus() { document.activeElement = this; this.dispatchEvent({ type: 'focus' }); },
              select() {}, scrollIntoView() {}, querySelectorAll: () => []
            };
            if (_id) byId[_id] = el;
            return el;
          }
          idsList.forEach(id => makeEl((id.includes('Select') || ['segGlobalClipType', 'segGeminiModel', 'segGeminiPromptPreset'].includes(id)) ? 'SELECT' : 'DIV', id));
          const storage = {};
          const fakeStore = { getItem: k => storage[k] ?? null, setItem: (k, v) => { storage[k] = String(v); }, removeItem: k => { delete storage[k]; } };
          globalThis.setInterval = () => 1; globalThis.clearInterval = () => {};
          globalThis.setTimeout = () => 1; globalThis.clearTimeout = () => {};
          globalThis.URLSearchParams = class { get(k) { return k === 'page' && !isClipForm ? '/routines/shim_sham/' : null; } };
          globalThis.Event = class { constructor(t) { this.type = t; } };
          globalThis.fetch = () => Promise.resolve({ ok: false });
          try { Object.defineProperty(globalThis, 'navigator', { value: { clipboard: null }, configurable: true }); } catch (e) {}
          globalThis.document = {
            readyState: 'complete', referrer: '', activeElement: null, head: makeEl('HEAD'), body: makeEl('BODY'),
            getElementById: id => byId[id] || null, createElement: tag => makeEl(tag), createTextNode: txt => ({ textContent: txt }),
            addEventListener: () => {}, execCommand: () => true,
            querySelector: sel => sel === 'input[name="clipMode"]:checked' ? (radiosByName.clipMode || []).find(r => r.checked) || null
              : (sel.startsWith('input[name="clipMode"][value="') ? (radiosByName.clipMode || []).find(r => r.value === sel.split('"')[3]) || null : null),
            querySelectorAll: sel => sel === 'input[name="clipMode"]' ? (radiosByName.clipMode || []) : []
          };
          if (!globalThis.window) globalThis.window = globalThis;
          Object.assign(globalThis.window, {
            location: { search: '', origin: 'https://www.lindycollection.com', href: '' },
            localStorage: fakeStore, sessionStorage: fakeStore, addEventListener: () => {}, confirm: () => true, open: () => {},
            LindyClipFormAdapter: undefined, LindySegmentEditor: undefined
          });
          globalThis.getComputedStyle = () => ({ getPropertyValue: () => '215' });
          if (isClipForm) {
            Object.assign(byId.modeNewClip, { name: 'clipMode', value: 'new', checked: true });
            Object.assign(byId.modeEditSegments, { name: 'clipMode', value: 'edit-segments', checked: false });
            radiosByName.clipMode = [byId.modeNewClip, byId.modeEditSegments];
            ['', 'competition', 'performance', 'routine', 'social', 'tutorial', 'recap', 'interview', 'historical'].forEach(v => {
              const o = makeEl('OPTION'); o.value = v; byId.segGlobalClipType.appendChild(o);
            });
            byId.siteCatalogData.textContent = JSON.stringify({
              pages: [
                { c: 'aerials', s: 'pancake', t: 'Pancake', u: '/aerials/pancake/' },
                { c: 'people', s: 'irina_amzashvili', t: 'Irina Amzashvili', u: '/people/irina_amzashvili/' },
                { c: 'events', s: 'camp_hollywood_2017', eid: 'camp_hollywood_2017', t: 'Camp Hollywood 2017', u: '/events/camp_hollywood_2017/' }
              ],
              clips: [{ id: 'sample_olf', t: 'Sample Open Lindy Final', u: '/clips/sample_olf/', yt: 'P4daXwKm3TU', segments: [{ id: 'pancake_2', start_time: '6:30', end_time: '6:33', aerials: ['pancake'] }] }]
            });
            eval(SEG_JS_SRC);
          } else {
            byId.linkSwitchToClip.setAttribute('href', '/suggest-new-clip/');
          }
          eval(SUB_JS_SRC);
          return byId;
        }

        const clipDom = runDomScenario(CLIP_DOM_IDS, true);
        clipDom.contributorName.value = 'Swing Contributor';
        clipDom.clipYoutubeUrl.value = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ';
        clipDom.clipTitle.value = 'ILHC 2025 Invitational Showcase';
        clipDom.clipId.value = 'ilhc_2025_invitational_showcase';
        window.LindySegmentEditor.setNewMediaSource({ platform: 'youtube', youtubeId: 'dQw4w9WgXcQ', title: clipDom.clipTitle.value, clipId: clipDom.clipId.value });
        clipDom.segBtnAddHere.click();
        const segPreCount = window.LindySegmentEditor.buildSegmentsPayload().segments.length;
        clipDom.segBtnResetDraft.click();
        window.LindySegmentEditor.setNewMediaSource({ platform: 'youtube', youtubeId: 'dQw4w9WgXcQ', title: clipDom.clipTitle.value, clipId: clipDom.clipId.value });
        window.LindySegmentEditor.addGlobalTag('people', 'jane doe', 'jane doe', false);
        byId_ev_test: {
          const evInput = clipDom.segGlobalEventInput;
          evInput.value = 'ilhc 2025';
          evInput.dispatchEvent({ type: 'keydown', key: 'Enter', preventDefault() {} });
        }
        clipDom.segGlobalClipType.value = 'performance';
        clipDom.ccLicense.checked = true;
        clipDom.ccLicense.onchange();
        clipDom.btnCopyTemplate.click();
        const newClipPayload = clipDom.payloadPreview.textContent;

        // Also test Instagram URL paste + unified URL handler
        clipDom.clipYoutubeUrl.value = 'https://www.instagram.com/reel/DYMwPIgBh1h/';
        clipDom.clipYoutubeUrl.dispatchEvent({ type: 'change' });
        const igPlatformHiddenTimestamps = clipDom.ytTimestampFieldsRow.style.display;

        clipDom.modeEditSegments.checked = true;
        clipDom.modeNewClip.checked = false;
        clipDom.modeEditSegments.dispatchEvent({ type: 'change' });
        clipDom.existingClipSelect.value = 'sample_olf';
        clipDom.existingClipSelect.dispatchEvent({ type: 'change' });
        window.LindySegmentEditor.addGlobalTag('people', 'alex dancer', 'alex dancer', false);
        window.LindySegmentEditor.addGlobalTag('events', 'herrang 2025', 'herrang 2025', false);
        clipDom.btnCopyTemplate.click();
        const existingClipPayload = clipDom.payloadPreview.textContent;

        const changeDom = runDomScenario(CHANGE_DOM_IDS, false);
        changeDom.contributorName.value = 'Page Author';
        changeDom.summary.value = 'Add historical note';
        changeDom.markdownContent.value = '## History\n\nVerified reference.';
        changeDom.ccLicense.checked = true;
        changeDom.ccLicense.onchange();
        changeDom.btnCopyTemplate.click();
        const RESULT = { newClipPayload, existingClipPayload, segPreCount, igPlatformHiddenTimestamps, pageChangePayload: changeDom.payloadPreview.textContent, prefilledPage: changeDom.targetPage.value };
        """

        if node_bin:
            js_runner = f"const fs = require('fs');\nconst SEG_JS_SRC = fs.readFileSync({json.dumps(seg_js_path)}, 'utf8');\nconst SUB_JS_SRC = fs.readFileSync({json.dumps(sub_js_path)}, 'utf8');\n{harness_body}\nconsole.log(JSON.stringify(RESULT));\n"
            proc = subprocess.run([node_bin, "-e", js_runner], capture_output=True, text=True, check=True)
        else:
            js_runner = f"const GLib = imports.gi.GLib;\nconst [, b1] = GLib.file_get_contents({json.dumps(seg_js_path)});\nconst [, b2] = GLib.file_get_contents({json.dumps(sub_js_path)});\nconst SEG_JS_SRC = imports.byteArray.toString(b1);\nconst SUB_JS_SRC = imports.byteArray.toString(b2);\n{harness_body}\nprint(JSON.stringify(RESULT));\n"
            proc = subprocess.run([gjs_bin, "-c", js_runner], capture_output=True, text=True, check=True)

        result = json.loads(proc.stdout.strip())
        self.assertEqual(result["segPreCount"], 1)
        self.assertEqual(result["igPlatformHiddenTimestamps"], "none")
        self.assertEqual(result["prefilledPage"], "/routines/shim_sham/")
        self.assertIn("Submission-Type: page-content", result["pageChangePayload"])
        self.assertIn("---SEGMENTS JSON---", result["newClipPayload"])
        self.assertIn("---SEGMENTS JSON---", result["existingClipPayload"])

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            (repo / "_routines" / "shim_sham.md").write_text("---\nlayout: post\ntitle: The Shim Sham\nclips: []\n---\n", encoding="utf-8")
            self.assertIn("status=success", self._run_issue(repo, "201", result["newClipPayload"]))
            self.assertIn("status=success", self._run_issue(repo, "202", result["existingClipPayload"]))
            self.assertIn("status=success", self._run_issue(repo, "203", result["pageChangePayload"]))

            self.assertEqual(ps.load_yaml_frontmatter_and_body(repo / "_people" / "jane_doe.md")[0]["title"], "Jane Doe")
            self.assertEqual(ps.load_yaml_frontmatter_and_body(repo / "_events" / "ilhc_2025.md")[0]["title"], "ILHC 2025")
            self.assertEqual(ps.load_yaml_frontmatter_and_body(repo / "_people" / "alex_dancer.md")[0]["title"], "Alex Dancer")
            self.assertEqual(ps.load_yaml_frontmatter_and_body(repo / "_events" / "herrang_2025.md")[0]["title"], "Herrang 2025")
            self.assertIn("Verified reference.", (repo / "_routines" / "shim_sham.md").read_text(encoding="utf-8"))
            self.assertEqual(ps.validate_all_clips(repo), [])

    def test_review_status_merge_canonical_omission_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._seed_mini_repo(repo)
            clip_p = repo / "_clips" / "sample_olf.md"

            # 1. Set people=complete (with 0 people tags, e.g. verified team clip) and aerials=partial
            _, mod1, _ = ps.apply_segments_and_stubs_payload(
                clip_p,
                json.dumps({"review_status": {"people": "complete", "aerials": "partial", "jazz": "unreviewed"}}),
                repo_dir=repo,
            )
            self.assertTrue(mod1)
            fm1, _ = ps.load_yaml_frontmatter_and_body(clip_p)
            self.assertEqual(fm1["review_status"], {"people": "complete", "aerials": "partial"})
            self.assertEqual(ps.validate_all_clips(repo), [])

            # 2. Subsequent segment edit without review_status preserves existing review_status
            _, mod2, _ = ps.apply_segments_and_stubs_payload(
                clip_p,
                json.dumps({"review_status": {"aerials": "complete"}}),
                repo_dir=repo,
            )
            self.assertTrue(mod2)
            fm2, _ = ps.load_yaml_frontmatter_and_body(clip_p)
            self.assertEqual(fm2["review_status"], {"people": "complete", "aerials": "complete"})

            # 3. Resetting topics to unreviewed omits review_status completely
            _, mod3, _ = ps.apply_segments_and_stubs_payload(
                clip_p,
                json.dumps({"review_status": {"people": "unreviewed", "aerials": "unreviewed"}}),
                repo_dir=repo,
            )
            self.assertTrue(mod3)
            fm3, _ = ps.load_yaml_frontmatter_and_body(clip_p)
            self.assertNotIn("review_status", fm3)

            # 4. Invalid topic or invalid status value is rejected
            with self.assertRaises(ValueError):
                ps.apply_segments_and_stubs_payload(
                    clip_p,
                    json.dumps({"review_status": {"unknown_topic": "complete"}}),
                    repo_dir=repo,
                )
            with self.assertRaises(ValueError):
                ps.apply_segments_and_stubs_payload(
                    clip_p,
                    json.dumps({"review_status": {"people": "done"}}),
                    repo_dir=repo,
                )

            # 5. validate_all_clips flags malformed review_status in frontmatter
            fm3["review_status"] = {"people": "invalid_state"}
            clip_p.write_text(ps.dump_yaml_frontmatter_and_body(fm3, ""), encoding="utf-8")
            errs = ps.validate_all_clips(repo)
            self.assertEqual(len(errs), 1)
            self.assertIn("review_status.people", errs[0])


if __name__ == "__main__":
    unittest.main()
