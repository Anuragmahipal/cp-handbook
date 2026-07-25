# Pipeline: what each CLI command actually does

The CLI is `handbook.sync.cli`, installed as the `cp-handbook` console
script (`pyproject.toml`: `cp-handbook = "handbook.sync.cli:main"`).
It has four subcommands: `init`, `sync`, `status`, `canvas`.

A note on scope, since it matters for accuracy: the original pipeline
brief for this document named a `materialize` command alongside
`init`/`sync`/`canvas`. There is no such command. Materialization is
not a separate CLI stage — it runs automatically, in-process, as one
step inside `sync` (and `--rebuild-history`). This document describes
the implementation as it exists, per `src/handbook/sync/cli.py`.

Every handler is thin: it resolves `SyncConfig`, then delegates to
`handbook.sync.pipeline` or `handbook.sync.state`. No subcommand
contains business logic of its own.

## `cp-handbook init`

```bash
cp-handbook init [--handle HANDLE] [--vault PATH]
```

1. Loads the existing `SyncConfig` (from `config/settings.toml` by
   default).
2. Prompts for a Codeforces handle and a vault directory if not passed
   as flags — falling back to the existing configured value as the
   default, and to non-interactive (empty-string) behavior if stdin
   isn't a TTY, so it never blocks a test or CI run.
3. Creates the vault directory if it doesn't exist
   (`ensure_directory`).
4. Writes `handle` and `vault_path` back to the config file via
   `SyncConfig.save()`.

Nothing else happens. No Codeforces call is made. This command's only
job is producing a valid `SyncConfig` for every later command to read.

## `cp-handbook sync`

```bash
cp-handbook sync [--handle HANDLE] [--count N] [--rebuild-history]
```

Refuses (exit code 1) if `init` hasn't been run. Otherwise, delegates
to `handbook.sync.pipeline.run_sync()` (or `run_rebuild()` if
`--rebuild-history` is passed — see below). `run_sync()`'s stages, in
the order the code actually executes them:

1. **Fetch.** `CodeforcesClient.fetch_submissions(handle, count)` gets
   every submission (accepted or not), newest first. If any submission
   references a contest, `fetch_contests(gym=True)` is also called and
   matching contests are stored as `Contest` items (best-effort: a
   failed `contest.list` call is swallowed and sync continues without
   contest metadata rather than failing the whole run).
2. **Two-pass dedup.** Submissions already recorded
   (`SyncState.has_imported(submission_id)`) are never reprocessed.
   Newly-accepted submissions for a problem that already has a
   `Problem` note (`SyncState.has_problem(problem_key)`) are skipped —
   only the *first* AC for a given problem ever creates a note, even
   if the handle re-solves it in another language later.
3. **Store every new submission** (accepted or not) into `SyncState`,
   as a historical record.
4. **Build `Problem` notes.** For each newly-accepted, not-yet-known
   problem: build a `Problem` KnowledgeItem
   (`handbook.sync.mapping.build_problem_item`, using the *full*
   submission history for that problem key, not just the AC),
   `Handbook.store()` it (with title-collision handling — see
   `docs/DESIGN_DECISIONS.md`), generate a revision note
   (`handbook.sync.revision_note.generate_revision_note`), write it
   (`handbook.sync.note_writer.write_revision_note`), and remember it
   in `SyncState`.
5. **Build unsolved `Problem` notes** the same way, for problem keys
   with submissions but no AC (`solved=False`, no revision note — there's
   nothing to learn from yet).
6. **Build the graph and export it.**
   `GraphBuilder(state.known_items()).build()`, then
   `graph.export_json()` written to `.handbook/graph.json`.
7. **Compile notebook pages** (pre-materialization).
   `handbook.sync.notebook.compile_notebook_pages()` runs every known
   item through `KnowledgeCompiler` + `NotebookRenderer`, writing
   `Vault/Notebook/<Kind>/<slug>.html` for each. This has its own,
   separately-tested golden-snapshot contract and is untouched by
   every later stage.
8. **Materialize.** `MaterializationEngine(handbook, materialize_state)
   .materialize(state.known_items())` scans every `Problem`'s
   `algorithms`/`patterns`/`mistakes` relation targets and every
   `contest_id`, and for any that don't already have a persisted note,
   creates one (see "Materialization" below). `MaterializeState.save()`
   persists the updated record of what's been materialized.
9. **Build a second, richer graph.** `site_items = known problems +
   materialization.all_items`; a new `GraphBuilder(site_items).build()`
   — this graph has real nodes (not shadows) for every materialized
   item.
10. **Evolve.** `LearningEvolutionEngine(evolution_log).evolve(
    site_items, site_graph)` appends any new solve/growth/mastery
    events to `.handbook/evolution/events.jsonl` (idempotent — see
    `docs/DESIGN_DECISIONS.md`).
