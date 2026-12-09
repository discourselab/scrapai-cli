"""PDF handling is governed by the PDF_MODE setting (default "links_only"):

links_only (default): do NOT follow/download PDFs. Record PDF URLs found on a
                      page as lightweight URL-only items (no text).
extract:             follow .pdf links, download, and extract their text.
"""

import pytest
from unittest.mock import MagicMock, Mock, patch

from scrapy.http import HtmlResponse, Response

from spiders.database_spider import DatabaseSpider
from spiders.base import _clean_pdf_text, _extract_pdf_text, _pdf_links
from core.models import Spider, SpiderRule

pytestmark = pytest.mark.unit


def _rule(allow=None, callback=None):
    r = Mock(spec=SpiderRule)
    r.allow_patterns = allow
    r.deny_patterns = None
    r.restrict_xpaths = None
    r.restrict_css = None
    r.tags = None
    r.callback = callback
    r.follow = True
    r.priority = 0
    return r


def _build(rules, pdf_mode="links_only"):
    rec = Mock(spec=Spider)
    rec.name = "x_com"
    rec.active = True
    rec.allowed_domains = ["x.com"]
    rec.start_urls = ["https://x.com"]
    rec.rules = rules
    rec.callbacks_config = {}
    setting = Mock()
    setting.key = "PDF_MODE"
    setting.value = pdf_mode
    rec.settings = [setting]
    rec.id = 7
    with patch("spiders.database_spider.get_db") as mock_get_db:
        db = Mock()
        db.query.return_value.filter.return_value.first.return_value = rec
        cm = MagicMock()
        cm.__enter__.return_value = db
        mock_get_db.return_value = cm
        with patch.object(DatabaseSpider, "_load_settings_from_db"), patch.object(
            DatabaseSpider, "_setup_cloudflare_handlers"
        ):
            spider = DatabaseSpider(spider_name="x_com")
    spider.custom_settings = {"PDF_MODE": pdf_mode}
    return spider


# --- following: governed by PDF_MODE -----------------------------------------


def test_pdf_links_not_followed_in_default_links_only():
    spider = _build([_rule(allow=[".*"])])  # default links_only
    le = spider.rules[0].link_extractor
    html = (
        '<a href="https://x.com/report.pdf">pdf</a>'
        '<a href="https://x.com/page.html">html</a>'
    )
    resp = HtmlResponse(url="https://x.com/", body=html.encode(), encoding="utf-8")
    urls = [link.url for link in le.extract_links(resp)]
    assert not any(u.endswith("report.pdf") for u in urls)  # NOT followed by default
    assert any(u.endswith("page.html") for u in urls)


def test_pdf_links_followed_in_extract_mode_other_binaries_denied():
    spider = _build([_rule(allow=[".*"])], pdf_mode="extract")
    le = spider.rules[0].link_extractor
    html = (
        '<a href="https://x.com/report.pdf">pdf</a>'
        '<a href="https://x.com/archive.zip">zip</a>'
        '<a href="https://x.com/page.html">html</a>'
    )
    resp = HtmlResponse(url="https://x.com/", body=html.encode(), encoding="utf-8")
    urls = [link.url for link in le.extract_links(resp)]
    assert any(u.endswith("report.pdf") for u in urls)  # followed in extract mode
    assert not any(
        u.endswith("archive.zip") for u in urls
    )  # other binaries still denied
    assert any(u.endswith("page.html") for u in urls)


# --- links_only: collect PDF URLs from a page, no download -------------------


def test_pdf_links_extracts_absolute_pdf_urls():
    html = (
        '<a href="/a.pdf">a</a>'
        '<a href="https://y.com/b.pdf?x=1">b</a>'
        '<a href="/c.html">c</a>'
    )
    resp = HtmlResponse(url="https://x.com/", body=html.encode(), encoding="utf-8")
    urls = _pdf_links(resp)
    assert "https://x.com/a.pdf" in urls
    assert "https://y.com/b.pdf?x=1" in urls
    assert not any(u.endswith(".html") for u in urls)


