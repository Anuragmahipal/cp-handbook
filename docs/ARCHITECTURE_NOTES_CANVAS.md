# Architecture Notes: The Canvas MVP (PRs 1–4, complete)

> A record of why this part is the way it is, written while it was built.
> `docs/CANVAS.md` describes it as it is now. What has changed since:
> `load_current_graph()` reads the vault's notes, not only the saved state,
> so the canvas shows what's written in them.

## Where this sits

`handbook.renderers.canvas_renderer.CanvasRenderer` is a new leaf on
the Rendering Layer in `docs/ARCHITECTURE.md`, a sibling of
`MarkdownRenderer` and `NotebookRenderer` -- not a new pipeline stage
and not a new copy of the knowledge. `cp-handbook canvas` (PR 2) is
the thinnest possible caller of it: it rebuilds the current graph from
vault state and writes the render out, with no server and no
persisted layout yet.

```
SyncState + MaterializeState (vault, already on disk)
    -> load_current_graph(vault_root)         -- PR 2, sync/pipeline.py
    -> KnowledgeGraph (in-memory)
    -> CanvasRenderer.render(graph)            -- PR 1
    -> RenderResult (title + standalone html + css)
    -> RenderResult.write(dir)                 -- same primitive NotebookRenderer uses
```

Nothing upstream of `KnowledgeGraph` changed. The Knowledge Graph and
Learning IR remain exactly as stable as before this PR; this module
only reads what `KnowledgeGraph.nodes()` / `.edges()` already expose.

## The problem this PR solves

The approved Canvas Architecture spec calls for a spatial, interactive
view of the graph -- Cytoscape.js, in a browser, with node/edge
styling driven by type. Before this PR there was no renderer that
could take a `KnowledgeGraph` and produce that; `NotebookRenderer`
only knows how to render a `Page` (the Learning IR), and
`Exporter.export_json()`/`.export_dot()` produce interchange formats
for other tools, not something a person opens and looks at. This PR is
the smallest slice that proves the two hardest architectural bets from
the design doc in isolation, before anything else (a server, a CLI
command, persistence) gets built on top of them:

1. **The canvas can be built from the in-memory `KnowledgeGraph`
   directly** -- never from `graph.json`, never touching the vault or
   the filesystem itself. `CanvasRenderer.render()` takes a
   `KnowledgeGraph` and returns a value; it performs zero I/O
   (see `test_render_never_touches_the_filesystem`).
2. **Cytoscape is fully contained inside this one module.** The
   `{"data": {...}}` element shape is built and embedded as JSON
   inside `_wrap_document()`; nothing else in the codebase constructs,
   imports, or depends on that shape.

Everything else the full architecture doc describes (multiple views,
layout persistence, grouping, search, an inspector panel, AI) is
explicitly out of scope for this PR -- see "Not in this PR" below.

## Key decisions and why

**Not a subclass of `handbook.core.renderer.Renderer`.** That
interface is `render(item: KnowledgeItem) -> str`, built for one
domain-model type producing one string. `CanvasRenderer` takes a whole
graph and returns a `RenderResult` -- the exact same shape
`NotebookRenderer` already returns, for the same reason
`NotebookRenderer` isn't a `Renderer` subclass either (see
`src/handbook/renderers/notebook/renderer.py`'s docstring). Forcing a
shared base class across three genuinely different shapes would bend
one interface to fit the others for no benefit.

**`RenderResult` moved out of `handbook.renderers.notebook` into
`handbook.renderers.result`.** Its docstring already said this class
should be "lifted out to a shared location" the day a second renderer
needed the same html/css/assets shape -- that day is this PR.
`handbook.renderers.notebook.result` is now a three-line re-export
shim, so every existing import (`from handbook.renderers.notebook
import RenderResult`, `from handbook.renderers.notebook.result import
RenderResult`) keeps working unchanged, and the full existing
Notebook/compiler/notebook-site test suite (690 tests total, all
passing) confirms nothing about `NotebookRenderer`'s behavior moved
with it.

