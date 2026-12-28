# Lindy Hop Event Video Indexing Plan

Internal roadmap for indexing historical, revival-era, and modern Lindy Hop event videos into `www.lindycollection.com`, prioritized with the oldest and most endangered archives first, alongside a safe workflow for landing high-confidence tags from video titles and descriptions.

> [!NOTE]
> `docs/` is excluded from the Jekyll `_site/` build in `_config.yml`. This document is an internal planning checklist matching `docs/WISHLIST.md` and `docs/TAGGING_FOLLOWUPS.md`.

---

## 1. Scope & `AGENTS.md` Guardrails

- **No AI-authored content**: No generated prose, biographies, event summaries, or external URLs.
- **Human-in-the-loop writes**: All clip imports, frontmatter-only stubs (`body=""`), and tag applications must go strictly through:
  - `scripts/add_playlist.py` / `scripts/add_clip.py` for importing clips and creating `_events/<event_id>.md` stubs.
  - `scripts/tag_clips.py` (`sync`, `propose`, `review`, `apply`) writing through `.github/scripts/parse_submission.py` (`apply_segments_and_stubs_payload`) after human review/approval.
- **Verification before commit**: Run `python3 scripts/precompute_data.py` and `ghrocker . --build-only --mode non-interactive` per `AGENTS.md`.

---

## 2. Naming & Slug Conventions (`_events/` & `_clips/`)

### Event IDs (`_events/<event_id>.md`)
Use lowercase `snake_case` formatted as `<series_slug>_<YYYY>` using the **calendar year** (never Roman numerals like `XV`) so events sort chronologically while preserving original video titles:

| Series / Era | Event ID Pattern | Existing Anchor / Notes |
| :--- | :--- | :--- |
| Harvest Moon Ball | `harvest_moon_ball_<YYYY>` | e.g., `harvest_moon_ball_1955` |
| ALHC | `alhc_<YYYY>` | Existing: `alhc_2007` |
| ULHS | `ulhs_<YYYY>` | Minneapolis & New Orleans eras |
| ILHC | `ilhc_<YYYY>` | Existing: `ilhc_2017`–`ilhc_2026` |
| Catalina Swing Dance Festival / Classic | `catalina_<YYYY>` | 1990s–2000s Avalon Ballroom |
| Frankie Manning Milestones | `frankie_85`, `frankie_90`, `frankie_95` | Matches existing `frankie_100` |
| Herräng Dance Camp | `herrang_<YYYY>` | Matches filenames in `_clips/` |
| Beantown Camp | `beantown_<YYYY>` | Existing: `beantown_2026` |
| Houston Lindyfest / Lone Star Championships | `houston_lindyfest_<YYYY>` | Existing: `houston_lindyfest_2007`; map *Lone Star Championships* playlists here |
| Lindy Focus | `lindy_focus_<YYYY>` | Use calendar year (e.g., Lindy Focus XV -> `lindy_focus_2016`) |
| The Snowball | `snowball_<YYYY>` | Stockholm |
| Camp Jitterbug | `camp_jitterbug_<YYYY>` | Seattle |
| Midwest Lindy Fest (MWLF) | `midwest_lindy_fest_<YYYY>` | |
| Stormy Weather Jazz Festival | `stormy_weather_<YYYY>` | Do not confuse with 1943 film clips |
| Swing Out New Hampshire (SONH) | `swing_out_nh_<YYYY>` | |
| Camp Swing It (CSI) | `camp_swing_it_<YYYY>` | Seoul |
| Savoy Cup | `savoy_cup_<YYYY>` | Montpellier |
| European Swing Dance Championships (ESDC) | `esdc_<YYYY>` | |
| Rock That Swing Festival (RTSF) | `rock_that_swing_<YYYY>` | Munich |
| Canadian Swing Championships (CSC) | `csc_<YYYY>` | Montreal |
| Montreal Swing Riot | `montreal_swing_riot_<YYYY>` | |
| Lindy Bout | `lindy_bout_<YYYY>` | Vancouver |
| Nevermore Jazz Ball | `nevermore_jazz_ball_<YYYY>` | St. Louis |
| Lindy Shock | `lindy_shock_<YYYY>` | Budapest |
| Dragon Swing | `dragon_swing_<YYYY>` | Kraków |
| Harlem (Vilnius) | `harlem_vilnius_<YYYY>` | Disambiguated from NYC Harlem |
| Australian Swing Dance Championships (ASDC) | `asdc_<YYYY>` | |

