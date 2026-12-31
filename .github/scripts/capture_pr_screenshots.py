#!/usr/bin/env python3
"""
capture_pr_screenshots.py

Detects visually affected Jekyll pages between a base build and a PR build using
`beautifulsoup4` and `python-frontmatter`, prioritizes/samples candidate pages, and
captures Before/After screenshots + visual diffs via Playwright and Pillow.

Subcommands:
  detect   Identify candidate visually changed pages without launching a browser.
  capture  Render Before/After screenshots, compute visual diffs, and write manifest.json.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Set, Tuple

import frontmatter
import requests
from bs4 import BeautifulSoup

from pr_screenshots import write_github_output

if TYPE_CHECKING:
    from PIL import Image

STYLE_OR_LAYOUT_PREFIXES = ("_sass/", "_layouts/", "_includes/", "_js/", "assets/css/", "assets/js/")
STYLE_OR_LAYOUT_FILES = {"_config.yml", "scripts/precompute_data.py"}
CATEGORY_URLS = {
    "/routines/",
    "/historical_clips/",
    "/historical_figures/",
    "/people/",
    "/solo_jazz/",
    "/aerials/",
    "/events/",
    "/bands/",
    "/songs/",
}

# Keep screenshot clips strictly within Chromium CDP Page.captureScreenshot limits
# and WebP's 16,383 px maximum dimension.
MAX_SCREENSHOT_DIMENSION = 16000
DEFAULT_MAX_SCREENSHOT_WIDTH = 4096


@dataclass
class PageCandidate:
    url: str
    rel_html_path: str
    status: str  # "added" or "modified"
    tier: int  # 1 = direct edit, 2 = indirect content/asset, 3 = category/home, 4 = prev/next only
    archetype: str  # "home", "category_home", "post", "clip", "page"
    title: str = ""
    source_file: Optional[str] = None


def rel_html_to_url(rel_path: str) -> str:
    rel_posix = rel_path.replace(os.sep, "/").lstrip("/")
    if rel_posix == "index.html":
        return "/"
    if rel_posix.endswith("/index.html"):
        return "/" + rel_posix[: -len("index.html")]
    return "/" + rel_posix


def is_redirect_stub(soup: BeautifulSoup) -> bool:
    return bool(
        soup.find("meta", attrs={"http-equiv": lambda v: isinstance(v, str) and v.lower() == "refresh"})
    )


def extract_page_title(soup: BeautifulSoup, fallback_url: str) -> str:
    if soup.h1:
        h1_text = soup.h1.get_text(" ", strip=True)
        if h1_text:
            return h1_text
    if soup.title:
        title_text = soup.title.get_text(" ", strip=True).split(" | ")[0].strip()
        if title_text:
            return title_text
    return fallback_url


def classify_archetype(url: str, soup: BeautifulSoup) -> str:
    if url == "/":
        return "home"
    if url in CATEGORY_URLS or soup.select_one(".page-content .blog"):
        return "category_home"
    if url.startswith("/clips/") or soup.select_one(".standalone-clip-player, .standalone-instagram-player"):
        return "clip"
    if soup.select_one("article.post-content"):
        return "post"
    return "page"


def discover_html_pages(site_dir: Path) -> Dict[str, str]:
    """Map canonical URL -> relative HTML path inside `site_dir`, skipping redirect stubs."""
    if not site_dir.exists():
        return {}

    pages: Dict[str, str] = {}
    html_files = sorted(
        (p.relative_to(site_dir).as_posix() for p in site_dir.rglob("*.html")),
        key=lambda p: (0 if p.endswith("index.html") else 1, p),
    )
    for rel_path in html_files:
        raw = (site_dir / rel_path).read_text(encoding="utf-8", errors="replace")
        if len(raw) < 4096 and is_redirect_stub(BeautifulSoup(raw, "html.parser")):
            continue
        pages.setdefault(rel_html_to_url(rel_path), rel_path)
    return pages


def hash_non_html_assets(site_dir: Path) -> Dict[str, str]:
    """Map '/relative/asset/path' -> sha256 digest for static assets."""
    if not site_dir.exists():
        return {}
    ignored_names = {"sitemap.xml", "robots.txt", "feed.xml"}
    return {
        "/" + p.relative_to(site_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in site_dir.rglob("*")
        if p.is_file() and p.suffix != ".html" and p.name not in ignored_names
    }


def map_source_file_to_candidate_urls(rel_source: str, repo_root: Path) -> List[str]:
    """Map a repository-relative Markdown/HTML/Data source path to candidate built URLs."""
    rel_posix = rel_source.replace(os.sep, "/").lstrip("/")
    if rel_posix.startswith("_data/routines/") and rel_posix.endswith((".yml", ".yaml")):
        stem = rel_posix.split("/")[-1].rsplit(".", 1)[0]
        urls = [f"/routines/{stem}/"]
        routines_dir = repo_root / "_routines"
        if routines_dir.is_dir():
            for r_md in sorted(routines_dir.glob("*.md")):
                r_text = r_md.read_text(encoding="utf-8", errors="replace")
                if frontmatter.checks(r_text):
                    r_meta = frontmatter.loads(r_text).metadata
                    if str(r_meta.get("routine_data") or "").strip() == stem:
                        urls.append(f"/routines/{r_md.stem}/")
        return list(dict.fromkeys(urls))
    if not rel_posix.endswith((".md", ".markdown", ".html")):
        return []
    if rel_posix.startswith(("_layouts/", "_includes/", "_sass/", "_js/", "scripts/", ".github/", "docs/")):
        return []

    src_path = repo_root / rel_posix
    metadata: Dict[str, Any] = {}
    if src_path.is_file():
        text = src_path.read_text(encoding="utf-8", errors="replace")
        if not frontmatter.checks(text):
            return []
        metadata = frontmatter.loads(text).metadata

    candidates: List[str] = []
    perm = str(metadata.get("permalink") or "").strip()
    if perm:
        if not perm.startswith("/"):
            perm = "/" + perm
        if not perm.endswith(("/", ".html")):
            perm += "/"
        candidates.append(perm)

    parts = rel_posix.split("/")
    stem = parts[-1].rsplit(".", 1)[0]
    if len(parts) == 1:
        candidates.extend(["/"] if stem == "index" else [f"/{stem}/", f"/{stem.lower()}/"])
    elif len(parts) == 2 and parts[0] == "_posts":
        m = re.match(r"^\d{4}-\d{2}-\d{2}-(.+)$", stem)
        candidates.append(f"/{m.group(1) if m else stem}/")
    elif len(parts) >= 2 and parts[0].startswith("_"):
        subpath = "/".join([*parts[1:-1], stem])
        if len(parts) >= 3:
            candidates.append(f"/{subpath}/")
        candidates.append(f"/{parts[0][1:]}/{subpath}/")
        candidates.append(f"/{parts[0][1:]}/{stem}/")

    return list(dict.fromkeys(candidates))


def _strip_non_visual_nodes(soup: BeautifulSoup) -> None:
    if soup.head:
        for child in list(soup.head.children):
            if getattr(child, "name", None) != "style":
                child.extract()

    for script in soup.find_all("script"):
        if 'players["videoid_' not in script.get_text():
            script.decompose()


def _strip_prev_next_nodes(soup: BeautifulSoup) -> None:
    for nav in soup.select(".controls__inner, .controls__item.prev, .controls__item.next"):
        nav.decompose()


def normalize_html_for_visual_check(html: str, strip_prev_next: bool = False) -> str:
    """
    Strip non-visual <head> metadata and non-YouTube <script> blocks via BeautifulSoup,
    preserving <style> blocks and YouTube `players[...]` configurations.
    """
    soup = BeautifulSoup(html, "html.parser")
    _strip_non_visual_nodes(soup)
    if strip_prev_next:
        _strip_prev_next_nodes(soup)
    return " ".join(soup.decode().split())


def parse_git_diff_name_status(diff_text: str) -> Tuple[Dict[str, str], bool]:
    changed_files: Dict[str, str] = {}
    has_style_or_layout = False
    for raw_line in diff_text.splitlines():
        if not raw_line.strip():
            continue
        parts = raw_line.strip().split("\t")
        status = parts[0][0].upper()
        for p in parts[1:]:
            norm_p = p.replace(os.sep, "/").lstrip("/")
            changed_files[norm_p] = status
            if norm_p in STYLE_OR_LAYOUT_FILES or norm_p.startswith(STYLE_OR_LAYOUT_PREFIXES):
                has_style_or_layout = True
    return changed_files, has_style_or_layout


def detect_changed_pages(
    base_site: Path,
    pr_site: Path,
    repo_root: Path,
    changed_source_files: Dict[str, str],
    has_style_or_layout: bool,
) -> Tuple[List[PageCandidate], List[str]]:
    """Compare `base_site` and `pr_site` and return `(sorted_candidates, deleted_urls)`."""
    base_pages = discover_html_pages(base_site)
    pr_pages = discover_html_pages(pr_site)
    deleted_urls = sorted(set(base_pages) - set(pr_pages))

    base_assets = hash_non_html_assets(base_site)
    pr_assets = hash_non_html_assets(pr_site)
    changed_assets: Set[str] = {
        k for k in (set(base_assets) | set(pr_assets)) if base_assets.get(k) != pr_assets.get(k)
    }

    direct_url_to_source: Dict[str, str] = {}
    for src_path, status in changed_source_files.items():
        if status != "D":
            for url in map_source_file_to_candidate_urls(src_path, repo_root):
                if url in pr_pages:
                    direct_url_to_source.setdefault(url, src_path)

    candidates: List[PageCandidate] = []
    prev_next_only: List[PageCandidate] = []

    for url, pr_rel_path in sorted(pr_pages.items()):
        if url == "/404/" and url not in direct_url_to_source:
            continue

        source_file = direct_url_to_source.get(url)
        pr_html = (pr_site / pr_rel_path).read_text(encoding="utf-8", errors="replace")

        if url not in base_pages:
            pr_soup = BeautifulSoup(pr_html, "html.parser")
            title = extract_page_title(pr_soup, url)
            archetype = classify_archetype(url, pr_soup)
            candidates.append(
                PageCandidate(url, pr_rel_path, "added", 1 if source_file else 2, archetype, title, source_file)
            )
            continue

        base_html = (base_site / base_pages[url]).read_text(encoding="utf-8", errors="replace")
        has_changed_asset = any(a in pr_html or a in base_html for a in changed_assets)
        if pr_html == base_html and not has_changed_asset and not source_file:
            continue

        pr_soup = BeautifulSoup(pr_html, "html.parser")
        title = extract_page_title(pr_soup, url)
        archetype = classify_archetype(url, pr_soup)
        _strip_non_visual_nodes(pr_soup)
        norm_pr = " ".join(pr_soup.decode().split())

        base_soup = BeautifulSoup(base_html, "html.parser")
        _strip_non_visual_nodes(base_soup)
        norm_base = " ".join(base_soup.decode().split())
        if norm_pr == norm_base and not has_changed_asset and not source_file and not has_style_or_layout:
            continue

        is_nav_only = False
        if norm_pr != norm_base and not has_changed_asset and not source_file:
            _strip_prev_next_nodes(pr_soup)
            _strip_prev_next_nodes(base_soup)
            is_nav_only = " ".join(pr_soup.decode().split()) == " ".join(base_soup.decode().split())

        tier = 1 if source_file else (4 if is_nav_only else (3 if archetype in ("home", "category_home") else 2))
        cand = PageCandidate(url, pr_rel_path, "modified", tier, archetype, title, source_file)
        (prev_next_only if is_nav_only else candidates).append(cand)

    result = candidates or prev_next_only
    arch_order = {"post": 0, "clip": 1, "home": 2, "category_home": 3, "page": 4}
    result.sort(key=lambda c: (c.tier, 0 if c.status == "added" else 1, arch_order.get(c.archetype, 9), c.url))
    return result, deleted_urls


def select_pages_with_sampling(
    candidates: List[PageCandidate], max_pages: int = 8
) -> Tuple[List[PageCandidate], bool]:
    """Select priority pool, sampling 1 representative per layout when global changes exceed `max_pages`."""
    if len(candidates) <= max_pages:
        return list(candidates), False

    selected: List[PageCandidate] = []
    seen: Set[str] = set()

    def add(cand: PageCandidate) -> None:
        if cand.url not in seen:
            selected.append(cand)
            seen.add(cand.url)

    for c in candidates:
        if c.tier == 1:
            add(c)

    for arch in ("home", "category_home", "post", "clip", "page"):
        matches = [c for c in candidates if c.archetype == arch and c.url not in seen]
        if matches:
            if arch == "category_home":
                matches.sort(key=lambda c: (0 if c.url in ("/routines/", "/solo_jazz/") else 1, c.url))
            add(matches[0])

    for c in candidates:
        if len(selected) >= max_pages + 6:
            break
        add(c)

    return selected, True


def _pad_rgb(img: Image.Image, size: Tuple[int, int]) -> Image.Image:
    from PIL import Image

    rgb = img.convert("RGB")
    if rgb.size == size:
        return rgb
    canvas = Image.new("RGB", size, (255, 255, 255))
    canvas.paste(rgb, (0, 0))
    return canvas


def compute_visual_diff(
    before_img: Image.Image, after_img: Image.Image, threshold: int = 8
) -> Tuple[Optional[Image.Image], float, int]:
    """Return `(diff_overlay_or_None, diff_pct, changed_pixels)` using C-accelerated Pillow ops."""
    from PIL import Image, ImageChops

    size = (max(before_img.width, after_img.width), max(before_img.height, after_img.height))
    padded_b, padded_a = _pad_rgb(before_img, size), _pad_rgb(after_img, size)

    raw_diff = ImageChops.difference(padded_b, padded_a)
    if raw_diff.getbbox() is None and before_img.size == after_img.size:
        return None, 0.0, 0

    max_channel = functools.reduce(ImageChops.lighter, raw_diff.split())
    mask = max_channel.point(lambda p: 255 if p > threshold else 0)

    if before_img.size != after_img.size:
        overhang = Image.new("L", size, 255)
        overhang.paste(0, (0, 0, min(before_img.width, after_img.width), min(before_img.height, after_img.height)))
        mask = ImageChops.lighter(mask, overhang)

    changed_pixels = mask.histogram()[255]
    if changed_pixels == 0:
        return None, 0.0, 0

    diff_pct = (changed_pixels / max(1, size[0] * size[1])) * 100.0
    dimmed = Image.blend(Image.new("RGB", size, (255, 255, 255)), padded_a, alpha=0.28)
    diff_vis = Image.composite(Image.new("RGB", size, (235, 30, 90)), dimmed, mask)
    return diff_vis, diff_pct, changed_pixels


@contextmanager
def serve_static_site(site_dir: Path) -> Iterator[str]:
    """Serve `site_dir` on an ephemeral localhost port using Python's built-in `ThreadingHTTPServer`."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site_dir))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()


