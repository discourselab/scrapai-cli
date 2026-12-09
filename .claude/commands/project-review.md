---
description: Review a whole project end to end and close every spider — each spider is reviewed once, fixed if clearly broken, and closed in review_log.md when its coverage, content, scope and audit records are settled. Runs by itself; only the hard or expensive cases come to the user. Orchestrates /spider-review and /spider-slow.
argument-hint: <project> [--skip spider ...]
---

You are running `/project-review`. Arguments given: `$ARGUMENTS`

This is step 3 of 3: `/project-new` writes `project.json`, `/project-seed` builds and crawls the spiders and hands over here, `/project-review` reviews every spider until it is closed.

**The project's own instructions come first and are always followed.** Before anything else, read `data/<project>/project.json` (goal, content_focus, exclusions, and any other policy keys it holds) and hold every spider to it, the same way. What its exclusions name (for example events, team/people/staff/author pages, about/contact and other nav/utility pages) is out of scope by definition: it is not a question for the user. Its goal and content_focus define what is in scope: every page with its own real content, and every page that links documents (PDFs) the goal wants, is in, unless the exclusions name it. Scope therefore never goes to the user for a page that is plainly content or plainly excluded. Check every spider both ways: in-scope content that was not crawled, and excluded pages that were crawled (in its crawl rules and in its rows). Either one is a finding. Only scope questions the project definition does not answer go to the user.

**The goal is that every spider ends up closed.** A spider is closed when its line in `data/<project>/_audit/review_log.md` says closed, and only then. Each spider is reviewed once, in one pass, and closed at the end of that pass: there is no second review round. The run goes on by itself: the obvious cases are fixed, recorded and closed without asking, and only the hard or expensive cases come to the user. The per-spider work follows `.claude/commands/spider-review.md` (its effort levels, POLITENESS rule zero and steps 5–5d); where that file says to propose and wait, the autonomy rules below apply instead.

## Arguments

The first token is the project (for example `news`). It must exactly match a project with a `data/<project>/project.json`; if it does not, stop and ask. `--skip` names spiders already reviewed earlier, for this run only (never save that list to memory: a later run must not skip them). A skipped spider gets a closed line in `review_log.md` dated with its earlier review if it has none. After that it is closed: never touched, re-reviewed or mentioned in reports again.

## Before anything runs: brief the user and get an explicit go

The person running this may not know what it does on its own. Before the first review, tell them in plain words, with this run's numbers (spiders to review, crawls likely to be re-run), and wait for an explicit yes. Without it, run nothing but read-only work. Skip this only when `/project-seed` started the review after a go that covered it.

- **What runs without asking:** reviewing every spider once (live fetches within the politeness budget: 10 pages per spider); clear fixes to spider configs, tested and re-crawled under the cost rule below, up to 48 hours each; dropping crawled rows that `project.json`'s exclusions deny (the original file kept aside); writing `audit_notes.json` / `audit_sitemap_skip.json` entries where the evidence is clear, and closing spiders in `review_log.md`; stopping a crawl that is refused, stalled or trapped (`pueue kill`, which kills it at once; its checkpoint is kept).
- **What it costs:** requests to every site, re-crawl time on this machine, and the datacenter proxy where a site refuses our own IP. Agents run on `sonnet` and `opus`.
- **What still comes to them:** the list under "Comes to the user" below.
- **What never happens:** edits to `.env` or framework code; deleted files, except the DeltaFetch store and checkpoint that `--reset-deltafetch` clears; `deltafetch_forget.py --apply`.
- **How it reports:** only when you ask; hard cases wait as open lines in `review_log.md`. To stop it, tell the agent; running crawls are listed by `pueue status`.

Ask: "Go ahead on these terms?"

## When a spider is closed

A spider's line in `review_log.md` is set to closed only when all four hold:

