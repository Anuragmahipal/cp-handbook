"""What an assistant can do with the vault.

Five tools read and one writes. Each looks at the vault as it is at that
moment, so an answer is never older than the notes, and nothing has to be
synced first.

They follow "AI Responsibilities" in ``docs/PRODUCT.md``: find patterns
and recurring mistakes, link knowledge, keep an eye on what's due -- but
never replace thinking. That's why there's no tool to create, change or
delete a note. The one that writes only takes something down where nobody
has written yet (:mod:`handbook.fill`).

Nothing here knows about MCP. A tool is a method that returns a small
dataclass, its docstring is what the assistant gets to read about it, and
what goes wrong is a :class:`~handbook.exceptions.HandbookError` that says
so in words.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from handbook.config import Config
from handbook.evolution import EvolutionLog, made_in, review_queue, times_made
from handbook.exceptions import ConfigurationError, HandbookError, NoteError
from handbook.fill import blank_sections, fill_section
from handbook.graph import Edge, GraphBuilder, Node
from handbook.models import KnowledgeItem, KnowledgeStatus, Mistake, Problem
from handbook.search import search
from handbook.sync.vault import Vault, load_vault
from handbook.utils.slug import note_slug

Kind = Literal["algorithm", "contest", "mistake", "pattern", "problem", "topic"]

# These have no slots because the MCP library works out a schema for each,
# and takes a slot for the default value of its field.


@dataclass(frozen=True)
class NoteRef:
    title: str
    kind: str
    note: str
    """Its path in the vault. Blank if there's no such note (any more)."""


@dataclass(frozen=True)
class Hit(NoteRef):
    where: str
    """What matched: the title, an alias, a tag, or a section's name."""
    snippet: str


@dataclass(frozen=True)
class SearchResult:
    hits: list[Hit]
    more: bool
    """Are there more than these?"""


@dataclass(frozen=True)
class NoteText(NoteRef):
    text: str
    revision_note: str
    """The text of the problem's revision note, if it has one."""
    blank_sections: list[str]
    """What nobody has written yet, in either of the two."""
    warnings: list[str]
    """What in it can't be read, if anything."""


@dataclass(frozen=True)
class Link(NoteRef):
    relation: str
    remark: str
    """What the note that makes the link says about it."""


@dataclass(frozen=True)
class RelatedNotes(NoteRef):
    links: list[Link]
    """What this note points to."""
    backlinks: list[Link]
    """What points to this note."""


@dataclass(frozen=True)
class DueNote(NoteRef):
    why: str


@dataclass(frozen=True)
class ReviewQueue:
    due: list[DueNote]


@dataclass(frozen=True)
class RecurringMistake(NoteRef):
    times: int
    problems: list[str]
    cause: str
    prevention: str


@dataclass(frozen=True)
class RecurringMistakes:
    mistakes: list[RecurringMistake]


