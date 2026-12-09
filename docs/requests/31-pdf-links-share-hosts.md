# Change request: PDF harvest records Google Drive and SharePoint PDF share links

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-09)
- **File:** `spiders/base.py` — `_pdf_links()`, new `_share_link_url()`, `_url_only_pdf_item()`
- **Type:** framework change (coverage bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** `docs/settings.md` (the `PDF_MODE` section), corrected here.

## Problem

Under the default `PDF_MODE=links_only`, `_pdf_links()` keeps an href only if its path ends in `.pdf`, and each kept URL becomes a URL-only row (`metadata_json.content_type="pdf"`, `found_on`). Sites that publish their PDFs through Google Drive or SharePoint share links have no `.pdf` in the URL, so those documents were never recorded.

In production, one site links 49 publication PDFs only as `https://drive.google.com/file/d/<id>/view?usp=drive_link`, and none of them were recorded. Three more sites in another batch miss Drive links the same way. Another site misses 8 SharePoint links of the form `https://<tenant>-my.sharepoint.com/:b:/g/personal/<user>/<id>?download=1`, where `:b:` is SharePoint's type code for a PDF.

This is not config-fixable: `_pdf_links()` reads no setting, so no spider config can change what counts as a PDF link.

## Change

- `_pdf_links()` pre-filters each raw href: the existing `.pdf` suffix test, unchanged, or the href names `drive.google.com` or `sharepoint.com` (any case). Only those hrefs are joined against the page.
- A share-host href is then checked in full by `_share_link_url()`, which returns the URL to record or None:
  - Google Drive: host exactly `drive.google.com` and path `/file/d/<id>` (with `/view`, `/preview`, `/edit` or nothing after it), `/file/u/<n>/d/<id>/...`, `/a/<domain>/file/d/<id>/...`, or `/uc`, `/u/<n>/uc` or `/a/<domain>/uc` with an `id=` parameter. Recorded as `https://drive.google.com/file/d/<id>/view`, keeping a `resourcekey` parameter if present; scheme, port and userinfo are dropped. Ids must be ASCII letters, digits, `_` or `-`, are case-sensitive and are never lowercased.
  - SharePoint: host `sharepoint.com` or ending in `.sharepoint.com`, and first path segment `:b:` (any case), whatever follows (`/g/`, `/r/`, `/s/`). Recorded as linked, with surrounding whitespace stripped.
- The per-page dedupe runs on the recorded URL, so `/view?usp=sharing` and `/uc?id=...&export=download` for one file give one row.
- Joining and matching are wrapped in `try/except ValueError`, so one malformed href (e.g. `http://[bad/x.pdf`) no longer stops the page's other links being recorded.
- `_url_only_pdf_item()` titles a row by its URL when the URL's path (with any `;params`) does not end in `.pdf`, since a share link's basename is `view` or an opaque id. A `.pdf` row keeps its old title.
- `_url_only_pdf_item()` adds `"type_unverified": true` to `metadata_json` for Drive share-link rows, since a Drive link does not show the file type; `.pdf` rows (including a `.pdf` path on `drive.google.com`) and SharePoint `:b:` rows do not get the key.

## Behavior changes

- `.pdf` links: the same test, the same recorded URL, the same title.
- Never matched: Drive folders (`/drive/folders/...`, `/drive/u/<n>/folders/...`), `/open?id=` (which can be a folder), `docs.google.com` documents, look-alike hosts (`drive.google.com.evil.com`, `notsharepoint.com`), SharePoint links with any other type code (`:f:`, `:w:`, `:x:`, `:p:`, `:u:`, ...) and plain SharePoint pages (`/sites/...`).
- Drive does not show the file type in the link, so a Drive row may not be a PDF. This is an accepted trade-off.
- `PDF_MODE=extract` is unchanged: it neither follows nor records these links, so switching a spider to `extract` drops them.
- DeltaFetch skips pages that already produced items, so an existing spider only gains these rows after a `--reset-deltafetch` crawl.
- The quality tool counts these rows as external PDFs, like any other `content_type="pdf"` row on another host.
- Known limit: SharePoint links are recorded as linked, not normalised, so variants of one file (e.g. different `?e=` values) give separate rows.
- Known limit, unchanged (backlog item 8): `_pdf_links()` scans the whole page, so a share link in a site-wide footer gives one row per crawled page, as a `.pdf` link there already does.

## Rejected alternative

Fetching each Drive link to learn its real type. It costs an extra request per link, against a host the crawl does not otherwise touch, and the row is a URL-only record whose file is fetched downstream anyway.

## Out of scope

Following or downloading these links in `extract` mode, PDF URLs wrapped in a query string of another URL, `docs.google.com` documents, Drive folders, and `drive.usercontent.google.com`.

## Verification

- `tests/unit/test_pdf_collection.py`, 25 new cases:
  - `test_pdf_links_normalises_drive_file_links` (5) — `/view?usp=sharing`, `/uc?id=...&export=download`, `/file/u/<n>/d/`, `/a/<domain>/file/d/`, `/u/<n>/uc`; all give the same `/file/d/<id>/view` with the mixed-case id kept.
  - `test_pdf_links_keeps_drive_resourcekey`, `test_pdf_links_dedupes_variants_of_one_drive_file`.
  - `test_pdf_links_keeps_sharepoint_pdf_links_as_linked` (2) — `:b:/g/`, `:B:/s/`.
  - `test_pdf_links_strips_whitespace_around_a_sharepoint_link`, `test_pdf_links_still_matches_uppercase_pdf_suffix`.
  - `test_pdf_links_ignores_non_pdf_share_links` (10) — a Drive folder, `/open?id=`, `docs.google.com`, look-alike hosts, SharePoint `:f:`, `:w:`, `:x:`, `:b:` below the first path segment, a non-ASCII Drive id.
  - `test_pdf_links_skips_a_malformed_href_and_keeps_the_rest`.
  - `test_links_only_yields_a_drive_row_titled_by_url` — through `parse_article`: normalised URL, URL as title, empty content, `content_type="pdf"`, `found_on` the page, `type_unverified`.
  - `test_url_only_item_titles_share_links_by_url_and_pdfs_as_before` (`/doc;rev.pdf` keeps its old title), `test_url_only_item_marks_only_drive_rows_type_unverified`.
- Full unit suite green (513 passed).
