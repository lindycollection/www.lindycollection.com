#!/usr/bin/env python3
"""Precompute derived Jekyll `_data/*.json` indices and `_includes/main.css` before `jekyll build`."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

PROJECT_DIR = Path(__file__).resolve().parent.parent
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_FM_RE = re.compile(r"\A---[ \t]*\r?\n(?:(.*?)\r?\n)??---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


@dataclass(frozen=True)
class PersonRef:
    pid: str
    custom_name: str = ""
    role: str = ""


def _load_doc(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    raw_yaml = m.group(1)
    if not raw_yaml:
        return {}, text[m.end() :]
    loaded = yaml.load(raw_yaml, Loader=_YAML_LOADER)
    if loaded is None:
        return {}, text[m.end() :]
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected YAML mapping frontmatter in {path}")
    return loaded, text[m.end() :]


def _as_list(val: Any) -> list[Any]:
    if val is None or isinstance(val, bool):
        return []
    return val if isinstance(val, list) else [val]


def _humanize_slug(val: str, *, split_hyphens: bool = True) -> str:
    s = val.replace("_", " ")
    if split_hyphens:
        s = s.replace("-", " ")
    return " ".join(w.capitalize() for w in s.split())


def _parse_seconds(val: Any, *, context: str = "") -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip().rstrip("s").strip()
    if not s:
        return None
    try:
        if ":" in s:
            parts = s.split(":")
            if len(parts) not in (2, 3):
                raise ValueError(s)
            nums = [int(float(p)) for p in parts]
            sec = (nums[0] * 3600 + nums[1] * 60 + nums[2]) if len(nums) == 3 else (nums[0] * 60 + nums[1])
        else:
            sec = int(float(s))
    except ValueError as exc:
        loc = f" in {context}" if context else ""
        raise ValueError(f"Invalid timestamp {val!r}{loc}") from exc
    return max(0, sec)


def _parse_person_ref(entry: Any) -> Optional[PersonRef]:
    if isinstance(entry, str):
        pid = entry.strip()
        return PersonRef(pid=pid) if pid else None
    if isinstance(entry, dict):
        cname = str(entry.get("name") or "").strip()
        role = str(entry.get("role") or "").strip()
        pid = str(entry.get("id") or entry.get("person") or "").strip()
        if not pid and cname:
            pid = re.sub(r"[^a-z0-9]+", "_", cname.lower()).strip("_")
        return PersonRef(pid=pid, custom_name=cname, role=role) if pid else None
    return None


def _strictly_contains(
    outer_bounded: bool,
    ost: int,
    oet: float,
    inner_bounded: bool,
    ist: int,
    iet: float,
) -> bool:
    return bool(outer_bounded and inner_bounded and ost <= ist and iet <= oet and (ost < ist or iet < oet))


def _write_data_json(out_dir: Path, filename: str, payload: Any) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / filename
    dest.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    return dest


def generate_person_partners(
    project_dir: Path = PROJECT_DIR,
    *,
    out_dir: Optional[Path] = None,
) -> dict[str, list[dict[str, Any]]]:
    data_dir = out_dir if out_dir is not None else (project_dir / "_data")
    people: dict[str, dict[str, str]] = {}
    seen_stems: set[str] = set()
    alias_to_pid: dict[str, str] = {}
    pending_person_clips: list[tuple[str, list[Any]]] = []

    people_dir = project_dir / "_people"
    if people_dir.is_dir():
        for p in sorted(people_dir.rglob("*.md")):
            if "#" in p.name or "~" in p.name:
                continue
            fm, _ = _load_doc(p)
            if fm.get("published") is False:
                continue
            stem = p.stem
            if stem in seen_stems:
                raise ValueError(f"Duplicate people stem '{stem}' at {p}")
            seen_stems.add(stem)
            slug = str(fm.get("slug") or stem).strip()
            pid = str(fm.get("person_id") or slug or stem).strip()
            rel_parts = p.relative_to(people_dir).parts
            perm = str(fm.get("permalink") or "").strip()
            if perm:
                url = ("/" + perm.strip("/")) + ("/" if not perm.endswith(".html") else "")
            elif len(rel_parts) >= 2 and rel_parts[0] == "historical_figures":
                url = f"/historical_figures/{stem}/"
            else:
                url = f"/people/{stem}/"

            people[pid] = {
                "title": str(fm.get("title") or _humanize_slug(stem)).strip(),
                "url": url,
            }
            for alias in (pid, slug, stem):
                if alias:
                    alias_to_pid[alias] = pid
            if fm.get("clips"):
                pending_person_clips.append((pid, _as_list(fm.get("clips"))))

    clip_docs: list[tuple[Path, str, dict[str, Any]]] = []
    valid_clip_slugs: set[str] = set()
    clips_dir = project_dir / "_clips"
    if clips_dir.is_dir():
        for cp in sorted(clips_dir.glob("*.md")):
            if "#" in cp.name or "~" in cp.name:
                continue
            fm, _ = _load_doc(cp)
            if fm.get("published") is False:
                continue
            cid = str(fm.get("slug") or cp.stem).strip()
            clip_docs.append((cp, cid, fm))
            valid_clip_slugs.add(cid)
            valid_clip_slugs.add(cp.stem)

    clip_wide: defaultdict[str, set[str]] = defaultdict(set)
    clip_seg_explicit: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for pid, crefs in pending_person_clips:
        for cref in crefs:
            cs = str(cref).strip()
            if "#" in cs:
                base, sid = cs.split("#", 1)
                if base in valid_clip_slugs and sid:
                    clip_seg_explicit[base][sid].add(pid)
            elif cs in valid_clip_slugs:
                clip_wide[cs].add(pid)

    custom_names: dict[str, str] = {}
    seg_cooccur: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for cp, cid, fm in clip_docs:
        clip_st = _parse_seconds(fm.get("start_time"), context=cp.name) or 0
        clip_et = _parse_seconds(fm.get("end_time"), context=cp.name)

        for entry in _as_list(fm.get("people")):
            pref = _parse_person_ref(entry)
            if pref:
                pid = alias_to_pid.get(pref.pid, pref.pid)
                clip_wide[cid].add(pid)
                if pref.custom_name and pid not in people:
                    custom_names.setdefault(pid, pref.custom_name)

        raw_segs = [s for s in _as_list(fm.get("segments") or fm.get("subclips")) if isinstance(s, dict)]
        parsed_segs: list[tuple[bool, int, float, set[str]]] = []
        for idx, seg in enumerate(raw_segs):
            sid = str(seg.get("id") or f"seg_{idx + 1}").strip()
            raw_st = _parse_seconds(seg.get("start_time", seg.get("start")), context=f"{cp.name}#{sid}")
            raw_et = _parse_seconds(seg.get("end_time", seg.get("end")), context=f"{cp.name}#{sid}")
            bounded = raw_st is not None or raw_et is not None
            vst = max(clip_st, raw_st if raw_st is not None else clip_st)
            if raw_et is not None:
                vet: float = float(min(raw_et, clip_et) if clip_et is not None else raw_et)
            elif clip_et is not None:
                vet = float(clip_et)
            else:
                vet = math.inf

            pids = set(clip_seg_explicit[cid].get(sid, ()))
            for entry in _as_list(seg.get("people")):
                pref = _parse_person_ref(entry)
                if pref:
                    pid = alias_to_pid.get(pref.pid, pref.pid)
                    pids.add(pid)
                    if pref.custom_name and pid not in people:
                        custom_names.setdefault(pid, pref.custom_name)
            parsed_segs.append((bounded, vst, vet, pids))

        for ibnd, ist, iet, pids in parsed_segs:
            eff = set(pids)
            if ibnd:
                for obnd, ost, oet, opids in parsed_segs:
                    if _strictly_contains(obnd, ost, oet, ibnd, ist, iet):
                        eff |= opids
            for a in eff:
                for b in eff:
                    if a != b:
                        seg_cooccur[a][b].add(cid)

    partners: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for cid, pids in clip_wide.items():
        for a in pids:
            for b in pids:
                if a != b:
                    partners[a][b].add(cid)
    for a, b_map in seg_cooccur.items():
        for b, cids in b_map.items():
            partners[a][b] |= cids

    output: dict[str, list[dict[str, Any]]] = {}
    for pid in sorted(partners):
        items = []
        for partner_id, cids in partners[pid].items():
            pinfo = people.get(partner_id)
            title = pinfo["title"] if pinfo else custom_names.get(partner_id, _humanize_slug(partner_id))
            items.append(
                {
                    "id": partner_id,
                    "title": title,
                    "url": pinfo["url"] if pinfo else "",
                    "count": len(cids),
                    "clips": sorted(cids),
                }
            )
        items.sort(key=lambda x: (-x["count"], x["title"].lower(), x["id"]))
        if items:
            output[pid] = items

    _write_data_json(data_dir, "person_partners.json", output)
    return output


def compile_css(project_dir: Path = PROJECT_DIR, *, dest_css: Optional[Path] = None) -> None:
    src_scss = project_dir / "_sass" / "main.scss"
    if not src_scss.exists():
        return
    try:
        import sass
    except ImportError:
        print("Error: 'libsass' is not installed. Run 'pip install pyyaml libsass'.", file=sys.stderr)
        sys.exit(1)

    start = time.time()
    compiled_css = sass.compile(
        filename=str(src_scss),
        output_style="compressed",
        include_paths=[str(project_dir / "_sass")],
    )
    out_css = dest_css if dest_css is not None else (project_dir / "_includes" / "main.css")
    out_css.parent.mkdir(parents=True, exist_ok=True)
    out_css.write_text(compiled_css, encoding="utf-8")
    print(f"[CSS] Compiled {src_scss.name} -> {out_css.relative_to(project_dir) if out_css.is_relative_to(project_dir) else out_css} in {time.time() - start:.3f}s")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-css", action="store_true", help="Skip compiling _sass/main.scss -> _includes/main.css")
    parser.add_argument("--project-dir", type=Path, default=PROJECT_DIR, help="Repository root directory")
    parser.add_argument("--out-dir", type=Path, default=None, help="Override _data output directory")
    return parser


def main(argv: Optional[list[str]] = None) -> None:
    opts = _build_arg_parser().parse_args(argv)
    project_dir = opts.project_dir.resolve()
    start = time.time()
    partners = generate_person_partners(project_dir, out_dir=opts.out_dir)
    print(f"[DATA] Precomputed person_partners ({len(partners)}) in {time.time() - start:.3f}s.")
    if not opts.skip_css:
        compile_css(project_dir)


if __name__ == "__main__":
    main()
