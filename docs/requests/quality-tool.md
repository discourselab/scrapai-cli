# [RUNNER] Quality-tool suite — integration handover

**Requested by:** MirjamOdile (project owner). **Status:** built, bug-fixed, restructured and
documented locally (`./scrapai audit` / `overview` / `dedupe` + dashboards + the
`spider-*` maintenance skills). This note is the checklist for folding it upstream.
User-facing reference: [docs/quality.md](../quality.md); skills:
[docs/skills-overview.md](../skills-overview.md).

## What ships (and where)

- `core/quality/` — the engines, restructured into focused modules/packages:
  - `crawl_audit/` — coverage + extraction + inline compliance (orchestrator)
  - `compliance_capture/` — robots / licence / AI signals + snapshot store
  - `corpus.py` — the ONE shared home for the JSONL scan + content fingerprint
    (crawl_audit's *true dupes* and dedupe's collapse set can no longer drift)
  - `dedupe.py` — corpus hygiene (the ONLY mutating command; reversible)
  - `overview.py` + `overview_dashboard.py` — per-spider content profile + dashboard
  - `dashboard/` — the self-contained interactive audit dashboard (Coverage ·
    Compliance), vanilla JS/CSS, every value escaped, `render_dashboard()`
    pure and unit-tested
  - `_env.py` — repo-anchored environment (CLI launcher, settings.py, .scrapy,
    loud `db_query`); every engine works from ANY cwd
- `cli/audit.py`, `cli/dedupe.py`, `cli/overview.py` — thin click wrappers,
  registered in `cli/__init__.py`
- **The skills are part of the product**: `.claude/commands/` (`spider-review`,
  `spider-slow`, and since the skills rework the `project-*` chain and `subset-portal`;
  `spider-repair` and `spider-align` are retired) + `docs/skills-overview.md`. The audit report and dashboard
  emit `/spider-review` copy-paste commands, so the skills must
  ship wherever the audit does.
- Tests: `tests/unit/test_audit.py` (dashboard render + fixes),
  `test_quality_env.py`, `test_quality_corpus.py` (pinned fingerprint digests),
  `test_crawl_audit_cache.py`, `test_audit_coverage_fixes.py` (unscaled
  denominator, over-115% flag, dead / blocked / failed, sitemaps given,
  rejected sitemaps),
  `test_compliance_fixes.py`,
  `test_compliance_robots.py` + `test_compliance_signals.py` (regression pins for
  the robots matcher and legal-text regex batteries).

**History:** the engines began as ports of standalone root scripts; those are kept
at the repo root as frozen `*.superseded` reference copies (never edit/delete).
The ports are canonical and have deliberately diverged since (see below), so the
original "byte-identical to the roots" acceptance test no longer applies — the
current acceptance test is the **golden-master gate**: deterministic cache-only
runs (`audit --no-fetch --no-compliance` + `overview`) on five real projects,
byte-compared across the restructure. The restructure itself changed zero output
bytes.

## Deliberate divergences from the `*.superseded` roots

- **Compliance report-time recomputes** — legal-page prohibitions, the robots
  AI-crawler signals and the AI-reuse aggregate are re-derived from stored snapshots
  at report time (regex and matcher fixes apply without re-capture); legacy-format
  snapshots fall back to their stored concrete evidence
  (tdmrep/tdm_meta/robots_meta/headers) so a genuine reservation is never
  recomputed away. An AI bot restricted on some paths counts as an AI-scrape block
  only when its robots group is stricter than `*`'s — it blocks a path `*` leaves
  open (a group that merely repeats a `*` Disallow but drops `*`'s Allow exception
  under it is not stricter); a group no stricter than `*` is kept as
  `partial_same` and never counts.
- **Snapshot write-order** — a dated `compliance.json` is written only for
  REACHABLE domains; unreachable ones get `_capture_failed.json` (older good
  snapshots survive a failed `--refresh`), shown as ‼️ `capture failed: <reason>`
  in the compliance MD, the dashboard and the audit MD's compliance section, not as
  not-checked. A snapshot that can't be
  rendered degrades only its own row ("couldn't display"), never the whole output.
