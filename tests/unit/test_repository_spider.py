"""Unit tests for the repository-harvest spider (REPOSITORY_SOURCE / JSON:API).

The spider maps paginated JSON collection records to pipeline items. These tests
exercise the pure mapping layer (dot-paths, fallbacks, includes, templates,
processors, require-skip) and the parse/pagination flow without any DB access:
the spider is constructed via object.__new__ and configured directly.
"""

import json

import pytest
from scrapy.http import Request, TextResponse

from spiders.repository_spider import RepositoryDatabaseSpider

pytestmark = pytest.mark.unit


def make_spider(source):
    spider = object.__new__(RepositoryDatabaseSpider)
    spider.spider_name = "repo_test"
    spider._items_scraped = 0
    spider._item_limit = None
    spider._repo = source
    spider._records_path = source.get("records", "data")
    spider._next_path = source.get("next", "links.next.href")
    spider._included_key = source.get("included_key", "included")
    spider._require_field = source.get("require", "url")
    spider._map = source.get("map") or {}
    spider.custom_settings = {}

    class _Cfg:
        id = 42

    spider.spider_config = _Cfg()
    return spider


def make_response(doc, url="https://repo.example/jsonapi/node/thing"):
    return TextResponse(
        url=url,
        body=json.dumps(doc).encode(),
        encoding="utf-8",
        request=Request(url),
    )


async def collect(gen):
    return [x async for x in gen] if hasattr(gen, "__anext__") else list(gen)


BASIC_SOURCE = {
    "records": "data",
    "next": "links.next.href",
    "require": "url",
    "map": {
        "url": {
            "path": "attributes.nid",
            "template": "https://repo.example/node/{}",
        },
        "title": "attributes.display_title || attributes.title",
        "published_date": {
            "path": "attributes.date_issued.0",
            "processors": [{"type": "parse_datetime"}],
        },
        "pdf_urls": {
            "include": "file",
            "path": "attributes.uri.url",
            "template": "https://repo.example{}",
            "list": True,
        },
    },
}


def record(nid, title=None, display=None, date=None, file_id=None):
    rec = {
        "type": "node--thing",
        "id": f"uuid-{nid}",
        "attributes": {
            "nid": nid,
            "title": title,
            "display_title": display,
            "date_issued": [date] if date else [],
        },
        "relationships": {},
    }
    if file_id:
        rec["relationships"]["file"] = {
            "data": {"type": "media--document", "id": file_id}
        }
    return rec


def included_file(file_id, path):
    return {
        "type": "media--document",
        "id": file_id,
        "attributes": {"uri": {"url": path}},
    }


def test_dig_walks_dicts_lists_and_negative_indices():
    dig = RepositoryDatabaseSpider._dig
    obj = {"a": {"b": [{"c": 1}, {"c": 2}]}}
    assert dig(obj, "a.b.0.c") == 1
    assert dig(obj, "a.b.-1.c") == 2
    assert dig(obj, "a.b.5.c") is None
    assert dig(obj, "a.missing") is None
    assert dig(obj, "") == obj


def test_first_path_fallbacks_first_nonempty_wins():
    spider = make_spider(BASIC_SOURCE)
    obj = {"attributes": {"display_title": "", "title": "Real Title"}}
    value = spider._first_path(obj, "attributes.display_title || attributes.title")
    assert value == "Real Title"
    assert spider._first_path(obj, ["attributes.nope", "attributes.title"]) == (
        "Real Title"
    )
    assert spider._first_path(obj, None) is None


def test_build_item_maps_template_include_list_and_processors():
    spider = make_spider(BASIC_SOURCE)
    rec = record(7, title="T", date="1998-05-01", file_id="f1")
    included = spider._index_included([included_file("f1", "/files/report.pdf")])
    item = spider._build_item(rec, included, [])
    assert item["url"] == "https://repo.example/node/7"
    assert item["title"] == "T"
    assert str(item["published_date"]).startswith("1998-05-01")
    assert item["pdf_urls"] == ["https://repo.example/files/report.pdf"]
    assert item["spider_id"] == 42
    assert item["source"] == "repository_spider"


def test_build_item_missing_include_yields_null_field_not_crash():
    spider = make_spider(BASIC_SOURCE)
    rec = record(8, title="T", file_id="ghost")  # relationship present, not included
    item = spider._build_item(rec, included={}, raw=[])
    assert item["pdf_urls"] is None
    assert item["url"] == "https://repo.example/node/8"


def test_build_item_require_skips_records_without_url():
    spider = make_spider(BASIC_SOURCE)
    rec = record(None, title="unpublished parent")
    rec["attributes"]["nid"] = None
    assert spider._build_item(rec, included={}, raw=[]) is None


@pytest.mark.asyncio
async def test_parse_emits_items_and_follows_next_link():
    spider = make_spider(BASIC_SOURCE)
    doc = {
        "data": [record(1, title="A"), record(2, title="B")],
        "links": {"next": {"href": "https://repo.example/jsonapi?page[offset]=50"}},
    }
    results = [x async for x in spider.parse(make_response(doc))]
    items = [r for r in results if isinstance(r, dict)]
    requests = [r for r in results if isinstance(r, Request)]
    assert [i["url"] for i in items] == [
        "https://repo.example/node/1",
        "https://repo.example/node/2",
    ]
    assert len(requests) == 1
    assert "offset" in requests[0].url