def test_pdf_links_empty_on_non_html_response():
    assert _pdf_links(Response(url="https://x.com/doc.pdf")) == []


async def test_links_only_yields_url_only_items_for_pdf_links(monkeypatch):
    spider = _build([_rule(allow=[".*"], callback="parse_article")])  # default

    async def _no_article(*a, **k):
        for _ in []:
            yield

    monkeypatch.setattr(spider, "_extract_article", _no_article)
    html = '<a href="/docs/a.pdf">A</a><a href="https://x.com/b.pdf">B</a>'
    resp = HtmlResponse(
        url="https://x.com/article", body=html.encode(), encoding="utf-8"
    )
    items = [i async for i in spider.parse_article(resp)]
    urls = {i["url"] for i in items}
    assert "https://x.com/docs/a.pdf" in urls
    assert "https://x.com/b.pdf" in urls
    assert all(i["content"] == "" for i in items)  # links only — no text
    assert all(i["metadata_json"]["content_type"] == "pdf" for i in items)


# --- share links: Google Drive files, SharePoint PDFs (docs/requests/31) -----


def _links(hrefs, page="https://x.com/"):
    html = "".join(f'<a href="{h}">l</a>' for h in hrefs)
    resp = HtmlResponse(url=page, body=html.encode(), encoding="utf-8")
    return _pdf_links(resp)


_DRIVE = "https://drive.google.com/file/d/1AbC_d-EF9/view"


@pytest.mark.parametrize(
    "href",
    [
        "https://drive.google.com/file/d/1AbC_d-EF9/view",
        "https://drive.google.com/file/d/1AbC_d-EF9/view?usp=sharing",
        "https://drive.google.com/file/d/1AbC_d-EF9/view?usp=drive_link",
        "https://drive.google.com/file/d/1AbC_d-EF9/preview",
        "https://drive.google.com/file/d/1AbC_d-EF9/edit",
        "https://drive.google.com/file/d/1AbC_d-EF9",
        "https://drive.google.com/uc?id=1AbC_d-EF9&export=download",
        "https://DRIVE.GOOGLE.COM/file/d/1AbC_d-EF9/view",
        "http://drive.google.com/file/d/1AbC_d-EF9/view",
        "https://drive.google.com:8080/file/d/1AbC_d-EF9/view",
        "https://user@drive.google.com/file/d/1AbC_d-EF9/view",
        "https://drive.google.com/file/u/0/d/1AbC_d-EF9/view?usp=sharing",
        "https://drive.google.com/a/example.org/file/d/1AbC_d-EF9/view",
        "https://drive.google.com/u/1/uc?id=1AbC_d-EF9&export=download",
        "https://drive.google.com/a/example.org/uc?id=1AbC_d-EF9",
    ],
)
def test_pdf_links_normalises_drive_file_links(href):
    assert _links([href]) == [_DRIVE]  # mixed-case id preserved


def test_pdf_links_keeps_drive_resourcekey():
    view = "https://drive.google.com/file/d/1AbC/view"
    rk = "resourcekey=0-Xy_z"
    assert _links([f"{view}?usp=sharing&{rk}"]) == [f"{view}?{rk}"]


@pytest.mark.parametrize(
    "href",
    [
        "https://drive.google.com/file/u/0/d/1AbC/view?resourcekey=0-Xy_z",
        "https://drive.google.com/a/x.org/file/d/1AbC/view?resourcekey=0-Xy_z",
        "https://drive.google.com/u/0/uc?id=1AbC&resourcekey=0-Xy_z",
    ],
)
def test_pdf_links_keeps_resourcekey_on_prefixed_drive_shapes(href):
    assert _links([href]) == [
        "https://drive.google.com/file/d/1AbC/view?resourcekey=0-Xy_z"
    ]


def test_pdf_links_dedupes_variants_of_one_drive_file():
    hrefs = [
        "https://drive.google.com/file/d/1AbC_d-EF9/view?usp=sharing",
        "https://drive.google.com/uc?export=download&id=1AbC_d-EF9",
    ]
    assert _links(hrefs) == [_DRIVE]


