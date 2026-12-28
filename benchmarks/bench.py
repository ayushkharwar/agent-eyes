#!/usr/bin/env python3
"""Benchmark harness for agent-eyes Phase 6: HTTP vs crawl4ai.

Writes JSONL to legacy-local-results.jsonl next to this script and prints aggregate tables.
Deterministic local pages for timing; one live pass over representative URLs for accuracy.
"""
import json, os, statistics, subprocess, sys, tempfile, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "legacy-local-results.jsonl")
# Local loopback fixtures are outside the isolated renderer policy. Use bench2 for Blood.
CRAWL = "http://127.0.0.1:3003/v1/scrape"
TIMEFORMAT = "TIME %e %U %S %M"

PAGES_HTML = {
    "/static": "<html><head><title>Static Article</title></head><body><main><h1>Static Article</h1>"
               + "".join(f"<p>Static paragraph number {i} with filler words for a realistic body. STATIC_TOKEN</p>" for i in range(60))
               + "</main></body></html>",
    "/js": "<html><head><title>JS Page</title></head><body><div id=c>loading</div><script>"
           "fetch('/data.json').then(r=>r.text()).then(t=>setTimeout(()=>{"
           "document.getElementById('c').textContent='JS_RENDERED_TOKEN '+t;},150));</script></body></html>",
    "/big": "<html><head><title>Big DOM</title></head><body><div id=l></div><script>"
            "var s='';for(var i=0;i<1200;i++){s+='<p>row '+i+' BIG_TOKEN</p>';}"
            "document.getElementById('l').innerHTML=s;</script></body></html>",
}


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/data.json":
            body, ct = b"payload-ok", "application/json"
        elif p in PAGES_HTML:
            body, ct = PAGES_HTML[p].encode(), "text/html"
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
BASE = f"http://127.0.0.1:{srv.server_port}"
threading.Thread(target=srv.serve_forever, daemon=True).start()


def timed(cmd, timeout=40):
    """Run cmd with /usr/bin/time; return dict(ms, cpu_s, rss_mb, out, rc)."""
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tpath = tf.name
    full = ["/usr/bin/time", "-f", TIMEFORMAT, "-o", tpath] + cmd
    t0 = time.perf_counter()
    try:
        r = subprocess.run(full, capture_output=True, timeout=timeout)
        rc, out, err = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        rc, out, err = "timeout", b"", b""
    ms = (time.perf_counter() - t0) * 1000
    cpu_s = rss_mb = None
    try:
        line = open(tpath).read().strip().split()
        # TIME e U S M
        cpu_s = float(line[2]) + float(line[3])
        rss_mb = int(line[4]) / 1024.0
    except Exception:
        pass
    os.unlink(tpath)
    return {"ms": round(ms, 1), "cpu_s": round(cpu_s, 3) if cpu_s is not None else None,
            "rss_mb": round(rss_mb, 1) if rss_mb is not None else None,
            "rc": rc, "out": out.decode("utf-8", "replace"), "err": err.decode("utf-8", "replace")[:300]}


