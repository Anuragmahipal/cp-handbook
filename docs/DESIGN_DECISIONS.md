# Design Decisions

The significant architectural choices in this codebase, why they were
made, what else was considered, and what was traded away. The per-chunk
`docs/ARCHITECTURE_NOTES_*.md` files and `docs/DEVELOPER_NOTES_SYNC.md`
have more detail than fits here.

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

**Why.** The graph is a derived index, rebuildable at any time from the
vault. If position were part of it, every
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

**Chosen solution.** A slug is materialized at most once, ever.
`MaterializeState` records it; the engine will never write its note
again, not even after somebody deleted it. From then on it's a note like
any other: what's typed into it is read back, and it's never regenerated.
A note somebody wrote themselves, under the same name or with that name as
an alias, counts as much as a materialized one, so no stub appears next to
it.

**One exception.** A `Contest`'s list of problems grows as more of them are
tried, so `handbook.sync.contests` keeps contest notes current — through
`Handbook.refresh()`, which changes generated lines only (see "Updating a
note without losing what was typed" below).

## Reading notes back: an overlay, not a replacement

**Problem.** What somebody writes in Obsidian has to count: in the
notebook, in the graph, in search. But the system also has a copy of every
item of its own (`SyncState`, `MaterializeState`). Which one is right?

**Alternatives considered.** Parsing every item from its Markdown alone,
and dropping the saved copies. Or writing hand edits into the saved copies
as they're found.

**Chosen solution.** `handbook.sync.vault` starts from the saved copy and
lays the note on top, afresh each time the vault is read. Where the two
differ, the note wins. The one exception is what follows from the
submission history (solved, attempts, dates): those are facts, and
`Problem` works them out from its submissions whatever a note claims. The
result is never saved.

**Why.** A note can't be the only source: one line somebody mangled would
take a problem's rating, its links and its place in the graph with it.
Starting from the saved copy, a broken line costs that line. And saving the
result would destroy the one thing the saved copy is needed for, which is
knowing what a note was generated from.

**How it reads a section.** The templates lay every note out in callouts,
each of which shows one or two fields. `handbook.notes.content` renders an
empty note of each kind once, and takes every line in it to be the
template's own. Whatever else is in a note was typed or is a value, and
belongs to the section it's in. Text that belongs to no field — a heading
of one's own, a line under Quick Facts — goes to `extra_notes`, which every
notebook page shows.

**Trade-off.** Every reader pays for reading every note: about a second for
a vault of 1,000 problems. There's no cache to go stale in return. And a
template can't be changed without also telling `content.py` about it; the
tests write a filled-in note of every kind and read it back, so they fail if
somebody forgets.

## Updating a note without losing what was typed

**Problem.** Generated and typed text live in the same file. When a rating
is assigned after the round, or a problem is solved at last, the generated
part has to change, and not one typed character may.

**Alternatives considered.** Never updating a note, which is what Version 1
did: safe, but notes went stale. Regenerating the file and copying the
sections between the `<!-- ai:… -->` comments over: loses everything typed
anywhere else.

**Chosen solution.** `handbook.notes.refresh.refresh_note()` compares three
texts: the file as it is, what was last generated (from the saved copy),
and what would be generated now. What changed between the last two is
applied to the first, and only to lines that are still exactly as
generated. Anything else was typed, and stays. Properties are compared by
value, since Obsidian's own editor rewrites `title: "X"` as `title: X`.
Before it returns, it checks that every typed line is still there, and
raises if one isn't; the caller then leaves the file alone and says so.

**What this rests on.** The saved copy always has to be the item *exactly*
as its note was last written from it. It moves forward only when the note
does. And code that runs unattended never calls `Handbook.store()`, which
writes a whole file, for a note that may exist: `Handbook.create()` only
adds one, `refresh()` and `edit()` only change one.

**Trade-off.** Where somebody edited a generated line, the new one is put
next to theirs. A note can end up saying a little too much this way, but
never too little.

And what somebody typed can only be told from generated text as long as
the two differ. Type `rating: 1500` before Codeforces gives the problem
that very rating, and from then on it's a line like any generated one: if
the rating changes again, it changes along.

## Notes are moved, never deleted

**Problem.** Earlier versions left duplicates behind: two notes per
contest, and a `Problem 1520A` next to every problem after a rebuild. They
have to go, but "nobody wrote in it" is a judgement a program can get
wrong.

**Chosen solution.** A duplicate goes only if every line in it is
generated, and then it's moved to `.handbook/removed/`, not deleted. A
leftover with something typed in it stays and is reported; for a contest,
the text is added to the note that's kept first.

## Properties that YAML can't read

**Problem.** The templates used to write YAML by hand, so a title with a
quote in it, or the real Codeforces tag `*special`, gave a note that
neither this package nor Obsidian could read.

**Chosen solution.** Values are written as JSON strings now, which YAML
reads just the same whatever is in them, and the
reader is forgiving: a property that isn't valid YAML is read as the text
it plainly is (`title: Sum: the Return`), or else costs only itself, never
the note. A sync also mends the lines that earlier versions got wrong.

## The settings are in one place, and are read afresh

**Problem.** `settings.py` read the settings once at import, from a path
that only exists in a checkout; `sync/config.py` read them again its own
way. Installed from a wheel, every command crashed.

**Chosen solution.** `handbook.config.Config`, read whenever it's needed.
In a checkout it uses `config/settings.toml`, as before, and otherwise a
file of the person running it.

**Trade-off.** Which file counts depends on whether the package is part of
a checkout, which isn't obvious from the outside — so `cp-handbook status`
prints it.

## Git commits only what it was asked to

**Problem.** `auto_commit = true` should commit the vault after a sync. But
a vault is often a folder *inside* another repository, and committing
someone's unfinished code because they synced would be unforgivable.

**Chosen solution.** `handbook.git` acts only if the vault folder itself
has a `.git`. It tells git not to look further up, asks which repository
it found, and removes the variables from the environment that would point it
elsewhere. It never pushes, it creates a repository only for `init --git`,
and it stays out of the way during a merge or a rebase. Any trouble is a
warning after a sync that has already succeeded.

**Why not GitPython**, which is a dependency? Because which folder and
which environment git gets is the whole point, and with a dozen calls to
the `git` command that's right there to read.

## The assistant may fill blanks, nothing else

**Problem.** An assistant that can write into the notes is useful for
taking something down in the middle of a conversation. It's also the one
thing that could turn a notebook somebody learns from into one that was
written for them.

**Chosen solution.** The MCP server has five tools that read and one that
writes, and that one is refused unless the section is still blank —
judged by everything the vault says about the item, and by the file as it
is at that moment. There's no tool to change, extend, create or delete a
note, and no option that would allow it. The tool descriptions tell the
assistant to ask before offering, following "AI Responsibilities" in
`docs/PRODUCT.md`.

**Trade-off.** Correcting something the assistant wrote takes Obsidian.
That's where the notes are meant to be written anyway.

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
`KnowledgeItem` would mean rewriting a person's Markdown note on every
single sync just to append one line. Notes can be updated safely now,
which wasn't so when this was decided, but a file that changes on every
sync is still a nuisance for whoever has it open, and in its git history.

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
has kept growing that way since: by adding new tests for new behavior,
not by having to update old ones for changed behavior.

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