- **Sitemap-cache lifecycle** — temp+swap fetches (failure leaves nothing; stale
  content is never served as fresh) + generation-pruning on re-fetch. The sitemaps
  a site's robots.txt declares (for the `given/total` listing) are read from disk
  first (host manifest, the spider's own url-tagged cache copy, robots.txt and
  `/sitemap.xml` probes already cached); only what isn't on disk is fetched — at
  most once per URL per run and once per host ever, on the listing's own budget
  (never `--global-cap`) — and cached as manifests under
  `sitemap_cache/_host/<host>/`. A failed fetch or discovery is remembered (never
  stored as "no sitemap") and retried only by `--fetch-all`. Loc text is read
  CDATA-aware, and a declared URL whose content isn't a sitemap (a feed) is
  skipped, never counted.
- **`db_query` fails loudly** (`ScrapaiCliError`) instead of returning `[]` on a
  broken DB — a failed query can no longer overwrite a good report with an empty one.
- `crawl_audit.run()` accepts `reset` for compliance snapshots; report text points
  at the `./scrapai audit` flags.

## Dedupe fixes

- **Broken:** each run renamed sources to `*.superseded` with `os.replace`, destroying an older backup of the same name; `--latest-only` kept the last row read rather than the newest, collapsed a PDF linked from several pages into one row (dropping its other `found_on` links), and let an empty or challenge-page re-scrape replace good content.
- **Change:** sources go aside as `*.superseded-<UTC stamp>` (counter suffix on collision, never overwritten). `--latest-only` keeps the newest row per key by one per-row sort key: a row with `scraped_at` beats one without, `extracted_at` orders only rows lacking it, read order breaks ties (order-independent); PDF rows key on URL + `found_on`. An HTML row with empty content or a challenge page (`corpus.is_challenge_row`: an exact `corpus.CHALLENGE_TITLES` title, or whitespace-normalised casefolded content of at most 1024 characters carrying a `corpus.CHALLENGE_TEXTS` block-page signature, e.g. Incapsula "request unsuccessful. incapsula incident id") never replaces a non-empty one; if both rows are weak the newer wins. Kept-older and doubtful URLs (kept content under half the longest version) go to `_audit/dedupe/<UTC stamp>.tsv` and the `run()` summary; dedupe never acts on doubtful rows. Default mode is unchanged. New `--file NAME` (repeatable) restricts a run to the named crawl files, never touching the others, and always merges 2+ named files into one; a spider missing any named file is skipped with a message.
- **Verification:** `tests/unit/test_quality_dedupe.py`; an offline run on a copy of a real spider's crawl files.

## Known, deliberate inconsistencies (documented, not bugs)

