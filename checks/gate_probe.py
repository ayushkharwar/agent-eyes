#!/usr/bin/env python3
"""Offline regression probe for agent-eyes flaws (stdlib only).

Usage: python3 ae_probe.py [repo_dir]
Prints PASS (behaviour is correct) or FAIL (flaw present) per check.
Exit 0 when every check passes.
"""
import importlib.util, json, os, shutil, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


extract = load(os.path.join(REPO, "extract.py"), "ae_extract")


# ---------- 1. http() must report the real HTTP status ----------
class Err403(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(403)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<title>403 Forbidden</title>403 Forbidden")

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), Err403)
threading.Thread(target=srv.serve_forever, daemon=True).start()
try:
    real_http = extract.http
    st, body = real_http(f"http://127.0.0.1:{srv.server_port}/x")
    check("http-403-status", st == 403, f"got status={st!r}, len(body)={len(body)}")

    # YouTube 403 page must not yield ok=True/text="403 Forbidden"
    orig_http = extract.http
    extract.http = lambda url, **kw: orig_http(url.replace("https://www.youtube.com/watch?v=abc12345678",
                                                          f"http://127.0.0.1:{srv.server_port}/w"))
    out = extract.blank("youtube", "https://www.youtube.com/watch?v=abc12345678")
    got = extract.get_youtube("https://www.youtube.com/watch?v=abc12345678", out) if hasattr(extract, "get_youtube") else False
    extract.http = orig_http
    check("youtube-403-not-ok", got is False and out["ok"] is False, f"got={got!r} ok={out['ok']!r} text={out['text']!r}")
finally:
    srv.shutdown()


# ---------- 2. Reddit wayback must not succeed with no content ----------
def fake_http_wayback(url, headers=None, timeout=20, follow=True):
    if "web.archive.org" in url:  # wayback serves an archived old.reddit page
        return 200, ('<html><body><a data-subreddit="test" data-author="bob">'
                     '<a class="title may-blank" href="x">Archived title</a>'
                     '<div class="md">archived body text</div><div class="entry"></div></body></html>')
    return 0, ""


extract.http = fake_http_wayback
out = extract.blank("reddit", "https://www.reddit.com/r/test/comments/abc123/some_post/")
got = extract.get_reddit("https://www.reddit.com/r/test/comments/abc123/some_post/", out)
check("reddit-wayback-no-empty-success", not (out["ok"] and not (out["text"] or "").strip()),
      f"got={got!r} ok={out['ok']!r} text={out['text']!r} method={out['source_method']!r}")
# Wayback success must carry real extracted text
ok_wb = out["ok"] and "archived body text" in (out["text"] or "")
check("reddit-wayback-extracts-text", ok_wb or not out["ok"],
      f"ok={out['ok']!r} text={out['text']!r}")


# ---------- 3. Instagram chrome must not run with sandbox disabled ----------
src = open(os.path.join(REPO, "extract.py"), encoding="utf-8").read()
check("ig-no-disable-sandbox", "--no-sandbox" not in src, "found --no-sandbox in extract.py")


# ---------- 4. threads.com URLs recognised ----------
u_th = "https://www.threads.com/@someone/post/CxYz123abc"
check("threads-com-detect", extract.detect_threads(u_th), "detect_threads returned False")
out = extract.blank("threads", u_th)


def threads_http(url, headers=None, timeout=20, follow=True):
    if "/embed" in url:
        return 200, ('<html><body><a href="https://www.threads.com/@someone/post/CxYz123abc">x</a>'
                     '<div>This is a long enough thread post caption text for the test</div></body></html>')
    return 0, ""


extract.http = threads_http
try:
    got = extract.get_threads(u_th, out)
except Exception as e:
    got = False
    out["source_method"] = repr(e)
check("threads-com-extract", got and out["ok"] and out["text"], f"got={got!r} method={out['source_method']!r} text={out['text']!r}")


# ---------- 5. TikTok short share links recognised + resolved ----------
u_tt = "https://vm.tiktok.com/ZMabc123/"
check("tiktok-short-detect-or-resolve",
      extract.detect_tiktok(u_tt) or "vm.tiktok.com" in open(os.path.join(REPO, "extract.py"), encoding="utf-8").read()
      and "resolve_share_url" in open(os.path.join(REPO, "extract.py"), encoding="utf-8").read(),
      "vm.tiktok.com not handled in code")
_orig_hh = extract.http_headers
extract.http_headers = lambda url, timeout=20: (301, "", {"location": "https://www.tiktok.com/@creator/video/7400000000000000001"})
resolved = extract.resolve_share_url(u_tt)
extract.http_headers = _orig_hh
check("tiktok-short-resolve", "tiktok.com/@creator/video/" in resolved, f"resolved={resolved!r}")
# and short link must be dispatchable end to end
_orig_hh2 = extract.http_headers
extract.http_headers = lambda url, timeout=20: (301, "", {"location": "https://www.tiktok.com/@creator/video/7400000000000000001"})
extract.http = lambda url, **kw: (200, json.dumps({"code": 0, "data": {"author": {"unique_id": "creator", "nickname": "C"},
                                                                      "title": "hi", "create_time": 1700000000,
                                                                      "digg_count": 5, "comment_count": 1,
                                                                      "share_count": 2, "play_count": 99}}))
