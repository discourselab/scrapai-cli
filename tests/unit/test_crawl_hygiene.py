"""Same-day reset re-runs supersede TODAY's crawl file only (docs/requests/18).

A same-day --reset-deltafetch is a repair: today's file would otherwise receive
an appended duplicate copy. Older days' files are the version history (and may
hold the only copy of since-removed pages) — they must never be touched.
"""

import sys
from datetime import datetime

import pytest

from cli.crawl import _supersede_todays_crawl_file

pytestmark = pytest.mark.unit


def test_only_todays_file_superseded(tmp_path):
    today = datetime.now().strftime("%d%m%Y")
    (tmp_path / f"crawl_{today}.jsonl").write_text("{}\n")
    (tmp_path / "crawl_01011999.jsonl").write_text("{}\n")  # history
    (tmp_path / "robots_01011999.txt").write_text("x")  # witness file

    got = _supersede_todays_crawl_file(tmp_path)

    assert got is not None and got.name.startswith(f"crawl_{today}.jsonl.superseded-")
    assert got.exists()
    assert not (tmp_path / f"crawl_{today}.jsonl").exists()
    assert (tmp_path / "crawl_01011999.jsonl").exists()  # untouched
    assert (tmp_path / "robots_01011999.txt").exists()


def test_no_todays_file_is_noop(tmp_path):
    (tmp_path / "crawl_01011999.jsonl").write_text("{}\n")
    assert _supersede_todays_crawl_file(tmp_path) is None
    assert (tmp_path / "crawl_01011999.jsonl").exists()


def test_missing_dir_is_noop(tmp_path):
    assert _supersede_todays_crawl_file(tmp_path / "nope") is None


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 1, 2, 3, 4, 5, tzinfo=tz)


def test_second_same_day_reset_keeps_both_backups(tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules["cli.crawl"], "datetime", _FrozenDatetime)
    today = tmp_path / "crawl_02012026.jsonl"
    today.write_text("first\n")
    first = _supersede_todays_crawl_file(tmp_path)
    today.write_text("second\n")
    second = _supersede_todays_crawl_file(tmp_path)

    assert first.name == "crawl_02012026.jsonl.superseded-20260102T030405"
    # same second -> counter, never an overwrite
    assert second.name == "crawl_02012026.jsonl.superseded-20260102T030405-2"
    assert first.read_text() == "first\n"
    assert second.read_text() == "second\n"
    assert not today.exists()


def test_existing_target_gets_next_counter(tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules["cli.crawl"], "datetime", _FrozenDatetime)
    taken = tmp_path / "crawl_02012026.jsonl.superseded-20260102T030405"
    taken.write_text("other\n")
    (tmp_path / "crawl_02012026.jsonl").write_text("today\n")

    got = _supersede_todays_crawl_file(tmp_path)

    assert got.name == taken.name + "-2"
    assert got.read_text() == "today\n"
    assert taken.read_text() == "other\n"


def test_unlink_failure_removes_backup_link(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(sys.modules["cli.crawl"], "datetime", _FrozenDatetime)
    src = tmp_path / "crawl_02012026.jsonl"
    src.write_text("today\n")
    real_unlink = Path.unlink

    def unlink(self, *a, **k):
        if self == src:
            raise PermissionError("denied")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(PermissionError):
        _supersede_todays_crawl_file(tmp_path)

    assert src.read_text() == "today\n"
    assert list(tmp_path.iterdir()) == [src]


def _reset_run(tmp_path, monkeypatch, limit):
    """Run _run_spider with --reset-deltafetch against a tmp DATA_DIR and a
    stubbed DB + subprocess; return the three production paths."""
    from unittest.mock import MagicMock, Mock, patch

    mod = sys.modules["cli.crawl"]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mod, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: Mock(returncode=1))
    base = tmp_path / "data" / "proj" / "example_org"
    crawl = base / "crawls" / f"crawl_{datetime.now().strftime('%d%m%Y')}.jsonl"
    crawl.parent.mkdir(parents=True)
    crawl.write_text("{}\n")
    ckpt = base / "checkpoint" / "requests.seen"  # the run recreates the dir
    ckpt.parent.mkdir()
    ckpt.write_text("x")
    db_file = tmp_path / ".scrapy" / "deltafetch" / "proj" / "example_org.db"
    db_file.parent.mkdir(parents=True)
    db_file.write_text("x")
    with patch("core.db.get_db") as get_db:
        db = Mock()
        db.query.return_value.filter.return_value.first.return_value = Mock(
            settings=[], rules=[]
        )
        cm = MagicMock()
        cm.__enter__.return_value = db
        get_db.return_value = cm
        mod._run_spider(
            "proj", "example_org", limit=limit, reset_deltafetch=True, detached=True
        )
    return crawl, db_file, ckpt


def test_limit_reset_leaves_production_state(tmp_path, monkeypatch):
    crawl, db_file, ckpt = _reset_run(tmp_path, monkeypatch, limit=5)
    assert crawl.exists() and db_file.exists() and ckpt.exists()


def test_production_reset_clears_production_state(tmp_path, monkeypatch):
    crawl, db_file, ckpt = _reset_run(tmp_path, monkeypatch, limit=None)
    assert not crawl.exists() and not db_file.exists() and not ckpt.exists()
