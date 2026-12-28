"""Additional offline checks for Agent Eyes d1b4e0d. Run from the repo root.
The removed-post test intentionally proposes a change to the current schema.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
import extract as ae

IG = "https://www.instagram.com/p/Example/"
THREADS = "https://www.threads.com/@example/post/ABC"
YT = "https://www.youtube.com/watch?v=abcdefghijk"


def embed(content):
    return "<html><body>" + "<!--" + "x" * 550 + "-->" + content + "</body></html>"


class AdditionalChecks(unittest.TestCase):
    def setUp(self):
        def mock_attr(obj, attr, **options):
            p = patch.object(obj, attr, **options)
            self.addCleanup(p.stop)
            return p.start()

        mock_attr(ae, "BROWSER_MODE", new="auto")
        self.http = mock_attr(ae, "http", return_value=(0, ""))
        self.blood = mock_attr(ae, "_blood_dump_dom", return_value="")
        self.chrome = mock_attr(ae, "_chrome_dump_instagram", return_value="")
        mock_attr(ae.subprocess, "run", side_effect=AssertionError("no external calls"))

    def test_wall_falls_through_to_valid_chromium_post(self):
        self.blood.return_value = '<html><form id="loginForm"></form></html>'
        self.chrome.return_value = embed('<div class="Caption">A photo of the bay</div>')
        out = ae.extract(IG)
        self.assertEqual(out["text"], "A photo of the bay")
        self.assertTrue(out["ok"])

    def test_unusable_http_200_still_tries_browser(self):
        self.http.return_value = (200, embed("<main>Loading</main>"))
        self.chrome.return_value = embed('<div class="Caption">A photo of the bay</div>')
        self.assertEqual(ae.extract(IG)["text"], "A photo of the bay")

    def test_real_caption_starting_with_error(self):
        caption = "Error handling in Python is easier with context managers"
        self.http.return_value = (200, embed('<div class="Caption">' + caption + '</div>'))
        self.assertEqual(ae.extract(IG)["text"], caption)

    def test_youtube_technical_title(self):
        page = ('<title>403 Forbidden explained - YouTube</title>'
                '<script>{"playabilityStatus":{"status":"OK"},'
                '"videoDetails":{"videoId":"abcdefghijk","shortDescription":"A tutorial",'
                '"ownerChannelName":"Test Channel"}}</script>')
        self.http.return_value = (200, page)
        self.assertEqual(ae.extract(YT)["text"], "A tutorial")

    def test_threads_footer_only_is_not_extracted(self):
        self.http.return_value = (200, '<html><footer>Privacy Policy and Terms of Service</footer></html>')
        self.assertFalse(ae.extract(THREADS)["ok"])

    def test_requested_reddit_id_must_match(self):
        self.http.side_effect = [(200, '{"data":[{"id":"different","title":"Unrelated story"}]}'),
                                 (0, ""), (0, "")]
        out = ae.extract("https://www.reddit.com/r/test/comments/abc123/example/")
        self.assertFalse(out["ok"])

    def test_removed_post_is_not_success_policy_change(self):
        self.http.return_value = (200, embed("The link to this photo may have been removed."))
        self.assertFalse(ae.extract(IG)["ok"])

    def test_media_only_remains_valid(self):
        img = "https://cdn.example.org/image.jpg"
        self.http.return_value = (200, embed(f'<img class="EmbeddedMediaImage" src="{img}">'))
        out = ae.extract(IG)
        self.assertTrue(out["ok"])
        self.assertEqual(out["media"]["photos"], [img])

    def test_real_403_is_rejected(self):
        self.http.return_value = (403, "<title>403 Forbidden</title>")
        self.assertFalse(ae.extract(YT)["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
