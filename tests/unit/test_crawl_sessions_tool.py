"""Tests for .claude/tools/crawl_sessions.py (read-only crawl session grouping)."""

import json
import os
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[2] / ".claude" / "tools" / "crawl_sessions.py"


def _write_rows(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _fixture(tmp_path):
    crawls = tmp_path / "group" / "batch_1" / "site01" / "crawls"
    crawls.mkdir(parents=True)
    u = "https://site01.example/a"
    _write_rows(
        crawls / "crawl_01062026.jsonl",
        [
            {"url": u, "scraped_at": "2026-06-01T10:00:00"},
            {"url": u, "scraped_at": "2026-06-02T09:00:00"},
        ],
    )
    # 40 days after 2026-06-02; one row falls back to the file-name date.
    _write_rows(
        crawls / "crawl_15072026.jsonl",
        [{"url": u, "extracted_at": "2026-07-12 08:00:00"}, {"url": u}],
    )
    # Spans both sessions.
    _write_rows(
        crawls / "crawl_10072026.jsonl",
        [
            {"url": u, "scraped_at": "2026-06-02T12:00:00"},
            {"url": u, "scraped_at": "2026-07-12T12:00:00"},
        ],
    )
    _write_rows(
        crawls / "crawl_01062026.jsonl.superseded-x",
        [{"url": u, "scraped_at": "2025-01-01T00:00:00"}],
    )
    for name in (
        "robots_01062026.txt",
        "robots_02062026.txt",
        "robots_15072026.txt",
        "robots_20082026.txt",
    ):
        (crawls / name).write_text("User-agent: *\n")
    (crawls / "llms_30052026.txt").write_text("# site\n")
    return crawls


def _state(crawls):
    return sorted(
        (p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in crawls.iterdir()
    )


def _run(tmp_path, *args):
    env = dict(os.environ, DATA_DIR=str(tmp_path))
    out = subprocess.run(
        [sys.executable, str(TOOL), "group/batch_1", "site01", *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout


def test_two_sessions_snapshots_and_spanning_warning(tmp_path):
    crawls = _fixture(tmp_path)
    before = _state(crawls)
    out = _run(tmp_path)
    assert "6 rows, 2 session(s), gap 30 days" in out
    s1, s2 = out.split("session 1:")[1].split("session 2:")
    assert "2026-06-01 .. 2026-06-02, 3 rows" in s1
    assert "files: crawl_01062026.jsonl crawl_10072026.jsonl" in s1
    warn = "WARNING: crawl_10072026.jsonl holds rows from sessions 1, 2"
    for part in (s1, s2):  # spanning file: no command, warning in place
        assert "dedupe: none — crawl_10072026.jsonl spans sessions" in part
        assert warn in part
        assert "./scrapai dedupe" not in part
    assert "keep robots: robots_02062026.txt" in s1
    assert "keep llms: llms_30052026.txt" in s1
    assert "2026-07-12 .. 2026-07-15, 3 rows" in s2
    assert "files: crawl_10072026.jsonl crawl_15072026.jsonl" in s2
    assert "keep robots: robots_15072026.txt" in s2
    assert "llms: none from this session; nearest: llms_30052026.txt" in s2
    assert "can go: robots_01062026.txt robots_20082026.txt" in out
    assert "WARNING: crawl_10072026.jsonl holds rows from sessions 1, 2" in out
    assert "2025" not in out  # superseded file ignored
    assert _state(crawls) == before  # read-only: names, sizes, mtimes


def test_gap_override_merges_sessions(tmp_path):
    _fixture(tmp_path)
    out = _run(tmp_path, "--gap-days", "40")
    assert "6 rows, 1 session(s), gap 40 days" in out
    assert "2026-06-01 .. 2026-07-15, 6 rows" in out
    assert "keep robots: robots_15072026.txt" in out
    assert "WARNING" not in out
    assert (
        "./scrapai dedupe --project group/batch_1 --only site01 --latest-only"
        " --file crawl_01062026.jsonl --file crawl_10072026.jsonl"
        " --file crawl_15072026.jsonl" in out
    )


def test_gap_boundary_splits_at_n_plus_one(tmp_path):
    _fixture(tmp_path)  # 2026-06-02 -> 2026-07-12 is 40 days
    assert "2 session(s), gap 39 days" in _run(tmp_path, "--gap-days", "39")


def test_negative_gap_rejected(tmp_path):
    _fixture(tmp_path)
    env = dict(os.environ, DATA_DIR=str(tmp_path))
    cmd = [sys.executable, str(TOOL), "group/batch_1", "site01", "--gap-days", "-1"]
    res = subprocess.run(cmd, env=env, capture_output=True, text=True)
    assert res.returncode != 0 and "--gap-days" in res.stderr


def test_undated_rows_warned(tmp_path):
    crawls = _fixture(tmp_path)
    _write_rows(crawls / "crawl_extra.jsonl", [{"url": "https://site01.example/b"}] * 2)
    out = _run(tmp_path)
    assert "WARNING: crawl_extra.jsonl: 2 undated rows: decide by hand" in out
    assert "6 rows, 2 session(s)" in out


def test_no_rows(tmp_path):
    crawls = tmp_path / "group" / "batch_1" / "site01" / "crawls"
    crawls.mkdir(parents=True)
    (crawls / "crawl_01062026.jsonl").write_text("")
    assert "no rows in 1 crawl file(s)" in _run(tmp_path)


def _two_days(tmp_path, d1, d2, snap):
    crawls = tmp_path / "group" / "batch_1" / "site01" / "crawls"
    crawls.mkdir(parents=True)
    for d in (d1, d2):
        day, month = d.split("-")[2], d.split("-")[1]
        _write_rows(
            crawls / f"crawl_{day}{month}2026.jsonl",
            [{"url": "https://site01.example/a", "scraped_at": f"{d}T10:00:00"}],
        )
    (crawls / snap).write_text("User-agent: *\n")


def test_snapshot_day_after_last_day_is_own(tmp_path):
    _two_days(tmp_path, "2026-06-01", "2026-06-03", "robots_02062026.txt")
    for gap in ("0", "1"):
        out = _run(tmp_path, "--gap-days", gap)
        s1, s2 = out.split("session 1:")[1].split("session 2:")
        assert "keep robots: robots_02062026.txt" in s1
        assert "robots: none from this session; nearest: robots_02062026.txt" in s2


def test_day_after_is_next_sessions_first_day(tmp_path):
    _two_days(tmp_path, "2026-06-01", "2026-06-02", "robots_02062026.txt")
    s1, s2 = (
        _run(tmp_path, "--gap-days", "0").split("session 1:")[1].split("session 2:")
    )
    assert "robots: none from this session; nearest: robots_02062026.txt" in s1
    assert "keep robots: robots_02062026.txt" in s2


def test_extreme_dates_do_not_overflow(tmp_path):
    crawls = _fixture(tmp_path)
    assert "1 session(s), gap 1000000 days" in _run(tmp_path, "--gap-days", "1000000")
    _write_rows(
        crawls / "crawl_early.jsonl",
        [{"url": "https://site01.example/c", "scraped_at": "0001-01-01T00:00:00"}],
    )
    out = _run(tmp_path)
    assert "session 1: 0001-01-01 .. 0001-01-01, 1 rows" in out
    assert "3 session(s)" in out
