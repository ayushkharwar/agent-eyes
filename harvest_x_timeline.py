#!/usr/bin/env python3
"""Zero-auth X timeline, search and conversation harvester.

Timeline HTML comes from a static mirror cluster (teapawt.org / xitter.gq /
xitter.cf / nitter.gq serve identical bytes); per-tweet JSON comes from the
fxtwitter API. Mirror /handle/search is 403 - do not try it.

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
            return {t['id']: t for t in json.load(open(CACHE))}
        except Exception:  # noqa: BLE001
            pass
    return {}


def save_cache(d):
    ordered = sorted(d.values(), key=lambda t: t.get('date') or '', reverse=True)
    json.dump(ordered, open(CACHE, 'w'), ensure_ascii=False, indent=1)


def fetch_tweet(handle, tid):
    try:
        raw = http_get(f'https://api.fxtwitter.com/{handle}/status/{tid}', tries=2, timeout=15)
        t = (json.loads(raw) or {}).get('tweet')
        if not t:
            return None
        media = t.get('media') or {}
        videos = media.get('videos') or []
        return {
            'id': str(t.get('id', tid)),
            'url': t.get('url', f'https://x.com/{handle}/status/{tid}'),
            'date': t.get('created_at'),
            'text': t.get('text'),
            'likes': t.get('likes'),
            'views': t.get('views'),
            'replies': t.get('replies'),
            'retweets': t.get('retweets'),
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
    url = MIRRORS[0] + '/' + handle
    seen = []
    for p in range(max_pages):
        try:
            html = http_get(url)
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
        url = urllib.parse.urljoin(MIRRORS[0], nxt)
        time.sleep(0.4)
    for t in fetch_batch(handle, seen):
        cache[t['id']] = t
    save_cache(cache)
    print(f'cached {len(cache)} tweets -> {CACHE}')


def cmd_search(handle, kw):
    cache = load_cache()
    kwl = kw.lower()
    hits = [t for t in cache.values() if kwl in (t.get('text') or '').lower()]
    hits.sort(key=lambda t: t.get('date') or '', reverse=True)
    print(f'{len(hits)} matches for "{kw}" out of {len(cache)} cached:')
    for t in hits[:40]:
        txt = (t.get('text') or '').replace('\n', ' ')
        print(f"{t['date']} | likes={t['likes']} views={t['views']} | {t['id']} | {txt[:220]}")


def cmd_thread(handle, sid):
    try:
        html = http_get(f'{MIRRORS[0]}/{handle}/status/{sid}')
    except Exception as e:  # noqa: BLE001
        print('thread page failed:', e)
        return
    ids = list(dict.fromkeys(re.findall(r'/status/(\d{15,22})', html)))
    print(f'thread page has {len(ids)} status ids: {ids[:30]}')
    for t in fetch_batch(handle, ids[:35]):
        txt = (t.get('text') or '').replace('\n', ' ')
        print(f"{t['date']} | id={t['id']} | reply={t['is_reply']}({t['replying_to']}) | {txt[:260]}")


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