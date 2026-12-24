"""DATE_BARE_TIME_FALLBACK (spider setting) and `date_bare_time_fallback`
(section key): when off, a page whose only date is a bare <time datetime> gets
no published_date instead of that date. Default on (unchanged).

The fixture mirrors a case-study page with no publication date whose only date
is a fact-sheet "Time" field holding the conflict start (1988).
"""

import asyncio
from unittest.mock import MagicMock, Mock, patch

import pytest
from scrapy.http import HtmlResponse

from core.extractors import extract_meta_date
from core.models import Spider, SpiderRule
from core.schemas import SpiderConfigSchema
from core.sections import expand_sections
from spiders.database_spider import DatabaseSpider

pytestmark = pytest.mark.unit

_PARAS = "".join(
    f"<p>Paragraph {i} about the dispute over the river and the dam, the water "
    "flows, the treaty, the arbitration and the hydropower project in the "
    "valley, with enough words for the article reader to accept it.</p>"
    for i in range(8)
)
BARE_TIME_ONLY = (
    "<html><head><title>Conflicts surrounding a dam</title></head><body>"
    "<article><h1>Conflicts surrounding a dam</h1>"
    '<dl><dt>Time</dt><dd><time datetime="1988-01-01T00:00:00Z">1988</time>'
    f" - ongoing</dd></dl>{_PARAS}</article></body></html>"
)
JSON_LD = (
    '<script type="application/ld+json">'
    '{"@type": "Article", "datePublished": "2024-05-06T00:00:00Z"}</script>'
)
WITH_STRUCTURED = BARE_TIME_ONLY.replace("</head>", JSON_LD + "</head>")
URL = "https://x.com/case-studies/dam/"


# --- extract_meta_date ----------------------------------------------------


def test_default_keeps_bare_time_fallback():
    assert extract_meta_date(BARE_TIME_ONLY).year == 1988


def test_off_returns_none_when_only_bare_time():
    assert extract_meta_date(BARE_TIME_ONLY, bare_time=False) is None


def test_off_still_uses_structured_and_itemprop_dates():
    assert extract_meta_date(WITH_STRUCTURED, bare_time=False).year == 2024
    itemprop = BARE_TIME_ONLY.replace(
        "</head>", '<meta itemprop="datePublished" content="2023-02-03"></head>'
    )
    assert extract_meta_date(itemprop, bare_time=False).year == 2023


# --- spider runtime -------------------------------------------------------


def _rule(d):
    r = Mock(spec=SpiderRule)
    r.allow_patterns = d.get("allow")
    r.deny_patterns = None
    r.restrict_xpaths = None
    r.restrict_css = None
    r.tags = None
    r.callback = d.get("callback")
    r.follow = d.get("follow", True)
    r.priority = 0
    return r


def _build(sections, settings=None):
    expanded = expand_sections(
        {"name": "x_com", "sections": sections, "settings": settings or {}}
    )
    rec = Mock(spec=Spider)
    rec.name = "x_com"
    rec.active = True
    rec.allowed_domains = ["x.com"]
    rec.start_urls = ["https://x.com"]
    rec.rules = [_rule(r) for r in expanded["rules"]]
    rec.callbacks_config = expanded.get("callbacks") or {}
    rec.settings = []
    rec.id = 7
    rec.project = None
    with patch("spiders.database_spider.get_db") as mock_get_db:
        db = Mock()
        db.query.return_value.filter.return_value.first.return_value = rec
        db.query.return_value.filter.return_value.all.return_value = [rec]
        cm = MagicMock()
        cm.__enter__.return_value = db
        mock_get_db.return_value = cm
        with patch.object(DatabaseSpider, "_load_settings_from_db"), patch.object(
            DatabaseSpider, "_setup_cloudflare_handlers"
        ):
            spider = DatabaseSpider(spider_name="x_com")
    spider.custom_settings = dict(expanded.get("settings") or {})
    spider.settings = Mock()
    spider.settings.getbool.return_value = False
    return spider, expanded