**Cytoscape.js loaded from a CDN `<script>` tag, not vendored.**
Consistent with "keep every PR small" and "prefer simplicity over
abstraction" -- this avoids adding a JS build step or a vendored asset
to a Python project for a one-file MVP. Revisit if/when an offline
requirement shows up; that's a real constraint worth tracking, not one
to guess at now.

**`breadthfirst`, Cytoscape's built-in directed layout, not a
force-directed or a plugin-based hierarchical layout.** The design doc
was explicit that layered layout should win over force-directed
because prerequisite chains read naturally top-to-bottom; `cose`
(also built in) was tried first during development and produced the
hairball the design doc's Risks section predicted for dense
many-to-many Problem/Pattern data. `breadthfirst` needs no extra CDN
dependency and is directed by default, so it was the smaller, more
honest choice for an MVP than pulling in `dagre` or `elk` for a nicer
layout later.

**One color per `KnowledgeItem.KIND` (plus `"unknown"` for shadow
nodes) and one color per `RelationType` value, applied unconditionally
via Cytoscape selectors.** An unmatched selector is simply never
applied, so this stays correct for any vault's actual contents without
the renderer having to inspect what kinds/types are present first --
matching "prefer simplicity over abstraction."

**Deterministic element ordering.** Nodes are sorted by `id`, edges by
`(source, target, type)`, before serialization. `KnowledgeGraph`
doesn't currently guarantee iteration order is stable across runs, and
a renderer whose output silently reshuffles between two runs over the
same graph is much harder to test and to diff in review. Cheap to get
right now; expensive to retrofit once layout persistence (a future PR)
starts keying positions off element order rather than id.

**One interaction, chosen because it needs no new state.** Clicking a
node fades everything outside its ego network (itself + direct edges +
direct neighbors) via a CSS class toggle; clicking the background
clears it. This is the one piece of the "user workflows" in the design
doc (prerequisite tracing, mistake clustering) that's genuinely free
in this PR -- it needs nothing but what's already rendered. Pan/zoom
is Cytoscape's default and needed no code at all.

## PR 2: the `canvas` CLI command

Reviewer feedback asked for CLI integration to move earlier so the
renderer is manually exercisable as soon as possible. `cp-handbook
canvas`:

1. Loads `SyncConfig`; refuses (exit 1) if `cp-handbook init` hasn't
   run, same check `cmd_sync`/`cmd_status` already use -- no new
   notion of "initialized" invented for this command.
2. Calls the new `handbook.sync.pipeline.load_current_graph(vault_root)`,
   which combines `SyncState(vault_root).known_items()` (every synced
   `Problem`) with `MaterializeState(vault_root).known_items()` (every
   previously materialized Algorithm/Pattern/Mistake/Contest) into one
   `GraphBuilder(...).build()` call -- the exact same combination
   `run_sync()`/`run_rebuild()` already assemble as `site_items`, just
   **read-only**: it does not call `MaterializationEngine.materialize()`,
   so looking at the canvas can never itself create a new materialized
   item as a side effect.
3. Renders with `CanvasRenderer` and writes via `RenderResult.write()`
   to `<vault>/.handbook/canvas/canvas.html` by default, or
   `--output <dir>` if given. Prints a `file://` URL so it's one click
   to open.

No server, no persisted layout yet -- `canvas.html` is regenerated
from scratch on every invocation, which is exactly the "canvas is
always regenerable" property this whole architecture is built to
protect, now demonstrated by an actual command instead of just
asserted in a design doc.

Verified end-to-end manually (`init` -> `sync` with a tagged
submission -> `canvas`): 3 nodes (Problem + materialized Algorithm +
materialized Contest), 2 edges, zero shadow nodes, correct HTML
written to the default location.

## PR 3: the layout view-state store

`handbook.canvas.CanvasLayoutStore` is a new small package,
`handbook.canvas`, sitting alongside `handbook.materialize` and
`handbook.sync` -- not inside `handbook.renderers`, because it isn't a
renderer; it's persistence/bookkeeping, the same category
`handbook.core.index.StorageIndex` already occupies one directory up.
`CanvasRenderer` is untouched by this PR and still knows nothing about
saved layouts -- wiring the two together is PR 4's job, deliberately,
so this store could be reviewed entirely on its own merits first.

