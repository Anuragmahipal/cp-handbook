"""Takes the Markdown somebody typed in Obsidian apart into LIR blocks.

The LIR deliberately has no markup in it: emphasis is a property of a
``Span``, a listing is a ``CodeBlock`` (see ``handbook.learning.
richtext``). What people write in their notes is full of it. This is the
one place where the first becomes the second::

    markdown_blocks("Halve the range. **Never** `lo = mid`.", ...)
    # -> one TextBlock, with a STRONG and an INLINE_CODE span

Text without any markup comes out as a single plain span, exactly as if
it had been passed to ``RichText.plain``. What the LIR has no block for
(a table, say) comes out as preformatted text rather than being dropped.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from functools import cache

from markdown_it import MarkdownIt
from markdown_it.rules_inline import StateInline
from markdown_it.token import Token

from handbook.learning.blocks import Block, Callout, CodeBlock, TextBlock
from handbook.learning.enums import CalloutKind, Emphasis, TextRole
from handbook.learning.richtext import RichText, Span
from handbook.utils.wikilinks import WIKILINK, linked_name, linked_note

Resolve = Callable[[str], str | None]
"""From the name in a ``[[link]]`` to the id of what it means, if anything."""

NewId = Callable[[int], str]
"""A stable id for the n-th block."""

_COMMENT = re.compile(r"<!--.*?-->|%%.*?%%", re.DOTALL)
"""What Obsidian doesn't show either: ``%%a note to oneself%%``."""

_MATH = re.compile(
    r"\$\$(?P<block>.+?)\$\$|\$(?!\s)(?P<text>[^$\n]+?)(?<!\s)\$(?!\d)", re.DOTALL
)
_TEX_COMMAND = re.compile(r"\\(?P<name>[a-zA-Z]+)")
_TEX_SYMBOLS = {
    "log": "log",
    "min": "min",
    "max": "max",
    "gcd": "gcd",
    "mod": "mod",
    "bmod": "mod",
    "cdot": "·",
    "times": "×",
    "sqrt": "√",
    "sum": "∑",
    "prod": "∏",
    "oplus": "⊕",
    "le": "≤",
    "leq": "≤",
    "ge": "≥",
    "geq": "≥",
    "ne": "≠",
    "neq": "≠",
    "approx": "≈",
    "lfloor": "⌊",
    "rfloor": "⌋",
    "lceil": "⌈",
    "rceil": "⌉",
    "left": "",
    "right": "",
    "in": "∈",
    "to": "→",
    "infty": "∞",
    "dots": "…",
    "ldots": "…",
    "cdots": "…",
}
"""The LaTeX that notes on complexity and constraints are full of, by the
characters it stands for. The notebook can't typeset a formula, but
``O(n log n)`` doesn't need it. Any other command is shown as typed."""

_HIGHLIGHT = re.compile(r"==(?=\S)(?P<text>.+?)(?<=\S)==")
_WEB_ADDRESS = re.compile(r"(https?://[^\s<>\]\"']*[^\s<>\]\"'.,;:!?)])")
_EMBED = re.compile(r"!" + WIKILINK.pattern)
_QUOTE = re.compile(r"^ {0,3}> ?", re.MULTILINE)
_CALLOUT = re.compile(r"^\[!(?P<type>[\w-]+)\][+-]? *(?P<title>.*)\n?")

_CODE_LINE = re.compile(
    r"[;{}]\s*(?://.*)?$|^\s*(?:#include\b|//|(?:for|while|if)\s*\(|return\b|def \w+\()"
)

_CALLOUT_KINDS = {
    "warning": CalloutKind.WARNING,
    "caution": CalloutKind.WARNING,
    "attention": CalloutKind.WARNING,
    "danger": CalloutKind.PITFALL,
    "error": CalloutKind.PITFALL,
    "failure": CalloutKind.MISTAKE,
    "fail": CalloutKind.MISTAKE,
    "missing": CalloutKind.MISTAKE,
    "bug": CalloutKind.MISTAKE,
    "question": CalloutKind.QUESTION,
    "help": CalloutKind.QUESTION,
    "faq": CalloutKind.QUESTION,
    "example": CalloutKind.EXAMPLE,
    "abstract": CalloutKind.INSIGHT,
    "summary": CalloutKind.INSIGHT,
    "info": CalloutKind.INSIGHT,
    "note": CalloutKind.INSIGHT,
}
"""Obsidian's callout types, by the closest thing the LIR has. Anything
else is a tip."""

_EMPHASIS = {
    "strong": Emphasis.STRONG,
    "em": Emphasis.EMPHASIS,
    "s": Emphasis.STRIKETHROUGH,
}


