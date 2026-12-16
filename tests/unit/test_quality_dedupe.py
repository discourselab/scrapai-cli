"""core/quality/dedupe.py — backups never overwritten, latest-only keeps the newest
row (PDF rows per found_on), a newer empty/challenge row never replaces good content."""

import glob
import itertools
import importlib.util
import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from core.quality import corpus
from core.quality import dedupe as dd

pytestmark = pytest.mark.unit

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
U = "https://site01.example/a"
PDF_U = "https://site01.example/doc.pdf"


def row(url=U, content="good body text", title="Page", sa=None, ea=None, **kw):
    r = {"url": url, "title": title, "content": content, **kw}
    if sa:
        r["scraped_at"] = sa
    if ea:
        r["extracted_at"] = ea
    return r


def pdf(found_on, sa, url=PDF_U, as_string=False, top_level=False):
    md = {"content_type": "pdf"}
    if found_on and not top_level:
        md["found_on"] = found_on
    r = {"url": url, "metadata_json": json.dumps(md) if as_string else md}
    if top_level:
        r["found_on"] = found_on
    r["scraped_at"] = sa
    return r


def write(path, rows, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def run(monkeypatch, tmp_path, latest_only=True, module=dd):
    monkeypatch.setattr(module, "DATA_DIR", str(tmp_path))
    opts = SimpleNamespace(only=None, latest_only=latest_only)
    return module.run("proj", opts)


def crawl(tmp_path, name):
    return str(tmp_path / "proj" / "sp" / "crawls" / name)


def out_rows(tmp_path):
    (f,) = glob.glob(str(tmp_path / "proj" / "sp" / "crawls" / "*.jsonl"))
    with open(f, encoding="utf-8") as fh:
        return [json.loads(x) for x in fh]


def kept(files, **kw):
    """Rows chosen by dedupe() for the given files, in output order."""
    n, uniq, flags = dd.dedupe(files, **kw)
    res = []
    for fi, off in uniq.values():
        with open(files[fi], "rb") as fh:
            fh.seek(off)
            res.append(json.loads(fh.readline()))
    return res, flags


# --- backups -----------------------------------------------------------------


def test_existing_superseded_is_never_overwritten(monkeypatch, tmp_path):
    a = crawl(tmp_path, "crawl_01012026.jsonl")
    write(a, [row(sa="2026-01-01T00:00:00"), row(sa="2026-01-02T00:00:00")])
    with open(a + ".superseded", "w") as fh:
        fh.write("OLD BACKUP\n")
    res = run(monkeypatch, tmp_path)
    assert res["fixed"] == 1
    assert open(a + ".superseded").read() == "OLD BACKUP\n"
    (stamp_path,) = glob.glob(a + ".superseded-*")
    assert len(open(stamp_path).read().splitlines()) == 2
    assert out_rows(tmp_path) == [row(sa="2026-01-02T00:00:00")]


def test_free_name_adds_counter_on_collision(tmp_path):
    p = str(tmp_path / "x.superseded-20260101T000000Z")
    assert dd._free_name(p) == p
    open(p, "w").close()
    assert dd._free_name(p) == p + "-2"
    open(p + "-2", "w").close()
    assert dd._free_name(p) == p + "-3"
    t = str(tmp_path / "20260101T000000Z.tsv")
    open(t, "w").close()
    assert dd._free_name(t, ".tsv") == str(tmp_path / "20260101T000000Z-2.tsv")


def test_second_run_writes_nothing(monkeypatch, tmp_path):
    write(
        crawl(tmp_path, "c.jsonl"),
        [
            row(sa="2026-01-02T00:00:00", content=""),
            row(sa="2026-01-01T00:00:00"),
        ],
    )
    first = run(monkeypatch, tmp_path)
    assert first["fixed"] == 1 and first["report"]
    before = sorted(os.listdir(tmp_path / "proj" / "sp" / "crawls"))
    reports = os.listdir(tmp_path / "proj" / "_audit" / "dedupe")
    second = run(monkeypatch, tmp_path)
    assert second["fixed"] == 0 and second["report"] is None
    assert sorted(os.listdir(tmp_path / "proj" / "sp" / "crawls")) == before
    assert os.listdir(tmp_path / "proj" / "_audit" / "dedupe") == reports


# --- newest wins ----------------------------------------------------------------


def test_latest_only_picks_greatest_scraped_at_regardless_of_order(tmp_path):
    newer_file = crawl(tmp_path, "b.jsonl")
    older_file = crawl(tmp_path, "a.jsonl")
    # the newest row sits in the file with the OLDER mtime, rows shuffled
    write(newer_file, [row(content="v3", sa="2026-03-01T00:00:00.500000")], mtime=1000)
    write(
        older_file,
        [
            row(content="v1", sa="2026-01-01T00:00:00"),
            row(content="v2", sa="2026-02-01T00:00:00"),
        ],
        mtime=2000,
    )
    files = dd.crawl_files(str(tmp_path / "proj" / "sp"))
    assert files == [newer_file, older_file]
    rows, _ = kept(files, latest_only=True)
    assert [r["content"] for r in rows] == ["v3"]


def test_extracted_at_fallback_and_scraped_at_first(tmp_path):
    f = crawl(tmp_path, "a.jsonl")
    write(
        f,
        [
            row(content="new", ea="2026-02-01 00:00:00"),
            row(content="old", ea="2026-01-01 00:00:00"),
        ],
    )
    assert [r["content"] for r in kept([f], latest_only=True)[0]] == ["new"]
    # a row with scraped_at beats one with only extracted_at, whatever the values
    write(
        f,
        [
            row(content="first", sa="2026-01-01T00:00:00"),
            row(content="second", ea="2026-09-01 00:00:00"),
        ],
    )
    assert [r["content"] for r in kept([f], latest_only=True)[0]] == ["first"]


def test_missing_timestamps_and_ties_fall_back_to_read_order(tmp_path):
    f = crawl(tmp_path, "a.jsonl")
    write(f, [row(content="first"), row(content="second")])
    assert [r["content"] for r in kept([f], latest_only=True)[0]] == ["second"]
    t = "2026-01-01T00:00:00"
    write(f, [row(content="first", sa=t), row(content="second", sa=t)])
    assert [r["content"] for r in kept([f], latest_only=True)[0]] == ["second"]


# --- PDF rows -----------------------------------------------------------------


def test_pdf_rows_keep_each_found_on(tmp_path):
    f = crawl(tmp_path, "a.jsonl")
    write(
        f,
        [
            pdf("https://site01.example/p1", "2026-01-01T00:00:00"),
            pdf("https://site01.example/p2", "2026-01-01T00:00:00", as_string=True),
            pdf("https://site01.example/p3", "2026-01-01T00:00:00", top_level=True),
            pdf("https://site01.example/p1", "2026-02-01T00:00:00"),
            pdf(None, "2026-01-01T00:00:00"),
            pdf(None, "2026-03-01T00:00:00"),
        ],
    )
    rows, flags = kept([f], latest_only=True)
    assert [(corpus.pdf_found_on(r), r["scraped_at"]) for r in rows] == [
        ("https://site01.example/p1", "2026-02-01T00:00:00"),
        ("https://site01.example/p2", "2026-01-01T00:00:00"),
        ("https://site01.example/p3", "2026-01-01T00:00:00"),
        (None, "2026-03-01T00:00:00"),
    ]
    assert flags == []


def test_pdf_found_on_reads_dict_string_and_top_level():
    assert corpus.pdf_found_on({"metadata_json": {"found_on": "x"}}) == "x"
    assert corpus.pdf_found_on({"metadata_json": '{"found_on": "y"}'}) == "y"
    assert corpus.pdf_found_on({"metadata_json": "not json", "found_on": "z"}) == "z"
    assert corpus.pdf_found_on({}) is None


# --- weaker newer rows ---------------------------------------------------------


def _pick(tmp_path, *rows_):
    f = crawl(tmp_path, "a.jsonl")
    write(f, list(rows_))
    rows, flags = kept([f], latest_only=True)
    return rows[0], flags


def test_newer_empty_content_keeps_older(tmp_path):
    r, flags = _pick(
        tmp_path,
        row(content="good", sa="2026-01-01T00:00:00"),
        row(content="  ", sa="2026-02-01T00:00:00"),
    )
    assert r["content"] == "good"
    assert flags == [
        (U, "kept_older_newer_weak", "2026-01-01T00:00:00", "2026-02-01T00:00:00", 4, 0)
    ]


def test_newer_challenge_title_keeps_older(tmp_path):
    r, flags = _pick(
        tmp_path,
        row(content="new challenge", title=" Just a moment... ", sa="2026-02-01T00:00"),
        row(content="good", sa="2026-01-01T00:00:00"),
    )
    assert r["content"] == "good"
    assert [f[1] for f in flags] == ["kept_older_newer_weak"]


@pytest.mark.parametrize("title", ["Nur einen Moment…", "nur einen moment..."])
def test_localized_challenge_title_is_weak(tmp_path, title):
    r, flags = _pick(
        tmp_path,
        row(content="good", sa="2026-01-01T00:00:00"),
        row(content="challenge", title=title, sa="2026-02-01T00:00:00"),
    )
    assert r["content"] == "good"
    assert [f[1] for f in flags] == ["kept_older_newer_weak"]


def test_both_weak_newer_wins(tmp_path):
    r, flags = _pick(
        tmp_path,
        row(content="", sa="2026-01-01T00:00:00"),
        row(content="x", title="Vercel Security Checkpoint", sa="2026-02-01T00:00"),
    )
    assert r["title"] == "Vercel Security Checkpoint"
    assert flags == []


def test_generic_titles_are_not_challenges(tmp_path):
    r, _ = _pick(
        tmp_path,
        row(content="good", sa="2026-01-01T00:00:00"),
        row(content="also good", title="Please wait", sa="2026-02-01T00:00:00"),
    )
    assert r["content"] == "also good"


INCAPSULA = "Request unsuccessful. Incapsula incident ID: 0-270341863164281302"


def test_newer_incapsula_row_keeps_older_real_row(tmp_path):
    real = "Real page text " * 20
    r, flags = _pick(
        tmp_path,
        row(content=real, title="Page", sa="2026-06-29T10:00:00"),
        row(content=INCAPSULA, title="", sa="2026-07-11T10:00:00"),
    )
    assert r["content"] == real
    assert [f[1] for f in flags] == ["kept_older_newer_weak"]


def test_run_counts_incapsula_as_kept_older_not_doubtful(monkeypatch, tmp_path):
    write(
        crawl(tmp_path, "a.jsonl"),
        [
            row(content="x" * 400, sa="2026-06-29T10:00:00"),
            row(content=INCAPSULA, title=None, sa="2026-07-11T10:00:00"),
        ],
    )
    sp = run(monkeypatch, tmp_path)["spiders"][0]
    assert (sp["kept_older"], sp["doubtful"]) == (1, 0)
    assert out_rows(tmp_path)[0]["content"] == "x" * 400


@pytest.mark.parametrize(
    "title,content",
    [
        ("", INCAPSULA),
        ("", "Request  unsuccessful.\nIncapsula\tincident ID: 1-2"),
        (
            "",
            "JavaScript is disabled In order to continue, we need to verify that "
            "you\u2019re not a robot. This requires JavaScript.",
        ),
        (
            "Access Denied",
            'Access Denied You don\'t have permission to access "http://x/" on this server.',
        ),
        (
            "x",
            "You have been blocked from accessing this website. If you are a site admin",
        ),
        ("x", "You've reached the limit for the number of requests that can be made"),
        ("x", "You have been rate-limited for making too many requests"),
        (
            "x",
            "www.x.org Sicherheitsüberprüfung wird durchgeführt Diese Website nutzt einen Sicherheitsservice",
        ),
        ("", "403 Forbidden Request forbidden by administrative rules."),
        (
            "403 Forbidden",
            "Forbidden You do not have permission to access this document.",
        ),
        ("Access to this page has been denied", "anything"),
        ("Bloomberg - Are you a robot?", "anything"),
        ("ShieldSquare Captcha", "anything"),
        (" Rate limit reached ", "anything"),
        ("429 Too Many Requests", "anything"),
    ],
)
def test_challenge_signatures_match(title, content):
    assert corpus.is_challenge_row(title, content)


@pytest.mark.parametrize(
    "title,content",
    [
        ("", INCAPSULA + " " + "a" * 1100),  # over the cap: an article quoting it
        ("", "JavaScript is disabled in your browser."),  # alone
        ("", "Please verify that you're not a robot."),  # alone
        (
            "Report",
            "You don't have permission to access this file",
        ),  # title not Access Denied
        ("Access Denied", "Access Denied"),  # title alone
        ("Attention Required", "attention required"),
        ("x", "Checking your browser before accessing the site."),
        ("x", "Just a moment please"),
        ("x", "Are you a robot? Take our quiz."),
        ("Page", ""),
        (None, None),
    ],
)
def test_challenge_signatures_negative(title, content):
    assert not corpus.is_challenge_row(title, content)


def test_challenge_content_cap_boundary():
    base = "request unsuccessful. incapsula incident id "
    at_cap = base + "x" * (corpus.CHALLENGE_MAX_CONTENT - len(base))
    assert len(at_cap) == corpus.CHALLENGE_MAX_CONTENT
    assert corpus.is_challenge_row("", at_cap)
    assert not corpus.is_challenge_row("", at_cap + "x")
    # the cap counts normalised text: whitespace padding does not push it over
    assert corpus.is_challenge_row("", INCAPSULA + " \n\t" * 600)
    for apos in ("\u2018", "\u02bc"):
        text = "You" + apos + "ve reached the limit for the number of requests"
        assert corpus.is_challenge_row("", text)


def test_long_article_quoting_incapsula_is_kept_as_newest(tmp_path):
    article = "Our site saw the message " + INCAPSULA + ". " + "Analysis follows. " * 80
    r, flags = _pick(
        tmp_path,
        row(content="old text", sa="2026-01-01T00:00:00"),
        row(content=article, sa="2026-02-01T00:00:00"),
    )
    assert r["content"] == article
    assert flags == []


def test_both_incapsula_newer_wins(tmp_path):
    r, flags = _pick(
        tmp_path,
        row(content=INCAPSULA + " old", sa="2026-01-01T00:00:00"),
        row(content=INCAPSULA + " new", sa="2026-02-01T00:00:00"),
    )
    assert r["content"] == INCAPSULA + " new"
    assert flags == []


def test_pdf_row_with_block_text_is_not_weak(tmp_path):
    f = crawl(tmp_path, "a.jsonl")
    older = pdf("https://site01.example/p", "2026-01-01T00:00:00")
    older["content"] = "real pdf text " * 50
    newer = pdf("https://site01.example/p", "2026-02-01T00:00:00")
    newer["content"] = INCAPSULA
    write(f, [older, newer])
    rows, flags = kept([f], latest_only=True)
    assert rows == [newer]
    assert flags == []


def test_newer_short_row_is_kept_and_listed_doubtful(tmp_path):
    r, flags = _pick(
        tmp_path,
        row(content="x" * 100, sa="2026-01-01T00:00:00"),
        row(content="y" * 40, sa="2026-02-01T00:00:00"),
    )
    assert r["content"] == "y" * 40
    assert flags == [
        (U, "doubtful", "2026-02-01T00:00:00", "2026-01-01T00:00:00", 40, 100)
    ]


def test_run_writes_review_tsv_and_counts(monkeypatch, tmp_path):
    write(
        crawl(tmp_path, "a.jsonl"),
        [
            row(content="good", sa="2026-01-01T00:00:00"),
            row(content="", sa="2026-02-01T00:00:00"),
            row(url=U + "2", content="x" * 100, sa="2026-01-01T00:00:00"),
            row(url=U + "2", content="y" * 10, sa="2026-02-01T00:00:00"),
        ],
    )
    res = run(monkeypatch, tmp_path)
    sp = res["spiders"][0]
    assert (sp["kept_older"], sp["doubtful"]) == (1, 1)
    assert res["report"].startswith(str(tmp_path / "proj" / "_audit" / "dedupe"))
    lines = open(res["report"]).read().splitlines()
    assert lines[0].split("\t") == [
        "spider",
        "url",
        "reason",
        "kept_ts",
        "other_ts",
        "kept_len",
        "other_len",
    ]
    assert [ln.split("\t")[2] for ln in lines[1:]] == [
        "kept_older_newer_weak",
        "doubtful",
    ]
    assert not glob.glob(str(tmp_path / "proj" / "_audit" / "dedupe" / "*.jsonl"))


# --- default mode unchanged ------------------------------------------------------


def test_default_mode_ignores_weakness(tmp_path):
    f = crawl(tmp_path, "a.jsonl")
    write(
        f,
        [
            row(content="good", sa="2026-01-01T00:00:00"),
            row(content="", sa="2026-02-01T00:00:00"),
        ],
    )
    rows, flags = kept([f])
    assert [r["content"] for r in rows] == ["good", ""] and flags == []


def test_default_mode_output_byte_identical_to_head(monkeypatch, tmp_path):
    try:
        src = subprocess.run(
            ["git", "show", "HEAD:core/quality/dedupe.py"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("no git checkout")
    old_path = tmp_path / "old_dedupe.py"
    old_path.write_text(src)
    spec = importlib.util.spec_from_file_location("old_dedupe", old_path)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)

    rows = [
        row(content="v1", sa="2026-01-01T00:00:00"),
        row(content="v1", sa="2026-01-02T00:00:00"),
        row(content="", sa="2026-01-03T00:00:00"),
        pdf("https://site01.example/p1", "2026-01-01T00:00:00"),
        pdf("https://site01.example/p2", "2026-01-01T00:00:00"),
        {"title": "no url"},
    ]
    outs = []
    for mod, sub in ((old, "o"), (dd, "n")):
        base = tmp_path / sub
        write(str(base / "proj" / "sp" / "crawls" / "a.jsonl"), rows, mtime=1000)
        write(str(base / "proj" / "sp" / "crawls" / "b.jsonl"), rows[:3], mtime=2000)
        run(monkeypatch, base, latest_only=False, module=mod)
        outs.append(open(base / "proj" / "sp" / "crawls" / "b.jsonl", "rb").read())
    assert outs[0] == outs[1]


# --- --file: only the named crawl files ----------------------------------------


def run_files(monkeypatch, tmp_path, files, latest_only=True):
    monkeypatch.setattr(dd, "DATA_DIR", str(tmp_path))
    opts = SimpleNamespace(only=None, files=files, latest_only=latest_only)
    return dd.run("proj", opts)


def test_file_option_touches_only_named_files(monkeypatch, tmp_path):
    a, b, c = (crawl(tmp_path, f"{x}.jsonl") for x in "abc")
    write(a, [row(content="v1", sa="2026-01-01T00:00:00")], mtime=1000)
    write(b, [row(content="v2", sa="2026-01-02T00:00:00")], mtime=2000)
    write(c, [row(content="v3", sa="2026-01-03T00:00:00")] * 2, mtime=3000)
    c_bytes = open(c, "rb").read()
    res = run_files(monkeypatch, tmp_path, ["a.jsonl", "b.jsonl"])
    assert res["fixed"] == 1
    crawls = tmp_path / "proj" / "sp" / "crawls"
    assert not os.path.exists(a) and open(b).read().count("\n") == 1
    assert json.loads(open(b).read())["content"] == "v2"
    assert open(c, "rb").read() == c_bytes
    assert not glob.glob(str(crawls / "c.jsonl.superseded*"))
    assert len(glob.glob(str(crawls / "*.superseded-*"))) == 2


def test_file_option_zero_dupes_still_consolidates(monkeypatch, tmp_path):
    a, b = crawl(tmp_path, "a.jsonl"), crawl(tmp_path, "b.jsonl")
    write(a, [row(url=U + "1")], mtime=1000)
    write(b, [row(url=U + "2")], mtime=2000)
    res = run_files(monkeypatch, tmp_path, ["a.jsonl", "b.jsonl"], latest_only=False)
    assert res["fixed"] == 1 and res["spiders"][0]["dupes"] == 0
    assert not os.path.exists(a)
    assert [r["url"] for r in out_rows(tmp_path)] == [U + "1", U + "2"]


def test_file_option_skips_spider_missing_a_named_file(monkeypatch, tmp_path, capsys):
    a = crawl(tmp_path, "a.jsonl")
    write(a, [row(), row()])
    other = str(tmp_path / "proj" / "sp2" / "crawls" / "z.jsonl")
    write(other, [row(), row()])
    before = open(a, "rb").read(), open(other, "rb").read()
    res = run_files(monkeypatch, tmp_path, ["a.jsonl", "b.jsonl"])
    assert res["fixed"] == 0
    assert (open(a, "rb").read(), open(other, "rb").read()) == before
    out = capsys.readouterr().out
    assert "sp: skipped, missing b.jsonl" in out and "sp2" not in out


def test_without_file_option_zero_dupes_are_skipped(monkeypatch, tmp_path):
    a, b = crawl(tmp_path, "a.jsonl"), crawl(tmp_path, "b.jsonl")
    write(a, [row(url=U + "1")], mtime=1000)
    write(b, [row(url=U + "2")], mtime=2000)
    res = run(monkeypatch, tmp_path, latest_only=False)
    assert res["fixed"] == 0 and os.path.exists(a) and os.path.exists(b)


# --- review fixes ---------------------------------------------------------------


def test_latest_only_winner_is_order_independent(tmp_path):
    rows = [
        row(content="a", sa="2026-10-10T00:00:00"),
        row(content="b"),
        row(content="c", sa="2026-05-05T00:00:00"),
        row(content="d", ea="2026-12-01 00:00:00"),
    ]
    f = crawl(tmp_path, "a.jsonl")
    for perm in itertools.permutations(rows[:3]):
        write(f, list(perm))
        assert kept([f], latest_only=True)[0][0]["content"] == "a", perm
    for perm in itertools.permutations(rows[1:]):
        write(f, list(perm))
        assert kept([f], latest_only=True)[0][0]["content"] == "c", perm


def test_non_dict_json_line_kept_verbatim(tmp_path):
    f = crawl(tmp_path, "a.jsonl")
    write(f, [])
    with open(f, "w") as fh:
        fh.write("[1, 2]\n[1, 2]\n7\n" + json.dumps(row()) + "\n")
    for latest in (False, True):
        n, uniq, _ = dd.dedupe([f], latest_only=latest)
        assert n == 4 and len(uniq) == 4


def test_unhashable_found_on_keys_on_its_json(tmp_path):
    f = crawl(tmp_path, "a.jsonl")
    write(
        f,
        [
            pdf(["p1", "p2"], "2026-01-01T00:00:00"),
            pdf(["p1", "p2"], "2026-02-01T00:00:00"),
            pdf({"b": 1, "a": 2}, "2026-01-01T00:00:00"),
        ],
    )
    rows, _ = kept([f], latest_only=True)
    assert [r["scraped_at"] for r in rows] == [
        "2026-02-01T00:00:00",
        "2026-01-01T00:00:00",
    ]


def test_review_tsv_written_before_a_later_spider_crashes(monkeypatch, tmp_path):
    good = str(tmp_path / "proj" / "a_sp" / "crawls" / "c.jsonl")
    write(good, [row(sa="2026-01-01T00:00:00"), row(content="", sa="2026-02-01T00")])
    bad = str(tmp_path / "proj" / "b_sp" / "crawls" / "c.jsonl")
    write(bad, [row(), row()])
    real = dd.write_rows

    def boom(out, sources, locs):
        if "b_sp" in out:
            raise RuntimeError("disk full")
        return real(out, sources, locs)

    monkeypatch.setattr(dd, "write_rows", boom)
    with pytest.raises(RuntimeError):
        run(monkeypatch, tmp_path)
    (tsv,) = glob.glob(str(tmp_path / "proj" / "_audit" / "dedupe" / "*.tsv"))
    lines = open(tsv).read().splitlines()
    assert lines[0].startswith("spider\turl") and len(lines) == 2
    assert lines[1].startswith("a_sp\t" + U + "\tkept_older_newer_weak")


def test_file_option_reports_only_spider_without_named_files(
    monkeypatch, tmp_path, capsys
):
    write(crawl(tmp_path, "z.jsonl"), [row(), row()])
    monkeypatch.setattr(dd, "DATA_DIR", str(tmp_path))
    opts = SimpleNamespace(only=["sp"], files=["a.jsonl"], latest_only=True)
    assert dd.run("proj", opts)["fixed"] == 0
    assert "sp: none of the named files" in capsys.readouterr().out
