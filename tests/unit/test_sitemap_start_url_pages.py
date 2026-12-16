"""SITEMAP_START_URL_PAGES: non-sitemap start URLs saved as pages.

See docs/requests/39.
"""

import asyncio
import logging
from unittest.mock import MagicMock, Mock, patch

import pytest
from pydantic import ValidationError
from scrapy.crawler import Crawler
from scrapy.dupefilters import RFPDupeFilter
from scrapy.http import HtmlResponse, Request, XmlResponse

from core.models import Spider
from core.schemas import SpiderSettingsSchema
from spiders.sitemap_spider import SitemapDatabaseSpider

SITEMAP = "https://example.org/sitemap.xml"
PAGE = "https://example.org/projects/monitor"
OTHER = "https://example.org/about"
REDE = "https://example.org/projects/rede"
LOGGER = "spiders.sitemap_spider"
SAVED = "is not a sitemap: saved as a page"
NO_RULE = "not saved: no rule matched"

URLSET = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    b"<url><loc>https://example.org/projects/monitor</loc></url>"
    b"<url><loc>https://example.org/projects/rede</loc></url>"
    b"</urlset>"
)
HTML = b"<html><body><h1>Monitor</h1><a href='/projects/x'>x</a></body></html>"


def _setting(key, value):
    s = Mock()
    s.key, s.value = key, value
    return s


def _rule(allow, callback="parse_article"):
    r = Mock()
    r.allow_patterns, r.deny_patterns = allow, []
    r.callback, r.priority = callback, 0
    return r


def _spider(mock_get_db, on, rules=None, start_urls=(SITEMAP, PAGE)):
    rec = Mock(spec=Spider)
    rec.id, rec.name, rec.active = 1, "example_org", True
    rec.allowed_domains = ["example.org"]
    rec.start_urls = list(start_urls)
    rec.rules = rules if rules is not None else [_rule(["/projects/"])]
    rec.callbacks_config = {}
    rec.settings = [_setting("USE_SITEMAP", "true")]
    if on is not None:
        rec.settings.append(_setting("SITEMAP_START_URL_PAGES", on))
    db = Mock()
    db.query.return_value.filter.return_value.first.return_value = rec
    db.query.return_value.filter.return_value.all.return_value = [rec]
    cm = MagicMock()
    cm.__enter__.return_value = db
    mock_get_db.return_value = cm
    return SitemapDatabaseSpider.from_crawler(
        Crawler(SitemapDatabaseSpider), spider_name="example_org"
    )


async def _fake_parse_article(self, response):
    yield {"url": response.url, "via": "parse_article"}


def _collect(agen):
    async def run():
        return [x async for x in agen]

    return asyncio.run(run())


def _html(url):
    return HtmlResponse(url=url, body=HTML, encoding="utf-8")


def _xml(url):
    return XmlResponse(url=url, body=URLSET, encoding="utf-8")


@pytest.fixture
def get_db():
    with patch("spiders.sitemap_spider.get_db") as m, patch.object(
        SitemapDatabaseSpider, "parse_article", _fake_parse_article
    ):
        yield m


@pytest.mark.unit
class TestSettingOff:
    def test_off_start_requests_unchanged(self, get_db):
        spider = _spider(get_db, on=None)
        reqs = _collect(spider.start())
        assert [r.url for r in reqs] == [SITEMAP, PAGE]
        assert all(r.callback == spider._parse_sitemap for r in reqs)

    def test_off_html_start_url_dropped(self, get_db):
        spider = _spider(get_db, on="false")
        req = _collect(spider.start())[1]
        assert req.callback == spider._parse_sitemap
        assert list(spider._parse_sitemap(_html(PAGE))) == []


@pytest.mark.unit
class TestSettingOn:
    def test_both_start_urls_requested(self, get_db):
        spider = _spider(get_db, on="true")
        reqs = _collect(spider.start())
        assert [r.url for r in reqs] == [SITEMAP, PAGE]
        assert all(r.callback == spider._route_start_url for r in reqs)

    def test_html_start_url_saved_via_matching_rule(self, get_db, caplog):
        spider = _spider(get_db, on="true")
        with caplog.at_level(logging.INFO, logger=LOGGER):
            out = _collect(spider._route_start_url(_html(PAGE), PAGE))
        assert out == [{"url": PAGE, "via": "parse_article"}]
        assert f"Start URL {PAGE} {SAVED}" in caplog.text

    def test_no_links_followed(self, get_db):
        spider = _spider(get_db, on="true")
        out = _collect(spider._route_start_url(_html(PAGE), PAGE))
        assert not any(isinstance(x, Request) for x in out)

    def test_no_matching_rule_not_saved_and_logged(self, get_db, caplog):
        spider = _spider(get_db, on="true", start_urls=(SITEMAP, OTHER))
        with caplog.at_level(logging.INFO, logger=LOGGER):
            out = _collect(spider._route_start_url(_html(OTHER), OTHER))
        assert out == []
        assert f"Start URL {OTHER} {NO_RULE}" in caplog.text

    def test_sitemap_start_url_goes_sitemap_way(self, get_db):
        spider = _spider(get_db, on="true")
        out = _collect(spider._route_start_url(_xml(SITEMAP), SITEMAP))
        assert [r.url for r in out] == [PAGE, REDE]
        assert all(r.callback == spider.parse_article for r in out)

    def test_sitemap_url_serving_html_stays_on_sitemap_path(self, get_db):
        # A block page served at the sitemap URL is not saved as a page.
        spider = _spider(get_db, on="true", rules=[_rule([])])
        resp = HtmlResponse(url=SITEMAP, body=HTML, encoding="utf-8")
        assert _collect(spider._route_start_url(resp, start_url=SITEMAP)) == []

    def test_url_in_start_urls_and_sitemap_fetched_once(self, get_db):
        spider = _spider(get_db, on="true")
        start = _collect(spider.start())
        from_sitemap = _collect(
            spider._route_start_url(_xml(SITEMAP), start_url=SITEMAP)
        )
        df = RFPDupeFilter()
        seen = [r.url for r in start + from_sitemap if not df.request_seen(r)]
        assert seen.count(PAGE) == 1


@pytest.mark.unit
class TestImportValidation:
    def test_bool_accepted(self):
        assert SpiderSettingsSchema(
            SITEMAP_START_URL_PAGES=True
        ).SITEMAP_START_URL_PAGES

    def test_default_off(self):
        assert SpiderSettingsSchema().SITEMAP_START_URL_PAGES is None

    def test_non_bool_rejected(self):
        with pytest.raises(ValidationError):
            SpiderSettingsSchema(SITEMAP_START_URL_PAGES="sometimes")
