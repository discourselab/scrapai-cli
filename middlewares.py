#!/usr/bin/env python3
"""
Scrapy middlewares for proxy support and enhanced downloading
"""

import asyncio
import logging
import time
from scrapy import signals, Request
from scrapy.exceptions import IgnoreRequest
from scrapy.http import HtmlResponse, TextResponse
from scrapy_deltafetch import DeltaFetch
from dotenv import load_dotenv
from urllib.parse import urlparse

from core import proxy
from core.block_signals import challenge_vendor

load_dotenv()
logger = logging.getLogger(__name__)


class SmartProxyMiddleware:
    """
    Intelligent proxy middleware that only uses proxies when encountering rate limits or blocks.

    Strategy (auto mode - default):
    1. Start with direct connections (no proxy)
    2. Detect 403/429/503 errors (blocked/rate-limited/unavailable)
    3. Retry with datacenter proxy (if configured)
    4. If datacenter fails → expert-in-the-loop (ask user to use residential)

    Expert-in-the-loop: Expensive proxies (residential) require explicit user approval.
    """

    def __init__(self, settings=None, crawler=None):
        # Store crawler reference for accessing spider (Scrapy new API)
        self.crawler = crawler

        # Determine proxy type (auto, datacenter, or residential)
        self.proxy_mode = settings.get("PROXY_TYPE", "auto") if settings else "auto"

        # All proxy URLs come from core.proxy — the single, env-driven source.
        self.datacenter_configured = proxy.datacenter_url() is not None
        self.residential_configured = proxy.residential_url() is not None
        self.proxy_url, self.active_proxy_type = proxy.select(self.proxy_mode)
        self.proxy_available = self.proxy_url is not None

        if self.proxy_available:
            logger.info(
                f"✅ Proxy active: {self.active_proxy_type} (mode={self.proxy_mode}). "
                "Strategy: Direct → proxy on block."
            )
            if self.proxy_mode == "auto" and self.residential_configured:
                logger.info(
                    "💡 Residential proxy detected (will prompt if datacenter fails)"
                )
        else:
            logger.warning(
                f"⚠️  No proxy active (mode={self.proxy_mode}) — direct connections only"
            )

        # Track domains that require proxy (learned from 403/429/503 errors)
        self.blocked_domains = set()

        # Track domains that failed even with current proxy (for expert-in-the-loop)
        self.failed_with_proxy_domains = set()

        # Flag to show expert-in-the-loop message only once
        self.expert_message_shown = False

        # Statistics
        self.stats = {
            "direct_requests": 0,
            "proxy_requests": 0,  # proxy attempts
            "proxy_successes": 0,  # proxied requests that came back 200
            "blocked_retries": 0,
        }

    @classmethod
    def from_crawler(cls, crawler):
        middleware = cls(settings=crawler.settings, crawler=crawler)
        crawler.signals.connect(middleware.spider_opened, signal=signals.spider_opened)
        crawler.signals.connect(middleware.spider_closed, signal=signals.spider_closed)
        return middleware

    def process_request(self, request):
        """
        Decide whether to use proxy based on domain history.
        - Explicit residential mode OR spider setting PROXY_FROM_START: proxy every request from the start.
        - Otherwise: proxy only for domains previously seen to block (403/429/503).
        """
        domain = urlparse(request.url).netloc

        # Spider opted into "proxy from start" or explicit residential mode → always proxy
        spider = getattr(self, "crawler", None) and self.crawler.spider
        proxy_from_start = (
            bool(getattr(spider, "custom_settings", {}).get("PROXY_FROM_START"))
            if spider
            else False
        )
        if (
            (self.proxy_mode == "residential" or proxy_from_start)
            and self.proxy_available
            and not request.meta.get("proxy")
        ):
            request.meta["proxy"] = self.proxy_url
            self.stats["proxy_requests"] += 1
            return None

        # Check if this domain needs proxy (learned from previous blocks)
        if domain in self.blocked_domains and self.proxy_available:
            if not request.meta.get("proxy"):
                request.meta["proxy"] = self.proxy_url
                self.stats["proxy_requests"] += 1
                logger.debug(f"🔒 Using proxy for known-blocked domain: {domain}")
        else:
            # Direct connection (no proxy)
            self.stats["direct_requests"] += 1

        return None

    def process_response(self, request, response):
        """
        Detect rate limiting (429), blocking (403), or service-unavailable (503) and retry with proxy.
        Implements expert-in-the-loop for expensive proxy escalation.
        """
        domain = urlparse(request.url).netloc

        # Check for rate limiting or blocking
        if response.status in [403, 429, 503]:
            # Check if we already tried with proxy
            if request.meta.get("proxy"):
                # Already used proxy and still blocked
                self.failed_with_proxy_domains.add(domain)
                logger.error(
                    f"❌ Blocked even with {self.active_proxy_type} proxy "
                    f"({response.status}): {request.url}"
                )

                # Expert-in-the-loop: suggest residential if in auto mode with datacenter
                if (
                    self.proxy_mode == "auto"
                    and self.active_proxy_type == "datacenter"
                    and self.residential_configured
                    and not self.expert_message_shown
                ):
                    self._show_expert_message()

                return response

            # First block - retry with proxy if available
            if self.proxy_available:
                logger.warning(f"⚠️  Blocked ({response.status}): {request.url}")
                logger.info(f"🔄 Retrying with {self.active_proxy_type} proxy...")

                # Remember this domain needs proxy
                self.blocked_domains.add(domain)
                self.stats["blocked_retries"] += 1

                # Create new request with proxy
                new_request = request.copy()
                new_request.meta["proxy"] = self.proxy_url
                new_request.dont_filter = True  # Allow retry even if URL was seen

                return new_request
            else:
                logger.error(
                    f"❌ Blocked ({response.status}) but no proxy available: {request.url}"
                )

        # Not blocked. If this request went through a proxy and returned 200,
        # the proxy actually got us through — record a real success (vs. attempt).
        if request.meta.get("proxy") and response.status == 200:
            self.stats["proxy_successes"] += 1
            if self.crawler is not None and getattr(self.crawler, "stats", None):
                self.crawler.stats.inc_value("proxy/success")

        return response

    def _show_expert_message(self):
        """Show expert-in-the-loop message for residential proxy escalation."""
        self.expert_message_shown = True
        spider_name = (
            self.crawler.spider.name
            if self.crawler and self.crawler.spider
            else "unknown"
        )
        logger.warning("")
        logger.warning("=" * 80)
        logger.warning(
            "⚠️  EXPERT-IN-THE-LOOP: Datacenter proxy failed for some domains"
        )
        logger.warning("")
        logger.warning("🏠 Residential proxy is available but may incur HIGHER COSTS")
        logger.warning("")
        logger.warning(
            f"Blocked domains: {', '.join(sorted(self.failed_with_proxy_domains))}"
        )
        logger.warning("")
        logger.warning("To proceed with residential proxy, run:")
        logger.warning(
            f"  ./scrapai crawl {spider_name} --project <project> --proxy-type residential"
        )
        logger.warning("")
        logger.warning("=" * 80)
        logger.warning("")

    def spider_opened(self, spider):
        # Store proxy type in spider state for checkpoint tracking
        if not hasattr(spider, "state"):
            spider.state = {}
        spider.state["proxy_type_used"] = self.proxy_mode

        if self.proxy_available:
            logger.info(
                f"🕷️  Spider '{spider.name}' started - Smart proxy mode enabled"
            )
            logger.info("   Strategy: Direct → Proxy on block (403/429/503)")
        else:
            logger.info(f"🕷️  Spider '{spider.name}' started - Direct connections only")

    def spider_closed(self, spider):
        """Log statistics when spider finishes"""
        attempts = self.stats["proxy_requests"]
        successes = self.stats["proxy_successes"]
        logger.info(f"📊 Proxy Statistics for '{spider.name}':")
        logger.info(f"   Direct requests: {self.stats['direct_requests']}")
        if attempts:
            pct = round(100 * successes / attempts)
            logger.info(
                f"   Proxy: {attempts} attempts, {successes} unblocked (200) "
                f"— {pct}% success"
            )
        else:
            logger.info("   Proxy: not used")
        logger.info(f"   Blocked & retried: {self.stats['blocked_retries']}")
        logger.info(f"   Blocked domains: {len(self.blocked_domains)}")
        if self.blocked_domains:
            logger.info(
                f"   Domains that needed proxy: {', '.join(sorted(self.blocked_domains))}"
            )

        # Show expert-in-the-loop message at end if not shown during crawl
        if (
            self.failed_with_proxy_domains
            and self.proxy_mode == "auto"
            and self.active_proxy_type == "datacenter"
            and self.residential_configured
            and not self.expert_message_shown
        ):
            self._show_expert_message()


