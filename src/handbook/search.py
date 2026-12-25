"""Search a vault: titles, aliases, tags, and everything written in its notes.

::

    for hit in search(load_vault(vault_root), "lower_bound", kind="problem"):
        print(hit.item.title, hit.where, hit.snippet)

The ranking is :class:`~handbook.graph.search.SearchEngine`'s. That one
works on graph nodes, which carry no text on purpose, so this gives it
nodes of its own that do: each note's text goes along as metadata, the
last thing it looks at.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from handbook.graph.index import GraphIndex
from handbook.graph.node import Node
from handbook.graph.search import SearchEngine
from handbook.models import KnowledgeItem, Problem, Relation
from handbook.notes.content import REVISION_NOTE_SECTIONS, prose_in, section_title
from handbook.sync.vault import Vault
from handbook.utils.wikilinks import without_wikilinks

_SNIPPET_LENGTH = 100
_IN_REVISION_NOTE = frozenset(
    f"metadata.{section.text}" for section in REVISION_NOTE_SECTIONS if section.text
)
"""What :class:`~handbook.graph.search.SearchResult` calls the text that is
in a problem's revision note."""


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One item that matches, and why."""

    item: KnowledgeItem
    note: str
    """The note to open, relative to the vault: the item's own, or the
    revision note if that's where the match is. Blank if it was deleted."""
    where: str
    """What matched: "title", "alias", "tag", "similar title", or the name
    of the section in the note."""
    snippet: str
    """The words around the match -- or, if it was the title that matched,
    how the note begins."""
    score: float


def search(
    vault: Vault, query: str, *, kind: str | None = None, limit: int = 20
) -> list[SearchHit]:
    """The items that match ``query`` best, best first.

    Every word has to occur somewhere. An exact title beats a title that
    contains the query, which beats a tag, which beats the text of a note.
    Titles that are merely similar to the query only come up when nothing
    else does: then it was probably a slip of the pen.

    Args:
        kind: Only this kind of item: ``"problem"``, ``"algorithm"``, ...
    """
    items = {item.id: item for item in vault.items}
    index = GraphIndex()
    for item in sorted(items.values(), key=lambda item: (item.title.lower(), item.id)):
        node = Node.from_item(item)
        index.upsert_node(node.model_copy(update={"metadata": _searchable_text(item)}))

    results = SearchEngine(index).search(query, kind=kind, limit=limit)
    if results and "fuzzy" not in results[0].matched_field:
        results = [r for r in results if "fuzzy" not in r.matched_field]

    hits: list[SearchHit] = []
    for result in results:
        item = items[result.node.id]
        where, text = _match(item, result.matched_field)
        note = vault.notes.get(item.id)
        if result.matched_field in _IN_REVISION_NOTE:
            note = vault.revision_notes.get(item.id, note)
        hits.append(
            SearchHit(
                item=item,
                note=note.relative_path if note is not None else "",
                where=where,
                snippet=_around(text, query),
                score=result.score,
            )
        )
    return hits


def _match(item: KnowledgeItem, matched_field: str) -> tuple[str, str]:
    """``(where, the text to show a piece of)`` for a matched field."""
    if matched_field == "aliases":
        return "alias", ", ".join(item.aliases)
    if matched_field == "tags":
        return "tag", ", ".join(item.tags)
    if not matched_field.startswith("metadata."):
        opening = next(iter(prose_in(item).values()), "")
        return "similar title" if "fuzzy" in matched_field else "title", opening
    field = matched_field.removeprefix("metadata.")
    where = "number" if field == "problem" else section_title(type(item), field)
    return where, _searchable_text(item)[field]


def _searchable_text(item: KnowledgeItem) -> dict[str, str]:
    """Everything a note says besides its title, aliases and tags, by field."""
    texts = prose_in(item)
    for name in type(item).model_fields:
        value = getattr(item, name)
        if isinstance(value, list) and value and isinstance(value[0], Relation):
            texts[name] = "; ".join(_as_listed(relation) for relation in value)
    if isinstance(item, Problem):
        # "1520B" is what people call a problem as much as its title.
        texts["problem"] = f"{item.contest_id or item.contest}{item.index} {item.url}"
    return texts


def _as_listed(relation: Relation) -> str:
    name = without_wikilinks(relation.label) or relation.target
    return f"{name} — {relation.note}" if relation.note else name


def _around(text: str, query: str) -> str:
    """A piece of ``text``, on one line, with the first match of ``query``
    in it."""
    text = " ".join(text.split())
    if len(text) <= _SNIPPET_LENGTH:
        return text
    candidates = [query.strip(), *query.split()]
    places = (re.search(re.escape(c), text, re.IGNORECASE) for c in candidates if c)
    found = next((place.start() for place in places if place is not None), 0)
    start = max(0, min(found - _SNIPPET_LENGTH // 3, len(text) - _SNIPPET_LENGTH))
    piece = text[start : start + _SNIPPET_LENGTH]
    if start > 0:
        piece = "…" + piece.partition(" ")[2]
    if start + _SNIPPET_LENGTH < len(text):
        piece = piece.rpartition(" ")[0] + "…"
    return piece
