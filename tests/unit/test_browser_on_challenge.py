"""Challenged pages rendered once on the browser service's lane for challenged
pages (docs/requests/48). No browser: the service, the lanes and the browser
client are fakes."""

import asyncio
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from scrapy.exceptions import IgnoreRequest
from scrapy.http import HtmlResponse, Request
from scrapy.utils.defer import ensure_awaitable
from scrapy.utils.test import get_crawler

import middlewares
from middlewares import ChallengePageMiddleware
from tests.unit.test_challenge_pages import AWS_WAF, VERCEL, _article
from utils import browser_client
from utils import browser_service
from utils.browser_service import _open_reserved_lane, handle_request
from utils.cf_browser import CloudflareBrowserClient
from utils.lane_pool import LanePool, ReservedLane

pytestmark = pytest.mark.unit

URL = "https://example.org/news/1"


# --- middleware --------------------------------------------------------------


def _mw(**settings):
    crawler = get_crawler(settings_dict=settings)
    crawler.stats = MagicMock()
    return ChallengePageMiddleware.from_crawler(crawler)


def _on(**settings):
    return _mw(BROWSER_ON_CHALLENGE=True, PROXY_TYPE="auto", **settings)


def _resp(url, body, status=200):
    return HtmlResponse(
        url=url,
        status=status,
        body=body.encode("utf-8"),
        headers={"Content-Type": "text/html; charset=utf-8"},
        encoding="utf-8",
        request=Request(url),
    )


class FakeService:
    """Stands in for utils.browser_client: records each request."""

    def __init__(self, monkeypatch, answer=None, up=True):
        self.calls = []
        self.threads = []
        self.answer = answer
        self.up = up
        monkeypatch.setattr(browser_client, "request", self.request)
        monkeypatch.setattr(browser_client, "ensure_running", lambda: self.up)

    def request(self, action, timeout=180, **kwargs):
        self.calls.append((action, timeout, kwargs))
        self.threads.append(threading.current_thread())
        return self.answer


def _ok(html, status=200, url=None):
    return {"ok": True, "html": html, "status": status, "url": url or URL}


def _counted(mw):
    return [c.args[0] for c in mw.crawler.stats.inc_value.call_args_list]


async def _run(mw, request, response):
    return await ensure_awaitable(mw.process_response(request, response))


def test_setting_off_keeps_the_drop(monkeypatch):
    service = FakeService(monkeypatch)
    mw = _mw()
    with pytest.raises(IgnoreRequest):
        mw.process_response(Request(URL), _resp(URL, AWS_WAF))
    resp = _resp(URL, AWS_WAF, status=405)
    assert mw.process_response(Request(URL), resp) is resp
    assert service.calls == []
    assert _counted(mw) == ["challenge/aws_waf"]


async def test_challenge_is_rendered_once_and_reaches_the_spider(monkeypatch):
    page = _article()
    final = "https://example.org/news/1/"
    service = FakeService(monkeypatch, _ok(page, status=203, url=final))
    mw = _on(CF_WAIT_SELECTOR="h1")
    req = Request(URL)
    out = await _run(mw, req, _resp(URL, AWS_WAF, status=405))
    assert isinstance(out, HtmlResponse)
    assert out.status == 203 and out.url == final
    assert out.text == page and out.request is req
    assert len(service.calls) == 1
    action, timeout, kwargs = service.calls[0]
    assert action == "cf_verify" and timeout == mw.RENDER_TIMEOUT
    assert kwargs["url"] == URL and kwargs["wait_selector"] == "h1"
    assert kwargs["on_challenge"] is True and kwargs["reverify"] is True
    assert kwargs["session"] is None
    assert _counted(mw) == ["browser_on_challenge/rendered"]


async def test_render_runs_in_a_worker_thread(monkeypatch):
    # The blocking socket call never runs on the event loop's thread.
    service = FakeService(monkeypatch, _ok(_article()))
    await _run(_on(), Request(URL), _resp(URL, AWS_WAF))
    assert service.threads[0] is not threading.main_thread()


