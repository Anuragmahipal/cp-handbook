# Retrospective

> Written when Version 1 was declared feature-complete, and left as it was.
> What it misses most has been built since: notes are read back from the
> vault, a contest's list of problems grows, and a rebuild keeps ratings
> and tags. `docs/DESIGN_DECISIONS.md` says how.

Version 1 is feature-complete. This document looks back at how it got
built, written like a postmortem rather than a feature list — what the
original goals were, what held up, what was tried and rejected, and
what the codebase's own accumulated notes (`docs/ARCHITECTURE_NOTES_
*.md`, `docs/DEVELOPER_NOTES_SYNC.md`) reveal about the reasoning
behind it, not just what the code does.

## Original goals

Read from `docs/MANIFESTO.md` and `docs/PRODUCT.md`: build a notebook
that compounds — one where every solved problem permanently improves
the learner, not just the vault. The manifesto's own stated test for
whether to build something at all was "will this make the notebook
smarter after the next solved problem." `PROJECT_DIRECTION.md`
(written after the infrastructure described here was judged
sufficient) reframes the next milestone as the *Learning Experience*
— "I genuinely want to revise from these notes" — explicitly not more
APIs, graphs, models, or plugins.

Version 1, concretely, set out to prove that a single knowledge
representation (`KnowledgeItem` → `KnowledgeGraph` → LIR `Page`) could
support more than one independent renderer, that a real external data
source (Codeforces) could feed that representation without manual
note-taking, and that the system could get *richer* over time — more
linked, more historically aware — without regenerating or losing
anything.

## What worked well

- **The renderer-independence constraint on `handbook.learning`
  actually held, structurally, not just by discipline.** Two renderers
  (`NotebookRenderer`, `CanvasRenderer`) were later built without
  either the LIR or the compiler needing to change, and a test
  (`test_learning_renderer_independence.py`) enforces the constraint
  by reading source, not by convention alone.
- **"Optional field, behavior-preserving default" scaled across three
  successive chunks without redesign.** Materialization, evolution,
  and the notebook site were each bolted onto existing, already-tested
  signatures (`CompilationContext`, `build_notebook_site`) as new
  optional parameters. The test suite growing from 599 to 644 passing
  tests with zero existing tests needing modification is direct
  evidence this pattern actually delivered what it promised, not just
  a nice description of intent.
- **Generic relation-field discovery in `GraphBuilder` paid off
  immediately.** Every later chunk (materialization, evolution) added
  new `KnowledgeItem` instances and new relation usage without ever
  touching `GraphBuilder._relation_fields()`.
- **The shadow-node mechanism turned out to be reusable
  infrastructure, not just a graph-completeness detail.** It was built
  in Chunk 4A so a dangling relation target wouldn't break traversal;
  `handbook.materialize` later used the exact same mechanism's
  implication (an unresolved reference stays a stable, queryable node)
  as its entire reason to exist — "give shadow nodes a real page."
- **Determinism-by-construction (uuid5 ids, sorted serialization) made
  idempotency nearly free.** `LearningEvolutionEngine.evolve()` can
  "just try to record every fact currently true" on every single run
  because deterministic ids make duplicate detection someone else's
  problem (`EvolutionLog.append()`'s own id check) rather than
  something each caller has to reason about.

## Important architectural decisions

Covered in full in `docs/DESIGN_DECISIONS.md`; the two with the
widest-reaching consequences across the whole codebase:

1. **No vault loader.** Every other "create-once," "append-only, never
   reconciled," and "backlinks computed live, never stored" decision
   in this codebase is downstream of this one choice. It was almost
   certainly the single highest-leverage simplification in the whole
   project — it turned "don't silently overwrite a person's hand-
   written prose" from an ongoing design problem into a structural
   guarantee (nothing reads the file back, so nothing can clobber it).
2. **Renderers as independent leaves sharing a `RenderResult` shape,
   not a common base class.** Kept three genuinely different renderers
   (`MarkdownRenderer`, `NotebookRenderer`, `CanvasRenderer`) from
   being forced into one interface that would have had to be bent to
   fit all three.

## Ideas that were rejected

- **A field-by-field merge for materialized/hand-edited notes**,
  instead of create-once. Rejected because it requires reliably
  telling "the engine's own blank shell" apart from "a person's edit"
  — which needs the vault loader that doesn't exist. Named explicitly
  in `docs/ARCHITECTURE_NOTES_MATERIALIZATION.md` as a real trade-off,
  not a dismissed idea.
- **Storing learning history as a field on `KnowledgeItem`.** Rejected
  for the same underlying reason — it would mean rewriting a person's
  Markdown frontmatter on every sync just to append one history entry,
  reintroducing the exact clobbering risk the vault-loader trade-off
  exists to avoid.
- **`cose` (force-directed) layout for the canvas.** Tried during
  development, produced an unreadable "hairball" on dense many-to-many
  Problem/Pattern data — exactly the failure mode the original canvas
  design doc's risk section predicted. Replaced with `breadthfirst`.
- **A shared base class across `MarkdownRenderer`, `NotebookRenderer`,
  and `CanvasRenderer`.** Considered and rejected each time a new
  renderer was added; see `docs/DESIGN_DECISIONS.md`.
- **Per-occurrence learning events** ("this was the 47th use of Binary
  Search") instead of milestone events. Rejected as noise — a person
  cares that they reached "mastered," not that they technically
  crossed "learning" and "due" in the same afternoon.

## Lessons learned

- **A trade-off named once, in one chunk's notes, needs to actually be
  re-read by the next chunk, not re-derived from scratch.** The "no
  vault loader" consequence shows up independently, in almost
  identical language, in `docs/DEVELOPER_NOTES_SYNC.md`,
  `docs/ARCHITECTURE_NOTES_MATERIALIZATION.md`, and
  `docs/ARCHITECTURE_NOTES_EVOLUTION.md` — each chunk correctly
  re-derived the same conclusion the prior chunk already reached,
  which is a sign the underlying constraint is real and consistently
  understood, but is also duplicated effort a single canonical
  statement (this document, and `docs/DESIGN_DECISIONS.md`) should
  have been consolidating earlier than V1.
- **Per-chunk architecture notes are excellent primary sources and bad
  as the *only* documentation.** They're detailed, honest, and dated —
  exactly what a postmortem needs — but by definition never get
  updated once the next chunk changes an assumption they made. Two
  concrete examples found while writing this documentation pass:
  `docs/DEVELOPER_NOTES_SYNC.md` still lists "contest.list integration
  for real contest names" as unbuilt future work, but
  `handbook.sync.pipeline.run_sync()` already calls
  `client.fetch_contests(gym=True)` and stores real `Contest` items;
  and the previous `docs/ARCHITECTURE.md` (a five-layer vision sketch
  naming AtCoder/LeetCode/manual entry/AI-conversation as capture
  sources) was never reconciled with the fact that only Codeforces
  sync was ever built. Neither is a bug in the code — both are a
  top-level document falling out of sync with an implementation that
  moved on. This is exactly why this documentation pass exists.
- **Testing "what didn't break" is as important as testing what's
  new**, and cheap to keep doing once established — every chunk after
  Chunk 2 verified the full pre-existing suite still passed unmodified,
  which is what makes the "optional field" pattern's safety claim
  verifiable rather than asserted.

## Trade-offs accepted

- **No vault loader** — hand edits are invisible to the system, in
  exchange for hand edits being structurally impossible to clobber.
- **Create-once materialized notes** — a materialized `Contest`'s
  problem list is a permanent snapshot, in exchange for never
  overwriting hand-written intuition on any materialized note.
- **Milestone-only evolution events** — the log can't answer
  "which specific problem was the Nth use," in exchange for a log that
  stays meaningful rather than a firehose.
- **No recency decay in mastery** — a fixed, checkable threshold table
  instead of a spaced-repetition model, in exchange for staying fully
  deterministic and testable, and for being something a person can
  predict and disagree with rather than a hidden curve.
- **Single-endpoint Codeforces integration** (`user.status` +
  `contest.list`, both read-only, both easily faked in tests) instead
  of a broader API surface — smaller network/test-mocking surface, at
  the cost of not fetching anything not strictly needed yet (e.g. per-
  problem editorial text).
- **Canvas as a local dev tool** (no auth, no size limits, `127.0.0.1`
  only) — correct for a single-user local vault today, would need real
  hardening before being exposed any more broadly.

## What would be done differently starting from scratch

- **A minimal vault loader earlier**, even a partial one (e.g. reading
  back only the fields the system itself doesn't already track
  elsewhere), would have removed the need to re-derive the same
  "no vault loader" trade-off independently in three different
  chunks' notes, and would unlock the two things that trade-off
  currently blocks: growing a materialized `Contest`'s problem list
  over time, and safely reconciling `EvolutionLog` against a person's
  manual corrections.
- **A single, living architecture document, updated as part of every
  chunk**, rather than one written once early on and never revisited.
  The per-chunk notes are valuable, but nothing enforced that the
  top-level `docs/ARCHITECTURE.md` stayed in sync with them — this
  documentation pass is effectively doing that reconciliation once,
  after the fact, rather than incrementally.
- **Storing per-submission tags in `SyncState`**, not just on the
  derived `Problem` item, would remove the one known gap in
  `--rebuild-history` (rebuilt problems currently lose their tags/
  algorithm relations, since they're not part of the raw stored
  `Submission` record).
