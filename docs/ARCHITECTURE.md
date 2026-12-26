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
    notes/         reads notes back, and updates them around typed text
    renderers/     turns domain objects into output: Markdown, HTML, SVG
    graph/         the Knowledge Graph: a derived, in-memory index
    learning/      the Learning Intermediate Representation (LIR)
    learning/compiler/   bridges models -> LIR
    materialize/   creates first-class notes from bare tag references
    evolution/     append-only history of learning events
    canvas/        view-state (node positions) + the embedded HTTP server
    sync/          Codeforces client, vault loader, CLI, and pipeline
                   orchestration
    utils/         filesystem, slug and link helpers, no domain knowledge
    handbook.py    `Handbook`: store, create, refresh and edit notes
    config.py      the settings
    search.py      search over the vault
    fill.py        writes into blank sections, and nowhere else
    git.py         commits the vault
src/mcp_server/    the MCP server: `tools.py` is what it can do,
                   `server.py` how an assistant gets to it
```

## Major packages and their responsibilities

| Package | Responsibility | Depends on |
|---|---|---|
| `handbook.models` | The CP domain model: `KnowledgeItem` and its six subtypes, `Relation`, every enum. Pydantic models, no I/O. | `handbook.utils.slug` |
| `handbook.core` | Persistence: where an item is stored (`folders.py`), how it's written (`storage.py`), the `Renderer` interface, the id/path index (`index.py`). | `handbook.models`, `handbook.exceptions`, `handbook.utils` |
| `handbook.notes` | What a Markdown file says: its properties and body (`note.py`), what each section of a template holds (`content.py`), an item with all of that laid on top (`overlay.py`). And the only way to change an existing note (`refresh.py`). | `handbook.models`, the Markdown renderer and its templates |
| `handbook.handbook` | `Handbook`, the one door to the vault's notes: `store()` a new one, `refresh()` or `edit()` an existing one. | `handbook.core`, `handbook.notes`, `handbook.renderers` (Markdown), `handbook.config` |
| `handbook.config` | The settings: which file they're in, and what they say. | nothing in this project |
| `handbook.renderers` (Markdown) | `MarkdownRenderer`: turns a `KnowledgeItem` into a string via Jinja2 templates. | `handbook.core`, `handbook.models` |
| `handbook.graph` | The Knowledge Graph: derives nodes/edges from `KnowledgeItem`/`Relation` instances held in memory; lookup, traversal, search, duplicate detection, export. | `handbook.models` only |
| `handbook.learning` | The Learning Intermediate Representation (LIR): a renderer-independent model of pages/sections/blocks. | nothing in this project (deliberately) |
| `handbook.learning.compiler` | Projects a `KnowledgeItem` + `KnowledgeGraph` into a LIR `Page`, typed Markdown included. | `handbook.models`, `handbook.graph`, `handbook.learning`, `handbook.evolution` |
| `handbook.renderers.notebook` | `NotebookRenderer`: turns a LIR `Page` into static HTML/CSS/SVG. | `handbook.learning` only |
| `handbook.renderers.canvas_renderer` | `CanvasRenderer`: turns a `KnowledgeGraph` into a static Cytoscape.js HTML document. | `handbook.graph` only |
| `handbook.materialize` | Turns bare relation-target strings (e.g. `"Binary Search"`) into real, persisted `Algorithm`/`Pattern`/`Mistake`/`Contest` notes. | `handbook.models`, `handbook.handbook`, `handbook.utils.slug` |
| `handbook.evolution` | Append-only JSON Lines history of solves/growth/mastery, plus pure statistics functions over it. | `handbook.models` (`Problem`), `handbook.graph`, `handbook.learning.enums.ReviewStatus` |
| `handbook.canvas` | `CanvasLayoutStore` (persisted node positions) and `CanvasServer` (HTTP orchestration only). | `handbook.sync.pipeline.load_current_graph`, `handbook.renderers.canvas_renderer` |
| `handbook.sync` | The Codeforces API client and domain mapping; `vault.py`, the vault loader; `problems.py` and `contests.py`, which keep those notes current; `pipeline.py`, which orchestrates every stage; and the CLI. | everything above |
| `handbook.search` | Search over titles, aliases, tags and note text. | `handbook.sync.vault`, `handbook.graph.search` |
| `handbook.fill` | Writes into a section nobody has written in yet. | `handbook.sync.vault`, `handbook.notes`, `handbook.handbook` |
| `handbook.git` | Commits the vault, if it's a repository of its own. | nothing in this project |
| `mcp_server` | The MCP server. | `handbook.sync.vault`, `handbook.search`, `handbook.fill`, `handbook.graph`, `handbook.evolution`, `handbook.config` |

## Data flow

`handbook.sync.pipeline.run_sync()` has two halves. The first one is
about Codeforces, and ends with every problem's note being up to date.
The second one (`_derive()`) starts from the vault, and is the same code
for a sync and for `--rebuild-history`:

```
Codeforces submissions (fetched via handbook.sync.codeforces)
        │
        ▼
