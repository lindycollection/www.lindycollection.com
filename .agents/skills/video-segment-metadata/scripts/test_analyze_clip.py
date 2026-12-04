#!/usr/bin/env python3
"""Unit and integration tests for .agents/skills/video-segment-metadata/scripts/analyze_clip.py."""

from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SKILL_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SKILL_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS_DIR))

import analyze_clip as ac  # noqa: E402


class TestAnalyzeClip(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.work = Path(self.tmp.name) / "work"
        for d in (
            "_clips",
            "_people/historical_figures",
            "_events",
            "_aerials",
            "_jazz",
            "_routines",
            "_historical_clips",
        ):
            (self.root / d).mkdir(parents=True, exist_ok=True)

        (self.root / "_people" / "historical_figures" / "frankie_manning.md").write_text(
            '---\nlayout: post\ntitle: "Frankie Manning"\n---\n\nFrankie bio.\n',
            encoding="utf-8",
        )
        (self.root / "_people" / "irina_amzashvili.md").write_text(
            '---\nlayout: post\ntitle: "Irina Amzashvili"\n---\n',
            encoding="utf-8",
        )
        (self.root / "_events" / "camp_hollywood_2024.md").write_text(
            '---\nlayout: post\ntitle: "Camp Hollywood 2024"\nclips: []\ncrossref: event\ncrossref_id: camp_hollywood_2024\n---\n',
            encoding="utf-8",
        )
        (self.root / "_aerials" / "the-frankie.md").write_text(
            '---\nlayout: post\ntitle: "The Frankie"\nclips: []\n---\n',
            encoding="utf-8",
        )
        (self.root / "_aerials" / "pancake.md").write_text(
            '---\nlayout: post\ntitle: "Pancake"\nclips: []\n---\n',
            encoding="utf-8",
        )
        (self.root / "_jazz" / "apple_jacks.md").write_text(
            '---\nlayout: post\ntitle: "Apple Jacks"\nclips: []\n---\n',
            encoding="utf-8",
        )
        (self.root / "_routines" / "shim_sham.md").write_text(
            '---\nlayout: post\ntitle: "Shim Sham"\nclips:\n  - sample_olf\n---\n',
            encoding="utf-8",
        )
        (self.root / "_clips" / "sample_olf.md").write_text(
            "---\n"
            "clip_id: sample_olf\n"
            "layout: post\n"
            'title: "Sample Open Lindy Final"\n'
            "youtube_id: ZarMsJhDzM4\n"
            "segments:\n"
            "  - id: pancake\n"
            "    start_time: 156\n"
            "    end_time: 160\n"
            "    aerials:\n"
            "      - pancake\n"
            '    description: "Human-authored existing note."\n'
            "redirect_from:\n"
            "  - /clips/old_pancake/\n"
            "---\n\n"
            "Existing human clip body.\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_timestamps_and_yaml_double_quoted_mmss(self) -> None:
        self.assertEqual(ac.parse_timestamp_seconds(140), 140)
        self.assertEqual(ac.parse_timestamp_seconds("140s"), 140)
        self.assertEqual(ac.parse_timestamp_seconds("2:20"), 140)
        self.assertEqual(ac.parse_timestamp_seconds("1:02:03"), 3723)
        self.assertEqual(ac.parse_timestamp_seconds("2m20s"), 140)
        self.assertEqual(str(ac.format_timestamp_mmss(140)), "2:20")
        self.assertEqual(str(ac.format_timestamp_mmss(3723)), "1:02:03")

        md = ac.dump_markdown_frontmatter(
            {"segments": [{"id": "spot_1", "start_time": ac.format_timestamp_mmss(140), "end_time": "2:40"}]},
            body="",
        )
        self.assertIn('start_time: "2:20"', md)
        self.assertIn('end_time: "2:40"', md)

    def test_prepare_and_target_resolution(self) -> None:
        rc = ac.main(["--repo-root", str(self.root), "prepare", "sample_olf", "--work-dir", str(self.work)])
        self.assertEqual(rc, 0)
        ctx = json.loads((self.work / "clip_context.json").read_text(encoding="utf-8"))
        catalog = json.loads((self.work / "catalog.json").read_text(encoding="utf-8"))

        self.assertTrue(ctx["exists"])
        self.assertEqual(ctx["clip_id"], "sample_olf")
        self.assertEqual(ctx["existing_page_backlinks"][0]["id"], "shim_sham")
        self.assertEqual(ac.resolve_catalog_id("aerials", "the_frankie", catalog), "the-frankie")
        self.assertEqual(ac.resolve_catalog_id("people", "Frankie Manning", catalog), "frankie_manning")

        by_url = ac.resolve_target_clip("https://youtu.be/ZarMsJhDzM4", repo_root=self.root)
        self.assertEqual(by_url["clip_id"], "sample_olf")

        unimported = ac.resolve_target_clip("https://www.instagram.com/reel/C9abc_123/", repo_root=self.root)
        self.assertFalse(unimported["exists"])
        self.assertEqual(unimported["media"]["instagram_id"], "C9abc_123")

    def test_parse_vtt_transcript(self) -> None:
        vtt = (
            "WEBVTT\n\n"
            "00:02:18.000 --> 00:02:20.500\n"
            "<c>Next</c> up, Irina\n\n"
            "00:02:19.500 --> 00:02:22.000\n"
            "Next up, Irina and Rafal!\n"
        )
        cues = ac.parse_vtt_transcript(vtt)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0], {"start": 138, "time": "2:18", "text": "Next up, Irina and Rafal!"})

    def test_propose_and_apply_enforces_enclosed_inheritance_and_empty_body_stubs(self) -> None:
        ac.main(["--repo-root", str(self.root), "prepare", "sample_olf", "--work-dir", str(self.work)])

        proposal = {
            "clip_id": "sample_olf",
            "duration": 360,
            "global": {
                "clip_type": "competition",
                "event": "camp_hollywood_2024",
                "people": ["bandleader_joe"],
                "evidence": "Title and MC identify Camp Hollywood 2024 Open Lindy Final with Bandleader Joe.",
            },
            "segments": [
                {
                    "id": "irina_rafal_spot_1",
                    "start_time": "2:20",
                    "end_time": "2:40",
                    "people": ["irina_amzashvili", "rafal_pustelny"],
                    "evidence": "MC announces Irina & Rafal at 2:19.",
                },
                {
                    "id": "frankie_flip",
                    "start_time": 153,
                    "end_time": 157,
                    # Even if caller passes `people` on an inner move enclosed by irina_rafal_spot_1 (140-160),
                    # build_normalized_proposal strips redundant inner `people`!
                    "people": ["irina_amzashvili", "rafal_pustelny"],
                    "aerials": ["the_frankie"],
                    "evidence": "Frankie aerial at 2:33-2:37.",
                },
                {
                    "id": "isolated_move_outside_spot",
                    "start_time": "5:05",
                    "end_time": "5:10",
                    "people": ["rafal_pustelny"],
                    "aerials": ["new_signature_aerial"],
                    "evidence": "All-skate jam aerial at 5:05.",
                },
            ],
            "new_stubs": [
                {"collection": "people", "id": "rafal_pustelny", "title": "Rafal Pustelny"},
                {
                    "collection": "people",
                    "id": "bandleader_joe",
                    "title": "Bandleader Joe",
                    "categories": ["musician"],
                },
                {"collection": "aerials", "id": "new_signature_aerial", "title": "New Signature Aerial"},
            ],
        }
        prop_path = self.work / "proposal.json"
        prop_path.write_text(json.dumps(proposal), encoding="utf-8")

        self.assertEqual(
            ac.main(
                [
                    "--repo-root",
                    str(self.root),
                    "propose",
                    "--proposal",
                    str(prop_path),
                    "--work-dir",
                    str(self.work),
                ]
            ),
            0,
        )
        report = (self.work / "proposal_report.md").read_text(encoding="utf-8")
        self.assertIn("https://www.youtube.com/watch?v=ZarMsJhDzM4&t=140s", report)
        self.assertIn("_aerials/new-signature-aerial.md", report)

        # Repo files must still be untouched before `apply`
        self.assertFalse((self.root / "_people" / "rafal_pustelny.md").exists())

        self.assertEqual(
            ac.main(
                [
                    "--repo-root",
                    str(self.root),
                    "apply",
                    "--proposal",
                    str(prop_path),
                    "--work-dir",
                    str(self.work),
                ]
            ),
            0,
        )

        # Verify empty-body frontmatter-only stubs
        rafal_meta, rafal_body = ac.load_markdown_frontmatter(self.root / "_people" / "rafal_pustelny.md")
        self.assertEqual(rafal_meta, {"layout": "post", "title": "Rafal Pustelny"})
        self.assertEqual(rafal_body.strip(), "")

        joe_meta, joe_body = ac.load_markdown_frontmatter(self.root / "_people" / "bandleader_joe.md")
        self.assertEqual(joe_meta["categories"], ["musician"])
        self.assertEqual(joe_body.strip(), "")

        aerial_meta, aerial_body = ac.load_markdown_frontmatter(
            self.root / "_aerials" / "new-signature-aerial.md"
        )
        self.assertEqual(aerial_meta, {"layout": "post", "title": "New Signature Aerial", "clips": []})
        self.assertEqual(aerial_body.strip(), "")

        # Verify updated clip YAML & preserved human body/descriptions/redirects
        raw_clip = (self.root / "_clips" / "sample_olf.md").read_text(encoding="utf-8")
        self.assertIn('start_time: "2:20"', raw_clip)
        self.assertIn("Existing human clip body.", raw_clip)
        clip_meta, _ = ac.load_markdown_frontmatter(self.root / "_clips" / "sample_olf.md")
        self.assertEqual(clip_meta["redirect_from"], ["/clips/old_pancake/"])
        segs_by_id = {s["id"]: s for s in clip_meta["segments"]}

        # Inner enclosed move omits `people`, un-enclosed move keeps `people`, existing description preserved
        self.assertNotIn("people", segs_by_id["frankie_flip"])
        self.assertEqual(segs_by_id["frankie_flip"]["aerials"], ["the-frankie"])
        self.assertEqual(segs_by_id["isolated_move_outside_spot"]["people"], ["rafal_pustelny"])
        self.assertEqual(segs_by_id["pancake"]["description"], "Human-authored existing note.")

        self.assertEqual(ac.main(["--repo-root", str(self.root), "validate", "sample_olf"]), 0)

    def test_guardrails_reject_generated_prose_and_timed_top_level_people(self) -> None:
        clip_ctx = ac.resolve_target_clip("sample_olf", repo_root=self.root)
        catalog = ac.build_site_catalog(repo_root=self.root)

        # 1. Reject generated segment description
        with self.assertRaisesRegex(ValueError, "AGENTS.md violation"):
            ac.build_normalized_proposal(
                {
                    "segments": [
                        {
                            "id": "new_seg",
                            "start_time": "0:10",
                            "end_time": "0:20",
                            "jazz": ["apple_jacks"],
                            "description": "AI generated commentary.",
                        }
                    ]
                },
                clip_ctx,
                catalog,
                repo_root=self.root,
            )

        # 2. Reject stub body prose
        with self.assertRaisesRegex(ValueError, "AGENTS.md violation"):
            ac.build_normalized_proposal(
                {
                    "new_stubs": [
                        {
                            "collection": "people",
                            "id": "new_dancer",
                            "title": "New Dancer",
                            "body": "Hallucinated biography.",
                        }
                    ]
                },
                clip_ctx,
                catalog,
                repo_root=self.root,
            )

        # 3. Reject timed object in top-level `people`
        with self.assertRaisesRegex(ValueError, "interval/object entries"):
            ac.build_normalized_proposal(
                {
                    "global": {
                        "people": [{"id": "irina_amzashvili", "start_time": 10, "end_time": 30}],
                    }
                },
                clip_ctx,
                catalog,
                repo_root=self.root,
            )

        # 4. Validator catches broken clip file directly
        bad_clip = self.root / "_clips" / "broken.md"
        bad_clip.write_text(
            "---\nclip_id: broken\nlayout: post\ntitle: Broken\nyoutube_id: ZarMsJhDzM4\n"
            "people:\n  - id: irina_amzashvili\n    start_time: 10\n"
            "segments:\n  - id: bad_seg\n    start_time: 50\n    end_time: 40\n    jazz: [nonexistent_move]\n---\n",
            encoding="utf-8",
        )
        errs = ac.validate_clip_file(bad_clip, catalog)
        self.assertEqual(len(errs), 3)

    @mock.patch("urllib.request.urlopen")
    def test_gemini_youtube_direct_request(self, mock_urlopen: mock.MagicMock) -> None:
        ac.main(["--repo-root", str(self.root), "prepare", "sample_olf", "--work-dir", str(self.work)])
        fake_analysis = {
            "video_structure_summary": "Warm-up 0:00-1:00, spotlights 1:00-3:00",
            "global": {"clip_type": "competition", "event": "camp_hollywood_2024", "people": []},
            "segments": [],
            "new_stubs": [],
            "ambiguous_candidates": [],
        }
        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = json.dumps(
            {
                "id": "v1_test_123",
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": json.dumps(fake_analysis)}],
                    }
                ],
            }
        ).encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp
        mock_urlopen.return_value = fake_resp

        rc = ac.main(
            [
                "--repo-root",
                str(self.root),
                "gemini",
                "--work-dir",
                str(self.work),
                "--api-key",
                "fake-key",
            ]
        )
        self.assertEqual(rc, 0)
        sent_req = mock_urlopen.call_args[0][0]
        sent_body = json.loads(sent_req.data.decode("utf-8"))
        self.assertEqual(sent_body["model"], "gemini-4-hydrogen")
        self.assertEqual(
            sent_body["input"][0],
            {
                "type": "video",
                "uri": "https://www.youtube.com/watch?v=ZarMsJhDzM4",
                "processing": "agentic",
            },
        )
        self.assertTrue((self.work / "gemini_analysis.json").is_file())

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_frames_and_proxy_generation_with_ffmpeg(self) -> None:
        self.work.mkdir(parents=True, exist_ok=True)
        src_mp4 = self.work / "source.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=4:size=320x180:rate=10",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=4",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(src_mp4),
            ],
            check=True,
        )
        self.assertEqual(
            ac.main(["--repo-root", str(self.root), "frames", "--work-dir", str(self.work), "--fps", "1.0"]),
            0,
        )
        sheets = list((self.work / "sheets").rglob("sheet_*.jpg"))
        self.assertEqual(len(sheets), 1)
        self.assertGreater(sheets[0].stat().st_size, 1000)

        self.assertEqual(
            ac.main(
                [
                    "--repo-root",
                    str(self.root),
                    "proxy",
                    "--work-dir",
                    str(self.work),
                    "--start",
                    "0:02",
                    "--end",
                    "0:03",
                ]
            ),
            0,
        )
        self.assertTrue((self.work / "proxy_2_3.mp4").is_file())

    def test_review_server_range_streaming_preview_and_submit(self) -> None:
        import socket
        import threading
        import time
        import urllib.request

        ac.main(["--repo-root", str(self.root), "prepare", "sample_olf", "--work-dir", str(self.work)])
        (self.work / "source.mp4").write_bytes(b"0123456789" * 50)
        (self.work / "media_metadata.json").write_text(
            json.dumps(
                {
                    "title": "Camp Hollywood 2024 - Open Lindy Final",
                    "description": "Finals spotlight at 1:10. Video by Brett.",
                    "uploader": "camphollywood",
                    "upload_date": "20240902",
                    "duration_mmss": "5:00",
                    "transcript": [
                        {"start": 68, "time": "1:08", "text": "Give it up for our next couple!"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        cand_proposal = {
            "clip_id": "sample_olf",
            "segments": [
                {
                    "id": "good_move",
                    "start_time": "1:10",
                    "end_time": "1:14",
                    "aerials": ["the-frankie"],
                    "evidence": "Candidate detection 1",
                },
                {
                    "id": "wrong_move",
                    "start_time": "2:00",
                    "end_time": "2:04",
                    "aerials": ["rejected_stub_aerial"],
                    "evidence": "Inaccurate candidate detection",
                },
            ],
            "new_stubs": [
                {"collection": "aerials", "id": "rejected_stub_aerial", "title": "Rejected Stub Aerial"},
                {"collection": "people", "id": "verified_dancer", "title": "Verified Dancer"},
            ],
        }
        prop_file = self.work / "proposal.json"
        prop_file.write_text(json.dumps(cand_proposal), encoding="utf-8")

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        server_rc: list[int] = []
        t = threading.Thread(
            target=lambda: server_rc.append(
                ac.main(
                    [
                        "--repo-root",
                        str(self.root),
                        "review",
                        "--proposal",
                        str(prop_file),
                        "--work-dir",
                        str(self.work),
                        "--port",
                        str(port),
                    ]
                )
            ),
            daemon=True,
        )
        t.start()

        base = f"http://127.0.0.1:{port}"
        state_json = None
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"{base}/api/state", timeout=2) as r:
                    state_json = json.loads(r.read().decode("utf-8"))
                    break
            except Exception:
                time.sleep(0.05)
        self.assertIsNotNone(state_json)
        assert state_json is not None
        # Existing segment starts approved; AI candidates start pending!
        by_id = {s["id"]: s for s in state_json["segments"]}
        self.assertEqual(by_id["pancake"]["decision"], "approved")
        self.assertEqual(by_id["pancake"]["description"], "Human-authored existing note.")
        self.assertEqual(by_id["good_move"]["decision"], "pending")
        self.assertEqual(by_id["good_move"]["description"], "")
        self.assertEqual(by_id["wrong_move"]["decision"], "pending")
        self.assertEqual(
            state_json["media_metadata"]["description"],
            "Finals spotlight at 1:10. Video by Brett.",
        )
        self.assertEqual(len(state_json["media_metadata"]["transcript"]), 1)
        self.assertEqual(
            state_json["media_metadata"]["transcript"][0]["text"],
            "Give it up for our next couple!",
        )

        # Verify draft save preserves media_metadata on reload
        draft_req = urllib.request.Request(
            f"{base}/api/save-draft",
            data=json.dumps(
                {
                    "state_snapshot": {
                        "globalMeta": state_json["global_meta"],
                        "segments": state_json["segments"],
                        "newStubs": state_json["new_stubs"],
                    }
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(draft_req, timeout=2) as r:
            self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])
        with urllib.request.urlopen(f"{base}/api/state", timeout=2) as r:
            reloaded = json.loads(r.read().decode("utf-8"))
        self.assertEqual(
            reloaded["media_metadata"]["description"],
            "Finals spotlight at 1:10. Video by Brett.",
        )
        self.assertEqual(len(reloaded["media_metadata"]["transcript"]), 1)

        # Verify HTTP 206 Partial Content byte-range video streaming
        range_req = urllib.request.Request(f"{base}/media/source.mp4", headers={"Range": "bytes=10-29"})
        with urllib.request.urlopen(range_req, timeout=2) as r:
            self.assertEqual(r.status, 206)
            self.assertEqual(r.headers.get("Content-Range"), "bytes 10-29/500")
            self.assertEqual(len(r.read()), 20)

        # Simulate human approving `good_move` (+ tagging `verified_dancer` + optional description), rejecting `wrong_move`
        submit_payload = {
            "proposal": {
                "clip_id": "sample_olf",
                "human_verified": True,
                "replace_existing_segments": True,
                "rejected_existing_ids": [],
                "segments": [
                    {
                        "id": "pancake",
                        "start_time": "2:36",
                        "end_time": "2:40",
                        "aerials": ["pancake"],
                        "description": "Human-authored existing note.",
                    },
                    {
                        "id": "good_move",
                        "start_time": "1:11",
                        "end_time": "1:15",
                        "aerials": ["the-frankie"],
                        "people": ["verified_dancer"],
                        "description": "Clean entry into split landing.",
                    },
                ],
                "new_stubs": cand_proposal["new_stubs"],
            }
        }
        sub_req = urllib.request.Request(
            f"{base}/api/submit",
            data=json.dumps(submit_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(sub_req, timeout=5) as r:
            sub_res = json.loads(r.read().decode("utf-8"))
        self.assertTrue(sub_res["ok"])
        self.assertEqual(sub_res["approved_count"], 2)

        t.join(timeout=5)
        self.assertEqual(server_rc, [0])
        self.assertTrue((self.work / "verified_proposal.json").is_file())

        # Applying verified_proposal.json must prune orphan stub `rejected-stub-aerial`!
        self.assertEqual(
            ac.main(
                [
                    "--repo-root",
                    str(self.root),
                    "apply",
                    "--proposal",
                    str(self.work / "verified_proposal.json"),
                    "--work-dir",
                    str(self.work),
                ]
            ),
            0,
        )
        self.assertTrue((self.root / "_people" / "verified_dancer.md").is_file())
        self.assertFalse((self.root / "_aerials" / "rejected-stub-aerial.md").exists())
        applied_fm, _ = ac.load_markdown_frontmatter(self.root / "_clips" / "sample_olf.md")
        applied_by_id = {s["id"]: s for s in applied_fm["segments"]}
        self.assertEqual(applied_by_id["good_move"]["description"], "Clean entry into split landing.")
        self.assertEqual(applied_by_id["pancake"]["description"], "Human-authored existing note.")


if __name__ == "__main__":
    unittest.main()