async def test_still_challenged_after_render_is_dropped(monkeypatch):
    service = FakeService(monkeypatch, _ok(VERCEL))
    mw = _on()
    with pytest.raises(IgnoreRequest):
        await _run(mw, Request(URL), _resp(URL, AWS_WAF))
    assert len(service.calls) == 1
    assert _counted(mw) == ["browser_on_challenge/failed", "challenge/vercel"]


@pytest.mark.parametrize(
    "answer", [None, {"ok": False, "error": "render timed out"}], ids=["none", "error"]
)
async def test_failed_render_is_dropped_without_a_second_request(monkeypatch, answer):
    service = FakeService(monkeypatch, answer)
    mw = _on()
    with pytest.raises(IgnoreRequest):
        await _run(mw, Request(URL), _resp(URL, AWS_WAF, status=405))
    assert len(service.calls) == 1
    assert _counted(mw) == ["browser_on_challenge/failed", "challenge/aws_waf"]


@pytest.mark.parametrize(
    "error", [ValueError("truncated reply"), None], ids=["raises", "not_a_dict"]
)
async def test_unexpected_service_reply_is_dropped(monkeypatch, error):
    # Anything _call_service raises besides OSError (a truncated JSON reply)
    # or a reply that is not a dict fails the render the normal way.
    calls = []

    def request(action, timeout=180, **kwargs):
        calls.append(action)
        if error is not None:
            raise error
        return ["not", "a", "dict"]

    monkeypatch.setattr(browser_client, "request", request)
    monkeypatch.setattr(browser_client, "ensure_running", lambda: True)
    mw = _on()
    with pytest.raises(IgnoreRequest):
        await _run(mw, Request(URL), _resp(URL, AWS_WAF, status=405))
    assert calls == ["cf_verify"]
    assert _counted(mw) == ["browser_on_challenge/failed", "challenge/aws_waf"]


async def test_service_down_is_dropped_and_the_crawl_goes_on(monkeypatch):
    service = FakeService(monkeypatch, up=False)
    mw = _on()
    with pytest.raises(IgnoreRequest):
        await _run(mw, Request(URL), _resp(URL, AWS_WAF))
    assert service.calls == []
    assert _counted(mw) == ["browser_on_challenge/failed", "challenge/aws_waf"]


async def test_normal_page_is_not_rendered(monkeypatch):
    service = FakeService(monkeypatch)
    resp = _resp(URL, _article())
    assert _on().process_response(Request(URL), resp) is resp
    assert service.calls == []


@pytest.mark.parametrize(
    "url", ["https://example.org/files/report.pdf", "https://example.org/a.docx"]
)
def test_non_html_url_is_not_rendered(monkeypatch, url):
    service = FakeService(monkeypatch)
    mw = _on()
    with pytest.raises(IgnoreRequest):
        mw.process_response(Request(url), _resp(url, AWS_WAF))
    resp = _resp(url, AWS_WAF, status=405)
    assert mw.process_response(Request(url), resp) is resp
    assert service.calls == []
    assert "browser_on_challenge/refused" in _counted(mw)


@pytest.mark.parametrize(
    "settings,meta",
    [
        ({"PROXY_FROM_START": True}, {}),
        ({"PROXY_TYPE": "datacenter"}, {}),
        ({}, {"proxy": "http://proxy.example:8080"}),
    ],
    ids=["proxy_from_start", "proxy_type", "request_proxied"],
)
def test_proxied_request_is_refused(monkeypatch, settings, meta):
    service = FakeService(monkeypatch)
    mw = _mw(BROWSER_ON_CHALLENGE=True, **{"PROXY_TYPE": "auto", **settings})
    with pytest.raises(IgnoreRequest):
        mw.process_response(Request(URL, meta=meta), _resp(URL, AWS_WAF))
    assert service.calls == []
    assert _counted(mw) == ["browser_on_challenge/refused", "challenge/aws_waf"]


