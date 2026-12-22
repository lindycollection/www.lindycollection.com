# Agent Guide for www.lindycollection.com

This document provides instructions and boundaries for AI agents working in this repository.

---

## 🚫 CRITICAL DIRECTIVE: NO AI-GENERATED CONTENT

> [!CAUTION]
> **Agents MUST NEVER create or generate site content.**
>
> - **Allowed Tasks**: Agents are permitted to make **structural changes**, refactor scripts, update build automations, modify layouts, refine SCSS/CSS styling, update asset/precompute build scripts, and update CI/CD workflows.
> - **Prohibited Tasks**: Agents must **NOT** author, generate, or hallucinate content (such as blog posts, historical clips, routine descriptions, dancer biographies, event listings, or external links/URLs).
> - **Rationale**: Generative AI models are prone to hallucinating historical facts, inaccurate community attribution, and broken or fabricated links. Content must be authored directly by human contributors.

---

## ⚠️ CRITICAL REQUIREMENT: Docker & File Permission Management

### The Problem: Naive Docker Invocations Contaminate File Permissions
When executing Jekyll or build tools inside Docker containers using naive commands (e.g. `docker run -v $(pwd):/site jekyll/jekyll jekyll build` or standard `docker-compose`), Docker defaults to running as `root:root`. 

This causes Docker to write build artifacts into `.jekyll-cache/`, `_site/`, and `node_modules/` owned by `root:root` (UID 0, GID 0). Once this occurs:
- Host user operations (and subsequent container builds running as non-root users) lose write access to `.jekyll-cache/` and `_site/`.
- Future builds fail with errors such as `Permission denied @ dir_s_mkdir - /tmp/jekyll/.jekyll-cache` or `Permission denied` when generating pages.

---

## 🛠️ The Solution: Always Use `ghrocker` (or `rocker --user`)

`ghrocker` (a Docker wrapper built on `rocker`) automatically injects the `--user` extension, mounting the host user's UID and GID and running containerized tasks as that user.

> [!NOTE]
> `ghrocker` now uses an up-to-date prebuilt container image with dynamic host UID:GID mapping layered automatically. The `--develop` flag is **no longer required** for standard builds. You may still pass `--develop` if you need to build the container image locally from scratch.

### 1. Host Setup & Environment Configuration

#### One-Time Host Setup (For Human Maintainers)
Install `ghrocker` and precomputation dependencies (`pyyaml`, `libsass`) in a virtual environment **outside** the repository workspace and symlink `ghrocker` (and `rocker`) into `~/.local/bin` (no `sudo` required):

```bash
# 1. Install ghrocker + precompute dependencies in an isolated venv outside the repository
python3 -m venv ~/lindycollection/lc_venv
~/lindycollection/lc_venv/bin/pip install ghrocker pyyaml libsass

# 2. Symlink binaries into ~/.local/bin (or use `uv tool install --with pyyaml --with libsass ghrocker` / `pipx install ghrocker`)
mkdir -p ~/.local/bin
ln -sf ~/lindycollection/lc_venv/bin/ghrocker ~/.local/bin/ghrocker
ln -sf ~/lindycollection/lc_venv/bin/rocker ~/.local/bin/rocker
```

*(Ensure `~/.local/bin` is added to `PATH` in `~/.profile`—not only `~/.bashrc`—so non-interactive agent subshells also inherit it on `PATH`.)*

> [!IMPORTANT]
> **Why `~/.local/bin` (and NEVER a workspace `.venv` or raw `docker` allowlist)?**
> - **Works across Git worktrees**: Agents frequently run in isolated Git worktrees (e.g., `~/.gemini/antigravity-cli/worktrees/...`) where relative `../lcvenv` paths do not exist.
> - **Preserves sandbox integrity**: `~/.local/bin` lives outside the repository workspace and is mounted **read-only** (`ro`) inside Linux agent sandboxes (such as Google Antigravity), so agents can verify `~/.local/bin/ghrocker` exists without being able to modify it. Never auto-allow unsandboxed execution of scripts/venvs inside the agent-writable workspace (e.g., `./.venv/bin/ghrocker`), and never grant broad `unsandboxed(docker)` permissions (which are root-equivalent on the host).

To let sandboxed agents (e.g., Google Antigravity) run non-interactive build verification without manual prompts while keeping the terminal sandbox active, add a scoped `unsandboxed` allow rule (via `/permissions` or `~/.gemini/antigravity-cli/settings.json`):

```json
{
  "enableTerminalSandbox": true,
  "permissions": {
    "allow": [
      "unsandboxed(regex:^(~/.local/bin/)?ghrocker \\. --build-only --mode non-interactive$)"
    ]
  }
}
```

#### Agent Execution Rules
1. **Locate `ghrocker`**: Check `command -v ghrocker` first, then `~/.local/bin/ghrocker`. Do **not** create a `.venv` inside the workspace to install `ghrocker`; if neither binary exists, ask the user to complete the `~/.local/bin` host setup above.
2. **Do not chain `source` or subshells**: Invoke `ghrocker` (or `~/.local/bin/ghrocker`) directly as a standalone command—never chain `source .../activate && ghrocker ...` or command substitutions (`$(pwd)`), which break prefix/regex permission matching.
3. **Minimize what runs unsandboxed**: Keep Python prep and unit tests **inside** the sandbox, and request unsandboxed execution (`BypassSandbox: true`) **only** for the `ghrocker` command itself when `/var/run/docker.sock` is unavailable in the sandbox.

### 2. Standard `ghrocker` Usage Commands

