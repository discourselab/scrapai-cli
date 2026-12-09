# Change request: the launcher always runs in the project's own venv

- **Status:** IMPLEMENTED IN THIS INSTANCE (2026-12-09)
- **File:** `scrapai` — `auto_activate_venv()`
- **Type:** framework change (bugfix)
- **Requested by:** @MirjamOdile
- **Docs made wrong:** none.

## Problem

`auto_activate_venv()` returned early whenever Python ran in any venv, so a different active venv (one activated in the shell, or inherited by the Pueue daemon from the shell that started it) ran scrapai with that venv's packages. Without scrapai's dependencies it fails at import (`No module named 'click'`); with other versions of them it runs on the wrong ones silently.

## Change

The launcher re-execs with `<repo>/.venv` (or `venv`) unless `sys.prefix` already is that directory. `SKIP_VENV_CHECK` and `AIRFLOW_HOME` still skip the check, and with no project venv it runs as before.

## Behavior changes

Only a run from a different venv changes: it now switches to the project's venv instead of staying.

## Verification

Live, `scrapai --version` from three interpreters, old launcher vs new: an unrelated venv without the dependencies (old: `ModuleNotFoundError: No module named 'click'`; new: runs), system Python and the project venv (both run, unchanged).
