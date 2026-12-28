# Multi-Topic Local Video Triage & Tagging Guide (`scripts/tag_clips.py`)

This guide documents the local, re-entrant workflow for triaging, validating, and reviewing tags across video clips in `www.lindycollection.com`—supporting **`people`**, **`music`** (combined **`song`** + polymorphic **`performers`** detection across `_people` musicians and `_bands` ensembles), **`aerials`**, **`jazz`**, **`routines`**, **`historical_clips`**, and **`events`** in any order.

> [!IMPORTANT]
> **Human-in-the-Loop Content Policy (`AGENTS.md`)**: Automated proposers and Gemini checks never modify `_clips/*.md`, `_people/*.md`, `_songs/*.md`, or `_bands/*.md` directly. All proposals live in a gitignored SQLite workspace (`.tagging/workspace.sqlite3`) until a human reviews them and runs `apply`, which writes strictly through [`.github/scripts/parse_submission.py`](../.github/scripts/parse_submission.py) (`apply_segments_and_stubs_payload`). `_bands/` and `_songs/` start empty (`.gitkeep` only), and every automated stub is strictly **frontmatter-only** (`body=""`) with all Gemini reasoning/evidence stripped.

---

## 1. Architecture & Where Data Lives

The tool separates **published clip state**, **shared contributor knowledge**, and **local in-progress review state** so you can pause and resume at any time—or hand off across machines and contributors via Git without merge conflicts:

| Layer | Path | Git Tracked? | Purpose |
| :--- | :--- | :---: | :--- |
| **1. Clip & Entity Frontmatter** | `_clips/<clip_id>.md`, `_people/<person_id>.md`, `_songs/<song_id>.md`, `_bands/<band_id>.md` | **Yes** | Published tags (`people`, singular `song` & polymorphic `performers: [...]` on clips or segments, `segments`, etc.), band `people:` member references (bare IDs or `{id, role}` mappings, plus optional inverse `bands:` on `_people/*.md`), and per-topic `review_status`. Enforces strict cross-collection uniqueness between `_people` and `_bands`. |
| **2. Shared Learning Tables** | `scripts/tagging/data/{people_aliases.yml, partnerships.yml, topic_rules.yml, music_aliases.yml}` | **Yes** *(excluded from Jekyll `_site/`)* | Deterministically sorted YAML files storing human-confirmed dancer and song/performer aliases and kinds (`music_aliases.yml`: `song_aliases`, `performer_aliases`, `performer_kinds`, `display_names`), dance partnerships, and move confusion/exclusion rules. |
| **3. Local Operational Workspace** | `.tagging/workspace.sqlite3` | **No** *(gitignored)* | Stdlib SQLite database (WAL mode) caching YouTube descriptions, Gemini API responses, 48h File URIs, and unapplied review proposals. |

### Frontmatter `review_status` Specification
Each `_clips/<clip_id>.md` file can track review completeness independently per topic:

```yaml
review_status:
  people: complete     # Allowed values: partial | complete (unset = unreviewed)
  music: complete
  aerials: partial
```

- **Unset / omitted (`unreviewed`)**: Default for untouched clips (setting a topic back to `unreviewed` omits that key so frontmatter stays clean).
- **`partial`**: Some tags for this topic were added, while known unknowns remain (e.g., 1 of 2 dancers identified, 2 of 3 aerials tagged while 1 uncataloged move was deferred, or performing band identified while song remains unknown / multi-song medley only partially identified).
- **`complete`**: Topic has been fully reviewed—including clips verified to have **0 tags** for that topic (e.g., a Strictly/Draw clip confirmed to have 0 aerials with `review_status: {aerials: complete}`, or a spoken interview confirmed to have no music with `review_status: {music: complete}`). Note: team performances (`Open Team`, `Youth Team Showcase`, etc.) are automatically left `unreviewed` / deferred for `people` triage rather than proposed as `None` so full team rosters can be captured later.

---

## 2. Standard Workflow & CLI Reference

Every step runs through one command: **`python3 scripts/tag_clips.py`**.

### Step 1: Check Archive or Event Progress (`status`)
Running `tag_clips.py` with no arguments (or `status`) auto-initializes `.tagging/workspace.sqlite3` from `_clips/*.md` and prints the multi-topic matrix plus the suggested next command:

```bash
python3 scripts/tag_clips.py
python3 scripts/tag_clips.py status --event ilhc_2022
```

