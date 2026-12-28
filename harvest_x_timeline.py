#!/usr/bin/env python3
"""Zero-auth X timeline, search and conversation harvester.

Timeline HTML comes from a static mirror cluster (teapawt.org / xitter.gq /
xitter.cf / nitter.gq serve identical bytes); per-tweet JSON comes from the
fxtwitter API. Mirror /handle/search is 403 - do not try it.

Each cached record stores `handle` (the actual post author screen_name,
lowercased, no @) when fxtwitter supplies it, else the requested timeline
handle, plus `timeline_handle` (the requested timeline handle). `search`
only returns records whose `handle` or `timeline_handle` matches the
requested handle; legacy records without either field fall back to parsing
the handle from their URL (x.com/<handle>/status/...).

Usage:
  python3 harvest_x_timeline.py <handle> timeline [max_pages=8]
  python3 harvest_x_timeline.py <handle> search <keyword>
  python3 harvest_x_timeline.py <handle> thread <status_id>

Cache: tweets.json next to this script's CWD (run from a per-job directory so
parallel workers never share a cache).
"""
import sys, os, re, json, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

HERE = os.getcwd()
CACHE = os.path.join(HERE, 'tweets.json')
UA = ('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
MIRRORS = ['https://www.teapawt.org', 'https://www.xitter.gq', 'https://www.nitter.gq']


def http_get(url, tries=3, timeout=18):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode('utf-8', 'replace')
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.8 * (i + 1))
    raise last


def load_cache():
    if os.path.exists(CACHE):
        try:
            with open(CACHE, encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, list):
                return {t['id']: t for t in data if isinstance(t, dict) and t.get('id')}
        except Exception:  # noqa: BLE001
            # keep the damaged file as evidence; never silently overwrite it later
            try:
                os.replace(CACHE, CACHE + '.corrupt-' + str(int(time.time())))
            except OSError:
                pass
    return {}


def save_cache(d):
    ordered = sorted(d.values(), key=lambda t: t.get('date') or '', reverse=True)
    tmp = CACHE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(ordered, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CACHE)


def mirror_get(path, tries=3, timeout=18):
    """Fetch a path from the static mirror cluster; the first mirror that answers wins.
    Returns (html, base_url_used)."""
    if path.startswith('http'):
        parts = urllib.parse.urlsplit(path)
        path = parts.path + ('?' + parts.query if parts.query else '')
    if not path.startswith('/'):
        path = '/' + path
    last = None
    for base in MIRRORS:
        try:
            return http_get(base + path, tries=tries, timeout=timeout), base
        except Exception as e:  # noqa: BLE001
            last = e
    raise last


def _clean_out(s):
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', ' ', s or '').replace('\n', ' ')


def _norm_handle(handle):
    if not isinstance(handle, str):
        return None
    h = handle.strip().lstrip('@').lower()
    return h or None


def _handle_from_url(url):
    if not isinstance(url, str):
        return None
    m = re.search(r'https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]+)/status/', url)
    return _norm_handle(m.group(1)) if m else None


def fetch_tweet(handle, tid):
    requested = _norm_handle(handle)
    try:
        raw = http_get(f'https://api.fxtwitter.com/{handle}/status/{tid}', tries=2, timeout=15)
        t = (json.loads(raw) or {}).get('tweet')
        if not t:
            return None
        media = t.get('media') or {}
        videos = media.get('videos') or []
        author = t.get('author') if isinstance(t.get('author'), dict) else {}
        actual = _norm_handle(author.get('screen_name')) or requested
        return {
            'id': str(t.get('id', tid)),
            'url': t.get('url', f'https://x.com/{handle}/status/{tid}'),
            'date': t.get('created_at'),
            'text': t.get('text'),
            'likes': t.get('likes'),
            'views': t.get('views'),
            'replies': t.get('replies'),
            'retweets': t.get('retweets'),
            'handle': actual,
            'timeline_handle': requested,
            'is_reply': bool(t.get('replying_to') or t.get('in_reply_to')),
            'replying_to': t.get('replying_to') or t.get('in_reply_to'),
            'is_quote': bool(t.get('quote')),
            'has_video': bool(videos),
            'video_url': videos[0].get('url') if videos else None,
            'video_duration': videos[0].get('duration') if videos else None,
        }
    except Exception:  # noqa: BLE001
        return None


def fetch_batch(handle, ids):
    out = []
    with ThreadPoolExecutor(max_workers=5) as ex:
        for r in ex.map(lambda i: fetch_tweet(handle, i), ids):
            if r:
                out.append(r)
    return out


def cmd_timeline(handle, max_pages):
    cache = load_cache()
    base = MIRRORS[0]
    path = '/' + handle
    seen = []
    for p in range(max_pages):
        try:
            html, base = mirror_get(path)
        except Exception as e:  # noqa: BLE001
            print(f'page {p} fetch failed: {e}')
            break
        ids = sorted(set(re.findall(r'/status/(\d{15,22})', html)))
        new = [i for i in ids if i not in seen]
        seen.extend(new)
        nxt = None
        for h in re.findall(r'href="([^"]*cursor=[^"]+)"', html):
            if handle in h or h.startswith('?') or h.startswith('/'):
                nxt = h.replace('&amp;', '&')
                break
        print(f'page {p + 1}: {len(ids)} ids, {len(new)} new (total {len(seen)})')
        if not nxt:
            break
        url = urllib.parse.urljoin(base, nxt)
        path = url[len(base):] if url.startswith(base) else url
        time.sleep(0.4)
    for t in fetch_batch(handle, seen):
        cache[t['id']] = t
    save_cache(cache)
    print(f'cached {len(cache)} tweets -> {CACHE}')


def _record_matches(t, req):
    if not req:
        return False
    vals = []
    for key in ('handle', 'timeline_handle'):
        v = _norm_handle(t.get(key))
        if v:
            vals.append(v)
    if not vals:
        v = _handle_from_url(t.get('url'))
        if v:
            vals.append(v)
    return req in vals


def cmd_search(handle, kw):
    req = _norm_handle(handle)
    cache = load_cache()
    kwl = kw.lower()
    hits = [t for t in cache.values()
            if _record_matches(t, req) and kwl in (t.get('text') or '').lower()]
    hits.sort(key=lambda t: t.get('date') or '', reverse=True)
    print(f'{len(hits)} matches for "{kw}" out of {len(cache)} cached:')
    for t in hits[:40]:
        txt = _clean_out(t.get('text'))[:220]
        print(f"{t.get('date')} | likes={t.get('likes')} views={t.get('views')} | {t.get('id')} | {txt}")
    return hits


def cmd_thread(handle, sid):
    try:
        html, _ = mirror_get(f'/{handle}/status/{sid}')
    except Exception as e:  # noqa: BLE001
        print('thread page failed:', e)
        return
    ids = list(dict.fromkeys(re.findall(r'/status/(\d{15,22})', html)))
    print(f'thread page has {len(ids)} status ids: {ids[:30]}')
    for t in fetch_batch(handle, ids[:35]):
        txt = _clean_out(t.get('text'))[:260]
        print(f"{t.get('date')} | id={t.get('id')} | reply={t.get('is_reply')}({t.get('replying_to')}) | {txt}")


if __name__ == '__main__':
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    handle = sys.argv[1].lstrip('@')
    cmd = sys.argv[2]
    if cmd == 'timeline':
        cmd_timeline(handle, int(sys.argv[3]) if len(sys.argv) > 3 else 8)
    elif cmd == 'search':
        cmd_search(handle, sys.argv[3])
    elif cmd == 'thread':
        cmd_thread(handle, sys.argv[3])
    else:
        print(__doc__)