def test_session_spider_ignores_the_setting_with_a_warning(monkeypatch, caplog):
    service = FakeService(monkeypatch)
    mw = _on(SESSION="example_org")
    resp = _resp(URL, AWS_WAF, status=405)
    assert mw.process_response(Request(URL), resp) is resp  # as without it
    assert service.calls == []
    assert "ignored on a SESSION spider" in caplog.text


@pytest.mark.parametrize("flag", ["CLOUDFLARE_ENABLED", "BROWSER_ENABLED"])
def test_browser_spider_never_reaches_the_reserved_lane(monkeypatch, flag):
    service = FakeService(monkeypatch)
    mw = _on(**{flag: True})
    with pytest.raises(IgnoreRequest):
        mw.process_response(Request(URL), _resp(URL, AWS_WAF))
    assert service.calls == []


class FakeDownloader:
    def __init__(self, delay, lastseen):
        self.slots = {"example.org": SimpleNamespace(delay=delay, lastseen=lastseen)}

    def get_slot_key(self, request):
        return "example.org"


async def test_render_keeps_the_site_spacing(monkeypatch):
    FakeService(monkeypatch, _ok(_article()))
    mw = _on(DOWNLOAD_DELAY=2)
    # Scrapy's slots keep time.monotonic(), not wall time.
    downloader = FakeDownloader(delay=5, lastseen=time.monotonic())
    mw.crawler.engine = SimpleNamespace(downloader=downloader)
    waits = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds):
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(middlewares.asyncio, "sleep", fake_sleep)
    before = time.monotonic()
    await _run(mw, Request(URL), _resp(URL, AWS_WAF))
    # Slot delay (5 s) beats DOWNLOAD_DELAY (2 s), counted from the download.
    assert len(waits) == 1 and 4 < waits[0] <= 5
    # The render counts as the site's last request for the next download.
    lastseen = downloader.slots["example.org"].lastseen
    assert before <= lastseen <= time.monotonic()
    # A second render of the same site waits after the first one.
    downloader.slots["example.org"].delay = 0
    await _run(mw, Request(URL + "?2"), _resp(URL + "?2", AWS_WAF))
    assert len(waits) == 2 and 1 < waits[1] <= 2


async def test_site_downloads_wait_while_the_render_runs(monkeypatch):
    """slot.lastseen is kept fresh during a render, so Scrapy starts no
    download of the site before `delay` after the render ends."""
    downloader = FakeDownloader(delay=0.5, lastseen=time.monotonic() - 10)
    slot = downloader.slots["example.org"]
    seen = []

    def slow_request(action, timeout=180, **kwargs):
        start = time.monotonic()
        while time.monotonic() - start < 1.3:
            seen.append(time.monotonic() - slot.lastseen)
            time.sleep(0.1)
        return _ok(_article())

    monkeypatch.setattr(browser_client, "request", slow_request)
    monkeypatch.setattr(browser_client, "ensure_running", lambda: True)
    mw = _on()
    mw.crawler.engine = SimpleNamespace(downloader=downloader)
    await _run(mw, Request(URL), _resp(URL, AWS_WAF))
    assert max(seen) < 1.2  # refreshed about once a second, never stale
    assert time.monotonic() - slot.lastseen < 0.5


async def test_service_that_cannot_start_is_tried_once(monkeypatch):
    service = FakeService(monkeypatch, up=False)
    starts = []
    monkeypatch.setattr(
        browser_client, "ensure_running", lambda: starts.append(1) or False
    )
    mw = _on()
    for n in range(3):
        with pytest.raises(IgnoreRequest):
            await _run(mw, Request(f"{URL}?{n}"), _resp(f"{URL}?{n}", AWS_WAF))
    assert starts == [1] and service.calls == []


# --- browser service ---------------------------------------------------------

AWS_WAF_PAGE = AWS_WAF
REAL_PAGE = "<html><head><title>Report</title></head><body>text</body></html>"