1. **Coverage is verified** against the right yardstick: the sitemap where it is a fair one, otherwise the site's own listings read to their end, or another stated source. Every sitemap URL without a row is accounted for. The year spread matches the site's own oldest content.
2. **Content is verified:** the stored rows hold each page's real content (no menu, banner, footer, challenge or login pages; nothing cut short; titles and dates present where the site shows them), checked over the whole crawl file and against at least one live page per main section.
3. **Scope matches `project.json`** both ways: nothing in scope is missing, nothing excluded was crawled.
4. **Every audit flag that remains is covered by its record:** an `audit_notes.json` entry for each remaining flag, and an `audit_sitemap_skip.json` entry where the sitemap is the wrong yardstick, written as described in "Writing the audit records". A spider the audit marks ok with no flags needs no note.

A closed line has: the date, the verdict (`clean`, `fixed`, or `ok` when closed by an audit note: then dated with the note and summarised "closed with an ok audit note: <flag>"), the checks run (`coverage`, `content`, plus any other), the crawl files it was checked against and a very short summary. If a later crawl changes a closed spider's crawl files, the line no longer matches and the spider is open again.

## Writing the audit records

`audit_notes.json` and `audit_sitemap_skip.json` each start with an `_instructions` line, refreshed by every audit run. **Whoever writes or drafts an entry (you or an agent) reads that line in the live file first and follows it exactly.** Every agent prompt that may draft a record says so. The rules that matter most:

- **The `flag` is a few words, one line.** The one or two most central points only: what was verified and the outcome, plus the year span when known (`years 2014–2026` or `all years covered (2014–2026)`). It is not a summary of the note. Good: `short rows match the live pages; years 2015–2026`. Too long: anything with a semicolon-separated list of three or more points, or a "because …" explanation.
- **No volatile numbers in the flag:** no row, page or URL counts, no percentages, no "727/728". They go stale on the next crawl.
- **Never restate what the report already shows:** no "no sitemap" or "sitemap ignored" (the sitemap column shows it; why a sitemap is skipped lives in `audit_sitemap_skip.json`).
- **Outcome, not history or method:** no "fixed: added …", "via REST-enumerated seeds", "browser_only". Say what is true now.
- **`note`** is brief: one short clause per auto-flag, mapping the symptom to why it is fine (`thin? -> genuinely short posts`). Anything longer goes in `note_long`. Dates go only in `updated`, never in the text.
- **`updated`** is the date the spider was reviewed. A wording-only edit to an existing entry keeps its date.
- **A sitemap-skip entry** is `{"reason": "<why this sitemap is the wrong yardstick>", "updated": "YYYY-MM-DD"}`, written only when the sitemap is genuinely the wrong yardstick (nav-only, malformed, another host, excludes the real content). The note then does not repeat the reason.
- A note never claims broken extraction is fine; the audit shows such a spider as `reviewed-stale`.

Before writing, check each flag against these rules; rewrite it if it fails any. After writing, re-run the full audit and confirm the spider shows `✓ reviewed: <flag>` and not `reviewed-stale`.

## What runs by itself, and what comes to the user

**Runs by itself, without asking:**
- Reviews, at the effort level the triage gives.
- Clear fixes: write the fix to `test_spider.json`, import it and test it with `--limit 5`; if the test shows real content, make it final (the old `final_spider.json` renamed as a backup) and import that. Then requeue in pueue: a top-up (a normal crawl without `--reset-deltafetch`, which fetches only pages DeltaFetch has not stored) when the fix only adds pages and the old rows are fine, or a clean crawl with `--reset-deltafetch` (every old crawl file renamed aside first, as in `spider-review.md` step 12) when the old rows are wrong, or the partial reset in `spider-review.md` step 12 when the wrong rows are a small part of a large site (its DeltaFetch key removal goes to the user, who runs it). Only within the cost rule below.
- Applying `project.json`'s exclusions where they are clear: deny rules first. When the spider's other stored rows are fine, the excluded rows already crawled are dropped, not re-crawled: make the deny rule final and import it, then run `.venv/bin/python .claude/tools/drop_denied_rows.py <project> <spider>` (a dry run: counts per pattern and sample URLs), check that it lists only excluded pages, run it again with `--apply`, then a full audit, and log the counts in `review_progress.md`. The script reads the deny rules from `final_spider.json` the way the framework applies them, drops a PDF row only when every page linking that PDF is denied, refuses while that spider's crawl is queued or running, and never deletes: the original file is moved aside as `<file>.superseded-<UTC timestamp>` and the new row count is checked. Otherwise a clean crawl or a top-up.
- Writing audit notes and sitemap-skip entries where the evidence is clear, following "Writing the audit records".
- Post-checks of every finished crawl, then closing the spider.

