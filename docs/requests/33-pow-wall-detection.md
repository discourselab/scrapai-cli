# Change request: block detection recognises a proof-of-work wall

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-09)
- **Files:** `core/block_signals.py` — `_CHALLENGE_MARKERS`; `handlers/cloudflare_handler.py` — `_is_blocked()`; `utils/cf_browser.py` — `verify_cloudflare()`
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none.

## Problem

Some sites sit behind haphash, a proof-of-work anti-scraper wall: an HTTP 200 page titled "Verifying connection" whose JavaScript solves a SHA-256 puzzle, posts it to `/_challenge` and reloads into the real page. None of the block checks knew it. It is a 200 with no Cloudflare marker, so `inspect` reported plain HTTP as working and a crawl saved the wall as an article.

In production, one site's crawl saved 21 rows whose title is "Verifying connection" and whose content is the wall's one-line noscript text. Every one of them was a URL the site walls by path.

## Change

- `core/block_signals.py`: `<title>verifying connection</title>` added to `_CHALLENGE_MARKERS`, so `is_blocked()` (and so `inspect`'s transport escalation) treats the wall as a block.
- `handlers/cloudflare_handler.py`: the same title marker in `_is_blocked()`, so a browser-transport crawl reverifies instead of saving the wall.
- `utils/cf_browser.py`: "verifying connection" added to the challenge titles in `verify_cloudflare()`, so the browser keeps waiting while the puzzle runs instead of returning the wall.

## Behavior changes

- Only the page title is matched. The wall's noscript sentence ("AI scrapers break the web…") was rejected as a marker: a real article about scrapers could contain it, and a false hit in the handler drops the page.
- A crawl on plain HTTP or curl_cffi still does not check for walls, as for Cloudflare challenges; `inspect` now reports that the browser is needed, and the spider's transport setting does the rest.

## Verification

- `tests/unit/test_block_signals.py`: `test_pow_wall_blocked` (a trimmed copy of the real wall), `test_article_mentioning_phrase_not_blocked`. `tests/unit/test_cloudflare_handler.py`: `test_detects_pow_wall`. Both wall tests fail on `main`.
- Live, one walled page, 2026-12-09: plain HTTP got the wall (200, 4,238 bytes); `verify_cloudflare()` passed it in 5 s and returned the real page (69,551 bytes). Afterwards plain HTTP from the same IP got the real page, so the wall lets an IP through for a while once a browser has solved it.
