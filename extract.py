#!/usr/bin/env python3
"""
Universal social post extractor: any post URL -> normalized JSON.
Usage: python3 extract.py <url> [url2 ...] [--pretty]
Walks per-platform fallback ladders until one catches. Never fabricates:
fields it could not get are null, and 'source_method' says which rung won.
"""
import json, os, re, sys, urllib.request, urllib.parse, gzip, io

UA = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"

def http(url, headers=None, timeout=20, follow=True):
    h = {"User-Agent": UA}
    h.update(headers or {})
    # urllib's Python TLS fingerprint gets bot-walled by Meta (Threads/IG);
    # curl's TLS passes. So transport via curl subprocess.
    cmd = ["curl", "-s", "-m", str(timeout), "--compressed"]
    if follow: cmd.append("-L")
    for k, v in h.items(): cmd += ["-H", f"{k}: {v}"]
    try:
        import subprocess
        r = subprocess.run(cmd + [url], capture_output=True, timeout=timeout + 10)
        text = r.stdout.decode("utf-8", "replace")
        if r.returncode == 0 and text:
            return 200, text
        return 0, ""
    except Exception:
        return 0, ""

def http_headers(url, timeout=20):
    """curl -D - variant: returns (status, body_unused, headers) WITHOUT
    following redirects, so 301 Location can be read."""
    import subprocess
    cmd = ["curl", "-s", "-m", str(timeout), "-D", "-", "-o", "/dev/null", url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
        raw = r.stdout.decode("utf-8", "replace")
    except Exception:
        return 0, "", {}
    st, headers = 0, {}
    for line in raw.splitlines():
        if line.startswith("HTTP/"):
            headers = {}
            try: st = int(line.split()[1])
            except Exception: st = 0
        elif ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return st, "", headers

def _find_chrome():
    """Chrome/Chromium binary for the logged-out Instagram fallback rung.
    Order: $CHROME_BIN, playwright's cached chromium, PATH names."""
    env = os.environ.get("CHROME_BIN")
    if env:
        return env
    import shutil
    from glob import glob
    for pat in ("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome",
                "~/Library/Caches/ms-playwright/chromium-*/chrome-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"):
        hits = sorted(glob(os.path.expanduser(pat)), reverse=True)
        if hits:
            return hits[0]
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        w = shutil.which(name)
        if w:
            return w
    return "chrome"

def blank(platform, url):
    return {"platform": platform, "url": url, "id": None,
            "author": {"handle": None, "name": None, "followers": None},
            "text": None, "created_at": None,
            "metrics": {"likes": None, "comments": None, "shares": None, "views": None},
            "media": {"photos": [], "videos": []},
            "source_method": None, "ok": False}

# ---------------- X / Twitter ----------------
def detect_x(url): return bool(re.match(r"https?://(www\.|mobile\.)?(x|twitter)\.com/.+/status/\d+", url))

def get_x(url, out):
    tid = re.search(r"/status/(\d+)", url).group(1)
    # rung 1+2: fxtwitter, vxtwitter
    for rung, base in [("fxtwitter", "https://api.fxtwitter.com/status/"),
                       ("vxtwitter", "https://api.vxtwitter.com/Twitter/status/")]:
        st, body = http(base + tid)
        if st != 200: continue
        try: d = json.loads(body)
        except Exception: continue
        t = d.get("tweet") or {}
        if not t or d.get("code") != 200: continue
        a = t.get("author") or {}
        out["author"] = {"handle": a.get("screen_name"), "name": a.get("name"),
                         "followers": a.get("followers")}
        out["text"] = t.get("text")
        out["created_at"] = t.get("created_timestamp") and t["created_at"]
        m = t.get("media") or {}
        out["metrics"] = {"likes": t.get("likes"), "comments": t.get("replies"),
                          "shares": t.get("retweets"), "views": t.get("views")}
        out["media"]["photos"] = [p.get("url") for p in (m.get("photos") or []) if p.get("url")]
        out["media"]["videos"] = [v.get("url") for v in (m.get("videos") or []) if v.get("url")]
        out["id"], out["source_method"], out["ok"] = tid, rung, True
        return True
    # rung 3: syndication
    st, body = http(f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&token=a")
    if st == 200:
        try:
            d = json.loads(body)
            u = d.get("user") or {}
            out["author"] = {"handle": u.get("screen_name"), "name": u.get("name"), "followers": None}
            out["text"] = d.get("text")
            out["created_at"] = d.get("created_at")
            md = d.get("mediaDetails") or []
            out["metrics"] = {"likes": d.get("favorite_count"), "comments": d.get("conversation_count"),
                              "shares": None, "views": None}
            for m in md:
                if m.get("type") == "photo" and m.get("media_url_https"):
                    out["media"]["photos"].append(m["media_url_https"] + "?name=orig")
                for v in (m.get("video_info") or {}).get("variants", []):
                    if str(v.get("content_type", "")).endswith("mp4") and v.get("bitrate"):
                        out["media"]["videos"].append(v.get("url"))
            out["id"], out["source_method"], out["ok"] = tid, "syndication", True
            return True
        except Exception:
            pass
    # rung 4: oembed (text only)
    st, body = http("https://publish.twitter.com/oembed?url=" + urllib.parse.quote(url, safe=""))
    if st == 200 and body:
        m = re.search(r'&mdash; ([^(&]+) \(&@?([^)]+)\)', body)
        txt = re.search(r'<p[^>]*>(.*?)</p>', body, re.S)
        if txt:
            out["text"] = re.sub(r"<[^>]+>", "", txt.group(1)).strip()
            if m: out["author"] = {"handle": m.group(2), "name": m.group(1).strip(), "followers": None}
            out["id"], out["source_method"], out["ok"] = tid, "oembed", True
            return True
    return False

# ---------------- Instagram ----------------
def detect_ig(url): return bool(re.search(r"https?://(www\.)?instagram\.com/(p|reel|tv)/[\w-]+", url))

def get_instagram(url, out):
    code = re.search(r"/(?:p|reel|tv)/([\w-]+)", url).group(1)
    embed = f"https://www.instagram.com/p/{code}/embed/captioned/"
    # rung 1: plain HTTP embed (works until Meta walls the IP; 600KB+ = wall)
    st, body = http(f"https://www.instagram.com/p/{code}/embed/captioned/")
    if not (st == 200 and 500 < len(body) < 400000 and ("Log in" not in body[:5000])):
        # rung 2: headless chrome --dump-dom (verified working when curl is walled)
        chrome = _find_chrome()
        import subprocess as sp
        try:
            r = sp.run([chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
                        "--disable-dev-shm-usage", "--virtual-time-budget=8000",
                        "--dump-dom", f"https://www.instagram.com/p/{code}/embed/captioned/"],
                       capture_output=True, text=True, timeout=60)
            body = r.stdout
        except Exception:
            return False
        if not body or "EmbeddedMediaImage" not in body:
            return False
    else:
        pass
    if "The link to this photo" in body and "removed" in body:
        out["source_method"], out["id"] = "ig-embed(REMOVED)", code
        return True
    m = re.search(r'class="Caption"[^>]*>(.*?)(?:</div>|$)', body, re.S)
    cap = ""
    if m:
        cap = re.sub(r"<br\s*/?>", "\n", m.group(1))
        cap = re.sub(r"<[^>]+>", "", cap)
    um = re.search(r'class="UsernameText">([^<]+)', body)
    imgs = re.findall(r'class="EmbeddedMediaImage"[^>]*src="([^"]+)"', body)
    vids = re.findall(r'<video[^>]*src="([^"]+)"', body)
    comments = re.search(r'View all (\d[\d,]*) comments', body)
    if not (cap.strip() or imgs or vids): return False
    out["author"]["handle"] = um.group(1) if um else None
    out["text"] = cap.strip() or None
    out["media"]["photos"] = [i.replace("&amp;", "&") for i in imgs]
    out["media"]["videos"] = [v.replace("&amp;", "&") for v in vids]
    if comments: out["metrics"]["comments"] = int(comments.group(1).replace(",", ""))
    out["id"], out["source_method"], out["ok"] = code, "ig-embed-captioned", True
    return True

# ---------------- Threads ----------------
def detect_threads(url): return bool(re.search(r"https?://(www\.)?threads\.net(/@[\w.]+)?/post/[\w-]+", url))

def get_threads(url, out):
    code = re.search(r"/post/([\w-]+)", url).group(1)
    hm = re.search(r"threads\.net/@([\w.]+)/", url + "/")
    user = hm.group(1) if hm else None
    if not user:
        return False  # need handle for embed; caller can resolve via profile
    # rung 1: embed page (INTERMITTENT: Meta serves a 266KB bot-wall variant
    # to some requests; retry twice, then fall through to Jina)
    for attempt in range(3):
        st, body = http(f"https://www.threads.net/@{user}/post/{code}/embed")
        if st == 200 and len(body) < 100000:
            txts = [t for t in re.findall(r">([^<>]{25,600})<", body)
                    if not re.search(r"[{};=]|function|window\.|requireLazy|\(\)", t)]
            if txts:
                out["author"]["handle"] = user
                out["text"] = " ".join(t.strip() for t in txts)
                imgs = [i for i in re.findall(r'<img[^>]*src="([^"]+)"', body)
                        if "scontent" in i and "profile" not in i.lower()]
                out["media"]["photos"] = imgs
                out["id"], out["source_method"], out["ok"] = code, "threads-embed", True
                return True
    # rung 2: Jina on the post URL (gets caption text + metrics + images)
    # NOTE: r.jina.ai 403s browser User-Agents; needs curl's default UA
    st, body = http("https://r.jina.ai/" + url, timeout=30,
                    headers={"User-Agent": "curl/8.5.0"})
    if st == 200 and body and "Markdown Content" in body:
        # caption: [15h](POST_URL)\n\nCAPTION ... up to first [![ image
        m = re.search(r"\[[\dhm]+\]\(" + re.escape(url) + r"\)\n\n(.+?)\n\n\[?\[?!", body, re.S)
        if m:
            txt = m.group(1)
            cut = txt.find("[![")
            if cut >= 0: txt = txt[:cut]
            cap = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", txt)
            cap = re.sub(r"\s+", " ", cap).strip()
            if cap:
                out["author"]["handle"] = user
                out["text"] = cap
                # metrics block follows the /media link: likes\n\ncomments\n\n...\n\n
                i = body.find(url + "/media)")
                if i >= 0:
                    nums = re.findall(r"\n([\d.,]+[KM]?)\n\n", body[i:i+100])
                    def n(x):
                        x = x.replace(",", "")
                        if x.endswith("K"): return int(float(x[:-1]) * 1000)
                        if x.endswith("M"): return int(float(x[:-1]) * 1000000)
                        return int(x) if x.isdigit() else None
                    if nums:
                        out["metrics"]["likes"] = n(nums[0])
                        if len(nums) > 1: out["metrics"]["comments"] = n(nums[1])
                imgs = list(dict.fromkeys(re.findall(r"https://scontent[^\s\)\"]+", body)))[:5]
                out["media"]["photos"] = imgs
                v = re.search(r"# \[Thread ([\d.,KM]+) views\]", body)
                if v:
                    vv = v.group(1).replace(",", "")
                    out["metrics"]["views"] = int(float(vv[:-1]) * 1000) if "K" in vv else \
                                             (int(float(vv[:-1]) * 1000000) if "M" in vv else int(vv))
                out["id"], out["source_method"], out["ok"] = code, "jina(threads)", True
                return True
    return False

# ---------------- TikTok ----------------
def detect_tiktok(url): return bool(re.search(r"https?://(www\.)?tiktok\.com/@[\w.]+/video/\d+", url))

def get_tiktok(url, out):
    st, body = http("https://tikwm.com/api/?url=" + urllib.parse.quote(url, safe=""))
    if st == 200:
        try:
            d = json.loads(body)
            if d.get("code") == 0 and d.get("data"):
                v = d["data"]
                out["author"] = {"handle": (v.get("author") or {}).get("unique_id"),
                                 "name": (v.get("author") or {}).get("nickname"), "followers": None}
                out["text"] = v.get("title")
                out["created_at"] = str(v.get("create_time"))
                out["metrics"] = {"likes": v.get("digg_count"), "comments": v.get("comment_count"),
                                  "shares": v.get("share_count"), "views": v.get("play_count")}
                if v.get("play"): out["media"]["videos"] = ["https://www.tikwm.com" + v["play"] if v["play"].startswith("/") else v["play"]]
                for im in (v.get("images") or []): out["media"]["photos"].append(im)
                out["id"], out["source_method"], out["ok"] = url.rstrip("/").split("/")[-1], "tikwm", True
                return True
        except Exception:
            pass
    # rung 2: jina (needs curl default UA; browser UAs get 403 challenge)
    st, body = http("https://r.jina.ai/" + url, timeout=30,
                    headers={"User-Agent": "curl/8.5.0"})
    if st == 200 and body:
        m = re.search(r"Markdown Content:\s*\n(.*?)(?:\n\n[^\n]*\n\n\w[\w .]*\n\n[\d.,K M]+", body, re.S)
        cap = re.search(r'\n\n([^\n]{5,300})\n\n[^\n]+\n\n[\d.,]+[KM]?\n\n·', body)
        if cap:
            out["text"] = cap.group(1).strip()
            out["source_method"], out["ok"] = "jina", True
            return True
        if "Title:" in body:
            out["text"] = None
            out["source_method"], out["ok"] = "jina(partial: title only)", True
            return True
    return False

# ---------------- Bluesky ----------------
def detect_bsky(url): return bool(re.search(r"https?://(www\.)?bsky\.app/profile/[\w.-]+/post/\w+", url))

def get_bsky(url, out):
    m = re.search(r"/profile/([\w.-]+)/post/(\w+)", url)
    handle, rkey = m.group(1), m.group(2)
    st, body = http(f"https://public.api.bsky.app/xrpc/com.atproto.identity.resolveHandle?handle={handle}")
    did = None
    if st == 200:
        try: did = json.loads(body).get("did")
        except Exception: pass
    uri = f"at://{did or handle}/app.bsky.feed.post/{rkey}"
    st, body = http("https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread?uri=" + urllib.parse.quote(uri, safe=""))
    if st != 200: return False
    try: d = json.loads(body)
    except Exception: return False
    t = (d.get("thread") or {}).get("post") or {}
    rec = t.get("record") or {}
    a = t.get("author") or {}
    out["author"] = {"handle": a.get("handle"), "name": a.get("displayName"), "followers": None}
    out["text"] = rec.get("text")
    out["created_at"] = rec.get("createdAt")
    out["metrics"] = {"likes": t.get("likeCount"), "comments": t.get("replyCount"),
                      "shares": t.get("repostCount"), "views": t.get("quoteCount")}
    emb = t.get("embed") or {}
    imgs = emb.get("images") or (emb.get("record") or {}).get("embed", {}).get("images") or []
    for im in imgs:
        full = (im.get("fullsize") or im.get("thumb") or "")
        if full: out["media"]["photos"].append(full)
    out["id"], out["source_method"], out["ok"] = rkey, "bluesky-public-api", True
    return True

# ---------------- Reddit ----------------
def detect_reddit(url): return bool(re.search(r"https?://(www\.|old\.|new\.)?reddit\.com/r/\w+/comments/", url))

def get_reddit(url, out):
    pid = re.search(r"/comments/(\w+)", url).group(1)
    # rung 1: arctic-shift (verified Aug 2026)
    st, body = http(f"https://arctic-shift.photon-reddit.com/api/posts/ids?ids={pid}")
    if st == 200:
        try:
            arr = json.loads(body).get("data") or []
            if arr:
                p = arr[0]
                out["author"] = {"handle": p.get("author"), "name": None, "followers": None}
                out["text"] = (p.get("selftext") or p.get("title") or "")[:100000] or None
                out["created_at"] = p.get("created_utc") and str(p["created_utc"])
                out["metrics"] = {"likes": p.get("score"), "comments": p.get("num_comments"),
                                  "shares": None, "views": None}
                if p.get("url_overridden_by_dest", "").endswith((".jpg", ".png", ".gif")):
                    out["media"]["photos"].append(p["url_overridden_by_dest"])
                out["id"], out["source_method"], out["ok"] = pid, "arctic-shift", True
                return True
        except Exception:
            pass
    # rung 2: old.reddit html
    st, body = http(url.split("?")[0].replace("www.reddit", "old.reddit") + "?sort=top&limit=500")
    if st == 200 and b"data-subreddit=" in body.encode() if isinstance(body, str) else False:
        pass
    if st == 200 and "data-subreddit=" in body:
        tm = re.search(r'<a class="title[^"]*"[^>]*>([^<]+)</a>', body)
        am = re.search(r'data-author="([^"]+)"', body)
        sm = re.search(r'class="score unvoted"[^>]*>([\d.,k]+)</span>', body)
        cm = re.search(r'class="commentcount"[^>]*>([\d.,k]+)', body)
        bod = re.search(r'<div class="md">(.*?)</div>\s*<div class="entry', body, re.S)
        out["text"] = re.sub(r"<[^>]+>", " ", bod.group(1)).strip() if bod else (tm.group(1) if tm else None)
        out["author"]["handle"] = am.group(1) if am else None
        out["id"], out["source_method"], out["ok"] = pid, "old.reddit-html", True
        return True
    # rung 3: stealth browser note (caller-level), wayback
    st, body = http("https://web.archive.org/web/2026/" + url, timeout=30)
    if st == 200 and "data-subreddit=" in body:
        out["source_method"], out["id"], out["ok"] = "wayback", pid, True
        return True
    return False

# ---------------- YouTube ----------------
def detect_yt(url): return bool(re.search(r"https?://(www\.)?(youtube\.com/(watch\?v=|shorts/)|youtu\.be/)[\w-]+", url))

def get_youtube(url, out):
    vid = re.search(r"(?:v=|shorts/|youtu\.be/)([\w-]{11})", url)
    vid = vid.group(1) if vid else None
    if not vid: return False
    st, body = http(f"https://www.youtube.com/watch?v={vid}")
    if st != 200: return False
    title = re.search(r'<title>([^<]+)</title>', body)
    desc = re.search(r'"shortDescription":"((?:[^"\\]|\\.)*)"', body)
    views = re.search(r'"viewCount":"(\d+)"', body)
    likes = re.search(r'"label":"([\d.,KM]+) likes?"', body)
    date = re.search(r'"publishDate":"([\dT:Z-]+)"', body)
    author = re.search(r'"ownerChannelName":"((?:[^"\\]|\\.)*)"', body)
    jdec = lambda s: json.loads('"' + s + '"') if s else None
    if not title: return False
    out["author"]["name"] = jdec(author.group(1)) if author else None
    out["text"] = (jdec(desc.group(1))[:2000] if desc else title.group(1))
    out["created_at"] = date.group(1) if date else None
    out["metrics"] = {"likes": likes.group(1) if likes else None, "comments": None,
                      "shares": None, "views": views.group(1) if views else None}
    out["media"]["videos"] = [url]
    out["id"], out["source_method"], out["ok"] = vid, "youtube-watch-html", True
    return True

# ---------------- dispatch ----------------
PLATFORMS = [
    ("x", detect_x, get_x), ("instagram", detect_ig, get_instagram),
    ("threads", detect_threads, get_threads), ("tiktok", detect_tiktok, get_tiktok),
    ("bluesky", detect_bsky, get_bsky), ("reddit", detect_reddit, get_reddit),
    ("youtube", detect_yt, get_youtube),
]

def resolve_share_url(url):
    """Reddit app share links (/r/<sub>/s/<code>, redd.it/<code>) are opaque
    short links that match no platform detector. Follow the 301 to the real
    /comments/<id>/ URL first. Returns the original url when nothing to do."""
    if not re.search(r"https?://(www\.)?(reddit\.com/r/[\w-]+/s/[\w-]+|redd\.it/[\w-]+)", url):
        return url
    st, _, headers = http_headers(url)
    loc = (headers.get("location") or "").split("?")[0]
    return loc if loc.startswith("http") else url

def extract(url):
    url = resolve_share_url(url)
    for name, det, getter in PLATFORMS:
        if det(url):
            out = blank(name, url)
            try:
                got = get_x(url, out) if name == "x" else \
                      get_instagram(url, out) if name == "instagram" else \
                      get_threads(url, out) if name == "threads" else \
                      get_tiktok(url, out) if name == "tiktok" else \
                      get_bsky(url, out) if name == "bluesky" else \
                      get_reddit(url, out) if name == "reddit" else \
                      get_youtube(url, out)
                return out
            except Exception as e:
                out["source_method"] = f"error: {e!r}"
                return out
    out = blank("unknown", url)
    out["source_method"] = "no platform matched"
    return out

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    pretty = "--pretty" in sys.argv or "--p" in sys.argv
    for u in args:
        r = extract(u)
        print(json.dumps(r, indent=2 if pretty else None, ensure_ascii=False))