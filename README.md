# Rethinkify Site

Home of [Rethinkify](https://github.com/ZacWalk/rethinkify), a native reviewer
and visual codebase analyser for code AI agents write — checkpoint review queue,
inline quality findings, codebase maps, Change Observatory, dependency graphs,
hotspots, trends, and MCP tools.

Live at [rethinkify.com](https://rethinkify.com).

![rethinkify.com](screenshot.png)

## Local development

```powershell
.\dd.ps1 run            # http://localhost:8084
.\dd.ps1 test           # Page, SEO, download and /ver tests
.\dd.ps1 format --check # Check Black formatting on web/
```

## Releases and deployment

Windows setups (`.exe`), Debian packages (`.deb`) and portable ZIPs live in
Rethinkify's [GitHub Releases](https://github.com/ZacWalk/rethinkify/releases);
the site never hosts binaries. `/download/<name>` and `/rethinkify-setup.exe`
redirect to the current release recorded in `web/releases.json`, and `/ver`
answers update checks against it while forwarding check-in metrics to
`diffractor.com/ver/rethinkify` in production.

`/about` redirects to `/#about`, `/support` redirects to `/#support`, and
`/health` answers `ok`. Deploys target the `rethinkify` App Engine project
(`europe-west1`). Search engine discovery serves `/robots.txt`, `/sitemap.xml`,
`/BingSiteAuth.xml`, and an IndexNow key file (`.\tools\ping-indexnow.ps1`
notifies Bing and partner engines after updates).

After publishing a GitHub release:

```powershell
.\tools\sync-releases.ps1
.\dd.ps1 test
.\dd.ps1 deploy
```

For support or to report application bugs, use
[ZacWalk/rethinkify issues](https://github.com/ZacWalk/rethinkify/issues).
