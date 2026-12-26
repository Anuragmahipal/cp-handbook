"""An item with everything its note says laid on top.

The saved state knows what the handbook put into a note; the note knows
what its owner made of it. Where the two differ, the note wins::

    item, problems = lay_over(saved_item, note)

The one exception is what follows from the submission history: solved,
attempts, dates. Those are facts, and :class:`~handbook.models.Problem`
works them out from the submissions again, whatever a note claims.

Nothing here is ever saved. The saved item has to stay what the note was
generated from (see :mod:`handbook.notes.refresh`), so this happens
afresh each time the vault is read.
"""

from __future__ import annotations

import re
from collections.abc import Container, Iterable, Mapping
from datetime import UTC, date, datetime, time
from types import NoneType
from typing import Any, get_args, get_origin

from pydantic import ValidationError

from handbook.models import KnowledgeItem, Relation
from handbook.notes.content import read_content
from handbook.notes.note import Note
from handbook.utils.slug import note_slug
from handbook.utils.wikilinks import WIKILINK, linked_name, linked_note

_NOT_FOR_TYPING = frozenset({"id", "created_at", "updated_at", "submissions"})
"""Fields a property can't change."""

_LONGEST_NAME = 80
"""A bullet point longer than this, once the remark behind it is cut off,
is a sentence rather than the name of something to link to. Unless there is
a note by that name. Its slug counts too, because it's about as long as the
words are to say in a script where a letter is a syllable."""

_BOLD = re.compile(r"\*\*(?P<name>[^*]+)\*\*")
_MARKDOWN_LINK = re.compile(r"\[(?P<name>[^\[\]]+)\]\((?P<address>[^()\s]*)\)")
_REMARK = re.compile(r"\s+(?:—|–|--|-)\s+|:\s+")
_SEPARATOR = re.compile(r"^\s*(?:—|–|--?|:)?\s*")


def lay_over(
    item: KnowledgeItem, note: Note, *, names: Container[str] = frozenset()
) -> tuple[KnowledgeItem, list[str]]:
    """``(item as its note has it, what couldn't be used)``.

    Args:
        item: The item as it was saved -- or, for a note somebody created
            by hand, one with nothing but a title.
        note: Its note.
        names: The slugs of every name in the vault. A bullet point that
            is one of them is never taken for a name with a remark.
    """
    content = read_content(note.body, type(item))
    said, links = _said_in_properties(note, type(item))
    for name, value in content.values.items():
        if value or name not in said:
            said[name] = value
    for name, entries in content.links.items():
        links[name] = [*entries, *links.get(name, [])]

    for name, entries in links.items():
        said[name], sentences = _relations(name, entries, getattr(item, name), names)
        said["extra_notes"] = _joined(said["extra_notes"], sentences)

    said["title"] = _title(item, said.get("title"), content.title)
    said["aliases"] = [
        *said.get("aliases", item.aliases),
        *_other_names(said["title"], item, note),
    ]
    laid_over, problems = _validated(item, said)
    return laid_over, [*note.problems, *content.problems, *problems]


def add(
    item: KnowledgeItem,
    values: Mapping[str, Any],
    links: Mapping[str, list[str]] | None = None,
    *,
    names: Container[str] = frozenset(),
) -> KnowledgeItem:
    """``item`` plus what a second note about the same thing says.

    It fills in what the first one leaves blank. Where both have something
    to say, the second one's text joins the extra notes.
    """
    update: dict[str, Any] = {}
    left_over: list[str] = []
    for name, value in values.items():
        mine = getattr(item, name)
        if isinstance(value, list):
            update[name] = [*mine, *(entry for entry in value if entry not in mine)]
        elif value and not mine:
            update[name] = value
        elif value and value not in mine:
            left_over.append(value)
    for name, entries in (links or {}).items():
        mine = getattr(item, name)
        relations, sentences = _relations(name, entries, mine, names)
        known = {note_slug(relation.target) for relation in mine}
        update[name] = [*mine, *(r for r in relations if _slug(r) not in known)]
        left_over.append(sentences)
    update["extra_notes"] = _joined(
        update.get("extra_notes", item.extra_notes), *left_over
    )
    return _validated(item, update)[0]


# -- properties -------------------------------------------------------------------