class HandbookTools:
    """The tools, for one vault: ``vault_root``, or by default whichever
    the settings name at the time."""

    def __init__(self, vault_root: Path | None = None) -> None:
        self._vault_root = vault_root

    def search_notes(
        self,
        query: str,
        kind: Kind | None = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 10,
    ) -> SearchResult:
        """Search the user's notes, best match first.

        Looks at titles, aliases, tags, problem numbers like 1520B and
        everything written in the notes. Every word has to occur, so fewer
        words find more. `kind` limits it to one kind of note.
        """
        vault = load_vault(self._root())
        found = search(vault, query, kind=kind, limit=limit + 1)
        hits = [
            Hit(*_ref(vault, hit.item), where=hit.where, snippet=hit.snippet)
            for hit in found[:limit]
        ]
        return SearchResult(hits=hits, more=len(found) > limit)

    def read_note(self, note: str) -> NoteText:
        """Read one of the user's notes in full, as Markdown.

        `note` is its title, an alias, its path in the vault, or for a
        problem its number, like 1520B. A solved problem comes with its
        revision note. Also tells which sections are still blank: good
        ones to ask the user about.
        """
        vault = load_vault(self._root())
        item = _find(vault, note)
        text = vault.notes.get(item.id)
        if text is None:
            raise HandbookError(f"The note about {item.title!r} has been deleted.")
        revision_note = vault.revision_notes.get(item.id)
        files = [n.relative_path for n in (text, revision_note) if n is not None]
        return NoteText(
            *_ref(vault, item),
            text=text.text,
            revision_note=revision_note.text if revision_note is not None else "",
            blank_sections=list(blank_sections(vault, item)),
            warnings=[w for w in vault.warnings if w.startswith(tuple(files))],
        )

    def related_notes(self, note: str) -> RelatedNotes:
        """What one of the user's notes links to, and what links back to it.

        `note` is named as for read_note. For an algorithm, the backlinks
        are the problems that use it; for a mistake, the problems it was
        made in. A link of kind "unknown" is to a note that doesn't exist.
        """
        vault = load_vault(self._root())
        item = _find(vault, note)
        graph = GraphBuilder(vault.items).build()
        links = graph.related(item.id, direction="out")
        backlinks = graph.related(item.id, direction="in")
        return RelatedNotes(
            *_ref(vault, item),
            links=[_link(vault, edge, other) for edge, other in links],
            backlinks=[_link(vault, edge, other) for edge, other in backlinks],
        )

    def review_queue(self) -> ReviewQueue:
        """What's due for revision, the most urgent first: what the user
        marked "Needs Review", then the topics that the number of problems
        solved with them calls due."""
        root = self._root()
        vault = load_vault(root)
        due = review_queue(vault.items, EvolutionLog(root))
        return ReviewQueue([DueNote(*_ref(vault, i), why=_why_due(i)) for i in due])

    def recurring_mistakes(
        self, at_least: Annotated[int, Field(ge=1)] = 2
    ) -> RecurringMistakes:
        """The mistakes the user keeps making, the most frequent first,
        with the problems they happened in and what the user wrote about
        the cause and how to prevent it.

        Only those made `at_least` this often. With 1, that's all of them.
        """
        vault = load_vault(self._root())
        graph = GraphBuilder(vault.items).build()
        mistakes = [
            RecurringMistake(
                *_ref(vault, item),
                # Somebody wrote it down, so it happened, linked or not.
                times=max(item.occurrences, times_made(item, graph)),
                problems=[problem.title for problem in made_in(item, graph)],
                cause=item.cause,
                prevention=item.prevention,
            )
            for item in vault.items
            if isinstance(item, Mistake)
        ]
        mistakes = [mistake for mistake in mistakes if mistake.times >= at_least]
        mistakes.sort(key=lambda mistake: (-mistake.times, mistake.title.lower()))
        return RecurringMistakes(mistakes)

    def fill_section(self, note: str, section: str, text: str) -> str:
        """Take something down for the user, in a section of a note that is
        still blank.

        Only when the user asks for it, and only what they have said or
        agreed to in this conversation, in their words. They learn by
        writing these notes, so don't write an insight for them: ask what
        it was. If anything is there already it's refused, and there's no
        way around that. `note` is named as for read_note, which also tells
        which sections are blank.
        """
        root = self._root()
        vault = load_vault(root)
        item = _find(vault, note)
        try:
            written = fill_section(root, vault, item, section, text)
        except NoteError as error:
            blank = ", ".join(blank_sections(vault, item)) or "none"
            raise HandbookError(
                f"Nothing was written. The note about {item.title!r} {error}. "
                f"Sections that are still blank: {blank}."
            ) from error
        return (
            f"Written under {section!r} in {written.relative_path}. The notebook "
            "shows it after the next `cp-handbook sync`."
        )

    def _root(self) -> Path:
        root = self._vault_root or Config.load().vault_path
        if root is None:
            raise ConfigurationError(
                "cp-handbook isn't set up yet. That takes `cp-handbook init`."
            )
        if not root.is_dir():
            raise ConfigurationError(f"There's no vault at {root}.")
        return root


def _find(vault: Vault, name: str) -> KnowledgeItem:
    """The item somebody means by ``name``.

    Raises:
        HandbookError: if there's none, or more than one.
    """
    items = {item.id: item for item in vault.items}
    path = name.strip().removesuffix(".md")
    for notes in (vault.notes, vault.revision_notes):
        for item_id, note in notes.items():
            if note.relative_path.removesuffix(".md") == path:
                return items[item_id]

    slug = note_slug(name)
    meant = [item for item in items.values() if slug and slug in _slugs(item)]
    if not meant:
        raise HandbookError(
            f"There's no note called {name!r}. search_notes finds notes by any "
            "word in them."
        )
    if len(meant) > 1:
        paths = [vault.notes[i.id].relative_path for i in meant if i.id in vault.notes]
        raise HandbookError(
            f"More than one note is called {name!r}. Use its path instead: "
            f"{', '.join(paths)}."
        )
    return meant[0]


def _slugs(item: KnowledgeItem) -> set[str]:
    names = [item.title, *item.aliases]
    if isinstance(item, Problem):
        names.append(f"{item.contest_id or item.contest}{item.index}")
    return {note_slug(name) for name in names}


def _ref(vault: Vault, item: KnowledgeItem | Node) -> tuple[str, str, str]:
    """The three fields of a :class:`NoteRef`."""
    note = vault.notes.get(item.id)
    return item.title, item.kind, note.relative_path if note is not None else ""


def _link(vault: Vault, edge: Edge, other: Node) -> Link:
    return Link(*_ref(vault, other), relation=edge.type.value, remark=edge.notes)


def _why_due(item: KnowledgeItem) -> str:
    if item.status is KnowledgeStatus.NEEDS_REVIEW:
        return f'marked "{item.status}" in the note'
    return "going by the number of problems solved with it"
