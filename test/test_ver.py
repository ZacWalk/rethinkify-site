import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import web.main as rk_main
from web.main import app


class VersionCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = app.test_client()

    def _manifest_file(self, folder: str, version: str = "1.0.2") -> Path:
        releases = {
            "rethinkify": {
                "schema": 1,
                "product": "rethinkify",
                "version": version,
                "tag": f"v{version}",
                "files": {
                    f"rethinkify-{version}-setup.exe": {
                        "bytes": 8_500_000,
                        "sha256": "0" * 64,
                    },
                    f"rethinkify-{version}-portable.zip": {
                        "bytes": 9_200_000,
                        "sha256": "1" * 64,
                    },
                },
            }
        }
        manifest = Path(folder) / "releases.json"
        manifest.write_text(json.dumps(releases), encoding="utf-8")
        return manifest

    def test_ver_returns_none_before_first_release(self) -> None:
        with TemporaryDirectory() as folder:
            manifest = Path(folder) / "releases.json"
            manifest.write_text("{}", encoding="utf-8")
            with (
                patch("web.main._RELEASES", manifest),
                patch("web.main._schedule_diffractor_report") as schedule,
            ):
                resp = self.client.get("/ver?v=0.1.0")
                setup = self.client.get("/rethinkify-setup.exe")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        self.assertEqual(resp.headers.get("X-Robots-Tag"), "noindex, nofollow")
        self.assertEqual(resp.get_json(), {"current_version": "", "action": "none"})
        self.assertEqual(setup.status_code, 404)
        schedule.assert_called_once_with({"v": "0.1.0"})

    def test_ver_prompts_older_version_and_never_downgrades(self) -> None:
        with TemporaryDirectory() as folder:
            manifest = self._manifest_file(folder, "1.0.2")
            with (
                patch("web.main._RELEASES", manifest),
                patch("web.main._schedule_diffractor_report") as schedule,
            ):
                older = self.client.get("/ver?v=1.0.1&f=1&os=Windows+11&s=104811")
                older_short = self.client.get("/ver?v=1.0")
                current = self.client.get("/ver?v=1.0.2")
                current_four = self.client.get("/ver?v=1.0.2.0")
                newer = self.client.get("/ver?v=1.0.3")
                missing = self.client.get("/ver")
                malformed = self.client.get("/ver?v=not-a-version&os=" + "x" * 200)

        self.assertEqual(older.status_code, 200)
        self.assertEqual(older.headers.get("Cache-Control"), "no-store")
        self.assertEqual(older.headers.get("X-Robots-Tag"), "noindex, nofollow")
        self.assertEqual(
            older.get_json(), {"current_version": "1.0.2", "action": "update"}
        )
        self.assertEqual(
            older_short.get_json(), {"current_version": "1.0.2", "action": "update"}
        )
        self.assertEqual(
            current.get_json(), {"current_version": "1.0.2", "action": "none"}
        )
        self.assertEqual(
            current_four.get_json(), {"current_version": "1.0.2", "action": "none"}
        )
        self.assertEqual(
            newer.get_json(), {"current_version": "1.0.2", "action": "none"}
        )
        self.assertEqual(
            missing.get_json(), {"current_version": "1.0.2", "action": "none"}
        )
        self.assertEqual(
            malformed.get_json(), {"current_version": "1.0.2", "action": "none"}
        )

        self.assertEqual(schedule.call_count, 5)
        self.assertEqual(
            schedule.call_args_list[0].args[0],
            {"v": "1.0.1", "f": "1", "os": "Windows 11", "s": "104811"},
        )
        self.assertEqual(schedule.call_args_list[1].args[0], {"v": "1.0"})

    def test_ver_drops_unvalidated_forward_fields(self) -> None:
        with TemporaryDirectory() as folder:
            manifest = self._manifest_file(folder, "1.0.2")
            with (
                patch("web.main._RELEASES", manifest),
                patch("web.main._schedule_diffractor_report") as schedule,
            ):
                resp = self.client.get("/ver?v=1.0.1&f=yes&os=<script>&s=not-hex")
        self.assertEqual(resp.status_code, 200)
        schedule.assert_called_once_with({"v": "1.0.1"})

    def test_schedule_diffractor_report_posts_asynchronously(self) -> None:
        captured: dict[str, object] = {}
        done = threading.Event()

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _n=-1):
                return b'{"ok": true}'

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["method"] = req.get_method()
            captured["timeout"] = timeout
            captured["body"] = parse_qs(req.data.decode("utf-8"))
            done.set()
            return FakeResponse()

        with (
            patch.object(rk_main, "_IS_PROD", True),
            patch("web.main.urlopen", side_effect=fake_urlopen),
        ):
            future = rk_main._schedule_diffractor_report(
                {"v": "1.0.0", "f": "1", "os": "Windows 11", "s": "abc"}
            )
            self.assertIsNotNone(future)
            assert future is not None
            future.result(timeout=5)

        self.assertTrue(done.is_set())
        self.assertEqual(captured["url"], "https://diffractor.com/ver/rethinkify")
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(
            captured["body"],
            {"v": ["1.0.0"], "f": ["1"], "os": ["Windows 11"], "s": ["abc"]},
        )

    def test_schedule_diffractor_report_skips_in_local_mode(self) -> None:
        with (
            patch.object(rk_main, "_IS_PROD", False),
            patch.dict("os.environ", {}, clear=False),
            patch("web.main._send_diffractor_report") as send,
        ):
            self.assertIsNone(rk_main._schedule_diffractor_report({"v": "1.0.0"}))
            send.assert_not_called()

    def test_ver_never_fails_when_diffractor_report_errors_or_times_out(self) -> None:
        class SlowFuture:
            def result(self, timeout=None):
                raise TimeoutError("timed out")

        with TemporaryDirectory() as folder:
            manifest = self._manifest_file(folder, "1.0.2")
            with (
                patch("web.main._RELEASES", manifest),
                patch(
                    "web.main._schedule_diffractor_report",
                    return_value=SlowFuture(),
                ),
            ):
                resp = self.client.get("/ver?v=1.0.1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.get_json(), {"current_version": "1.0.2", "action": "update"}
        )


if __name__ == "__main__":
    unittest.main()