class FakeLane:
    """One tab: fetch() records the URL and sets last_status/last_url."""

    def __init__(self, pages=None, delay=0, verify=True):
        self.pages = pages or {}
        self.delay = delay
        self.verify = verify
        self.fetched = []
        self.verified = []
        self.active = 0
        self.max_active = 0
        self.page = Mock(is_closed=Mock(return_value=False), goto=AsyncMock())

    async def fetch(self, url, wait_selector=None, wait_timeout=10):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.fetched.append(url)
        self.last_status, self.last_url = 200, url + "#final"
        await asyncio.sleep(self.delay)
        self.active -= 1
        queue = self.pages.get(url)
        return queue.pop(0) if isinstance(queue, list) else REAL_PAGE + url

    async def verify_cloudflare(self, url):
        self.verified.append(url)
        return self.verify


class FakePool:
    def __init__(self):
        self.acquired = []

    async def acquire(self, domain, session_file=None):
        self.acquired.append(domain)
        lane = FakeLane()
        lane.context = Mock(cookies=AsyncMock(return_value=[]))
        lane.page = Mock(evaluate=AsyncMock(return_value="UA"))
        return lane


def _reserved(lane, max_waiting=8):
    opened = []

    async def open_lane():
        opened.append(lane)
        return lane

    closed = []

    async def close_lane(lane):
        closed.append(lane)

    reserved = ReservedLane(open_lane, close_lane, max_waiting=max_waiting)
    reserved.opened, reserved.closed = opened, closed
    return reserved


def _req(url):
    return {"action": "cf_verify", "url": url, "on_challenge": True, "reverify": True}


async def test_on_challenge_request_uses_only_the_reserved_lane():
    pool, lane = FakePool(), FakeLane()
    reserved = _reserved(lane)
    resp = await handle_request(pool, _req(URL), asyncio.Event(), reserved=reserved)
    assert resp["ok"] and resp["url"] == URL + "#final" and resp["status"] == 200
    assert pool.acquired == [] and lane.fetched == [URL]


async def test_regular_request_never_gets_the_reserved_lane():
    pool, lane = FakePool(), FakeLane()
    reserved = _reserved(lane)
    req = {"action": "cf_verify", "url": URL}
    resp = await handle_request(pool, req, asyncio.Event(), reserved=reserved)
    assert resp["ok"] and pool.acquired == ["example.org"]
    assert reserved.opened == [] and lane.fetched == []


async def test_two_sites_share_the_lane_one_at_a_time_in_order():
    lane = FakeLane(delay=0.01)
    reserved = _reserved(lane)
    urls = ["https://a.example/1", "https://b.example/2", "https://a.example/3"]
    results = await asyncio.gather(
        *(
            handle_request(FakePool(), _req(u), asyncio.Event(), reserved=reserved)
            for u in urls
        )
    )
    assert lane.max_active == 1  # never two renders on the tab at once
    assert lane.fetched == urls  # first in, first out
    for url, resp in zip(urls, results):  # no crossed status/URL/page
        assert resp["url"] == url + "#final" and resp["html"].endswith(url)
    assert reserved.opened == [lane]  # opened once, lazily


async def test_challenge_on_the_lane_is_solved_then_fetched_again():
    lane = FakeLane(pages={URL: [AWS_WAF_PAGE, REAL_PAGE]})
    resp = await browser_service._render_on_challenge(_reserved(lane), _req(URL))
    assert resp["ok"] and resp["html"] == REAL_PAGE
    assert lane.verified == [URL] and lane.fetched == [URL, URL]


async def test_failed_solve_fails_this_render_only():
    lane = FakeLane(pages={URL: [AWS_WAF_PAGE]}, verify=False)
    resp = await browser_service._render_on_challenge(_reserved(lane), _req(URL))
    assert resp == {"ok": False, "error": "challenge not passed"}


async def test_render_over_budget_times_out(monkeypatch):
    monkeypatch.setattr(browser_service, "RESERVED_RENDER_BUDGET", 0.01)
    lane = FakeLane(delay=1)
    resp = await browser_service._render_on_challenge(_reserved(lane), _req(URL))
    assert resp == {"ok": False, "error": "render timed out"}


