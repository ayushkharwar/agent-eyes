"""Offline release checks. All network and renderer responses here are fixtures."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import extract
from integrations import webread

spec = importlib.util.spec_from_file_location("release_bench", ROOT / "benchmarks" / "bench2.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)

URL = "https://www.threads.com/@writer/post/EXPECTED"
IMG = '<img src="https://scontent.example.org/photo.jpg">'
GOOD = '<article><a href="/@writer/post/EXPECTED/">Post</a>' + IMG + '</article>'
OTHER = GOOD.replace("EXPECTED", "EXPECTED_other")


class ReleaseChecks(unittest.TestCase):
    def test_same_author_wrong_post(self):
        with patch.object(extract, "http", return_value=(200, OTHER)), \
                patch.object(extract, "BROWSER_MODE", "none"):
            self.assertFalse(extract.extract(URL)["ok"])

    def test_unattributed_image_is_insufficient(self):
        with patch.object(extract, "http", return_value=(200, IMG)), \
                patch.object(extract, "BROWSER_MODE", "none"):
            self.assertFalse(extract.extract(URL)["ok"])

    def test_valid_media_only_permalink(self):
        with patch.object(extract, "http", return_value=(200, GOOD)):
            self.assertTrue(extract.extract(URL)["ok"])

    def test_renderer_retries_wrong_post_and_reports_winner(self):
        log = io.StringIO()
        with patch.object(extract, "http", return_value=(0, "")), \
                patch.object(extract, "BROWSER_MODE", "auto"), \
                patch.object(extract, "_blood_dump_dom", return_value=OTHER), \
                patch.object(extract, "_chrome_dump_instagram", return_value=GOOD) as chrome, \
                patch.dict(extract.os.environ, {"AGENT_EYES_TRACE_BACKEND": "1"}), \
                contextlib.redirect_stderr(log):
            self.assertTrue(extract.extract(URL)["ok"])
        chrome.assert_called_once()
        self.assertEqual(log.getvalue().strip(), "agent-eyes-renderer=chromium")

    def test_bypass_cache_disables_reads_and_writes(self):
        with patch.object(webread, "read_cache") as read, patch.object(webread, "write_cache") as write, \
                patch.dict(webread.BACKENDS, {"blood": lambda u: ("fresh", "")}):
            self.assertEqual(webread.route(URL, "blood", 60, False)["text"], "fresh")
            read.assert_not_called()
            write.assert_not_called()

    def test_backend_selection_is_respected_on_cache_hits(self):
        cached = {"text": "other", "backend": "crawl4ai"}
        with patch.object(webread, "read_cache", return_value=cached), \
                patch.object(webread, "write_cache"), \
                patch.dict(webread.BACKENDS, {"blood": lambda u: ("fresh", "")}):
            self.assertEqual(webread.route(URL, "blood", 60, True)["backend"], "blood")

    def test_plain_http_filtered_before_dispatch(self):
        backend = Mock(return_value=("unexpected", ""))
        with patch.dict(webread.BACKENDS, {"crawl4ai": backend}), patch.object(webread, "write_cache"):
            self.assertIsNone(webread.route("http://example.org", "crawl4ai", 60, False)["backend"])
        backend.assert_not_called()

    def test_auto_driver_separates_renderer_and_method(self):
        raw = {"ok": True, "id": "EXPECTED", "source_method": "threads-embed-browser",
               "media": {"photos": ["https://scontent.example.org/post.jpg"]}}
        fake = Mock(stdout=json.dumps(raw), stderr="agent-eyes-renderer=blood\n", returncode=0)
        rows = []
        with patch.object(bench, "AUTO_URLS", [URL]), patch.object(bench.time, "sleep"), \
                patch.object(bench.subprocess, "run", return_value=fake), contextlib.redirect_stdout(io.StringIO()):
            bench.phase_auto({URL: {"post_id": "EXPECTED"}}, rows.append, "extract.py", 1)
        self.assertEqual(rows[0]["backend"], "blood")
        self.assertEqual(rows[0]["method"], "threads-embed-browser")

    def test_exit_one_preserves_extraction_failure(self):
        raw = json.dumps({"ok": False, "reason": "unavailable"})
        failure = Mock(stdout=raw, stderr="", returncode=1)
        rows = []
        with patch.object(bench, "AUTO_URLS", [URL]), patch.object(bench.time, "sleep"), \
                patch.object(bench.subprocess, "run", return_value=failure) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            bench.phase_auto({URL: {"post_id": "EXPECTED"}}, rows.append, "extract.py", 1)
        self.assertFalse(run.call_args.kwargs.get("check"))
        self.assertEqual(rows[0]["reason"], "unavailable")
        self.assertEqual(rows[0]["valid_reason"], "not_ok")
        with self.assertRaises(ValueError):
            bench._cli_result(Mock(stdout=raw, returncode=2))

    def test_x_rejects_mismatched_ids(self):
        wrong = [{"code": 200, "tweet": {"id": "456", "text": "other"}},
                 {"tweetID": "456", "text": "other"},
                 {"id_str": "456", "text": "other"},
                 {"url": "https://x.com/p/status/456", "html": "<p>other</p>"}]
        with patch.object(extract, "http", side_effect=[(200, json.dumps(d)) for d in wrong]):
            self.assertFalse(extract.extract("https://x.com/p/status/123")["ok"])

    def test_card_width_including_failure_and_footer(self):
        for path in (ROOT / "tests/fixtures/cards").glob("*.json"):
            item = json.loads(path.read_text(encoding="utf-8"))
            for width in (24, 40, 76):
                for line in extract.render_card(item, 300, width).splitlines():
                    self.assertLessEqual(extract._text_width(line), width, (path, line))

    def test_blood_benchmark_uses_isolated_router(self):
        with patch.object(webread, "from_blood", return_value=("sample", "")) as renderer, \
                patch.object(bench, "run_timed", return_value={"out": ""}):
            self.assertEqual(bench.ENGINES["blood-md"](URL)["out"], "sample")
            renderer.assert_called_once_with(URL)


if __name__ == "__main__":
    unittest.main()