def markdown_blocks(
    text: str,
    *,
    new_id: NewId,
    resolve: Resolve = lambda name: None,
    role: TextRole = TextRole.BODY,
    code_language: str = "text",
    callouts: bool = True,
) -> tuple[Block, ...]:
    """The blocks ``text`` consists of, in order.

    Args:
        new_id: Called with 0, 1, 2, ... for each block's id.
        resolve: Finds what a ``[[link]]`` points at.
        role: The role of every paragraph.
        code_language: For listings that don't say.
        callouts: ``False`` where the blocks go inside a ``Callout``,
            which can't hold another one. A nested one is then spelled out.
    """
    writer = _BlockWriter(new_id, resolve, role, code_language, callouts)
    writer.write(_COMMENT.sub("", text))
    return tuple(writer.blocks)


def markdown_line(text: str, resolve: Resolve = lambda name: None) -> RichText:
    """``text`` as one run of formatted text: a bullet point, a remark."""
    (token,) = _parser().parseInline(_COMMENT.sub("", text))
    return RichText(spans=_spans(token.children or [], resolve))


def plain_text(text: str) -> str:
    """The words of ``text``, without any of the markup."""
    blocks = markdown_blocks(text, new_id=str, callouts=False)
    return "\n".join(
        block.content.as_plain_text() if isinstance(block, TextBlock) else block.source
        for block in blocks
    )


def looks_like_code(text: str) -> bool:
    """Was this pasted from an editor, without a fence around it?"""
    lines = [line for line in text.split("\n") if line.strip()]
    code = sum(1 for line in lines if _CODE_LINE.search(line))
    return "```" not in text and code * 2 >= len(lines) > 0


# -- blocks ----------------------------------------------------------------------


class _BlockWriter:
    def __init__(
        self,
        new_id: NewId,
        resolve: Resolve,
        role: TextRole,
        code_language: str,
        callouts: bool,
    ) -> None:
        self.blocks: list[Block] = []
        self._new_id = new_id
        self._resolve = resolve
        self._role = role
        self._code_language = code_language
        self._callouts = callouts

    def write(self, text: str) -> None:
        lines = text.split("\n")
        tokens = _parser().parse(text)
        lists: list[int | None] = []  # the next number, or None for bullets
        prefix = ""
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token.type == "bullet_list_open":
                lists.append(None)
            elif token.type == "ordered_list_open":
                lists.append(int(token.attrs.get("start", 1)))
            elif token.type in ("bullet_list_close", "ordered_list_close"):
                lists.pop()
                prefix = "\u2003" * len(lists)
            elif token.type == "list_item_open":
                number = lists[-1]
                prefix = "\u2003" * (len(lists) - 1)
                prefix += "• " if number is None else f"{number}. "
                if number is not None:
                    lists[-1] = number + 1
            elif token.type == "inline":
                heading = tokens[index - 1].type == "heading_open"
                self._text(token, prefix, (Emphasis.STRONG,) if heading else ())
                prefix = "\u2003" * len(lists)
            elif token.type in ("fence", "code_block"):
                language = token.info.split()[0] if token.info.strip() else ""
                self._code(token.content.rstrip("\n"), language or self._code_language)
            elif token.type in ("blockquote_open", "table_open"):
                source = "\n".join(lines[slice(*(token.map or (0, 0)))])
                if token.type == "table_open":
                    self._code(source, "text")
                else:
                    self._quote(source)
                index = _closing(tokens, index)
            index += 1

    def _text(
        self, token: Token, prefix: str, emphasis: tuple[Emphasis, ...] = ()
    ) -> None:
        spans = _spans(token.children or [], self._resolve, emphasis)
        if prefix:
            spans = _merged([Span(text=prefix), *spans])
        self._add(TextBlock, role=self._role, content=RichText(spans=spans))

    def _code(self, source: str, language: str) -> None:
        self._add(CodeBlock, language=language, source=source)

    def _quote(self, source: str) -> None:
        """A quotation, or one of Obsidian's callouts."""
        source = _QUOTE.sub("", source)
        header = _CALLOUT.match(source)
        title = markdown_line(header["title"]).as_plain_text() if header else ""
        if header is None:
            self.write(source)
            return
        source = source[header.end() :]
        if not self._callouts:
            if title:
                heading = RichText(spans=(Span(text=title, emphasis=("strong",)),))
                self._add(TextBlock, role=self._role, content=heading)
            self.write(source)
            return
        callout_id = self._new_id(len(self.blocks))
        body = markdown_blocks(
            source,
            new_id=lambda n: f"{callout_id}:{n}",
            resolve=self._resolve,
            code_language=self._code_language,
            callouts=False,
        )
        kind = _CALLOUT_KINDS.get(header["type"].lower(), CalloutKind.TIP)
        self._add(Callout, kind=kind, title=title, body=body)

    def _add(self, block_type: type, **fields: object) -> None:
        self.blocks.append(block_type(id=self._new_id(len(self.blocks)), **fields))


