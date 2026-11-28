#!/usr/bin/env python3
"""
cleanup_pr_screenshots.py

Lightweight CLI script (with zero third-party dependencies) to mark a closed Pull Request's
screenshots for retention expiry and prune expired PR folders from the squashed
`pr-screenshots` orphan branch.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from pr_screenshots import sync_orphan_screenshots_branch


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Mark closed PR screenshots and prune expired folders on the screenshots branch."
    )
    parser.add_argument(
        "--pr-number",
        type=int,
        default=None,
        help="Pull Request number being closed (defaults to PR_NUMBER env var).",
    )
    parser.add_argument(
        "--branch",
        default="pr-screenshots",
        help="Orphan branch name hosting PR screenshots.",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=30,
        help="Days to retain screenshots after a PR closes.",
    )

    args = parser.parse_args(argv)

    pr_number = args.pr_number if args.pr_number is not None else int(os.environ["PR_NUMBER"])
    repo = os.environ.get("GITHUB_REPOSITORY", "lindycollection/www.lindycollection.com")
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("GITHUB_TOKEN environment variable is required.")

    sync_orphan_screenshots_branch(
        repo=repo,
        token=token,
        branch_name=args.branch,
        pr_number=pr_number,
        mark_closed=True,
        retention_days=args.retention_days,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