@pytest.mark.asyncio
async def test_parse_stops_paging_on_last_page_and_bad_records_path():
    spider = make_spider(BASIC_SOURCE)
    last_page = {"data": [record(3, title="C")], "links": {}}
    results = [x async for x in spider.parse(make_response(last_page))]
    assert all(isinstance(r, dict) for r in results)

    not_a_list = {"data": {"oops": 1}, "links": {}}
    assert [x async for x in spider.parse(make_response(not_a_list))] == []


@pytest.mark.asyncio
async def test_parse_item_limit_stops_pagination():
    spider = make_spider(BASIC_SOURCE)
    spider._item_limit = 1
    doc = {
        "data": [record(1, title="A"), record(2, title="B")],
        "links": {"next": {"href": "https://repo.example/jsonapi?page[offset]=50"}},
    }
    results = [x async for x in spider.parse(make_response(doc))]
    assert not any(isinstance(r, Request) for r in results)


WP_SOURCE = {
    "records": "body",
    "next": None,
    "map": {
        "url": "link",
        "title": {"path": "title.rendered", "processors": [{"type": "html_to_text"}]},
        "content": {
            "path": "content.rendered",
            "processors": [{"type": "html_to_text"}],
        },
    },
}


def wp_doc(*posts):
    return {"body": list(posts)}


def wp_post(link, content):
    return {
        "link": link,
        "title": {"rendered": "A &amp; B"},
        "content": {"rendered": content},
    }


@pytest.mark.asyncio
async def test_parse_links_only_yields_pdf_links_from_raw_html():
    spider = make_spider(WP_SOURCE)
    post = wp_post(
        "https://wp.example/2020/post/",
        '<p>See <a href="/files/r.pdf">report</a>, <a href="r.pdf?x=1">again</a>, '
        '<a href="/files/r.pdf">dup</a> and <a href="/page/">a page</a>.</p>',
    )
    results = [x async for x in spider.parse(make_response(wp_doc(post)))]
    assert [r["url"] for r in results] == [
        "https://wp.example/2020/post/",
        "https://wp.example/files/r.pdf",
        "https://wp.example/2020/post/r.pdf?x=1",
    ]
    article = results[0]
    assert article["title"] == "A & B"
    assert article["content"] == "See report, again, dup and a page."
    for pdf in results[1:]:
        assert pdf["content"] == ""
        assert pdf["source"] == "repository_spider"
        assert pdf["metadata_json"] == {
            "content_type": "pdf",
            "found_on": "https://wp.example/2020/post/",
        }
    assert spider._items_scraped == 1  # PDF rows are not counted, as on HTML spiders


@pytest.mark.asyncio
async def test_parse_extract_mode_and_no_links_yield_no_pdf_items():
    spider = make_spider(WP_SOURCE)
    spider.custom_settings = {"PDF_MODE": "extract"}
    post = wp_post("https://wp.example/p/", '<a href="/f.pdf">f</a>')
    results = [x async for x in spider.parse(make_response(wp_doc(post)))]
    assert [r["url"] for r in results] == ["https://wp.example/p/"]

    spider.custom_settings = {}
    plain = wp_post("https://wp.example/q/", "<p>No links here.</p>")
    results = [x async for x in spider.parse(make_response(wp_doc(plain)))]
    assert [r["url"] for r in results] == ["https://wp.example/q/"]


@pytest.mark.asyncio
async def test_parse_relative_or_empty_record_url_yields_no_pdf_items():
    spider = make_spider({**WP_SOURCE, "require": None})
    posts = [
        wp_post("/p/", '<a href="/f.pdf">f</a>'),
        wp_post("", '<a href="/g.pdf">g</a>'),
    ]
    results = [x async for x in spider.parse(make_response(wp_doc(*posts)))]
    assert [r["url"] for r in results] == ["/p/", None]


# --- config lookup: name + project (docs/requests/28) ----------------------


@pytest.fixture
def db(monkeypatch):
    """In-memory SQLite behind the spider's get_db(); never the working DB."""
    from contextlib import contextmanager

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from core.models import Base

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()

    @contextmanager
    def fake_get_db():
        yield session

    monkeypatch.setattr("spiders.repository_spider.get_db", fake_get_db)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def add_repo_spider(db, project):
    from core.models import Spider, SpiderSetting

    spider = Spider(
        name="example_org",
        project=project,
        allowed_domains=["repo.example"],
        start_urls=[f"https://repo.example/{project}/jsonapi"],
    )
    db.add(spider)
    db.flush()
    setting = SpiderSetting(spider_id=spider.id, key="REPOSITORY_SOURCE")
    setting.value, setting.type = json.dumps(BASIC_SOURCE), "json"
    db.add(setting)
    db.commit()
    return spider


def test_load_picks_the_row_of_the_given_project(db):
    add_repo_spider(db, "news")
    proj = add_repo_spider(db, "proj")

    spider = RepositoryDatabaseSpider("example_org", project="proj")

    assert spider.spider_config.id == proj.id
    assert spider.start_urls == ["https://repo.example/proj/jsonapi"]


def test_load_without_project_refuses_an_ambiguous_name(db):
    add_repo_spider(db, "news")
    add_repo_spider(db, "proj")

    ambiguous = r"more than one project \(news, proj\)"
    with pytest.raises(ValueError, match=ambiguous):
        RepositoryDatabaseSpider(spider_name="example_org")


def test_load_without_project_still_resolves_a_unique_name(db):
    news = add_repo_spider(db, "news")

    spider = RepositoryDatabaseSpider(spider_name="example_org")

    assert spider.spider_config.id == news.id


def test_load_with_project_not_holding_the_name_fails(db):
    add_repo_spider(db, "news")

    with pytest.raises(ValueError, match="not found in database"):
        RepositoryDatabaseSpider("example_org", project="proj")
