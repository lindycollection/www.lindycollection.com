#!/usr/bin/env python3
"""Unit tests for internal link auto-conversion in parse_submission.py."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

GH_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(GH_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(GH_SCRIPTS_DIR))

import parse_submission as ps  # noqa: E402


class TestSubmissionLinkConversion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for folder in ("_routines", "_historical_figures", "_jazz"):
            (self.root / folder).mkdir()
        (self.root / "index.md").write_text("---\nlayout: default\n---\n", encoding="utf-8")
        (self.root / "about.md").write_text("---\nlayout: page\ntitle: About\n---\n", encoding="utf-8")
        (self.root / "solo_jazz.md").write_text("---\nlayout: category_home\ncollection: jazz\n---\n", encoding="utf-8")
        (self.root / "CODE_OF_CONDUCT.md").write_text(
            "---\nlayout: page\npermalink: /code_of_conduct/\n---\n",
            encoding="utf-8",
        )
        (self.root / "suggest-changes.html").write_text("---\nlayout: page\n---\n", encoding="utf-8")
        (self.root / "_routines" / "tranky_doo.md").write_text(
            "---\nlayout: post\ntitle: The Tranky Doo\n---\nInitial body.\n",
            encoding="utf-8",
        )
        (self.root / "_historical_figures" / "frankie_manning.md").write_text(
            "---\nlayout: post\ntitle: Frankie Manning\nredirect_from:\n  - /historical_clips/frankie_manning/\n---\n",
            encoding="utf-8",
        )
        (self.root / "_jazz" / "toba_break.md").write_text(
            "---\nlayout: post\ntitle: T.O.B.A. Break\n---\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_converts_relative_and_domain_links_to_jekyll_link_tags(self):
        raw = (
            "Choreographed by [Frankie Manning](/historical_figures/frankie_manning/) "
            "and related to [T.O.B.A.](https://www.lindycollection.com/jazz/toba_break/).\n"
            "See [Solo Jazz](/solo_jazz/), [Code of Conduct](/code_of_conduct/), "
            "[Suggest](/suggest-changes/?page=/about/), and [Section](/routines/tranky_doo/#origins).\n"
            "Redirected path: [Frankie](https://lindycollection.com/historical_clips/frankie_manning/).\n"
            "External stays: [Wikipedia](https://en.wikipedia.org/wiki/Tranky_Doo).\n"
            "Unknown stays for CI check: [Missing](/routines/unknown_routine/).\n"
            "`[CodeSpan](/about/)` and <!-- [Comment](/about/) --> stay untouched."
        )
        converted = ps.convert_internal_markdown_links(raw, repo_dir=str(self.root))

        self.assertIn("[Frankie Manning]({% link _historical_figures/frankie_manning.md %})", converted)
        self.assertIn("[T.O.B.A.]({% link _jazz/toba_break.md %})", converted)
        self.assertIn("[Solo Jazz]({% link solo_jazz.md %})", converted)
        self.assertIn("[Code of Conduct]({% link CODE_OF_CONDUCT.md %})", converted)
        self.assertIn("[Suggest]({% link suggest-changes.html %}?page=/about/)", converted)
        self.assertIn("[Section]({% link _routines/tranky_doo.md %}#origins)", converted)
        self.assertIn("[Frankie]({% link _historical_figures/frankie_manning.md %})", converted)
        self.assertIn("[Wikipedia](https://en.wikipedia.org/wiki/Tranky_Doo)", converted)
        self.assertIn("[Missing](/routines/unknown_routine/)", converted)
        self.assertIn("`[CodeSpan](/about/)`", converted)
        self.assertIn("<!-- [Comment](/about/) -->", converted)

    def test_append_content_to_file_rewrites_internal_links(self):
        target = self.root / "_routines" / "tranky_doo.md"
        ok = ps.append_content_to_file(
            str(target),
            "Created by [Frankie Manning](/historical_figures/frankie_manning/).",
            repo_dir=str(self.root),
        )
        self.assertTrue(ok)
        updated = target.read_text(encoding="utf-8")
        self.assertIn("Created by [Frankie Manning]({% link _historical_figures/frankie_manning.md %}).", updated)


if __name__ == "__main__":
    unittest.main()
