"""Write into a section of a note that's still blank -- and only there.

::

    vault = load_vault(vault_root)
    blank_sections(vault, item)      # {"Intuition": <Note>, "Notes": <Note>}
    fill_section(vault_root, vault, item, "Intuition", "Halve the range.")

This is for a program that takes something down for the person whose notes
these are, like the MCP server. A section is blank while it says nothing
but the handbook's own prompt ("Explain the core idea in your own words.").
One that says anything else is out of reach: there's no way here to change
it, add to it or clear it, and no option for that.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from handbook.exceptions import NoteError
from handbook.handbook import Handbook
from handbook.materialize.engine import without_provenance
from handbook.models import KnowledgeItem, Problem
from handbook.notes import Note
from handbook.notes.content import (
    NOTE_SECTIONS,
    REVISION_NOTE_SECTIONS,
    Content,
    Section,
    has_markers,
    put_between_markers,
    read_content,
    read_revision_note,
)
from handbook.sync.vault import Vault


@dataclass(frozen=True, slots=True)
class _Place:
    """One section of one note, and how to read that note."""

    section: Section
    note: Note
    read: Callable[[str], Content]


def blank_sections(vault: Vault, item: KnowledgeItem) -> dict[str, Note]:
    """The sections about ``item`` nobody has written in yet: from the title
    of each to the note it's in, which for a problem may also be its
    revision note."""
    return {
        place.section.title: place.note
        for place in _places(vault, item)
        if not getattr(item, place.section.text)
    }


def fill_section(
    vault_root: Path, vault: Vault, item: KnowledgeItem, title: str, text: str
) -> Note:
    """Write ``text`` into the section called ``title``, if it's blank.
    Returns the note it's in, as it is then.

    Raises:
        NoteError: if it isn't blank, or there's no such section, or it
            can't hold this text. The note is as it was.
    """
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise NoteError("can't be filled with nothing")
    wanted = title.strip().lower()
    for place in _places(vault, item):
        if place.section.title.lower() == wanted:
            if getattr(item, place.section.text):
                raise _already_written(place)
            fill = partial(_filled, place=place, text=text)
            return Handbook(vault_root).edit(place.note.path, fill)
    raise NoteError(f"has no section called {title.strip()!r} to write in")


def _places(vault: Vault, item: KnowledgeItem) -> Iterator[_Place]:
    """Every section about ``item`` that's there to be written in."""
    kind = type(item)
    note = vault.notes.get(item.id)
    if note is not None:
        read = partial(read_content, kind=kind)
        yield from (_Place(s, note, read) for s in _writable(note, NOTE_SECTIONS[kind]))
    note = vault.revision_notes.get(item.id)
    if note is not None and isinstance(item, Problem):
        sections = _writable(note, REVISION_NOTE_SECTIONS)
        yield from (_Place(s, note, read_revision_note) for s in sections)


def _writable(note: Note, sections: tuple[Section, ...]) -> Iterator[Section]:
    return (s for s in sections if s.marker and has_markers(note.body, s.marker))


def _filled(note: Note, *, place: _Place, text: str) -> str:
    """``note`` with ``text`` in place. It's read back before anybody gets
    to see it: it has to say just that, and everything else as before."""
    section = place.section
    before = place.read(note.body)
    if without_provenance(before.values.get(section.text, "")):
        raise _already_written(place)  # just now, since the vault was loaded
    body = put_between_markers(note.body, section.marker, text)
    after = place.read(body)
    if after.values != before.values | {section.text: text} or (
        after.links != before.links
    ):
        raise NoteError(f"can't hold this text under {section.title!r} as it is")
    return note.text.removesuffix(note.body) + body


def _already_written(place: _Place) -> NoteError:
    title = place.section.title
    return NoteError(f"already says something under {title!r}, and that stays")
