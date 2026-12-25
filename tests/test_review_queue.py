"""Tests for what's due for review, and for which mistakes keep coming back
(handbook.evolution.stats)."""

from __future__ import annotations

from pathlib import Path

import pytest

from handbook.evolution import (
    EvolutionLog,
    LearningEvolutionEngine,
    algorithm_evolution_stats,
    made_in,
    review_queue,
    review_status,
    times_made,
)
from handbook.graph import GraphBuilder
from handbook.learning.enums import ReviewStatus
from handbook.models import Algorithm, Mistake, Platform, Problem


def _problem(title: str, **fields) -> Problem:
    defaults = dict(platform=Platform.CODEFORCES, contest="1520", index="A")
    return Problem(title=title, **defaults | fields)


@pytest.fixture
def log(vault_root: Path) -> EvolutionLog:
    """History in which "Sorting" was used by three problems and "DP" by one."""
    items = [
        Algorithm(id="sorting", title="Sorting"),
        Algorithm(id="dp", title="DP"),
        *(_problem(f"P{i}", algorithms=["Sorting"]) for i in range(3)),
        _problem("Q", algorithms=["DP"]),
    ]
    log = EvolutionLog(vault_root)
    LearningEvolutionEngine(log).evolve(items, GraphBuilder(items).build())
    return log


@pytest.mark.parametrize(
    "status, expected",
    [
        ("Active", ReviewStatus.DUE),
        ("Needs Review", ReviewStatus.DUE),
        ("Learning", ReviewStatus.LEARNING),
        ("Mastered", ReviewStatus.MASTERED),
        ("Archived", ReviewStatus.SUSPENDED),
    ],
)
def test_a_status_set_by_hand_beats_the_solve_count(
    log: EvolutionLog, status: str, expected: ReviewStatus
):
    item = Algorithm(id="sorting", title="Sorting", status=status)

    assert review_status(item, log) is expected


def test_without_a_history_only_the_note_counts():
    assert review_status(Algorithm(title="A"), None) is ReviewStatus.NEW
    marked = Algorithm(title="A", status="Needs Review")
    assert review_status(marked, None) is ReviewStatus.DUE


def test_the_queue_starts_with_what_was_marked_by_hand(log: EvolutionLog):
    items = [
        Algorithm(id="dp", title="DP"),
        Algorithm(id="sorting", title="Sorting"),
        _problem("Zeros", status="Needs Review"),
        _problem("Apples", status="Needs Review"),
        _problem("Solved and done"),
    ]

    queue = review_queue(items, log)

    assert [item.title for item in queue] == ["Apples", "Zeros", "Sorting"]


def test_a_mistake_counts_every_problem_it_is_linked_to_from_either_side():
    mistake = Mistake(title="Overflow", related_problems=["A", "B"])
    items = [
        mistake,
        _problem("A", mistakes=["Overflow"]),
        _problem("B"),
        _problem("C", mistakes=["Overflow"]),
        _problem("D"),
    ]

    assert times_made(mistake, GraphBuilder(items).build()) == 3


def test_a_mistake_counts_the_problems_it_is_linked_to_in_a_sentence_as_well():
    """The mistake's note says "happened again in [[C]]", or the problem's
    "fell for [[Overflow]]". The vault loader turns either into a relation."""
    mistake = Mistake(id="overflow", title="Overflow", related_items=["C", "Math"])
    items = [
        mistake,
        Algorithm(title="Math", related_items=["overflow"]),
        _problem("A", mistakes=["Overflow"], related_items=["overflow"]),
        _problem("B", related_items=["overflow"]),
        _problem("C"),
        _problem("D"),
    ]
    graph = GraphBuilder(items).build()

    assert [problem.title for problem in made_in(mistake, graph)] == ["A", "B", "C"]
    assert times_made(mistake, graph) == 3


def test_a_higher_number_in_the_note_itself_is_believed():
    mistake = Mistake(title="Overflow", occurrences=5)
    never = Mistake(title="Off By One")
    items = [mistake, never, _problem("A", mistakes=["Overflow"])]
    graph = GraphBuilder(items).build()

    assert times_made(mistake, graph) == 5
    assert times_made(never, graph) == 0


def test_a_problem_that_was_only_attempted_is_not_a_solve():
    algorithm = Algorithm(title="DP")
    items = [
        algorithm,
        _problem("A", algorithms=["DP"]),
        _problem("B", algorithms=["DP"], solved=False),
    ]
    graph = GraphBuilder(items).build()
    by_id = {item.id: item for item in items}

    stats = algorithm_evolution_stats(graph, algorithm.id, "algorithms", by_id)

    assert stats.total_solves == 1
    assert [title for title, _ in stats.recent_activity] == ["A"]
