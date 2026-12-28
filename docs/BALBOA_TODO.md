# Balboa Event Video Indexing To-Do List

Future-reference checklist for indexing Balboa competition, exhibition, workshop, and historical videos into `www.lindycollection.com`.

> [!NOTE]
> `docs/` is excluded from the Jekyll `_site/` build in `_config.yml`. Per `AGENTS.md`, all clip imports and stub creation must go through `scripts/add_playlist.py`, `scripts/add_clip.py`, and `scripts/tag_clips.py` with human review and zero AI-authored prose or external URLs.

---

## Tier 1 — Historical & Flagship Pure-Balboa Championships (Start Here)

- [ ] **All Balboa Weekend (ABW)** (`all_balboa_weekend_<YYYY>`, Cleveland, OH) — early 2000s–present; American Classic Balboa Championships, Strictly/Draw finals, and original Southern California Balboa dancer interviews/demos
- [ ] **California Balboa Classic — CalBal** (`calbal_<YYYY>`, Los Angeles, CA) — premier West Coast Balboa competitions & showcases
- [ ] **Eastern Balboa Championships (EBC)** (`ebc_<YYYY>`, Raleigh, NC) — defunct ~10-year archive from the 2000s/2010s; high archival priority

---

## Tier 2 — Modern Regional & International Competition Archives

- [ ] **Great Lakes Balboa Escape (GLBE)** (`glbe_<YYYY>`, Chicago, IL) — Shuffle finals, Invitational Shuffles, ELEF (Everyone Leads Everyone Follows) divisions
- [ ] **European Balboa Festival (EBF)** (`ebf_<YYYY>`, Toulouse, France) — Euro Bal' Cup playlists
- [ ] Optional international follow-ups: **Northwest Balboa Festival** (Seattle), **Berlin Balboa Weekend**, **Balboa on the Promenade** (Nice)

---

## Tier 3 — Intensive Workshops, Retreats & Scene Events (Selective Spotlight/Social Indexing)

- [ ] **The Balboa Experiment** (`balboa_experiment_<YYYY>`, North Carolina) — *confirmed videos exist on YouTube*: primarily instructor spotlights/exhibitions, pure-Bal social dance clips, and class recaps rather than contest brackets
- [ ] **TinkerBal** (`tinkerbal_<YYYY>`, Waltham / Boston area, MA) — small-group intensive workshop recaps/demos where publicly uploaded
- [ ] **Gotta Bal!** (`gotta_bal_<YYYY>`, Boston / Somerville, MA) — recurring local social dance clips where publicly uploaded

---

## Cross-Indexing Balboa Divisions Inside Multi-Style Events

- [ ] Tag/filter Balboa divisions already imported or queued in multi-style championships:
  - **ILHC** (e.g., existing `_clips/ilhc_2018_open_balboa_draw_finals.md` and `_clips/ilhc_2018_open_strictly_balboa_finals_3.md`)
  - **Camp Hollywood / National Jitterbug Championships**
  - **Houston Lindyfest / Lone Star Championships**
  - **Hot Rhythm Holiday**
  - **Canadian Swing Championships (CSC)**
  - **European Swing Dance Championships (ESDC)**
  - **Rock That Swing Festival (RTSF)**

---

## Pre-Launch Tooling & Schema Checklist for Balboa

- [ ] Decide whether to introduce an optional `dance_style:` tag (`balboa`, `lindy_hop`, `shag`, `solo_jazz`, `blues`) or a `_balboa/` collection so Balboa clips inside multi-style events like ILHC and Camp Hollywood are discoverable alongside dedicated Balboa weekends.
- [ ] Add Balboa division noise tokens (`pure bal`, `bal swing`, `shuffle`, `shuffles`, `elef`, `everyone leads everyone follows`, `american classic balboa`, `euro bal cup`, `calbal`, `abw`, `glbe`, `ebc`, `ebf`, `tinkerbal`, `gotta bal`, `balboa experiment`) to `EVENT_AND_DIVISION_NOISE_RE` in `scripts/tagging/topics/people.py`.
