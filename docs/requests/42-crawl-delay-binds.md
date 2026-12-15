# Change request: DOWNLOAD_DELAY binds for the whole site

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-15)
- **Files:** `spiders/base.py` — `_apply_cf_to_crawler()`; `spiders/database_spider.py` — `start()`; `middlewares.py` — `SiteSlotMiddleware`; `settings.py`; `requirements.txt`
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** `docs/settings.md` (updated).

## Problem

A spider's `DOWNLOAD_DELAY` (set from the site's robots `Crawl-delay`) did not hold in three places:

- AutoThrottle clamps the delay to `AUTOTHROTTLE_MAX_DELAY`, 10 s in `settings.py`. A spider with a delay above 10 s dropped to 10 s after the first response.
- `PAGINATED_LISTINGS` waited a fixed 1.5 s (`click_delay`) between Next clicks, whatever the delay.
- Scrapy spaces requests per download slot, and a slot is one hostname. A spider covering several subdomains of one site sent requests back to back when it switched host: one test at a 5 s delay made 11 requests in about 17 s across three subdomains.

## Change

- `_apply_cf_to_crawler()` raises `AUTOTHROTTLE_MAX_DELAY` to `DOWNLOAD_DELAY` when the max is lower.
- The paginator's click delay is the larger of `click_delay` and `DOWNLOAD_DELAY`.
- New downloader middleware `SiteSlotMiddleware` (990, last before the downloader) puts every request in one slot per registered domain (`docs.example.org` and `www.example.org` → `example.org`). Hosts under private suffixes (`a.github.io`), IP addresses and hosts with no public suffix keep their own slot. A `download_slot` set earlier is kept. The suffix list is the one bundled with `tldextract` (already a Scrapy dependency, now listed with the version that has `top_domain_under_public_suffix`): no download, no cache on disk.

## Behavior changes

- Spiders with a delay above 10 s now hold it. Multi-subdomain spiders are slower: the delay and `CONCURRENT_REQUESTS_PER_DOMAIN` now count across all subdomains.
- A per-host `DOWNLOAD_SLOTS` entry no longer matches; the key is the registered domain.
- Out of scope: the paginator's browser clicks run outside Scrapy's slots, so they can still interleave with Scrapy fetches to the same site.

## Verification

`tests/unit/test_crawl_delay.py` (offline): the max is raised to a 30 s delay and left at 10 for a 5 s delay; the click delay is raised to a 20 s delay, a longer `click_delay` and the default are kept; three subdomains share one slot, two `github.io` sites do not, IP and localhost keep their host, a preset slot is kept, a redirect to another site gets that site's slot. The max and click tests fail on `main`; the slot tests need the new middleware.

End to end (local server, real crawl with the repo settings): a 15 s delay kept gaps of 15 s where `main` fell to 10 s; a 5 s delay across three subdomains kept 5 s gaps where `main` sent them back to back.

## Merge note

PR 3 (per-crawl stats): its test fakes `crawler = Mock()` in `tests/unit/test_sitemap_rejects.py` and `tests/unit/test_crawl_stats_outcomes.py` need `crawler.settings.getfloat.return_value = 0.0`, or the new delay check compares two Mocks. `settings.py` `DOWNLOADER_MIDDLEWARES`: keep both entries.