**The cost rule for crawls.** Estimate the crawl as pages it will fetch × the effective delay (the larger of Crawl-delay and `DOWNLOAD_DELAY`), plus browser time; for a top-up, count only the gap. Then weigh it against the gain:
- A crawl that is the only way to get a substantial part of the site (most of it was never crawled, or its stored data is faulty across many pages) runs without asking, up to 48 hours.
- A small gap (say 4 missing pages out of 1,000) takes a cheaper route first: a top-up of just the gap, or the partial reset in `spider-review.md` step 12. If only a long crawl can close a small gap, it goes to the user with the numbers.
- Every relaunch launches only once it is proven to work. The checks scale with the crawl:
  - Relaunch with a config change: the fix test shows the fix on the affected pages, and the regression test fetches one page of every page type, at most 8 pages, in one run (`--limit 8`), none worse than its stored row (fetched, title, content the same or better, PDF rows the same or more).
  - Every test runs the way production runs: a sitemap spider is tested in sitemap mode (with `--limit`), never only from seeded start pages. Seeded runs can pass while production fetches none of the follow-ups (sitemap mode never reached the iterate callbacks), or an iterate rule matches every script on the page.
  - Relaunch with no config change (a resume or requeue after a crash or proxy failure): a 1-page smoke fetch instead of the fix and regression tests. After a stop for refusals it follows `spider-review.md` step 2c (the 3 h wait before the same IP, the ladder's caps), never a plain retry.
  - Any crawl that follows links, top-ups included (a DeltaFetch top-up still walks every listing and pagination page), and any change to the link or deny rules: the discovery check. Pagination reaches the last page, there are no filter, calendar or query traps (listings walked once per filter value with no new content), and the deny rules keep every content type. It reads disk first (the crawl file, the checkpoint, the crawl log); live, it fetches at most the first and last page of each listing type, inside the test runs. Skipped only when the crawl is seeded purely from a sitemap or a URL list and follows no links. A partial reset's discovery check is its reach check (`spider-review.md` step 12), from disk.
  - Budget: a normal fix has 3 test runs of at most 15 requests in total for the fix test, the regression test and the discovery check; a partial reset has 2 runs (below). The review's 10-page budget and the build's 5 pages are separate.
  - Every relaunch: the estimate is rechecked with the per-page fetch or render time from the test log plus the spider's own delay (not the test's wall-clock pace: tests run at ≥5 s per request). A top-up re-fetches every start URL and every `GENERATED_URLS` and `PAGINATED_LISTINGS` URL whatever DeltaFetch holds (it filters only links found on crawled pages), so count them. Count too the pages published since the last crawl, and links the site gives in their pre-redirect form (http → https): DeltaFetch never stores a key for a redirected link, so every top-up fetches them again until that framework bug is fixed.
  - Never import `test_spider.json` (or any test config) while that spider's crawl is queued or running: the crawl would run the test config. Re-import the final config before queueing.
  - A crawl estimated over 1 hour: about 1 hour after launch, check that the new rows are content, not listing or trap pages, and that the pace matches the estimate; if not, stop it at once (`pueue kill <id>`, as in the watch bullet below) and fix it before requeueing. Shorter crawls are covered by the 30-minute watch.
  - A partial reset keeps its own order and budget (`spider-review.md` step 12): the regression test passes before any DeltaFetch keys are removed, within two runs of up to 15 requests.

