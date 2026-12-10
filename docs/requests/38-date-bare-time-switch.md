# Change request: a switch to turn off the bare `<time>` date fallback, per spider and per section

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-10)
- **File:** `core/extractors.py` — `extract_meta_date()`, `BaseExtractor`, `SmartExtractor`; `spiders/base.py` — `_apply_meta_fallback()`, `_extract_article()`, new `_bare_time_fallback()` and `_make_article_callback()`; `core/sections.py` — `expand_sections()`; `core/schemas.py` — `SpiderSettingsSchema`, `SectionSchema`, `CallbackSchema`, new `ArticleCallbackSchema`; both `parse_article` methods
- **Type:** framework change (new setting)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** `docs/settings.md` and `CLAUDE.md` (settings "have no per-section form"; the new setting is the exception), corrected here; the new setting is documented in `docs/settings.md`, `docs/callbacks.md` (what sections compile to) and `CLAUDE.md` §7.1.

## Problem

When a page has no OG, JSON-LD, microdata or `itemprop` publication date, `extract_meta_date()` takes the first bare `<time datetime>` on the page. On page types that have no publication date, that is an unrelated date, and it is stored as `published_date`. A `published_date` FIELDS selector that finds nothing keeps the reader's value, so config could not clear it.

In production: 85 case-study pages of one site are dated 1935–2003; a live page has no structured date and its only date is a fact-sheet `<time datetime="1988-01-01T00:00:00Z">` holding the conflict start, stored as 1988-01-01. On a second site all 32 HTML rows carry one footer latest-posts widget date; on a third, about 480 collective-agreement pages store the agreement's term date.

## Change

- `extract_meta_date(html, bare_time=True)`: with `bare_time=False` the bare-`<time>` step is skipped and the result is `None` when the structured chain finds nothing. The OG / JSON-LD / microdata / `itemprop` chain is unchanged.
- The flag reaches every caller: `BaseExtractor` and `CustomExtractor` take `bare_time_date`, `SmartExtractor` passes it to each extractor it builds, and `_apply_meta_fallback()` (pure-CSS path) takes it too.
- Spider setting `DATE_BARE_TIME_FALLBACK` (bool, default `true`), validated at import.
- Section key `date_bare_time_fallback` (bool), allowed only on a section that uses the article reader (`extract: "auto"` or an `"auto"` field). `expand_sections()` routes that section's rule to a generated `parse_section_N` callback `{"article": {"date_bare_time_fallback": ...}}`; `_make_callback()` turns it into a call to `parse_article` with the option. The section value overrides the spider value; unset means the spider value.

## Behavior changes

- Default is on: no existing spider changes.
- With the switch off, a page whose only date is a bare `<time>` gets `published_date` null; a structured date or a `published_date` selector still fills it.
- Selector-only and follow-only sections never run the reader, so the section key is rejected on them at import.

## Verification

- `tests/unit/test_date_bare_time_switch.py`, 12 cases; the 8 marked * fail on `main`: `test_default_keeps_bare_time_fallback`, `test_off_returns_none_when_only_bare_time`*, `test_off_still_uses_structured_and_itemprop_dates`*, `test_spider_default_stores_bare_time_date`, `test_spider_setting_off_stores_no_date`*, `test_section_off_overrides_spider_default`*, `test_section_on_overrides_spider_off`*, `test_pure_css_path_honours_setting`*, `test_import_accepts_spider_and_section_switch`*, `test_import_rejects_non_bool_setting`*, `test_section_key_needs_the_article_reader` (2 cases).
- The fixture mirrors the live case-study page above (only `<time datetime="1988-01-01T00:00:00Z">`).
