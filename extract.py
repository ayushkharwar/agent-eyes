#!/usr/bin/env python3
"""
Universal social post extractor: any post URL -> normalized JSON.
Usage: python3 extract.py <url> [url2 ...] [--pretty]
Walks per-platform fallback ladders until one catches. Never fabricates:
fields it could not get are null, and 'source_method' says which rung won.
"""
import argparse
import glob
import html
import ipaddress
import json
import unicodedata
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
from datetime import date, datetime, timezone

UA = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
HTTP_MAX_BYTES = 4_000_000
MIN_ENV_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Extraction trace: disabled unless the CLI enables it with --trace.
# Records only rung names, outcomes, categories and durations. No URLs, headers
# or environment values are stored or printed.
_TRACE = None
_TRACE_SINK = None
_TRACE_LABEL = ""


def _trace_begin(name):
    if _TRACE is None and _TRACE_SINK is None:
        return None
    return {"name": name, "t0": time.perf_counter()}


def _trace_end(tr, ok, category=None):
    if tr is None:
        return
    ms = round((time.perf_counter() - tr["t0"]) * 1000, 1)
    rec = {"name": tr["name"], "ok": bool(ok),
           "category": "ok" if ok else (category or "failed"), "ms": ms}
    if _TRACE is not None:
        _TRACE.append(rec)
    if _TRACE_SINK is not None:
        _TRACE_SINK(_TRACE_LABEL, rec)


def _trace_http_failure(status):
    if not status:
        return "transport"
    if status != 200:
        return "http-%d" % status
    return "rejected"


def _traced(name):
    """Decorator for single-rung getters: records one attempt around the call."""
    def deco(fn):
        def wrapper(url, out):
            tr = _trace_begin(name)
            ok = fn(url, out)
            _trace_end(tr, bool(ok), None if ok else "failed")
            return ok
        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        return wrapper
    return deco


def _urlsplit(url):
    try:
        return urllib.parse.urlsplit(url)
    except Exception:
        return urllib.parse.urlsplit("")


def _host_of(url):
    return (_urlsplit(url).hostname or "").lower()


def _host_in(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


def _is_private_host(host):
    """True for anything that is not a plain public dotted hostname or public IP.
    Handles trailing dots, decimal/hex/octal IPv4, brackets, percent-encoding,
    userinfo-like characters, single-label names, and IPv6 literals."""
    host = (host or "").strip().strip("[]").lower().rstrip(".")
    if not host:
        return True
    if any(c in host for c in "\\%@ \t\r\n/") or any(ord(c) > 127 for c in host):
        return True
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return True
    if re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)", host):
        try:
            host = str(ipaddress.ip_address(int(host, 0)))
        except ValueError:
            return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
            or ip.is_multicast or ip.is_unspecified)


def _run_bounded(cmd, timeout, max_bytes, env=None):
    """Run cmd in its own process group with a hard wall time and a streaming
    stdout cap. Every stop path kills the whole group and reaps the child."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, env=env, start_new_session=True)
    except Exception:
        return None, b""

    def _terminate():
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        try:
            p.wait(timeout=5)
        except Exception:
            pass

    chunks = b""
    start = time.monotonic()
    try:
        while True:
            left = timeout - (time.monotonic() - start)
            if left <= 0:
                _terminate()
                return None, b""
            ready, _, _ = select.select([p.stdout], [], [], min(left, 0.25))
            if ready:
                piece = os.read(p.stdout.fileno(), 65536)
                if not piece:
                    break
                chunks += piece
                if len(chunks) > max_bytes:
                    _terminate()
                    return None, b""
            elif p.poll() is not None:
                break
        try:
            rc = p.wait(timeout=max(1.0, timeout - (time.monotonic() - start)))
        except Exception:
            _terminate()
            return None, b""
        return rc, chunks
    except Exception:
        _terminate()
        return None, b""
    finally:
        try:
            p.stdout.close()
        except Exception:
            pass


def _text_or_none(value):
    if isinstance(value, str) and value.strip():
        return value
    return None


def to_int(value):
    """Normalize ints and count strings like '1,234', '1.2K', '3.4M', '1B'."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return int(value)
    if isinstance(value, str):
        s = value.strip().replace(",", "")
        if not s:
            return None
        if re.fullmatch(r"\d+", s):
            return int(s)
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmbKMB])", s)
        if not m:
            return None
        mult = {"k": 1000, "m": 1000000, "b": 1000000000}[m.group(2).lower()]
        return int(round(float(m.group(1)) * mult))
    return None


