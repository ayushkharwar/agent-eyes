# Architecture

`extract.py` is one Python file with the standard library only. It turns a public post URL into one JSON object.

## Flow

```
URL
 |
 +--> resolve_share_url()        bounded, validated redirect chase (Reddit, TikTok)
 |
 +--> platform detector
 |
 +--> per-platform rung ladder:
 |      1. public API
 |      2. lightweight HTTP extraction
 |      3. platform fallback source
 |      4. optional browser render (Blood Browser)
 |      5. sandboxed Chromium (last resort)
 |
 +--> validation: content exists, no error page, no login wall
 |
 +--> JSON result (ok, source_method, normalized fields)
```

## Transport

- `http(url, headers, timeout, follow)` runs `curl` through a streaming bounded runner and returns `(status, body)`. Transport failure is status 0; server errors keep their real status (403, 404, 429, 500); bodies are capped at 4 MB.
  curl never follows redirects. `http()` chases them itself: max 5 hops, each hop must be `https`, non-private, and in the same site family as the requesting page.
- `http_headers(url)` reads response headers without following redirects. It is used only for share-link resolution.
- `_run_bounded(cmd, timeout, max_bytes)` enforces wall time and output size while streaming for every subprocess (curl, Chromium, Docker).

## Validation

Each rung must pass `_has_content()` before it can set `ok: true`. Content means non-empty text or at least one media URL. Media-only posts are valid. HTTP 200 error pages, login walls, consent pages, empty bodies, and wrong-shape JSON are rejected. Detectors validate host and path via urlsplit (not substring matching). YouTube requires video metadata and rejects a videoId that differs from the requested one; Reddit rejects an API row whose id differs from the requested id; Threads ignores footer/nav/header boilerplate.

## Browser backend (optional)

Mode is set by `--browser auto|blood|chromium|none`. The no-flag default is `legacy`.

- `legacy` (no flag): old behavior only, Instagram falls back to sandboxed Chromium.
- `auto`: Blood Browser first, then sandboxed Chromium.
- `blood`: Blood Browser only.
- `chromium`: sandboxed Chromium only.
- `none`: no browser rungs.

Blood Browser is optional. `extract.py` never downloads or installs a browser. It runs Blood only through the pinned Docker image with a hardened container (read-only rootfs, no capabilities, 2 GB RAM, bounded PIDs, minimal client environment). If Docker or the image is missing, the backend is skipped. Each Chromium call runs with a temp profile, minimal environment, streaming 2 MB cap and its sandbox enabled. `_browser_dom` runs candidates in mode order and only accepts a DOM that passes the caller's validator.

`--browser` chooses the browser backend only. It does not replace HTTP rungs.

## Timestamps and metrics

`created_at` is ISO 8601 UTC when the source has full timestamp information. Date-only sources keep date-only strings. Unknown timestamps stay `null`. All `metrics` values and `author.followers` are `int` or `null`.

## X harvest

`harvest_x_timeline.py` caches timeline posts in `tweets.json`. Each record stores `handle` (the actual post author) and `timeline_handle`. `search` returns only records for the requested handle.


## CLI

`main(argv)` uses argparse. Exit codes: 0 when every URL returned `ok: true`, 1 when at least one URL failed (the structured JSON is still printed), 2 for usage errors. `--card` renders human cards with ANSI colors (off for pipes, `--no-color` or `NO_COLOR`); `--trace` records each rung attempt with a failure category and duration and prints it to stderr only. Rendering never mutates the JSON result. The trace receives only rung names, categories and timings, never URLs or environment values.
