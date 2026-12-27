<p>
  <img src="assets/banner.svg" alt="agent-eyes converts a public post URL to JSON" width="880">
</p>

[`extract.py`](extract.py) gives AI agents one JSON format for public posts across **seven platforms**. One Python file, no API keys, accounts, cookies, or paid APIs.

## Quickstart

Copy `extract.py` and run it with **Python 3.10+** and **`curl`** on your `PATH`.

```bash
python3 extract.py https://x.com/trending_repos/status/2137156988572197079 --pretty
```

Run `python3 extract.py <url> --pretty` to get the author, text, timestamp, metrics, and media.

Check `ok` first. On success, `source_method` names the source that answered. Missing values stay `null` and empty media lists stay `[]`.

<details>
<summary>Example JSON from X (2026-12-27, post text shortened)</summary>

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

</details>

## Platform support

Sources are tried from left to right until one succeeds. No platform requires a login.

| Platform | Sources in order and available fields |
| --- | --- |
| X / Twitter | **fxtwitter → vxtwitter → syndication → oembed**<br>Text, author, followers, likes, replies, retweets, views, media URLs |
| Reddit | **arctic-shift API → old.reddit HTML → Wayback**<br>Title, body, author, score, comment count, image. Resolves `/r/x/s/` share links. |
| TikTok | **tikwm**<br>Caption, author, plays, likes, comments, watermark-free MP4 |
| Bluesky | **Public XRPC API** (`public.api.bsky.app`)<br>Text, author, likes, reposts, replies |
| Threads | **Embed → Jina Reader**<br>Caption, likes, comments, views |
| Instagram | **embed/captioned → headless Chrome**<br>Caption, author, image and video URLs, comment count |
| YouTube | **Watch-page HTML**<br>Title, channel, views, description, date, thumbnail |

**Instagram fallback** uses local Chrome or Chromium with `--dump-dom`. It checks `CHROME_BIN`, then the Playwright browser cache, then `PATH` (`google-chrome`, `chromium`, `chromium-browser`, `chrome`, in that order).

### Status

- **2026-12-27** · X and YouTube returned `ok: true`. Reddit’s arctic-shift upstream was down (`Technical difficulties`). old.reddit returned HTTP 403 from the test network during the same check.
- **2026-09-01** · All seven platforms (7/7) returned `ok: true`.

## X timelines and threads

[`harvest_x_timeline.py`](harvest_x_timeline.py) works without login. Run `timeline` first to populate `tweets.json` in the current directory. The 25-page example covered roughly two months for this account.

```bash
python3 harvest_x_timeline.py trending_repos timeline 25
python3 harvest_x_timeline.py trending_repos search agent
python3 harvest_x_timeline.py trending_repos thread 2137156988572197079
```

**Use a separate directory per job.** `search` reads the entire cache, even when you pass a handle. The mirror’s `/handle/search` endpoint returned HTTP 403.

The static mirrors (`teapawt.org`, `xitter.gq`, `nitter.gq`) serve identical timeline HTML. The fxtwitter API supplies individual posts as JSON.

## Limits

- X reply text and broadcasts require paid API access.
- Instagram returns a comment count only. Comment text is unavailable.
- Facebook and LinkedIn have no supported free extraction path here.
- Login-gated sources such as Xiaohongshu, Bilibili, V2EX, Xueqiu, and BOSS are out of scope.

## Compared with Agent-Reach

[Agent-Reach](https://github.com/Panniantong/Agent-Reach) (126,005 stars as of December 2026) covers more platforms, including Bilibili and Xiaohongshu. agent-eyes focuses on public posts without a logged-in account.

<details>
<summary>Compare setup, account requirements, and coverage</summary>

| | agent-eyes | Agent-Reach |
| --- | --- | --- |
| Install | Copy one file | uv zip, Node, opencli browser extension, CloakBrowser Chromium download |
| API keys | None | None for most channels. Speech to text needs a Groq or OpenAI key. |
| Login | None | X, Reddit, XHS, Instagram, Facebook. Copies cookies into its own browser. |
| X / Twitter | 4 public sources | Experimental. All 4 actions shipped unverified in v1.6.3 because the test login expired. |
| Reddit | Public arctic-shift API | Login for search and subreddit access |
| Chinese platforms | None | Bilibili, Xiaohongshu, V2EX, Xueqiu, BOSS Zhipin, Xiaoyuzhou |
| Account ban risk | None, no account used | Xiaohongshu ban warning reported after 2 days of use ([#498](https://github.com/Panniantong/Agent-Reach/issues/498)) |

</details>

## License

[MIT](LICENSE)
