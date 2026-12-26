# Pipeline: what each CLI command actually does

The CLI is `handbook.sync.cli`, installed as the `cp-handbook` console
script. It has five subcommands: `init`, `sync`, `search`, `status`,
`canvas`. A second console script, `cp-handbook-mcp`, is the MCP server;
it's described at the end.

There is no `materialize` command. Materialization is not a separate CLI
stage — it runs automatically, in-process, as one step inside `sync` (and
`--rebuild-history`).

Every handler is thin: it reads the settings (`handbook.config.Config`),
then delegates to `handbook.sync.pipeline` or another module. No
subcommand contains business logic of its own.

## Where the settings are

`handbook.config.default_config_path()` decides:

- In a checkout of this repository: `config/settings.toml`.
- For an installed package: `~/.config/cp-handbook/settings.toml`, or
  under `$XDG_CONFIG_HOME` or `%APPDATA%` where those are set.

Three settings are read: `[vault] path`, `[codeforces] handle` and `[git]
auto_commit`. Only `init` writes the file. Whatever else is in it is kept
then, except for comments. A file that isn't valid TOML is reported by
name, and never written over.

## `cp-handbook init`

```bash
cp-handbook init [--handle HANDLE] [--vault PATH] [--git]
```

1. Loads the existing settings, if there are any.
2. Prompts for a Codeforces handle and a vault directory if not passed
   as flags — falling back to the existing configured value as the
   default, and to non-interactive (empty-string) behavior if stdin
   isn't a TTY, so it never blocks a test or CI run.
3. Creates the vault directory if it doesn't exist
   (`ensure_directory`).
4. Writes the handle and the vault path back to the settings file, and
   `auto_commit = true` if it doesn't say anything about git yet. That
   does nothing until the vault is a repository of its own.
5. With `--git`: makes the vault a git repository of its own if it isn't
   one, writes a `.gitignore` for what a sync regenerates unless there is
   one, and commits what's already there.

No Codeforces call is made.

## `cp-handbook sync`

```bash
cp-handbook sync [--handle HANDLE] [--count N] [--rebuild-history]
```

Refuses (exit code 1) if `init` hasn't been run. Otherwise, delegates
to `handbook.sync.pipeline.run_sync()` (or `run_rebuild()` if
`--rebuild-history` is passed — see below).

Both start by reading everything the vault has saved in `.handbook/`. If
one of those files is damaged — two computers and a merge conflict are
enough — that's said, with the file's name and what to do about it, and
nothing has been changed yet. None of them is the only place anything is
kept, so deleting one is always a way out.

`run_sync()`'s stages, in the order the code actually executes them:

1. **Fetch.** `CodeforcesClient.fetch_submissions(handle, count)` gets
   every submission (accepted or not), newest first.
2. **Learn the contests' names.** `learn_contests()` asks `contest.list`
   about contests it hasn't asked about before — once for ordinary ones and
   once for gym contests, because Codeforces lists those separately — and
   `SyncState` remembers the answer. If Codeforces doesn't answer, that's a
   warning, and the next sync asks again. Requests to the API are at least
   two seconds apart, as Codeforces asks.
3. **Store every submission** (accepted or not) into `SyncState`, as a
   historical record, under its id. One that's known already is stored
   again, because its verdict may have changed: it was still being judged
   the last time, or it didn't survive the system tests.
4. **Bring the problem notes up to date** (`ProblemNotes.sync()`). For each
   problem among the submissions, one of these happens:
   - It's new: a `Problem` is built from its *full* submission history, and
     `Handbook.create()` writes its note. A title that's taken gets the
     problem's number added.
   - Codeforces knows something its note doesn't say — it's solved at last,
     or got a rating: `Handbook.refresh()` changes the lines that were
     generated, and no others.
   - Its metadata was lost to an earlier version's `--rebuild-history`: it
     comes back, and a leftover duplicate note goes to
     `.handbook/removed/` if nobody wrote in it. If somebody did, it stays
     and is named in a warning.
   - Nothing changed, which is the usual case. The file isn't touched.

   A problem that was just solved for the first time also gets a revision
   note (`Revision Notes/<slug>.md`), which is kept up to date the same way.
   A note somebody deleted isn't written again.
5. **Mend properties that don't parse.** Earlier versions wrote a title
   with a quote in it, or a tag like `*special`, in a way YAML can't read.
   Those lines are quoted properly; hand edits to them stay.
6. **Read the vault** (`handbook.sync.vault.read_vault()`): every saved
   item with what its note says laid on top, and every note somebody wrote
   by hand. Everything below works from that.
7. **Materialize.** `MaterializationEngine.materialize()` scans every
   `Problem`'s `algorithms`/`patterns`/`mistakes` and its contest, and
   creates a note for each one that doesn't have any yet (see
   "Materialization" below).
8. **Bring the contest notes up to date** (`ContestNotes`): real name,
   start and duration, and every problem tried so far, in order, each
   linked to its note. Where an earlier version left two notes for one
   contest, they become one: whatever was typed into either is kept, and
   the other file goes to `.handbook/removed/`.
9. **Build the graph and export it.** `GraphBuilder(problems).build()`,
   then `graph.export_json()` written to `.handbook/graph.json`.
10. **Compile the problems' notebook pages.**
    `handbook.sync.notebook.compile_notebook_pages()` runs every problem
    through `KnowledgeCompiler` + `NotebookRenderer`. This has its own,
    separately-tested golden-snapshot contract.
11. **Build a second, richer graph** over every item, in which the
    algorithms, patterns, mistakes and contests are real nodes and not
    shadows.
