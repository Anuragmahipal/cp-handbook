"""What a person wrote in a note, as values for the item's fields.

The templates lay every note out in sections, callouts like ``🧭
Intuition``, and each section shows one or two fields of the item. This
module goes the other way::

    content = read_content(note.body, Algorithm)
    content.values    # {"intuition": "Halve the range.", "pitfalls": [...]}
    content.links     # {"prerequisites": ["[[Sorting]] — needed first"]}

Three rules hold throughout:

* A section that isn't there says nothing, so its field is missing from
  the result. A section somebody emptied says "nothing here", so its
  field is present and blank.
* The template's own words ("Explain the core idea in your own words.")
  never count as something a person wrote.
* Nothing typed is dropped. Whatever belongs to no field -- a heading of
  one's own, a callout the template doesn't have, a line added under
  Quick Facts -- comes back as ``extra_notes``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from handbook.models import (
    Algorithm,
    Contest,
    KnowledgeItem,
    Mistake,
    Pattern,
    Problem,
    Relation,
    Topic,
)
from handbook.notes.note import split_frontmatter
from handbook.renderers.markdown_renderer import MarkdownRenderer
from handbook.template_engine import render

# -- how the templates are laid out ---------------------------------------------


@dataclass(frozen=True, slots=True)
class Section:
    """One section of a template, and the fields it shows. A section with
    no fields is purely generated."""

    title: str
    """Its heading, without the emoji."""

    text: str = ""
    """The field holding the prose written in it."""
    marker: str = ""
    """The name in the ``<!-- ai:...:start -->`` comment around that prose."""

    bullets: str = ""
    """The field its bullet points go to."""
    lists: Mapping[str, str] = field(default_factory=dict)
    """The same for a section with several lists: from the bold label
    above each one to its field."""

    facts: Mapping[str, str] = field(default_factory=dict)
    """Single values in it that no property holds, by their bold label."""


_FACTS = Section("Quick Facts")
_QUERIES = Section("Live Cross-References (Dataview)")
_FOOTER = Section("Metadata")
_NOTES = Section("Notes", text="notes", marker="notes")

NOTE_SECTIONS: dict[type[KnowledgeItem], tuple[Section, ...]] = {
    Algorithm: (
        Section(
            "Quick Facts",
            facts={"Time": "time_complexity", "Space": "space_complexity"},
        ),
        Section("Intuition", text="intuition", marker="intuition"),
        Section("Implementation", text="implementation", marker="implementation"),
        Section("Pitfalls", bullets="pitfalls"),
        Section(
            "Relationships",
            lists={"Prerequisites": "prerequisites", "Appears in": "related_problems"},
        ),
        _NOTES,
        _QUERIES,
        _FOOTER,
    ),
    Problem: (
        _FACTS,
        Section("Approach", text="notes", marker="approach"),
        Section(
            "Algorithms & Patterns Used",
            lists={"Algorithms": "algorithms", "Patterns": "patterns"},
        ),
        Section("Mistakes Made Here", bullets="mistakes"),
        _QUERIES,
        _FOOTER,
    ),
    Pattern: (
        _FACTS,
        Section(
            "Recognition",
            text="description",
            marker="description",
            lists={"Cues that this pattern applies": "recognition_cues"},
        ),
        Section(
            "Related Algorithms & Example Problems",
            lists={
                "Related algorithms": "related_algorithms",
                "Example problems": "example_problems",
            },
        ),
        _NOTES,
        _QUERIES,
        _FOOTER,
    ),
    Mistake: (
        _FACTS,
        Section("What Happened", text="cause", marker="cause"),
        Section("Prevention", text="prevention", marker="prevention"),
        Section(
            "Where It Happened",
            lists={"Problems": "related_problems", "Algorithms": "related_algorithms"},
        ),
        _NOTES,
        _QUERIES,
        _FOOTER,
    ),
    Contest: (
        _FACTS,
        Section("Reflection", text="notes", marker="reflection"),
        Section("Takeaways", bullets="takeaways"),
        Section("Problems", bullets="problems"),
        _QUERIES,
        _FOOTER,
    ),
    Topic: (
        Section("", text="description"),
        Section("Algorithms", bullets="algorithms"),
        Section("Patterns", bullets="patterns"),
        Section("Key Problems", bullets="key_problems"),
    ),
}

REVISION_NOTE_SECTIONS = (
    Section("Problem"),
    Section("Recognition"),
    Section("Mistake"),
    *(
        Section(title, text=name, marker=name)
        for title, name in (
            ("Core Idea", "core_idea"),
            ("Complexity", "complexity"),
            ("Key Observation", "key_observation"),
            ("Implementation Trick", "implementation_trick"),
        )
    ),
)

_REVISION_NOTE_FACTS = (
    "Tags: ",
    "Rating ",
    "Solved on the first attempt.",
    "_Generated ",
)
"""How the lines start that a revision note is generated with, apart from
the bold ones. (The number of failed attempts starts with the number.)"""

_BLANK_TITLE = "Untitled"
_BLANK = dict(title=_BLANK_TITLE, id="", url="-")

_ISLAND = re.compile(
    r"<!--\s*ai:(?P<name>\w+):start\s*-->(?P<text>.*?)<!--\s*ai:(?P=name):end\s*-->",
    re.DOTALL,
)
_STRAY_MARKER = re.compile(r"<!--\s*ai:(?P<name>\w+):(?P<end>start|end)\s*-->")
_CALLOUT = re.compile(r"^> ?\[!(?P<type>[\w-]+)\][+-]?\s*(?P<title>.*?)\s*$")
_HEADING = re.compile(r"^(?P<level>#{1,6})\s+(?P<title>.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})\s*(?P<language>[\w-]*)")
_LABEL = re.compile(r"^\*\*(?P<label>[^*]+?):?\*\*:?\s*(?P<rest>.*)$")
_BULLET = re.compile(
    r"^(?P<indent>\s*)(?:[-*+]|\d+[.)])(?:\s+\[[ xX]\])?(?:\s+(?P<text>.*?))?\s*$"
)
_EMPTY_FENCE = re.compile(r"^[ \t]*(```+|~~~+)[^\n`]*\n\s*\1[ \t]*$", re.MULTILINE)
_GENERATED_FENCES = ("mermaid", "dataview")


@dataclass(frozen=True, slots=True)
class _Layout:
    """A template's sections, plus everything it says by itself."""

    sections: tuple[Section, ...]
    link_fields: frozenset[str]
    """The fields that hold links to other items, not text."""
    lines: frozenset[str]
    placeholders: Mapping[str, str]
    """The prompt inside each pair of markers, by the markers' name."""
    labels: frozenset[str]
    title_prefix: str


