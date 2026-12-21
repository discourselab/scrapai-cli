# [RUNNER — do not merge] Change request: project skills that build and review a whole project

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-09)
- **Files:** `.claude/commands/` — new `project-new.md`, `project-seed.md`, `project-review.md`, `subset-portal.md`; `spider-review.md`, `spider-slow.md` reworked; `spider-align.md` removed. `.claude/tools/` — new `review_inspect.py`, `deltafetch_forget.py`, `drop_denied_rows.py`, `crawl_sessions.py` (with `tests/unit/test_crawl_sessions_tool.py`). `.gitignore`
- **Type:** agent skills and helper scripts (no framework code)
- **Requested by:** MirjamOdile
- **Docs made wrong:** `CLAUDE.md` §6.9, `README.md` (quality paragraph), `docs/skills-overview.md`, `docs/quality.md`, `docs/projects.md`, `docs/requests/quality-tool.md`, corrected here.

## Problem

PR 5 shipped three single-spider skills (`/spider-review`, `/spider-align`, `/spider-slow`). Used across real batches of sites, they left four gaps.

**No project-level flow.** Creating a project, building its spiders, crawling them and reviewing each one was done with hand-written prompts every time. Nothing closed every spider once, so reviews were repeated and decisions drifted between batches.

**Reviews could fetch impolitely.** The review skills fetched pages with `./scrapai inspect`, which escalates by itself when refused (HTTP → curl_cffi → browser), and its browser step ignores `--proxy-type`. A page meant to go through a proxy could go out from our own IP to a site that had just refused it.

**A small set of wrong rows had no cheap repair.** DeltaFetch skips every page that already produced an item, so a fix that changes how already-crawled pages are read (a selector, a fetch mode, PDF links that appear only after JavaScript) could only be applied by a full `--reset-deltafetch` re-crawl of the site.

**Every change waited for a human, and long crawls were launched unverified.** Clear fixes stalled on approvals, while a relaunched crawl was checked only at the end: one walked a filter listing for about 30 hours (hundreds of filter values times hundreds of pages) and stored no new content.

## Change

- **`/project-new`** interviews for `project.json`: goal, content focus, optional exclusions, schema, and an optional `portal_scope` for consolidated government portals.
- **`/project-seed`** queues the sites, builds one spider per site (CLAUDE.md §5, at most 5 at a time), reviews and repairs the builds (config only, verified by `--limit 5`), queues the production crawls and hands the project to `/project-review`.
- **`/project-review`** reviews every spider once and closes it in `_audit/review_log.md`. Clear fixes, audit records and re-crawls run without asking under a cost rule (crawl cost against gain; a small gap takes a cheaper route). Every relaunch is verified before launch (fix test, one page per page type, a discovery check for traps, the estimate rechecked from the test's per-page time) and checked about an hour in; every running crawl is watched every 30 minutes and stopped if it is refused, stalled, writing trap pages or far off its pace.
- **`/subset-portal`** builds one spider for a consolidated government portal, scoped by `portal_scope`, or by the goal when that block is missing.
- **`/spider-review` and `/spider-slow`** keep a manual mode: run alone, a person works through a hard spider with an agent and everything is proposed and waits. Called by the project skills, they follow those skills' rules. `/spider-align` is folded into `/spider-review`, which gains a transport step before its proxy ladder and the partial reset.
- **`review_inspect.py`** makes one fetch in the spider's own transport and route: no escalation, no retry, browser fetches direct only, an unconfigured proxy refused rather than falling back to our IP, and a failed fetch exits non-zero with no file written.
- **`deltafetch_forget.py`** removes listed pages from a spider's DeltaFetch store so a normal top-up re-fetches only them. The default is a dry run on a copy. `--apply` is run by a human, or by `/project-review` after a dry run that accounts for every listed page; it refuses while the spider's crawl is queued or running or pueue cannot be read, backs the store up, and restores it on any error or a wrong key count.
- **`drop_denied_rows.py`** drops the crawled rows a spider's deny rules now exclude, so applying `project.json`'s exclusions needs no re-crawl. It matches the deny rules the way the framework does, drops a PDF row only when every page linking it is denied, never drops a start URL, and on a rule-based spider with a route that fetches pages outside the rules (`GENERATED_URLS`, `PAGINATED_LISTINGS`, a callback with `iterate.follow`) drops no denied row, listing them as kept with the route named; it refuses while the spider's crawl is queued or running, and moves the original crawl file aside after checking the row count.
- **`crawl_sessions.py`** (read-only) groups a spider's crawl files into sessions (crawl days with no gap over `--gap-days`, default 30) and prints, per session, its files, the `dedupe --latest-only --file …` command that makes it one file without touching another session, and the robots/llms snapshot to keep; every other snapshot is listed as can go. A file with rows from two sessions gets a warning and no command. The `/project-review` clean-up runs it.
- **`/project-review`** treats the browser as the last resort: no browser crawl is queued without a recorded transport check (plain HTTP, curl_cffi, then the browser; status, title and body as evidence, not the block check), an IP block takes a proxy instead, every browser spider is re-checked, and browser crawls get their own post-checks, and holds a spider for a framework bug only after an agent has tested the config routes inside the spider's own config (a sibling spider only as the absolute last resort, with the user's OK), and runs every test the way production runs.

