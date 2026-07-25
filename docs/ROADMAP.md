# Roadmap

## Version 1 (implemented)

Everything below exists in the current codebase and is covered by the
test suite. This is a description of what V1 *is*, not a plan.

**Knowledge model & persistence**
- Six knowledge types (`Algorithm`, `Problem`, `Pattern`, `Mistake`,
  `Contest`, `Topic`) with typed `Relation` edges and a lenient enum
  vocabulary.
- File-based storage: Markdown + YAML frontmatter, one folder per
  type, an id/path index, id-based update-vs-collision duplicate
  policy.
- Obsidian-flavored rendering: callouts, Mermaid relationship
  diagrams, Dataview queries, `<!-- ai:*:start/end -->` markers around
  hand-written prose (the markers exist; nothing currently reads or
  writes through them programmatically).

**Codeforces integration**
- `init` / `sync` / `status` / `canvas` CLI, backed by a read-only
  Codeforces client (`user.status`, `contest.list`).
- Full and incremental sync, safe to re-run, with `--rebuild-history`
  for recovering derived state from raw submission history plus a
  determinism check.
- Structured revision-note scaffolding (mechanically-derivable fields
  only; reasoning-dependent sections left blank for a person to fill
  in).

**Knowledge Graph**
- In-memory derived graph: lookup, traversal (reachability, shortest
  path, topological sort, cycle detection), ranked search, duplicate
  detection (titles, aliases, near-duplicate names, duplicate edges),
  JSON/DOT/NetworkX export.
- Deterministic shadow nodes for unresolved relation targets.

**Knowledge Materialization**
- Automatic, one-time creation of structural (never content-invented)
  Algorithm/Pattern/Mistake/Contest notes from tag references, with
  real backlinks computed live from the graph.

**Learning Intermediate Representation & rendering**
- A renderer-independent `Page`/`Section`/`Block` model
  (`handbook.learning`), with text, code, diagrams, memory anchors,
  and review cues.
- A Knowledge → LIR compiler, one per knowledge type.
- A static HTML/CSS/SVG notebook renderer with three built-in themes,
  no JavaScript, no external dependency.
- A notebook site layer: cross-page links, breadcrumbs, prev/next,
  timeline sidebar, and a dashboard (personal statistics, mastery
  breakdown, review queue, browse-by-kind).

**Learning Evolution**
- An append-only, idempotent event log (solves, knowledge growth,
  mastery milestones), anchored to the vault's own latest activity.
- A fixed mastery-threshold formula and deterministic, pure statistics
  functions (rating growth, learning velocity, solve streaks) built on
  top of it.

**Canvas**
- A Cytoscape.js-based spatial graph view: static file or locally
  served, with click-to-highlight-neighborhood interaction and
  persisted, draggable node positions.

**Not yet built, despite scaffolding existing for it**: `src/mcp_server/`
and `handbook/search.py`/`git.py`/`config.py` are present as empty
files. They indicate planned surface area, not shipped functionality
— see "Version 2" below.

## Version 2 (future direction)

This section is intentionally high-level product direction, not an
implementation plan — consistent with `docs/PROJECT_DIRECTION.md`'s
own framing that the next phase is about the *learning experience*,
not more infrastructure. None of the following has a chosen design;
listing something here is not a commitment to the approach that
happened to be considered when V1 architecture notes flagged it as
deferred.

- **A vault loader.** Read hand-edited Markdown notes back into
  `KnowledgeItem`s. This is the highest-leverage single piece of
  future work named repeatedly across V1's own design notes — it
  would unlock safe reconciliation of materialized items,
  growing a `Contest`'s problem list over time, and hand-corrections
  to `EvolutionLog`.
- **Additional judges.** AtCoder is named in existing notes as the
  natural next client alongside Codeforces; the domain model and
  everything downstream of a `Problem` KnowledgeItem needs no change
  to support one.
- **AI-assisted note authoring**, working within the existing
  `<!-- ai:*:start/end -->` boundary markers already present in
  rendered notes — this is presently unimplemented; the markers exist,
  nothing writes through them.
- **MCP integration**, via the currently-empty `src/mcp_server/`
  package, for AI-assisted workflows against the vault (search,
  question-answering, guided note-filling) — consistent with
  `docs/PRODUCT.md`'s "AI Responsibilities" (the AI asks questions,
  finds patterns, links knowledge — it does not replace thinking).
- **A real spaced-repetition / review-scheduling engine**, superseding
  the fixed mastery-threshold table with something that accounts for
  recency and forgetting — `ReviewCue`'s own docstring already names
  this as deferred future work.
- **Additional renderers** on top of the existing LIR: flashcards,
  handwritten-style notes, PDF, slides — all named in
  `docs/PRODUCT.md`'s "Outputs" as intended to come from the same one
  knowledge representation already built.
- **Canvas hardening and scale**, if the tool grows past local,
  single-user use: scoped/bulk graph queries, semantic zoom, request
  caching, basic auth — see `docs/CANVAS.md`'s "Future improvements."
- **Additional interfaces** beyond the CLI — `docs/ARCHITECTURE.md`'s
  predecessor named desktop/tablet/phone/AI-chat surfaces; none of
  these have any implementation today, and none has been designed.

Prioritization among these is explicitly out of scope for this
document, per the constraint that Version 2 stays product direction,
not a plan.
