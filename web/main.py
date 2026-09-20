from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask.typing import ResponseReturnValue

app = Flask(__name__, static_folder="static", static_url_path="/static")

_IS_PROD = os.getenv("GAE_ENV", "").startswith("standard")

_CSP = (
    "default-src 'none'; "
    "img-src 'self'; "
    "style-src 'self'; "
    "script-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'self'"
)

CANONICAL_ORIGIN = "https://rethinkify.com"
_CANONICAL_HOST = urlsplit(CANONICAL_ORIGIN).hostname
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0"}

# Public IndexNow key: Bing and partner engines fetch /<key>.txt to verify ownership.
INDEXNOW_KEY = "e477b1aab9d2d3e485cda5917331bd25"

# The GitHub release the downloads and /ver read, as tools/sync-releases.ps1 writes it.
_RELEASES = Path(app.root_path) / "releases.json"
_RELEASE_DOWNLOAD = (
    "https://github.com/ZacWalk/rethinkify/releases/download/{tag}/{name}"
)
_PRODUCT_KEY = "rethinkify"
_releases_cache: tuple[Path, int, int, dict] | None = None
_asset_hashes: dict[str, str] = {}

_VERSION_RE = re.compile(r"^\d{1,2}\.\d{1,2}(?:\.\d{1,3})?(?:\.\d{1,4})?$")
_OS_NAME_RE = re.compile(r"^[A-Za-z0-9 ._+-]{1,32}$")
_ENV_HEX_RE = re.compile(r"^[0-9a-fA-F]{1,16}$")

_DIFFRACTOR_REPORT_URL = "https://diffractor.com/ver/rethinkify"
_REPORT_TIMEOUT_SECONDS = 5
# Wait briefly for the background forward before returning the HTTP response so
# App Engine Standard does not throttle CPU mid-TLS handshake after /ver returns,
# while still capping latency if diffractor.com is slow or unreachable.
_REPORT_WAIT_SECONDS = 1.5
_REPORT_MAX_IN_FLIGHT = 8
_report_slots = threading.BoundedSemaphore(_REPORT_MAX_IN_FLIGHT)
_report_executor = ThreadPoolExecutor(
    max_workers=2, thread_name_prefix="diffractor-report"
)


def _asset_hash(filename: str) -> str:
    if _IS_PROD and filename in _asset_hashes:
        return _asset_hashes[filename]
    path = Path(app.root_path) / "static" / filename
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        digest = "0"
    if _IS_PROD:
        _asset_hashes[filename] = digest
    return digest


def static_url(filename: str) -> str:
    return url_for("static", filename=filename, v=_asset_hash(filename))


app.jinja_env.globals["static_url"] = static_url


def _parse_version(value: str | None) -> tuple[int, int, int, int] | None:
    """Parse a 2-, 3-, or 4-part numeric version string for comparison."""
    if not value or not _VERSION_RE.match(value):
        return None
    parts = [int(part) for part in value.split(".")]
    while len(parts) < 4:
        parts.append(0)
    return (parts[0], parts[1], parts[2], parts[3])


def _diffractor_report_url() -> str | None:
    override = os.getenv("DIFFRACTOR_REPORT_URL")
    if override:
        return override
    return _DIFFRACTOR_REPORT_URL if _IS_PROD else None


def _send_diffractor_report(url: str, payload: dict[str, str]) -> None:
    """POST validated Rethinkify check metrics to diffractor.com."""
    body = urlencode(payload).encode("utf-8")
    req = Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "rethinkify-site",
        },
        method="POST",
    )
    with urlopen(req, timeout=_REPORT_TIMEOUT_SECONDS) as response:
        response.read(256)


def _schedule_diffractor_report(payload: dict[str, str]):
    """Dispatch the diffractor.com report asynchronously without blocking /ver."""
    url = _diffractor_report_url()
    if not url or not payload.get("v"):
        return None
    if not _report_slots.acquire(blocking=False):
        app.logger.warning("dropping diffractor report: in-flight queue full")
        return None

    def _run() -> None:
        try:
            _send_diffractor_report(url, payload)
        except Exception:
            app.logger.warning("diffractor report failed", exc_info=True)
        finally:
            _report_slots.release()

    try:
        return _report_executor.submit(_run)
    except Exception:
        _report_slots.release()
        app.logger.warning("could not schedule diffractor report", exc_info=True)
        return None


@app.before_request
def _redirect_to_canonical_host() -> ResponseReturnValue | None:
    """301 every other host (www.rethinkify.com, *.appspot.com) to rethinkify.com.

    Paths with their own app.yaml handlers (/static, robots, sitemap) never reach this
    hook; /health keeps answering on any host for uptime checks.
    """
    host = (request.host or "").split(":")[0].lower()
    if (
        not host
        or host == _CANONICAL_HOST
        or host in _LOCAL_HOSTS
        or request.path == "/health"
    ):
        return None
    path = request.full_path if request.query_string else request.path
    return redirect(
        CANONICAL_ORIGIN + path,
        code=301 if request.method in {"GET", "HEAD"} else 308,
    )


@app.after_request
def _security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Content-Security-Policy", _CSP)
    response.headers.setdefault(
        "Permissions-Policy",
        "geolocation=(), microphone=(), camera=(), payment=()",
    )
    if _IS_PROD:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


def _releases() -> dict:
    global _releases_cache
    try:
        stat = _RELEASES.stat()
    except OSError:
        return {}
    if (
        _releases_cache is not None
        and _releases_cache[0] == _RELEASES
        and _releases_cache[1] == stat.st_mtime_ns
        and _releases_cache[2] == stat.st_size
    ):
        return _releases_cache[3]
    data = json.loads(_RELEASES.read_text(encoding="utf-8"))
    _releases_cache = (_RELEASES, stat.st_mtime_ns, stat.st_size, data)
    return data


