# Output schema

Every platform returns the same keys.

| Field | Type | Meaning |
| --- | --- | --- |
| `platform` | string | `x`, `instagram`, `threads`, `tiktok`, `bluesky`, `reddit`, `youtube`, or `unknown` |
| `url` | string | Resolved URL that was extracted |
| `id` | string or null | Platform post ID |
| `author.handle` | string or null | Account handle, without `@` |
| `author.name` | string or null | Display name |
| `author.followers` | int or null | Follower count |
| `text` | string or null | Post body, caption, description, or selftext. For YouTube, the title is used only when no description exists |
| `created_at` | string or null | ISO 8601 UTC (for example `2026-12-27T12:01:47Z`), date-only (`2026-12-27`), or null |
| `metrics.likes` | int or null | Likes or upvotes |
| `metrics.comments` | int or null | Comments or replies |
| `metrics.shares` | int or null | Reposts, retweets, or shares |
| `metrics.views` | int or null | Views or plays |
| `media.photos` | list of strings | Photo URLs. Empty list when none |
| `media.videos` | list of strings | Video URLs. Empty list when none |
| `source_method` | string or null | Rung that produced the result (for example `fxtwitter`, `wayback`, `jina(threads)`) |
| `reason` | string or null | Short machine-readable cause when `ok` is false (for example `removed: instagram reports the post link is gone`). Added 2026-12-28 |
| `ok` | boolean | True only when validated content exists |

## Rules

- Never fabricate a value. Missing data stays `null`.
- `ok: true` requires `text` or at least one media URL. There are no exceptions.
- A removed Instagram post returns `ok: false`, `source_method: "ig-embed(REMOVED)"`, `id: <shortcode>`, and `reason: "removed: ..."`. Callers that treated `ig-embed(REMOVED)` as success must check `ok` instead.
- Abbreviated counts (`1.2K`, `3M`, `1,234`) are normalized to integers.
- `created_at` converts source offsets to UTC. A source with only a date stays date-only. A naive timestamp does not get an invented timezone. Relative ages such as Threads `15h` stay `null`.

## Compatibility note (2026-12-28)

- New key `reason` (string or null) on every result.
- Removed Instagram posts changed from `ok: true` to `ok: false` with a `reason`.

## Compatibility note (2026-12-27)

- `created_at` changed from the raw source string to ISO 8601 UTC.
- `metrics` values changed to `int` or `null` on every platform.
- Bluesky `views` is `null`.
