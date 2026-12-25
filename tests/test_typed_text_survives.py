"""The rule that overrides every other: nothing a person typed into a note
may ever be overwritten or lost -- not by a sync, not by a rebuild, not by
a repair or a migration.

Every place in every kind of note that one can write in gets a line of its
own here, plus a few that aren't meant for writing. Then everything the
handbook does happens to the vault, and every line has to be there still,
word for word, in one note, in the order it was typed in.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import count
from pathlib import Path

import pytest

from handbook.sync.pipeline import run_rebuild, run_sync

NO_LINK = "- None recorded yet."

# note -> (text in it to type at, "after" or "over")
PLACES: dict[str, list[tuple[str, str]]] = {
    "Problems/ordinary-numbers.md": [
        ("rating: 1200", "after"),
        ("**Rating:** 1200", "after"),
        ("<!-- ai:approach:start -->", "after"),
        ("Write your approach here -- what was the key insight?", "over"),
        ("<!-- ai:approach:end -->", "after"),
        ("- **Math**", "after"),
        (NO_LINK, "over"),
        ("- None yet -- nice.", "over"),
        ("computed live by Obsidian.", "after"),
        ("**Id:**", "after"),
    ],
    "Revision Notes/ordinary-numbers.md": [
        ("**Tags:** math", "after"),
        ("Describe the core idea in 1-2 lines.", "over"),
        ("Tags: math — Rating 1200", "after"),
        ("Solved on the first attempt.", "after"),
        ("State the time/space complexity.", "over"),
        ("What was the one insight that unlocked this?", "over"),
        ("Any fiddly implementation detail worth remembering?", "over"),
        ("<!-- ai:implementation_trick:end -->", "after"),
    ],
    "Algorithms/math.md": [
        ("aliases: []", "after"),
        ("**Category:** Uncategorized", "after"),
        ("Explain the core idea in your own words.", "over"),
        ("Notes on implementing it --", "over"),
        ("```cpp", "after"),
        ("- _None recorded yet._", "over"),
        ("- None -- this stands on its own.", "over"),
        ("- No linked problems yet.", "over"),
        ("<!-- ai:notes:start -->", "after"),
        ("Auto-materialized by the Materialization Engine", "after"),
    ],
    "Patterns/digit-counting.md": [
        ("Describe the pattern and when it applies.", "over"),
        ("- _None recorded yet._", "over"),
        (NO_LINK, "over"),
        (NO_LINK, "over"),
        ("Auto-materialized by the Materialization Engine", "over"),
    ],
    "Mistakes/overflow.md": [
        ("**Occurrences:** 1", "after"),
        ("Describe the mistake -- what went wrong and why.", "over"),
        ("How will you avoid this next time?", "over"),
        (NO_LINK, "over"),
        (NO_LINK, "over"),
        ("Auto-materialized by the Materialization Engine", "over"),
    ],
    "Contests/1520.md": [
        ("rank: null", "after"),
        ("**Rank:** ?", "after"),
        ("Auto-materialized by the Materialization Engine", "over"),
        ("- _None recorded yet._", "over"),
        ("[!example]- 📋 Problems", "after"),
        ("**Kind:** contest", "after"),
    ],
}

OWN_CHAPTER = """
## A heading of my own

A paragraph of my own.

> [!question] A callout of my own
> With text in it.

