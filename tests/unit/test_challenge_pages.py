"""Challenge pages of other vendors, on every transport (docs/requests/47).

The fixtures are trimmed copies of challenge pages saved from real crawls.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from scrapy.downloadermiddlewares.redirect import MetaRefreshMiddleware
from scrapy.exceptions import IgnoreRequest
from scrapy.http import HtmlResponse, Request, Response, TextResponse
from scrapy.utils.test import get_crawler

from core.block_signals import challenge_vendor, refreshes_to_bm_verify
from handlers.cloudflare_handler import CloudflareDownloadHandler
from middlewares import ChallengePageMiddleware

pytestmark = pytest.mark.unit

# AWS WAF CAPTCHA page (served with 405).
AWS_WAF = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Human Verification</title>
<script type="text/javascript">
window.awsWafCookieDomainList = [];
window.gokuProps = {"key":"AQIDAH","iv":"D54B","context":"B+9p"};
</script>
<script src="https://a1.b2.eu-west-1.token.awswaf.com/a1/b2/c3/challenge.js"></script>
<script src="https://a1.b2.eu-west-1.captcha.awswaf.com/a1/b2/c3/captcha.js"></script>
</head><body><div id="captcha-container"></div>
<noscript><h1>JavaScript is disabled</h1>
In order to continue, you need to verify that you're not a robot by solving a
CAPTCHA puzzle. The CAPTCHA puzzle requires JavaScript.</noscript>
</body></html>"""

# AWS WAF token challenge with an empty title (served with 202 for a sitemap).
AWS_WAF_EMPTY_TITLE = """<!DOCTYPE html><html lang="en"><head>
<title></title>
<script type="text/javascript">
window.awsWafCookieDomainList = [];
window.gokuProps = {"key":"AQIDAH","iv":"A6xn","context":"5WLP"};
</script>
<script src="https://d4.e5.eu-west-1.token.awswaf.com/d4/e5/f6/challenge.js"></script>
</head><body><div id="challenge-container"></div>
<script>AwsWafIntegration.saveReferrer();</script></body></html>"""

# Akamai bm-verify interstitial, with its meta refresh.
AKAMAI_REFRESH = (
    '<!DOCTYPE html><html><head><meta charset="utf-8">'
    '<meta http-equiv="refresh" content="5; URL=\'/about/news/all?bm-verify=AAQ\'" />'
    "<title>&nbsp;</title><script> var i = 1797415983; </script></head>"
    "<body><script> function triggerInterstitialChallenge() {"
    "var xhr = new XMLHttpRequest();"
    ' xhr.open("POST", "/_sec/verify?provider=interstitial", false);'
    ' xhr.send(JSON.stringify({"bm-verify": "AAQ", "pow": 1}));}'
    " triggerInterstitialChallenge();</script></body></html>"
)
AKAMAI_NO_REFRESH = AKAMAI_REFRESH.replace(
    '<meta http-equiv="refresh" content="5; URL=\'/about/news/all?bm-verify=AAQ\'" />',
    "",
)

# Imperva: the script-only stub, and the "Request unsuccessful" iframe page.
IMPERVA_STUB = """<html>
<head>
<META NAME="robots" CONTENT="noindex,nofollow">
<script src="/_Incapsula_Resource?SWJIYLWA=0123456789abcdef0123456789abcdef">
</script>
<body>
</body></html>"""
IMPERVA_INCIDENT = (
    '<html style="height:100%"><head><meta name="ROBOTS" content="NOINDEX, '
    'NOFOLLOW"></head><body style="margin:0px;height:100%">'
    '<iframe id="main-iframe" src="/_Incapsula_Resource?CWUDNSAI=23&amp;'
    'incident_id=100000000000000001-20000000000000002" frameborder="0">'
    "Request unsuccessful. Incapsula incident ID: "
    "100000000000000001-20000000000000002</iframe></body></html>"
)

VERCEL = (
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    "<title>Vercel Security Checkpoint</title></head><body>"
    '<a href="https://vercel.link/security-checkpoint">Website owner?</a>'
    "<p>Vercel Security Checkpoint</p></body></html>"
)

