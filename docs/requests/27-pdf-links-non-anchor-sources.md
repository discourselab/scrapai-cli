# Change request: PDF harvest reads non-anchor URL sources

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-09-28; flipbook, download-button
  and iframe sources added 2026-12-09; imweb `data-msa-file-url` attachments added 2026-12-14; embedded page data added 2026-12-15)
- **File:** `spiders/base.py` — `_pdf_links()`, new `_PDF_URL_SOURCES`,
  `_dearflip_sources()`, `_IMWEB_UPLOAD`, the `data-msa-file-url` read in `_pdf_links()`,
  `_DATA_URL` and `_page_data_urls()`
- **Type:** framework change (coverage bugfix)
- **Requested by:** @MirjamOdile

## Problem

Under the default `PDF_MODE=links_only` the framework records every PDF link on
a crawled page as its own URL-only row (`metadata_json.content_type="pdf"`,
`found_on` provenance). `CLAUDE.md` §7.1 and `docs/settings.md` both describe
this as covering *every* PDF link on the page. It did not: `_pdf_links()`
scanned `a::attr(href)` and nothing else.

Some CMS themes never emit an anchor for a report download. The pattern is a
share/download modal — the page renders a `<select>` of download options and a
submit button wired in JavaScript:

```html
<div class="modal modal--share">
  <p class="title">Please select a download option from the dropdown list …</p>
  <form>
    <select class="download-options">
      <option value="https://…/full-report.pdf">Full report (67 MB)</option>
      <option value="https://…/executive-summary-fr.pdf">Résumé (FR)</option>
    </select>
    <button data-download download>Download</button>
  </form>
```

The URL exists only as an `<option value>`. There is no anchor anywhere on the
page, so the harvest saw nothing and the site's entire report library was
invisible to the crawl — on the one affected site in a production batch, ~320
report PDFs across ~200 distinct documents, none of them reachable any other
way.

The same gap shows up wherever a page names its PDF outside an anchor. Six
sources are covered, each seen in a production batch:

| Source | Markup | Evidence |
|---|---|---|
| `<option value>` | share/download modal above | one site, ~320 report PDFs only in dropdowns |
| DearFlip flipbook | `<div class="_df_book">` + `var option_df_<id> = {"source":"https:\/\/…pdf"}` | one site, 24 flipbook pages (issues, reports, plans) with no PDF row |
| `data-downloadurl` | WP Download Manager button, `href="#"` | one site, 27 of 30 report download pages with no PDF row |
| `<iframe src>` | embedded PDF viewer | one site, posts whose only content is an embedded PDF |
| `data-msa-file-url` | imweb post attachment, `href="#"`; relative paths resolve against `https://cdn.imweb.me/upload/` | two sites, post attachments with no PDF row |
| embedded page data | Next.js RSC `self.__next_f.push(...)` or `<script type=…json>`, the URL only as a JSON string | two sites: 5 press-release PDFs in one RSC script; each publication's PDF only as `"file":"…pdf"` (1 of 177 publication pages had a PDF row) |

This is not a config-fixable gap. `_pdf_links()` is a module-level function
taking only a response; it reads no setting, so no spider config can change
where it looks. A `FIELDS` directive *can* capture the URLs into a schema
field, but that is a different artefact: the downstream pipeline that fetches
documents consumes PDF **rows**, so URLs parked in a field are recorded and
then never collected. Doing it at all also costs a project-schema field, since
`_apply_field_extract()` prunes any item key absent from the project schema.

## Change

One selector constant, plus a reader for DearFlip's settings script, both used
by `_pdf_links()`:

```python
_PDF_URL_SOURCES = (
    "a::attr(href), option::attr(value), iframe::attr(src),"
    " [data-downloadurl]::attr(data-downloadurl),"
    " [class*='_df_']::attr(source)"
)
```

`[class*='_df_']::attr(source)` is DearFlip's attribute form. Its script form is
read by `_dearflip_sources()`: only `script::text` that contains `option_df_`,
from which each `"source":"…"` literal is decoded with `json.loads` (the URLs are
JSON-escaped, `\/` and `\uXXXX`).

Embedded page data is read by `_page_data_urls()`: only scripts whose `type`
contains `json`, or whose text contains `self.__next_f` (Next.js RSC). After
`\/` and every `\uXXXX` escape are decoded, every absolute `http(s)` URL in them
(`_DATA_URL`) goes to the same `.pdf` test. Relative paths are not read. No
other script is scanned for `.pdf` strings: plain JS such as a site-wide data
global would repeat its whole document list on every page.

imweb post attachments are read separately in `_pdf_links()` with `[data-msa-file-url]:not([data-msa-secret='Y'])::attr(data-msa-file-url)`, each value joined onto `_IMWEB_UPLOAD = "https://cdn.imweb.me/upload/"`.

Everything downstream is unchanged: the same `.pdf` suffix test, the same
`response.urljoin()` (except `data-msa-file-url`, which resolves against `https://cdn.imweb.me/upload/`), the same per-page `seen` dedupe, the same
`_url_only_pdf_item()` row shape, the same non-HTML guard. A PDF offered both as
an anchor and in another source on one page yields one row.

## Why this does not widen the net

The `.pdf` suffix test is what makes it safe, and the safety is structural
rather than incidental: the change alters *where* the crawler looks for a URL,
never *what counts as a PDF*. Anything newly admitted is by construction a URL
ending in `.pdf`.

