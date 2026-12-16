#!/usr/bin/env python3
"""Deduplicate crawl output for every spider in a project.

Duplicate rows pile up when a crawl is re-run with `--reset-deltafetch` (the
date-named `crawl_DDMMYYYY.jsonl` is opened in *append* mode, so each re-run
appends another full copy) or across multiple full runs / overlapping files.

This consolidates each spider's `crawls/*.jsonl` into ONE file. Every source
file is first renamed aside as `*.superseded-<UTC stamp>` (a rename, not a full
copy), then the deduped result is written fresh to the newest file's name. No
`*.bak` copy is made. An existing backup is never overwritten (a counter suffix is
added on a name collision), and nothing is auto-deleted.

Two dedupe modes:
  default        — key = URL + content-fingerprint. Collapses identical
                   re-scrapes (re-run artifacts) but KEEPS genuinely-changed
                   versions of a page (so re-fetching for changed content via
                   --reset-deltafetch stays safe / lossless).
  --latest-only  — key = URL (PDF rows: URL + found_on). Keeps the newest row per
                   key by scraped_at (else extracted_at, else read order), dropping
                   older versions. An HTML row with empty content or a challenge
                   title never replaces a non-empty one; such kept-older rows and
                   "doubtful" ones (newest content < half the longest version) are
                   listed in data/<project>/_audit/dedupe/<UTC stamp>.tsv.

Records with no URL (or malformed lines) are always kept verbatim under a
per-line key, so they're never treated as duplicates of each other.

Usage:
  ./scrapai dedupe --project myproject                 # url+content dedupe
  ./scrapai dedupe --project myproject --latest-only   # keep newest row per URL
  ./scrapai dedupe --project myproject --only site15_gov   # one spider only
  ./scrapai dedupe --project myproject --only site15_gov --file a.jsonl --file b.jsonl
      # only the named files: never reads/renames the others; 2+ named files are always
      # merged into the newest one, even with no dupes; a spider missing any is skipped

Writes immediately (no dry-run) — but it's reversible:
  - all source files are preserved as *.superseded-<UTC stamp> (renamed aside, not
    deleted) before the consolidated file is written fresh, so the originals survive
  - an existing backup is never overwritten; nothing is auto-deleted
  - idempotent: a spider that's already a single clean file is skipped
  - *.superseded* files are ignored (they don't match *.jsonl)
"""

import argparse
import csv
import glob
import json
import os
from datetime import datetime, timezone

from core.quality._env import DATA_DIR
from core.quality.corpus import CHALLENGE_TITLES, is_pdf_row, pdf_found_on
from core.quality.corpus import fingerprint as _fingerprint


def spider_dirs(project, only):
    root = os.path.join(DATA_DIR, project)
    for d in sorted(glob.glob(os.path.join(root, "*"))):
        if not os.path.isdir(d):
            continue
        name = os.path.basename(d)
        if only and name not in only:
            continue
        yield name, d


def crawl_files(spider_dir):
    """crawls/*.jsonl, oldest->newest by mtime (so last-wins = most recent)."""
    fs = glob.glob(os.path.join(spider_dir, "crawls", "*.jsonl"))
    return sorted(fs, key=os.path.getmtime)


# The content fingerprint (and its VOLATILE exclusion set) comes from
# core.quality.corpus — the ONE definition shared with the audit, so the report's
# "true dupes" always equals what this collapses.


def _lines(path):
    """Yield (byte_offset, text) for each non-blank line of `path`. Read in binary so the
    offset can be seeked back to at write time; decoded exactly as before (utf-8,
    errors=replace, trailing newline stripped)."""
    off = 0
    with open(path, "rb") as fh:
        for raw in fh:
            start, off = off, off + len(raw)
            s = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if s.strip():
                yield start, s


_NONE = float("-inf")  # a missing timestamp sorts below every real one


def _ts(s):
    """Epoch seconds of an ISO timestamp ('T' or space); naive = UTC; -inf if absent."""
    if not isinstance(s, str) or not s.strip():
        return _NONE
    try:
        dt = datetime.fromisoformat(s.strip())
    except ValueError:
        return _NONE
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


# A latest-only candidate: small derived values only, never the row text.
# (strong, scraped_at, extracted_at, file index, byte offset, content len)
# c[:5] is its sort key (max wins): a non-weak row beats a weak one, a row with
# scraped_at beats one without, extracted_at orders only rows lacking scraped_at, and
# read order (file index, offset) breaks ties. c[1:5] alone ranks by age. Never depends on the other row.
def _candidate(rec, fi, off, html):
    content = rec.get("content")
    clen = len(content.strip()) if isinstance(content, str) else 0
    title = rec.get("title")
    challenge = isinstance(title, str) and title.strip().casefold() in CHALLENGE_TITLES
    weak = html and (clen == 0 or challenge)
    sa, ea = _ts(rec.get("scraped_at")), _ts(rec.get("extracted_at"))
    return (not weak, sa, ea, fi, off, clen)


