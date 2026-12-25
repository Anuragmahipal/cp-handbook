# Codeforces Sync — Developer Notes

## Quick start

```bash
uv sync
uv run cp-handbook init      # prompts for handle + vault if not passed as flags
uv run cp-handbook sync
uv run cp-handbook status
```

`init`/`sync` also accept non-interactive flags directly:
`cp-handbook init --handle tourist --vault ~/cp-vault`.

## Why the pipeline is structured the way it is

**Two-pass dedup, keyed differently.** A Codeforces *submission* id and
a Codeforces *problem* are deduplicated separately, because they answer
different questions. `SyncState.has_imported(submission_id)` answers
"have I already looked at this exact judged attempt" — every accepted
submission is marked imported, even the second, third, etc. AC on the
same problem. `SyncState.has_problem(problem_key)` answers "does this
vault already have a note for this problem" — only the *first* AC for
a given problem ever creates a `Problem`/revision note. Conflating
these (e.g. only tracking problem keys) would silently reprocess a
resubmission in a new language forever; conflating them the other way
(only tracking submission ids) would let a re-solve create a duplicate
note.

**Everything downstream works from the vault, not from `SyncState`
alone.** `SyncState` keeps its own serialized copy of every synced
`Problem`, so there's always the *full* cumulative set of known problems
to build from, not just the current run's new ones. But that copy only
says what a problem's note was last written from. What the note says by
now is read back every time and laid on top (`handbook.sync.vault`), so an
edit made in Obsidian counts from the next sync on. The copy itself never
takes hand edits in: `refresh_note()` needs it to tell generated lines
from typed ones. See "Reading notes back" in `docs/DESIGN_DECISIONS.md`.

**A note follows Codeforces without being rewritten.** A rating assigned
after the round, or a problem solved at last, changes the generated lines
of its note and nothing else (`handbook.sync.problems`). A field
Codeforces sends back empty isn't news: a rating that was known once stays.

**Notebook pages are recompiled from that same full graph, every run.**
After the graph is rebuilt, `handbook.sync.notebook.
compile_notebook_pages()` runs every known problem through
`KnowledgeCompiler` and `NotebookRenderer`, writing
`Vault/Notebook/<Kind>/<slug>.html` — the same "rebuild from
everything known, not just this run's delta" choice the graph itself
already makes, extended one layer further. See
`docs/ARCHITECTURE_NOTES_COMPILER.md` for the compiler itself; this
module only orchestrates calling it and writing the result next to
(never inside) the existing Markdown note folders.

**Codeforces tags become `Problem.algorithms` relations, not just
`Problem.tags`.** They're written to both. This was a deliberate choice
to make the knowledge graph substance out of real synced data — tags
resolve to shadow nodes (e.g. "Dynamic Programming") when no matching
Algorithm note exists yet, which is exactly the graph's existing
shadow-node mechanism working as designed. Once a real "Dynamic
Programming" Algorithm note is added by hand, every problem that's ever
been tagged `dp` retroactively connects to it on the next sync (the
graph is rebuilt from scratch every run, so this "just happens").

**Title collisions are handled, not just tested around.** Two different
Codeforces problems can share an exact title (it happens — contests
reuse generic names like "Sum" or "Array"). `Handbook.store()` already
and correctly refuses this as a duplicate. The pipeline catches that
specific error once and retries with the title disambiguated using the
(globally unique) `contestId+index` — see `ProblemNotes._write` in
`problems.py`. This was found by writing the test for it,
not anticipated up front — worth flagging in case a similar collision
shape shows up elsewhere later.

**A contest's name is asked for once.** A submission only carries the
contest's number. `contest.list` returns every contest there is, so it's
asked only when there's a contest whose name isn't known, and the answer
is kept in `SyncState` — also when the answer is that there's no such
contest. Gym contests need a request of their own: with `gym=true`
Codeforces lists *only* those.

**The settings are read afresh every time.** `SyncConfig` is
`handbook.config.Config` under the name this package has always used for
it. Nothing keeps settings in memory, so tests can pass a file of their
own, and `init` can write one that the next command sees.

## Known simplifications (called out, not hidden)

- **A problem names its contest by number.** `Problem.contest` is the
  raw numeric Codeforces contest id. The contest's own note has the real
  name, and the number as an alias.
- **`time_spent_minutes` is a proxy, not a measurement.** It's
  `relativeTimeSeconds` at the moment of the accepted submission (time
  since contest start), which is only meaningful for submissions made
  during a live contest window — guarded against Codeforces' own
  out-of-contest sentinel value (`2^31 - 1`), but still just a proxy
  for "time spent," not a real one.
- **Only Codeforces.** Adding another judge means writing its own
  client alongside `codeforces.py` (fetch + parse) and its own mapping
  module; `pipeline.py`, `state.py`, and everything downstream of a
  `Problem` KnowledgeItem needs no changes to support a second judge.
- **`Algorithm`/`Pattern`/`Mistake`/`Contest` items are created as empty
  shells.** "Creating real Algorithm notes automatically from tag names
  would be guessing at content this prototype has no business guessing
  at," as this document used to say, and that's still true of the
  *content*. What a tag does get is a note with a real title, a stable id
  and a page of its own; its `intuition`, `implementation`, `pitfalls` and
  so on are left blank for a person to fill in. See
  `docs/ARCHITECTURE_NOTES_MATERIALIZATION.md`.

## Testing notes

- Every Codeforces-facing test goes through `CodeforcesClient(transport=
  fake_transport)` — a plain function from URL to raw JSON bytes. No
  `unittest.mock`, no monkeypatching `urllib` globally, no real network
  access, ever, in the test suite.
- CLI tests call `handbook.sync.cli.main(argv, config_path=..., client=
  ...)` directly rather than shelling out to the installed script. This
  exercises the exact same `argparse`/dispatch code a real invocation
  does. `tests/test_packaging.py` covers the rest: it builds the wheel and
  runs the commands from it, in a process of their own.
- `tests/conftest.py` has the fixtures for all of this:
  `cf_submission_payload`, a factory for a raw `user.status` submission
  dict, matching https://codeforces.com/apiHelp/objects#Submission, and
  `codeforces`, a client that answers both endpoints the way the real one
  does.
- `tests/test_sync_notebook_compilation.py` covers the notebook-
  compilation stage specifically: one `.html` per synced problem,
  written next to (not inside) the Markdown note folders, stable
  across repeated syncs, both at the `run_sync()` and CLI level. The
  compiler itself has its own test suite — see
  `docs/ARCHITECTURE_NOTES_COMPILER.md`'s "Testing" section.

## What would come next (not built here, on purpose)

- A second judge client (AtCoder is the natural next one, given a
  similarly simple public API).
- AI-assisted note filling, handwriting generation from the intermediate
  format, and any recommendation/spaced-repetition engine.