- **Build / Test Site (Non-Interactive / CI & Agent Mode)**:
  Run data and CSS precomputation first (sandboxed; if system `python3` lacks `libsass`, use `~/.local/share/uv/tools/ghrocker/bin/python` or `~/.local/bin/uv run --offline --with pyyaml --with libsass python3`), then run `ghrocker` as its own standalone command (unsandboxed if `/var/run/docker.sock` is absent in the sandbox):
  ```bash
  python3 scripts/precompute_data.py
  ```
  ```bash
  ghrocker . --build-only --mode non-interactive
  ```
  *(If `~/.local/bin` is not in the subshell `PATH`, invoke `~/.local/bin/ghrocker . --build-only --mode non-interactive`.)*

- **Serve Site Locally (Interactive Mode)**:
  ```bash
  python3 scripts/precompute_data.py
  ghrocker .
  ```
  *(Serves website preview at http://localhost:4000; re-run `python3 scripts/precompute_data.py` after editing `_sass/*.scss` or cross-reference tags)*

- **Debug / Interactive Shell**:
  ```bash
  ghrocker . --debug-inside
  ```

- **Running Maintenance Scripts (Precomputed Data, CSS & Image Rebuilding)**:
  Always pass `--user` when using `rocker` directly:
  ```bash
  rocker --user --volume=$(pwd):/tmp/jekyll ubuntu:jammy /tmp/jekyll/rebuild_css_and_images.bash
  ```

---

## 🧹 Permission Contamination Remediation

If a naive `docker` invocation was accidentally executed and contaminated permissions:

1. **Fix Ownership**:
   Restore ownership of `.jekyll-cache`, `_site`, and `node_modules` back to the host user:
   ```bash
   sudo chown -R $(id -u):$(id -g) .jekyll-cache _site node_modules
   ```

2. **Clean Cache**:
   Alternatively, remove the root-owned build output directories:
   ```bash
   sudo rm -rf .jekyll-cache _site
   ```

---

## ⚠️ CRITICAL REQUIREMENT: GitHub Pages Liquid Compatibility (Jekyll 3.10 / Liquid 4.0)

Production deployments in `.github/workflows/build_test.yaml` build with `ghrocker` (**Jekyll 3.10.0** and **Liquid 4.0.4**, matching `github-pages v232`) and deploy via `actions/deploy-pages`—older than the Jekyll 4.x gem that may resolve in unpinned local environments. All Liquid templates in `_layouts/`, `_includes/`, and root `.html`/`.md` pages **MUST** strictly adhere to Jekyll 3.10 / Liquid 4.0 syntax:

1. **No `and` / `or` inside `where_exp:`**: Jekyll 3.10's `where_exp` filter (`parse_condition`) only supports a single comparison or truthy property check and fails with `Liquid syntax error: Expected end_of_string but found id` on compound expressions. Always chain separate `where_exp` filters instead:
   - ❌ `site.documents | where_exp: "doc", "doc.crossref and doc.crossref_id"`
   - ✅ `site.documents | where_exp: "doc", "doc.crossref" | where_exp: "doc", "doc.crossref_id"`
2. **No parentheses `(...)` in `{% if %}` / `{% elsif %}` / `{% unless %}` tags**: Liquid 4.0 does not support grouping parentheses in boolean conditions. Use nested `{% if %}` blocks or helper `{% assign %}` boolean flags instead.
3. **No Jekyll 4.x-only filters**: Do not use filters introduced in Jekyll 4+ (such as `find`, `find_exp`, or `sum`). Use `where` / `where_exp` + `first` or explicit `{% for %}` loops.
4. **No `default: empty | jsonify`**: Avoid piping Liquid's `empty` literal into `jsonify`; use explicit `{% if val %}{{ val | jsonify }}{% else %}{}{% endif %}` (or `[]`) for deterministic JSON output.
5. **Automated & Container Checks**:
   - Fast static check (<0.1s, also run in CI):
     ```bash
     python3 -m unittest discover -s .github/scripts -p "test_liquid_compat.py" -v
     ```
   - Exact Jekyll 3.10.0 + Liquid 4.0.4 full build check via `rocker --user`:
     ```bash
     python3 scripts/precompute_data.py
     rocker --mode non-interactive --user --volume=$(pwd):/tmp/jekyll -- ghcr.io/tfoote/ghrocker/ghrocker:latest jekyll _3.10.0_ build --source /tmp/jekyll --destination /tmp/site_out
     ```

---

## 📋 General Repository Workflows

- **Jekyll Pages**: Site posts, clips, events, and pages are written in Markdown with YAML frontmatter.
- **Clip Identifiers (`_clips/<clip_id>.md`)**: Clip IDs are derived directly from the lowercase filename stem (`^[a-z0-9][a-z0-9_-]*$`, never `YYYY-MM-DD-` prefixed so Jekyll's `doc.slug` matches the filename stem 1:1). Do **not** add a `clip_id:` or `slug:` key to `_clips/*.md` frontmatter; if renaming a clip, preserve the previous `/clips/<OldName>/` URL via `redirect_from:`. Enforced in CI by `validate_all_clips()` (`test_parse_submission.py`).
- **Styles, Derived Data & Assets**: SCSS styles reside in `_sass/`. `_includes/main.css` (`libsass`) and derived `_data/*.json` indices (`PyYAML`) are generated at build time via `python3 scripts/precompute_data.py`; responsive image variants (`Pillow`) are generated via `python3 scripts/build_assets.py` (or `./rebuild_css_and_images.bash`).
- **Pre-Commit Check**: Before committing changes, run `python3 scripts/precompute_data.py` followed by `ghrocker . --build-only --mode non-interactive` to verify that Jekyll processes all files without permission or syntax errors.
