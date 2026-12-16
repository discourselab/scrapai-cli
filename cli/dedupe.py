"""Dedupe command — consolidate & dedupe a project's crawl output.

MUTATING and deliberate: kept SEPARATE from `audit` so a read-only "show me quality" run
can never silently rewrite your data. The audit surfaces which spiders have duplicates and
the exact command; running it is always this explicit, separate call.

Reversible: every source file is renamed aside as `*.superseded-<UTC stamp>` before the
consolidated file is written; an existing backup is never overwritten and nothing is
auto-deleted.
"""

from types import SimpleNamespace

import click

from core.quality import dedupe as dedupe_engine
from core.quality.crawl_audit import project_exists


@click.command()
@click.option("--project", "-p", required=True, help="Project name (required)")
@click.option(
    "--only", multiple=True, help="restrict to these spider names (repeatable)"
)
@click.option(
    "--file",
    "files",
    multiple=True,
    help="only these crawl files (basename, repeatable); others are never touched. "
    "2+ named files are always merged into one; a spider missing any is skipped",
)
@click.option(
    "--latest-only",
    is_flag=True,
    help="keep only the newest row per URL (PDF rows: per URL + found_on); default keeps "
    "distinct-content versions and collapses only identical re-scrapes",
)
def dedupe(project, only, files, latest_only):
    """Consolidate & dedupe each spider's crawls/*.jsonl into one file (reversible).

    Default keys on URL + content fingerprint: collapses identical re-scrapes but keeps
    genuinely-changed versions of a page. --latest-only keeps just the newest row per URL
    (PDF rows: per URL + found_on); an empty/challenge row never replaces a non-empty one,
    and such cases are listed in _audit/dedupe/<UTC stamp>.tsv. --file limits a run to the
    named crawl files and always merges 2+ of them into one.

    \b
    Examples:
        ./scrapai dedupe --project news
        ./scrapai dedupe --project news --only acme_org
        ./scrapai dedupe --project myproject --latest-only
        ./scrapai dedupe -p news --only acme_org --file a.jsonl --file b.jsonl
    """
    if not project_exists(project):
        raise click.ClickException(
            f"No project named '{project}'. Dedupe only runs on an existing project. "
            f"Run `./scrapai projects list` to see existing projects. Nothing was created."
        )

    opts = SimpleNamespace(
        only=list(only) or None, files=list(files) or None, latest_only=latest_only
    )
    dedupe_engine.run(project, opts)