def _closing(tokens: Sequence[Token], opening: int) -> int:
    level = tokens[opening].level
    return next(
        index
        for index in range(opening + 1, len(tokens))
        if tokens[index].level == level and tokens[index].nesting == -1
    )


# -- inside a line ----------------------------------------------------------------


def _spans(
    tokens: Iterable[Token], resolve: Resolve, emphasis: tuple[Emphasis, ...] = ()
) -> tuple[Span, ...]:
    active = list(emphasis)
    link: str | None = None
    spans: list[Span] = []

    def add(text: str, *more: Emphasis, target: str | None = None) -> None:
        marks = tuple(dict.fromkeys((*active, *more)))
        spans.append(Span(text=text, emphasis=marks, link_target=target or link))

    for token in tokens:
        kind, _, end = token.type.rpartition("_")
        if kind in _EMPHASIS and end == "open":
            active.append(_EMPHASIS[kind])
        elif kind in _EMPHASIS and end == "close":
            active.remove(_EMPHASIS[kind])
        elif token.type == "link_open":
            address = str(token.attrs.get("href", ""))
            name = linked_note(address)
            link = resolve(name) if name else address or None
        elif token.type == "link_close":
            link = None
        elif token.type in ("softbreak", "hardbreak"):
            add("\n")
        elif token.type == "code_inline":
            add(token.content, Emphasis.INLINE_CODE)
        elif token.type == "math":
            add(_without_tex(token.content), Emphasis.INLINE_CODE)
        elif token.type == "highlight":
            add(token.content, Emphasis.HIGHLIGHT)
        elif token.type == "wikilink":
            add(token.content, target=resolve(token.meta["name"]))
        elif token.type == "image":
            add(token.content or "image", target=str(token.attrs.get("src", "")))
        elif token.content:
            add(token.content)
    return tuple(_with_web_addresses(_merged(spans)))


def _without_tex(formula: str) -> str:
    return _TEX_COMMAND.sub(
        lambda command: _TEX_SYMBOLS.get(command["name"], command[0]), formula
    )


def _with_web_addresses(spans: Iterable[Span]) -> Iterator[Span]:
    """An address somebody pasted in is as good as a link."""
    for span in spans:
        if span.link_target or Emphasis.INLINE_CODE in span.emphasis:
            yield span
            continue
        # Splitting on a pattern with one group gives text, match, text, ...
        for index, part in enumerate(_WEB_ADDRESS.split(span.text)):
            if part:
                link = part if index % 2 else None
                yield span.model_copy(update={"text": part, "link_target": link})


def _merged(spans: Iterable[Span]) -> tuple[Span, ...]:
    """Neighbours that look the same, as one."""
    merged: list[Span] = []
    for span in spans:
        last = merged[-1] if merged else None
        if last is not None and (last.emphasis, last.link_target) == (
            span.emphasis,
            span.link_target,
        ):
            merged[-1] = last.model_copy(update={"text": last.text + span.text})
        else:
            merged.append(span)
    return tuple(merged)


@cache
def _parser() -> MarkdownIt:
    """CommonMark, plus what Obsidian adds to it."""
    parser = MarkdownIt("commonmark", {"html": False})
    parser.enable(["table", "strikethrough"])
    for name, pattern, before in (
        ("math", _MATH, "escape"),
        ("highlight", _HIGHLIGHT, "emphasis"),
        ("wikilink", WIKILINK, "link"),
        ("embed", _EMBED, "image"),
    ):
        parser.inline.ruler.before(before, name, _rule(name, pattern))
    return parser


def _rule(name: str, pattern: re.Pattern[str]) -> Callable[[StateInline, bool], bool]:
    """An inline rule for markdown-it that turns every match of ``pattern``
    into a token of its own."""

    def rule(state: StateInline, silent: bool) -> bool:
        found = pattern.match(state.src, state.pos)
        if found is None:
            return False
        if not silent:
            groups = found.groupdict()
            token = state.push("wikilink" if "target" in groups else name, "", 0)
            token.content = (groups.get("block") or groups.get("text") or "").strip()
            if "target" in groups:
                token.meta = {"name": linked_name(groups["target"])}
                token.content = token.content or token.meta["name"]
        state.pos = found.end()
        return True

    return rule
