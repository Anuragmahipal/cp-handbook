"""``Note``: one Markdown file from the vault, read back as data.

These files are edited by hand, so reading them is deliberately
forgiving. One property that isn't valid YAML costs that one property,
not the note: every other property still counts, and so does all of the
text below. What went wrong is recorded in :attr:`Note.problems`, in
words a person can act on, for the caller to report next to the file's
name.

Nothing here knows about :class:`~handbook.models.base.KnowledgeItem`,
templates, or where a note is stored. It only answers "what does this
file say".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from handbook.exceptions import NoteError

_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
"""libyaml's loader when PyYAML was built with it (about ten times
faster, which matters across a whole vault), the pure-Python one
otherwise. Both build plain data only."""

_YAML_ERRORS = (yaml.YAMLError, ValueError, TypeError, OverflowError)
"""Everything PyYAML raises for text that isn't usable: its own error
type, plus the ``ValueError``/``OverflowError`` it lets through for
something shaped like a date that isn't one (``2021-13-45``)."""

_TEXT_LISTS = ("tags", "aliases")
"""Properties whose entries are always text, even where YAML would read a
number, a yes/no or a mapping."""

_FENCE = "---"
_PROPERTY_NAME = re.compile(r"^(?P<name>[^\s#\-][^:]*?)\s*:(?=\s|$)")
_LIST_ENTRY = re.compile(r"^\s*-\s+(?P<text>.*?)\s*$")
_REMARK = re.compile(r"\s+#.*$")


@dataclass(frozen=True, slots=True)
class Note:
    """One Markdown file: its properties (the YAML at the top) and its body."""

    path: Path
    relative_path: str
    """Where the file is inside the vault, with ``/`` separators."""

    text: str
    """The whole file, with ``\\n`` line endings."""

    frontmatter: str
    """The text between the two ``---`` lines, exactly as typed."""

    body: str
    """Everything after the closing ``---``."""

    properties: dict[str, Any] = field(default_factory=dict)
    """Every property that could be read, by name."""

    problems: list[str] = field(default_factory=list)
    """What couldn't be read, if anything -- one sentence each."""

    may_be_misquoted: bool = False
    """Might a property say something else to YAML than it was meant to?
    Only a cheap first look, for skipping the many notes where it can't:
    :func:`~handbook.notes.refresh.refresh_note` settles it."""

    newline: str = "\n"
    byte_order_mark: str = ""

    def typed_property(self, name: str) -> str:
        """A property as it was typed. ``title: 1520`` is a number to YAML,
        and ``title: yes`` isn't text either, but both are fine titles."""
        chunk = dict(property_chunks(self.frontmatter)).get(name, "")
        literal = literal_reading(chunk)
        return literal if isinstance(literal, str) else str(self.properties[name])

    def encode(self, text: str) -> str:
        """``text`` with this file's own line endings, ready to write back."""
        return self.byte_order_mark + text.replace("\n", self.newline)


def read_note(path: Path, vault_root: Path) -> Note:
    """Read one note from disk.

    Raises:
        NoteError: if the file can't be opened, or isn't UTF-8 text.
            Everything else -- broken YAML, a missing ``---`` -- comes
            back as a usable note with :attr:`Note.problems` filled in.
    """
    try:
        raw = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as error:
        raise NoteError(f"isn't UTF-8 text (byte {error.start})") from error
    except OSError as error:
        raise NoteError(f"can't be read ({error.strerror or error})") from error

    byte_order_mark = "\ufeff" if raw.startswith("\ufeff") else ""
    windows, all_lines = raw.count("\r\n"), raw.count("\n")
    text = raw.removeprefix("\ufeff").replace("\r\n", "\n")
    frontmatter, body, problems = split_frontmatter(text)
    properties, unreadable = read_properties(frontmatter)
    misread = [name for name in _TEXT_LISTS if _is_misread(properties.get(name))]
    for name in misread:
        properties[name] = _as_text(name, frontmatter)
    return Note(
        path=path,
        relative_path=path.relative_to(vault_root).as_posix(),
        text=text,
        frontmatter=frontmatter,
        body=body,
        properties=properties,
        problems=problems + unreadable,
        may_be_misquoted=bool(unreadable or misread) or "\\" in frontmatter,
        newline="\r\n" if windows > all_lines / 2 else "\n",
        byte_order_mark=byte_order_mark,
    )


def split_frontmatter(text: str) -> tuple[str, str, list[str]]:
    """Cut ``text`` into ``(frontmatter, body, problems)``.

    A note that opens with ``---`` but never closes it is half-edited
    rather than empty: the lines up to the first blank one are still read
    as its properties, and the missing line is reported. A ``---`` further
    down doesn't count as the closing one if there's ordinary text before
    it -- that is a horizontal rule in the body.
    """
    lines = text.split("\n")
    if lines[0].rstrip() != _FENCE:
        return "", text, []

    for index, line in enumerate(lines[1:], start=1):
        if line.rstrip() in (_FENCE, "..."):
            if _runs_into_the_body(lines[1:index]):
                break
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1 :]), []

    end = next(
        (i for i, line in enumerate(lines[1:], start=1) if not line.strip()),
        len(lines),
    )
    problem = "the properties at the top are never closed with a `---` line"
    return "\n".join(lines[1:end]), "\n".join(lines[end:]), [problem]