def _said_in_properties(
    note: Note, kind: type[KnowledgeItem]
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """``(values, links)`` from the note's properties, by field name."""
    values: dict[str, Any] = {}
    links: dict[str, list[str]] = {}
    for typed_name, value in note.properties.items():
        name = re.sub(r"[\s-]+", "_", typed_name.strip().lower())
        field = kind.model_fields.get(name)
        if field is None or name in _NOT_FOR_TYPING:
            continue
        if get_origin(field.annotation) is list:
            entries = _entries(value)
            if field.annotation == list[Relation]:
                links[name] = entries
            elif name == "tags":
                values[name] = [entry.removeprefix("#") for entry in entries]
            else:
                values[name] = entries
            continue
        options = get_args(field.annotation) or (field.annotation,)
        if value is None or value == "":
            if NoneType in options:
                values[name] = None
            elif str in options:
                values[name] = ""
        elif str in options:
            typed = value if isinstance(value, str) else note.typed_property(typed_name)
            values[name] = typed.strip()
        elif datetime in options:
            values[name] = as_moment(value) or value
        else:
            values[name] = value
    return values, links


def _entries(value: Any) -> list[str]:
    """A list property's entries. Obsidian also takes ``tags: dp, greedy``."""
    if value is None:
        return []
    entries = value if isinstance(value, list) else str(value).split(",")
    return [str(entry).strip() for entry in entries if entry is not None]


def as_moment(value: Any) -> datetime | None:
    """A date or time as typed, in UTC unless it says otherwise."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time())
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def written_at(note: Note) -> datetime:
    """When a note was started, going by its ``created`` property, or else
    by its file."""
    changed = datetime.fromtimestamp(note.path.stat().st_mtime, tz=UTC)
    return as_moment(note.properties.get("created")) or changed


# -- links to other items -----------------------------------------------------------


def _relations(
    field: str, entries: Iterable[str], saved: Iterable[Relation], names: Container[str]
) -> tuple[list[Relation | dict[str, str]], str]:
    """``(relations, sentences)``: what each bullet point links to, and
    those that are too long to be a link, as text."""
    relations: dict[str, Relation | dict[str, str]] = {}
    sentences: list[str] = []
    for entry in entries:
        relation = _relation(entry, saved, names)
        if relation is None:
            sentences.append(f"- {entry}")
        else:
            relations.setdefault(_slug(relation), relation)
    if sentences:
        sentences.insert(0, f"**{field.replace('_', ' ').capitalize()}**")
    return list(relations.values()), "\n".join(sentences)


def _relation(
    entry: str, saved: Iterable[Relation], names: Container[str]
) -> Relation | dict[str, str] | None:
    text, *more = entry.split("\n")
    for relation in saved:
        shown = relation.label or f"**{relation.target}**"
        if text == shown or text.startswith(f"{shown} "):
            note = _remark(text.removeprefix(shown), *more)
            return relation.model_copy(update={"note": note})

    linked = WIKILINK.match(text)
    marked = _MARKDOWN_LINK.match(text) or _BOLD.match(text)
    if linked is not None:
        name, rest = linked_name(linked["target"]), text[linked.end() :]
        if note_slug(name) not in names:
            name = linked["text"] or name  # no such note yet, so by its nicer name
    elif marked is not None:
        address = marked.groupdict().get("address", "")
        name = linked_note(address) or marked["name"].rstrip(":")
        rest = text[marked.end() :]
        if "://" in address:
            rest = f"{address} {_SEPARATOR.sub('', rest)}"
    elif note_slug(text) in names:
        name, rest = text, ""
    else:
        name, *remark = _REMARK.split(text, maxsplit=1)
        rest = remark[0] if remark else ""
    name = name.strip(" *_`~").rstrip(".,;")
    slug = note_slug(name)
    if not slug or (slug not in names and max(len(name), len(slug)) > _LONGEST_NAME):
        return None
    return {"target": name, "note": _remark(rest, *more)}


def _slug(relation: Relation | dict[str, str]) -> str:
    if isinstance(relation, Relation):
        return note_slug(relation.target)
    return note_slug(relation["target"])


def _remark(text: str, *more: str) -> str:
    lines = [_SEPARATOR.sub("", text), *more]
    return " ".join(line.strip() for line in lines if line.strip())


# -- putting it together --------------------------------------------------------------


def _title(item: KnowledgeItem, typed: str | None, heading: str) -> str:
    """The title somebody gave it, as a property or by changing the heading
    -- whichever isn't the one it already had."""
    for candidate in (typed, heading):
        if candidate and candidate != item.title:
            return candidate
    return item.title


def _other_names(title: str, item: KnowledgeItem, note: Note) -> list[str]:
    """What else this item is called: the title it used to have, which other
    notes may still use, and the name its file was given in Obsidian,
    which is what ``[[links]]`` go by."""
    known = {note_slug(title)}
    names: list[str] = []
    for name in (item.title, note.path.stem):
        if note_slug(name) not in known:
            known.add(note_slug(name))
            names.append(name)
    return names


def _validated(
    item: KnowledgeItem, said: Mapping[str, Any]
) -> tuple[KnowledgeItem, list[str]]:
    """``item`` with ``said`` in place. A value its field can't hold is left
    out and reported, and everything else still counts."""
    kind = type(item)
    saved = {name: getattr(item, name) for name in kind.model_fields}
    said = dict(said)
    problems: list[str] = []
    while True:
        try:
            return kind.model_validate(saved | said), problems
        except ValidationError as error:
            unusable = {str(e["loc"][0]): e["msg"] for e in error.errors() if e["loc"]}
            if not unusable or not unusable.keys() <= said.keys():
                raise
            for name, reason in unusable.items():
                problems.append(f"`{name}: {said.pop(name)}` was ignored: {reason}")


def _joined(*parts: str) -> str:
    return "\n\n".join(part for part in parts if part)
