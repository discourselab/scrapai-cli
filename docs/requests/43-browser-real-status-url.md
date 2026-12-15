# Change request: browser and hybrid responses carry the real status and the final URL

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-15)
- **Files:** `handlers/cloudflare_handler.py` — `_make_response()`, `_verify_via_service()`, `_fetch_with_http()`; `utils/cf_browser.py` — `fetch()`, `_record_nav()`; `utils/browser_service.py` — `cf_verify` reply
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none.

## Problem

`_make_response()` wrapped every browser or hybrid fetch as HTTP 200 under the request URL. The browser service returned only the HTML, and the hybrid HTTP leg returned only `response.text`. So 404 and 429 pages were stored as content rows, and a link that redirected off-site was stored as an own-domain row holding the foreign page; the offsite filter never saw the foreign host, and that page's relative links were resolved against our domain.

## Change

- The browser lane records the current document's status (Navigation Timing `responseStatus`, else the `goto` response's) and `page.url` after each fetch; the `cf_verify` reply carries them as `status` and `url`.
- `_verify_via_service()` and `_fetch_with_http()` return the HTML as a `str` subclass carrying `.status` and `.url`, so the hybrid block and reverify logic is unchanged.
- `_make_response()` builds the response with the real status. When the fetch ended on another URL (compared as Scrapy's dupefilter does, `canonicalize_url`), it returns a 302 to that URL instead, so Scrapy's redirect, offsite and duplicate handling apply. A final URL that differs only by its fragment or by challenge-token query keys (`__cf_chl_*`, `bm-verify`) is not a redirect, and a 302 target has those keys removed.
- A service reply without `status`/`url` (a service started before this change) gives 200 under the request URL, as before.

## Behavior changes

- Non-2xx pages are dropped by Scrapy's HttpError middleware instead of being stored. A 404 is not retried. A 429 or 5xx is retried twice (Scrapy defaults; the repo does not override them), and 403, 429 and 503 also get one more try from `SmartProxyMiddleware` when a proxy is configured.
- A redirected URL costs one more fetch of its target when the target is on the site. An off-site target was already fetched once by the redirect; it is dropped without a second fetch.
- The browser service must be restarted before the browser half takes effect (the user decides when); the hybrid HTTP leg changes at the next crawl.
- Not covered: a URL that redirects to a PDF in browser mode still returns Chrome's PDF-viewer shell; that needs the raw bytes from the browser and stays a separate bug.

## Verification

Tests (offline, made-up pages and URLs): `tests/unit/test_cloudflare_handler.py` class `TestRealStatusAndFinalUrl` (404 kept, old service reply defaults to 200, hybrid HTTP leg keeps 429 and the final URL, off-site redirect becomes 302, fragment-only and challenge-token URLs are not redirects, a 302 target drops the token, a bare origin ending on `/` and a `?p=1` URL are not redirects); `tests/unit/test_browser_service.py::test_cf_verify_returns_status_and_final_url`; `tests/unit/test_cf_browser_lane.py::test_record_nav_*`. All but the old-reply guard fail on `main`.

## Merge note

Keep-both conflicts with the open PRs: in `handlers/cloudflare_handler.py`, `_Page`/`_page`/`_strip_tokens` go after PR 29's `SiteBlockedError`/`HttpTransportError` classes, and `_verify_via_service` keeps PR 17's reason handling and then returns `_page(resp["html"], resp.get("status"), resp.get("url"))`. In `utils/browser_service.py` (cf_verify), read `last_status`/`last_url` right after `lane.fetch`, before PR 40's PDF-button block. In `tests/unit/test_cloudflare_handler.py`, keep both test classes. After the merge, the `SiteBlockGuard` docstring line saying browser crawls report every page as 200 is stale.