def to_iso_utc(value):
    """Normalize a timestamp to ISO 8601 UTC when timezone info exists.

    Date-only values keep date-only precision. Naive datetimes are kept
    without an invented timezone. Relative ages and unknown values -> None.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            dt = datetime.fromtimestamp(value, timezone.utc)
        except Exception:
            return None
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            date.fromisoformat(s)
        except Exception:
            return None
        return s
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        try:
            num = float(s) if "." in s else int(s)
            return to_iso_utc(num)
        except Exception:
            return None
    for fmt in ("%a %b %d %H:%M:%S %z %Y", "%a, %d %b %Y %H:%M:%S %z"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            pass
    iso = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
    try:
        dt = datetime.fromisoformat(iso)
    except Exception:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(s)
        except Exception:
            return None
    if dt.tzinfo is None:
        return dt.replace(microsecond=0).isoformat()
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _has_content(out):
    text = out.get("text")
    if isinstance(text, str) and text.strip():
        return True
    media = out.get("media") or {}
    return bool(media.get("photos") or media.get("videos"))


def _html_error(body):
    """Detect common HTTP 200 error, login, and consent pages."""
    if not isinstance(body, str) or not body.strip():
        return True
    head = body[:6000]
    tm = re.search(r"<title[^>]*>(.*?)</title>", head, re.S | re.I)
    if tm:
        t = html.unescape(re.sub(r"<[^>]+>", "", tm.group(1)))
        t = re.sub(r"\s+", " ", t).strip().lower()
        exact = {
            "error", "not found", "blocked", "access denied", "log in",
            "sign in", "consent", "403 forbidden", "404 not found",
            "400 bad request", "401 unauthorized", "429 too many requests",
            "500 internal server error", "502 bad gateway",
            "503 service unavailable", "before you continue to youtube",
        }
        t_core = re.sub(r"\s*[-|]\s*youtube$", "", t).strip()
        if t_core in exact:
            return True
        if re.fullmatch(
                r"(?:error\s+)?(?:4\d\d|5\d\d)(?:\s+(?:bad request|unauthorized|forbidden|"
                r"not found|too many requests|internal server error|bad gateway|service unavailable))?",
                t_core):
            return True
        if len(t_core) <= 40 and any(s in t_core for s in (
                "page not found", "access denied", "before you continue",
                "log in to", "sign in to", "consent to")):
            return True
    low = head.lower()
    phrases = (
        "rate limit exceeded", "whoa there, pardner",
        "you have been blocked", "your request has been blocked",
        "before you continue to youtube", "consent.youtube.com",
        "log in to continue", "sign in to continue",
        "just a moment", "enable javascript", "attention required",
        "cf-chl", "checking your browser",
    )
    return any(p in low for p in phrases)


def _bad_text(value):
    if not isinstance(value, str):
        return False
    t = re.sub(r"\s+", " ", value.strip().lower())
    t = t.rstrip(".! ")
    return t in {
        "error", "not found", "404 not found", "403 forbidden", "blocked",
        "access denied", "page not found", "too many requests", "log in",
        "rate limit exceeded", "error 403", "error 404", "error 500",
    }


def _threads_wall(body):
    head = body[:20000].lower()
    return bool(re.search(
        r"loginform|accounts/login|log in with your instagram|log in to view|"
        r"sign up to view|allow all cookies|accept all cookies|just a moment|"
        r"enable javascript|attention required|cf-chl|checking your browser|"
        r"something went wrong|please try again", head))


def _json_unquote(escaped):
    if escaped is None:
        return None
    try:
        return json.loads('"' + escaped + '"')
    except Exception:
        return None


def _site_key(host):
    """Registrable site key used to judge redirect destinations."""
    h = (host or "").lower().strip(".")
    for pre in ("www.", "m.", "mobile.", "old.", "new."):
        if h.startswith(pre):
            h = h[len(pre):]
            break
    aliases = {
        "youtu.be": "youtube.com", "youtube-nocookie.com": "youtube.com",
        "redd.it": "reddit.com", "twitter.com": "x.com",
        "vm.tiktok.com": "tiktok.com", "vt.tiktok.com": "tiktok.com",
        "syndication.twimg.com": "x.com", "cdn.syndication.twimg.com": "x.com",
    }
    return aliases.get(h, h)


def _redirect_allowed(origin_url, target_url):
    """A followed redirect must stay on https, avoid private hosts, and land on
    the same site family as the page that issued it."""
    try:
        t = _urlsplit(target_url)
    except Exception:
        return False
    if (t.scheme or "").lower() != "https":
        return False
    if "@" in (t.netloc or "") or "\\" in (t.netloc or "") or t.username or t.password:
        return False
    th = (t.hostname or "").lower()
    if not th or _is_private_host(th):
        return False
    return _site_key(th) == _site_key(_urlsplit(origin_url).hostname or "")


def _curl_once(url, h, timeout, max_bytes):
    """One HTTP request without redirect following. Returns (status, body, location)."""
    cmd = ["curl", "-sS", "-m", str(timeout), "--compressed", "--proto", "=http,https",
           "--max-filesize", str(max_bytes),
           "-w", "\n__AE__%{http_code}|%{redirect_url}"]
    for k, v in h.items():
        cmd += ["-H", f"{k}: {v}"]
    cmd.append(url)
    try:
        rc, out = _run_bounded(cmd, timeout + 10, max_bytes + 512)
    except Exception:
        return 0, "", ""
    if rc != 0 or out is None:
        return 0, "", ""
    raw = out.decode("utf-8", "replace")
    body, sep, tail = raw.rpartition("\n__AE__")
    if not sep:
        return 0, "", ""
    code_s, _, redir = tail.partition("|")
    try:
        status = int(code_s.strip())
    except Exception:
        return 0, "", ""
    if status <= 0:
        return 0, "", ""
    return status, body, redir.strip()


def http(url, headers=None, timeout=20, follow=True):
    """Bounded HTTP GET over curl. Redirects are followed manually, up to 5 hops,
    and every hop must pass _redirect_allowed before it is requested.
    The initial URL must be http or https without userinfo; https URLs must not
    point at private literals."""
    p0 = _urlsplit(url)
    scheme0 = (p0.scheme or "").lower()
    if scheme0 not in ("http", "https"):
        return 0, ""
    if "@" in (p0.netloc or "") or "\\" in (p0.netloc or "") or p0.username or p0.password:
        return 0, ""
    if scheme0 == "https" and _is_private_host(p0.hostname or ""):
        return 0, ""
    h = {"User-Agent": UA}
    h.update(headers or {})
    cur = url
    for hop in range(6):
        st, body, loc = _curl_once(cur, h, timeout, HTTP_MAX_BYTES)
        if follow and st in (301, 302, 303, 307, 308) and loc:
            if hop >= 5:
                return 0, ""
            nxt = urllib.parse.urljoin(cur, loc)
            if not _redirect_allowed(cur, nxt):
                return 0, ""
            cur = nxt
            continue
        return st, body
    return 0, ""


def http_headers(url, timeout=20):
    """curl -D - variant: returns (status, body_unused, headers) WITHOUT
    following redirects, so 301 Location can be read."""
    cmd = ["curl", "-sS", "-m", str(timeout), "-D", "-", "-o", "/dev/null",
           "--proto", "=http,https", url]
    try:
        rc, out = _run_bounded(cmd, timeout + 10, 262144)
    except Exception:
        return 0, "", {}
    if rc != 0 or out is None:
        return 0, "", {}
    raw = out.decode("utf-8", "replace")
    st, headers = 0, {}
    for line in raw.splitlines():
        if line.startswith("HTTP/"):
            headers = {}
            try:
                st = int(line.split()[1])
            except Exception:
                st = 0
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
    for pat in ("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome",
                "~/Library/Caches/ms-playwright/chromium-*/chrome-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"):
        hits = sorted(glob.glob(os.path.expanduser(pat)), reverse=True)
        if hits:
            return hits[0]
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        w = shutil.which(name)
        if w:
            return w
    return "chrome"


def _chrome_dump_instagram(embed, timeout=25):
    """Dump the Instagram embed DOM in sandboxed headless Chrome with a fresh
    temporary profile and minimal environment. Returns '' when Chrome cannot
    launch or output exceeds the 2 MB streaming cap."""
    try:
        chrome = _find_chrome()
        with tempfile.TemporaryDirectory(prefix="agent-eyes-ig-") as profile:
            cmd = [chrome, "--headless=new", "--disable-gpu",
                   f"--user-data-dir={profile}", "--disable-dev-shm-usage",
                   "--virtual-time-budget=8000", "--dump-dom", embed]
            rc, out = _run_bounded(cmd, timeout, 2_000_000, env=_min_env(profile))
            if rc != 0 or not out:
                return ""
            return out.decode("utf-8", "replace")
    except Exception:
        return ""


def _ig_login_wall(body):
    head = body[:20000]
    if re.search(r"loginForm|/accounts/login|name=\"password\"|type=\"password\"", head, re.I):
        return True
    m = re.search(r"<title[^>]*>([^<]{1,80})</title>", head, re.I)
    if m and re.search(r"\b(log ?in|sign ?up)\b", m.group(1), re.I):
        return True
    return bool(re.search(r"\bLog in to (?:Instagram|continue|view)\b", head, re.I))


# ---------------- optional browser backend ----------------
# Modes: legacy (old sandboxed Chromium only), auto (isolated Blood first, then
# sandboxed Chromium), blood, chromium, none.
# Blood Browser runs ONLY through the hardened Docker launcher below. A host
# CLI is never used, so host environment and files are not inherited.
BROWSER_MODE = "legacy"
BROWSER_MODES = ("legacy", "auto", "blood", "chromium", "none")
BLOOD_IMAGE = ("ghcr.io/context-dot-dev/blood-browser@sha256:"
               "b2609117db52e51d5149769e731c3937977ecd3459712d0cb231cca81b8806c2")
BLOOD_MAX_BYTES = 2_000_000
_BROWSER_ALLOWED_HOSTS = ("instagram.com", "threads.net", "threads.com")


def _browser_url_ok(url):
    p = _urlsplit(url)
    if (p.scheme or "").lower() != "https":
        return False
    if "@" in (p.netloc or "") or "\\" in (p.netloc or "") or p.username or p.password:
        return False
    host = (p.hostname or "").lower()
    if not host or _is_private_host(host):
        return False
    return _host_in(host, _BROWSER_ALLOWED_HOSTS)


def _min_env(home):
    """Minimal child environment: no parent variables leak into helpers."""
    return {"PATH": MIN_ENV_PATH, "HOME": home, "LANG": "C.UTF-8"}


def _blood_isolated_ready():
    """True only when Docker and the pinned Blood image are available locally.
    Nothing is pulled or installed."""
    docker = shutil.which("docker")
    if not docker:
        return False
    with tempfile.TemporaryDirectory(prefix="agent-eyes-dock-") as home:
        rc, _ = _run_bounded([docker, "image", "inspect", BLOOD_IMAGE, "--format", "{{.Id}}"],
                             8, 4096, env=_min_env(home))
    return rc == 0


def _blood_dump_dom(url, timeout=25):
    """Render a page with the pinned Blood Browser image in a hardened container.
    Minimal client env, no host mounts, read-only rootfs, no capabilities,
    bounded CPU/RAM/PIDs and a streaming 2 MB stdout cap. Returns '' when
    Docker, the image, or the launch is unavailable."""
    if not _browser_url_ok(url):
        return ""
    docker = shutil.which("docker")
    if not docker or not _blood_isolated_ready():
        return ""
    name = "agent-eyes-blood-" + os.urandom(12).hex()
    with tempfile.TemporaryDirectory(prefix="agent-eyes-dock-") as home:
        env = _min_env(home)
        cmd = [docker, "run", "--rm", "--init", "--name", name, "--pull", "never",
               "--user", "65534:65534", "--read-only",
               "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges:true", "--pids-limit", "256",
               "--memory", "2g", "--cpus", "2",
               BLOOD_IMAGE, "html", url]
        rc, out = _run_bounded(cmd, timeout + 15, BLOOD_MAX_BYTES, env=env)
        if rc != 0 or not out:
            _run_bounded([docker, "rm", "-f", name], 10, 4096, env=env)
            return ""
    return out.decode("utf-8", "replace")


def _browser_dom(url, timeout=25, validate=None):
    """Run browser candidates in mode order and return the first DOM that passes
    validation. legacy/chromium = sandboxed Chromium only; auto = isolated Blood
    then sandboxed Chromium; blood = isolated Blood only."""
    if BROWSER_MODE == "none" or not _browser_url_ok(url):
        return ""
    order = []
    if BROWSER_MODE in ("auto", "blood"):
        order.append("blood")
    if BROWSER_MODE in ("legacy", "auto", "chromium"):
        order.append("chromium")
    for kind in order:
        tr = _trace_begin("blood-browser" if kind == "blood" else "chromium")
        if kind == "blood":
            dom = _blood_dump_dom(url, timeout=timeout)
        else:
            dom = _chrome_dump_instagram(url, timeout=timeout)
        if not dom:
            _trace_end(tr, False, "no-output")
            continue
        if callable(validate) and not validate(dom):
            _trace_end(tr, False, "unusable-page")
            continue
        _trace_end(tr, True)
        if os.environ.get("AGENT_EYES_TRACE_BACKEND") == "1":
            print("agent-eyes-renderer=" + kind, file=sys.stderr)
        return dom
    return ""


def blank(platform, url):
    return {"platform": platform, "url": url, "id": None,
            "author": {"handle": None, "name": None, "followers": None},
            "text": None, "created_at": None,
            "metrics": {"likes": None, "comments": None, "shares": None, "views": None},
            "media": {"photos": [], "videos": []},
            "source_method": None, "reason": None, "ok": False}


def _commit(out, cand):
    out.update(cand)


# ---------------- X / Twitter ----------------
def detect_x(url):
    p = _urlsplit(url)
    if (p.scheme or "").lower() not in ("http", "https"):
        return False
    host = (p.hostname or "").lower()
    if not _host_in(host, ("x.com", "twitter.com")):
        return False
    return bool(re.match(r"^/[^/]+/status/\d+", p.path))


def _is_video_url(url):
    if not isinstance(url, str):
        return False
    path = urllib.parse.urlsplit(url).path.lower()
    return path.endswith((".mp4", ".webm", ".mov", ".m3u8")) or "/video/" in path


def _parse_fxtwitter(d, tid):
    if not isinstance(d, dict) or d.get("code") != 200:
        return None
    t = d.get("tweet")
    if not isinstance(t, dict) or not t:
        return None
    a = t.get("author") if isinstance(t.get("author"), dict) else {}
    m = t.get("media") if isinstance(t.get("media"), dict) else {}
    photos = [p.get("url") for p in (m.get("photos") or [])
              if isinstance(p, dict) and p.get("url")]
    videos = [v.get("url") for v in (m.get("videos") or [])
              if isinstance(v, dict) and v.get("url")]
    cand = {
        "id": str(t.get("id") or tid),
        "author": {"handle": _text_or_none(a.get("screen_name")),
                   "name": _text_or_none(a.get("name")),
                   "followers": to_int(a.get("followers"))},
        "text": _text_or_none(t.get("text")),
        "created_at": to_iso_utc(t.get("created_at") or t.get("created_timestamp")),
        "metrics": {"likes": to_int(t.get("likes")),
                    "comments": to_int(t.get("replies")),
                    "shares": to_int(t.get("retweets")),
                    "views": to_int(t.get("views"))},
        "media": {"photos": photos, "videos": videos},
        "source_method": "fxtwitter", "ok": True,
    }
    if not _has_content(cand):
        return None
    return cand


def _parse_vxtwitter(d, tid):
    if not isinstance(d, dict) or d.get("error"):
        return None
    if not any(k in d for k in ("user_screen_name", "tweetID", "date", "mediaURLs")):
        return None
    if "tweet" in d and "user_screen_name" not in d and "text" not in d:
        return None
    photos, videos = [], []
    me = d.get("media_extended")
    if isinstance(me, list) and me:
        for item in me:
            if not isinstance(item, dict):
                continue
            u = item.get("url")
            if not u:
                continue
            typ = str(item.get("type") or "").lower()
            if typ in ("image", "photo"):
                photos.append(u)
            elif typ in ("video", "gif", "animated_gif"):
                videos.append(u)
            elif _is_video_url(u):
                videos.append(u)
            else:
                photos.append(u)
    else:
        for u in (d.get("mediaURLs") or []):
            if not isinstance(u, str) or not u:
                continue
            if _is_video_url(u):
                videos.append(u)
            else:
                photos.append(u)
    cand = {
        "id": str(d.get("tweetID") or d.get("id") or tid),
        "author": {"handle": _text_or_none(d.get("user_screen_name")),
                   "name": _text_or_none(d.get("user_name")),
                   "followers": to_int(d.get("followers"))},
        "text": _text_or_none(d.get("text")),
        "created_at": to_iso_utc(d.get("date")),
        "metrics": {"likes": to_int(d.get("likes")),
                    "comments": to_int(d.get("replies")),
                    "shares": to_int(d.get("retweets")),
                    "views": to_int(d.get("views"))},
        "media": {"photos": photos, "videos": videos},
        "source_method": "vxtwitter", "ok": True,
    }
    if not _has_content(cand):
        return None
    if not (cand["author"]["handle"] or cand["author"]["name"] or cand["text"]):
        return None
    return cand


def _parse_syndication(d, tid):
    if not isinstance(d, dict) or d.get("error"):
        return None
    u = d.get("user") if isinstance(d.get("user"), dict) else {}
    photos, videos = [], []
    for m in (d.get("mediaDetails") or []):
        if not isinstance(m, dict):
            continue
        if m.get("type") == "photo" and m.get("media_url_https"):
            photos.append(m["media_url_https"] + "?name=orig")
        for v in (m.get("video_info") or {}).get("variants", []) or []:
            if isinstance(v, dict) and str(v.get("content_type", "")).endswith("mp4") and v.get("bitrate"):
                if v.get("url"):
                    videos.append(v.get("url"))
    cand = {
        "id": str(d.get("id_str") or tid),
        "author": {"handle": _text_or_none(u.get("screen_name")),
                   "name": _text_or_none(u.get("name")),
                   "followers": to_int(u.get("followers_count"))},
        "text": _text_or_none(d.get("text")),
        "created_at": to_iso_utc(d.get("created_at")),
        "metrics": {"likes": to_int(d.get("favorite_count")),
                    "comments": to_int(d.get("conversation_count")),
                    "shares": None, "views": None},
        "media": {"photos": photos, "videos": videos},
        "source_method": "syndication", "ok": True,
    }
    if not _has_content(cand):
        return None
    return cand


def _parse_oembed(body, tid):
    if not isinstance(body, str) or not body.strip():
        return None
    html_body = body
    try:
        d = json.loads(body)
    except Exception:
        d = None
    if isinstance(d, dict):
        if d.get("error") or not isinstance(d.get("html"), str):
            return None
        post = re.search(r"/status/(\d+)", str(d.get("url") or ""))
        if post and post.group(1) != tid:
            return None
        html_body = d["html"]
    elif d is not None:
        return None
    txt = re.search(r"<p[^>]*>(.*?)</p>", html_body, re.S)
    if not txt:
        return None
    raw = re.sub(r"<br\s*/?>", "\n", txt.group(1))
    text = html.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
    if not text or _bad_text(text):
        return None
    author = {"handle": None, "name": None, "followers": None}
    m = re.search(r"(?:&mdash;|&#8212;)\s*([^(&]+?)\s*\(\s*&?@?([^)]+)\)", html_body)
    if m:
        author["name"] = html.unescape(m.group(1)).strip()
        author["handle"] = m.group(2).strip().lstrip("@")
    cand = {
        "id": str(tid), "author": author, "text": text, "created_at": None,
        "metrics": {"likes": None, "comments": None, "shares": None, "views": None},
        "media": {"photos": [], "videos": []},
        "source_method": "oembed", "ok": True,
    }
    return cand


def get_x(url, out):
    m = re.search(r"/status/(\d+)", url)
    if not m:
        return False
    tid = m.group(1)
    rungs = [
        ("fxtwitter", f"https://api.fxtwitter.com/status/{tid}", _parse_fxtwitter),
        ("vxtwitter", f"https://api.vxtwitter.com/Twitter/status/{tid}", _parse_vxtwitter),
        ("syndication", f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&token=a", _parse_syndication),
    ]
    for rung, api_url, parser in rungs:
        tr = _trace_begin(rung)
        st, body = http(api_url)
        if st != 200 or not body:
            _trace_end(tr, False, _trace_http_failure(st))
            continue
        try:
            d = json.loads(body)
        except Exception:
            _trace_end(tr, False, "malformed-json")
            continue
        cand = parser(d, tid)
        if cand and cand["id"] == tid:
            _commit(out, cand)
            _trace_end(tr, True)
            return True
        _trace_end(tr, False, "unrecognized")
    tr = _trace_begin("oembed")
    st, body = http("https://publish.twitter.com/oembed?url=" + urllib.parse.quote(url, safe=""))
    if st == 200 and body:
        cand = _parse_oembed(body, tid)
        if cand and cand["id"] == tid:
            _commit(out, cand)
            _trace_end(tr, True)
            return True
        _trace_end(tr, False, "unrecognized")
    else:
        _trace_end(tr, False, _trace_http_failure(st))
    return False


# ---------------- Instagram ----------------
def detect_instagram(url):
    p = _urlsplit(url)
    if (p.scheme or "").lower() not in ("http", "https"):
        return False
    if not _host_in((p.hostname or "").lower(), ("instagram.com",)):
        return False
    return bool(re.match(r"^/(?:p|reel|tv)/[\w-]+", p.path))


def detect_ig(url):
    return detect_instagram(url)


def _parse_ig_body(body):
    """Parse an Instagram embed/captioned page. Returns None when the page is
    unusable (login wall, empty, loading shell), a dict with status=removed for
    a removal notice, or the parsed post fields."""
    if not isinstance(body, str) or not body:
        return None
    if _ig_login_wall(body):
        return None
    m = re.search(r'class="Caption"[^>]*>(.*?)(?:</div>|$)', body, re.S)
    cap = ""
    if m:
        cap = re.sub(r"<br\s*/?>", "\n", m.group(1))
        cap = html.unescape(re.sub(r"<[^>]+>", "", cap))
    um = re.search(r'class="UsernameText">([^<]+)', body)
    imgs = [html.unescape(i) for i in re.findall(r'class="EmbeddedMediaImage"[^>]*src="([^"]+)"', body)]
    vids = [html.unescape(v) for v in re.findall(r'<video[^>]*src="([^"]+)"', body)]
    comments = re.search(r"View all (\d[\d,]*) comments", body)
    text = _text_or_none(cap.strip())
    if text and _bad_text(text):
        text = None
    if not (text or imgs or vids):
        if "The link to this photo" in body and "removed" in body:
            return {"status": "removed"}
        return None
    taken = re.search(r'"taken_at_timestamp"\s*:\s*(\d+)', body)
    return {
        "status": "ok",
        "text": text,
        "author": html.unescape(um.group(1)) if um else None,
        "photos": imgs, "videos": vids,
        "comments": to_int(comments.group(1)) if comments else None,
        "created_at": to_iso_utc(int(taken.group(1))) if taken else None,
    }


def get_instagram(url, out):
    cm = re.search(r"/(?:p|reel|tv)/([\w-]+)", url)
    if not cm:
        return False
    code = cm.group(1)
    embed = f"https://www.instagram.com/p/{code}/embed/captioned/"
    tr = _trace_begin("ig-embed")
    st, body = http(embed)
    parsed = None
    if st == 200 and isinstance(body, str) and 500 < len(body) < 400000:
        parsed = _parse_ig_body(body)
    if parsed is not None:
        _trace_end(tr, parsed.get("status") != "removed",
                   None if parsed.get("status") != "removed" else "removed-post")
    else:
        _trace_end(tr, False, "no-content" if st == 200 else _trace_http_failure(st))
    if parsed is None:
        dom = _browser_dom(embed, timeout=25, validate=lambda b: _parse_ig_body(b) is not None)
        parsed = _parse_ig_body(dom) if dom else None
    if parsed is None:
        return False
    if parsed.get("status") == "removed":
        out["id"], out["source_method"], out["ok"] = code, "ig-embed(REMOVED)", False
        out["reason"] = "removed: instagram reports the post link is gone"
        return True
    out["author"]["handle"] = parsed["author"]
    out["text"] = parsed["text"]
    out["media"]["photos"] = parsed["photos"]
    out["media"]["videos"] = parsed["videos"]
    if parsed["comments"] is not None:
        out["metrics"]["comments"] = parsed["comments"]
    if parsed["created_at"]:
        out["created_at"] = parsed["created_at"]
    out["id"], out["source_method"], out["ok"] = code, "ig-embed-captioned", True
    return True


# ---------------- Threads ----------------
def detect_threads(url):
    p = _urlsplit(url)
    if (p.scheme or "").lower() not in ("http", "https"):
        return False
    if not _host_in((p.hostname or "").lower(), ("threads.net", "threads.com")):
        return False
    return bool(re.match(r"^/(?:@[\w.]+/)?post/[\w-]+", p.path))


def _threads_embed_content(body):
    """Extract post text and scontent images from a Threads embed page.
    Chrome regions (footer/nav/header/script/style) and boilerplate phrases are
    ignored, so a footer-only page yields (None, [])."""
    cleaned = re.sub(r"(?is)<(script|style|noscript|footer|nav|header)\b.*?</\1>", " ", body)
    raw = re.findall(r">([^<>]{25,600})<", cleaned)
    txts = []
    for t in raw:
        if re.search(r"[{};=]|function|window\.|requireLazy|\(\)", t):
            continue
        t = html.unescape(t).strip()
        low = t.lower()
        if re.search(r"privacy policy|terms of service|cookie policy|all rights reserved|"
                     r"©|log in to (?:view|continue)|sign up to (?:view|continue)", low):
            continue
        if t:
            txts.append(t)
    imgs = [i for i in re.findall(r'<img[^>]*src="([^"]+)"', cleaned)
            if "scontent" in i and "profile" not in i.lower()]
    text = _text_or_none(" ".join(txts)) if txts else None
    if text and _bad_text(text):
        text = None
    return text, imgs


def _threads_matching_embed(body, code):
    """Require a matching post permalink even for image-only pages.
    Decline ambiguous pages rather than combining multiple posts.
    """
    markup = re.sub(r"(?is)<(script|style|noscript|footer|nav|header)\b.*?</\1>", " ", body)
    codes = set()
    for link in re.findall(r"""(?i)\b(?:href|content)\s*=\s*["']([^"']+)["']""", markup):
        p = _urlsplit(html.unescape(link))
        if p.netloc and not _host_in((p.hostname or "").lower(), ("threads.com", "threads.net")):
            continue
        match = re.match(r"^/(?:@[\w.]+/)?post/([\w-]+)(?:/|$)", p.path)
        if match:
            codes.add(match.group(1))
    if codes != {code}:
        return None, []
    return _threads_embed_content(markup)


def get_threads(url, out):
    cm = re.search(r"/post/([\w-]+)", url)
    if not cm:
        return False
    code = cm.group(1)
    hm = re.search(r"threads\.(?:net|com)/@([\w.]+)/", url + "/")
    user = hm.group(1) if hm else None
    if not user:
        return False
    hostm = re.search(r"https?://(?:www\.)?(threads\.(?:net|com))", url)
    host = hostm.group(1) if hostm else "threads.net"
    # rung 1: embed page (INTERMITTENT: Meta serves a 266KB bot-wall variant
    # to some requests; retry twice, then fall through to Jina)
    tr = _trace_begin("threads-embed")
    last_st = 0
    for attempt in range(3):
        st, body = http(f"https://www.{host}/@{user}/post/{code}/embed")
        last_st = st
        if (isinstance(body, str) and st == 200 and body and len(body) < 100000
                and not _html_error(body) and not _threads_wall(body)):
            text, imgs = _threads_matching_embed(body, code)
            if imgs or text:
                out["author"]["handle"] = user
                out["text"] = text
                out["media"]["photos"] = imgs
                out["id"], out["source_method"], out["ok"] = code, "threads-embed", True
                _trace_end(tr, True)
                return True
    _trace_end(tr, False, "no-content" if last_st == 200 else _trace_http_failure(last_st))
    # rung 2: Jina on the post URL (gets caption text + metrics + images)
    # NOTE: r.jina.ai 403s browser User-Agents; needs curl's default UA
    tr = _trace_begin("jina")
    st, body = http("https://r.jina.ai/" + url, timeout=30,
                    headers={"User-Agent": "curl/8.5.0"})
    if st == 200 and body and "Markdown Content" in body and not _html_error(body[:6000]):
        m = re.search(r"\[[\dhm]+\]\(" + re.escape(url) + r"\)\n\n(.+?)\n\n\[?\[?!", body, re.S)
        if not m:
            m = re.search(r"\[[\dhm]+\]\(https://(?:www\.)?threads\.(?:net|com)/(?:@[\w.]+/)?post/"
                          + re.escape(code) + r"(?:[/?#][^)]*)?\)\n\n(.+?)\n\n\[?\[?!", body, re.S)
        if m:
            txt = m.group(1)
            cut = txt.find("[![")
            if cut >= 0:
                txt = txt[:cut]
            cap = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", txt)
            cap = re.sub(r"\s+", " ", cap).strip()
            if cap and not _bad_text(cap):
                out["author"]["handle"] = user
                out["text"] = cap
                # metrics block follows the /media link: likes\n\ncomments\n\n...\n\n
                i = body.find(url + "/media)")
                if i >= 0:
                    seg = body[i:i + 150]
                    nums = re.findall(r"(?:^|\n)([\d.,]+[KMkm]?)(?=\n|$)", seg)
                    if nums:
                        out["metrics"]["likes"] = to_int(nums[0])
                        if len(nums) > 1:
                            out["metrics"]["comments"] = to_int(nums[1])
                imgs = list(dict.fromkeys(re.findall(r"https://scontent[^\s\)\"]+", body)))[:5]
                out["media"]["photos"] = imgs
                v = re.search(r"# \[Thread ([\d.,KM]+[km]?) views\]", body)
                if v:
                    out["metrics"]["views"] = to_int(v.group(1))
                out["id"], out["source_method"], out["ok"] = code, "jina(threads)", True
                _trace_end(tr, True)
                return True
    _trace_end(tr, False, "no-content" if st == 200 else _trace_http_failure(st))
    # rung 3 (optional): render the embed page with a browser backend
    if BROWSER_MODE not in ("none", "legacy"):
        embed_url = f"https://www.{host}/@{user}/post/{code}/embed"

        def _threads_ok(b):
            if not isinstance(b, str) or not b or len(b) >= 2000000:
                return False
            if _html_error(b) or _threads_wall(b):
                return False
            t, im = _threads_matching_embed(b, code)
            return bool(im or t)

        dom = _browser_dom(embed_url, validate=_threads_ok)
        if dom:
            text, imgs = _threads_matching_embed(dom, code)
            if imgs or text:
                out["author"]["handle"] = user
                out["text"] = text
                out["media"]["photos"] = imgs
                out["id"], out["source_method"], out["ok"] = code, "threads-embed-browser", True
                return True
    return False


# ---------------- TikTok ----------------
def detect_tiktok(url):
    p = _urlsplit(url)
    if (p.scheme or "").lower() not in ("http", "https"):
        return False
    host = (p.hostname or "").lower()
    if host in ("vm.tiktok.com", "vt.tiktok.com"):
        return bool(re.match(r"^/[\w-]+", p.path))
    if not _host_in(host, ("tiktok.com",)):
        return False
    return bool(re.match(r"^/(?:@[\w.]+/video/\d+|t/[\w-]+)", p.path))


def get_tiktok(url, out):
    tr = _trace_begin("tikwm")
    st, body = http("https://tikwm.com/api/?url=" + urllib.parse.quote(url, safe=""))
    if st == 200 and body:
        try:
            d = json.loads(body)
        except Exception:
            d = None
        if isinstance(d, dict) and d.get("code") == 0:
            v = d.get("data")
            if isinstance(v, dict) and v:
                a = v.get("author") if isinstance(v.get("author"), dict) else {}
                photos = []
                for im in (v.get("images") or []):
                    if isinstance(im, str) and im:
                        photos.append(im)
                    elif isinstance(im, dict) and im.get("url"):
                        photos.append(im["url"])
                videos = []
                play = v.get("play")
                if isinstance(play, str) and play:
                    videos.append("https://www.tikwm.com" + play if play.startswith("/") else play)
                api_id = v.get("id")
                vm = re.search(r"/video/(\d+)", url)
                vid = (str(api_id) if api_id not in (None, "") else
                       (vm.group(1) if vm else url.rstrip("/").split("/")[-1].split("?")[0]))
                cand = {
                    "id": vid,
                    "author": {"handle": _text_or_none(a.get("unique_id")),
                               "name": _text_or_none(a.get("nickname")),
                               "followers": to_int(a.get("follower_count"))},
                    "text": _text_or_none(v.get("title")),
                    "created_at": to_iso_utc(v.get("create_time")),
                    "metrics": {"likes": to_int(v.get("digg_count")),
                                "comments": to_int(v.get("comment_count")),
                                "shares": to_int(v.get("share_count")),
                                "views": to_int(v.get("play_count"))},
                    "media": {"photos": photos, "videos": videos},
                    "source_method": "tikwm", "ok": True,
                }
                if _has_content(cand):
                    _commit(out, cand)
                    _trace_end(tr, True)
                    return True
    _trace_end(tr, False, "no-content" if st == 200 else _trace_http_failure(st))
    # rung 2: jina (needs curl default UA; browser UAs get 403 challenge)
    tr = _trace_begin("jina")
    st, body = http("https://r.jina.ai/" + url, timeout=30,
                    headers={"User-Agent": "curl/8.5.0"})
    if st == 200 and body and not _html_error(body[:6000]):
        cap = re.search(r"\n\n([^\n]{5,300})\n\n[^\n]+\n\n[\d.,]+[KM]?\n\n·", body)
        if cap:
            txt = cap.group(1).strip()
            if txt and not _bad_text(txt):
                vm = re.search(r"/video/(\d+)", url)
                if vm and not out.get("id"):
                    out["id"] = vm.group(1)
                out["text"] = txt
                out["source_method"], out["ok"] = "jina", True
                _trace_end(tr, True)
                return True
    _trace_end(tr, False, "no-content" if st == 200 else _trace_http_failure(st))
    return False


# ---------------- Bluesky ----------------
def detect_bsky(url):
    p = _urlsplit(url)
    if (p.scheme or "").lower() not in ("http", "https"):
        return False
    if not _host_in((p.hostname or "").lower(), ("bsky.app",)):
        return False
    return bool(re.match(r"^/profile/[\w.-]+/post/\w+", p.path))


@_traced("bsky-api")
def get_bsky(url, out):
    m = re.search(r"/profile/([\w.-]+)/post/(\w+)", url)
    if not m:
        return False
    handle, rkey = m.group(1), m.group(2)
    st, body = http(f"https://public.api.bsky.app/xrpc/com.atproto.identity.resolveHandle?handle={handle}")
    did = None
    if st == 200 and body:
        try:
            d0 = json.loads(body)
            if isinstance(d0, dict) and not d0.get("error"):
                did = d0.get("did")
        except Exception:
            pass
    uri = f"at://{did or handle}/app.bsky.feed.post/{rkey}"
    st, body = http("https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread?uri=" + urllib.parse.quote(uri, safe=""))
    if st != 200 or not body:
        return False
    try:
        d = json.loads(body)
    except Exception:
        return False
    if not isinstance(d, dict) or d.get("error"):
        return False
    thread = d.get("thread") if isinstance(d.get("thread"), dict) else {}
    t = thread.get("post") if isinstance(thread.get("post"), dict) else {}
    if not t:
        return False
    rec = t.get("record") if isinstance(t.get("record"), dict) else {}
    a = t.get("author") if isinstance(t.get("author"), dict) else {}
    emb = t.get("embed") if isinstance(t.get("embed"), dict) else {}
    emb_rec = emb.get("record") if isinstance(emb.get("record"), dict) else {}
    rec_embed = emb_rec.get("embed") if isinstance(emb_rec.get("embed"), dict) else {}
    imgs = emb.get("images") or rec_embed.get("images") or []
    photos = []
    for im in imgs:
        if not isinstance(im, dict):
            continue
        full = im.get("fullsize") or im.get("thumb") or ""
        if full:
            photos.append(full)
    cand = {
        "id": rkey,
        "author": {"handle": _text_or_none(a.get("handle")),
                   "name": _text_or_none(a.get("displayName")),
                   "followers": to_int(a.get("followersCount"))},
        "text": _text_or_none(rec.get("text")),
        "created_at": to_iso_utc(rec.get("createdAt")),
        "metrics": {"likes": to_int(t.get("likeCount")),
                    "comments": to_int(t.get("replyCount")),
                    "shares": to_int(t.get("repostCount")),
                    "views": None},
        "media": {"photos": photos, "videos": []},
        "source_method": "bluesky-public-api", "ok": True,
    }
    if not _has_content(cand):
        return False
    _commit(out, cand)
    return True


# ---------------- Reddit ----------------
def detect_reddit(url):
    p = _urlsplit(url)
    if (p.scheme or "").lower() not in ("http", "https"):
        return False
    if not _host_in((p.hostname or "").lower(), ("reddit.com",)):
        return False
    return bool(re.match(r"^/r/\w+/comments/\w+", p.path))


def _reddit_blocked(body):
    low = body[:6000].lower()
    return any(p in low for p in (
        "whoa there, pardner", "too many requests", "rate limit",
        "you have been blocked", "your request has been blocked",
        "blocked by reddit", "this page has been blocked", "access denied",
    ))


def _parse_reddit_html(body):
    if not isinstance(body, str) or not body.strip():
        return None
    tm = re.search(r'<a class="title[^"]*"[^>]*>([^<]+)</a>', body)
    title = html.unescape(tm.group(1)).strip() if tm else None
    title = _text_or_none(title)
    am = re.search(r'data-author="([^"]+)"', body)
    author = _text_or_none(am.group(1)) if am else None
    sm = re.search(r'class="score[^"]*"[^>]*>([\d.,]+[kKmMbB]?)', body)
    cm = re.search(r'class="commentcount"[^>]*>([\d.,]+[kKmMbB]?)', body)
    bod = re.search(r'<div class="md">(.*?)</div>\s*<div class="entry', body, re.S)
    body_text = None
    if bod:
        raw = re.sub(r"<[^>]+>", " ", bod.group(1))
        body_text = html.unescape(re.sub(r"\s+", " ", raw)).strip() or None
    text = _text_or_none(body_text) or title
    ts = re.search(r'<time[^>]*datetime="([^"]+)"', body) or re.search(r'data-timestamp="(\d+)"', body)
    created_at = to_iso_utc(ts.group(1)) if ts else None
    return {
        "title": title, "text": text, "author": author,
        "likes": to_int(sm.group(1)) if sm else None,
        "comments": to_int(cm.group(1)) if cm else None,
        "created_at": created_at,
    }


def get_reddit(url, out):
    pm = re.search(r"/comments/(\w+)", url)
    if not pm:
        return False
    pid = pm.group(1)
    # rung 1: arctic-shift (verified Aug 2026)
    tr = _trace_begin("arctic-shift")
    st, body = http(f"https://arctic-shift.photon-reddit.com/api/posts/ids?ids={pid}")
    if st == 200 and body:
        try:
            d = json.loads(body)
        except Exception:
            d = None
        if isinstance(d, dict):
            arr = d.get("data") or []
            if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                p = arr[0]
                api_id = str(p.get("id") or "").strip()
                if not api_id or not pid or api_id.lower() != pid.lower():
                    p = {}  # missing or unrelated id: reject this rung
                title = _text_or_none(p.get("title"))
                selftext = _text_or_none(p.get("selftext"))
                text = selftext or title
                photos = []
                link = p.get("url_overridden_by_dest")
                if isinstance(link, str) and link.lower().endswith((".jpg", ".png", ".gif", ".jpeg", ".webp")):
                    photos.append(link)
                cand = {
                    "id": pid,
                    "author": {"handle": _text_or_none(p.get("author")),
                               "name": None, "followers": None},
                    "text": text,
                    "created_at": to_iso_utc(p.get("created_utc")),
                    "metrics": {"likes": to_int(p.get("score")),
                                "comments": to_int(p.get("num_comments")),
                                "shares": None, "views": None},
                    "media": {"photos": photos, "videos": []},
                    "source_method": "arctic-shift", "ok": True,
                }
                if _has_content(cand):
                    _commit(out, cand)
                    _trace_end(tr, True)
                    return True
    _trace_end(tr, False, "no-content" if st == 200 else _trace_http_failure(st))
    # rung 2: old.reddit html
    base = url.split("?")[0]
    old_url = re.sub(r"^https?://(?:www\.|new\.)?reddit\.com", "https://old.reddit.com", base)
    tr = _trace_begin("old.reddit-html")
    st, body = http(old_url + "?sort=top&limit=500")
    if st == 200 and body and not _html_error(body) and not _reddit_blocked(body):
        parsed = _parse_reddit_html(body)
        if parsed and (parsed["title"] or parsed["text"]):
            out["author"] = {"handle": parsed["author"], "name": None, "followers": None}
            out["text"] = parsed["text"]
            out["created_at"] = parsed["created_at"]
            out["metrics"] = {"likes": parsed["likes"], "comments": parsed["comments"],
                              "shares": None, "views": None}
            out["id"], out["source_method"], out["ok"] = pid, "old.reddit-html", True
            _trace_end(tr, True)
            return True
    _trace_end(tr, False, "no-content" if st == 200 else _trace_http_failure(st))
    # rung 3: wayback (same parser as old.reddit)
    tr = _trace_begin("wayback")
    st, body = http("https://web.archive.org/web/2026/" + re.sub(r"^http://", "https://", url), timeout=30)
    if st == 200 and body and not _html_error(body) and not _reddit_blocked(body):
        parsed = _parse_reddit_html(body)
        if parsed and (parsed["title"] or parsed["text"]):
            out["author"] = {"handle": parsed["author"], "name": None, "followers": None}
            out["text"] = parsed["text"]
            out["created_at"] = parsed["created_at"]
            out["metrics"] = {"likes": parsed["likes"], "comments": parsed["comments"],
                              "shares": None, "views": None}
            out["id"], out["source_method"], out["ok"] = pid, "wayback", True
            _trace_end(tr, True)
            return True
    _trace_end(tr, False, "no-content" if st == 200 else _trace_http_failure(st))
    return False


# ---------------- YouTube ----------------
def detect_yt(url):
    p = _urlsplit(url)
    if (p.scheme or "").lower() not in ("http", "https"):
        return False
    host = (p.hostname or "").lower()
    if host in ("youtu.be", "www.youtu.be"):
        return bool(re.match(r"^/[\w-]{11}(?:/|$)", p.path))
    if not _host_in(host, ("youtube.com",)):
        return False
    if p.path == "/watch":
        return bool(re.search(r"^(?:.*&)?v=[\w-]{11}", p.query))
    return bool(re.match(r"^/shorts/[\w-]{11}", p.path))


@_traced("youtube-watch-html")
def get_youtube(url, out):
    vm = re.search(r"(?:v=|shorts/|youtu\.be/)([\w-]{11})", url)
    if not vm:
        return False
    vid = vm.group(1)
    st, body = http(f"https://www.youtube.com/watch?v={vid}")
    if st != 200 or not body:
        return False
    lowhead = body[:6000].lower()
    if any(p in lowhead for p in (
            "before you continue", "consent.youtube.com", "rate limit exceeded",
            "checking your browser", "enable javascript", "just a moment",
            "attention required")):
        return False
    vidm = re.search(r'"videoId"\s*:\s*"([\w-]{11})"', body)
    if vidm and vidm.group(1) != vid:
        return False
    tm = re.search(r"<title>([^<]+)</title>", body, re.I)
    title = None
    if tm:
        title = html.unescape(tm.group(1)).strip()
        title = _text_or_none(title)
    ps = re.search(r'"playabilityStatus"\s*:\s*\{.{0,500}?"status"\s*:\s*"([^"]+)"', body, re.S)
    if ps and ps.group(1).upper() in {
            "ERROR", "UNPLAYABLE", "LOGIN_REQUIRED", "AGE_CHECK_REQUIRED",
            "CONTENT_CHECK_REQUIRED", "AGE_VERIFICATION_REQUIRED"}:
        return False
    dm = re.search(r'"shortDescription":"((?:[^"\\]|\\.)*)"', body)
    desc = _text_or_none(_json_unquote(dm.group(1))) if dm else None
    published = re.search(r'"publishDate":"([^"]+)"', body)
    owner = re.search(r'"ownerChannelName":"((?:[^"\\]|\\.)*)"', body)
    if not (ps or desc or published or owner):
        return False
    if not title and not desc:
        return False
    text = desc if desc is not None else title
    am = re.search(r'"ownerChannelName":"((?:[^"\\]|\\.)*)"', body)
    author_name = _text_or_none(_json_unquote(am.group(1))) if am else None
    date_m = re.search(r'"publishDate":"([^"]+)"', body)
    views_m = re.search(r'"viewCount":"(\d+)"', body)
    likes_m = re.search(r'"label":"([\d.,]+[KkMmBb]?) likes?"', body)
    out["author"]["name"] = author_name
    out["text"] = text
    out["created_at"] = to_iso_utc(date_m.group(1)) if date_m else None
    out["metrics"] = {"likes": to_int(likes_m.group(1)) if likes_m else None,
                      "comments": None, "shares": None,
                      "views": to_int(views_m.group(1)) if views_m else None}
    out["media"]["videos"] = [url]
    out["id"], out["source_method"], out["ok"] = vid, "youtube-watch-html", True
    return True


# ---------------- dispatch ----------------
PLATFORMS = [
    ("x", detect_x, get_x), ("instagram", detect_instagram, get_instagram),
    ("threads", detect_threads, get_threads), ("tiktok", detect_tiktok, get_tiktok),
    ("bluesky", detect_bsky, get_bsky), ("reddit", detect_reddit, get_reddit),
    ("youtube", detect_yt, get_youtube),
]

_REDDIT_SHARE_RE = re.compile(r"https?://(?:www\.)?(?:reddit\.com/r/[\w-]+/s/[\w-]+|redd\.it/[\w-]+)", re.I)
_TIKTOK_SHARE_RE = re.compile(r"https?://(?:(?:vm|vt)\.tiktok\.com|(?:www\.)?tiktok\.com/t)/[\w-]+", re.I)


def _is_short_link(url, family):
    if family == "reddit":
        return bool(_REDDIT_SHARE_RE.match(url))
    return bool(_TIKTOK_SHARE_RE.match(url))


def _valid_hop(url, family):
    try:
        p = urllib.parse.urlsplit(url)
    except Exception:
        return False
    if p.scheme.lower() != "https":
        return False
    host = (p.hostname or "").lower()
    if family == "reddit":
        return host in ("reddit.com", "redd.it") or host.endswith(".reddit.com") or host.endswith(".redd.it")
    if family == "tiktok":
        return host == "tiktok.com" or host.endswith(".tiktok.com")
    return False


def resolve_share_url(url):
    """Resolve short share links (Reddit app links, TikTok short links
    vm.tiktok.com/<code>, vt.tiktok.com/<code>, tiktok.com/t/<code>) with a
    bounded no-follow redirect chase. Each hop must stay https on the expected
    domain family. Returns the original url when unresolved."""
    if _REDDIT_SHARE_RE.match(url):
        family = "reddit"
    elif _TIKTOK_SHARE_RE.match(url):
        family = "tiktok"
    else:
        return url
    if not _valid_hop(url, family):
        return url
    current = url
    for _ in range(5):
        st, _, headers = http_headers(current)
        loc = (headers or {}).get("location") or ""
        if st not in (301, 302, 303, 307, 308) or not loc:
            return url
        target = urllib.parse.urljoin(current, loc)
        if not _valid_hop(target, family):
            return url
        current = target
        if not _is_short_link(current, family):
            p = urllib.parse.urlsplit(current)
            return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    return url


def extract(url):
    url = resolve_share_url(url)
    for name, det, getter in PLATFORMS:
        if det(url):
            out = blank(name, url)
            global _TRACE_LABEL
            _TRACE_LABEL = PLATFORM_LABELS.get(name, name)
            try:
                getter(url, out)
            except Exception as e:
                out["ok"] = False
                out["source_method"] = f"error: {e!r}"
                return out
            if (out.get("ok") and not _has_content(out)
                    and out.get("source_method") != "ig-embed(REMOVED)"):
                out["ok"] = False
            return out
    out = blank("unknown", url)
    out["source_method"] = "no platform matched"
    return out


# ---------------- terminal presentation, trace rendering, CLI ----------------
PLATFORM_LABELS = {
    "x": "X / Twitter", "instagram": "Instagram", "threads": "Threads", "tiktok": "TikTok",
    "bluesky": "Bluesky", "reddit": "Reddit", "youtube": "YouTube", "unknown": "Unknown",
}
CATEGORY_LABELS = {
    "transport": "network error", "empty": "empty response", "rejected": "no content",
    "malformed-json": "bad JSON", "unrecognized": "unexpected shape", "no-content": "no content",
    "unusable-page": "unusable page", "removed-post": "post removed", "no-output": "no output",
    "failed": "failed",
}


class _Palette:
    def __init__(self, enabled):
        if enabled:
            self.cyan = "\x1b[38;2;128;186;255m"
            self.mint = "\x1b[38;2;96;237;205m"
            self.dim = "\x1b[38;2;138;188;228m"
            self.red = "\x1b[38;2;255;107;129m"
            self.bold = "\x1b[1m"
            self.reset = "\x1b[0m"
        else:
            self.cyan = self.mint = self.dim = self.red = self.bold = self.reset = ""


_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _sanitize_text(value):
    """Untrusted text -> safe single terminal string (no C0/C1 controls except newline)."""
    if not isinstance(value, str):
        return ""
    s = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return _CTRL_RE.sub("", s)


def _char_width(ch):
    if unicodedata.combining(ch):
        return 0
    if unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _text_width(s):
    return sum(_char_width(c) for c in s)


def _truncate_width(s, width):
    if width <= 0:
        return ""
    if _text_width(s) <= width:
        return s
    width -= 1  # Reserve one column for the ellipsis.
    acc = 0
    out = []
    for ch in s:
        cw = _char_width(ch)
        if acc + cw > width:
            return "".join(out).rstrip() + "…"
        out.append(ch)
        acc += cw
    return s


def _wrap_text(text, width):
    """Wrap to a display width; wide characters count as two columns."""
    width = max(8, width)
    lines = []
    for para in text.split("\n"):
        if not para.strip():
            lines.append("")
            continue
        cur = ""
        for token in re.findall(r"\S+\s*|\s+", para):
            body = token.rstrip()
            tw = _text_width(body)
            if _text_width(cur) + tw > width and cur:
                lines.append(cur.rstrip())
                cur = ""
            token = token.lstrip() if not cur else token
            while _text_width(token.rstrip()) > width:
                acc = 0
                cut = 0
                for i, ch in enumerate(token):
                    cw = _char_width(ch)
                    if acc + cw > width:
                        break
                    acc += cw
                    cut = i + 1
                cut = max(1, cut)
                lines.append(token[:cut].rstrip())
                token = token[cut:]
            cur += token
        lines.append(cur.rstrip())
    return lines


def _fmt_count(n):
    if n is None or isinstance(n, bool):
        return None
    if n < 1000:
        return str(n)
    for limit, suffix in ((1_000_000, "K"), (1_000_000_000, "M"), (1_000_000_000_000, "B")):
        if n < limit:
            v = n / (limit // 1000)
            txt = f"{v:.1f}".rstrip("0").rstrip(".")
            return txt + suffix
    return str(n)


def _plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def render_card(result, elapsed_ms=None, width=80, color=False, max_text_lines=8):
    """Render one result as a compact terminal card. Never mutates result."""
    p = _Palette(color)
    w = max(24, min(int(width), 76))
    platform = PLATFORM_LABELS.get(result.get("platform"), "Unknown")
    ok = bool(result.get("ok"))
    lines = []

    def detail(value):
        for row in _wrap_text(value, w - 2):
            lines.append("  " + p.dim + row + p.reset)

    if ok:
        lines.append(p.mint + "✓ " + p.reset + p.bold + p.cyan + platform + p.reset)
    else:
        lines.append(p.red + "✗ " + p.reset + p.bold + p.cyan + platform + p.reset)
    author = result.get("author") or {}
    handle = _sanitize_text(author.get("handle") or "").strip()
    name = _sanitize_text(author.get("name") or "").strip()
    followers = author.get("followers")
    if not ok:
        reason = _sanitize_text(result.get("reason") or "").strip() or "no source returned usable content"
        foot = "Extraction failed"
        if elapsed_ms is not None:
            foot += f" · {elapsed_ms / 1000:.2f}s"
        detail(foot)
        lines.append("")
        for ln in _wrap_text("reason: " + reason, w - 2)[:4]:
            lines.append("  " + ln)
        if result.get("source_method") and result.get("source_method") != "no platform matched":
            detail("last source: " + _sanitize_text(str(result["source_method"]))[:60])
        detail("run again with --trace to see every attempt")
        return "\n".join(lines)

    bits = []
    if handle:
        bits.append("@" + handle)
    elif name:
        bits.append(name)
    if followers is not None:
        bits.append(_fmt_count(followers) + " followers")
    if bits:
        detail("  ·  ".join(bits))

    text = _sanitize_text(result.get("text") or "")
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if text:
        lines.append("")
        wrapped = _wrap_text(text, w - 2)
        shown = wrapped[:max_text_lines]
        for ln in shown:
            lines.append("  " + ln)
        hidden = len(text.replace("\n", " ").rstrip()) - sum(len(x.strip()) for x in shown)
        if len(wrapped) > max_text_lines and hidden > 0:
            lines.append("  " + p.dim + _truncate_width(f"… {hidden} more characters (use --json for full text)", w - 2) + p.reset)

    metrics = result.get("metrics") or {}
    parts = []
    if metrics.get("likes") is not None:
        parts.append("♥ " + _fmt_count(metrics["likes"]))
    if metrics.get("comments") is not None:
        parts.append("Replies " + _fmt_count(metrics["comments"]))
    if metrics.get("shares") is not None:
        parts.append("Reposts " + _fmt_count(metrics["shares"]))
    if metrics.get("views") is not None:
        parts.append("Views " + _fmt_count(metrics["views"]))
    media = result.get("media") or {}
    photos = media.get("photos") or []
    videos = media.get("videos") or []
    media_parts = []
    if photos:
        media_parts.append(_plural(len(photos), "photo"))
    if videos:
        media_parts.append(_plural(len(videos), "video"))
    if parts or media_parts:
        lines.append("")
    def _pack(parts_, sep):
        rows, cur = [], ""
        for part in parts_:
            cand = part if not cur else cur + sep + part
            if _text_width(cand) > w - 2 and cur:
                rows.append(cur)
                cur = part
            else:
                cur = cand
        if cur:
            rows.append(cur)
        return rows

    for row in _pack(parts, "   "):
        lines.append("  " + p.mint + row + p.reset)
    for row in _pack(media_parts, " · "):
        lines.append("  " + p.dim + row + p.reset)

    source = _sanitize_text(str(result.get("source_method") or "")).strip()
    footer = []
    if source:
        footer.append(source)
    if elapsed_ms is not None:
        footer.append(f"{elapsed_ms / 1000:.2f}s")
    if footer:
        lines.append("")
        detail("  ·  ".join(footer))
    return "\n".join(lines)


def _category_label(cat):
    if isinstance(cat, str) and cat.startswith("http-"):
        return "http " + cat[5:]
    return CATEGORY_LABELS.get(cat, cat or "failed")


def _fmt_trace_record(label, rec, color=False):
    p = _Palette(color)
    status = p.mint + "Success" + p.reset if rec["ok"] else p.red + "Failed" + p.reset
    cat = "" if rec["ok"] else "  " + p.dim + _category_label(rec["category"]) + p.reset
    return f"  {p.dim}·{p.reset} {rec['name']}  {status}{cat}  {rec['ms'] / 1000:.2f}s"


def render_trace(label, attempts, elapsed_ms, color=False, unicode_ok=True):
    """Render the final per-platform trace tree (for stderr)."""
    p = _Palette(color)
    out = ["", "  " + p.bold + p.cyan + label + p.reset]
    if not attempts:
        out.append("  " + p.dim + "no attempt recorded" + p.reset)
    branch = ("├─", "└─") if unicode_ok else ("|-", "`-")
    width = max(len(a["name"]) for a in attempts) if attempts else 0
    for i, a in enumerate(attempts):
        arm = branch[1] if i == len(attempts) - 1 else branch[0]
        status = "Success" if a["ok"] else "Failed"
        scol = p.mint if a["ok"] else p.red
        cat = "" if a["ok"] else " " + p.dim + "(" + _category_label(a["category"]) + ")" + p.reset
        out.append(f"  {p.dim}{arm}{p.reset} {a['name']:<{width}}  {scol}{status:<7}{p.reset}{cat}  {a['ms'] / 1000:.2f}s")
    out.append("")
    tail = f"Extracted in {elapsed_ms / 1000:.2f}s" if any(a["ok"] for a in attempts) else f"No source succeeded in {elapsed_ms / 1000:.2f}s"
    out.append("  " + p.dim + tail + p.reset)
    out.append("")
    return "\n".join(out)


def _usage_short():
    return ("extract.py: read public social posts as structured JSON\n"
            "\n"
            "usage: python3 extract.py URL [URL ...] [options]\n"
            "\n"
            "examples:\n"
            "  python3 extract.py https://x.com/user/status/1234567890\n"
            "  python3 extract.py URL --card          human-readable card\n"
            "  python3 extract.py URL --trace --card  show each fallback attempt\n"
            "  python3 extract.py URL --pretty        indented JSON\n"
            "\n"
            "Run python3 extract.py --help for all options.\n")


_EPILOG = """examples:
  python3 extract.py https://x.com/trending_repos/status/2137156988572197079
  python3 extract.py URL --card
  python3 extract.py URL --trace --card
  python3 extract.py URL1 URL2 --pretty

