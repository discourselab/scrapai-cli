"""Listing/feed values (iterate `listing_data`) reach parse_article items.

Precedence per field: a FIELDS selector value found on the page, then the
listing/feed value, then the reader's value. Empty strings count as missing.
"""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from scrapy.http import HtmlResponse, Request, XmlResponse
from scrapy.settings import Settings

from spiders.base import BaseDBSpiderMixin

pytestmark = pytest.mark.unit

FEED_DATE = datetime(2024, 3, 5, 10, 0)
PAGE_DATE = datetime(2024, 3, 1, 8, 30)
FEED = {"published_date": FEED_DATE}
SCHEMA = ["url", "title", "content", "author", "published_date"]


class _FakeArticle:
    def __init__(self, **kw):
        self._kw = kw

    def model_dump(self):
        return dict(self._kw)


class _FakeExtractor:
    """Stands in for SmartExtractor: a reader result with no page date."""

    reader = {"title": "Reader title", "content": "Body"}

    def __init__(self, *a, **kw):
        pass

    async def extract(self, url, html, **kw):
        return _FakeArticle(url=url, published_date=None, **self.reader)


def _spider(fields=None, schema=SCHEMA, order=None):
    s = BaseDBSpiderMixin()
    s.spider_name = "t"
    s.spider_config = SimpleNamespace(id=1, project="proj" if schema else None)
    s.settings = Settings()
    s.custom_settings = {}
    if fields:
        s.custom_settings["FIELDS"] = fields
    if order:
        s.custom_settings["EXTRACTOR_ORDER"] = order
    s._items_scraped = 0
    s._load_project_schema_fields = lambda project: schema
    return s


def _page(html, listing_data=None, url="https://example.org/post/1"):
    meta = {"listing_data": listing_data} if listing_data is not None else {}
    request = Request(url, meta=meta)
    body = html.encode()
    return HtmlResponse(url, body=body, encoding="utf-8", request=request)


def _run(agen):
    async def collect():
        return [x async for x in agen]

    return asyncio.run(collect())


def _article(spider, response):
    with patch("core.extractors.SmartExtractor", _FakeExtractor):
        items = _run(spider._extract_article(response))
    assert len(items) == 1
    return items[0]


def test_feed_date_fills_undated_page():
    listing = {"published_date": FEED_DATE, "link": "u"}
    item = _article(_spider(), _page("<p>x</p>", listing))
    assert item["published_date"] == FEED_DATE
    assert "link" not in item  # not in the project schema: pruned


def test_page_fields_date_beats_feed_date():
    fields = {
        "published_date": {
            "css": "time::attr(datetime)",
            "processors": [{"type": "parse_datetime"}],
        }
    }
    html = '<time datetime="2024-03-01T08:30:00"></time>'
    item = _article(_spider(fields), _page(html, FEED))
    assert item["published_date"] == PAGE_DATE


def test_feed_value_beats_reader_value():
    item = _article(_spider(), _page("<p>x</p>", {"title": "Feed title"}))
    assert item["title"] == "Feed title"


def test_empty_feed_value_keeps_reader_value():
    listing = {"title": "  ", "author": None}
    item = _article(_spider(), _page("<p>x</p>", listing))
    assert item["title"] == "Reader title"


def test_empty_selector_keeps_feed_value():
    fields = {"published_date": {"css": "time::attr(datetime)"}}
    html = '<time datetime=""></time>'
    item = _article(_spider(fields), _page(html, FEED))
    assert item["published_date"] == FEED_DATE


def test_empty_selector_keeps_reader_value():
    s = _spider({"title": {"css": "h1::text"}})
    item = {"title": "Reader title"}
    s._apply_field_extract(item, _page("<h1> </h1>"))
    assert item["title"] == "Reader title"


def test_from_directive_reads_listing_key():
    fields = {"summary": {"from": "description"}}
    item = _article(
        _spider(fields, schema=SCHEMA + ["summary"]),
        _page("<p>x</p>", {"description": "Feed summary"}),
    )
    assert item["summary"] == "Feed summary"


def test_no_listing_data_unchanged():
    item = _article(_spider(), _page("<p>x</p>"))
    assert item["title"] == "Reader title"
    assert item["published_date"] is None


def test_pure_css_feed_date_beats_meta_fallback():
    fields = {"title": {"css": "h1::text"}}
    html = (
        '<head><meta property="article:published_time" '
        'content="2020-01-01T00:00:00"></head><h1>T</h1>'
    )
    s = _spider(fields, order=["custom"])
    item = _run(s._extract_article(_page(html, FEED)))[0]
    assert item["title"] == "T"
    assert item["published_date"] == FEED_DATE


RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item><title>One</title><link>https://example.org/post/1</link>
<pubDate>Tue, 05 Mar 2024 10:00:00 +0000</pubDate></item>
<item><title>Two</title><link>https://example.org/post/2</link>
<pubDate>Wed, 06 Mar 2024 11:00:00 +0000</pubDate></item>
</channel></rss>"""


def test_feed_iterate_to_parse_article_end_to_end():
    s = _spider()
    s.parse_article = lambda response: s._extract_article(response)
    feed_cb = s._make_callback(
        "parse_feed",
        {
            "iterate": {
                "selector": "item",
                "follow": {
                    "url": {"css": "link::text"},
                    "callback": "parse_article",
                },
            },
            "extract": {
                "published_date": {
                    "css": "pubDate::text",
                    "processors": [{"type": "parse_datetime"}],
                }
            },
        },
    )
    feed = XmlResponse(url="https://example.org/feed.xml", body=RSS)
    requests = _run(feed_cb(feed))
    assert [r.url for r in requests] == [
        "https://example.org/post/1",
        "https://example.org/post/2",
    ]
    req = requests[0]
    page = HtmlResponse(req.url, body=b"<p>x</p>", request=req)
    with patch("core.extractors.SmartExtractor", _FakeExtractor):
        item = _run(req.callback(page))[0]
    assert item["published_date"].isoformat().startswith("2024-03-05T10:00")