It persists exactly one thing: a `node_id -> {x, y}` overlay, at
`<vault_root>/.handbook/canvas/layout.json`, following
`StorageIndex`'s pattern line for line -- `atomic_write`, a `version`
field, and (going one step further than `StorageIndex` does)
`sort_keys=True` on serialization, so the file's on-disk bytes never
churn for a reason unrelated to what actually moved. `get`/`set`/`all`/
`discard`/`reset` are the whole API; `reset()` is the "reset to
auto-layout" action from the architecture spec, implemented here as
"forget every saved position," not as deleting the file -- the store
always leaves a well-formed, version-tagged file behind rather than
sometimes existing and sometimes not.

Deliberately excluded from this PR: camera/pan-zoom position, groups,
and annotations, all part of the fuller "View" the architecture spec
describes. Only node position made it in, because that's the one piece
PR 4 needs to prove "drag a node, reload, it's still there" -- adding
the rest now would be building ahead of the PR that actually needs it.

**A decision worth naming rather than quietly making:** putting this
file under `.handbook/` puts it in the same tier as `index.json` and
`graph.json` -- internal bookkeeping, safe to regenerate, not really
"content." But a user's manually-arranged layout is arguably closer to
authored content than a cache: nothing rebuilds it if it's lost, the
way `index.json` rebuilds from the vault's real files. This PR keeps
the `.handbook/` location anyway, because that's what "follow the same
patterns already used in the project" points to, and because the
architecture is frozen for this MVP -- but it's flagging this
explicitly rather than letting the location silently imply the
question is settled. See Future Improvements below.

## PR 4: the embedded canvas server

`handbook.canvas.server` is the last piece: it's what makes "drag a
node, reload the page, it's still there" true end to end, by wiring
three already-independently-reviewed pieces together over HTTP.

```
GET  /        -> load_current_graph()  -> CanvasRenderer.render()  -> serve html
POST /layout  -> parse {node_id, x, y} -> CanvasLayoutStore.set()  -> 200
```

**Kept deliberately dumb, per explicit review feedback.** The server
must not know about `KnowledgeGraph` internals, rendering logic,
Cytoscape, or the layout store's storage format -- it should only
orchestrate. Concretely:

- It calls `load_current_graph(vault_root)` and hands the result
  straight to `CanvasRenderer().render(...)`; it never calls
  `graph.nodes()`/`.edges()` itself, and has no import of anything
  under `handbook.graph`.
- It calls `.render(...)` and serves whatever `.html` string comes
  back; "Cytoscape" does not appear anywhere in this module's actual
  code (only in its docstring, explaining why it doesn't).
- It calls `CanvasLayoutStore(...).all()` and `.set(node_id, x, y)`;
  it never reads or writes `layout.json`, and has no idea that file --
  or a `version` field, or `sort_keys` -- exists.
- `tests/test_canvas_server.py` has a test that reads this module's
  own source and asserts all of the above directly, so this promise
  can't quietly rot the next time someone touches the file.

The one format this module unavoidably does parse is its own wire
contract -- the `{"node_id", "x", "y"}` JSON body of its own `POST
/layout` request. That's this module's API surface, not the layout
store's; the distinction matters even though both happen to be JSON.

**How the position overlay actually gets applied was extended in
`CanvasRenderer`, not solved in the server.** `render()` gained two
optional, plain-data parameters: `positions: dict[str, tuple[float,
float]]` and `persist_url: str | None`. Neither couples the renderer
to `handbook.canvas` -- `positions` is a plain dict the server builds
by unpacking `CanvasLayoutStore.all()`'s `NodePosition` objects into
`(x, y)` tuples itself, and `CanvasRenderer` has zero import of
`handbook.canvas`. The renderer only knows "some nodes may already
have a position, and if a URL is given, dragging one should try to
POST there" -- what that means in Cytoscape terms (apply saved
positions as an overlay *after* `breadthfirst` layout runs, so
unsaved nodes are unaffected; register a `dragfree` listener that
POSTs, only if a URL was actually given) is still entirely
`canvas_renderer.py`'s business, consistent with "Cytoscape is an
implementation detail of this module only" from PR 1. The static
`cp-handbook canvas` file output from PR 2 is unaffected -- it never
passes `positions` or `persist_url`, so its HTML is unchanged apart
from two now-always-present, always-empty/`null` script tags.

