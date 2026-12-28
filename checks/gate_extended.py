#!/usr/bin/env python3
"""Extended offline acceptance gate for agent-eyes Phase 1 (owner requirements 9-15).

Usage: python3 gate_extended.py [repo_dir]
Run after _gate_probe.py (the original 15 checks stay untouched).
"""
import datetime as dt
import importlib.util
import json
import os
import sys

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


ex = load(os.path.join(REPO, "extract.py"), "ae_ex")


def auc(epoch):
    return dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


FX = {
    "code": 200, "message": "OK",
    "tweet": {"text": "hello fx", "created_at": "Sun Dec 27 12:01:47 +0000 2026",
              "created_timestamp": 1798387307, "likes": 56, "replies": 1, "retweets": 2,
              "views": 2926, "author": {"screen_name": "trending_repos", "name": "TR", "followers": 37780},
              "media": {"photos": [{"url": "https://pbs.twimg.com/media/x.jpg"}], "videos": []}},
}
VX = {"date": "Sun Dec 27 12:01:47 +0000 2026", "url": "https://x.com/user/status/1234567890123456789",
      "user_name": "User Name", "user_screen_name": "user", "text": "hello vx", "likes": 5,
      "retweets": 2, "replies": 1, "views": 99,
      "mediaURLs": ["https://pbs.twimg.com/media/a.jpg"],
      "media_extended": [{"type": "image", "url": "https://pbs.twimg.com/media/a.jpg"}]}

# ---- X: fxtwitter nested fixture, created_at ISO, metrics ints ----
ex.http = lambda url, **kw: (200, json.dumps(FX)) if "api.fxtwitter.com" in url else (0, "")
out = ex.blank("x", "https://x.com/trending_repos/status/1234567890123456789")
got = ex.get_x("https://x.com/trending_repos/status/1234567890123456789", out)
check("x-fx-parse", got and out["ok"] and out["source_method"] == "fxtwitter" and out["text"] == "hello fx",
      f"ok={out['ok']} method={out['source_method']} text={out['text']!r}")
check("x-fx-created-iso", out["created_at"] == "2026-12-27T12:01:47Z", f"created_at={out['created_at']!r}")
check("x-fx-metrics-int", all(v is None or isinstance(v, int) for v in out["metrics"].values()) and out["metrics"]["likes"] == 56,
      f"{out['metrics']}")
check("x-fx-followers-int", out["author"]["followers"] == 37780, f"{out['author']}")

# ---- X: vxtwitter FLAT fixture gets its own parser ----
def vx_http(url, **kw):
    if "api.fxtwitter.com" in url:
        return 404, "not found"
    if "api.vxtwitter.com" in url:
        return 200, json.dumps(VX)
    return 0, ""


ex.http = vx_http
out = ex.blank("x", "https://x.com/user/status/1234567890123456789")
got = ex.get_x("https://x.com/user/status/1234567890123456789", out)
check("x-vx-parse", got and out["ok"] and out["source_method"] == "vxtwitter" and out["text"] == "hello vx",
      f"ok={out['ok']} method={out['source_method']} text={out['text']!r}")
check("x-vx-author", out["author"]["handle"] == "user" and out["author"]["name"] == "User Name", f"{out['author']}")
check("x-vx-created-iso", out["created_at"] == "2026-12-27T12:01:47Z", f"created_at={out['created_at']!r}")
check("x-vx-media", out["media"]["photos"] == ["https://pbs.twimg.com/media/a.jpg"], f"{out['media']}")

# ---- X media-only post is valid (text null/empty, one photo) ----
FX_MEDIA = json.loads(json.dumps(FX))
FX_MEDIA["tweet"]["text"] = ""
ex.http = lambda url, **kw: (200, json.dumps(FX_MEDIA)) if "fxtwitter" in url else (0, "")
out = ex.blank("x", "https://x.com/trending_repos/status/1234567890123456789")
ex.get_x("https://x.com/trending_repos/status/1234567890123456789", out)
check("media-only-x-ok", out["ok"] and out["media"]["photos"], f"ok={out['ok']} text={out['text']!r} photos={out['media']['photos']}")

# ---- malformed JSON on fxtwitter falls through cleanly ----
def bad_json_http(url, **kw):
    if "api.fxtwitter.com" in url:
        return 200, "{not json"
    if "api.vxtwitter.com" in url:
        return 200, json.dumps(VX)
    return 0, ""


ex.http = bad_json_http
out = ex.blank("x", "https://x.com/user/status/1234567890123456789")
got = ex.get_x("https://x.com/user/status/1234567890123456789", out)
check("x-malformed-json-falls-through", got and out["source_method"] == "vxtwitter", f"method={out['source_method']}")

