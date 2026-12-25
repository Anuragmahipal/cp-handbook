# The Knowledge Graph

`handbook.graph` builds and queries a derived, in-memory index of
every relationship between `KnowledgeItem`s. The vault (Markdown on
disk) remains the source of truth; `GraphBuilder(items).build()` produces
a `KnowledgeGraph` fresh from whatever `KnowledgeItem` instances it's
given, which in practice are those of `handbook.sync.vault.load_vault()`,
hand edits included. Nothing in this package touches the filesystem.

```python
from handbook.graph import GraphBuilder

graph = GraphBuilder(items).build()
graph.get("Binary Lifting")          # by id, slug, alias, or title
graph.related("Two Sum")             # every edge touching a node
graph.backlinks("Segment Tree")      # computed from edges, never Markdown
graph.search_engine().search("segment tree")
graph.duplicate_detector().find_duplicates()
graph.export_json() / .export_dot() / .export_networkx()
```

## Node types

There is one node type, `handbook.graph.node.Node` — a lightweight
projection of a `KnowledgeItem`'s identity and classification metadata
(`id`, `kind`, `title`, `slug`, `aliases`, `tags`, `difficulty`,
`status`), never its
rendered body or free-text fields. A `Node` carries `is_shadow: bool`
to distinguish two origins:

- **Real nodes** — built by `Node.from_item(item)` from an actual
  `KnowledgeItem` that exists in the vault.
- **Shadow nodes** — built by `Node.shadow(target)` for a relation
  target string that doesn't resolve to any known item. A shadow
  node's id is deterministic (derived from the target string), so
  referencing the same unresolved name twice always produces the same
  node, never a duplicate.

`Node` deliberately carries none of an item's own data beyond identity
metadata — see `docs/ARCHITECTURE_NOTES_EVOLUTION.md`'s explanation of
why `handbook.evolution.stats` needed a separate `items_by_id` lookup
passed in rather than reading rating/created_at off a `Node` directly.

## Edge types

`handbook.graph.edge.Edge` is a typed, directed connection between two
node ids, carrying the `RelationType` it was derived from
(`prerequisite`, `uses`, `appears_in`, `contains`, `similar_to`, ...;
the full vocabulary is `handbook.models.enums.RelationType`), plus
`confidence`, `provenance` (`"field:<field_name>"` — which model field
the edge came from), and a `derived` flag reserved for edges the graph
might invent itself in the future (nothing currently sets it).

Every edge also has an `EdgeDirection` — `FORWARD` or `BIDIRECTIONAL`
— decided by `default_direction(relation_type)`. Hierarchical relation
types (`prerequisite`, `uses`, `contains`, ...) default `FORWARD`;
symmetric ones (`similar_to`, `related`, `contrasts_with`) default
`BIDIRECTIONAL`. This
matters concretely: `Traversal.topological_sort()` and
`.cycle_detection()` only walk `FORWARD` edges, because a
`BIDIRECTIONAL` edge describes a symmetric relationship, not a
hierarchy, and including it would make any pair it connects trivially
"cyclic."

More than one edge between the same ordered pair of nodes is
supported and intentional (e.g. two different problems each declaring
a `uses` relation to the same algorithm produce two edges, not one
deduplicated edge) — `graph/duplicates.py`'s
`find_duplicate_edges()` is what flags a *same-type* duplicate as
worth a person's attention, without the graph itself collapsing
anything silently.

## Invariants

- **Two-pass construction, so resolution never depends on input
  order.** `GraphBuilder.build()` registers every node before
  resolving any edge. Without this, an item whose relation points at
  an item appearing later in the input list would resolve to a shadow
  node on first build, only to have the real node appear moments
  later under a different id. This also means `items` can come from
  an unordered source (a directory listing, a set) with no special
  handling.
- **Relation-field discovery is generic, not a hardcoded table.**
  `GraphBuilder._relation_fields()` walks each item's Pydantic schema
  and picks out any field typed `Relation` or `list[Relation]`. A new
  knowledge type or a new relation field needs no change to
  `GraphBuilder` — it's discovered automatically.
