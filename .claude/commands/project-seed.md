---
description: Seed a project with spiders — queue the sites, build a spider for each (4 phases), review and repair the builds, then queue the production crawls and hand the project to /project-review. Runs by itself. Calls /subset-portal for consolidated government portals and /spider-slow for problem crawls.
argument-hint: <project> <site urls or a file of urls> [hints, e.g. "example.org already has a spider in news_archive"]
---

You are running `/project-seed`. Arguments given: `$ARGUMENTS`

This is step 2 of 3: `/project-new` writes `project.json`, `/project-seed` builds and crawls the spiders, `/project-review` reviews every spider until it is closed. Run it again with more sites to add them to an existing project: only the new sites are built; existing spiders are never touched here.

## Arguments

- The first token is the project (for example `news`). It must exactly match a project with a `data/<project>/project.json`; if it does not, stop and tell the user to run `/project-new` first.
- The rest is the site list: URLs, or a path to a file of URLs (one per line). If no sites are given, stop and ask for them.
- Hints in plain words are optional (for example an existing spider for a site in another project). Use them; they are faster than searching.

## Read first

`CLAUDE.md` and `data/<project>/project.json`. The file's goal, content_focus, exclusions and any other policy keys it holds are binding: what is in scope is settled there, not asked. If the repo has a `CLAUDE.local.md`, read it too; it overrides `CLAUDE.md` where they disagree, but never relaxes the rules in this file.

## Before anything runs: brief the user and get an explicit go

The person running this may not know what it does on its own. Before step 1, tell them in plain words, with this run's numbers, and wait for an explicit yes. Without it, nothing is queued, built or crawled.

