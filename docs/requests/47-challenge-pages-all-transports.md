# Change request: challenge pages of other vendors, on every transport

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-16)
- **Files:** `core/block_signals.py` — new `challenge_vendor()`, `refreshes_to_bm_verify()`; `handlers/cloudflare_handler.py` — `_is_blocked()`; `middlewares.py` — new `ChallengePageMiddleware`; `settings.py` — `DOWNLOADER_MIDDLEWARES`
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none.

## Problem

**Two gaps let a challenge page through as an article.**

1. `CloudflareDownloadHandler._is_blocked()` (hybrid) knows Cloudflare's English pages only. It misses AWS WAF ("Human Verification", HTTP 405, or an empty title with HTTP 202), Akamai's bm-verify interstitial, Imperva/Incapsula, the Vercel Security Checkpoint (HTTP 429), and a Cloudflare managed challenge whose title names the site's platform ("Just a moment... | Preservica") or is localized ("Nur einen Moment…") without the word "cloudflare". Such a page is not re-verified; it is passed on as the page.
2. Plain Scrapy HTTP and curl_cffi crawls have no challenge check at all. A challenge served with a 2xx status reaches the spider and is stored as a row.

Saved evidence (all offline): an AWS WAF CAPTCHA page (405) and an AWS WAF token page served for a sitemap (202); an Akamai interstitial with a meta refresh to `?bm-verify=`; a 212-byte Imperva stub and an Imperva "Request unsuccessful" page; a Vercel checkpoint (429); a Preservica-titled and two German-titled Cloudflare managed challenges.

## Change

- `core/block_signals.challenge_vendor(body)` returns the vendor of a challenge page, or None. Every signature pairs markers only the challenge page carries, so a real page that loads a vendor's script, or an article that names the vendor, never matches:
  - Cloudflare: `cf_chl_opt` or `/orchestrate/chl_page/` (the challenge page, not the passive bot-management script on ordinary pages).
  - AWS WAF: `gokuProps` and `awswaf.com`.
  - Akamai: `triggerInterstitialChallenge` and `/_sec/verify` (never `bm-verify` alone; articles link such URLs).
  - Imperva: "Request unsuccessful. Incapsula incident ID", or `_Incapsula_Resource?SWJIYLWA=` on a body under 1 KB (ordinary pages of Imperva sites load the same script).
  - Title-led pages, each title paired with a marker of the same page: "Checking your browser…" with `/__challenge`, `hashcash` or `/hcdn-cgi/jschallenge`; "Verifying connection" with `haphash`; "Vercel Security Checkpoint" with its `vercel.link/security-checkpoint` link. A title alone never matches (the Cloudflare and AWS WAF titles are not used: every saved such page also carries the script markers above).
  - The HTTP status is not used: the same pages come with 200, 202, 403, 405 or 429.
- `_is_blocked()` keeps its own list unchanged and adds `challenge_vendor()`. Exception: an Akamai page that meta-refreshes to `?bm-verify=` stays unblocked, as today, because Scrapy's `MetaRefreshMiddleware` follows the refresh; re-verifying it in the browser would change a working path.
- `ChallengePageMiddleware` (downloader middleware, order 340, every transport) drops a 2xx HTML response that `challenge_vendor()` recognises: logged with URL and vendor, counted as `challenge/<vendor>` in the crawl stats, `IgnoreRequest`. Its order puts it below `SmartProxyMiddleware` (350), `RetryMiddleware` (550) and `MetaRefreshMiddleware` (580), so it sees only the final response.
  - Under the Cloudflare handler it catches only pages the handler passed on without testing them with `_is_blocked()` (on main, every browser_only render); every page the handler does test is blocked there by a superset of these signatures.
  - Passes non-2xx responses (left to `HttpErrorMiddleware`; final status counts unchanged), empty and non-HTML bodies, `robots.txt`/`llms.txt`, requests marked `compliance_file` (set by the crawl-time robots/llms witnesses of PR 4, where present), and sitemap URLs: `sitemap` in path or query, or `.xml` (a rejected sitemap stays visible to the audit).
  - No setting to switch it off: a recognised challenge page is never content.

Not included: DataDome, DDoS-Guard and anubis (no saved page); a status-based rule (no signature needs one).

## Verification

- `tests/unit/test_challenge_pages.py`, 57 cases: each vendor on a trimmed saved page; real-page negatives (an "access_denied" JSON string next to Cloudflare's email script, an ordinary page loading the Imperva script, an article linking `?bm-verify=`, vendor names in text, titles "Un momento histórico…", "One more step…", "Momentum…", "Human verification of …", and each challenge title without its partner marker); `_is_blocked()` on every vendor and the Akamai meta-refresh exception; a hybrid fetch that gets the AWS WAF page goes through the reverify; the middleware drops and counts (also a browser page without Content-Type), passes normal, non-2xx, empty, non-HTML, robots/llms/sitemap/compliance responses, and `MetaRefreshMiddleware` still follows the Akamai page. The nine `_is_blocked()` and hybrid cases fail against main's handler.
- Offline scan of every saved `*.htm*` page under `data/` (16,092 files): 75 recognised (cloudflare 51, browser_check 9, imperva 7, aws_waf 3, akamai 2, haphash 2, vercel 1), each a real challenge page; the two Akamai pages carry the meta refresh, so hybrid follows them as before.
- Full unit suite green; no live fetches.

## Merge notes

- PR 46 changes `_make_response` and the import block of `handlers/cloudflare_handler.py`; this change touches only `_is_blocked()` there (its import is local for that reason), so the two merge in either order.
- With PR 29 (`SiteBlockGuard`): the middleware also reports each drop through a new `SiteBlockGuard.record_challenge()`, kind `challenge` (stats `blocked/challenge`, marker totals, CLI stop message), so a fully challenged site stops instead of dropping page after page. `settings.py` `DOWNLOADER_MIDDLEWARES`: keep both.
- With PR 3 (per-crawl stats file): `closed()` writes `challenges` ({vendor: n} from `challenge/`), summed over legs like the other histograms.
