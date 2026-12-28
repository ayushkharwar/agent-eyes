import json
import os
import sys
import time
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import extract


class HostValidationTests(unittest.TestCase):
    def test_detects_reject_spoofed_hosts(self):
        bad = [
            "https://x.com.evil.test/a/status/123456789",
            "https://evil.test/?u=https://x.com/a/status/123456",
            "https://notx.com/a/status/123456",
            "https://evil.test/https://x.com/a/status/123456",
            "https://instagram.com.evil.test/p/ABC/",
            "https://evil.test/instagram.com/p/ABC/",
            "https://threads.net.evil.test/@a/post/ABC",
            "https://tiktok.com.evil.test/@u/video/123",
            "https://youtube.com.evil.test/watch?v=abcdefghijk",
            "https://youtu.be.evil.test/abcdefghijk",
            "https://reddit.com.evil.test/r/t/comments/abc123/x/",
            "https://bsky.app.evil.test/profile/a/post/b",
        ]
        for u in bad:
            for name, fn in (("x", extract.detect_x), ("instagram", extract.detect_instagram),
                             ("threads", extract.detect_threads), ("tiktok", extract.detect_tiktok),
                             ("youtube", extract.detect_yt), ("reddit", extract.detect_reddit),
                             ("bsky", extract.detect_bsky)):
                self.assertFalse(fn(u), f"{name} accepted {u}")
        good = [
            (extract.detect_x, "https://x.com/alice/status/123456789"),
            (extract.detect_x, "https://mobile.twitter.com/alice/status/123456789"),
            (extract.detect_instagram, "https://www.instagram.com/reel/ABC123/"),
            (extract.detect_threads, "https://www.threads.com/@a/post/ABC"),
            (extract.detect_tiktok, "https://vm.tiktok.com/ZMabc/"),
            (extract.detect_tiktok, "https://www.tiktok.com/@u/video/123456"),
            (extract.detect_tiktok, "https://www.tiktok.com/t/ZMabc/"),
            (extract.detect_yt, "https://www.youtube.com/watch?v=abcdefghijk"),
            (extract.detect_yt, "https://youtu.be/abcdefghijk"),
            (extract.detect_yt, "https://www.youtube.com/shorts/abcdefghijk"),
            (extract.detect_reddit, "https://old.reddit.com/r/test/comments/abc123/example/"),
            (extract.detect_bsky, "https://bsky.app/profile/a.bsky.social/post/abc123"),
        ]
        for fn, u in good:
            self.assertTrue(fn(u), u)

    def test_youtube_watch_requires_v_parameter(self):
        self.assertFalse(extract.detect_yt("https://www.youtube.com/watch?list=abc"))
        self.assertFalse(extract.detect_yt("https://www.youtube.com/"))
        self.assertTrue(extract.detect_yt("https://www.youtube.com/watch?list=x&v=abcdefghijk"))

    def test_private_host_helper(self):
        for h in ("127.0.0.1", "localhost", "10.0.0.5", "192.168.1.1", "169.254.169.254",
                  "::1", "foo.local", "x.internal", ""):
            self.assertTrue(extract._is_private_host(h), h)
        for h in ("example.com", "www.instagram.com", "x.com"):
            self.assertFalse(extract._is_private_host(h), h)

    def test_browser_url_ok(self):
        self.assertTrue(extract._browser_url_ok("https://www.instagram.com/p/X/embed/captioned/"))
        self.assertTrue(extract._browser_url_ok("https://www.threads.net/@a/post/B/embed"))
        for u in ("http://www.instagram.com/p/X/", "https://example.com/p/X/",
                  "https://127.0.0.1/p/X/", "https://www.instagram.com.evil.test/p/X/",
                  "file:///etc/passwd"):
            self.assertFalse(extract._browser_url_ok(u), u)


class ContentValidationTests(unittest.TestCase):
    def test_threads_embed_content_ignores_footer_and_nav(self):
        body = ("<html><body><footer>Privacy Policy and Terms of Service</footer>"
                "<nav>Home Explore Settings Terms of Service and Privacy Policy</nav></body></html>")
        text, imgs = extract._threads_embed_content(body)
        self.assertIsNone(text)
        self.assertEqual(imgs, [])
        good = ('<html><body><footer>Privacy Policy</footer>'
                '<div>This is a long enough thread post caption text for the test</div></body></html>')
        text2, _ = extract._threads_embed_content(good)
        self.assertIn("long enough thread post", text2)

    def test_parse_ig_body_loading_shell_is_none(self):
        pad = "<!--" + "x" * 550 + "-->"
        self.assertIsNone(extract._parse_ig_body(pad + "<main>Loading</main>"))
        self.assertIsNone(extract._parse_ig_body('<html><form id="loginForm"></form>' + pad + "</html>"))
        img = '<img class="EmbeddedMediaImage" src="https://cdn.example/x.jpg">'
        got = extract._parse_ig_body("<html>" + pad + img + "</html>")
        self.assertEqual(got["status"], "ok")
        self.assertEqual(got["photos"], ["https://cdn.example/x.jpg"])

    def test_html_error_accepts_technical_titles(self):
        self.assertFalse(extract._html_error("<html><head><title>403 Forbidden explained - YouTube</title>"
                                             "</head><body>" + "x" * 500 + "</body></html>"))
        self.assertTrue(extract._html_error("<html><head><title>403 Forbidden - YouTube</title>"
                                            "</head><body>" + "x" * 500 + "</body></html>"))

    def test_to_int_and_timestamp_still_stable(self):
        self.assertEqual(extract.to_int("1.2K"), 1200)
        self.assertEqual(extract.to_iso_utc("2026-12-27T12:01:47-08:00"), "2026-12-27T20:01:47Z")