@cache
def _layout(kind: type[KnowledgeItem]) -> _Layout:
    required = {
        name: value
        for name, value in dict(platform="Other", contest="-", index="-").items()
        if name in kind.model_fields
    }
    blank = MarkdownRenderer().render(kind.model_validate(_BLANK | required))
    links = frozenset(
        name
        for name, info in kind.model_fields.items()
        if info.annotation == list[Relation]
    )
    return _described(NOTE_SECTIONS[kind], links, split_frontmatter(blank)[1])


@cache
def _revision_note_layout() -> _Layout:
    blank = render(
        "sync/revision_note.md.j2",
        problem_title=_BLANK_TITLE,
        tags=["-"],
        url="-",
        rating=None,
    )
    return _described(REVISION_NOTE_SECTIONS, frozenset(), blank)


def _described(
    sections: tuple[Section, ...], links: frozenset[str], blank: str
) -> _Layout:
    lines = [_unquoted(line).strip() for line in blank.split("\n")]
    title = next(line for line in lines if line.startswith("# "))
    return _Layout(
        sections=sections,
        link_fields=links,
        lines=frozenset(line for line in lines if not _FENCE.match(line)),
        placeholders={
            island["name"]: _unquoted_text(island["text"]).strip()
            for island in _ISLAND.finditer(blank)
        },
        labels=frozenset(re.findall(r"\*\*([^*]+):\*\*", blank)),
        title_prefix=title.removesuffix(_BLANK_TITLE).removeprefix("# "),
    )


