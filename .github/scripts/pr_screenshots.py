#!/usr/bin/env python3
"""
pr_screenshots.py

Shared standard-library-only utilities for PR screenshot workflows:
- Safe ZIP artifact extraction
- Squashed single-commit orphan branch (`pr-screenshots`) synchronization and retention pruning
- Sticky PR comment Markdown generation and GitHub Actions step output/summary helpers

Kept free of third-party dependencies so lightweight jobs (such as `cleanup_pr_screenshots.py`
on PR close) run directly on system Python without installing packages.
"""

from __future__ import annotations

import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

COMMENT_MARKER = "<!-- lindycollection-pr-screenshots -->"
SAFE_FILENAME_RE = re.compile(r"^[a-zA-Z0-9._-]+\.(?:webp|png)$")
SAFE_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def extract_zip_safely(
    zip_bytes: bytes,
    dest_dir: Path,
    max_files: int = 80,
    max_bytes: int = 50 * 1024 * 1024,
) -> None:
    """Safely extract `zip_bytes` into `dest_dir`, rejecting symlinks, path traversal, and zip bombs."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ValueError(f"Artifact contains too many files ({len(infos)} > {max_files}).")

        total_uncompressed = 0
        for info in infos:
            total_uncompressed += info.file_size
            if total_uncompressed > max_bytes:
                raise ValueError(f"Artifact exceeds maximum allowed uncompressed size ({max_bytes} bytes).")

            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Refusing symlink inside artifact: {info.filename}")

            member_rel = Path(info.filename)
            if member_rel.is_absolute() or ".." in member_rel.parts:
                raise ValueError(f"Unsafe path inside artifact: {info.filename}")

            target_path = (dest_resolved / member_rel).resolve()
            target_path.relative_to(dest_resolved)

            if info.is_dir():
                target_path.mkdir(parents=True, exist_ok=True)
            else:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def parse_iso_utc(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _run_git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def _prune_expired_pr_dirs(work_path: Path, now_utc: datetime, retention_days: int) -> bool:
    """Remove PR screenshot folders closed past `retention_days` or inactive past 3x retention."""
    changed = False
    closed_cutoff = now_utc - timedelta(days=max(0, retention_days))
    stale_cutoff = now_utc - timedelta(days=max(90, retention_days * 3))

    for child in list(work_path.iterdir()):
        if not child.is_dir() or not re.match(r"^pr-\d+$", child.name):
            continue
        meta_path = child / "meta.json"
        if not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

        closed_dt = parse_iso_utc(meta.get("closed_at"))
        updated_dt = parse_iso_utc(meta.get("updated_at"))
        if (closed_dt and closed_dt <= closed_cutoff) or (updated_dt and updated_dt <= stale_cutoff):
            print(f"[INFO] Pruning expired screenshot folder {child.name}.")
            shutil.rmtree(child)
            changed = True
    return changed


def sync_orphan_screenshots_branch(
    repo: str,
    token: str,
    branch_name: str,
    pr_number: int,
    head_sha: str = "",
    verified_images: Optional[Dict[str, Path]] = None,
    mark_closed: bool = False,
    retention_days: int = 30,
) -> None:
    """
    Fetch `origin/<branch_name>` (if present), update `pr-<pr_number>/`, prune expired
    PR folders, and force-push a single squashed orphan commit so `.git` never bloats.
    """
    images_map = verified_images or {}
    remote_url = f"https://x-access-token:{token}@github.com/{repo}.git"
    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    sha8 = (head_sha or "latest")[:8]

    for attempt in range(1, 4):
        with tempfile.TemporaryDirectory(prefix="pr-screenshots-git-") as tmpdir:
            work_path = Path(tmpdir)
            _run_git(work_path, "init", "-q")
            _run_git(work_path, "remote", "add", "origin", remote_url)

            fetched = _run_git(
                work_path, "fetch", "--depth=1", "origin", f"refs/heads/{branch_name}", check=False
            )
            if fetched.returncode == 0:
                _run_git(work_path, "checkout", "-q", "FETCH_HEAD")
                shutil.rmtree(work_path / ".git")
                _run_git(work_path, "init", "-q")
                _run_git(work_path, "remote", "add", "origin", remote_url)
            elif mark_closed and not images_map:
                return

            changed_tree = False
            pr_dir = work_path / f"pr-{pr_number}"

            if mark_closed:
                if pr_dir.is_dir():
                    if retention_days <= 0:
                        shutil.rmtree(pr_dir)
                    else:
                        meta_file = pr_dir / "meta.json"
                        meta = (
                            json.loads(meta_file.read_text(encoding="utf-8"))
                            if meta_file.is_file()
                            else {}
                        )
                        meta.update({"pr_number": pr_number, "closed_at": now_iso})
                        meta_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
                    changed_tree = True
            elif images_map:
                if pr_dir.exists():
                    shutil.rmtree(pr_dir)
                sha_dir = pr_dir / sha8
                sha_dir.mkdir(parents=True, exist_ok=True)
                for fname, src_path in images_map.items():
                    shutil.copy2(src_path, sha_dir / fname)
                meta = {
                    "pr_number": pr_number,
                    "head_sha": head_sha,
                    "updated_at": now_iso,
                    "closed_at": None,
                }
                (pr_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
                changed_tree = True
            elif pr_dir.exists():
                shutil.rmtree(pr_dir)
                changed_tree = True

            if _prune_expired_pr_dirs(work_path, now_utc, retention_days):
                changed_tree = True

            if not changed_tree:
                print("[INFO] No changes needed on screenshots branch.")
                return

            readme_file = work_path / "README.md"
            if not readme_file.exists():
                readme_file.write_text(
                    "# PR Visual Build Screenshots\n\n"
                    "Single-commit orphan branch hosting transient PR preview screenshots.\n",
                    encoding="utf-8",
                )

            _run_git(work_path, "checkout", "-q", "--orphan", branch_name)
            _run_git(work_path, "config", "user.name", "github-actions[bot]")
            _run_git(
                work_path,
                "config",
                "user.email",
                "41898282+github-actions[bot]@users.noreply.github.com",
            )
            _run_git(work_path, "add", "-A")
            msg = (
                f"Mark PR #{pr_number} screenshots closed"
                if mark_closed
                else f"Update visual preview screenshots for PR #{pr_number} ({sha8})"
            )
            _run_git(work_path, "commit", "-q", "-m", msg)

            pushed = _run_git(
                work_path, "push", "--force", "origin", f"HEAD:refs/heads/{branch_name}", check=False
            )
            if pushed.returncode == 0:
                print(f"[INFO] Published squashed '{branch_name}' branch successfully.")
                return

            print(f"[WARN] Push attempt {attempt} failed: {pushed.stderr.strip()}", file=sys.stderr)
            time.sleep(2 * attempt)

    raise RuntimeError(f"Failed to push '{branch_name}' after 3 attempts.")


def sanitize_inline_text(value: Any, max_len: int = 140) -> str:
    s = re.sub(r"[\r\n\t]+", " ", str(value or "")).strip()
    return html.escape(s[: max_len - 1] + "…" if len(s) > max_len else s, quote=True)


def sanitize_code_span(value: Any, max_len: int = 120) -> str:
    s = re.sub(r"[\r\n\t`|<>\[\]]+", "", str(value or "")).strip()
    s = s[: max_len - 1] + "…" if len(s) > max_len else s
    return s or "/"


def build_comment_markdown(
    manifest: Dict[str, Any],
    repo: str,
    branch_name: str,
    pr_number: int,
    head_sha: str,
) -> str:
    """Format the sticky PR visual preview comment body."""
    sha8 = (head_sha or manifest.get("head_sha") or "unknown")[:8]
    base_ref = sanitize_code_span(manifest.get("base_ref") or "gh-pages", max_len=40)
    base_sha8 = sanitize_code_span((manifest.get("base_commit") or "")[:8], max_len=12)
    pages: List[Dict[str, Any]] = manifest.get("pages") or []
    deleted_urls: List[str] = manifest.get("deleted_urls") or []
    skipped_zero = int(manifest.get("skipped_zero_visual_diff") or 0)
    is_sampled = bool(manifest.get("is_sampled"))
    total_candidates = int(manifest.get("total_candidate_pages") or len(pages))

    base_label = f"`{base_ref}` (`{base_sha8}`)" if base_sha8 and base_sha8 != "/" else f"`{base_ref}`"
    lines: List[str] = [
        COMMENT_MARKER,
        "## 📸 PR Visual Build Preview",
        "",
        f"Compared commit `{sha8}` against {base_label}.",
        "",
    ]

    if not pages and not deleted_urls:
        lines.append(f"✅ No visual page changes detected in commit `{sha8}`.")
        if skipped_zero > 0:
            lines.append(f"- ⏭️ Checked **{skipped_zero}** HTML-modified page(s) with `0.00%` visual pixel difference.")
        lines.extend(["", "_Automatically updated by CI._"])
        return "\n".join(lines) + "\n"

    added_count = sum(1 for p in pages if p.get("status") == "added")
    mod_count = len(pages) - added_count
    parts = ([f"{mod_count} modified"] if mod_count else []) + ([f"{added_count} new"] if added_count else [])
    breakdown = f" *({', '.join(parts)})*" if parts else ""

    lines.append(f"- **{len(pages)}** visually changed page(s) captured{breakdown}")
    if skipped_zero > 0:
        lines.append(f"- ⏭️ Skipped **{skipped_zero}** HTML-modified page(s) with `0.00%` visual pixel difference")
    if deleted_urls:
        formatted_del = ", ".join(f"`{sanitize_code_span(u)}`" for u in deleted_urls[:10])
        if len(deleted_urls) > 10:
            formatted_del += f" *(+{len(deleted_urls) - 10} more)*"
        lines.append(f"- 🗑️ **Removed page(s):** {formatted_del}")

    if is_sampled:
        lines.extend(
            [
                "",
                "> [!NOTE]",
                f"> **Global layout/style change detected:** **{total_candidates}** pages changed in the build; "
                f"showing **{len(pages)}** representative pages across site layouts.",
            ]
        )

    lines.extend(["", "---", ""])
    raw_base_url = f"https://raw.githubusercontent.com/{repo}/{branch_name}/pr-{pr_number}/{sha8}"

    def img_cell(fname: str, alt: str, width: int) -> str:
        url = f"{raw_base_url}/{urllib.parse.quote(fname)}"
        return f'<a href="{url}" target="_blank" rel="noopener"><img src="{url}" alt="{alt}" width="{width}"></a>'

    for idx, page in enumerate(pages, start=1):
        url_code = sanitize_code_span(page.get("url") or "/")
        title_safe = sanitize_inline_text(page.get("title") or url_code)
        status = page.get("status") or "modified"
        diff_pct = page.get("diff_pct")
        desktop = page.get("desktop") or {}
        mobile = page.get("mobile")

        badge = (
            "New Page"
            if status == "added"
            else (f"Modified · {float(diff_pct):.2f}% diff" if diff_pct is not None else "Modified")
        )

        block: List[str] = []
        if status == "added":
            block.append(img_cell(str(desktop.get("after") or ""), f"Preview of {url_code}", 520))
        else:
            d_pct = float(desktop.get("diff_pct", diff_pct or 0.0))
            block.extend(
                [
                    f"| Base (`{base_ref}`) | PR Preview (`{sha8}`) | Visual Diff (`{d_pct:.2f}%`) |",
                    "| :---: | :---: | :---: |",
                    f"| {img_cell(str(desktop.get('before') or ''), 'Base screenshot', 280)} "
                    f"| {img_cell(str(desktop.get('after') or ''), 'PR preview screenshot', 280)} "
                    f"| {img_cell(str(desktop.get('diff') or ''), 'Visual diff highlight', 280)} |",
                ]
            )

        if isinstance(mobile, dict) and mobile.get("after"):
            block.extend(["", "<details>", "<summary>📱 Mobile Preview (390×844)</summary>", ""])
            if status == "added":
                block.append(img_cell(str(mobile["after"]), f"Mobile preview of {url_code}", 260))
            else:
                m_pct = float(mobile.get("diff_pct") or 0.0)
                block.extend(
                    [
                        f"| Base (`{base_ref}`) | PR (`{sha8}`) | Diff (`{m_pct:.2f}%`) |",
                        "| :---: | :---: | :---: |",
                        f"| {img_cell(str(mobile.get('before') or ''), 'Mobile base', 220)} "
                        f"| {img_cell(str(mobile.get('after') or ''), 'Mobile PR', 220)} "
                        f"| {img_cell(str(mobile.get('diff') or ''), 'Mobile diff', 220)} |",
                    ]
                )
            block.extend(["", "</details>"])

        if idx <= 3:
            lines.extend([f"### {idx}. `{url_code}` — {title_safe} *({badge})*", "", *block, ""])
        else:
            lines.extend(
                [
                    "<details>",
                    f"<summary><strong>{idx}. <code>{html.escape(url_code)}</code> — {title_safe}</strong> <em>({badge})</em></summary>",
                    "",
                    *block,
                    "",
                    "</details>",
                    "",
                ]
            )

    lines.append("_Click any screenshot to view full resolution. Automatically updated by CI._")
    return "\n".join(lines) + "\n"


def write_github_output(name: str, value: str) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def write_step_summary(markdown_text: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(markdown_text + "\n")
