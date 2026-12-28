<p align="center">
  <img src="assets/banner.svg" alt="agent-eyes converts a public post URL into structured JSON" width="880">
</p>

<h3 align="center">Read public social posts from seven platforms.<br>One Python file. Structured JSON. No API keys.</h3>

<p align="center">
  <a href="https://github.com/ayushkharwar/agent-eyes/actions/workflows/tests.yml"><img src="https://github.com/ayushkharwar/agent-eyes/actions/workflows/tests.yml/badge.svg?branch=main" alt="tests"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-80baff?style=flat-square&labelColor=0c1524" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/pip%20dependencies-none-60edcd?style=flat-square&labelColor=0c1524" alt="no pip dependencies">
  <img src="https://img.shields.io/badge/license-MIT-80baff?style=flat-square&labelColor=0c1524" alt="MIT license">
</p>

**agent-eyes** turns a public post URL from X, Instagram, Threads, TikTok, Bluesky, Reddit, or YouTube into one JSON object. It runs on Python 3.10+ and `curl`. No account, no cookie, no API key, no pip install.

<p align="center">
  <img src="assets/demo.gif" alt="Terminal demo: fallback trace, card output, JSON output, YouTube card" width="860">
  <br><sub>Simulated demo drawn from deterministic fixtures. Timings are illustrative, not live measurements.</sub>
</p>

## Quickstart

Copy [`extract.py`](extract.py) anywhere and run it:

```bash
python3 extract.py https://x.com/trending_repos/status/2137156988572197079 --card
```

Prefer JSON? That is the default. Add `--pretty` to indent it:

```bash
python3 extract.py https://www.youtube.com/watch?v=dQw4w9WgXcQ --pretty
```

Prefer a package manager? From a checkout of this repository (tested locally):

```bash
uvx --from . agent-eyes https://www.youtube.com/watch?v=dQw4w9WgXcQ --card
```

## Platform support

Sources are tried left to right until one returns validated content. None of them require a login.

| Platform | Sources in order | Fields |
| --- | --- | --- |
| X / Twitter | fxtwitter, vxtwitter, syndication, oembed | text, author, followers, likes, replies, reposts, views, media |
| Reddit | arctic-shift API, old.reddit HTML, Wayback | title or body, author, score, comments, image. Resolves `reddit.com/r/.../s/` and `redd.it` share links |
| TikTok | tikwm, Jina | caption, author, plays, likes, comments, shares, video. Resolves `vm.tiktok.com`, `vt.tiktok.com`, `tiktok.com/t` links |
| Bluesky | public XRPC API | text, author, likes, reposts, replies, photo embeds |
| Threads | embed, Jina, optional browser render | caption, author, photos, likes, comments, views. Supports `threads.net` and `threads.com` |
| Instagram | embed/captioned, optional browser render | caption, author, photos, videos, comment count |
| YouTube | watch-page HTML | title or description, channel, views, likes, date |

## Terminal cards

`--card` prints a compact human view without touching the JSON. Missing metrics are hidden, never zero-filled. Control characters in post text are stripped.

```text
✓ X / Twitter
  @trending_repos  ·  37.9K followers

  Trending repository of the day ...

  ♥ 307   Replies 5   Reposts 27   Views 17.7K

  fxtwitter  ·  0.84s
```

<p align="center">
  <img src="assets/screenshot-card.png" alt="agent-eyes terminal card" width="720">
</p>

More: [`screenshot-trace.png`](assets/screenshot-trace.png) · [`screenshot-failure.png`](assets/screenshot-failure.png)

## JSON output

Every platform returns the same keys. Values the extractor could not read stay `null`. `ok` is `true` only when validated content exists.

<details>
<summary>Example JSON (X)</summary>

```json
{
  "platform": "x",
  "url": "https://x.com/trending_repos/status/2137156988572197079",
  "id": "2137156988572197079",
  "author": {"handle": "trending_repos", "name": "Trending GitHub Repositories", "followers": 37859},
  "text": "Trending repository of the day ...",
  "created_at": "2026-12-27T12:01:47Z",
  "metrics": {"likes": 307, "comments": 5, "shares": 27, "views": 17716},
  "media": {"photos": [], "videos": []},
  "source_method": "fxtwitter",
  "reason": null,
  "ok": true
}
```

</details>

Full field reference and compatibility notes: [`docs/SCHEMA.md`](docs/SCHEMA.md). Timestamps are ISO 8601 UTC (date-only sources stay date-only). All metrics are integers or `null`.

## How fallback extraction works

Each platform has an ordered ladder of public sources. Each source has its own content checks. Some sources omit post IDs, so a successful extraction cannot always confirm identity. `--trace` shows each real attempt with its category and timing on **stderr**, so stdout stays clean JSON:

```text
  X / Twitter
  ├─ fxtwitter  Failed (http 404)  0.42s
  ├─ vxtwitter  Failed (network error)  0.61s
  └─ syndication  Success  0.38s

  Extracted in 1.41s
```

Traces never print URLs, query parameters or environment values. Without `--trace` nothing extra is recorded or printed.

## Using it from an agent

The canonical skill file is [`SKILL.md`](SKILL.md) (when to use, URL formats, exit-code handling, error recovery, browser selection, security). Minimal loop:

```python
import json, subprocess

r = subprocess.run(["python3", "extract.py", url], capture_output=True, text=True)
data = json.loads(r.stdout) if r.returncode in (0, 1) and r.stdout.strip() else {}
if r.returncode == 0 and data.get("ok"):
    use(data["text"], data["metrics"])
elif r.returncode == 1 and data:
    log(data["reason"] or data["source_method"])
else:                                # 2 = usage error
    log(r.stderr)
```

Exit codes: `0` every URL succeeded, `1` at least one URL failed (structured JSON still on stdout), `2` usage error.

## CLI reference

| Option | Meaning |
| --- | --- |
| `URL [URL ...]` | one or more public post URLs; every URL is processed |
| `--json` | machine-readable JSON (default) |
| `--pretty`, `--p` | indent JSON |
| `--card` | human-readable terminal card |
| `--trace` | live attempt log plus final trace tree on stderr |
| `--browser MODE` | `legacy` (default), `auto`, `blood`, `chromium`, `none` |
| `--no-color` | disable ANSI color (the `NO_COLOR` environment variable also works) |
| `-h`, `--help` | full help and examples |

No arguments prints usage and exits 2. Broken pipes (`| head`) end quietly without a traceback.

## X timelines and threads

[`harvest_x_timeline.py`](harvest_x_timeline.py) collects a public account timeline and threads without login. Cached records in `tweets.json` store `handle` (the actual post author) and `timeline_handle`; `search` returns only records for the requested handle.

```bash
python3 harvest_x_timeline.py trending_repos timeline 25
python3 harvest_x_timeline.py trending_repos search agent
python3 harvest_x_timeline.py trending_repos thread 2137156988572197079
```

## Browser configuration

HTTP rungs need only `curl`. Rendering rungs are optional and used when a page needs a browser:

| Mode | Behavior |
| --- | --- |
| no flag (`legacy`) | old behavior: Instagram may use sandboxed Chromium only |
| `--browser auto` | isolated Blood Browser container first, then sandboxed Chromium; used by Instagram and Threads |
| `--browser blood` | isolated Blood container only |
| `--browser chromium` | sandboxed Chromium only |
| `--browser none` | no browser rungs |

The Blood backend runs only through the pinned Docker image (`ghcr.io/context-dot-dev/blood-browser@sha256:b2609117...`) with a hardened container: read-only rootfs, no capabilities, 2 GB RAM, bounded PIDs, `--pull never`, minimal environment and a streaming 2 MB output cap. If Docker or the image is missing, the backend is skipped. Nothing is pulled or installed automatically, and the host `blood-browser` CLI is never used.

Ubuntu 23.10+ AppArmor blocks user namespaces for unpacked Chromium builds, so the Chromium rung fails cleanly with `No usable sandbox`. Use a distribution-packaged Chromium that ships a profile, or `--browser auto` with Docker. `scripts/chromium-sandbox-check.sh` is a read-only diagnosis; this project never asks you to run a browser as root or disable the sandbox.

The optional [webread router](integrations/webread.py) accepts HTTPS targets. An explicit backend reuses only its own cached results. `--no-cache` skips both reads and writes.

## Benchmarks

Historical Blood timings below used the standalone executable. Current benchmarks include container startup for Blood, so those timings are not directly comparable.

Measured on the development laptop (Ubuntu 26.04, i7-13650HX, 24 GB RAM); full tables, method and validator rules in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md). Scripts: [`benchmarks/bench2.py`](benchmarks/bench2.py) with predefined expectations in [`benchmarks/expected_content.json`](benchmarks/expected_content.json).

- Local micro-pages: Blood 5 to 9 ms and 15 to 20 MB RSS per page, `curl` 6 to 7 ms, crawl4ai 11 to 22 ms warm. Blood renders script-added DOM; `curl` does not.
- 43-URL sweep (5 rounds, timings only): median warm latency `curl` 902 ms, crawl4ai 841 ms, Blood 2585 ms. Its keyword-match column is **not** validated accuracy: the old matcher accepted login pages. Treat those ratio numbers as superseded.
- Blood is not always better: it failed on Instagram and Threads walls and peaked near 800 MB RSS on heavy pages. crawl4ai missed X, Bluesky and TikTok.
- Sandboxed unpacked Chromium did not start on this host (AppArmor), so no Chromium timings are claimed.

We publish no accuracy percentage without the validator that produced it.

## Limitations and security

- X reply text, Instagram comments, and login-gated networks are out of scope. See [`docs/SECURITY.md`](docs/SECURITY.md) for the trust model.
- Extracted text is untrusted input: do not feed it to a shell or an unbounded prompt.
- HTTP redirects are chased manually: max 5 hops, https only, same site family, private hosts rejected. Browser loads are limited to https platform hosts.
- Blood Browser has no independent security audit; keep it inside the Docker profile above.
- Tests: `python3 -m unittest discover -s tests` (offline tests). Verification gates and review scripts live in [`checks/`](checks/).

## Comparison

[Agent-Reach](https://github.com/Panniantong/Agent-Reach) covers more networks, including Chinese platforms, and uses logged-in browser sessions for some of them. agent-eyes is deliberately narrower: public posts only, no account, one file, one JSON shape. We have not published a side-by-side benchmark, so we make no relative speed or accuracy claim.

## Contributing and license

Issues and small focused pull requests are welcome. Keep `extract.py` a single standard-library file with no new required dependencies, and run the offline tests before opening a PR. New extraction sources need a validation rule and a fixture test.

[MIT](LICENSE)
