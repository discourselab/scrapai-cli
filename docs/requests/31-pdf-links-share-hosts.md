# Change request: PDF links without .pdf — share hosts, download managers, wrapped URLs

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-09)
- **Files:** `spiders/base.py` — `_pdf_links()`, new `_share_link_url()`, `_pdf_link_url()`, `_pdf_type_unverified()`, `_url_only_pdf_item()`; `spiders/database_spider.py` — the rule link extractor's `deny` list
- **Type:** framework change (coverage bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** `docs/settings.md` (the `PDF_MODE` section), corrected here.

## Problem

Under the default `PDF_MODE=links_only`, `_pdf_links()` keeps an href only if its path ends in `.pdf`, and each kept URL becomes a URL-only row (`metadata_json.content_type="pdf"`, `found_on`). Sites that publish their PDFs through Google Drive or SharePoint share links have no `.pdf` in the URL, so those documents were never recorded.

In production, one site links 49 publication PDFs only as `https://drive.google.com/file/d/<id>/view?usp=drive_link`, and none of them were recorded. Three more sites in another batch miss Drive links the same way. Another site misses 8 SharePoint links of the form `https://<tenant>-my.sharepoint.com/:b:/g/personal/<user>/<id>?download=1`, where `:b:` is SharePoint's type code for a PDF.

The same gap hits other PDF links whose path does not end in `.pdf`. WP Download Manager pages link their file as `/download/<slug>/?wpdmdl=<id>` (one site's posts, and on another site 27 of 30 report pages, have no PDF row); WordPress Download Monitor report buttons link `/download/<id>/?tmstv=…` (one site's report pages have no PDF row). One site links its reports only as mega.nz `/file/<id>#<key>` links. A ministry file handler serves PDFs as `/File/?path=…/report.pdf`, a page links a PDF through a `google.com/url?…&url=…pdf` redirect, and Elementor's PDF widget wraps the file in `docs.google.com/viewer?url=…pdf`. A Plone site links its 7 report PDFs only as `<object id>/@@download/file`, while every one of the 75 such URLs that crawl fetched from the site's sitemap was a PDF.

This is not config-fixable: `_pdf_links()` reads no setting, so no spider config can change what counts as a PDF link.

## Change

- `_pdf_links()` strips whitespace around each href, as browsers do (one site's publications page: 36 of 36 PDF links were dropped), then pre-filters it: the existing `.pdf` suffix test, unchanged, or the href contains one of `drive.google.com`, `sharepoint.com`, `mega.nz`, `mega.co.nz`, `4shared.com`, `wpdmdl=`, `/download/<digit>`, `@@download/file`, `download.ashx?`, `sdm_process_download=`, `smd_process_download=` or `.pdf` anywhere (any case; `_PDF_LINK_HINT`). Only those hrefs are joined against the page.
- Such an href is then checked in full by `_pdf_link_url()`, which returns the URL to record or None. It first tries `_share_link_url()` for the share hosts:
  - Google Drive: host exactly `drive.google.com` and path `/file/d/<id>` (with `/view`, `/preview`, `/edit` or nothing after it), `/file/u/<n>/d/<id>/...`, `/a/<domain>/file/d/<id>/...`, or `/uc`, `/u/<n>/uc` or `/a/<domain>/uc` with an `id=` parameter. Recorded as `https://drive.google.com/file/d/<id>/view`, keeping a `resourcekey` parameter if present; scheme, port and userinfo are dropped. Ids must be ASCII letters, digits, `_` or `-`, are case-sensitive and are never lowercased.
  - SharePoint: host `sharepoint.com` or ending in `.sharepoint.com`, and first path segment `:b:` (any case), whatever follows (`/g/`, `/r/`, `/s/`). Recorded as linked, with surrounding whitespace stripped.
  - mega.nz: host exactly `mega.nz` or `mega.co.nz`, path exactly `/file/<id>` and a non-empty fragment (the decryption key, without which the file cannot be opened); id and key are ASCII letters, digits, `_` or `-`. Recorded as `https://mega.nz/file/<id>#<key>`. Nothing in the item path strips the fragment, so the key reaches the stored row.
  - 4shared: host `4shared.com` or `www.4shared.com`, path starting `/web/preview/pdf/<id>`. Recorded as `https://www.4shared.com/web/preview/pdf/<id>`, query dropped.
- Then, for other http(s) links:
  - Wrappers: `google.com/url` or `www.google.com/url` (parameter `url`, else `q`) and `docs.google.com/viewer` or `/gview` (parameter `url`). If the decoded parameter is an absolute http(s) URL whose path ends in `.pdf`, that inner URL is recorded; otherwise the link is dropped.
  - A link whose last path segment has a non-PDF file extension (one in Scrapy's `IGNORED_EXTENSIONS`, such as `.zip` or `.docx`, or `.htm`/`.html`) is never recorded by the rules below.
  - WP Download Manager: a `wpdmdl` parameter of digits. Recorded as `<scheme>://<host><path>?wpdmdl=<id>`; `refresh` and every other parameter are dropped, so the URL is stable across crawls for DeltaFetch and dedupe. No request is made (a fetch counts as a download).
  - WordPress Download Monitor: path ending `/download/<id>/` (or without the trailing slash), id digits, matched by URL alone. Recorded as `<scheme>://<host>…/download/<id>/` without query or fragment, so the `tmstv` cache-buster does not give a second row; that URL alone serves the file.
  - ASP.NET media handler: path ending `/Download.ashx` (any case) with an `IDMF` parameter that is a GUID. Recorded as `<scheme>://<host><path>?IDMF=<guid>`, other parameters dropped (one site links 8 report documents only this way; the 43 such URLs its crawl reached through sitemap redirects were all PDFs).
  - WordPress Simple Download Monitor: `sdm_process_download=1` (or the older `smd_process_download=1`) with a digit `download_id`. Recorded as `<scheme>://<host><path>?<key>=1&download_id=<id>`, other parameters dropped (one site's publication pages link their reports only this way).
  - Plone: path ending `/<object id>/@@download/file`, where the object id has no non-PDF extension. Recorded without query or fragment.
  - File handler: a query parameter whose value is a relative path (no scheme, not `//`) ending in `.pdf`, as in `/File/?path=ROOT/1/report.pdf`. The handler URL is recorded as linked, since it is what serves the file. An absolute URL in an unknown handler's query (`/redirect?to=https://…/a.pdf`) is not recorded, and neither is a viewer page (`viewer.html?file=a.pdf`, excluded by its `.html`).
- The per-page dedupe runs on the recorded URL, so `/view?usp=sharing` and `/uc?id=...&export=download` for one file give one row.
- Joining and matching are wrapped in `try/except ValueError`, so one malformed href (e.g. `http://[bad/x.pdf`) no longer stops the page's other links being recorded.
- `_url_only_pdf_item()` titles a row by its URL when the URL's path (with any `;params`) does not end in `.pdf`, since a share link's basename is `view` or an opaque id. A `.pdf` row keeps its old title.
- `_url_only_pdf_item()` adds `"type_unverified": true` to `metadata_json` (via `_pdf_type_unverified()`) for Drive, mega, WP Download Manager, Download Monitor, `Download.ashx`, Simple Download Monitor and Plone rows, since those links do not show the file type; a Plone row whose object id ends in `.pdf` does not get it. `.pdf` rows (including a `.pdf` path on `drive.google.com`), SharePoint `:b:`, 4shared `/pdf/` and file-handler rows (`.pdf` in the query) do not get the key.
- `DatabaseSpider` adds `[?&]wpdmdl=[0-9]`, `/download/[0-9]+/?(?:[?#]|$)`, `(?i)/download\.ashx\?(?:[^#]*&)?idmf=` and `[?&]s(?:dm|md)_process_download=1` to every rule's link-extractor `deny` list under `PDF_MODE=links_only`, so a catch-all rule does not also fetch the download as a page (the way Scrapy's default extension list keeps `.pdf` links out). Plone and file-handler links are not denied: they are left to each spider's rules, as before.

## Behavior changes

- `.pdf` links: the same test, the same recorded URL, the same title; an href with whitespace around it now also matches.
- Never matched: mega `/folder/` and `/#F!` links, mega links without a key, 4shared preview types other than `pdf` and its `/s/` links, Drive folders (`/drive/folders/...`, `/drive/u/<n>/folders/...`), `/open?id=` (which can be a folder), `docs.google.com` documents, look-alike hosts (`drive.google.com.evil.com`, `notsharepoint.com`), SharePoint links with any other type code (`:f:`, `:w:`, `:x:`, `:p:`, `:u:`, ...) and plain SharePoint pages (`/sites/...`).
- Drive, mega, WP Download Manager, Download Monitor, `Download.ashx`, Simple Download Monitor and Plone links do not show the file type, so such a row may not be a PDF (flagged `type_unverified`). This is an accepted trade-off.
- A `.pdf` wrapped by google.com/url or docs.google.com/viewer is recorded as the inner PDF URL, as if linked directly.
- Under `links_only`, a rule-based spider no longer follows `?wpdmdl=`, `/download/<id>/`, `Download.ashx?IDMF=` or Simple Download Monitor links.
- `PDF_MODE=extract` is unchanged: it neither follows nor records these links, so switching a spider to `extract` drops them.
- DeltaFetch skips pages that already produced items, so an existing spider only gains these rows after a `--reset-deltafetch` crawl.
- The quality tool counts these rows as external PDFs, like any other `content_type="pdf"` row on another host.
- Known limit: SharePoint links are recorded as linked, not normalised, so variants of one file (e.g. different `?e=` values) give separate rows.
- Known limit, unchanged: `_pdf_links()` scans the whole page, so a share link in a site-wide footer gives one row per crawled page, as a `.pdf` link there already does.

## Rejected alternative

Fetching each Drive, mega, WP Download Manager, Download Monitor or Plone link to learn its real type. For WP Download Manager and Download Monitor the fetch itself counts as a download. It costs an extra request per link, against a host the crawl does not otherwise touch, and the row is a URL-only record whose file is fetched downstream anyway.

## Out of scope

Following or downloading these links in `extract` mode; PDF URLs wrapped by a redirect or viewer other than google.com/url and docs.google.com/viewer; `docs.google.com` documents; Drive and mega folders; `drive.usercontent.google.com`; other download handlers with no PDF hint in the URL; detecting a fetched PDF by its first bytes when the server sends no PDF content type; reading PDF URLs from attributes other than `<a href>` (`data-downloadurl`, iframe `src`), which is request 27; and keeping Plone or file-handler links out of the link extractor.

## Verification

- `tests/unit/test_pdf_collection.py`, 58 new cases:
  - `test_pdf_links_normalises_drive_file_links` (5) — `/view?usp=sharing`, `/uc?id=...&export=download`, `/file/u/<n>/d/`, `/a/<domain>/file/d/`, `/u/<n>/uc`; all give the same `/file/d/<id>/view` with the mixed-case id kept.
  - `test_pdf_links_keeps_drive_resourcekey`, `test_pdf_links_dedupes_variants_of_one_drive_file`.
  - `test_pdf_links_keeps_sharepoint_pdf_links_as_linked` (2) — `:b:/g/`, `:B:/s/`.
  - `test_pdf_links_strips_whitespace_around_a_sharepoint_link`, `test_pdf_links_still_matches_uppercase_pdf_suffix`.
  - `test_pdf_links_ignores_non_pdf_share_links` (10) — a Drive folder, `/open?id=`, `docs.google.com`, look-alike hosts, SharePoint `:f:`, `:w:`, `:x:`, `:b:` below the first path segment, a non-ASCII Drive id.
  - `test_pdf_links_skips_a_malformed_href_and_keeps_the_rest`.
  - `test_links_only_yields_a_drive_row_titled_by_url` — through `parse_article`: normalised URL, URL as title, empty content, `content_type="pdf"`, `found_on` the page, `type_unverified`.
  - `test_url_only_item_titles_share_links_by_url_and_pdfs_as_before` (`/doc;rev.pdf` keeps its old title), `test_url_only_item_marks_only_drive_rows_type_unverified`.
  - `test_pdf_links_records_links_without_pdf_suffix` (12) — WP Download Manager (relative, and `refresh`/other parameters dropped), mega.nz and mega.co.nz with key, 4shared `pdf` preview (query dropped, bare host), google.com/url with a double-encoded inner URL, docs.google.com/viewer, a `/File/?path=…pdf` handler, Plone `@@download/file` (query and fragment dropped), Download Monitor `/download/<id>/` (the `tmstv` query dropped; a slash-less link gives the same URL).
  - `test_pdf_links_dedupes_wpdm_links_on_their_id`.
  - `test_pdf_links_ignores_non_pdf_links_without_suffix` (17) — a `.zip` WPDM path, a non-numeric `wpdmdl`, mega folder, `/#F!` and key-less links, look-alike mega and 4shared hosts, 4shared `doc` preview and `/s/` links, a viewer wrapping a `.docx`, a google.com/url with a relative inner URL, an unknown redirect, a `viewer.html?file=` page, a Plone `.docx` object, Plone `@@download/image`, a non-numeric `/download/app/` page, a `.zip` under `/download/<id>/`.
  - `test_url_only_item_marks_unverified_types_for_new_hosts`, `test_links_only_yields_a_mega_row_with_its_key` (through `parse_article`; the `#key` reaches the row).
  - `test_wpdm_links_not_followed_in_links_only_mode` — the rule link extractor drops `?wpdmdl=` and `/download/<id>/` links.
- Of the 29 cases added for mega, 4shared, WP Download Manager, wrappers, file handlers and Plone, the 14 that expect a row or a denied link fail on the head before that extension; the 15 `ignores` cases pass on both.
- The Download Monitor additions (2026-12-10): the two new row cases, the `type_unverified` assert and the denied-link assert fail on `ca2924f`; the two new `ignores` cases pass on both.
- Full unit suite green (547 passed).
