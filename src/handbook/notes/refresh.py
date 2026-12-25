"""Bring a note's generated parts up to date without touching typed text.

Most of a note is generated (its properties, the Quick Facts, a
contest's list of problems) and some of it is typed by hand, and both
live in the same file. When the facts behind a note change, rewriting
the file from the template would erase the second kind. So nothing here
ever rewrites a file from a template. It compares three texts instead:

* ``current``  -- the file as it is now, typed text and all;
* ``previous`` -- what the generator last wrote into it;
* ``fresh``    -- what the generator would write now.

What changed from ``previous`` to ``fresh`` is applied to ``current``,
under one rule: **a line is only replaced or removed if it is still
exactly what was generated.** Any other line was typed (or edited) by a
person and stays, whatever the generator would rather have there.

:func:`refresh_note` checks its own work: if a single typed line were
missing from the result, it raises instead of returning it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from difflib import SequenceMatcher
from typing import Any

from handbook.exceptions import NoteError
from handbook.notes.note import (
    literal_reading,
    parse_property,
    property_chunks,
    split_frontmatter,
)

_CALLOUT = re.compile(r"^>\s*\[!(?P<type>[\w-]+)\][+-]?\s*(?P<title>.*)$")

_FACT_PROPERTIES = frozenset({"created", "updated", "solved"})
"""Properties that restate the submission history or the time of
writing. A different value here is an older or newer fact, never
something typed that is worth keeping."""

_FACT_LINES = tuple(
    re.compile(pattern)
    for pattern in (
        r"^> \*\*Result:\*\* (?:✅ Solved|❌ Unsolved)  ·  \*\*Attempts:\*\* \d+"
        r"  ·  \*\*Time spent:\*\* (?:—|\d+h(?: \d+m)?|\d+m)$",
        r"^> \*\*Created:\*\* \w{3} \d{2}, \d{4}"
        r"  ·  \*\*Updated:\*\* \w{3} \d{2}, \d{4}$",
    )
)
"""The same, for lines in the body. Anchored at both ends on purpose: a
fact line with a remark added to it no longer matches, so the remark
counts as typed."""


def refresh_note(current: str, *, previous: str, fresh: str) -> str:
    """``current`` with everything that changed between ``previous`` and
    ``fresh`` applied, and every typed line left as it is.

    Raises:
        NoteError: if a typed line would have been lost, or the note is
            half-edited (its properties are never closed). The caller
            should leave the file alone and say so.
    """
    if previous == fresh and current == fresh:
        return current

    typed_top, body, unclosed = split_frontmatter(current)
    if unclosed:
        raise NoteError(f"can't be updated yet: {unclosed[0]}")
    old_top, old_body, _ = split_frontmatter(previous)
    new_top, new_body, _ = split_frontmatter(fresh)

    new_lines = _refresh_body(
        body.split("\n"), old_body.split("\n"), new_body.split("\n")
    )
    lost = _typed_body_lines(body, old_body) - Counter(
        line.rstrip() for line in new_lines
    )
    if lost:
        raise NoteError(
            "can't be updated without touching text typed into it, "
            "so it was left as it is"
        )

    if not current.startswith("---"):  # no properties, or deleted by hand
        return "\n".join(new_lines)
    top = _refresh_properties(typed_top, old_top, new_top)
    return "\n".join(["---", top, "---", *new_lines])


def typed_lines(current: str, generated: str) -> list[str]:
    """Every line of ``current`` that isn't in ``generated``: what a
    person typed or changed. Empty means the note holds nothing of theirs.

    Deliberately strict, because the answer decides whether a leftover
    note may be removed: an extra property, a comment, or a remark added
    to the end of a generated line all count.
    """
    top, body, _ = split_frontmatter(current)
    generated_top, generated_body, _ = split_frontmatter(generated)
    known = _chunks_by_name(generated_top)

    typed: list[str] = []
    for name, chunk in property_chunks(top):
        if name in _FACT_PROPERTIES or not chunk.strip():
            continue
        if (
            name is None
            or not _is_generated(chunk, known.get(name))
            or _trailing_comment(chunk, chunk)
        ):
            typed.append(chunk)
    typed.extend(_typed_body_lines(body, generated_body).elements())
    return typed


# -- properties ----------------------------------------------------------------


def _refresh_properties(current: str, previous: str, fresh: str) -> str:
    old, new = _chunks_by_name(previous), _chunks_by_name(fresh)
    refreshed: list[str] = []
    seen: set[str] = set()
    for name, chunk in property_chunks(current):
        if (
            name in new
            and name not in seen
            and _is_generated(chunk, old.get(name))
            and not _same_property(chunk, new[name])
        ):
            chunk = new[name] + _trailing_comment(chunk, new[name])
        if name is not None:
            seen.add(name)
        refreshed.append(chunk)
    # Only a property the previous version didn't have at all is added.
    # One that's missing although it was generated was deleted by hand.
    refreshed += [new[name] for name in new if name not in old and name not in seen]
    return "\n".join(refreshed)


def _chunks_by_name(frontmatter: str) -> dict[str, str]:
    return {name: chunk for name, chunk in property_chunks(frontmatter) if name}


def _is_generated(chunk: str, generated: str | None) -> bool:
    """Is ``chunk`` still the property the generator wrote?

    Compared by meaning, not by spelling: Obsidian's own property editor
    rewrites ``title: "X"`` as ``title: X``, which nobody would call an
    edit. Neither is text that an earlier version failed to escape. A list
    with a comment inside it is the exception -- replacing it would lose
    the comment, so it counts as typed.
    """
    if generated is None:
        return False
    if chunk.rstrip() == generated.rstrip():
        return True
    if "\n" in chunk and "#" in chunk:
        return False
    return _same_property(chunk, generated) or _same_literally(chunk, generated)


def _same_property(chunk: str, other: str) -> bool:
    if chunk.rstrip() == other.rstrip():
        return True
    try:
        return _comparable(parse_property(chunk)) == _comparable(parse_property(other))
    except NoteError:
        return False


def _same_literally(chunk: str, generated: str) -> bool:
    literal = literal_reading(chunk)
    if literal is None:
        return False
    try:
        return _comparable(literal) == _comparable(parse_property(generated))
    except NoteError:
        return False


def _comparable(value: Any) -> Any:
    """``value`` with the differences that carry no meaning removed:
    ``null``, ``""`` and ``[]`` all say "nothing here", and ``1520`` and
    ``"1520"`` are the same contest."""
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, list):
        return [_comparable(entry) for entry in value]
    if isinstance(value, bool | dict):
        return value
    return str(value)


def _trailing_comment(chunk: str, replacement: str) -> str:
    """The ``  # remark`` at the end of a one-line property, if there is
    one, so that replacing the value doesn't throw the remark away."""
    if "\n" in chunk or "\n" in replacement:
        return ""
    for remark in re.finditer(r"\s+#", chunk):
        value = chunk[: remark.start()]
        if _same_property(value, chunk) or (
            not _is_valid(chunk) and literal_reading(value) == literal_reading(chunk)
        ):
            return chunk[remark.start() :]
    return ""


