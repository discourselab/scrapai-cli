# Change request: render only the challenged pages in the browser

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-16)
- **Files:** `middlewares.py` — `ChallengePageMiddleware` (render path); `utils/browser_service.py` — `_render_on_challenge()`, `_render_on_lane()`, `_open_reserved_lane()`, `handle_request()`, `_run()`; `utils/lane_pool.py` — new `ReservedLane`; `utils/cf_browser.py` — `verify_cloudflare()`, `verify_budget`, `launched_proxy`; `handlers/cloudflare_handler.py` — new `service_payload()`; `docs/cloudflare.md`, `docs/browser-service.md`
- **Type:** feature (new spider setting `BROWSER_ON_CHALLENGE`)
- **Requested by:** @MirjamOdile
- **Depends on:** request 47 (`challenge_vendor()`, `ChallengePageMiddleware`)
- **Docs made wrong:** none (the two docs above gain the setting).

## Problem

A spider that gets every page over plain HTTP or curl_cffi except a few challenged ones can only reach those pages by switching the whole spider to the Cloudflare handler (`CLOUDFLARE_ENABLED`). The whole crawl then runs as a browser crawl, with a browser verify per host up front, and (where crawls are queued in a browser group) holds a browser slot for its full length. Example: a government site served 6 pages as an AWS WAF CAPTCHA (HTTP 405) to plain HTTP and curl_cffi; the rest of the site worked over plain HTTP. With request 47 those pages are recognised and dropped; there was no way to fetch just them in the browser.

## Change

- New spider setting `BROWSER_ON_CHALLENGE` (default off). The spider keeps its transport; nothing in `cli/crawl.py` reads the setting, so the crawl is not a browser crawl.
- `ChallengePageMiddleware`, with the setting on: a response that `challenge_vendor()` recognises, whatever its status (AWS WAF serves 405), is sent once to the browser service (`cf_verify` with `on_challenge` and `reverify`); the rendered page replaces it (status and final URL as the service reports them, `HtmlResponse`, flag `browser_on_challenge`) and goes through the rest of the chain like any response. A render that fails, times out, finds the service down and unstartable, or is still a challenge is dropped exactly as request 47 drops it (`challenge/<vendor>`). No retry, no second request.
  - Returned as a coroutine that Scrapy's middleware manager awaits; the blocking socket call runs in `asyncio.to_thread` (the asyncio loop's executor, never Twisted's thread pool), so the reactor never blocks. If the service is down, the first render starts it (`browser_client.ensure_running`); if that fails, later renders of the crawl fail at once instead of trying again. A render is never retried.
  - Politeness: per site (Scrapy download slot key), renders run one at a time and each waits until max(`DOWNLOAD_DELAY`, the slot's delay) has passed since the site's last download or render. While a render runs, the slot's `lastseen` (monotonic, as Scrapy's) is refreshed every second, so no download of the site starts until that delay after the render ends. A render loads the page's subresources like any browser visit.
  - Stats: `browser_on_challenge/rendered`, `/failed`, `/refused`. An unexpected error from the service call (e.g. a truncated reply) or a reply that is not a JSON object counts as a failed render.
  - Refused (logged, counted, then request 47's behaviour): URLs with a document extension (`.pdf`, office files, `.json`, `.txt`, archives, …; sitemaps and robots files already pass through 47's middleware untouched), and proxied requests — `PROXY_FROM_START`, `PROXY_TYPE` other than `auto`/`none`, or a request whose `meta['proxy']` is set (the service renders from our own IP; it never switches proxy per site). With `PROXY_TYPE` auto and a proxy configured, a site's first 403/429/503 sends its later requests via the proxy, so that site's challenges are no longer rendered.
  - Ignored: under `CLOUDFLARE_ENABLED` / `BROWSER_ENABLED` (the Cloudflare handler renders itself), and on a `SESSION` spider (warning).
  - The setting is read on first use: a spider's own settings reach `crawler.settings` after the middlewares are built.
