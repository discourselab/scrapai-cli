# Change request: listing data reaches `parse_article` items; empty selector values don't overwrite

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-09)
- **File:** `spiders/base.py` — `_extract_article()`, `_build_item_pure_css()`, new `_listing_values()`, `_apply_field_extract()`
- **Type:** framework change (bugfix ×2)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** `docs/callbacks.md` (iterate step 6 said only the detail callback merges `listing_data`) and `docs/extractors.md` (overlay mode said any directive overrides the reader), corrected here.

## Problem

**Feed dates never reach article items.** An iterate callback can follow each row to `parse_article`, and it passes the row's fields (e.g. an RSS `pubDate` through `parse_datetime`) in `meta["listing_data"]`. Only named callbacks merged `listing_data`; `_extract_article()` never read it, so the date was dropped. A feed-dated page had to leave `parse_article` for a named callback, which loses the article reader (trafilatura) and PDF harvesting.

In production, one site has 714 unique HTML pages, 610 of them undated. Its two RSS feeds list 383 items, all with `pubDate`. Run offline through the iterate callback, the saved feeds would date 309 of the undated pages, and for all 74 feed pages that already have a date, the page's date and the `pubDate` fall on the same day. The named-callback route would date them but drop the reader's content and the site's PDF rows.

**An empty selector value wiped the reader's value.** `_apply_field_extract()` kept the reader's value only when a FIELDS directive returned `None`; a directive that returned `""` (or only whitespace) overwrote it. In production this left 47 top-level pages of one site with empty content.

## Change

- New `_listing_values(response)`: the `listing_data` dict from `meta`, minus `None` and empty or whitespace-only strings.
- `_extract_article()` merges it into the item right after the reader's result, before `_apply_field_extract()`. `_build_item_pure_css()` merges it before `_apply_field_extract()` and the structured-metadata fallback.
- Precedence per field: a FIELDS value found on the page, then the listing value, then the reader's (or extruct's) value. Because the merge comes first, `{"from": "<listing key>"}` works; keys not in the project schema are pruned as before.
- `_apply_field_extract()` treats an empty or whitespace-only string from a directive as missing, so it does not overwrite.
- Both `parse_article` methods (`spiders/database_spider.py`, `spiders/sitemap_spider.py`) go through `_extract_article()`, so both spider types are covered.

## Behavior changes

- PDF responses are unchanged: they are built before the merge. Named callbacks keep their own merge, unchanged.
- No `listing_data`: items are as before.
- A pure-CSS core field whose selector finds only whitespace is now absent rather than `""`, so the structured-metadata fallback can fill `published_date`/`author`.
- Config note: Scrapy's duplicate filter drops a second request for a URL, so a page reached first by another route (a link rule, the sitemap) is not refetched from the feed and gets no feed date. With DeltaFetch, pages already stored are skipped, so they gain feed dates only after a `--reset-deltafetch` crawl.

## Verification

- `tests/unit/test_listing_data_parse_article.py`, 10 cases; the 7 marked * fail on `main`:
  - `test_feed_date_fills_undated_page`*, `test_page_fields_date_beats_feed_date`, `test_feed_value_beats_reader_value`*, `test_empty_feed_value_keeps_reader_value`, `test_empty_selector_keeps_feed_value`*, `test_empty_selector_keeps_reader_value`*, `test_from_directive_reads_listing_key`*, `test_no_listing_data_unchanged`, `test_pure_css_feed_date_beats_meta_fallback`*.
  - `test_feed_iterate_to_parse_article_end_to_end`* — an RSS feed through an iterate callback (`item`, follow `link::text` → `parse_article`, `pubDate::text` + `parse_datetime`); the followed page's item carries the feed date.
- Offline run of the same iterate callback over the production site's two saved feeds, joined with its stored crawl: the numbers in Problem.