class Round2HardeningTests(unittest.TestCase):
    def test_private_host_bypass_forms_are_private(self):
        for h in ("localhost.", "127.0.0.1.", "2130706433", "0x7f000001", "017700000001",
                  "%31%32%37.0.0.1", "user@example.com", "a\\b.example.com", "example.com%00",
                  "intranet", "metadata.google.internal", "[::1]"):
            self.assertTrue(extract._is_private_host(h), h)
        self.assertFalse(extract._is_private_host("github.com"))
        self.assertFalse(extract._is_private_host("news.ycombinator.com"))

    def test_userinfo_and_backslash_urls_rejected(self):
        self.assertFalse(extract._browser_url_ok("https://***@www.instagram.com/p/X/"))
        self.assertFalse(extract._browser_url_ok("https://www.instagram.com\\@evil.test/p/X/"))
        self.assertFalse(extract._redirect_allowed("https://example.com/a",
                                                   "https://***@example.com/b"))
        for u in ("ftp://example.com/x", "file:///etc/passwd"):
            self.assertEqual(extract.http(u), (0, ""))

    def test_http_blocks_https_private_literal_before_any_request(self):
        with unittest.mock.patch.object(extract, "_run_bounded",
                                        side_effect=AssertionError("must not run")):
            self.assertEqual(extract.http("https://127.0.0.1/x"), (0, ""))
            self.assertEqual(extract.http("https://localhost./x"), (0, ""))

    def test_reddit_row_without_id_is_rejected(self):
        payload = {"data": [{"title": "Unrelated story"}]}
        calls = []

        def fake(url, **kw):
            calls.append(url)
            if "arctic-shift" in url:
                return 200, json.dumps(payload)
            return 0, ""

        orig = extract.http
        extract.http = fake
        try:
            out = extract.blank("reddit", "https://www.reddit.com/r/test/comments/abc123/example/")
            got = extract.get_reddit("https://www.reddit.com/r/test/comments/abc123/example/", out)
        finally:
            extract.http = orig
        self.assertFalse(got)
        self.assertFalse(out["ok"])

    def test_youtube_exact_error_title_with_metadata_is_valid(self):
        page = ('<title>403 Forbidden - YouTube</title>'
                '{"videoId":"abcdefghijk","playabilityStatus":{"status":"OK"},'
                '"videoDetails":{"shortDescription":"A tutorial"},"ownerChannelName":"Chan"}')
        orig = extract.http
        extract.http = lambda url, **kw: (200, page)
        try:
            out = extract.blank("youtube", "https://www.youtube.com/watch?v=abcdefghijk")
            got = extract.get_youtube("https://www.youtube.com/watch?v=abcdefghijk", out)
        finally:
            extract.http = orig
        self.assertTrue(got)
        self.assertTrue(out["ok"])
        self.assertEqual(out["text"], "A tutorial")

    def test_threads_wall_phrase_and_missing_evidence_rejected(self):
        wall = ('<html><head><title>403 Forbidden | Cloudflare</title></head>'
                '<body><a href="https://www.threads.net/@someone/post/CxYz123abc">x</a>'
                '<div>Enable JavaScript and cookies to continue</div></body></html>')
        noevidence = '<html><body><div>This is a long enough thread post caption text but no anchor</div></body></html>'
        orig = extract.http
        try:
            extract.http = lambda url, **kw: (200, wall) if "/embed" in url else (0, "")
            out = extract.blank("threads", "https://www.threads.net/@someone/post/CxYz123abc")
            self.assertFalse(extract.get_threads("https://www.threads.net/@someone/post/CxYz123abc", out))
            extract.http = lambda url, **kw: (200, noevidence) if "/embed" in url else (0, "")
            out2 = extract.blank("threads", "https://www.threads.net/@someone/post/CxYz123abc")
            self.assertFalse(extract.get_threads("https://www.threads.net/@someone/post/CxYz123abc", out2))
        finally:
            extract.http = orig

    def test_instagram_removed_phrase_inside_caption_keeps_post(self):
        pad = "<!--" + "x" * 600 + "-->"
        body = ('<html><body>' + pad + '<div class="Caption">The link to this photo was removed</div>'
                '<img class="EmbeddedMediaImage" src="https://cdn.example/x.jpg"></body></html>')
        parsed = extract._parse_ig_body(body)
        self.assertEqual(parsed["status"], "ok")
        self.assertEqual(parsed["photos"], ["https://cdn.example/x.jpg"])
        removed_only = "<html><body>" + pad + "The link to this photo may have been removed.</body></html>"
        self.assertEqual(extract._parse_ig_body(removed_only)["status"], "removed")

    def test_run_bounded_reaps_child_on_overflow(self):
        import tempfile, time as _t
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            pidfile = tf.name
        script = (f"import os,time; open({pidfile!r},'w').write(str(os.getpid())); "
                  "print('x'*100000, flush=True); time.sleep(30)")
        rc, out = extract._run_bounded([__import__("sys").executable, "-c", script], 5, 1000)
        self.assertIsNone(rc)
        self.assertEqual(out, b"")
        time.sleep(0.2)
        pid = int(open(pidfile).read() or 0)
        os.unlink(pidfile)
        alive = True
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, ValueError):
            alive = False
        except PermissionError:
            alive = True
        self.assertFalse(alive, "child process survived the kill")


if __name__ == "__main__":
    unittest.main()
