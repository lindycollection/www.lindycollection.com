#!/usr/bin/env python3
"""
publish_pr_screenshots.py

Validates a downloaded `pr-screenshots` artifact directory (`manifest.json` + WebP images),
resolves the authoritative Pull Request via `PyGithub`, publishes images to the squashed
`pr-screenshots` orphan branch, and creates or updates a single sticky PR comment.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pr_screenshots import (
    COMMENT_MARKER,
    SAFE_FILENAME_RE,
    SAFE_SHA_RE,
    build_comment_markdown,
    sync_orphan_screenshots_branch,
    write_step_summary,
)


def validate_artifact_contents(artifact_dir: Path) -> Tuple[Dict[str, Any], Dict[str, Path]]:
    """Validate `manifest.json` and return `(manifest, {filename: verified_image_path})`."""
    manifest_path = artifact_dir / "manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ValueError("Missing or invalid manifest.json in artifact.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("manifest.json root must be an object.")

    images_dir = (artifact_dir / "images").resolve()
    referenced: List[str] = [
        str(vp[key])
        for page in (manifest.get("pages") or [])
        if isinstance(page, dict)
        for vp in (page.get("desktop"), page.get("mobile"))
        if isinstance(vp, dict)
        for key in ("before", "after", "diff")
        if vp.get(key)
    ]

    verified_images: Dict[str, Path] = {}
    if referenced:
        from PIL import Image

        for fname in set(referenced):
            if not SAFE_FILENAME_RE.match(fname):
                raise ValueError(f"Invalid screenshot filename in manifest: {fname!r}")
            img_path = (images_dir / fname).resolve()
            img_path.relative_to(images_dir)
            if not img_path.is_file() or img_path.is_symlink():
                raise ValueError(f"Referenced screenshot file missing: {fname}")
            with Image.open(img_path) as im:
                im.verify()
            verified_images[fname] = img_path

    return manifest, verified_images


def resolve_authoritative_pr(gh_repo, head_sha: str, head_owner: str, head_branch: str, event_data: Dict[str, Any]):
    """Resolve the open Pull Request via `PyGithub` (handling direct `pull_request` and `workflow_run` events)."""
    from github import GithubException

    direct_pr = event_data.get("pull_request") or {}
    candidate_nums = [direct_pr["number"]] if isinstance(direct_pr.get("number"), int) else []
    candidate_nums.extend(
        pr_stub["number"]
        for pr_stub in ((event_data.get("workflow_run") or {}).get("pull_requests") or [])
        if isinstance(pr_stub.get("number"), int)
    )
    for num in candidate_nums:
        try:
            pr = gh_repo.get_pull(num)
            if pr.base.repo.full_name == gh_repo.full_name:
                return pr
        except GithubException:
            continue

    if head_owner and head_branch:
        pulls = list(gh_repo.get_pulls(state="open", head=f"{head_owner}:{head_branch}"))
        for pr in pulls:
            if pr.head.sha == head_sha:
                return pr
        if pulls:
            return pulls[0]

    if head_sha and SAFE_SHA_RE.match(head_sha):
        for pr in gh_repo.get_commit(head_sha).get_pulls():
            if pr.state == "open" and pr.base.repo.full_name == gh_repo.full_name:
                return pr

    return None


def find_existing_comment(pr):
    for comment in pr.get_issue_comments():
        if COMMENT_MARKER in (comment.body or ""):
            return comment
    return None


def run_dry_run(args: argparse.Namespace) -> int:
    manifest, _ = validate_artifact_contents(args.artifact_dir)
    repo_name = os.environ.get("GITHUB_REPOSITORY", "lindycollection/www.lindycollection.com")
    pr_num = int(manifest.get("pr_number") or 1)
    head_sha = str(manifest.get("head_sha") or "00000000")
    md = build_comment_markdown(manifest, repo_name, args.branch, pr_num, head_sha)
    if args.output_markdown:
        args.output_markdown.write_text(md, encoding="utf-8")
    else:
        sys.stdout.write(md)
    return 0


def run_publish(args: argparse.Namespace) -> int:
    from github import Auth, Github

    repo_name = os.environ.get("GITHUB_REPOSITORY", "lindycollection/www.lindycollection.com")
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("GITHUB_TOKEN environment variable is required.")

    head_sha = os.environ.get("WORKFLOW_HEAD_SHA", "")
    head_branch = os.environ.get("WORKFLOW_HEAD_BRANCH", "")
    head_owner = os.environ.get("WORKFLOW_HEAD_OWNER", "")
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    event_data = (
        json.loads(Path(event_path).read_text(encoding="utf-8"))
        if event_path and os.path.isfile(event_path)
        else {}
    )

    manifest, verified_images = validate_artifact_contents(args.artifact_dir)

    gh = Github(auth=Auth.Token(token))
    gh_repo = gh.get_repo(repo_name)
    pr = resolve_authoritative_pr(gh_repo, head_sha, head_owner, head_branch, event_data)
    if pr is None:
        print(f"[WARN] Could not locate an open Pull Request for sha={head_sha}.")
        return 0

    if head_sha and pr.head.sha != head_sha:
        print(f"[INFO] PR #{pr.number} moved to {pr.head.sha[:8]} (run was {head_sha[:8]}); skipping stale update.")
        return 0

    manifest_pr = int(manifest.get("pr_number") or 0)
    if manifest_pr and manifest_pr != pr.number:
        raise ValueError(f"Manifest PR #{manifest_pr} does not match authoritative PR #{pr.number}.")

    manifest_sha = str(manifest.get("head_sha") or "")
    if manifest_sha and head_sha and manifest_sha != head_sha:
        raise ValueError(f"Manifest SHA {manifest_sha} does not match workflow_run SHA {head_sha}.")

    pages = manifest.get("pages") or []
    deleted_urls = manifest.get("deleted_urls") or []
    existing_comment = find_existing_comment(pr)
    comment_body = build_comment_markdown(manifest, repo_name, args.branch, pr.number, head_sha)

    if not pages and not deleted_urls and existing_comment is None:
        write_step_summary(comment_body)
        print(f"[INFO] PR #{pr.number} has no visual page changes and no prior comment; skipping PR comment.")
        return 0

    sync_orphan_screenshots_branch(
        repo=repo_name,
        token=token,
        branch_name=args.branch,
        pr_number=pr.number,
        head_sha=head_sha,
        verified_images=verified_images if pages else {},
        retention_days=args.retention_days,
    )

    if existing_comment is not None:
        existing_comment.edit(comment_body)
        print(f"[INFO] Updated screenshot comment {existing_comment.id} on PR #{pr.number}.")
    else:
        pr.create_issue_comment(comment_body)
        print(f"[INFO] Posted new screenshot comment on PR #{pr.number}.")

    write_step_summary(comment_body)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Publish PR screenshot previews and sticky review comment.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--artifact-dir", type=Path, required=True, help="Extracted pr-screenshots directory.")
    common.add_argument("--branch", default="pr-screenshots", help="Orphan branch name for image hosting.")

    pub_p = subparsers.add_parser("publish", parents=[common], help="Publish screenshots and update PR comment.")
    pub_p.add_argument("--retention-days", type=int, default=30, help="Days to retain screenshots after PR closes.")
    pub_p.set_defaults(func=run_publish)

    dry_p = subparsers.add_parser("dry-run", parents=[common], help="Render PR comment Markdown locally.")
    dry_p.add_argument("--output-markdown", type=Path, default=None, help="Optional output file path.")
    dry_p.set_defaults(func=run_dry_run)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