# Cloudflare managed challenge on a page whose title names the site's own
# platform, and the localized one; neither says "cloudflare".
PRESERVICA_CF = """<html><head>
<title>Just a moment... | Preservica</title>
</head><body><h1>Checking your browser...</h1>
<script>(function(){window._cf_chl_opt = {cFPWv: 'b',cH: 'Cpl'};
var a = document.createElement('script');
a.src = '/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1?ray=a6';
}());</script></body></html>"""
LOCALIZED_CF = (
    '<!DOCTYPE html><html lang="de-de" dir="ltr"><head>'
    "<title>Nur einen Moment…</title></head><body>"
    "<script>(function(){window._cf_chl_opt = {cFPWv: 'b'};}());</script>"
    "</body></html>"
)

# Title-led proof-of-work pages: the title with a marker of the same page.
HCDN_CHECK = (
    "<html><head><title>Checking your browser before accessing. Just a "
    "moment...</title></head><body><h1>Checking your browser before "
    'accessing</h1><script src="/hcdn-cgi/jschallenge"></script></body></html>'
)
HASHCASH_CHECK = (
    "<html><head><title>Checking your browser...</title></head><body>"
    '<script>var hashcash_config={"d":4};</script>'
    '<script src="/__challenge/pow.js"></script></body></html>'
)
HAPHASH = (
    "<html><head><title>Verifying connection</title></head><body>"
    '<script src="/haphash/solver.js"></script></body></html>'
)

ARTICLE = "<html><head><title>{title}</title></head><body>{body}</body></html>"
FILLER = "<p>" + "Ordinary article text. " * 300 + "</p>"


def _article(title="Annual report", body=""):
    return ARTICLE.format(title=title, body=body + FILLER)


# --- challenge_vendor --------------------------------------------------------


@pytest.mark.parametrize(
    "body,vendor",
    [
        (AWS_WAF, "aws_waf"),
        (AWS_WAF_EMPTY_TITLE, "aws_waf"),
        (AKAMAI_REFRESH, "akamai"),
        (IMPERVA_STUB, "imperva"),
        (IMPERVA_INCIDENT, "imperva"),
        (VERCEL, "vercel"),
        (PRESERVICA_CF, "cloudflare"),
        (LOCALIZED_CF, "cloudflare"),
        (HAPHASH, "haphash"),
        (HCDN_CHECK, "browser_check"),
        (HASHCASH_CHECK, "browser_check"),
    ],
    ids=[
        "aws_waf",
        "aws_waf_empty_title",
        "akamai",
        "imperva_stub",
        "imperva_incident",
        "vercel",
        "preservica_cf",
        "localized_cf",
        "haphash",
        "hcdn_check",
        "hashcash_check",
    ],
)
def test_vendor_signatures(body, vendor):
    assert challenge_vendor(body) == vendor


@pytest.mark.parametrize(
    "body",
    [
        None,
        "",
        # A real page: an "access_denied" string in its JSON config and
        # Cloudflare's email-decode script.
        _article(
            body='<script>var c={"access_denied":"Access denied. You do not '
            'have permission to download this file."};</script>'
            '<script data-cfasync="false" src="/cdn-cgi/scripts/5c5dd728/'
            'cloudflare-static/email-decode.min.js"></script>'
        ),
        # An ordinary page of an Imperva site loads the same script.
        _article(
            body='<script type="text/javascript" src="/_Incapsula_Resource?'
            'SWJIYLWA=fedcba9876543210fedcba9876543210&amp;ns=1" async></script>'
        ),
        # An article that links an Akamai ?bm-verify= URL.
        _article(body='<a href="/news?bm-verify=AAQ">earlier link</a>'),
        # Articles naming the vendors.
        _article(
            body="<p>Cloudflare, Akamai and Incapsula sell human verification "
            "and Vercel Security Checkpoint protects sites.</p>"
        ),
        _article(title="Un momento histórico para el clima"),
        _article(title="One more step for climate finance"),
        _article(title="Momentum builds: just a moment of calm"),
        _article(title="Human verification of AI output - a review"),
        # A challenge title alone, without a marker of the challenge page.
        _article(title="Checking your browser settings"),
        _article(title="Verifying connection"),
        _article(title="Vercel Security Checkpoint"),
        _article(title="Human Verification"),
        _article(title="Just a moment..."),
    ],
    ids=[
        "none",
        "empty",
        "access-denied-json-and-cf-script",
        "incapsula-script-on-real-page",
        "bm-verify-link",
        "vendor-names-in-text",
        "title-un-momento",
        "title-one-more-step",
        "title-momentum",
        "title-human-verification-of",
        "title-only-checking-your-browser",
        "title-only-verifying-connection",
        "title-only-vercel",
        "title-only-human-verification",
        "title-only-just-a-moment",
    ],
)
def test_real_pages_are_not_challenges(body):
    assert challenge_vendor(body) is None