```cpp
int code_of_my_own = 1;
```
"""


@pytest.fixture
def submissions(cf_submission_payload) -> list[dict]:
    return [
        cf_submission_payload(
            id=1, contest_id=1520, index="B", name="Ordinary Numbers", tags=("math",)
        )
    ]


@pytest.fixture
def news(cf_submission_payload) -> list[dict]:
    """Everything that can change about what is known already: a rating and
    tags, a failed attempt, a second problem of the same contest, and a
    second one with the same tag."""
    fields = dict(contest_id=1520, index="B", name="Ordinary Numbers", rating=900)
    tags = ("math", "brute force", "number theory")
    return [
        cf_submission_payload(id=1, tags=tags, **fields),
        cf_submission_payload(
            id=2, tags=tags, verdict="WRONG_ANSWER", creation_time=10**9, **fields
        ),
        cf_submission_payload(
            id=3, contest_id=1520, index="D", name="Same Differences", tags=("math",)
        ),
    ]


@pytest.fixture
def typed(vault_root: Path, codeforces, submissions, type_into) -> dict[str, list[str]]:
    """A vault with something typed everywhere: every typed line, by note."""
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    problem = "Problems/ordinary-numbers.md"
    type_into(problem, "- None yet -- nice.", "- Overflow")
    type_into(problem, NO_LINK, "- Digit counting")
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    type_into(problem, "- Overflow", "- None yet -- nice.")
    type_into(problem, "- Digit counting", NO_LINK)

    numbers = count(1)
    return {note: list(_type_everywhere(vault_root / note, numbers)) for note in PLACES}


def _type_everywhere(path: Path, numbers: Iterator[int]) -> Iterator[str]:
    lines = path.read_text("utf-8").split("\n")
    note = path.relative_to(path.parent.parent).as_posix()
    at = 0
    for place, how in PLACES[note]:
        at = next(i for i in range(at, len(lines)) if place in lines[i])
        text = f"my line {next(numbers)}"
        if not lines[at].startswith(">"):  # among the properties, so it's one too
            line = f"{text.replace(' ', '-')}: mine"
        elif place.startswith("- "):
            line = f"> - {text}"
        else:
            line = f"> {text}"
        if how == "after":
            at += 1
            lines.insert(at, line)
        else:
            lines[at] = line
        at += 1
        yield line
    path.write_text("\n".join(lines) + OWN_CHAPTER, "utf-8")
    yield from (line for line in OWN_CHAPTER.split("\n") if line)


def _still_there(vault_root: Path, lines: list[str]) -> bool:
    """Is there one note with every one of ``lines``, in that order?"""
    for path in vault_root.rglob("*.md"):
        if ".handbook" in path.parts:
            continue
        rest = iter(path.read_text("utf-8").split("\n"))
        if all(line in rest for line in lines):
            return True
    return False


def _notes(vault_root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(vault_root).as_posix(): path.read_bytes()
        for path in vault_root.rglob("*.md")
    }


def test_every_place_was_typed_in(typed, vault_root: Path):
    """The tests below mean nothing if this one doesn't hold."""
    assert all(_still_there(vault_root, lines) for lines in typed.values())
    # Every pair of markers has something typed between them.
    for path in vault_root.rglob("*.md"):
        text = path.read_text("utf-8")
        for island in re.findall(r"ai:\w+:start -->(.*?)<!-- ai:\w+:end", text, re.S):
            if path.relative_to(vault_root).as_posix() in PLACES:
                assert "my line" in island, path.name


@pytest.mark.parametrize("run", ["sync", "rebuild"])
def test_a_run_without_news_does_not_touch_a_single_note(
    typed, vault_root: Path, codeforces, submissions, run: str
):
    before = _notes(vault_root)

    if run == "sync":
        client = codeforces(submissions)
        report = run_sync("someone", vault_root=vault_root, client=client)
    else:
        report = run_rebuild("someone", vault_root=vault_root)

    assert report.warnings == []
    assert {name: _notes(vault_root)[name] for name in before} == before


def test_nothing_typed_is_lost_whatever_happens_next(
    typed, vault_root: Path, codeforces, submissions, news
):
    contests = [(1520, "Codeforces Round 719 (Div. 3)")]

    def sync(payloads: list[dict]):
        client = codeforces(payloads, contests=contests)
        return run_sync("someone", vault_root=vault_root, client=client)

    def rebuild():
        return run_rebuild("someone", vault_root=vault_root)

    for step in (
        lambda: sync(news),
        rebuild,
        lambda: sync(submissions),
        rebuild,
        lambda: sync(news),
    ):
        report = step()
        assert report.warnings == []
        for note, lines in typed.items():
            assert _still_there(vault_root, lines), note


def test_the_news_gets_into_the_same_notes(typed, vault_root, codeforces, news):
    """Not losing anything is easy for a sync that doesn't write anything."""
    run_sync("someone", vault_root=vault_root, client=codeforces(news))

    text = (vault_root / "Problems" / "ordinary-numbers.md").read_text("utf-8")
    assert "rating: 900" in text
    assert "> - **Number Theory**" in text
    assert "**Attempts:** 2" in text


def test_everything_typed_is_in_the_notebook(typed, vault_root, codeforces, news):
    run_sync("someone", vault_root=vault_root, client=codeforces(news))

    pages = [p.read_text("utf-8") for p in (vault_root / "Notebook").rglob("*.html")]
    shown = " ".join(re.sub(r"<[^>]+>", " ", "\n".join(pages)).split())
    for lines in typed.values():
        for line in lines:
            words = re.search(r"my line \d+", line)
            assert words is None or re.search(rf"{words[0]}\b", shown), line
    assert shown.count("A heading of my own") >= len(PLACES) - 1
