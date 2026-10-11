import hashlib
from html import unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

from web.main import INDEXNOW_KEY, app


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.elements.append((tag, dict(attrs)))

    def handle_endtag(self, tag: str) -> None:
        self.elements.append((f"/{tag}", {}))


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = app.test_client()
        assert app.static_folder is not None
        cls.static = Path(app.static_folder)
        with patch("web.main._RELEASES", cls.static / "not-published.json"):
            cls.response = cls.client.get("/")
        cls.page = PageParser()
        cls.page.feed(cls.response.get_data(as_text=True))

    def test_home_has_single_h1_main_landmark_and_skip_link(self) -> None:
        self.assertEqual(self.response.status_code, 200)
        self.assertEqual(sum(tag == "h1" for tag, _ in self.page.elements), 1)
        mains = [attrs for tag, attrs in self.page.elements if tag == "main"]
        self.assertEqual(len(mains), 1)
        self.assertEqual(mains[0].get("id"), "main")
        self.assertIn(
            ("a", {"class": "skip-link", "href": "#main"}), self.page.elements
        )

    def test_title_and_social_titles_match(self) -> None:
        expected = "Rethinkify — Fast, Simple Code & Change Browser"
        html = self.response.get_data(as_text=True)
        found = re.search(r"<title>(.*?)</title>", html, re.S)
        assert found is not None
        self.assertEqual(unescape(found.group(1)), expected)
        for name in ("og:title", "twitter:title"):
            with self.subTest(meta=name):
                titles = [
                    attrs.get("content")
                    for tag, attrs in self.page.elements
                    if tag == "meta"
                    and (attrs.get("property") or attrs.get("name")) == name
                ]
                self.assertEqual(titles, [expected])

    def test_png_screenshots_reserve_their_actual_dimensions(self) -> None:
        images = [
            attrs
            for tag, attrs in self.page.elements
            if tag == "img" and "/static/screenshots/" in str(attrs.get("src"))
        ]
        self.assertEqual(len(images), 4)
        hero = images[0]
        self.assertIn("side-by-side.png", str(hero.get("src")))
        self.assertEqual(hero.get("fetchpriority"), "high")
        self.assertNotIn("decoding", hero)
        for image in images:
            with self.subTest(src=image["src"]):
                self.assertTrue(image.get("alt"))
                rel = urlsplit(str(image["src"])).path.removeprefix("/static/")
                source = self.static / rel
                self.assertTrue(source.is_file(), f"Missing {source}")
                width, height = struct.unpack(">II", source.read_bytes()[16:24])
                self.assertEqual(int(image.get("width") or 0), width)
                self.assertEqual(int(image.get("height") or 0), height)
                webp = source.with_suffix(".webp")
                self.assertTrue(webp.is_file(), f"Missing {webp}")

    def test_my_sites_replaces_rethinkify_with_zacwalk(self) -> None:
        links = [attrs for tag, attrs in self.page.elements if tag == "a"]
        cards = [
            attrs["href"]
            for attrs in links
            if attrs.get("class") == "site-card-link"
        ]
        self.assertEqual(
            cards,
            [
                "https://diffractor.com/",
                "https://64ready.com/",
                "https://imagewalker.com/",
                "https://alphagalactica.com/",
                "https://oldthinkpad.com/",
                "https://zacwalk.com/",
            ],
        )

    def test_favicons_serve_ico_svg_and_png(self) -> None:
        svg_icon = next(
            attrs["href"]
            for tag, attrs in self.page.elements
            if tag == "link"
            and attrs.get("rel") == "icon"
            and attrs.get("type") == "image/svg+xml"
        )
        with self.client.get(svg_icon) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/svg+xml")
            root = ElementTree.fromstring(response.get_data())
            self.assertTrue(root.tag.endswith("}svg"))

        with self.client.get("/favicon.ico") as ico:
            self.assertEqual(ico.status_code, 200)
            self.assertEqual(ico.mimetype, "image/x-icon")
            self.assertEqual(ico.get_data()[:4], b"\x00\x00\x01\x00")

        png_icon = next(
            attrs["href"]
            for tag, attrs in self.page.elements
            if tag == "link"
            and attrs.get("rel") == "icon"
            and attrs.get("type") == "image/png"
        )
        apple_icon = next(
            attrs["href"]
            for tag, attrs in self.page.elements
            if tag == "link" and attrs.get("rel") == "apple-touch-icon"
        )
        for path in (png_icon, apple_icon):
            with self.subTest(path=path), self.client.get(path) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, "image/png")

    def test_search_engine_verification_and_snippet_metadata(self) -> None:
        description = next(
            str(attrs.get("content") or "")
            for tag, attrs in self.page.elements
            if tag == "meta" and attrs.get("name") == "description"
        )
        self.assertGreater(len(description), 80)
        self.assertLessEqual(len(description), 160)

        with self.client.get("/BingSiteAuth.xml") as bing:
            self.assertEqual(bing.status_code, 200)
            self.assertEqual(bing.mimetype, "application/xml")
            root = ElementTree.fromstring(bing.get_data())
            self.assertTrue(root.findtext("user"))

        with self.client.get(f"/{INDEXNOW_KEY}.txt") as key_resp:
            self.assertEqual(key_resp.status_code, 200)
            self.assertEqual(key_resp.mimetype, "text/plain")
            self.assertEqual(key_resp.get_data(as_text=True), INDEXNOW_KEY)

    def test_stylesheet_url_has_content_fingerprint(self) -> None:
        stylesheet = next(
            attrs["href"]
            for tag, attrs in self.page.elements
            if tag == "link"
            and attrs.get("rel") == "stylesheet"
            and "rethinkify.css" in str(attrs.get("href"))
        )
        expected = hashlib.sha256(
            (self.static / "rethinkify.css").read_bytes()
        ).hexdigest()[:12]
        self.assertEqual(parse_qs(urlsplit(stylesheet).query).get("v"), [expected])

    def test_pre_release_state_shows_github_releases_without_broken_downloads(
        self,
    ) -> None:
        self.assertFalse(
            any(tag == "a" and "download" in attrs for tag, attrs in self.page.elements)
        )
        self.assertIn(
            ("a", {"class": "btn btn-primary", "href": "https://github.com/ZacWalk/rethinkify/releases"}),
            self.page.elements,
        )

    def test_published_release_renders_stable_download_redirects(self) -> None:
        releases = {
            "rethinkify": {
                "schema": 1,
                "product": "rethinkify",
                "version": "1.0.0",
                "tag": "v1.0.0",
                "published_at": "2026-12-15T10:00:00Z",
                "files": {
                    "rethinkify-1.0.0-setup.exe": {
                        "bytes": 8_420_000,
                        "sha256": "0" * 64,
                    },
                    "rethinkify-1.0.0-portable.zip": {
                        "bytes": 9_150_000,
                        "sha256": "1" * 64,
                    },
                    "rethinkify_1.0.0_amd64.deb": {
                        "bytes": 7_000_000,
                        "sha256": "2" * 64,
                    },
                },
            }
        }
        with TemporaryDirectory() as folder:
            manifest = Path(folder) / "releases.json"
            manifest.write_text(json.dumps(releases), encoding="utf-8")
            with patch("web.main._RELEASES", manifest):
                response = self.client.get("/")
                exe_redirect = self.client.get("/download/rethinkify-1.0.0-setup.exe")
                zip_redirect = self.client.get(
                    "/download/rethinkify-1.0.0-portable.zip"
                )
                deb_redirect = self.client.get("/download/rethinkify_1.0.0_amd64.deb")
                setup_redirect = self.client.get("/rethinkify-setup.exe")
                missing = self.client.get("/download/nonexistent.exe")

        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        page = PageParser()
        page.feed(html)
        downloads = [
            attrs["href"]
            for tag, attrs in page.elements
            if tag == "a" and "download" in attrs
        ]
        self.assertEqual(
            downloads,
            [
                "/download/rethinkify-1.0.0-setup.exe",
                "/download/rethinkify-1.0.0-portable.zip",
                "/download/rethinkify_1.0.0_amd64.deb",
            ],
        )
        self.assertIn("Version 1.0.0", html)
        self.assertIn("(.exe, 8.4&nbsp;MB)", html)
        self.assertIn("(9.2&nbsp;MB)", html)
        self.assertIn("Debian amd64 (.deb, 7.0&nbsp;MB)", html)
        self.assertEqual(exe_redirect.status_code, 302)
        self.assertEqual(
            exe_redirect.headers["Location"],
            "https://github.com/ZacWalk/rethinkify/releases/download/v1.0.0/rethinkify-1.0.0-setup.exe",
        )
        self.assertEqual(exe_redirect.headers.get("Cache-Control"), "public, max-age=3600")
        self.assertEqual(exe_redirect.headers.get("X-Robots-Tag"), "noindex, nofollow")
        self.assertEqual(zip_redirect.status_code, 302)
        self.assertEqual(
            zip_redirect.headers["Location"],
            "https://github.com/ZacWalk/rethinkify/releases/download/v1.0.0/rethinkify-1.0.0-portable.zip",
        )
        self.assertEqual(zip_redirect.headers.get("Cache-Control"), "public, max-age=3600")
        self.assertEqual(zip_redirect.headers.get("X-Robots-Tag"), "noindex, nofollow")
        self.assertEqual(setup_redirect.status_code, 302)
        self.assertEqual(deb_redirect.status_code, 302)
        self.assertEqual(
            deb_redirect.headers["Location"],
            "https://github.com/ZacWalk/rethinkify/releases/download/v1.0.0/rethinkify_1.0.0_amd64.deb",
        )
        self.assertEqual(deb_redirect.headers.get("Cache-Control"), "public, max-age=3600")
        self.assertEqual(deb_redirect.headers.get("X-Robots-Tag"), "noindex, nofollow")
        self.assertEqual(
            setup_redirect.headers["Location"],
            "https://github.com/ZacWalk/rethinkify/releases/download/v1.0.0/rethinkify-1.0.0-setup.exe",
        )
        self.assertEqual(setup_redirect.headers.get("Cache-Control"), "no-cache")
        self.assertEqual(
            setup_redirect.headers.get("X-Robots-Tag"), "noindex, nofollow"
        )
        self.assertEqual(missing.status_code, 404)

    def test_debian_is_offered_only_when_the_release_has_its_package(self) -> None:
        setup = "rethinkify-1.2.0-windows-x64-setup.exe"
        with TemporaryDirectory() as folder:
            published = Path(folder) / "releases.json"
            for names, debian in (
                ((setup,), False),
                ((setup, "rethinkify_1.2.0_amd64.deb"), True),
            ):
                with self.subTest(debian=debian):
                    release = {
                        "version": "1.2.0",
                        "tag": "v1.2.0",
                        "files": {name: {"bytes": 1_000_000} for name in names},
                    }
                    published.write_text(
                        json.dumps({"rethinkify": release}), encoding="utf-8"
                    )
                    with patch("web.main._RELEASES", published):
                        html = self.client.get("/").get_data(as_text=True)
                    self.assertEqual("Debian amd64" in html, debian)
                    self.assertEqual("For Windows and Linux." in html, debian)
                    self.assertIn("Version 1.2.0", html)

    def test_structured_data_declares_website_app_and_zac_person_id(self) -> None:
        match = re.search(
            r'<script type="application/ld\+json">\s*(.*?)\s*</script>',
            self.response.get_data(as_text=True),
            re.S,
        )
        assert match is not None
        graph = json.loads(match.group(1))["@graph"]
        nodes = {item["@type"]: item for item in graph}
        self.assertEqual(nodes["WebSite"]["@id"], "https://rethinkify.com/#website")
        self.assertEqual(nodes["WebSite"]["author"], {"@id": "https://zacwalk.com/#zac"})
        app_node = nodes["SoftwareApplication"]
        self.assertEqual(app_node["@id"], "https://rethinkify.com/#app")
        self.assertEqual(
            app_node["offers"],
            {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        )
        self.assertIs(app_node["isAccessibleForFree"], True)
        self.assertEqual(app_node["sameAs"], "https://github.com/ZacWalk/rethinkify")
        self.assertEqual(
            app_node["softwareHelp"], "https://github.com/ZacWalk/rethinkify/issues"
        )
        self.assertEqual(len(app_node["screenshot"]), 4)
        for shot_url in app_node["screenshot"]:
            self.assertTrue(
                shot_url.startswith("https://rethinkify.com/static/screenshots/")
            )
        self.assertEqual(nodes["Person"]["@id"], "https://zacwalk.com/#zac")

    def test_published_release_manifest_is_valid(self) -> None:
        releases = json.loads(
            (Path(app.root_path) / "releases.json").read_text(encoding="utf-8")
        )
        self.assertIn("rethinkify", releases)
        release = releases["rethinkify"]
        self.assertEqual(release["product"], "rethinkify")
        self.assertTrue(release["tag"].startswith("v"))
        extensions = sorted(name.rsplit(".", 1)[1] for name in release["files"])
        self.assertIn("exe", extensions)
        for details in release["files"].values():
            self.assertGreater(details["bytes"], 0)
            self.assertRegex(details["sha256"], r"^[0-9a-f]{64}$")

    def test_support_points_to_github_issues(self) -> None:
        self.assertIn(
            ("a", {"href": "https://github.com/ZacWalk/rethinkify/issues"}),
            self.page.elements,
        )
        support = self.client.get("/support")
        self.assertEqual(support.status_code, 301)
        self.assertEqual(support.headers["Location"], "/#support")

    def test_about_redirect_canonical_host_robots_sitemap_health_and_errors(
        self,
    ) -> None:
        about = self.client.get("/about")
        self.assertEqual(about.status_code, 301)
        self.assertEqual(about.headers["Location"], "/#about")

        www = self.client.get("/?from=github", base_url="https://www.rethinkify.com")
        self.assertEqual(www.status_code, 301)
        self.assertEqual(www.headers["Location"], "https://rethinkify.com/?from=github")

        health = self.client.get("/health", base_url="https://www.rethinkify.com")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_data(as_text=True), "ok")
        self.assertEqual(health.headers.get("Cache-Control"), "no-store")

        csp = self.response.headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)

        with self.client.get("/robots.txt") as robots:
            self.assertEqual(robots.status_code, 200)
            body = robots.get_data(as_text=True)
            self.assertIn("Sitemap: https://rethinkify.com/sitemap.xml", body)
            self.assertIn("Disallow: /health", body)
            self.assertIn("Disallow: /ver", body)
            self.assertIn("Disallow: /download/", body)

        with self.client.get("/sitemap.xml") as sitemap:
            self.assertEqual(sitemap.status_code, 200)
            root = ElementTree.fromstring(sitemap.get_data())
            self.assertEqual(
                [node.text for node in root.iter() if node.tag.endswith("}loc")],
                ["https://rethinkify.com/", "https://rethinkify.com/legal"],
            )
            self.assertEqual(
                [node.text for node in root.iter() if node.tag.endswith("}lastmod")],
                ["2026-12-31", "2026-12-31"],
            )
            self.assertFalse(
                any(
                    node.tag.endswith(("}changefreq", "}priority"))
                    for node in root.iter()
                )
            )

        missing = self.client.get("/does-not-exist")
        self.assertEqual(missing.status_code, 404)
        missing_html = missing.get_data(as_text=True)
        self.assertIn("Page not found", missing_html)
        self.assertIn('name="robots" content="noindex, follow"', missing_html)

    def test_legal_page_says_no_code_is_uploaded_and_what_is_sent(self) -> None:
        self.assertIn(("a", {"href": "/legal"}), self.page.elements)
        response = self.client.get("/legal")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "default-src 'none'", response.headers.get("Content-Security-Policy", "")
        )
        html = response.get_data(as_text=True)
        page = PageParser()
        page.feed(html)
        self.assertEqual(sum(tag == "h1" for tag, _ in page.elements), 1)
        self.assertEqual(
            [attrs.get("id") for tag, attrs in page.elements if tag == "main"], ["main"]
        )
        self.assertIn(
            ("link", {"rel": "canonical", "href": "https://rethinkify.com/legal"}),
            page.elements,
        )
        found = re.search(r"<title>(.*?)</title>", html, re.S)
        assert found is not None
        self.assertEqual(unescape(found.group(1)), "Legal & Privacy | Rethinkify")
        text = unescape(re.sub(r"\s+", " ", html))
        # The commands Rethinkify names, so the page tells a user what to turn off.
        for fact in (
            "No local code files are ever uploaded.",
            "Help > Check for Updates",
            "Rethinkify asks GitHub for its latest release.",
            "The earlier version 1.0.0 checks for updates at rethinkify.com",
            "rethinkify.com passes these on to diffractor.com",
            "Help > Send Crash Reports",
            "a crash is reported automatically by the next start",
            "older than 30 days",
            "help@diffractor.com",
            "Mozilla Public License 2.0",
            "version 1.0.0 was released under the MIT License",
        ):
            with self.subTest(fact=fact):
                self.assertIn(fact, text)

    def test_html_pages_set_cache_control_etag_and_legal_slash_redirects(
        self,
    ) -> None:
        expected_cc = "public, max-age=300, stale-while-revalidate=86400"
        for path in ("/", "/legal"):
            with self.subTest(path=path):
                first = self.client.get(path)
                self.assertEqual(first.status_code, 200)
                self.assertEqual(first.headers.get("Cache-Control"), expected_cc)
                etag = first.headers.get("ETag")
                self.assertTrue(etag)
                second = self.client.get(path, headers={"If-None-Match": etag})
                self.assertEqual(second.status_code, 304)
                self.assertEqual(second.headers.get("Cache-Control"), expected_cc)

        legal_slash = self.client.get("/legal/")
        self.assertEqual(legal_slash.status_code, 301)
        self.assertEqual(legal_slash.headers["Location"], "/legal")


if __name__ == "__main__":
    unittest.main()
