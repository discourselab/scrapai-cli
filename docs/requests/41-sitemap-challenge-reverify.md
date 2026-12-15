# Change request: a Cloudflare challenge served for sitemap.xml is treated as a block

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-15)
- **Files:** `handlers/cloudflare_handler.py` — `_hybrid_fetch_async()`
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none.

## Problem

In hybrid mode, `_hybrid_fetch_async()` skipped the block check for any URL ending `robots.txt`, `sitemap.xml` or `.ico`. When the cookie-carrying HTTP fetch of a `…sitemap.xml` came back as a Cloudflare challenge, the challenge page was returned as the sitemap. `_fetch_with_http()` returns only the body, so the response was built with status 200; Scrapy then logged "Ignoring invalid sitemap" and nothing the sitemap listed was crawled. On one production site this happened on three runs in a row: the host was first verified through another URL, the sitemap index was fetched over HTTP and challenged, and the saved reject is a "Just a moment..." page (`cf_chl_opt`). Pages on the same host that hit the same challenge took the normal reverify path and were saved. Child sitemaps that do not end in `sitemap.xml` (`sitemap.xml?page=2`, `sitemap_index.xml`) were already checked.

## Change

- `sitemap.xml` is no longer exempt. A challenge served for it takes the existing path for blocked pages: hold, reverify once in the browser, and use the browser's render of that URL; still blocked after that fails the request with "Still blocked after reverify" instead of a silent sitemap reject.
- A body containing `<urlset` or `<sitemapindex` at a `sitemap.xml` URL is never treated as blocked, so a small real sitemap that mentions "cloudflare" (e.g. in a URL slug) does not trip the generic short-page check.
- `robots.txt` and `.ico` stay exempt.

## Behavior changes

- Only a `…sitemap.xml` fetch whose HTTP body is a challenge or block page changes: it now costs one browser reverify instead of being dropped. A real sitemap is returned as before, without a reverify.
- Not changed: the response status is still not carried into `_make_response`. Carrying it would change every page (non-2xx pages would be dropped by Scrapy) and recover nothing here.
- Known limit: the recovery works when the browser's render of the sitemap is the raw XML. If the browser returns an XSL-rendered HTML page for a styled sitemap, the sitemap is still rejected as before (separate bug, not covered here). The `<urlset`/`<sitemapindex` guard applies to the HTTP response only, not to the check after the reverify.

## Verification

Tests in `tests/unit/test_cloudflare_handler.py`, class `TestUtilityFileBlockCheck` (offline, made-up challenge body and sitemap):

- `test_challenged_sitemap_reverifies_and_returns_xml`: challenge over HTTP → one reverify → the browser's XML is returned. Fails on `main` (the challenge is returned).
- `test_real_sitemap_is_returned_without_reverify`
- `test_small_sitemap_naming_cloudflare_is_not_blocked`: the guard; fails if the guard is removed.
- `test_robots_txt_stays_exempt`
- End to end, offline: a real sitemap crawl (Scrapy engine, the sitemap spider, this handler, HTTP to a local server whose `sitemap.xml` answers the cookie leg with a challenge page; only the browser verify stubbed). Before the fix the sitemap is rejected and 0 pages are crawled; with it the sitemap is reverified and all 3 pages are scraped.

**Merge note:** request 29 (`pr/29-site-block-stop`) rewrites the lines directly after the `is_utility_file` line in `_hybrid_fetch_async()`, so the two conflict as text. Keep both: request 29's `transport_error` / `blocked` logic, with `blocked` also requiring `not is_sitemap_xml`. Its `if transport_error and is_utility_file: raise transport_error` must become `(is_utility_file or is_sitemap_xml)`, or a sitemap.xml transport failure goes to the browser fallback instead of being retried. With request 29 merged, a sitemap still blocked after the reverify raises `SiteBlockedError`.