# -- reading ----------------------------------------------------------------------


@dataclass(slots=True)
class Content:
    """What the body of one note says."""

    title: str = ""
    """Its first heading, without the emoji the template puts there."""
    values: dict[str, Any] = field(default_factory=dict)
    """Text, lists of text and single facts, by field name."""
    links: dict[str, list[str]] = field(default_factory=dict)
    """Lists of links to other items, by field name: each bullet point as
    it was typed. What they point at isn't this module's business."""
    problems: list[str] = field(default_factory=list)
    """What's damaged, if anything -- one sentence each."""


def read_content(body: str, kind: type[KnowledgeItem]) -> Content:
    """Read the body of a note about a ``kind`` of item."""
    return _Reader(_layout(kind)).read(body)


def read_revision_note(body: str) -> Content:
    """Read a revision note. Its fields are fields of a ``Problem``."""
    return _Reader(_revision_note_layout()).read(body)


class _Reader:
    """Walks through one note once, collecting what each section says."""

    def __init__(self, layout: _Layout) -> None:
        self._layout = layout
        self._by_title = {s.title.lower(): s for s in layout.sections}
        self._by_marker = {s.marker: s for s in layout.sections if s.marker}
        self._content = Content()
        self._prose: dict[str, list[str]] = {}
        self._extra: list[str] = []

    def read(self, body: str) -> Content:
        lines = self._without_title(self._without_islands(body).split("\n"))
        loose: list[str] = []
        for section, block in self._blocks(lines):
            if section is None:
                loose.extend(block)
                continue
            self._keep_extra(loose)
            loose = []
            quoted = block[0].startswith(">")
            self._read(section, map(_unquoted, block[1:]) if quoted else block[1:])
        self._keep_extra(loose)

        values = self._content.values
        for name, parts in self._prose.items():
            values[name] = "\n\n".join(part for part in parts if part)
        values["extra_notes"] = "\n\n".join(self._extra)
        return self._content

    # -- finding the sections --------------------------------------------------

    def _without_islands(self, body: str) -> str:
        """Take the text between each pair of markers first. That works even
        where somebody pasted a paragraph in without the ``>`` that every
        line of a callout starts with."""

        def take(island: re.Match[str]) -> str:
            section = self._by_marker.get(island["name"])
            if section is None:
                return island["text"]
            prompt = self._layout.placeholders[section.marker]
            lines = [
                line
                for line in _unquoted_text(island["text"]).split("\n")
                if line.strip() != prompt
            ]
            text = _STRAY_MARKER.sub("", "\n".join(lines)).strip()
            text = text.removeprefix(prompt).strip()
            self._prose.setdefault(section.text, []).append(text)
            return ""

        rest = _ISLAND.sub(take, body)
        for marker in _STRAY_MARKER.finditer(rest):
            section = self._by_marker.get(marker["name"])
            if section is not None and marker["end"] == "start":
                self._content.problems.append(
                    f"the line `<!-- ai:{section.marker}:end -->` is missing "
                    f"under {section.title}"
                )
        return _STRAY_MARKER.sub("", rest)

    def _blocks(
        self, lines: list[str]
    ) -> Iterator[tuple[Section | None, list[str]]]:
        """``lines`` cut into sections, heading included, and whatever lies
        between them (``None``)."""
        index = 0
        while index < len(lines):
            section, end = self._section_at(lines, index)
            yield section, lines[index:end]
            index = end

    def _section_at(self, lines: list[str], start: int) -> tuple[Section | None, int]:
        """The section that starts at line ``start``, if one does, and the
        line after the last one that belongs together with it."""
        line = lines[start]
        end = start + 1
        if _FENCE.match(line):
            return None, _end_of_fence(lines, start)
        if line.startswith(">"):
            while (
                end < len(lines)
                and lines[end].startswith(">")
                and self._callout(lines[end]) is None
            ):
                end += 1
            return self._callout(line), end
        heading = _HEADING.match(line)
        if heading is None:
            return None, end
        section = self._by_title.get(_plain_title(heading["title"]))
        if section is None or not section.title:
            return None, end
        while end < len(lines) and not self._ends_heading(lines[end], heading):
            end = _end_of_fence(lines, end) if _FENCE.match(lines[end]) else end + 1
        return section, end

    def _callout(self, line: str) -> Section | None:
        header = _CALLOUT.match(line)
        return self._by_title.get(_plain_title(header["title"])) if header else None

    def _ends_heading(self, line: str, heading: re.Match[str]) -> bool:
        following = _HEADING.match(line)
        if following is not None:
            return len(following["level"]) <= len(heading["level"])
        return self._callout(line) is not None

    def _without_title(self, lines: list[str]) -> list[str]:
        """Take out the note's title: the heading the template puts there,
        or else the first one above every section."""
        prefix = f"# {self._layout.title_prefix}"
        found = None
        index = 0
        for section, block in self._blocks(lines):
            if section is not None:
                break
            if block[0].startswith(prefix) or (
                found is None and block[0].startswith("# ")
            ):
                found = index
                if block[0].startswith(prefix):
                    break
            index += len(block)
        if found is None:
            return lines
        title = lines[found].removeprefix(prefix).removeprefix("# ")
        self._content.title = title.strip()
        return lines[:found] + lines[found + 1 :]

    # -- reading one section ---------------------------------------------------

    def _read(self, section: Section, lines: Iterable[str]) -> None:
        listed: dict[str, list[str]] = {}
        if section.bullets:
            listed[section.bullets] = []
        current = listed.get(section.bullets)
        prose: list[str] = []
        for line in _without_generated_fences(list(lines)):
            label = _LABEL.match(line.strip())
            if label and label["label"] in section.lists:
                current = listed.setdefault(section.lists[label["label"]], [])
            elif current is None:
                prose.append(line)
            else:
                current.append(line)

        for name, inside in listed.items():
            prose += self._read_list(name, inside)
        self._read_facts(section, prose)
        text = self._typed(prose, marked=bool(section.marker))
        if section.text:
            self._prose.setdefault(section.text, []).append(text)
        elif text:
            self._extra.append(f"**{section.title}**\n{text}")

    def _read_list(self, name: str, lines: list[str]) -> list[str]:
        """Keep the bullet points, and hand back the text around them if
        this is a list of links: a sentence isn't one."""
        entries, around = _bullet_points(
            [line for line in lines if not self._is_generated(line, marked=True)]
        )
        if name in self._layout.link_fields:
            self._content.links.setdefault(name, []).extend(entries)
            return around
        self._content.values.setdefault(name, []).extend([*entries, *around])
        return []

    def _read_facts(self, section: Section, lines: list[str]) -> None:
        for label, name in section.facts.items():
            pattern = re.compile(rf"\*\*{label}:\*\*(?P<value>(?:`[^`]*`|[^`·])*)")
            for line in lines:
                found = pattern.search(line)
                if found is not None:
                    value = found["value"].replace("`", "").strip()
                    self._content.values[name] = "" if value == "?" else value

    def _typed(self, lines: list[str], *, marked: bool) -> str:
        """What's left of a section's lines without the template's own."""
        kept = [line for line in lines if not self._is_generated(line, marked)]
        return _EMPTY_FENCE.sub("", "\n".join(kept)).strip()

    def _is_generated(self, line: str, marked: bool) -> bool:
        line = line.strip()
        if not line:
            return False
        if line in self._layout.lines:
            return True
        if marked:
            return False
        label = _LABEL.match(line)
        if label is not None and label["label"] in self._layout.labels:
            return True
        return self._layout.sections is REVISION_NOTE_SECTIONS and (
            line.startswith(_REVISION_NOTE_FACTS)
            or re.match(r"\d+ failed attempts? before AC", line) is not None
        )

    def _keep_extra(self, lines: list[str]) -> None:
        text = "\n".join(line for line in lines if line.strip() != "---").strip()
        if self._layout.sections is REVISION_NOTE_SECTIONS:
            text = self._typed(text.split("\n"), marked=False)
        if text:
            self._extra.append(re.sub(r"\n{3,}", "\n\n", text))


