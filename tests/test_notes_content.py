"""Tests for handbook.notes.content: telling what somebody wrote in a note
from what the template put there."""

from __future__ import annotations

import pytest

from handbook.models import (
    Algorithm,
    Contest,
    KnowledgeItem,
    Mistake,
    Pattern,
    Problem,
    Topic,
)
from handbook.notes.content import read_content, read_revision_note
from handbook.notes.note import split_frontmatter
from handbook.renderers.markdown_renderer import MarkdownRenderer
from handbook.sync.revision_note import RevisionNote
from handbook.template_engine import render

CF = {"platform": "Codeforces"}
KINDS: dict[type[KnowledgeItem], dict] = {
    Algorithm: {},
    Problem: CF | {"contest": "1520", "index": "B", "url": "https://x", "rating": 800},
    Pattern: {},
    Mistake: {},
    Contest: CF | {"url": "https://x"},
    Topic: {},
}


def _body(kind: type[KnowledgeItem], **fields) -> str:
    item = kind(title="Some Title", **KINDS[kind] | fields)
    return split_frontmatter(MarkdownRenderer().render(item))[1]


def _revision_note(**fields) -> str:
    defaults = dict(
        problem_id="p",
        problem_title="Some Title",
        platform="Codeforces",
        contest="1520",
        index="B",
        url="https://x",
        rating=800,
        tags=["math"],
        source="Contest",
        solved_at="2021-05-05T14:40:00Z",
        recognition="Tags: math — Rating 800",
        mistake="1 failed attempt before AC: 1x WRONG_ANSWER",
    )
    note = RevisionNote(**defaults | fields)
    return render("sync/revision_note.md.j2", **note.model_dump(mode="json"))


# -- the template's own words -------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_a_note_nobody_wrote_in_says_nothing(kind: type[KnowledgeItem]):
    content = read_content(_body(kind), kind)

    assert content.title == "Some Title"
    assert not any(content.values.values())
    assert not any(content.links.values())
    assert content.problems == []


def test_a_revision_note_nobody_wrote_in_says_nothing():
    for fields in ({}, {"mistake": "Solved on the first attempt.", "recognition": ""}):
        content = read_revision_note(_revision_note(**fields))

        assert content.title == "Some Title"
        assert not any(content.values.values())


@pytest.mark.parametrize("kind", KINDS)
def test_what_an_item_says_is_read_back_from_its_note(kind: type[KnowledgeItem]):
    fields = {
        name: ["first", "second"] if info.annotation == list[str] else "Some text."
        for name, info in kind.model_fields.items()
        if name in PROSE[kind]
    }
    fields |= {name: ["Two Sum", "3Sum"] for name in LINKS[kind]}

    content = read_content(_body(kind, **fields), kind)

    assert {name: content.values[name] for name in PROSE[kind]} == {
        name: fields[name] for name in PROSE[kind]
    }
    shown = ["Two Sum", "3Sum"] if kind is Topic else ["**Two Sum**", "**3Sum**"]
    assert content.links == {name: shown for name in LINKS[kind]}
    assert content.values["extra_notes"] == ""


PROSE = {
    Algorithm: ["intuition", "implementation", "pitfalls", "notes", "time_complexity"],
    Problem: ["notes"],
    Pattern: ["description", "recognition_cues", "notes"],
    Mistake: ["cause", "prevention", "notes"],
    Contest: ["notes", "takeaways"],
    Topic: ["description"],
}
LINKS = {
    Algorithm: ["prerequisites", "related_problems"],
    Problem: ["algorithms", "patterns", "mistakes"],
    Pattern: ["related_algorithms", "example_problems"],
    Mistake: ["related_problems", "related_algorithms"],
    Contest: ["problems"],
    Topic: ["algorithms", "patterns", "key_problems"],
}


# -- prose ----------------------------------------------------------------------------

PROMPT = "Explain the core idea in your own words."
START, END = "<!-- ai:intuition:start -->", "<!-- ai:intuition:end -->"


@pytest.mark.parametrize(
    "old, new, meant",
    [
        (PROMPT, "Halve it.", "Halve it."),
        (PROMPT, f"{PROMPT} Halve it.", "Halve it."),
        (PROMPT, f"{PROMPT}\n> Halve it.", "Halve it."),
        (PROMPT, f"Halve it.\n>\n> {PROMPT}", "Halve it."),
        (PROMPT, "one\n> two\n>\n> - a\n>   - b", "one\ntwo\n\n- a\n  - b"),
        (PROMPT, "pasted\nwithout\n\nquotes", "pasted\nwithout\n\nquotes"),
        (PROMPT, "> a quotation", "> a quotation"),
        (PROMPT, "```cpp\n> int x;\n> ```", "```cpp\nint x;\n```"),
        (START, f"{START} right behind it", "right behind it"),
        (f"> {END}", f"> {END}\n> after the marker", "after the marker"),
        (f"> {START}", f"> before the marker\n> {START}", "before the marker"),
        (f"> {START}\n> {PROMPT}\n> {END}", "> no markers left", "no markers left"),
        (PROMPT, "", ""),
    ],
)
def test_text_in_a_section_is_read_wherever_exactly_it_was_typed(
    old: str, new: str, meant: str
):
    body = _body(Algorithm)
    assert old in body

    content = read_content(body.replace(old, new, 1), Algorithm)

    assert content.values["intuition"] == meant
    assert content.values["extra_notes"] == ""
    assert content.problems == []


def test_a_missing_end_marker_is_reported_and_the_text_still_read():
    body = _body(Algorithm).replace(PROMPT, "Halve it.").replace(f"> {END}\n", "")

    content = read_content(body, Algorithm)

    assert content.values["intuition"] == "Halve it."
    assert len(content.problems) == 1
    assert "ai:intuition:end" in content.problems[0]


