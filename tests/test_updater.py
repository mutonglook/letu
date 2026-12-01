"""更新器无 Qt 单测：版本 / manifest / 校验 / 下载取消 / 日志轮转。

跑法：python tests/test_updater.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from letu.updater import ManifestError, NetworkError, CancelledError  # noqa: E402
from letu.updater import http, log, manifest, verify, version  # noqa: E402

_SHA = "a" * 64


def _manifest_raw(**overrides) -> dict:
    raw = {
        "schema": 1,
        "version": "2.6.0",
        "changelog": "- 新版界面\n- 云端更新",
        "published_at": "2026-12-01T09:00:00Z",
        "library_schema": 1,
        "packages": [{
            "platform": "win32", "arch": "x86_64", "url": "pkg/letu.zip",
            "sha256": _SHA, "size": 1024,
            "files": [{"path": "乐图.exe", "sha256": _SHA, "size": 1024}],
        }],
    }
    raw.update(overrides)
    return raw


class _Handler(BaseHTTPRequestHandler):
    payload = b"hello letu" * 4096

    def do_GET(self):  # noqa: N802
        if self.path == "/update.json":
            body = json.dumps(_manifest_raw()).encode("utf-8")
        elif self.path == "/slow":
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.payload)))
            self.end_headers()
            for _ in range(8):
                self.wfile.write(self.payload[:512])
                self.wfile.flush()
                threading.Event().wait(0.08)
            return
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class TestVersion(unittest.TestCase):
    def test_compare(self):
        self.assertEqual(version.compare("2.5.2", "2.6.0"), -1)
        self.assertEqual(version.compare("2.6.0", "2.6.0"), 0)
        self.assertEqual(version.compare("v2.6", "2.6.0"), 0)
        self.assertEqual(version.compare("2.6.0-rc1", "2.6.0"), -1)
        self.assertEqual(version.compare("2.6.0-rc1", "2.6.0-rc2"), -1)
        self.assertTrue(version.Version.parse("2.7.0").is_newer_than("2.6.0"))
        self.assertFalse(version.Version.parse("2.5.0").is_newer_than("2.6.0"))

    def test_bad_version(self):
        for text in ("", "abc", "2..1", "2.6.0+"):
            with self.assertRaises(ManifestError):
                version.Version.parse(text)


class TestManifest(unittest.TestCase):
    def test_valid_and_url_join(self):
        m = manifest.parse(_manifest_raw(), "https://example.invalid/letu/update.json")
        self.assertEqual(m.version, "2.6.0")
        pkg = m.package_for("win32", "x86_64")
        self.assertEqual(pkg.url, "https://example.invalid/letu/pkg/letu.zip")
        self.assertEqual(pkg.files[0].path, "乐图.exe")
        m.validate()

    def test_missing_fields(self):
        cases = [
            {"schema": 2},
            {"version": ""},
            {"version": "bad"},
            {"packages": []},
            {"packages": [{"platform": "win32", "arch": "x86_64", "url": "x.zip",
                           "sha256": _SHA, "size": 1, "files": []}]},
            {"packages": [{"platform": "win32", "arch": "x86_64", "url": "ftp://x",
                           "sha256": _SHA, "size": 1,
                           "files": [{"path": "a", "sha256": _SHA, "size": 1}]}]},
            {"packages": [{"platform": "win32", "arch": "x86_64", "url": "x.zip",
                           "sha256": "xyz", "size": 1,
                           "files": [{"path": "a", "sha256": _SHA, "size": 1}]}]},
            {"packages": [{"platform": "win32", "arch": "x86_64", "url": "x.zip",
                           "sha256": _SHA, "size": 1,
                           "files": [{"path": "../settings.json", "sha256": _SHA,
                                      "size": 1}]}]},
        ]
        for override in cases:
            with self.subTest(override=override), self.assertRaises(ManifestError):
                manifest.parse(_manifest_raw(**override))

    def test_bad_json(self):
        with self.assertRaises(ManifestError):
            manifest.parse(b"{not json")


class TestVerify(unittest.TestCase):
    def test_sha_and_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "pkg.bin"
            p.write_bytes(b"hello letu")
            expected = hashlib.sha256(b"hello letu").hexdigest()
            self.assertEqual(verify.sha256_file(p), expected)
            self.assertTrue(verify.verify(p, expected))
            self.assertFalse(verify.verify(p, "0" * 64))


class TestHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def test_fetch_and_download(self):
        base = f"http://127.0.0.1:{self.port}"
        raw = http.fetch(base + "/update.json", timeout=3)
        m = manifest.parse(raw, base + "/update.json")
        self.assertEqual(m.version, "2.6.0")
        with tempfile.TemporaryDirectory() as td:
            seen: list[int] = []
            dest = Path(td) / "pkg.zip"
            got = http.download(base + "/update.json", dest,
                                on_progress=lambda d, t, l: seen.append(d), timeout=3)
            self.assertEqual(got, dest)
            self.assertTrue(dest.is_file() and dest.stat().st_size > 0)
            self.assertTrue(seen and seen[-1] == dest.stat().st_size)
            with self.assertRaises(NetworkError):
                http.fetch(base + "/missing", timeout=3)

    def test_cancel_removes_temp(self):
        with tempfile.TemporaryDirectory() as td:
            event = threading.Event()
            dest = Path(td) / "slow.zip"
            timer = threading.Timer(0.25, event.set)
            timer.start()
            with self.assertRaises(CancelledError):
                http.download(f"http://127.0.0.1:{self.port}/slow", dest,
                              cancel=event, timeout=3)
            timer.join(timeout=1)
            self.assertFalse((Path(td) / "slow.zip.part").exists())


class TestLog(unittest.TestCase):
    def test_rotate_and_scrub(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "update.log"
            logger = log.UpdateLog(p)
            logger.log("check.start", "开始", {"qcloud_secret_key": "SHOULD_NOT_APPEAR",
                                              "version": "2.6.0"})
            text = p.read_text("utf-8")
            self.assertNotIn("SHOULD_NOT_APPEAR", text)
            self.assertIn("***", text)
            # F4：带签名 token 的 URL 不落明文（查询串截断 + 值级掩码）
            logger.log("check.start", "开始", {
                "url": "https://example.invalid/update.json?token=SUPERSECRET&x=1"})
            url_line = [ln for ln in p.read_text("utf-8").splitlines()
                        if "check.start" in ln][-1]
            self.assertNotIn("SUPERSECRET", url_line)
            self.assertNotIn("token=", url_line)
            logger.log("download.start", "开始", {"note": "sig=ABC123&ok=1"})
            self.assertNotIn("ABC123", p.read_text("utf-8"))
            p.write_text("x" * (1024 * 1024 + 10), "utf-8")
            log.rotate(p)
            self.assertTrue(p.with_name("update.log.1").exists())
            self.assertFalse(p.with_name("update.log.4").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
