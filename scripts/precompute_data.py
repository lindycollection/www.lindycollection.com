#!/usr/bin/env python3
"""Precompute derived Jekyll `_data/person_partners.json` before `jekyll build`."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

import yaml

PROJECT_DIR = Path(__file__).resolve().parent.parent


def _load_frontmatter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    return (yaml.safe_load(parts[1]) or {}) if len(parts) >= 3 else {}


def _parse_seconds(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip().rstrip("s")
    if not s:
        return None
    if ":" in s:
        parts = [int(float(p)) for p in s.split(":")]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
    return int(float(s))


def _extract_raw_pid(entry: Any) -> tuple[str, str]:
    if isinstance(entry, str):
        return entry.strip(), ""
    if isinstance(entry, dict):
        cname = str(entry.get("name") or "").strip()
        pid = str(entry.get("id") or entry.get("person") or "").strip()
        if not pid and cname:
            pid = re.sub(r"[^a-z0-9]+", "_", cname.lower()).strip("_")
        return pid, cname
    return "", ""


def generate_person_partners(project_dir: Path = PROJECT_DIR) -> dict[str, list[dict[str, Any]]]:
    people: dict[str, dict[str, Any]] = {}
    alias_to_pid: dict[str, str] = {}
    clip_wide: defaultdict[str, set[str]] = defaultdict(set)
    clip_seg_explicit: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for p in sorted((project_dir / "_people").rglob("*.md")):
        if "#" in p.name or "~" in p.name:
            continue
        fm = _load_frontmatter(p)
        stem = p.stem
        slug = str(fm.get("slug") or stem).strip()
        pid = str(fm.get("person_id") or slug or stem).strip()
        rel_parts = p.relative_to(project_dir / "_people").parts
        perm = str(fm.get("permalink") or "").strip()
        if perm:
            url = ("/" + perm.strip("/")) + ("/" if not perm.endswith(".html") else "")
        elif len(rel_parts) >= 2 and rel_parts[0] == "historical_figures":
            url = f"/historical_figures/{stem}/"
        else:
            url = f"/people/{stem}/"

        people[pid] = {
            "title": str(fm.get("title") or stem.replace("_", " ").title()).strip(),
            "url": url,
        }
        for alias in (pid, slug, stem):
            if alias:
                alias_to_pid[alias] = pid

        for cref in fm.get("clips") or []:
            cs = str(cref).strip()
            if "#" in cs:
                base, sid = cs.split("#", 1)
                if base and sid:
                    clip_seg_explicit[base][sid].add(pid)
            elif cs:
                clip_wide[cs].add(pid)

    custom_names: dict[str, str] = {}
    seg_cooccur: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for cp in sorted((project_dir / "_clips").glob("*.md")):
        fm = _load_frontmatter(cp)
        cid = str(fm.get("slug") or cp.stem).strip()
        for entry in fm.get("people") or []:
            raw_id, cname = _extract_raw_pid(entry)
            if raw_id:
                pid = alias_to_pid.get(raw_id, raw_id)
                clip_wide[cid].add(pid)
                if cname and pid not in people:
                    custom_names.setdefault(pid, cname)

        parsed_segs = []
        for idx, seg in enumerate(fm.get("segments") or []):
            if not isinstance(seg, dict):
                continue
            sid = str(seg.get("id") or f"seg_{idx + 1}").strip()
            st = _parse_seconds(seg.get("start_time", seg.get("start")))
            et = _parse_seconds(seg.get("end_time", seg.get("end")))
            pids = set(clip_seg_explicit[cid].get(sid, ()))
            for entry in seg.get("people") or []:
                raw_id, cname = _extract_raw_pid(entry)
                if raw_id:
                    pid = alias_to_pid.get(raw_id, raw_id)
                    pids.add(pid)
                    if cname and pid not in people:
                        custom_names.setdefault(pid, cname)
            parsed_segs.append(((st is not None or et is not None), st or 0, et if et is not None else 9999999, pids))

        for bnd, ist, iet, pids in parsed_segs:
            eff = set(pids)
            if bnd:
                for _, ost, oet, opids in parsed_segs:
                    if ost <= ist and iet <= oet and (ost < ist or iet < oet):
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
            title = pinfo["title"] if pinfo else custom_names.get(partner_id, partner_id.replace("_", " ").title())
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

    out_path = project_dir / "_data" / "person_partners.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return output


def main() -> None:
    data = generate_person_partners()
    print(f"[DATA] Generated _data/person_partners.json for {len(data)} people.")


if __name__ == "__main__":
    main()
