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
_SP = "https://contoso-my.sharepoint.com/:b:/g/personal/a_b/EaBc?download=1"


@pytest.mark.parametrize(
    "href",
    [
        "https://drive.google.com/file/d/1AbC_d-EF9/view?usp=sharing",
        "https://drive.google.com/uc?id=1AbC_d-EF9&export=download",
        "https://drive.google.com/file/u/0/d/1AbC_d-EF9/view",
        "https://drive.google.com/a/example.org/file/d/1AbC_d-EF9/view",
        "https://drive.google.com/u/1/uc?id=1AbC_d-EF9",
    ],
)
def test_pdf_links_normalises_drive_file_links(href):
    assert _links([href]) == [_DRIVE]  # mixed-case id preserved


def test_pdf_links_keeps_drive_resourcekey():
    view = "https://drive.google.com/file/d/1AbC/view"
    rk = "resourcekey=0-Xy_z"
    assert _links([f"{view}?usp=sharing&{rk}"]) == [f"{view}?{rk}"]


def test_pdf_links_dedupes_variants_of_one_drive_file():
    hrefs = [
        "https://drive.google.com/file/d/1AbC_d-EF9/view?usp=sharing",
        "https://drive.google.com/uc?export=download&id=1AbC_d-EF9",
    ]
    assert _links(hrefs) == [_DRIVE]


@pytest.mark.parametrize(
    "href", [_SP, "https://contoso-my.sharepoint.com/:B:/s/team/EaBc?e=xY"]
)
def test_pdf_links_keeps_sharepoint_pdf_links_as_linked(href):
    assert _links([href]) == [href]


def test_pdf_links_strips_whitespace_around_a_sharepoint_link():
    assert _links([f"  {_SP}  "]) == [_SP]


def test_pdf_links_strips_whitespace_around_pdf_hrefs():
    hrefs = ["\n  https://y.org/a.pdf  \n ", " /b.pdf\t"]
    assert _links(hrefs) == ["https://y.org/a.pdf", "https://x.com/b.pdf"]


def test_pdf_links_still_matches_uppercase_pdf_suffix():
    assert _links(["/files/Report.PDF"]) == ["https://x.com/files/Report.PDF"]


@pytest.mark.parametrize(
    "href",
    [
        "https://drive.google.com/drive/folders/x",
        "https://drive.google.com/open?id=x",
        "https://docs.google.com/document/d/x/edit",
        "https://drive.google.com.evil.com/file/d/x/view",
        "https://notsharepoint.com/:b:/x",
        "https://contoso.sharepoint.com/:f:/g/personal/a/x",
        "https://contoso.sharepoint.com/:w:/g/personal/a/x",
        "https://contoso.sharepoint.com/:x:/g/personal/a/x",
        "https://x.sharepoint.com/sites/a/:b:/g/x",
        "https://drive.google.com/file/d/\u00c4bC/view",
    ],
)
def test_pdf_links_ignores_non_pdf_share_links(href):
    assert _links([href]) == []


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


def test_url_only_item_titles_share_links_by_url_and_pdfs_as_before():
    spider = _build([_rule(allow=[".*"], callback="parse_article")])
    page = HtmlResponse(url="https://x.com/", body=b"", encoding="utf-8")

    def title(u):
        return spider._url_only_pdf_item(u, page, "s")["title"]

    assert title(_SP) == _SP
    assert title("https://x.com/files/Annual%20Report.pdf") == "Annual Report.pdf"
    [params_pdf] = _links(["/doc;rev.pdf"])
    assert title(params_pdf) == "doc"


def test_url_only_item_marks_only_drive_rows_type_unverified():
    spider = _build([_rule(allow=[".*"], callback="parse_article")])
    page = HtmlResponse(url="https://x.com/", body=b"", encoding="utf-8")

    def meta(u):
        return spider._url_only_pdf_item(u, page, "s")["metadata_json"]

    assert meta(_DRIVE)["type_unverified"] is True
    assert "type_unverified" not in meta(_SP)
    assert "type_unverified" not in meta("https://x.com/files/report.pdf")
    assert "type_unverified" not in meta("https://drive.google.com/x.pdf")


# --- other PDF links without .pdf: file hosts, download managers, wrappers ---

_MEGA = "https://mega.nz/file/HJa_m-1#Ag_Rw-9x"
_4S = "https://www.4shared.com/web/preview/pdf/Ab_C-1"


@pytest.mark.parametrize(
    "href, recorded",
    [
        ("/download/r/?wpdmdl=105", "https://x.com/download/r/?wpdmdl=105"),
        (
            "https://example.org/download/r/?refresh=6b1&wpdmdl=3425&ind=0",
            "https://example.org/download/r/?wpdmdl=3425",
        ),
        ("/download/24304/?tmstv=1700000000", "https://x.com/download/24304/"),
        ("/download/24304", "https://x.com/download/24304/"),
        (_MEGA, _MEGA),
        ("https://mega.co.nz/file/HJa_m-1#Ag_Rw-9x", _MEGA),
        (f"{_4S}?x=1", _4S),
        ("https://4shared.com/web/preview/pdf/Ab_C-1", _4S),
        (
            "https://www.google.com/url?sa=t&url=https%3A%2F%2Fexample.org"
            "%2Fa%2FT%25C3%25BC.pdf&usg=x",
            "https://example.org/a/T%C3%BC.pdf",
        ),
        (
            "https://docs.google.com/viewer?url=https://example.org/a/r.pdf"
            "&embedded=true",
            "https://example.org/a/r.pdf",
        ),
        (
            "https://example.org/File/?path=ROOT%2F1%2FReport.pdf",
            "https://example.org/File/?path=ROOT%2F1%2FReport.pdf",
        ),
        (
            "/pubs/report_pdf/@@download/file?x=1#y",
            "https://x.com/pubs/report_pdf/@@download/file",
        ),
        (
            "/Handlers/Download.ashx?IDMF=0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d&x=1",
            "https://x.com/Handlers/Download.ashx?IDMF=0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d",
        ),
        (
            "/?sdm_process_download=1&download_id=120&x=1",
            "https://x.com/?sdm_process_download=1&download_id=120",
        ),
        (
            "/?smd_process_download=1&#038;download_id=45",
            "https://x.com/?smd_process_download=1&download_id=45",
        ),
    ],
)
def test_pdf_links_records_links_without_pdf_suffix(href, recorded):
    assert _links([href]) == [recorded]