def test_refreshes_to_bm_verify():
    assert refreshes_to_bm_verify(AKAMAI_REFRESH) is True
    assert refreshes_to_bm_verify(AKAMAI_NO_REFRESH) is False
    assert refreshes_to_bm_verify(_article(body='<a href="?bm-verify=1">x</a>')) is (
        False
    )


# --- hybrid / browser_only: _is_blocked -------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        AWS_WAF,
        AWS_WAF_EMPTY_TITLE,
        AKAMAI_NO_REFRESH,
        IMPERVA_STUB,
        IMPERVA_INCIDENT,
        VERCEL,
        PRESERVICA_CF,
        LOCALIZED_CF,
    ],
    ids=[
        "aws_waf",
        "aws_waf_empty_title",
        "akamai_no_refresh",
        "imperva_stub",
        "imperva_incident",
        "vercel",
        "preservica_cf",
        "localized_cf",
    ],
)
def test_is_blocked_catches_other_vendors(body):
    assert CloudflareDownloadHandler({})._is_blocked(body) is True


def test_is_blocked_passes_akamai_page_with_meta_refresh():
    # Unchanged behaviour: Scrapy's MetaRefreshMiddleware follows the refresh.
    assert CloudflareDownloadHandler({})._is_blocked(AKAMAI_REFRESH) is False


def test_is_blocked_passes_real_article():
    assert CloudflareDownloadHandler({})._is_blocked(_article()) is False


async def test_hybrid_aws_waf_page_goes_through_reverify(monkeypatch):
    h = CloudflareDownloadHandler({})
    monkeypatch.setattr(CloudflareDownloadHandler, "_cookie_cache", {})
    monkeypatch.setattr(CloudflareDownloadHandler, "_refresh_lock", None)
    url = "https://example.org/collections"
    key = h._cache_key("s", url)
    CloudflareDownloadHandler._cookie_cache[key] = {"cf_clearance": "x", "seq": 1}
    good = _article()

    async def reverify(k, u, spider, used_seq):
        CloudflareDownloadHandler._cookie_cache[k] = {"cf_clearance": "y", "seq": 2}

    h._reverify = AsyncMock(side_effect=reverify)
    h._fetch_with_http = AsyncMock(side_effect=[AWS_WAF, good])
    spider = MagicMock()
    spider.name = "s"
    html = await h._hybrid_fetch_async(Request(url), spider)
    assert html == good
    h._reverify.assert_awaited_once()


# --- ChallengePageMiddleware -------------------------------------------------


def _mw():
    crawler = MagicMock()
    crawler.stats = MagicMock()
    return ChallengePageMiddleware.from_crawler(crawler)


def _resp(url, body, status=200, ctype="text/html; charset=utf-8", cls=HtmlResponse):
    headers = {"Content-Type": ctype} if ctype else {}
    return cls(
        url=url,
        status=status,
        body=body.encode("utf-8"),
        headers=headers,
        encoding="utf-8",
        request=Request(url),
    )


@pytest.mark.parametrize(
    "body",
    [AWS_WAF, IMPERVA_STUB, VERCEL, PRESERVICA_CF],
    ids=["aws_waf", "imperva", "vercel", "cloudflare"],
)
def test_middleware_drops_challenge_and_counts_it(body):
    mw = _mw()
    url = "https://example.org/news/1"
    with pytest.raises(IgnoreRequest):
        mw.process_response(Request(url), _resp(url, body))
    vendor = challenge_vendor(body)
    mw.crawler.stats.inc_value.assert_called_once_with(f"challenge/{vendor}")