12. **Evolve.** `LearningEvolutionEngine.evolve()` appends any new
    solve/growth/mastery events to `.handbook/evolution/events.jsonl`
    (idempotent — see `docs/DESIGN_DECISIONS.md`).
13. **Build the notebook site.** `build_notebook_site()` compiles every
    item (this time over the richer graph, with evolution-derived
    sections), then post-processes the rendered HTML: real cross-page
    `<a href>` links (replacing inert placeholder spans), breadcrumbs,
    prev/next navigation, a shared timeline sidebar, and the
    `Notebook/index.html` dashboard (personal statistics, mastery
    breakdown, review queue, browse-by-kind). Pages of items that are gone
    or renamed are removed.
14. **Update `SyncState`'s bookkeeping** (`handle`, `last_synced_at`) and
    save.

The command prints a summary: submissions fetched, problems imported,
attempted, updated and repaired, a warning for each note that couldn't be
read or updated in full, any possible duplicates, notebook pages compiled,
items materialized, evolution events recorded, and final graph node/edge
counts.

Finally, if `[git] auto_commit` is on and the vault folder is itself the
root of a git repository, `handbook.git.commit_vault()` commits it with a
message that says what was synced. If that doesn't work out — a merge is
under way, git has no name to put on the commit — it's a warning, and the
exit code is still 0.

### `--rebuild-history`

```bash
cp-handbook sync --rebuild-history
```

Runs `handbook.sync.pipeline.run_rebuild()` instead. It works offline and
builds everything that's derived again:

1. Every problem is worked out again from its saved metadata and the
   stored submissions, and its note brought in line, in place. What
   Codeforces said about a problem — name, rating, tags — can't be derived
   from submissions, so it's kept, and so are ids. A problem note that has
   gone missing is written again; that's the one thing a rebuild does that a
   sync doesn't.
2. The learning history starts over: one entry per problem, dated when it
   was solved or else first tried, and for each topic how many problems use
   it and where it stands by now. The steps in between that a series of
   syncs had recorded on the way — "now used by 3 problems", an attempt at
   something that's solved by now — can't be told from the submissions
   afterwards, so they're gone from it.
3. Stages 5 to 13 above run as in a sync.
4. All of that is derived a second time, from what's on disk now, into an
   empty folder, and compared file by file with the first result. The
   command says whether they match (`RebuildReport.deterministic`).

This exists to recover from corruption, and to verify that the pipeline
actually is deterministic, not just assumed to be.

## `cp-handbook search`

```bash
cp-handbook search QUERY... [--kind KIND] [--limit N]
```

Read-only. Loads the vault as it is right now, no sync needed, and prints
the notes that match: title, kind, path, and the piece of text that
matched. Every word has to occur. An exact title comes before a title that
contains the query, then tags, then the text of the notes, which includes
problem numbers like `1520B`. Titles that are only similar to the query
come up when nothing else does. The ranking is
`handbook.graph.search.SearchEngine`'s; `handbook.search` gives it the
notes' text to look at.

## `cp-handbook status`

```bash
cp-handbook status
```

Read-only. Prints which settings file is in use, the configured
handle/vault, whether syncs are committed to git (and if not, why), and
known problem count, imported submission count, and last-synced timestamp
from `SyncState`. No Codeforces call, no graph build, no writes.

## `cp-handbook canvas`

```bash
cp-handbook canvas [--output DIR] [--serve [--port N]]
```

Refuses (exit 1) before `init`. Otherwise:

1. Builds the *current* graph via
   `handbook.sync.pipeline.load_current_graph()`, from the vault as it is
   right now, deliberately **without** calling
   `MaterializationEngine.materialize()`, so looking at the canvas can
   never itself create a new materialized item as a side effect.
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

`handbook.materialize.MaterializationEngine.materialize(problems, known=)`:

1. Counts, per slug, how many times it's referenced under
   `algorithms`, `patterns`, or `mistakes` across all given `Problem`s.
2. Skips whatever `known` answers to by title or alias: a note somebody
   wrote themselves is as good as a materialized one.
3. For each other slug that wasn't materialized before
   (`MaterializeState`), picks the winning field by highest reference
   count (ties broken `algorithms > patterns > mistakes`), builds an
   `Algorithm`/`Pattern`/`Mistake` with a deterministic id
   (`uuid5(NAMESPACE, "{kind}:{slug}")`), a one-sentence provenance
   note recording how many problems referenced it and when, and every
   other free-text field left blank.
4. Separately, for each distinct contest, builds a `Contest` item. It
   starts out under the contest's number; `ContestNotes` gives it its name
   and keeps its list of problems current from then on.
5. Persists each via `Handbook.create()`, which only ever adds a file. If
   another note occupies that path, the engine records a warning and skips
   that one item rather than failing the whole run.
6. Records every newly-materialized slug in `MaterializeState` so it
   is never materialized again, not even after its note was deleted.

This step runs unconditionally as part of `sync`/`--rebuild-history`;
there's no flag to skip it and no separate command to invoke it in
isolation.

## `cp-handbook-mcp`

```bash
cp-handbook-mcp [--vault PATH]
```

Serves MCP over stdin and stdout until the client hangs up. Each call
loads the vault afresh. `search_notes`, `read_note`, `related_notes`,
`review_queue` and `recurring_mistakes` only read. `fill_section` writes
into one section of one note, if that section is still blank
(`handbook.fill`): the note is read again right before, the result is read
back before it's saved, and if anything but that section would change,
nothing is written.
