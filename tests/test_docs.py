import importlib.util
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


class DocsTests(unittest.TestCase):
    def test_readme_relative_links_and_images_exist(self):
        text = read("README.md")
        targets = re.findall(r'<(?:img|a)[^>]+(?:src|href)="([^"]+)"', text)
        targets += re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text)
        bad = []
        for t in targets:
            if t.startswith(("http://", "https://", "#", "mailto:")):
                continue
            path = t.split("#")[0].split("?")[0]
            if path and not os.path.exists(os.path.join(ROOT, path)):
                bad.append(t)
        self.assertEqual(bad, [])

    def test_readme_marks_down_assets_and_sizes(self):
        for name in ("assets/banner.svg", "assets/demo.gif", "assets/screenshot-card.png",
                     "assets/screenshot-trace.png", "assets/screenshot-failure.png",
                     "assets/before-after.png"):
            p = os.path.join(ROOT, name)
            self.assertTrue(os.path.isfile(p), name)
            self.assertLess(os.path.getsize(p), 1_500_000, name)
        with open(os.path.join(ROOT, "assets/demo.gif"), "rb") as f:
            self.assertEqual(f.read(6), b"GIF89a")
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "assets/demo.tape")))

    def test_readme_tables_are_consistent(self):
        lines = read("README.md").splitlines()
        i = 0
        while i < len(lines):
            if lines[i].startswith("|"):
                cols = lines[i].count("|")
                j = i
                while j < len(lines) and lines[j].startswith("|"):
                    self.assertEqual(lines[j].count("|"), cols, f"row {j + 1} breaks the table")
                    j += 1
                i = j
            else:
                i += 1

    def test_readme_cli_reference_matches_argparse(self):
        spec = importlib.util.spec_from_file_location("extract", os.path.join(ROOT, "extract.py"))
        ex = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ex)
        help_text = ex._build_parser().format_help()
        readme = read("README.md")
        for opt in ("--json", "--card", "--pretty", "--p", "--trace", "--browser", "--no-color"):
            self.assertIn(opt, help_text)
            self.assertIn(opt, readme)
        self.assertIn("exit codes", readme.lower())

    def test_readme_first_screen_has_value_proposition(self):
        head = "\n".join(read("README.md").splitlines()[:30])
        self.assertIn("banner.svg", head)
        self.assertIn("assets/demo.gif", head)
        self.assertIn("seven platforms", head)
        self.assertIn("No API keys", head)

    def test_skill_frontmatter_and_sections(self):
        text = read("SKILL.md")
        self.assertTrue(text.startswith("---\n"))
        front = text.split("---\n", 2)[1]
        self.assertIn("name: agent-eyes", front)
        desc = next(l for l in front.splitlines() if l.startswith("description:"))
        self.assertLessEqual(len(desc.split(":", 1)[1].strip()), 100)
        for heading in ("## When to use", "## Invocation", "## Exit codes", "## Reading the JSON",
                        "## Error recovery", "## Browser fallback selection", "## Security"):
            self.assertIn(heading, text)

    def test_docs_exist_and_contract_documented(self):
        for f in ("docs/SCHEMA.md", "docs/SECURITY.md", "docs/ARCHITECTURE.md",
                  "docs/BENCHMARKS.md", "docs/REVIEW-2026-12-28-EXTERNAL.md",
                  "checks/gate_probe.py", "benchmarks/expected_content.json", "pyproject.toml"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, f)), f)
        schema = read("docs/SCHEMA.md")
        for key in ("`reason`", "`source_method`", "`ok`"):
            self.assertIn(key, schema)

    def test_no_stale_competitor_statistics(self):
        text = read("README.md")
        self.assertNotIn("126,005", text)
        self.assertNotIn("ban warning", text.lower())


if __name__ == "__main__":
    unittest.main()
