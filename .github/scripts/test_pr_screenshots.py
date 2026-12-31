#!/usr/bin/env python3
"""
Unit and integration tests for capture_pr_screenshots.py and publish_pr_screenshots.py.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bs4 import BeautifulSoup
from PIL import Image, ImageDraw

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import capture_pr_screenshots as cap  # noqa: E402
import download_base_site as dbs  # noqa: E402
import pr_screenshots as prs  # noqa: E402
import publish_pr_screenshots as pub  # noqa: E402


class TestCaptureScreenshotsLogic(unittest.TestCase):
    def test_redirect_stub_excluded_and_clean_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            (site / "index.html").write_text("<html><body><h1>Lindy Collection</h1></body></html>", encoding="utf-8")
            (site / "routines" / "shim_sham").mkdir(parents=True)
            (site / "routines" / "shim_sham" / "index.html").write_text(
                '<html><body><article class="post-content"><h1>Shim Sham</h1></article></body></html>',
                encoding="utf-8",
            )
            (site / "old-url").mkdir()
            (site / "old-url" / "index.html").write_text(
                '<!DOCTYPE html><meta http-equiv="refresh" content="0; url=/routines/shim_sham/">',
                encoding="utf-8",
            )

            pages = cap.discover_html_pages(site)
            self.assertIn("/", pages)
            self.assertIn("/routines/shim_sham/", pages)
            self.assertNotIn("/old-url/", pages)
            self.assertEqual(
                cap.extract_page_title(BeautifulSoup("<h1>The Al &amp; Leon Shim Sham</h1>", "html.parser"), "/x/"),
                "The Al & Leon Shim Sham",
            )

    def test_source_mapping_and_frontmatter_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "README.md").write_text("# No frontmatter here\n", encoding="utf-8")
            (repo / "CONTRIBUTING.md").write_text(
                "---\nlayout: page\ntitle: Contributing\npermalink: /contributing/\n---\nHello\n",
                encoding="utf-8",
            )
            (repo / "_routines").mkdir()
            (repo / "_routines" / "tranky_doo.md").write_text(
                "---\nlayout: post\ntitle: Tranky Doo\n---\nBody\n",
                encoding="utf-8",
            )
            (repo / "_posts").mkdir()
            (repo / "_posts" / "2026-03-01-welcome-post.md").write_text(
                "---\nlayout: post\ntitle: Welcome\n---\nPost\n",
                encoding="utf-8",
            )

            self.assertEqual(cap.map_source_file_to_candidate_urls("README.md", repo), [])
            self.assertIn("/contributing/", cap.map_source_file_to_candidate_urls("CONTRIBUTING.md", repo))
            self.assertEqual(
                cap.map_source_file_to_candidate_urls("_routines/tranky_doo.md", repo),
                ["/routines/tranky_doo/"],
            )
            self.assertEqual(
                cap.map_source_file_to_candidate_urls("_data/routines/tranky_doo.yml", repo),
                ["/routines/tranky_doo/"],
            )
            self.assertEqual(
                cap.map_source_file_to_candidate_urls("_posts/2026-03-01-welcome-post.md", repo),
                ["/welcome-post/"],
            )
            (repo / "_people" / "historical_figures").mkdir(parents=True)
            (repo / "_people" / "historical_figures" / "cab_calloway.md").write_text(
                "---\nlayout: post\ntitle: Cab Calloway\ncategories:\n  - musician\n---\nBody\n",
                encoding="utf-8",
            )
            self.assertIn(
                "/historical_figures/cab_calloway/",
                cap.map_source_file_to_candidate_urls("_people/historical_figures/cab_calloway.md", repo),
            )

    def test_html_normalization_ignores_script_catalog_and_demotes_prev_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_site = root / "base"
            pr_site = root / "pr"
            repo = root / "repo"
            for d in (base_site, pr_site, repo):
                d.mkdir(parents=True)

            # 1. suggest-new-clip: only embedded JSON script changed -> should NOT be flagged
            for site, extra in ((base_site, '["a"]'), (pr_site, '["a", "b"]')):
                (site / "suggest-new-clip").mkdir()
                (site / "suggest-new-clip" / "index.html").write_text(
                    f"<html><head><title>Suggest</title><style>body{{color:#111}}</style></head>"
                    f'<body><div class="page-content"><h1>Suggest</h1><script>var cat = {extra};</script></div></body></html>',
                    encoding="utf-8",
                )

            # 2. Neighbor clip: only controls__inner Previous/Next link changed -> Tier 4 (excluded when real change exists)
            for site, nxt in ((base_site, "Old Next"), (pr_site, "New Clip")):
                (site / "clips" / "neighbor").mkdir(parents=True)
                (site / "clips" / "neighbor" / "index.html").write_text(
                    '<html><head><style>body{color:#111}</style></head><body>'
                    '<article class="post-content"><div class="standalone-clip-player"></div><h1>Neighbor</h1></article>'
                    f'<div class="post-content controls__inner"><div class="controls__item next"><a href="/clips/x/">{nxt}</a></div></div>'
                    "</body></html>",
                    encoding="utf-8",
                )

            # 3. Directly added clip + parent routine embedding it
            (repo / "_clips").mkdir()
            (repo / "_clips" / "new_clip.md").write_text("---\nlayout: post\ntitle: New Clip\n---\n", encoding="utf-8")
            (pr_site / "clips" / "new_clip").mkdir(parents=True)
            (pr_site / "clips" / "new_clip" / "index.html").write_text(
                '<html><head><style>body{color:#111}</style></head><body>'
                '<article class="post-content"><div class="standalone-clip-player"></div><h1>New Clip</h1></article></body></html>',
                encoding="utf-8",
            )

            for site, clip_html in ((base_site, "<p>1 clip</p>"), (pr_site, "<p>2 clips</p>")):
                (site / "routines" / "shim_sham").mkdir(parents=True)
                (site / "routines" / "shim_sham" / "index.html").write_text(
                    f'<html><head><style>body{{color:#111}}</style></head><body>'
                    f'<article class="post-content"><h1>Shim Sham</h1>{clip_html}</article></body></html>',
                    encoding="utf-8",
                )

            changed_files, has_style = cap.parse_git_diff_name_status("A\t_clips/new_clip.md\n")
            self.assertFalse(has_style)
            candidates, deleted = cap.detect_changed_pages(base_site, pr_site, repo, changed_files, has_style)
            self.assertEqual(deleted, [])
            urls = [c.url for c in candidates]
            self.assertEqual(urls, ["/clips/new_clip/", "/routines/shim_sham/"])
            self.assertEqual(candidates[0].tier, 1)
            self.assertEqual(candidates[1].tier, 2)

    def test_global_style_change_representative_sampling(self):
        candidates = [
            cap.PageCandidate("/", "index.html", "modified", 3, "home", "Lindy Collection"),
            cap.PageCandidate("/routines/", "routines/index.html", "modified", 3, "category_home", "Routines"),
            cap.PageCandidate("/about/", "about/index.html", "modified", 2, "page", "About"),
        ]
        for i in range(15):
            candidates.append(
                cap.PageCandidate(
                    f"/clips/clip_{i:02d}/",
                    f"clips/clip_{i:02d}/index.html",
                    "modified",
                    2,
                    "clip",
                    f"Clip {i}",
                )
            )
        for i in range(10):
            candidates.append(
                cap.PageCandidate(
                    f"/routines/routine_{i:02d}/",
                    f"routines/routine_{i:02d}/index.html",
                    "modified",
                    2,
                    "post",
                    f"Routine {i}",
                )
            )

        pool, is_sampled = cap.select_pages_with_sampling(candidates, max_pages=8)
        self.assertTrue(is_sampled)
        top_5_archetypes = {c.archetype for c in pool[:5]}
        self.assertEqual(top_5_archetypes, {"home", "category_home", "post", "clip", "page"})

    def test_visual_diff_computation(self):
        img_a = Image.new("RGB", (200, 100), (240, 240, 240))
        img_b = img_a.copy()

        diff_none, pct_zero, px_zero = cap.compute_visual_diff(img_a, img_b)
        self.assertIsNone(diff_none)
        self.assertEqual(pct_zero, 0.0)
        self.assertEqual(px_zero, 0)

        draw = ImageDraw.Draw(img_b)
        draw.rectangle([20, 20, 69, 59], fill=(20, 40, 200))  # 50 * 40 = 2000 pixels out of 20000 = 10%
        diff_img, pct, changed_px = cap.compute_visual_diff(img_a, img_b)
        self.assertIsNotNone(diff_img)
        self.assertEqual(changed_px, 2000)
        self.assertAlmostEqual(pct, 10.0, places=2)

    def test_static_server_and_detect_subcommand(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            (site / "routines" / "shim_sham").mkdir(parents=True)
            (site / "routines" / "shim_sham" / "index.html").write_text(
                "<h1>Shim Sham Clean URL</h1>", encoding="utf-8"
            )
            with cap.serve_static_site(site) as origin:
                with urllib.request.urlopen(f"{origin}/routines/shim_sham/") as resp:
                    body = resp.read().decode("utf-8")
                self.assertIn("Shim Sham Clean URL", body)

                # Verify https://www.lindycollection.com/... uses route.fulfill (not cross-protocol route.continue_)
                registered = {}

                class FakeContext:
                    def route(self, pattern, handler):
                        registered["handler"] = handler

                class FakeRequest:
                    url = "https://www.lindycollection.com/routines/shim_sham/"

                fulfilled = {}

                class FakeRoute:
                    request = FakeRequest()

                    def fulfill(self, **kwargs):
                        fulfilled.update(kwargs)

                    def continue_(self, **kwargs):
                        raise AssertionError("Must not call continue_ for https -> http local rewrite")

                cap.setup_context_routing(FakeContext(), origin)
                registered["handler"](FakeRoute())
                self.assertEqual(fulfilled.get("status"), 200)
                self.assertIn(b"Shim Sham Clean URL", fulfilled.get("body", b""))

            out_file = site / "gh_out.txt"
            old_out = os.environ.get("GITHUB_OUTPUT")
            os.environ["GITHUB_OUTPUT"] = str(out_file)
            try:
                rc = cap.main(["detect", "--pr-site", str(site), "--base-site", str(site / "empty")])
                self.assertEqual(rc, 0)
                self.assertIn("has_candidates=true", out_file.read_text(encoding="utf-8"))
            finally:
                if old_out is None:
                    os.environ.pop("GITHUB_OUTPUT", None)
                else:
                    os.environ["GITHUB_OUTPUT"] = old_out

    def test_capture_page_image_clips_oversized_pages_and_falls_back_on_protocol_error(self):
        buf = io.BytesIO()
        Image.new("RGB", (120, 80), (10, 20, 30)).save(buf, format="PNG")
        png_bytes = buf.getvalue()

        def make_context(always_fail_full_page: bool = False):
            calls = []

            class FakePage:
                viewport_size = {"width": 1440, "height": 900}

                def goto(self, url, **kwargs):
                    calls.append(("goto", url, kwargs))

                def evaluate(self, script, arg=None):
                    calls.append(("evaluate", script, arg))

                def wait_for_timeout(self, ms):
                    calls.append(("wait", ms))

                def screenshot(self, full_page=False, clip=None, type="png"):
                    calls.append(("screenshot", full_page, clip, type))
                    if full_page and (
                        always_fail_full_page
                        or clip is None
                        or clip["height"] > cap.MAX_SCREENSHOT_DIMENSION
                        or clip["width"] > cap.MAX_SCREENSHOT_DIMENSION
                    ):
                        raise RuntimeError(
                            "Page.screenshot: Protocol error (Page.captureScreenshot): "
                            "Screenshot clip dimensions are too large"
                        )
                    return png_bytes

                def close(self):
                    calls.append(("close",))

            class FakeContext:
                def new_page(self):
                    return FakePage()

            return FakeContext(), calls

        ctx, calls = make_context()
        img = cap.capture_page_image(ctx, "http://127.0.0.1:8000", "/people/", max_height=4000)
        self.assertEqual(img.mode, "RGB")
        eval_call = next(c for c in calls if c[0] == "evaluate")
        self.assertEqual(eval_call[1], cap.PREPARE_PAGE_JS)
        self.assertEqual(eval_call[2], 4000)
        shot_call = next(c for c in calls if c[0] == "screenshot")
        self.assertEqual(shot_call, ("screenshot", True, {"x": 0, "y": 0, "width": 4096, "height": 4000}, "png"))

        ctx_clamped, calls_clamped = make_context()
        cap.capture_page_image(ctx_clamped, "http://127.0.0.1:8000", "/people/", max_height=50000)
        shot_clamped = next(c for c in calls_clamped if c[0] == "screenshot")
        self.assertEqual(shot_clamped[2]["height"], cap.MAX_SCREENSHOT_DIMENSION)

        ctx_fb, calls_fb = make_context(always_fail_full_page=True)
        img_fb = cap.capture_page_image(ctx_fb, "http://127.0.0.1:8000", "/people/", max_height=4000)
        self.assertEqual(img_fb.mode, "RGB")
        shot_calls_fb = [c for c in calls_fb if c[0] == "screenshot"]
        self.assertEqual(len(shot_calls_fb), 2)
        self.assertEqual(shot_calls_fb[1], ("screenshot", False, None, "png"))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "oversized.webp"
            cap.save_webp(Image.new("RGB", (50, 17000), (40, 50, 60)), dest)
            self.assertTrue(dest.is_file())
            with Image.open(dest) as saved:
                self.assertEqual(saved.size, (50, cap.MAX_SCREENSHOT_DIMENSION))

    def test_candidates_cache_shared_between_detect_and_capture(self):
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_site = root / "base"
            pr_site = root / "pr"
            base_site.mkdir()
            (pr_site / "routines" / "shim_sham").mkdir(parents=True)
            (pr_site / "routines" / "shim_sham" / "index.html").write_text(
                "<h1>Shim Sham</h1>", encoding="utf-8"
            )
            cache_file = root / "cache" / "candidates.json"

            out_file = root / "gh_out.txt"
            old_out = os.environ.get("GITHUB_OUTPUT")
            os.environ["GITHUB_OUTPUT"] = str(out_file)
            try:
                rc = cap.main(
                    [
                        "detect",
                        "--pr-site",
                        str(pr_site),
                        "--base-site",
                        str(base_site),
                        "--candidates-cache",
                        str(cache_file),
                    ]
                )
            finally:
                if old_out is None:
                    os.environ.pop("GITHUB_OUTPUT", None)
                else:
                    os.environ["GITHUB_OUTPUT"] = old_out

            self.assertEqual(rc, 0)
            self.assertTrue(cache_file.is_file())

            # Remove base_site to prove capture loads candidates from cache rather than re-scanning disk
            shutil.rmtree(base_site)
            cap_args = cap.build_parser().parse_args(
                [
                    "capture",
                    "--pr-site",
                    str(pr_site),
                    "--base-site",
                    str(base_site),
                    "--candidates-cache",
                    str(cache_file),
                ]
            )
            all_cands, pool, deleted, has_style, _ = cap.collect_candidates(cap_args)
            self.assertEqual([c.url for c in all_cands], ["/routines/shim_sham/"])
            self.assertEqual([c.url for c in pool], ["/routines/shim_sham/"])
            self.assertEqual(deleted, [])
            self.assertFalse(has_style)

            # Corrupt cache and confirm graceful fallback to scanning disk
            cache_file.write_text("{not valid json", encoding="utf-8")
            all_cands_fb, _, _, _, _ = cap.collect_candidates(cap_args)
            self.assertEqual([c.url for c in all_cands_fb], ["/routines/shim_sham/"])


class TestPublishScreenshotsLogic(unittest.TestCase):
    def test_comment_markdown_and_artifact_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            art = Path(tmp)
            img_dir = art / "images"
            img_dir.mkdir()

            for name in (
                "01_routines__shim_sham_before.webp",
                "01_routines__shim_sham_after.webp",
                "01_routines__shim_sham_diff.webp",
                "01_routines__shim_sham_mobile_before.webp",
                "01_routines__shim_sham_mobile_after.webp",
                "01_routines__shim_sham_mobile_diff.webp",
                "02_clips__new_clip_after.webp",
            ):
                Image.new("RGB", (80, 60), (100, 150, 200)).save(img_dir / name, format="WEBP")

            manifest = {
                "schema_version": 1,
                "pr_number": 42,
                "head_sha": "abcdef1234567890",
                "base_commit": "9876543210fedcba",
                "base_ref": "gh-pages",
                "has_style_or_layout_changes": True,
                "total_candidate_pages": 120,
                "max_pages": 8,
                "is_sampled": True,
                "skipped_zero_visual_diff": 2,
                "deleted_urls": ["/clips/obsolete/"],
                "pages": [
                    {
                        "url": "/routines/shim_sham/",
                        "title": "The Shim Sham",
                        "status": "modified",
                        "tier": 1,
                        "archetype": "post",
                        "diff_pct": 2.35,
                        "desktop": {
                            "before": "01_routines__shim_sham_before.webp",
                            "after": "01_routines__shim_sham_after.webp",
                            "diff": "01_routines__shim_sham_diff.webp",
                            "diff_pct": 2.35,
                        },
                        "mobile": {
                            "before": "01_routines__shim_sham_mobile_before.webp",
                            "after": "01_routines__shim_sham_mobile_after.webp",
                            "diff": "01_routines__shim_sham_mobile_diff.webp",
                            "diff_pct": 1.80,
                        },
                    },
                    {
                        "url": "/clips/new_clip/",
                        "title": "New Clip",
                        "status": "added",
                        "tier": 1,
                        "archetype": "clip",
                        "diff_pct": None,
                        "desktop": {
                            "after": "02_clips__new_clip_after.webp",
                        },
                    },
                ],
            }
            (art / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            validated_manifest, verified_imgs = pub.validate_artifact_contents(art)
            self.assertEqual(len(verified_imgs), 7)

            md = pub.build_comment_markdown(
                validated_manifest,
                repo="lindycollection/www.lindycollection.com",
                branch_name="pr-screenshots",
                pr_number=42,
                head_sha="abcdef1234567890",
            )
            self.assertIn(pub.COMMENT_MARKER, md)
            self.assertIn("pr-42/abcdef12/01_routines__shim_sham_after.webp", md)
            self.assertIn("Mobile Preview (390×844)", md)
            self.assertIn("Global layout/style change detected", md)
            self.assertIn("`/clips/obsolete/`", md)

            # Reject path traversal in manifest image names
            manifest["pages"][0]["desktop"]["after"] = "../evil.webp"
            (art / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(ValueError):
                pub.validate_artifact_contents(art)

    def test_squashed_orphan_branch_single_commit_and_pruning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bare_remote = root / "remote.git"
            subprocess.run(["git", "init", "--bare", "-q", str(bare_remote)], check=True)

            sample_img = root / "sample.webp"
            Image.new("RGB", (40, 40), (10, 20, 30)).save(sample_img, format="WEBP")

            # Patch remote URL helper indirectly via local git config URL rewrite (`insteadOf`)
            git_global_cfg = root / "gitconfig"
            git_global_cfg.write_text(
                f'[url "file://{bare_remote}"]\n'
                f'\tinsteadOf = https://x-access-token:test-token@github.com/test/repo.git\n',
                encoding="utf-8",
            )
            old_git_cfg = os.environ.get("GIT_CONFIG_GLOBAL")
            os.environ["GIT_CONFIG_GLOBAL"] = str(git_global_cfg)
            try:
                # 1. Publish PR #10
                pub.sync_orphan_screenshots_branch(
                    repo="test/repo",
                    token="test-token",
                    branch_name="pr-screenshots",
                    pr_number=10,
                    head_sha="11111111aaaa",
                    verified_images={"01_home_after.webp": sample_img},
                )
                # 2. Publish PR #11 -> PR #10 must still exist AND commit count must remain 1!
                pub.sync_orphan_screenshots_branch(
                    repo="test/repo",
                    token="test-token",
                    branch_name="pr-screenshots",
                    pr_number=11,
                    head_sha="22222222bbbb",
                    verified_images={"01_about_after.webp": sample_img},
                )
                # 3. Push new commit on PR #10 -> replaces old sha folder under pr-10
                pub.sync_orphan_screenshots_branch(
                    repo="test/repo",
                    token="test-token",
                    branch_name="pr-screenshots",
                    pr_number=10,
                    head_sha="33333333cccc",
                    verified_images={"01_home_after.webp": sample_img},
                )

                rev_count = subprocess.run(
                    ["git", "--git-dir", str(bare_remote), "rev-list", "--count", "refs/heads/pr-screenshots"],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
                self.assertEqual(rev_count, "1")

                files_in_tree = subprocess.run(
                    ["git", "--git-dir", str(bare_remote), "ls-tree", "-r", "--name-only", "refs/heads/pr-screenshots"],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.splitlines()
                self.assertIn("pr-10/33333333/01_home_after.webp", files_in_tree)
                self.assertNotIn("pr-10/11111111/01_home_after.webp", files_in_tree)
                self.assertIn("pr-11/22222222/01_about_after.webp", files_in_tree)

                # 4. Close PR #11 via cleanup_pr_screenshots.py CLI with PIL explicitly blocked!
                env = os.environ.copy()
                env["GIT_CONFIG_GLOBAL"] = str(git_global_cfg)
                env["GITHUB_REPOSITORY"] = "test/repo"
                env["GITHUB_TOKEN"] = "test-token"
                cleanup_code = (
                    "import sys; sys.modules['PIL'] = None; sys.modules['PIL.Image'] = None; "
                    f"sys.path.insert(0, {str(SCRIPTS_DIR)!r}); "
                    "import cleanup_pr_screenshots; "
                    "raise SystemExit(cleanup_pr_screenshots.main(['--pr-number', '11', '--branch', 'pr-screenshots', '--retention-days', '0']))"
                )
                subprocess.run([sys.executable, "-c", cleanup_code], env=env, check=True)

                files_after_close = subprocess.run(
                    ["git", "--git-dir", str(bare_remote), "ls-tree", "-r", "--name-only", "refs/heads/pr-screenshots"],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.splitlines()
                self.assertIn("pr-10/33333333/01_home_after.webp", files_after_close)
                self.assertNotIn("pr-11/22222222/01_about_after.webp", files_after_close)
            finally:
                if old_git_cfg is None:
                    os.environ.pop("GIT_CONFIG_GLOBAL", None)
                else:
                    os.environ["GIT_CONFIG_GLOBAL"] = old_git_cfg

    def test_base_site_artifact_selection_and_no_pillow_imports(self):
        # Verify cleanup_pr_screenshots runs with zero third-party packages, and detect works without Pillow
        no_third_party_cleanup = (
            "import sys\n"
            "for m in ('PIL', 'PIL.Image', 'requests', 'bs4', 'frontmatter', 'github'):\n"
            "    sys.modules[m] = None\n"
            f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
            "import pr_screenshots, cleanup_pr_screenshots\n"
        )
        subprocess.run([sys.executable, "-c", no_third_party_cleanup], check=True)

        no_pil_detect = (
            "import sys; sys.modules['PIL'] = None; sys.modules['PIL.Image'] = None; "
            f"sys.path.insert(0, {str(SCRIPTS_DIR)!r}); "
            "import download_base_site, capture_pr_screenshots"
        )
        subprocess.run([sys.executable, "-c", no_pil_detect], check=True)

        run_events = {
            101: "pull_request",
            102: "push",
            103: "schedule",
        }
        artifacts = [
            # Fork PR artifact claiming branch gh-pages -> must be rejected
            {
                "id": 1,
                "name": "gh-pages-site-build",
                "expired": False,
                "workflow_run": {
                    "id": 100,
                    "repository_id": 500,
                    "head_repository_id": 999,
                    "head_branch": "gh-pages",
                    "head_sha": "target_sha",
                },
            },
            # In-repo pull_request artifact -> must be rejected
            {
                "id": 2,
                "name": "gh-pages-site-build",
                "expired": False,
                "workflow_run": {
                    "id": 101,
                    "repository_id": 500,
                    "head_repository_id": 500,
                    "head_branch": "gh-pages",
                    "head_sha": "target_sha",
                },
            },
            # Newer schedule run on gh-pages
            {
                "id": 3,
                "name": "gh-pages-site-build",
                "expired": False,
                "workflow_run": {
                    "id": 103,
                    "repository_id": 500,
                    "head_repository_id": 500,
                    "head_branch": "gh-pages",
                    "head_sha": "newer_sha",
                },
            },
            # Exact preferred_sha match on gh-pages push
            {
                "id": 4,
                "name": "gh-pages-site-build",
                "expired": False,
                "workflow_run": {
                    "id": 102,
                    "repository_id": 500,
                    "head_repository_id": 500,
                    "head_branch": "gh-pages",
                    "head_sha": "target_sha",
                },
            },
        ]

        exact = dbs.select_base_site_artifact(
            artifacts,
            base_ref="gh-pages",
            preferred_sha="target_sha",
            run_event_lookup=lambda rid: run_events.get(rid, "push"),
        )
        self.assertIsNotNone(exact)
        self.assertEqual(exact["id"], 4)

        fallback_latest = dbs.select_base_site_artifact(
            artifacts,
            base_ref="gh-pages",
            preferred_sha="nonexistent_sha",
            run_event_lookup=lambda rid: run_events.get(rid, "push"),
        )
        self.assertIsNotNone(fallback_latest)
        self.assertEqual(fallback_latest["id"], 3)


if __name__ == "__main__":
    unittest.main()
