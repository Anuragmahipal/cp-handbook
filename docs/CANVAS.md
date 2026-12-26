# Canvas

A spatial, interactive view of the whole Knowledge Graph, rendered
with Cytoscape.js. This document describes what's implemented; see
`docs/ARCHITECTURE_NOTES_CANVAS.md` for the full PR-by-PR history this
is distilled from.

## Purpose

Give a person a way to *look at* the graph as a graph — nodes colored
by kind, edges colored by relation type, prerequisite chains readable
top-to-bottom — rather than only being able to query it
programmatically or read it one page at a time in the notebook site.

## Architecture

Canvas is a **sibling renderer**, not a new pipeline stage. It sits at
the same level as `MarkdownRenderer` and `NotebookRenderer`: something
that consumes an already-built `KnowledgeGraph`/`Page` and produces
output, changing nothing upstream of it. It reads the vault as it is at
that moment, hand edits included, whether they were synced since or not.

```
the vault: its notes, and the saved state behind them
        │
        ▼
load_current_graph(vault_root)      handbook.sync.pipeline
        │                            (read-only: does NOT call
        │                             MaterializationEngine.materialize())
        ▼
KnowledgeGraph (in-memory)
        │
        ▼
CanvasRenderer.render(graph)         handbook.renderers.canvas_renderer
        │                            (zero filesystem I/O; pure function)
        ▼
RenderResult (title + standalone html + css)
        │
        ▼
RenderResult.write(dir)              same primitive NotebookRenderer uses
```

`CanvasRenderer` takes a whole `KnowledgeGraph` and returns a
`RenderResult` — the same return shape `NotebookRenderer` uses, for
the same reason neither is a subclass of `handbook.core.renderer.
Renderer` (that interface is `render(item) -> str`, built for one
domain object producing one string; see `docs/DESIGN_DECISIONS.md`).

## Renderer

`CanvasRenderer.render(graph, *, positions=None, persist_url=None)`:

- Builds Cytoscape `{"data": {...}}` elements for every node and edge
  — nodes carry `label`/`kind`/`is_shadow`; edges carry `source`/
  `target`/`type`. Elements are sorted (nodes by id, edges by
  `(source, target, type)`) before serialization, so rendering the
  same graph twice is byte-identical.
- Colors one color per `KnowledgeItem.KIND` (plus `"unknown"` for
  shadow nodes) and one per `RelationType`, applied unconditionally via
  Cytoscape selectors — an unmatched selector is simply never applied,
  so this stays correct for any vault's actual contents without the
  renderer inspecting what's present first.
- Lays out with `breadthfirst`, Cytoscape's built-in directed layout —
  chosen because prerequisite chains read naturally top-to-bottom, and
  because `cose` (force-directed, tried first) produced an unreadable
  "hairball" on dense many-to-many Problem/Pattern data. `breadthfirst`
  needs no extra CDN dependency and is directed by default.
- Loads Cytoscape.js from a CDN `<script>` tag rather than vendoring
  it, to avoid adding a JS build step to a Python project for a
  single-file MVP.
- Implements exactly one interaction: clicking a node fades everything
  outside its ego network (itself + direct edges + direct neighbors)
  via a CSS class toggle; clicking the background clears it. Pan/zoom
  is Cytoscape's default and needed no code.
- If `positions`/`persist_url` are given, applies saved `(x, y)`
  overlays *after* the `breadthfirst` layout runs (so unsaved nodes
  are unaffected) and registers a `dragfree` listener that `POST`s a
  moved node's new position to `persist_url`. `CanvasRenderer` has
  zero import of `handbook.canvas` — it only knows "some nodes may
  already have a position, and if a URL is given, dragging should try
  to POST there."

## Layout persistence

`handbook.canvas.CanvasLayoutStore` persists exactly one thing: a
`node_id -> {x, y}` overlay, at `<vault_root>/.handbook/canvas/
layout.json`, following the same pattern `handbook.core.index.
StorageIndex` already uses — `atomic_write`, a `version` field, and
`sort_keys=True` so the file's on-disk bytes never churn for a reason
unrelated to what actually moved. Its API is deliberately small: `get`
/ `set` / `all` / `discard` / `reset`. `reset()` is "forget every saved
position" — implemented by clearing the store's contents, not by
deleting the file, so a well-formed, version-tagged file is always
left behind.