PREPARE_PAGE_JS = """
async (maxHeight) => {
  const preloadLimit = (typeof maxHeight === 'number' && maxHeight > 0 ? maxHeight : 4000) + 500;
  const style = document.createElement('style');
  style.textContent = `
    *, *::before, *::after { transition: none !important; animation: none !important; scroll-behavior: auto !important; }
    .lazyload, .lazyloading, .lazyloaded, .blur { -webkit-filter: none !important; filter: none !important; opacity: 1 !important; }
    .header.hide-nav { transform: translateY(0%) !important; }
  `;
  document.head.appendChild(style);

  if (window.players && typeof window.players === 'object') {
    for (const [elId, cfg] of Object.entries(window.players)) {
      const container = document.getElementById(elId);
      if (!container) continue;
      const vid = (cfg && cfg.video_id) ? String(cfg.video_id) : '';
      const inVc = container.parentElement && container.parentElement.classList.contains('video-container');
      container.style.cssText = (inVc ? 'position:absolute;top:0;left:0;width:100%;height:100%;' : 'position:relative;width:100%;aspect-ratio:16/9;')
        + 'background:#111;border-radius:6px;overflow:hidden;display:flex;align-items:center;justify-content:center;';
      container.innerHTML = '';
      if (vid && !vid.includes('videoseries') && !vid.includes('?')) {
        const img = document.createElement('img');
        img.onerror = () => { img.style.display = 'none'; };
        img.src = 'https://img.youtube.com/vi/' + encodeURIComponent(vid) + '/hqdefault.jpg';
        img.alt = 'YouTube video preview';
        img.style.cssText = 'width:100%;height:100%;object-fit:cover;display:block;';
        container.appendChild(img);
      }
      const badge = document.createElement('div');
      badge.innerHTML = '&#9654;';
      badge.style.cssText = 'position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);width:64px;height:44px;background:rgba(220,38,38,0.92);border-radius:10px;display:flex;align-items:center;justify-content:center;color:#fff;font-size:20px;';
      container.appendChild(badge);
    }
  }

  const waits = document.fonts && document.fonts.ready ? [document.fonts.ready.catch(() => {})] : [];
  document.querySelectorAll('[data-bg]').forEach((el) => {
    if (el.getBoundingClientRect().top > preloadLimit) return;
    const bg = el.getAttribute('data-bg');
    if (bg) {
      el.style.backgroundImage = 'url("' + bg + '")';
      waits.push(new Promise((r) => { const im = new Image(); im.onload = r; im.onerror = r; im.src = bg; }));
    }
  });
  document.querySelectorAll('img').forEach((img) => {
    if (img.getBoundingClientRect().top > preloadLimit) return;
    img.loading = 'eager';
    const ds = img.getAttribute('data-srcset');
    if (ds) { img.srcset = ds; const first = ds.split(',')[0].trim().split(/\\s+/)[0]; if (first) img.src = first; }
    if (img.getAttribute('data-src')) img.src = img.getAttribute('data-src');
    img.classList.remove('lazyload', 'lazyloading', 'blur');
    img.classList.add('lazyloaded');
    if (!img.complete) {
      waits.push(new Promise((r) => { img.addEventListener('load', r, { once: true }); img.addEventListener('error', r, { once: true }); }));
    }
  });
  await Promise.race([Promise.all(waits), new Promise((r) => setTimeout(r, 6000))]);
  window.scrollTo(0, 0);
}
"""