## Behavior changes

Nothing changes in the framework or the CLI. `/project-seed` and `/project-review` first brief the user on what they will do without asking and what it costs, and start only on an explicit yes; after that, agents queue production crawls, write audit records and stop failing crawls themselves; crawls estimated over 48 hours, the residential proxy in production, uncertain verdicts, fixes with several options and unanswered scope questions still wait for the user. Agents still change spider configs only, never `.env` or framework code, never delete files (except the DeltaFetch store and checkpoint a `--reset-deltafetch` crawl clears), and never run `deltafetch_forget.py --apply`. Run alone, `/spider-review` and `/spider-slow` still propose and wait, as before.

## Rejected alternatives

- **Commit the rework onto PR 5.** It would tie PR 5 to four unmerged PRs; PR 5 can merge as it is.
- **Make `./scrapai inspect` stop escalating in reviews.** A framework change for a review-only need; building still wants the escalation. The review tool calls the same fetch functions instead.
- **Make every skill autonomous.** It removes the safe mode a person needs when working through a hard spider by hand.

## Known gaps

- `pueue kill` is not a graceful stop. Plain `pueue kill` kills the process; `pueue kill -s SIGINT` reaches the crawl, but `cli/crawl.py` runs Scrapy with a plain `subprocess.run`, which likely kills it straight after (shown with a stand-in, not yet on a real crawl). Checkpoint files are kept; the fix belongs in `cli/crawl.py`.
- DeltaFetch never stores a key for a link that redirects, so every top-up re-fetches links a site gives in their pre-redirect form. The skills count them in estimates; the fix is framework-side.
- A partial reset reaches a listed page only through a page the top-up fetches again; the skill checks this before any key is removed and after the top-up. Tried once on a real spider: all 259 listed pages got new rows, PDF rows appeared on 180, nothing was lost (316 requests); its list, post-check and dedupe steps were tightened from that run.
- PR 30 stops the browser service switching proxy by itself; until then `/project-seed` starts the service with `--proxy-type none`, and `review_inspect.py` guards against the same escalation independently.
- The skills put hybrid before `browser_only` and trust `inspect`'s block check only as a hint; both rely on PR 36 (hybrid's HTTP leg follows `--proxy-type`; Cloudflare's passive script is no longer a block).
- `deltafetch_forget.py --apply` checks only pueue for a running crawl; a foreground test crawl opens the same store until PR 18 lands.
- The crawl ignores a config's `PROXY_TYPE` (it always passes the CLI value), so a spider settled on a proxy is queued with `--proxy-type` on every run until the crawl reads it from the config.

## Tracked docs this makes wrong

`CLAUDE.md` §6.9 named `/spider-align`; it now names the project skills chain. `README.md`'s quality paragraph, `docs/skills-overview.md` (rewritten for the six skills and three tools), `docs/quality.md` (`/spider-repair` and `/spider-align` references and the workflow tree), `docs/requests/quality-tool.md` (what ships) and `docs/projects.md` (a project may list out-of-scope page types in `exclusions`) are corrected here.

## Verification

- `review_inspect.py`: `http`, `cffi` and `browser` fetched a test page direct; every refusal fired (no route named, browser with a proxy, unconfigured proxy, port override with a full proxy URL); an unreachable host exits 1 with no file written.
- `deltafetch_forget.py`, on copies of real stores only: a dry run found all 350 crawled pages of one spider and flagged an invented URL; `--apply` removed exactly 3 keys (350 → 347) with a backup; it refused for a spider whose crawl was queued and when pueue could not be read; a forced error mid-apply restored the backup, and an unwritable store aborted with the backup path.
- `drop_denied_rows.py`, on throwaway crawl files: a sitemap spider dropped its denied pages and a PDF linked only from them, and kept a PDF also linked from an allowed page; a rule-based spider kept a page another rule takes; `--apply` moved the original aside and the row count matched. Its refusal while a crawl is queued was not re-tested here. Dry run on a rule-based spider with `PAGINATED_LISTINGS` and a feed callback: 0 rows removed, all 782 kept with both routes named (the version before this check would have dropped 433 rows its config still fetches).
- `crawl_sessions.py`, read-only on three real spiders (before/after listing of names, sizes and times identical); its printed command run on a copy merged 3 crawl files into one with all 1048 rows; 9 unit tests cover the gap boundary, spanning files, undated rows and the snapshot choice.
- `pueue kill` signals, on throwaway pueue tasks: plain kill gave no signal to the process (killed); `-s SIGINT` reached it; through a `subprocess.run` wrapper the child was killed right after the signal.
- black and flake8 clean on `.claude/tools/`; `pytest tests/unit -q`: 654 passed, 1 skipped.

## Merge note

Do not merge: our own review procedure, not a general request; kept online for safe keeping. Stacked on PR 5, whose skills and docs it edits. Merge after PR 5, PR 18 (test crawls leave DeltaFetch alone), PR 28 (spider identity per project), PR 29 (site-block stop) and the browser-group PR, whose behaviour the skills describe.
