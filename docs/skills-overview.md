# scrapai Skills Overview

The repo ships slash-command skills in `.claude/commands/`: agent workflows that create a project, build and crawl its spiders, and review them until every spider is closed. They pair with the quality tools (`./scrapai audit` / `overview` / `dedupe`, see [quality.md](quality.md)): the audit classifies every spider into status groups; the skills act on them.

## Three commands, in order

You type three commands. The other skills are called by them when needed, and can also be run alone.

```
/project-new [name]                          interview → data/<project>/project.json
        │
/project-seed <project> <sites>              builds, repairs and crawls the spiders
        │   ├─ /subset-portal                (a consolidated government portal)
        │   └─ /spider-slow                  (a production crawl is slow, stalled or refused)
        │
/project-review <project>                    reviews every spider once, until it is closed
            ├─ /spider-review                (the per-spider review: coverage, content, scope, fixes)
            └─ /spider-slow                  (a crawl is slow, stalled or refused)
```

`/project-seed` starts `/project-review` by itself when its last production crawl finishes, if your go covered the review. Adding sites to an existing project is `/project-seed` again; only the new sites are built.

| Skill | You type it? | Role |
|---|---|---|
| `/project-new` | yes | Interview for the project's goal, content focus, exclusions, schema and optional portal scope; write `project.json` |
| `/project-seed` | yes | Build a spider per site, review and repair the builds, queue the production crawls, hand over to `/project-review` |
| `/project-review` | yes | Review every spider once and close it; fixes clear cases itself, brings only hard or expensive ones to you |
| `/spider-review` | called, or alone | The per-spider review procedure; run alone it proposes and waits |
| `/spider-slow` | called, or alone | Diagnose a slow / stalled / blocked crawl |
| `/subset-portal` | called, or alone | Build one spider for a consolidated government portal from the portal's own filters |

`.claude/tools/review_inspect.py` is the review skills' page fetch: one request in the transport (plain HTTP, curl_cffi or browser) and route (direct or a named proxy) it is given, with no escalation and no retry: the spider's own, or the one under test in a refusal repair. Browser fetches go direct only: through the shared browser service when it was started with `--proxy-type none`, otherwise one cold browser (the service's own proxy chain would escalate a refused fetch). A failed fetch exits with FETCH FAILED and writes no file. `.claude/tools/deltafetch_forget.py` serves `/spider-review`'s partial reset: it makes DeltaFetch forget a list of pages so a normal top-up re-fetches only them. Its default is a dry run on a copy; `--apply` is run by you, never by an agent. `.claude/tools/drop_denied_rows.py` drops the crawled rows a spider's deny rules now exclude, so applying `project.json`'s exclusions needs no re-crawl; a dry run by default, and `--apply` moves the original crawl file aside. `./scrapai inspect` stays the tool for building spiders, where its escalation (HTTP → curl_cffi → browser) finds the transport a new site needs; in a review that escalation could send a page from our own IP to a site that refused it, because the browser step ignores `--proxy-type`.

## What holds everywhere

- **Politeness is rule zero.** Being blocked loses a source forever. Every agent prompt carries a politeness block; reviews follow the POLITENESS section of `spider-review.md` (10 live pages per spider, spacing at least max(Crawl-delay, DOWNLOAD_DELAY, 5 s), stop at the first refusal). A site's robots.txt / llms.txt `Crawl-delay` is the floor for its spider's `DOWNLOAD_DELAY`.
- **`project.json` settles scope.** Its goal and content_focus say what is in; its exclusions say what is out. Only a page type it does not settle comes to you.
- **Spider configs only.** Skills change a spider's own `final_spider.json` and re-import it; never `.env`, `settings.py`, framework code or spider Python. Framework bugs are reported, not fixed.
- **Briefs you first, then runs by itself.** `/project-seed` and `/project-review` start by telling you what they will do without asking (crawls, records, stopping failing crawls) and what it costs, and run only after your explicit yes. After that, clear fixes are applied, tested and crawled without asking; hard or expensive cases (crawls over 48 hours, a long crawl for a small gap, the residential proxy in production, uncertain verdicts, fixes with more than one option, unsettled scope) wait for you. `/project-seed` reports once, when its crawls are queued; `/project-review` reports when you ask.
- **Agents never delete files**, except the DeltaFetch store and checkpoint that a `--reset-deltafetch` crawl clears. A failed build's spider is removed from the database, so it does not stay active. Old crawl files and configs are superseded by renaming; `/project-review`'s clean-up step, which only you trigger, lists what can go and hands you the `rm` commands.
- **Models are explicit:** `sonnet` builds and measures (consolidated portals: `opus`), `opus` judges and fixes.

## `/project-new` — project creation

An interview, one question at a time: goal, content type, content focus, exclusions (a default list you edit), schema, and, if a site will be a consolidated government portal, a `portal_scope` block (bodies captured in full, bodies captured by keyword with the test for when they count, research bodies, keywords, catch-all). Shows the complete JSON, writes it on your confirmation.

## `/project-seed` — build and crawl

Queues the sites, builds one spider per site (`CLAUDE.md` §5, 4 phases, up to 5 at a time, one shared browser), reviews the builds against `project.json`, applies repairs within limits (config only, verified by `--limit 5`), then queues the production crawls with `./scrapai crawl`. Build agents get a polite throughput profile (AutoThrottle on, 8 concurrent, 0.5 s delay, never faster; Crawl-delay as the floor). Reports once when the crawls are queued, then hands over to `/project-review` when the crawls finish.

## `/subset-portal` — consolidated-portal builder

For portals where every department publishes on one domain: carves the project's scope out with the portal's own filters, layered so each query stays under the portal's result cap. The scope comes from `project.json`'s `portal_scope`, or is derived from its goal and content_focus. Polite throttling is mandatory; the whole-of-government sitemap is skipped with a sitemap-skip record.

## `/project-review` — review to closed

Each spider is reviewed once and ends closed in `_audit/review_log.md`: coverage verified against the right yardstick, content verified over the whole crawl and against live pages, scope matching `project.json` both ways, and every remaining audit flag covered by an audit note or sitemap-skip entry. Running notes go to `_audit/review_progress.md`. Broken spiders first, flagged next, audit-ok last (an audit "ok" only means the URL count matches the sitemap).

## `/spider-review` — the per-spider procedure

Effort levels (batch confirm / batch repair / hard repair), a `sonnet` probe stage and an `opus` diagnose stage handing over a structured evidence bundle, the POLITENESS rules, the transport check and route ladder for sites that refuse us, the yardstick checks (every sitemap URL without a row accounted for), temporal coverage against the site's own history, and PDF rows checked as rows. Run alone, it proposes and waits; under `/project-review` its autonomy rules apply.

## `/spider-slow` — crawl ops

Symptom-driven, not audit-driven. Measures with `./scrapai crawl-status` (`last-item` is the stall signal), classifies slow / stalled / blocked, finds the real bottleneck, and picks the recovery path: resume from checkpoint vs clean restart (`--reset-deltafetch`). A crawl slowed by a site's Crawl-delay is correct.

Teams can add their own project-scoped skills alongside these (this repo's `.gitignore` shows the pattern: track the generic skills, ignore the local ones).
