"""Response classes from the curl_cffi and Cloudflare handlers (docs/requests/46).

SitemapSpider reads a sitemap only from an XmlResponse, a gzip body or a URL
ending in .xml/.xml.gz, so the handlers must pick the class from the headers
and the body, as Scrapy's own HTTP handler does, not label everything HTML.
"""

import gzip
from unittest.mock import MagicMock, Mock, patch

import pytest
from curl_cffi.requests import Headers as CurlHeaders
from scrapy import Request
from scrapy.http import HtmlResponse, Response, TextResponse, XmlResponse

from core.models import Spider
from handlers import curl_cffi_handler
from handlers.cloudflare_handler import (
    CloudflareDownloadHandler,
    _make_response,
    _Page,
)
from handlers.curl_cffi_handler import CurlCffiDownloadHandler
from spiders.database_spider import DatabaseSpider
from spiders.sitemap_spider import SitemapDatabaseSpider

pytestmark = pytest.mark.unit

URLSET = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<?xml-stylesheet type="text/xsl" href="/sitemap.xsl"?>\n'
    b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    b"<url><loc>https://example.org/a</loc></url>"
    b"<url><loc>https://example.org/b</loc></url>"
    b"</urlset>"
)
HTML_NO_DOCTYPE = (
    b'<html lang="en"><head><title>T</title></head><body>'
    b'<a href="/news/one">one</a><a href="/news/two">two</a></body></html>'
)


def _fetch(url, body, headers=(), status=200, final_url=None):
    """Run the curl_cffi handler on a faked curl_cffi response."""
    fake = Mock()
    fake.url = final_url or url
    fake.status_code = status
    fake.content = body
    fake.headers = CurlHeaders(list(headers))
    spider = Mock()
    spider.custom_settings = {}
    with patch.object(curl_cffi_handler.cffi_requests, "get", return_value=fake):
        return CurlCffiDownloadHandler(settings={})._fetch_sync(Request(url), spider)


def _record(name="example_org", settings=()):
    rec = Mock(spec=Spider)
    rec.id = 7
    rec.name = name
    rec.active = True
    rec.allowed_domains = ["example.org"]
    rec.start_urls = ["https://example.org/sitemap/"]
    rec.rules = []
    rec.callbacks_config = {}
    rec.settings = list(settings)
    return rec


def _db(mock_get_db, rec):
    db = Mock()
    db.query.return_value.filter.return_value.first.return_value = rec
    db.query.return_value.filter.return_value.all.return_value = [rec]
    cm = MagicMock()
    cm.__enter__.return_value = db
    mock_get_db.return_value = cm


def _crawl_spider(rec):
    with patch("spiders.database_spider.get_db") as mock_get_db:
        _db(mock_get_db, rec)
        with patch.object(DatabaseSpider, "_load_settings_from_db"), patch.object(
            DatabaseSpider, "_setup_cloudflare_handlers"
        ):
            return DatabaseSpider(spider_name="example_org")


@pytest.fixture
def sitemap_spider():
    with patch("spiders.sitemap_spider.get_db") as mock_get_db:
        _db(mock_get_db, _record())
        spider = SitemapDatabaseSpider(spider_name="example_org")
        # Set from crawler settings in a real crawl (SitemapSpider.from_crawler).
        spider._max_size, spider._warn_size = 1024 * 1024, 1024 * 1024
        yield spider


def _locs(spider, response):
    return [r.url for r in spider._parse_sitemap(response)]


# --- curl_cffi handler: sitemaps -------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/sitemap/",
        "https://example.org/sitemap.xml?page=2",
        "https://example.org/site-map/articles/1",
    ],
)
@pytest.mark.parametrize("ctype", ["application/xml", "text/xml; charset=UTF-8"])
def test_xml_sitemap_at_any_url_is_read(sitemap_spider, url, ctype):
    resp = _fetch(url, URLSET, [("Content-Type", ctype)])
    assert isinstance(resp, XmlResponse)
    assert sitemap_spider._get_sitemap_body(resp) == URLSET
    assert _locs(sitemap_spider, resp) == [
        "https://example.org/a",
        "https://example.org/b",
    ]


