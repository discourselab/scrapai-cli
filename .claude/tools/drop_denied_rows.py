#!/usr/bin/env python3
"""Drop crawl rows that a spider's (new) deny rules exclude, without a re-crawl.

Usage:
    .venv/bin/python .claude/tools/drop_denied_rows.py <project> <spider>           # dry run
    .venv/bin/python .claude/tools/drop_denied_rows.py <project> <spider> --apply   # rewrite

Reads the deny patterns from <DATA_DIR>/<project>/<spider>/analysis/final_spider.json
(`sections[].deny` and `rules[].deny`) and matches them the way the framework
does: Python `re.search` on the absolute URL.
  - USE_SITEMAP spider: every deny pattern of every section/rule applies to
    every URL (spiders/sitemap_spider.py sitemap_filter).
  - Rule-based spider: a URL is denied only when no section/rule would take it
    (a rule takes it when one of its match/allow patterns matches, or it has
    none, and none of its own deny patterns matches).
Some routes fetch pages outside the rules, so a deny does not stop them: start
URLs, GENERATED_URLS, PAGINATED_LISTINGS (paginator links go straight to
parse_article) and custom callbacks whose `iterate.follow` yields requests (an
RSS feed callback, for example). Which URLs those routes yield is not known
offline. So a start URL is never dropped, and on a rule-based spider that has
any of the other routes no denied row is dropped: such rows are listed as
"kept" with the route named, and need a reset crawl or a forget plus top-up.
Page rows are judged by `url`. A PDF row (metadata_json.content_type == "pdf")
is dropped only when every page that links that PDF (its `found_on`, across all
rows of that PDF URL in the crawl files) is denied. Other rows are kept as is.

Default is a dry run: counts by pattern and sample URLs, nothing changes.
--apply refuses while a pueue task labelled scrapai:<project>:<spider> is queued
or running; for each crawl_*.jsonl that changes it moves the original aside with
`mv -n` to <file>.superseded-<UTC timestamp> (never overwrites, never deletes),
writes the kept lines verbatim under the original name and checks that
rows = old - removed. Run dedupe/audit afterwards as usual.
"""

import argparse
import glob
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.config import DATA_DIR  # noqa: E402


def compile_list(pats, where):
    out = []
    for p in pats or []:
        try:
            out.append((p, re.compile(p)))
        except re.error as e:
            print(f"warning: skipping invalid pattern in {where}: {p!r} ({e})")
    return out


def load_rules(cfg):
    """[(allow_list, deny_list)] from sections and rules."""
    rules = []
    for i, s in enumerate(cfg.get("sections") or []):
        rules.append(
            (
                compile_list(s.get("match"), f"sections[{i}].match"),
                compile_list(s.get("deny"), f"sections[{i}].deny"),
            )
        )
    for i, r in enumerate(cfg.get("rules") or []):
        rules.append(
            (
                compile_list(r.get("allow"), f"rules[{i}].allow"),
                compile_list(r.get("deny"), f"rules[{i}].deny"),
            )
        )
    return rules


def make_matcher(cfg):
    rules = load_rules(cfg)
    sitemap = bool((cfg.get("settings") or {}).get("USE_SITEMAP"))
    all_deny = [d for _, ds in rules for d in ds]

    def denied_by(url):
        """Return the pattern that denies url, or None if it is kept."""
        if sitemap:
            for p, rx in all_deny:
                if rx.search(url):
                    return p
            return None
        hit = None
        for allows, denies in rules:
            if allows and not any(rx.search(url) for _, rx in allows):
                continue
            d = next((p for p, rx in denies if rx.search(url)), None)
            if d is None:
                return None  # some rule takes it
            hit = hit or d
        return hit  # None here = no rule matches at all; such rows are left alone

    return denied_by, sitemap, len(all_deny)


def bypass_routes(cfg, sitemap):
    """Routes that fetch pages without the rules' deny check (rule-based only)."""
    if sitemap:
        return []
    st = cfg.get("settings") or {}
    routes = []
    if st.get("PAGINATED_LISTINGS"):
        routes.append("PAGINATED_LISTINGS")
    if st.get("GENERATED_URLS"):
        routes.append("GENERATED_URLS")
    cbs = cfg.get("callbacks") or {}
    if isinstance(cbs, dict):
        for name, cb in cbs.items():
            it = (cb or {}).get("iterate") if isinstance(cb, dict) else None
            if isinstance(it, dict) and it.get("follow"):
                routes.append(f"callback {name} (iterate.follow)")
    return routes


def meta(row):
    m = row.get("metadata_json") or {}
    if isinstance(m, str):
        try:
            m = json.loads(m)
        except ValueError:
            m = {}
    return m if isinstance(m, dict) else {}


def is_pdf(row):
    return meta(row).get("content_type") == "pdf"


def found_on(row):
    return meta(row).get("found_on") or row.get("found_on")


