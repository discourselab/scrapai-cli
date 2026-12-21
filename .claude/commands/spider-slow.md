---
description: Diagnose a slow / stalled / blocked spider and propose config fixes (final_spider.json only, apply on approval)
argument-hint: <project> <spider> [spider ...]
---

You are running `/spider-slow`. Arguments given: `$ARGUMENTS`

> **HARD CONSTRAINT — if (and only if) the user approves a fix, the ONLY file you may change is that spider's own `final_spider.json`** (`data/<project>/<spider>/analysis/final_spider.json`), applied via `./scrapai spiders import`. You must NOT edit `.env`, `settings.py` or any Scrapy/framework setting, framework code, spider Python, or any other project file. **Never run, kill, or restart the crawl process yourself, and never run a full crawl** — pausing (production crawls run DETACHED under Pueue: `pueue kill <id>` stops it at once, checkpoint files kept), resuming, and any full/production crawl are the USER's to perform. You DIRECT the user when to pause and resume; you may only run BOUNDED single-URL probes and `--limit 5` re-tests yourself.

> **Two modes.** Run alone, this file is in **manual mode**: a person working through a hard spider with an agent, so fixes are proposed and wait for their go-ahead, and the person stops and restarts crawls. **When called by `/project-review` or `/project-seed`, their autonomy rules replace the propose-and-wait and never-kill rules in this file.** A clear fix within their cost rule (`project-review.md`: crawl cost weighed against gain, every relaunch verified before launch, nothing over 48 hours, no residential proxy in production) is applied to `final_spider.json`, tested and re-imported without asking; a failing crawl (refused, stalled, writing trap or listing pages instead of content, or far off its pace) is stopped with `pueue kill <id>`; a restart that the cost rule does not allow goes to the user. Everything else in this file (politeness, the checks, never deleting files) still applies.

**What good looks like:** a clear classification (slow / stalled / blocked), the *real* bottleneck identified from evidence (not guessed), and a short ordered list of proposed `final_spider.json` fixes — applied only on the user's go-ahead, each re-tested so it doesn't drop valid content. Then the right recovery path: **prefer the fast path — pause, fix, resume from checkpoint** (saves re-crawling everything) — and reserve a clean restart for when the frontier/output is genuinely polluted (junk URLs already queued). Diagnose, don't thrash: a flatline is not proof of a block.

## Argument handling (do this FIRST)

- The **first** token is the project name. It MUST exactly match an existing project (`./scrapai projects list`). If missing or not an exact match, **STOP and ask** — never assume or default.
- The **remaining** tokens are the slow spider(s). "Slow" is not an audit category, so there is no whole-table default: if no spider is named, ask the user which spider is slow. If more than one, process in BATCHES of ≤5 (one agent per spider, `model: opus`, embed these Rules + Procedure in each).

## Rules (strict)

- **PROPOSE, then apply on go-ahead** (manual mode). Diagnose fully and propose fixes with evidence; apply to `final_spider.json` (and re-import) only after the user's explicit approval. Bounded probes and `--limit 5` re-tests are always allowed.
- **SPIDER-LEVEL ONLY, with push-back before deferring.** Every approved change lands in the spider's `final_spider.json`, re-imported (`./scrapai spiders import … --project <project>`) — never `.env`, settings, framework, or spider Python. Before concluding a fix can't be done at the spider level, re-attempt from a different angle, then once more; only then defer, stating what you tried.
- **Re-ban hygiene.** If you suspect a block/ban, do NOT keep probing — repeated fetches deepen the ban. One bounded probe, then stop and reason. After a ban: fix the URL patterns, advise a cooldown, and confirm recovery later with a SINGLE clean probe (a real content page, not an error page).
- The crawl may be LIVE while you diagnose (running detached under Pueue) — read the in-progress output and `pueue log <id>` (never `pueue follow`: it blocks the agent); in manual mode never `pueue kill/pause/restart` anything yourself (under `/project-review` or `/project-seed`, a failing crawl is stopped as the top paragraph says). Fixes are for the NEXT run.

## Procedure

Apply only the steps that bear on this spider's symptom — a step that doesn't apply gets a one-line "N/A (why)". Lead with reasoning, not box-ticking.

