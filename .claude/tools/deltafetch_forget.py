"""Make DeltaFetch forget a list of pages, so a normal top-up re-fetches them.

The partial-reset route in spider-review step 12. DeltaFetch skips every page
that already produced an item; removing those pages' keys from the spider's
store lets a plain top-up (no --reset-deltafetch) re-fetch exactly them under
the current config, instead of re-crawling the whole site.

usage: .venv/bin/python .claude/tools/deltafetch_forget.py \\
           <project> <spider> <url-list.txt> [--apply]

  url-list.txt: one page URL per line, as stored in the crawl file's `url`.
  Without --apply (the default): a dry run on a COPY of the store. Prints how
  many listed URLs it holds, which it does not, and the key count before and
  after. Nothing is changed.
  With --apply (the owner runs this, or /project-review after a clean dry
  run; no other agent): refuses unless pueue
  confirms no crawl of this spider is queued or running, copies the store to
  <store>.bak-<UTC time>, removes only the listed keys, and checks that the
  new count is the old count minus the keys removed (else restores the
  backup, as it does on any error). Never run it while that spider's crawl
  could open the store, a foreground test included (only pueue is checked):
  a store DeltaFetch cannot open is deleted and recreated empty, which means
  a silent full re-crawl.
"""

import dbm
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(ROOT)

from scrapy import Request  # noqa: E402
from scrapy.utils.request import RequestFingerprinter  # noqa: E402

DONE = ("Done", "Success", "Failed", "Killed")


def store_files(base):
    """The store's files on disk; dbm backends add different suffixes."""
    cands = [base, base + ".db", base + ".dat", base + ".dir", base + ".bak"]
    return [p for p in cands if os.path.exists(p)]


def copy_store(base, dest_base):
    for p in store_files(base):
        shutil.copy2(p, dest_base + p.removeprefix(base))


def count(path):
    with dbm.open(path, "r") as db:
        return len(db.keys())


def crawl_active(project, spider):
    """True/False from pueue; None when pueue cannot be read (fail closed)."""
    label = f"scrapai:{project}:{spider}"
    try:
        res = subprocess.run(
            ["pueue", "status", "--json"], capture_output=True, text=True
        )
        tasks = json.loads(res.stdout).get("tasks", {})
    except (OSError, ValueError):
        return None
    if res.returncode != 0:
        return None
    for task in tasks.values():
        if task.get("label") not in (label, f"scrapai:{spider}"):
            continue
        status = task.get("status")
        state = status if isinstance(status, str) else next(iter(status), "")
        if state not in DONE:
            return True
    return False


args = [a for a in sys.argv[1:] if a != "--apply"]
apply = "--apply" in sys.argv[1:]
if len(args) != 3:
    sys.exit(__doc__)
project, spider, url_file = args
base = os.path.join(".scrapy", "deltafetch", project, spider + ".db")
if not store_files(base) or dbm.whichdb(base) in (None, ""):
    sys.exit(f"ABORT: no readable DeltaFetch store at {base}")
with open(url_file, encoding="utf-8") as f:
    urls = sorted({line.strip() for line in f if line.strip()})
if not urls:
    sys.exit("ABORT: the URL list is empty")

fp = RequestFingerprinter()
keys = {url: fp.fingerprint(Request(url)) for url in urls}

if not apply:
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, "store.db")
        copy_store(base, copy)
        with dbm.open(copy, "r") as db:
            before = len(db.keys())
            found = [u for u, k in keys.items() if k in db]
    missing = [u for u in urls if u not in set(found)]
    print(f"store {base}: {before} keys")
    print(f"listed {len(urls)}: found {len(found)}, not found {len(missing)}")
    for u in missing[:10]:
        print("  not found:", u)
    print(f"after --apply: {before - len(found)} keys")
    print("dry run: nothing changed")
    sys.exit(0)

active = crawl_active(project, spider)
if active is None:
    sys.exit("ABORT: cannot read pueue; refusing to touch the store")
if active:
    sys.exit(f"ABORT: a crawl of {spider} is queued or running")
stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
backup = f"{base}.bak-{stamp}"
if store_files(backup):
    sys.exit(f"ABORT: {backup} already exists; run again in a second")
copy_store(base, backup)
print(f"backup {backup}")


def restore(why):
    try:
        for p in store_files(backup):
            shutil.copy2(p, base + p.removeprefix(backup))
    except OSError as e:
        sys.exit(
            f"ABORT: {why}; RESTORE FAILED ({e}): copy {backup}* back over "
            f"{base}* by hand before any crawl of {spider}"
        )
    sys.exit(f"ABORT: {why}; backup restored from {backup}")


try:
    before = count(base)
    removed = 0
    with dbm.open(base, "w") as db:
        for k in keys.values():
            if k in db:
                del db[k]
                removed += 1
    after = count(base)
except BaseException as e:
    restore(f"{type(e).__name__}: {e}")
if after != before - removed:
    restore(f"count {after} != {before} - {removed}")
print(f"removed {removed} keys: {before} -> {after}")