def setup_context_routing(context, local_origin: str) -> None:
    """Route `lindycollection.com` assets to `local_origin` and stub analytics/live media embeds."""

    def handle_route(route) -> None:
        parsed = urllib.parse.urlsplit(route.request.url)
        host = (parsed.hostname or "").lower()

        if host in ("www.lindycollection.com", "lindycollection.com"):
            # Use requests + route.fulfill because Chromium forbids https -> http protocol changes in route.continue_
            resp = requests.get(f"{local_origin}{parsed.path}", timeout=10)
            route.fulfill(
                status=resp.status_code,
                content_type=resp.headers.get("Content-Type", "application/octet-stream"),
                body=resp.content,
            )
            return
        if any(b in host for b in ("googletagmanager.com", "google-analytics.com", "disqus.com", "disquscdn.com")):
            route.abort()
            return
        if host in ("www.instagram.com", "instagram.com") and parsed.path.startswith("/embed.js"):
            route.fulfill(status=200, content_type="application/javascript", body=b"")
            return
        if host in ("www.youtube.com", "youtube.com", "www.youtube-nocookie.com") and parsed.path.startswith(
            ("/iframe_api", "/embed/")
        ):
            ctype = "application/javascript" if parsed.path.startswith("/iframe_api") else "text/html"
            route.fulfill(status=200, content_type=ctype, body=b"")
            return
        route.continue_()

    context.route("**/*", handle_route)