async def test_queued_request_whose_client_left_is_skipped():
    lane = FakeLane(delay=0.02)
    reserved = _reserved(lane)
    first = asyncio.ensure_future(
        browser_service._render_on_challenge(reserved, _req("https://a.example/1"))
    )
    await asyncio.sleep(0)
    gone = await browser_service._render_on_challenge(
        reserved, _req("https://b.example/2"), client_gone=lambda: True
    )
    assert gone == {"ok": False, "error": "client gone"}
    assert (await first)["ok"]
    assert lane.fetched == ["https://a.example/1"]


async def test_queue_is_capped():
    lane = FakeLane(delay=0.02)
    reserved = _reserved(lane, max_waiting=1)
    first = asyncio.ensure_future(
        browser_service._render_on_challenge(reserved, _req("https://a.example/1"))
    )
    await asyncio.sleep(0)
    second = asyncio.ensure_future(
        browser_service._render_on_challenge(reserved, _req("https://b.example/2"))
    )
    await asyncio.sleep(0)
    third = await browser_service._render_on_challenge(
        reserved, _req("https://c.example/3")
    )
    assert third == {"ok": False, "error": "reserved lane busy"}
    assert (await first)["ok"] and (await second)["ok"]


async def test_reserved_lane_is_never_lane_zero():
    parent = CloudflareBrowserClient()
    lane = CloudflareBrowserClient()
    parent.attach_lane = AsyncMock(return_value=lane)
    got = await _open_reserved_lane(parent)
    assert got is lane and got is not parent
    parent.attach_lane.assert_awaited_once_with()
    # fetch() never verifies (or relaunches the browser) on its own there.
    assert got.cf_verified is True
    assert got.verify_budget == browser_service.RESERVED_VERIFY_BUDGET


async def test_pool_eviction_never_touches_the_reserved_lane():
    opened, closed = [], []

    async def open_lane(session_file=None):
        opened.append(Mock())
        return opened[-1]

    async def close_lane(lane):
        closed.append(lane)

    pool = LanePool(open_lane, close_lane, max_lanes=1)
    reserved_lane = FakeLane()
    reserved = _reserved(reserved_lane)
    await browser_service._render_on_challenge(reserved, _req(URL))
    await pool.acquire("a.example")
    await pool.acquire("b.example")  # evicts a.example's lane
    await pool.close()
    assert reserved_lane not in closed and reserved.closed == []
    await reserved.close()
    assert reserved.closed == [reserved_lane]


class FakeReader:
    def __init__(self, req, disconnects=False):
        self.line = (json.dumps(req) + "\n").encode()
        self.disconnects = disconnects

    async def readline(self):
        return self.line

    async def read(self, n):
        if self.disconnects:
            return b""
        await asyncio.Event().wait()  # the client keeps waiting


class FakeWriter:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    async def drain(self):
        pass

    def close(self):
        pass


async def test_service_wiring(monkeypatch):
    """_run with a fake browser and server: on-challenge requests reach the
    reserved lane through handle(), a client that left is skipped, and
    shutdown closes the reserved lane."""
    lane = FakeLane()
    lane.close_lane = AsyncMock()
    browser = object()
    lane.browser = browser

    class FakeBrowser:
        launched_proxy = None

        def __init__(self, **kwargs):
            self.browser = browser

        async def start(self):
            pass

        async def close(self):
            pass

        async def attach_lane(self, session_file=None):
            return lane

    captured = {}

    class FakeServer:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    async def fake_start_server(handle, host, port):
        captured["handle"] = handle
        return FakeServer()

    monkeypatch.setattr(browser_service, "CloudflareBrowserClient", FakeBrowser)
    monkeypatch.setattr(browser_service, "_sweep_orphans", lambda: None)
    monkeypatch.setattr(browser_service.asyncio, "start_server", fake_start_server)
    run = asyncio.ensure_future(browser_service._run(0, "none", 2))
    while "handle" not in captured:
        await asyncio.sleep(0)
    handle = captured["handle"]

    # The second client leaves while the first one's render runs: its turn
    # is skipped, nothing fetched for it.
    lane.delay = 0.02
    first, second = FakeWriter(), FakeWriter()
    gone = FakeReader(_req("https://b.example/2"), disconnects=True)
    await asyncio.gather(handle(FakeReader(_req(URL)), first), handle(gone, second))
    assert json.loads(first.data)["ok"] and lane.fetched == [URL]
    assert json.loads(second.data)["error"] == "client gone"

    await handle(FakeReader({"action": "shutdown"}), FakeWriter())
    await run
    lane.close_lane.assert_awaited_once()


