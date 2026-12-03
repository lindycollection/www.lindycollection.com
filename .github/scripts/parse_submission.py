#!/usr/bin/env python3
"""
parse_submission.py

Parses issue submissions for Lindy Collection, verifies CC-BY-NC-SA 4.0 license agreement,
sanitizes metadata (ensuring no raw emails are recorded), and executes content updates:
1. Page Body Content:
   - Locates existing target page markdown file from Target-Page metadata.
   - Proposes appending the suggested markdown content to the specified page's markdown.
2. Clip Submission:
   - Mode 'new': Creates _clips/<clip_id>.md, and optionally associates it with target page.
   - Mode 'link-existing': Associates existing clip with target page.
Sets GitHub Actions step outputs for branch, commit, and PR creation.
"""

import os
import re
import sys
import json
import glob
import urllib.request
from datetime import datetime, timezone


def post_issue_comment(repo: str, issue_number: str, token: str, body: str) -> bool:
    """Post a comment to a GitHub issue via the GitHub REST API."""
    if not (token and repo and issue_number):
        print("[WARN] Missing repo, issue_number, or token; skipping issue comment.", file=sys.stderr)
        return False

    url = f"https://api.github.com/repos/{repo}/issues/{issue_number}/comments"
    data = json.dumps({"body": body}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "LindyCollection-Submission-Parser",
            "X-GitHub-Api-Version": "2022-11-28"
        },
        method="POST"
    )
    try:
        with urllib.request.urlopen(req) as resp:
            if resp.status in (200, 201):
                print(f"[INFO] Successfully posted comment to issue #{issue_number}.")
                return True
    except Exception as e:
        print(f"[WARN] Failed to post comment on issue #{issue_number}: {e}", file=sys.stderr)
    return False


def set_github_output(name: str, value: str):
    """Write output key-value pair to GITHUB_OUTPUT file supporting multiline values."""
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    with open(output_path, "a", encoding="utf-8") as f:
        if "\n" in value:
            delim = f"DELIM_{os.urandom(8).hex()}"
            f.write(f"{name}<<{delim}\n{value}\n{delim}\n")
        else:
            f.write(f"{name}={value}\n")


def sanitize_no_email(text: str) -> str:
    """Ensure no raw email addresses are present in text."""
    pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
    return re.sub(pattern, lambda m: m.group(0).split('@')[0] or "contributor", text)


def slugify(text: str, max_length: int = 40) -> str:
    """Convert text into a URL/filename-safe slug."""
    text = re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')
    return (text or "content-suggestion")[:max_length].rstrip('-')


