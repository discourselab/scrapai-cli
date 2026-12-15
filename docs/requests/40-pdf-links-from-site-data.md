# Change request: record PDF URLs behind download buttons with no link (opt-in)

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-14)
- **Files:** `utils/browser_service.py` — new `_pdf_button_urls()`, `_with_pdf_links()`, used by `cf_verify`; `handlers/cloudflare_handler.py` — `_verify_via_service()`; `spiders/base.py` — `_pdf_links()`; `core/schemas.py` — new `PdfButtonSchema`, `SpiderSettingsSchema.PDF_BUTTONS`
- **Type:** framework change (feature, opt-in setting, default off)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none. `docs/settings.md` gains the new setting.

## Problem

Some sites' PDF download control is a `<button>` with no href whose `onClick` calls `window.open(<pdf url>)`, so the URL never appears in the DOM and `_pdf_links()` cannot record it. In production, one site's 229 crawled publication pages gave 0 PDF rows this way.

## Change

- New top-level setting `PDF_BUTTONS`: a list of `{"match": <URL regex>, "selector": <Playwright selector>}`, validated at import. The handler sends the selector of the first entry matching the URL with the browser service's `cf_verify` request.
- After rendering, the service waits up to `CF_WAIT_TIMEOUT` for the button, replaces `window.open` with a recorder that returns a dummy window, aborts main-frame navigations, clicks each enabled match once (at most 5) and keeps the http(s) URLs recorded. Any failure in this step gives no URLs and keeps the rendered HTML.
- The matching buttons are pinned (`element_handles()`) before the first click, because a click can change which elements match (a download icon swapped for a spinner) and nth-based locators would then skip one button and click another twice.
- The URLs are added to the HTML as `<link rel="scrapai-pdf" data-url="…">`, an attribute no link extractor reads; `_pdf_links()` returns them as PDF links whatever their URL shape, so under `links_only` each becomes a URL-only PDF row with `found_on` = the page.
- Spiders without the setting: no change, no click.

## Rejected alternatives

- An injected `<a href>` relying on request 31's file-handler rule: tied to one URL shape, and a rule could follow it on the spider's own domain.
- Returning the URLs beside the HTML in the `cf_verify` response: changes the verify return shape for both strategies.

## Verification

- `tests/unit/test_pdf_buttons.py`, 12 cases (fake page); 8 fail on main, the 4 no-change cases pass on both; the pinning case fails without the pinning.
- Live through `handle_request` on a real browser lane: a publication page gave its one `view-file?path=….pdf` URL, with no request to it, no popup and no navigation.
- Full unit suite green (500 passed).
