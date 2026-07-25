# Design Decisions

The significant architectural choices in this codebase, why they were
made, what else was considered, and what was traded away. Distilled
from the per-chunk `docs/ARCHITECTURE_NOTES_*.md` files and
`docs/DEVELOPER_NOTES_SYNC.md`, which remain the primary source for
more detail than fits here.

## Pure renderer functions (`CanvasRenderer`, `NotebookRenderer`)

**Problem.** Something needs to turn a `KnowledgeGraph`/`Page` into
displayable output, and that output needs to be testable without a
filesystem, a vault, or a browser.

**Alternatives considered.** Rendering could write directly to disk as
part of producing output (mixing "compute the HTML" with "persist
it"), or could be a method on `KnowledgeGraph`/`Page` themselves.

**Chosen solution.** `render()` takes the data structure and returns a
`RenderResult` (html + css + assets), performing zero I/O.
`RenderResult.write(dir)` — a separate, shared primitive — is the only
thing that touches disk. `tests/test_canvas_renderer.py` has an
explicit `test_render_never_touches_the_filesystem`.

**Trade-off.** An extra object (`RenderResult`) and an extra step
(`.write()`) versus a renderer that "just saves the file" — but this
is what makes `CanvasRenderer` testable as a pure function, and what
let it be reused identically by both the static-file `canvas` command
and the embedded server's `GET /` handler.

## Separate layout store, decoupled from the renderer

**Problem.** A dragged node's position needs to persist across a
server restart, but nothing about rendering the graph should have to
know how or where that happens.

**Alternatives considered.** Store positions as a field on
`KnowledgeGraph` or `Node`; store them inside the rendered HTML file
itself (re-parsed on load); couple `CanvasRenderer` directly to a
storage format.

**Chosen solution.** `handbook.canvas.CanvasLayoutStore` is a wholly
separate, small package — persistence/bookkeeping, the same category
`handbook.core.index.StorageIndex` occupies. `CanvasRenderer` accepts
`positions: dict[str, tuple[float, float]]` as a plain, renderer-agnostic
argument; it has zero import of `handbook.canvas`. The server is what
reads the store and unpacks it into that plain dict.

**Trade-off.** Three small pieces (store, renderer, server) that must
each be reviewed and tested, versus one that does everything — chosen
specifically so the layout store could be reviewed and tested entirely
on its own merits (it shipped as its own PR before the server existed
at all).

## View state (layout) kept outside the `KnowledgeGraph`

**Problem.** Where does "the user dragged this node here" live,
relative to "this node exists and relates to that one"?

**Chosen solution.** Node positions are never part of `KnowledgeGraph`,
`Node`, or any exported graph format (`export_json`/`export_dot`/
`export_networkx`). They live only in `CanvasLayoutStore`, keyed by
node id, entirely separate from the graph itself.

**Why.** The graph is a derived index, rebuildable at any time from
`SyncState`/`MaterializeState`. If position were part of it, every
graph rebuild (which happens on *every* `sync`) would need to either
preserve or discard view state as a special case. Keeping them
separate means the graph can be freely rebuilt without any coordination
with view state at all — the renderer just re-applies whatever
positions the store currently has, as an overlay, after layout runs.

**Trade-off.** A node id renamed or removed upstream leaves an
orphaned entry in `layout.json` (see `docs/CANVAS.md`) — an accepted,
currently-unreconciled cost of keeping the two fully decoupled.

## Embedded server as orchestration only

**Problem.** `handbook.canvas.server` needs to serve a rendered graph
and accept position updates, without becoming a second place that
duplicates rendering or storage logic.

**Chosen solution.** The server is "kept deliberately dumb," per
explicit review feedback: it calls `load_current_graph()`, hands the
result to `CanvasRenderer().render(...)`, serves the returned HTML,
and calls `CanvasLayoutStore(...).all()`/`.set(...)` — nothing else.
It has no import of `handbook.graph` and the word "Cytoscape" appears
nowhere in its code. `tests/test_canvas_server.py` reads the module's
own source and asserts these boundaries directly, not just by
convention.

**Trade-off.** This means fixing a rendering or storage bug can never
be done by patching the server — which is the point: a server that
*could* special-case its own rendering would inevitably drift from
what the static-file `canvas` command produces.

## Renderer independence from persistence

**Problem.** Should `NotebookRenderer`/`CanvasRenderer` know about
`Handbook`, `StorageEngine`, or the vault filesystem layout?

**Chosen solution.** No. Both take purely in-memory inputs (`Page`,
`KnowledgeGraph`) and return `RenderResult`. Persisting is always a
separate, explicit `.write()` call made by the caller
(`compile_notebook_pages`, the `canvas` CLI command, the server).

**Why.** This is what makes `NotebookRenderer` testable against a
hand-built `Page` from `examples/` with no vault, no sync, and no
graph involved at all (`tests/test_notebook_golden.py`), and what let
`CanvasRenderer` be built and reviewed as its own PR before any CLI
command or server existed to call it.

## Renderer independence from Cytoscape

**Problem.** Cytoscape.js is a specific, replaceable choice of
graph-visualization library; nothing else in the codebase should be
built assuming it.

**Chosen solution.** The `{"data": {...}}` element shape and every
Cytoscape-specific concept (selectors, `breadthfirst`, `dragfree`) are
built and embedded entirely inside `canvas_renderer.py`. No other
module constructs, imports, or depends on that shape — not the server,
not the CLI, not `handbook.canvas.layout_store`.

**Trade-off.** Swapping Cytoscape for another visualization library
later would only ever touch this one file.

## Why Canvas is a renderer instead of another pipeline stage

**Problem.** Should the Canvas be a step *after* the Notebook Site in
the sync pipeline (consuming its output), or something else?

**Alternatives considered.** Treating Canvas as a downstream
consumer of the compiled notebook pages, or folding graph
visualization into `build_notebook_site()` as another dashboard
widget.

**Chosen solution.** Canvas is a sibling of `MarkdownRenderer` and
`NotebookRenderer` — a third, independent leaf that consumes a
`KnowledgeGraph` directly, not something wired into the `sync`
pipeline at all. It is invoked by its own CLI command
(`cp-handbook canvas`), on demand, and rebuilds its own graph via
`load_current_graph()` rather than reusing whatever `sync` last built.

**Why.** A pipeline stage runs unconditionally as part of every sync
and produces one canonical output; a renderer is invoked when someone
actually wants that specific view. Canvas has no reason to regenerate
on every sync (nobody is looking at it most of the time), and making
it a mandatory sync stage would couple its performance and correctness
to every sync run, for a feature that's opened far less often than the
notebook site.

## Never fabricate content, only structure (Materialization + Compiler)

**Problem.** When a `Problem` references "Binary Search" and no such
note exists, or when a sparse `KnowledgeItem` is compiled into a
`Page`, how much should the system invent to fill the gap?

**Chosen solution.** Nothing, ever. `MaterializationEngine` creates a
title, a kind, a stable id, and real backlinks — all facts already
implied by the vault's own data — and leaves every free-text field
(`intuition`, `pitfalls`, `implementation`, ...) blank, with a single
mechanical provenance sentence recording how it came to exist. The
compiler independently arrived at the identical rule one layer up: "a
sparse `KnowledgeItem` compiles to a correspondingly sparse `Page` —
never padded, never guessed."

**Why.** Both modules are explicit that inventing plausible-sounding
content would be actively worse than an honest blank — a person
reviewing their own notebook needs to trust that anything written down
either came from them or is mechanically, verifiably true.

## Create-once persistence for materialized notes

**Problem.** A materialized stub note might later be hand-filled with
real intuition and pitfalls. Re-running materialization must never
overwrite that.

**Alternatives considered.** A field-by-field merge that preserves
hand-edited fields while refreshing computed ones.

**Chosen solution.** A slug is materialized at most once, ever.
`MaterializeState` records it; the engine will never re-render or
re-store its file again, under any circumstances.

**Trade-off.** A merge would be strictly more capable (e.g. it could
refresh a `Contest`'s problem list as more problems from it get
synced) but requires reliably distinguishing "still the engine's own
blank shell" from "a person's edit" — which requires a vault loader
that doesn't exist (see "No vault loader" below). Create-once is the
same trade-off already accepted for hand-edited `Problem` notes,
applied uniformly one layer up, rather than building a fragile,
partially-correct merge.

## No vault loader

**Problem.** Should the system read `KnowledgeItem`s back from their
rendered Markdown files, or only from its own serialized state
(`SyncState`, `MaterializeState`)?

**Chosen solution.** There is no vault loader anywhere in this
codebase. The graph, the compiler, and every rebuild operate entirely
from `SyncState.known_items()`/`MaterializeState.known_items()` — each
vault's own JSON-serialized record of every item it has stored —
never from re-parsing Markdown.

**Trade-off, stated plainly.** A hand-edit made directly in Obsidian
(e.g. correcting a `Problem`'s frontmatter) is invisible to the system
until a vault loader exists. This is the same trade-off named,
independently, in `docs/DEVELOPER_NOTES_SYNC.md`,
`docs/ARCHITECTURE_NOTES_MATERIALIZATION.md`, and
`docs/ARCHITECTURE_NOTES_EVOLUTION.md` — it is the reason materialized
notes are create-once and the reason learning history lives in a
separate append-only log rather than on the `KnowledgeItem`s
themselves. It is a deliberate, load-bearing simplification, not an
oversight: building a vault loader is real, nontrivial future work
(see `docs/ROADMAP.md`), and every other design decision in this
document that mentions "no vault loader" is downstream of not having
paid that cost yet.

## Learning history as an append-only log, not a field on `KnowledgeItem`

**Problem.** Where should "what was learned, and when" be recorded?

**Alternatives considered.** A `history: list[...]` field directly on
`Algorithm`/`Problem`.

**Chosen solution.** `handbook.evolution.EvolutionLog` — a separate,
append-only JSON Lines file (`.handbook/evolution/events.jsonl`),
opened in append mode, never rewritten. Idempotency is achieved
without diffing against a stored "last known state": every recordable
fact gets a deterministic id derived from what it actually says (e.g.
`uuid5(NAMESPACE, "growth:{item_id}:150")`), so `evolve()` can just try
to record every currently-true fact on every run, and `append()`'s own
duplicate-id check silently discards whatever hasn't changed.

**Why not a field on the item.** Storing history directly on a
`KnowledgeItem` would mean rewriting a person's Markdown note's
frontmatter on every single sync just to append one line — exactly the
overwrite risk `handbook.materialize` was built to avoid, given there
is no vault loader to distinguish machine-owned data from hand-written
prose in that same file.

**Trade-off.** Growth and mastery are recorded as milestones, not
per-occurrence events (solving 150 problems with the same algorithm in
one run produces one growth event, not 150) — deliberately, to keep
the log meaningful rather than a firehose, but this means the log
cannot answer "which specific problem was the 47th use of Binary
Search," only "when did the count reach 47."

## Optional fields with behavior-preserving defaults, not redesigns

**Problem.** Materialization, evolution, and the notebook site each
needed to add new information to existing functions
(`CompilationContext`, `build_notebook_site`) built by earlier,
already-tested chunks.

**Chosen solution.** Every addition is a new, optional parameter
defaulting to `None`/`{}`/empty, threaded through existing signatures
— `CompilationContext.evolution`, `CompilationContext.items_by_id`,
`build_notebook_site(..., evolution=)`. No existing required parameter
changed meaning or type.

**Why.** This is what let 599 pre-existing tests (compiler golden
snapshots, notebook-site fixtures, sync pipeline tests) pass completely
unmodified as evolution was added — none of them pass the new
arguments, so none of them see any different behavior. The test suite
grew to 644 by adding new tests for new behavior, not by having to
update old ones for changed behavior.

**Trade-off.** Signatures accumulate optional parameters over time
(`KnowledgeCompiler` now takes `graph`, `evolution=`, `items_by_id=`);
this is accepted as cheaper than the alternative of redesigning
already-stable, already-tested interfaces every time a new chunk needs
one more piece of context.

## Anchoring evolution statistics to the vault's own latest activity, not wall-clock time

**Problem.** "Solves this week," "learning velocity," and solve
streaks all need a reference point for "now."

**Chosen solution.** Every time-windowed statistic in
`handbook.evolution.stats` measures "recent" relative to the latest
solve *in the data*, never `datetime.now()`.

**Why.** Two consequences, both intended: the statistics are fully
deterministic and testable without freezing time in every test, and
they stay meaningful for someone who doesn't sync daily — "0 solves
this week" would be a permanent, uninformative false alarm for anyone
who practices in weekend bursts if "this week" meant the actual
calendar week regardless of when they last opened the notebook.

**Trade-off.** A mastery/velocity figure only updates its notion of
"now" when a new sync brings in fresher data — a long gap between
syncs means these statistics quietly stay anchored to the last sync's
activity rather than reflecting real elapsed time.