def slugify_url(url: str) -> str:
    return "home" if url == "/" else (re.sub(r"[^a-zA-Z0-9._-]+", "_", url.strip("/").replace("/", "__"))[:90] or "page")


def build_screenshot_clip(
    max_height: int,
    viewport_width: int = 1440,
    max_width: int = DEFAULT_MAX_SCREENSHOT_WIDTH,
) -> Dict[str, int]:
    """Return a Playwright full-page clip rectangle bounded within Chromium CDP and WebP limits."""
    bounded_height = max(1, min(int(max_height), MAX_SCREENSHOT_DIMENSION))
    bounded_width = max(1, min(max(int(viewport_width), int(max_width)), MAX_SCREENSHOT_DIMENSION))
    return {"x": 0, "y": 0, "width": bounded_width, "height": bounded_height}


def capture_page_image(
    context,
    origin: str,
    url_path: str,
    max_height: int,
    max_width: int = DEFAULT_MAX_SCREENSHOT_WIDTH,
) -> Image.Image:
    from PIL import Image

    page = context.new_page()
    try:
        vp = getattr(page, "viewport_size", None)
        vp_width = vp["width"] if isinstance(vp, dict) and vp.get("width") else 1440
        clip = build_screenshot_clip(max_height=max_height, viewport_width=vp_width, max_width=max_width)
        page.goto(f"{origin}{url_path}", wait_until="domcontentloaded", timeout=30000)
        page.evaluate(PREPARE_PAGE_JS, clip["height"])
        page.wait_for_timeout(150)
        try:
            raw_png = page.screenshot(full_page=True, clip=clip, type="png")
        except Exception as exc:
            print(
                f"[WARN] Full-page clipped screenshot failed for {url_path} ({exc}); "
                "falling back to viewport screenshot.",
                file=sys.stderr,
            )
            raw_png = page.screenshot(full_page=False, type="png")
    finally:
        page.close()

    img = Image.open(io.BytesIO(raw_png)).convert("RGB")
    if img.width > clip["width"] or img.height > clip["height"]:
        img = img.crop((0, 0, min(img.width, clip["width"]), min(img.height, clip["height"])))
    return img


