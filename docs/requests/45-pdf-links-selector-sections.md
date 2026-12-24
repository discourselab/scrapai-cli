# Change request: PDF links on pages parsed by selector-only callbacks

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-15)
- **Files:** `spiders/base.py` — `_make_standard_callback()`
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none. `docs/settings.md` (`PDF_MODE`) gains one sentence.

## Problem

Under `PDF_MODE=links_only`, PDF links were recorded only in `parse_article`. A page routed to a callback whose `extract` is all selectors (`parse_section_N`, or an `iterate` detail page) went through the generated `standard_callback`, which never called `_pdf_links()`, so all PDFs linked from that page type were lost. Moving one page type to its own selector-only section (for example, to drop a wrong date) therefore cost that type's PDF rows. In production, one site lost 540 PDF rows this way.

## Change

- After yielding its item, `standard_callback` now yields one URL-only PDF row per link from `_pdf_links()` when `PDF_MODE` is `links_only`, exactly as `parse_article` does (`source` = `custom_callback`, `found_on` = the page). Five lines.
- No double rows: Scrapy sends each response to one callback only, so `parse_article` and a section callback never both run on the same page.
- `_apply_meta_fallback` and `_apply_field_extract` stay out of the callback on purpose: they would refill a date the section exists to drop, or overwrite the callback's own fields.

## Verification

- `tests/unit/test_pdf_collection.py`, 4 new cases (selector-only section, extract mode, page without PDFs, iterate detail page); the section and detail cases fail on main.
- Full unit suite green.