def _items(spider, callback_name, html=BARE_TIME_ONLY):
    response = HtmlResponse(url=URL, body=html.encode(), encoding="utf-8")
    callback = getattr(spider, callback_name)

    async def collect():
        return [i async for i in callback(response)]

    return [i for i in asyncio.run(collect()) if i.get("url") == URL]


def _date(spider, callback_name, html=BARE_TIME_ONLY):
    items = _items(spider, callback_name, html)
    assert len(items) == 1
    return items[0]["published_date"]


def test_spider_default_stores_bare_time_date():
    spider, _ = _build([{"match": ["/case-studies/"], "extract": "auto"}])
    assert _date(spider, "parse_article").year == 1988


def test_spider_setting_off_stores_no_date():
    spider, _ = _build(
        [{"match": ["/case-studies/"], "extract": "auto"}],
        {"DATE_BARE_TIME_FALLBACK": False},
    )
    assert _date(spider, "parse_article") is None
    assert _date(spider, "parse_article", WITH_STRUCTURED).year == 2024


def test_section_off_overrides_spider_default():
    spider, expanded = _build(
        [
            {
                "match": ["/case-studies/"],
                "extract": "auto",
                "date_bare_time_fallback": False,
            },
            {"match": ["/news/"], "extract": "auto"},
        ]
    )
    assert expanded["rules"][0]["callback"] == "parse_section_1"
    assert expanded["rules"][1]["callback"] == "parse_article"
    assert _date(spider, "parse_section_1") is None
    assert _date(spider, "parse_article").year == 1988


def test_section_on_overrides_spider_off():
    spider, _ = _build(
        [
            {
                "match": ["/case-studies/"],
                "extract": {"title": "auto", "content": "auto"},
                "date_bare_time_fallback": True,
            }
        ],
        {"DATE_BARE_TIME_FALLBACK": False},
    )
    assert _date(spider, "parse_section_1").year == 1988


def test_pure_css_path_honours_setting():
    sections = [{"match": ["/case-studies/"], "extract": "auto"}]
    settings = {"EXTRACTOR_ORDER": ["custom"], "FIELDS": {"title": {"css": "h1"}}}
    spider, _ = _build(sections, settings)
    assert _date(spider, "parse_article").year == 1988
    spider, _ = _build(sections, {**settings, "DATE_BARE_TIME_FALLBACK": False})
    assert _date(spider, "parse_article") is None


# --- import validation ----------------------------------------------------


def _config(sections, settings=None):
    return expand_sections(
        {
            "name": "x_com",
            "source_url": "https://x.com",
            "allowed_domains": ["x.com"],
            "start_urls": ["https://x.com"],
            "sections": sections,
            "settings": settings or {},
        }
    )


def test_import_accepts_spider_and_section_switch():
    cfg = _config(
        [
            {
                "match": ["/case-studies/"],
                "extract": "auto",
                "date_bare_time_fallback": False,
            }
        ],
        {"DATE_BARE_TIME_FALLBACK": False},
    )
    validated = SpiderConfigSchema(**cfg)
    assert validated.settings.DATE_BARE_TIME_FALLBACK is False
    article = validated.callbacks["parse_section_1"].article
    assert article.date_bare_time_fallback is False


def test_import_rejects_non_bool_setting():
    with pytest.raises(ValueError):
        SpiderConfigSchema(**_config([], {"DATE_BARE_TIME_FALLBACK": "sometimes"}))


@pytest.mark.parametrize(
    "section",
    [
        {"match": ["/.*"], "date_bare_time_fallback": False},
        {
            "match": ["/p/"],
            "extract": {"title": {"css": "h1"}},
            "date_bare_time_fallback": False,
        },
    ],
)
def test_section_key_needs_the_article_reader(section):
    with pytest.raises(ValueError):
        expand_sections({"name": "x_com", "sections": [section]})