### Step 2: (Optional) Cache YouTube Descriptions (`sync --fetch-yt`)
Many first-name-only competition titles (`ILHC 2019`–`2026`, `Camp Hollywood 2019`–`2026`) list full dancer names in the YouTube description.
- **Recommended (`YOUTUBE_API_KEY`)**: When `YOUTUBE_API_KEY` is exported (or saved once in `~/.config/lindycollection/config.yaml` under `youtube_api_key`, or passed via `--youtube-api-key`), `sync --fetch-yt` and the Review Studio's **`📥 YT Desc (50 · API)`** button batch-fetch 50 videos per HTTP call via the official **YouTube Data API v3** with zero `yt-dlp` scraping or bot-flag risk.
- **Fallback (`yt-dlp`)**: When no API key is configured, Review Studio displays a reminder banner (with an optional session key input) and falls back to polite `yt-dlp` pacing (`--sleep 2.0` default, opportunistically using `~/yt-cookies.txt` or `--cookies PATH`; pass `--no-cookies` to disable), circuit-breaking immediately if YouTube rate-limits the connection:

```bash
# Official YouTube Data API v3 (50 videos/request, 0 scraping):
YOUTUBE_API_KEY="..." python3 scripts/tag_clips.py sync --event ilhc_2022 --fetch-yt

# Or polite yt-dlp fallback:
source ../lcvenv/bin/activate
python3 scripts/tag_clips.py sync --event ilhc_2022 --fetch-yt
```

#### How to Get & Save a Free `YOUTUBE_API_KEY` (YouTube Data API v3)
YouTube Data API v3 includes a **free 10,000-unit daily quota** (`videos.list` and `playlistItems.list` cost **1 unit per 50 videos**, enough for ~500,000 video lookups/day with no billing charge):

