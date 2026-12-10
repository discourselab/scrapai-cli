---
description: Build a spider for a large consolidated government portal (every department on one domain) — subset it to the project's scope via the portal's own filters, using project.json's portal_scope
argument-hint: <project> [portal-url]
---

You are running `/subset-portal`. Arguments given: `$ARGUMENTS`

**When to use this:** the target is a **large consolidated government portal**, where every department and agency publishes on one domain, so there is no per-ministry website. You can't add per-ministry URLs, can't crawl the whole portal (mostly unrelated content), and can't use its whole-of-government sitemap. Instead, build **one spider** that carves out the in-scope content using the portal's **own filters**. If the organisation actually has its own website, this skill does NOT apply: build a normal spider.

> **HARD CONSTRAINT — every change lands only in the spider's `final_spider.json`** (`data/<project>/<spider>/analysis/final_spider.json`), re-imported via `./scrapai spiders import`. Never edit `.env`, `settings.py`/Scrapy settings, framework, or spider Python.

## Argument handling (do this FIRST)

- First token = **project name**; must exactly match an existing project (`./scrapai projects list`). If missing/invalid, STOP and ask — never assume.
- The portal URL **may** be given as a second token; if it's not provided, **ASK the user which portal/domain** to build.
- **Don't ask for a spider name** — derive it from the portal's domain (dots → underscores, per `CLAUDE.md` §5 Phase 3) and confirm it with the user before building.

So the normal invocation is just `/subset-portal <project>`, then you ask for the portal.

> **When called by `/project-seed`, its autonomy rules replace the asking and waiting in this file.** The portal is the site being built; the spider name follows the naming rule, without confirmation; you map the portal's organisations to the scope tiers yourself, and only a body that fits no tier goes to the user (held as an open item; the rest of the build proceeds); the sitemap-skip record is written where the evidence is clear, following the file's `_instructions`; the production crawl is queued by `/project-seed`. Everything else (politeness, the HARD CONSTRAINT, the checks) still applies.

## The scope — read it from `project.json`

Read `data/<project>/project.json`. Its `portal_scope` block (written by `/project-new`) sets the tiers; map each tier to the actual organisation(s) on the portal, whatever they're called:

- **`full`** — bodies wholly in scope → capture in FULL (organisation filter, no keyword filter).
- **`filtered`** — bodies in scope only for part of their work, each with its `counts_when` test → SUBSET to the relevant slice (organisation filter + `keywords`). A body that fails its test is out.
- **`research`** — government research, scientific and statistics bodies → include, full or filtered per relevance.
- **`keywords`** — the search terms for the filtered tier and the catch-all; joined with `OR` in the portal's search syntax.
- **`catch_all`** — when true, a keyword search across the whole portal to pick up in-scope content from bodies nobody listed.

**No `portal_scope` block?** Derive the tiers and the keyword set from the project's `goal` and `content_focus`: bodies whose remit is the goal's subject → full; bodies that touch it in part → filtered; keywords generous, from the subject's own vocabulary. Show the derived scope to the user before building (under `/project-seed`, record it in the spider's `NOTES.md` instead and go on). Never invent a scope the goal does not support.

## Procedure

1. **Confirm it's a consolidated portal** (every department on one domain; no per-ministry site). If not, stop — build a normal spider instead.
2. **Find the portal's filtering mechanism** — inspect the portal (`./scrapai inspect`) and see what it exposes: an organisation/agency filter, a topic/policy-area facet, a content-type filter, a keyword search, a shared URL prefix or scoped/section sitemap, or an API. Pick whatever maps to the scope.
3. **Identify the in-scope organisations** by mapping the scope tiers to the portal's actual bodies (pull the portal's org list; run alone, confirm the selection with the user).
4. **Build the subset as `start_urls`** (one spider, one domain):
   - `full` bodies → **full capture** (organisation filter with no keyword — or a scoped sub-sitemap / URL prefix if that's cleaner).
   - `filtered` bodies → **organisation filter + keyword set** (the relevant slice only).
   - `catch_all` → keyword search across the portal (no organisation filter).
   - Dedup is automatic (dupefilter within a run, DeltaFetch across runs), so the layers may overlap freely.
   - **Why the layers, not one portal-wide search:** each scoped query must stay under the portal's result/pagination cap to be *complete* — an unscoped whole-portal search truncates at the cap and silently under-collects. Subsetting is what makes the crawl both relevant *and* complete.
5. **Verify each filter actually narrows the results** (within the build's politeness budget: read result counts from one page per filter layer, and use the `--limit 5` test runs for the rest) — open the filtered URL and confirm it returns only on-topic content. Watch for silent filter failures (for example, a date-sort parameter that disables the keyword filter; relevance order fixes it).
6. **Be polite — these portals rate-limit under load (HTTP 429/403).** Set, in `final_spider.json` settings: `AUTOTHROTTLE_ENABLED: true`, a low `AUTOTHROTTLE_TARGET_CONCURRENCY` (~4), reduced `CONCURRENT_REQUESTS`/`_PER_DOMAIN`, and a `DOWNLOAD_DELAY` (~0.5, or the robots.txt / llms.txt `Crawl-delay` if higher, with concurrency 1). Otherwise the crawl drops requests and under-collects.
7. **Skip the sitemap** (leave `USE_SITEMAP` off) and record an `audit_sitemap_skip.json` entry (reason: whole-of-government sitemap, can't be filtered to scope) — run alone, propose it and write it only on the user's approval; under `/project-seed`, write it.
8. **Test** — `crawl --limit 5`, then `show --source db`: confirm extraction works, the filtered searches return on-topic content, and pagination follows past page 1. Fix and re-test, then `spiders import` the final spider.
9. **Hand over** — record the scoping (tiers used, organisations, keyword set, and whether it came from `portal_scope` or was derived) in the spider's `NOTES.md` and, run alone, suggest an `audit_notes` entry and give the user the production crawl (`./scrapai crawl <spider> --project <project>`) with a note that the polite settings make it slower. After it finishes, check the `crawl_stats` HTTP breakdown — `429`/`403` should be near-zero; if not, throttle down further.