PROSE_FIELDS = (
    "core_idea",
    "key_observation",
    "intuition",
    "description",
    "cause",
    "prevention",
    "notes",
    "implementation",
    "complexity",
    "implementation_trick",
    "pitfalls",
    "recognition_cues",
    "takeaways",
    "extra_notes",
)
"""Every field, on any kind of item, that holds text a person wrote."""


def section_title(kind: type[KnowledgeItem], name: str) -> str:
    """What a note calls the part of it that holds the field ``name``."""
    sections = NOTE_SECTIONS[kind]
    if kind is Problem:
        sections += REVISION_NOTE_SECTIONS
    for section in sections:
        if name in (section.text, section.bullets, *section.lists.values()):
            return section.title
    return "Notes"


def prose_in(item: KnowledgeItem) -> dict[str, str]:
    """Everything written about ``item``, by field, without the blank ones."""
    written: dict[str, str] = {}
    for name in PROSE_FIELDS:
        value = getattr(item, name, "")
        text = value if isinstance(value, str) else "\n".join(value)
        if text:
            written[name] = text
    return written


# -- writing between a section's markers ---------------------------------------------


def has_markers(body: str, marker: str) -> bool:
    """Does the note still have both comments called ``marker``?"""
    return any(island["name"] == marker for island in _ISLAND.finditer(body))


