#!/usr/bin/env python3
"""Benchmark harness v3 for agent-eyes (after the 2026-12-28 external review).

- validation is predefined per URL in benchmarks/expected_content.json: length, wall
  rejection, expected token, optional post id. A login page is not a hit.
- each run writes to benchmarks/runs/<run-id>/results.jsonl, never one shared append file.
- baseline and candidate extract.py paths are explicit; missing paths fail with a clear error.
- the auto-mode driver logs backend, validation reason, media counts and elapsed time.
- concurrency batches shuffle URL order per level and stay one 11-URL batch.

Usage:
  python3 benchmarks/bench2.py --phases auto --candidate extract.py --run-id 20261228-auto
  python3 benchmarks/bench2.py --phases full,conc,agenteyes,auto \
      --baseline /path/to/extract_old.py --candidate extract.py --run-id 20261228-full
"""
import argparse
import json
import os
import random
import re
import subprocess
import tempfile
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_EXPECTED = os.path.join(HERE, "expected_content.json")
DEFAULT_URLS = os.path.join(HERE, "bench-urls.txt")
sys.path.insert(0, os.path.dirname(HERE))
from integrations import webread

CRAWL = "http://127.0.0.1:3003/v1/scrape"
TIMEFMT = "TIME %e %U %S %M"
WALL_MARKERS = ("403 forbidden", "404 not found", "page not found", "just a moment",
                "access denied", "attention required", "enable javascript", "log in to continue",
                "please log in", "sign in", "sign up", "create an account", "sign in to continue",
                "login required", "rate limit exceeded", "unusual traffic", "captcha", "cf-chl",
                "verify you are human", "are you a robot", "verify your identity",
                "before you continue", "checking your browser")

_EXPECTED = {}


def expected_map(path=None):
    """URL -> expected-content dict. Cached only for the default file."""
    if path is not None:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("urls", {})
    if not _EXPECTED:
        with open(DEFAULT_EXPECTED, encoding="utf-8") as f:
            _EXPECTED.update(json.load(f).get("urls", {}))
    return _EXPECTED


def load_urls(path=None):
    with open(path or DEFAULT_URLS, encoding="utf-8") as f:
        return [(ln.split(None, 1)[0], ln.split(None, 1)[1].strip()) for ln in f if ln.strip()]


def tokens_for(url, expected=None):
    """Predefined expected tokens for a URL (shared with check_benchmarks.py)."""
    exp = (expected if expected is not None else expected_map()).get(url) or {}
    if exp.get("tokens"):
        return list(exp["tokens"])
    p = urllib.parse.urlparse(url)
    words = [w for w in (p.path + " " + (p.hostname or "")).lower().replace("/", " ").split() if len(w) >= 4]
    return words[:6]


def hit_of(text, words):
    """Gated legacy helper: a short page or a wall page is never a hit."""
    if not isinstance(text, str) or len(text.strip()) < 300:
        return False
    head = text[:4000].lower()
    if any(m in head for m in WALL_MARKERS):
        return False
    low = text.lower()
    return any(t.lower() in low for t in words) if words else False


def validate(url, text, exp):
    """Return (ok, reason) against the predefined expectation for url.
    Fails closed: a URL without an expectation entry is never valid."""
    if not exp:
        return False, "no_expectation"
    if not isinstance(text, str) or not text.strip():
        return False, "empty"
    if len(text.strip()) < int(exp.get("min_chars", 300)):
        return False, "too_short"
    head = text[:4000].lower()
    for m in WALL_MARKERS:
        if m in head:
            return False, "wall:" + m
    toks = exp.get("tokens") or []
    low = text.lower()
    if toks and not any(t.lower() in low for t in toks):
        return False, "expected_token_missing"
    pid = exp.get("post_id")
    if pid and exp.get("require_post_id") and pid.lower() not in low:
        return False, "post_id_missing"
    return True, "ok"


