import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import extract

IG_URL = "https://www.instagram.com/p/Example/"


def boom(*a, **k):
    raise AssertionError("unexpected browser call")


class BrowserBackendTests(unittest.TestCase):
    def setUp(self):
        self._orig_mode = extract.BROWSER_MODE
        self._orig_blood = extract._blood_dump_dom
        self._orig_chrome = extract._chrome_dump_instagram

    def tearDown(self):
        extract.BROWSER_MODE = self._orig_mode
        extract._blood_dump_dom = self._orig_blood
        extract._chrome_dump_instagram = self._orig_chrome

    def test_parse_cli_defaults(self):
        args, pretty, mode = extract._parse_cli(["https://x.com/a/status/1"])
        self.assertEqual(args, ["https://x.com/a/status/1"])
        self.assertFalse(pretty)
        self.assertEqual(mode, "legacy")

    def test_parse_cli_browser_forms(self):
        for form in (["--browser", "blood"], ["--browser=blood"]):
            args, _, mode = extract._parse_cli(form + ["https://x.com/a/status/1", "--pretty"])
            self.assertEqual(mode, "blood")
            self.assertEqual(args, ["https://x.com/a/status/1"])
        self.assertEqual(extract._parse_cli(["--browser", "CHROMIUM"])[2], "chromium")
        self.assertEqual(extract._parse_cli(["--browser", "none"])[2], "none")

    def test_unknown_mode_is_rejected_by_mode_list(self):
        self.assertNotIn("bogus", extract.BROWSER_MODES)
        self.assertEqual(set(extract.BROWSER_MODES), {"legacy", "auto", "blood", "chromium", "none"})

    def test_parse_cli_rejects_bad_browser_values(self):
        for argv in (["--browser", "bogus", "https://x.com/a/status/1"], ["--browser"],
                     ["--browser", "--pretty", "https://x.com/a/status/1"],
                     ["--browser=nonee", "https://x.com/a/status/1"]):
            with self.assertRaises(SystemExit):
                extract._parse_cli(argv)

    def test_mode_legacy_uses_chromium_only(self):
        extract.BROWSER_MODE = "legacy"
        extract._blood_dump_dom = boom
        extract._chrome_dump_instagram = lambda *a, **k: "<html>chrome</html>"
        self.assertEqual(extract._browser_dom(IG_URL), "<html>chrome</html>")

    def test_mode_none_never_launches_a_browser(self):
        extract.BROWSER_MODE = "none"
        extract._blood_dump_dom = boom
        extract._chrome_dump_instagram = boom
        self.assertEqual(extract._browser_dom(IG_URL), "")

    def test_mode_blood_prefers_blood_and_skips_chromium(self):
        extract.BROWSER_MODE = "blood"
        extract._blood_dump_dom = lambda *a, **k: "<html>blood</html>"
        extract._chrome_dump_instagram = boom
        self.assertEqual(extract._browser_dom(IG_URL), "<html>blood</html>")

    def test_mode_chromium_never_calls_blood(self):
        extract.BROWSER_MODE = "chromium"
        extract._blood_dump_dom = boom
        extract._chrome_dump_instagram = lambda *a, **k: "<html>chrome</html>"
        self.assertEqual(extract._browser_dom(IG_URL), "<html>chrome</html>")

    def test_mode_auto_falls_back_to_chromium_when_blood_empty(self):
        extract.BROWSER_MODE = "auto"
        extract._blood_dump_dom = lambda *a, **k: ""
        extract._chrome_dump_instagram = lambda *a, **k: "<html>chrome</html>"
        self.assertEqual(extract._browser_dom(IG_URL), "<html>chrome</html>")

    def test_mode_auto_prefers_blood_when_it_returns_a_page(self):
        extract.BROWSER_MODE = "auto"
        extract._blood_dump_dom = lambda *a, **k: "<html>blood</html>"
        extract._chrome_dump_instagram = boom
        self.assertEqual(extract._browser_dom(IG_URL), "<html>blood</html>")

    def test_mode_auto_continues_to_chromium_when_blood_fails_validation(self):
        extract.BROWSER_MODE = "auto"
        extract._blood_dump_dom = lambda *a, **k: "<html>login wall</html>"
        extract._chrome_dump_instagram = lambda *a, **k: "<html>real post</html>"
        got = extract._browser_dom(IG_URL, validate=lambda b: "login wall" not in b)
        self.assertEqual(got, "<html>real post</html>")

    def test_browser_routing_rejects_non_platform_and_private_hosts(self):
        extract.BROWSER_MODE = "auto"
        extract._blood_dump_dom = boom
        extract._chrome_dump_instagram = boom
        for url in ("https://example.com/x", "http://www.instagram.com/p/x/",
                    "https://127.0.0.1/p/x/", "https://instagram.com.evil.test/p/x/",
                    "https://localhost/p/x/"):
            self.assertEqual(extract._browser_dom(url), "", url)

    def test_blood_isolated_ready_requires_docker(self):
        with mock.patch.object(extract.shutil, "which", return_value=None):
            self.assertFalse(extract._blood_isolated_ready())
            self.assertEqual(extract._blood_dump_dom(IG_URL), "")

    def test_blood_dump_uses_hardened_docker_with_minimal_env(self):
        captured = {}

        def fake_bounded(cmd, timeout, max_bytes, env=None):
            captured["cmd"] = cmd
            captured["env"] = env
            captured["timeout"] = timeout
            captured["max_bytes"] = max_bytes
            return 0, b"<html>ok</html>"

        with mock.patch.dict(os.environ, {"AE_SECRET_MARKER": "leak-me", "HOME": "/home/real"}):
            with mock.patch.object(extract.shutil, "which", return_value="/usr/bin/docker"), \
                    mock.patch.object(extract, "_blood_isolated_ready", return_value=True), \
                    mock.patch.object(extract, "_run_bounded", side_effect=fake_bounded):
                out = extract._blood_dump_dom(IG_URL, timeout=9)
        self.assertEqual(out, "<html>ok</html>")
        cmd = captured["cmd"]
        self.assertEqual(cmd[:2], ["/usr/bin/docker", "run"])
        self.assertIn(extract.BLOOD_IMAGE, cmd)
        for flag in ("--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
                     "--pids-limit", "--memory", "2g", "--cpus", "--user", "65534:65534"):
            self.assertIn(flag, cmd)
        self.assertNotIn("--allow-private-networks", cmd)
        self.assertEqual(cmd[-2], "html")
        self.assertEqual(cmd[-1], IG_URL)
        env = captured["env"]
        self.assertNotIn("AE_SECRET_MARKER", env)
        self.assertNotEqual(env.get("HOME"), "/home/real")
        self.assertEqual(set(env.keys()), {"PATH", "HOME", "LANG"})
        self.assertGreaterEqual(captured["timeout"], 9)

    def test_blood_dump_rejects_private_or_foreign_urls_before_running(self):
        with mock.patch.object(extract, "_run_bounded", side_effect=AssertionError("must not run")):
            self.assertEqual(extract._blood_dump_dom("https://127.0.0.1/x"), "")
            self.assertEqual(extract._blood_dump_dom("https://example.com/x"), "")
            self.assertEqual(extract._blood_dump_dom("http://www.instagram.com/p/x/"), "")

    def test_blood_dump_timeout_or_error_returns_empty(self):
        with mock.patch.object(extract.shutil, "which", return_value="/usr/bin/docker"), \
                mock.patch.object(extract, "_blood_isolated_ready", return_value=True), \
                mock.patch.object(extract, "_run_bounded", return_value=(None, b"")):
            self.assertEqual(extract._blood_dump_dom(IG_URL), "")
        with mock.patch.object(extract.shutil, "which", return_value="/usr/bin/docker"), \
                mock.patch.object(extract, "_blood_isolated_ready", return_value=True), \
                mock.patch.object(extract, "_run_bounded", return_value=(3, b"partial")):
            self.assertEqual(extract._blood_dump_dom(IG_URL), "")

    def test_instagram_uses_browser_rung_when_http_is_walled(self):
        extract.BROWSER_MODE = "blood"
        html = ('<html><body><!--' + ('pad ' * 400) + '-->'
                '<img class="EmbeddedMediaImage" src="https://scontent.cdn/x.jpg">'
                '<div class="UsernameText">someone</div></body></html>')
        extract._blood_dump_dom = lambda *a, **k: html
        orig_http = extract.http
        extract.http = lambda url, **kw: (200, "Log in to continue " + "x" * 600)
        try:
            out = extract.blank("instagram", IG_URL)
            got = extract.get_instagram(IG_URL, out)
        finally:
            extract.http = orig_http
        self.assertTrue(got)
        self.assertTrue(out["ok"])
        self.assertEqual(out["media"]["photos"], ["https://scontent.cdn/x.jpg"])
        self.assertEqual(out["author"]["handle"], "someone")

    def test_run_bounded_caps_output_and_time(self):
        import sys as _sys
        rc, out = extract._run_bounded([_sys.executable, "-c", "print('x' * 5000)"], 5, 1000)
        self.assertIsNone(rc)
        self.assertEqual(out, b"")
        rc2, out2 = extract._run_bounded([_sys.executable, "-c", "print('ok')"], 5, 1000)
        self.assertEqual(rc2, 0)
        self.assertIn(b"ok", out2)
        rc3, _ = extract._run_bounded([_sys.executable, "-c", "import time; time.sleep(5)"], 0.5, 1000)
        self.assertIsNone(rc3)


if __name__ == "__main__":
    unittest.main()
