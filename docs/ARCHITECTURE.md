# Architecture

This document describes the system as implemented, inferred from the
code in `src/handbook/`. It supersedes the pre-V1 aspirational sketch
that previously lived at this path (a five-layer "Capture / Knowledge
/ Learning / Rendering / Interface" diagram that named sources —
AtCoder, LeetCode, manual entry, AI conversation — that are not
implemented). That sketch is a product-vision document, not an
architecture document; the actual vision documents are
`docs/MANIFESTO.md` and `docs/PRODUCT.md`.

## Repository overview

```
src/handbook/
    models/        the CP domain model (no I/O, no rendering)
    core/          the persistence engine (folders, storage, index)
    renderers/     turns domain objects into output: Markdown, HTML, SVG
    graph/         the Knowledge Graph: a derived, in-memory index
    learning/      the Learning Intermediate Representation (LIR)
    learning/compiler/   bridges models -> LIR
    materialize/   creates first-class notes from bare tag references
    evolution/     append-only history of learning events
    canvas/        view-state (node positions) + the embedded HTTP server
    sync/          Codeforces client, CLI, and pipeline orchestration
    utils/         filesystem + slug helpers, no domain knowledge
src/mcp_server/    unimplemented (see docs/ROADMAP.md)
```

## Major packages and their responsibilities

| Package | Responsibility | Depends on |
|---|---|---|
| `handbook.models` | The CP domain model: `KnowledgeItem` and its six subtypes, `Relation`, every enum. Pydantic models, no I/O. | nothing in this project |
| `handbook.core` | Persistence: where an item is stored (`folders.py`), how it's written (`storage.py`), the `Renderer` interface, the id/path index (`index.py`). | `handbook.models`, `handbook.exceptions` |
| `handbook.renderers` (Markdown) | `MarkdownRenderer`: turns a `KnowledgeItem` into a string via Jinja2 templates. | `handbook.core`, `handbook.models` |
| `handbook.graph` | The Knowledge Graph: derives nodes/edges from `KnowledgeItem`/`Relation` instances held in memory; lookup, traversal, search, duplicate detection, export. | `handbook.models` only |
| `handbook.learning` | The Learning Intermediate Representation (LIR): a renderer-independent model of pages/sections/blocks. | nothing in this project (deliberately) |
| `handbook.learning.compiler` | Projects a `KnowledgeItem` + `KnowledgeGraph` into a LIR `Page`. | `handbook.models`, `handbook.graph`, `handbook.learning` |
| `handbook.renderers.notebook` | `NotebookRenderer`: turns a LIR `Page` into static HTML/CSS/SVG. | `handbook.learning` only |
| `handbook.renderers.canvas_renderer` | `CanvasRenderer`: turns a `KnowledgeGraph` into a static Cytoscape.js HTML document. | `handbook.graph` only |
| `handbook.materialize` | Turns bare relation-target strings (e.g. `"Binary Search"`) into real, persisted `Algorithm`/`Pattern`/`Mistake`/`Contest` notes. | `handbook.models`, `handbook.handbook`, `handbook.utils.slug` |
| `handbook.evolution` | Append-only JSON Lines history of solves/growth/mastery, plus pure statistics functions over it. | `handbook.models` (`Problem`), `handbook.graph`, `handbook.learning.enums.ReviewStatus` |
| `handbook.canvas` | `CanvasLayoutStore` (persisted node positions) and `CanvasServer` (HTTP orchestration only). | `handbook.sync.pipeline.load_current_graph`, `handbook.renderers.canvas_renderer` |
| `handbook.sync` | The Codeforces API client, domain mapping, the CLI, and `pipeline.py`, which orchestrates every stage above into `init`/`sync`/`status`/`canvas`. | everything above |

## Data flow

The task brief describes the intended pipeline as:

```
Markdown → Parser → Knowledge Graph → Materialization → Notebook Renderer → Canvas Renderer
```

