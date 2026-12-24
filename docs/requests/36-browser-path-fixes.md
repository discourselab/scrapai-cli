# Change request: Cloudflare's passive script is not a block; the hybrid HTTP leg keeps the crawl's proxy choice

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-09)
- **Files:** `core/block_signals.py` — `_CHALLENGE_MARKERS`; `handlers/cloudflare_handler.py` — `_fetch_with_http()`, new `_http_proxy_url()`
- **Type:** framework change (bugfix ×2)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none. `docs/proxies.md` already promised that `--proxy-type none` means direct connections only and that residential needs explicit approval; the hybrid HTTP leg now keeps that promise.

## Problem

**Ordinary Cloudflare pages counted as blocked.** `_CHALLENGE_MARKERS` held `/cdn-cgi/challenge-platform`. Cloudflare's passive bot-management script (`/cdn-cgi/challenge-platform/scripts/jsd/main.js`) sits on ordinary, unblocked pages of Cloudflare sites, so `is_blocked()` called them blocked, and `inspect` escalated HTTP → curl_cffi → browser for sites that did not need the browser. Of 118 saved analysis pages carrying that path, 99 were normal pages with the passive script and all 99 were reported blocked; 97 of them only because of that marker.

**The hybrid HTTP leg always used a proxy.** `CloudflareDownloadHandler._fetch_with_http()` sent every cookie-carrying request through `residential_url() or datacenter_url()`, whatever the crawl's `--proxy-type` or the spider's `PROXY_TYPE`. The browser verifies from one IP and the cookie was then replayed from a proxy IP: proxy traffic was spent without approval (residential is the expensive tier) and Cloudflare challenged again. In a hybrid test crawl of one production site with `--proxy-type none`, every cookie-carrying request was challenged again ("Blocked … holding to reverify").

## Change

- `core/block_signals.py`: `/cdn-cgi/challenge-platform` replaced by two markers only the challenge page carries: `cf_chl_opt` (the challenge's inline options) and `/orchestrate/chl_page/` (the challenge script's path, `/cdn-cgi/challenge-platform/h/<x>/orchestrate/chl_page/v1`).
- `handlers/cloudflare_handler.py`: new `_http_proxy_url()` picks the HTTP leg's proxy from `PROXY_TYPE` in the crawl settings, the setting `SmartProxyMiddleware` reads. `_fetch_with_http()` uses it.

| `PROXY_TYPE` | HTTP leg before | HTTP leg now |
|---|---|---|
| `none` | residential, else datacenter | direct |
| `auto` (default) | residential, else datacenter | direct |
| `auto` + `PROXY_FROM_START` | residential, else datacenter | `core.proxy.select("auto")` (datacenter, else residential), as the middleware |
| a named proxy | residential, else datacenter | that proxy |

## Behavior changes

- `auto` stays direct on the HTTP leg. The middleware's `auto` starts direct and moves to a proxy only on a 403/429/503; the handler has no such step, because a blocked HTTP response sends it back to the browser to reverify. Starting `auto` on a proxy would be the silent spend this request removes.
- A named proxy is used on every HTTP-leg request, not only after a block: the cookie is tied to the IP that verified it, so the leg cannot switch IP mid-crawl. It works when the browser service runs on the same proxy.
- `handlers/cloudflare_handler.py` `_is_blocked()` and `utils/cf_browser.py` never carried the `challenge-platform` marker and are unchanged. The browser service's own proxy is unchanged (covered by request 30).

## Verification

Evidence for the markers, from 118 saved analysis pages that carry `/cdn-cgi/challenge-platform`:

- 19 challenge pages: all 19 carry `cf_chl_opt` and `/orchestrate/chl_page/`; 18 have the title "Just a moment...", one a localised title ("Nur einen Moment…") that no other marker matched.
- 99 ordinary pages: all carry only `/cdn-cgi/challenge-platform/scripts/jsd/main.js` (with or without `?ray=`), never either new marker.
- With the change, `is_blocked()` reports the 97 ordinary pages as not blocked; the 19 challenges and the 2 "Sorry, you have been blocked" pages are still blocked.

Tests:

- `tests/unit/test_block_signals.py`: `test_cloudflare_passive_script_not_blocked` (fails on `main`), `test_cloudflare_challenge_page_blocked` (localised title, so only the new markers can match).
- `tests/unit/test_cloudflare_handler.py`: `TestHybridHttpLegProxy::test_http_leg_uses_crawl_proxy_choice`, six cases (none, auto, unset, auto + `PROXY_FROM_START`, datacenter, residential); all but residential fail on `main`.