# ---- YouTube: consent page (HTTP 200) rejected ----
CONSENT = '<html><head><title>Before you continue to YouTube</title></head><body>"playabilityStatus":{"status":"OK"} consent</body></html>'
ex.http = lambda url, **kw: (200, CONSENT)
out = ex.blank("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
got = ex.get_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ", out)
check("yt-consent-page-rejected", not got and not out["ok"], f"got={got} ok={out['ok']} text={out['text']!r}")

# ---- YouTube: playabilityStatus ERROR (200) rejected ----
YTERR = '<html><head><title>Video unavailable - YouTube</title></head><body>"shortDescription":"x","playabilityStatus":{"status":"ERROR"}</body></html>'
ex.http = lambda url, **kw: (200, YTERR)
out = ex.blank("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
got = ex.get_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ", out)
check("yt-playability-error-rejected", not got and not out["ok"], f"got={got} ok={out['ok']}")

# ---- YouTube: 404 and 429 and transport 0 all fail cleanly ----
for code in (404, 429, 500, 0):
    ex.http = lambda url, **kw: (code, "<title>err</title>Error")
    out = ex.blank("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    try:
        got = ex.get_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ", out)
    except Exception as e:
        got = f"raised {e!r}"
    check(f"yt-http-{code}-fails", got is False and not out["ok"], f"got={got!r} method={out['source_method']!r}")

# ---- YouTube: OK page with publishDate offset -> UTC, description full ----
YTOK = ('<html><head><title>Nice Video - YouTube</title></head><body>'
        '"shortDescription":"line1\\nline2 ' + ("y" * 2500) + '","viewCount":"1234",'
        '"label":"1.2K likes","publishDate":"2026-12-27T12:01:47-08:00","ownerChannelName":"Chan",'
        '"playabilityStatus":{"status":"OK"}</body></html>')
ex.http = lambda url, **kw: (200, YTOK)
out = ex.blank("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
ex.get_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ", out)
check("yt-ok-parse", out["ok"] and out["metrics"]["likes"] == 1200 and out["metrics"]["views"] == 1234,
      f"ok={out['ok']} metrics={out['metrics']}")
check("yt-created-iso-utc", out["created_at"] == "2026-12-27T20:01:47Z", f"{out['created_at']!r}")
check("yt-desc-full", len(out["text"] or "") > 2500, f"len={len(out['text'] or '')}")

# ---- YouTube date-only stays date-only ----
YT_D = YTOK.replace('"publishDate":"2026-12-27T12:01:47-08:00"', '"publishDate":"2026-12-27"')
ex.http = lambda url, **kw: (200, YT_D)
out = ex.blank("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
ex.get_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ", out)
check("yt-created-date-only", out["created_at"] == "2026-12-27", f"{out['created_at']!r}")

# ---- Reddit arctic-shift epoch -> ISO UTC, media-only post (link post, empty selftext) ----
RS = {"data": [{"id": "abc123", "author": "bob", "selftext": "", "title": "A link post", "created_utc": 1798387307,
                "score": 42, "num_comments": 3, "url_overridden_by_dest": "https://i.redd.it/x.jpg"}]}
ex.http = lambda url, **kw: (200, json.dumps(RS)) if "arctic-shift" in url else (0, "")
out = ex.blank("reddit", "https://www.reddit.com/r/test/comments/abc123/some_post/")
ex.get_reddit("https://www.reddit.com/r/test/comments/abc123/some_post/", out)
check("reddit-created-iso", out["created_at"] == auc(1798387307), f"{out['created_at']!r} want {auc(1798387307)}")
check("reddit-metrics-int", out["metrics"]["likes"] == 42 and out["metrics"]["comments"] == 3, f"{out['metrics']}")
check("reddit-media-only-ok", out["ok"] and out["media"]["photos"], f"ok={out['ok']} text={out['text']!r} photos={out['media']['photos']}")

# ---- Reddit 200 blocked / rate-limit page rejected, falls to wayback ----
BLOCKED = '<html><head><title>blocked</title></head><body>whoa there, pardner! your request has been blocked due to a network policy.</body></html>'
ex.http = lambda url, **kw: (200, BLOCKED)
out = ex.blank("reddit", "https://www.reddit.com/r/test/comments/abc123/some_post/")
got = ex.get_reddit("https://www.reddit.com/r/test/comments/abc123/some_post/", out)
check("reddit-blocked-page-rejected", not got and not out["ok"], f"got={got} ok={out['ok']} method={out['source_method']}")

# ---- Reddit share link resolution + bounded hops + domain validation ----
def hdr_reddit(url, timeout=20):
    if "reddit.com/r/test/s/" in url:
        return 301, "", {"location": "https://www.reddit.com/r/test/comments/abc123/some_post/?utm=1"}
    return 0, "", {}


ex.http_headers = hdr_reddit
res = ex.resolve_share_url("https://www.reddit.com/r/test/s/AbCdEf")
check("reddit-share-resolve", "/comments/abc123/" in res, f"{res!r}")

def hdr_evil(url, timeout=20):
    if "vm.tiktok.com" in url:
        return 302, "", {"location": "https://evil.example/steal"}
    return 0, "", {}


ex.http_headers = hdr_evil
res = ex.resolve_share_url("https://vm.tiktok.com/ZMabc123/")
check("redirect-domain-validated", "evil.example" not in res, f"{res!r}")

def hdr_loop(url, timeout=20):
    return 302, "", {"location": url if "hop" not in url else url + "hop"}


# loop case: each hop appends 'hop'; must stop within bounded number of hops
calls = {"n": 0}


def hdr_count(url, timeout=20):
    calls["n"] += 1
    return 302, "", {"location": "https://vm.tiktok.com/hop" + str(calls["n"])}


ex.http_headers = hdr_count
try:
    res = ex.resolve_share_url("https://vm.tiktok.com/ZMabc123/")
except Exception as e:
    res = f"raised {e!r}"
check("redirect-bounded", calls["n"] <= 6 and isinstance(res, str), f"hops={calls['n']} res={res[:60]!r}")

# ---- TikTok epoch -> ISO UTC ----
TT = {"code": 0, "data": {"author": {"unique_id": "creator", "nickname": "C"}, "title": "hi",
                          "create_time": 1798387307, "digg_count": 5, "comment_count": 1,
                          "share_count": 2, "play_count": 99}}
ex.http = lambda url, **kw: (200, json.dumps(TT)) if "tikwm" in url else (0, "")
out = ex.blank("tiktok", "https://www.tiktok.com/@creator/video/7400000000000000001")
ex.get_tiktok("https://www.tiktok.com/@creator/video/7400000000000000001", out)
check("tiktok-created-iso", out["created_at"] == auc(1798387307), f"{out['created_at']!r}")
check("tiktok-ok-metrics-int", out["ok"] and all(isinstance(v, int) or v is None for v in out["metrics"].values()), f"{out['metrics']}")

# ---- TikTok 500 then jina 500 -> clean fail ----
ex.http = lambda url, **kw: (500, "err")
out = ex.blank("tiktok", "https://www.tiktok.com/@creator/video/7400000000000000001")
try:
    got = ex.get_tiktok("https://www.tiktok.com/@creator/video/7400000000000000001", out)
except Exception as e:
    got = f"raised {e!r}"
check("tiktok-500-fails-clean", got is False and not out["ok"], f"got={got!r}")

# ---- Bluesky createdAt normalized ----
BT = {"thread": {"post": {"record": {"text": "hello", "createdAt": "2026-01-01T00:00:00.000Z"},
                          "author": {"handle": "a.bsky.social", "displayName": "A"},
                          "likeCount": 3, "replyCount": 1, "repostCount": 2, "quoteCount": 7}}}
ex.http = lambda url, **kw: (200, json.dumps(BT)) if "getPostThread" in url else (200, json.dumps({"did": "did:plc:x"}))
out = ex.blank("bluesky", "https://bsky.app/profile/a.bsky.social/post/abc")
ex.get_bsky("https://bsky.app/profile/a.bsky.social/post/abc", out)
check("bsky-created-iso", out["created_at"] == "2026-01-01T00:00:00Z", f"{out['created_at']!r}")
check("bsky-views-null", out["metrics"]["views"] is None, f"{out['metrics']}")

# ---- IG media-only post valid, no sandbox flag in source ----
IG = ('<html><body><!--' + ('pad ' * 400) + '-->'
      '<img class="EmbeddedMediaImage" src="https://scontent.cdn/x.jpg?x=1&amp;y=2">'
      '<div class="UsernameText">someone</div></body></html>')
ex.http = lambda url, **kw: (200, IG)
out = ex.blank("instagram", "https://www.instagram.com/p/ABC123/")
got = ex.get_instagram("https://www.instagram.com/p/ABC123/", out)
check("ig-media-only-ok", got and out["ok"] and out["media"]["photos"], f"got={got} ok={out['ok']} text={out['text']!r} photos={out['media']['photos']}")

src = open(os.path.join(REPO, "extract.py"), encoding="utf-8").read()
check("ig-temp-userdatadir", "user-data-dir" in src, "no --user-data-dir in extract.py")

# ---- empty 200 body fails everywhere ----
ex.http = lambda url, **kw: (200, "")
for name, getter, url in [
    ("yt", ex.get_youtube, "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
    ("tiktok", ex.get_tiktok, "https://www.tiktok.com/@creator/video/7400000000000000001"),
    ("bsky", ex.get_bsky, "https://bsky.app/profile/a.bsky.social/post/abc"),
    ("reddit", ex.get_reddit, "https://www.reddit.com/r/test/comments/abc123/some_post/"),
]:
    out = ex.blank("x", url)
    try:
        got = getter(url, out)
    except Exception as e:
        got = f"raised {e!r}"
    check(f"empty200-{name}-fails", got is False and not out["ok"], f"got={got!r} method={out['source_method']!r}")

# ---- unknown platform stays ok false ----
r = ex.extract("https://example.com/nothing/here")
check("unknown-platform-false", r["ok"] is False and r["platform"] == "unknown", f"{r['platform']} ok={r['ok']}")

fails = [n for n, ok, _ in results if not ok]
print(f"\n{len(results) - len(fails)}/{len(results)} extended checks pass" + (f"; failing: {fails}" if fails else ""))
sys.exit(1 if fails else 0)