0. **Measure first (don't guess)** — classify before fixing; the fixes differ:
   - START with `./scrapai crawl-status <spider> --project <project>` — it joins Pueue run-state with the crawl file: state (running/queued/done/failed), downloaded, with-content %, and **last-item** (time since the last item — the stall signal). `pueue status` shows the queue; `pueue log <id>` shows the log so far.
   - Finer rate over time when needed: items in the last 10 / 30 min — e.g. `./scrapai db query "SELECT COUNT(*) FROM scraped_items si JOIN spiders s ON si.spider_id=s.id WHERE s.project='<project>' AND s.name='<spider>' AND si.scraped_at > datetime('now','-10 minutes')"`, plus the max `scraped_at`; cross-check `crawls/*.jsonl` size/mtime.
   - **Slow** = items still flowing, low rate. **Stalled** = process alive, ~0 new items for a long stretch. **Blocked** = stalled + challenges / 403 / 429 / access errors.

1. **Kill junk / runaway URLs (usually the biggest win)** — group crawled URLs (from output + the checkpoint frontier) by host/pattern; find noise: `mailto:` / email-as-URL, infinite path variants, calendar/pagination loops, session-id explosion. A bloated checkpoint (tens of MB — `du -sh data/<project>/<spider>/checkpoint`) signals URL explosion. Propose `deny` rules for the junk patterns (inspect a sample first so a deny can't drop real content). This cuts fetch load and avoids tripping bot-detection.

2. **Find the real bottleneck**
   - **Browser-render overhead:** with `BROWSER_ENABLED` / `CLOUDFLARE_ENABLED`, each request can take 10–30s. Probe one content page with `.claude/tools/review_inspect.py` in a lightweight transport (`http` or `cffi`) on the spider's own route (direct, or its proxy), under the POLITENESS rules of `spider-review.md`, never with `./scrapai inspect` (it escalates to the browser, which ignores the proxy). If the lightweight fetch returns fast, valid HTML → the site is server-rendered / lightly protected and the browser is pure overhead. Propose splitting responsibilities: browser only for JS-heavy listing/discovery (`PAGINATED_LISTINGS`), and `CURL_CFFI_ENABLED` (Chrome TLS impersonation) for content fetch. **Caveat:** do NOT propose `CURL_CFFI_ENABLED` on a `USE_SITEMAP` spider — it breaks sitemap parsing; for a blocked sitemap site use the Cloudflare hybrid instead.
   - **Over-broad scope:** patterns like `/report/.+` can explode into full-site traversal — propose tightening to the actual content units.
   - **Rate-limit / block suspicion** → step 3.

3. **Probe before concluding "blocked"** — a flatline is not evidence of a block. Fetch ONE URL independently with `.claude/tools/review_inspect.py` in the spider's own transport and route, under the POLITENESS rules of `spider-review.md` (never `./scrapai inspect`: it escalates to the browser, which ignores the proxy), and read it:
   - ~6 KB "Access denied" page → IP ban / aggressive blocking (usually from over-crawling).
   - large page, empty or generic → JS challenge or a broken render session.
   - real content → it's a crawl-side issue (hang, config, concurrency, or pipeline stall), not the site.

4. **Common false "slow" causes**
   - **Autothrottle + browser mismatch:** renders get read as a slow server → AutoThrottle compounds the delay. Keep AutoThrottle on (the throughput profile in `project-seed.md`'s per-site block); never propose switching it off or going faster. Only slow down: raise `DOWNLOAD_DELAY`, lower concurrency.
   - **Crawl-delay is not a cause to fix:** if robots.txt or llms.txt declares a `Crawl-delay`, a crawl at that pace is correct. Never propose a `DOWNLOAD_DELAY` below it or concurrency above 1; speed up only by cutting what is fetched (junk URLs, browser use). Exception, an outdated Crawl-delay: if the newest saved robots.txt and llms.txt (`crawls/robots_*.txt`, `crawls/llms_*.txt`, or a fresh fetch) no longer declare the Crawl-delay the spider's delay came from, lower `DOWNLOAD_DELAY` (and AutoThrottle start/max) to 5 s with concurrency 1, never further (not to the default throughput profile), and re-import; stop a crawl that is running at the old pace and requeue it without `--reset-deltafetch`, so pages already done are skipped.
   - **Concurrency misconfiguration:** browser-heavy crawls behave serially, so raising concurrency may not help; too low leaves idle slots.
   - **Duplicate inflation:** repeated runs or browser double-fetch. Check timestamps; if duplicates are already in the output, that points to Path B (clean restart with `--reset-deltafetch`) in step 8.

5. **Fix order (highest leverage first)** — when proposing, order them: (1) remove junk URL patterns; (2) reduce browser usage (`curl_cffi` where possible, browser only for JS discovery); (3) tighten `allow`/`start_urls` to real content units; (4) pacing: AutoThrottle stays on, and only slow down (raise `DOWNLOAD_DELAY`, lower concurrency), never faster than the throughput profile in `project-seed.md`'s per-site block; (5) only then accept site limits or recommend external infrastructure (CF-bypass / API). When a page-by-page crawl is impractical (a Crawl-delay too long for the site's size, a block every route hits, a browser crawl far too slow), check whether the site offers an API route before accepting the limit: WordPress `/wp-json/wp/v2/` (on by default), Drupal JSON:API, OAI-PMH on repositories. One request returns many records, so it is also the politer route. Propose it to the user and say what it loses: post bodies come back as HTML, and PDFs linked in them get no rows. Each approved fix is verified by a bounded `--limit 5` re-test confirming required fields still populate (a scope/deny change must not drop valid content).

5b. **Choose the recovery path** — decide, with reasons, which the user should do after approving fixes:
   - **Resume (fast path)** — when the discovered URL set is sound and the fixes are about *how* pages are fetched/handled (browser→curl_cffi, pacing, concurrency, a selector/extraction fix). The existing checkpoint frontier is fine, so a pause→fix→resume picks up the new config on remaining + newly-discovered requests and saves re-crawling everything. **Caveat:** new `deny`/scope rules only affect URLs discovered AFTER resume — URLs ALREADY queued in the checkpoint are still processed.
   - **Clean restart** — when the frontier/output is already polluted (junk URLs / emails / loops queued, a bloated checkpoint), or scope/deny changes need to drop URLs already discovered. Resume would carry the junk forward, so the checkpoint + deltafetch must be cleared. (This is the email-explosion case: clean and restart.)
   Rule of thumb: junk already in the frontier → clean restart; fetch/pacing/extraction fix on a sound frontier → resume.

6. **Report (BLUF)** — 3-line verdict: classification (slow / stalled / blocked) · the real bottleneck · confidence. Then: the rate/measurement evidence; junk-URL findings; bottleneck probe results; proposed fixes in priority order (each with evidence + whether re-tested); and the chosen recovery path (resume vs clean restart) with the exact commands from step 8.

7. **Self-critique** — did I call it "blocked" on a flatline without an independent probe? did I over-probe a banned site? would a proposed deny/scope change drop real content? is the bottleneck the site or my crawl config? Revise only on concrete evidence.

8. **Recovery handover (manual mode: the user runs these; you only apply the fix in between. Under `/project-review` or `/project-seed`, you run them yourself within their cost rule).** Once fixes are approved, give the user the path chosen in 5b. In BOTH paths you apply the approved change while the crawl is paused: the user stops the crawl (step 1 of each path; the checkpoint files are kept), THEN you re-import the edited `final_spider.json`, THEN the user runs the resume / restart command. Sequence and print exactly one path:

    **Path A — pause → fix → resume (fast; sound frontier):**
    1. User: stop the crawl with `pueue kill <id>`, as `project-review.md`'s "Watch every crawl" bullet says (check the id's label first; never without an id, never `-g`/`-a`; checkpoint files kept). A rare foreground crawl: **Ctrl+C** once.
    2. You: apply the approved fix to `final_spider.json` and `./scrapai spiders import <file> --project <project>`.
    3. User: re-run the SAME command — it resumes from the checkpoint with the new config:
       ```bash
       ./scrapai crawl <spider> --project <project>
       ```
       (It re-enqueues into Pueue and resumes from the checkpoint. New deny/scope rules apply only to URLs discovered after resume; already-queued URLs still run — if that's not good enough, use Path B.)

    **Path B — clean restart (polluted frontier: junk/emails/loops already queued).** Nothing is deleted: every old crawl file is renamed aside with a time stamp, and `--reset-deltafetch` clears `.scrapy/deltafetch` + the checkpoint, so don't delete those manually. Deleting leftovers belongs only to `project-review.md`'s batch clean-up step, run by the user:
    1. User: `pueue kill <id>` after checking its label, as in Path A (or **Ctrl+C** a foreground crawl), and wait for exit.
    2. You: apply the fix + `spiders import`.
    3. User: rename the old crawl file, then run the reset crawl:
       ```bash
       # Clean restart for <spider> in <project>.
       ts=$(date -u +%Y%m%dT%H%M%SZ)
       for f in data/<project>/<spider>/crawls/crawl_*.jsonl; do mv -n "$f" "$f.superseded-$ts"; done
       ./scrapai crawl <spider> --project <project> --reset-deltafetch
       ```