def put_between_markers(body: str, marker: str, text: str) -> str:
    """``body`` with ``text`` in place of whatever is between the comments
    called ``marker``. Every line gets the ``> `` theirs start with, if
    they're in a callout."""
    island = next(i for i in _ISLAND.finditer(body) if i["name"] == marker)
    line = body[body.rfind("\n", 0, island.start()) + 1 : island.start()]
    quote = line[: len(line) - len(line.lstrip("> "))]
    lines = [f"{quote}{line}" if line else quote.rstrip() for line in text.split("\n")]
    start, end = island.span("text")
    return "\n".join([body[:start], *lines, f"{quote}{body[end:]}"])


# -- small pieces -------------------------------------------------------------------


def _unquoted(line: str) -> str:
    """``line`` without the ``>`` it carries as part of a callout."""
    return re.sub(r"^ {0,3}> ?", "", line)


def _unquoted_text(text: str) -> str:
    return "\n".join(_unquoted(line) for line in text.split("\n"))


def _plain_title(title: str) -> str:
    return re.sub(r"^[^\w(]+", "", title).strip().lower()


def _end_of_fence(lines: list[str], start: int) -> int:
    """The line after the fence that opens at ``start`` -- the last line of
    all, if nobody closed it."""
    opening = _FENCE.match(lines[start])
    for index in range(start + 1, len(lines)):
        closing = _FENCE.match(lines[index])
        if closing and opening and closing["fence"].startswith(opening["fence"]):
            return index + 1
    return len(lines)


def _without_generated_fences(lines: list[str]) -> list[str]:
    """``lines`` without the diagrams and queries the templates put in."""
    kept: list[str] = []
    index = 0
    while index < len(lines):
        fence = _FENCE.match(lines[index])
        end = _end_of_fence(lines, index) if fence else index + 1
        if fence is None or fence["language"] not in _GENERATED_FENCES:
            kept.extend(lines[index:end])
        index = end
    return kept


def _bullet_points(lines: list[str]) -> tuple[list[str], list[str]]:
    """``(entries, everything else)``. What follows a bullet point directly,
    or is indented under it, belongs to it."""
    entries: list[str] = []
    around: list[str] = []
    inside = after_blank = False
    for line in lines:
        bullet = _BULLET.match(line)
        indented = line.startswith(("  ", "\t"))
        if not line.strip():
            after_blank = True
            continue
        if inside and (indented or (bullet is None and not after_blank)):
            entries[-1] += "\n" + re.sub(r"^(?:\t| {1,2})", "", line).rstrip()
        elif bullet is None:
            inside = False
            around.append(line.strip())
        elif bullet["text"]:
            inside = True
            entries.append(bullet["text"])
        after_blank = False
    return entries, around