def run_timed(cmd, timeout=20):
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tpath = tf.name
    t0 = time.perf_counter()
    try:
        r = subprocess.run(["/usr/bin/time", "-f", TIMEFMT, "-o", tpath] + cmd,
                           capture_output=True, timeout=timeout)
        rc, out = r.returncode, r.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        rc, out = "timeout", ""
    ms = round((time.perf_counter() - t0) * 1000, 1)
    cpu = rss = None
    try:
        parts = open(tpath).read().split()
        cpu = round(float(parts[2]) + float(parts[3]), 3)
        rss = round(int(parts[4]) / 1024.0, 1)
    except Exception:
        pass
    os.unlink(tpath)
    return {"ms": ms, "cpu_s": cpu, "rss_mb": rss, "rc": rc, "out": out}


def crawl4ai(url):
    data = json.dumps({"url": url, "formats": ["markdown"]}).encode()
    req = urllib.request.Request(CRAWL, data=data, headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            body = json.loads(r.read().decode("utf-8", "replace"))
        d = body.get("data") or {}
        md = d.get("markdown")
        if isinstance(md, dict):
            md = md.get("raw_markdown") or md.get("markdown") or ""
        return {"ms": round((time.perf_counter() - t0) * 1000, 1), "cpu_s": None, "rss_mb": None,
                "rc": 0, "out": md if isinstance(md, str) else ""}
    except Exception as e:
        return {"ms": round((time.perf_counter() - t0) * 1000, 1), "cpu_s": None, "rss_mb": None,
                "rc": "error", "out": "", "err": repr(e)[:120]}


def blood_markdown(url):
    # Measure the same isolated renderer used by the router, including startup.
    t0 = time.perf_counter()
    text, error = webread.from_blood(url)
    return {"ms": round((time.perf_counter() - t0) * 1000, 1), "cpu_s": None,
            "rss_mb": None, "rc": error or 0, "out": text}


ENGINES = {
    "curl": lambda u: run_timed(["curl", "-sSL", "--compressed", "-m", "20", u]),
    "crawl4ai": crawl4ai,
    "blood-md": blood_markdown,
}


def _writer(out_path):
    def write(row):
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    return write


def phase_full(urls, exp, write, workers):
    jobs = [(eng, url, rnd) for _, url in urls for rnd in range(1, 6) for eng in ENGINES]

    def one(job):
        eng, url, rnd = job
        r = ENGINES[eng](url)
        ok, reason = (validate(url, r["out"], exp.get(url)) if r["rc"] == 0
                      else (False, "backend_failed"))
        row = {"kind": "full", "url": url, "round": rnd, "engine": eng, "ms": r["ms"],
               "cpu_s": r["cpu_s"], "rss_mb": r["rss_mb"], "rc": r["rc"], "out_len": len(r["out"]),
               "hit": ok, "reason": reason}
        write(row)
        print(f"[full r{rnd}] {eng:9s} hit={ok} {reason:24s} {row['ms']:7.0f}ms {url[:60]}", flush=True)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, jobs))


def phase_conc(urls, exp, write):
    subset = [u for _, u in urls[::4][:11]]
    for eng in ENGINES:
        for n in (1, 3, 5, 10):
            order = list(subset)
            random.Random(20261228 + n).shuffle(order)
            t0 = time.perf_counter()
            with ThreadPoolExecutor(max_workers=n) as ex:
                results = list(ex.map(lambda u: ENGINES[eng](u), order))
            wall = round((time.perf_counter() - t0) * 1000, 1)
            ok = sum(1 for u, r in zip(order, results) if r["rc"] == 0 and validate(u, r["out"], exp.get(u))[0])
            write({"kind": "conc", "engine": eng, "n": n, "jobs": len(order), "wall_ms": wall,
                   "valid_content": ok, "shuffle_seed": 20261228 + n})
            print(f"[conc] {eng:9s} n={n:2d} wall={wall:8.0f}ms valid={ok}/{len(order)}", flush=True)
            time.sleep(1)


def _cli_result(r):
    # The current CLI prints structured failures on exit 1. Historical
    # baselines can exit 0 even on failed extraction.
    if r.returncode not in (0, 1):
        raise ValueError("unexpected CLI status")
    result = json.loads(r.stdout)
    if not isinstance(result, dict) or not isinstance(result.get("ok"), bool):
        raise ValueError("missing extraction status")
    if r.returncode == 1 and result["ok"]:
        raise ValueError("inconsistent CLI status")
    return result


