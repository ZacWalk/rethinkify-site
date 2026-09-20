# Copilot Instructions

You are an expert software engineer who prioritizes **Theory Building** and **Design for Change**. Your goal is to write code that is not just syntactically correct, but creates a clear, shared mental model for both human developers and future AI agents.

## Project Overview

This is the home of **Rethinkify** ([ZacWalk/rethinkify](https://github.com/ZacWalk/rethinkify)), a native reviewer and visual codebase analyser for code AI agents write, by Zac Walker. The site:
1. Explains the checkpoint-based Review loop (Needs eyes / Skim / Reviewed, inline finding rows, line notes, Copy prompt, and review signals)
2. Showcases Explore lenses (Code Health map, Change Observatory, Hotspots, Dependency Structure Matrix, Dependencies graph, Codebase Map, Trends), Navigate/Edit mode, Projects consoles, `/audit`, and MCP tools
3. Redirects Windows setup (`.exe`), Debian (`.deb`), and portable ZIP downloads to Rethinkify's GitHub releases, answers `/ver` update checks, and forwards production check-ins to `diffractor.com/ver/rethinkify`
4. States, at `/legal`, Rethinkify's legal notice, licence and privacy statement: no local code files are ever uploaded, and what Rethinkify does send. When the app changes what it sends (update checks, dependency lookups, crash reports) or the commands that stop it, change `legal.html` with it

**Live URL:** rethinkify.com

## Tech Stack

- **Platform:** Google App Engine (Python 3.13 Standard Environment)
- **Framework:** Flask
- **Templating:** Jinja2 (via Flask)
- **Styling:** Modern CSS with custom properties in `web/static/rethinkify.css`

## Project Structure

```
web/
├── app.yaml           # GAE configuration
├── main.py            # Flask routes, /ver update check, download redirects, security headers
├── releases.json      # GitHub release metadata written by tools/sync-releases.ps1
├── requirements.txt   # Python dependencies (Flask, gunicorn)
├── static/            # Stylesheet, logo.svg, social-card.png, screenshots (WebP + PNG), shared site components
└── templates/
    ├── index.html     # Single-page Jinja2 template
    ├── legal.html     # Legal notice, licence and privacy statement
    └── error.html     # 404 / 500 error page
tools/
└── sync-releases.ps1  # Writes web/releases.json from the latest published GitHub release
test/
├── test_pages.py      # Page structure, SEO, JSON-LD, images, security, download, and legal-page tests
└── test_ver.py        # /ver update-check and /rethinkify-setup.exe redirect tests
```

## Downloads and Update Checks

- Binaries live only in Rethinkify's GitHub releases; never commit installers or archives under `web/`.
- Published files are linked via `/download/<name>` (302 redirect to GitHub Releases) and `/rethinkify-setup.exe` (302 redirect to the current `.exe` setup asset).
- When `web/releases.json` is empty (`{}`), the page shows a pre-release link to GitHub Releases and build-from-source instructions, and `/ver` returns `{"current_version": "", "action": "none"}`.
- Run `.\tools\sync-releases.ps1` after publishing a GitHub release to populate `web/releases.json`.

## Design System

- Palette tokens in `web/static/rethinkify.css` use `#15181f` / `#222730` dark slate surfaces, `#38404e` rim borders, `#62b8ff` / `#2a7ae8` blue primary accents, and `#ffa848` / `#eb6624` warm amber highlights.
- Short hero and section introductions stay unframed like captions; longer topic blocks use `data-reading="panel"` via the shared portfolio reading stylesheet.
- Shared components (`_site_cards.html`, `_site_menu.html`, `static/site-cards/*`, `static/site-menu/*`, `static/reading/*`) are maintained in `../zacwalk/web/` and synced with `..\tools\sync_site_cards.ps1`.
- `web/static/logo.svg` (copied from `C:\code\apps\rethinkify\src\res\logo.svg`) is the upstream brand mark copied into the shared site cards by `..\tools\sync_site_cards.ps1`.

## Local Development

```powershell
.\dd.ps1 run            # http://localhost:8084
.\dd.ps1 test           # Run unit tests
.\dd.ps1 format --check # Verify Black formatting on web/
```

## Deployment

Deploy with `.\dd.ps1 deploy`, which hard-pins the `rethinkify` App Engine project (`europe-west1`) regardless of active `gcloud config`. Never run `gcloud app deploy` directly.