def test_urlset_served_as_text_html_is_xml(sitemap_spider):
    body = URLSET.split(b"\n", 2)[2]  # no XML declaration either
    resp = _fetch("https://example.org/sitemap/", body, [("Content-Type", "text/html")])
    assert isinstance(resp, XmlResponse)
    assert len(_locs(sitemap_spider, resp)) == 2


def test_real_gz_file_is_gunzipped_by_scrapy(sitemap_spider):
    resp = _fetch(
        "https://example.org/sitemap.xml.gz",
        gzip.compress(URLSET),
        [("Content-Type", "application/x-gzip")],
    )
    assert len(_locs(sitemap_spider, resp)) == 2


def test_gz_already_decoded_by_content_encoding(sitemap_spider):
    # curl_cffi undid Content-Encoding: the body is plain XML at a .gz URL.
    resp = _fetch(
        "https://example.org/sitemap.xml.gz",
        URLSET,
        [("Content-Type", "application/x-gzip"), ("Content-Encoding", "gzip")],
    )
    assert b"Content-Encoding" not in resp.headers
    assert len(_locs(sitemap_spider, resp)) == 2


def test_latin1_sitemap_keeps_non_ascii_urls(sitemap_spider):
    body = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<url><loc>https://example.org/café</loc></url></urlset>"
    ).encode("latin-1")
    resp = _fetch(
        "https://example.org/sitemap/", body, [("Content-Type", "application/xml")]
    )
    assert _locs(sitemap_spider, resp) == ["https://example.org/caf%C3%A9"]


def test_robots_txt_is_text_and_lists_its_sitemaps(sitemap_spider):
    body = b"User-agent: *\nSitemap: https://example.org/sitemap/\n"
    resp = _fetch(
        "https://example.org/robots.txt", body, [("Content-Type", "text/plain")]
    )
    assert type(resp) is TextResponse
    assert _locs(sitemap_spider, resp) == ["https://example.org/sitemap/"]


# --- curl_cffi handler: content pages --------------------------------------


