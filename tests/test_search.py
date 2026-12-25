"""Tests for handbook.search and ``cp-handbook search``."""

from __future__ import annotations

from pathlib import Path

import pytest

from handbook.graph import GraphBuilder
from handbook.models import Algorithm, Contest, KnowledgeItem, Mistake, Problem
from handbook.search import search
from handbook.sync.cli import main
from handbook.sync.pipeline import run_sync
from handbook.sync.vault import Vault, load_vault


def _problem(title: str, **fields) -> Problem:
    defaults = dict(platform="Codeforces", contest="1520", contest_id="1520", index="B")
    return Problem(title=title, **defaults | fields)


def _titles(items: list[KnowledgeItem], query: str, **options) -> list[str]:
    return [hit.item.title for hit in search(Vault(items), query, **options)]


# -- ranking -----------------------------------------------------------------------


def test_the_better_the_match_the_higher():
    items = [
        Algorithm(title="Notes", intuition="like binary search, but continuous"),
        Algorithm(title="Halving", tags=["binary search"]),
        Algorithm(title="Search: the binary kind"),
        Algorithm(title="Parallel Binary Search"),
        Algorithm(title="Binary Search on the Answer"),
        Algorithm(title="Bisection", aliases=["Binary Search"]),
        Algorithm(title="Binary Search"),
        Algorithm(title="Something else"),
    ]

    assert _titles(items, "binary search") == [
        "Binary Search",
        "Bisection",
        "Binary Search on the Answer",
        "Parallel Binary Search",
        "Halving",
        "Search: the binary kind",
        "Notes",
    ]


def test_a_title_that_is_only_similar_never_beats_a_real_match():
    """It used to: looking for "sort" found "Sqrt" before a note on sorting."""
    similar = Algorithm(title="Sqrt")
    real = Algorithm(title="Greedy", notes="sort first")

    results = GraphBuilder([similar]).build().search_engine().search("sort")

    assert results[0].score < 18
    assert _titles([similar], "sort") == ["Sqrt"]
    assert _titles([similar, real], "sort") == ["Greedy"]


def test_equally_good_matches_are_in_order_of_title():
    items = [_problem(title, tags=["dp"]) for title in ("b", "C", "a")]

    assert _titles(items, "dp") == ["a", "b", "C"]


def test_words_may_be_spread_over_the_note():
    items = [
        _problem("Cellular Network", notes="Use `lower_bound`."),
        _problem("Cellular Automaton", notes="Simulate it."),
    ]

    (hit,) = search(Vault(items), "cellular lower_bound")

    assert (hit.item.title, hit.where) == ("Cellular Network", "Approach")


@pytest.mark.parametrize("query", ["", "   ", "zzz", "halve zzz"])
def test_nothing_is_found_for_nothing(query: str):
    assert _titles([Algorithm(title="Binary Search", notes="halve")], query) == []


def test_the_graph_itself_still_finds_words_in_any_order():
    graph = GraphBuilder([Algorithm(title="Binary Search")]).build()

    (result,) = graph.search_engine().search("search binary")

    assert result.matched_field == "title"


# -- what is searched, and what is shown -------------------------------------------


@pytest.mark.parametrize(
    "item, query, where",
    [
        (Algorithm(title="A", intuition="monotone"), "monotone", "Intuition"),
        (Algorithm(title="A", pitfalls=["x", "monotone"]), "monotone", "Pitfalls"),
        (Algorithm(title="A", extra_notes="monotone"), "monotone", "Notes"),
        (Algorithm(title="A", aliases=["Mono Tone"]), "tone", "alias"),
        (Algorithm(title="A", tags=["monotone"]), "tone", "tag"),
        (_problem("A", notes="monotone"), "monotone", "Approach"),
        (_problem("A", core_idea="monotone"), "monotone", "Core Idea"),
        (_problem("A", mistakes=["Overflow"]), "overflow", "Mistakes Made Here"),
        (_problem("A"), "1520B", "number"),
        (Mistake(title="A", cause="monotone"), "monotone", "What Happened"),
        (
            Contest(title="A", platform="CF", notes="monotone"),
            "monotone",
            "Reflection",
        ),
    ],
)
def test_where_it_was_found(item: KnowledgeItem, query: str, where: str):
    (hit,) = search(Vault([item]), query)

    assert hit.where == where
    assert query.lower() in hit.snippet.lower()


