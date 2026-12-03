---
name: video-segment-metadata
description: >-
  Use this skill when asked to analyze a video clip on www.lindycollection.com (or a YouTube/Instagram URL)
  to identify dancers/people, events, routines, aerials, solo jazz moves, or historical clips—either across
  the whole video or in specific time-bounded spotlights/segments—and propose verified clip frontmatter
  and stub pages for human review.
---

# Video Segment & Cross-Reference Metadata Skill

This skill analyzes a specific video clip against the `www.lindycollection.com` catalog to propose:
1. **Global clip cross-references** (`clip_type`, `event`, and whole-clip `people`, `routines`, `jazz`, `aerials`, `historical_clips`).
2. **Time-bounded `segments:`** (such as individual competitor spotlights in a finals rotation or specific aerials and solo jazz moves) using quoted `"MM:SS"` timestamps.
3. **Frontmatter-only stub pages** (empty Markdown body) for newly identified people or topics once verified by a human.

> [!CAUTION]
> **Strict `AGENTS.md` & Human-Verification Guardrails**
> - **Never write or modify repository files before explicit human approval.** Always present the verification report and YAML diff in chat first.
> - **Never generate body prose or segment `description:` text.** Stub pages for new `_people/`, `_events/`, `_aerials/`, `_jazz/`, `_routines/`, or `_historical_clips/` entries must contain YAML frontmatter only (empty body).
> - **Never emit timed objects in top-level `people:`.** Top-level `people:` is strictly for whole-clip appearances; all interval-bounded appearances use `segments:`.

---

## Step-by-Step Procedure

Use a scratch directory (e.g. `<appDataDir>/brain/<conversation-id>/scratch/<clip_slug>`) as `<WORK_DIR>`.

### Step 1: Prepare Clip Context & Site Catalog (Sandboxed)

Resolve the target clip (`clip_id`, `_clips/<id>.md`, `/clips/<id>/`, or YouTube/Instagram URL) and export the full site catalog (`catalog.json` + `clip_context.json`):

```bash
python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py prepare "<CLIP_TARGET>" --work-dir "<WORK_DIR>"
```

Read `<WORK_DIR>/clip_context.json` to inspect existing frontmatter, `segments:`, and legacy backlinks.

### Step 2: Fetch Media Metadata, Captions & Video

Fetch `yt-dlp` metadata (title, full description, duration, chapters, and auto/manual captions parsed into timestamped cues in `transcript.txt`). Pass `--download-video` when `GEMINI_API_KEY` is not set or when you want local `ffmpeg` contact sheets to verify exact timestamps:

```bash
# Metadata + captions only (when using GEMINI_API_KEY on a YouTube clip):
python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py fetch --work-dir "<WORK_DIR>"

# Metadata + captions + <=480p source.mp4 (default when GEMINI_API_KEY is unset, or for Instagram / frame verification):
python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py fetch --work-dir "<WORK_DIR>" --download-video
```

*(Note: If `fetch` is blocked by sandbox network isolation, re-run only this single `fetch` command outside the sandbox; keep `prepare`, `frames`, `proxy`, `propose`, `apply`, and `validate` sandboxed.)*

### Step 3: Analyze Video & Audio Content

Choose the analysis path based on `GEMINI_API_KEY` availability:

- **Path A — `GEMINI_API_KEY` or `gemini-api` CLI is configured**:
  Run native agentic video + audio analysis via the Gemini 4 Interactions API (`gemini-4-hydrogen` with `"processing": "agentic"`, passing YouTube URLs directly without needing a video download, or uploading `<WORK_DIR>/source.mp4` for Instagram clips):
  ```bash
  python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py gemini --work-dir "<WORK_DIR>"
  ```
  Inspect `<WORK_DIR>/gemini_analysis.json`. If any spotlight or move timestamps look approximate, refine them to the exact second using `frames` below.

- **Path B — Local `ffmpeg` Contact Sheets & Proxy Video + Multimodal `read_file`** (when `GEMINI_API_KEY` is unset, or to visually verify timestamps):
  1. Generate overview contact sheets (`0.5 fps` = 1 frame every 2s, stamped with `M:SS (Ns)` badges) and/or a compact low-bitrate proxy MP4:
     ```bash
     python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py frames --work-dir "<WORK_DIR>" --fps 0.5
     python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py proxy --work-dir "<WORK_DIR>"
     ```
  2. Inspect `<WORK_DIR>/media_metadata.json`, `<WORK_DIR>/transcript.txt`, the generated JPEG sheets under `<WORK_DIR>/sheets/`, and `<WORK_DIR>/proxy.mp4` (or windowed proxy clips via `--start` / `--end`) using `read_file`.
  3. Zoom into candidate transitions, spotlights, and aerials at `2.0 fps` to lock down exact `"MM:SS"` start/end boundaries:
     ```bash
     python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py frames --work-dir "<WORK_DIR>" --start 2:15 --end 2:45 --fps 2.0
     ```

Consult [`references/schema_and_guidelines.md`](./references/schema_and_guidelines.md) for competition spotlight rules (skipping warm-ups/all-skates, omitting `people:` on inner move segments enclosed by that couple's spotlight, and collection slug rules).

### Step 4: Populate Candidate Detections (`<WORK_DIR>/proposal.json`)

Write all detected candidates into `<WORK_DIR>/proposal.json`:
- Place move/routine/person segment detections in `"segments"` (they automatically start in `Needs Verification` state in the review UI so unverified detections never slip through).
- Place unnamed competitor spotlights or uncertain variations in `"ambiguous_candidates"` (with `"visual_cue"` and optional `"candidate_options"` quick-assign buttons; use `"pair_group"` when the same couple appears in Round 1 and Round 2 so tagging Round 1 auto-fills Round 2).

### Step 5: Launch Interactive Verification Flow (`review` -> `propose`)

Launch the local interactive verification UI so the human can audition every detection at `1x` / `0.5x` / `0.25x` with segment looping, nudge `start_time`/`end_time` from the player, swap/add catalog tags or new stubs, and mark each detection `✓ Approve` or `✕ Reject`:

```bash
# Launch local browser verification UI (binds 127.0.0.1:8765; exits automatically on Submit):
python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py review \
  --proposal "<WORK_DIR>/proposal.json" \
  --work-dir "<WORK_DIR>"
```

*(Note: Binding a host-accessible port requires `BypassSandbox: true`. Leave `IsDaemon: false` so clicking **Finish & Send Verified Proposal** in the browser automatically saves `<WORK_DIR>/verified_proposal.json`, stops the server, and wakes the agent.)*

You can also validate and render a Markdown diff report directly from `<WORK_DIR>/verified_proposal.json` (or `<WORK_DIR>/proposal.json` for quick CLI-only review):

```bash
python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py propose \
  --proposal "<WORK_DIR>/verified_proposal.json" \
  --work-dir "<WORK_DIR>"
```

Confirm the verified diff with the user before writing repository files.

### Step 6: Apply Approved Changes & Verify Build

Once the human approves `<WORK_DIR>/verified_proposal.json`:

```bash
# 1. Write approved frontmatter-only stubs and update _clips/<clip_id>.md
python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py apply \
  --proposal "<WORK_DIR>/verified_proposal.json" \
  --work-dir "<WORK_DIR>"

# 2. Validate clip schema and catalog cross-references
python3 .agents/skills/video-segment-metadata/scripts/analyze_clip.py validate "<CLIP_ID>"

# 3. Run pre-commit Jekyll build check via ghrocker (per AGENTS.md)
source ../lcvenv/bin/activate && ghrocker . --build-only --mode non-interactive
```
