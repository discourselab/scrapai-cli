"""PDF_BUTTONS: a PDF download <button> with no href whose onClick calls
window.open(<pdf url>). On matching browser-rendered pages the browser service
clicks it with window.open replaced by a recorder and adds the captured URLs to
the HTML, where _pdf_links records them as PDF links. Fake page, no browser."""

import asyncio

import pytest
from pydantic import ValidationError
from scrapy.http import HtmlResponse
from scrapy.linkextractors import LinkExtractor

from core.schemas import SpiderSettingsSchema
from handlers.cloudflare_handler import CloudflareDownloadHandler
from spiders.base import _pdf_links
from utils.browser_service import _OPEN_RECORDER, _with_pdf_links, handle_request

pytestmark = pytest.mark.unit

PAGE = "https://e.org/ko/research/publications/aa5"
VIEW = "https://x.supabase.co/functions/v1/view-file?path=pub%2Ffile%2Fa.pdf&name=A"
BUTTON = 'button:has-text("원문 다운로드")'


class FakeButton:
    def __init__(self, page, opens, disabled=False, navigates=False, spins=False):
        self.page, self.opens, self.disabled, self.clicks = page, opens, disabled, 0
        self.navigates, self.spins, self.spinning = navigates, spins, False

    async def is_disabled(self):
        return self.disabled

    async def click(self, timeout=None):
        self.clicks += 1
        self.spinning = self.spins  # icon swapped: the selector stops matching
        if self.navigates:  # onClick sets location.href: a main-frame request
            route = FakeRoute(self.opens, self.page.main_frame)
            await self.page.route_handler(route)
            self.page.navigated.append((self.opens, route.outcome))
        elif self.page.recorder:  # the stub replaced window.open
            self.page.opened.append(self.opens)
        else:
            self.page.navigated.append(self.opens)


class FakeRequest:
    def __init__(self, url, frame):
        self.url, self.frame = url, frame

    def is_navigation_request(self):
        return True


class FakeRoute:
    def __init__(self, url, frame):
        self.request = FakeRequest(url, frame)
        self.outcome = None

    async def abort(self):
        self.outcome = "aborted"

    async def continue_(self):
        self.outcome = "continued"


class FakeNth:
    """A Playwright nth locator: resolved again on every call."""

    def __init__(self, locator, i):
        self.locator, self.i = locator, i

    async def is_disabled(self):
        return await self.locator.matches()[self.i].is_disabled()

    async def click(self, timeout=None):
        await self.locator.matches()[self.i].click(timeout)


class FakeLocator:
    def __init__(self, buttons):
        self.buttons = buttons
        self.first = self

    def matches(self):
        return [b for b in self.buttons if not b.spinning]

    async def wait_for(self, state=None, timeout=None):
        if not self.matches():
            raise TimeoutError("not found")

    async def all(self):
        return [FakeNth(self, i) for i in range(len(self.matches()))]

    async def element_handles(self):
        return self.matches()


class FakePage:
    def __init__(self, url=PAGE):
        self.url = url
        self.buttons = []
        self.selectors = []
        self.recorder = False
        self.opened = []
        self.navigated = []
        self.main_frame = object()
        self.route_handler = None
        self.broken = False

    async def route(self, pattern, handler):
        self.route_handler = handler

    async def unroute(self, pattern, handler):
        self.route_handler = None

    def locator(self, selector):
        self.selectors.append(selector)
        return FakeLocator(self.buttons)

    async def evaluate(self, js):
        if js == _OPEN_RECORDER:
            self.recorder = True
            return None
        if js == "window.__opened":
            if self.broken:
                raise RuntimeError("page crashed")
            return list(self.opened)
        return "UA-1"

    async def wait_for_function(self, js, timeout=None):
        return None


class FakeContext:
    async def cookies(self, url=None):
        return []


class FakeLane:
    def __init__(self, page):
        self.page = page
        self.context = FakeContext()

    async def fetch(self, url, wait_selector=None, wait_timeout=10):
        return "<html><body><p>publication</p></body></html>"


class FakePool:
    def __init__(self, page):
        self.page = page

    async def acquire(self, domain, session_file=None):
        return FakeLane(self.page)


async def _verify(page, **req):
    req = {"action": "cf_verify", "url": PAGE, **req}
    return await handle_request(FakePool(page), req, asyncio.Event())


# --- browser service: the click ---------------------------------------------


async def test_cf_verify_without_pdf_button_clicks_nothing():
    page = FakePage()
    page.buttons = [FakeButton(page, VIEW)]
    resp = await _verify(page)
    assert resp["html"] == "<html><body><p>publication</p></body></html>"
    assert page.selectors == []
    assert page.buttons[0].clicks == 0


async def test_cf_verify_records_window_open_url_as_pdf_link():
    page = FakePage()
    page.buttons = [FakeButton(page, VIEW)]
    resp = await _verify(page, pdf_button=BUTTON)
    assert page.selectors == [BUTTON]
    assert page.buttons[0].clicks == 1
    assert page.navigated == []  # window.open was replaced before the click
    resp_obj = HtmlResponse(url=PAGE, body=resp["html"].encode(), encoding="utf-8")
    assert _pdf_links(resp_obj) == [VIEW]