def _runs_into_the_body(lines: list[str]) -> bool:
    """Is there a line after the first blank one that no property block
    could contain -- a sentence, a callout -- as opposed to a property, a
    list entry, a comment, or something indented under one of those?"""
    blank = next((i for i, line in enumerate(lines) if not line.strip()), len(lines))
    return any(
        line.strip() and line[0] not in " \t#-" and _PROPERTY_NAME.match(line) is None
        for line in lines[blank:]
    )


def property_chunks(frontmatter: str) -> list[tuple[str | None, str]]:
    """``frontmatter`` cut into ``(name, exact lines)`` pairs, in order.

    Comments and blank lines *between* two properties come back under
    ``None``, so joining every chunk with newlines gives the original
    text back exactly. That is what lets one property be replaced while
    everything around it stays as it was typed.
    """
    chunks: list[tuple[str | None, list[str]]] = []
    waiting: list[str] = []  # blank/comment lines whose owner isn't known yet
    for line in frontmatter.split("\n") if frontmatter else []:
        started = _PROPERTY_NAME.match(line)
        if started is not None:
            if waiting:
                chunks.append((None, waiting))
                waiting = []
            chunks.append((started["name"].strip("\"'"), [line]))
        elif not line.strip() or line.startswith("#"):
            waiting.append(line)
        elif chunks and chunks[-1][0] is not None:
            chunks[-1][1].extend([*waiting, line])
            waiting = []
        else:
            chunks.append((None, [*waiting, line]))
            waiting = []
    if waiting:
        chunks.append((None, waiting))
    return [(name, "\n".join(lines)) for name, lines in chunks]


def read_properties(frontmatter: str) -> tuple[dict[str, Any], list[str]]:
    """Parse ``frontmatter`` into ``(properties, problems)``.

    Read as a whole first, which is the normal case. Only when that fails
    is each property tried on its own, so one bad line can't take the
    rest down with it -- and most bad lines, like ``title: Sum: the
    Return``, still leave no doubt about what was meant.
    """
    if not frontmatter.strip():
        return {}, []
    try:
        whole = yaml.load(frontmatter, Loader=_YAML_LOADER)
    except _YAML_ERRORS:
        whole = None
    if isinstance(whole, dict):
        return {str(name): value for name, value in whole.items()}, []

    properties: dict[str, Any] = {}
    guessed: list[str] = []
    ignored: list[str] = []
    for name, chunk in property_chunks(frontmatter):
        if name is None:
            continue
        try:
            properties[name] = parse_property(chunk)
        except NoteError:
            literal = literal_reading(chunk)
            if literal is None:
                ignored.append(f"`{name}`")
            else:
                properties[name] = literal
                guessed.append(f"`{name}`")

    problems: list[str] = []
    if guessed:
        problems.append(f"not valid YAML, so read as plain text: {', '.join(guessed)}")
    if ignored:
        problems.append(f"not valid YAML, so ignored: {', '.join(ignored)}")
    if not properties and not problems:
        problems.append("the text between the `---` lines isn't a list of properties")
    return properties, problems


def parse_property(chunk: str) -> Any:
    """The value of one ``name: value`` chunk from :func:`property_chunks`.

    Raises:
        NoteError: if it isn't valid YAML on its own.
    """
    try:
        parsed = yaml.load(chunk, Loader=_YAML_LOADER)
    except _YAML_ERRORS as error:
        raise NoteError("isn't valid YAML") from error
    if not isinstance(parsed, dict) or len(parsed) != 1:
        raise NoteError("isn't a single property")
    return next(iter(parsed.values()))


def literal_reading(chunk: str) -> str | list[str] | None:
    """What a property says if its text is taken exactly as it looks.

    Whoever writes ``title: Sum: the Return`` or ``- *special`` means just
    that, whatever YAML thinks of it. Earlier versions of the templates
    did the same, and put text between two quotes without escaping it.
    ``None`` for anything that isn't a line of text or a list written out
    entry by entry, such as a ``[`` that is never closed.
    """
    first, *rest = chunk.rstrip().split("\n")
    value = first.partition(":")[2].strip()
    if not rest:
        return None if value.startswith(("[", "{")) else _without_quotes(value)
    entries = [_LIST_ENTRY.match(line) for line in rest]
    if (value and not value.startswith("#")) or not all(entries):
        return None
    return [_without_quotes(entry["text"]) for entry in entries if entry]


def _without_quotes(text: str) -> str:
    """``text`` without the quotes around it, or the remark after it."""
    without_remark = _REMARK.sub("", text)
    for quoted in (text, without_remark):
        if len(quoted) > 1 and quoted[0] in "\"'" and quoted[0] == quoted[-1]:
            return quoted[1:-1]
    return without_remark


def _is_misread(value: Any) -> bool:
    """Did YAML turn part of a list of text into something else -- ``yes``
    into ``True``, ``a: b`` into a mapping?"""
    return isinstance(value, list) and any(not isinstance(e, str) for e in value)


def _as_text(name: str, frontmatter: str) -> list[str]:
    """The entries of a list of text, as they were typed."""
    chunk = dict(property_chunks(frontmatter)).get(name, "")
    literal = literal_reading(chunk)
    if isinstance(literal, list):
        return literal
    return [str(entry) for entry in parse_property(chunk) if entry is not None]