class AsyncDeltaFetch(DeltaFetch):
    """DeltaFetch with async spider-output support for Scrapy 2.16+.

    Upstream ``scrapy_deltafetch.DeltaFetch`` only defines a synchronous
    ``process_spider_output`` generator. Scrapy 2.16 rejects that when the
    spider produces output asynchronously (our database spider does), raising
    a TypeError at engine start. This subclass adds an async-generator variant
    that applies the same skip/store logic over an async ``result`` stream.
    The sync method is kept (inherited) for non-async spiders.
    """

    async def process_spider_output_async(self, response, result, spider):
        async for r in result:
            if isinstance(r, Request):
                key = self._get_key(r)
                if key in self.db and self._is_enabled_for_request(r):
                    logger.info(f"Ignoring already visited: {r}")
                    if self.stats:
                        self.stats.inc_value("deltafetch/skipped", spider=spider)
                    continue
            else:
                key = self._get_key(response.request)
                self.db[key] = str(time.time())
                if self.stats:
                    self.stats.inc_value("deltafetch/stored", spider=spider)
            yield r


class ChallengePageMiddleware:
    """Drop anti-bot challenge pages that reach the spider (docs/requests/47).

    A challenge page served with a 2xx status (AWS WAF, Akamai, Imperva,
    Cloudflare, Vercel, ...) would otherwise be stored as an article. Only
    the strict signatures of `core.block_signals.challenge_vendor` count.
    Such a response is logged with its URL and vendor, counted as
    `challenge/<vendor>` in the crawl stats, and dropped.

    Plain HTTP and curl_cffi crawls had no challenge check at all. Under the
    Cloudflare handler it catches only pages the handler passed on without
    testing them with `_is_blocked()`: every page it does test is blocked
    there by a superset of these signatures.

    Sits below SmartProxyMiddleware (350), RetryMiddleware (550) and
    MetaRefreshMiddleware (580), so it sees only the final response:
    retries, the proxy escalation and meta refreshes (Akamai's ?bm-verify=
    page) run first. Non-2xx responses are left to HttpErrorMiddleware;
    empty and non-HTML bodies, robots/llms files, compliance-file requests
    and sitemaps pass unchanged (a rejected sitemap stays visible to the
    audit).

    BROWSER_ON_CHALLENGE (spider setting, docs/requests/48): a recognised
    challenge page, whatever its status, is first rendered once by the
    shared browser service on its lane for challenged pages; the rendered
    page goes on to the spider in its place. A render that fails or is still
    a challenge is dropped as above. Counted as `browser_on_challenge/
    rendered|failed|refused`. Ignored under the Cloudflare handler (it
    renders itself) and on a SESSION spider; refused for proxied requests
    (the service renders from our own IP) and non-HTML URLs.
    """

    _PASS_FILES = ("/robots.txt", "/llms.txt", "/llms-full.txt")
    # URLs never rendered: documents, not pages (docs/requests/48).
    _NON_HTML = (
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".odt",
        ".csv",
        ".json",
        ".txt",
        ".zip",
        ".gz",
        ".rss",
        ".epub",
    )
    # Seconds a crawl waits for one render, queueing included.
    RENDER_TIMEOUT = 300

    def __init__(self, crawler):
        self.crawler = crawler
        self._render_mode = None  # looked up on first use
        self._site_locks = {}
        self._last_render = {}
        self._service_failed = False  # the service could not be started

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    def _render_settings(self):
        """(render on, spider proxied), read on first use: a spider's own
        settings reach crawler.settings after the middlewares are built."""
        if self._render_mode is None:
            settings = self.crawler.settings
            on = settings.getbool("BROWSER_ON_CHALLENGE") is True
            if on and (
                settings.getbool("CLOUDFLARE_ENABLED") is True
                or settings.getbool("BROWSER_ENABLED") is True
            ):
                on = False  # the Cloudflare handler renders challenges itself
            if on and settings.get("SESSION"):
                logger.warning(
                    "[browser_on_challenge] BROWSER_ON_CHALLENGE is ignored on "
                    "a SESSION spider"
                )
                on = False
            proxied = on and (
                settings.getbool("PROXY_FROM_START") is True
                or str(settings.get("PROXY_TYPE") or "auto") not in ("auto", "none")
            )
            self._render_mode = (on, proxied)
        return self._render_mode

    def process_response(self, request, response):
        render, _ = self._render_settings()
        is_2xx = 200 <= response.status < 300
        if not is_2xx and not render:
            return response
        if not isinstance(response, TextResponse) or not response.body:
            return response
        if request.meta.get("compliance_file"):
            return response
        url = urlparse(response.url)
        path = url.path.lower()
        if (
            path.endswith(self._PASS_FILES)
            or path.endswith((".xml", ".xml.gz"))
            or "sitemap" in path
            or "sitemap" in url.query.lower()
        ):
            return response
        ctype = response.headers.get(b"Content-Type", b"")
        ctype = ctype.decode("latin-1").lower()
        if ctype:
            is_html = "html" in ctype
        else:
            is_html = isinstance(response, HtmlResponse)
        if not is_html:
            return response
        vendor = challenge_vendor(response.text)
        if vendor is None:
            return response
        if render:
            refusal = self._refusal(request)
            if refusal is None:
                # A coroutine: Scrapy's middleware manager awaits it.
                return self._render(request, response, vendor)
            self.crawler.stats.inc_value("browser_on_challenge/refused")
            logger.warning(
                f"[browser_on_challenge] {request.url}: not rendered, {refusal}"
            )
        if not is_2xx:
            return response  # as without the setting: left to HttpErrorMiddleware
        self._drop(response, vendor)

    def _drop(self, response, vendor):
        self.crawler.stats.inc_value(f"challenge/{vendor}")
        logger.warning(
            f"[challenge] {response.url}: {vendor} challenge page "
            f"(HTTP {response.status}), dropped"
        )
        raise IgnoreRequest(f"{vendor} challenge page: {response.url}")

    def _refusal(self, request):
        """Why ``request`` is not rendered, or None."""
        if urlparse(request.url).path.lower().endswith(self._NON_HTML):
            return "not an HTML URL"
        if self._render_settings()[1] or request.meta.get("proxy"):
            # The browser service renders from our own IP, never via a proxy.
            return "the request goes via a proxy"
        return None

    def _site_key(self, request):
        """The download slot key of the site ``request`` is for."""
        try:
            return self.crawler.engine.downloader.get_slot_key(request)
        except Exception:
            return urlparse(request.url).hostname

    def _slot(self, key):
        """Scrapy's download slot for ``key``, or None. Looked up each time:
        an idle slot can be replaced while a render runs."""
        try:
            return self.crawler.engine.downloader.slots.get(key)
        except Exception:
            return None

    def _hold_slot(self, key, now):
        # Scrapy spaces a slot's downloads from slot.lastseen (monotonic).
        slot = self._slot(key)
        if slot is not None:
            slot.lastseen = max(slot.lastseen, now)

    async def _render(self, request, response, vendor):
        """Render ``request`` once in the browser service (docs/requests/48)."""
        key = self._site_key(request)
        lock = self._site_locks.setdefault(key, asyncio.Lock())
        async with lock:
            # The render is a request to the site: it keeps the site's
            # spacing (DOWNLOAD_DELAY, which carries any robots Crawl-delay)
            # after its last download and its last render, and the site's
            # downloads wait for it in turn. Monotonic, as Scrapy's slots.
            delay = self.crawler.settings.getfloat("DOWNLOAD_DELAY", 0)
            last = self._last_render.get(key, float("-inf"))
            slot = self._slot(key)
            if slot is not None:
                delay = max(delay, slot.delay)
                last = max(last, slot.lastseen)
            wait = last + delay - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                # The asyncio loop's own executor, never Twisted's pool.
                job = asyncio.ensure_future(
                    asyncio.to_thread(self._call_service, request.url)
                )
                while True:
                    # Kept fresh while the render runs: no download of the
                    # site starts until `delay` after the render ends.
                    self._hold_slot(key, time.monotonic())
                    done, _ = await asyncio.wait({job}, timeout=1)
                    if done:
                        break
                try:
                    resp = job.result()
                except Exception as e:  # e.g. a truncated reply
                    resp = {"ok": False, "error": f"browser service error: {e!r}"}
                if not isinstance(resp, dict):
                    resp = None
            finally:
                now = time.monotonic()
                self._last_render[key] = now
                self._hold_slot(key, now)
        stats = self.crawler.stats
        if not resp or not resp.get("ok"):
            reason = (resp or {}).get("error") or "no answer from the browser service"
            stats.inc_value("browser_on_challenge/failed")
            logger.warning(
                f"[browser_on_challenge] {request.url}: render failed ({reason})"
            )
            self._drop(response, vendor)
        html = resp.get("html") or ""
        again = challenge_vendor(html)
        if again is not None:
            stats.inc_value("browser_on_challenge/failed")
            logger.warning(
                f"[browser_on_challenge] {request.url}: still a challenge "
                "after the render"
            )
            self._drop(response, again)
        stats.inc_value("browser_on_challenge/rendered")
        logger.info(f"[browser_on_challenge] {request.url}: rendered")
        return HtmlResponse(
            url=resp.get("url") or request.url,
            status=int(resp.get("status") or 200),
            body=html.encode("utf-8"),
            encoding="utf-8",
            request=request,
            flags=["browser_on_challenge"],
        )

    def _call_service(self, url):
        """One cf_verify on the service's lane for challenged pages. Starts
        the service if it is down (one try per crawl); never sends a second
        request."""
        from handlers.cloudflare_handler import service_payload
        from utils import browser_client

        if self._service_failed:
            return {"ok": False, "error": "browser service could not be started"}
        if not browser_client.ensure_running():
            # Tried once: later renders fail at once instead of each waiting
            # for another start.
            self._service_failed = True
            return {"ok": False, "error": "browser service could not be started"}
        payload = service_payload(self.crawler.settings, url)
        payload.update(session=None, on_challenge=True, reverify=True)
        return browser_client.request(
            "cf_verify", timeout=self.RENDER_TIMEOUT, **payload
        )
