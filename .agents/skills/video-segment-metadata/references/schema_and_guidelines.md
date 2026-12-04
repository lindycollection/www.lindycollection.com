# Clip Frontmatter Schema, Segmentation Rules & Proposal Format

This reference documents the exact metadata conventions enforced on `www.lindycollection.com` when proposing global cross-references, time-bounded `segments:`, and frontmatter-only stub pages.

---

## 1. Clip Frontmatter Structure (`_clips/<clip_id>.md`)

All bidirectional cross-references live directly in `_clips/<clip_id>.md` frontmatter (Jekyll's `_includes/person_clips_resolve.html` and `_layouts/post.html` automatically populate cards and `#<segment_id>` deep-links onto target pages without duplicating clip IDs into collection files):

```yaml
---
clip_id: ch_2024_olf
layout: post
title: "Open Lindy Final - Camp Hollywood 2024"
youtube_id: ZarMsJhDzM4
clip_type: competition
event: camp_hollywood_2024
upload_date: "2024-09-02T12:02:09-07:00"
people:
  - bandleader_present_for_entire_video
segments:
  - id: irina_rafal_spot_1
    start_time: "2:20"
    end_time: "2:40"
    people:
      - irina_amzashvili
      - rafal_pustelny

  - id: frankie_flip
    start_time: "2:33"
    end_time: "2:37"
    aerials:
      - the-frankie

  - id: pancake
    start_time: "2:36"
    end_time: "2:40"
    aerials:
      - pancake
---
```

### Global vs. Segment Tagging Rules

1. **Global (Top-Level) Cross-References**:
   - `clip_type`: One of `tutorial`, `interview`, `competition`, `performance`, `routine`, `social`, `recap`, `historical`.
   - `event`: Canonical `_events/` ID (`crossref_id` or filename stem, e.g. `camp_hollywood_2024`, `ilhc_2024`).
   - Top-level list keys (`people`, `routines`, `jazz`, `aerials`, `historical_clips`, `events`): Use **only** when the person or topic applies to the **entire video as a whole** (for example, the two dancers in a single-couple showcase/classic routine, a solo instructor teaching one move for the entire clip, or a musician/band performing the entire song).
   - **Never use timed objects in top-level `people:`**. Top-level `people:` must contain plain `person_id` slug strings only. All interval-bounded appearances belong in `segments:`.

2. **Segment (`segments:`) Cross-References**:
   - Required fields:
     - `id`: Unique, descriptive `snake_case` identifier (e.g. `irina_rafal_spot`, `irina_rafal_spot_2`, `frankie_flip`, `apple_jacks`). Used for `/clips/<clip_id>/#<id>` deep-links. Keep existing `id`s stable in the order found/identified—do **not** renumber existing segment IDs chronologically when inserting earlier segments so `#<id>` deep-links remain permanent.
     - `start_time` & `end_time`: Quoted `"M:SS"` or `"H:MM:SS"` strings (e.g. `"2:20"`, `"4:39"`), with `0 <= start_time < end_time <= duration`.
   - Supported tag lists per segment (each segment must include at least one tag):
     - `people`, `aerials`, `jazz`, `routines`, `historical_clips`, `events`
   - **Omit `title:`** whenever linked topic/people titles already name the segment cleanly (`video_segments_timeline.html` auto-derives display labels from linked topics first, then `people` joined with `&`).
   - **Never auto-generate `description:` prose** as an AI agent (`AGENTS.md` no-AI-content rule). Existing `description:` fields on pre-existing segments are preserved automatically, and human reviewers can enter or edit optional `description:` notes per segment in the interactive Review UI (`human_verified: true`).

3. **Competition Finals, Prelims & Jam Circles**:
   - Typical structure: Group warm-up / all-skate -> 1–2 rounds of individual couple spotlights (1–2 musical phrases each) -> final all-skate.
   - **Do NOT tag individual competitors during group warm-ups or all-skates**, and **do NOT list all finalists in top-level `people:`** when they rotate through spotlights. Tag each dancer/couple specifically on their spotlight segment(s) (`<lead>_<follow>_spot_1`, `<lead>_<follow>_spot_2`).
   - **Contained-Segment Inheritance**: When a specific move or aerial segment (e.g. `frankie_flip` at `"2:33"`–`"2:37"`) is strictly enclosed within that couple's spotlight segment (`"2:20"`–`"2:40"`), **omit `people:` on the inner move segment** (`person_clips_resolve.html` inherits enclosing segment `people` automatically, and `analyze_clip.py` strips redundant inner `people:` automatically). Only include `people:` directly on a move segment when there is no enclosing spotlight segment for those dancers.

---

## 2. Frontmatter-Only Stub Rules for New Pages

When human-verified entities do not yet exist in the site catalog, `analyze_clip.py` can create **frontmatter-only stub files with strictly empty Markdown bodies** (zero generated prose, biographies, move descriptions, or external links):

| Collection | Directory & Slug Style | Generated Frontmatter (Empty Body) |
| :--- | :--- | :--- |
| `people` (general) | `_people/<first_last>.md` (`_`) | `layout: post`, `title: "<Name>"`, optional `categories: [...]` (omit `categories` when solely `dancer`) |
| `people` (historical) | `_people/historical_figures/<first_last>.md` (`_`) | `layout: post`, `title: "<Name>"`, optional `categories: [...]` (`historical_figure: true` & permalink are inherited via `_config.yml`) |
| `events` | `_events/<event_year>.md` (`_`) | `layout: post`, `title: "<Event Title>"`, `clips: []`, `crossref: event`, `crossref_id: <event_year>` |
| `aerials` | `_aerials/<move-name>.md` (`-` hyphens) | `layout: post`, `title: "<Move Title>"`, `clips: []` |
| `jazz` | `_jazz/<move_name>.md` (`_`) | `layout: post`, `title: "<Move Title>"`, `clips: []` |
| `routines` | `_routines/<routine_name>.md` (`_`) | `layout: post`, `title: "<Routine Title>"`, `clips: []` |
| `historical_clips` | `_historical_clips/<work_name>.md` (`_`) | `layout: post`, `title: "<Title>"`, `clips: []` |

---

## 3. Confidence Tiers & Evidence Policy

- **High Confidence (Include in Proposal)**:
  - People: Explicitly corroborated by video title, description, chapter labels, on-screen text/lower-thirds, or clear MC audio/caption introduction matched to that specific spotlight or performance.
  - Events / Routines / Moves: Explicit title/description/audio match, or unmistakable visual execution of a distinct cataloged routine, aerial, or solo jazz step with verified start/end timestamps.
- **Lower Confidence / Ambiguous (Hold for Interactive User Disambiguation)**:
  - Clearly bounded spotlight windows where dancer names are absent or listed in the description without spotlight order.
  - Visual-only face guesses without text/audio corroboration, or moves where two similar variations are plausible.
  - Present these via interactive user questions (only if the user opts in to disambiguating them), supplying clickable `https://www.youtube.com/watch?v=<youtube_id>&t=<start_sec>s` links, visual cues (e.g. outfit colors, lead/follow side, bib number), and candidate choices.

---

## 4. Proposal JSON Schema (`propose` & `apply`)

Write a JSON file in `<work-dir>/proposal.json` with this structure and pass `--proposal <work-dir>/proposal.json` to `analyze_clip.py propose` (and `apply` after human approval):

```json
{
  "clip_id": "ch_2024_olf",
  "global": {
    "clip_type": "competition",
    "event": "camp_hollywood_2024",
    "people": [],
    "routines": [],
    "jazz": [],
    "aerials": [],
    "historical_clips": [],
    "evidence": "Title and YouTube description identify Camp Hollywood 2024 Open Lindy Final."
  },
  "segments": [
    {
      "id": "irina_rafal_spot_1",
      "start_time": "2:20",
      "end_time": "2:40",
      "people": ["irina_amzashvili", "rafal_pustelny"],
      "evidence": "MC announces Irina & Rafal at 2:19; 2-phrase spotlight ends at 2:40."
    },
    {
      "id": "frankie_flip",
      "start_time": "2:33",
      "end_time": "2:37",
      "aerials": ["the-frankie"],
      "evidence": "Clear Frankie aerial executed at 2:33-2:37 inside Spotlight 1."
    }
  ],
  "new_stubs": [
    {
      "collection": "people",
      "id": "irina_amzashvili",
      "title": "Irina Amzashvili",
      "historical_figure": false,
      "categories": []
    }
  ]
}
```
