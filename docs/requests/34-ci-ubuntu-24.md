# Change request: run the test job on Ubuntu 24.04

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-09)
- **File:** `.github/workflows/tests.yml` — the `test` job's `runs-on`
- **Type:** CI fix
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none.

## Problem

GitHub moved the `ubuntu-latest` runner label to Ubuntu 26 from 2026-10-19. Playwright 1.56 (`requirements.txt`) maps Ubuntu 26 to a host platform it has no browser build for, so the `test` job's "Install Playwright browsers" step fails before any test runs, and the matrix cancels the other Python versions. Every PR run since then is red on this step; `main`'s last run (2026-10-17) predates the switch.

## Change

The `test` job runs on `ubuntu-24.04` instead of `ubuntu-latest`. The `security` and `code-quality` jobs install no browser and stay on `ubuntu-latest`.

## Behavior changes

None outside CI. Rejected: upgrading Playwright, which changes the browser every crawl runs on; it can follow separately. The pin can go once the Playwright in `requirements.txt` supports Ubuntu 26.

## Verification

The failing step identified through the Actions jobs API (five PRs, step "Install Playwright browsers"); Playwright 1.56's `hostPlatform.js` returns `ubuntu26.04` for Ubuntu 26 with `isOfficiallySupportedPlatform: false`. The fix is verified by this PR's own CI run.
