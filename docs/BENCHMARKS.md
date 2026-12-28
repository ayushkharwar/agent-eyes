# Benchmarks

Measured on 2026-12-27 on the development machine: Ubuntu 26.04 (kernel 7.0.0-42), Intel i7-13650HX, 24 GB RAM, RTX 4060 Laptop. Blood Browser 0.1.8 (release binary, SHA-256 verified). Script: `benchmarks/bench.py`. Raw rows: `benchmarks/results.jsonl`.

## Method

- Local pages on a loopback HTTP server: static text, JS-rendered text (`fetch` plus `setTimeout`), and a 1200-node script-built DOM.
- Three repeats per engine and page. `cold` is the first run. `median` is the median of three.
- Wall time from process start to exit. CPU and peak RSS from `/usr/bin/time -f`.
- Live sample: 13 public URLs across categories, one pass per engine. `token_hit` checks that an expected content token appears in the output. Exit code alone is not counted as success.
- Sandboxed Chromium probe: Chrome for Testing 152.0.7977.42 without `--no-sandbox`.

## Local pages (loopback)

| Engine | Page | Cold ms | Median ms | Peak RSS MB | Renders JS |
| --- | --- | ---: | ---: | ---: | --- |
| curl | static | 7.5 | 7.4 | 12.6 | no |
| curl | js | 5.9 | 5.9 | 12.6 | no |
| curl | big | 7.5 | 7.3 | 12.7 | no |
| crawl4ai | static | 32.6 | 11.1 | n/a | yes (no wait) |
| crawl4ai | js | 196.0 | 21.9 | n/a | no (8 bytes) |
| crawl4ai | big | 220.6 | 21.1 | n/a | yes |
| blood-browser markdown | static | 6.5 | 5.7 | 16.7 | yes |
| blood-browser markdown | js | 8.4 | 7.9 | 19.5 | yes |
| blood-browser markdown | big | 8.8 | 8.8 | 20.3 | yes |
| blood-browser html | static | 5.5 | 5.1 | 15.1 | yes |
| blood-browser html | js | 8.2 | 8.2 | 18.5 | yes |
| blood-browser html | big | 6.8 | 7.7 | 18.8 | yes |

## Concurrency (12 local jobs, wall time)

| Workers | curl | blood markdown | crawl4ai |
| ---: | ---: | ---: | ---: |
| 1 | n/a (3 jobs, 0.3 s first) | 20 ms | 58 ms |
| 3 | n/a | 32 ms | 182 ms |
| 5 | 21 ms | 20 ms | 187 ms |
| 10 | 13 ms | 16 ms | 172 ms |

## Live sample (13 URLs, one pass each)

| Engine | Content token hit | Median ms |
| --- | ---: | ---: |
| curl (raw HTML) | 11/13 | 849 |
| crawl4ai (markdown) | 10/13 | 948 |
| blood-browser markdown | 11/13 | 2521 |

Misses: Blood and curl missed X and TikTok (bot wall or no readable post). crawl4ai missed X, Bluesky, and TikTok.

## Chromium sandbox investigation (2026-12-28)

Root cause measured on this host: `kernel.apparmor_restrict_unprivileged_userns=1`, and `unshare -U -r true` fails with `write failed /proc/self/uid_map: Operation not permitted`. The installed `/etc/apparmor.d/chrome` profile grants `userns` only to `/opt/google/chrome/chrome`; `/etc/apparmor.d/chromium` targets `/usr/lib/chromium/chromium`. Neither Chrome for Testing (`~/tools/cft/chrome-linux64/chrome`) nor Playwright chromium (`~/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome`) matches a profile, so both abort with `No usable sandbox` (exit code 134, signal 6). The setuid helper `chrome_sandbox` ships mode 755, not setuid, so it cannot be used unprivileged.

Supported remediation is outside this repository. Use a Chromium build whose distribution package ships an AppArmor profile that already grants `userns`, or keep `--browser none` / the isolated Blood container. `scripts/chromium-sandbox-check.sh` is a read-only diagnostic. An earlier revision of this file shipped a root helper that generated AppArmor profiles; it was withdrawn because the helper discovered binaries from user-controlled HOME and CHROME_BIN and then executed them as root. Do not run browser binaries as root. Global AppArmor protections stay enabled. Until a packaged browser is used, the Agent Eyes Chromium rung returns `ok: false` as designed.