def test_html_page_stays_html_with_status_and_final_url():
    resp = _fetch(
        "https://example.org/old",
        HTML_NO_DOCTYPE,
        [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", "1")],
        status=404,
        final_url="https://example.org/new",
    )
    assert isinstance(resp, HtmlResponse)
    assert (resp.status, resp.url) == (404, "https://example.org/new")
    assert b"Content-Length" not in resp.headers
    assert resp.css("title::text").get() == "T"


def test_html_without_content_type_or_doctype_is_html_and_links_followed():
    rule = Mock(
        allow_patterns=[".*"],
        deny_patterns=None,
        restrict_xpaths=None,
        restrict_css=None,
        tags=None,
        callback=None,
        follow=True,
        priority=0,
    )
    rec = _record()
    rec.rules = [rule]
    rec.start_urls = ["https://example.org/"]
    spider = _crawl_spider(rec)
    resp = _fetch("https://example.org/", HTML_NO_DOCTYPE)
    assert type(resp) is HtmlResponse
    urls = [r.url for r in spider._requests_to_follow(resp)]
    assert urls == ["https://example.org/news/one", "https://example.org/news/two"]


def test_latin1_html_decoded_by_its_header():
    body = "<html><body><p>café</p></body></html>".encode("latin-1")
    resp = _fetch(
        "https://example.org/p",
        body,
        [("Content-Type", "text/html; charset=ISO-8859-1")],
    )
    assert resp.css("p::text").get() == "café"


def test_set_cookie_headers_stay_separate():
    resp = _fetch(
        "https://example.org/",
        HTML_NO_DOCTYPE,
        [("Content-Type", "text/html"), ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")],
    )
    assert resp.headers.getlist("Set-Cookie") == [b"a=1", b"b=2"]


async def test_pdf_by_lowercase_content_type_becomes_pdf_row():
    pdf = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\nstream\x00\x01\x02endstream"
    resp = _fetch(
        "https://example.org/download?id=3", pdf, [("content-type", "application/pdf")]
    )
    assert type(resp) is Response
    spider = _crawl_spider(_record())
    spider.custom_settings = {"PDF_MODE": "links_only"}
    items = [i async for i in spider._extract_article(resp)]
    assert len(items) == 1
    assert items[0]["url"] == "https://example.org/download?id=3"
    assert items[0]["metadata_json"] == {"content_type": "pdf"}


async def test_other_binary_is_skipped_without_error():
    resp = _fetch(
        "https://example.org/logo",
        b"\x89PNG\r\n\x1a\n\x00",
        [("Content-Type", "image/png")],
    )
    assert type(resp) is Response
    spider = _crawl_spider(_record())
    spider.custom_settings = {}
    assert [i async for i in spider._extract_article(resp)] == []


# --- Cloudflare handler ----------------------------------------------------


def test_browser_site_map_urlset_without_declaration_is_xml(sitemap_spider):
    body = URLSET.split(b"\n", 2)[2].decode()
    resp = _make_response(
        "https://example.org/site-map/articles/1",
        body,
        Request("https://example.org/site-map/articles/1"),
    )
    assert isinstance(resp, XmlResponse)
    assert len(_locs(sitemap_spider, resp)) == 2


def test_browser_rendered_sitemap_page_is_html():
    # Chromium applied the sitemap's XSL stylesheet: the body is an HTML table.
    body = "<html><body><table><tr><td>https://example.org/a</td></tr></table>"
    resp = _make_response(
        "https://example.org/sitemap/", body, Request("https://example.org/sitemap/")
    )
    assert type(resp) is HtmlResponse


def test_plain_page_and_xhtml_prolog_are_html():
    for body in (
        "<html><body>x</body></html>",
        '<?xml version="1.0"?><!DOCTYPE html><html><body>x</body></html>',
    ):
        resp = _make_response("https://example.org/p", body, Request("https://e.org"))
        assert type(resp) is HtmlResponse
        assert resp.encoding == "utf-8"


def test_http_leg_content_type_reaches_the_response():
    page = _Page("%PDF-1.4 text")
    page.content_type = "application/pdf"
    resp = _make_response("https://example.org/d?id=1", page, Request("https://e.org"))
    assert DatabaseSpider._is_pdf_response(resp)


async def test_http_leg_carries_content_type(monkeypatch):
    import curl_cffi.requests as curl_requests
    from core import proxy as proxy_cfg

    fake = Mock(status_code=200, text="<urlset></urlset>")
    fake.headers = CurlHeaders([("Content-Type", "application/xml")])
    monkeypatch.setattr(curl_requests, "get", lambda *a, **k: fake)
    monkeypatch.setattr(proxy_cfg, "residential_url", lambda: None)
    monkeypatch.setattr(proxy_cfg, "datacenter_url", lambda: None)
    page = await CloudflareDownloadHandler({})._fetch_with_http(
        "https://example.org/sitemap/", {"cookies": {}, "user_agent": "UA"}
    )
    assert page.content_type == "application/xml"


# --- sitemap sniffing ------------------------------------------------------


@pytest.mark.parametrize(
    "prefix",
    [b" " * 4000, b"<!-- a -->\n" * 300, b"<?" * 2000, b"<!--" * 1000],
)
def test_long_prefix_before_html_is_fast(prefix):
    import time

    from handlers.response_class import response_class, response_headers

    start = time.monotonic()
    cls = response_class(
        "https://example.org/", prefix + HTML_NO_DOCTYPE, response_headers({})
    )
    assert cls is HtmlResponse
    assert time.monotonic() - start < 0.5


@pytest.mark.parametrize(
    "body,is_xml",
    [
        (b"\xef\xbb\xbf<!-- gen --><!DOCTYPE x><sm:sitemapindex xmlns:sm='x'/>", True),
        (b"<?xml version='1.0'?><html><body><?php ?><urlset></urlset>", False),
        (b"<!-- x --><html><!-- y --><urlset></urlset></html>", False),
    ],
)
def test_only_the_root_element_counts(body, is_xml):
    from handlers.response_class import _is_sitemap

    assert _is_sitemap(body.removeprefix(b"\xef\xbb\xbf")) is is_xml
