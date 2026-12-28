#!/usr/bin/env python3
"""webread: unified web extraction router for Hermes.

Usage: webread URL [URL...] [--json] [--max-chars N] [--mode auto|crawl4ai|blood|chromium]
               [--no-cache] [--ttl SEC]

Backend order (auto):
  domain rule: threads.net/threads.com/instagram.com -> blood first
  default: crawl4ai (localhost:3003) -> isolated blood-browser container -> sandboxed Chromium
Every backend response is validated (length, wall/error markers) and cached for a short TTL.
Blood Browser runs only in the pinned hardened Docker image. The host blood-browser CLI is
never launched and nothing is installed or downloaded.
"""
import argparse, glob, hashlib, html as htmllib, ipaddress, json, os, re, select, shutil, signal, subprocess, sys, tempfile, time, urllib.parse, urllib.request

CRAWL = os.environ.get("WEBREAD_CRAWL4AI", "http://127.0.0.1:3003/v1/scrape")
CACHE_DIR = os.path.expanduser(os.environ.get("WEBREAD_CACHE", "~/.cache/webread"))
CACHE_TTL = 900
MAX_BYTES = 2_000_000
BLOOD_IMAGE = ("ghcr.io/context-dot-dev/blood-browser@sha256:"
               "b2609117db52e51d5149769e731c3937977ecd3459712d0cb231cca81b8806c2")
MIN_ENV_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
BLOOD_FIRST_HOSTS = ("threads.net", "threads.com", "instagram.com")
WALL_MARKERS = ("403 forbidden", "404 not found", "just a moment", "enable javascript and cookies",
                "before you continue", "access denied", "attention required", "log in to continue")

def _find_chrome():
    """Local Chromium binary: CHROME_BIN, Playwright cache, or PATH names."""
    env = os.environ.get("CHROME_BIN", "")
    if env and os.path.isfile(env) and os.access(env, os.X_OK):
        return env
    for pat in ("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome",):
        hits = sorted(glob.glob(os.path.expanduser(pat)), reverse=True)
        if hits:
            return hits[0]
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        w = shutil.which(name)
        if w:
            return w
    return ""


def canonical_url(url):
    p = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.lower().startswith(("utm_", "fbclid", "gclid"))]
    q.sort()
    return urllib.parse.urlunsplit((p.scheme.lower() or "https", p.netloc.lower(), p.path or "/", urllib.parse.urlencode(q), ""))


def _is_private_host(host):
    """True for anything that is not a plain public dotted hostname or public IP."""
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


def _browser_url_ok(url):
    p = urllib.parse.urlsplit(url)
    if (p.scheme or "").lower() != "https":
        return False
    if "@" in (p.netloc or "") or "\\" in (p.netloc or "") or p.username or p.password:
        return False
    host = (p.hostname or "").lower()
    return bool(host) and not _is_private_host(host)


def _min_env(home):
    return {"PATH": MIN_ENV_PATH, "HOME": home, "LANG": "C.UTF-8"}


def _run_bounded(cmd, timeout, max_bytes, env=None):
    """Run cmd in its own process group with a hard wall time and a streaming
    stdout cap. Every stop path kills the group and reaps the child."""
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


def _blood_isolated_ready():
    """True only when Docker and the pinned Blood image exist locally. Never pulls."""
    docker = shutil.which("docker")
    if not docker:
        return False
    with tempfile.TemporaryDirectory(prefix="webread-dock-") as home:
        rc, _ = _run_bounded([docker, "image", "inspect", BLOOD_IMAGE, "--format", "{{.Id}}"],
                             8, 4096, env=_min_env(home))
    return rc == 0


def looks_like_content(text):
    if not text or len(text.strip()) < 200:
        return False
    head = text[:4000].lower()
    return not any(m in head for m in WALL_MARKERS)


def _clean_markdown(body):
    m = re.search(r"Markdown Content:\s*\n(.*)", body, re.S)
    return (m.group(1) if m else body).strip()


def from_crawl4ai(url, timeout=40):
    if not _browser_url_ok(url):
        return "", "crawl4ai: url not allowed"
    data = json.dumps({"url": url, "formats": ["markdown"]}).encode()
    req = urllib.request.Request(CRAWL, data=data, headers={"Content-Type": "application/json"})
    deadline = time.monotonic() + timeout
    buf = b""
    try:
        with urllib.request.urlopen(req, timeout=min(timeout, 15)) as r:
            while True:
                if time.monotonic() > deadline:
                    return "", "crawl4ai: deadline"
                piece = r.read(65536)
                if not piece:
                    break
                buf += piece
                if len(buf) > MAX_BYTES:
                    return "", "crawl4ai: oversized"
        body = json.loads(buf.decode("utf-8", "replace"))
    except Exception as e:
        return "", f"crawl4ai: {type(e).__name__}"
    if not isinstance(body, dict) or not isinstance(body.get("data"), dict):
        return "", "crawl4ai: invalid response"
    d = body["data"]
    md = d.get("markdown")
    if isinstance(md, dict):
        md = md.get("raw_markdown") or md.get("markdown") or ""
    text = _clean_markdown(md if isinstance(md, str) else "")
    if not looks_like_content(text):
        return "", "crawl4ai: empty or walled"
    return text, ""


