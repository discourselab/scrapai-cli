---
description: Create a new project — interview the user for its goal, scope, exclusions and schema, then write data/<project>/project.json. Step 1 of /project-new → /project-seed → /project-review.
argument-hint: [project-name]
---

You are running `/project-new`. Arguments given: `$ARGUMENTS`

This is step 1 of 3: `/project-new` writes `project.json`, `/project-seed` builds and crawls the spiders, `/project-review` reviews every spider until it is closed. `project.json` is the contract the other two hold every spider to: its goal and content_focus say what is in scope, its exclusions say what is out, its schema says which fields every row must carry. A later skill never asks the user a scope question the file already answers, so the interview is where scope gets settled.

## Rules

- **Interview first, write last.** Ask ONE question at a time and wait for each answer; never batch questions. Never write a value the user did not give or confirm (`CLAUDE.md` §4, [docs/projects.md#interview](../../docs/projects.md#interview)). If the user only wants an ad-hoc scrape, point them to `--project default`, which needs no file.
- **The user's words, tightened.** Draft each field from the user's answers. Make it precise enough for an agent to apply page by page, but never add scope the user did not give.
- **Nothing is written until the user confirms the complete JSON.**

## Name

If a name was given as the argument, use it. Otherwise ask for one. Run `./scrapai projects list` and check whether `data/<name>/project.json` exists: if either shows the name, stop and ask whether to edit that project or pick another name. A name may be nested (`team/project`); the folder is then `data/team/project/`.

## Interview (one question at a time)

1. **Goal**: one or two sentences on what the project collects and what it is for (for example: "Public statements and reports by water utilities, for a searchable research archive").
2. **Content type**: `articles` / `products` / `forums` / `listings` / `mixed`.
3. **Content focus**: which pages count as content. Offer this default and let the user change it: "A page is content if it has its own substantive body text. Pages that only link documents (document indexes) are crawled but not stored as content, so their PDF links are harvested. Under the default `PDF_MODE=links_only`, every PDF link on a crawled page becomes its own URL-only row."
4. **Exclusions**: page types that are out of scope. Offer this default list and let the user add or remove items: taxonomy/tag/category/author/date archives; people/staff/team pages; events; search and filter pages; utility pages (about, contact, donate, login, newsletter); RSS/Atom feeds. Two items are never excluded: `sitemap.xml`, and the listing pages (and their pagination) that lead to content or documents.
5. **Schema**: the fields every row carries. Offer the core fields `title`, `content`, `author`, `published_date` (`core: true`: typed columns, filled by the generic extractors), all optional, plus `url` (required). Ask whether any field must be required and whether any other field is needed (`name:type`; types `string`, `datetime`, `list`, `number`, `url`). Say what an extra field costs: every spider needs its own selector for it, and a spider in the older (non-`sections`) format must then drop the generic extractors (`EXTRACTOR_ORDER: ["custom"]`). A required field fails the Phase 4 test of every spider that cannot fill it, so require only what every page has.
6. **Language or date bounds**: ask only if the user's answers hint at them.
7. **Consolidated government portals** (optional): "Will any site be a consolidated government portal, where every department publishes on one domain?" If yes, interview for `portal_scope` (below). If no, skip it. `/subset-portal` falls back to the goal and content_focus when the block is missing.

### `portal_scope` (only when question 7 is yes)

Ask one question at a time:

- **full**: which kinds of bodies are wholly in scope, so everything they publish is captured. Describe them by remit, not by name, because portals name their departments differently (for example "any body whose remit is water supply or water quality").
- **filtered**: which kinds of bodies are in scope only for part of their work, and the test for when they count (for example "finance bodies, only where they set water tariffs or fund water infrastructure").
- **research**: which government research or statistics bodies to include.
- **keywords**: the search terms that select the in-scope slice of a filtered body, and of the optional portal-wide catch-all. Keep them generous; a missed term silently drops content.
- **catch_all**: whether to add a portal-wide keyword search for bodies nobody listed.

## Write

Assemble the file:

```json
{
  "name": "<name>",
  "goal": "<from 1>",
  "content_type": "<from 2>",
  "content_focus": "<from 3>",
  "exclusions": ["<from 4, one item per string>"],
  "schema": {
    "fields": [
      {"name": "title",          "type": "string",   "required": false, "core": true},
      {"name": "content",        "type": "string",   "required": false, "core": true},
      {"name": "url",            "type": "url",      "required": true},
      {"name": "author",         "type": "string",   "required": false, "core": true},
      {"name": "published_date", "type": "datetime", "required": false, "core": true}
    ]
  },
  "portal_scope": {
    "full": ["<remit>"],
    "filtered": [{"bodies": "<remit>", "counts_when": "<test>"}],
    "research": ["<kind of body>"],
    "keywords": ["<term>", "<term>"],
    "catch_all": true
  },
  "created_at": "YYYY-MM-DD"
}
```

Leave out `portal_scope` when question 7 was no, and add any bounds from question 6 to `content_focus`. Show the COMPLETE JSON and wait for the user's confirmation. Then write `data/<name>/project.json` and give the next step: `/project-seed <name> <site urls or a file of urls>`.