### Clip Filenames (`_clips/<clip_id>.md`)
- Always pass `--id-prefix <event_id>` to `scripts/add_playlist.py` so clip filenames stay cleanly scoped and never start with `YYYY-MM-DD-` (enforced by `validate_all_clips()` so `doc.slug` matches the filename stem 1:1).
- Never add `clip_id:` or `slug:` keys to `_clips/*.md` frontmatter.

---

## 3. Phased Event Indexing Roadmap (Oldest & Highest-Value First)

### Phase 0 — Backfill `event:` Tags on ~46 Existing Untagged Clips in `_clips/`

Start here to organize clips already in the repository without fetching any new videos.

**Already have matching `_events/*.md` pages:**
- `ilhc_2017`, `ilhc_2018`, `ilhc_2020`, `ilhc_2021`: 11 year-dated `ilhc_led_*` / `ilhc_2020_led_session_*` lecture and interview clips (plus 3 `ilhc_led_ilhc_legacy_series_*` clips to assign once event/year is confirmed):
  - `ilhc_2020_led_session_sugar_sullivan.md`
  - `ilhc_led_ilhc_2017_led_talk_legends_of_lindy_hop.md`
  - `ilhc_led_ilhc_2017_led_talk_panel_discussion_s.md`
  - `ilhc_led_ilhc_2018_led_talk_lana_turner_the_art.md`
  - `ilhc_led_ilhc_2018_led_talk_mickey_davidson_with.md`
  - `ilhc_led_ilhc_2018_led_talk_ryan_swift_jerry.md`
  - `ilhc_led_ilhc_2021_led_savoy_80th_panel.md`
  - `ilhc_led_ilhc_2021_live_stream_ryan_francois.md`
  - `ilhc_led_ilhc_2021_live_stream_sylvia_sykes.md`
  - `ilhc_led_virtual_ilhc_2020_led_session_ruth.md`
  - `ilhc_led_virtual_ilhc_2020_led_sessions_sugar.md`
  - Legacy series (verify year before tagging): `ilhc_led_ilhc_legacy_series_dawn_hampton.md`, `ilhc_led_ilhc_legacy_series_eleanor_watson.md`, `ilhc_led_ilhc_legacy_series_frankie_manning.md`
- `camp_hollywood_2020`: `first_stops_nils_bianca_tutorial.md`
- `sea_jam_2006`: `frankie_frida_seajam_2006.md`

**Ready once corresponding `_events/<event_id>.md` stubs are created:**
- **Harvest Moon Ball**: `1955_harvest_moon_ball_jitterbug_champions.md` (`harvest_moon_ball_1955`), `norma_harvest_moon.md`
- **Herräng**: `frankie_herrang_1992.md`, `frankie_frankie_flip_herrang_1993.md`, `dawn_herrang_1990s.md`, `frankie_angela_herrang_2005.md`, `frankie_swingen_anfaller.md`, `frankieinhisownwords_teaching_swing.md`, `adam_norma_herrang_trickeration.md`
- **Houston Lindyfest**: `frankie_frida_lindyfiest_2006.md` (`2006`), `frankie_dawn_lindyfest_2008.md` (`2008`), `norma_lindyfest_2010.md` (`2010`), `dawn_lindyfest_2012.md` (`2012`), `hlf2016_shim_sham.md` & `norma_lindyfest_2016.md` (`2016`)
- **Beantown**: `norma_beantown_2013.md` (`2013`), `beantown_2014_st_louis_shim_sham.md` (`2014`), `mamas_stew_beantown_2015.md` (`2015`), `norma_beantown_2016.md` (`2016`), `norma_beantown_2018.md` (`2018`)
- **Pre-2017 ILHC**: `ilhc2010_hat_trick_tranky.md` (`ilhc_2010`), `ilhc_2013_basket_toss.md` (`ilhc_2013`)
- **Frankie 95**: `after_seben_recreation_frankie95.md` (`frankie_95`)
- **Lindy Focus**: `lindy_focus_california.md` (`lindy_focus_2016`, Lindy Focus XV)
- **Other Festivals**: `savoycup2019_frankie.md` (`savoy_cup_2019`), `rtsf_2023_chester_whitmore_rock.md` (`rock_that_swing_2023`), `adam_norma_trickeration.md` (`asdc_2016`)
- **Additional untagged event clips spotted during scan (review during Phase 0/3)**: `ajw2013_doin_the_jive_at_the.md`, `breakwaway_2020_shim_sham.md`, `breakwaway_2020_trickeration.md`, `chester_whitmore_adventures_in.md` (Sugarville 2024)