## Agent Eyes before and after (same 13 URLs)

| Version | ok=true | Notes |
| --- | ---: | --- |
| Before (commit 09ef243) | 5/13 | YouTube text cut at 2000 chars; no threads.com; no browser rung |
| After | 6/13 | Full YouTube description; Threads recovered by browser render; Reddit blocked by upstream |

Non-social URLs are not supported by Agent Eyes, so the helpful comparison is the offline gates: 15/15 original checks and 39/39 extended checks after the fixes, versus 0/15 before.

## Hardened Docker command (for untrusted pages)

```sh
docker run --rm --init --pull never --name bb \
  --user 65534:65534 \
  --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m \
  --cap-drop ALL --security-opt no-new-privileges:true \
  --pids-limit 256 --memory 4g --cpus 4 \
  -p 127.0.0.1:9222:9222 \
  ghcr.io/context-dot-dev/blood-browser@sha256:b2609117db52e51d5149769e731c3937977ecd3459712d0cb231cca81b8806c2 \
  serve --cdp --port 9222 --process-per-page
```

Bind the port to 127.0.0.1 only. Never publish it publicly.


## Full sweep v2 (2026-12-28)

Method: 43 URLs from `benchmarks/bench-urls.txt`, 5 rounds each, 3 engines = 645 runs, URL-level concurrency 4, per-request timeouts 20 to 25 s, single sequential crawl4ai server.

**Validity note (corrected 2026-12-28 after external review).** The `hit` column in these rows used a weak rule: at least 300 chars plus any word derived from the URL. That rule accepted a login page as a hit (shown by `checks/check_benchmarks.py`). The rows are kept as timing evidence only. The percentages below are keyword match rates, not validated extraction accuracy. The corrected harness `benchmarks/bench2.py` now loads predefined expectations from `benchmarks/expected_content.json` (expected tokens, minimum length, wall-marker rejection, optional post id) and writes each run to `benchmarks/runs/<run-id>/results.jsonl`. Raw v2 rows: `benchmarks/bench2_results.jsonl`.

### Per engine (215 runs each)

| Engine | Keyword match (not validated) | Cold median ms | Warm median ms | P95 ms | Peak RSS median |
| --- | ---: | ---: | ---: | ---: | ---: |
| curl (raw HTML) | 91.2% | 1030 | 902 | 19215 | 15.6 MB |
| crawl4ai (markdown) | 67.9% | 6433 | 841 | 25100 | not measured |
| blood-browser markdown | 72.6% | 3459 | 2585 | 20101 | 95.4 MB (max 795.6) |

Blood memory is higher on live heavy pages than on the local micro-pages (15 to 20 MB there).

### Per category (hits/runs)

| Category | curl | crawl4ai | blood-md |
| --- | ---: | ---: | ---: |
| ai-news | 25/25 | 20/25 | 15/25 |
| bluesky | 5/5 | 0/5 | 5/5 |
| docs | 24/30 | 19/30 | 24/30 |
| github | 20/20 | 20/20 | 15/20 |
| instagram | 5/5 | 5/5 | 0/5 |
| js-heavy | 32/40 | 24/40 | 22/40 |
| paper | 20/20 | 19/20 | 20/20 |
| reddit | 5/5 | 5/5 | 5/5 |
| static | 30/35 | 15/35 | 30/35 |
| threads | 10/10 | 10/10 | 0/10 |
| tiktok | 5/5 | 5/5 | 5/5 |
| x | 5/5 | 0/5 | 5/5 |
| youtube | 10/10 | 4/10 | 10/10 |

Keyword hits include noise (raw curl HTML counts markup, not readable text) and walls. Do not cite these ratios as extraction accuracy; they are superseded by the strict validator in `benchmarks/bench2.py`.

### Hybrid routing (post-hoc simulation, not an executed router)