The implementation's actual data flow is close to this, with two
corrections worth stating plainly (trusting the implementation over
any prior description): there is no Markdown *parser* — nothing reads
rendered Markdown back into memory (see "No vault loader" in
`docs/DESIGN_DECISIONS.md`) — and Materialization happens *before*
compilation/rendering, not after the Notebook Renderer. The actual
sequence, as `handbook.sync.pipeline.run_sync()` executes it:

```
Codeforces submissions (fetched via handbook.sync.codeforces)
        │
        ▼
handbook.sync.mapping        → Problem KnowledgeItems (+ Contest items)
        │
        ▼
Handbook.store()              → Markdown notes written to the vault
        │                       (handbook.core: folders → storage → index)
        ▼
GraphBuilder(known_items)     → KnowledgeGraph               [Knowledge Graph]
        │                       (handbook.graph)
        ▼
compile_notebook_pages()      → one HTML page per item, pre-materialization
        │                       (handbook.learning.compiler + renderers.notebook)
        ▼
MaterializationEngine.materialize()  → new Algorithm/Pattern/Mistake/Contest
        │                              KnowledgeItems, written via Handbook.store()
        │                              (handbook.materialize)               [Materialization]
        ▼
GraphBuilder(known_items + materialized_items)  → a second, richer KnowledgeGraph
        │
        ▼
LearningEvolutionEngine.evolve()      → append-only events written to
        │                               .handbook/evolution/events.jsonl
        │                               (handbook.evolution)
        ▼
build_notebook_site()          → KnowledgeCompiler + NotebookRenderer over
        │                        every item, then a post-processing pass:
        │                        cross-page links, breadcrumbs, prev/next,
        │                        timeline sidebar, dashboard
        │                        (handbook.sync.notebook_site)              [Notebook Renderer]
        ▼
Vault/Notebook/<Kind>/<slug>.html + Vault/Notebook/index.html
```

The Canvas is a separate, read-only projection, not a downstream stage
of the above — it is invoked independently (`cp-handbook canvas`), and
rebuilds its own `KnowledgeGraph` via
`handbook.sync.pipeline.load_current_graph()`, which combines
`SyncState.known_items()` and `MaterializeState.known_items()` without
re-running materialization or any of the notebook-site steps:

```
SyncState.known_items() + MaterializeState.known_items()
        │
        ▼
GraphBuilder → KnowledgeGraph
        │
        ▼
CanvasRenderer.render(graph)  → a self-contained Cytoscape.js HTML document
        │                       (handbook.renderers.canvas_renderer)         [Canvas Renderer]
        ▼
static file (`canvas` command) or served over HTTP (`canvas --serve`,
handbook.canvas.server), with position drags persisted via
handbook.canvas.CanvasLayoutStore
```

See `docs/PIPELINE.md` for exactly what each CLI command does, and
`docs/CANVAS.md` for the canvas subsystem specifically.

## Dependency direction

Dependencies point one way, and it is enforced by what actually
imports what (verified against the source, not just described):

```
handbook.models
      ▲
      │
handbook.core ── handbook.graph
      ▲               ▲
      │               │
handbook.renderers    handbook.learning  (zero imports either direction
(markdown_renderer)   handbook.learning.compiler   with models/core/graph/sync)
      ▲               │
      │               ▼
      │        handbook.renderers.notebook  (imports only handbook.learning)
      │               ▲
      │               │
handbook.materialize   handbook.evolution
      ▲               ▲
      │               │
      └── handbook.sync ──┴── handbook.canvas
                │
          handbook.sync.cli
```

Two independence guarantees are load-bearing enough to be worth
naming explicitly, because they are what let each layer be replaced or
extended without touching the others:

- **`handbook.learning` imports nothing from `handbook.models`,
  `handbook.core`, `handbook.renderers`, or `handbook.sync`, and
  nothing in those packages imports it either** — until
  `handbook.learning.compiler` bridges the two deliberately, one layer
  up. `tests/test_learning_renderer_independence.py` exists
  specifically to keep this true.