**CLI**: `cp-handbook canvas --serve [--port N]` (default `8765`)
delegates straight to `handbook.canvas.run_server` and translates how
it can end (`KeyboardInterrupt`, or the port already being taken) into
CLI output. `cmd_canvas`/`_serve_canvas` don't know anything about HTTP
themselves beyond that.

Verified end-to-end manually, not just via pytest: real `init` ->
`sync` -> a live server on an OS-assigned port -> `GET /` (positions
empty) -> `POST /layout` for the materialized Algorithm node -> a
second `GET /` that embeds the new position -- and confirmed via
`CanvasLayoutStore` directly that the position is actually on disk,
not just held in server memory.

## What the MVP is not, even after all four PRs

Multiple named views, filters, search, grouping, annotations, camera
position, semantic zoom, and AI are all out of scope -- see `Future
Improvements` below and the full architecture spec. What exists after
PR 4 is exactly the smallest slice that proves every hard bet from
that spec at once: the canvas is a read-only-by-default projection of
`KnowledgeGraph` (PR 1) that can be looked at (PR 2), whose one piece
of genuinely-authored view-state persists separately from the graph
and survives a restart (PR 3), and can actually be moved and have that
stick, end to end, over a real HTTP round trip (PR 4) -- without the
server, the renderer, or the CLI ever blurring into each other's job.

## Future Improvements (discovered, not implemented here)

Per the reviewer's instruction, these are recorded for later
discussion rather than folded into this or any near-term PR:

- **Bulk/scoped graph queries.** The server calls `load_current_graph`
  unconditionally on every `GET /` -- fine for a whole small vault, but
  the earlier architecture review flagged that a real multi-year vault
  will need a scoped query (a subgraph, a tag filter) before the
  "single global view" MVP scope stops being viable, and a per-request
  full-graph rebuild will need attention before that.
- **Semantic zoom / level-of-detail rendering.** Flagged in the review
  as load-bearing for scale, not a nice-to-have; not attempted here.
- **Whether `.handbook/canvas/layout.json` should stay a disposable
  cache or become durable, backed-up content.** Named explicitly in PR
  3's section; still unresolved by design.
- **Reconciling stale node ids in the layout overlay against a live
  graph.** `CanvasLayoutStore.discard()` exists for this; nothing calls
  it yet, including the server added in this PR -- a node
  renamed/removed upstream leaves an orphaned, harmless entry in
  `layout.json` today.
- **Swimlane-by-kind layout as an alternative default to
  `breadthfirst`** if real vault data turns out denser/more
  many-to-many than `breadthfirst` handles gracefully.
- **The server rebuilds the whole graph and re-renders on every single
  `GET /`**, with no caching between requests. Fine for a local,
  single-user dev utility; worth revisiting if `--serve` is ever used
  against a large vault interactively for long stretches.
- **`ThreadingHTTPServer` has no request size limit, timeout, or auth**
  -- appropriate for `127.0.0.1`-only local use (the current default
  and, so far, only supported host), not for binding to a shared
  network interface. Worth a real look before this is ever anything
  more than a local dev utility.

## Testing

`tests/test_canvas_renderer.py` -- `CanvasRenderer` in isolation, no
filesystem, no vault:

- Returns a `RenderResult` with a real title and a complete
  `<!doctype html>` document that loads Cytoscape from a CDN
  `<script>` tag.
- Every node and edge in a small `GraphBuilder`-built graph appears as
  a Cytoscape element with the right `id`/`source`/`target`/`type`.
