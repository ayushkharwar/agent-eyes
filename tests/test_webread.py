import importlib.util
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "integrations", "webread.py")
spec = importlib.util.spec_from_file_location("webread", PATH)
webread = importlib.util.module_from_spec(spec)
spec.loader.exec_module(webread)


class WebreadTests(unittest.TestCase):
    def test_canonical_url_strips_utm_and_sorts_query(self):
        u = webread.canonical_url("https://Example.COM/Path?b=2&utm_source=x&a=1#frag")
        self.assertEqual(u, "https://example.com/Path?a=1&b=2")

    def test_blood_routes_first_for_threads_and_instagram(self):
        calls = []

        def fake(name):
            def f(url, timeout=0):
                calls.append(name)
                return "x" * 300, ""
            return f

        with mock.patch.dict(webread.BACKENDS, {k: fake(k) for k in ("crawl4ai", "blood", "chromium")}):
            with mock.patch.object(webread, "read_cache", return_value=None), \
                    mock.patch.object(webread, "write_cache"):
                r = webread.route("https://www.threads.net/@a/post/1", "auto", 60, False)
                self.assertEqual(r["backend"], "blood")
                self.assertEqual(calls[0], "blood")
                r2 = webread.route("https://example.com/article", "auto", 60, False)
                self.assertEqual(r2["backend"], "crawl4ai")

    def test_route_falls_through_and_reports_errors(self):
        seq = []

        def make(name, out):
            def f(url, timeout=0):
                seq.append(name)
                return out
            return f

        with mock.patch.dict(webread.BACKENDS, {
                "crawl4ai": make("crawl4ai", ("", "crawl4ai: empty")),
                "blood": make("blood", ("", "blood: isolation unavailable")),
                "chromium": make("chromium", ("good " * 100, ""))}):
            with mock.patch.object(webread, "read_cache", return_value=None), \
                    mock.patch.object(webread, "write_cache"):
                r = webread.route("https://example.com/x", "auto", 60, False)
        self.assertEqual(r["backend"], "chromium")
        self.assertEqual(seq, ["crawl4ai", "blood", "chromium"])
        self.assertIn("blood: isolation unavailable", r["errors"])

    def test_blood_requires_docker_isolation_and_never_uses_host_binary(self):
        with mock.patch.object(webread.shutil, "which", return_value=None), \
                mock.patch.object(webread, "_run_bounded", side_effect=AssertionError("must not run")):
            text, err = webread.from_blood("https://example.com/article")
        self.assertEqual(text, "")
        self.assertIn("isolation unavailable", err)

    def test_blood_uses_hardened_docker_and_minimal_env(self):
        captured = {}

        def fake_bounded(cmd, timeout, max_bytes, env=None):
            captured["cmd"] = cmd
            captured["env"] = env
            captured["max_bytes"] = max_bytes
            return 0, ("# Title\n" + "content " * 100).encode()

        with mock.patch.dict(os.environ, {"AE_SECRET_MARKER": "x", "HOME": "/home/real"}):
            with mock.patch.object(webread.shutil, "which", return_value="/usr/bin/docker"), \
                    mock.patch.object(webread, "_blood_isolated_ready", return_value=True), \
                    mock.patch.object(webread, "_run_bounded", side_effect=fake_bounded):
                text, err = webread.from_blood("https://example.com/article")
        self.assertTrue(text)
        self.assertEqual(err, "")
        cmd = captured["cmd"]
        self.assertEqual(cmd[:2], ["/usr/bin/docker", "run"])
        for flag in ("--read-only", "--cap-drop", "ALL", "no-new-privileges:true",
                     "--pids-limit", "--memory", "2g", "--cpus", "--user", "65534:65534"):
            self.assertIn(flag, cmd)
        self.assertIn(webread.BLOOD_IMAGE, cmd)
        self.assertNotIn("AE_SECRET_MARKER", captured["env"])
        self.assertEqual(set(captured["env"].keys()), {"PATH", "HOME", "LANG"})
        self.assertNotEqual(captured["env"]["HOME"], "/home/real")
        self.assertEqual(captured["max_bytes"], webread.MAX_BYTES)

    def test_private_and_plain_http_urls_rejected_for_browsers(self):
        for url in ("https://127.0.0.1/x", "https://localhost/x", "http://example.com/x",
                    "https://169.254.169.254/latest/meta-data/"):
            text, err = webread.from_blood(url)
            self.assertEqual(text, "")
            self.assertIn("not allowed", err)
            text2, err2 = webread.from_chromium(url)
            self.assertEqual(text2, "")
            self.assertIn("not allowed", err2)

    def test_wall_page_is_not_content(self):
        self.assertFalse(webread.looks_like_content("Please log in to continue " * 50))
        self.assertTrue(webread.looks_like_content("Real article body " * 50))

    def test_cache_roundtrip_and_ttl(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(webread, "CACHE_DIR", td):
                webread.write_cache("https://example.com/a", "crawl4ai", "body")
                hit = webread.read_cache("https://example.com/a", 60)
                self.assertEqual(hit["backend"], "crawl4ai")
                self.assertIsNone(webread.read_cache("https://example.com/a", 0))
                self.assertEqual(os.listdir(td), [webread.cache_path("https://example.com/a").split("/")[-1]])

    def test_bounded_runner_caps_output(self):
        import sys as _sys
        rc, out = webread._run_bounded([_sys.executable, "-c", "print('x' * 5000)"], 5, 1000)
        self.assertIsNone(rc)
        self.assertEqual(out, b"")

    def test_userinfo_and_backslash_urls_are_not_routed(self):
        for u in ("https://***@example.com/x", "https://example.com\\@evil.test/x"):
            r = webread.route(u, "auto", 60, False)
            self.assertIsNone(r["backend"])
            self.assertIn("invalid url", r["errors"][0])

    def test_blood_first_uses_hostname_not_netloc(self):
        calls = []

        def fake(name):
            def f(url, timeout=0):
                calls.append((name, url))
                return "x" * 300, ""
            return f

        with mock.patch.dict(webread.BACKENDS, {k: fake(k) for k in ("crawl4ai", "blood", "chromium")}):
            with mock.patch.object(webread, "read_cache", return_value=None), \
                    mock.patch.object(webread, "write_cache"):
                r = webread.route("https://www.threads.net:443/@a/post/1", "auto", 60, False)
        self.assertEqual(r["backend"], "blood")
        self.assertEqual(calls[0][0], "blood")

    def test_private_host_bypass_forms(self):
        for h in ("localhost.", "127.0.0.1.", "2130706433", "%31%32%37.0.0.1"):
            self.assertTrue(webread._is_private_host(h), h)
            self.assertFalse(webread._browser_url_ok("https://" + h + "/x"), h)
        self.assertFalse(webread._browser_url_ok("https://***@example.com/"))



if __name__ == "__main__":
    unittest.main()