> [!WARNING]
> **False-positive exclusion**: Do **not** tag 1943 film clips (`cab_calloway_geechy_joe.md`, `cab_calloway_stormy_weather_colorized.md`) as the modern `stormy_weather` festival.

---

### Phase 1 — Vintage & Defunct/Endangered Revival Archives (1930s – ~2013)

*Top priority: footage is frequently scattered across personal or archival YouTube accounts rather than active organization channels.*

- **Original-Era Contests & Exhibitions (1930s–1950s)**
  - **Harvest Moon Ball** (1935–1960s newsreels & TV spots)
  - **1939 New York World's Fair** (Savoy / Whitey's Lindy Hoppers archival footage)
- **1980s–1990s Early Revival Championships**
  - **American Swing Dance Championships** & **U.S. Open Swing Dance Championships** (expanding `american_swing_dance_championships_1993`)
  - **Catalina Swing Dance Festival / Catalina Classic** (1990s–2000s, Avalon Ballroom)
  - Backfill sparse early **Camp Hollywood (1998–2015)** years (currently only 1–5 clips per year)
- **Defunct Flagship Lindy Championships (1998–2013)**
  - **ULHS — Ultimate Lindy Hop Showdown (2001–2013)** (Minneapolis & New Orleans eras)
  - **ALHC — American Lindy Hop Championships (1998–2013)** (NYC; expanding beyond the 1 clip in `alhc_2007`)
  - **Frankie Manning Birthday Festivals**: **Frankie 85** (1999), **Frankie 90** (2004), **Frankie 95** (2009), plus additional **Frankie 100** (2014) footage

---

### Phase 2 — Early & Complete Multi-Decade Runs of Ongoing Flagship Events (Oldest Years First)