def _shown(files, c):
    """The timestamp text of candidate `c`'s row, re-read from disk (flags only)."""
    with open(files[c[3]], "rb") as fh:
        fh.seek(c[4])
        rec = json.loads(fh.readline())
    return rec.get("scraped_at") or rec.get("extracted_at") or ""


def dedupe(files, latest_only=False):
    """Return (total_rows, {key: (file_index, byte_offset)}, flags); one row kept per key.

    Only each kept row's LOCATION is held in memory, never its text, so memory scales
    with the row count (~100 bytes a row) rather than the crawl's size on disk: a
    multi-GB crawl file no longer has to fit in RAM. `write_rows` copies the kept lines
    from disk afterwards.

    latest_only=False (default): key = (url, fingerprint) — collapses identical
      re-scrapes but keeps genuinely-changed versions of a URL.
    latest_only=True: key = url (PDF rows: url + found_on) — newest row per key, drops
      older versions; an empty/challenge HTML row never replaces a non-empty one.
      flags lists (url, reason, kept_ts, other_ts, kept_len, other_len) for HTML keys
      where a newer weak row was passed over (kept_older_newer_weak) or the kept
      row's content is under half the longest version's (doubtful).
    No-URL / unparseable rows are always kept (unique per-line key).
    """
    uniq = {}  # key -> (file index, byte offset); dict preserves first-seen order
    n = 0  # row counter: the returned total AND the unique-key suffix
    for fi, f in enumerate(files):
        for off, s in _lines(f):
            n += 1
            loc = (fi, off)
            try:
                rec = json.loads(s)
            except json.JSONDecodeError:
                uniq[f"__bad__{n}"] = loc  # keep malformed verbatim
                continue
            if not isinstance(rec, dict):
                uniq[f"__bad__{n}"] = loc  # a JSON list/scalar: kept verbatim too
                continue
            url = rec.get("url")
            if not url:
                uniq[f"__noURL__{n}"] = loc
            elif latest_only:
                pdf = is_pdf_row(rec)
                c = _candidate(rec, fi, off, not pdf)
                if pdf:
                    fo = pdf_found_on(rec)
                    if isinstance(fo, (list, dict)):
                        fo = json.dumps(fo, sort_keys=True)
                    key = ("pdf", url, fo)
                else:
                    key = url
                st = uniq.get(key)
                if st is None:  # [best, newest weak, longest non-weak]
                    st = uniq[key] = [c, None, None]
                elif c[:5] > st[0][:5]:
                    st[0] = c
                if not c[0]:
                    if st[1] is None or c[1:5] > st[1][1:5]:
                        st[1] = c
                elif not pdf and (st[2] is None or c[5] > st[2][5]):
                    st[2] = c
            else:
                uniq[(url, _fingerprint(rec))] = loc  # keep distinct versions
    flags = []
    if latest_only:
        for key, st in uniq.items():
            if not isinstance(st, list):
                continue
            best, weak, longest = st
            uniq[key] = (best[3], best[4])
            if not best[0] or not isinstance(key, str):
                continue
            if weak is not None and weak[1:5] > best[1:5]:
                flags.append((key, "kept_older_newer_weak", best, weak))
            if longest[5] > 0 and best[5] < 0.5 * longest[5]:
                flags.append((key, "doubtful", best, longest))
        flags = [
            (u, why, _shown(files, a), _shown(files, b), a[5], b[5])
            for u, why, a, b in flags
        ]
    return n, uniq, flags


def _free_name(path, ext=""):
    """`path`, or `path-2`, `path-3`… — the first name that doesn't exist yet. With
    `ext` (a suffix of `path`), the counter goes before it: `x-2.tsv`."""
    base = path[: len(path) - len(ext)]
    cand, i = path, 2
    while os.path.exists(cand):
        cand, i = f"{base}-{i}{ext}", i + 1
    return cand


def write_rows(out_path, sources, locations):
    """Write the line at each (file_index, byte_offset) of `sources`, in order, to
    `out_path` — the same text `dedupe` parsed, one row per line."""
    handles = [open(src, "rb") for src in sources]
    try:
        with open(out_path, "w", encoding="utf-8") as out:
            for fi, off in locations:
                fh = handles[fi]
                fh.seek(off)
                raw = fh.readline()
                out.write(raw.decode("utf-8", errors="replace").rstrip("\r\n") + "\n")
    finally:
        for fh in handles:
            fh.close()


TSV_HEADER = ("spider", "url", "reason", "kept_ts", "other_ts", "kept_len", "other_len")


def _append_tsv(path, rows, mode="a"):
    with open(path, mode, encoding="utf-8", newline="") as fh:
        csv.writer(fh, delimiter="\t", lineterminator="\n").writerows(rows)