def crawl4ai(url, timeout=40):
    data = json.dumps({"url": url, "formats": ["markdown"]}).encode()
    req = urllib.request.Request(CRAWL, data=data, headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8", "replace"))
        ms = (time.perf_counter() - t0) * 1000
        md = ""
        d = body.get("data") or {}
        if isinstance(d.get("markdown"), str):
            md = d["markdown"]
        elif isinstance(d.get("markdown"), dict):
            md = d["markdown"].get("raw_markdown") or d["markdown"].get("markdown") or ""
        return {"ms": round(ms, 1), "cpu_s": None, "rss_mb": None, "rc": 0, "out": md, "err": ""}
    except Exception as e:
        return {"ms": round((time.perf_counter() - t0) * 1000, 1), "cpu_s": None, "rss_mb": None,
                "rc": "error", "out": "", "err": repr(e)[:200]}


ENGINES = {
    "curl": lambda u: timed(["curl", "-sSL", "--compressed", "-m", "30", u]),
    "crawl4ai": lambda u: crawl4ai(u),
}


def record(kind, engine, page, **kw):
    row = {"kind": kind, "engine": engine, "page": page, **kw}
    with open(OUT, "a") as f:
        f.write(json.dumps(row) + "\n")


def run_local():
    pages = ["/static", "/js", "/big"]
    for eng, fn in ENGINES.items():
        for p in pages:
            url = BASE + p
            reps = []
            for i in range(3):
                r = fn(url)
                reps.append(r)
                record("local", eng, p, rep=i, ms=r["ms"], cpu_s=r["cpu_s"], rss_mb=r["rss_mb"], rc=r["rc"],
                       out_len=len(r.get("out", "")))
            ms = [x["ms"] for x in reps]
            rss = [x["rss_mb"] for x in reps if x["rss_mb"]]
            print(f"local {eng:10s} {p:8s} cold={ms[0]:8.1f}ms median={statistics.median(ms):8.1f}ms rss={max(rss) if rss else None} ok={reps[-1]['rc']==0}")


def run_concurrency():
    for eng in ("curl", "crawl4ai"):
        fn = ENGINES[eng]
        urls = [BASE + p for p in ("/static", "/js", "/big")] * 4  # 12 jobs
        for n in (1, 3, 5, 10):
            t0 = time.perf_counter()
            with ThreadPoolExecutor(max_workers=n) as ex:
                res = list(ex.map(fn, urls[:12] if n > 1 else urls[:3]))
            wall = (time.perf_counter() - t0) * 1000
            ok = sum(1 for r in res if r["rc"] == 0 and r.get("out"))
            record("concurrency", eng, f"n={n}", n=n, wall_ms=round(wall, 1), ok=ok, jobs=len(res))
            print(f"conc {eng:10s} n={n:2d} wall={wall:8.1f}ms jobs={len(res)} ok={ok}")


LIVE = [
    ("github", "https://github.com/context-dot-dev/blood-browser", ["blood-browser", "context-dot-dev"]),
    ("docs", "https://docs.python.org/3/library/asyncio.html", ["asyncio"]),
    ("paper", "https://arxiv.org/abs/1706.03762", ["Attention Is All You Need", "attention"]),
    ("static", "https://example.com", ["documentation examples", "Example Domain"]),
    ("ai-news", "https://www.anthropic.com/news", ["Anthropic"]),
    ("js-heavy", "https://react.dev/", ["React"]),
    ("x", "https://x.com/trending_repos/status/2137156988572197079", ["trending", "Trending"]),
    ("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", ["Rick Astley", "Never Gonna"]),
    ("bluesky", "https://bsky.app/profile/trungles.com/post/3n5j4wsbv622a", ["trungles"]),
    ("tiktok", "https://www.tiktok.com/@scout2015/video/6718335390845095173", ["scout2015"]),
    ("instagram", "https://www.instagram.com/p/DhBVuKdmHpk/", ["instagram"]),
    ("threads", "https://www.threads.net/@zuck/post/DhD-7YKEjlC", ["zuck", "Zuck"]),
    ("reddit", "https://www.reddit.com/r/webdev/comments/1bukbjl/modern_headless_browser_for_automation_and/", ["headless", "browser"]),
]


def run_live():
    for cat, url, tokens in LIVE:
        for eng in ("curl", "crawl4ai"):
            r = ENGINES[eng](url)
            out = r.get("out", "")
            low = out.lower()
            hit = any(t.lower() in low for t in tokens)
            record("live", eng, cat, url=url, ms=r["ms"], cpu_s=r["cpu_s"], rss_mb=r["rss_mb"], rc=r["rc"],
                   out_len=len(out), token_hit=hit)
            print(f"live {eng:10s} {cat:10s} {r['ms']:7.0f}ms out={len(out):6d} hit={hit} rc={r['rc']}")


if __name__ == "__main__":
    open(OUT, "w").close()
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("all", "local"):
        run_local()
    if what in ("all", "conc"):
        run_concurrency()
    if what in ("all", "live"):
        run_live()
    print("wrote", OUT)