# --- verify_cloudflare -------------------------------------------------------


def _client(contents, monkeypatch, budget=120, all_vendors=True):
    from utils import cf_browser

    async def no_sleep(seconds):
        pass

    monkeypatch.setattr(cf_browser.asyncio, "sleep", no_sleep)
    client = CloudflareBrowserClient()
    client.verify_budget = budget
    client.all_vendors = all_vendors
    client.page = Mock(
        goto=AsyncMock(),
        title=AsyncMock(return_value="Human Verification"),
        content=AsyncMock(side_effect=contents),
    )
    client._click_turnstile = AsyncMock(return_value=False)
    return client


async def test_verify_waits_out_another_vendors_challenge(monkeypatch):
    page = _article()
    client = _client([AWS_WAF, page, page], monkeypatch)
    assert await client.verify_cloudflare(URL) is True
    assert client.page.title.await_count == 2  # the AWS WAF page was not passed


async def test_verify_budget_bounds_the_wait(monkeypatch):
    client = _client([AWS_WAF] * 10, monkeypatch, budget=10)
    assert await client.verify_cloudflare(URL) is False
    assert client.page.title.await_count == 2  # 10 s at one check per 5 s


async def test_pool_lanes_verify_as_before(monkeypatch):
    # Only the lane for challenged pages waits out other vendors' pages; a
    # pool lane passes them as before (and so never escalates for them).
    client = _client([AWS_WAF, AWS_WAF], monkeypatch, all_vendors=False)
    assert await client.verify_cloudflare(URL) is True
    assert client.page.title.await_count == 1


async def test_reserved_lane_waits_out_all_vendors():
    parent = CloudflareBrowserClient()
    parent.attach_lane = AsyncMock(return_value=CloudflareBrowserClient())
    lane = await _open_reserved_lane(parent)
    assert lane.all_vendors is True
    assert CloudflareBrowserClient().all_vendors is False


async def test_proxied_service_refuses_renders():
    lane = FakeLane()
    resp = await browser_service._render_on_challenge(
        _reserved(lane), _req(URL), proxied=lambda: True
    )
    assert resp == {"ok": False, "error": "the browser service runs via a proxy"}
    assert lane.fetched == []


async def test_escalation_while_queued_refuses_the_render():
    # Lane 0 escalates to a proxy while a render waits for the lane.
    lane = FakeLane(delay=0.02)
    reserved = _reserved(lane)
    via_proxy = []
    first = asyncio.ensure_future(
        browser_service._render_on_challenge(
            reserved, _req("https://a.example/1"), proxied=lambda: bool(via_proxy)
        )
    )
    await asyncio.sleep(0)
    second = asyncio.ensure_future(
        browser_service._render_on_challenge(
            reserved, _req("https://b.example/2"), proxied=lambda: bool(via_proxy)
        )
    )
    await asyncio.sleep(0)
    via_proxy.append(True)
    assert (await first)["ok"]
    assert await second == {
        "ok": False,
        "error": "the browser service runs via a proxy",
    }
    assert lane.fetched == ["https://a.example/1"]