def save_webp(img: Image.Image, dest: Path) -> None:
    if img.width > MAX_SCREENSHOT_DIMENSION or img.height > MAX_SCREENSHOT_DIMENSION:
        img = img.crop((0, 0, min(img.width, MAX_SCREENSHOT_DIMENSION), min(img.height, MAX_SCREENSHOT_DIMENSION)))
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, format="WEBP", quality=82, method=4)


def capture_candidate_entry(
    cand: PageCandidate,
    slug: str,
    images_dir: Path,
    max_height: int,
    base_origin: str,
    pr_origin: str,
    base_desktop_ctx,
    pr_desktop_ctx,
    base_mobile_ctx=None,
    pr_mobile_ctx=None,
) -> Optional[Dict[str, Any]]:
    """Render screenshots for a single candidate page; returns `None` if 0% visual diff."""
    after_desk = capture_page_image(pr_desktop_ctx, pr_origin, cand.url, max_height)

    if cand.status == "added":
        after_name = f"{slug}_after.webp"
        save_webp(after_desk, images_dir / after_name)
        entry: Dict[str, Any] = {
            "url": cand.url,
            "title": cand.title,
            "status": "added",
            "tier": cand.tier,
            "archetype": cand.archetype,
            "source_file": cand.source_file,
            "diff_pct": None,
            "desktop": {"after": after_name},
        }
        if pr_mobile_ctx is not None:
            mob_name = f"{slug}_mobile_after.webp"
            save_webp(capture_page_image(pr_mobile_ctx, pr_origin, cand.url, max_height), images_dir / mob_name)
            entry["mobile"] = {"after": mob_name}
        return entry

    before_desk = capture_page_image(base_desktop_ctx, base_origin, cand.url, max_height)
    diff_desk, pct_desk, px_desk = compute_visual_diff(before_desk, after_desk)

    mob_bundle = None
    pct_mob, px_mob = 0.0, 0
    if base_mobile_ctx is not None and pr_mobile_ctx is not None:
        b_mob = capture_page_image(base_mobile_ctx, base_origin, cand.url, max_height)
        a_mob = capture_page_image(pr_mobile_ctx, pr_origin, cand.url, max_height)
        d_mob, pct_mob, px_mob = compute_visual_diff(b_mob, a_mob)
        if px_mob > 0 and d_mob is not None:
            mob_bundle = (b_mob, a_mob, d_mob)

    if px_desk == 0 and px_mob == 0:
        return None

    b_name, a_name, d_name = f"{slug}_before.webp", f"{slug}_after.webp", f"{slug}_diff.webp"
    save_webp(before_desk, images_dir / b_name)
    save_webp(after_desk, images_dir / a_name)
    save_webp(diff_desk if diff_desk is not None else after_desk, images_dir / d_name)

    entry = {
        "url": cand.url,
        "title": cand.title,
        "status": "modified",
        "tier": cand.tier,
        "archetype": cand.archetype,
        "source_file": cand.source_file,
        "diff_pct": round(max(pct_desk, pct_mob), 2),
        "desktop": {"before": b_name, "after": a_name, "diff": d_name, "diff_pct": round(pct_desk, 2)},
    }
    if mob_bundle is not None:
        mb_name, ma_name, md_name = f"{slug}_mobile_before.webp", f"{slug}_mobile_after.webp", f"{slug}_mobile_diff.webp"
        save_webp(mob_bundle[0], images_dir / mb_name)
        save_webp(mob_bundle[1], images_dir / ma_name)
        save_webp(mob_bundle[2], images_dir / md_name)
        entry["mobile"] = {"before": mb_name, "after": ma_name, "diff": md_name, "diff_pct": round(pct_mob, 2)}
    return entry


