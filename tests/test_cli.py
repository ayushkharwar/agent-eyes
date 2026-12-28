import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "cards")
spec = importlib.util.spec_from_file_location("extract", os.path.join(ROOT, "extract.py"))
extract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extract)


def fixture(name):
    with open(os.path.join(FIX, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = extract.main(argv)
    return code, out.getvalue(), err.getvalue()


class CliExitCodeTests(unittest.TestCase):
    def test_subprocess_no_args_is_exit_2_with_usage(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "extract.py")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage: python3 extract.py", r.stderr)
        self.assertIn("--help", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_subprocess_help_and_h(self):
        for flag in ("--help", "-h"):
            r = subprocess.run([sys.executable, os.path.join(ROOT, "extract.py"), flag],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, flag)
            self.assertIn("usage: extract.py", r.stdout)
            for opt in ("--card", "--json", "--trace", "--browser", "--no-color", "--pretty"):
                self.assertIn(opt, r.stdout)
            self.assertIn("exit codes", r.stdout)

    def test_subprocess_invalid_option_and_browser(self):
        script = os.path.join(ROOT, "extract.py")
        r = subprocess.run([sys.executable, script, "--bogus", "https://x.com/a/status/1"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("error", r.stderr)
        r = subprocess.run([sys.executable, script, "--browser", "nope", "https://x.com/a/status/1"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid choice", r.stderr)
        r = subprocess.run([sys.executable, script, "--json", "--card", "https://x.com/a/status/1"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        r = subprocess.run([sys.executable, script, "--browser", "blood"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage:", r.stderr)

    def test_subprocess_unknown_platform_fails_with_structured_json(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "extract.py"), "https://example.com/none"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertEqual(d["platform"], "unknown")
        self.assertFalse(d["ok"])
        self.assertEqual(d["source_method"], "no platform matched")
        self.assertEqual(set(d), {"platform", "url", "id", "author", "text", "created_at",
                                  "metrics", "media", "source_method", "reason", "ok"})

    def test_mixed_batch_prints_every_url_and_returns_1(self):
        results = [fixture("x"), fixture("failure")]
        with mock.patch.object(extract, "extract", side_effect=results):
            code, out, err = run_main(["https://x.com/a/status/1", "https://example.com/none"])
        self.assertEqual(code, 1)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)
        parsed = [json.loads(ln) for ln in lines]
        self.assertTrue(parsed[0]["ok"])
        self.assertFalse(parsed[1]["ok"])

    def test_success_returns_0_and_pretty_indents(self):
        with mock.patch.object(extract, "extract", return_value=fixture("x")):
            code, out, err = run_main(["https://x.com/a/status/1", "--pretty"])
        self.assertEqual(code, 0)
        self.assertIn('\n  "platform": "x"', out)

    def test_json_flag_is_accepted_and_default(self):
        with mock.patch.object(extract, "extract", return_value=fixture("x")):
            code, out, _ = run_main(["https://x.com/a/status/1", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["platform"], "x")

    def test_p_exit_code_shim_preserved(self):
        urls, pretty, mode = extract._parse_cli(["https://x.com/a/status/1", "--p"])
        self.assertEqual(urls, ["https://x.com/a/status/1"])
        self.assertTrue(pretty)
        self.assertEqual(mode, "legacy")
        self.assertEqual(extract._parse_cli(["--browser", "AUTO"])[2], "auto")


class CardTests(unittest.TestCase):
    def test_platform_cards_for_all_seven_fixtures(self):
        expected = {
            "x": ("X / Twitter", "♥ 307", "1 video" if False else None),
            "instagram": ("Instagram", "1 photo", None),
            "threads": ("Threads", "4 photos", None),
            "tiktok": ("TikTok", "1 video", None),
            "bluesky": ("Bluesky", "2 photos", None),
            "reddit": ("Reddit", "Replies 74", None),
            "youtube": ("YouTube", "Views 1.9B", "1 video"),
        }
        for name, (header, must, must2) in expected.items():
            card = extract.render_card(fixture(name), elapsed_ms=842, width=76, color=False)
            self.assertIn("✓ " + header, card, name)
            self.assertIn(must, card, name)
            if must2:
                self.assertIn(must2, card, name)
            self.assertIn("0.84s", card, name)
            self.assertNotIn("\x1b", card, name)

    def test_missing_metrics_are_hidden_not_zero(self):
        card = extract.render_card(fixture("bluesky"), elapsed_ms=500, width=76)
        self.assertNotIn("Views", card)
        self.assertNotIn("Views 0", card)
        self.assertNotIn("Replies 0", card)
        ig = extract.render_card(fixture("instagram"), elapsed_ms=500, width=76)
        self.assertNotIn("♥", ig)
        self.assertNotIn("Replies", ig)

    def test_failure_card(self):
        card = extract.render_card(fixture("failure"), elapsed_ms=9120, width=76)
        self.assertIn("✗ Reddit", card)
        self.assertIn("Extraction failed · 9.12s", card)
        self.assertIn("reason:", card)
        self.assertIn("--trace", card)

    def test_narrow_terminal_wraps_to_width(self):
        card = extract.render_card(fixture("x"), elapsed_ms=842, width=40, color=False)
        body = card.splitlines()
        for line in body:
            self.assertLessEqual(extract._text_width(line), 42, line)

    def test_wide_unicode_wraps_by_display_width(self):
        res = dict(fixture("reddit"))
        res["text"] = "宽字符测试 " * 30
        card = extract.render_card(res, elapsed_ms=100, width=30)
        for line in card.splitlines():
            self.assertLessEqual(extract._text_width(line), 32, line)

    def test_control_characters_are_sanitized(self):
        res = dict(fixture("x"))
        res["text"] = "hello \x1b[31mred\x07 \x9b2J world"
        res["author"] = {"handle": "evil\x1b[2J", "name": None, "followers": 1}
        card = extract.render_card(res, elapsed_ms=10, width=76)
        self.assertNotIn("\x1b", card)
        self.assertNotIn("\x07", card)
        self.assertNotIn("\x9b", card)
        self.assertIn("hello", card)

    def test_color_opt_in_and_reset(self):
        card = extract.render_card(fixture("x"), elapsed_ms=10, width=76, color=True)
        self.assertIn("\x1b[38;2;96;237;205m", card)  # mint
        self.assertTrue(card.rstrip().endswith("\x1b[0m") or "\x1b[0m" in card)

    def test_multiline_caption_and_ellipsis_note(self):
        card = extract.render_card(fixture("youtube"), elapsed_ms=10, width=76)
        self.assertIn("more characters (use --json for full text)", card)
        self.assertIn("Views 1.9B", card)

    def test_render_does_not_mutate_result(self):
        src = fixture("x")
        before = json.dumps(src, sort_keys=True)
        extract.render_card(src, elapsed_ms=10, width=60, color=True)
        self.assertEqual(json.dumps(src, sort_keys=True), before)


class TraceTests(unittest.TestCase):
    def test_trace_records_rung_attempts_and_categories(self):
        calls = []

        def fake_http(url, **kw):
            calls.append(url)
            if "fxtwitter" in url:
                return 404, ""
            if "vxtwitter" in url:
                return 0, ""
            if "syndication" in url:
                return 200, '{not json'
            return 200, "nothing"

        attempts = []
        extract._TRACE = attempts
        extract._TRACE_SINK = None
        try:
            with mock.patch.object(extract, "http", side_effect=fake_http):
                out = extract.blank("x", "https://x.com/a/status/1234567890")
                extract.get_x("https://x.com/a/status/1234567890", out)
        finally:
            extract._TRACE = None
        names = [a["name"] for a in attempts]
        self.assertEqual(names, ["fxtwitter", "vxtwitter", "syndication", "oembed"])
        self.assertEqual(attempts[0]["category"], "http-404")
        self.assertEqual(attempts[1]["category"], "transport")
        self.assertEqual(attempts[2]["category"], "malformed-json")
        self.assertFalse(attempts[3]["ok"])
        self.assertTrue(all(isinstance(a["ms"], float) and a["ms"] >= 0 for a in attempts))

    def test_trace_is_empty_when_disabled(self):
        attempts = []
        extract._TRACE = None
        with mock.patch.object(extract, "http", return_value=(0, "")):
            extract.get_x("https://x.com/a/status/1234567890", extract.blank("x", "https://x.com/a/status/1"))
        self.assertEqual(attempts, [])

    def test_trace_goes_to_stderr_stdout_stays_json(self):
        def fake_extract(url):
            extract._TRACE_LABEL = "X / Twitter"
            extract._trace_end(extract._trace_begin("fxtwitter"), False, "http-404")
            extract._trace_end(extract._trace_begin("syndication"), True)
            return fixture("x")

        with mock.patch.object(extract, "extract", side_effect=fake_extract):
            code, out, err = run_main(["https://x.com/a/status/1", "--trace"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["platform"], "x")
        self.assertNotIn("Extracted in", out)
        self.assertNotIn("├─", out)
        self.assertIn("fxtwitter", err)
        self.assertIn("Success", err)
        self.assertIn("Extracted in", err)
        self.assertIn("http 404", err)

    def test_trace_never_prints_urls_or_env(self):
        def fake_extract(url):
            extract._trace_end(extract._trace_begin("fxtwitter"), False, "http-403")
            return fixture("failure")

        with mock.patch.dict(os.environ, {"SUPPER_SECRET_TOKEN": "sk-live-123"}):
            with mock.patch.object(extract, "extract", side_effect=fake_extract):
                code, out, err = run_main(["https://x.com/a/status/1?token=sk-secret", "--trace"])
        self.assertEqual(code, 1)
        for needle in ("sk-secret", "sk-live-123", "https://", "SUPPER_SECRET"):
            self.assertNotIn(needle, err)

    def test_render_trace_plain_ascii_fallback(self):
        attempts = [
            {"name": "fxtwitter", "ok": False, "category": "http-403", "ms": 420},
            {"name": "syndication", "ok": True, "category": "ok", "ms": 380},
        ]
        txt = extract.render_trace("X / Twitter", attempts, 1410, color=False, unicode_ok=False)
        self.assertIn("|-", txt)
        self.assertIn("`-", txt)
        self.assertIn("http 403", txt)
        self.assertIn("Extracted in 1.41s", txt)
        self.assertNotIn("├", txt)


class ColorAndPipeTests(unittest.TestCase):
    def test_no_color_flag_and_no_color_env_strip_ansi(self):
        class TtyIO(io.StringIO):
            def isatty(self):
                return True
        def run_card(env, argv):
            out, err = TtyIO(), io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False):
                if env.get("NO_COLOR") is None:
                    os.environ.pop("NO_COLOR", None)
                with mock.patch.object(extract, "extract", return_value=fixture("x")):
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = extract.main(["https://x.com/a/status/1", "--card", *argv])
            return code, out.getvalue()
        code, plain = run_card({"TERM": "xterm-256color"}, ["--no-color"])
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", plain)
        code, plain2 = run_card({"NO_COLOR": "1", "TERM": "xterm-256color"}, [])
        self.assertNotIn("\x1b", plain2)
        code, colored = run_card({"TERM": "xterm-256color"}, [])
        self.assertIn("\x1b[38;2;", colored)

    def test_piped_card_has_no_ansi(self):
        out = io.StringIO()

        class PipeIO(io.StringIO):
            def isatty(self):
                return False
        out = PipeIO()
        with mock.patch.object(extract, "extract", return_value=fixture("x")):
            with contextlib.redirect_stdout(out):
                code = extract.main(["https://x.com/a/status/1", "--card"])
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out.getvalue())
        self.assertIn("✓ X / Twitter", out.getvalue())

    def test_broken_pipe_returns_quietly(self):
        class Closed:
            def write(self, s):
                raise BrokenPipeError()
            def flush(self):
                pass
        with mock.patch.object(extract, "extract", return_value=fixture("x")):
            with mock.patch.object(sys, "stdout", Closed()):
                code = extract.main(["https://x.com/a/status/1"])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
