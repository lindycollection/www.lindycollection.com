# Lindy Collection

Thank you for visiting the source of https://www.lindycollection.com .
You are in the right place if you are hoping to contribute.
This site is designed to be a place to aggregate resources from the Lindy Hop community and help people find jumping off points to dig deeper.

It's being developed in an open model.
Please feel free to make suggestions I will do my best to accept things but contribtions need to fit with my best vision for the site.



## AI Agents & Automation

If you are an AI agent working in this repository, please consult [`AGENTS.md`](AGENTS.md) for critical rules on using `ghrocker` to prevent file access permission contamination when running Jekyll.

If you are configuring your workstation so sandboxed AI coding agents (such as Google Antigravity) can verify Jekyll builds locally across branches and Git worktrees, install or symlink `ghrocker` into `~/.local/bin` (outside the repository workspace) as shown in [Development](#development) and configure the scoped unsandboxed build permission documented in [`AGENTS.md`](AGENTS.md).

## Contributing

Bug reports and pull requests are welcome on GitHub at https://github.com/lindycollection/www.lindycollection.com . This project is intended to be a safe, welcoming space for collaboration, and contributors are expected to adhere to the [Contributor Covenant](https://www.contributor-covenant.org) code of conduct.

[![Contributor Covenant](https://img.shields.io/badge/Contributor%20Covenant-v2.0%20adopted-ff69b4.svg)](CODE_OF_CONDUCT.md)


## Development

This site is hosted on github pages using Jekyll but you can test it out yourself locally.

To test this site locally on linux:

Prerequisites will be to have [docker installed](https://docs.docker.com/install/) as well as python3 with the venv module.


```bash
# Create a workspace and virtual environment outside the repository
mkdir -p ~/lindycollection
cd ~/lindycollection
python3 -m venv lc_venv
~/lindycollection/lc_venv/bin/pip install ghrocker pyyaml libsass

# Symlink ghrocker (and rocker) into ~/.local/bin so they work in any shell,
# Git worktree, or AI agent session without manually activating lc_venv
mkdir -p ~/.local/bin
ln -sf ~/lindycollection/lc_venv/bin/ghrocker ~/.local/bin/ghrocker
ln -sf ~/lindycollection/lc_venv/bin/rocker ~/.local/bin/rocker

# Clone the website, precompute derived data + CSS, and preview the site
git clone https://github.com/lindycollection/www.lindycollection.com
cd ~/lindycollection/www.lindycollection.com
~/lindycollection/lc_venv/bin/python scripts/precompute_data.py
~/.local/bin/ghrocker .
```

*(Alternative: if you use `uv` or `pipx`, running `uv tool install --with pyyaml --with libsass ghrocker` or `pipx install ghrocker` automatically places `ghrocker` in `~/.local/bin`, and `uv run --with pyyaml --with libsass python3 scripts/precompute_data.py` runs the precompute step without activating a virtualenv. Make sure `~/.local/bin` is added to `PATH` in `~/.profile` so both interactive shells and non-interactive tools inherit it.)*

The first run will take a little while to setup the environment. After it's built you can then browse to http://localhost:4000 to view the preview of the site.

Once `~/.local/bin` is on your `PATH`, you can run it again from any checkout or Git worktree without activating the virtual environment:
```bash
cd ~/lindycollection/www.lindycollection.com
~/lindycollection/lc_venv/bin/python scripts/precompute_data.py
ghrocker .
```

> **Note:** `_includes/main.css` and `_data/*.json` indices are generated at build time by `python3 scripts/precompute_data.py` (and ignored by git). If you edit `_sass/*.scss` or cross-reference frontmatter tags while `ghrocker .` is running, re-run `python3 scripts/precompute_data.py` so Jekyll picks up the updated CSS and `_data/*.json` files.

## Build Assets (CSS & Images)

CSS compilation and image resizing are managed by a fast Python script with incremental caching.

To rebuild CSS and generate image thumbnails:

```bash
./rebuild_css_and_images.bash
```

Or directly via Python:

```bash
python3 scripts/build_assets.py
```

### Adding New Images

To add a new original image, place the file in `_original_assets/` and run `./rebuild_css_and_images.bash`. The script will generate all required responsive size variants in `assets/img/posts/`. On subsequent runs, unchanged images will be skipped automatically in under a second.

### Adding Clips & Importing Playlists

Helper scripts in `scripts/` (powered by the shared library `scripts/clip_utils.py`) create clip pages in `_clips/` with auto-fetched metadata:

- **Single Clip (`scripts/add_clip.py`)**:
  *(Set `YOUTUBE_API_KEY`, save `youtube_api_key` in `~/.config/lindycollection/config.yaml`, or pass `--youtube-api-key` to fetch YouTube metadata via the official [YouTube Data API v3](https://developers.google.com/youtube/v3/getting-started) without `yt-dlp` scraping—see [`docs/LOCAL_TAGGING.md`](docs/LOCAL_TAGGING.md#how-to-get--save-a-free-youtube_api_key-youtube-data-api-v3) for setup steps. Falls back transparently to `yt-dlp` when unset.)*
  ```bash
  # Interactive mode:
  python3 scripts/add_clip.py

  # Or non-interactive with flags (including optional whole-clip person identification):
  YOUTUBE_API_KEY="..." python3 scripts/add_clip.py "<VIDEO_URL_OR_ID>" \
    --event <event_id> \
    --person <person_id> \
    --clip-type competition \
    --yes
  ```

### Identifying People in Clips

Individual people are stored in `_people/` as a single source of truth:
- Regular entries in `_people/<person_id>.md` output to `/people/<person_id>/`.
- Founding/historical figures live in `_people/historical_figures/<person_id>.md`, which automatically applies `historical_figure: true` and `permalink: /:path/` (`/historical_figures/<person_id>/`) via `_config.yml` `defaults:` with no redundant frontmatter required.
- People default to the `dancer` category unless classified otherwise via a `categories:` frontmatter list (supporting multiple subcategories, e.g. `categories: [dancer, musician]` or `categories: [musician]`).
- People who play in bands can also carry an optional inverse `bands:` frontmatter list (e.g., `bands: [count_basie_orchestra]`) in addition to member references inside `_bands/*.md`.

Clips in `_clips/<clip_id>.md` can identify people featured across the entire video via a top-level `people:` frontmatter list (for time-bounded appearances such as competition spotlights, use `segments:` below instead):

```yaml
people:
  - frankie_manning
  - norma_miller
```

### Songs (`_songs/`) and Bands (`_bands/`)

Songs and performing bands are first-class collections—**Songs** (`_songs/<song_id>.md`, `/songs/`) and **Bands** (`_bands/<band_id>.md`, `/bands/`)—surfaced via the Homepage Showcase, Lucky Bar, and Search (keeping the top header bar compact, matching `/people/`):

- **Band (`_bands/<band_id>.md`)**: Supports an optional `people:` member list referencing `_people/*.md` (either bare person IDs or `{id, role}` mappings, plus optional inverse `bands:` on `_people/*.md`). Band pages render `"Band members"` chips and an interactive `"Songs:"` filter bar (`?song=<slug>`), while person pages link back to their bands:
  ```yaml
  ---
  layout: post
  title: Count Basie Orchestra
  people:
    - id: count_basie
      role: Piano / Bandleader
  clips: []
  ---
  ```
- **Song (`_songs/<song_id>.md`)**: Song pages render an interactive `"Performed By:"` performer filter bar (`?performer=<slug>`) computed from whole-clip and segment-level Song ↔ Performer (`_people` musicians + `_bands` ensembles) co-occurrences across clips:
  ```yaml
  ---
  layout: post
  title: Shiny Stockings
  clips: []
  ---
  ```
- **Clip & Segment Tagging (`song:` & `performers:`)**: Tag singular `song: <song_id>` and polymorphic `performers: [<person_or_band_id>, ...]` at the top level of `_clips/<clip_id>.md` when one song plays for the whole clip, or on individual `segments[*]` for multi-song competition finals, jam circles, and live sets. Individual musicians/vocalists/soloists live in `_people/` (`categories: [musician]`) and ensembles/orchestras/choirs live in `_bands/`; IDs and normalized titles are enforced unique across both collections. `performers:` indexes clips onto each performer's page (with a `"Songs:"` filter bar) and renders under **"Music in this clip"** (`🎵` / `🎺` / `🎤`) without polluting dancers' Dance Partners.

> [!IMPORTANT]
> **No AI-Generated Content (`AGENTS.md`)**: `_bands/` and `_songs/` start empty (containing only `.gitkeep`). All automated stub creation in `.github/scripts/parse_submission.py`, `scripts/clip_utils.py`, and `scripts/tag_clips.py apply` writes strictly **frontmatter-only** Markdown files (`body=""`), stripping any Gemini reasoning or evidence notes.

### Multi-Highlight Videos (`segments:`) & Hash Deep-Links

When a single source video contains multiple dancer spotlights, moves, aerials, or song transitions (such as a competition final or jam circle), define a single video entry in `_clips/<video_id>.md` with a `segments:` list tagging any combination of category keys (`people`, `aerials`, `routines`, `jazz`, `historical_clips`, `events`, singular `song`, and `performers` — also usable at the top level of single-topic/single-song clips):

```yaml
segments:
  - id: irina_rafal
    start_time: "2:20"
    end_time: "2:40"
    people:
      - irina_amzashvili
      - rafal_pustelny

  - id: pancake
    start_time: 156
    end_time: 160
    aerials:
      - pancake
    description: "Done in combination following the Frankie."
```

Each segment automatically:
- Derives its display title from the linked topic/people pages unless overridden with `title:`.
- Appears on the interactive **"In this video"** multi-lane timeline on `/clips/<video_id>/`.
- Supports `#<segment_id>` deep-links (e.g. `/clips/ch_2024_olf/#irina_rafal`), bounding the embedded YouTube player and slow-motion replay controls (`1x`, `1/2x`, `1/4x`) to that segment's timestamps with one-click reset to the full video.
- Bidirectionally populates clip preview cards (with `⏱` time badges and descriptions) onto every tagged `people`, `aerials`, `routines`, `jazz`, `historical_clips`, `events`, `songs`, and `bands` page without duplicating clip IDs across files.

- **Bulk Import YouTube Playlist(s) (`scripts/add_playlist.py`)**:
  *(Note: quote URLs containing `&list=` in your shell so `&` is not interpreted as a background operator. When `YOUTUBE_API_KEY` is set, playlist items and upload dates are fetched in 50-video batches via official YouTube Data API v3.)*
  ```bash
  # Interactive mode (accepts one or more playlist URLs or IDs):
  python3 scripts/add_playlist.py "<PLAYLIST_URL_1>" "<PLAYLIST_URL_2>"

  # Non-interactive bulk import tagging an event (and optionally creating _events/<event_id>.md):
  YOUTUBE_API_KEY="..." python3 scripts/add_playlist.py "<PLAYLIST_URL_1>" "<PLAYLIST_URL_2>" \
    --event <event_id> \
    --create-event \
    --clip-type competition \
    --yes
  ```

- **Back Up Clip Videos & Local Preview Media Server (`scripts/backup_clips.py`)**:
  *(Paces downloads with `15–45s` jitter and a `3M` rate cap, auto-discovers the main Git worktree's `backup/` directory or `LINDY_BACKUP_DIR`, and circuit-breaks immediately if YouTube signals a bot check or rate limit. For full-resolution stream merging and YouTube JS challenge solving without system `ffmpeg`/`deno`, install `pip install "yt-dlp[default,deno]" imageio-ffmpeg` in your virtual environment.)*
  ```bash
  # Audit clip frontmatter and check pending vs already-backed-up videos without downloading:
  python3 scripts/backup_clips.py --dry-run

  # Download/resume backups of published clips in polite batches (e.g. 25 at a time):
  python3 scripts/backup_clips.py --limit 25

  # Serve local ./backup/ videos on 127.0.0.1:8765 so localhost:4000 (ghrocker) plays local HTML5 video instead of YouTube embeds:
  python3 scripts/backup_clips.py --serve
  ```

- **Triage & Tag Clip Topics Locally (`scripts/tag_clips.py`)**:
  Re-entrant multi-topic CLI and local Review Studio for triaging, validating (metadata → Gemini video), and reviewing `people`, `music` (combined `song` + polymorphic `performers`), `aerials`, `jazz`, `routines`, `historical_clips`, and `events` tags—iterating clip-by-clip across single-song and multi-segment music detections (`gemini-4-hydrogen` audio + `0.2 fps` frames + Google Search grounding + YouTube `"Music in this video"` description parsing) with per-topic `review_status` (`partial` / `complete`) tracking. See **[`docs/LOCAL_TAGGING.md`](docs/LOCAL_TAGGING.md)** for the full workflow:
  ```bash
  python3 scripts/tag_clips.py status
  python3 scripts/tag_clips.py propose --topic people --event ilhc_2022
  python3 scripts/tag_clips.py propose --topic music --event ilhc_2022 --escalate video
  python3 scripts/tag_clips.py review --topic music --event ilhc_2022 --open
  python3 scripts/tag_clips.py apply --event ilhc_2022
  ```

### Routine Choreography Sequences & Karaoke Video Sync

Choreographed routine move sequences can be stored in `_data/routines/<routine_id>.yml` (matching `_routines/<routine_id>.md` or an explicit `routine_data:` frontmatter key) and proposed interactively at `/suggest-routine-sequence/`:

```yaml
beats_per_bar: 8
bars_per_phrase: 4
sections:
  - id: section_1
    title: "Section 1"
    bars:
      - "Move A"
      - move: "Move B"
        jazz: half_break
        note: "Optional footnote rendered below the routine chart"
      - beats: 8
        splits:
          - move: "First Half"
            beats: 4
          - move: "Second Half"
            beats: 4
```

YouTube clips in `_clips/<clip_id>.md` can calibrate Karaoke-style playback (including `"5-6-7-8"` pre-roll count-in, sweeping beat progress, and proactive next-move lookahead) via `routine_sync:` (calibrated interactively at `/calibrate-routine-sync/`):

```yaml
routine_sync:
  routine: <routine_id>
  start_time: 12.42
  bpm: 168.0
  lookahead_beats: 2
  # Optional bar downbeat timestamps for live-band tempo drift:
  # anchors:
  #   - bar: 1
  #     time: 12.42
  #   - bar: 17
  #     time: 35.20
```

## Creating a New Collection

To add a new content collection to the site:

1. **Register the Collection**: Edit `_config.yml` and add the collection under `collections:` with `output: true`:
   ```yaml
   collections:
     <collection_name>:
       output: true
   ```
2. **Create Collection Directory**: Create a folder named `_<collection_name>/` in the repository root (e.g., `_people/`).
3. **Create Landing Page**: Create `<collection_name>.md` at the repository root with front matter using the `category_home` layout:
   ```markdown
   ---
   layout: category_home
   title: Collection Title
   collection: <collection_name>
   ---
   ```
4. **Update Navigation Menu**: Add a link to the new collection page in `_includes/header.html`.
5. **Set Collection Emoji**: Update `_includes/collection_emoji.html` to map `<collection_name>` to a representative emoji for cross-reference chips:
   ```liquid
   {% when '<collection_name>' %}emoji 
   ```
6. **Update Scripts**: Add `'<collection_name>': '_<collection_name>'` to `COLLECTIONS_MAP` in `scripts/clip_utils.py`.

## Continuous Integration & PR Previews

GitHub Actions workflows in [`.github/workflows/`](.github/workflows/) validate builds and post visual previews on Pull Requests:

- **[`build_test.yaml`](.github/workflows/build_test.yaml)**: Runs `scripts/precompute_data.py`, builds the Jekyll site via `ghrocker`, verifies that `scripts/build_assets.py` produces no uncommitted asset diffs, runs unit tests, and checks internal links with `linkchecker`. Builds on `gh-pages` (pushes, manual dispatches, and the weekly scheduled run) save a `gh-pages-site-build` artifact and deploy the verified `_site` directly to GitHub Pages via `actions/deploy-pages`; Pull Request runs download that saved base `_site` instead of rebuilding `gh-pages`, render Before/After screenshots and visual diffs of changed pages via Playwright, and publish the preview comment directly for in-repo PRs (uploading `pr-screenshots` for fork PRs).
- **[`pr_screenshots_comment.yaml`](.github/workflows/pr_screenshots_comment.yaml)**: Runs via `workflow_run` in a trusted context after `Build Test` completes on fork PRs (safely supporting external contributors without executing untrusted code with write permissions) to publish WebP images to the squashed `pr-screenshots` orphan branch and update the sticky PR comment, and marks closed PR folders for pruning after 30 days.
- **[`process-submission.yml`](.github/workflows/process-submission.yml)**: Validates community issue submissions and opens Pull Requests under CC-BY-NC-SA 4.0.

```mermaid
flowchart TD
  subgraph MainCI["gh-pages CI (build_test.yaml)"]
    M1["Push to gh-pages / Weekly Cron"] --> M2["Build Jekyll Site via ghrocker"]
    M2 --> M3["Save gh-pages-site-build Artifact"]
  end

  subgraph PRBuild["Stage 1: PR Test Build (build_test.yaml, Read-Only)"]
    P1["Pull Request Opened / Updated"] --> P2["Build PR _site + Check Assets & Links"]
    P2 --> P3["Compare PR _site vs gh-pages-site-build"]
    M3 -. "Download Base _site" .-> P3
    P3 --> P4["Render Before/After & Diff via Playwright"]
    P4 --> P5["Upload pr-screenshots Artifact"]
  end

  subgraph PRComment["Stage 2: Preview Publisher (pr_screenshots_comment.yaml)"]
    P5 == "workflow_run Completed" ==> C1["Validate Artifact (Trusted Context)"]
    C1 --> C2["Sync Squashed pr-screenshots Orphan Branch"]
    C2 --> C3["Post / Update Sticky PR Comment"]
    X1["PR Closed / Merged"] --> X2["Mark Closed & Prune After 30 Days"]
    X2 --> C2
  end
```

## License

The theme is available as open source under the terms of the [MIT License](https://opensource.org/licenses/MIT).

The content for this site is available under the CC-BY-NC-SA 4.0