r = extract.extract(u_tt)
extract.http_headers = _orig_hh2
check("tiktok-short-extract", r["platform"] == "tiktok" and r["ok"], f"platform={r['platform']!r} method={r['source_method']!r}")


# ---------- 6. YouTube description not truncated ----------
long_desc = "x" * 3500
yt_body = ('<html><head><title>My Video - YouTube</title></head><body>'
           '"shortDescription":"' + long_desc + '","viewCount":"1234","ownerChannelName":"Chan"'
           '"playabilityStatus":{"status":"OK"}' '</body></html>')
extract.http = lambda url, **kw: (200, yt_body)
out = extract.blank("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
got = extract.get_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ", out)
check("youtube-no-2k-truncation", got and out["text"] and len(out["text"]) == 3500,
      f"ok={out['ok']} len={len(out['text']) if out['text'] else None}")


# ---------- 7. metrics are ints (or None) on every platform ----------
def metric_types(m):
    return {k: type(v).__name__ for k, v in m.items()}


yt_likes_body = ('<html><head><title>Vid - YouTube</title></head><body>'
                 '"shortDescription":"d","viewCount":"1234","label":"1.2K likes"'
                 '"playabilityStatus":{"status":"OK"}</body></html>')
extract.http = lambda url, **kw: (200, yt_likes_body)
out = extract.blank("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
extract.get_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ", out)
bad = {k: v for k, v in metric_types(out["metrics"]).items() if v not in ("int", "NoneType")}
check("youtube-metrics-int", not bad, f"types={metric_types(out['metrics'])} values={out['metrics']}")

# reddit score types on old.reddit-html path
reddit_html = ('<html><body><a data-subreddit="test" data-author="bob"></a>'
               '<a class="title may-blank" href="x">Post title</a>'
               '<span class="score unvoted">1.2k</span><span class="commentcount">345</span>'
               '<div class="md"><p>body</p></div><div class="entry"></div></body></html>')
extract.http = lambda url, **kw: (200, reddit_html) if "old.reddit" in url else (0, "")
out = extract.blank("reddit", "https://www.reddit.com/r/test/comments/abc123/some_post/")
extract.get_reddit("https://www.reddit.com/r/test/comments/abc123/some_post/", out)
bad = {k: v for k, v in metric_types(out["metrics"]).items() if v not in ("int", "NoneType")}
check("reddit-metrics-int", not bad and out["metrics"]["likes"] == 1200 and out["metrics"]["comments"] == 345,
      f"types={metric_types(out['metrics'])} values={out['metrics']}")

# bsky: views must not be quoteCount
bsky_thread = {"thread": {"post": {"record": {"text": "hello", "createdAt": "2026-01-01T00:00:00Z"},
                                   "author": {"handle": "a.bsky.social", "displayName": "A"},
                                   "likeCount": 3, "replyCount": 1, "repostCount": 2, "quoteCount": 7}}}
extract.http = lambda url, **kw: (200, json.dumps(bsky_thread)) if "getPostThread" in url else (200, json.dumps({"did": "did:plc:x"}))
out = extract.blank("bluesky", "https://bsky.app/profile/a.bsky.social/post/abc")
extract.get_bsky("https://bsky.app/profile/a.bsky.social/post/abc", out)
check("bsky-views-not-quotes", out["metrics"]["views"] != 7, f"metrics={out['metrics']}")


# ---------- 8. harvest search must not mix cached accounts ----------
tmp = tempfile.mkdtemp()
old_cwd = os.getcwd()
os.chdir(tmp)
try:
    cache = [
        {"id": "1", "url": "https://x.com/alice/status/1", "date": "2026-01-01", "text": "alpha keyword",
         "likes": 1, "views": 2},
        {"id": "2", "url": "https://x.com/bob/status/2", "date": "2026-01-02", "text": "alpha keyword",
         "likes": 3, "views": 4},
    ]
    json.dump(cache, open("tweets.json", "w"))
    harvest = load(os.path.join(REPO, "harvest_x_timeline.py"), "ae_harvest")
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        harvest.cmd_search("alice", "alpha")
    printed = buf.getvalue()
    check("harvest-search-handle-scoped", "| 2 |" not in printed and "| 1 |" in printed,
          "output lines: " + " / ".join(l.strip()[:80] for l in printed.splitlines()[:3]))
finally:
    os.chdir(old_cwd)
    shutil.rmtree(tmp, ignore_errors=True)

fails = [n for n, ok, _ in results if not ok]
print(f"\n{len(results) - len(fails)}/{len(results)} checks pass" + (f"; failing: {fails}" if fails else ""))
sys.exit(1 if fails else 0)