exit codes:
  0  every URL extracted successfully
  1  at least one URL failed to extract (JSON result still printed, ok:false)
  2  usage error (bad option, missing URL)
"""


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, f"extract.py: error: {message}\n")


def _build_parser():
    p = _ArgumentParser(
        prog="extract.py",
        description="Read public social posts from seven platforms as structured JSON. "
                    "One Python file, no API keys, standard library only.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    p.add_argument("urls", nargs="*", metavar="URL",
                   help="public post URL(s): x.com, instagram.com, threads.net/com, tiktok.com, "
                        "bsky.app, reddit.com, youtube.com")
    fmt = p.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true",
                     help="machine-readable JSON output (this is the default)")
    fmt.add_argument("--card", action="store_true",
                     help="human-readable terminal card instead of JSON")
    p.add_argument("--pretty", "--p", dest="pretty", action="store_true",
                   help="indent JSON output")
    p.add_argument("--trace", action="store_true",
                   help="print each extraction attempt and its timing to stderr")
    p.add_argument("--browser", choices=list(BROWSER_MODES), default="legacy", type=str.lower,
                   metavar="{" + ",".join(BROWSER_MODES) + "}",
                   help="browser backend for rendering rungs: legacy (default, Instagram only, "
                        "sandboxed Chromium), auto (isolated Blood container, then Chromium), "
                        "blood, chromium, none")
    p.add_argument("--no-color", action="store_true",
                   help="disable ANSI colors (NO_COLOR is also respected)")
    return p


def _parse_args(argv):
    return _build_parser().parse_args(argv)


def _parse_cli(argv):
    """Compatibility shim: returns (urls, pretty, browser_mode)."""
    ns = _parse_args(argv)
    return list(ns.urls), bool(ns.pretty), ns.browser


def _live_trace_sink(use_color):
    def sink(label, rec):
        try:
            sys.stderr.write(_fmt_trace_record(label, rec, use_color) + "\n")
            sys.stderr.flush()
        except Exception:
            pass
    return sink


def _emit(text):
    """Write a block to stdout; on a closed pipe abandon output quietly."""
    try:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()
        return True
    except BrokenPipeError:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
        except Exception:
            pass
        return False


def main(argv=None):
    """CLI entry point. Returns the process exit code."""
    global BROWSER_MODE, _TRACE, _TRACE_SINK
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        sys.stderr.write(_usage_short())
        return 2
    ns = _parse_args(argv)
    if not ns.urls:
        sys.stderr.write(_usage_short())
        return 2
    BROWSER_MODE = ns.browser
    color_env_ok = (not ns.no_color and os.environ.get("NO_COLOR", "") == ""
                    and os.environ.get("TERM", "") != "dumb")
    out_color = color_env_ok and bool(getattr(sys.stdout, "isatty", lambda: False)())
    err_color = color_env_ok and bool(getattr(sys.stderr, "isatty", lambda: False)())
    try:
        err_unicode = "utf" in (getattr(sys.stderr, "encoding", "") or "").lower()
    except Exception:
        err_unicode = False
    any_failed = False
    for i, u in enumerate(ns.urls):
        attempts = [] if ns.trace else None
        _TRACE = attempts
        _TRACE_SINK = _live_trace_sink(err_color) if ns.trace else None
        t0 = time.perf_counter()
        try:
            result = extract(u)
        finally:
            elapsed_ms = (time.perf_counter() - t0) * 1000
            _TRACE = None
            _TRACE_SINK = None
        if ns.trace:
            label = PLATFORM_LABELS.get(result.get("platform"), "Unknown")
            try:
                sys.stderr.write(render_trace(label, attempts or [], elapsed_ms, err_color, err_unicode) + "\n")
            except Exception:
                pass
        if ns.card:
            width = shutil.get_terminal_size((80, 24)).columns
            block = render_card(result, elapsed_ms, width=width, color=out_color)
        else:
            block = json.dumps(result, indent=2 if ns.pretty else None, ensure_ascii=False)
        if i and ns.card:
            block = "\n" + block
        if not _emit(block):
            return 0
        if not result.get("ok"):
            any_failed = True
    return 1 if any_failed else 0


if __name__ == "__main__":
    sys.exit(main())