def phase_agenteyes(urls, exp, write, baseline, candidate, workers):
    social = [(c, u) for c, u in urls if c in ("x", "reddit", "instagram", "threads", "tiktok", "youtube", "bluesky")]
    jobs = [(rnd, u, tag, path) for rnd in range(1, 6) for _, u in social
            for tag, path in (("old", baseline), ("new", candidate))]

    def one(job):
        rnd, u, tag, path = job
        t0 = time.perf_counter()
        row = {"kind": "agenteyes", "round": rnd, "url": u, "version": tag, "ms": None, "ok": False,
               "method": None, "reason": None, "textlen": 0, "photos": 0, "videos": 0, "id": None,
               "valid": False, "valid_reason": None}
        text, exp_u = "", exp.get(u) or {}
        try:
            r = subprocess.run(["python3", path, u], capture_output=True, text=True, timeout=45)
            d = _cli_result(r)
            text = d.get("text") or ""
            row.update({"ok": bool(d.get("ok")), "method": d.get("source_method"),
                        "reason": d.get("reason"), "textlen": len(text),
                        "photos": len((d.get("media") or {}).get("photos") or []),
                        "videos": len((d.get("media") or {}).get("videos") or []), "id": d.get("id")})
        except Exception as e:
            row["reason"] = f"harness error {type(e).__name__}"
        row["ms"] = round((time.perf_counter() - t0) * 1000, 1)
        pid = exp_u.get("post_id")
        id_ok = (not pid) or (row["id"] == pid)
        if row["ok"] and text.strip():
            good, why = validate(u, text, exp_u)
            row["valid"] = bool(good and id_ok)
            row["valid_reason"] = ("ok" if id_ok else "post_id_mismatch") if good else why
        elif row["ok"] and (row["photos"] or row["videos"]):
            row["valid"] = bool(id_ok)
            row["valid_reason"] = "verified_media_only" if id_ok else "post_id_mismatch"
        else:
            row["valid_reason"] = "not_ok"
        write(row)
        print(f"[agenteyes r{rnd}] {tag} {u[:46]:46s} ok={row['ok']} valid={row['valid']} "
              f"t={row['textlen']} p={row['photos']} {row['method']}", flush=True)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, jobs))


AUTO_URLS = [
    "https://www.instagram.com/p/DhBVuKdmHpk/",
    "https://www.threads.net/@zuck/post/DhD-7YKEjlC",
    "https://www.threads.net/@zuck/post/DhBo9uzkuuy",
]