Deliberately excluded: camera/pan-zoom position, groups, and
annotations — only node position made it in, because that's the one
piece needed to prove "drag a node, reload, it's still there."

A decision worth naming explicitly (from `docs/ARCHITECTURE_NOTES_
CANVAS.md`): this file lives under `.handbook/`, the same tier as
`index.json` and `graph.json` — internal bookkeeping, safe to
regenerate. But a person's manually-arranged layout arguably isn't
safe to regenerate the way those are; nothing rebuilds a lost layout
the way `index.json` rebuilds from the vault's real files. The current
location follows existing project convention rather than resolving
this tension — see "Future improvements" below.

## Embedded server

`handbook.canvas.server` wires three independently-tested pieces
together over HTTP:

```
GET  /        -> load_current_graph()  -> CanvasRenderer.render()  -> serve html
POST /layout  -> parse {node_id, x, y} -> CanvasLayoutStore.set()  -> 200
```

It is kept **deliberately dumb**, as an explicit design constraint: it
must not know about `KnowledgeGraph` internals, rendering logic,
Cytoscape, or the layout store's storage format — it only orchestrates
calls to the three modules above. Concretely: it never calls
`graph.nodes()`/`.edges()` itself and has no import of
`handbook.graph`; the word "Cytoscape" appears nowhere in its actual
code; and it never reads or writes `layout.json` directly, only
`CanvasLayoutStore.all()`/`.set()`. A dedicated test
(`tests/test_canvas_server.py`) reads the module's own source and
asserts these directly, so the promise can't quietly rot. The one
format it unavoidably parses is its own wire contract — the
`{"node_id", "x", "y"}` JSON body of its own `POST /layout` request.

Started via `cp-handbook canvas --serve [--port N]` (default `8765`),
binding to `127.0.0.1` only. `ThreadingHTTPServer`, stdlib only.

## Interaction model

1. Open the served page (or the static file). The graph renders with
   `breadthfirst` layout, saved positions (if any) applied as an
   overlay on top.
2. Click a node to highlight its ego network; click the background to
   clear the highlight. Pan and zoom freely (Cytoscape defaults).
3. If served (`--serve`): drag a node, and its new position is
   `POST`ed to `/layout` and persisted immediately. Reloading the page
   re-embeds the saved position.
4. If static (no `--serve`): the file is a self-contained snapshot —
   dragging still works visually in the browser, but nothing persists,
   because there's no server to receive the drag.

## What the Canvas intentionally does not do

- **No filters, search, or grouping.** The whole graph renders every
  time; there's no way to scope the view to a subgraph or tag.
- **No inspector panel.** Clicking a node highlights its neighborhood;
  it does not open a detail view or link to the node's notebook page.
- **No semantic zoom / level-of-detail rendering.**
- **No camera/pan-zoom position persistence** — only node position is
  saved.
- **No auth, no request size limits, no timeout** on the embedded
  server — appropriate only for local, single-user, `127.0.0.1`-only
  use.
- **No caching.** The server rebuilds the entire graph and re-renders
  on every single `GET /`, with no caching between requests.
- **Materialization is never triggered by viewing the canvas.**
  `load_current_graph()` is read-only by construction.

## Current limitations

- A per-request full-graph rebuild will not scale gracefully to a
  large, multi-year vault; there is no scoped/bulk query yet.
- A node renamed or removed upstream leaves an orphaned, harmless
  entry in `layout.json` — `CanvasLayoutStore.discard()` exists for
  this, but nothing calls it automatically yet.
- Whether `layout.json` should remain a disposable cache or become
  durable, backed-up content is unresolved by design (see "Layout
  persistence" above).
- `breadthfirst` may not degrade gracefully on a much denser,
  many-to-many vault than has been tested against.

## Future improvements

Recorded in `docs/ARCHITECTURE_NOTES_CANVAS.md` as deferred, not
planned in detail here per this document's own scope: scoped/bulk
graph queries, semantic zoom, resolving the `.handbook/` vs.
durable-content question for `layout.json`, automatic stale-layout
reconciliation, a swimlane-by-kind layout alternative if real vault
data proves denser than `breadthfirst` handles well, request-level
caching for `--serve`, and basic hardening (size limits, timeouts,
optional auth) if the server is ever exposed beyond localhost. None of
these are designed here — see `docs/ROADMAP.md` for how this fits into
overall product direction.
