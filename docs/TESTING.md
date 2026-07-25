# Testing

644 tests across roughly 74 files (`tests/`), run with `uv run pytest -q`.
`uv run ruff check src tests` lints alongside it. This document
describes the testing philosophy actually practiced in this codebase
and what each recurring class of test guards against.

## Philosophy

Three habits show up consistently across every subsystem, independent
of which chunk built it:

1. **Every module is tested in isolation first, against a
   minimally-constructed input, before any integration test exercises
   it as part of a larger pipeline.** `GraphIndex`, `Resolver`,
   `Traversal`, `SearchEngine`, and `DuplicateDetector` each have their
   own test file and can be tested without a full `GraphBuilder.build()`
   — a direct consequence of the design decision that each is a
   read-only collaborator around a shared `GraphIndex` (see
   `docs/DESIGN_DECISIONS.md`).
2. **New chunks are tested for what they *didn't* break, not just what
   they added.** Materialization, evolution, and the notebook site
   each shipped alongside an assertion that every pre-existing test
   still passed unmodified (599 → 644, in evolution's case) —
   verifying the "optional field, behavior-preserving default" design
   decision actually held, not just assuming it did.
3. **Architectural constraints are checked by reading source, not just
   by convention.** `tests/test_learning_renderer_independence.py`
   and `tests/test_canvas_server.py` both include tests that read a
   module's own source file and assert forbidden imports/references
   are absent — see "Architectural regression tests" below.

## Unit tests

The majority of the suite: one file per module, exercising its public
API against hand-built inputs, no filesystem and no other subsystem
involved. Examples: `test_graph_index.py`, `test_graph_resolver.py`,
`test_evolution_events.py`, `test_canvas_layout_store.py`,
`test_learning_blocks.py`, `test_models_enums.py`. These are what catch
a regression in one function's logic quickly and specifically — a
failure here points at exactly one module.

## Integration tests

Files named `test_*_integration.py` (`test_sync_materialization_
integration.py`, `test_sync_evolution_integration.py`) and the broader
pipeline tests (`test_sync_pipeline.py`, `test_compiler_graph_
integration.py`) exercise two or more subsystems together — e.g.
running `run_sync()` end-to-end and asserting that a synced Problem's
Codeforces tags actually produce materialized notes on disk, and that
doing so leaves `compile_notebook_pages()`'s own, separately-tested
contract completely unaffected. These are what catch a regression at
the *seam* between two modules that each still pass their own unit
tests individually.

## End-to-end tests

`test_sync_cli.py` and `test_canvas_server.py` drive the system the
way a real user would: `test_sync_cli.py` calls
`handbook.sync.cli.main(argv, ...)` directly (the same dispatch code a
real `cp-handbook` invocation runs) rather than only calling
`pipeline.run_sync()` under it; `test_canvas_server.py` starts a real
`ThreadingHTTPServer` on an OS-assigned port and talks to it with
stdlib `urllib`, not by calling handler functions directly. The
Codeforces-facing side of this stays offline: every test goes through
`CodeforcesClient(transport=fake_transport)`, a plain function from
URL to raw JSON bytes — there is no real network access anywhere in
the suite, and no `unittest.mock` patching of `urllib` globally.

## Architectural regression tests

Tests that assert a structural constraint holds, by inspecting source
or import graphs directly rather than behavior:

- `test_learning_renderer_independence.py::
  test_no_forbidden_renderer_concepts_in_page_or_learning_path` —
  confirms `handbook.learning` contains no HTML/Markdown/Obsidian/CSS/
  Canvas/React/SVG/PDF vocabulary, protecting the "renderer-independent
  LIR" constraint the whole package exists to guarantee.
- `test_canvas_server.py` — reads `handbook/canvas/server.py`'s own
  source (past its module docstring) and asserts it never references
  `handbook.graph`, `cytoscape`, `layout.json`, or `sort_keys` — the
  "keep the server dumb" design decision, checked directly.
- `test_canvas_renderer.py::test_render_never_touches_the_filesystem`
  — confirms `CanvasRenderer.render()` performs zero I/O.

These exist because a convention documented only in a docstring can
silently rot the next time someone edits the file; a test that reads
the source directly cannot.

## Determinism tests

`test_compiler_determinism.py` (compiling the same item twice produces
identical output; different `KnowledgeItem` instances with identical
content compile identically; determinism holds with graph relations
present; determinism holds across every compiler), plus determinism
assertions embedded in other files: `CanvasRenderer` rendering the
same graph twice is byte-identical; `CanvasLayoutStore` serializes to
byte-identical JSON regardless of the order positions were set in
(`sort_keys=True`); `run_rebuild()`'s own `_verify_determinism()` hash-
compares a rebuild against a fresh read from disk.

These exist because so much of this system is designed to be
rebuildable from scratch (the graph, the notebook site, the canvas) —
a determinism regression would silently make "rebuild" and "the
existing state" diverge, which is exactly the failure mode
`--rebuild-history`'s own determinism check is meant to catch in
production use, not just in tests.

## Golden / snapshot tests

`test_compiler_golden.py`, `test_notebook_golden.py`, and the
`tests/golden_notebook/`, `tests/golden_compiled_notebook/` fixture
directories: compiling/rendering a fixed, hand-built `Page` (from
`examples/generate_examples.py` — four fixtures exercising different
slices of the LIR: a `DiagramBlock`-heavy algorithm page, an
intentionally light problem page, a mistake page with review history
already in progress, a pattern page with a sequenced two-step
walkthrough) is compared byte-for-byte against a checked-in `.html`
file. `test_compiler_examples_comparison.py` compares compiler output
against the same fixtures from a different angle.

These exist to catch *any* unintended change in rendered output —
including ones no other test would think to assert on, like whitespace
or attribute-ordering changes — by diffing against a known-good
snapshot rather than re-deriving what "correct" should look like every
time.

## Round-trip tests

`test_compiler_round_trip.py`: serialize a compiled `Page` to JSON and
back (`dump_page`/`load_page`), confirming nothing is lost. This
guards the LIR's own serialization contract independently of any
particular renderer.

## Large-vault tests

`test_compiler_large_vault.py`: compiles a large synthetic vault (the
same order of magnitude used in the performance notes throughout
`docs/ARCHITECTURE_NOTES_*.md` — roughly 240 synthetic problems)
entirely without error, confirms every page round-trips, confirms
relation sections have no dangling link targets, and confirms
prerequisite chains resolve correctly at scale. These exist because
several bugs in this kind of system only appear with enough distinct
items and relations to produce collisions, ambiguous field ownership,
or dangling references that a five-item hand-built test fixture can't
surface.

## What each class of test prevents, summarized

| Test class | Prevents |
|---|---|
| Unit | A single function/method regressing in isolation |
| Integration | A seam between two correct modules breaking when combined |
| End-to-end (CLI/server) | The wiring a real user depends on (argv parsing, HTTP dispatch) breaking even when the logic underneath is correct |
| Architectural regression | A documented structural constraint (renderer independence, "the server is dumb") silently eroding over time |
| Determinism | Two runs over identical input silently producing different output |
| Golden/snapshot | Any unintended change to rendered output, including ones no assertion would think to check explicitly |
| Round-trip | Data loss across a serialize/deserialize boundary |
| Large-vault | Bugs that only surface at realistic scale (collisions, ambiguous field ownership, dangling references) |