def _current_release(releases: dict) -> dict | None:
    """Return the published Rethinkify release with its available package links."""
    release = releases.get(_PRODUCT_KEY)
    if not isinstance(release, dict) or not release.get("tag"):
        return None
    files = release.get("files") or {}
    info: dict[str, object] = {
        "version": str(release.get("version") or ""),
        "tag": str(release["tag"]),
        "published_at": str(release.get("published_at") or "")[:10],
        "setup": None,
        "zip": None,
        "deb": None,
    }
    for name, details in files.items():
        if not isinstance(details, dict) or "bytes" not in details:
            continue
        asset = {
            "name": name,
            "href": f"/download/{name}",
            "megabytes": f"{details['bytes'] / 1_000_000:.1f}",
        }
        if name.endswith(".exe") and info["setup"] is None:
            info["setup"] = asset
        elif name.endswith(".zip") and info["zip"] is None:
            info["zip"] = asset
        elif name.endswith(".deb") and info["deb"] is None:
            info["deb"] = asset
    if not any(info[kind] for kind in ("setup", "zip", "deb")):
        return None
    return info


def _cached_html(html: str) -> Response:
    response = make_response(html)
    response.headers["Cache-Control"] = (
        "public, max-age=300, stale-while-revalidate=86400"
    )
    response.add_etag()
    return response.make_conditional(request)


@app.get("/")
def index() -> Response:
    return _cached_html(
        render_template("index.html", release=_current_release(_releases()))
    )


@app.get("/legal")
def legal() -> Response:
    """The legal notice, licence and privacy statement: what Rethinkify sends."""
    return _cached_html(render_template("legal.html"))


@app.get("/legal/")
def legal_slash() -> ResponseReturnValue:
    return redirect("/legal", code=301)


@app.get("/health")
def health() -> Response:
    response = make_response("ok", 200)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/ver")
def ver() -> Response:
    """Check whether a newer Rethinkify release is published and forward
    the ping asynchronously to diffractor.com for the admin dashboard.
    """
    client_ver_raw = request.args.get("v")
    first = request.args.get("f")
    os_name = request.args.get("os")
    env = request.args.get("s")

    release = _releases().get(_PRODUCT_KEY) or {}
    current_version = str(release.get("version") or "")
    client_ver = _parse_version(client_ver_raw)
    latest_ver = _parse_version(current_version)

    action = "none"
    if client_ver is not None and latest_ver is not None and client_ver < latest_ver:
        action = "update"

    report_future = None
    if client_ver is not None and client_ver_raw:
        payload: dict[str, str] = {"v": client_ver_raw}
        if first in ("0", "1"):
            payload["f"] = first
        if os_name and _OS_NAME_RE.match(os_name):
            payload["os"] = os_name
        if env and _ENV_HEX_RE.match(env):
            payload["s"] = env
        report_future = _schedule_diffractor_report(payload)

    response = jsonify(
        {
            "current_version": current_version,
            "action": action,
        }
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"

    if report_future is not None:
        try:
            report_future.result(timeout=_REPORT_WAIT_SECONDS)
        except Exception:
            pass

    return response


@app.get("/rethinkify-setup.exe")
def setup_download() -> Response:
    """Root-level setup redirect for Rethinkify's in-app updater."""
    release = _current_release(_releases())
    if not release or not isinstance(release.get("setup"), dict):
        abort(404)
    response = download(str(release["setup"]["name"]))
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/download/<name>")
def download(name: str) -> Response:
    """Send a stable rethinkify.com download link to the current GitHub release asset."""
    for release in _releases().values():
        if isinstance(release, dict) and name in (release.get("files") or {}):
            target = _RELEASE_DOWNLOAD.format(tag=release["tag"], name=name)
            response = make_response(redirect(target, code=302))
            response.headers["Cache-Control"] = "public, max-age=3600"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
            return response
    abort(404)


@app.get("/about")
def about() -> ResponseReturnValue:
    return redirect("/#about", code=301)


@app.get("/support")
def support() -> ResponseReturnValue:
    return redirect("/#support", code=301)


@app.get("/favicon.ico")
def favicon() -> Response:
    return send_from_directory(
        app.static_folder or "static", "favicon.ico", mimetype="image/x-icon"
    )


@app.get("/BingSiteAuth.xml")
def bing_site_auth() -> Response:
    return send_from_directory(
        app.static_folder or "static",
        "BingSiteAuth.xml",
        mimetype="application/xml",
    )


@app.get(f"/{INDEXNOW_KEY}.txt")
def indexnow_key() -> Response:
    return Response(INDEXNOW_KEY, mimetype="text/plain")


@app.get("/robots.txt")
def robots_txt() -> Response:
    return send_from_directory(
        app.static_folder or "static", "robots.txt", mimetype="text/plain"
    )


@app.get("/sitemap.xml")
def sitemap_xml() -> Response:
    return send_from_directory(
        app.static_folder or "static", "sitemap.xml", mimetype="application/xml"
    )


@app.errorhandler(404)
def not_found(_error: Exception) -> tuple[str, int]:
    return (
        render_template(
            "error.html",
            code="404",
            title="Page not found",
            message="That page does not exist on rethinkify.com.",
        ),
        404,
    )


@app.errorhandler(500)
def server_error(_error: Exception) -> tuple[str, int]:
    return (
        render_template(
            "error.html",
            code="500",
            title="Something went wrong",
            message="An unexpected error occurred. Try again in a moment.",
        ),
        500,
    )


if __name__ == "__main__":
    # Local dev only. In production App Engine serves `app` via gunicorn
    # (see app.yaml) and never executes this block.
    app.run(port=8084, host="localhost", debug=True)