`data-msa-file-url` is the only source that builds a URL, and only from that imweb attribute; the CDN URL was checked live (200, `application/pdf`, no token), and attachments on secret posts (`data-msa-secret="Y"`) are skipped so the site's access gate is not bypassed.

Measured against every saved page fixture in this working copy — 303 parsable
files spanning six projects and 263 spiders:

| | |
|---|---|
| `<option value>` attributes present | 1738 (1715 non-empty) |
| …ending in `.pdf` → admitted | **1** |
| …rejected by the suffix test | 1714 |
| shape of every rejected value | no file extension at all |

The rejected values are selection keys — language codes (`en`, `es`), `All`,
years (`1919`, `1827`) — which cannot pass a file-suffix test. Across the whole
fixture set the change admits exactly one URL, on the one site that needs it.

Because fixtures skew toward home pages, where a download modal would not
appear, this was also checked live against report pages at three large PDF
publishers in the fleet: none carried a single `<option>` element.

Every new source feeds the same test. An `iframe src` or `data-downloadurl`
that does not end in `.pdf` (a video embed, a viewer wrapper, a download-manager
handler) is ignored exactly as a non-PDF anchor is.

## Verification

- `tests/unit/test_pdf_collection.py`
  - `test_pdf_links_reads_option_value_download_dropdowns` — absolute and
    relative option values captured, relative resolved against the page.
  - `test_pdf_links_ignores_ordinary_option_values` — language, year and sort
    dropdowns yield nothing.
  - `test_pdf_links_dedupes_a_pdf_offered_as_both_anchor_and_option` — one row.
  - `test_pdf_links_reads_dearflip_flipbook_source` — escaped `https:` and
    `http:` sources decoded, `\uXXXX` included.
  - `test_pdf_links_reads_dearflip_source_attribute` — attribute form, relative
    resolved.
  - `test_pdf_links_ignores_pdf_strings_in_other_scripts` — no `option_df_`, no
    harvest.
  - `test_pdf_links_reads_data_downloadurl_and_iframe_src` — `.pdf` values
    taken, a non-PDF iframe ignored.
  - `test_pdf_links_dedupes_a_pdf_both_linked_and_in_a_flipbook` — one row.
  - `test_pdf_links_reads_imweb_file_attachments` — relative path resolved against the imweb CDN, absolute kept, non-PDF and secret-post attachments ignored.
  - `test_pdf_links_reads_pdf_urls_in_next_rsc_payload` — several `\"`-escaped URLs in one push, `\u0026` in a query kept as `&`, a non-PDF URL ignored.
  - `test_pdf_links_reads_pdf_urls_in_json_data_script` — `\/` and `\uXXXX` escapes (lowercase hex, an accented filename), `type` matched case-insensitively.
  - `test_pdf_links_dedupes_a_pdf_both_linked_and_in_page_data` — one row (a guard; it passed before the change too).
- Both saved flipbook pages from the affected site yield their flipbook PDF.
- The 4 saved imweb post pages each yield their one attachment PDF.
- Embedded page data, over 1,139 saved pages of one batch: 16 new PDF URLs on 7 pages, all document files, none from analytics or config scripts: the RSC press-release page yields its 5 PDFs, a publication page its 1, and a Wix site's `wix-warmup-data` 2 per press-release page.
- Full unit suite green (482 passed).
- Live, end to end on the affected site, with **no PDF-specific spider config
  and the project's stock field schema** — so the harvest is the framework's
  alone:

  | | before | after |
  |---|---|---|
  | rows | 1299 | 1769 |
  | HTML rows | 588 | 588 |
  | PDF rows | 711 | 1181 |
  | **unique PDF URLs** | **104** | **425** |

  Every one of the 1181 PDF rows carries `content_type` + `found_on` with empty
  content — the same shape every other spider produces. HTML rows, titles
  (588/588) and content are unchanged, so nothing regressed on the article path.
  A report reachable only through the dropdown now arrives as an ordinary PDF row
  with `found_on` pointing at its landing page.

## Tracked docs this makes wrong

None. `CLAUDE.md` §7.1 and `docs/settings.md` already claim every PDF link on a
crawled page is recorded; the change makes that claim true where it previously
was not. `docs/settings.md` gains one sentence naming the elements scanned,
because "every PDF link" no longer implies "every anchor".

## Known limitation, unchanged by this request

PDF harvesting still runs only from `sitemap_spider.parse_article()` and
`database_spider.parse_article()`. A section compiled to a custom callback never
scans for PDF links at all, so pages handled by one contribute no PDF rows
regardless of how their PDFs are published. This is the same parity gap flagged
as a follow-up in [12-sitemap-pdf-collection.md](12-sitemap-pdf-collection.md),
and the fix it proposes — a single post-processing hook on yielded responses —
would close both. Left out of scope here: this request is one selector, that one
touches every parse path.

The change covers the default `PDF_MODE=links_only` only. Under
`PDF_MODE=extract` PDFs are not recorded from `_pdf_links()` but followed by the
rules' `LinkExtractor`, which reads anchors (`a`/`area` `href`), so a PDF offered
only as an `<option value>` is still not followed in extract mode. Left as a
known limit rather than widening the rules' link extraction.

Two of the new sources mostly carry URLs that do not end in `.pdf`: WP Download
Manager's `…/download/<slug>/?wpdmdl=<id>` and the Google Docs viewer's
`docs.google.com/viewer?url=<pdf>` wrapper. This request only adds the sources;
recognising those URL shapes is request 31's job, so on this change alone only
their direct `.pdf` values are harvested.
