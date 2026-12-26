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
  hand-written prose.
- A vault loader: hand-written sections, corrected properties, links and
  whole notes of one's own reach the graph, the notebook and search.
- Notes that are updated in place, without touching what was typed.
- Search over titles, aliases, tags and note text.
- Settings in one place, for a checkout and for an installed package.
- Optional commits of the vault after each sync.

**Codeforces integration**
- `init` / `sync` / `search` / `status` / `canvas` CLI, backed by a
  read-only Codeforces client (`user.status`, `contest.list`).
- Full and incremental sync, safe to re-run, with `--rebuild-history`
  for building everything derived again, offline, plus a determinism
  check.
- One note per contest, under its real name, with every problem tried
  so far linked.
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
  Algorithm/Pattern/Mistake/Contest notes from references, with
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

**MCP server**
- `cp-handbook-mcp`, a small stdio server for AI assistants: search, read
  a note, related notes and backlinks, the review queue, recurring
  mistakes, and one tool that writes, into a section that's still blank.

## Version 2 (future direction)

This section is intentionally high-level product direction, not an
implementation plan — consistent with `PROJECT_DIRECTION.md`'s
own framing that the next phase is about the *learning experience*,
not more infrastructure. None of the following has a chosen design;
listing something here is not a commitment to the approach that
happened to be considered when V1 architecture notes flagged it as
deferred.

- **Additional judges.** AtCoder is named in existing notes as the
  natural next client alongside Codeforces; the domain model and
  everything downstream of a `Problem` KnowledgeItem needs no change
  to support one.
- **More help from an assistant.** The MCP server can look things up
  and take something down in a blank section, and that's all. Anything
  beyond it — suggesting links, compressing an explanation — has to stay
  within `docs/PRODUCT.md`'s "AI Responsibilities": the AI asks
  questions, finds patterns, links knowledge; it does not replace
  thinking.
- **A real spaced-repetition / review-scheduling engine**, superseding
  the fixed mastery-threshold table with something that accounts for
  recency and forgetting — `ReviewCue`'s own docstring already names
  this as deferred future work.
- **Additional renderers** on top of the existing LIR: flashcards,
  handwritten-style notes, PDF, slides — all named in
  `docs/PRODUCT.md`'s "Outputs" as intended to come from the same one
  knowledge representation already built.
- **Topic pages.** `Topic` notes are read, searched and linked, but the
  notebook has no page for them: compiling one means gathering what its
  algorithms and problems say, not showing fields of its own.
- **Canvas hardening and scale**, if the tool grows past local,
  single-user use: scoped/bulk graph queries, semantic zoom, request
  caching, basic auth — see `docs/CANVAS.md`'s "Future improvements."
- **Additional interfaces** beyond the CLI — `docs/ARCHITECTURE.md`'s
  predecessor named desktop/tablet/phone/AI-chat surfaces; none of
  these have any implementation today, and none has been designed.

Prioritization among these is explicitly out of scope for this
document, per the constraint that Version 2 stays product direction,
not a plan.
