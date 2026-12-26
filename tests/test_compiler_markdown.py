"""Tests for handbook.learning.compiler.markdown: what somebody typed in
Obsidian, as blocks of a page."""

from __future__ import annotations

import pytest

from handbook.learning.blocks import Callout, CodeBlock, TextBlock
from handbook.learning.compiler.markdown import (
    looks_like_code,
    markdown_blocks,
    markdown_line,
    plain_text,
)
from handbook.learning.enums import CalloutKind
from handbook.learning.enums import Emphasis as E

PAGES = {"Binary Search": "algo-1", "two-sum": "problem-1"}


def _blocks(text: str, **options):
    return markdown_blocks(text, new_id=str, resolve=PAGES.get, **options)


def _marked(text: str) -> list[tuple]:
    """``(text, emphasis..., link)`` for every span with either."""
    return [
        (span.text, *span.emphasis, span.link_target)
        for span in markdown_line(text, PAGES.get).spans
        if span.emphasis or span.link_target
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Halve the range.",
        "Precompute 2^k-th ancestors: O(n log n), not O(n*m).",
        'dp_i_j = min(dp_i_k + a[k][j]) & "quotes" <b>',
        "two\nlines",
        "it costs $5, or $6",
        "-1 and 3 - 4",
    ],
)
def test_text_without_any_markup_stays_one_plain_span(text: str):
    (block,) = _blocks(text)

    assert [span.model_dump() for span in block.content.spans] == [
        {"text": text, "emphasis": (), "link_target": None}
    ]


@pytest.mark.parametrize(
    "text, marked",
    [
        ("**a** _b_", [("a", E.STRONG), ("b", E.EMPHASIS)]),
        ("~~a~~", [("a", E.STRIKETHROUGH)]),
        ("==a==", [("a", E.HIGHLIGHT)]),
        ("`a*b*c`", [("a*b*c", E.INLINE_CODE)]),
        ("$a*b*c$ and $$x^2$$", [("a*b*c", E.INLINE_CODE), ("x^2", E.INLINE_CODE)]),
        ("***both***", [("both", E.EMPHASIS, E.STRONG)]),
    ],
)
def test_formatting(text: str, marked: list[tuple]):
    assert _marked(text) == [(*span, None) for span in marked]


@pytest.mark.parametrize(
    "typed, shown",
    [
        (r"$O(n \log n)$", "O(n log n)"),
        (r"$1 \le n \leq 2 \cdot 10^5$", "1 ≤ n ≤ 2 · 10^5"),
        (r"$$\left\lfloor x \right\rfloor \bmod p$$", "⌊ x ⌋ mod p"),
        (r"$\frac{n}{2} + \logical$", r"\frac{n}{2} + \logical"),
    ],
)
def test_simple_formulas_read_like_one_would_say_them(typed: str, shown: str):
    assert _marked(typed) == [(shown, E.INLINE_CODE, None)]


def test_code_is_not_a_formula():
    assert _marked(r"`O(n \log n)`") == [(r"O(n \log n)", E.INLINE_CODE, None)]


@pytest.mark.parametrize(
    "text, shown, target",
    [
        ("[[Binary Search]]", "Binary Search", "algo-1"),
        ("[[Problems/two-sum|Two Sum]]", "Two Sum", "problem-1"),
        ("[[Problems/two-sum#Approach]]", "two-sum", "problem-1"),
        ("[Two Sum](Problems/two-sum.md)", "Two Sum", "problem-1"),
        ("[cp](https://cp-algorithms.com/x)", "cp", "https://cp-algorithms.com/x"),
        ("https://codeforces.com/a_b_c", *["https://codeforces.com/a_b_c"] * 2),
    ],
)
def test_links(text: str, shown: str, target: str):
    assert _marked(f"see {text}.") == [(shown, target)]


def test_a_link_to_nothing_in_the_vault_is_ordinary_text():
    assert _marked("see [[Nowhere|nowhere]] and [x](missing.md)") == []
    assert markdown_line("see [[Nowhere|nowhere]]").as_plain_text() == "see nowhere"


def test_paragraphs_lists_and_listings_become_blocks_in_order():
    blocks = _blocks(
        "Two candidates:\n\n- the first\n- the one before\n  - if any\n\n"
        "1. sort\n2. scan\n\nDone.\n\n```cpp\nint x;\n  x++;\n```\n"
    )

    assert [b.content.as_plain_text() for b in blocks[:-1]] == [
        "Two candidates:",
        "• the first",
        "• the one before",
        "\u2003• if any",
        "1. sort",
        "2. scan",
        "Done.",
    ]
    assert (blocks[-1].language, blocks[-1].source) == ("cpp", "int x;\n  x++;")
    assert [b.id for b in blocks] == [str(n) for n in range(8)]


def test_an_obsidian_callout_becomes_a_callout():
    (block,) = _blocks("> [!question]- Why **not**?\n> No need.\n> ```\n> x\n> ```")

    assert isinstance(block, Callout)
    assert (block.kind, block.title) == (CalloutKind.QUESTION, "Why not?")
    assert [type(b) for b in block.body] == [TextBlock, CodeBlock]
    assert len({block.id, *(b.id for b in block.body)}) == 3


def test_a_callout_inside_a_callout_is_spelled_out():
    text = "> [!note] Outer\n> a\n>\n> > [!warning] Inner\n> > b"

    (outer,) = _blocks(text)
    spelled_out = _blocks(text, callouts=False)

    assert [b.content.as_plain_text() for b in outer.body] == ["a", "Inner", "b"]
    assert [b.content.as_plain_text() for b in spelled_out] == [
        "Outer",
        "a",
        "Inner",
        "b",
    ]


def test_what_the_page_has_no_block_for_is_shown_as_typed():
    table = "| n | time |\n|---|------|\n| 9 | 1 s  |"

    (block,) = _blocks(table)

    assert (block.language, block.source) == ("text", table)


@pytest.mark.parametrize("hidden", ["%%note to self%%", "<!-- x -->", "---", " ", ""])
def test_what_obsidian_does_not_show_is_not_shown(hidden: str):
    assert _blocks(hidden) == ()
    assert plain_text(f"a\n\n{hidden}") == "a"


@pytest.mark.parametrize(
    "text, is_code",
    [
        ("int main() {}", True),
        ("for (int i = 0; i < n; i++)\n    sum += a[i];", True),
        ("#include <bits/stdc++.h>\nusing namespace std;", True),
        ("Two DFS passes: sizes, then chain heads.", False),
        ("Sort first;\nthen scan from the left\nand count.", False),
        ("```cpp\nint x;\n```", False),
        ("", False),
    ],
)
def test_telling_a_pasted_listing_from_prose(text: str, is_code: bool):
    assert looks_like_code(text) is is_code