- `compliance_summary` (the audit MD's inline compliance cells) reuses
  `build_report_data`'s refined recs; only a domain the report didn't capture
  falls back to its latest snapshot on disk, assessed unrefined.
- The `_PAGE_PATH` paginated-sitemap probe walks trailing-`/N` URLs; on a
  non-paginated year-archive URL it costs exactly one bounded empty fetch
  (per-cap'd). Assessed and kept.
- Author-attribution comments were cleaned from `core/quality/`;
  the same markers still exist in `core/schemas.py` / `core/extractors.py`
  (outside this tool's scope).
- `.claude/settings.local.json` still allowlists the retired
  `python3 crawl_audit.py` invocation (harmless; user-local file).

## (A) Framework requests still needed for this tool to work fully upstream

The audit reads signals the spiders must *produce*. Outstanding framework changes
(kept out of this copy, which only edits config-level surfaces):

- **Per-crawl stats writer** — the spider's `closed()` handler must write
  `data/<project>/_audit/crawl_stats/<spider>.json` with the HTTP-status histogram
  and Scrapy's final-outcome counters (`responses`, `final_status`, `exceptions`,
  `retries`). The audit uses it for the **dead / blocked / failed** request outcomes
  (and their flags) and to tell `never-ran` from `ran-empty`. Its `sitemap_rejected`
  list (sitemaps the crawl fetched but Scrapy could not parse) raises the
  `sitemap rejected (N)` flag and is listed in *Sitemaps given to spiders*; a file
  without the key never flags.
- **Coverage accounting** — the sitemap spider should record `sitemap_total` /
  `eligible` in that stats file while parsing (point-in-time denominator, no
  sitemap-drift re-fetch).
- **`_is_block_page`** — a shared helper so extraction can distinguish a
  Cloudflare/challenge page from real-but-empty content.
- **`ComplianceFileCapture` extension** — crawl-time capture of `/robots.txt` +
  `/llms.txt` + legal pages; the audit's cross-check treats these as the
  authoritative witness.
- **Extractors date/author merge** — so core-field extraction populates the fields
  the audit checks for `required: true` coverage.
- **`crawl-stats.sh` rewrite** — align the shell run-monitor with the stats-file format.
- **Spider name / domain warning** on `spiders import` (mismatches send crawls to
  the wrong folder and confuse the audit).

**Already upstream — SKIP:** relative-`<loc>` resolution, sitemap `deny`
application, core-field prune.

## (B) Reconcile with the repo that is now AHEAD of this copy

- **Crawl stats** — upstream moved to Pueue + last-item run tracking; this audit reads
  `_audit/crawl_stats/<spider>.json`. Ship the stats writer (A) so both coexist, or
  point the audit at the Pueue/`_stats.json` source.
- **PDFs** — upstream records PDFs as `PDF_MODE` URL-only items; the audit reads that
  row model directly (`metadata_json.content_type = "pdf"`) for its `pdf` column and
  `pdf-only` flag.
- **`FIELD_EXTRACT` → `FIELDS` rename** — point the audit's/overview's schema
  reading at `FIELDS` with a `FIELD_EXTRACT` fallback.

## Open follow-ups (moved here from code comments)

- **Language-aware legal pages** — `legal_links()` matches English-ish LEGAL_WORDS
  against URL paths, missing non-English legal pages (aviso-legal, impressum,
  mentions-legales, 개인정보처리방침…). Plan: spiders record their site's legal URLs at
  build time; compliance treats those as authoritative (not subject to the heuristic).
- **Spider-vs-mini-crawl safety net** — spiders now capture legal pages + PDFs as
  content rows; compliance's own mini-crawl is a second, independent pass. Add a
  compare step that diffs the two sets per domain and flags discrepancies.

## Dropped before merge — the external-PDF lens

The audit originally shipped a third lens: `external_pdf.py`, which ranked each
spider's harvested PDF links by host, wrote `_audit/external_pdf_report.md`, and fed
a PDFs dashboard tab (with a per-project host-exclusion layer,
`_audit/pdf_exclude.json`, to keep the tab readable). It was **cut before merge** on
the requester's call: convoluted and not particularly useful in practice, and
scanning external sources is moving elsewhere, so it does not need to ship here.

What remains is unaffected: the crawler still harvests every PDF link as a URL-only
row (`PDF_MODE` untouched), and the audit keeps the `pdf` / `(N ext)` column, the
same-org vs external split, the `pdf-only` flag, and the PDF-provenance split out of
`versions`. The links themselves live in the crawl output.

## Deferred / out of scope

- The "proj" helper scripts (a project-specific inference pipeline).
- `crawl-status` (the live run-monitor) — separate concern.
- `DATA_DIR` defaults to the RELATIVE `./data` in `core/config.py` — the quality
  tools are cwd-proof via `_env.py`, but the framework-level relativity remains.

---

# Bundled change (merged from request 13): ship the slash-command skills

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-07-09)
- **File:** `.gitignore`
- **Type:** repo configuration

## Problem

`.gitignore` excluded the whole `.claude/` directory. But the quality tool
SHIPS generic slash-command skills in `.claude/commands/` (`spider-review` —
which absorbed the former `spider-repair` — and `spider-slow`, with `spider-align`
later retired and the `project-*` chain added; the team's own project-creation
skill stays local via an explicit ignore entry) — and the audit report + dashboard actively emit
`/spider-review <project> <spiders>` copy-paste commands, so the skills are
part of the product, not local state. With `.claude/` ignored they would
silently vanish from any commit/PR: the dashboard would generate commands that
run nothing for the next user.

## Change

```gitignore
# .claude is local agent state, EXCEPT the shipped slash-command skills
.claude/*
!.claude/commands/
```

(The parent pattern must be `.claude/*`, not `.claude/` — git cannot re-include
a path under an excluded *directory*.) Local agent state (`settings.local.json`
etc.) stays ignored.

## Verification

`git status` shows `.claude/` (the commands) as trackable while
`git check-ignore .claude/settings.local.json` still ignores local settings.