- **Edge direction follows literal authorship, not relation
  semantics.** `Edge.source` is always the declaring item;
  `Edge.target` is always what it points at, for every `RelationType`
  alike (a `Problem` declaring `algorithms=["Binary Search"]` produces
  `Problem --uses--> Binary Search`, never the reverse) — semantics
  about which direction "matters" for traversal are handled separately
  by `EdgeDirection`, not by flipping source/target.
- **A shadow node is deterministic and stable, never a fresh id per
  reference.** The same unresolved target string always resolves to
  the same shadow node id, so a dangling reference stays a *single*,
  queryable, backlink-bearing node rather than one throwaway node per
  mention.
- **Every collaborator (`Resolver`, `Traversal`, `SearchEngine`,
  `DuplicateDetector`, `Exporter`) reads from one shared `GraphIndex`,
  never keeps its own copy.** `GraphIndex` is the graph's only mutable
  state; everything else is a read-only view constructed around a
  reference to it, which is what makes each independently
  unit-testable without a full `GraphBuilder.build()`.

## How relationships are discovered

A relationship becomes an edge because a `KnowledgeItem` field is
typed as a `Relation` or `list[Relation]` — never because of a tag
co-occurrence or any inference. A `[[link]]` somebody typed in a note does
count, but not because the graph knows about Markdown: the vault loader
turns it into a relation before, one of the field its list belongs to, or
of `related_items` if it's in a sentence. `Problem.
algorithms`, `Problem.patterns`, `Problem.mistakes`,
`Pattern.related_algorithms`, `Contest.problems`,
`KnowledgeItem.prerequisites`, `KnowledgeItem.related_items`, and every
other `Relation`-typed field are all discovered the same way, by
`GraphBuilder._relation_fields()` inspecting the Pydantic model. A
plain string is accepted as shorthand at the model layer
(`coerce_relations()`) and becomes a `Relation` with that field's
default `RelationType` before the graph ever sees it — so by the time
`GraphBuilder` runs, every relationship is already a typed `Relation`,
not a string to interpret.

`Resolver.resolve(target)` then turns each `Relation.target` string
into a concrete node: it tries id, then slug, then alias, then title,
in that order, and falls back to a deterministic shadow node only if
none of those match.

## Why the graph is the central source of truth for relationships

Every downstream consumer — the compiler's "Related X" sections
(`handbook.learning.compiler.helpers.related_pairs`), the
materialization engine's backlink counts, the notebook site's
backlink counts and dashboard, and the canvas renderer — reads
relationships exclusively from a `KnowledgeGraph`, never by
re-deriving them from a `KnowledgeItem`'s own relation lists directly.
This is what lets a materialized item's backlinks "stay fresh" without
being stored anywhere: they're computed live from the graph at
compile/render time, every run, from whatever the graph currently
contains — see `docs/ARCHITECTURE_NOTES_MATERIALIZATION.md`. The
underlying vault (Markdown notes) is still the ultimate source of
truth for an item's *content*; the graph is the source of truth for
*how items relate to each other*, since that relational structure
doesn't otherwise exist as a queryable thing anywhere on disk (there
is no separate "links" file — `graph.json` is an export of the graph,
not an input to it).

## How new node types can be added

A new `KnowledgeItem` subtype (a seventh knowledge type, say) needs:

1. A folder registered in `handbook.core.folders._FOLDER_MAP`, so
   `Handbook.store()` knows where to write it.
2. Its own class in `handbook.models`, with any `Relation`/
   `list[Relation]` fields it needs — no registration required
   anywhere in `handbook.graph`. `GraphBuilder`'s generic field
   discovery picks up new relation fields automatically, and
   `Node.from_item()` works for any `KnowledgeItem` subtype without
   modification.
3. Optionally, a `Compiler` subclass (`handbook.learning.compiler`) if
   it should render in the notebook, and a folder mapping in
   `resolve_folder` (step 1) if it doesn't already share one.

No change to `GraphIndex`, `Resolver`, `Traversal`, `SearchEngine`, or
`Exporter` is required for a new node type to work correctly — this is
the concrete payoff of relation-field discovery being generic rather
than hardcoded.
