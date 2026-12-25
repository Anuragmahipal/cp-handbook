# CP Handbook

A local-first, file-based knowledge system for competitive programming.
It turns solved Codeforces problems into a permanent, cross-linked,
continuously-evolving notebook — instead of a pile of solved problems
you'll never look at again.

Everything is stored as plain Markdown in a directory ("vault") on your
own machine. Nothing is sent anywhere except read-only calls to the
public Codeforces API.

## The problem it solves

Competitive programmers solve hundreds of problems and remember very
little of it a year later. Notes, if they exist at all, are scattered,
unlinked, and never revisited. CP Handbook exists so that every solved
problem does three things automatically:

1. Becomes a structured, permanent note (a `Problem`), not a solved
   tab you close.
2. Strengthens the *concepts* behind it — the Algorithm, Pattern, or
   Mistake it was tagged with gets a real page of its own the first
   time it's referenced, and a backlink to this problem forever.
3. Is recorded in an append-only history, so "what did I learn this
   month" is a fact you can look up, not something you have to
   reconstruct from memory.

The rest is up to you: the insight behind a problem is yours to write,
in Obsidian or any editor. What you write shows up in the notebook, the
graph and search, and nothing you typed is ever overwritten.

## Major features

- **Six knowledge types** — `Algorithm`, `Problem`, `Pattern`,
  `Mistake`, `Contest`, `Topic` — stored as Markdown notes with YAML
  frontmatter, Obsidian callouts, Mermaid relationship diagrams, and
  Dataview queries.
- **Codeforces sync** — `cp-handbook sync` fetches your submissions and
  turns each problem into a `Problem` note plus, once it's solved, a
  revision-note scaffold. Its tags become typed relations to Algorithm
  notes, and its contest gets one note under its real name, with every
  problem you tried linked.
