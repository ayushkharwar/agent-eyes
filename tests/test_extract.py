import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import extract


def const_http(response):
    def fake(url, **kw):
        return response
    return fake


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self._orig_http = extract.http
        self._orig_headers = extract.http_headers
        self._orig_chrome = extract._chrome_dump_instagram
        self._orig_find_chrome = extract._find_chrome
        self._orig_mode = extract.BROWSER_MODE
        self._orig_blood = extract._blood_dump_dom
        extract.BROWSER_MODE = "chromium"
        extract._blood_dump_dom = lambda url, timeout=25: ""
        extract._chrome_dump_instagram = lambda *a, **k: ""

    def tearDown(self):
        extract.http = self._orig_http
        extract.http_headers = self._orig_headers
        extract._chrome_dump_instagram = self._orig_chrome
        extract._find_chrome = self._orig_find_chrome
        extract.BROWSER_MODE = self._orig_mode
        extract._blood_dump_dom = self._orig_blood

    def test_blank_schema_keys_and_public_api(self):
        out = extract.blank("x", "https://x.com/a/status/1")
        self.assertEqual(set(out.keys()), {
            "platform", "url", "id", "author", "text", "created_at",
            "metrics", "media", "source_method", "reason", "ok",
        })
        self.assertIsNone(out["reason"])
        self.assertEqual(set(out["author"].keys()), {"handle", "name", "followers"})
        self.assertEqual(set(out["metrics"].keys()), {"likes", "comments", "shares", "views"})
        self.assertEqual(set(out["media"].keys()), {"photos", "videos"})
        for name in ("blank", "http", "http_headers", "detect_x", "get_x",
                     "detect_instagram", "get_instagram", "detect_threads",
                     "get_threads", "detect_tiktok", "get_tiktok", "detect_bsky",
                     "get_bsky", "detect_reddit", "get_reddit", "detect_yt",
                     "get_youtube", "resolve_share_url", "extract"):
            self.assertTrue(callable(getattr(extract, name)), name)
        self.assertEqual(len(extract.PLATFORMS), 7)

    def test_to_int_normalization(self):
        cases = [
            (123, 123), ("1,234", 1234), ("1.2K", 1200), ("3.4M", 3400000),
            ("1B", 1000000000), ("2k", 2000), ("1.2m", 1200000), ("1b", 1000000000),
            (" 45 ", 45), (0, 0), ("abc", None), ("", None), (None, None),
            (True, None), ("1.5", None),
        ]
        for raw, expected in cases:
            got = extract.to_int(raw)
            self.assertEqual(got, expected, raw)
            if expected is not None:
                self.assertIs(type(got), int)

    def test_timestamp_normalization(self):
        cases = [
            ("Sun Dec 27 12:01:47 +0000 2026", "2026-12-27T12:01:47Z"),
            ("2026-12-27T12:01:47Z", "2026-12-27T12:01:47Z"),
            ("2026-12-27T12:01:47+05:30", "2026-12-27T06:31:47Z"),
            ("2026-12-27T12:01:47-05:00", "2026-12-27T17:01:47Z"),
            ("2026-12-27", "2026-12-27"),
            (1700000000, "2023-11-14T22:13:20Z"),
            ("1700000000", "2023-11-14T22:13:20Z"),
            ("2026-12-27T12:01:47", "2026-12-27T12:01:47"),
            ("15h", None), (None, None), ("", None), ("not a date", None),
        ]
        for raw, expected in cases:
            self.assertEqual(extract.to_iso_utc(raw), expected, raw)

    def test_http_reports_real_status_and_bounds_redirects(self):
        captured = {}

        def fake_bounded(cmd, timeout, max_bytes, env=None):
            captured["cmd"] = cmd
            return 0, b"hello\nworld\n__AE__403|"

        with mock.patch.object(extract, "_run_bounded", side_effect=fake_bounded):
            st, body = self._orig_http("https://example.test/x", follow=True)
        self.assertEqual((st, body), (403, "hello\nworld"))
        cmd = captured["cmd"]
        self.assertNotIn("-L", cmd)
        self.assertIn("--proto", cmd)
        self.assertEqual(cmd[cmd.index("--proto") + 1], "=http,https")
        self.assertIn("--max-filesize", cmd)
        self.assertEqual(cmd[-1], "https://example.test/x")

    def test_http_redirect_chase_validates_each_hop(self):
        calls = []

        def fake_bounded(cmd, timeout, max_bytes, env=None):
            calls.append(cmd[-1])
            if cmd[-1] == "https://example.test/start":
                return 0, b"\n__AE__302|https://example.test/next"
            return 0, b"done\n__AE__200|"

        with mock.patch.object(extract, "_run_bounded", side_effect=fake_bounded):
            st, body = self._orig_http("https://example.test/start")
        self.assertEqual((st, body), (200, "done"))
        self.assertEqual(calls, ["https://example.test/start", "https://example.test/next"])

        # a hop to a different site, to http, or to loopback is refused before any request
        for target in ("https://evil.test/x", "http://example.test/x",
                       "https://127.0.0.1/x", "https://localhost/x"):
            seen = []

            def fake_bad(cmd, timeout, max_bytes, env=None, target=target):
                seen.append(cmd[-1])
                if len(seen) == 1:
                    return 0, ("\n__AE__302|" + target).encode()
                return 0, b"__AE__200|"

            with mock.patch.object(extract, "_run_bounded", side_effect=fake_bad):
                self.assertEqual(self._orig_http("https://example.test/start"), (0, ""), target)
            self.assertEqual(seen, ["https://example.test/start"], target)

        # redirect loop is capped at 5 follow-ups
        hops = []

        def fake_loop(cmd, timeout, max_bytes, env=None):
            hops.append(cmd[-1])
            return 0, b"\n__AE__302|https://example.test/loop"

        with mock.patch.object(extract, "_run_bounded", side_effect=fake_loop):
            self.assertEqual(self._orig_http("https://example.test/start"), (0, ""))
        self.assertEqual(len(hops), 6)

    def test_http_variants(self):
        captured = {}

        def fake_bounded(cmd, timeout, max_bytes, env=None):
            captured["cmd"] = cmd
            return 0, b"body\n__AE__200|"

        with mock.patch.object(extract, "_run_bounded", side_effect=fake_bounded):
            st, body = self._orig_http("https://example.test/x", follow=False)
        self.assertEqual((st, body), (200, "body"))
        self.assertEqual(captured["cmd"][-1], "https://example.test/x")

        with mock.patch.object(extract, "_run_bounded", return_value=(0, b"\n__AE__200|")):
            self.assertEqual(self._orig_http("https://example.test/x"), (200, ""))

        for out, rc in ((b"", 0), (b"body\n", 28), (b"body\n__AE__abc|", 0), (b"nothing", 0)):
            with mock.patch.object(extract, "_run_bounded", return_value=(rc, out)):
                self.assertEqual(self._orig_http("https://example.test/x"), (0, ""))

        with mock.patch.object(extract, "_run_bounded", side_effect=TimeoutError("timeout")):
            self.assertEqual(self._orig_http("https://example.test/x"), (0, ""))

    def test_http_headers(self):
        raw = (b"HTTP/1.1 301 Moved Permanently\r\n"
               b"Location: https://example.test/target\r\n"
               b"Set-Cookie: a=b\r\n\r\n")
        with mock.patch.object(extract, "_run_bounded", return_value=(0, raw)):
            st, body, headers = self._orig_headers("https://example.test/x")
        self.assertEqual(st, 301)
        self.assertEqual(body, "")
        self.assertEqual(headers["location"], "https://example.test/target")
        self.assertEqual(headers["set-cookie"], "a=b")

        with mock.patch.object(extract, "_run_bounded", return_value=(28, raw)):
            self.assertEqual(self._orig_headers("https://example.test/x"), (0, "", {}))

        with mock.patch.object(extract, "_run_bounded", side_effect=TimeoutError("t")):
            self.assertEqual(self._orig_headers("https://example.test/x"), (0, "", {}))

    def test_x_fxtwitter_nested_fixture(self):
        fx = {
            "code": 200,
            "message": "OK",
            "tweet": {
                "id": "1234567890",
                "text": "hello from fx",
                "created_at": "Sun Dec 27 12:01:47 +0000 2026",
                "author": {"screen_name": "alice", "name": "Alice", "followers": "1,234"},
                "likes": "1.2K", "replies": "3", "retweets": "4", "views": "5K",
                "media": {"photos": [{"url": "https://pbs.twimg.com/p.jpg"}], "videos": []},
            },
        }

        def fake(url, **kw):
            if "api.fxtwitter.com" in url:
                return 200, json.dumps(fx)
            return 0, ""

        extract.http = fake
        url = "https://x.com/alice/status/1234567890"
        out = extract.blank("x", url)
        self.assertTrue(extract.get_x(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source_method"], "fxtwitter")
        self.assertEqual(out["id"], "1234567890")
        self.assertEqual(out["author"], {"handle": "alice", "name": "Alice", "followers": 1234})
        self.assertEqual(out["text"], "hello from fx")
        self.assertEqual(out["created_at"], "2026-12-27T12:01:47Z")
        self.assertEqual(out["metrics"], {"likes": 1200, "comments": 3, "shares": 4, "views": 5000})
        for value in out["metrics"].values():
            self.assertIn(type(value).__name__, ("int", "NoneType"))
        self.assertEqual(out["media"]["photos"], ["https://pbs.twimg.com/p.jpg"])

    def test_x_media_only_and_empty_tweet(self):
        fx_media = {
            "code": 200,
            "tweet": {
                "id": "123", "text": "",
                "created_at": "Sun Dec 27 12:01:47 +0000 2026",
                "author": {"screen_name": "alice", "name": "Alice"},
                "likes": 0, "replies": 0, "retweets": 0, "views": 0,
                "media": {"photos": [{"url": "https://pbs.twimg.com/only.jpg"}], "videos": []},
            },
        }
        extract.http = lambda url, **kw: (200, json.dumps(fx_media)) if "fxtwitter" in url else (0, "")
        url = "https://x.com/alice/status/123"
        out = extract.blank("x", url)
        self.assertTrue(extract.get_x(url, out))
        self.assertTrue(out["ok"])
        self.assertIsNone(out["text"])
        self.assertEqual(out["media"]["photos"], ["https://pbs.twimg.com/only.jpg"])

        fx_empty = {"code": 200, "tweet": {"id": "123", "text": "", "media": {}}}
        extract.http = lambda url, **kw: (200, json.dumps(fx_empty)) if "fxtwitter" in url else (0, "")
        out = extract.blank("x", url)
        self.assertFalse(extract.get_x(url, out))
        self.assertFalse(out["ok"])
        self.assertIsNone(out["text"])

    def test_x_code_error_and_missing_tweet(self):
        url = "https://x.com/alice/status/123"
        for payload in ({"code": 404, "message": "NOT_FOUND"}, {"code": 200}):
            extract.http = const_http((200, json.dumps(payload)))
            out = extract.blank("x", url)
            self.assertFalse(extract.get_x(url, out))
            self.assertFalse(out["ok"])
            self.assertIsNone(out["source_method"])

    def test_x_vxtwitter_flat_fixture(self):
        flat = {
            "date": "Sun Dec 27 12:01:47 +0000 2026",
            "user_name": "Alice A",
            "user_screen_name": "alice",
            "text": "flat text",
            "likes": "1,000",
            "retweets": "2.5K",
            "replies": 4,
            "views": "3.4M",
            "mediaURLs": ["https://pbs.twimg.com/p.jpg", "https://video.twimg.com/v.mp4"],
            "tweetID": "987654321",
            "url": "https://x.com/alice/status/987654321",
        }

        def fake(url, **kw):
            if "api.fxtwitter.com" in url:
                return 404, ""
            if "api.vxtwitter.com" in url:
                return 200, json.dumps(flat)
            return 0, ""

        extract.http = fake
        url = "https://x.com/alice/status/987654321"
        out = extract.blank("x", url)
        self.assertTrue(extract.get_x(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source_method"], "vxtwitter")
        self.assertEqual(out["id"], "987654321")
        self.assertEqual(out["author"]["handle"], "alice")
        self.assertEqual(out["author"]["name"], "Alice A")
        self.assertEqual(out["text"], "flat text")
        self.assertEqual(out["created_at"], "2026-12-27T12:01:47Z")
        self.assertEqual(out["metrics"], {"likes": 1000, "comments": 4,
                                          "shares": 2500, "views": 3400000})
        self.assertEqual(out["media"]["photos"], ["https://pbs.twimg.com/p.jpg"])
        self.assertEqual(out["media"]["videos"], ["https://video.twimg.com/v.mp4"])

    def test_x_syndication_fixture(self):
        syn = {
            "__typename": "Tweet",
            "id_str": "555",
            "text": "synd text",
            "created_at": "Sun Dec 27 12:01:47 +0000 2026",
            "favorite_count": "1,234",
            "conversation_count": "5",
            "user": {"screen_name": "synuser", "name": "Syn User"},
            "mediaDetails": [
                {"type": "photo", "media_url_https": "https://pbs.twimg.com/s.jpg"},
                {"type": "video", "video_info": {"variants": [
                    {"content_type": "video/mp4", "bitrate": 832000,
                     "url": "https://video.twimg.com/v.mp4"},
                    {"content_type": "application/x-mpegURL",
                     "url": "https://video.twimg.com/v.m3u8"},
                ]}},
            ],
        }

        def fake(url, **kw):
            if "api.fxtwitter.com" in url or "api.vxtwitter.com" in url:
                return 404, ""
            if "syndication" in url:
                return 200, json.dumps(syn)
            return 0, ""

        extract.http = fake
        url = "https://x.com/synuser/status/555"
        out = extract.blank("x", url)
        self.assertTrue(extract.get_x(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source_method"], "syndication")
        self.assertEqual(out["author"]["handle"], "synuser")
        self.assertEqual(out["text"], "synd text")
        self.assertEqual(out["created_at"], "2026-12-27T12:01:47Z")
        self.assertEqual(out["metrics"], {"likes": 1234, "comments": 5,
                                          "shares": None, "views": None})
        self.assertEqual(out["media"]["photos"], ["https://pbs.twimg.com/s.jpg?name=orig"])
        self.assertEqual(out["media"]["videos"], ["https://video.twimg.com/v.mp4"])

    def test_x_oembed_fixture(self):
        payload = {"html": "<blockquote><p>Oembed <b>text</b></p>"
                           "&mdash; Oembed Name (@oembed_user)</blockquote>"}

        def fake(url, **kw):
            if "api.fxtwitter.com" in url or "api.vxtwitter.com" in url or "syndication" in url:
                return 404, ""
            if "publish.twitter.com" in url:
                return 200, json.dumps(payload)
            return 0, ""

        extract.http = fake
        url = "https://x.com/oembed_user/status/777"
        out = extract.blank("x", url)
        self.assertTrue(extract.get_x(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source_method"], "oembed")
        self.assertEqual(out["text"], "Oembed text")
        self.assertEqual(out["author"], {"handle": "oembed_user", "name": "Oembed Name",
                                         "followers": None})
        self.assertIsNone(out["created_at"])
        self.assertEqual(out["metrics"], {"likes": None, "comments": None,
                                          "shares": None, "views": None})

    def test_instagram_media_only_and_removed_marker(self):
        pad = "<!-- " + ("p" * 600) + " -->"
        body = ("<html><body>" + pad +
                '<img class="EmbeddedMediaImage" src="https://cdn.example/p.jpg?a=1&amp;b=2">'
                "</body></html>")
        extract.http = lambda url, **kw: (200, body)
        url = "https://www.instagram.com/p/ABC123/"
        out = extract.blank("instagram", url)
        self.assertTrue(extract.get_instagram(url, out))
        self.assertTrue(out["ok"])
        self.assertIsNone(out["text"])
        self.assertEqual(out["media"]["photos"], ["https://cdn.example/p.jpg?a=1&b=2"])
        self.assertEqual(out["source_method"], "ig-embed-captioned")

        removed_body = ("<html><body>" + pad +
                        "The link to this photo may have been removed.</body></html>")
        extract.http = lambda url, **kw: (200, removed_body)
        out = extract.blank("instagram", url)
        self.assertTrue(extract.get_instagram(url, out))
        self.assertFalse(out["ok"])
        self.assertEqual(out["source_method"], "ig-embed(REMOVED)")
        self.assertIn("removed", out["reason"])
        self.assertIsNone(out["text"])
        self.assertEqual(out["media"], {"photos": [], "videos": []})

    def test_instagram_parses_caption_author_and_comment_count(self):
        pad = "<!-- " + ("p" * 600) + " -->"
        body = ("<html><body>" + pad +
                '<span class="UsernameText">alice</span>'
                '<div class="Caption">Hello<br>there</div>'
                '<span>View all 1,234 comments</span>'
                "</body></html>")
        extract.http = lambda url, **kw: (200, body)
        url = "https://www.instagram.com/p/ABC123/"
        out = extract.blank("instagram", url)
        self.assertTrue(extract.get_instagram(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["author"]["handle"], "alice")
        self.assertIn("Hello", out["text"])
        self.assertIn("there", out["text"])
        self.assertEqual(out["metrics"]["comments"], 1234)

    def test_instagram_wall_size_sanity_and_chrome_fallback(self):
        url = "https://www.instagram.com/p/ABC123/"
        for body in ("Log in " + ("x" * 600), "short", "<html>" + ("x" * 450000)):
            extract.http = const_http((200, body))
            out = extract.blank("instagram", url)
            self.assertFalse(extract.get_instagram(url, out))
            self.assertFalse(out["ok"])

        extract.http = lambda u, **kw: (403, "")
        extract._chrome_dump_instagram = lambda *a, **k: ""
        out = extract.blank("instagram", url)
        self.assertFalse(extract.get_instagram(url, out))
        self.assertFalse(out["ok"])

        valid_dom = ('<html><body><img class="EmbeddedMediaImage" '
                     'src="https://cdn.example/fallback.jpg"></body></html>')
        extract._chrome_dump_instagram = lambda *a, **k: valid_dom
        out = extract.blank("instagram", url)
        self.assertTrue(extract.get_instagram(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["media"]["photos"], ["https://cdn.example/fallback.jpg"])

    def test_chrome_dump_uses_fresh_temp_profile_without_sandbox_override(self):
        extract._chrome_dump_instagram = self._orig_chrome
        extract._find_chrome = lambda: "/fake/chrome"
        seen = {}

        def fake_bounded(cmd, timeout, max_bytes, env=None):
            idx = next(i for i, c in enumerate(cmd) if c.startswith("--user-data-dir="))
            path = cmd[idx].split("=", 1)[1]
            seen["cmd"] = cmd
            seen["path"] = path
            seen["exists"] = os.path.isdir(path)
            seen["env"] = env
            seen["max_bytes"] = max_bytes
            return 0, b"<html>ok</html>"

        with mock.patch.dict(os.environ, {"AE_SECRET_MARKER": "leak-me"}):
            with mock.patch.object(extract, "_run_bounded", side_effect=fake_bounded):
                body = extract._chrome_dump_instagram("https://www.instagram.com/p/X/embed/captioned/")
        self.assertEqual(body, "<html>ok</html>")
        self.assertTrue(seen["exists"])
        self.assertFalse(os.path.exists(seen["path"]))
        self.assertTrue(any(c.startswith("--user-data-dir=") for c in seen["cmd"]))
        self.assertNotIn("--no-" + "sandbox", seen["cmd"])
        self.assertNotIn("AE_SECRET_MARKER", seen["env"])
        self.assertEqual(seen["max_bytes"], 2_000_000)

        def failing_bounded(cmd, timeout, max_bytes, env=None):
            return 1, b""

        with mock.patch.object(extract, "_run_bounded", side_effect=failing_bounded):
            self.assertEqual(
                extract._chrome_dump_instagram("https://www.instagram.com/p/X/embed/captioned/"),
                "",
            )
        src = open(os.path.join(ROOT, "extract.py"), encoding="utf-8").read()
        self.assertNotIn("--no-" + "sandbox", src)
        self.assertIn("tempfile.TemporaryDirectory", src)

    def test_threads_detection_and_embed_host(self):
        for url in ("https://www.threads.net/@someone/post/CxYz123abc",
                    "https://www.threads.com/@someone/post/CxYz123abc"):
            self.assertTrue(extract.detect_threads(url))
        self.assertFalse(extract.detect_threads("https://example.com/@someone/post/abc"))
        seen = []

        def fake(url, **kw):
            seen.append(url)
            if "/embed" in url:
                return 200, ('<html><body><a href="https://www.threads.net/@someone/post/CxYz123abc">x</a>'
                             '<div>This is a long enough thread post caption text for the test</div></body></html>')
            return 0, ""

        extract.http = fake
        for host in ("threads.net", "threads.com"):
            url = f"https://www.{host}/@someone/post/CxYz123abc"
            out = extract.blank("threads", url)
            self.assertTrue(extract.get_threads(url, out))
            self.assertTrue(out["ok"])
            self.assertEqual(out["source_method"], "threads-embed")
            self.assertEqual(out["author"]["handle"], "someone")
            self.assertIn("long enough thread", out["text"])
            self.assertIsNone(out["created_at"])
        self.assertIn("https://www.threads.com/@someone/post/CxYz123abc/embed", seen)
        self.assertIn("https://www.threads.net/@someone/post/CxYz123abc/embed", seen)

    def test_threads_jina_metrics_and_relative_age_null(self):
        url = "https://www.threads.com/@someone/post/CxYz123abc"
        jina_body = (
            "Title: Post\n\nMarkdown Content:\n"
            f"[15h]({url})\n\n"
            "Thread caption text\n\n"
            "[![image](https://example.test/i.jpg)]\n"
            f"[media]({url}/media)\n\n1,234\n\n56\n\n"
            "x\n# [Thread 7.8K views]\nhttps://scontent.example/p.jpg\n"
        )

        def fake(u, **kw):
            if "/embed" in u:
                return 200, "<html><body>bot wall</body></html>"
            if "r.jina.ai" in u:
                return 200, jina_body
            return 0, ""

        extract.http = fake
        out = extract.blank("threads", url)
        self.assertTrue(extract.get_threads(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source_method"], "jina(threads)")
        self.assertEqual(out["text"], "Thread caption text")
        self.assertIsNone(out["created_at"])
        self.assertEqual(out["metrics"], {"likes": 1234, "comments": 56,
                                          "shares": None, "views": 7800})
        for value in out["metrics"].values():
            self.assertIn(type(value).__name__, ("int", "NoneType"))
        self.assertEqual(out["media"]["photos"], ["https://scontent.example/p.jpg"])

    def test_tiktok_short_links_resolve_and_validate(self):
        canonical = "https://www.tiktok.com/@creator/video/7400000000000000001"
        shorts = ("https://vm.tiktok.com/ZMabc123/",
                  "https://vt.tiktok.com/ZSxyz/",
                  "https://www.tiktok.com/t/ZT123/")
        extract.http_headers = lambda url, timeout=20: (301, "", {"location": canonical})
        for short in shorts:
            self.assertEqual(extract.resolve_share_url(short), canonical)

        calls = []

        def hop(url, timeout=20):
            calls.append(url)
            return 302, "", {"location": f"https://vm.tiktok.com/HOP{len(calls)}/"}

        extract.http_headers = hop
        self.assertEqual(extract.resolve_share_url("https://vm.tiktok.com/START/"),
                         "https://vm.tiktok.com/START/")
        self.assertEqual(len(calls), 5)

        for loc in ("https://evil.example/@a/video/1",
                    "http://www.tiktok.com/@a/video/1"):
            extract.http_headers = lambda url, timeout=20, loc=loc: (301, "", {"location": loc})
            self.assertEqual(extract.resolve_share_url("https://vm.tiktok.com/ABC/"),
                             "https://vm.tiktok.com/ABC/")

        extract.http_headers = lambda url, timeout=20: (200, "", {})
        self.assertEqual(extract.resolve_share_url("https://vm.tiktok.com/ABC/"),
                         "https://vm.tiktok.com/ABC/")

        reddit_target = "https://www.reddit.com/r/test/comments/xyz/title/"
        for short in ("https://www.reddit.com/r/test/s/abc", "https://redd.it/abc"):
            extract.http_headers = lambda url, timeout=20, loc=reddit_target: (
                301, "", {"location": loc})
            self.assertEqual(extract.resolve_share_url(short), reddit_target)
        extract.http_headers = lambda url, timeout=20: (
            302, "", {"location": "https://evil.example/r/test/comments/xyz/"})
        self.assertEqual(extract.resolve_share_url("https://redd.it/abc"),
                         "https://redd.it/abc")

        called = []
        extract.http_headers = lambda url, timeout=20: (called.append(url) or (0, "", {}))
        self.assertEqual(extract.resolve_share_url("https://example.com/x"),
                         "https://example.com/x")
        self.assertEqual(called, [])

    def test_tiktok_image_slideshow_media_only_and_metrics(self):
        data = {
            "code": 0,
            "data": {
                "author": {"unique_id": "u", "nickname": "N", "follower_count": "3.4M"},
                "title": "",
                "create_time": 1700000000,
                "digg_count": "1.2K", "comment_count": "10",
                "share_count": 2, "play_count": "1B",
                "images": ["https://p16.example/1.jpg", "https://p16.example/2.jpg"],
            },
        }
        extract.http = lambda url, **kw: (200, json.dumps(data)) if "tikwm.com" in url else (0, "")
        url = "https://www.tiktok.com/@u/video/7400000000000000001"
        out = extract.blank("tiktok", url)
        self.assertTrue(extract.get_tiktok(url, out))
        self.assertTrue(out["ok"])
        self.assertIsNone(out["text"])
        self.assertEqual(out["media"]["photos"], ["https://p16.example/1.jpg",
                                                  "https://p16.example/2.jpg"])
        self.assertEqual(out["author"]["followers"], 3400000)
        self.assertEqual(out["created_at"], "2023-11-14T22:13:20Z")
        self.assertEqual(out["metrics"], {"likes": 1200, "comments": 10,
                                          "shares": 2, "views": 1000000000})
        self.assertEqual(out["id"], "7400000000000000001")

        canonical = "https://www.tiktok.com/@u/video/7400000000000000001"
        extract.http_headers = lambda url, timeout=20: (301, "", {"location": canonical})
        r = extract.extract("https://vm.tiktok.com/ZMabc123/")
        self.assertEqual(r["platform"], "tiktok")
        self.assertEqual(r["url"], canonical)
        self.assertTrue(r["ok"])

    def test_tiktok_errors_and_no_partial_jina(self):
        url = "https://www.tiktok.com/@u/video/7400000000000000001"
        extract.http = lambda u, **kw: (200, json.dumps({"code": -1, "msg": "fail"}))
        out = extract.blank("tiktok", url)
        self.assertFalse(extract.get_tiktok(url, out))
        self.assertFalse(out["ok"])

        def fake(u, **kw):
            if "tikwm.com" in u:
                return 200, json.dumps({"code": 1})
            if "r.jina.ai" in u:
                return 200, "Title: Only Title"
            return 0, ""

        extract.http = fake
        out = extract.blank("tiktok", url)
        self.assertFalse(extract.get_tiktok(url, out))
        self.assertFalse(out["ok"])
        self.assertIsNone(out["source_method"])

    def test_bluesky_metrics_and_views_none(self):
        thread = {"thread": {"post": {
            "record": {"text": "hello bsky", "createdAt": "2026-01-01T00:00:00Z"},
            "author": {"handle": "a.bsky.social", "displayName": "A"},
            "likeCount": "1.2K", "replyCount": "3", "repostCount": "4",
            "quoteCount": 7,
            "embed": {"images": [{"fullsize": "https://cdn.example/a.jpg"}]},
        }}}

        def fake(url, **kw):
            if "resolveHandle" in url:
                return 200, json.dumps({"did": "did:plc:x"})
            if "getPostThread" in url:
                return 200, json.dumps(thread)
            return 0, ""

        extract.http = fake
        url = "https://bsky.app/profile/a.bsky.social/post/abc"
        out = extract.blank("bluesky", url)
        self.assertTrue(extract.get_bsky(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["author"]["handle"], "a.bsky.social")
        self.assertEqual(out["text"], "hello bsky")
        self.assertEqual(out["created_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(out["metrics"], {"likes": 1200, "comments": 3,
                                          "shares": 4, "views": None})
        for value in out["metrics"].values():
            self.assertIn(type(value).__name__, ("int", "NoneType"))
        self.assertEqual(out["media"]["photos"], ["https://cdn.example/a.jpg"])

        thread["thread"]["post"]["record"]["text"] = ""
        extract.http = fake
        out = extract.blank("bluesky", url)
        self.assertTrue(extract.get_bsky(url, out))
        self.assertTrue(out["ok"])
        self.assertIsNone(out["text"])
        self.assertEqual(out["media"]["photos"], ["https://cdn.example/a.jpg"])

    def test_bluesky_xrpc_error_and_malformed(self):
        url = "https://bsky.app/profile/a.bsky.social/post/abc"

        def error_fake(u, **kw):
            if "resolveHandle" in u:
                return 200, json.dumps({"did": "did:plc:x"})
            if "getPostThread" in u:
                return 200, json.dumps({"error": "NotFound", "message": "Post not found"})
            return 0, ""

        extract.http = error_fake
        out = extract.blank("bluesky", url)
        self.assertFalse(extract.get_bsky(url, out))
        self.assertFalse(out["ok"])
        self.assertIsNone(out["source_method"])

        extract.http = lambda u, **kw: (200, "{not json") if "getPostThread" in u else (
            200, json.dumps({"did": "did:plc:x"}))
        out = extract.blank("bluesky", url)
        self.assertFalse(extract.get_bsky(url, out))
        self.assertFalse(out["ok"])

    def test_reddit_arctic_shift_normalization(self):
        post = {
            "id": "abc123",
            "author": "bob", "title": "Post title", "selftext": "",
            "created_utc": 1700000000, "score": "1.2K", "num_comments": "10",
            "url_overridden_by_dest": "https://i.redd.it/x.jpg",
        }
        extract.http = lambda url, **kw: (200, json.dumps({"data": [post]})) if (
            "arctic-shift" in url) else (0, "")
        url = "https://www.reddit.com/r/test/comments/abc123/some_post/"
        out = extract.blank("reddit", url)
        self.assertTrue(extract.get_reddit(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source_method"], "arctic-shift")
        self.assertEqual(out["author"]["handle"], "bob")
        self.assertEqual(out["text"], "Post title")
        self.assertEqual(out["created_at"], "2023-11-14T22:13:20Z")
        self.assertEqual(out["metrics"], {"likes": 1200, "comments": 10,
                                          "shares": None, "views": None})
        self.assertEqual(out["media"]["photos"], ["https://i.redd.it/x.jpg"])

    def test_reddit_old_html_metrics_and_timestamp(self):
        html_body = (
            '<html><body><a data-subreddit="test" data-author="bob"></a>'
            '<a class="title may-blank" href="x">Post title</a>'
            '<span class="score unvoted">1.2k</span>'
            '<span class="commentcount">1,200</span>'
            '<time datetime="2026-12-27T12:01:47Z">now</time>'
            '<div class="md"><p>Body <b>bold</b></p></div><div class="entry"></div>'
            "</body></html>"
        )

        def fake(url, **kw):
            if "old.reddit" in url:
                return 200, html_body
            return 0, ""

        extract.http = fake
        url = "https://www.reddit.com/r/test/comments/abc123/some_post/"
        out = extract.blank("reddit", url)
        self.assertTrue(extract.get_reddit(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source_method"], "old.reddit-html")
        self.assertEqual(out["text"], "Body bold")
        self.assertEqual(out["author"]["handle"], "bob")
        self.assertEqual(out["created_at"], "2026-12-27T12:01:47Z")
        self.assertEqual(out["metrics"], {"likes": 1200, "comments": 1200,
                                          "shares": None, "views": None})
        for value in out["metrics"].values():
            self.assertIn(type(value).__name__, ("int", "NoneType"))

    def test_reddit_wayback_shared_parser(self):
        archived = (
            '<html><body><a data-subreddit="test" data-author="bob">'
            '<a class="title may-blank" href="x">Archived title</a>'
            '<span class="score unvoted">2.5k</span>'
            '<span class="commentcount">42</span>'
            '<div class="md">archived body text</div><div class="entry"></div>'
            "</body></html>"
        )

        def fake(url, **kw):
            if "web.archive.org" in url:
                return 200, archived
            return 0, ""

        extract.http = fake
        url = "https://www.reddit.com/r/test/comments/abc123/some_post/"
        out = extract.blank("reddit", url)
        self.assertTrue(extract.get_reddit(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source_method"], "wayback")
        self.assertEqual(out["text"], "archived body text")
        self.assertEqual(out["author"]["handle"], "bob")
        self.assertEqual(out["metrics"], {"likes": 2500, "comments": 42,
                                          "shares": None, "views": None})

        def empty_fake(url, **kw):
            if "web.archive.org" in url:
                return 200, "<html><body>archive empty</body></html>"
            return 0, ""

        extract.http = empty_fake
        out = extract.blank("reddit", url)
        self.assertFalse(extract.get_reddit(url, out))
        self.assertFalse(out["ok"])

    def test_reddit_blocked_and_rate_limit_pages(self):
        url = "https://www.reddit.com/r/test/comments/abc123/some_post/"
        bodies = [
            "<html><head><title>Too Many Requests</title></head><body>slow down</body></html>",
            ('<html><body>whoa there, pardner! <a class="title" href="x">T</a>'
             '<div class="md">B</div><div class="entry"></div></body></html>'),
            ('<html><body>your request has been blocked'
             '<a data-subreddit="x" data-author="b"><a class="title" href="x">T</a>'
             '</body></html>'),
        ]
        for body in bodies:
            extract.http = const_http((200, body))
            out = extract.blank("reddit", url)
            self.assertFalse(extract.get_reddit(url, out))
            self.assertFalse(out["ok"])

    def test_youtube_full_description_and_offset_timestamp(self):
        desc = "x" * 5000
        body = ('<html><head><title>My Video - YouTube</title></head><body>'
                '"shortDescription":"' + desc + '",'
                '"viewCount":"1234","label":"1.2K likes",'
                '"ownerChannelName":"Chan",'
                '"publishDate":"2026-12-27T12:01:47-05:00",'
                '"playabilityStatus":{"status":"OK"}</body></html>')
        extract.http = lambda url, **kw: (200, body)
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        out = extract.blank("youtube", url)
        self.assertTrue(extract.get_youtube(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["text"]), 5000)
        self.assertEqual(out["created_at"], "2026-12-27T17:01:47Z")
        self.assertEqual(out["metrics"], {"likes": 1200, "comments": None,
                                          "shares": None, "views": 1234})
        for value in out["metrics"].values():
            self.assertIn(type(value).__name__, ("int", "NoneType"))
        self.assertEqual(out["media"]["videos"], [url])

    def test_youtube_title_fallback_and_date_only(self):
        body = ('<html><head><title>Only Title - YouTube</title></head><body>'
                '"publishDate":"2026-12-27",'
                '"playabilityStatus":{"status":"OK"}</body></html>')
        extract.http = lambda url, **kw: (200, body)
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        out = extract.blank("youtube", url)
        self.assertTrue(extract.get_youtube(url, out))
        self.assertTrue(out["ok"])
        self.assertEqual(out["text"], "Only Title - YouTube")
        self.assertEqual(out["created_at"], "2026-12-27")

    def test_youtube_200_error_pages_rejected(self):
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        bodies = [
            "<html><head><title>403 Forbidden</title></head><body>no</body></html>",
            "<html><head><title>404 Not Found</title></head><body>no</body></html>",
            ("<html><head><title>Before you continue to YouTube</title></head>"
             "<body>consent</body></html>"),
            ('<html><head><title>Video - YouTube</title></head><body>'
             '"shortDescription":"d","playabilityStatus":{"status":"ERROR"}'
             "</body></html>"),
        ]
        for body in bodies:
            extract.http = const_http((200, body))
            out = extract.blank("youtube", url)
            self.assertFalse(extract.get_youtube(url, out))
            self.assertFalse(out["ok"])

    def test_status_failures_all_platforms(self):
        platforms = [
            ("x", extract.get_x, "https://x.com/a/status/1234567890"),
            ("instagram", extract.get_instagram, "https://www.instagram.com/p/ABC123/"),
            ("threads", extract.get_threads, "https://www.threads.net/@a/post/abc123"),
            ("tiktok", extract.get_tiktok, "https://www.tiktok.com/@a/video/1234567890123456789"),
            ("bluesky", extract.get_bsky, "https://bsky.app/profile/a.bsky.social/post/abc123"),
            ("reddit", extract.get_reddit, "https://www.reddit.com/r/test/comments/abc123/some_post/"),
            ("youtube", extract.get_youtube, "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ]
        for status in (403, 404, 429, 500):
            extract.http = const_http((status, "<title>403 Forbidden</title>"))
            for name, getter, url in platforms:
                out = extract.blank(name, url)
                got = getter(url, out)
                self.assertFalse(got, f"{name} status {status} returned {got!r}")
                self.assertFalse(out["ok"], f"{name} status {status} ok true")
        extract.http = lambda url, **kw: (0, "")
        for name, getter, url in platforms:
            out = extract.blank(name, url)
            self.assertFalse(getter(url, out), name)
            self.assertFalse(out["ok"], name)

    def test_malformed_json_html_and_empty_bodies(self):
        platforms = [
            ("x", extract.get_x, "https://x.com/a/status/1234567890"),
            ("instagram", extract.get_instagram, "https://www.instagram.com/p/ABC123/"),
            ("threads", extract.get_threads, "https://www.threads.net/@a/post/abc123"),
            ("tiktok", extract.get_tiktok, "https://www.tiktok.com/@a/video/1234567890123456789"),
            ("bluesky", extract.get_bsky, "https://bsky.app/profile/a.bsky.social/post/abc123"),
            ("reddit", extract.get_reddit, "https://www.reddit.com/r/test/comments/abc123/some_post/"),
            ("youtube", extract.get_youtube, "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ]
        for body in ("", "{not valid json", "<html><body>broken"):
            extract.http = const_http((200, body))
            for name, getter, url in platforms:
                out = extract.blank(name, url)
                got = getter(url, out)
                self.assertFalse(got, f"{name} body {body!r} returned {got!r}")
                self.assertFalse(out["ok"], f"{name} body {body!r} ok true")

    def test_extract_catches_exceptions_and_unknown_platform(self):
        def boom(url, **kw):
            raise RuntimeError("boom")

        extract.http = boom
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        out = extract.extract(url)
        self.assertFalse(out["ok"])
        self.assertTrue(out["source_method"].startswith("error:"))

        out = extract.extract("https://example.com/not/a/post")
        self.assertEqual(out["platform"], "unknown")
        self.assertFalse(out["ok"])
        self.assertEqual(out["source_method"], "no platform matched")


if __name__ == "__main__":
    unittest.main()
