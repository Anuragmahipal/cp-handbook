"""Tests for handbook.fill: writing into blank sections, and nothing else."""

from __future__ import annotations

from pathlib import Path

import pytest

from handbook import Handbook
from handbook.exceptions import NoteError
from handbook.fill import blank_sections, fill_section
from handbook.models import (
    Algorithm,
    Contest,
    KnowledgeItem,
    Mistake,
    Pattern,
    Problem,
    Topic,
)
from handbook.sync.pipeline import run_rebuild, run_sync
from handbook.sync.vault import load_vault

ITEMS = {
    "algorithm": Algorithm(title="Binary Search"),
    "problem": Problem(title="Sum", platform="Codeforces", contest="4", index="A"),
    "pattern": Pattern(title="Two Ends"),
    "mistake": Mistake(title="Off by One"),
    "contest": Contest(title="Round 1", platform="Codeforces"),
}
SECTIONS = {
    "algorithm": ["Intuition", "Implementation", "Notes"],
    "problem": ["Approach"],
    "pattern": ["Recognition", "Notes"],
    "mistake": ["What Happened", "Prevention", "Notes"],
    "contest": ["Reflection"],
}
REVISION_SECTIONS = [
    "Core Idea",
    "Complexity",
    "Key Observation",
    "Implementation Trick",
]
TEXTS = [
    "Halve the range.",
    "Two paragraphs:\n\nthis is the other one.",
    "- a list\n  - and one in it\n- [ ] a box",
    "```cpp\nint mid = lo + (hi - lo) / 2;\n\n    // indented\n```",
    "> [!tip] a callout\n> in the callout",
    "$O(n \\log n)$, see [[Sum]] and `a[i] --> b`",
    "two spaces at the end  \nmake a new line",
    "---\ntitle: not a property\n---",
    "%% a remark to myself %%",
]


@pytest.fixture
def find(vault_root: Path):
    """The item of that title in the vault as it is right now."""

    def _find(title: str) -> KnowledgeItem:
        return next(i for i in load_vault(vault_root).items if i.title == title)

    return _find


@pytest.fixture
def fill(vault_root: Path, find):
    def _fill(title: str, section: str, text: str) -> str:
        vault = load_vault(vault_root)
        note = fill_section(vault_root, vault, find(title), section, text)
        return note.relative_path

    return _fill


def _changed_lines(before: str, after: str) -> tuple[list[str], list[str]]:
    """``(lines that went, lines that came)``."""
    old, new = before.split("\n"), after.split("\n")
    return [x for x in old if x not in new], [x for x in new if x not in old]


@pytest.mark.parametrize(
    "kind, section", [(kind, s) for kind, found in SECTIONS.items() for s in found]
)
@pytest.mark.parametrize("text", TEXTS)
def test_every_blank_section_can_be_filled(
    kind: str, section: str, text: str, hb: Handbook, find, fill
):
    path = hb.store(ITEMS[kind])
    before = path.read_text()
    title = ITEMS[kind].title

    fill(title, section, text)

    went, came = _changed_lines(before, path.read_text())
    assert len(went) == 1  # the prompt
    assert {line.removeprefix(">").removeprefix(" ") for line in came} <= set(
        text.split("\n")
    )
    assert text in [value for value in vars(find(title)).values()]


@pytest.mark.parametrize("kind", SECTIONS)
def test_which_sections_are_blank(kind: str, hb: Handbook, vault_root: Path, find):
    hb.store(ITEMS[kind])

    blank = blank_sections(load_vault(vault_root), find(ITEMS[kind].title))

    assert list(blank) == SECTIONS[kind]


def test_a_topic_has_no_section_to_write_in(hb: Handbook, vault_root: Path, find):
    hb.store(Topic(title="Trees"))

    assert blank_sections(load_vault(vault_root), find("Trees")) == {}


def test_a_section_with_something_in_it_is_refused(hb: Handbook, fill, type_into):
    path = hb.store(ITEMS["algorithm"])
    fill("Binary Search", "Intuition", "Halve the range.")
    before = path.read_bytes()

    with pytest.raises(NoteError, match="already says something under 'Intuition'"):
        fill("Binary Search", "Intuition", "Something better.")

    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "old, new",
    [
        ("> Explain the core idea", "> Halve it.\n> Explain the core idea"),
        ("in your own words.\n", "in your own words.\n> Halve it.\n"),
        ("> Explain the core idea in your own words.", "> %% todo %%"),
        ("> Explain the core idea in your own words.", "Halve it."),
        ("> <!-- ai:intuition:end -->", "> <!-- ai:intuition:end -->\n> Halve it."),
        ("> [!example]- 💻", "## Intuition\nHalve it.\n\n> [!example]- 💻"),
    ],
    ids=["above", "below", "remark", "unquoted", "outside", "own heading"],
)
def test_wherever_somebody_wrote_it(
    old: str, new: str, hb: Handbook, fill, type_into, vault_root: Path, find
):
    path = hb.store(ITEMS["algorithm"])
    type_into("Algorithms/binary-search.md", old, new)
    before = path.read_bytes()

    assert "Intuition" not in blank_sections(
        load_vault(vault_root), find("Binary Search")
    )
    with pytest.raises(NoteError, match="already"):
        fill("Binary Search", "Intuition", "Something better.")

    assert path.read_bytes() == before