def _is_valid(chunk: str) -> bool:
    try:
        parse_property(chunk)
    except NoteError:
        return False
    return True


# -- body ----------------------------------------------------------------------


def _refresh_body(
    current: list[str], previous: list[str], fresh: list[str]
) -> list[str]:
    """Refresh one callout at a time, matched by its heading, so that an
    edit in one part of a note can't confuse the update of another."""
    old = {key: previous[start:end] for key, start, end in _blocks(previous)}
    new = {key: fresh[start:end] for key, start, end in _blocks(fresh)}
    result = list(current)
    for key, start, end in reversed(list(_blocks(current))):
        if key in old and key in new and old[key] != new[key]:
            result[start:end] = _refresh_block(
                current[start:end], old[key], new[key], is_title=key == "title"
            )
    return result


def _blocks(lines: list[str]) -> Iterator[tuple[str, int, int]]:
    """``(key, start, end)`` for the note's title and every callout, first
    occurrence only. Everything else is never generated twice and so never
    needs updating."""
    seen: set[str] = set()
    index = 0
    while index < len(lines):
        start, line = index, lines[index]
        index += 1
        key = None
        if line.startswith("# "):
            key = "title"
        elif line.startswith(">"):
            while index < len(lines) and lines[index].startswith(">"):
                index += 1
            header = _CALLOUT.match(line)
            key = f"callout {header['title'].strip()}" if header else None
        if key is not None and key not in seen:
            seen.add(key)
            yield key, start, index


def _refresh_block(
    current: list[str], old: list[str], new: list[str], *, is_title: bool
) -> list[str]:
    if [line.rstrip() for line in current] == [line.rstrip() for line in old]:
        return new
    if is_title:
        return current  # a retyped title replaces the generated one outright
    return _patch(current, old, new)


def _patch(current: list[str], old: list[str], new: list[str]) -> list[str]:
    """Carry the change from ``old`` to ``new`` over to an edited block.

    Generated lines that are still intact are replaced or removed; new
    generated lines go where they would have gone. A line that was
    changed by hand isn't "intact" any more, so it stays *and* the new
    line appears next to it -- a note can end up saying a little too much
    this way, but never too little.
    """
    place = _positions(old, current)
    generated = set(place.values())
    typed = {
        line.rstrip()
        for index, line in enumerate(current)
        if index not in generated and line.strip("> ")
    }
    changes = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()

    result = list(current)
    for tag, i1, i2, j1, j2 in reversed(changes):
        if tag == "equal":
            continue
        intact = [place[i] for i in range(i1, i2) if i in place]
        at = intact[0] if intact else _gap(place, i1, i2, len(old))
        if at is None:
            continue
        for index in reversed(intact):
            del result[index]
        result[at:at] = [line for line in new[j1:j2] if line.rstrip() not in typed]
    return result


def _positions(old: list[str], current: list[str]) -> dict[int, int]:
    """Where each line of ``old`` still stands in ``current``."""
    matcher = SequenceMatcher(
        None,
        [line.rstrip() for line in old],
        [line.rstrip() for line in current],
        autojunk=False,
    )
    return {
        match.a + offset: match.b + offset
        for match in matcher.get_matching_blocks()
        for offset in range(match.size)
    }


def _gap(place: dict[int, int], i1: int, i2: int, old_length: int) -> int | None:
    """Where lines ``i1..i2`` of the old block would be, judged by the
    nearest generated line before them that is still there, or else the
    nearest one after."""
    for index in range(i1 - 1, -1, -1):
        if index in place:
            return place[index] + 1
    for index in range(i2, old_length):
        if index in place:
            return place[index]
    return None


def _typed_body_lines(body: str, generated: str) -> Counter[str]:
    known = Counter(_without_facts(generated))
    return Counter(_without_facts(body)) - known


def _without_facts(body: str) -> Iterator[str]:
    for line in body.split("\n"):
        stripped = line.rstrip()
        if stripped.strip("> ") and not any(p.match(stripped) for p in _FACT_LINES):
            yield stripped
