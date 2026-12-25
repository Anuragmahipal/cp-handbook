"""The vault as its owner sees it: every item, with what its note says.

::

    vault = load_vault(vault_root)
    vault.items           # every problem, algorithm, contest, ...
    vault.notes           # the note each of them is written in, by item id
    vault.revision_notes  # the same for the revision notes of problems
    vault.warnings        # notes that couldn't be read, or only in part

Three things come together here:

1. **What was saved**: the problems that were synced and the items that
   were materialized from them. For an item whose note is gone, that's
   all there is.
2. **What the notes say**, laid on top (:mod:`handbook.notes.overlay`).
   A revision note counts towards its problem.
3. **Notes the handbook never wrote.** Any note in one of the vault's
   folders is an item of that folder's kind, unless it's about one that
   is already there. Then it's a second note about the same thing, and
   its text is added to the first.

Reading is all this does. The notebook, the graph, the search and the MCP
server all start from here, so none of them needs to know where any of it
came from.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID, uuid5

from handbook.core.folders import knowledge_folders
from handbook.core.index import StorageIndex
from handbook.materialize import MaterializeState
from handbook.materialize.engine import without_provenance
from handbook.models import KnowledgeItem, Problem, Relation, RelationType
from handbook.notes import Note, read_notes
from handbook.notes.content import (
    Content,
    prose_in,
    read_content,
    read_revision_note,
)
from handbook.notes.overlay import add, as_moment, lay_over, written_at
from handbook.sync.note_writer import REVISION_NOTES_FOLDER
from handbook.sync.problems import problem_key_of
from handbook.sync.state import SyncState
from handbook.utils.slug import note_slug
from handbook.utils.wikilinks import names_linked_in

_ID_NAMESPACE = UUID("7a1d4c9e-52b8-4f3a-8e60-1c9f0b7d2e35")
"""Distinct from every other package's, so that a note somebody wrote
never gets the id of a materialized one."""

_UNSAID = {"platform": "Other", "contest": "?", "index": "?"}
"""What a problem or contest somebody wrote down is missing if they
didn't say, for fields that can't be blank."""

_NOT_ASSUMED = {"source": "Other", "solved": None, "attempts": 0}
"""What is only true of a problem somebody wrote down if they say so."""

_LINK_LINE = re.compile(r"^> \*\*Link:\*\* (?P<url>\S+)", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class Vault:
    """Everything in one vault, as it is right now."""

    items: list[KnowledgeItem] = field(default_factory=list)
    notes: dict[str, Note] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    revision_notes: dict[str, Note] = field(default_factory=dict)

    @property
    def problems(self) -> list[Problem]:
        return [item for item in self.items if isinstance(item, Problem)]


def load_vault(vault_root: Path) -> Vault:
    """Read a vault from disk. Changes nothing in it."""
    return read_vault(vault_root, SyncState(vault_root), MaterializeState(vault_root))


def read_vault(
    vault_root: Path, state: SyncState, materialized: MaterializeState
) -> Vault:
    """The same, for a caller that has the saved state at hand already."""
    return _Loader(vault_root, state, materialized).load()


class _Loader:
    def __init__(
        self, vault_root: Path, state: SyncState, materialized: MaterializeState
    ) -> None:
        self._root = vault_root
        self._index = StorageIndex(vault_root)
        self._paths = self._index.paths()
        self._owners = {path: item_id for item_id, path in self._paths.items()}
        self._problem_ids = state.problem_ids()
        self._items: dict[str, KnowledgeItem] = {
            item.id: _with_time_zones(item)
            for item in [*state.known_items(), *materialized.known_items()]
        }
        self._homes: dict[str, Note] = {}
        self._revision_notes: dict[str, Note] = {}
        self._second_notes: list[tuple[str, Note, Content]] = []
        self._warnings: list[str] = []
        self._by_name: dict[tuple[str, str], str] = {}
        for item in self._items.values():
            self._remember_names(item)

    def load(self) -> Vault:
        folders = knowledge_folders()
        notes, unreadable = read_notes(self._root, folders)
        self._warnings += unreadable
        for note in self._find_homes(notes):
            self._place(note, folders[note.relative_path.split("/")[0]])

        names = {slug for _, slug in self._by_name}
        names.update(note_slug(note.path.stem) for note in notes)
        for item_id, note in self._homes.items():
            self._items[item_id], problems = lay_over(
                self._items[item_id], note, names=names
            )
            self._warn(note, problems)
        for item_id, note, content in self._second_notes:
            self._items[item_id] = add(
                self._items[item_id], content.values, content.links, names=names
            )
            self._warn(note, [*note.problems, *content.problems])
        self._add_revision_notes()
        items = [self._without_provenance(item) for item in self._items.values()]
        return Vault(
            items=_with_links_from_prose(items),
            notes=self._homes,
            warnings=self._warnings,
            revision_notes=self._revision_notes,
        )

    def _warn(self, note: Note, problems: list[str]) -> None:
        self._warnings += [f"{note.relative_path}: {problem}" for problem in problems]

    # -- which note is about which item ------------------------------------------

    def _find_homes(self, notes: list[Note]) -> list[Note]:
        """Give every note that carries a known id to its item, and return
        the rest. Of two notes with the same id one is a copy: the original
        is the one that is where the handbook put it."""
        rest: list[Note] = []
        for note in notes:
            item_id = _claimed_id(note)
            if item_id not in self._items:
                item_id = self._owners.get(note.relative_path, "")
            if item_id not in self._items:
                rest.append(note)
            elif item_id not in self._homes:
                self._homes[item_id] = note
            elif self._paths.get(item_id) == note.relative_path:
                rest.append(self._homes[item_id])
                self._homes[item_id] = note
            else:
                rest.append(note)
        return rest

    def _place(self, note: Note, kind: type[KnowledgeItem]) -> None:
        """Find the item a note without a known id is about, or make one."""
        content = read_content(note.body, kind)
        item_id = self._same_thing(note, kind, content.title)
        if item_id is None:
            item = self._written_by_hand(note, kind, content.title)
            self._items[item.id] = item
            self._homes[item.id] = note
            if kind is not Problem:  # two problems may well share a name
                self._remember_names(item)
        elif item_id not in self._homes:
            self._homes[item_id] = note
        else:
            self._second_notes.append((item_id, note, content))

    def _same_thing(
        self, note: Note, kind: type[KnowledgeItem], heading: str
    ) -> str | None:
        if kind is Problem:
            known = self._problem_ids.get(problem_key_of(note) or "")
            if known is not None:
                return known
            if any(note.properties.get(name) for name in ("url", *_UNSAID)):
                return None  # it says which problem it is, and it's none of these
        return self._by_name.get((kind.KIND, note_slug(_name_of(note, heading))))

    def _written_by_hand(
        self, note: Note, kind: type[KnowledgeItem], heading: str
    ) -> KnowledgeItem:
        """An item for a note the handbook didn't write, with nothing in it
        yet but its name."""
        item_id = self._id_for(note, kind, _name_of(note, heading))
        record = self._index.get_by_id(item_id)
        created = as_moment(note.properties.get("created"))
        if created is None:
            created = as_moment(record.created_at) if record else written_at(note)
        unsaid = (_UNSAID | _NOT_ASSUMED).items()
        return kind(
            id=item_id,
            title=note.path.stem,
            created_at=created,
            updated_at=created,
            **{name: value for name, value in unsaid if name in kind.model_fields},
        )

    def _id_for(self, note: Note, kind: type[KnowledgeItem], name: str) -> str:
        """The id the note carries or was last known by, or else one derived
        from its name -- the same one every time."""
        candidates = [_claimed_id(note), self._owners.get(note.relative_path, "")]
        for seed in (note_slug(name), note.relative_path):
            candidates.append(str(uuid5(_ID_NAMESPACE, f"{kind.KIND}:{seed}")))
        return next(c for c in candidates if c and c not in self._items)

    def _remember_names(self, item: KnowledgeItem) -> None:
        for name in (item.title, *item.aliases):
            self._by_name.setdefault((item.kind, note_slug(name)), item.id)

    # -- revision notes ------------------------------------------------------------

    def _add_revision_notes(self) -> None:
        notes, unreadable = read_notes(self._root, [REVISION_NOTES_FOLDER])
        self._warnings += unreadable
        by_link = {
            item.url: item.id
            for item in self._items.values()
            if isinstance(item, Problem) and item.url
        }
        for note in notes:
            content = read_revision_note(note.body)
            link = _LINK_LINE.search(note.body)
            item_id = by_link.get(link["url"]) if link else None
            for name in (content.title, note.path.stem):
                item_id = item_id or self._named(name)
            if item_id is None:
                nowhere = "there's no problem by that name, so it isn't in the notebook"
                self._warn(note, [nowhere])
                continue
            self._revision_notes.setdefault(item_id, note)
            values = content.values
            if not isinstance(self._items[item_id], Problem):
                text = "\n\n".join(value for value in values.values() if value)
                values = {"extra_notes": text}
            self._items[item_id] = add(self._items[item_id], values)
            self._warn(note, content.problems)

    def _named(self, name: str) -> str | None:
        slug = note_slug(name)
        kinds = [Problem.KIND, *(k.KIND for k in knowledge_folders().values())]
        found = (self._by_name.get((kind, slug)) for kind in kinds)
        return next((item_id for item_id in found if item_id is not None), None)

    @staticmethod
    def _without_provenance(item: KnowledgeItem) -> KnowledgeItem:
        notes = without_provenance(item.notes)
        return item if notes == item.notes else item.model_copy(update={"notes": notes})


def _with_time_zones(item: KnowledgeItem) -> KnowledgeItem:
    """``item`` with dates that can be compared to any other. The first
    versions saved them without a time zone."""
    dates = {name: getattr(item, name) for name in ("created_at", "updated_at")}
    if all(date.tzinfo is not None for date in dates.values()):
        return item
    return item.model_copy(update={n: as_moment(date) for n, date in dates.items()})


def _with_links_from_prose(items: Sequence[KnowledgeItem]) -> list[KnowledgeItem]:
    """Every ``[[link]]`` in something somebody wrote, as a relation: it
    says these two belong together just as much as a list entry does."""
    by_name: dict[str, str] = {}
    for item in items:
        for name in (item.title, *item.aliases):
            by_name.setdefault(note_slug(name), item.id)

    linked: list[KnowledgeItem] = []
    for item in items:
        known = {item.id} | {
            by_name.get(note_slug(relation.target), relation.target)
            for name in type(item).model_fields
            for relation in _relations_in(getattr(item, name))
        }
        found = dict.fromkeys(
            by_name.get(note_slug(name))
            for text in prose_in(item).values()
            for name in names_linked_in(text)
        )
        related = [
            Relation(target=item_id, type=RelationType.RELATED)
            for item_id in found
            if item_id is not None and item_id not in known
        ]
        if related:
            update = {"related_items": [*item.related_items, *related]}
            item = item.model_copy(update=update)
        linked.append(item)
    return linked


def _relations_in(value: object) -> list[Relation]:
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, Relation)]


def _claimed_id(note: Note) -> str:
    claimed = note.properties.get("id")
    return claimed.strip() if isinstance(claimed, str) else ""


def _name_of(note: Note, heading: str) -> str:
    title = note.properties.get("title")
    return str(title) if title else heading or note.path.stem
