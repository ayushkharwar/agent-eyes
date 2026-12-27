<p align="center">
  <img src="assets/banner.svg" alt="agent-eyes banner" width="820">
</p>

<p align="center">
  <b>Zero-key, zero-login social post extraction for AI agents.</b><br>
  One Python file, 7 platforms, normalized JSON out. No accounts, no cookies, no paid APIs.
</p>

<p align="center">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-3fb950?style=flat-square">
  <img alt="python" src="https://img.shields.io/badge/python-3.10%2B-3776ab?style=flat-square">
  <img alt="platforms" src="https://img.shields.io/badge/platforms-7-2ea043?style=flat-square">
  <img alt="api keys" src="https://img.shields.io/badge/API%20keys-0-2ea043?style=flat-square">
  <img alt="logins" src="https://img.shields.io/badge/logins-0-2ea043?style=flat-square">
</p>

## What this is

`extract.py` turns any public post URL into one JSON schema: author, text, timestamp, metrics, media. Every platform walks a **fallback ladder of public endpoints** until one answers, and the output records which rung won in `source_method`. Fields that could not be fetched stay `null`. Nothing is invented.

```
post URL ──► platform detector ──► fallback ladder ──► normalized JSON
                                     │
   X          fxtwitter ─► vxtwitter ─► syndication ─► oembed
   Reddit     arctic-shift ─► old.reddit HTML ─► Wayback
   TikTok     tikwm
   Bluesky    public XRPC
   Threads    embed ─► Jina Reader
   Instagram  embed/captioned ─► headless Chrome --dump-dom
   YouTube    watch-page HTML
```

## Platform support

| Platform | Ladder (first hit wins) | Login | Returns |
|---|---|---|---|
| X / Twitter | fxtwitter, vxtwitter, syndication, oembed | **no** | text, author + followers, likes, replies, retweets, views, media URLs |
| Reddit | arctic-shift API, old.reddit HTML, Wayback; resolves `/r/x/s/` share links | **no** | title, body, author, score, comment count, image |
| TikTok | tikwm | **no** | caption, author, plays, likes, comments, watermark-free mp4 |
| Bluesky | public API (`public.api.bsky.app`) | **no** | text, author, likes, reposts, replies |
| Threads | embed, Jina Reader fallback | **no** | caption, likes, comments, views |
| Instagram | embed/captioned, headless Chrome fallback | **no** | caption, author, image + video URLs, comment count |
| YouTube | watch-page HTML | **no** | title, channel, views, description, date, thumbnail |

**Status, re-checked 2026-12-27.** X and YouTube returned `ok: true`. Reddit's upstream (arctic-shift) was answering `Technical difficulties` and old.reddit answered 403 from the test network that hour, so the Reddit rung is the flakiest of the seven. The full 7/7 sweep was green on 2026-09-01.

## Quickstart

```bash
python3 extract.py https://x.com/trending_repos/status/2137156988572197079 --pretty
```

Needs Python 3.10+ and `curl` on PATH. Instagram's last rung wants a local Chrome/Chromium: it checks `CHROME_BIN`, then a Playwright browser cache, then `chromium` / `google-chrome` on PATH.

### Output (real run, 2026-12-27)

```json
{
  "platform": "x",
  "url": "https://x.com/trending_repos/status/2137156988572197079",
  "id": "2137156988572197079",
  "author": {
    "handle": "trending_repos",
    "name": "Trending GitHub Repositories",
    "followers": 37780
  },
  "text": "Trending repository of the day ...",
  "created_at": "Sun Dec 27 12:01:47 +0000 2026",
  "metrics": { "likes": 56, "comments": 1, "shares": 1, "views": 2926 },
  "media": { "photos": [], "videos": [] },
  "source_method": "fxtwitter",
  "ok": true
}
```

## Harvest a whole X timeline (still no auth)

```bash
python3 harvest_x_timeline.py trending_repos timeline 25   # ~2 months back, cached to tweets.json
python3 harvest_x_timeline.py trending_repos search agent
python3 harvest_x_timeline.py trending_repos thread 2137156988572197079
```

Timeline HTML comes from a static mirror cluster (`teapawt.org`, `xitter.gq`, `nitter.gq`, same bytes), per-tweet JSON comes from the fxtwitter API. Cache is `tweets.json` in the current directory, so run each job from its own folder. The mirror's `/handle/search` endpoint is 403, do not bother.

## What it does NOT do

- X reply content and broadcasts: paid API or nothing
- Facebook, LinkedIn: no free path exists
- Instagram: comment count only, no comment text
- Login-gated platforms (Xiaohongshu, Bilibili, V2EX, Xueqiu, BOSS): out of scope by design. That is the trade: no account, no ban risk

## Compared with Agent-Reach

[Agent-Reach](https://github.com/Panniantong/Agent-Reach) (126,005 stars, Dec 2026) covers more, in the same way a heavier tool does. The difference is what it rides on.

| | **agent-eyes** | Agent-Reach |
|---|---|---|
| Install | copy one file | uv zip + node + opencli browser extension + CloakBrowser Chromium download |
| API keys | none | none for most channels; Groq / OpenAI key for speech to text |
| Account login | never | required for X, Reddit, XHS, IG, FB; cookies are copied into its own browser |
| X / Twitter | 4-rung public ladder | marked `experimental`; all 4 X actions shipped unverified in v1.6.3 (test login had expired) |
| Reddit | arctic-shift public API | login for search and subreddit |
| Chinese platforms | none | Bilibili, Xiaohongshu, V2EX, Xueqiu, BOSS Zhipin, Xiaoyuzhou |
| Ban risk | none, no account used | account risk is real: Xiaohongshu ban warning logged after 2 days of use (issue #498) |

Short version: if you want Bilibili or Xiaohongshu, use Agent-Reach. If you want X, Reddit, YouTube and friends without handing over a logged-in account, this is the lighter path.

## How this was verified

- 7/7 platforms returned `ok: true` on 2026-09-01
- X and YouTube re-tested green on 2026-12-27; the sample output above is from that run
- Reddit upstream was down at re-test time, noted in Status

## License

MIT
