#!/usr/bin/env python3
"""
download_base_site.py

Downloads the saved `gh-pages` `_site` build artifact (`gh-pages-site-build`) from GitHub
Actions using `requests` so PR jobs can compare against the pre-built base site instead
of checking out and rebuilding `gh-pages`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

import requests

from pr_screenshots import extract_zip_safely, write_github_output, write_step_summary


def select_base_site_artifact(
    artifacts: Iterable[Dict[str, Any]],
    base_ref: str,
    preferred_sha: str,
    run_event_lookup: Callable[[Any], str],
) -> Optional[Dict[str, Any]]:
    """
    Choose the best non-expired base branch `_site` artifact:
    - Rejects expired artifacts, mismatched branches, fork runs, and `pull_request` runs.
    - Prefers an exact `head_sha == preferred_sha` match; otherwise returns the newest match.
    """
    valid_matches: List[Dict[str, Any]] = []
    for art in artifacts:
        if art.get("expired"):
            continue
        wf_run = art.get("workflow_run") or {}
        if wf_run.get("head_branch") != base_ref:
            continue
        repo_id, head_repo_id = wf_run.get("repository_id"), wf_run.get("head_repository_id")
        if repo_id is not None and head_repo_id is not None and repo_id != head_repo_id:
            continue
        run_id = wf_run.get("id")
        if not run_id or run_event_lookup(run_id) in ("pull_request", "pull_request_target"):
            continue

        valid_matches.append(art)
        if preferred_sha and wf_run.get("head_sha") == preferred_sha:
            return art

    return valid_matches[0] if valid_matches else None


def download_base_site(
    repo: str,
    token: str,
    dest_dir: Path,
    base_ref: str = "gh-pages",
    preferred_sha: str = "",
    artifact_names: Sequence[str] = ("gh-pages-site-build", "site-build"),
) -> Optional[str]:
    """Find and extract the saved base `_site` artifact, returning its `head_sha` or `None`."""
    session = requests.Session()
    session.headers.update(
        {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
    )

    run_events: Dict[Any, str] = {}

    def lookup_event(run_id: Any) -> str:
        if run_id not in run_events:
            r = session.get(f"https://api.github.com/repos/{repo}/actions/runs/{run_id}", timeout=30)
            r.raise_for_status()
            run_events[run_id] = str(r.json().get("event") or "")
        return run_events[run_id]

    chosen: Optional[Dict[str, Any]] = None
    for name in artifact_names:
        resp = session.get(
            f"https://api.github.com/repos/{repo}/actions/artifacts",
            params={"name": name, "per_page": 30},
            timeout=30,
        )
        resp.raise_for_status()
        chosen = select_base_site_artifact(
            resp.json().get("artifacts") or [], base_ref, preferred_sha, lookup_event
        )
        if chosen is not None:
            break

    if chosen is None:
        return None

    resolved_sha = str((chosen.get("workflow_run") or {}).get("head_sha") or preferred_sha)
    print(f"[INFO] Downloading '{chosen['name']}' (id={chosen['id']}, sha={resolved_sha[:8]})...")

    zip_resp = session.get(
        f"https://api.github.com/repos/{repo}/actions/artifacts/{chosen['id']}/zip", timeout=180
    )
    zip_resp.raise_for_status()

    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    extract_zip_safely(zip_resp.content, dest_dir, max_files=50000, max_bytes=2 * 1024 * 1024 * 1024)
    return resolved_sha


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Download saved gh-pages _site build artifact.")
    parser.add_argument("--dest-dir", type=Path, required=True, help="Directory to extract base _site into.")
    parser.add_argument("--base-ref", default="gh-pages", help="Base branch name.")
    parser.add_argument("--preferred-sha", default="", help="Preferred base commit SHA.")
    args = parser.parse_args(argv)

    repo = os.environ.get("GITHUB_REPOSITORY", "lindycollection/www.lindycollection.com")
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("GITHUB_TOKEN environment variable is required.")

    resolved_sha = download_base_site(repo, token, args.dest_dir, args.base_ref, args.preferred_sha)
    if resolved_sha is None:
        print(f"[WARN] No saved `{args.base_ref}` site build artifact (`gh-pages-site-build`) found yet.")
        write_github_output("found", "false")
        write_github_output("base_commit", "")
        write_step_summary(
            f"## 📸 PR Visual Build Preview\n\n"
            f"ℹ️ Skipping screenshot comparison: no saved `{args.base_ref}` site build artifact "
            f"(`gh-pages-site-build`) is available yet.\n"
        )
        return 0

    write_github_output("found", "true")
    write_github_output("base_commit", resolved_sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
