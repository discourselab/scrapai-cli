# Change request: sitemap spider can save non-sitemap start URLs as pages (opt-in)

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-10)
- **File:** `spiders/sitemap_spider.py` — new `start()`, `_is_sitemap_response()`, `_route_start_url()`; `core/schemas.py` — `SpiderSettingsSchema.SITEMAP_START_URL_PAGES`
- **Type:** framework change (feature, opt-in setting, default off)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none. `docs/settings.md`, `docs/sitemap.md` and `CLAUDE.md` §7.1 gain the new setting.

## Problem

`USE_SITEMAP` takes URLs from the sitemap only: Scrapy's `SitemapSpider` sends every start URL to `_parse_sitemap`, which drops one that is not a sitemap with "Ignoring invalid sitemap". So a page that is in no sitemap cannot be added to a sitemap spider at all, and switching the spider to link-following loses the pages only the sitemap reaches.

In production, one site has about 18 content pages marked noindex (in no sitemap, linked only from a projects page); its link-following crawl alone reaches about 60 of its 642 sitemap rows, because its listings page through JavaScript. Another site's 12-page report subsite has no sitemap, so its pages can't join the sitemap spider for the main site.

## Change

- New setting `SITEMAP_START_URL_PAGES` (bool, default off), validated at import.
- Off: `start()` defers to Scrapy's own, so start requests and their handling are as before.
- On: every start URL goes to `_route_start_url()`. A URL that is `robots.txt`, has `.xml`/`.gz` or `sitemap` in its path, or whose response Scrapy reads as a sitemap (`_get_sitemap_body`: XML or gzip) goes to `_parse_sitemap` as before. The URL check keeps a sitemap URL that serves an HTML block page on the sitemap path, where it is rejected as before, instead of saving it as a page.
- Any other start URL is saved by the first `sitemap_rules` entry whose pattern matches it, the same choice Scrapy makes for a `<loc>`. No match: not saved. Either way one INFO line names the URL.

## Behavior changes

- Only spiders that set the switch change. Their non-sitemap start URLs become one row each; their links are not followed and deny patterns are not applied to them (a page you don't want saved isn't listed).
- A URL both in `start_urls` and in the sitemap is fetched once (Scrapy's duplicate filter); DeltaFetch and `--limit` are unchanged.
- Rejected alternative: following links from those pages through the spider's rules, and crawling `GENERATED_URLS` in sitemap mode. That needs the crawl rule engine in the sitemap spider and a rule-building helper shared with `DatabaseSpider`, for a gap a list of start URLs already closes.

## Verification

- `tests/unit/test_sitemap_start_url_pages.py`, 12 cases: off leaves start requests and the HTML start URL handling unchanged (2); on requests both start URLs, saves the HTML start URL through the matching rule with the log line, follows no links, logs and skips a URL no rule matches, sends a sitemap start URL the sitemap way, keeps an HTML page served at a sitemap URL on the sitemap path, and fetches a URL in both start_urls and the sitemap once (7); import validation (3).
