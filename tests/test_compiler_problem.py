"""Tests for ProblemCompiler, independent of every other compiler."""

from __future__ import annotations

import pytest

from handbook.graph import GraphBuilder
from handbook.learning.compiler import KnowledgeCompiler
from handbook.learning.enums import CalloutKind
from handbook.models import (
    Algorithm,
    Difficulty,
    Mistake,
    Platform,
    Problem,
    ProblemSource,
    Submission,
)


def _headings(page) -> list[str]:
    return [s.heading.as_plain_text() for s in page.sections]


def test_minimal_problem_always_gets_an_overview_section():
    problem = Problem(
        title="Bare Problem", platform=Platform.CODEFORCES, contest="1", index="A"
    )
    graph = GraphBuilder([problem]).build()
    result = KnowledgeCompiler(graph).compile(problem)

    assert _headings(result.page) == ["Overview"]
    overview = result.page.sections[0]
    assert (
        len(overview.memory_anchors) == 1
    )  # Overview is always present -> always anchored


def test_overview_mentions_platform_contest_index_and_rating():
    problem = Problem(
        title="Watermelon",
        platform=Platform.CODEFORCES,
        contest="4",
        index="A",
        rating=800,
        source=ProblemSource.PRACTICE,
    )
    graph = GraphBuilder([problem]).build()
    result = KnowledgeCompiler(graph).compile(problem)

    text = result.page.sections[0].blocks[0].content.as_plain_text()
    assert "Codeforces" in text
    assert "4" in text
    assert "A" in text
    assert "800" in text
    assert "Practice" in text


def test_difficulty_falls_back_to_rating_when_unset():
    problem = Problem(
        title="P", platform=Platform.CODEFORCES, contest="1", index="A", rating=1900
    )
    graph = GraphBuilder([problem]).build()
    result = KnowledgeCompiler(graph).compile(problem)
    assert result.page.metadata.difficulty == "1900"


def test_difficulty_uses_formal_difficulty_when_set():
    problem = Problem(
        title="P",
        platform=Platform.CODEFORCES,
        contest="1",
        index="A",
        rating=1900,
        difficulty=Difficulty.HARD,
    )
    graph = GraphBuilder([problem]).build()
    result = KnowledgeCompiler(graph).compile(problem)
    assert result.page.metadata.difficulty == "Hard"


def test_estimated_minutes_comes_from_time_spent():
    problem = Problem(
        title="P",
        platform=Platform.CODEFORCES,
        contest="1",
        index="A",
        time_spent_minutes=42,
    )
    graph = GraphBuilder([problem]).build()
    result = KnowledgeCompiler(graph).compile(problem)
    assert result.page.metadata.estimated_minutes == 42


def test_algorithms_and_patterns_get_separate_sections():
    problem = Problem(
        title="P",
        platform=Platform.CODEFORCES,
        contest="1",
        index="A",
        algorithms=["Binary Search"],
        patterns=["Two Pointers"],
    )
    binary_search = Algorithm(title="Binary Search")
    two_pointers = Algorithm(title="Two Pointers")  # kind doesn't matter for resolution
    graph = GraphBuilder([problem, binary_search, two_pointers]).build()
    result = KnowledgeCompiler(graph).compile(problem)

    assert "Algorithms Used" in _headings(result.page)
    assert "Patterns Used" in _headings(result.page)


def test_multiple_attempts_adds_attempt_history_callout():
    problem = Problem(
        title="P", platform=Platform.CODEFORCES, contest="1", index="A", attempts=3
    )
    graph = GraphBuilder([problem]).build()
    result = KnowledgeCompiler(graph).compile(problem)

    mistakes_section = next(
        s for s in result.page.sections if s.heading.as_plain_text() == "Mistakes"
    )
    callout = mistakes_section.blocks[0]
    assert callout.kind == CalloutKind.MISTAKE
    assert "3 attempts before solving" in callout.body[0].content.as_plain_text()


def test_single_attempt_produces_no_attempt_history_callout():
    problem = Problem(
        title="P", platform=Platform.CODEFORCES, contest="1", index="A", attempts=1
    )
    graph = GraphBuilder([problem]).build()
    result = KnowledgeCompiler(graph).compile(problem)

    assert "Mistakes" not in _headings(result.page)


@pytest.mark.parametrize(
    "verdicts, overview, history",
    [
        (["OK"], "Solved in 1 attempt(s).", None),
        (["WA", "OK"], "Solved in 2 attempt(s).", "Took 2 attempts before solving."),
        (["OK", "OK"], "Solved in 1 attempt(s).", None),
        (
            ["WA", "OK", "WA", "OK"],
            "Solved in 2 attempt(s).",
            "Took 2 attempts before solving.",
        ),
        (
            ["WA", "TLE"],
            "Not yet solved (2 attempt(s) so far).",
            "2 attempts so far, and not solved yet.",
        ),
    ],
)
def test_attempts_are_counted_up_to_the_one_that_solved_it(
    verdicts: list[str], overview: str, history: str | None
):
    """A problem that wasn't solved yet said it "took 2 attempts before
    solving", and submitting a solution once more counted as another."""
    problem = Problem(
        title="P",
        platform=Platform.CODEFORCES,
        contest="1",
        index="A",
        submissions=[
            Submission(
                id=n,
                problem_key="1A",
                contest_id=1,
                creation_time_seconds=1_700_000_000 + n,
                verdict=verdict,
                programming_language="C++",
                time_consumed_ms=30,
                memory_consumed_bytes=1000,
                passed_test_count=1,
            )
            for n, verdict in enumerate(verdicts)
        ],
    )

    page = KnowledgeCompiler(GraphBuilder([problem]).build()).compile(problem).page

    sections = {s.heading.as_plain_text(): s.blocks for s in page.sections}
    assert overview in sections["Overview"][0].content.as_plain_text()
    said = [
        block.content.as_plain_text()
        for callout in sections.get("Mistakes", ())
        for block in callout.body
    ]
    assert said == ([history] if history else [])


def test_mistakes_section_merges_authored_and_backlinked_relations():
    problem = Problem(
        title="P",
        platform=Platform.CODEFORCES,
        contest="1",
        index="A",
        mistakes=["Authored Mistake"],
        attempts=2,
    )
    authored = Mistake(title="Authored Mistake")
    backlinked = Mistake(title="Backlinked Mistake", related_problems=["P"])
    graph = GraphBuilder([problem, authored, backlinked]).build()
    result = KnowledgeCompiler(graph).compile(problem)

    mistakes_section = next(
        s for s in result.page.sections if s.heading.as_plain_text() == "Mistakes"
    )
    text = " ".join(
        b.content.as_plain_text()
        if b.block_type == "text"
        else b.body[0].content.as_plain_text()
        for b in mistakes_section.blocks
    )
    assert "Authored Mistake" in text
    assert "Backlinked Mistake" in text


def test_prerequisites_reflects_graph():
    problem = Problem(
        title="P", platform=Platform.CODEFORCES, contest="1", index="A",
        prerequisites=["Fast IO"],
    )
    fast_io = Algorithm(title="Fast IO")
    graph = GraphBuilder([problem, fast_io]).build()
    result = KnowledgeCompiler(graph).compile(problem)

    assert "Prerequisites" in _headings(result.page)
