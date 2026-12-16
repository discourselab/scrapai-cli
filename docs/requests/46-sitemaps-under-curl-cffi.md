# Change request: sitemaps parse under curl_cffi and the Cloudflare handler

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-16)
- **Files:** new `handlers/response_class.py` — `response_class()`, `response_headers()`; `handlers/curl_cffi_handler.py` — `_fetch_sync()`; `handlers/cloudflare_handler.py` — `_make_response()`, new `_Page`, `_fetch_with_http()`; `utils/cf_browser.py` — `_is_non_html_url()`; `spiders/base.py` — `_extract_article()`
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none.

## Problem

**curl_cffi labelled every response HTML.** `CurlCffiDownloadHandler._fetch_sync()` returned an `HtmlResponse` for everything except a final URL ending `.gz`. Scrapy's `SitemapSpider._get_sitemap_body()` accepts only an `XmlResponse`, a gzip body, or a URL ending `.xml`/`.xml.gz`, so a valid `application/xml` sitemap at `/sitemap/`, `sitemap.xml?page=2` or `/site-map/articles/1` was dropped as "Ignoring invalid sitemap". One production crawl logged 22 such rejects.

**Two more faults in the same function.** The `.gz` branch ran `gzip.decompress()` on a body curl_cffi had already decoded when the server sent `Content-Encoding: gzip`, so the request failed with "Not a gzipped file". The other branch re-encoded `response.text` as UTF-8 under the document's own declaration, so an ISO-8859-1 sitemap reached lxml with its non-ASCII URLs garbled.

**The Cloudflare handler guessed from the URL.** `_make_response()` chose `XmlResponse` for a URL ending `.xml` or containing `/sitemap`: it missed `/site-map/` and called any `/sitemap…` HTML page XML. `cf_browser._is_non_html_url()` used the same pattern to decide whether to fetch a URL raw or render it in Chromium.

## Change

- `handlers/response_class.py`: one helper for both handlers. A body whose root is `<urlset>` or `<sitemapindex>` (after any prolog, stylesheet instruction, comment or doctype, skipped in one linear pass) is `XmlResponse` whatever its Content-Type. Otherwise a Content-Type decides through `scrapy.responsetypes.from_args()`, as in Scrapy's own HTTP handler. Without one (browser-rendered pages), a non-HTML `<?xml` body is `XmlResponse` and everything else `HtmlResponse`; `responsetypes.from_body()` is not used, since it calls an HTML page without a doctype plain text. `response_headers()` drops `Content-Encoding`, `Transfer-Encoding` and `Content-Length`, which no longer describe the decoded body.
- curl_cffi handler: the body is `response.content` as curl_cffi delivers it, the class comes from the helper, and no encoding is forced, so Scrapy reads the charset from the header or the document. The `.gz` branch is gone: a real `.gz` file keeps its gzip magic and Scrapy gunzips it with its size guard; an on-the-fly gzip response is already decoded. `Set-Cookie` headers stay separate (`multi_items()`).
- Cloudflare handler: `_fetch_with_http()` returns a `_Page` (a `str`) carrying the response's Content-Type; `_make_response()` passes it to the helper and keeps the body as UTF-8 text. `cf_browser._is_non_html_url()` also matches `/site-map`.
- `spiders/base.py` `_extract_article()`: a non-PDF binary (a bare `Response`) is skipped with an info line instead of raising on `response.text`.

## Behavior changes

On curl_cffi the response classes now match Scrapy's own HTTP handler: PDFs and other binaries are a bare `Response` (PDF rows are still built, by URL or Content-Type), JSON is `JsonResponse`, `text/plain` (robots.txt) is `TextResponse`, and non-UTF-8 HTML is decoded by its header, meta tag or autodetection. Rule-based link following stays limited to `HtmlResponse`, as in Scrapy.

Not changed: the Cloudflare and browser paths still pass decoded text, so a non-UTF-8 sitemap or a binary file there keeps today's limits (a PDF fetched by the hybrid HTTP leg is now recognised by its Content-Type, but its body is still the re-encoded text) (`_fetch_with_http()` and `cf_browser` return `str`); the 302/status handling and the HTTP-leg proxy choice are untouched.

## Verification

- `tests/unit/test_response_class.py`, 29 cases: XML sitemaps at `/sitemap/`, `?page=2` and `/site-map/` under `application/xml` and `text/xml`; a urlset served as `text/html`; a real `.xml.gz`; a `.xml.gz` already decoded by Content-Encoding; an ISO-8859-1 sitemap with a non-ASCII URL; robots.txt sitemap discovery; HTML status, final URL and Content-Length; HTML without Content-Type or doctype has its links followed; ISO-8859-1 HTML; separate `Set-Cookie`; a PDF by lowercase `content-type` at a URL without `.pdf` becomes a PDF row; a PNG is skipped; Cloudflare `/site-map/` urlset without declaration, an XSL-rendered `/sitemap/` page, an XHTML prolog page, and the HTTP leg's Content-Type; long whitespace or comment prefixes are sniffed in linear time, and only the root element counts.
- Full unit suite green; black and flake8 add no finding other than `E501`.

## Merge note

- Request 43: keep one `_Page` with `status`, `url` and `content_type`; `_page()` takes the Content-Type as a fourth argument and `_fetch_with_http()` passes `response.headers.get("content-type")`. `_make_response()` keeps its 302 branch first, then picks the class with `response_class()` and keeps the status. Its `test_http_leg_keeps_status_and_final_url` fake needs a `headers` dict.
- Request 24: the curl_cffi handler keeps `import base64` and drops `import gzip`.
- Request 28: the new tests' fake DB answers both `.first()` and `.all()`.
