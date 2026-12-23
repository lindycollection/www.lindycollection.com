# Multi-Topic Local Video Triage & Tagging Guide (`scripts/tag_clips.py`)

This guide documents the local, re-entrant workflow for triaging, validating, and reviewing tags across video clips in `www.lindycollection.com`—supporting **`people`**, **`aerials`**, **`jazz`**, **`routines`**, **`historical_clips`**, and **`events`** in any order.

> [!IMPORTANT]
> **Human-in-the-Loop Content Policy (`AGENTS.md`)**: Automated proposers and Gemini checks never modify `_clips/*.md` or `_people/*.md` directly. All proposals live in a gitignored SQLite workspace (`.tagging/workspace.sqlite3`) until a human reviews them and runs `apply`, which writes strictly through [`.github/scripts/parse_submission.py`](../.github/scripts/parse_submission.py) (`apply_segments_and_stubs_payload`).

---

## 1. Architecture & Where Data Lives

The tool separates **published clip state**, **shared contributor knowledge**, and **local in-progress review state** so you can pause and resume at any time—or hand off across machines and contributors via Git without merge conflicts:

| Layer | Path | Git Tracked? | Purpose |
| :--- | :--- | :---: | :--- |
| **1. Clip Frontmatter & `review_status`** | `_clips/<clip_id>.md`, `_people/<person_id>.md` | **Yes** | Published tags (`people`, `segments`, etc.) plus per-topic `review_status` (`partial` or `complete`; `unreviewed` when unset). |
| **2. Shared Learning Tables** | `scripts/tagging/data/{people_aliases.yml, partnerships.yml, topic_rules.yml}` | **Yes** *(excluded from Jekyll `_site/`)* | Deterministically sorted YAML files storing human-confirmed name aliases, dance partnerships, and move confusion/exclusion rules. |
| **3. Local Operational Workspace** | `.tagging/workspace.sqlite3` | **No** *(gitignored)* | Stdlib SQLite database (WAL mode) caching YouTube descriptions, Gemini API responses, 48h File URIs, and unapplied review proposals. |

### Frontmatter `review_status` Specification
Each `_clips/<clip_id>.md` file can track review completeness independently per topic:

```yaml
review_status:
  people: complete     # Allowed values: partial | complete (unset = unreviewed)
  aerials: partial
```

- **Unset / omitted (`unreviewed`)**: Default for untouched clips (setting a topic back to `unreviewed` omits that key so frontmatter stays clean).
- **`partial`**: Some tags for this topic were added, while known unknowns remain (e.g., 1 of 2 dancers identified, or 2 of 3 aerials tagged while 1 uncataloged move was deferred).
- **`complete`**: Topic has been fully reviewed—including clips verified to have **0 tags** for that topic (e.g., a Strictly/Draw clip confirmed to have 0 aerials with `review_status: {aerials: complete}`). Note: team performances (`Open Team`, `Youth Team Showcase`, etc.) are automatically left `unreviewed` / deferred for `people` triage rather than proposed as `None` so full team rosters can be captured later.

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
Many first-name-only competition titles (`ILHC 2019`–`2026`, `Camp Hollywood 2019`–`2026`) list full dancer names in the YouTube description. `sync --fetch-yt` (and the **`📥 YT Desc (15)`** button in the Review Studio) automatically uses `~/yt-cookies.txt` when present (or an explicit `--cookies PATH` / `YT_COOKIES_FILE` env var; pass `--no-cookies` to disable) and caches descriptions incrementally into SQLite (`Ctrl+C` safe; resumes where it left off):

```bash
source ../lcvenv/bin/activate
python3 scripts/tag_clips.py sync --event ilhc_2022 --fetch-yt
# Or specify an explicit Netscape cookies file:
python3 scripts/tag_clips.py sync --event ilhc_2022 --fetch-yt --cookies ~/yt-cookies.txt
```

### Step 3: Generate Topic Proposals (`propose`)
Run any topic (`people`, `aerials`, `jazz`, `routines`, `historical_clips`, `events`) at your desired escalation rung. Re-running `propose` never overwrites proposals you have already accepted, edited, or rejected in SQLite:

```bash
# 1. Offline metadata + _people corpus partial matching + partnership graph (0 API tokens, <1s):
python3 scripts/tag_clips.py propose --topic people --event ilhc_2017
python3 scripts/tag_clips.py propose --topic people --event ilhc_2022
python3 scripts/tag_clips.py propose --topic routines

# 2. Search official event websites & posted competition results via Gemini Google Search grounding (no video upload):
GEMINI_API_KEY="..." python3 scripts/tag_clips.py propose --topic people --event ilhc_2022 --escalate web --limit 20

# 3. Escalate unresolved first-name clips to Gemini 4 Hydrogen video + posted event competition results:
GEMINI_API_KEY="..." python3 scripts/tag_clips.py propose --topic people --event ilhc_2022 --escalate video

# 4. Propose aerial segments (gemini-decision-1 pre-filter -> 2 FPS window locator -> 6 FPS zoomed classifier):
GEMINI_API_KEY="..." python3 scripts/tag_clips.py propose --topic aerials --event ilhc_2022 --escalate video --limit 15
```

### Step 4: Review in the Browser Studio (`review`)
Launch the local Review Studio (`http://127.0.0.1:8765`), which reads/writes directly to `.tagging/workspace.sqlite3`. Whenever a clip has a backed-up video in `./backup/`, the docked player streams it directly via an **HTML5 `<video>` HTTP byte-range stream** (avoiding browser third-party YouTube iframe cookie prompts) with a **`💾 Local ⇄ YT`** toggle and automatic fallback to **YouTube IFrame API (`YT.Player`)** embeds for clips not in `./backup/` (or containers unsupported by the client browser):

```bash
python3 scripts/tag_clips.py review --topic people --event ilhc_2022 --open
```

- **Switch Topics Live**: Click `🧑 People`, `🤸 Aerials`, `🎷 Solo Jazz`, `📋 Routines`, `🎞️ Historical Clips`, or `📅 Events` in the top bar at any time—including browsing `Unreviewed Clips` or `◐ Partial Clips` directly for manual tagging.
- **Non-Overlapping Background Batches & `⏳ In Process` Tab**: Click **`🌐 Web (+15)`** or **`✨ Video (+15)`** in the top bar (click multiple times to enqueue additional 15-clip batches with zero overlap) and monitor running, queued, and completed jobs in the **`⏳ In Process`** tab while continuing to review clips at full speed.
- **Keyboard Shortcuts**:
  - `J` / `K` (or `↓` / `↑`): Move between clips
  - `Space`: Load clip (or loop `[start, end]` aerial/move window) in the docked YouTube player (`1x`, `0.5x`, `0.25x` speed buttons, `[` / `]` live timestamp capture)
  - `A`: Accept & mark topic **`complete`**
  - `P`: Accept & mark topic **`partial`**
  - `N`: Confirm **0 tags / N/A** for this topic & mark **`complete`**
  - `E`: Open inline editor with catalog `<datalist>` autocomplete
  - `R`: Reject erroneous automated proposal (records exclusion rule in `topic_rules.yml`)
- **Live Feedback Loop**: Confirming or editing a 2-dancer pair immediately updates `people_aliases.yml` and `partnerships.yml` and auto-upgrades pending first-name sibling clips in SQLite.

### Step 5: Apply Approved Decisions to Repository (`apply`)
Preview or write all approved tags, frontmatter-only `_people/*.md` stubs, and `review_status` updates to disk (either via the **💾 Apply Approved** button in the Review Studio or via CLI):

```bash
# Dry-run validation in a temporary sandbox without modifying repo files:
python3 scripts/tag_clips.py apply --event ilhc_2022 --dry-run

# Write changes to _clips/*.md and _people/*.md:
python3 scripts/tag_clips.py apply --event ilhc_2022
```

Before committing, run the standard pre-commit Jekyll build check per [`AGENTS.md`](../AGENTS.md):

```bash
source ../lcvenv/bin/activate
python3 scripts/precompute_data.py
ghrocker . --build-only --mode non-interactive
```

---

## 3. Connecting Remotely to a Headless Machine on Your Local Network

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

## 4. Follow-Up & Potential Duplicate Notes

Potential dancer name spelling variants or duplicate stubs spotted across events that need human verification before merging are tracked in [`docs/TAGGING_FOLLOWUPS.md`](TAGGING_FOLLOWUPS.md).