def test_code_in_the_fence_belongs_to_the_implementation():
    body = _body(Algorithm).replace("```cpp\n>\n", "```cpp\n> int lo = 0;\n>   lo++;\n")

    content = read_content(body, Algorithm)

    assert content.values["implementation"] == "```cpp\nint lo = 0;\n  lo++;\n```"


def test_a_section_that_was_deleted_says_nothing_not_blank():
    body = _body(Algorithm, intuition="Halve it.", pitfalls=["overflow"])
    without = body.replace(
        body[body.index("> [!abstract]") : body.index("> [!example]- 💻")], ""
    )

    content = read_content(without, Algorithm)

    assert "intuition" not in content.values
    assert content.values["pitfalls"] == ["overflow"]


def test_ordinary_headings_work_as_sections_too():
    """For a note written from scratch, without any callouts."""
    content = read_content(
        "# Fenwick Tree\n\nPrefix sums with updates.\n\n"
        "## Intuition\n\nThe lowest set bit.\n\n### A detail\n\nmore\n\n"
        "## Pitfalls\n- 1-indexed\n- overflow\n\n## History\n\n1994\n",
        Algorithm,
    )

    assert content.title == "Fenwick Tree"
    assert content.values["intuition"] == (
        "The lowest set bit.\n\n### A detail\n\nmore"
    )
    assert content.values["pitfalls"] == ["1-indexed", "overflow"]
    assert content.values["extra_notes"] == (
        "Prefix sums with updates.\n\n## History\n\n1994"
    )


# -- lists --------------------------------------------------------------------------


def test_bullet_points_are_taken_as_they_come():
    body = _body(Algorithm).replace(
        "- _None recorded yet._",
        "* overflow\n>   when n is large\n>\n> 1. off by one\n> - [ ] doubles\n>\n"
        "> Not a bullet point.",
        1,
    )

    content = read_content(body, Algorithm)

    assert content.values["pitfalls"] == [
        "overflow\nwhen n is large",
        "off by one",
        "doubles",
        "Not a bullet point.",
    ]


def test_a_sentence_between_links_is_a_note_not_a_link():
    body = _body(Problem, algorithms=["Math"]).replace(
        "- **Math**", "- **Math** — obviously\n>\n> Sorting would work as well."
    )

    content = read_content(body, Problem)

    assert content.links["algorithms"] == ["**Math** — obviously"]
    assert content.values["extra_notes"] == (
        "**Algorithms & Patterns Used**\nSorting would work as well."
    )


def test_two_lists_in_one_section_are_kept_apart():
    body = _body(Problem).replace(
        "**Patterns:**\n> - None recorded yet.", "**Patterns:**\n> - Two Pointers"
    )

    content = read_content(body, Problem)

    assert content.links["algorithms"] == []
    assert content.links["patterns"] == ["Two Pointers"]


# -- everything else -----------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_text_outside_every_section_is_kept(kind: type[KnowledgeItem]):
    own = "## My own heading\n\nmy text\n\n> [!question] Why?\n> because"

    content = read_content(f"{_body(kind)}\n{own}\n", kind)

    # A topic's last section runs to the end of its note.
    kept = content.values["extra_notes"]
    assert kept == own if kind is not Topic else "because" in kept


def test_a_line_added_to_a_generated_section_is_kept_with_its_heading():
    body = _body(Problem).replace("> **Link:**", "> Redo before ICPC!\n> **Link:**")

    content = read_content(body, Problem)

    assert content.values["extra_notes"] == "**Quick Facts**\nRedo before ICPC!"


def test_facts_that_only_the_body_holds_are_read():
    body = _body(Algorithm).replace("**Time:** `?`", "**Time:** `O(n·m)`, amortized")

    content = read_content(body, Algorithm)

    assert content.values["time_complexity"] == "O(n·m), amortized"
    assert content.values["space_complexity"] == ""
    assert content.values["extra_notes"] == ""


@pytest.mark.parametrize(
    "body, title",
    [
        ("```python\n# compute\n```\n", ""),
        ("# My line above\n\n# 🧠 Real Title\n", "Real Title"),
        ("text\n\n# Title\n\n# Another\n", "Title"),
        ("> [!note]- 📝 Notes\n> a\n\n# Not the title\n", ""),
    ],
)
def test_which_heading_is_the_title(body: str, title: str):
    assert read_content(body, Algorithm).title == title


def test_sections_of_another_kind_of_note_are_not_lost():
    """Somebody moved an algorithm's note into Patterns/."""
    body = _body(Algorithm).replace(PROMPT, "Halve it.")

    content = read_content(body, Pattern)

    assert "Halve it." in content.values["extra_notes"]


FRAGMENTS = ["", "\n", ">", "> [!note]", "```", "> ```\n> x", "#", "# ", "- ", "\x00"]


@pytest.mark.parametrize("body", [*FRAGMENTS, "<!-- ai:", "<!-- ai:notes:start -->"])
def test_fragments_never_raise(body: str):
    for kind in KINDS:
        read_content(body, kind)
    read_revision_note(body)


def test_a_filled_in_revision_note_is_read_back():
    note = _revision_note() + "\nmine\n"
    for old, new in (
        ("Describe the core idea in 1-2 lines.", "Count digits."),
        ("1x WRONG_ANSWER", "1x WRONG_ANSWER\n> I forgot 0."),
    ):
        note = note.replace(old, new)

    content = read_revision_note(note)

    assert content.values["core_idea"] == "Count digits."
    assert content.values["complexity"] == ""
    assert content.values["extra_notes"] == "**Mistake**\nI forgot 0.\n\nmine"