def render_candidates(
    selection_pool: List[PageCandidate],
    args: argparse.Namespace,
    has_style_or_layout: bool,
    images_dir: Path,
) -> Tuple[List[Dict[str, Any]], int]:
    """Launch static servers and Playwright to capture up to `args.max_pages` visually changed pages."""
    from playwright.sync_api import sync_playwright

    captured: List[Dict[str, Any]] = []
    skipped_zero = 0

    with serve_static_site(args.base_site) as base_origin, serve_static_site(args.pr_site) as pr_origin:
        with sync_playwright() as p:
            launch_opts = {"headless": True}
            if args.chromium_executable:
                launch_opts["executable_path"] = args.chromium_executable
            browser = p.chromium.launch(**launch_opts)
            try:
                desk_vp = {"width": args.desktop_width, "height": args.desktop_height}
                base_desk = browser.new_context(viewport=desk_vp, device_scale_factor=1)
                pr_desk = browser.new_context(viewport=desk_vp, device_scale_factor=1)
                setup_context_routing(base_desk, base_origin)
                setup_context_routing(pr_desk, pr_origin)

                base_mob = pr_mob = None
                if has_style_or_layout:
                    mob_vp = {"width": args.mobile_width, "height": args.mobile_height}
                    base_mob = browser.new_context(viewport=mob_vp, device_scale_factor=1, is_mobile=True)
                    pr_mob = browser.new_context(viewport=mob_vp, device_scale_factor=1, is_mobile=True)
                    setup_context_routing(base_mob, base_origin)
                    setup_context_routing(pr_mob, pr_origin)

                for cand in selection_pool:
                    if len(captured) >= args.max_pages:
                        break
                    slug = f"{len(captured) + 1:02d}_{slugify_url(cand.url)}"
                    print(f"[INFO] Rendering {cand.url} ({cand.status}, tier={cand.tier})...")
                    entry = capture_candidate_entry(
                        cand, slug, images_dir, args.max_height, base_origin, pr_origin, base_desk, pr_desk, base_mob, pr_mob
                    )
                    if entry is None:
                        print(f"[INFO] Skipping {cand.url} (0.00% visual pixel difference).")
                        skipped_zero += 1
                    else:
                        captured.append(entry)
            finally:
                browser.close()

    return captured, skipped_zero