**Comes to the user**, never decided alone:
- Scope questions `project.json` does not answer: a page type that is neither plainly content under its goal and content_focus nor named in its exclusions (what belongs in the knowledge base is then the user's call).
- Expensive work: any crawl estimated over 48 hours, a long crawl for a small gap (see the cost rule), or anything that needs the residential proxy in production.
- Verdicts that are not certain, fixes with more than one reasonable option, and removing a spider.
- A route that needs a new named proxy port in `.env` (only the user edits `.env`).
- The DeltaFetch key removal of a partial reset (`deltafetch_forget.py --apply`): the user runs it, after seeing the dry-run numbers.
- The fix and its `--limit 5` test may still go ahead; only the crawl, or the record, waits.

**How it reaches the user:** while the user is away, no interim messages. Hard cases are the open lines of `review_log.md`, each saying what it waits for. When the user asks, give counts by state first, then the decisions one at a time, each self-contained (facts with numbers, a link to the site, the options and what each costs, a recommendation).

## Ground rules for the whole run

- **Politeness is rule zero.** No review may ever trigger a block. Every agent prompt carries the POLITENESS section of `spider-review.md` verbatim.
- **Models are always explicit.** Measuring agents `sonnet`, judging and fixing agents `opus`. Never Fable, never Haiku, never an unset model.
- **Fresh reviews read no notes.** Review agents never read `_audit/audit_notes.json` entries, `_audit/audit_sitemap_skip.json` entries, a spider's `NOTES.md` or the audit report as evidence (reading the files' `_instructions` line to write a record is fine). Old notes are compared after a verdict, never used as input.
- **Spider configs only.** Changes land only in a spider's own `analysis/` folder and the DB via `./scrapai spiders import`, the review records in `_audit/`, and renaming crawl files aside. Framework bugs found along the way are written down for the code's owner (in the run's report, and in a bug log if the team keeps one), not fixed here; a spider blocked by one stays open until the fix lands.
- **The browser is the last resort** (`docs/cloudflare.md`): browser crawls are much slower and only 3 run at a time. No browser crawl is queued, new or relaunched, without a transport check recorded in the spider's section of `review_progress.md`:
  - Order: plain HTTP, then curl_cffi (never for a `USE_SITEMAP` spider: it breaks sitemap parsing), then the browser. Move up only when the step below got a real challenge page or a page whose content is missing until JavaScript runs.
  - Two browser needs: content that appears only after JavaScript runs takes `BROWSER_ENABLED`, after looking for a route without JavaScript (an API or feed the site's own pages call, the sitemap, `GENERATED_URLS`); a challenge takes `CLOUDFLARE_ENABLED` with `CLOUDFLARE_STRATEGY: browser_only`. Hybrid, the default, is not used until its bug is fixed (its HTTP leg goes through the residential proxy whatever `--proxy-type` says); after the fix it comes before `browser_only`.
  - An IP refusal (403/429, a rate-limit or IP-block page) is not a transport problem: it takes the proxy ladder (`spider-review.md` step 2c), never the browser.
  - Evidence: each step is one `review_inspect.py` fetch of the same content page, at least 60 s after the previous request, outside the test and review budgets. Record its status code, page title and whether the page body is there, and judge by those, not by the `is_blocked` line (Cloudflare's passive script on normal pages trips it). A note such as "HTTP blocked" is no evidence. Later reviews and relaunches reuse the result; it is redone only when the site changes or a crawl is refused.
  - Every browser spider gets this check in its review; a lighter transport that passes replaces the browser, as a clear fix.
  - The estimate of a browser crawl shows its browser time next to the same crawl's time over HTTP.
  - The post-check of a browser crawl also looks for challenge pages stored as rows, and for error (404) and redirected pages stored as normal rows: the browser stores both with status 200 under the requested URL.
- **Crawls go through pueue.** Production crawls are queued with `./scrapai crawl <spider> --project <project>` (plus `--reset-deltafetch` or a proxy type when needed), never run from a shell. If the permission check blocks a command, hand the user the `!` command to run.
- **After every crawl** (a partial reset's top-up keeps its own order, `spider-review.md` step 12): `./scrapai dedupe --project <project> --only <spider>`, then a full `./scrapai audit --project <project> --no-fetch --no-compliance` (never `--only`), then the post-check. Post-check agents never run dedupe or audit themselves.
- **Watch every crawl that is running, for its whole run.** Whenever review crawls are queued, set a check every 30 minutes that looks at the queue (`pueue status`, `./scrapai crawl-status --project <project>`), post-checks finished crawls and closes what it can, and stays silent unless the user asks. If your setup has its own crawl watcher, run it as well. Keep the check running until the last crawl is post-checked. On every check, for each running crawl, look at:
  - content share: of the rows written since the last check, how many are content rather than listing, filter or trap pages (group the new URLs by path pattern and query parameters);
  - refusals: 403/429 or challenge pages, blocked requests in the crawl log;
  - stalls: `last-item` in `./scrapai crawl-status <spider> --project <project>`;
  - pace against the estimate.

  A crawl failing any of these is stopped: `pueue kill <id>` stops the crawl at once (pueue kills the process; there is no graceful stop through the scrapai wrapper). The checkpoint files are kept, and the next run repairs a half-written checkpoint. Before killing, confirm with `pueue status` that the id's label is `scrapai:<project>:<spider>`; never run `pueue kill` without an id, and never with `-g` or `-a` (they stop every crawl in a group). Then it is diagnosed through `/spider-slow`, fixed, and the stop is logged in the spider's section of `review_progress.md`.
- **Failing crawls go through `/spider-slow`.** When a crawl runs far past its estimate, stops writing items (a large `last-item`), is being refused, or is writing trap or listing pages instead of content, diagnose it by following `.claude/commands/spider-slow.md`. Its propose-and-wait rule is replaced by the autonomy rules here (as its own override paragraph says): a clear fix within the cost rule is applied to `final_spider.json` for the next run. A failing crawl is stopped with `pueue kill <id>`, as in the watch bullet above; a restart that the cost rule does not allow goes to the user.
- **Batches run in parallel.** Keep at least three batches (agents on different sites) running at the same time, up to four. Politeness still holds per site: never two agents on the same site at once.
- **Never delete files.** Supersede by renaming.
- **Keep a progress file** in the session scratchpad with the state of every spider, so the run survives compaction.

## The review files in `data/<project>/_audit/`

- `review_log.md`: one table row per spider in the project, open or closed (closed rows: see "When a spider is closed"); an open row says in a few words what the spider is waiting for (crawl running, a user decision, a framework bug). Counts of closed and open sit above the table. The review is done when no row is open.
- `review_progress.md`: the running notes, one section per spider (`## <spider>`), then a log that only grows: one short dated line per step (diagnosis, fix tested pass/fail, proxy attempts with proxy:port, crawl queued, post-check result, the user's decisions, records written). A `## Project-wide` section holds items that are not about one spider (queue items, bug-fix list, disclosed politeness slips).
- `audit_notes.json` and `audit_sitemap_skip.json`: the audit's own records (see "Writing the audit records").

The audit reads only `audit_notes.json` and `audit_sitemap_skip.json`; `review_log.md` and `review_progress.md` never change a status or hide a later flag.

## Order of work

1. **Baseline.** Run `./scrapai audit --project <project>` and read the status of every spider from `_audit/crawl_audit.csv` (never build lists from `coverage.csv`, which holds only spiders with a sitemap). Set aside the `--skip` spiders and the ones whose closed line in `review_log.md` still matches their current crawl files: they are closed. Then dedupe the rest whose crawl is not running (`--only` each).
2. **Triage** the rest. Triage sets the order and the effort of each spider's single review, not separate rounds:
   - **Broken first** (`extraction broken`, `incomplete`, `too few pages`): level 2 (one `opus` agent per 2–3 spiders) for a likely simple cause, level 3 (a `sonnet` measuring agent then an `opus` diagnosing agent, one spider) for blocks, challenge pages, JavaScript-only listings, dead sites, proxy or browser setups, or a large shortfall with no clear cause.
   - **Flagged next** (`manual review`: no sitemap, sitemap rejected, sitemap drift, thin?, blocked or failed requests): grouped by flag, level 1 or 2, escalating to level 3 when the evidence calls for it. For each flag, decide whether it is a real problem (fix it) or a false alarm (prove it and write the note). For sitemap flags, decide from disk first (`_audit/sitemap_rejects/<spider>/`, `_audit/sitemap_cache`, the crawl file) whether the sitemap is the wrong yardstick (skip entry) or lists real content the spider missed (coverage fix).
   - **Audit-ok last:** level 1, batches of 4–6 spiders; the measuring stage writes `<spider>.evidence.md`, the judging stage (`opus`) writes `<spider>.verdict.md`. An audit "ok" only means the URL count matches the sitemap, so these get the same full review as the rest, once.
3. **Review each spider once** against the four closing conditions. The outcome is one of: **close now** (write any records it needs, then set its line to closed), **fix then close** (clear fix, crawl, post-check, records, closed line), **hold for the user** (a case from the list above; its open line says what it waits for), or **on hold for a framework bug**.
   - **Before a framework-bug hold, look for a config route.** A spider goes on hold for a framework bug only after an `opus` agent has looked for a fix in the spider's own config and shown that none works. The agent reads the framework's supported settings (`core/schemas.py`, `spiders/base.py`, the handlers: it reads code, never edits it), works from disk first, and tests any candidate in `test_spider.json` only, within the normal test budget. Routes to check include link-extractor rewrites or callbacks that request the form DeltaFetch already holds (for example https instead of http), iterate callbacks that read a document URL out of an attribute or script, date or field selectors, and a different listing or sitemap. Only a fix inside the spider's own config counts. A sibling spider (a second spider on the same site to cover a gap, such as `<spider>_downloads`) is the absolute last resort and needs the user's OK; otherwise the spider goes on hold for the bug. Siblings are more spiders to maintain, every top-up re-walks the whole sitemap, and their PDF rows are weaker (no `found_on`). The agent's report gives either a tested route with its run cost (the cost rule applies) or the evidence that none works. The bug is written down either way (see "Spider configs only"), and the hold's open line in `review_log.md` names the bug and says that config routes were checked.
4. **Closing the run:** re-run the full audit; when the user asks, give the counts (closed, crawling, waiting for the user, on hold for bugs) and list the framework bugs for the code's owner separately.
5. **Batch clean-up (only when the user asks for it, after every row is closed).** Agents never delete anything: this step only lists what can go and hands the owner the commands to run.
   - Candidates, each listed only after its check:
     - per spider (`data/<project>/<spider>/`): config backups (`analysis/final_spider.json.bak*`, `*.pre-*`), if the spider is closed and the live `final_spider.json` is the one imported; superseded crawl files (`crawls/*.superseded*`), if the current crawl file holds their rows or `review_progress.md` records a deliberate clean re-crawl; build scraps in `analysis/` (template pages `tpl_*.html`, saved sitemaps and URL lists such as `sitemap_*.txt` and `*_urls.txt`, old test configs `test_spider_*.json`, stray pages like `page.html`), except a file the spider's `NOTES.md` or `final_spider.json` names as its source, and a partial reset's page list before its post-check; stray spider folders (empty, or analysis files only), after `./scrapai spiders list --project <project>` shows no live spider for them (a crawl-less folder may still hold a live spider's config).
     - per project (`data/<project>/_audit/`): audit-notes backups (`audit_notes.bak*.json`); old audit baselines (`_baseline_<date>/`); `_crawl_stats_parked/` files, each only if that spider has a current `crawl_stats/<spider>.json`; `RESUME_NOTES.md`, if no open row in `review_log.md` points to it; old-name reports after a project rename (`audit_<old>.md`, `dashboard_<old>.html`, `overview_<old>.*`), but `compliance_<old>.md` only once a full audit has written the new compliance report.
     - DeltaFetch store backups (`.scrapy/deltafetch/<project>/<spider>.db.bak-*`), once the top-up after the partial reset has been post-checked.
   - Always kept: the current `crawls/crawl_*.jsonl`, `final_spider.json`, `test_spider.json`, `sections.md`, `analysis/live/`, `robots_*`/`llms_*` snapshots, `audit_notes.json`, `audit_sitemap_skip.json`, `review_log.md`, `review_progress.md`, `_audit/crawl_stats/`, `compliance/`, `sitemap_cache/`, `scan_cache/`, the DeltaFetch store itself and checkpoints. Anything uncertain is listed separately as "keep, because …".
   - Hand the owner the result: a short summary (counts and total size per kind), then the `rm` commands grouped by kind with full paths, ready to run with `!`. Log the hand-over in `review_progress.md` under `## Project-wide`.