- Node elements carry `label`/`kind`/`is_shadow`; shadow nodes
  (unresolved relation targets) are flagged correctly, mirroring the
  existing shadow-node coverage in `test_graph_export.py`.
- Parallel edges between the same pair of nodes get distinct element
  ids (the graph layer supports more than one edge between the same
  two nodes; this renderer must not silently collapse them).
- Rendering the same graph twice produces byte-identical HTML
  (determinism).
- `render()` performs no filesystem I/O; `RenderResult.write()` (the
  separate, already-tested primitive) is what a caller uses to persist
  it.

`tests/test_sync_pipeline.py` -- `load_current_graph()`:

- Reflects fully-materialized state (real Algorithm/Contest nodes, no
  shadows) after a sync run, unlike the pre-materialization `graph`
  `run_sync()` reports node/edge counts for internally -- these are
  genuinely different graphs at different points in the pipeline, and
  the test says so explicitly rather than asserting a number that
  happens to match by coincidence.
- Calling it twice never changes `MaterializeState`'s known-slug count
  -- confirms it's read-only.
- Works (returns an empty graph) on a vault that's been initialized
  but never synced.

`tests/test_sync_cli.py` -- the `canvas` command:

- Exits 1 with a clear message before `init`.
- Writes `canvas.html` to `<vault>/.handbook/canvas/` by default,
  containing the Cytoscape script tag and the synced problem's title.
- Respects `--output <dir>`.
- Doesn't crash on a vault that's been initialized but never synced.

`tests/test_canvas_layout_store.py` -- `CanvasLayoutStore` in
isolation:

- Round-trips a set position, across separate store instances opening
  the same vault (the actual point of persisting it at all).
- Overwriting, discarding, and resetting all behave correctly, and a
  reset is itself durable (not just cleared in memory).
- A vault with no `layout.json` yet behaves exactly like an empty
  store -- no exception, no special-casing needed by a caller.
- The persisted file has a `version` field, and two stores fed the
  same positions in a different order serialize to byte-identical
  JSON (the `sort_keys=True` determinism guarantee).

Full existing suite: `710 passed` (680 before PR 1; +10 for PR 1, +8
for PR 2, +12 for PR 3).

`tests/test_canvas_server.py` -- the embedded server, run for real on
an OS-assigned port and talked to with stdlib `urllib`:

- `GET /` serves valid, complete HTML (including on a never-synced
  vault); unknown paths 404.
- `POST /layout` persists a position (verified by reading it back
  through `CanvasLayoutStore` directly, not just trusting the 200);
  malformed or incomplete request bodies 400; unknown paths 404.
- A full round trip: POST a position, then GET again and confirm it's
  embedded in the freshly-rendered HTML.
- A dedicated test reads `server.py`'s own source (past its module
  docstring) and asserts it never references `handbook.graph`,
  `cytoscape`, `layout.json`, or `sort_keys` -- the "keep the server
  dumb" requirement, checked directly rather than left to convention.

`tests/test_sync_cli.py` (new `--serve` cases) -- stubs out
`run_server` itself (already covered end-to-end above) to confirm the
CLI wiring: still refuses before `init`; passes the vault path and
`--port` through correctly; turns a bound-port `OSError` into a clean
exit code instead of a traceback.

`tests/test_canvas_renderer.py` (new PR 4 cases) -- the position
overlay only moves nodes present in it and never changes any node's
data; a render with no `positions`/`persist_url` embeds an empty
overlay and a `null` URL; rendering is still deterministic with
`positions`/`persist_url` set; `render()` never mutates a `positions`
dict a caller might reuse across requests.

Full suite: `728 passed` (680 before PR 1; +10/+8/+12/+18 for PRs
1-4). `ruff check` on every touched or new file introduces zero new
violations beyond this codebase's existing pre-PR baseline (verified
by diffing against the pristine files each PR) -- pre-existing issues
elsewhere in `pipeline.py`/`cli.py` were left alone throughout, since
fixing them was never in scope for a Canvas PR.