async def test_cf_verify_skips_disabled_and_missing_buttons():
    page = FakePage()
    page.buttons = [FakeButton(page, VIEW, disabled=True)]
    resp = await _verify(page, pdf_button=BUTTON)
    assert page.buttons[0].clicks == 0
    assert "scrapai-pdf" not in resp["html"]

    empty = FakePage()
    resp = await _verify(empty, pdf_button=BUTTON)
    assert resp["ok"] is True
    assert empty.recorder is False  # no button: window.open left alone
    assert "scrapai-pdf" not in resp["html"]


async def test_cf_verify_clicks_each_match_once_and_keeps_http_urls():
    page = FakePage()
    page.buttons = [
        FakeButton(page, "/files/b.pdf"),
        FakeButton(page, VIEW),
        FakeButton(page, VIEW),
        FakeButton(page, "javascript:void(0)"),
        FakeButton(page, VIEW),
        FakeButton(page, VIEW),
    ]
    resp = await _verify(page, pdf_button=BUTTON)
    assert [b.clicks for b in page.buttons] == [1, 1, 1, 1, 1, 0]  # cap of 5
    assert page.route_handler is None  # navigation block removed afterwards
    resp_obj = HtmlResponse(url=PAGE, body=resp["html"].encode(), encoding="utf-8")
    assert _pdf_links(resp_obj) == ["https://e.org/files/b.pdf", VIEW]


async def test_cf_verify_clicks_every_button_when_a_click_changes_the_matches():
    page = FakePage()
    urls = [f"https://e.org/files/{n}.pdf" for n in "abcde"]
    page.buttons = [FakeButton(page, u, spins=True) for u in urls]
    resp = await _verify(page, pdf_button=BUTTON)
    assert [b.clicks for b in page.buttons] == [1, 1, 1, 1, 1]
    resp_obj = HtmlResponse(url=PAGE, body=resp["html"].encode(), encoding="utf-8")
    assert _pdf_links(resp_obj) == urls


async def test_cf_verify_aborts_navigation_during_clicks():
    page = FakePage()
    page.buttons = [FakeButton(page, VIEW, navigates=True)]
    resp = await _verify(page, pdf_button=BUTTON)
    assert page.navigated == [(VIEW, "aborted")]
    assert resp["ok"] is True


async def test_cf_verify_keeps_the_html_when_the_button_step_fails():
    page = FakePage()
    page.buttons = [FakeButton(page, VIEW)]
    page.broken = True
    resp = await _verify(page, pdf_button=BUTTON)
    assert resp["ok"] is True
    assert resp["html"] == "<html><body><p>publication</p></body></html>"


# --- the HTML hand-over and the harvest -------------------------------------


def test_captured_links_are_harvested_but_never_followed():
    html = _with_pdf_links('<html><body><a href="/p2">next</a></body></html>', [VIEW])
    resp = HtmlResponse(url=PAGE, body=html.encode(), encoding="utf-8")
    assert _pdf_links(resp) == [VIEW]
    assert [
        link.url for link in LinkExtractor(tags=("a", "link")).extract_links(resp)
    ] == ["https://e.org/p2"]


def test_pdf_links_unchanged_without_captured_links():
    html = '<a href="/a.pdf">A</a><a href="/page.html">B</a>'
    resp = HtmlResponse(url=PAGE, body=html.encode(), encoding="utf-8")
    assert _pdf_links(resp) == ["https://e.org/a.pdf"]


def test_with_pdf_links_without_body_tag_appends():
    assert _with_pdf_links("<div>x</div>", ["https://a/b?x=1&y=2"]) == (
        '<div>x</div><link rel="scrapai-pdf" data-url="https://a/b?x=1&amp;y=2">'
    )


# --- the handler: which pages ask for a click --------------------------------


async def _sent_button(monkeypatch, settings, url):
    sent = {}

    def fake_request(action, **kw):
        sent.update(kw)
        return {"ok": True, "html": "<html></html>", "cookies": {}, "user_agent": "U"}

    monkeypatch.setattr("utils.browser_client.request", fake_request)

    class S:
        name = "s"
        custom_settings = settings

    await CloudflareDownloadHandler({})._verify_via_service(url, S())
    return sent["pdf_button"]


async def test_handler_sends_the_button_only_for_matching_urls(monkeypatch):
    settings = {
        "PDF_BUTTONS": [
            {"match": r"/research/publications/[0-9a-f-]+$", "selector": BUTTON}
        ]
    }
    assert await _sent_button(monkeypatch, settings, PAGE) == BUTTON
    listing = "https://e.org/ko/research/publications"
    assert await _sent_button(monkeypatch, settings, listing) is None
    assert await _sent_button(monkeypatch, {}, PAGE) is None


# --- config validation --------------------------------------------------------


def test_pdf_buttons_setting_is_validated():
    ok = SpiderSettingsSchema(PDF_BUTTONS=[{"match": "/pub/", "selector": BUTTON}])
    assert ok.PDF_BUTTONS[0].selector == BUTTON
    with pytest.raises(ValidationError):
        SpiderSettingsSchema(PDF_BUTTONS=[{"match": "(", "selector": BUTTON}])
    with pytest.raises(ValidationError):
        SpiderSettingsSchema(PDF_BUTTONS=[{"match": "/pub/"}])
    with pytest.raises(ValidationError):
        SpiderSettingsSchema(PDF_BUTTONS=[{"match": "", "selector": BUTTON}])
    with pytest.raises(ValidationError):
        SpiderSettingsSchema(
            PDF_BUTTONS=[{"match": "/pub/", "selector": BUTTON, "url": "x"}]
        )