@pytest.mark.parametrize(
    "href",
    [
        "https://contoso-my.sharepoint.com/:b:/g/personal/a_b/EaBc?download=1",
        "https://contoso-my.sharepoint.com/:b:/r/personal/a_b/Doc.aspx?id=1",
        "https://contoso-my.sharepoint.com/:B:/s/team/EaBc?e=xY",
    ],
)
def test_pdf_links_keeps_sharepoint_pdf_links_as_linked(href):
    assert _links([href]) == [href]


@pytest.mark.parametrize(
    "href, expected",
    [
        (
            "https://u:p@x.sharepoint.com/:b:/g/x",
            "https://x.sharepoint.com/:b:/g/x",
        ),
        (
            "https://u@x.sharepoint.com:8443/:b:/g/x?e=Ab#f",
            "https://x.sharepoint.com:8443/:b:/g/x?e=Ab#f",
        ),
        (
            "https://u@Contoso-My.SharePoint.com:443/:b:/g/x",
            "https://Contoso-My.SharePoint.com:443/:b:/g/x",
        ),
        (
            "https://u@x.sharepoint.com:abc/:b:/g/x",
            "https://x.sharepoint.com:abc/:b:/g/x",
        ),
    ],
)
def test_pdf_links_drops_userinfo_from_a_sharepoint_link(href, expected):
    assert _links([href]) == [expected]


def test_pdf_links_keeps_a_sharepoint_link_without_userinfo_byte_for_byte():
    href = "https://Contoso-My.SharePoint.com:443/:b:/g/x?e=Ab&download=1#Frag"
    assert _links([href]) == [href]


def test_pdf_links_strips_whitespace_around_a_sharepoint_link():
    href = "https://contoso-my.sharepoint.com/:b:/g/personal/a_b/EaBc"
    assert _links([f"  {href}  "]) == [href]


def test_pdf_links_still_matches_uppercase_pdf_suffix():
    assert _links(["/files/Report.PDF"]) == ["https://x.com/files/Report.PDF"]


@pytest.mark.parametrize(
    "href",
    [
        "https://drive.google.com/drive/folders/x",
        "https://drive.google.com/drive/u/0/folders/x",
        "https://drive.google.com/open?id=x",
        "https://docs.google.com/document/d/x/edit",
        "https://drive.google.com.evil.com/file/d/x/view",
        "https://contoso.sharepoint.com/:f:/g/personal/a/x",
        "https://contoso.sharepoint.com/:w:/g/personal/a/x",
        "https://contoso.sharepoint.com/:x:/g/personal/a/x",
        "https://contoso.sharepoint.com/:u:/g/personal/a/x",
        "https://contoso.sharepoint.com/sites/x/SitePages/Home.aspx",
        "https://notsharepoint.com/:b:/x",
        "https://x.sharepoint.com/sites/a/:b:/g/x",
        "https://drive.google.com/file/d/\u00c4bC/view",
        "https://drive.google.com/uc?id=\u00c4bC",
        "https://drive.google.com/a/example.org/drive/folders/x",
        "https://drive.google.com/u/0/open?id=x",
        "/file/d/x/view",
        "https://drive.google.com/file/d/x/../../drive/folders/y",
        "https://drive.google.com/file/u/0/d/x/../../folders",
        "https://drive.google.com/file/d/x/./view",
        "https://drive.google.com/file/d/x/..",
        "https://drive.google.com/file/d/x/.",
        "https://drive.google.com/file/d/x/%2e%2e/%2e%2e/drive/folders/y",
        "https://drive.google.com/file/d/x/%2E%2E/%2E%2E/drive/folders/y",
        "https://drive.google.com/file/d/x/%2e/view",
        "https://drive.google.com/file/d/x/.%2E",
    ],
)
def test_pdf_links_ignores_non_pdf_share_links(href):
    assert _links([href]) == []