def test_pdf_links_dedupes_wpdm_links_on_their_id():
    hrefs = ["/d/r/?wpdmdl=7&refresh=a", "/d/r/?refresh=b&wpdmdl=7"]
    assert _links(hrefs) == ["https://x.com/d/r/?wpdmdl=7"]


@pytest.mark.parametrize(
    "href",
    [
        "/download/r.zip?wpdmdl=105",
        "/download/r/?wpdmdl=abc",
        "/download/app/",
        "/download/24304/r.zip",
        "https://mega.nz/folder/hJt#af1",
        "https://mega.nz/#F!hJt!af1",
        "https://mega.nz/file/HJa_m-1",
        "https://mega.nz.example.org/file/HJa#Ag",
        "https://www.4shared.com/web/preview/doc/Ab_C-1",
        "https://www.4shared.com/s/Ab_C-1",
        "https://4shared.com.example.org/web/preview/pdf/Ab",
        "https://docs.google.com/viewer?url=https://example.org/a/r.docx",
        "https://www.google.com/url?url=/a/r.pdf",
        "https://example.org/redirect?to=https://example.org/a/r.pdf",
        "/web/viewer.html?file=/docs/a.pdf",
        "/pubs/report.docx/@@download/file",
        "/pubs/report/@@download/image",
        "/handlers/rss.ashx?feed=1",
        "/Handlers/Download.ashx?id=7",
        "/Handlers/Download.ashx?IDMF=not-a-guid",
        "/?sdm_process_download=1&download_id=abc",
        "/?sdm_process_download=0&download_id=7",
    ],
)
def test_pdf_links_ignores_non_pdf_links_without_suffix(href):
    assert _links([href]) == []


def test_url_only_item_marks_unverified_types_for_new_hosts():
    spider = _build([_rule(allow=[".*"], callback="parse_article")])
    page = HtmlResponse(url="https://x.com/", body=b"", encoding="utf-8")

    def meta(u):
        return spider._url_only_pdf_item(u, page, "s")["metadata_json"]

    assert meta(_MEGA)["type_unverified"] is True
    assert meta("https://x.com/d/r/?wpdmdl=7")["type_unverified"] is True
    assert meta("https://x.com/download/24304/")["type_unverified"] is True
    assert meta("https://x.com/p/r/@@download/file")["type_unverified"] is True
    ashx = (
        "https://x.com/Handlers/Download.ashx?IDMF=0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d"
    )
    assert meta(ashx)["type_unverified"] is True
    sdm = "https://x.com/?sdm_process_download=1&download_id=7"
    assert meta(sdm)["type_unverified"] is True
    assert "type_unverified" not in meta("https://x.com/Download.ashx?f=a/r.pdf")
    assert "type_unverified" not in meta(_4S)
    assert "type_unverified" not in meta("https://x.com/r.pdf/@@download/file")
    assert "type_unverified" not in meta("https://x.com/File/?path=a/r.pdf")


async def test_links_only_yields_a_mega_row_with_its_key(monkeypatch):
    spider = _build([_rule(allow=[".*"], callback="parse_article")])

    async def _no_article(*a, **k):
        for _ in []:
            yield

    monkeypatch.setattr(spider, "_extract_article", _no_article)
    resp = HtmlResponse(
        url="https://x.com/news",
        body=f'<a href="{_MEGA}">R</a>'.encode(),
        encoding="utf-8",
    )
    [item] = [i async for i in spider.parse_article(resp)]
    assert item["url"] == _MEGA  # the #key survives to the row
    assert item["metadata_json"]["found_on"] == "https://x.com/news"


def test_wpdm_links_not_followed_in_links_only_mode():
    html = (
        '<a href="https://x.com/d/r/?wpdmdl=105">d</a>'
        '<a href="/download/24304/?tmstv=1">m</a><a href="/p">p</a>'
        '<a href="/Handlers/Download.ashx?IDMF=0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d">a</a>'
        '<a href="/?sdm_process_download=1&download_id=7">s</a>'
    )
    resp = HtmlResponse(url="https://x.com/", body=html.encode())
    links_only = _build([_rule(allow=[".*"])]).rules[0].link_extractor
    urls = [link.url for link in links_only.extract_links(resp)]
    assert urls == ["https://x.com/p"]


@pytest.mark.parametrize(
    "href",
    [
        "/Handlers/Download.ashx?idmf=0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d",
        "/Handlers/Download.ashx?IDMF=not-a-guid",
        "/?sdm_process_download=1&download_id=abc",
        "/?sdm_process_download=10&download_id=7",
    ],
)
def test_unrecorded_download_handler_links_still_followed(href):
    assert _links([href]) == []
    resp = HtmlResponse(url="https://x.com/", body=f'<a href="{href}">d</a>'.encode())
    links_only = _build([_rule(allow=[".*"])]).rules[0].link_extractor
    assert len(links_only.extract_links(resp)) == 1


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
