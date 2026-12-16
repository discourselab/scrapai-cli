"""Shared anti-bot block detection.

Decides whether a response looks like an *anti-bot block* that a stronger
transport (curl_cffi, then a browser) might bypass — as opposed to a genuine
404/500, which a different transport won't fix. Used by `inspect` escalation
and reusable elsewhere.
"""

import re

BLOCKED_STATUSES = {403, 429, 503}

_CHALLENGE_MARKERS = (
    "checking your browser",
    "just a moment",
    "cf-browser-verification",
    "/cdn-cgi/challenge-platform",
    "sorry, you have been blocked",
    "attention required",
    "error 1020",
    "error 1015",
)


def is_blocked(status, body):
    """Return True if the response looks like an anti-bot block.

    Args:
        status: HTTP status code (int) or None.
        body: response body text or None.
    """
    if status in BLOCKED_STATUSES:
        return True

    # For an apparently-OK response (200 or unknown), inspect the body for
    # empty/challenge content that signals a soft block.
    if status == 200 or status is None:
        body = body or ""
        if not body.strip():
            return True
        low = body.lower()
        if any(marker in low for marker in _CHALLENGE_MARKERS):
            return True
        if len(body) < 5000 and "cloudflare" in low:
            return True

    return False


# Challenge pages by vendor (docs/requests/47). Each signature pairs markers
# that only the challenge page itself carries, so an ordinary page that loads
# a vendor's script, or an article that names the vendor, never matches.

# Title-led challenge pages: the title, paired with a marker from the same
# page's script or link. A title alone is never enough.
_CHALLENGE_TITLES = (
    # (vendor, title pattern, partner markers: any one of them)
    (
        "browser_check",
        re.compile(r"<title[^>]*>\s*checking your browser"),
        ("/__challenge", "hashcash", "/hcdn-cgi/jschallenge"),
    ),
    (
        "haphash",
        re.compile(r"<title[^>]*>\s*verifying connection\s*</title"),
        ("haphash",),
    ),
    (
        "vercel",
        re.compile(r"<title[^>]*>\s*vercel security checkpoint\s*</title"),
        ("vercel.link/security-checkpoint",),
    ),
)

# Akamai's interstitial that sends the browser on with a meta refresh to
# ?bm-verify=...; Scrapy's MetaRefreshMiddleware follows it like a browser.
_BM_VERIFY_REFRESH = re.compile(
    r"<meta[^>]+http-equiv=[\"']?refresh[^>]+[?&]bm-verify="
)

# An Imperva challenge page is a stub that only loads this script; ordinary
# pages of Imperva sites load it too, so it counts only on a tiny body.
_INCAPSULA_STUB_MAX = 1024


def challenge_vendor(body):
    """Return the vendor whose challenge page `body` is, or None.

    Names: cloudflare, aws_waf, akamai, imperva, vercel, haphash,
    browser_check. The HTTP status is not used: the same pages come with
    200, 202, 403, 405 or 429.
    """
    if not body:
        return None
    low = body.lower()
    if "cf_chl_opt" in low or "/orchestrate/chl_page/" in low:
        return "cloudflare"
    if "gokuprops" in low and "awswaf.com" in low:
        return "aws_waf"
    if "triggerinterstitialchallenge" in low and "/_sec/verify" in low:
        return "akamai"
    stub = len(body) < _INCAPSULA_STUB_MAX
    if "request unsuccessful. incapsula incident id" in low or (
        stub and "_incapsula_resource?swjiylwa=" in low
    ):
        return "imperva"
    for vendor, title, partners in _CHALLENGE_TITLES:
        if title.search(low) and any(p in low for p in partners):
            return vendor
    return None


def refreshes_to_bm_verify(body):
    """True when the page meta-refreshes to Akamai's ?bm-verify= URL."""
    return bool(body and _BM_VERIFY_REFRESH.search(body.lower()))
