import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import harvest_x_timeline as harvest


def const_get(raw):
    def fake(url, **kw):
        return raw
    return fake


class HarvestTests(unittest.TestCase):
    def setUp(self):
        self._orig_cache = harvest.CACHE
        self._orig_http_get = harvest.http_get
        self.tmp = tempfile.mkdtemp(prefix="agent-eyes-harvest-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        harvest.CACHE = os.path.join(self.tmp, "tweets.json")

    def tearDown(self):
        harvest.CACHE = self._orig_cache
        harvest.http_get = self._orig_http_get

    def run_search(self, handle, kw):
        buf = io.StringIO()
        with redirect_stdout(buf):
            hits = harvest.cmd_search(handle, kw)
        return hits, buf.getvalue()

    def write_cache(self, records):
        with open(harvest.CACHE, "w", encoding="utf-8") as f:
            json.dump(records, f)

    def test_fetch_tweet_stores_actual_author_and_timeline_handle(self):
        raw = json.dumps({"code": 200, "tweet": {
            "id": "111",
            "url": "https://x.com/ActualAuthor/status/111",
            "created_at": "2026-12-27T12:01:47Z",
            "text": "hi",
            "author": {"screen_name": "@ActualAuthor", "name": "Actual Author"},
            "likes": 1, "views": 2, "replies": 3, "retweets": 4,
            "media": {"videos": [{"url": "https://video.test/v.mp4", "duration": 5}]},
        }})
        seen = []

        def fake_get(url, tries=3, timeout=18):
            seen.append(url)
            return raw

        harvest.http_get = fake_get
        rec = harvest.fetch_tweet("TimelineUser", "111")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["handle"], "actualauthor")
        self.assertEqual(rec["timeline_handle"], "timelineuser")
        self.assertNotIn("@", rec["handle"])
        self.assertEqual(rec["id"], "111")
        self.assertEqual(rec["url"], "https://x.com/ActualAuthor/status/111")
        self.assertEqual(rec["text"], "hi")
        self.assertEqual(rec["likes"], 1)
        self.assertTrue(rec["has_video"])
        self.assertEqual(rec["video_url"], "https://video.test/v.mp4")
        self.assertEqual(rec["video_duration"], 5)
        self.assertTrue(seen)
        self.assertIn("TimelineUser", seen[0])

    def test_fetch_tweet_falls_back_to_requested_handle(self):
        payloads = [
            {"code": 200, "tweet": {"id": "222", "text": "no author", "media": {}}},
            {"code": 200, "tweet": {"id": "222", "text": "blank author",
                                    "author": {"screen_name": ""}, "media": {}}},
        ]
        for payload in payloads:
            harvest.http_get = const_get(json.dumps(payload))
            rec = harvest.fetch_tweet("@RequestedUser", "222")
            self.assertIsNotNone(rec)
            self.assertEqual(rec["handle"], "requesteduser")
            self.assertEqual(rec["timeline_handle"], "requesteduser")

    def test_fetch_tweet_failures_return_none(self):
        for raw in ("{not valid json",
                    json.dumps({"code": 404, "message": "NOT_FOUND"}),
                    json.dumps({"code": 200, "tweet": None})):
            harvest.http_get = const_get(raw)
            self.assertIsNone(harvest.fetch_tweet("alice", "1"))

    def test_cmd_search_handle_scoped_with_legacy_url_fallback(self):
        records = [
            {"id": "1", "url": "https://x.com/alice/status/1",
             "date": "2026-01-01", "text": "alpha keyword",
             "likes": 1, "views": 2, "handle": "alice", "timeline_handle": "alice"},
            {"id": "2", "url": "https://x.com/bob/status/2",
             "date": "2026-01-02", "text": "alpha keyword",
             "likes": 3, "views": 4, "handle": "bob", "timeline_handle": "alice"},
            {"id": "3", "url": "https://x.com/bob/status/3",
             "date": "2026-01-03", "text": "alpha keyword",
             "likes": 5, "views": 6, "handle": "bob", "timeline_handle": "bob"},
            {"id": "4", "url": "https://x.com/carol/status/4",
             "date": "2026-01-04", "text": "alpha keyword",
             "likes": 7, "views": 8},
            {"id": "5", "url": "https://twitter.com/dave/status/5",
             "date": "2026-01-05", "text": "alpha keyword",
             "likes": 9, "views": 10},
        ]
        self.write_cache(records)

        hits, out = self.run_search("alice", "alpha")
        self.assertEqual({t["id"] for t in hits}, {"1", "2"})
        self.assertIn("| 1 |", out)
        self.assertIn("| 2 |", out)
        self.assertNotIn("| 3 |", out)
        self.assertNotIn("| 4 |", out)
        self.assertNotIn("| 5 |", out)

        hits, _ = self.run_search("@Alice", "alpha")
        self.assertEqual({t["id"] for t in hits}, {"1", "2"})

        hits, _ = self.run_search("bob", "alpha")
        self.assertEqual({t["id"] for t in hits}, {"2", "3"})

        hits, _ = self.run_search("carol", "alpha")
        self.assertEqual({t["id"] for t in hits}, {"4"})

        hits, _ = self.run_search("dave", "alpha")
        self.assertEqual({t["id"] for t in hits}, {"5"})

        hits, out = self.run_search("alice", "beta")
        self.assertEqual(hits, [])
        self.assertIn('0 matches for "beta" out of 5 cached:', out)

        hits, _ = self.run_search("nobody", "alpha")
        self.assertEqual(hits, [])

    def test_cache_files_are_isolated(self):
        dir_a = os.path.join(self.tmp, "a")
        dir_b = os.path.join(self.tmp, "b")
        os.makedirs(dir_a)
        os.makedirs(dir_b)
        path_a = os.path.join(dir_a, "tweets.json")
        path_b = os.path.join(dir_b, "tweets.json")
        with open(path_a, "w", encoding="utf-8") as f:
            json.dump([{"id": "a1", "url": "https://x.com/alice/status/a1",
                        "date": "2026-01-01", "text": "needle",
                        "handle": "alice", "timeline_handle": "alice"}], f)
        with open(path_b, "w", encoding="utf-8") as f:
            json.dump([{"id": "b1", "url": "https://x.com/alice/status/b1",
                        "date": "2026-01-02", "text": "needle",
                        "handle": "alice", "timeline_handle": "alice"}], f)

        harvest.CACHE = path_a
        hits, out = self.run_search("alice", "needle")
        self.assertEqual([t["id"] for t in hits], ["a1"])
        self.assertNotIn("| b1 |", out)

        harvest.CACHE = path_b
        hits, out = self.run_search("alice", "needle")
        self.assertEqual([t["id"] for t in hits], ["b1"])
        self.assertNotIn("| a1 |", out)

    def test_cache_roundtrip_via_current_path(self):
        harvest.CACHE = os.path.join(self.tmp, "roundtrip.json")
        harvest.save_cache({
            "1": {"id": "1", "date": "2026-01-01", "text": "a"},
            "2": {"id": "2", "date": "2026-02-01", "text": "b"},
        })
        loaded = harvest.load_cache()
        self.assertEqual(set(loaded), {"1", "2"})
        with open(harvest.CACHE, encoding="utf-8") as f:
            raw = json.load(f)
        self.assertEqual([r["id"] for r in raw], ["2", "1"])

    def test_docstring_and_readme_describe_handle_scoped_search(self):
        doc = harvest.__doc__ or ""
        self.assertIn("timeline_handle", doc)
        self.assertIn("search", doc)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertIn("timeline_handle", readme)
        self.assertNotIn("search` reads the entire cache", readme)


if __name__ == "__main__":
    unittest.main()