- **Your notes are read back** — hand-written sections, corrected
  properties, links and whole notes of your own all count. See
  [Writing in the vault](#writing-in-the-vault).
- **Search** — `cp-handbook search` looks through titles, aliases, tags
  and everything written in the notes.
- **Knowledge Graph** — an in-memory, derived index of every
  relationship between notes: lookup, traversal, ranked search,
  duplicate detection, and JSON/DOT/NetworkX export. See
  [`docs/KNOWLEDGE_GRAPH.md`](docs/KNOWLEDGE_GRAPH.md).
- **Knowledge Materialization Engine** — the first time a problem
  references "Binary Search" and no such note exists, one is created
  automatically — title, kind, stable id, real backlinks — with its
  free-text fields left blank for you to fill in by hand. See
  [`docs/PIPELINE.md`](docs/PIPELINE.md).
- **Learning Intermediate Representation (LIR) + Notebook Renderer** —
  a renderer-independent model of "learning content" (pages, sections,
  diagrams, memory anchors, review cues), compiled from every
  knowledge item and rendered as static, dependency-free HTML/CSS/SVG.
- **Notebook Site** — every compiled page gets breadcrumbs, prev/next
  navigation, a shared chronological timeline sidebar, and real
  cross-page hyperlinks, plus a dashboard (`Notebook/index.html`) with
  personal statistics, a mastery breakdown, and a review queue.
- **Learning Evolution Engine** — an append-only, idempotent JSON
  Lines history of what was learned and when (solves, knowledge
  growth, mastery milestones), driving the notebook's "Learning
  History" sections and vault-wide Personal Statistics.
- **Canvas** — a Cytoscape.js-powered, spatial view of the whole
  knowledge graph: `cp-handbook canvas` writes a static HTML file;
  `cp-handbook canvas --serve` runs a tiny local server so dragging a
  node persists its position across reloads.
- **Git history and an MCP server**, both optional: see
  [Keep the vault in git](#keep-the-vault-in-git) and
  [Use it from an AI assistant](#use-it-from-an-ai-assistant).

## Installation

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run cp-handbook init
```

`init` asks for your Codeforces handle and a vault directory, and writes
them to the settings file. In a checkout of this repository that's
`config/settings.toml`; for an installed package it's
`~/.config/cp-handbook/settings.toml` (`$XDG_CONFIG_HOME` and `%APPDATA%`
are respected). `cp-handbook status` says which one is in use.

```toml
[vault]
path = "/absolute/path/to/your/vault"

[codeforces]
handle = "your_handle"

[git]
auto_commit = true
```

These are all the settings there are. Anything else in the file stays,
except for comments: `init` writes the file anew.

## Quick start

```bash
uv run cp-handbook init      # prompts for a CF handle + vault directory
uv run cp-handbook sync      # fetches your submissions, builds the vault
uv run cp-handbook search two pointers
uv run cp-handbook status    # what's configured and what's been synced
uv run cp-handbook canvas    # render the current graph as canvas.html
```

`init` also works without asking:
`cp-handbook init --handle tourist --vault ~/cp-vault`.

You don't need Codeforces to try the persistence engine directly:

```python
from handbook import Handbook
from handbook.models import Algorithm

hb = Handbook()  # the vault in the settings, or ./vault without any
hb.store(Algorithm(title="Binary Exponentiation"))
```

## Typical workflow

```
solve a problem on Codeforces
        │
        ▼
cp-handbook sync
        │
        ├─ new Problem note + revision-note scaffold
        ├─ an algorithm, pattern or mistake that's mentioned for the
        │  first time gets a materialized stub note of its own
        ├─ its contest's note gets the problem added to its list
        ├─ everything you wrote since the last time is read
        ├─ Learning Evolution log gets new solve/growth/mastery events
        └─ Notebook site rebuilt: every page recompiled + relinked,
           dashboard and timeline refreshed
        │
        ▼
open <vault>/Notebook/index.html to review, or
cp-handbook canvas --serve to explore the graph spatially
        │
        ▼
write down the insight, the pitfall, the mistake — in Obsidian,
in whichever note it belongs — and find it in the notebook after
the next sync
```

Every step of `sync` is safe to re-run: no problem, contest or topic ever
gets a second note. It also catches up with what changes later, such as a
rating, or a verdict that wasn't in yet or didn't survive the system tests.

## Writing in the vault

The notes are yours to edit. All of this reaches the notebook, the graph
and search:

- **Any section**, whether you write between the `<!-- ai:… -->` comments,
  below them, or under a heading of your own.
- **Properties**: a corrected title, a rating, tags, aliases. Setting
  `status` to `Needs Review` puts the note in the review queue;
  `Mastered` or `Archived` takes it out.
- **Links**: `[[Binary Search]]` in a sentence connects the two notes just
  like an entry in a list does.
- **Notes of your own**, in any of the vault's folders. A file
  `Mistakes/Off by one.md` with nothing but text in it is a mistake like
  any other. A second note about something that already has one adds to it.
- **Problems from anywhere**: write a note in `Problems/`. What it doesn't
  say, the notebook doesn't claim, so tell it with properties:

  ```yaml
  ---
  platform: AtCoder
  contest: Educational DP Contest
  index: A
  rating: 800
  solved: true            # or solved_at: 2026-05-01
  algorithms: [Dynamic Programming]
  ---
  ```

Where you and Codeforces disagree, you're right — except about what
follows from your submissions: whether a problem is solved, how many
attempts it took, and when.

A sync only ever changes lines it generated itself, and only while they're
still exactly what it wrote. A note that's half-edited is left alone and
named in a warning. A note you delete stays deleted (`sync
--rebuild-history` is the one thing that writes a missing problem note
again), and notes the handbook itself has no more use for, such as the
second copy of a contest that earlier versions wrote, are moved to
`.handbook/removed/`, never deleted.

## Keep the vault in git

```bash
uv run cp-handbook init --git
```

makes the vault a git repository of its own. From then on every sync that
changed something is committed to it, with a message like `Sync tourist: 2
solved, 1 attempted`, and so is whatever you wrote since the last one. It
never pushes.

It only acts when the vault folder is itself the root of a repository. A
vault inside another repository, like the `vault/` folder of this checkout,
is left alone. `auto_commit = false` in the settings turns it off, and if
git can't commit for some reason, you get a warning and the sync is still
fine.

## Use it from an AI assistant

`cp-handbook-mcp` is an [MCP](https://modelcontextprotocol.io) server that
lets an assistant look things up in your vault. For Claude Code:

```bash
claude mcp add --transport stdio --scope user cp-handbook -- \
    uv --directory /path/to/cp-handbook run cp-handbook-mcp
```

Other clients, such as Claude Desktop, take the same as JSON:

```json
{
  "mcpServers": {
    "cp-handbook": {
      "command": "uv",
      "args": ["--directory", "/path/to/cp-handbook", "run", "cp-handbook-mcp"]
    }
  }
}
```

It uses the vault in the settings, or another one with `--vault PATH`.

| Tool | What it does |
|---|---|
| `search_notes` | The same search as `cp-handbook search` |
| `read_note` | A note in full, and which of its sections are still blank |
| `related_notes` | What a note links to, and what links back to it |
| `review_queue` | What's due for revision, and why |
| `recurring_mistakes` | The mistakes you keep making, and where |
| `fill_section` | Takes something down for you in a section that's still blank |

`fill_section` is the only one that writes, and it's refused as soon as
there's anything in that section. The assistant is told to help you think
and not to write your insights for you, as
[`docs/PRODUCT.md`](docs/PRODUCT.md) has it.

The server itself runs on your machine and sends nothing anywhere. But
what an assistant reads through it goes to whoever runs that assistant.

## Project structure

```
src/handbook/
    models/           CP domain model: Algorithm, Problem, Pattern, Mistake,
                      Contest, Topic, Relation, and every enum
    core/             persistence engine: folder resolution, storage, the
                      Renderer interface, the id/path index
    notes/            reads notes back, and updates them without touching
                      what was typed
    renderers/        MarkdownRenderer (Obsidian notes), the notebook/
                      subpackage (HTML/CSS/SVG), canvas_renderer.py
    templates/        Jinja2 templates for the Markdown renderer
    graph/            the Knowledge Graph: index, resolver, traversal,
                      search, duplicate detection, export
    learning/         the Learning Intermediate Representation (LIR) and
                      its compiler/ subpackage (Knowledge -> LIR)
    materialize/      the Knowledge Materialization Engine
    evolution/        the Learning Evolution Engine (append-only history)
    canvas/           the layout-position store + the embedded HTTP server
    sync/             the Codeforces client, mapping, CLI, the vault
                      loader, and the pipeline that orchestrates all of it
    utils/            filesystem, slug and link helpers
    handbook.py       Handbook: store, create, refresh and edit notes
    config.py         where the settings are, and what they say
    search.py         search over titles, tags and the text of the notes
    fill.py           writing into a blank section, and nowhere else
    git.py            committing the vault
src/mcp_server/       the MCP server
examples/             checked-in LIR fixtures used by golden tests
tests/                about 2,200 tests in 91 files
docs/                 the documentation
config/settings.toml  vault path, Codeforces handle, git auto-commit
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for how these
packages depend on each other and why they're divided this way.

## Current limitations

- **Codeforces only.** Adding another judge means writing its own
  client alongside `handbook/sync/codeforces.py` and its own mapping
  module; nothing downstream of a `Problem` needs to change. You can
  write down a problem from anywhere by hand, though.
- **The notebook is as current as the last sync.** Search, the canvas
  and the MCP server read your notes as they are; the HTML pages are
  written by `sync` and `sync --rebuild-history`.
- **Mastery has no recency decay.** `mastery_for_count()` is a fixed
  threshold table (0 solves → New, 1–2 → Learning, 3–4 → Due, 5+ →
  Mastered) anchored to solve count, not wall-clock time. A mistake
  stays due from the third time on, however often you make it. A real
  spaced-repetition scheduler is future work. A `status` you set
  yourself overrides all of this.
- **A `Topic` has a note but no notebook page.** It's searchable and in
  the graph.
- **The canvas server is a local dev tool, not a service.** No auth,
  no request-size limits, binds to `127.0.0.1` only, and rebuilds the
  full graph on every request.
- **Single user, single machine.** No sync-across-devices, no
  multi-user support, no cloud storage.

## Screenshots

All of these are of a made-up account.

A problem's page: what was written in its note and its revision note, and
what it's linked to.

![Problem page](screenshots/problem_page_with_contest_and_links.png)

An algorithm's page, with the learning history the Learning Evolution
Engine adds:

![Algorithm page](screenshots/evolved_algorithm_page.png)

The top of the dashboard — statistics, weak areas and the review queue:

![Notebook dashboard](screenshots/notebook_dashboard.png)

A materialized page, before anybody wrote anything in its note:

![Materialized algorithm page](screenshots/materialized_algorithm_page.png)

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — packages, data
  flow, dependency direction.
- [`docs/PIPELINE.md`](docs/PIPELINE.md) — exactly what each CLI
  command does, stage by stage.
- [`docs/KNOWLEDGE_GRAPH.md`](docs/KNOWLEDGE_GRAPH.md) — node/edge
  types, invariants, shadow nodes.
- [`docs/CANVAS.md`](docs/CANVAS.md) — the canvas renderer, server,
  and layout store.
- [`docs/DESIGN_DECISIONS.md`](docs/DESIGN_DECISIONS.md) — the
  significant architectural choices and their trade-offs.
- [`docs/DEVELOPER_NOTES_SYNC.md`](docs/DEVELOPER_NOTES_SYNC.md) — why
  the Codeforces sync works the way it does.
- [`docs/TESTING.md`](docs/TESTING.md) — testing philosophy and what
  each test class guards against.
- [`docs/ROADMAP.md`](docs/ROADMAP.md) — Version 1 (this) vs. Version
  2 (direction only).
- [`docs/RETROSPECTIVE.md`](docs/RETROSPECTIVE.md) — what worked,
  what was rejected, what would change.

The per-chunk engineering notes (`docs/ARCHITECTURE_NOTES_*.md`) are
historical primary sources: they were written as each subsystem was
built, with more detail than the documents above. Each says at the top
what has changed since. [`docs/MANIFESTO.md`](docs/MANIFESTO.md),
[`docs/PRODUCT.md`](docs/PRODUCT.md) and
[`PROJECT_DIRECTION.md`](PROJECT_DIRECTION.md) are product-vision
documents, not architecture.

## Testing

```bash
uv run pytest -q
uv run ruff check src tests
```

See [`docs/TESTING.md`](docs/TESTING.md).
