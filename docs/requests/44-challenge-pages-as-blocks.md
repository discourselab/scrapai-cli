# Change request: challenge and proof-of-work pages are blocks, in browser_only too

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-15)
- **Files:** `handlers/cloudflare_handler.py` — `_browser_only_fetch_async()`, `_reverify()`, `_verify_via_service()`, `_is_blocked()`; `utils/browser_service.py` — `cf_verify`, new `_challenged()`; `utils/cf_browser.py` — challenge titles moved to `CHALLENGE_TITLES` / `is_challenge_title()`
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none.

## Problem

**browser_only stored challenge pages as content.** `_browser_only_fetch_async()` returned whatever the browser service rendered and never called `_is_blocked()`. One production crawl saved 1,340 rows titled "Just a moment..." with the body "Performing security verification", spread over every section of the site.

**A clearance that expired was never solved again.** The service's lane runs `verify_cloudflare()` only until it has passed once (`cf_verified`); every later navigation reuses the page and captures whatever it shows after 2 s. On another site the clearance expired about 30 minutes into the crawl, at both a 1 s and a 5 s delay, and from then on every page was the challenge: listings carried no links, so discovery stopped and the crawl "finished" with about 70 of some 1,500 pages. Hybrid's reverify goes through the same lane, so it got the same challenge back and failed the page.

**Proof-of-work interstitials were not blocks.** `_is_blocked()` matched "Checking your browser" only next to "cloudflare". An nginx hashcash page (title "Checking your browser...") and a hosting CDN's page (`/hcdn-cgi/jschallenge`, title "Checking your browser before accessing. Just a moment...") name neither, so hybrid saved them as rows too.

## Change

- `_is_blocked()`: a page whose title starts with "checking your browser" is a block (attributes on `<title>` and leading whitespace allowed).
- browser_only: a blocked page (robots.txt, sitemap.xml and .ico exempt, as in hybrid) is re-solved once with `reverify=True`. If it is still blocked, the page fails with the same error hybrid raises in that case.
- Hybrid's `_reverify()` passes `reverify=True` when it follows a block; a host's first verify does not.
- `cf_verify` in the browser service, on `reverify`: it fetches as usual. A lane that was never verified (new, evicted, service restarted) verifies inside `fetch()`, proxy escalation included, as on `main`. If a verified lane's page still has a challenge title, its clearance expired: the service calls `verify_cloudflare()`, which waits out the challenge or proof-of-work, and fetches once more. That call is direct, so a failed re-solve fails that request only: it never reaches the escalation that closes and relaunches the shared browser, and the lane stays marked verified.
- The browser's challenge titles move unchanged into `CHALLENGE_TITLES`, so `verify_cloudflare()` and the service use one list.

## Behavior changes

- A challenge page in browser_only now costs one re-solve instead of becoming a row; when that fails, the page fails instead of being stored.
- Lanes are keyed by domain and shared by every crawl of that domain, so a re-solve renews the clearance for all of them. Other domains' lanes are untouched.
- A re-solve runs under the same per-domain navigation lock as every other navigation to that domain, so it never runs alongside another fetch of the site. Like hybrid's reverify, it follows the blocked page within the same download, with no `DOWNLOAD_DELAY` in between: a lane that still has a valid clearance costs one navigation, as before; an expired one costs the solve plus one more fetch.
- The same loose rule as hybrid now applies to browser_only: a page under 5,000 bytes that names Cloudflare is a block.
- **Restart needed:** the service-side part takes effect only after the browser service restarts (the operator decides when). Until then a re-solve request reuses the page as before, and a page still challenged fails instead of being stored.

## Verification

Offline tests with made-up fixtures (`site01.example`):

- `tests/unit/test_cloudflare_handler.py`: `test_detects_hashcash_pow_interstitial`, `test_detects_hosting_cdn_pow_page`, `test_detects_checking_browser_title_with_attributes`, `test_article_mentioning_checking_your_browser_not_blocked`; `TestBrowserOnlyReverify`: `test_challenge_is_reverified_and_real_page_returned`, `test_still_challenged_after_reverify_raises`, `test_hybrid_reverify_asks_the_service_to_resolve`.
- `tests/unit/test_browser_service.py`: `test_reverify_on_valid_lane_costs_one_fetch`, `test_reverify_on_unverified_lane_goes_through_fetch`, `test_reverify_resolves_a_challenged_lane_then_fetches`, `test_reverify_failure_fails_only_this_request`, `test_challenge_without_reverify_is_not_resolved`.
- Eight of them fail on `main`; the others guard behaviour that must not change. Two existing fakes of `_verify_via_service` take the new keyword.

## Merge notes

- Request 29: the browser_only "Still blocked after reverify" raise becomes `SiteBlockedError`, as hybrid's does there, so it counts toward the site-block stop.
- Request 33: adds the haphash title line next to the new title line in `_is_blocked()` (keep both), and "verifying connection" to the browser's title list, which now lives in `CHALLENGE_TITLES`: add it there.
- Request 30: its `cf_verify` reports `lane.last_error` when a fetch fails. The reverify failure should report it too (`lane.last_error or "reverify failed"`), so a challenge the browser cannot pass is reported as the site's doing. Request 40 adds `import re` to the handler (keep one) and edits lines after the fetch.