SyncState                     → every submission kept, accepted or not;
        │                       contest names asked for once
        ▼
ProblemNotes.sync()           → one Problem note per problem: written if it's
        │                       new, its generated lines refreshed if not
        │                       (handbook.sync.problems)
 ═══════╪══════════════════════════════════════════════════════════════════
        ▼
read_vault()                  → every KnowledgeItem as its notes have it
        │                       (handbook.sync.vault)               [Vault loader]
        ▼
MaterializationEngine.materialize()  → notes for the algorithms, patterns,
        │                              mistakes and contests that problems
        │                              mention and nobody has written yet
        │                              (handbook.materialize)       [Materialization]
        ▼
ContestNotes.bring_up_to_date()      → one note per contest, under its real
        │                              name, with its problems linked
        │                              (handbook.sync.contests)
        ▼
read_vault(), again if either of those changed anything
        │
        ▼
_publish(items)               → nothing below reads or writes a note
        │
        ├─ GraphBuilder(problems)        → .handbook/graph.json     [Knowledge Graph]
        ├─ compile_notebook_pages()      → one HTML page per problem
        │                                  (handbook.learning.compiler +
        │                                  renderers.notebook)
        ├─ GraphBuilder(all items)       → a second, richer KnowledgeGraph
        ├─ LearningEvolutionEngine.evolve()  → new events appended to
        │                                      .handbook/evolution/events.jsonl
        │                                      (handbook.evolution)
        └─ build_notebook_site()         → KnowledgeCompiler + NotebookRenderer
                                           over every item, then a post-
                                           processing pass: cross-page links,
                                           breadcrumbs, prev/next, timeline
                                           sidebar, dashboard
                                           (handbook.sync.notebook_site)
                                                                    [Notebook Renderer]
        ▼