def parse_time_to_seconds(time_str: str):
    """Parse time string ('90', '1:30', '01:30') into seconds string."""
    s = (time_str or "").strip()
    if not s:
        return None
    if ':' in s:
        parts = s.split(':')
        try:
            if len(parts) == 2:
                return str(int(parts[0]) * 60 + int(parts[1]))
            elif len(parts) == 3:
                return str(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
        except ValueError:
            return s
    return s if s.isdigit() else s


def fetch_youtube_upload_date(youtube_id: str) -> str | None:
    """Best-effort fetch of uploadDate from YouTube watch page (matching scripts/add_clip.py)."""
    if not youtube_id or not re.match(r'^[A-Za-z0-9_-]{11}$', youtube_id):
        return None
    url = f"https://www.youtube.com/watch?v={youtube_id}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9"
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            html_str = resp.read().decode("utf-8", errors="ignore")
        match = (
            re.search(r'"uploadDate":"([^"]+)"', html_str)
            or re.search(r'itemprop="uploadDate" content="([^"]+)"', html_str)
            or re.search(r'"datePublished":"([^"]+)"', html_str)
        )
        if match:
            return match.group(1).strip()
    except Exception as e:
        print(f"[INFO] Could not auto-fetch upload_date for {youtube_id}: {e}")
    return None


def parse_instagram_input(raw_id_or_url: str, raw_type: str = "") -> tuple[str, str]:
    """
    Normalize Instagram shortcode and media type ('reel', 'p', 'tv') from either
    a bare shortcode or a full Instagram URL (stripping query params like ?igsh= or ?lqvp=).
    """
    s = (raw_id_or_url or "").strip()
    norm_type = (raw_type or "").strip().lower()
    if norm_type == "reels":
        norm_type = "reel"
    if norm_type not in ("reel", "p", "tv"):
        norm_type = ""

    if not s:
        return "", norm_type

    url_match = re.search(
        r'(?:instagram\.com|instagr\.am)/(?:(?!p/|reel/|reels/|tv/|stories/|share/|explore/)[A-Za-z0-9._]+/)?(p|reel|reels|tv)/([A-Za-z0-9_-]+)',
        s,
        re.IGNORECASE,
    )
    if url_match:
        extracted_type = url_match.group(1).lower()
        if extracted_type == "reels":
            extracted_type = "reel"
        shortcode = url_match.group(2)
        return shortcode, (norm_type or extracted_type or "p")

    if re.match(r'^[A-Za-z0-9_-]+$', s):
        return s, (norm_type or "p")

    return "", norm_type


def write_frontmatter_file(path: str, fm_dict: dict, body: str = ""):
    """Write a markdown file with YAML frontmatter."""
    lines = ["---"]
    for k, v in fm_dict.items():
        if v is not None and v != "":
            if isinstance(v, (int, float)):
                lines.append(f"{k}: {v}")
            elif isinstance(v, str) and (v.startswith("'") or v.startswith('"')):
                lines.append(f"{k}: {v}")
            else:
                escaped = str(v).replace('\\', '\\\\').replace('"', '\\"').replace('\n', ' ')
                lines.append(f'{k}: "{escaped}"')
    lines.append("---")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n\n" + (body.strip() if body else "") + "\n")


def normalize_target_page(target_page: str) -> str:
    """Normalize target page URL or path to a clean relative path string."""
    if not target_page:
        return ""
    cleaned = target_page.strip()
    if "://" in cleaned:
        cleaned = cleaned.split("://", 1)[1]
        cleaned = cleaned.split("/", 1)[-1] if "/" in cleaned else ""
    cleaned = cleaned.split("?")[0].split("#")[0].strip("/")
    if cleaned.endswith(".html"):
        cleaned = cleaned[:-5]
    elif cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    return cleaned.strip("/")


def find_target_page_file(target_page: str, repo_dir: str = ".") -> str | None:
    """
    Attempt to locate the local markdown file corresponding to target_page URL or path.
    Supports:
    - Root pages (e.g. /historical_figures/ -> historical_figures.md, /about/ -> about.md)
    - Collection items (e.g. /routines/big_apple/ -> _routines/big_apple.md)
    - Aliases (e.g. /solo_jazz/apple_jacks/ -> _jazz/apple_jacks.md)
    - Stems across collections (e.g. big_apple -> _routines/big_apple.md)
    - Frontmatter permalinks and redirect_from lookups
    """
    cleaned = normalize_target_page(target_page)
    if not cleaned or cleaned.lower() == "none":
        return None

    # Path traversal and security sanity checks
    parts = [p for p in cleaned.split("/") if p]
    if any(p == ".." for p in parts):
        return None
    if parts and parts[0] in [".git", ".github", "_site", "lcvenv"]:
        return None

    # 1. Direct file check with or without .md extension
    for ext in ["", ".md"]:
        candidate = os.path.join(repo_dir, cleaned + ext)
        if os.path.isfile(candidate) and candidate.endswith(".md"):
            return os.path.relpath(candidate, repo_dir)

    collections = [
        "_routines", "_aerials", "_jazz", "_historical_clips",
        "_historical_figures", "_events", "_clips", "_posts"
    ]
    alias_map = {
        "solo_jazz": "_jazz",
        "jazz": "_jazz",
        "historical_figures": "_historical_figures",
        "figures": "_historical_figures",
        "historical_clips": "_historical_clips",
        "clips": "_clips",
        "routines": "_routines",
        "aerials": "_aerials",
        "events": "_events",
        "posts": "_posts"
    }

    # 2. Check path with collection prefix (parts >= 2)
    if len(parts) >= 2:
        col_dir = alias_map.get(parts[0], f"_{parts[0]}")
        item_path = "/".join(parts[1:])
        candidate = os.path.join(repo_dir, col_dir, f"{item_path}.md")
        if os.path.isfile(candidate):
            return os.path.relpath(candidate, repo_dir)

    # 3. Check single stem (parts == 1)
    elif len(parts) == 1:
        stem = parts[0]
        # Check root page first (e.g. historical_figures.md, solo_jazz.md, about.md)
        candidate = os.path.join(repo_dir, f"{stem}.md")
        if os.path.isfile(candidate):
            return os.path.relpath(candidate, repo_dir)
        # Check inside collections
        for col in collections:
            candidate = os.path.join(repo_dir, col, f"{stem}.md")
            if os.path.isfile(candidate):
                return os.path.relpath(candidate, repo_dir)
        # Check inside posts
        matches = glob.glob(os.path.join(repo_dir, "_posts", f"*-{stem}.md"))
        if matches:
            return os.path.relpath(matches[0], repo_dir)

    # 4. Search frontmatter permalink: or redirect_from:
    target_slash = f"/{cleaned}/"
    target_no_slash = f"/{cleaned}"
    for root, dirs, files in os.walk(repo_dir):
        if any(p in root for p in [".git", "_site", "lcvenv", ".github"]):
            continue
        for f in files:
            if f.endswith(".md"):
                fpath = os.path.join(root, f)
                try:
                    with open(fpath, "r", encoding="utf-8") as fp:
                        header = fp.read(4096)
                    if "permalink:" in header or "redirect_from:" in header:
                        if (f"permalink: {target_slash}" in header or f'permalink: "{target_slash}"' in header or
                            f"permalink: {target_no_slash}" in header or f'permalink: "{target_no_slash}"' in header or
                            f"- {target_slash}" in header or f'- "{target_slash}"' in header or
                            f"- {target_no_slash}" in header or f'- "{target_no_slash}"' in header):
                            return os.path.relpath(fpath, repo_dir)
                except Exception:
                    pass

    return None


def resolve_internal_page_for_link(url_path: str, repo_dir: str = ".") -> str | None:
    """Resolve an internal site URL path (without query/fragment) to a repo-relative source file for {% link %}."""
    cleaned = (url_path or "").strip().strip("/")
    if not cleaned:
        index_candidate = os.path.join(repo_dir, "index.md")
        return "index.md" if os.path.isfile(index_candidate) else None

    parts = [p for p in cleaned.split("/") if p]
    if any(p == ".." for p in parts):
        return None
    if parts[0] in {"assets", ".git", ".github", "_site", "lcvenv", "scripts", "docs"}:
        return None

    base = cleaned[:-5] if cleaned.endswith(".html") else (cleaned[:-3] if cleaned.endswith(".md") else cleaned)
    html_candidate = os.path.join(repo_dir, f"{base}.html")
    if os.path.isfile(html_candidate):
        return os.path.relpath(html_candidate, repo_dir).replace(os.sep, "/")

    # Only resolve single-segment paths if they match an explicit root page or permalink (not bare collection stems)
    if len(parts) == 1:
        md_candidate = os.path.join(repo_dir, f"{base}.md")
        if os.path.isfile(md_candidate):
            return os.path.relpath(md_candidate, repo_dir).replace(os.sep, "/")
        target_slash = f"/{base}/"
        target_no_slash = f"/{base}"
        for fname in sorted(os.listdir(repo_dir)):
            if not (fname.endswith(".md") or fname.endswith(".html")):
                continue
            fpath = os.path.join(repo_dir, fname)
            if not os.path.isfile(fpath):
                continue
            try:
                with open(fpath, "r", encoding="utf-8") as fp:
                    header = fp.read(4096)
                if "permalink:" in header and (
                    f"permalink: {target_slash}" in header
                    or f'permalink: "{target_slash}"' in header
                    or f"permalink: {target_no_slash}" in header
                    or f'permalink: "{target_no_slash}"' in header
                ):
                    return os.path.relpath(fpath, repo_dir).replace(os.sep, "/")
            except Exception:
                pass
        post_matches = sorted(glob.glob(os.path.join(repo_dir, "_posts", f"*-{base}.md")))
        if post_matches:
            return os.path.relpath(post_matches[0], repo_dir).replace(os.sep, "/")
        return None

    found = find_target_page_file(base, repo_dir=repo_dir)
    return found.replace(os.sep, "/") if found else None


def convert_internal_markdown_links(markdown_text: str, repo_dir: str = ".") -> str:
    """Rewrite internal Markdown links (/path/ or https://www.lindycollection.com/path/) to {% link ... %} tags."""
    if not markdown_text:
        return markdown_text

    stashed: list[str] = []

    def _stash(match: re.Match) -> str:
        stashed.append(match.group(0))
        return f"\x00STASH{len(stashed) - 1}\x00"

    masked = re.sub(r"<!--.*?-->|```.*?```|`[^`\n]+`", _stash, markdown_text, flags=re.DOTALL)

    def _replace_link(match: re.Match) -> str:
        raw_target = match.group(1).strip()
        if not raw_target or raw_target.startswith(("{%", "{{", "#", "mailto:")):
            return match.group(0)

        parts_match = re.match(r'^(\S+)(\s+["\'].*["\'])?$', raw_target)
        if not parts_match:
            return match.group(0)
        url_str, title_part = parts_match.group(1), parts_match.group(2) or ""

        domain_match = re.match(r"^https?://(?:www\.)?lindycollection\.com(?:/(.*))?$", url_str, flags=re.IGNORECASE)
        if domain_match:
            rel_url = "/" + (domain_match.group(1) or "")
        elif url_str.startswith("/") and not url_str.startswith("//"):
            rel_url = url_str
        else:
            return match.group(0)

        suffix_match = re.match(r"^([^?#]*)(.*)$", rel_url)
        path_part = suffix_match.group(1) if suffix_match else rel_url
        suffix = suffix_match.group(2) if suffix_match else ""

        target_file = resolve_internal_page_for_link(path_part, repo_dir=repo_dir)
        if not target_file:
            return match.group(0)

        return f"]({{% link {target_file} %}}{suffix}{title_part})"

    converted = re.sub(r"(?<!!)\]\(([^)\n]+)\)", _replace_link, masked)
    for idx, original in enumerate(stashed):
        converted = converted.replace(f"\x00STASH{idx}\x00", original)
    return converted


def append_content_to_file(file_path: str, content: str, repo_dir: str = ".") -> bool:
    """Append suggested markdown content to the end of a page markdown file."""
    if not (file_path and os.path.exists(file_path)):
        return False
    with open(file_path, "r", encoding="utf-8") as f:
        existing = f.read()

    stripped_existing = existing.rstrip()
    stripped_content = convert_internal_markdown_links(content.strip(), repo_dir=repo_dir)
    if not stripped_content:
        return False

    new_content = f"{stripped_existing}\n\n{stripped_content}\n"
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(new_content)
    print(f"[INFO] Successfully appended content to '{file_path}'.")
    return True


def extract_event_crossref_id(file_path: str) -> str | None:
    """If file_path is an event page using crossref: event, return its crossref_id."""
    if not (file_path and os.path.exists(file_path)):
        return None
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            parts = f.read().split("---", 2)
        if len(parts) >= 3 and re.search(r'^\s*crossref:\s*event\s*$', parts[1], re.MULTILINE):
            m = re.search(r'^\s*crossref_id:\s*([^\s#]+)', parts[1], re.MULTILINE)
            if m:
                return m.group(1).strip().strip("'\"")
    except Exception:
        pass
    return None


def associate_clip_with_file(file_path: str, clip_id: str) -> bool:
    """Add clip_id to clips list in a page markdown frontmatter. Returns True if modified."""
    if not (file_path and os.path.exists(file_path)):
        return False
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    parts = content.split("---", 2)
    if len(parts) < 3:
        return False
    fm_raw, body = parts[1], parts[2]
    if re.search(rf'(?<![\w-]){re.escape(clip_id)}(?![\w-])', fm_raw):
        return False

    bracket_match = re.search(r'clips:\s*\[(.*?)\]', fm_raw, re.DOTALL)
    if bracket_match:
        items = bracket_match.group(1)
        stripped = items.strip().rstrip(',')
        if "\n" in items:
            new_items = f"\n    {stripped},\n    {clip_id},\n"
        else:
            new_items = f"{stripped}, {clip_id}" if stripped else f"{clip_id}"
        new_fm = fm_raw[:bracket_match.start(1)] + new_items + fm_raw[bracket_match.end(1):]
    else:
        dash_match = re.search(r'(clips:\s*\n(?:\s*-\s*[^\n]+\n)+)', fm_raw)
        if dash_match:
            new_fm = fm_raw[:dash_match.end(1)] + f"  - {clip_id}\n" + fm_raw[dash_match.end(1):]
        else:
            new_fm = fm_raw.rstrip() + f"\nclips:\n  - {clip_id}\n"

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(f"---{new_fm}---{body}")
    print(f"[INFO] Associated clip '{clip_id}' with '{file_path}'.")
    return True


def parse_submission_sections(body: str) -> dict:
    """Extract delimited submission sections."""
    sections = {}
    current_key = None
    buffer = []
    markers = {
        '---LICENSE AGREEMENT---': 'license',
        '---METADATA---': 'metadata',
        '---SUGGESTED CONTENT---': 'content',
        '---END SUBMISSION---': None
    }
    for line in body.split("\n"):
        stripped = line.strip()
        is_marker = False
        for m, k in markers.items():
            if m in stripped:
                if current_key:
                    sections[current_key] = "\n".join(buffer).strip()
                    buffer = []
                current_key = k
                is_marker = True
                break
        if not is_marker and current_key:
            buffer.append(line)
    if current_key and current_key not in sections:
        sections[current_key] = "\n".join(buffer).strip()
    return sections


def main():
    issue_number = os.environ.get("ISSUE_NUMBER", "").strip() or "0"
    issue_title = os.environ.get("ISSUE_TITLE", "").strip()
    issue_body = os.environ.get("ISSUE_BODY", "").replace("\r\n", "\n").replace("\r", "\n")
    github_repo = os.environ.get("GITHUB_REPOSITORY", "lindycollection/www.lindycollection.com").strip()
    github_token = os.environ.get("GITHUB_TOKEN", "").strip()

    print(f"[INFO] Processing submission for Issue #{issue_number}: {issue_title}")
    sections = parse_submission_sections(issue_body)
    license_text = sections.get("license", "")

    # 1. Verify CC-BY-NC-SA 4.0 License Agreement
    has_id = bool(re.search(r'License-Identifier:\s*CC-BY-NC(?:-SA)?-4\.0', license_text, re.IGNORECASE))
    has_agreed = bool(re.search(r'Agreed:\s*YES\b', license_text, re.IGNORECASE))
    if not (has_id and has_agreed):
        print(f"[ERROR] License verification failed (has_id={has_id}, has_agreed={has_agreed})")
        abort_comment = (
            f"👋 Thank you for your contribution to Lindy Collection!\n\n"
            f"⚠️ **Automated Pull Request Aborted: Missing CC-BY-NC-SA 4.0 Sign-off**\n\n"
            f"All submissions require an intact Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC-BY-NC-SA 4.0) agreement:\n"
            f"- `License-Identifier: CC-BY-NC-SA-4.0` (required)\n"
            f"- `Agreed: YES` (required)\n\n"
            f"Please re-submit your suggestion using the [Content Suggestion Form](https://www.lindycollection.com/suggest-changes/) "
            f"or [New Clip Form](https://www.lindycollection.com/suggest-new-clip/) with the license agreement intact."
        )
        post_issue_comment(github_repo, issue_number, github_token, abort_comment)
        set_github_output("status", "aborted")
        set_github_output("abort_reason", "Missing or invalid CC-BY-NC-SA 4.0 license agreement")
        sys.exit(0)

    # 2. Parse Metadata
    meta = {}
    for line in sections.get("metadata", "").split("\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()

    contributor = sanitize_no_email(meta.get("contributor-name") or meta.get("contributor") or "Anonymous Contributor")
    submission_type = meta.get("submission-type", "page-content").lower()
    email_trace_id = meta.get("email-trace-id", "").strip()
    suggested_content = sections.get("content", "").strip()

    branch_name = f"suggestion/issue-{issue_number}"
    created_files = []
    modified_files = []
    associated_page_msg = ""

    # 3. Process Submission by Type
    if submission_type == "clip":
        clip_mode = meta.get("clip-mode", "new").lower()
        if clip_mode == "new":
            clip_id = (meta.get("clip-id", "").lower().replace(' ', '_')) or f"clip_issue_{issue_number}"
            clip_title = meta.get("title") or meta.get("clip-title") or f"Clip Submission #{issue_number}"
            raw_youtube = meta.get("youtube-id", "").strip()
            raw_instagram = (meta.get("instagram-id") or meta.get("instagram-url") or "").strip()
            raw_instagram_type = meta.get("instagram-type", "").strip()

            youtube_id = ""
            instagram_id = ""
            instagram_type = ""

            if raw_instagram:
                instagram_id, instagram_type = parse_instagram_input(raw_instagram, raw_instagram_type)
            elif raw_youtube and ("instagram.com" in raw_youtube.lower() or "instagr.am" in raw_youtube.lower()):
                instagram_id, instagram_type = parse_instagram_input(raw_youtube, raw_instagram_type)
            elif raw_youtube:
                yt_url_m = re.search(
                    r'(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:embed|shorts|live|v)/|[?&]v=)([A-Za-z0-9_-]{11})(?:[?&#/]|$)',
                    raw_youtube,
                )
                if yt_url_m:
                    youtube_id = yt_url_m.group(1)
                elif re.match(r'^[A-Za-z0-9_-]{11}$', raw_youtube):
                    youtube_id = raw_youtube

            if not youtube_id and not instagram_id:
                print("[ERROR] Missing valid YouTube-ID or Instagram-ID for new clip submission.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"⚠️ **Automated Pull Request Aborted: Invalid or Missing Video Identifier**\n\n"
                    f"New clip submissions must include either a valid 11-character `YouTube-ID` or a public `Instagram-ID` (Post/Reel shortcode).\n\n"
                    f"Please verify your video link and re-submit using the [New Clip Form](https://www.lindycollection.com/suggest-new-clip/)."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", "Missing valid YouTube-ID or Instagram-ID")
                sys.exit(0)

            target_page_raw = meta.get("target-page", "")
            target_pages = [
                p.strip() for p in target_page_raw.split(",")
                if p.strip() and p.strip().lower() != "none"
            ]

            event_val = meta.get("event", "").strip()
            assoc_msgs = []

            # Resolve target pages (and detect event crossref pages before writing clip frontmatter)
            resolved_targets = []
            for tp in target_pages:
                pf = find_target_page_file(tp)
                ev_crossref = extract_event_crossref_id(pf) if pf else None
                if ev_crossref and not event_val:
                    event_val = ev_crossref
                    assoc_msgs.append(f"- **Associated with Event:** `{ev_crossref}` (`{pf}`)\n")
                else:
                    resolved_targets.append((tp, pf))

            # Create _clips/<clip_id>.md
            clip_file = os.path.join("_clips", f"{clip_id}.md")
            clip_fm = {
                "layout": "post",
                "title": clip_title,
                "clip_id": f"'{clip_id}'"
            }
            if youtube_id:
                clip_fm["youtube_id"] = youtube_id
            elif instagram_id:
                clip_fm["instagram_id"] = instagram_id
                clip_fm["instagram_type"] = instagram_type or "p"

            if meta.get("clip-type"):
                clip_fm["clip_type"] = f"'{meta['clip-type']}'"
            if youtube_id:
                start_sec = parse_time_to_seconds(meta.get("start-time"))
                if start_sec:
                    clip_fm["start_time"] = int(start_sec) if start_sec.isdigit() else f"'{start_sec}'"
                end_sec = parse_time_to_seconds(meta.get("end-time"))
                if end_sec:
                    clip_fm["end_time"] = int(end_sec) if end_sec.isdigit() else f"'{end_sec}'"
            if event_val:
                clip_fm["event"] = event_val
            upload_date = meta.get("upload-date", "").strip()
            if not upload_date and youtube_id:
                upload_date = fetch_youtube_upload_date(youtube_id) or ""
            if upload_date:
                clip_fm["upload_date"] = upload_date

            clip_body = suggested_content if "No additional clip description" not in suggested_content else ""
            if clip_body:
                clip_body = convert_internal_markdown_links(clip_body)
            write_frontmatter_file(clip_file, clip_fm, clip_body)
            created_files.append(clip_file)

            # Associate with target page(s) if provided
            for tp, page_file in resolved_targets:
                if page_file and associate_clip_with_file(page_file, clip_id):
                    if page_file not in modified_files:
                        modified_files.append(page_file)
                    assoc_msgs.append(f"- **Associated with Page:** `{page_file}`\n")
                elif page_file:
                    assoc_msgs.append(f"- **Target Page:** `{page_file}` (clip already present)\n")
                else:
                    assoc_msgs.append(f"- **Target Page:** `{tp}` (page file not found, clip created)\n")
            associated_page_msg = "".join(assoc_msgs)

            summary = f"New Clip: {clip_title} ({clip_id})"
            pr_title = f"[New Clip] {clip_title} ({clip_id}) (Closes #{issue_number})"
            source_id_line = (
                f"YouTube ID: {youtube_id}"
                if youtube_id
                else f"Instagram ID: {instagram_id} ({instagram_type or 'p'})"
            )
            commit_msg = (
                f"Add new clip: {clip_title} ({clip_id})\n\n"
                f"Contributor: {contributor}\n"
                f"{source_id_line}\n\n"
                f"License: CC-BY-NC-SA-4.0"
            )

        else:  # link-existing
            existing_clip = meta.get("existing-clip", "").strip().strip('/')
            if existing_clip.startswith('clips/'):
                existing_clip = existing_clip.split('/')[-1]
            target_page_raw = meta.get("target-page", "")
            target_pages = [
                p.strip() for p in target_page_raw.split(",")
                if p.strip() and p.strip().lower() != "none"
            ]

            resolved_files = []
            missing_targets = []
            for tp in target_pages:
                pf = find_target_page_file(tp)
                if pf:
                    if pf not in resolved_files:
                        resolved_files.append(pf)
                else:
                    missing_targets.append(tp)

            if not resolved_files:
                print(f"[ERROR] Target page '{target_page_raw}' not found for link-existing clip.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"⚠️ **Automated Pull Request Aborted: Target Page Not Found**\n\n"
                    f"Could not locate an existing site page matching `Target-Page: {target_page_raw}` to associate with clip `{existing_clip}`.\n\n"
                    f"Please verify the target page URL (e.g. `/routines/big_apple/`, `/historical_figures/frankie_manning/`) "
                    f"and re-submit your suggestion using the [New Clip Form](https://www.lindycollection.com/suggest-new-clip/)."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", f"Target page '{target_page_raw}' not found")
                sys.exit(0)

            assoc_msgs = []
            for page_file in resolved_files:
                if associate_clip_with_file(page_file, existing_clip):
                    modified_files.append(page_file)
                    assoc_msgs.append(f"- **Linked to Page:** `{page_file}`\n")
                else:
                    assoc_msgs.append(f"- **Target Page:** `{page_file}` (clip already present)\n")
            for tp in missing_targets:
                assoc_msgs.append(f"- **Target Page:** `{tp}` (page file not found)\n")

            if not modified_files:
                print(f"[ERROR] Clip '{existing_clip}' already associated with {resolved_files}.")
                abort_comment = (
                    f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                    f"ℹ️ **Pull Request Not Needed: Clip Already Linked**\n\n"
                    f"The clip `{existing_clip}` is already associated with {', '.join(f'`{p}`' for p in resolved_files)}."
                )
                post_issue_comment(github_repo, issue_number, github_token, abort_comment)
                set_github_output("status", "aborted")
                set_github_output("abort_reason", f"Clip '{existing_clip}' already associated with target page(s)")
                sys.exit(0)

            associated_page_msg = "".join(assoc_msgs)
            pages_label = ", ".join(modified_files)
            summary = f"Link Clip {existing_clip} to {pages_label}"
            pr_title = f"[Link Clip] {existing_clip} to {pages_label} (Closes #{issue_number})"
            commit_msg = (
                f"Link existing clip {existing_clip} to {pages_label}\n\n"
                f"Contributor: {contributor}\n"
                f"Target-Page: {target_page_raw}\n\n"
                f"License: CC-BY-NC-SA-4.0"
            )

    else:  # page-content
        target_page_raw = sanitize_no_email(meta.get("target-page", "")).strip()
        summary = meta.get("summary", "")
        if not summary:
            clean_title = re.sub(r'^\[Site Suggestion\]\s*', '', issue_title, flags=re.IGNORECASE).strip()
            summary = clean_title or "Page content suggestion"
        summary = sanitize_no_email(summary)

        page_file = find_target_page_file(target_page_raw)
        if not page_file:
            print(f"[ERROR] Target page '{target_page_raw}' not found.")
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"⚠️ **Automated Pull Request Aborted: Target Page Not Found**\n\n"
                f"Could not locate an existing site page matching `Target-Page: {target_page_raw}`.\n\n"
                f"Please verify the target page URL or path (e.g. `/historical_figures/`, `/routines/big_apple/`, `/about/`) "
                f"and re-submit your suggestion using the [Content Suggestion Form](https://www.lindycollection.com/suggest-changes/)."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", f"Target page '{target_page_raw}' not found")
            sys.exit(0)

        if not suggested_content:
            print("[ERROR] Suggested content is empty.")
            abort_comment = (
                f"👋 Thank you for your contribution to Lindy Collection!\n\n"
                f"⚠️ **Automated Pull Request Aborted: Empty Content**\n\n"
                f"The submission did not contain any proposed markdown content to append to `{page_file}`.\n\n"
                f"Please re-submit your suggestion using the [Content Suggestion Form](https://www.lindycollection.com/suggest-changes/)."
            )
            post_issue_comment(github_repo, issue_number, github_token, abort_comment)
            set_github_output("status", "aborted")
            set_github_output("abort_reason", "Empty suggested content")
            sys.exit(0)

        if not append_content_to_file(page_file, suggested_content):
            print(f"[ERROR] Failed to append content to '{page_file}'.")
            set_github_output("status", "aborted")
            set_github_output("abort_reason", f"Failed to append content to {page_file}")
            sys.exit(0)

        modified_files.append(page_file)
        associated_page_msg = f"- **Target Page:** `{target_page_raw}` (`{page_file}`)\n"
        pr_title = f"[Page Content] {summary} (Closes #{issue_number})"
        commit_msg = (
            f"Update {page_file}: {summary}\n\n"
            f"Contributor: {contributor}\n"
            f"Target-Page: {target_page_raw}\n\n"
            f"License: CC-BY-NC-SA-4.0"
        )

    # 4. Prepare PR Outputs
    all_changed_files = created_files + modified_files
    if not all_changed_files:
        print("[ERROR] No files were created or modified.")
        set_github_output("status", "aborted")
        set_github_output("abort_reason", "No files created or modified")
        sys.exit(0)

    email_trace_md = f"- **Email Trace ID:** `{email_trace_id}`\n" if email_trace_id else ""
    created_list = "\n".join([f"  - `{p}` (new)" for p in created_files])
    modified_list = "\n".join([f"  - `{p}` (modified)" for p in modified_files])
    file_changes_md = ""
    if created_list:
        file_changes_md += f"{created_list}\n"
    if modified_list:
        file_changes_md += f"{modified_list}\n"

    pr_body = (
        f"Automated submission received via Issue #{issue_number}.\n\n"
        f"### Submission Details\n"
        f"- **Submission Type:** `{submission_type}`\n"
        f"- **Contributor:** {contributor}\n"
        f"- **Summary:** {summary}\n"
        f"- **License:** CC-BY-NC-SA-4.0 (Agreed)\n"
        f"{email_trace_md}"
        f"{associated_page_msg}"
        f"- **Files Created / Modified:**\n{file_changes_md.rstrip()}\n\n"
        f"Closes #{issue_number}"
    )

    set_github_output("status", "success")
    set_github_output("branch_name", branch_name)
    set_github_output("commit_msg", commit_msg)
    set_github_output("pr_title", pr_title)
    set_github_output("pr_body", pr_body)
    set_github_output("issue_number", issue_number)
    print(f"[INFO] Successfully prepared PR for branch: {branch_name}")


if __name__ == "__main__":
    main()
