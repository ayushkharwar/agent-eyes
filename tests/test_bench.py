import importlib.util
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("bench2", os.path.join(ROOT, "benchmarks", "bench2.py"))
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
GH = "https://github.com/NousResearch/hermes-agent"
TH = "https://www.threads.net/@zuck/post/DhD-7YKEjlC"


class BenchValidationTests(unittest.TestCase):
    def setUp(self):
        self.exp = bench.expected_map()

    def test_login_and_signin_walls_never_hit(self):
        words = bench.tokens_for(GH)
        login = "<title>GitHub Sign in</title>" + "Please log in to continue. " * 15
        self.assertFalse(bench.hit_of(login, words))
        signin = "Sign in to access NousResearch/hermes-agent. " * 10
        self.assertFalse(bench.hit_of(signin, words))
        self.assertEqual(bench.validate(GH, signin, self.exp[GH])[1][:4], "wall")

    def test_validate_fails_closed_without_expectation(self):
        self.assertEqual(bench.validate("https://example.org/unknown", "x" * 500, None),
                         (False, "no_expectation"))
        self.assertEqual(bench.validate("https://example.org/unknown", "x" * 500, {}),
                         (False, "no_expectation"))

    def test_validate_length_and_token(self):
        ok, why = bench.validate(GH, "hermes-agent " * 5, self.exp[GH])
        self.assertFalse(ok)
        self.assertEqual(why, "too_short")
        ok2, why2 = bench.validate(GH, "unrelated article text " * 30, self.exp[GH])
        self.assertEqual((ok2, why2), (False, "expected_token_missing"))
        ok3, why3 = bench.validate(GH, ("hermes-agent feature list " * 20), self.exp[GH])
        self.assertEqual((ok3, why3), (True, "ok"))

    def test_post_id_required_where_configured(self):
        self.assertTrue(self.exp[YT]["require_post_id"])
        fake = "Rick Astley Never Gonna Give You Up " * 12
        self.assertEqual(bench.validate(YT, fake, self.exp[YT]), (False, "post_id_missing"))
        real = fake + " https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        self.assertTrue(bench.validate(YT, real, self.exp[YT])[0])

    def test_text_post_without_post_id_rule_uses_length_and_walls(self):
        exp = self.exp[TH]
        self.assertEqual(exp["tokens"], [])
        long_caption = "A thread reply about the topic " * 6
        self.assertTrue(bench.validate(TH, long_caption, exp)[0])
        self.assertFalse(bench.validate(TH, "Just a moment... " * 20, exp)[0])
        self.assertFalse(bench.validate(TH, "short", exp)[0])

    def test_tokens_for_accepts_custom_expected_map(self):
        custom = {"https://example.org/a": {"tokens": ["UNIQUE-TOKEN"]}}
        self.assertEqual(bench.tokens_for("https://example.org/a", custom), ["UNIQUE-TOKEN"])
        self.assertIn("hermes-agent", bench.tokens_for(GH))

    def test_expected_content_covers_every_benchmark_url(self):
        urls = bench.load_urls()
        missing = [u for _, u in urls if u not in self.exp]
        self.assertEqual(missing, [])
        required = [u for u, e in self.exp.items() if e.get("require_post_id")]
        self.assertGreaterEqual(len(required), 3)
        self.assertIn(YT, required)

    def test_cli_guards(self):
        script = os.path.join(ROOT, "benchmarks", "bench2.py")

        def run(*args):
            return subprocess.run([sys.executable, script, *args], capture_output=True, text=True, timeout=20)

        r = run("--phases", "bogus", "--run-id", "t1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unknown phase", r.stderr)
        r = run("--phases", "auto", "--run-id", "../escape")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--run-id", r.stderr)
        r = run("--phases", "agenteyes", "--run-id", "t2")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--baseline", r.stderr)
        r = run("--phases", "auto", "--run-id", "t3")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--candidate", r.stderr)
        # auto phase with candidate but a URLs file whose URL has no expectation
        bad_urls = os.path.join(ROOT, "benchmarks", "_test_urls.tmp")
        with open(bad_urls, "w") as f:
            f.write("static https://example.org/not-in-expected\n")
        try:
            r = run("--phases", "auto", "--run-id", "t4", "--candidate", os.path.join(ROOT, "extract.py"),
                    "--urls", bad_urls)
        finally:
            os.unlink(bad_urls)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no entry", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "benchmarks", "runs", "t4")))


if __name__ == "__main__":
    unittest.main()