- **Early ILHC (2008–2016)** (fills the 9-year gap before `ilhc_2017`, plus sparse `ilhc_2025` which currently has 7 clips)
- **Herräng Dance Camp** (1980s–present; prioritize 1980s–2000s elder interviews, classes, demos, and Friday Night Cabarets first)
- **Houston Lindyfest / Lone Star Championships** (2000s–present)
- **Beantown Camp** (2000s–present; elder Q&As, Beantown Bounce, demos, contests)
- **Lindy Focus** (early 2000s–present; New Year's contests, showcases, live big-band sets)
- **Camp Jitterbug** (2000s–present; Seattle contests & legend panels)
- **The Snowball** (mid-2000s–present; Stockholm)
- **European Swing Dance Championships (ESDC)** (2000s–2010s) & **Savoy Cup** (Montpellier)

---

### Phase 3 — Modern Regional & International Festival Archives

- **Core requested list**:
  - **Midwest Lindy Fest (MWLF)**
  - **Stormy Weather Jazz Festival**
  - **Swing Out New Hampshire (SONH)**
  - **Camp Swing It (CSI)** (+ additional **Korean Lindy Hop Championships** years)
- **Additional high-value archives**:
  - North America: **Canadian Swing Championships (CSC)**, **Montreal Swing Riot**, **Lindy Bout**, **Nevermore Jazz Ball**, **Uptown Swingout**, **PittStop Lindy Hop**, **Hot Rhythm Holiday**, **Stompology**
  - Europe: **Rock That Swing Festival (RTSF)**, **Lindy Shock**, **Dragon Swing**, **Harlem (Vilnius)**
  - Asia-Pacific: **Australian Swing Dance Championships (ASDC)**

---

## 4. High-Confidence Title & Description Tagging Plan

### A. Immediate Zero-Code Workflow (Using Existing Scripts)

1. **Import playlist(s) via YouTube Data API v3** (uses `YOUTUBE_API_KEY` from env or `~/.config/lindycollection/config.yaml`):
   ```bash
   python3 scripts/add_playlist.py "<PLAYLIST_ID_OR_URL>" \
     --event <event_id> \
     --create-event \
     --id-prefix <event_id> \
     --clip-type competition \
     --yes
   ```
2. **Batch-cache YouTube descriptions** (50 videos per 1 quota unit):
   ```bash
   python3 scripts/tag_clips.py sync --event <event_id> --fetch-yt
   ```
3. **Run deterministic Rung-1 proposers** (`--escalate none`, 0 LLM tokens, <1s):
   ```bash
   python3 scripts/tag_clips.py propose --topic people --event <event_id>
   python3 scripts/tag_clips.py propose --topic routines --event <event_id>
   python3 scripts/tag_clips.py propose --topic music --event <event_id>
   ```
   - `people`: flags `tier="high_confidence"` for `full_names_in_title` (`0.96`) and `full_names_in_description` (`0.93`), plus fuzzy `typo_warnings` against `_people/`.
   - `routines`: flags `tier="high_confidence"` (`0.92`) for exact routine names (e.g., `Shim Sham`, `Trickeration`, `Big Apple`, `Tranky Doo`, `Mama's Stew`, `California Routine`, `First Stops`).
   - `music`: parses YouTube `"Music in this video"` credits and explicit `Song:` / `Music:` / `Band:` / `Live music by:` lines.
4. **Review, accept green high-confidence proposals, apply & verify**:
   ```bash
   python3 scripts/tag_clips.py review --event <event_id>
   # Click "Bulk Accept Green" after checking for typo warnings, then apply:
   python3 scripts/tag_clips.py apply --event <event_id>
   python3 scripts/precompute_data.py
   ghrocker . --build-only --mode non-interactive
   ```

---

### B. Implemented Script Enhancements for Faster, Safer High-Confidence Landing

*(All 5 items below plus automated PR tag audit comments are now implemented.)*

1. **Channel Playlist & Uploads Discovery CLI (`scripts/discover_event_videos.py`)** — Done
   - Uses `channels.list`, `playlists.list`, and `playlistItems.list` (`1 quota unit / 50 videos`) instead of `search.list` (100 units) to discover playlists and uploads by regex/year and output `table`, `json`, `yaml`, or ready-to-run `commands`.
2. **Persist `yt_metadata` on Import (`scripts/youtube_api.py`, `scripts/tagging/db.py`, `scripts/clip_utils.py`, `scripts/add_playlist.py`, `scripts/add_clip.py`)** — Done
   - Caches YouTube descriptions, channels, durations, and chapters directly into `.tagging/workspace.sqlite3` during `add_playlist.py` / `add_clip.py` with zero extra API calls (opt out with `--no-cache-metadata`).
3. **Deterministic `--clip-type auto` Inference (`scripts/tagging/clip_type_rules.py`, `scripts/clip_utils.py`)** — Done
   - Infers unambiguous `clip_type` values (`interview`, `recap`, `tutorial`, `competition`, `performance`, `social`) from title keywords and leaves ambiguous titles unset.
4. **Expanded Event/Division Noise Stripping & Acronym Formatting (`scripts/tagging/topics/people.py`, `scripts/clip_utils.py`)** — Done
   - Expanded `COMPOUND_NON_PERSON_PHRASES`, `EVENT_AND_DIVISION_NOISE_RE`, `_TRAILING_DIVISION_TAIL_RE` (preserving real dancer names like `Catalina` and `Frankie Manning`), and `UPPERCASE_ACRONYMS`.
5. **Worktree-to-Default-Checkout Proposal Handoff (`scripts/tagging/db.py`, `tag_clips.py handoff`)** — Done
   - Adds a `staged_proposals` table (migrated cleanly in `user_version = 2`) so `yt_metadata`, `gemini_cache`, and `pending` proposals collected while importing untagged event clips in a worktree can be merged directly into the default checkout's Review Studio without overwriting existing reviewed decisions or losing proposals for not-yet-merged clips.

---

## 5. Execution Status & Remaining Queue

### Completed (Wave 1 + Wave 2 — Untagged Clips & Local Proposals Staged)

All imported clips below are committed **untagged** (`body=""`, `event:` + inferred `clip_type:` only; zero `_people/`, `_songs/`, or `_bands/` stubs modified on disk). All deterministic `pending` proposals (`people`, `routines`, `music`, `jazz`) and `7,797` cached YouTube descriptions are staged locally in `.tagging/workspace.sqlite3` ready for `python3 scripts/tag_clips.py handoff` after merging.

- [x] **Phase 0 backfill**: Tagged `event:` (and inferred `clip_type:` where unset) on 34 existing dated clips across Harvest Moon Ball 1955, Herräng 1992/1993/2005, Houston Lindyfest 2006–2016, Beantown 2013–2018, ILHC 2010/2013/2017–2021, Frankie 95, Sea Jam 2006, Camp Hollywood 2020, Savoy Cup 2019, RTSF 2023, and ASDC 2016.
- [x] **ULHS — Ultimate Lindy Hop Showdown**: 94 clips across 6 events (`2004`–`2008`, `2014`).
- [x] **ALHC — American Lindy Hop Championships**: 140 clips across 17 events (`1998`–`2017`).
- [x] **Frankie 95 & 100**: 11 clips (`frankie_95`, `frankie_100`).
- [x] **Camp Jitterbug & Lindy on the Rocks**: `camp_jitterbug_2007` (5), `lindy_on_the_rocks_2010` (9).
- [x] **Camp Hollywood**: 932 clips across 27 events (`1998`–`2026`, including `2016` backfill).
- [x] **ILHC (Main + Regional)**: `ilhc` 1,861 clips (`2008`–`2026`), `ilhc_europe` 306 clips (`2022`–`2026`), `ilhc_latin_america` 47 clips (`2023`–`2024`), `ilhc_asia` 23 clips (`2025`).
- [x] **Houston Lindyfest / Lone Star Championships**: 497 clips across 18 events (`2006`–`2026`).
- [x] **Beantown Camp**: 355 clips across 15 events (`2010`–`2026`).
- [x] **Herräng Dance Camp**: 174 clips across 16 events (`1992`–`2025`).
- [x] **The Snowball**: 256 clips across 8 events (`2015`–`2024`).
- [x] **Midwest Lindy Fest (MWLF)**: 167 clips across 11 events (`2009`–`2019`). *(Note: `MWLF 2012: Invitational Jack & Jill contest` entries were private on YouTube and skipped.)*
- [x] **Swing Out New Hampshire (SONH)**: 114 clips across 11 events (`2013`–`2025`).
- [x] **Savoy Cup (+ Asia)**: `savoy_cup` 843 clips (`2016`–`2026`), `savoy_cup_asia` 127 clips (`2024`–`2025`).
- [x] **Camp Swing It & KLHC**: `camp_swing_it` 172 clips (`2011`–`2025`), `korean_lindy_hop_championships` 561 clips (`2011`–`2026`).
- [x] **Rock That Swing Festival (RTSF)**: 886 clips across 19 events (`2006`–`2026`).
- [x] **Lindy Bout**: 211 clips across 9 events (`2013`–`2023`).
- [x] **Montreal Swing Riot & CSC**: `montreal_swing_riot` 122 clips (`2012`–`2025`), `csc_2015` (1).
- [x] **Already covered on `origin/gh-pages`**: Lindy Focus (540 clips, `2011`–`2025`), Stompology (233 clips, `2009`–`2024`), Swingin' at the Savoy (40 clips, `2017`–`2026`).

### Remaining Unindexed Archives (No Verified Official Channel Found Yet)

- [ ] **Vintage / Historical**: Additional Harvest Moon Ball newsreels (1935–1960s), 1939 New York World's Fair, Catalina Swing Dance Festival / Classic, Frankie 85 (1999) & Frankie 90 (2004).
- [ ] **Regional & European Festivals**: Stormy Weather Jazz Festival, European Swing Dance Championships (ESDC), Nevermore Jazz Ball, Lindy Shock, Dragon Swing, Harlem (Vilnius), Uptown Swingout, PittStop Lindy Hop, Hot Rhythm Holiday, Canadian Swing Championships (additional years), Australian Swing Dance Championships (additional years).
- [ ] **Review & Apply on Default Checkout**: Run `python3 scripts/tag_clips.py handoff` after finishing in-progress tagging on the default checkout, then review and apply the staged `pending` proposals inside the standard Tagging Studio (`python3 scripts/tag_clips.py review`).
