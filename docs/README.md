# CP Handbook

A local-first, file-based knowledge system for competitive programming.
It turns solved Codeforces problems into a permanent, cross-linked,
continuously-evolving notebook — instead of a pile of solved problems
you'll never look at again.

Everything is stored as plain Markdown in a directory ("vault") on your
own machine. Nothing is sent anywhere except read-only calls to the
public Codeforces API.

## The problem it solves

Competitive programmers solve hundreds of problems and remember very
little of it a year later. Notes, if they exist at all, are scattered,
unlinked, and never revisited. CP Handbook exists so that every solved
problem does three things automatically:

1. Becomes a structured, permanent note (a `Problem`), not a solved
   tab you close.
2. Strengthens the *concepts* behind it — the Algorithm, Pattern, or
   Mistake it was tagged with gets a real page of its own the first
   time it's referenced, and a backlink to this problem forever.
3. Is recorded in an append-only history, so "what did I learn this
   month" is a fact you can look up, not something you have to
   reconstruct from memory.

Nothing is regenerated from scratch and nothing hand-written is ever
silently overwritten (see [Current limitations](#current-limitations)
for the one honest exception to this).

## Major features

- **Six knowledge types** — `Algorithm`, `Problem`, `Pattern`,
  `Mistake`, `Contest`, `Topic` — stored as Markdown notes with YAML
  frontmatter, Obsidian callouts, Mermaid relationship diagrams, and
  Dataview queries. See [Beautiful Note System](#beautiful-note-system).
- **Codeforces sync** — `cp-handbook sync` fetches newly-accepted
  submissions and turns each into a `Problem` note plus a structured
  revision-note scaffold, with tags becoming typed relations to
  Algorithms/Patterns.
- **Knowledge Graph** — an in-memory, derived index of every
  relationship between notes: lookup, traversal, ranked search,
  duplicate detection, and JSON/DOT/NetworkX export. See
  [`docs/KNOWLEDGE_GRAPH.md`](docs/KNOWLEDGE_GRAPH.md).
- **Knowledge Materialization Engine** — the first time a problem
  references "Binary Search" and no such note exists, one is created
  automatically — title, kind, stable id, real backlinks — with its
  free-text fields left blank for you to fill in by hand. See
  [`docs/PIPELINE.md`](docs/PIPELINE.md).
- **Learning Intermediate Representation (LIR) + Notebook Renderer** —
  a renderer-independent model of "learning content" (pages, sections,
  diagrams, memory anchors, review cues), compiled from every
  knowledge item and rendered as static, dependency-free HTML/CSS/SVG.
- **Notebook Site** — every compiled page gets breadcrumbs, prev/next
  navigation, a shared chronological timeline sidebar, and real
  cross-page hyperlinks, plus a dashboard (`Notebook/index.html`) with
  personal statistics, a mastery breakdown, and a review queue.
- **Learning Evolution Engine** — an append-only, idempotent JSON
  Lines history of what was learned and when (solves, knowledge
  growth, mastery milestones), driving the notebook's "Learning
  History" sections and vault-wide Personal Statistics.
- **Canvas** — a Cytoscape.js-powered, spatial view of the whole
  knowledge graph: `cp-handbook canvas` writes a static HTML file;
  `cp-handbook canvas --serve` runs a tiny local server so dragging a
  node persists its position across reloads.

## Installation

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

Set your vault location in `config/settings.toml`:

```toml
[vault]
path = "/absolute/path/to/your/vault"

[codeforces]
handle = ""
```

`vault.path` (and `[codeforces] handle`) can also be set interactively
via `cp-handbook init`, which writes the same file.

## Quick start

```bash
uv run cp-handbook init      # prompts for a CF handle + vault directory
uv run cp-handbook sync      # fetches accepted submissions, builds the vault
uv run cp-handbook status    # what's configured and what's been synced
uv run cp-handbook canvas    # render the current graph as canvas.html
```

`init`/`sync` also accept non-interactive flags:
`cp-handbook init --handle tourist --vault ~/cp-vault`.

You don't need Codeforces to try the persistence engine directly:

```python
from handbook import Handbook
from handbook.models import Algorithm

hb = Handbook()  # defaults to ./vault if config/settings.toml has no path
hb.store(Algorithm(title="Binary Exponentiation"))
```

## Typical workflow

```
solve a problem on Codeforces
        │
        ▼
cp-handbook sync
        │
        ├─ new Problem note + revision-note scaffold
        ├─ first-time tags (algorithms/patterns/mistakes) get a
        │  materialized stub note, if one didn't already exist
        ├─ Notebook site rebuilt: every page recompiled + relinked,
        │  dashboard and timeline refreshed
        ├─ Learning Evolution log gets new solve/growth/mastery events
        └─ canvas.json inputs (graph.json) refreshed
        │
        ▼
open Vault/Notebook/index.html to review, or
cp-handbook canvas --serve to explore the graph spatially
        │
        ▼
fill in the blank intuition/pitfalls/implementation fields by hand
on any materialized stub note, whenever you're ready
```

Every step of `sync` is safe to re-run: already-imported submissions,
already-solved problems, and already-materialized notes are never
reprocessed or duplicated.

## Project structure

```
src/handbook/
    models/          CP domain model: Algorithm, Problem, Pattern, Mistake,
                      Contest, Topic, Relation, and every enum
    core/             persistence engine: folder resolution, storage, the
                      Renderer interface, the id/path index
    renderers/        MarkdownRenderer (Obsidian notes), the notebook/
                      subpackage (HTML/CSS/SVG), canvas_renderer.py
    graph/            the Knowledge Graph: index, resolver, traversal,
                      search, duplicate detection, export
    learning/         the Learning Intermediate Representation (LIR) and
                      its compiler/ subpackage (Knowledge -> LIR)
    materialize/      the Knowledge Materialization Engine
    evolution/         the Learning Evolution Engine (append-only history)
    canvas/            the layout-position store + the embedded HTTP server
    sync/              the Codeforces client, mapping, CLI, and the
                       pipeline that orchestrates every stage above
    utils/            filesystem + slug helpers
src/mcp_server/       empty scaffolding — see Current limitations
templates/            Jinja2 templates for the Markdown renderer
examples/             checked-in LIR fixtures used by golden tests
tests/                644 tests across ~74 files
docs/                 this documentation
config/settings.toml  vault path, Codeforces handle, template path
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for how these
packages depend on each other and why they're divided this way.

## Current capabilities

- Import a Codeforces handle's full submission history (solved and
  unsolved) into a structured vault, safely re-runnable.
- Render every knowledge item as an Obsidian-flavored Markdown note
  with callouts, a Mermaid relationship diagram, and Dataview queries.
- Auto-materialize stub Algorithm/Pattern/Mistake/Contest notes from
  tag references, without inventing any content.
- Build and query an in-memory knowledge graph: lookup by id/slug/
  alias/title, backlinks, shortest path, topological sort, cycle
  detection, ranked search, duplicate detection.
- Compile every knowledge item into a renderer-independent Page and
  render it as a linked, navigable static HTML notebook site with a
  dashboard, a shared timeline, and a review queue.
- Record an append-only, idempotent history of solves, knowledge
  growth, and mastery milestones, and surface it as per-page "Learning
  History" sections and vault-wide personal statistics.
- Render the whole knowledge graph as an interactive Cytoscape.js
  canvas, either as a static file or a locally-served page with
  persisted, draggable node positions.
- `--rebuild-history`: rebuild every derived artifact (graph, notebook,
  evolution log) from the raw stored submission history, with a
  determinism check.

## Current limitations

- **No vault loader.** Nothing reads a `Problem`/`Algorithm`/etc.
  Markdown note's frontmatter back into memory. The graph, the
  compiler, and every rebuild all work from `SyncState`'s/
  `MaterializeState`'s own serialized copies of each item — so a hand
  edit made directly in Obsidian is invisible to the system until a
  vault loader exists. This is also *why* hand edits are safe: nothing
  can accidentally overwrite them, because nothing reads them back.
- **Materialized stub notes are written once, ever.** If you don't
  fill one in, it stays a blank shell forever; its backlinks stay
  live, but its own file is never touched again automatically.
- **A materialized `Contest`'s problem list is a snapshot**, taken the
  first time any problem from it is synced. Upsolving more problems
  from the same contest later doesn't retroactively add them, absent a
  vault loader.
- **Codeforces only.** Adding another judge means writing its own
  client alongside `handbook/sync/codeforces.py` and its own mapping
  module; nothing downstream of a `Problem` needs to change.
- **Mastery has no recency decay.** `mastery_for_count()` is a fixed
  threshold table (0 solves → New, 1–2 → Learning, 3–4 → Due, 5+ →
  Mastered) anchored to solve count, not wall-clock time. A real
  spaced-repetition scheduler is future work.
- **The canvas server is a local dev tool, not a service.** No auth,
  no request-size limits, binds to `127.0.0.1` only, and rebuilds the
  full graph on every request.
- **`src/mcp_server/` and `handbook/search.py`, `handbook/git.py`,
  `handbook/config.py` are empty placeholder files.** They're not
  imported anywhere. See [`docs/ROADMAP.md`](docs/ROADMAP.md) — this
  is scaffolding for planned work, not a bug, but it means no AI/MCP
  workflow, no full-text search CLI, and no git auto-commit are
  actually implemented yet, despite `[git] auto_commit = true`
  existing as a config key.
- **Single user, single machine.** No sync-across-devices, no
  multi-user support, no cloud storage.

## Screenshots

Algorithm page, with the rating histogram and recent-activity sections
the Learning Evolution Engine adds:

![Evolved algorithm page](screenshots/evolved_algorithm_page.png)

The notebook dashboard — personal statistics, mastery breakdown, and
review queue, generated by the Notebook Site layer:

![Notebook dashboard](screenshots/notebook_dashboard.png)

A materialized (auto-created stub) page:

![Materialized algorithm page](screenshots/materialized_algorithm_page.png)

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — packages, data
  flow, dependency direction.
- [`docs/PIPELINE.md`](docs/PIPELINE.md) — exactly what each CLI
  command does, stage by stage.
- [`docs/KNOWLEDGE_GRAPH.md`](docs/KNOWLEDGE_GRAPH.md) — node/edge
  types, invariants, shadow nodes.
- [`docs/CANVAS.md`](docs/CANVAS.md) — the canvas renderer, server,
  and layout store.
- [`docs/DESIGN_DECISIONS.md`](docs/DESIGN_DECISIONS.md) — the
  significant architectural choices and their trade-offs.
- [`docs/TESTING.md`](docs/TESTING.md) — testing philosophy and what
  each test class guards against.
- [`docs/RETROSPECTIVE.md`](docs/RETROSPECTIVE.md) — what worked,
  what was rejected, what would change.
- [`docs/ROADMAP.md`](docs/ROADMAP.md) — Version 1 (this) vs. Version
  2 (direction only).

Per-chunk engineering notes (`docs/ARCHITECTURE_NOTES_*.md`,
`docs/DEVELOPER_NOTES_SYNC.md`) are preserved as historical primary
sources with more implementation detail than the documents above; they
were written as each subsystem was built and are not all still
accurate about the *current* state of the code (later chunks changed
some of their assumptions) — treat the documents above as current, and
the per-chunk notes as historical context. `docs/MANIFESTO.md` and
`docs/PRODUCT.md` are product-vision documents, not architecture.

## Testing

```bash
uv run pytest -q
uv run ruff check src tests
```

644 tests across ~74 files. See [`docs/TESTING.md`](docs/TESTING.md).