11. **Build the notebook site.** `build_notebook_site(vault_root,
    site_items, site_graph, evolution=evolution_log)` recompiles every
    item (this time over the richer graph, with evolution-derived
    sections), then post-processes the rendered HTML: real
    cross-page `<a href>` links (replacing inert placeholder spans),
    breadcrumbs, prev/next navigation, a shared timeline sidebar, and
    the `Notebook/index.html` dashboard (personal statistics, mastery
    breakdown, review queue, browse-by-kind).
12. **Update `SyncState`'s bookkeeping** (`handle`,
    `last_synced_at`) and save.

The command prints a summary: submissions fetched, problems imported,
any possible duplicates detected in the graph, notebook pages
compiled, items materialized, evolution events recorded, and final
graph node/edge counts.

### `--rebuild-history`

```bash
cp-handbook sync --rebuild-history
```

Runs `handbook.sync.pipeline.run_rebuild()` instead. This clears every
*derived* artifact — `SyncState`'s Problem-item cache and imported-id
set, and the evolution log file — and replays the raw submission
history already stored in `SyncState` (never re-fetched from
Codeforces unless a client is explicitly passed) chronologically
through the same graph/materialize/evolve/notebook-site stages `sync`
uses. It ends by hashing the rebuilt state, comparing it against a
second read from disk, and reporting whether the two match
(`RebuildReport.deterministic`). This exists to recover from
corruption or to verify the pipeline actually is deterministic, not
just assumed to be. One known, documented gap: because per-submission
Codeforces tags aren't stored in `SyncState`'s `Submission` records,
a rebuilt `Problem`'s `tags`/`algorithms`/`patterns` come back empty —
see `_rebuild_solved_problem`'s comments in `pipeline.py`.

## `cp-handbook status`

```bash
cp-handbook status
```

Read-only. Prints configured handle/vault, and (if initialized) known
problem count, imported submission count, and last-synced timestamp
from `SyncState`. No Codeforces call, no graph build, no writes.

## `cp-handbook canvas`

```bash
cp-handbook canvas [--output DIR] [--serve [--port N]]
```

Refuses (exit 1) before `init`. Otherwise:

1. Builds the *current* graph via
   `handbook.sync.pipeline.load_current_graph()` — combining
   `SyncState.known_items()` and `MaterializeState.known_items()`,
   deliberately **without** calling `MaterializationEngine.materialize()`
   again, so looking at the canvas can never itself create a new
   materialized item as a side effect.
2. Without `--serve`: renders with `CanvasRenderer` and writes a
   static `canvas.html` to `<vault>/.handbook/canvas/` (or
   `--output DIR`), printing a `file://` URL. The file is fully
   regenerated from scratch on every invocation — nothing is cached.
3. With `--serve`: starts `handbook.canvas.run_server()` in the
   foreground on `127.0.0.1:<port>` (default `8765`), which serves the
   same render on `GET /` and accepts `POST /layout` to persist a
   dragged node's position via `CanvasLayoutStore`. Ctrl+C stops it; a
   port already in use is reported as a clean error, not a traceback.

No Codeforces call happens in this command either way — it is a
read-only projection of whatever the vault already knows.

## Materialization, in more detail

`handbook.materialize.MaterializationEngine.materialize(problems)`:

1. Counts, per slug, how many times it's referenced under
   `algorithms`, `patterns`, or `mistakes` across all given `Problem`s.
2. For each not-yet-materialized slug (`MaterializeState.has(slug)` is
   false), picks the winning field by highest reference count (ties
   broken `algorithms > patterns > mistakes`), builds an
   `Algorithm`/`Pattern`/`Mistake` with a deterministic id
   (`uuid5(NAMESPACE, "{kind}:{slug}")`), a one-sentence provenance
   note recording how many problems referenced it and when, and every
   other free-text field left blank.
3. Separately, for each distinct `contest_id`, builds a `Contest` item
   whose `problems` relation list is populated directly from every
   known `Problem` sharing that `contest_id` (a one-time snapshot —
   see `docs/PIPELINE.md`'s sibling note in the README's Current
   Limitations, and `docs/ARCHITECTURE_NOTES_MATERIALIZATION.md`).
4. Persists each via `Handbook.store()`. If a hand-authored note
   already occupies that slug's path under a different id, `store()`
   raises `DuplicateItemError`; the engine catches it, records a
   warning, and skips that one item rather than failing the whole run.
5. Records every newly-materialized slug in `MaterializeState` so it
   is never re-materialized, even if the same slug's reference count
   changes on a later run.

This step runs unconditionally as part of `sync`/`--rebuild-history`;
there's no flag to skip it and no separate command to invoke it in
isolation.
