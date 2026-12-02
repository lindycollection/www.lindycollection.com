#!/usr/bin/env python3
"""Unit tests for parse_submission.py target page resolution and clip association."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

import yaml

SCRIPTS_DIR = Path(__file__).resolve().parent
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


if __name__ == "__main__":
    unittest.main()
