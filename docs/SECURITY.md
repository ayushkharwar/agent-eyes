# Security

## Extracted content is untrusted

Post text, Markdown, and HTML from a network response are untrusted data. Do not pass them to a shell, a prompt without boundaries, or an interpreter. Treat them as data only. This also applies to agent use: indirect prompt injection can hide inside a post.

## Network

- Platform detectors parse the URL with `urllib.parse.urlsplit` and match the exact hostname family plus the path shape. Substring tricks such as `x.com.evil.test` or a query that contains a post URL are rejected.
- `http()` never lets curl follow redirects. It chases them manually, up to 5 hops. Every hop must be `https`, must not resolve to a private/loopback/link-local literal, and must stay in the same site family as the requesting page (`_redirect_allowed`). http inputs are limited to `http,https`.
- HTTP bodies use a streaming 4 MB cap (`--max-filesize` plus a killed reader); transport failures return status 0 and are never reported as 200.
- Share-link resolution validates every hop: `https` only, max 5 hops, and only the expected domain family (Reddit, TikTok).
- Browser loads are restricted to `https` URLs on the platform hosts that need rendering (Instagram, Threads) and never to private literals.
- No API keys, cookies, or account credentials are used or needed.

## Browser isolation

The browser backend is optional. The no-flag default (`legacy`) touches Chromium only for Instagram; `--browser none` disables every browser rung.

- Chromium runs with its sandbox enabled. `--no-sandbox` is never used. Each run gets a temporary `--user-data-dir` removed afterwards, a minimal child environment (PATH, HOME, LANG only), and a streaming 2 MB stdout cap that kills the process on overflow or timeout.
- If sandboxed Chromium cannot start, the rung fails. The code never disables the sandbox automatically. On Ubuntu 23.10+ AppArmor blocks user namespaces of unpacked binaries; use a distribution-packaged Chromium with a shipped profile. `scripts/chromium-sandbox-check.sh` is diagnostics only: no root, no policy edits, no binary execution.
- Blood Browser runs only inside the pinned Docker image (below) with a hardened container, a streaming 2 MB stdout cap, and a minimal child environment. The host `blood-browser` CLI is never used. If Docker or the image is missing the backend is skipped, so `auto` falls through to sandboxed Chromium and `blood` fails cleanly. Measured 2026-12-28 on this host: hardened one-shot render worked (0.93 s for example.com); requests to `169.254.169.254`, the host bridge `172.17.0.1:3003`, and container loopback all failed; CDP on `--host 0.0.0.0` inside the container published to `127.0.0.1:9222` only, returned 401 without the bearer token and 200 with it.

```sh
docker run --rm --init --pull never --user 65534:65534 --read-only   --tmpfs /tmp:rw,noexec,nosuid,size=64m --cap-drop ALL   --security-opt no-new-privileges:true --pids-limit 256 --memory 2g --cpus 2   ghcr.io/context-dot-dev/blood-browser@sha256:b2609117db52e51d5149769e731c3937977ecd3459712d0cb231cca81b8806c2 markdown --main-only URL
```

For CDP add `-p 127.0.0.1:9222:9222 -e BLOOD_BROWSER_TOKEN=<secret>` and serve with `serve --cdp --port 9222 --host 0.0.0.0`. Never publish the port beyond `127.0.0.1`.

## Limits

- Request timeouts: 20 s default (`http`), 30 s for Wayback and Jina, 25 s for the Blood container, 25 s for the Chromium subprocess. Every subprocess runs through `_run_bounded`, which enforces wall time and output size while streaming.
- Response body: HTTP cap 4 MB; rendered pages cap 2 MB; both checked while reading.
- Privileged policy changes: none. The repository ships no root helper. `scripts/chromium-sandbox-check.sh` is read-only diagnostics.
- The JSON field `reason` can give context when `ok` is false (for example a removed Instagram post). It may be null.

## Reporting

Open an issue with the affected URL class, the command, and the observed JSON.