def phase_auto(exp, write, candidate, rounds, mode="auto"):
    for rnd in range(1, rounds + 1):
        for url in AUTO_URLS:
            t0 = time.perf_counter()
            row = {"kind": "auto", "round": rnd, "url": url, "mode": mode, "ok": False,
                   "backend": None, "method": None, "reason": None, "has_text": False, "textlen": 0,
                   "photos": 0, "videos": 0, "id": None, "valid": False, "valid_reason": None}
            try:
                r = subprocess.run(["python3", candidate, "--browser", mode, url],
                                   capture_output=True, text=True, timeout=90,
                                   env=dict(os.environ, AGENT_EYES_TRACE_BACKEND="1"))
                renderer = re.search(r"(?m)^agent-eyes-renderer=(blood|chromium)$", r.stderr)
                d = _cli_result(r)
                text = d.get("text") or ""
                photos = (d.get("media") or {}).get("photos") or []
                videos = (d.get("media") or {}).get("videos") or []
                row.update({"ok": bool(d.get("ok")), "backend": renderer.group(1) if renderer else None,
                            "method": d.get("source_method"), "reason": d.get("reason"),
                            "has_text": bool(text.strip()), "textlen": len(text),
                            "photos": len(photos), "videos": len(videos), "id": d.get("id")})
                exp_u = exp.get(url) or {}
                pid = exp_u.get("post_id")
                id_ok = (not pid) or (row["id"] == pid)
                if row["ok"] and text.strip():
                    good, why = validate(url, text, exp_u)
                    row["valid"] = bool(good and id_ok)
                    row["valid_reason"] = ("ok" if id_ok else "post_id_mismatch") if good else why
                elif row["ok"] and (photos or videos):
                    # media-only post: media is counted from the post DOM
                    # (EmbeddedMediaImage / post video); the id must match the expected post id
                    row["valid"] = bool(id_ok)
                    row["valid_reason"] = "verified_media_only" if id_ok else "post_id_mismatch"
                else:
                    row["valid_reason"] = "not_ok"
            except Exception as e:
                row["reason"] = f"harness error {type(e).__name__}"
                row["valid_reason"] = "harness_error"
            row["ms"] = round((time.perf_counter() - t0) * 1000, 1)
            write(row)
            print(f"[auto r{rnd}] ok={row['ok']} valid={row['valid']} backend={row['backend']} "
                  f"textlen={row['textlen']} photos={row['photos']} {url[:50]}", flush=True)
        time.sleep(0.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phases", default="auto,conc,full,agenteyes",
                    help="comma list of: full,conc,agenteyes,auto")
    ap.add_argument("--baseline", help="old extract.py path for the agenteyes phase")
    ap.add_argument("--candidate", help="new extract.py path (agenteyes + auto phases)")
    ap.add_argument("--expected", default=DEFAULT_EXPECTED)
    ap.add_argument("--urls", default=DEFAULT_URLS)
    ap.add_argument("--run-id", default=time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--auto-rounds", type=int, default=5)
    a = ap.parse_args()
    phases = [p.strip() for p in a.phases.split(",") if p.strip()]
    known = {"full", "conc", "agenteyes", "auto"}
    unknown = [p for p in phases if p not in known]
    if unknown:
        raise SystemExit(f"unknown phase(s): {unknown}; expected one of {sorted(known)}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", a.run_id or ""):
        raise SystemExit("--run-id must be one path component matching [A-Za-z0-9._-]")
    exp = expected_map(a.expected)
    urls = load_urls(a.urls)
    missing = [u for _, u in urls if u not in exp]
    if missing:
        raise SystemExit(f"expected_content has no entry for {len(missing)} URL(s), first: {missing[0]}")
    if "auto" in phases and any(not exp.get(u, {}).get("post_id") for u in AUTO_URLS):
        raise SystemExit("auto requires an expected post_id for each auto URL")
    if "agenteyes" in phases:
        for label, path in (("--baseline", a.baseline), ("--candidate", a.candidate)):
            if not path:
                raise SystemExit(f"{label} is required for the agenteyes phase")
            if not os.path.isfile(path):
                raise SystemExit(f"{label} path does not exist: {path}")
    if "auto" in phases and not (a.candidate and os.path.isfile(a.candidate)):
        raise SystemExit("--candidate extract.py is required for the auto phase")
    outdir = os.path.join(HERE, "runs", a.run_id)
    out_path = os.path.join(outdir, "results.jsonl")
    if os.path.exists(outdir):
        raise SystemExit(f"run directory already exists: {outdir}; pick a new --run-id")
    os.makedirs(outdir, exist_ok=False)
    write = _writer(out_path)
    meta = {"kind": "meta", "run_id": a.run_id, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "phases": phases, "baseline": os.path.basename(a.baseline) if a.baseline else None,
            "candidate": os.path.basename(a.candidate) if a.candidate else None,
            "expected": os.path.basename(a.expected), "url_count": len(urls)}
    write(meta)
    print("run:", meta, flush=True)
    for p in phases:
        if p == "full":
            phase_full(urls, exp, write, a.workers)
        elif p == "conc":
            phase_conc(urls, exp, write)
        elif p == "agenteyes":
            phase_agenteyes(urls, exp, write, a.baseline, a.candidate, a.workers)
        elif p == "auto":
            phase_auto(exp, write, a.candidate, a.auto_rounds)
        else:
            raise SystemExit(f"unknown phase: {p}")
    print("done ->", out_path)


if __name__ == "__main__":
    main()
