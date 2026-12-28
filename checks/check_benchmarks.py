"""Recalculate the supplied v2 rows from the Agent Eyes repository root, offline.
Extended 2026-12-28: the checks now assert and exit nonzero on failure."""
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median
import runpy

folder = Path("benchmarks")
with (folder / "bench2_results.jsonl").open(encoding="utf-8") as data:
    rows = [json.loads(line) for line in data if line.strip()]
print("Row types", Counter(r["kind"] for r in rows))
pairs = defaultdict(dict)
for row in rows:
    if row["kind"] != "full":
        continue
    k = (row["url"], row["round"])
    if row["engine"] in pairs[k]:
        raise ValueError(f"Duplicate engine measurement for {k}")
    pairs[k][row["engine"]] = row
print("URLs", len({k[0] for k in pairs}), "URL-rounds", len(pairs))
for engine in ("curl", "crawl4ai", "blood-md"):
    group = [v[engine] for v in pairs.values()]
    print(engine, "keyword hits", sum(r["hit"] for r in group),
          "median ms (first / later rounds)",
          [round(median(r["ms"] for r in group if (r["round"] == 1) == first), 2)
           for first in (True, False)])
times = []
success_times = []
counts = Counter()
for v in pairs.values():
    a, b = v["crawl4ai"], v["blood-md"]
    elapsed = a["ms"] + (0 if a["hit"] else b["ms"])
    times.append(elapsed)
    if a["hit"] or b["hit"]:
        success_times.append(elapsed)
    counts["first" if a["hit"] else "fallback" if b["hit"] else "miss"] += 1
print("Paired keyword hits", counts)
print("Simulated sequential median ms (all / hits only)", median(times), median(success_times))
auto = json.loads((folder / "bench2_browser_auto.json").read_text(encoding="utf-8"))
print("Auto by method and text length", Counter((r["method"], r["textlen"]) for r in auto))
bench = runpy.run_path(str(folder / "bench2.py"))
page = "<title>GitHub Sign in</title>" + "Please log in to continue. " * 15
words = bench["tokens_for"]("https://github.com/NousResearch/hermes-agent")
login_hit = bench["hit_of"](page, words)
print("Does a login page score as a hit?", login_hit)

# ---- assertions (added 2026-12-28) ----
problems = []
if login_hit:
    problems.append("login page scored as a hit in hit_of")
signin = "Sign in to access NousResearch/hermes-agent. " * 10
exp = bench["expected_map"]()
yurl = "https://github.com/NousResearch/hermes-agent"
if bench["hit_of"](signin, words):
    problems.append("sign-in wall scored as a hit in hit_of")
if bench["validate"](yurl, signin, exp[yurl])[0]:
    problems.append("sign-in wall passed validate()")
if bench["validate"]("https://example.org/no-expectation", "x" * 500, None)[0]:
    problems.append("validate() failed open for a URL without an expectation")
missing_fields = [i for i, r in enumerate(auto) if not all(k in r for k in
                 ("url", "round", "ok", "backend", "valid", "valid_reason", "photos", "videos", "ms"))]
if missing_fields:
    problems.append(f"auto sample rows missing fields: {missing_fields[:3]}")
if not all(r.get("valid") for r in auto):
    problems.append("auto sample has rows that are not valid")
yt_bad = bench["validate"]("https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                           "Rick Astley Never Gonna Give You Up " * 12, exp["https://www.youtube.com/watch?v=dQw4w9WgXcQ"])
if yt_bad[0]:
    problems.append("youtube expectation passed without the post id")
if problems:
    raise SystemExit("CHECK FAILED: " + "; ".join(problems))
print("All benchmark checks passed")