def run(project, opts):
    """Consolidate & dedupe each spider's crawl output for `project`. Performs the
    `.superseded-<UTC stamp>` renames + consolidated writes, prints progress, and RETURNS
    a structured summary: {mode, fixed, total_dupes, report, spiders: [{spider, files,
    rows, unique, dupes, dup_pct, written, kept_older, doubtful}, ...]}. `report` is the
    latest-only review TSV path (or None). `opts` supplies `.only` (iterable of spider
    names or None), `.latest_only` (bool) and `.files` (crawl file basenames or None:
    only those files are read and consolidated, always into one file)."""
    only = set(opts.only) if getattr(opts, "only", None) else None
    names = set(opts.files) if getattr(opts, "files", None) else None
    latest_only = getattr(opts, "latest_only", False)

    mode = (
        "latest-only (newest row per URL)"
        if latest_only
        else "url+content (keep changed versions, collapse identical re-scrapes)"
    )
    print(f"dedupe mode: {mode}\n")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    results, report, n_review = [], None, 0
    fixed = total_dupes = 0
    for name, d in spider_dirs(project, only):
        files = crawl_files(d)
        if names:
            files = [f for f in files if os.path.basename(f) in names]
            missing = names - {os.path.basename(f) for f in files}
            if files and missing:
                print(f"\n{name}: skipped, missing {', '.join(sorted(missing))}")
                continue
            if not files and only:
                print(f"\n{name}: none of the named files")
        if not files:
            continue
        total, uniq, flags = dedupe(files, latest_only=latest_only)
        unique = len(uniq)
        dupes = total - unique
        if dupes <= 0 and not (names and len(files) > 1):
            continue
        fixed += 1
        total_dupes += dupes
        newest = files[-1]
        print(
            f"\n{name}: {total} rows -> {unique} unique "
            f"({dupes} dupes, {100 * dupes / max(total, 1):.0f}%) across {len(files)} file(s)"
        )
        print(f"  write  -> {os.path.basename(newest)}  ({unique} rows, consolidated)")
        # Rename every source file aside under a name not yet taken (an older backup
        # is never overwritten), then write the consolidated result fresh to the
        # newest file's (now-freed) name.
        asides = []
        for o in files:
            a = _free_name(f"{o}.superseded-{stamp}")
            print(f"  aside  -> {os.path.basename(a)}")
            os.rename(o, a)
            asides.append(a)
        # the rows are read back from the renamed originals, so nothing is held in memory
        write_rows(newest, asides, uniq.values())
        print("  done (originals kept as *.superseded-*)")
        counts = {}
        for reason, label in (
            ("kept_older_newer_weak", "kept older (newer empty/challenge)"),
            ("doubtful", "doubtful (newer < 50% of older)"),
        ):
            urls = [f[0] for f in flags if f[1] == reason]
            counts[reason] = len(urls)
            if urls:
                print(f"  {label}: {len(urls)}")
                for u in urls[:5]:
                    print(f"    {u}")
        if flags:  # appended now, so a later spider's crash can't lose the list
            if report is None:
                rdir = os.path.join(DATA_DIR, project, "_audit", "dedupe")
                os.makedirs(rdir, exist_ok=True)
                report = _free_name(os.path.join(rdir, f"{stamp}.tsv"), ".tsv")
                _append_tsv(report, [TSV_HEADER], "x")
            _append_tsv(report, [(name,) + f for f in flags])
            n_review += len(flags)
        results.append(
            {
                "spider": name,
                "files": len(files),
                "rows": total,
                "unique": unique,
                "dupes": dupes,
                "dup_pct": round(100 * dupes / max(total, 1)),
                "written": os.path.basename(newest),
                "kept_older": counts["kept_older_newer_weak"],
                "doubtful": counts["doubtful"],
            }
        )

    if report:
        print(f"\nreview list ({n_review} rows) -> {report}")

    print()
    if fixed == 0:
        print(f"No duplicate rows in any '{project}' spider. Nothing to do.")
    else:
        print(f"Fixed {fixed} spider(s), removed {total_dupes} duplicate rows.")
    return {
        "mode": mode,
        "fixed": fixed,
        "total_dupes": total_dupes,
        "report": report,
        "spiders": results,
    }


def main():
    ap = argparse.ArgumentParser(
        description="Consolidate & dedupe each spider's crawl output in a project."
    )
    ap.add_argument("--project", required=True)
    ap.add_argument("--only", nargs="+", help="restrict to these spider names")
    ap.add_argument(
        "--file",
        dest="files",
        nargs="+",
        help="only these crawl files (basenames); always consolidated into one",
    )
    ap.add_argument(
        "--latest-only",
        action="store_true",
        help="keep only the newest row per URL (PDF rows: per URL + found_on); "
        "default keeps distinct-content versions and collapses "
        "only identical re-scrapes",
    )
    args = ap.parse_args()
    run(args.project, args)


if __name__ == "__main__":
    main()
