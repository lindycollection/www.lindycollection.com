#!/usr/bin/env python3
"""Validate that Jekyll Markdown content uses {% link ... %} for internal page links."""

from __future__ import annotations

from pathlib import Path
import re
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]

EXCLUDED_DIRS = frozenset({
    ".git",
    ".github",
    ".agents",
    "node_modules",
    "vendor",
    "scripts",
    "_site",
    ".jekyll-cache",
    "docs",
})
EXCLUDED_FILES = frozenset({"README.md", "AGENTS.md"})

COLLECTIONS = frozenset({
    "aerials",
    "clips",
    "events",
    "historical_clips",
    "historical_figures",
    "jazz",
    "routines",
})

SPECIAL_PAGE_MAP = {
    "/": "index.md",
    "/about": "about.md",
    "/contact": "contact.md",
    "/contributing": "CONTRIBUTING.md",
    "/code_of_conduct": "CODE_OF_CONDUCT.md",
    "/suggest-changes": "suggest-changes.html",
    "/suggest-new-clip": "suggest-new-clip.html",
    "/routines": "routines.md",
    "/historical_clips": "historical_clips.md",
    "/historical_figures": "historical_figures.md",
    "/solo_jazz": "solo_jazz.md",
    "/aerials": "aerials.md",
    "/events": "events.md",
}

FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---\r?\n?", re.DOTALL)
MASK_RE = re.compile(r"<!--.*?-->|```.*?```|`[^`\n]+`", re.DOTALL)
MARKDOWN_LINK_RE = re.compile(r"\]\(([^)\n]+)\)")
LIQUID_LINK_TAG_RE = re.compile(r"\{%-?\s*link\s+([^\s%]+)\s*-?%\}")
SITE_DOMAIN_RE = re.compile(r"^https?://(?:www\.)?lindycollection\.com(?:/(.*))?$", re.IGNORECASE)


def _suggest_link_tag(rel_url: str, root_dir: Path) -> str:
    clean_path = rel_url.split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/"
    if clean_path in SPECIAL_PAGE_MAP and (root_dir / SPECIAL_PAGE_MAP[clean_path]).is_file():
        return f"{{% link {SPECIAL_PAGE_MAP[clean_path]} %}}"
    parts = [p for p in clean_path.strip("/").split("/") if p]
    if len(parts) == 2 and parts[0] in COLLECTIONS:
        candidate = f"_{parts[0]}/{parts[1]}.md"
        if (root_dir / candidate).is_file():
            return f"{{% link {candidate} %}}"
        return f"{{% link {candidate} %}} (verify target file exists)"
    return "{% link _<collection>/<page>.md %}"


def check_markdown_links(root_dir: Path = REPO_ROOT) -> list[str]:
    """Return human-readable violation strings for raw internal links or missing {% link %} targets."""
    violations: list[str] = []

    for md_path in sorted(root_dir.rglob("*.md")):
        rel_parts = md_path.relative_to(root_dir).parts
        if any(part in EXCLUDED_DIRS for part in rel_parts) or md_path.name in EXCLUDED_FILES:
            continue

        rel_display = md_path.relative_to(root_dir).as_posix()
        raw_text = md_path.read_text(encoding="utf-8")
        fm_match = FRONTMATTER_RE.match(raw_text)
        body_offset_lines = raw_text[: fm_match.end()].count("\n") if fm_match else 0
        body = raw_text[fm_match.end() :] if fm_match else raw_text

        # Preserve line numbers when masking comments and code spans/blocks
        masked_body = MASK_RE.sub(lambda m: "\n" * m.group(0).count("\n"), body)

        for line_idx, line in enumerate(masked_body.splitlines(), start=body_offset_lines + 1):
            for tag_match in LIQUID_LINK_TAG_RE.finditer(line):
                target_rel = tag_match.group(1).strip()
                if not (root_dir / target_rel).is_file():
                    violations.append(
                        f"{rel_display}:{line_idx}: broken '{{% link {target_rel} %}}' — target file does not exist."
                    )

            for link_match in MARKDOWN_LINK_RE.finditer(line):
                raw_target = link_match.group(1).strip()
                if not raw_target or raw_target.startswith(("{%", "{{", "#", "mailto:")):
                    continue
                url_token = raw_target.split()[0]

                domain_match = SITE_DOMAIN_RE.match(url_token)
                if domain_match:
                    rel_url = "/" + (domain_match.group(1) or "")
                    suggestion = _suggest_link_tag(rel_url, root_dir)
                    violations.append(
                        f"{rel_display}:{line_idx}: hardcoded site URL '{url_token}'; use '{suggestion}' instead."
                    )
                elif url_token.startswith("/") and not url_token.startswith(("//", "/assets/")):
                    suggestion = _suggest_link_tag(url_token, root_dir)
                    violations.append(
                        f"{rel_display}:{line_idx}: raw internal path '{url_token}'; use '{suggestion}' instead."
                    )

    return violations


class TestMarkdownLinks(unittest.TestCase):
    def test_repository_markdown_uses_jekyll_link_tags(self):
        violations = check_markdown_links(REPO_ROOT)
        self.assertEqual(
            violations,
            [],
            "Internal Markdown links must use Jekyll '{% link ... %}' tags:\n  " + "\n  ".join(violations),
        )

    def test_detector_flags_raw_paths_domain_urls_and_missing_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_routines").mkdir()
            (root / "_routines" / "tranky_doo.md").write_text("---\nlayout: post\ntitle: Tranky Doo\n---\nOk\n")
            (root / "_routines" / "sample.md").write_text(
                "---\nlayout: post\ntitle: Sample\n---\n"
                "Valid: [Tranky Doo]({% link _routines/tranky_doo.md %})\n"
                "Raw path: [Tranky Doo](/routines/tranky_doo/)\n"
                "Full domain: [Tranky Doo](https://www.lindycollection.com/routines/tranky_doo/)\n"
                "Broken tag: [Missing]({% link _routines/does_not_exist.md %})\n"
                "<!-- Ignored comment: [Old](/routines/tranky_doo/) -->\n"
                "`Ignored code: [Old](/routines/tranky_doo/)`\n",
                encoding="utf-8",
            )
            violations = check_markdown_links(root)
            self.assertEqual(len(violations), 3)
            self.assertIn("raw internal path '/routines/tranky_doo/'", violations[0])
            self.assertIn("{% link _routines/tranky_doo.md %}", violations[0])
            self.assertIn("hardcoded site URL", violations[1])
            self.assertIn("broken '{% link _routines/does_not_exist.md %}'", violations[2])


if __name__ == "__main__":
    unittest.main()