def active_task(project, spider):
    label = f"scrapai:{project}:{spider}"
    try:
        out = subprocess.run(
            ["pueue", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        ).stdout
    except Exception as e:
        sys.exit(f"cannot read pueue status ({e}); refusing to apply")
    for tid, t in json.loads(out).get("tasks", {}).items():
        st = t.get("status")
        name = st if isinstance(st, str) else next(iter(st), "")
        if t.get("label") == label and name in (
            "Queued",
            "Running",
            "Paused",
            "Locked",
        ):
            return f"task {tid} ({name})"
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("project")
    ap.add_argument("spider")
    ap.add_argument("--apply", action="store_true", help="rewrite the crawl files")
    a = ap.parse_args()
    project = a.project.strip("/")
    base = os.path.join(os.path.abspath(DATA_DIR), project, a.spider)
    cfg_path = os.path.join(base, "analysis", "final_spider.json")
    if not os.path.isfile(cfg_path):
        sys.exit(f"no {cfg_path}")
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    denied_by, sitemap, ndeny = make_matcher(cfg)
    starts = {u.strip() for u in (cfg.get("start_urls") or []) if isinstance(u, str)}
    routes = bypass_routes(cfg, sitemap)
    files = sorted(glob.glob(os.path.join(base, "crawls", "crawl_*.jsonl")))
    if not files:
        sys.exit(f"no crawl_*.jsonl in {base}/crawls")
    print(
        f"config: {cfg_path} ({'sitemap' if sitemap else 'rule-based'} spider, {ndeny} deny patterns)"
    )
    if routes:
        print(
            "routes outside the rules: "
            + ", ".join(routes)
            + " -> denied rows are kept and listed, not dropped"
        )

    # Pass 1: parse every file; collect, per PDF URL, the pages that link it.
    parsed = {}
    pdf_pages = defaultdict(set)
    for f in files:
        lines = open(f, encoding="utf-8").read().splitlines(keepends=True)
        rows = []
        for ln in lines:
            try:
                r = json.loads(ln) if ln.strip() else None
            except ValueError:
                r = None
            rows.append(r)
            if isinstance(r, dict) and is_pdf(r) and found_on(r):
                pdf_pages[r.get("url")].add(found_on(r))
        parsed[f] = (lines, rows)

    def page_denied(url):
        if url.strip() in starts:
            return None
        return denied_by(url)

    def pdf_drop(url):
        pages = pdf_pages.get(url)
        if not pages:
            return None
        hits = [page_denied(p) for p in pages]
        return hits[0] if all(hits) else None

    kept_by_route = Counter()
    kept_samples = defaultdict(list)

    by_pat = Counter()
    samples = defaultdict(list)
    plan = {}
    for f, (lines, rows) in parsed.items():
        keep, removed = [], 0
        for ln, r in zip(lines, rows):
            pat = None
            if isinstance(r, dict) and r.get("url"):
                if is_pdf(r):
                    pat = pdf_drop(r["url"])
                    kind = "pdf"
                else:
                    pat = page_denied(r["url"])
                    kind = "page"
            if pat and routes:
                kept_by_route[(kind, pat)] += 1
                if len(kept_samples[(kind, pat)]) < 3:
                    kept_samples[(kind, pat)].append(r["url"])
                pat = None
            if pat:
                removed += 1
                by_pat[(kind, pat)] += 1
                if len(samples[(kind, pat)]) < 5:
                    samples[(kind, pat)].append(
                        r["url"]
                        if kind == "page"
                        else f"{r['url']}  (found_on {found_on(r)})"
                    )
            else:
                keep.append(ln)
        n_old = sum(1 for ln in lines if ln.strip())
        plan[f] = (keep, n_old, removed)
        print(
            f"{os.path.relpath(f, ROOT)}: {n_old} rows, {removed} to remove, {n_old - removed} kept"
        )

    for (kind, pat), n in by_pat.most_common():
        print(f"  {n:5d} {kind} rows  {pat}")
        for s in samples[(kind, pat)]:
            print(f"          {s}")
    for (kind, pat), n in kept_by_route.most_common():
        print(f"  kept {n:5d} {kind} rows  {pat}  (may come through a route outside the rules)")
        for s_ in kept_samples[(kind, pat)]:
            print(f"          {s_}")
    if not by_pat:
        print("nothing to drop; no change")
        return

    if not a.apply:
        print("dry run: nothing changed (use --apply to rewrite)")
        return

    busy = active_task(project, a.spider)
    if busy:
        sys.exit(f"refusing: crawl of {a.spider} is queued or running ({busy})")
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for f, (keep, n_old, removed) in plan.items():
        if not removed:
            continue
        aside = f"{f}.superseded-{ts}"
        tmp = f"{f}.tmp-{ts}"
        if os.path.exists(aside) or os.path.exists(tmp):
            sys.exit(f"refusing: {aside} or {tmp} already exists")
        with open(tmp, "x", encoding="utf-8") as fh:
            fh.writelines(keep)
        subprocess.run(["mv", "-n", f, aside], check=True)
        if os.path.exists(f) or not os.path.exists(aside):
            sys.exit(f"mv -n {f} -> {aside} did not happen; new rows left in {tmp}")
        subprocess.run(["mv", "-n", tmp, f], check=True)
        n_new = sum(1 for ln in open(f, encoding="utf-8") if ln.strip())
        ok = n_new == n_old - removed
        print(
            f"{os.path.relpath(f, ROOT)}: {n_old} - {removed} = {n_new} rows "
            f"({'OK' if ok else 'MISMATCH'}); original kept as {os.path.basename(aside)}"
        )
        if not ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
