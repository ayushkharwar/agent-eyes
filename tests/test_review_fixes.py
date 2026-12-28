import io
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import extract


class ReviewFixTests(unittest.TestCase):
    def setUp(self):
        self._http = extract.http
        self._headers = extract.http_headers
        self._mode = extract.BROWSER_MODE
        self._blood = extract._blood_dump_dom
        self._chrome = extract._chrome_dump_instagram
        extract.BROWSER_MODE = "none"
        extract._blood_dump_dom = lambda *a, **k: ""
        extract._chrome_dump_instagram = lambda *a, **k: ""

    def tearDown(self):
        extract.http = self._http
        extract.http_headers = self._headers
        extract.BROWSER_MODE = self._mode
        extract._blood_dump_dom = self._blood
        extract._chrome_dump_instagram = self._chrome

    def test_threads_login_shell_is_not_a_post(self):
        body = ('<html><head><title>Threads</title></head><body>'
                '<div>Log in with your Instagram account to view this post</div></body></html>')
        extract.http = lambda url, **kw: (200, body) if "/embed" in url else (0, "")
        out = extract.blank("threads", "https://www.threads.net/@someone/post/CxYz123abc")
        self.assertFalse(extract.get_threads("https://www.threads.net/@someone/post/CxYz123abc", out))
        self.assertFalse(out["ok"])

    def test_threads_caption_with_not_found_phrase_still_works(self):
        body = ('<html><body><a href="https://www.threads.net/@someone/post/CxYz123abc">x</a>'
                '<div>How to fix page not found errors in your app today</div></body></html>')
        extract.http = lambda url, **kw: (200, body) if "/embed" in url else (0, "")
        out = extract.blank("threads", "https://www.threads.net/@someone/post/CxYz123abc")
        self.assertTrue(extract.get_threads("https://www.threads.net/@someone/post/CxYz123abc", out))
        self.assertIn("page not found", out["text"])

    def test_youtube_generic_200_page_rejected(self):
        extract.http = lambda url, **kw: (200, "<html><head><title>YouTube</title></head><body>error</body></html>")
        out = extract.blank("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertFalse(extract.get_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ", out))

    def test_bad_text_no_longer_rejects_captions_with_phrases(self):
        self.assertFalse(extract._bad_text("The key was not found"))
        self.assertFalse(extract._bad_text("Lost Not Found - YouTube"))
        self.assertTrue(extract._bad_text("404 Not Found"))
        self.assertTrue(extract._bad_text("not found"))
        self.assertTrue(extract._bad_text("Error 403"))

    def test_instagram_login_wall_structural_only(self):
        caption = ("<!--" + "p" * 600 + "--><div class=\"Caption\">How to log in to your account</div>"
                   '<img class="EmbeddedMediaImage" src="https://cdn.example/p.jpg">')
        self.assertFalse(extract._ig_login_wall(caption))
        wall = '<html><body><form id="loginForm"></form>' + "x" * 600 + "</body></html>"
        self.assertTrue(extract._ig_login_wall(wall))
        self.assertTrue(extract._ig_login_wall('<input type="password" name="p">'))

    def test_instagram_bad_caption_keeps_media(self):
        body = ('<html><body><!--' + 'pad ' * 400 + '-->'
                '<div class="Caption">page not found</div>'
                '<img class="EmbeddedMediaImage" src="https://cdn.example/p.jpg"></body></html>')
        extract.http = lambda url, **kw: (200, body)
        out = extract.blank("instagram", "https://www.instagram.com/p/ABC123/")
        self.assertTrue(extract.get_instagram("https://www.instagram.com/p/ABC123/", out))
        self.assertEqual(out["media"]["photos"], ["https://cdn.example/p.jpg"])

    def test_tiktok_prefers_api_id(self):
        data = {"code": 0, "data": {"id": "7400000000000000001", "title": "hi",
                                    "author": {"unique_id": "u"}, "play": "/v.mp4"}}
        extract.http = lambda url, **kw: (200, json.dumps(data)) if "tikwm" in url else (0, "")
        out = extract.blank("tiktok", "https://vm.tiktok.com/ZMabc123/")
        self.assertTrue(extract.get_tiktok("https://vm.tiktok.com/ZMabc123/", out))
        self.assertEqual(out["id"], "7400000000000000001")

    def test_http_redirect_policy_in_source(self):
        src = open(os.path.join(ROOT, "extract.py"), encoding="utf-8").read()
        self.assertIn('"--proto", "=http,https"', src)
        self.assertIn("def _redirect_allowed(", src)
        self.assertNotIn('"-L"', src)

    def test_mode_legacy_has_no_threads_browser_rung(self):
        extract.BROWSER_MODE = "legacy"
        calls = []
        extract.http = lambda url, **kw: (calls.append(url), (0, ""))[1]
        extract._browser_dom = lambda *a, **k: calls.append("BROWSER") or ""
        out = extract.blank("threads", "https://www.threads.net/@someone/post/CxYz123abc")
        extract.get_threads("https://www.threads.net/@someone/post/CxYz123abc", out)
        self.assertNotIn("BROWSER", calls)


class HarvestReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.tmp)
        import importlib
        import harvest_x_timeline
        self.h = importlib.reload(harvest_x_timeline)

    def tearDown(self):
        os.chdir(self.cwd)

    def test_corrupt_cache_is_preserved_not_overwritten(self):
        with open("tweets.json", "w") as f:
            f.write("{broken")
        cache = self.h.load_cache()
        self.assertEqual(cache, {})
        backups = [x for x in os.listdir(".") if x.startswith("tweets.json.corrupt-")]
        self.assertTrue(backups)
        self.h.save_cache({"1": {"id": "1", "text": "x"}})
        self.assertTrue(os.path.exists("tweets.json"))
        self.assertEqual(json.load(open("tweets.json"))[0]["id"], "1")
        self.assertFalse(os.path.exists("tweets.json.tmp"))

    def test_mirror_get_falls_back_to_next_mirror(self):
        tried = []

        def fake_get(url, tries=3, timeout=18):
            tried.append(url)
            if url.startswith(self.h.MIRRORS[0]):
                raise OSError("down")
            return "<html>ok</html>"

        self.h.http_get = fake_get
        html, base = self.h.mirror_get("/handle")
        self.assertEqual(html, "<html>ok</html>")
        self.assertEqual(base, self.h.MIRRORS[1])
        self.assertEqual(len(tried), 2)

    def test_control_chars_are_stripped_from_printed_text(self):
        cache = {"1": {"id": "1", "url": "https://x.com/a/status/1", "handle": "a",
                       "text": "clean\x1b[31mred\x07", "date": "2026-01-01", "likes": 1, "views": 2}}
        json.dump([cache["1"]], open("tweets.json", "w"))
        buf = io.StringIO()
        old = sys.stdout
        try:
            sys.stdout = buf
            hits = self.h.cmd_search("a", "red")
        finally:
            sys.stdout = old
        self.assertEqual(len(hits), 1)
        self.assertNotIn("\x1b", buf.getvalue())
        self.assertNotIn("\x07", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
