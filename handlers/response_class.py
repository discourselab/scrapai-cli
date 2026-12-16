"""Response class for bodies fetched outside Scrapy's own HTTP handler.

Scrapy's SitemapSpider reads a sitemap only from an XmlResponse, a gzip body
or a URL ending in .xml/.xml.gz. A handler that labels every body HtmlResponse
therefore drops valid XML sitemaps served at /sitemap/ or sitemap.xml?page=2
(docs/requests/46).
"""

import re

from scrapy.http import HtmlResponse, XmlResponse
from scrapy.http.headers import Headers
from scrapy.responsetypes import responsetypes

# Already undone by the fetching library: the body is decoded and its length
# changed, so passing them on would make Scrapy decode it a second time.
_DECODED = (b"Content-Encoding", b"Transfer-Encoding", b"Content-Length")

# Markup that may precede a sitemap root: prolog or stylesheet instruction,
# comment, doctype. Each is skipped up to its own terminator.
_PREFIXES = ((b"<?", b"?>"), (b"<!--", b"-->"), (b"<!doctype", b">"))
_SITEMAP_ROOT = re.compile(rb"<(?:[\w.-]+:)?(?:urlset|sitemapindex)\b", re.I)
_HTML = re.compile(rb"<!doctype\s+html|<html[\s>]", re.I)
_HEAD = 4096


def response_headers(headers) -> Headers:
    """Scrapy Headers minus the encoding headers the fetcher already undid."""
    out = Headers(headers or {})
    for name in _DECODED:
        out.pop(name, None)
    return out


def _is_sitemap(head: bytes) -> bool:
    """Whether the body's root element is <urlset> or <sitemapindex>."""
    while True:
        head = head.lstrip()
        for start, end in _PREFIXES:
            if head[: len(start)].lower() == start:
                cut = head.find(end, len(start))
                if cut < 0:
                    return False
                cut += len(end)
                head = head[cut:]
                break
        else:
            return bool(_SITEMAP_ROOT.match(head))


def response_class(url: str, body: bytes, headers: Headers):
    """The Scrapy response class for a fetched body.

    A body whose root is <urlset> or <sitemapindex> is XML whatever its
    Content-Type. Otherwise the Content-Type decides, as in Scrapy's own HTTP
    handler. Without one (browser-rendered pages), a non-HTML <?xml body is
    XML and everything else HTML.
    """
    head = body[:_HEAD].removeprefix(b"\xef\xbb\xbf")
    if _is_sitemap(head):
        return XmlResponse
    if headers.get(b"Content-Type"):
        return responsetypes.from_args(headers=headers, url=url, body=body)
    if head.lstrip().startswith(b"<?xml") and not _HTML.search(head):
        return XmlResponse
    return HtmlResponse