Recomputed from the same v2 rows by `checks/check_benchmarks.py`: crawl4ai first, blood when crawl4ai has no hit. 146 first hits, 45 fallback hits, 24 misses (191/215 keyword hits). Simulated sequential median latency, counting the time spent on failed attempts: 2935.9 ms over all 215 URL-rounds and 1489.9 ms over the 191 hits only. The 2008 ms figure in an earlier revision was wrong: it dropped the failed first attempts. No router process was executed for this row; the Hermes router (`integrations/webread.py`) was not part of the sweep.

### Concurrency (11-URL subset, wall ms, ok/jobs)

| Workers | curl | crawl4ai | blood-md |
| ---: | ---: | ---: | ---: |
| 1 | 10397 (11/11) | 164114 (5/11) | 41467 (11/11) |
| 3 | 3949 (11/11) | 3360 (11/11) | 15038 (10/11) |
| 5 | 2216 (11/11) | 2019 (11/11) | 12519 (11/11) |
| 10 | 1902 (11/11) | 1880 (11/11) | 16470 (11/11) |

crawl4ai at concurrency 1 hit its slow path (164 s); at 3 or more workers the server pipelined. This is ONE 11-URL batch in fixed order. Five workers happened to be fastest in this batch only; no default concurrency is chosen from it. The corrected harness shuffles URL order per level (`shuffle_seed`) before a repeat run is trusted.

### Agent Eyes old (09ef243) vs new (9e02902), default flags, 9 social URLs x 5 rounds = 45 runs

| Version | ok runs | Median ms | Notes |
| --- | ---: | ---: | --- |
| old | 25/45 (55.6%) | 12507 | Instagram 5/5 only because the old build used `--no-sandbox` |
| new (default legacy mode) | 20/45 (44.4%) | 4819 | Instagram 0/5: sandboxed Chromium blocked by AppArmor on this host; X, YouTube, Bluesky 5/5 each |
| new `--browser auto` (5 rounds, IG + 2 Threads URLs), host Blood CLI | 15/15 ok | IG 3411, Threads ~15300 | Superseded: that run used the host Blood CLI (since removed). 10 of 15 records had no text (valid media-only posts), the file had no media counts and mixed markdown and embed HTML. |

TikTok tikwm returned nothing during this sweep for both versions, so it is not a regression signal.

The archived 20261228-auto-v3 run repeats three URLs five times each. All 15 records are marked valid. Instagram returned one image per run (median 2,438 ms). One Threads URL returned four images (5,296 ms), the other returned text and two images (8,489 ms). The old backend field duplicated source_method, so these rows cannot identify which renderer served each result. Media counts and an ID copied from the URL cannot establish post identity.

For future auto runs the candidate reports the selected renderer through an opt-in stderr trace. The backend field is null when no renderer was recorded. The method field identifies the extraction path. Confirm live coverage again after changes to permalink checks.

Historical Blood timings used the standalone CLI. The legacy bench.py now skips Blood and writes a separate local output file. Full and concurrency runs in bench2.py call the isolated webread renderer, including Docker overhead. A missing image yields a backend failure. Use only trusted baseline and candidate scripts.


## Benchmark validator (v3, 2026-12-28, after second review)

`benchmarks/bench2.py` with `benchmarks/expected_content.json`:

- Every benchmark URL must have an entry; a URL without one fails closed (`no_expectation`) and the harness refuses to start.
- Row rules: minimum length per URL, wall-marker rejection over the first 4000 chars (sign in, sign up, captcha, cf-chl, just a moment, before you continue, and related), at least one predefined token, and post id in text where `require_post_id` is true (X, Reddit, YouTube).
- Auto and agenteyes phases compare the result `id` to the expected post id. Media-only posts are valid only with a matching id; failed text validation is never rescued by media.
- `--run-id` must be one safe path component; every phase name is validated before anything is written; each run writes `benchmarks/runs/<run-id>/results.jsonl` and an existing run directory is refused.
- `--baseline` and `--candidate` are explicit paths and are rejected when missing. `--expected` is honoured by `tokens_for()`.
- `checks/check_benchmarks.py` now asserts its booleans (login wall, sign-in wall, fail-closed, post id, auto sample fields) and exits nonzero on failure.