1. **Create or select a project** in the [Google Cloud Console](https://console.cloud.google.com/) (see the official [YouTube Data API v3 Getting Started guide](https://developers.google.com/youtube/v3/getting-started)).
2. **Enable the API**: Open [YouTube Data API v3 in the Google Cloud API Library](https://console.cloud.google.com/apis/library/youtube.googleapis.com) and click **Enable**.
3. **Create & restrict an API key**:
   - Open [APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials) and click **+ Create Credentials → API key**.
   - Click **Edit API key** (or **Restrict key**), scroll to **API restrictions**, select **Restrict key**, check **YouTube Data API v3**, and click **Save**.
4. **Save the key once on your machine** so `tag_clips.py`, Review Studio (including the `systemd --user` LAN service), `add_clip.py`, and `add_playlist.py` all pick it up automatically across terminals and Git worktrees:
   ```bash
   mkdir -p ~/.config/lindycollection
   chmod 700 ~/.config/lindycollection
   cat > ~/.config/lindycollection/config.yaml <<'EOF'
   youtube_api_key: "AIzaSyYOUR_KEY_HERE"
   EOF
   chmod 600 ~/.config/lindycollection/config.yaml
   ```
   *(Official references: [Getting Started](https://developers.google.com/youtube/v3/getting-started) · [videos.list Reference](https://developers.google.com/youtube/v3/docs/videos/list) · [Quota Calculator](https://developers.google.com/youtube/v3/determine_quota_cost))*

### Step 3: Generate Topic Proposals (`propose`)
Run any topic (`people`, `music`, `aerials`, `jazz`, `routines`, `historical_clips`, `events`) at your desired escalation rung. Re-running `propose` never overwrites proposals you have already accepted, edited, or rejected in SQLite:

```bash
# 1. Offline metadata + corpus matching (0 API tokens, <1s):
python3 scripts/tag_clips.py propose --topic people --event ilhc_2017
python3 scripts/tag_clips.py propose --topic people --event ilhc_2022
python3 scripts/tag_clips.py propose --topic routines
python3 scripts/tag_clips.py propose --topic music   # Queues all unreviewed clips & parses YT "Music in this video" credits

# 2. Search official event websites & posted competition results via Gemini Google Search grounding (no video upload):
GEMINI_API_KEY="..." python3 scripts/tag_clips.py propose --topic people --event ilhc_2022 --escalate web --limit 20

# 3. Escalate unresolved first-name clips to Gemini 4 Hydrogen video + posted event competition results:
GEMINI_API_KEY="..." python3 scripts/tag_clips.py propose --topic people --event ilhc_2022 --escalate video

# 4. Propose aerial segments (gemini-decision-1 pre-filter -> 2 FPS window locator -> 6 FPS zoomed classifier):
GEMINI_API_KEY="..." python3 scripts/tag_clips.py propose --topic aerials --event ilhc_2022 --escalate video --limit 15

# 5. Detect Song + Performers per clip (whole clip or multi-segment) via Gemini 4 Hydrogen (audio + 0.2 fps frames + Google Search):
GEMINI_API_KEY="..." python3 scripts/tag_clips.py propose --topic music --event ilhc_2022 --escalate video --limit 15
```

### Step 4: Review in the Browser Studio (`review`)
Launch the local Review Studio (`http://127.0.0.1:8765`), which reads/writes directly to `.tagging/workspace.sqlite3`. Whenever a clip has a backed-up video in `./backup/` (automatically discovered across Git worktrees, `LINDY_BACKUP_DIR`, or `--backup-dir PATH`), the docked player streams it directly via an **HTML5 `<video>` HTTP byte-range stream** (avoiding browser third-party YouTube iframe cookie/bot prompts and lazy-loading `youtube.com/iframe_api` only when needed) with a **`💾 Local ⇄ YT`** toggle. While Review Studio (or `python3 scripts/backup_clips.py --serve`) is running on `127.0.0.1:8765`, local Jekyll previews at `http://localhost:4000` (clip pages, Segment Editor, Routine Sync Calibrator, and Synchronized Practice) also automatically play backed-up videos locally via `assets/js/local-backup-player.js`:

```bash
python3 scripts/tag_clips.py review --topic people --event ilhc_2022 --open
# Or point explicitly to a shared backup folder on another drive:
python3 scripts/tag_clips.py review --backup-dir /path/to/backup --topic people
```

- **Switch Topics Live**: Click `🧑 People`, `🎵 Music`, `🤸 Aerials`, `🎷 Solo Jazz`, `📋 Routines`, `🎞️ Historical Clips`, or `📅 Events` in the top bar at any time—including browsing `Unreviewed Clips` or `◐ Partial Clips` directly for manual tagging.
- **Non-Overlapping Background Batches & `⏳ In Process` Tab**: Click **`🌐 Web (+15)`** or **`✨ Video (+15)`** in the top bar (click multiple times to enqueue additional 15-clip batches with zero overlap) and monitor running, queued, and completed jobs in the **`⏳ In Process`** tab while continuing to review clips at full speed.
- **Keyboard Shortcuts**:
  - `J` / `K` (or `↓` / `↑`): Move between clips
  - `Space`: Load clip (or loop `[start, end]` aerial/move/song window) in the docked player (`1x`, `0.5x`, `0.25x` speed buttons, `[` / `]` live timestamp capture)
  - `A`: Accept & mark topic **`complete`**
  - `P`: Accept & mark topic **`partial`**
  - `N`: Confirm **0 tags / N/A** for this topic & mark **`complete`** (e.g., `review_status.music: complete` on a no-music interview)
  - `E`: Open inline editor with Tab-completing multi-line inputs (unified whole-clip or multi-segment `🎵 Song` + `🎤/🎺 Performers` editor on `🎵 Music` cards)
  - `R`: Reject erroneous automated proposal (records exclusion rule in `topic_rules.yml`)
- **Live Feedback Loop**: Confirming or editing a 2-dancer pair immediately updates `people_aliases.yml` and `partnerships.yml` and auto-upgrades pending first-name sibling clips in SQLite; confirming or editing `music` updates `music_aliases.yml` (`song_aliases`, `performer_aliases`, `performer_kinds`, `display_names`).

### Step 5: Apply Approved Decisions to Repository (`apply`)
Preview or write all approved tags, frontmatter-only `_people/*.md` / `_songs/*.md` / `_bands/*.md` stubs (`body=""`), and `review_status` updates to disk (either via the **💾 Apply Approved** button in the Review Studio or via CLI):

```bash
# Dry-run validation in a temporary sandbox without modifying repo files:
python3 scripts/tag_clips.py apply --event ilhc_2022 --dry-run

# Write changes to _clips/*.md, _people/*.md, _songs/*.md, and _bands/*.md:
python3 scripts/tag_clips.py apply --event ilhc_2022
```

Before committing, run the standard pre-commit Jekyll build check per [`AGENTS.md`](../AGENTS.md):

```bash
source ../lcvenv/bin/activate
python3 scripts/precompute_data.py
ghrocker . --build-only --mode non-interactive
```

### Bulk Event Discovery & Worktree Proposal Handoff

- **Discover channel playlists & uploads** (low-quota Data API v3; avoids 100-unit `search.list`):
  ```bash
  python3 scripts/discover_event_videos.py "@ChannelHandle" --query "ulhs" --year 2001-2013 --event-series ulhs --scan-uploads --format commands
  ```
- **Import untagged playlists with automatic `clip_type` inference & zero-extra-call description caching**:
  ```bash
  python3 scripts/add_playlist.py "<PLAYLIST_ID>" --event ulhs_2007 --create-event --id-prefix ulhs_2007 --clip-type auto --yes
  ```
- **Hand off staged proposals to your default checkout's Review Studio** (never overwrites existing reviewed/edited/applied proposals on the target; proposals for clips not yet checked out on the target stay in `staged_proposals` and auto-promote on the next `sync` / `review` after merging):
  ```bash
  python3 scripts/tag_clips.py handoff --dry-run
  python3 scripts/tag_clips.py handoff
  ```

---

## 3. Combined Song + Performers (`--topic music`) Clip-by-Clip Recognition & Review

`song` is a singular characteristic of a clip (`global.song`) or timestamped segment (`segments[*].song`), and **`performers:`** is a list of unique performer slugs drawn from **both** `_people/` (`categories: [musician]` for soloists/vocalists/duets) and `_bands/` (for ensembles/orchestras/choirs). Names and IDs are enforced unique across `_people/` and `_bands/`, and `performers:` never pollutes dancers' **Dance Partners**. Music triage runs as a single combined **`music`** review workflow (`scripts/tagging/topics/music.py` + `scripts/tagging/gemini.py`) presenting **one card per clip**:

1. **Rung 1 — Clip-by-Clip Queue Seeding & Zero-Token YouTube Description Parsing (`--escalate none`)**:
   - Iterates through all unreviewed playable clips (`youtube_id` or `./backup/` file) so every clip is planned for music review (`{clip_id}:music`).
   - Parses cached `yt_description` for YouTube's auto-generated **`"Music in this video"`** block (`Song` / `Artist` pairs) and explicit credit lines (`Music:`, `Song:`, `Tune:`, `Band:`, `Music by ...`, `Live music by ...`, `Performed by ...`), splitting duets/features cleanly while keeping ensemble names like `Count Basie & His Orchestra` intact.
   - Single-song description matches emit a `whole_clip` proposal (`global: {song, performers}` + `new_stubs`), multi-song description lists attach `yt_music_hints` for timestamp segmentation, and clips without description credits are queued in `needs_escalation` ready for **`✨ Video (+15)`** batches or manual review.
2. **Rung 3 — Single-Pass `gemini-4-hydrogen` Audio + Visual Recognition (`--escalate video`)**:
   - Calls `GeminiValidator.recognize_music_in_video()` using `gemini-4-hydrogen` with full `"audio"` + sparse `0.2 fps` `"frames"` + Google Search grounding (and any `start_time`/`end_time` bounds from `_clips/<clip_id>.md`), cached under `clip_id|music|v2|<model>` in `.tagging/workspace.sqlite3`.
   - Returns `has_music`, `is_multi_song`, `performance_type` (`recorded` / `live` / `unknown`), `heard_lyrics_or_mc`, `arrangement_cue`, grounding citations, `performers: [{name, kind: "person"|"band", matched_id}]`, and independent `song_confidence` and `performers_confidence` (`0.0`–`1.0`)—strictly avoiding guessing uncertain cover performers.
   - Non-music interviews (`has_music: false`) upgrade `{clip_id}:music` to `verify_empty` (`review_status: {music: complete}`).
3. **Whole-Clip vs. Multi-Segment Pairing on One Card**:
   - **Single-song clips**: Stages singular `global.song` when `song_confidence >= 0.55` and `global.performers` when `performers_confidence >= 0.65` (`gemini_verified` when `song_confidence >= 0.82` and any staged performers have `performers_confidence >= 0.78`; otherwise `needs_escalation`). Uncertain performers stay unstaged in `performer_candidates` as 1-click **`+ Add <Performer>`** chips.
   - **Multi-song clips (`multi_segment`)**: Keeps all detected `{id, start_time, end_time, song, performers}` segments together on that single clip card (`{clip_id}:music`), pairing each song directly with its performers and providing a per-segment **`▶ M:SS – M:SS`** loop button in the Review Studio.
4. **Unified `🎵 Music` Review Studio Controls & `music_aliases.yml` Learning**:
   - **`🎵 Music` Review Cards**: Display whole-clip `🎵 Song` + `🎺`/`🎤` performer pills (with 1-click **`⇄ Band`** / **`⇄ Musician`** stub-type toggles on new performer stubs) or the full list of timestamped `(start–end, 🎵 Song, performers)` segments (with per-segment **`✎`** edit, **`✕`** remove, and **`+ Add Segment`** controls directly on the card), the evidence strip (`📀 Recorded` / `🎤 Live Band`, confidence percentages, arrangement/MC cues, `Source ↗`), quick-swap alternative chips, **`+ Add <Performer>`**, **`⏱ + Add Song Segment`**, and **`✕ Clear Performers (keep Song)`**.
   - **Cross-Collection Live Fuzzy Duplicate Warnings**: Near-duplicate spellings across on-disk `_people/`, `_bands/`, and `_songs/` catalogs and queued batch approvals surface a 1-click **`Use <Canonical Title>`** button.
   - **Full-Width Unified Inline Editor (`E`)**:
     - Switch between **`🎵 Whole-Clip Music`** (`🎵 Song` with `✕` clear + `▾` browse-all catalog dropdown, `🎤/🎺 Performers` multi-line stack where `Tab` completes catalog entries and `Enter` adds custom typed performers line-by-line) and **`⏱ Song Segments (N)`** (`+ Add Segment`, `+ Add at Player Time`, `⇅ Sort by Time`, per-row `+ Below` / `✕ Remove` down to 0 segments, live `[` / `]` player timestamp capture, and `▶` segment loop preview). Clicking **`✓ Complete (A)`** or **`◐ Partial (P)`** while the editor is open automatically saves and approves open edits. Band membership belongs in a separate band review process rather than the clip music review UI.
   - **Alias Persistence**: Accepting or revising `music` proposals updates `song_aliases`, `performer_aliases`, `performer_kinds`, and `display_names` in `scripts/tagging/data/music_aliases.yml` deterministically for future clips.

---

## 4. Connecting Remotely to a Headless Machine on Your Local Network

When this repository lives on a headless Linux box on your home/office LAN, you have three built-in ways to open the Review Studio from your laptop, desktop, or tablet browser:

### Option A: Direct Token-Protected LAN Mode (`review --lan`)
Run `review --lan` over SSH on the headless machine:

```bash
python3 scripts/tag_clips.py review --lan --topic people --event ilhc_2022
```

What `--lan` does automatically:
1. Binds `0.0.0.0:8765` and discovers the machine's active LAN/Tailscale IPv4 addresses and `<hostname>.local` mDNS address.
2. Generates (or reuses) a secret access token in `.tagging/studio_token` (`chmod 600`) and prints ready-to-open URLs:
   `http://192.168.x.y:8765/?token=<TOKEN>`
3. When you open that link once on your laptop/tablet, the server sets a 30-day `HttpOnly; SameSite=Lax` session cookie and `303`-redirects to clean `http://192.168.x.y:8765/` (so you can bookmark it cleanly and your token is never leaked in `Referer` headers to embedded YouTube iframes), while blocking unauthenticated LAN clients and cross-origin POST requests.
   *(Use `--rotate-token` anytime to invalidate previous browser cookies and issue a new token.)*

> [!TIP]
> **If your headless machine runs UFW firewall**, allow TCP port `8765` from your local private subnet only:
> ```bash
> sudo ufw allow from 192.168.0.0/16 to any port 8765 proto tcp
> # (or 10.0.0.0/8 / 172.16.0.0/12 / tailscale0 depending on your LAN subnet)
> ```

### Option B: Persistent Background Service (`systemd --user`)
If you want the Review Studio to stay online in the background even after you close your SSH session (or across reboots), install the user-level systemd service (no `sudo` required):

```bash
# Install & start ~/.config/systemd/user/lindy-tagging-studio.service:
python3 scripts/tag_clips.py service install

# Optional (run once on the headless host so user services survive SSH logout & reboot):
loginctl enable-linger "$USER"

# Print your current token-authenticated LAN URL(s) anytime:
python3 scripts/tag_clips.py service url

# Check status or remove the background service later:
python3 scripts/tag_clips.py service status
python3 scripts/tag_clips.py service uninstall
```

### Option C: SSH Port Forwarding (Zero Firewall Changes)
If you prefer keeping the server bound strictly to loopback (`127.0.0.1`) without exposing port `8765` on the LAN:

1. On the headless machine:
   ```bash
   python3 scripts/tag_clips.py review
   ```
2. On your laptop/desktop:
   ```bash
   ssh -N -L 8765:127.0.0.1:8765 <your-user>@<headless-host-ip>
   ```
3. Open `http://localhost:8765/` in your local browser.

---

## 5. Follow-Up & Potential Duplicate Notes

Potential dancer name spelling variants or duplicate stubs spotted across events that need human verification before merging are tracked in [`docs/TAGGING_FOLLOWUPS.md`](TAGGING_FOLLOWUPS.md).