async def test_escalation_while_the_lane_opens_refuses_the_render():
    lane = FakeLane()
    via_proxy = []

    async def open_lane():
        via_proxy.append(True)  # escalated while the lane was being opened
        return lane

    async def close_lane(lane):
        pass

    reserved = ReservedLane(open_lane, close_lane)
    resp = await browser_service._render_on_challenge(
        reserved, _req(URL), proxied=lambda: bool(via_proxy)
    )
    assert resp == {"ok": False, "error": "the browser service runs via a proxy"}
    assert lane.fetched == []
    assert not reserved.lock.locked()


def test_launched_proxy_follows_the_chain_to_its_end():
    assert CloudflareBrowserClient().launched_proxy is None
    client = CloudflareBrowserClient(proxy_chain=[None, "http://proxy.example:8080"])
    assert client.launched_proxy is None
    client._chain_index = 1
    assert client.launched_proxy == "http://proxy.example:8080"
    # Chain exhausted: proxy_url is None, the browser still runs on the proxy.
    client._chain_index = 2
    assert client.proxy_url is None
    assert client.launched_proxy == "http://proxy.example:8080"


async def test_stale_reserved_lane_is_reopened():
    old, new = FakeLane(), FakeLane()
    lanes = [old, new]
    closed = []

    async def open_lane():
        return lanes.pop(0)

    async def close_lane(lane):
        closed.append(lane)

    reserved = ReservedLane(open_lane, close_lane, stale=lambda lane: lane is old)
    assert await reserved.get() is old  # first open
    assert await reserved.get() is new and closed == [old]


def test_stale_check():
    parent = SimpleNamespace(browser=object())
    lane = SimpleNamespace(browser=parent.browser, page=Mock(is_closed=lambda: False))
    assert not browser_service._reserved_lane_stale(lane, parent)
    lane.page = Mock(is_closed=lambda: True)
    assert browser_service._reserved_lane_stale(lane, parent)
    lane.page = None
    assert browser_service._reserved_lane_stale(lane, parent)
    lane.page, lane.browser = Mock(is_closed=lambda: False), object()
    assert browser_service._reserved_lane_stale(lane, parent)  # relaunched


async def test_timed_out_render_leaves_a_blank_page(monkeypatch):
    monkeypatch.setattr(browser_service, "RESERVED_RENDER_BUDGET", 0.01)
    lane = FakeLane(delay=1)
    await browser_service._render_on_challenge(_reserved(lane), _req(URL))
    lane.page.goto.assert_awaited_once_with("about:blank")


async def test_shutdown_waits_for_the_render_under_way():
    lane = FakeLane(delay=0.05)
    reserved = _reserved(lane)
    render = asyncio.ensure_future(
        browser_service._render_on_challenge(reserved, _req(URL))
    )
    await asyncio.sleep(0)
    await reserved.close()
    assert render.done() and (await render)["ok"]
    assert reserved.closed == [lane]


async def test_status_left_by_another_site_is_never_reported():
    lane = FakeLane()

    async def early_fetch(url, wait_selector=None, wait_timeout=10):
        return REAL_PAGE  # returns before setting last_status / last_url

    lane.last_status, lane.last_url = 404, "https://other.example/x"
    lane.fetch = early_fetch
    resp = await browser_service._render_on_challenge(_reserved(lane), _req(URL))
    assert resp["status"] == 200 and resp["url"] == URL


async def test_through_scrapys_middleware_manager(monkeypatch):
    """The coroutine returned by process_response is awaited by Scrapy's
    DownloaderMiddlewareManager; a drop raised in it propagates."""
    from scrapy.core.downloader.middleware import DownloaderMiddlewareManager

    FakeService(monkeypatch, _ok(_article()))
    mw = _on()
    manager = DownloaderMiddlewareManager(mw, crawler=mw.crawler)
    out = await manager._process_response(_resp(URL, AWS_WAF), Request(URL))
    assert isinstance(out, HtmlResponse) and "browser_on_challenge" in out.flags
    FakeService(monkeypatch, _ok(VERCEL))
    with pytest.raises(IgnoreRequest):
        await manager._process_response(_resp(URL, AWS_WAF), Request(URL))