def test_the_snippet_is_one_line_around_the_match():
    text = "word " * 60 + "\n\nthe **needle** is here\n" + "word " * 60

    (hit,) = search(Vault([Algorithm(title="A", notes=text)]), "needle")

    assert "the **needle** is here" in hit.snippet
    assert hit.snippet.startswith("…") and hit.snippet.endswith("…")
    assert "\n" not in hit.snippet and len(hit.snippet) <= 102


def test_only_one_kind():
    items = [Algorithm(title="Overflow"), Mistake(title="Overflow")]

    (hit,) = search(Vault(items), "overflow", kind="mistake")

    assert hit.item.kind == "mistake"


def test_no_more_than_the_limit():
    items = [Algorithm(title=f"DP {n}") for n in range(9)]

    assert _titles(items, "dp", limit=3) == ["DP 0", "DP 1", "DP 2"]


# -- the command -------------------------------------------------------------------


@pytest.fixture
def cli(vault_root: Path, codeforces, cf_submission_payload, tmp_path: Path, capsys):
    """Runs a command in a vault with one synced problem, and returns what
    it printed."""
    submission = cf_submission_payload(id=1, name="Sorting Books", tags=("greedy",))
    run_sync("someone", vault_root=vault_root, client=codeforces([submission]))
    config_path = tmp_path / "settings.toml"
    init = ["init", "--handle", "someone", "--vault", str(vault_root)]
    main(init, config_path=config_path)
    capsys.readouterr()

    def _cli(*argv: str) -> str:
        assert main(list(argv), config_path=config_path) == 0
        return capsys.readouterr().out

    return _cli


def test_search_finds_what_was_just_typed_without_a_sync(cli, type_into):
    type_into("Problems/sorting-books.md", "Write your approach", "[sort] by width")

    output = cli("search", "by", "width")

    assert "Sorting Books  problem · Problems/sorting-books.md" in output
    assert "Approach: [sort] by width" in output


def test_search_names_the_revision_note_if_that_is_where_it_says_so(
    cli, type_into, vault_root: Path
):
    revision_note = "Revision Notes/sorting-books.md"
    type_into(revision_note, "Describe the core idea in 1-2 lines.", "Monotone.")

    assert f"problem · {revision_note}\n  Core Idea: Monotone." in cli(
        "search", "monotone"
    )

    (vault_root / revision_note).unlink()
    assert "Nothing found" in cli("search", "monotone")


def test_search_shows_a_long_line_whole(cli, vault_root: Path):
    name = "A name so long that it would not fit on one line of a terminal " * 2
    (vault_root / "Algorithms" / f"{name.strip()}.md").write_text("mine\n")

    assert f"Algorithms/{name.strip()}.md" in cli("search", "so long that")


def test_search_filters_and_says_when_there_is_more(cli):
    assert "Sorting Books" not in cli("search", "greedy", "--kind", "algorithm")

    output = cli("search", "greedy", "--limit", "1")

    assert output.startswith("Greedy  algorithm")
    assert "There are more" in output


def test_search_says_when_there_is_nothing(cli):
    assert "Nothing found for 'zzz'" in cli("search", "zzz")


def test_search_does_not_change_the_vault(cli, vault_root: Path):
    before = {p: p.read_bytes() for p in vault_root.rglob("*") if p.is_file()}

    cli("search", "greedy")

    assert before == {p: p.read_bytes() for p in vault_root.rglob("*") if p.is_file()}
    assert load_vault(vault_root).warnings == []


def test_search_before_init_fails_with_a_clear_message(tmp_path: Path, capsys):
    exit_code = main(["search", "x"], config_path=tmp_path / "settings.toml")

    assert exit_code == 1
    assert "cp-handbook init" in capsys.readouterr().out