<vault>/Notebook/<Kind>/<slug>.html + <vault>/Notebook/index.html
```

### Reading the vault back

`handbook.sync.vault.load_vault()` is where everything that wants to know
what's in a vault starts: the pipeline, the canvas, search, and the MCP
server. It combines three things:

1. **What was saved** — `SyncState`'s problems and `MaterializeState`'s
   items. Each saved copy is the item *exactly as its note was last
   written from it*.
2. **What the notes say**, laid on top. `handbook.notes.content` knows the
   layout of every template, so it can tell which section a sentence is in
   and which words are the template's own. Where a note and the saved copy
   differ, the note wins, except for what follows from the submissions.
   Text that belongs to no field ends up in `extra_notes`, never nowhere.
3. **Notes nobody but the vault's owner knows about.** Any Markdown file
   in one of the vault's folders is an item of that folder's kind.

Nothing the overlay produces is ever saved. A saved copy that included
hand edits could no longer tell the next refresh which lines are
generated — see "Updating a note without losing what was typed" in
`docs/DESIGN_DECISIONS.md`.

### The canvas and the other readers

The canvas is a separate, read-only projection, not a downstream stage
of the above — it is invoked independently (`cp-handbook canvas`), and
builds its own `KnowledgeGraph` via
`handbook.sync.pipeline.load_current_graph()`, without re-running
materialization or any of the notebook-site steps:

```
load_vault()
        │
        ├─ GraphBuilder → KnowledgeGraph → CanvasRenderer.render(graph)
        │        → a self-contained Cytoscape.js HTML document, as a static
        │          file (`canvas`) or served over HTTP (`canvas --serve`,
        │          handbook.canvas.server), with position drags persisted via
        │          handbook.canvas.CanvasLayoutStore          [Canvas Renderer]
        │
        ├─ handbook.search.search()    → `cp-handbook search`
        │
        └─ mcp_server.tools            → `cp-handbook-mcp`
```

See `docs/PIPELINE.md` for exactly what each CLI command does, and
`docs/CANVAS.md` for the canvas subsystem specifically.

## Dependency direction

Dependencies point one way, and it is enforced by what actually
imports what (verified against the source, not just described):

```
cp-handbook (handbook.sync.cli)          cp-handbook-mcp (mcp_server)
        │                                        │
        ├── handbook.git                         │
        ├── handbook.canvas ──┐                  │
        ▼                     ▼                  │
handbook.sync.pipeline (and .problems, .contests, .notebook, .notebook_site)
        │                                        │
        │        handbook.search   handbook.fill ┤
        │               │                │       │
        ▼               ▼                ▼       ▼
handbook.sync.vault  (the vault loader, and the saved state it starts from)
        │
        ▼
handbook.materialize
        │
        ▼
handbook.handbook ──► handbook.config
        │
        ▼
handbook.notes ──► handbook.renderers (markdown_renderer) ──► handbook.core
                                                                  │
                                                                  ▼
                                                          handbook.models
                                                                  ▲
handbook.learning.compiler ──► handbook.evolution ──► handbook.graph
        │                            │
        ▼                            ▼
handbook.learning  (imports nothing else of this project)
        ▲
        │
handbook.renderers.notebook  (imports only handbook.learning)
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
   from the notes and the submission history `SyncState` keeps. None of
   them are themselves authoritative.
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
4. **Nothing typed is ever lost.** Code that runs without somebody
   watching never writes over a note: it creates one that isn't there, or
   refreshes the lines it generated itself. `refresh_note()` checks its
   own result, and raises rather than return one with a typed line
   missing. A note that has to go is moved to `.handbook/removed/`.
5. **Additions are optional fields with behavior-preserving defaults,
   not redesigns.** Materialization, evolution, and the notebook site
   were each added as new, optional parameters threaded through
   existing signatures (`CompilationContext.evolution`,
   `build_notebook_site(..., evolution=)`), not by changing what any
   existing function required.
6. **A graph is a query surface over one `GraphIndex`, not several
   copies of the data.** `KnowledgeGraph` is a facade composing
   `Resolver`, `Traversal`, `SearchEngine`, `DuplicateDetector`, and
   `Exporter`, all constructed around the same `GraphIndex` reference,
   so each is independently unit-testable without a full
   `GraphBuilder.build()`.
7. **Determinism wherever an id or an output could otherwise be
   random or order-dependent.** Compiled `Page`/`Section`/`Block` ids
   are `uuid5`-derived from `(item.id, qualifier)`, a problem's id from
   its Codeforces number, materialized item ids are
   `uuid5(NAMESPACE, "{kind}:{slug}")`, evolution event ids are
   `uuid5`-derived from the fact they record, and canvas elements are
   sorted before serialization — all so that re-running the same
   pipeline over the same input produces byte-identical output. A
   rebuild checks that it did.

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