def collect_candidates(args: argparse.Namespace):
    cache_path: Optional[Path] = getattr(args, "candidates_cache", None)
    command = getattr(args, "command", None)
    if command == "capture" and cache_path and cache_path.is_file():
        try:
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            all_cands = [PageCandidate(**c) for c in raw["candidates"]]
            deleted = list(raw["deleted_urls"])
            has_style = bool(raw["has_style_or_layout"])
            pool, is_sampled = select_pages_with_sampling(all_cands, max_pages=args.max_pages)
            print(
                f"[INFO] Loaded {len(all_cands)} cached candidate page(s), {len(deleted)} deleted page(s), "
                f"style/layout={has_style}, sampled={is_sampled} from {cache_path}."
            )
            return all_cands, pool, deleted, has_style, is_sampled
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"[WARN] Failed to load candidates cache {cache_path} ({exc}); re-detecting.", file=sys.stderr)

    if args.diff_file and args.diff_file.is_file():
        diff_text = args.diff_file.read_text(encoding="utf-8", errors="replace")
    elif args.base_commit:
        res = subprocess.run(
            ["git", "-C", str(args.repo_root), "diff", "--name-status", f"{args.base_commit}..HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        diff_text = res.stdout if res.returncode == 0 else ""
    else:
        diff_text = ""

    changed_files, has_style = parse_git_diff_name_status(diff_text)
    all_cands, deleted = detect_changed_pages(args.base_site, args.pr_site, args.repo_root, changed_files, has_style)
    if command == "detect" and cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(
                {
                    "candidates": [asdict(c) for c in all_cands],
                    "deleted_urls": deleted,
                    "has_style_or_layout": has_style,
                }
            )
            + "\n",
            encoding="utf-8",
        )
    pool, is_sampled = select_pages_with_sampling(all_cands, max_pages=args.max_pages)
    print(
        f"[INFO] Detected {len(all_cands)} candidate page(s), {len(deleted)} deleted page(s), "
        f"style/layout={has_style}, sampled={is_sampled}."
    )
    return all_cands, pool, deleted, has_style, is_sampled


def run_detect(args: argparse.Namespace) -> int:
    all_cands, pool, deleted, _, _ = collect_candidates(args)
    write_github_output("has_candidates", "true" if pool else "false")
    write_github_output("candidate_count", str(len(all_cands)))
    write_github_output("deleted_count", str(len(deleted)))
    return 0


def run_capture(args: argparse.Namespace) -> int:
    all_cands, pool, deleted, has_style, is_sampled = collect_candidates(args)
    if args.output_dir.exists():
        shutil.rmtree(args.output_dir)
    images_dir = args.output_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    captured, skipped_zero = render_candidates(pool, args, has_style, images_dir) if pool else ([], 0)

    manifest = {
        "schema_version": 1,
        "pr_number": args.pr_number,
        "head_sha": args.head_sha,
        "base_commit": args.base_commit,
        "base_ref": args.base_ref,
        "has_style_or_layout_changes": has_style,
        "total_candidate_pages": len(all_cands),
        "max_pages": args.max_pages,
        "is_sampled": is_sampled,
        "skipped_zero_visual_diff": skipped_zero,
        "deleted_urls": deleted,
        "pages": captured,
    }
    manifest_path = args.output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"[INFO] Wrote {manifest_path} ({len(captured)} captured, {skipped_zero} skipped at 0% diff).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Detect and capture screenshots of changed Jekyll pages.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--pr-site", type=Path, default=Path("_site"), help="Built PR _site directory.")
    common.add_argument("--base-site", type=Path, default=Path("_site_base"), help="Built Base _site directory.")
    common.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root.")
    common.add_argument("--diff-file", type=Path, default=None, help="Optional `git diff --name-status` file.")
    common.add_argument("--base-commit", type=str, default="", help="Base commit SHA.")
    common.add_argument("--max-pages", type=int, default=8, help="Max pages to capture.")
    common.add_argument(
        "--candidates-cache",
        type=Path,
        default=None,
        help="Optional JSON cache file to share detected candidates between detect and capture.",
    )

    detect_p = subparsers.add_parser("detect", parents=[common], help="Detect candidate changed pages.")
    detect_p.set_defaults(func=run_detect)

    cap_p = subparsers.add_parser("capture", parents=[common], help="Render Before/After screenshots and diffs.")
    cap_p.add_argument("--output-dir", type=Path, default=Path("_pr_screenshots"), help="Output directory.")
    cap_p.add_argument("--head-sha", type=str, default="", help="PR head commit SHA.")
    cap_p.add_argument("--base-ref", type=str, default="gh-pages", help="PR base branch name.")
    cap_p.add_argument("--pr-number", type=int, default=0, help="Pull Request number.")
    cap_p.add_argument("--max-height", type=int, default=4000, help="Max screenshot height (px).")
    cap_p.add_argument("--desktop-width", type=int, default=1440, help="Desktop viewport width (px).")
    cap_p.add_argument("--desktop-height", type=int, default=900, help="Desktop viewport height (px).")
    cap_p.add_argument("--mobile-width", type=int, default=390, help="Mobile viewport width (px).")
    cap_p.add_argument("--mobile-height", type=int, default=844, help="Mobile viewport height (px).")
    cap_p.add_argument("--chromium-executable", type=str, default="", help="Optional Chromium binary path.")
    cap_p.set_defaults(func=run_capture)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
