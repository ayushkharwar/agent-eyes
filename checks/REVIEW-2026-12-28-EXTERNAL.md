# Agent Eyes release review

28 December 2026 • Uploaded snapshot labeled d1b4e0d • Hold release pending fixes

The supplied extract.py, harvest_x_timeline.py and README.md match the three SHA-256 entries in MANIFEST.txt. The archive contains no Git history, Hermes webread.py, or separate 15- and 39-check gate scripts. This review covers the supplied files. It does not certify the local commit, Hermes routing, the Ubuntu host, or Docker configuration. No privileged commands were executed and no live social sites were contacted.

## Reproduce

Extract this folder alongside the repository and run from the repository root with Python 3.12. Adjust the path to the review folder if needed.

```sh
python3 -m unittest discover -s tests
python3 ../agent-eyes-checks/test_agent_eyes_review.py
python3 ../agent-eyes-checks/check_benchmarks.py
```

All 66 bundled tests passed on Python 3.12.16. I also ran curl against a local HTTP server. The real http() preserved 200, 403, 404, 429 and 500. The additional suite has two passing controls, six reproducible failures and one proposed contract change. Expect seven failures on this snapshot. The checks use synthetic inputs to isolate behavior. They do not estimate failure rates on live websites.

## Fix first

1. Withdraw the sudo recommendation in README.md and docs/BENCHMARKS.md. The script discovers paths through HOME and CHROME_BIN, which may differ under sudo. It then starts discovered binaries as root at lines 62–67. A browser executable under a user's control must never be launched this way. The script reports a successful load even if the parser fails. Removal deletes the profile before trying to unload it and suppresses errors. Prefer a supported system browser with a matching packaged profile. Verify browser startup as the ordinary user. Keep global protections enabled. Leave any privileged policy changes for separate review.
2. Keep Blood out of automatic routing until isolation is enforced. In extract.py lines 291–329, Blood is a local executable with a temporary HOME. It inherits the rest of the parent environment. A mock launch preserved a harmless test environment marker. No credential disclosure was observed. The Docker example is separate. Use a verified isolated launcher with minimal environment and restricted network access, or skip the backend. Exercise both extract.py and Hermes webread.py when isolation is unavailable. Check output limits while streaming. The current code checks size after capturing the output. Apply time and size limits to HTTP too.
3. Validate the parsed hostname and platform path before routing. Several detectors use substring matching. Restrict every redirect to permitted destinations before following it. The general curl helper limits protocols and hop count but does not validate destination hosts. Apply equivalent network restrictions to browser loads as well.

## Fix and retest with the supplied cases

| Source | Observed behavior | Expected behavior |
| --- | --- | --- |
| extract.py 318–329, 549–581 | Blood returns a login form and Chromium is skipped | Continue to a valid sandboxed backend after rejecting a page |
| 549–581 | A 200 loading shell prevents fallback | Validate content before ending the fallback sequence |
| 147–159, 577–581 | A caption starting with “Error handling in Python” disappears | Preserve real captions |
| 112–145, 935–957 | A valid YouTube tutorial about 403 Forbidden is rejected | Use structured video identity and playability alongside title checks |
| 613–629, 665–680 | A footer containing Privacy Policy and Terms of Service becomes the post | Require post-specific evidence |
| 857–891 | An unrelated Reddit result is labeled with the requested ID | Reject mismatched IDs and continue |
| 564–567, 1047–1049 | A removed Instagram post has ok=true without content | Proposed change to ok=false with a removal reason. Update docs/SCHEMA.md and the existing test deliberately |

## Correct the benchmarks

All 747 records reconcile. There are 645 engine measurements, 90 old/new comparisons and 12 concurrency rows. For 215 paired URL-rounds the keyword counts are 196 for curl, 146 for Crawl4AI and 156 for Blood. The union of Crawl4AI and Blood gives 191 hits, including 45 additional Blood-only matches. This is a simulated combination. The benchmark does not execute the Hermes router.

- In benchmarks/bench2.py lines 68–85, any URL keyword plus 300 characters can qualify. The attached script demonstrates a login page scoring as a hit. Predefine expected content per URL, reject walls, verify post IDs and distinguish valid media from decorative images.
- Simulating sequential fallback gives 2,935.9 ms median including misses and 1,489.9 ms for hits alone. I could not reproduce 2,008 ms. Measure the actual router including time spent on failed attempts. Label trial one and later trials accurately since cache state was not controlled.
- The auto sample repeats three URLs five times. Ten of fifteen records have no text. Those may be valid media posts, but the data contains no media counts or precise backend identity. Direct Markdown and embed HTML use different pages and formats. Log the selected backend, validation reason, verified media count and elapsed time.
- Five workers was fastest in one 11-URL batch. Repeat with randomized ordering before choosing a default.
- bench2.py lines 126–130 expect a missing extract_old.py and a nested agent-eyes/agent-eyes/extract.py when run in this tree. Use explicit baseline and candidate paths. Fail clearly if either is missing. Separate outputs by run ID to prevent appended data mixing runs. Include the auto-mode driver and sanitized Hermes router in the next review package.

## Handoff for Hermes

Patch the release blockers locally. Preserve the existing checks and document intentional schema changes. Run the original suite and the new checks, then return a focused diff, test output, sanitized router source and corrected benchmark claims. Do not use sudo, alter system policy, publish, or push. A fresh broad benchmark can wait until the scoring checks are fixed.

## Reference documentation

- [Chromium on AppArmor user namespaces](https://chromium.googlesource.com/chromium/src/+/main/docs/security/apparmor-userns-restrictions.md)
- [Blood Browser security guidance](https://github.com/context-dot-dev/blood-browser/blob/main/SECURITY.md)
