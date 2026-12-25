"""Links between notes, as Obsidian writes them.

Usually that's ``[[Binary Search]]``, or ``[[Problems/two-sum|Two Sum]]``
to show other words than the note's name. With "Use [[Wikilinks]]" turned
off it's ``[Two Sum](Problems/two-sum.md)``.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

WIKILINK = re.compile(r"\[\[(?P<target>[^\[\]|]+)(?:\|(?P<text>[^\[\]]+))?\]\]")
_ANY_LINK = re.compile(rf"{WIKILINK.pattern}|\]\((?P<file>[^()\s]+)\)")


def wikilink(path: str, text: str) -> str:
    """A link to the note at ``path`` (without ``.md``) that reads ``text``."""
    readable = text.translate(str.maketrans({"[": "(", "]": ")", "|": "/"}))
    return f"[[{path}|{readable}]]"


def linked_name(target: str) -> str:
    """The name of the note a link's target means: ``Fenwick Tree`` for
    ``Algorithms/Fenwick Tree#Pitfalls``."""
    path = re.split(r"[#^]", target)[0]
    return path.split("/")[-1].removesuffix(".md").strip()


def linked_note(address: str) -> str | None:
    """The same for the address of a ``[text](address)`` link: ``None``
    unless it's a note of this vault."""
    path = unquote(address).split("#")[0]
    return linked_name(path) if path.endswith(".md") and "://" not in path else None


def names_linked_in(text: str) -> list[str]:
    """The name of every note ``text`` links to, in order."""
    names = (
        linked_name(link["target"]) if link["target"] else linked_note(link["file"])
        for link in _ANY_LINK.finditer(text)
    )
    return [name for name in names if name]


def without_wikilinks(text: str) -> str:
    """``text`` with every link replaced by the words it shows."""
    return WIKILINK.sub(
        lambda link: link["text"] or linked_name(link["target"]), text
    )
