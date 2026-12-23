#!/usr/bin/env python3
"""
Guardrail tests ensuring all repository Liquid templates remain strictly compatible
with GitHub Pages (`github-pages v232` -> Jekyll 3.10.0 + Liquid 4.0.4).
"""

import re
import unittest
from pathlib import Path


import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]

WHERE_EXP_RE = re.compile(
    r"""\|\s*where_exp\s*:\s*(['"])[^'"]+\1\s*,\s*(['"])(.*?)\2""",
    re.DOTALL,
)
JEKYLL4_FILTER_RE = re.compile(r"""\|\s*(find_exp|find)\s*:""")
DEFAULT_EMPTY_JSONIFY_RE = re.compile(r"""default\s*:\s*empty\s*\|\s*jsonify""")
LIQUID_TAG_RE = re.compile(r"""\{%-?\s*(if|elsif|unless)\b(.*?)-?%\}""", re.DOTALL)
STRING_LITERAL_RE = re.compile(r"""'[^']*'|"[^"]*""""")


def iter_liquid_template_files(root: Path):
    cfg_path = root / "_config.yml"
    excluded: set[str] = set()
    if cfg_path.is_file():
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        for item in cfg.get("exclude") or []:
            excluded.add(str(item).strip().strip("/"))

    for sub in ("_layouts", "_includes"):
        d = root / sub
        if d.is_dir():
            yield from sorted(d.rglob("*.html"))
    for p in sorted(root.glob("*.html")):
        if p.name not in excluded:
            yield p
    for p in sorted(root.glob("*.md")):
        if p.name not in excluded:
            yield p
    for p in sorted(root.glob("*.xml")):
        if p.name not in excluded:
            yield p


def check_liquid_text(text: str, rel_path: str) -> list[str]:
    errors: list[str] = []

    for m in WHERE_EXP_RE.finditer(text):
        expr = m.group(3)
        stripped_expr = STRING_LITERAL_RE.sub('""', expr)
        if re.search(r"\b(and|or)\b", stripped_expr):
            line_no = text.count("\n", 0, m.start()) + 1
            errors.append(
                f"{rel_path}:{line_no}: Jekyll 3.10 `where_exp` does not support `and`/`or` "
                f"in condition `{expr}`; chain multiple `| where_exp:` filters instead."
            )

    for m in JEKYLL4_FILTER_RE.finditer(text):
        line_no = text.count("\n", 0, m.start()) + 1
        errors.append(
            f"{rel_path}:{line_no}: Filter `{m.group(1)}` requires Jekyll 4+ and fails on GitHub Pages (Jekyll 3.10)."
        )

    for m in DEFAULT_EMPTY_JSONIFY_RE.finditer(text):
        line_no = text.count("\n", 0, m.start()) + 1
        errors.append(
            f"{rel_path}:{line_no}: Avoid `default: empty | jsonify` in Jekyll 3.10; use an explicit `if`/`else` fallback."
        )

    for m in LIQUID_TAG_RE.finditer(text):
        cond_raw = m.group(2)
        cond_no_strings = STRING_LITERAL_RE.sub('""', cond_raw)
        if "(" in cond_no_strings or ")" in cond_no_strings:
            line_no = text.count("\n", 0, m.start()) + 1
            errors.append(
                f"{rel_path}:{line_no}: Grouping parentheses in `{{% {m.group(1)} %}}` are not supported in Liquid 4.0."
            )

    return errors


class TestGitHubPagesLiquidCompatibility(unittest.TestCase):
    def test_all_repository_templates_are_jekyll_3_10_compatible(self):
        all_errors: list[str] = []
        for path in iter_liquid_template_files(REPO_ROOT):
            rel = path.relative_to(REPO_ROOT).as_posix()
            text = path.read_text(encoding="utf-8", errors="replace")
            all_errors.extend(check_liquid_text(text, rel))
        self.assertEqual(all_errors, [], "GitHub Pages Liquid compatibility errors:\n" + "\n".join(all_errors))

    def test_detector_catches_known_jekyll4_incompatibilities(self):
        sample = (
            '{% assign x = site.documents | where_exp: "doc", "doc.crossref and doc.crossref_id" %}\n'
            '{% if (a == 1 or b == 2) and c %}{% endif %}\n'
            '{{ site.items | find: "slug", "foo" }}\n'
            '{{ site.data.routines | default: empty | jsonify }}\n'
        )
        errs = check_liquid_text(sample, "_layouts/post.html")
        self.assertEqual(len(errs), 4)


if __name__ == "__main__":
    unittest.main()