- **What runs without asking:** building a spider for each new site (N sites, up to 5 agents at a time); repairing builds (spider config only); a sitemap-skip record for a consolidated portal whose sitemap cannot be scoped; queueing the production crawls of the spiders that pass review, up to 48 hours each; stopping a crawl that is refused, stalled or trapped (`pueue kill`, which kills it at once; its checkpoint is kept).
- **What it costs:** requests to every site (within the politeness rules: robots `Crawl-delay`, stop at the first refusal), crawl time on this machine, and the datacenter proxy where a site refuses our own IP. Agents run on `sonnet` and `opus`.
- **What still comes to them:** crawls estimated over 48 hours, the rotating residential proxy, test or production (static residential comes first and needs no go-ahead; see the route ladder in `spider-review.md` step 2d), scope questions `project.json` does not answer, and anything uncertain.
- **What never happens:** edits to `.env` or framework code; deleted files, except the DeltaFetch store and checkpoint that `--reset-deltafetch` clears (a failed build's spider is removed from the database only).
- **How it reports:** once, when the production crawls are queued; no interim messages. To stop it, tell the agent; running crawls are listed by `pueue status`.
- **Then `/project-review`:** show its own terms too (its "Before anything runs" section, with this project's numbers), since its briefing is skipped when this run starts it.

Ask: "Go ahead on these terms, including `/project-review` afterwards?" If they say yes to the build but not the review, stop after step 5 and hand over the report.

## The run — straight through, no stopping between stages

```
setup  >>  build  >>  build review  >>  repair  >>  production crawls  >>  /project-review
```

Do not hand back between stages and do not ask whether to continue. No interim messages to the user; report once, after step 5 (see "Report").

### 1. Setup (once)

- First drop the sites that already have a spider in this project (`./scrapai spiders list --project <project>`), and say so in the report. Then write the rest to a CSV in the scratchpad with a `url` header, one site per row, and `./scrapai queue bulk <file.csv> --project <project>`. `queue bulk` takes only `.csv` or `.json`; any other file prints "Unsupported file format" and still exits 0, so check that the queue count went up.
- Check for existing spiders of the same domain in other projects (`./scrapai spiders list`). Copy and adapt one rather than rebuilding from scratch, after checking its deny list against this project's exclusions (the other project's exclusions may differ).
- `./scrapai browser start --pool 5 --proxy-type none` once (without `--proxy-type none` the service escalates refused fetches to the residential proxy on its own), shared by every agent. Never one browser per agent.
- Start a watchlist file in the scratchpad: anything a build agent flagged but did not resolve (a thin section, an unverified selector, a suspected block, an odd date field), one entry per item, naming the spider and specific enough to act on. The build review reads it; it is the hand-off between stages.

### 2. Build — one agent per site, up to 5 at a time

- **Ordinary site:** a `sonnet` agent walks `CLAUDE.md` §5 Phases 1–4. Its prompt is `CLAUDE.md` §6.6's template plus the per-site block and the politeness block below, copied in full, with the site's robots.txt / llms.txt `Crawl-delay` filled in.
- **Consolidated government portal** (every department publishes on one domain, so there is no per-ministry site and most of the portal is out of scope): that site is built by following `.claude/commands/subset-portal.md` instead of the plain 4 phases. Decide this in Phase 1 from the site's structure; when a site's first inspect shows it, hand it to a `subset-portal` agent (`opus`), with the same politeness block.
- Batches of 5 at most; wait for a batch before starting the next. Each agent reports its task list (phases done, sections done X/Y); anything it could not resolve goes on the watchlist.
- On build failure: delete the spider first (`./scrapai spiders delete <spider> --project <project> --force`), then fail the queue item (`./scrapai queue fail <id> -m "reason"`). Otherwise a broken spider stays active.

**Per-site block** (in every build agent's prompt):

```
Read FIRST, before Phase 1: CLAUDE.md and data/<project>/project.json (its schema, exclusions
and other policy keys are binding).
THROUGHPUT (overrides CLAUDE.md §7.1): settings get {"AUTOTHROTTLE_ENABLED": true,
"CONCURRENT_REQUESTS": 8, "CONCURRENT_REQUESTS_PER_DOMAIN": 8, "DOWNLOAD_DELAY": 0.5}; slower if
the site looks fragile, never faster. If robots.txt or llms.txt declares a Crawl-delay (anywhere in
the file, including before the first User-agent: line), DOWNLOAD_DELAY is at least that value and
both concurrency settings are 1. Read robots.txt and llms.txt themselves.
USE_SITEMAP replaces link-following: set it only when the sitemap lists every content section,
listing and index pages included. Say in NOTES.md which mode you chose and why.
Keep listing and index pages that lead to content or documents crawlable and follow their
pagination; check a page for PDF links before excluding it.
TOKENS: read saved artifacts before fetching; use analyze/try instead of pulling raw HTML into
context; query the corpus rather than cat-ing it; never skip a section to save tokens.
Report in MAX 12 lines: conclusions only, no tool output, no transcripts.
```

**Politeness block** (in every agent prompt this skill writes, without exception):

```
POLITENESS (rule zero): being blocked is unrecoverable and costs coverage forever. Bound yourself to
≤5 HTML pages and ≤5 PDF-bearing pages per site; space fetches at least max(the site's Crawl-delay
(robots.txt / llms.txt), the spider's DOWNLOAD_DELAY, 5 s), one request at a time; pass
`--proxy-type <type>` if the site needs one; stop at the first refusal (403/406/429/503, challenge,
CAPTCHA, connection reset): no retry, no more fetches to that site. The one exception is
`./scrapai inspect`'s own escalation (HTTP → curl_cffi → browser) while building; once a
refusal is seen, nothing more. If a control URL also fails, the fault is local: stop fetching and
say so. When unsure how a tool behaves, read its --help or documentation first; never guess.
```

### 3. Build review — every spider, `opus`

Read the watchlist and each spider's `--limit 5` test output. Check against `project.json` both ways (no in-scope section left out, nothing excluded crawled), real body text on content rows, PDF rows where the pages link PDFs, dates and titles present, the throughput profile and the Crawl-delay floor in the config, and `USE_SITEMAP` only where the sitemap lists every content section.

### 4. Repair — applied, within limits

Repairs to the new spiders are applied without asking, only within these limits:

- Config only: the spider's own `final_spider.json` plus `./scrapai spiders import`. Never `.env`, `settings.py`, any Scrapy/framework setting, framework code or spider Python.
- Verified only by a `--limit 5` test. No production crawl serves as a repair's verification.
- Each repair is reported as defect / change / verification. A repair without a verification line is not done.

A fix that needs anything beyond these limits is not applied: it is reported as deferred, with what was tried. The limits hold for new spiders only (a wrong fix costs one re-test); spiders with a production corpus are repaired under `/project-review`'s rules.

### 5. Production crawls

The user's explicit go at the start ("Before anything runs") is the confirmation `CLAUDE.md` rule 2 asks for, for the production crawls of the spiders that pass build review.

- A browser spider is queued only after the transport check in `project-review.md` ("The browser is the last resort"), recorded in `data/<project>/_audit/review_progress.md`: `inspect`'s escalation reaches the browser on a false alarm too, so a build's choice of the browser is not evidence.
- Queue each with `./scrapai crawl <spider> --project <project>` (plus `--proxy-type <type>` where the build found one is needed). It submits itself to pueue, puts browser crawls in their group (capped at 3) and refuses a duplicate of a crawl already queued or running; never a raw `pueue add`. If the permission check blocks it, hand the user the `!` command.
- A production crawl is the only way to get the site, so it runs up to 48 hours without asking, with two exceptions that wait for the user (say so in the report): a crawl estimated over 48 hours (pages × the effective delay, the larger of Crawl-delay and `DOWNLOAD_DELAY`, plus browser time), and one that needs the residential proxy. Before queueing, a crawl that follows links passes the discovery check and its estimate is rechecked; a crawl estimated over 1 hour gets the 1-hour check (all in `project-review.md`'s cost rule).
- Watch every crawl for its whole run: a check every 30 minutes (`pueue status`, `./scrapai crawl-status --project <project>`), silent unless the user asks. If your setup has its own crawl watcher, run it as well. Each check looks at every running crawl as `project-review.md`'s "Watch every crawl that is running" says (content share of the new rows, refusals, stalls, pace against the estimate). A failing crawl is stopped, diagnosed and fixed as that section says; log the stop in the spider's section of `data/<project>/_audit/review_progress.md` (create the file if needed), where `/project-review` will read it.

### 6. Hand over to `/project-review`

When every queued crawl has finished, and the user's go covered the review, the 30-minute check starts `/project-review <project>` (follow `.claude/commands/project-review.md`; its briefing was given at the start). From there every spider is reviewed once and closed. Crawls held for the user (over 48 hours, or the residential proxy) do not block the hand-over: each becomes an open row in `_audit/review_log.md` saying what it waits for.

## Report

Once, after step 5 is queued: sites built / failed (with reason) / deferred, repairs (defect / change / verification), crawls queued, crawls waiting for the user (with why), and where the watchlist is. Max 15 lines. Then nothing more: `/project-review` reports only when the user asks.

## Ground rules

- **Politeness is rule zero.** It outranks every other goal and binds every agent; every agent prompt carries the politeness block.
- **Models are always explicit:** `sonnet` builds (consolidated portals: `opus`) and measures, `opus` reviews, repairs and judges. Never Fable, never Haiku, never unset.
- **Coverage before tokens:** never skip a section of a site to save tokens.
- **Findings go in the report, not in docs or skills.** No agent writes conclusions or new rules into `CLAUDE.md`, `docs/` or `.claude/commands/`; the user decides what becomes a rule. Say so in agent prompts.
- **Never delete files** (the DeltaFetch store and checkpoint that `--reset-deltafetch` clears are the only exception); supersede by renaming.
- **Keep a progress file** in the scratchpad with each site's stage, so the run survives compaction.