- Browser service: a `cf_verify` with `on_challenge` goes to ONE reserved lane, a `ReservedLane` outside `LanePool` — opened lazily with `attach_lane()` (never lane 0, the parent), never handed to regular requests, never evicted, reopened when its tab is closed or its browser was relaunched, closed at shutdown after the render under way. Regular requests never reach it. Pool: `--pool` regular lanes + 1.
  - A service whose browser runs via a proxy (`--proxy-type` other than `auto`/`none`, or escalated, also once the proxy chain is exhausted) refuses these renders: they must come from our own IP. Checked on arrival, again when the render's turn comes, and once more after the lane is opened, since lane 0 may escalate meanwhile.
  - An `asyncio.Lock` is held across the whole render (fetch → challenge check → status/URL read), so two sites on the lane never cross; waiters are served first in, first out. At most 8 renders wait; more are refused (`reserved lane busy`).
  - A request whose client disconnected while queued (it timed out after `RENDER_TIMEOUT`, 300 s) is skipped (`client gone`): the service watches the connection for EOF.
  - The lane is marked verified so `fetch()` never verifies or escalates (relaunches the shared browser) by itself. Each render checks the fetched page with `challenge_vendor()`; on a challenge it calls `verify_cloudflare()` once and fetches again; a failed solve fails this render only. Whole render bounded at 90 s (a cut-off render leaves the tab on `about:blank`); the solve on this lane at 45 s (`verify_budget`; the pool's lanes keep 120 s). Status and final URL are cleared before each fetch, so one site's values are never reported for another.
  - Cookies stay in the shared browser context (kept per domain), as for the pool's lanes.
  - Known limit: the reserved tab shares the browser context and does not take the pool's per-site navigation lock, so a render and a pool verify of the same site may solve its challenge at the same time.
- `verify_cloudflare()` on the reserved lane (`all_vendors`) also treats a page `challenge_vendor()` recognises as still challenged (an AWS WAF page titled "Human Verification" was taken as passed). The pool's lanes are unchanged: there a failed verify escalates through the proxy chain, which another vendor's page must not start.
- `handlers/cloudflare_handler.service_payload()` builds the `cf_verify` fields from a spider's settings (URL, session, `CF_WAIT_SELECTOR`, `CF_WAIT_TIMEOUT`); `_verify_via_service` and the render both use it. The render sends no session.

Not included: a render redirect chain through Scrapy's `RedirectMiddleware` (the browser follows redirects itself and reports the final URL); renders via a proxy; `SESSION` spiders.

## Verification

- `tests/unit/test_browser_on_challenge.py`, 46 cases. Middleware: setting off keeps 47's behaviour; a 405 challenge is rendered once and the page reaches the spider with the service's status and URL; payload (`on_challenge`, `reverify`, no session, client timeout); render off the reactor thread and off Twisted's pool; still challenged → dropped + counted; service error, no answer, an exception or a non-object reply from the service call → dropped, one request only; service down and unstartable → dropped, no request; normal page untouched; PDF/office URL refused; three proxy cases refused; SESSION ignored with warning; Cloudflare-handler spiders never render; per-site spacing from the slot delay and from the last render, on Scrapy's monotonic clock; the slot is held while a render runs; a service that cannot start is tried once per crawl; the coroutine through Scrapy's `DownloaderMiddlewareManager` (render and drop). Service: on-challenge requests use only the reserved lane and regular ones never do; two sites at once never overlap, keep FIFO order and get their own status/URL/page; a challenge on the lane is solved then fetched again; failed solve; 90 s budget; queued request of a departed client skipped; queue cap; proxied service refuses, also when lane 0 escalates while a render is queued or while the lane opens, and once the proxy chain is exhausted (`launched_proxy`); reserved lane is not lane 0, is marked verified with the short budget and all vendors; stale lane reopened; a timed-out render leaves a blank page; no status/URL carried over from another site; shutdown waits for the render under way; pool eviction and close never touch it, its own close does; `_run` wiring with a fake browser and server (render through `handle()`, departed client skipped, shutdown closes the lane). `verify_cloudflare()`: the reserved lane waits out an AWS WAF page; the budget bounds the wait; pool lanes pass it as before.
- Full unit suite green; no live fetches.

## Merge notes

- Request 47 first: this extends its middleware.
- With PR 43 (real status and final URL from browser renders): `_render_on_lane` reads `last_status` / `last_url` from the lane, which PR 43 adds; without it a render reports 200 and the request URL.
- With PR 44 (`reverify`) and PR 30 (`shared` lanes): the reserved lane is a shared lane like the pool's (no escalation, a crashed tab reopened); the render does its own reverify, so `_challenged()` is unchanged.
- With PR 40 (`PDF_BUTTONS`): `service_payload()` carries `pdf_button`; the render sends none.
- With PR 17 (browser Pueue group): `_spider_transport` does not read the setting, so such a crawl stays in the default group.
- With PR 3 (per-crawl stats file): `closed()` writes `browser_on_challenge` ({rendered, failed, refused}).
- With PR 29 (`SiteBlockGuard`): only a final drop is reported (`record_challenge`); a rendered page is not.
