#!/usr/bin/env python3
"""Group a spider's crawl files into crawl sessions (read-only).

Usage:
    .venv/bin/python .claude/tools/crawl_sessions.py <project> <spider> [--gap-days N]

Reads every <DATA_DIR>/<project>/<spider>/crawls/crawl_*.jsonl (not
*.superseded*) line by line and dates each row by `scraped_at`, else
`extracted_at`, else the date in the file name (crawl_DDMMYYYY.jsonl).
A session is a run of crawl days with no two consecutive days more than
N days apart (default 30). For each session it prints the first and last
day, the row count, the crawl files whose rows fall in it, the
`./scrapai dedupe ... --latest-only --file ...` command for those files and
the robots/llms snapshot to keep: the one dated closest to the session's last
day, preferring one dated within the session's window (first day - N .. last
day + 1, never overlapping a neighbour). Every other snapshot is listed as
"can go". A crawl file whose rows fall in more than one session is flagged
next to each session it touches, and those sessions get no dedupe command: it
cannot be split by name. Rows with no usable date are counted and flagged per
file. A session with no snapshot in its window says so and names the nearest
one.
Nothing is written, renamed or deleted.
"""

import argparse
import glob
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.config import DATA_DIR  # noqa: E402

SNAP_RE = re.compile(r"^(robots|llms)_(\d{8})[^/]*\.txt$")


def name_date(name):
    m = re.search(r"_(\d{8})", name)
    try:
        return datetime.strptime(m.group(1), "%d%m%Y").date() if m else None
    except ValueError:
        return None


def row_date(row, fallback):
    for key in ("scraped_at", "extracted_at"):
        v = row.get(key)
        if isinstance(v, str):
            try:
                return date.fromisoformat(v[:10])
            except ValueError:
                pass
    return fallback


def day_counts(path):
    """(Counter of crawl day -> rows, undated rows), streamed line by line."""
    fallback, days, undated = name_date(os.path.basename(path)), Counter(), 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                row = {}
            d = row_date(row if isinstance(row, dict) else {}, fallback)
            if d:
                days[d] += 1
            else:
                undated += 1
    return days, undated


def pick_snapshot(snaps, lo, hi, last):
    """(name, in_window): latest in [lo, last], else in (last, hi], else nearest."""
    if not snaps:
        return None, False
    before = [s for s in snaps if lo <= s[0] <= last]
    if before:
        return max(before)[1], True
    after = [s for s in snaps if last < s[0] <= hi]
    if after:
        return min(after)[1], True
    near = min(snaps, key=lambda s: (abs((s[0] - last).days), s[0] > last, s[1]))
    return near[1], False


def shift(d, days):
    """d + days, clamped to date.min .. date.max."""
    o = d.toordinal() + days
    return date.fromordinal(min(max(o, 1), date.max.toordinal()))


def span_warning(name, sessions):
    ids = ", ".join(str(i + 1) for i in sorted(sessions))
    return f"WARNING: {name} holds rows from sessions {ids}; it cannot be split by name, decide by hand"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("project")
    ap.add_argument("spider")
    ap.add_argument(
        "--gap-days",
        type=int,
        default=30,
        help="max days between crawl days of one session",
    )
    a = ap.parse_args()
    if a.gap_days < 0:
        ap.error("--gap-days must be 0 or more")
    project = a.project.strip("/")
    crawls = os.path.join(os.path.abspath(DATA_DIR), project, a.spider, "crawls")
    files = sorted(glob.glob(os.path.join(crawls, "crawl_*.jsonl")))
    if not files:
        sys.exit(f"no crawl_*.jsonl in {crawls}")

    per_file, undated = {}, {}
    for f in files:
        per_file[os.path.basename(f)], undated[os.path.basename(f)] = day_counts(f)
    for name, n in undated.items():
        if n:
            print(f"WARNING: {name}: {n} undated rows: decide by hand")
    total = Counter()
    for days in per_file.values():
        total.update(days)
    if not total:
        print(f"no rows in {len(files)} crawl file(s) in {crawls}")
        return

    sessions = []  # [first, last, [days]]
    for d in sorted(total):
        if sessions and (d - sessions[-1][1]).days <= a.gap_days:
            sessions[-1][1] = d
            sessions[-1][2].append(d)
        else:
            sessions.append([d, d, [d]])
    sess_of = {d: i for i, s in enumerate(sessions) for d in s[2]}
    file_sessions = defaultdict(set)
    for name, days in per_file.items():
        for d in days:
            file_sessions[name].add(sess_of[d])

    snaps = defaultdict(list)
    for p in sorted(os.listdir(crawls)):
        m = SNAP_RE.match(p)
        d = name_date(p) if m else None
        if d:
            snaps[m.group(1)].append((d, p))

    keep = set()
    print(
        f"{crawls}: {sum(total.values())} rows, {len(sessions)} session(s), gap {a.gap_days} days"
    )
    prev_hi = date.min
    for i, (first, last, days) in enumerate(sessions):
        # Window: first - N .. last + 1, never overlapping a neighbour's window.
        lo = max(shift(first, -a.gap_days), shift(prev_hi, 1))
        nxt = sessions[i + 1][0] if i + 1 < len(sessions) else date.max
        hi = prev_hi = min(shift(last, 1), shift(nxt, -1))
        names = sorted(
            (n for n, s in file_sessions.items() if i in s),
            key=lambda n: (name_date(n) or date.min, n),
        )
        rows = sum(total[d] for d in days)
        print(
            f"\nsession {i + 1}: {first} .. {last}, {rows} rows, {len(days)} crawl day(s)"
        )
        print("  files: " + " ".join(names))
        spans = [n for n in names if len(file_sessions[n]) > 1]
        for n in spans:
            print("  " + span_warning(n, file_sessions[n]))
        if spans:
            print(f"  dedupe: none — {spans[0]} spans sessions, see WARNING")
        else:
            args = " ".join(f"--file {n}" for n in names)
            print(
                f"  dedupe: ./scrapai dedupe --project {project} --only {a.spider} --latest-only {args}"
            )
        for kind in ("robots", "llms"):
            k, own = pick_snapshot(snaps[kind], lo, hi, last)
            keep.add(k)
            if k and not own:
                print(f"  {kind}: none from this session; nearest: {k}")
            else:
                print(f"  keep {kind}: {k or '(none)'}")

    gone = [p for kind in ("robots", "llms") for _, p in snaps[kind] if p not in keep]
    print("\ncan go: " + (" ".join(gone) if gone else "(none)"))
    empty = [n for n, days in per_file.items() if not days]
    if empty:
        print("no dated rows in: " + " ".join(empty))
    for name, s in sorted(file_sessions.items()):
        if len(s) > 1:
            print(span_warning(name, s))


if __name__ == "__main__":
    main()