def test_middleware_drops_challenge_served_with_202():
    mw = _mw()
    url = "https://example.org/a"
    with pytest.raises(IgnoreRequest):
        mw.process_response(Request(url), _resp(url, AWS_WAF_EMPTY_TITLE, status=202))


def test_middleware_passes_normal_page():
    mw = _mw()
    url = "https://example.org/news/1"
    resp = _resp(url, _article())
    assert mw.process_response(Request(url), resp) is resp
    mw.crawler.stats.inc_value.assert_not_called()


def test_middleware_drops_akamai_page_when_refresh_not_followed():
    # Reached only when the meta refresh was not followed: then dropped.
    mw = _mw()
    url = "https://example.org/about/news/all"
    with pytest.raises(IgnoreRequest):
        mw.process_response(Request(url), _resp(url, AKAMAI_REFRESH))


def test_middleware_leaves_non_2xx_to_httperror():
    mw = _mw()
    url = "https://example.org/news/1"
    resp = _resp(url, AWS_WAF, status=405)
    assert mw.process_response(Request(url), resp) is resp
    mw.crawler.stats.inc_value.assert_not_called()


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/robots.txt",
        "https://example.org/llms.txt",
        "https://example.org/sitemap.xml",
        "https://example.org/sitemap_index.xml?page=2",
        "https://example.org/feeds/pages.xml",
        "https://example.org/?sitemap=page-1",
    ],
)
def test_middleware_passes_robots_llms_and_sitemaps(url):
    mw = _mw()
    resp = _resp(url, AWS_WAF)
    assert mw.process_response(Request(url), resp) is resp


def test_middleware_passes_compliance_file_request():
    mw = _mw()
    url = "https://example.org/.well-known/ai.txt"
    resp = _resp(url, AWS_WAF)
    req = Request(url, meta={"compliance_file": "ai.txt"})
    assert mw.process_response(req, resp) is resp


def test_middleware_passes_empty_and_non_html():
    mw = _mw()
    url = "https://example.org/api/items"
    empty = _resp(url, "")
    assert mw.process_response(Request(url), empty) is empty
    json_resp = _resp(url, VERCEL, ctype="application/json", cls=TextResponse)
    assert mw.process_response(Request(url), json_resp) is json_resp
    # HTML Content-Type on a body Scrapy did not decode as text.
    raw = Response(url=url, body=VERCEL.encode(), headers={"Content-Type": "text/html"})
    assert mw.process_response(Request(url), raw) is raw


def test_middleware_checks_browser_page_without_content_type():
    # The Cloudflare handler wraps browser renders this way, including any it
    # passed on without testing them with _is_blocked().
    mw = _mw()
    url = "https://example.org/news/2"
    with pytest.raises(IgnoreRequest):
        mw.process_response(Request(url), _resp(url, VERCEL, ctype=None))


def test_meta_refresh_follows_akamai_page_before_the_check():
    # MetaRefreshMiddleware (580) sees the response before this middleware
    # (340): the refresh is followed, so the page never reaches the check.
    crawler = get_crawler()
    meta_refresh = MetaRefreshMiddleware.from_crawler(crawler)
    url = "https://example.org/about/news/all"
    req = Request(url)
    out = meta_refresh.process_response(req, _resp(url, AKAMAI_REFRESH))
    assert isinstance(out, Request)
    assert "bm-verify=" in out.url


def test_middleware_order():
    from settings import DOWNLOADER_MIDDLEWARES

    order = DOWNLOADER_MIDDLEWARES["middlewares.ChallengePageMiddleware"]
    # process_response runs from high to low numbers: below proxy (350),
    # retry (550) and meta refresh (580) means it sees the final response.
    assert order < DOWNLOADER_MIDDLEWARES["middlewares.SmartProxyMiddleware"]
    assert order < 550  # RetryMiddleware
    assert order < 580  # MetaRefreshMiddleware