@pytest.mark.parametrize(
    "href, expected",
    [
        ("https://drive.google.com/file/d/1AbC_d-EF9/view", _DRIVE),
        ("https://drive.google.com/file/d/1AbC_d-EF9/.../view", _DRIVE),
        ("https://drive.google.com/file/d/1AbC_d-EF9/view?x=..#..", _DRIVE),
        ("https://drive.google.com/uc?id=1AbC_d-EF9&x=%2e%2e", _DRIVE),
    ],
)
def test_pdf_links_keeps_drive_links_with_non_segment_dots(href, expected):
    assert _links([href]) == [expected]


def test_pdf_links_skips_a_malformed_href_and_keeps_the_rest():
    hrefs = [
        "/a.pdf",
        "http://[bad/x.pdf",
        "http://[bad.sharepoint.com/:b:/x",
        "https://drive.google.com/file/d/1AbC_d-EF9/view",
    ]
    assert _links(hrefs) == ["https://x.com/a.pdf", _DRIVE]


async def test_links_only_yields_a_drive_row_titled_by_url(monkeypatch):
    spider = _build([_rule(allow=[".*"], callback="parse_article")])  # default

    async def _no_article(*a, **k):
        for _ in []:
            yield

    monkeypatch.setattr(spider, "_extract_article", _no_article)
    html = f'<a href="{_DRIVE}?usp=drive_link">'
    resp = HtmlResponse(
        url="https://x.com/article",
        body=(html + "R</a>").encode(),
        encoding="utf-8",
    )
    items = [i async for i in spider.parse_article(resp)]
    assert len(items) == 1
    assert items[0]["url"] == _DRIVE
    assert items[0]["title"] == _DRIVE
    assert items[0]["content"] == ""
    assert items[0]["metadata_json"] == {
        "content_type": "pdf",
        "found_on": "https://x.com/article",
        "type_unverified": True,
    }


def test_url_only_item_titles_share_links_by_url_and_pdfs_by_filename():
    spider = _build([_rule(allow=[".*"], callback="parse_article")])
    page = HtmlResponse(url="https://x.com/", body=b"", encoding="utf-8")
    sp = "https://contoso-my.sharepoint.com/:b:/g/personal/a/EaBc?download=1"
    pdf = "https://x.com/files/Annual%20Report.pdf"
    assert spider._url_only_pdf_item(_DRIVE, page, "s")["title"] == _DRIVE
    assert spider._url_only_pdf_item(sp, page, "s")["title"] == sp
    pdf_item = spider._url_only_pdf_item(pdf, page, "s")
    assert pdf_item["title"] == "Annual Report.pdf"


def test_url_only_item_keeps_the_old_title_for_pdf_params():
    spider = _build([_rule(allow=[".*"], callback="parse_article")])
    page = HtmlResponse(url="https://x.com/", body=b"", encoding="utf-8")
    [url] = _links(["/doc;rev.pdf"])
    assert spider._url_only_pdf_item(url, page, "s")["title"] == "doc"


def test_url_only_item_marks_only_drive_rows_type_unverified():
    spider = _build([_rule(allow=[".*"], callback="parse_article")])
    page = HtmlResponse(url="https://x.com/", body=b"", encoding="utf-8")
    sp = "https://contoso-my.sharepoint.com/:b:/g/personal/a/EaBc?download=1"
    pdf = "https://x.com/files/report.pdf"
    drive_pdf = "https://drive.google.com/x.pdf"

    def meta(u):
        return spider._url_only_pdf_item(u, page, "s")["metadata_json"]

    assert meta(_DRIVE)["type_unverified"] is True
    assert "type_unverified" not in meta(sp)
    assert "type_unverified" not in meta(pdf)
    assert "type_unverified" not in meta(drive_pdf)
    assert meta(_DRIVE)["content_type"] == "pdf"


# --- PDF response detection (a followed/start-url PDF) -----------------------


async def test_pdf_response_yields_url_item():
    spider = _build([_rule(allow=[".*"], callback="parse_article")])
    resp = Response(url="https://x.com/files/report.pdf")

    items = [i async for i in spider._extract_article(resp)]
    assert len(items) == 1
    assert items[0]["url"] == "https://x.com/files/report.pdf"
    assert items[0]["title"] == "report.pdf"
    assert items[0]["metadata_json"]["content_type"] == "pdf"


