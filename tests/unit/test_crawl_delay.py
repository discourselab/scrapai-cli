"""DOWNLOAD_DELAY (the robots Crawl-delay floor) binds site-wide."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from scrapy import Request
from scrapy.settings import Settings

from middlewares import SiteSlotMiddleware
from spiders.base import BaseDBSpiderMixin
from spiders.database_spider import DatabaseSpider


def _apply(delay):
    settings = Settings({"AUTOTHROTTLE_MAX_DELAY": 10})
    crawler = SimpleNamespace(settings=settings)
    spider = SimpleNamespace(custom_settings={"DOWNLOAD_DELAY": delay})
    BaseDBSpiderMixin._apply_cf_to_crawler(spider, crawler)
    return settings.getfloat("AUTOTHROTTLE_MAX_DELAY")


class TestAutoThrottleMax:
    def test_max_raised_to_download_delay(self):
        assert _apply(30) == 30

    def test_max_kept_when_delay_below(self):
        assert _apply(5) == 10


class _FakePaginator:
    seen = []

    def __init__(self, **kwargs):
        _FakePaginator.seen.append(kwargs["click_delay"])

    async def stream(self):
        return
        yield


def _click_delay(download_delay, click_delay=None):
    cfg = {
        "url": "https://example.org/list",
        "link_selector": "a",
        "next_selector": "b",
    }
    if click_delay is not None:
        cfg["click_delay"] = click_delay
    spider = DatabaseSpider.__new__(DatabaseSpider)
    spider.start_urls = []
    spider.custom_settings = {"PAGINATED_LISTINGS": [cfg]}
    spider.settings = Settings({"DOWNLOAD_DELAY": download_delay})
    _FakePaginator.seen = []

    async def drain():
        return [r async for r in spider.start()]

    with patch("utils.browser_paginator.BrowserPaginator", _FakePaginator):
        asyncio.run(drain())
    return _FakePaginator.seen[0]


class TestPaginatorClickDelay:
    def test_click_delay_raised_to_download_delay(self):
        assert _click_delay(20) == 20

    def test_longer_click_delay_kept(self):
        assert _click_delay(1, click_delay=4) == 4

    def test_default_kept_without_delay(self):
        assert _click_delay(0) == 1.5


def _slot(url, **meta):
    request = Request(url, meta=meta)
    SiteSlotMiddleware().process_request(request)
    return request.meta["download_slot"]


class TestSiteSlot:
    def test_subdomains_share_one_slot(self):
        hosts = ["www.example.org", "ja.example.org", "donate-ja.example.org"]
        assert {_slot(f"https://{h}/p") for h in hosts} == {"example.org"}

    @pytest.mark.parametrize("url", ["https://a.github.io/", "https://b.github.io/"])
    def test_private_suffix_sites_stay_apart(self, url):
        assert _slot(url) == url.split("/")[2]

    def test_ip_and_unlisted_hosts_fall_back_to_hostname(self):
        assert _slot("http://127.0.0.1:8000/x") == "127.0.0.1"
        assert _slot("http://localhost/x") == "localhost"

    def test_slot_set_elsewhere_is_kept(self):
        assert _slot("https://www.example.org/", download_slot="custom") == "custom"

    def test_redirect_gets_slot_of_new_site(self):
        request = Request("https://www.example.org/")
        SiteSlotMiddleware().process_request(request)
        moved = request.replace(url="https://www.example.net/")
        SiteSlotMiddleware().process_request(moved)
        assert moved.meta["download_slot"] == "example.net"

    def test_foreign_slot_kept_after_redirect(self):
        request = Request("https://www.example.org/", meta={"download_slot": "x"})
        SiteSlotMiddleware().process_request(request)
        moved = request.replace(url="https://www.example.net/")
        SiteSlotMiddleware().process_request(moved)
        assert moved.meta["download_slot"] == "x"