def test_code_below_the_prompt_counts_too(hb: Handbook, fill, type_into):
    hb.store(ITEMS["algorithm"])
    type_into("Algorithms/binary-search.md", "> ```cpp\n>\n", "> ```cpp\n> int x;\n")

    with pytest.raises(NoteError, match="already says something"):
        fill("Binary Search", "Implementation", "Something better.")


def test_what_was_typed_a_second_ago_counts(hb: Handbook, vault_root, type_into, find):
    """The vault takes a moment to load, and Obsidian saves as one types."""
    path = hb.store(ITEMS["algorithm"])
    vault, item = load_vault(vault_root), find("Binary Search")
    type_into("Algorithms/binary-search.md", "Explain the core idea", "Halve it, so")
    before = path.read_bytes()

    with pytest.raises(NoteError, match="already says something"):
        fill_section(vault_root, vault, item, "Intuition", "Something better.")
    assert path.read_bytes() == before

    fill_section(vault_root, vault, item, "Notes", "Sorted input only.")
    assert "Halve it, so" in path.read_text()


@pytest.mark.parametrize(
    "text",
    [
        "stop here <!-- ai:intuition:end --> and here",
        "<!-- ai:notes:start --> <!-- ai:notes:end -->",
        "Explain the core idea in your own words.",
    ],
)
def test_text_that_would_not_read_back_is_refused(text: str, hb: Handbook, fill):
    path = hb.store(ITEMS["algorithm"])
    before = path.read_bytes()

    with pytest.raises(NoteError, match="can't hold this text"):
        fill("Binary Search", "Intuition", text)

    assert path.read_bytes() == before


@pytest.mark.parametrize("section", ["Pitfalls", "Quick Facts", "Metadata", "", "ai"])
def test_other_sections_are_out_of_reach(section: str, hb: Handbook, fill):
    hb.store(ITEMS["algorithm"])

    with pytest.raises(NoteError, match="has no section called"):
        fill("Binary Search", section, "text")


def test_a_section_somebody_deleted_stays_deleted(hb: Handbook, fill, vault_root: Path):
    path = hb.store(ITEMS["algorithm"])
    head, _, tail = path.read_text().partition("> [!abstract]+ 🧭 Intuition")
    path.write_text(head + tail.partition("\n\n")[2])

    with pytest.raises(NoteError, match="has no section called 'Intuition'"):
        fill("Binary Search", "Intuition", "Halve the range.")


@pytest.mark.parametrize("text", ["", "  \n "])
def test_nothing_is_not_a_text(text: str, hb: Handbook, fill):
    hb.store(ITEMS["algorithm"])

    with pytest.raises(NoteError, match="nothing"):
        fill("Binary Search", "Intuition", text)


def test_line_endings_stay_what_they_are(hb: Handbook, fill):
    path = hb.store(ITEMS["algorithm"])
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))

    fill("Binary Search", "Intuition", "Halve\r\nthe range.")

    raw = path.read_bytes()
    assert b"> Halve\r\n> the range.\r\n" in raw
    assert raw.count(b"\n") == raw.count(b"\r\n")


# -- in a vault that was synced ---------------------------------------------------


@pytest.fixture
def sync(vault_root: Path, codeforces, legacy_submissions):
    def _sync() -> None:
        client = codeforces(legacy_submissions, [(1520, "Codeforces Round 719")])
        run_sync("anurag", vault_root=vault_root, client=client)

    return _sync


def test_a_solved_problem_has_its_revision_note_as_well(sync, vault_root: Path, find):
    sync()

    blank = blank_sections(load_vault(vault_root), find("Hotelier"))

    assert {title: note.relative_path for title, note in blank.items()} == {
        "Approach": "Problems/hotelier.md",
        **dict.fromkeys(REVISION_SECTIONS, "Revision Notes/hotelier.md"),
    }


def test_the_sentence_a_new_note_starts_with_is_not_text(sync, fill, find):
    sync()

    fill("Codeforces Round 719", "Reflection", "Rushed B.")

    assert find("Codeforces Round 719").notes == "Rushed B."


def test_a_second_note_about_the_same_thing_counts_too(
    sync, fill, find, vault_root: Path
):
    sync()
    path = vault_root / "Algorithms/brute-force.md"
    before = path.read_bytes()
    second = vault_root / "Algorithms/Brute Force.md"
    second.write_text("## Intuition\nTry them all.\n")
    assert find("Brute Force").intuition == "Try them all."

    with pytest.raises(NoteError, match="already says something"):
        fill("Brute Force", "Intuition", "Something better.")

    assert path.read_bytes() == before


def test_what_was_filled_in_stays_and_shows(sync, fill, vault_root: Path):
    sync()
    filled = {
        ("Hotelier", "Approach"): "Simulate it.",
        ("Hotelier", "Core Idea"): "Ten rooms, so just walk.",
        ("Codeforces Round 719", "Reflection"): "Rushed B.",
        ("Brute Force", "Intuition"): "Try them all.",
    }
    notes = {fill(title, section, text) for (title, section), text in filled.items()}
    written = {note: (vault_root / note).read_text() for note in notes}

    sync()
    run_rebuild("anurag", vault_root=vault_root)

    assert {note: (vault_root / note).read_text() for note in notes} == written
    pages = [path.read_text() for path in vault_root.glob("Notebook/*/*.html")]
    for text in filled.values():
        assert any(text in page for page in pages), text
