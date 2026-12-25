"""A vault that an earlier ``--rebuild-history`` already damaged gets its
problems back on the next ordinary sync.

``legacy_vault("damaged")`` is the real thing, produced by the version
that had the bug: every problem is called ``Problem 1520A``, has lost its
rating and tags, and has a second note under that name.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from handbook.sync.pipeline import run_rebuild, run_sync
from handbook.sync.state import SyncState

ORIGINALS = {
    "do-not-be-distracted.md",
    "guess-the-k-th-zero-easy-version.md",
    "hotelier.md",
    "not-adjacent-matrix.md",
    "ordinary-numbers.md",
    "same-differences.md",
    "the-quoted-problem.md",
}
LEFTOVERS = {
    f"problem-{key}.md"
    for key in ("1200a", "1520a", "1520b", "1520c", "1520d", "1520f1", "9001a")
}
APPROACH = "Write your approach here -- what was the key insight?"


@pytest.fixture
def damaged(legacy_vault) -> Path:
    return legacy_vault("damaged")


@pytest.fixture
def client(codeforces, legacy_submissions):
    return codeforces(legacy_submissions)


def _notes(vault_root: Path) -> set[str]:
    return {path.name for path in (vault_root / "Problems").iterdir()}


def _by_key(vault_root: Path) -> dict[str, object]:
    return {f"{p.contest_id}{p.index}": p for p in SyncState(vault_root).known_items()}


def _type_into(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_the_fixture_is_damaged_the_way_the_bug_did_it(damaged: Path):
    assert _notes(damaged) == ORIGINALS | LEFTOVERS
    assert {p.title for p in SyncState(damaged).known_items()} >= {"Problem 1520F1"}


def test_a_sync_restores_names_ratings_tags_and_links(damaged: Path, client):
    report = run_sync("anurag", vault_root=damaged, client=client)

    problems = _by_key(damaged)
    assert len(problems) == 7
    easy = problems["1520F1"]
    assert easy.title == "Guess the K-th Zero (Easy version)"
    assert easy.url == "https://codeforces.com/contest/1520/problem/F1"
    assert (easy.rating, easy.difficulty.value) == (1600, "Medium")
    assert easy.tags == ["binary search", "implementation"]
    assert [r.target for r in easy.algorithms] == ["Binary Search", "Implementation"]
    assert easy.source.value == "Contest"
    assert problems["9001A"].title == 'The "Quoted" \\ Problem'
    assert len(report.repaired) == 7


def test_a_sync_puts_every_problem_back_in_its_original_note(damaged: Path, client):
    ids = {
        path.name: next(
            line for line in path.read_text().splitlines() if line.startswith("id: ")
        )
        for path in (damaged / "Problems").glob("*.md")
        if path.name in ORIGINALS
    }

    run_sync("anurag", vault_root=damaged, client=client)

    for problem in _by_key(damaged).values():
        assert ids[f"{problem.slug}.md"] == f'id: "{problem.id}"'


def test_leftover_notes_nobody_wrote_in_are_taken_away_but_not_deleted(
    damaged: Path, client
):
    report = run_sync("anurag", vault_root=damaged, client=client)

    assert _notes(damaged) == ORIGINALS
    removed = damaged / ".handbook" / "removed" / "Problems"
    assert {path.name for path in removed.iterdir()} == LEFTOVERS
    assert report.warnings == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (APPROACH, "Keep a set of finished letters."),
        ("**Rating:** ?", "**Rating:** ? (about 800)"),
        ('status: "Active"', 'status: "Mastered"'),
        ("tags: []", "tags: [strings]"),
        ("> - None yet -- nice.", "> - Off by one"),
        ("**Created:**", "ask in the discord\n> **Created:**"),
        ("**Time spent:** —", "**Time spent:** 45m"),
        ("solved: true", "solved: true  # only after the editorial"),
        ('created: "2021-05-05T14:40:00Z"', "created: 2021-05-05"),
        ('Z"\nupdated: ', 'Z"  # the day I started\nupdated: '),
    ],
)
def test_a_leftover_note_somebody_wrote_in_is_kept_and_reported(
    damaged: Path, client, old: str, new: str
):
    leftover = damaged / "Problems" / "problem-1520a.md"
    _type_into(leftover, old, new)
    before = leftover.read_text()

    report = run_sync("anurag", vault_root=damaged, client=client)

    assert leftover.read_text() == before
    assert _notes(damaged) == ORIGINALS | {"problem-1520a.md"}
    assert len(report.warnings) == 1
    assert "Problems/problem-1520a.md" in report.warnings[0]
    assert "Problems/do-not-be-distracted.md" in report.warnings[0]
    assert _by_key(damaged)["1520A"].title == "Do Not Be Distracted!"


def test_text_typed_into_the_original_survives_the_repair(damaged: Path, client):
    original = damaged / "Problems" / "do-not-be-distracted.md"
    _type_into(original, APPROACH, "Keep a set of finished letters.")
    _type_into(original, "rating: 800", "rating: 900")
    original.write_text(original.read_text() + "\nMy own line.\n")
    before = original.read_text()

    run_sync("anurag", vault_root=damaged, client=client)

    assert original.read_text() == before


def test_when_the_original_is_gone_the_leftover_becomes_the_real_note(
    damaged: Path, client
):
    (damaged / "Problems" / "guess-the-k-th-zero-easy-version.md").unlink()
    leftover = damaged / "Problems" / "problem-1520f1.md"
    _type_into(leftover, APPROACH, "Binary search on prefix sums.")

    report = run_sync("anurag", vault_root=damaged, client=client)

    assert _notes(damaged) == ORIGINALS
    text = (damaged / "Problems/guess-the-k-th-zero-easy-version.md").read_text()
    assert "Binary search on prefix sums." in text
    assert "# 🧩 Guess the K-th Zero (Easy version)" in text
    assert 'index: "F1"' in text
    assert "https://codeforces.com/contest/1520/problem/F1" in text
    assert "Problem 1520F1" not in text
    assert report.warnings == []


def test_a_rebuild_repairs_what_the_original_notes_still_say(damaged: Path):
    """No Codeforces involved: the original notes hold the metadata too."""
    report = run_rebuild("anurag", vault_root=damaged)

    problems = _by_key(damaged)
    easy = problems["1520F1"]
    assert easy.title == "Guess the K-th Zero (Easy version)"
    assert (easy.rating, easy.source.value) == (1600, "Contest")
    assert [r.target for r in easy.algorithms] == ["Binary Search", "Implementation"]
    assert easy.time_spent_minutes == 78
    assert _notes(damaged) == ORIGINALS
    assert report.deterministic is True
    assert len(report.repaired) == 7


def test_the_problem_that_was_solved_later_gets_its_revision_note(
    damaged: Path, client
):
    """1520C was failed in the round and solved afterwards. The old version
    never noticed: its note said "Unsolved", and it had no revision note."""
    report = run_sync("anurag", vault_root=damaged, client=client)

    assert [s.item.title for s in report.imported] == ["Not Adjacent Matrix"]
    assert (damaged / "Revision Notes" / "not-adjacent-matrix.md").exists()
    note = (damaged / "Problems" / "not-adjacent-matrix.md").read_text()
    assert "✅ Solved  ·  **Attempts:** 2" in note


def test_the_sync_after_the_repair_has_nothing_left_to_do(damaged: Path, client):
    run_sync("anurag", vault_root=damaged, client=client)
    before = {
        path: (path.stat().st_mtime_ns, path.read_bytes())
        for path in damaged.rglob("*.md")
    }

    report = run_sync("anurag", vault_root=damaged, client=client)

    assert (report.imported, report.repaired, report.updated) == ([], [], [])
    assert report.warnings == []
    assert {
        path: (path.stat().st_mtime_ns, path.read_bytes())
        for path in damaged.rglob("*.md")
    } == before


def test_problems_codeforces_did_not_return_wait_for_a_sync_that_does(
    damaged: Path, client
):
    run_sync("anurag", vault_root=damaged, client=client, count=1)

    assert _by_key(damaged)["1200A"].title == "Hotelier"
    assert "problem-1520a.md" in _notes(damaged)

    run_sync("anurag", vault_root=damaged, client=client)

    assert _notes(damaged) == ORIGINALS