async def test_pdf_detected_by_content_type():
    spider = _build([_rule(allow=[".*"], callback="parse_article")])
    resp = Response(
        url="https://x.com/download?id=9", headers={"Content-Type": "application/pdf"}
    )
    items = [i async for i in spider._extract_article(resp)]
    assert items[0]["metadata_json"]["content_type"] == "pdf"


async def test_pdf_text_extracted_only_in_extract_mode(monkeypatch):
    monkeypatch.setattr("spiders.base._extract_pdf_text", lambda b: "EXTRACTED BODY")

    # extract mode -> content has the text
    spider = _build([_rule(allow=[".*"], callback="parse_article")], pdf_mode="extract")
    resp = Response(url="https://x.com/doc.pdf", body=b"%PDF-1.4 fake")
    items = [i async for i in spider._extract_article(resp)]
    assert items[0]["content"] == "EXTRACTED BODY"

    # links_only (default) -> URL only, no text even if a PDF response arrives
    spider2 = _build([_rule(allow=[".*"], callback="parse_article")])
    items2 = [i async for i in spider2._extract_article(resp)]
    assert items2[0]["content"] == ""
    assert items2[0]["url"].endswith("doc.pdf")


# --- text extraction + cleanup (used by extract mode) ------------------------


def test_clean_pdf_text_removes_soft_hyphens():
    assert _clean_pdf_text("scar\xadcity") == "scarcity"
    assert _clean_pdf_text("scar\xad\ncity") == "scarcity"


def test_clean_pdf_text_dehyphenates_and_dewraps():
    out = _clean_pdf_text("cli-\nmate change is\nhappening.\nNew Section")
    assert "climate" in out
    assert "change is happening" in out
    assert "happening.\nNew Section" in out


def test_clean_pdf_text_normalizes_carriage_returns():
    out = _clean_pdf_text("would \r not have \r\nbeen possible")
    assert "\r" not in out
    assert "would not have been possible" in out


def test_extract_pdf_text_empty_on_non_pdf_or_empty_bytes():
    assert _extract_pdf_text(b"this is not a pdf") == ""
    assert _extract_pdf_text(b"") == ""


# --- sitemap spiders collect PDF links too -----------------------------------


async def test_sitemap_links_only_yields_url_only_items(monkeypatch):
    """PDF collection must work for sitemap-driven spiders, not just rule-based
    ones — sitemap fleets would otherwise harvest no PDFs at all."""
    from unittest.mock import patch as _patch

    from spiders.sitemap_spider import SitemapDatabaseSpider

    rec = Mock(spec=Spider)
    rec.name = "x_com"
    rec.active = True
    rec.allowed_domains = ["x.com"]
    rec.start_urls = ["https://x.com/sitemap.xml"]
    rec.rules = []
    rec.callbacks_config = {}
    rec.settings = []
    rec.id = 7
    with _patch("spiders.sitemap_spider.get_db") as mock_get_db:
        db = Mock()
        db.query.return_value.filter.return_value.first.return_value = rec
        cm = MagicMock()
        cm.__enter__.return_value = db
        mock_get_db.return_value = cm
        spider = SitemapDatabaseSpider(spider_name="x_com")
    spider.custom_settings = {"PDF_MODE": "links_only"}

    async def _no_article(*a, **k):
        for _ in []:
            yield

    monkeypatch.setattr(spider, "_extract_article", _no_article)
    html = '<a href="/docs/a.pdf">A</a><a href="https://ext.org/b.pdf">B</a>'
    resp = HtmlResponse(
        url="https://x.com/article", body=html.encode(), encoding="utf-8"
    )
    items = [i async for i in spider.parse_article(resp)]
    urls = {i["url"] for i in items}
    assert urls == {"https://x.com/docs/a.pdf", "https://ext.org/b.pdf"}
    assert all(i["content"] == "" for i in items)
    assert all(i["metadata_json"]["content_type"] == "pdf" for i in items)
    assert all(i["metadata_json"]["found_on"] == "https://x.com/article" for i in items)
    assert all(i["source"] == "sitemap_spider" for i in items)