- **`handbook.renderers.notebook` imports only `handbook.learning`.**
  It has no knowledge of `Algorithm`, `Problem`, Codeforces, or the
  filesystem beyond `RenderResult.write()`. This is what makes it
  possible to feed it a hand-built `Page` (as `examples/` does for
  golden tests) with no vault, no sync, and no graph in the picture at
  all.

## Architectural principles

These are read off the codebase's actual structure and its own
docstrings, not aspirational:

1. **The vault (Markdown on disk) is the source of truth; everything
   else is a derived index.** `KnowledgeGraph`, the LIR `Page`s, the
   notebook site, the canvas, and the evolution log are all rebuildable
   from `SyncState`/`MaterializeState`'s record of `KnowledgeItem`s.
   None of them are themselves authoritative.
2. **Renderers are independent leaves, not a shared hierarchy.**
   `MarkdownRenderer` implements `handbook.core.renderer.Renderer`
   (`render(item) -> str`). `NotebookRenderer` and `CanvasRenderer`
   deliberately do *not* — one takes a `Page` and returns a
   `RenderResult`, the other takes a `KnowledgeGraph` and returns a
   `RenderResult`. Three genuinely different input/output shapes are
   kept as three small interfaces rather than bent to fit one
   (`docs/ARCHITECTURE_NOTES_NOTEBOOK.md`,
   `docs/ARCHITECTURE_NOTES_CANVAS.md`). `RenderResult` itself lives in
   the shared `handbook.renderers.result` for exactly this reason —
   two unrelated renderers produce the same html/css/assets shape.
3. **Never fabricate content, only structure.** Both
   `handbook.materialize` and `handbook.learning.compiler` independently
   arrived at the same rule: a sparse `KnowledgeItem` produces a
   correspondingly sparse `Page` or note — free-text fields stay blank
   rather than guessed at. See `docs/DESIGN_DECISIONS.md`.
4. **Additions are optional fields with behavior-preserving defaults,
   not redesigns.** Materialization, evolution, and the notebook site
   were each added as new, optional parameters threaded through
   existing signatures (`CompilationContext.evolution`,
   `build_notebook_site(..., evolution=)`), not by changing what any
   existing function required. This is why the test suite grew from
   599 to 644 passing tests with no existing test needing to change.
5. **A graph is a query surface over one `GraphIndex`, not several
   copies of the data.** `KnowledgeGraph` is a facade composing
   `Resolver`, `Traversal`, `SearchEngine`, `DuplicateDetector`, and
   `Exporter`, all constructed around the same `GraphIndex` reference,
   so each is independently unit-testable without a full
   `GraphBuilder.build()`.
6. **Determinism wherever an id or an output could otherwise be
   random or order-dependent.** Compiled `Page`/`Section`/`Block` ids
   are `uuid5`-derived from `(item.id, qualifier)`, materialized item
   ids are `uuid5(NAMESPACE, "{kind}:{slug}")`, evolution event ids are
   `uuid5`-derived from the fact they record, and canvas elements are
   sorted before serialization — all so that re-running the same
   pipeline over the same input produces byte-identical output.

## Why the system is divided this way

The package boundaries track *who is allowed to change independently
of whom*, not just topic area. `handbook.learning` and
`handbook.renderers.notebook` were built with a zero-import constraint
from `handbook.models`/`handbook.sync` specifically so a future
renderer (flashcards, PDF, slides — see `docs/ROADMAP.md`) can be added
by writing a new package that reads the LIR, without touching the
compiler, the graph, or the domain model at all. `handbook.materialize`
and `handbook.evolution` were each added without modifying
`handbook.graph`, `handbook.learning`, or `handbook.renderers.notebook`
— they only added new *items* (materialize) or new *optional context*
(evolution) that those unchanged layers already knew how to consume.
The canvas subsystem (`handbook.canvas` + `handbook.renderers.
canvas_renderer`) was built as a sibling renderer to the notebook, not
a new pipeline stage, for the same reason — see `docs/CANVAS.md` and
`docs/DESIGN_DECISIONS.md` for the specific case against making Canvas
a pipeline stage.