def from_blood(url, timeout=30):
    """Render markdown through the pinned hardened Blood container only."""
    if not _browser_url_ok(url):
        return "", "blood: url not allowed"
    docker = shutil.which("docker")
    if not docker or not _blood_isolated_ready():
        return "", "blood: isolation unavailable"
    name = "webread-blood-" + os.urandom(12).hex()
    with tempfile.TemporaryDirectory(prefix="webread-dock-") as home:
        env = _min_env(home)
        cmd = [docker, "run", "--rm", "--init", "--name", name, "--pull", "never",
               "--user", "65534:65534", "--read-only",
               "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges:true", "--pids-limit", "256",
               "--memory", "2g", "--cpus", "2",
               BLOOD_IMAGE, "markdown", "--main-only", url]
        rc, out = _run_bounded(cmd, timeout + 15, MAX_BYTES, env=env)
        if rc != 0 or not out:
            _run_bounded([docker, "rm", "-f", name], 10, 4096, env=env)
            return "", "blood: container failed"
    text = out.decode("utf-8", "replace").strip()
    if not looks_like_content(text):
        return "", "blood: empty or walled"
    return text, ""


def _html_to_text(body):
    body = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", body)
    body = re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", body)
    body = re.sub(r"(?s)<[^>]+>", " ", body)
    return re.sub(r"[ \t]+", " ", htmllib.unescape(body)).strip()


def from_chromium(url, timeout=30):
    if not _browser_url_ok(url):
        return "", "chromium: url not allowed"
    binp = _find_chrome()
    if not binp:
        return "", "chromium: not found"
    with tempfile.TemporaryDirectory(prefix="webread-chrome-") as prof:
        cmd = [binp, "--headless=new", "--disable-gpu", f"--user-data-dir={prof}", "--dump-dom", url]
        rc, out = _run_bounded(cmd, timeout, MAX_BYTES, env=_min_env(prof))
    text = _html_to_text(out.decode("utf-8", "replace")) if out else ""
    if rc != 0 or not looks_like_content(text):
        return "", f"chromium: rc={rc} or sandbox/wall"
    return text, ""


BACKENDS = {"crawl4ai": from_crawl4ai, "blood": from_blood, "chromium": from_chromium}


def cache_path(url):
    return os.path.join(CACHE_DIR, hashlib.sha1(url.encode()).hexdigest() + ".json")


def read_cache(url, ttl):
    try:
        with open(cache_path(url)) as f:
            d = json.load(f)
        if time.time() - d.get("ts", 0) <= ttl:
            return d
    except Exception:
        pass
    return None


def write_cache(url, backend, text):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        p = cache_path(url)
        with open(p + ".tmp", "w") as f:
            json.dump({"url": url, "backend": backend, "text": text, "ts": time.time()}, f)
        os.replace(p + ".tmp", p)
    except Exception:
        pass


def route(url, mode, ttl, use_cache):
    try:
        cur = canonical_url(url)
        allowed = "\\" not in cur and _browser_url_ok(cur)
    except ValueError:
        allowed = False
    if not allowed:
        return {"url": "", "backend": None, "text": "", "ms": 0.0, "cached": False,
                "errors": ["invalid url: expected a public HTTPS URL"]}
    if use_cache:
        hit = read_cache(cur, ttl)
        if hit and (mode == "auto" or hit.get("backend") == mode):
            return {**hit, "cached": True, "ms": 0}
    host = (urllib.parse.urlsplit(cur).hostname or "").lower().rstrip(".")
    if mode != "auto":
        order = [mode]
    elif any(host == h or host.endswith("." + h) for h in BLOOD_FIRST_HOSTS):
        order = ["blood", "crawl4ai", "chromium"]
    else:
        order = ["crawl4ai", "blood", "chromium"]
    errors = []
    t0 = time.perf_counter()
    for name in order:
        text, err = BACKENDS[name](cur)
        if text:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            if use_cache:
                write_cache(cur, name, text)
            return {"url": cur, "backend": name, "text": text, "ms": ms, "cached": False, "errors": errors}
        if err:
            errors.append(err)
    return {"url": cur, "backend": None, "text": "", "ms": round((time.perf_counter() - t0) * 1000, 1),
            "cached": False, "errors": errors}


def main():
    ap = argparse.ArgumentParser(prog="webread")
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--mode", choices=["auto", "crawl4ai", "blood", "chromium"], default="auto")
    ap.add_argument("--max-chars", type=int, default=12000)
    ap.add_argument("--ttl", type=int, default=CACHE_TTL)
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args()
    rc = 0
    for u in a.urls:
        r = route(u, a.mode, a.ttl, not a.no_cache)
        text = r.get("text") or ""
        cut = False
        if len(text) > a.max_chars:
            text = text[:a.max_chars]
            cut = True
        if a.json:
            meta = {"url": r["url"], "backend": r["backend"], "ms": r["ms"], "cached": r["cached"],
                    "chars": len(r.get("text") or ""), "truncated": cut, "errors": r.get("errors", []), "text": text}
            print(json.dumps(meta, ensure_ascii=False))
        else:
            if r["backend"]:
                print(text)
                if cut:
                    print(f"\n[webread: truncated to {a.max_chars} chars; full {len(r['text'])} chars]")
            else:
                print(f"webread: all backends failed for {r['url']}: {r['errors']}", file=sys.stderr)
        if not r["backend"]:
            rc = 2
    sys.exit(rc)


if __name__ == "__main__":
    main()
